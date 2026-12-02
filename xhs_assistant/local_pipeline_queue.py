"""Run the approved local production steps one note at a time."""
from concurrent.futures import ThreadPoolExecutor
import json
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from .content_progress import ContentProgress
from .image_processing import ImageProcessing
from .library import encode
from .note_android_live import DEFAULT_MOTION, MOTIONS, NoteAndroidLive
from .photo_location import default_anchor, note_anchor, pin_live_anchor
from .production import Production
from .review import Review


KEY = 'local_postprocess_queue_v1'
LIVE_MOTION_PREFERENCE = 'local_live_motion'
STAGES = ('cleaning', 'live_generating', 'confirming')
RUNNING = set(STAGES)
PENDING = RUNNING | {'needs_location', 'queued', 'waiting'}
DISMISSIBLE = {'failed', 'stale', 'needs_location'}


class StaleDraft(ValueError):
    pass


def preferred_live_motion(library):
    motion = library.db.get(LIVE_MOTION_PREFERENCE)
    return motion if motion in MOTIONS else DEFAULT_MOTION


class LocalPipelineQueue(QObject):
    changed = Signal()
    draft_completed = Signal(str)
    _stage = Signal(str, dict)
    _finished = Signal(str, object)

    def __init__(self, library, engine, parent=None, *, manual_busy=lambda: False):
        super().__init__(parent)
        self.library = library
        self.engine = engine
        self.manual_busy = manual_busy
        self.progress = ContentProgress(library)
        self.items = json.loads(library.db.get(KEY, '{"items":[]}'))['items']
        self.future = None
        self.active_execution = None
        self.closing = False
        self.dispatch_suspended = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='local-postprocess')
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.dispatch)
        self._stage.connect(self._advance, Qt.QueuedConnection)
        self._finished.connect(self._complete, Qt.QueuedConnection)
        for item in self.items:
            if item['state'] in RUNNING | {'running'}:
                item.update(state='waiting', error='上次处理已中断，请手动继续。')
        self.paused = any(item['state'] in ('queued', 'waiting') for item in self.items)
        if self.items and not self.resume_after_default_location():
            self.save()

    @property
    def running(self):
        return self.future is not None

    @property
    def pending(self):
        return self.running or any(item['state'] in PENDING for item in self.items)

    def state_for(self, draft_id):
        return next((item.copy() for item in reversed(self.items) if item['draft'] == draft_id), None)

    def save(self):
        self.library.db.set(KEY, encode({'items': self.items}))

    def snapshot(self, draft, state):
        return {'copy_revision': state['copy_revision'], 'manual_image_revision': self.library.db.submit(
            lambda c: ImageProcessing.guard(c, draft)['manual']).result()}

    def enqueue(self, track, draft, title, *, approve=None):
        old = self.state_for(draft)
        if old and old['state'] in PENDING:
            if approve is None:
                return old['id']
            if old['state'] in RUNNING:
                raise ValueError('本篇正在后处理，请等待当前项结束后重新审核。')
        item = dict(id=uuid4().hex, track=track, draft=draft, title=title, state='queued',
                    stage='', address='', error='')
        entries = [entry for entry in self.items if entry['draft'] != draft] + [item]

        def persist(c):
            from .content_audits import require
            copy = c.execute('''SELECT x.revision,x.title FROM copy_drafts x JOIN drafts d ON d.id=x.draft_id
                WHERE d.id=? AND d.track_id=?''', (draft, track)).fetchone()
            if not copy:
                raise ValueError('任务不属于当前赛道。')
            require(c, draft, self.library.root)
            item['expected'] = dict(copy_revision=copy[0], manual_image_revision=ImageProcessing.guard(c, draft)['manual'])
            item['title'] = copy[1] if approve is not None else title
            anchor = note_anchor(self.library, draft, c)
            item['address'] = anchor['address'] if anchor else ''
            c.execute('INSERT OR REPLACE INTO app_meta (key,value) VALUES (?,?)', (KEY, encode({'items': entries})))

        with self.library.lock:
            if approve is None:
                self.library.db.submit(persist).result()
            else:
                approve(persist)
        self.items[:] = entries
        self.changed.emit()
        self.dispatch_later()
        return item['id']

    def dispatch_later(self):
        if not self.paused and not self.closing and not self.dispatch_suspended:
            self.timer.start(0)

    def suspend_dispatch(self):
        if self.running or self.closing or self.dispatch_suspended:
            return False
        self.dispatch_suspended = True
        self.timer.stop()
        return True

    def restore_dispatch(self):
        self.dispatch_suspended = False
        if any(item['state'] == 'queued' for item in self.items):
            self.dispatch_later()

    def pause(self):
        self.paused = True
        self.timer.stop()
        self.changed.emit()

    def stop_after_current(self):
        self.pause()

    def resume(self):
        for item in self.items:
            if item['state'] == 'waiting':
                item.update(state='queued', error='')
        self.paused = False
        self.save()
        self.changed.emit()
        self.dispatch_later()

    @staticmethod
    def can_retry(item):
        return item['state'] == 'failed'

    def retry_failed(self, item_ids=None, *, skipped=None):
        skipped = [] if skipped is None else skipped
        chosen = set(item_ids) if item_ids is not None else None
        count = 0
        changed = False
        for item in self.items:
            if chosen is not None and item['id'] not in chosen:
                continue
            if item['state'] == 'stale':
                skipped.append(item['error'])
            if not self.can_retry(item):
                continue
            try:
                self._checked(item)
            except StaleDraft as exc:
                item.update(state='stale', error=str(exc))
                skipped.append(str(exc))
                changed = True
                continue
            item.update(state='queued', error='')
            count += 1
        if count:
            self.resume()
        elif changed:
            self.save()
            self.changed.emit()
        return count

    def resume_after_location(self, draft_id):
        for item in self.items:
            if item['draft'] == draft_id and item['state'] == 'needs_location':
                anchor = note_anchor(self.library, draft_id)
                if anchor is None and default_anchor(self.library) is None:
                    return False
                self._update(item, dict(state='queued', address=anchor['address'] if anchor else '', error=''))
                self.dispatch_later()
                return True
        return False

    def resume_after_default_location(self):
        waiting = [item for item in self.items if item['state'] == 'needs_location']
        if not waiting or default_anchor(self.library) is None:
            return False
        for item in waiting:
            item.update(state='queued', error='')
        self.save()
        self.changed.emit()
        self.dispatch_later()
        return True

    def clear_completed(self):
        self.items[:] = [item for item in self.items if item['state'] not in ('succeeded', 'cancelled', 'skipped')]
        self.save()
        self.changed.emit()

    def dismiss_item(self, item_id):
        remaining = [item for item in self.items if item['id'] != item_id or item['state'] not in DISMISSIBLE]
        if len(remaining) == len(self.items):
            return False
        self.library.db.set(KEY, encode({'items': remaining}))
        self.items[:] = remaining
        self.changed.emit()
        return True

    def dispatch(self):
        if self.paused or self.closing or self.dispatch_suspended or self.running:
            return
        item = next((item for item in self.items if item['state'] == 'queued'), None)
        if item is None:
            return
        if self.manual_busy():
            self.timer.start(150)
            return
        execution = uuid4().hex
        self.future = self.pool.submit(self._process, item.copy(), execution)
        self.active_execution = (execution, item)
        self._update(item, {'state': 'cleaning', 'stage': 'cleaning', 'error': ''})
        self.future.add_done_callback(lambda future: self._finished.emit(execution, future))

    @Slot(str, dict)
    def _advance(self, execution, values):
        if not self.active_execution or self.active_execution[0] != execution:
            return
        item = self.active_execution[1]
        if STAGES.index(values['state']) > STAGES.index(item['state']):
            self._update(item, values)

    def _update(self, item, values):
        item.update(values)
        self.save()
        self.changed.emit()

    @Slot(str, object)
    def _complete(self, execution, future):
        if self.closing or future is not self.future or not self.active_execution or self.active_execution[0] != execution:
            return
        item = self.active_execution[1]
        self.future = None
        self.active_execution = None
        try:
            result = future.result()
        except StaleDraft as exc:
            result = dict(state='stale', error=str(exc))
        except Exception as exc:
            result = dict(state='failed', error=str(exc))
        if result['state'] == 'needs_location' and (
                note_anchor(self.library, item['draft']) or default_anchor(self.library)):
            result.update(state='queued', error='')
        self._update(item, result)
        if result['state'] == 'succeeded':
            self.draft_completed.emit(item['draft'])
        self.dispatch_later()

    def _checked(self, item):
        track, draft = item['track'], item['draft']
        if not self.library.query('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (draft, track)):
            raise StaleDraft('笔记已不存在。')
        state = self.progress.state(track, draft)
        if (not state['copy'] or not state['images']
                or self.snapshot(draft, state) != item['expected']):
            raise StaleDraft('图文已变化，请重新审核后提交。')
        return state

    def _process(self, item, execution):
        track, draft = item['track'], item['draft']
        cleaner = ImageProcessing(self.library, runner=self.engine)
        with self.engine.lock:
            with self.library.lock:
                state = self._checked(item)
                self.progress.require_reviewed(track, draft)
                result = None
                if not state['clean']:
                    config = cleaner.settings()
                    result = cleaner.submit_confirmed(track, draft, state['image_revision'], config)
            if result and result['jobs']:
                self.engine.prepare()
                cleaner.run(result['jobs'], config)
        with self.library.lock:
            state = self._checked(item)
            if not state['clean']:
                error = next((job['message'] for job in cleaner.jobs(track, draft)
                              if job['state'] == 'failed'), '当前图片未全部完成去暗水印。')
                raise ValueError(error)
            anchor = pin_live_anchor(self.library, track, draft)
            if anchor is None:
                return dict(state='needs_location', stage='live_generating', error='请在任务编排顶部设置 Live 生成地址。')
            motion = preferred_live_motion(self.library)
        self._stage.emit(execution, dict(state='live_generating', stage='live_generating',
                                          address=anchor['address']))
        try:
            NoteAndroidLive(self.library, draft).generate(track, motion, lambda *_: None)
        except Exception:
            with self.library.lock:
                self._checked(item)
            raise
        self._stage.emit(execution, dict(state='confirming', stage='confirming'))
        with self.library.lock:
            after = self._checked(item)
            if after['image_revision'] != state['image_revision'] or note_anchor(self.library, draft) != anchor:
                raise StaleDraft('图片或拍摄地址已变化，请重新核对。')
            self.progress.require_clean(track, draft)
            detail = Production(self.library).detail(track, draft)
            Review(self.library).finish(track, draft, detail['draft']['revision'], after['copy_revision'],
                                        dict(detail['product']), live_motion=motion)
        return dict(state='succeeded', error='')

    def shutdown(self):
        if self.running:
            raise RuntimeError('本地后处理仍在执行。')
        self.closing = True
        self.timer.stop()
        self.pool.shutdown(wait=False)
