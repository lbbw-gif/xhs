"""Persistent, user-started Codex stages. One active request per conversation."""
import json

from PySide6.QtCore import QObject, QTimer, Signal

from . import codex_sessions, image_creative, manual_notes
from .codex_runtime import CodexRuntime, settings
from .content_progress import ContentProgress
from .copywriting import FIELDS
from .library import encode


KEY = 'codex_production_queue_v1'
PENDING = {'queued', 'waiting', 'running'}


class CodexQueue(QObject):
    changed = Signal()
    copy_ready = Signal(str)

    def __init__(self, primary, parent):
        super().__init__(parent)
        self.primary = primary
        self.library = primary.jobs.library
        self.data = json.loads(self.library.db.get(KEY, '{}'))
        self.enabled = False
        self.closing = False
        self.active = {}
        self.workers = [CodexRuntime(self.library, self) for _ in range(2)]
        for worker in self.workers:
            worker.completed.connect(lambda result, runner=worker: self.completed(runner, result))
            worker.reference_ready.connect(self.resume_after_reference)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.dispatch)
        interrupted = [item for item in self.items if item['state'] == 'running']
        for item in interrupted:
            item.update(state='failed', error='上次执行中断，请先检查是否已有候选，再手动提交。')
        if interrupted:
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
    def reference_draft(self):
        return next((item['draft'] for worker, (item, _) in self.active.items()
                     if worker.record and worker.record['kind']=='reference'), None)

    def resume_after_reference(self):
        if self.enabled and not self.closing:
            self.timer.start(0)

    def holds(self, draft):
        return any(item['draft'] == draft and item['state'] in ('queued', 'running') for item in self.items)

    def save(self):
        self.library.db.set(KEY, encode(self.data))

    def submit(self, records, kind, fields):
        if self.pending:
            raise ValueError('请先完成或取消已有批量队列。')
        if not records or len({r['product_id'] for r in records}) != 1:
            raise ValueError('请勾选同一商品的笔记。')
        if kind == 'copy' and (not fields or any(field not in FIELDS for field in fields)):
            raise ValueError('请先选择要改写的文案字段。')
        jobs = self.primary.jobs
        config = settings(self.library)
        items, entries = [], []
        for record in records:
            draft = record['id']
            track = record['track_id']
            item = dict(draft=draft, track=track, title=record.get('copy_title') or record.get('name') or draft,
                        state='queued', done=0, rounds=[], error='')
            items.append(item)
            try:
                progress = ContentProgress(self.library).state(track, draft)
                if kind == 'image' and not progress['copy']:
                    raise ValueError('请先逐篇审核并确认当前文案。')
                batch = jobs.latest(draft) or jobs.prepare(track, draft, config)
                detail, _ = jobs.compatible(batch)
                item.update(batch=batch['id'], expected=dict(copy=progress['copy_revision'], image=progress['image_revision']))
                if kind == 'copy':
                    item['rounds'] = [dict(fields=fields)]
                else:
                    choices = {choice['slot_id']: choice for choice in jobs.choices(batch['id'])}
                    candidates = {image['id']: image for image in jobs.images(batch['id'])}
                    for slot in detail['slots']:
                        if not slot['active']:
                            continue
                        choice = choices.get(slot['id'], {})
                        selected = candidates.get(choice.get('selected_id'))
                        if selected and selected['slot_id'] != slot['id']:
                            selected = None
                        if choice.get('redo') or not selected and not slot['adopted_version_id']:
                            item['rounds'].append(dict(slot=slot['id'], feedback=choice.get('feedback', '')))
                    if item['rounds'] and not manual_notes.ENABLED:
                        item['creative'] = image_creative.snapshot(self.library, draft)
                if not item['rounds']:
                    item.update(state='skipped', error='当前图片已有候选或已采用。')
                    continue
                fingerprint = codex_sessions.profile(json.loads(batch['request']), config)
                entries.append((batch, fingerprint, max(1, progress['total'] if kind == 'copy' else len(item['rounds']))))
            except (ValueError, OSError) as exc:
                item.update(state='failed', error=str(exc))
        data = dict(day=codex_sessions.workday(), kind=kind, config=config, items=items)

        def store(c):
            c.execute('BEGIN IMMEDIATE')
            state = codex_sessions.load(c)
            codex_sessions.assign_daily(state, entries, data['day'])
            codex_sessions.save(c, state)
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (KEY, encode(data)))

        self.library.db.submit(store).result()
        self.data = data
        self.resume()

    def resume(self):
        if self.primary.running:
            raise ValueError('请先等单篇 Codex 请求结束。')
        if codex_sessions.workday() != self.data.get('day'):
            self.reassign_unbound()
        for item in self.items:
            if item['state'] == 'waiting':
                item.update(state='queued', error='')
        self.enabled = True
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
                item.update(state='failed', error=str(exc))
                continue
            fingerprint = codex_sessions.profile(json.loads(batch['request']), self.data['config'])
            entries.append((batch, fingerprint, max(1, len(item['rounds']) - item['done'])))

        def assign(c):
            state = codex_sessions.load(c)
            codex_sessions.assign_daily(state, entries, codex_sessions.workday())
            codex_sessions.save(c, state)

        self.library.db.submit(assign).result()

    def pause(self):
        self.enabled = False
        self.timer.stop()
        self.changed.emit()

    def cancel_pending(self):
        self.pause()
        cancelled = []
        for item in self.items:
            if item['state'] in ('queued', 'waiting'):
                item.update(state='cancelled', error='已取消等待中的请求。')
                cancelled.append(item['batch'])

        def store(c):
            c.execute('BEGIN IMMEDIATE')
            codex_sessions.release_unused(c, cancelled)
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (KEY, encode(self.data)))

        self.library.db.submit(store).result()
        self.changed.emit()

    def blocked_handoff(self, worker, batch):
        if not batch['session_id']:
            return None
        related = self.library.query("""SELECT id,draft_id FROM codex_batches
                                      WHERE active=1 AND session_id=? AND id!=?
                                      AND state IN ('failed','interrupted','needs_input','stopped')""",
                                     (batch['session_id'], batch['id']))
        return next((row['draft_id'] for row in related if worker.pending_handoff(row['id'])), None)

    def dispatch(self):
        if not self.enabled or self.primary.running:
            return
        jobs = self.primary.jobs
        occupied = {lane for _, lane in self.active.values()}
        for worker in self.workers:
            if worker in self.active or self.reference_draft:
                continue
            for item in self.items:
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
                    if self.blocked_handoff(worker, resolved) or worker.pending_handoff(batch['id']):
                        raise codex_sessions.SessionDeferred('会话有图片待接收，请在对应笔记恢复已有图片，再继续队列。')
                    request = item['rounds'][item['done']]
                    item['state'] = 'running'
                    self.save()
                    self.active[worker] = (item, lane)
                    worker.start(batch['id'], self.data['kind'], parallel=True, daily_day=self.data['day'],
                                 expected=item['expected'], expected_config=self.data['config'],
                                 creative=item.get('creative'), **request)
                except codex_sessions.SessionDeferred as exc:
                    self.active.pop(worker, None)
                    item.update(state='waiting', error=str(exc))
                    continue
                except Exception as exc:
                    self.active.pop(worker, None)
                    item.update(state='failed', error=str(exc))
                    continue
                if worker in self.active:
                    occupied.add(lane)
                break
        if not self.running and not any(item['state'] == 'queued' for item in self.items):
            self.enabled = False
        self.save()
        self.changed.emit()

    def completed(self, worker, result):
        pair = self.active.pop(worker, None)
        if pair is None:
            return
        item, _ = pair
        if result['state'] == 'succeeded':
            item['done'] += 1
            item['state'] = 'succeeded' if item['done'] == len(item['rounds']) else 'queued'
        else:
            item.update(state='failed', error=result.get('error', '本轮未完成，请核对后手动重试。'))
            if result.get('reference_failed'):
                for pending in self.items:
                    if pending['state'] == 'queued':
                        pending.update(state='failed', error=item['error'])
        if not self.running and not any(item['state'] == 'queued' for item in self.items):
            self.enabled = False
        self.save()
        if not self.closing:
            if result['state'] == 'succeeded' and self.data['kind'] == 'copy':
                self.copy_ready.emit(item['batch'])
            self.changed.emit()
            if self.enabled:
                self.timer.start(0)

    def shutdown(self):
        self.closing = True
        self.enabled = False
        self.timer.stop()
        for worker in self.workers:
            worker.shutdown()
