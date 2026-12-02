"""Persistent, user-started Codex stages. One active request per conversation."""
import json
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from . import codex_sessions, image_creative, manual_notes
from .codex_jobs import CodexResubmitRequired, media_identity
from .codex_runtime import CodexRuntime, settings
from .content_progress import ContentProgress
from .copywriting import FIELDS
from .library import encode


KEY = 'codex_production_queue_v1'
PENDING = {'queued', 'waiting', 'running'}
DISMISSIBLE = {'failed', 'stale'}
COPY_REQUIRED = '请先逐篇审核并确认当前文案。'


class CodexQueue(QObject):
    changed = Signal()
    copy_ready = Signal(str)
    image_ready = Signal(str, str)
    images_recovered = Signal(str, int)
    progress_tick = Signal(str)

    def __init__(self, primary, parent, *, primary_queue_owner=lambda: None):
        super().__init__(parent)
        self.primary = primary
        self.primary_queue_owner = primary_queue_owner
        self.library = primary.jobs.library
        self.data = json.loads(self.library.db.get(KEY, '{}'))
        self.enabled = False
        self.paused = False
        self.waiting_for_recovery = False
        self.closing = False
        self.active = {}
        self._tick_marks = {}
        self.workers = [CodexRuntime(self.library, self) for _ in range(2)]
        for worker in self.workers:
            worker.completed.connect(lambda result, runner=worker: self.completed(runner, result))
            worker.reference_ready.connect(self.resume_after_reference)
            worker.changed.connect(lambda runner=worker: self._worker_tick(runner))
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.dispatch)
        self.primary.completed.connect(self.wake_after_primary)
        for seq, item in enumerate(self.items):
            item.setdefault('id', uuid4().hex)
            item.setdefault('mode', self.data.get('kind', 'copy'))
            item.setdefault('priority', 1)
            item.setdefault('seq', seq)
            item.setdefault('product_id', self.data.get('product_id') or next(iter(self.library.query(
                'SELECT product_id FROM codex_batches WHERE id=?', (item.get('batch'),))), {}).get('product_id'))
            for request in item['rounds']:
                request.setdefault('kind', self.data.get('kind', 'copy'))
        if self.pending and not self.data.get('product_id'):
            self.data['product_id'] = next((item['product_id'] for item in self.items if item['product_id']), None)
        interrupted = [item for item in self.items if item['state'] == 'running']
        for item in interrupted:
            item.update(state='failed', error='上次执行中断，请先检查是否已有候选，再手动提交。')
        self.paused = self.pending
        self.reconcile_image_preflight(notify=False)
        if self.items:
            self.save()
        failed = [item['batch'] for item in self.items
                  if item['state'] == 'failed' and item.get('batch')]
        if failed:
            self.library.db.submit(lambda c: codex_sessions.release_unused(c, failed)).result()

    @property
    def items(self):
        return self.data.get('items', [])

    @property
    def pending(self):
        return any(item['state'] in PENDING for item in self.items)

    @property
    def running(self):
        return bool(self.active)

    @property
    def primary_busy(self):
        return self.primary.running or bool(self.primary_queue_owner())

    def primary_draft(self):
        if self.primary.record:
            return self.primary.jobs.batch(self.primary.record['batch_id'])['draft_id']
        return self.primary_queue_owner()

    def wake_after_primary(self):
        if self.enabled and not self.closing:
            self.timer.start(0)

    @property
    def reference_draft(self):
        return next((item['draft'] for worker, (item, _) in self.active.items()
                     if worker.record and worker.record['kind']=='reference'), None)

    def resume_after_reference(self):
        for worker, (item, _) in self.active.items():
            if worker.record and worker.record['kind'] != 'reference':
                item['round_id'] = worker.record['id']
        self.save()
        if self.enabled and not self.closing:
            self.timer.start(0)

    def holds(self, draft):
        return any(item['draft'] == draft and item['state'] in ('queued', 'running') for item in self.items)

    def state_for(self, draft):
        matches = [item for item in self.items if item['draft'] == draft]
        return next((item.copy() for item in reversed(matches) if item['state'] in PENDING),
                    matches[-1].copy() if matches else None)

    def busy_slots(self, draft):
        return {request['slot'] for item in self.items if item['draft'] == draft and item['state'] in PENDING
                for request in item['rounds'][item['done']:] if 'slot' in request}

    def _worker_tick(self, worker):
        pair = self.active.get(worker)
        if not pair or not worker.running or not worker.record:
            self._tick_marks.pop(worker, None)
            return
        mark = (worker.record['id'], worker.record['kind'], worker.elapsed)
        if self._tick_marks.get(worker) == mark:
            return
        self._tick_marks[worker] = mark
        if not self.closing:
            self.progress_tick.emit(pair[0]['draft'])

    def active_progress(self, draft):
        for worker, (item, _) in self.active.items():
            if item['draft'] == draft and worker.running and worker.record:
                return dict(
                    kind=worker.record['kind'],
                    elapsed=worker.elapsed,
                    limit=getattr(worker, 'limit', 0),
                    done=item['done'],
                    total=len(item['rounds']),
                    remaining=max(0, len(item['rounds']) - item['done'] - 1),
                    mode=item.get('mode', ''),
                )
        return None

    def save(self):
        self.library.db.set(KEY, encode(self.data))

    def reconcile_image_preflight(self, draft=None, *, notify=True):
        """Skip a rejected submission once the note's current images are approved."""
        rejected = [item for item in self.items
                    if item['mode'] == 'image' and item['state'] == 'failed'
                    and item['error'] == COPY_REQUIRED and not item['done'] and not item.get('round_id')
                    and (draft is None or item['draft'] == draft)]
        if not rejected:
            return
        from .content_audits import status
        def resolved(c):
            return [item for item in rejected if all(status(c, item['draft']).values())]
        resolved_items = self.library.db.submit(resolved).result()
        for item in resolved_items:
            item.update(state='skipped', previous_error=item['error'], error='图文已审核，旧的批量生图提交已跳过。')
        if resolved_items and notify:
            self.save()
            self.changed.emit()

    def submit(self, records, kind, fields):
        return self._enqueue(records, kind, fields)

    def enqueue_redo(self, record, slot_ids=None):
        return self._enqueue([record], 'redo', slots=slot_ids)

    def enqueue_all_redos(self, records):
        return self._enqueue(records, 'redo') if records else (0, 0)

    def enqueue_rewrite(self, record, fields, candidate, feedback):
        return self._enqueue([record], 'rewrite', fields, candidate=candidate, feedback=feedback)

    def _enqueue(self, records, kind, fields=(), *, slots=None, candidate=None, feedback=''):
        if not records or len({r['product_id'] for r in records}) != 1:
            raise ValueError('请勾选同一商品的笔记。')
        if kind not in ('copy', 'image', 'bundle', 'redo', 'rewrite'):
            raise ValueError('未知批量制作类型。')
        if any(field not in FIELDS for field in fields) or kind in ('copy', 'rewrite') and not fields:
            raise ValueError('请先选择要改写的文案字段。')
        jobs = self.primary.jobs
        primary_draft = self.primary_draft()
        config = settings(self.library)
        product = records[0]['product_id']
        append = self.pending
        if append and product != self.data['product_id']:
            raise ValueError('当前队列正在处理其他商品，请等待完成或清空队列后再切换商品。')
        if append and config != self.data['config']:
            raise ValueError('Codex 设置已变化，请等待现有队列完成或清空后重新提交。')
        priority = 0 if kind in ('redo', 'rewrite') else 1
        history = [dict(item) for item in self.items] if append else [
            item for item in self.items if item['state'] == 'failed']
        pending = {item['draft']: item for item in history if item['state'] in PENDING}
        seq = max(self.data.get('next_seq', 0), max((item['seq'] for item in self.items), default=-1) + 1)
        items, entries, awaiting_recovery = [], [], []
        resolved_drafts = set()
        updated_old = False
        seen = set()
        for record in records:
            draft = record['id']
            old = pending.get(draft)
            if draft == primary_draft or draft in seen:
                continue
            if old and (priority or kind == 'rewrite' or old['state'] == 'running'):
                if old and priority == 0 and len(records) == 1:
                    raise ValueError('本篇已有请求正在处理或排队。')
                continue
            seen.add(draft)
            track = record['track_id']
            item = dict(id=uuid4().hex, draft=draft, track=track, product_id=product,
                        title=record.get('copy_title') or record.get('name') or draft, state='queued',
                        mode=kind, priority=priority, seq=seq, done=0, rounds=[], error='')
            seq += 1
            try:
                progress = ContentProgress(self.library).state(track, draft)
                batch = jobs.latest(draft)
                if kind == 'redo' and not batch:
                    continue
                outcome = self.primary.auto_recover_pending(batch['id']) if batch else None
                if outcome and outcome['recovered']:
                    self.images_recovered.emit(batch['id'], outcome['recovered'])
                if outcome and outcome['pending']:
                    awaiting_recovery.append(item['title'])
                    continue
                if outcome and not outcome['busy']:
                    resolved_drafts.add(draft)
                # A queued item still owns its package until it leaves the queue.
                if old:
                    detail, _ = jobs.compatible(batch)
                else:
                    batch, (detail, _) = self.primary.ensure_compatible_batch(track, draft, config, batch)
                if batch['product_id'] != product:
                    raise ValueError('任务包商品与队列不一致。')
                item.update(batch=batch['id'], media=media_identity(detail),
                            expected=dict(copy=progress['copy_revision'], image=detail['draft']['revision']))
                if kind in ('copy', 'rewrite'):
                    item['rounds'].append(dict(kind='copy', fields=list(fields), candidate=candidate, feedback=feedback))
                if kind == 'bundle' and not progress['copy'] and not any(
                        row['adopted_revision'] is None for row in jobs.copies(batch['id'])):
                    item['rounds'].append(dict(kind='copy', fields=list(fields or FIELDS)))
                if kind in ('bundle', 'image', 'redo'):
                    choices = {choice['slot_id']: choice for choice in jobs.choices(batch['id'])}
                    candidates = {image['id']: image for image in jobs.images(batch['id'])}
                    for slot in detail['slots']:
                        if not slot['active']:
                            continue
                        choice = choices.get(slot['id'], {})
                        selected = candidates.get(choice.get('selected_id'))
                        if selected and selected['slot_id'] != slot['id']:
                            selected = None
                        needed = choice.get('redo') or not selected and not slot['adopted_version_id']
                        if kind == 'redo':
                            needed = slot['id'] in slots if slots is not None else choice.get('redo')
                        if needed:
                            item['rounds'].append(dict(kind='image', slot=slot['id'], feedback=choice.get('feedback', ''),
                                                       allow_unconfirmed_copy=kind == 'bundle', redo=kind == 'redo'))
                    if any(request['kind'] == 'image' for request in item['rounds']) and not manual_notes.ENABLED:
                        item['creative'] = image_creative.snapshot(self.library, draft)
                if not item['rounds']:
                    if kind == 'redo':
                        continue
                    item.update(state='skipped', error='当前图片已有候选或已采用。')
                    items.append(item)
                    continue
                if kind == 'image' and not progress['copy']:
                    raise ValueError(COPY_REQUIRED)
                if old:
                    if old['batch'] != item['batch'] or old['expected'] != item['expected']:
                        raise ValueError('排队后图文已变化，请核对后重新提交。')
                    replacements = {request['slot']: request for request in item['rounds']}
                    remaining = old['rounds'][old['done']:]
                    old.update(rounds=old['rounds'][:old['done']] + [
                        {**request, 'feedback': replacements[request['slot']]['feedback']}
                        if request.get('slot') in replacements else request for request in remaining
                    ] + [request for slot, request in replacements.items()
                         if not any(previous.get('slot') == slot for previous in remaining)],
                        seq=old['seq'] if old['priority'] == 0 else item['seq'],
                        priority=0, mode='redo', state='queued', creative=item.get('creative'), error='')
                fingerprint = codex_sessions.profile(json.loads(batch['request']), config)
                entries.append((batch, fingerprint, max(1, progress['total'] if kind == 'copy' else len(item['rounds']))))
            except (ValueError, OSError) as exc:
                if old is not None:
                    if len(records) == 1:
                        raise
                    old.update(state='failed', error=str(exc), requires_resubmit=True)
                    updated_old = True
                    continue
                item.update(state='failed', error=str(exc), requires_resubmit=True)
            items.append(item)
        if not items and not updated_old:
            for draft in resolved_drafts:
                self.release_image_waiters(draft)
            if awaiting_recovery:
                titles = '、'.join(f'「{title}」' for title in awaiting_recovery)
                raise ValueError(f'笔记{titles}有旧图未能自动恢复，请在该篇底部处理。')
            return (0, 0)
        merged = {item['id'] for item in items if item['state'] == 'queued' and item['draft'] in pending}
        if not append:
            submitted = {item['draft'] for item in items}
            history = [item for item in history if item['draft'] not in submitted]
        else:
            submitted = {item['draft'] for item in items if item['state'] == 'queued'}
            history = [item for item in history if item['state'] != 'failed' or item['draft'] not in submitted]
        day = codex_sessions.workday()
        data = dict(day=day, kind=kind, product_id=product, config=config, next_seq=seq,
                    items=history + [item for item in items if item['id'] not in merged])

        def store(c):
            c.execute('BEGIN IMMEDIATE')
            state = codex_sessions.load(c)
            codex_sessions.assign_daily(state, entries, data['day'])
            codex_sessions.save(c, state)
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (KEY, encode(data)))

        self.library.db.submit(store).result()
        self.data = data
        if append:
            # Preserve each worker's association with the entry in the saved queue.
            for worker, (item, lane) in self.active.items():
                self.active[worker] = (next(saved for saved in history if saved['id'] == item['id']), lane)
        for draft in resolved_drafts:
            self.release_image_waiters(draft)
        if not append or not self.paused:
            self.resume()
        else:
            self.changed.emit()
        queued = [item for item in items if item['state'] == 'queued']
        return len(queued), sum(request['kind'] == 'image' for item in queued for request in item['rounds'])

    def advance_saved_round(self, item, rounds):
        identity = item.get('round_id')
        if not identity:
            return
        request = item['rounds'][item['done']]
        saved = next((row for row in rounds if row['id'] == identity and row['kind'] == request['kind']
                      and row['slot_id'] == request.get('slot')), None)
        if not saved:
            return
        if saved['state'] != 'succeeded':
            if request['kind'] != 'image' or not any(
                image['round_id'] == identity and image['slot_id'] == request['slot']
                for image in self.primary.jobs.images(item['batch'])
            ):
                return
        item.pop('round_id')
        item['done'] += 1
        if item['done'] == len(item['rounds']):
            item.update(state='succeeded', error='')

    def reconcile_remaining_rounds(self, item, batch, saved_rounds):
        jobs = self.primary.jobs
        detail, copy = jobs.compatible(batch, allow_empty=True)
        self.advance_saved_round(item, saved_rounds)
        if item['state'] == 'succeeded':
            return
        media = {image['slot']: image for image in media_identity(detail)}
        previous = item.get('media')
        if previous is not None:
            expected_media = {image['slot']: image for image in previous}
            if any(expected_media.get(slot) != image for slot, image in media.items()):
                raise CodexResubmitRequired('当前图片已更换，请核对后重新提交。')
        done = item['done']
        rounds = item['rounds'][done:]
        selected = {choice['slot_id'] for choice in jobs.choices(batch['id'])
                    if choice['selected_id'] and not choice['redo']}
        remaining = [request for request in rounds if request['kind'] != 'image' or
                     (request['slot'] in media and (request.get('redo') or request['slot'] not in selected))]
        expected = item.get('expected', dict(copy=copy['revision']))
        if any(request['kind'] == 'copy' for request in remaining) and expected['copy'] != copy['revision']:
            raise CodexResubmitRequired('排队后图文已变化，请核对后重新提交。')
        if rounds and (not remaining or rounds[0] is not remaining[0]):
            item.pop('round_id', None)
        item.update(rounds=item['rounds'][:done] + remaining, media=list(media.values()),
                    expected={**expected, 'image': detail['draft']['revision']})
        if not remaining:
            item.update(state='succeeded', error='')

    @staticmethod
    def can_retry(item):
        return (item['state'] == 'failed' and not item.get('requires_resubmit')
                and item['error'] != COPY_REQUIRED and bool(item.get('batch'))
                and item['done'] < len(item['rounds']))

    def retry_failed(self, item_ids=None, *, skipped=None):
        skipped = [] if skipped is None else skipped
        selected = set(item_ids) if item_ids is not None else None
        failures = [item for item in reversed(self.items)
                    if item['state'] == 'failed' and (selected is None or item['id'] in selected)]
        if not failures:
            return 0
        config = settings(self.library)
        if self.pending and config != self.data['config']:
            raise ValueError('Codex 设置已变化，请先完成或取消当前队列。')
        product = self.data.get('product_id') if self.pending else None
        jobs = self.primary.jobs
        drafts = {item['draft'] for item in self.items if item['state'] in PENDING}
        primary_draft = self.primary_draft()
        if primary_draft:
            drafts.add(primary_draft)
        retried = 0
        for item in failures:
            if not self.can_retry(item):
                skipped.append('需打开笔记修正后重新提交')
                continue
            if item['draft'] in drafts:
                skipped.append('本篇已有待处理请求')
                continue
            if product and item['product_id'] != product:
                skipped.append('与本次重试商品不同')
                continue
            try:
                batch = jobs.batch(item['batch'])
                rounds = jobs.rounds(batch['id'])
                self.reconcile_remaining_rounds(item, batch, rounds)
                if item['state'] == 'succeeded':
                    skipped.append('原轮次已完成')
                    continue
                started_images = any(row['kind'] == 'image' for row in rounds)
                continuing_images = any(entry['kind'] == 'image' for entry in item['rounds'][:item['done']])
                if any(entry['kind'] == 'image' and not entry.get('allow_unconfirmed_copy')
                       and not (entry.get('redo') and started_images)
                       for entry in item['rounds'][item['done']:]) and not continuing_images and not ContentProgress(
                           self.library).state(item['track'], item['draft'])['copy']:
                    raise CodexResubmitRequired('请先审核确认当前文案，再提交图片。')
                item.update(state='queued', error='')
                product = item['product_id']
                drafts.add(item['draft'])
                retried += 1
            except (ValueError, OSError) as exc:
                item['error'] = str(exc)
                if isinstance(exc, CodexResubmitRequired):
                    item['requires_resubmit'] = True
                skipped.append(item['error'])
        if retried:
            self.data.update(config=config, product_id=product)
            self.reassign_unbound()
            self.resume()
        else:
            self.save()
            self.changed.emit()
        return retried

    def resume(self):
        if codex_sessions.workday() != self.data.get('day'):
            self.reassign_unbound()
            self.data['day'] = codex_sessions.workday()
        for item in self.items:
            if item['state'] == 'waiting':
                item.update(state='queued', error='')
                item.pop('blocker_draft', None)
                item.pop('blocker_track', None)
        self.enabled = True
        self.paused = False
        self.save()
        self.changed.emit()
        self.timer.start(0)

    def reassign_unbound(self):
        jobs = self.primary.jobs
        entries = []
        for item in self.items:
            if item['state'] not in ('queued', 'waiting'):
                continue
            try:
                batch = jobs.batch(item['batch'])
            except ValueError as exc:
                item.update(state='failed', error=str(exc), requires_resubmit=True)
                continue
            fingerprint = codex_sessions.profile(json.loads(batch['request']), self.data['config'])
            entries.append((batch, fingerprint, max(1, len(item['rounds']) - item['done'])))

        def assign(c):
            state = codex_sessions.load(c)
            codex_sessions.assign_daily(state, entries, codex_sessions.workday())
            codex_sessions.save(c, state)

        self.library.db.submit(assign).result()

    def pause(self):
        self.waiting_for_recovery = False
        self.enabled = False
        self.paused = True
        self.timer.stop()
        self.changed.emit()

    def cancel_pending(self):
        self.pause()
        cancelled = []
        for item in self.items:
            if item['state'] in ('queued', 'waiting'):
                item.update(state='cancelled', error='已取消等待中的请求。')
                cancelled.append(item.get('batch'))

        self.save_cancellations(self.data, cancelled)
        self.changed.emit()

    def save_cancellations(self, data, batches):
        def store(c):
            c.execute('BEGIN IMMEDIATE')
            codex_sessions.release_unused(c, batches)
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (KEY, encode(data)))

        self.library.db.submit(store).result()

    def cancel_item(self, item_id):
        for item in self.items:
            if item['id'] == item_id and item['state'] in ('queued', 'waiting'):
                cancelled = dict(item, state='cancelled', error='已取消等待中的请求。')
                data = dict(self.data, items=[cancelled if entry is item else entry for entry in self.items])
                self.save_cancellations(data, [item.get('batch')])
                item.update(cancelled)
                if not self.running and not any(entry['state'] == 'queued' for entry in self.items):
                    self.enabled = False
                    self.paused = self.pending
                    self.timer.stop()
                self.changed.emit()
                break

    def clear_completed(self):
        self.data['items'] = [item for item in self.items if item['state'] in PENDING | {'failed'}]
        self.save()
        self.changed.emit()

    def dismiss_item(self, item_id):
        remaining = [item for item in self.items if item['id'] != item_id or item['state'] not in DISMISSIBLE]
        if len(remaining) == len(self.items):
            return False
        data = dict(self.data, items=remaining)
        self.library.db.set(KEY, encode(data))
        self.data = data
        self.changed.emit()
        return True

    def release_image_waiters(self, draft):
        waiting = [item for item in self.items if item['state'] == 'waiting' and item.get('blocker_draft') == draft]
        if not waiting:
            return
        for item in waiting:
            item.update(state='queued', error='')
            item.pop('blocker_draft', None)
            item.pop('blocker_track', None)
        if self.waiting_for_recovery:
            self.enabled = True
            self.paused = self.waiting_for_recovery = False
        self.save()
        self.changed.emit()
        self.wake_after_primary()

    def recover_batch(self, worker, batch):
        outcome = worker.auto_recover_pending(batch['id'])
        if outcome['recovered']:
            self.images_recovered.emit(batch['id'], outcome['recovered'])
        if not outcome['pending'] and not outcome['busy']:
            self.release_image_waiters(batch['draft_id'])
        return outcome

    def blocked_handoff(self, worker, batch):
        related = self.library.query("""SELECT id,draft_id,track_id FROM codex_batches
                                      WHERE active=1 AND session_id=? AND id!=? ORDER BY rowid""",
                                     (batch['session_id'], batch['id']))
        for row in [batch, *related]:
            outcome = self.recover_batch(worker, row)
            if outcome['busy']:
                return row, None
            if outcome['pending']:
                return row, outcome['reason']
        return None

    def dispatch(self):
        if not self.enabled or self.primary_busy:
            return
        jobs = self.primary.jobs
        occupied = {lane for _, lane in self.active.values()}
        for worker in self.workers:
            if worker in self.active or self.reference_draft:
                continue
            for item in sorted(self.items, key=lambda entry: (entry['priority'], entry['seq'])):
                if item['state'] != 'queued':
                    continue
                try:
                    batch = jobs.batch(item['batch'])
                    lane = jobs.db.submit(lambda c: codex_sessions.lane_key(c, batch)).result()
                    if lane in occupied:
                        continue
                    worker.override = self.primary.override
                    worker.generated_root = self.primary.generated_root
                    resolved=dict(batch)
                    resolved['session_id'] = batch['session_id'] or jobs.shared_session(batch['id']).get('session_id')
                    blocked = self.blocked_handoff(worker, resolved)
                    if blocked:
                        blocker, reason = blocked
                        if reason is None:
                            self.timer.start(1000)
                            continue
                        track, draft = blocker['track_id'], blocker['draft_id']
                        note = next(iter(jobs.production.list_drafts(track, draft_ids=[draft])), {})
                        title = note.get('copy_title') or note.get('name') or draft
                        item.update(blocker_draft=draft, blocker_track=track)
                        raise codex_sessions.SessionDeferred(
                            '有旧图未能自动恢复：'+reason if draft == item['draft'] else
                            f'同会话另一篇「{title}」有旧图异常，处理后继续。')
                    saved_rounds = jobs.rounds(batch['id']) if item.get('round_id') else []
                    self.reconcile_remaining_rounds(item, batch, saved_rounds)
                    if item['state'] == 'succeeded':
                        continue
                    request = dict(item['rounds'][item['done']])
                    kind = request.pop('kind')
                    if kind == 'image' and any(entry['kind'] == 'image' for entry in item['rounds'][:item['done']]):
                        request['allow_unconfirmed_copy'] = True
                    expected = {**item['expected'], 'redo': True} if request.pop('redo', False) else item['expected']
                    item['state'] = 'running'
                    self.save()
                    self.active[worker] = (item, lane)
                    worker.start(batch['id'], kind, parallel=True, daily_day=self.data['day'],
                                 expected=expected, expected_config=self.data['config'],
                                 creative=item.get('creative'), **request)
                    if worker.record and worker.record['kind'] == kind:
                        item['round_id'] = worker.record['id']
                except codex_sessions.SessionDeferred as exc:
                    self.active.pop(worker, None)
                    item.update(state='waiting', error=str(exc))
                    continue
                except Exception as exc:
                    self.active.pop(worker, None)
                    item.update(state='failed', error=str(exc))
                    if isinstance(exc, CodexResubmitRequired):
                        item['requires_resubmit'] = True
                    continue
                if worker in self.active:
                    occupied.add(lane)
                break
        if not self.running and not any(item['state'] == 'queued' for item in self.items):
            self.waiting_for_recovery = self.enabled and any(i.get("blocker_draft") and i["state"] == "waiting" for i in self.items)
            self.enabled = False
            self.paused = self.pending
        self.save()
        self.changed.emit()

    def completed(self, worker, result):
        self._tick_marks.pop(worker, None)
        pair = self.active.pop(worker, None)
        if pair is None:
            return
        item, _ = pair
        request = item['rounds'][item['done']]
        if result['state'] == 'succeeded':
            item.pop('round_id', None)
            item['done'] += 1
            item['state'] = 'succeeded' if item['done'] == len(item['rounds']) else 'queued'
        else:
            item.update(state='failed', error=result.get('error', '本轮未完成，请核对后手动重试。'))
        if not self.running and not any(item['state'] == 'queued' for item in self.items):
            self.waiting_for_recovery = self.enabled and any(i.get("blocker_draft") and i["state"] == "waiting" for i in self.items)
            self.enabled = False
            self.paused = self.pending
        self.save()
        if not self.closing:
            if result['state'] == 'succeeded':
                if request['kind'] == 'copy':
                    self.copy_ready.emit(item['batch'])
                else:
                    self.image_ready.emit(item['batch'], request['slot'])
            self.changed.emit()
            if self.enabled:
                self.timer.start(0)

    def shutdown(self):
        self.closing = True
        self.enabled = False
        self.timer.stop()
        self._tick_marks.clear()
        for worker in self.workers:
            worker.shutdown()
