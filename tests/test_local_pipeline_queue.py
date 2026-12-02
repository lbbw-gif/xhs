from dataclasses import asdict
import json
from threading import Event, RLock

import pytest

from content_fixtures import reviewed
from test_codex_queue import pump
from test_image_processing import scene, success_runner
from test_note_android_live import render_stub
from test_production_ui import APP
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.image_processing import ImageProcessing
from xhs_assistant.local_pipeline_queue import KEY, LocalPipelineQueue
from xhs_assistant.note_android_live import NoteAndroidLive
from xhs_assistant.photo_location import PhotoLocation, note_anchor, save_anchor, save_default_anchor
from xhs_assistant.review import Review


ANCHOR = PhotoLocation(120.16, 30.26, '浙江省杭州市')


class OfflineCleaner:
    def __init__(self):
        self.lock = RLock()
        self.calls = []

    def prepare(self):
        pass

    def __call__(self, executable, requests, directory, event, **options):
        self.calls.append(len(requests))
        success_runner(executable, requests, directory, event, **options)


@pytest.fixture
def offline_live(render_stub, monkeypatch):
    monkeypatch.setattr('xhs_assistant.note_android_live.read_config', lambda: {'web_key': 'offline'})
    monkeypatch.setattr('xhs_assistant.note_android_live.locate_image', lambda *args: ANCHOR)
    calls = []

    def render(service, row, staged, name, options, *tools, location):
        calls.append(service.key)
        render_stub(service, row, staged, name, options, *tools)

    monkeypatch.setattr(NoteAndroidLive, '_render', render)
    return calls


@pytest.fixture
def local_setup(scene, offline_live):
    _, library, production, processing, track, draft, settings = scene
    processing.save_settings(settings)
    reviewed(library, track, draft)
    cleaner = OfflineCleaner()
    queue = LocalPipelineQueue(library, cleaner)
    yield library, production, track, draft, cleaner, queue
    pump(lambda: not queue.running)
    queue.shutdown()


def extra_note(library, production, track):
    product = production.list_drafts(track)[0]['product_id']
    draft, = production.create_plan(production.preview(track, product, 'boost', None, 1))
    reviewed(library, track, draft)
    return draft


def test_clear_completed_keeps_stale_items(local_setup):
    *_, queue = local_setup
    queue.items.extend([{'state':'succeeded'}, {'state':'stale'}, {'state':'failed'}])
    queue.clear_completed()
    assert [item['state'] for item in queue.items] == ['stale','failed']


def test_local_queue_runs_clean_live_confirm_automatically_with_default_anchor(local_setup, offline_live):
    library, production, track, draft, cleaner, queue = local_setup
    save_default_anchor(library, ANCHOR)
    completed = []
    queue.draft_completed.connect(completed.append)
    queue.enqueue(track, draft, '已审核')
    pump(lambda: queue.state_for(draft)['state'] == 'succeeded')
    assert cleaner.calls == [1] and offline_live == [draft]
    assert note_anchor(library, draft) == asdict(ANCHOR)
    assert completed == [draft]
    assert [item['draft_id'] for item in Review(library).available(track)] == [draft]
    assert next(row for row in production.list_drafts(track) if row['id'] == draft)['task_category'] == '待发布'


def test_local_queue_pauses_on_missing_anchor_without_blocking_other_notes(local_setup, offline_live):
    library, production, track, draft, cleaner, queue = local_setup
    other = extra_note(library, production, track)
    save_anchor(library, track, other, ANCHOR)
    queue.enqueue(track, draft, '待选地址')
    queue.enqueue(track, other, '已有地址')
    pump(lambda: queue.state_for(other)['state'] == 'succeeded')
    assert queue.state_for(draft)['state'] == 'needs_location'
    assert offline_live == [other]
    save_anchor(library, track, draft, ANCHOR)
    assert queue.resume_after_location(draft)
    pump(lambda: queue.state_for(draft)['state'] == 'succeeded')
    assert offline_live == [other, draft] and cleaner.calls == [1, 1]


@pytest.mark.parametrize('use_default', [False, True])
def test_restarting_with_only_missing_location_dispatches_after_setting_an_address(local_setup, offline_live, use_default):
    library, _, track, draft, cleaner, original = local_setup
    original.enqueue(track, draft, '等待拍摄地址')
    pump(lambda: original.state_for(draft)['state'] == 'needs_location')
    original.shutdown()
    queue = LocalPipelineQueue(library, cleaner)
    try:
        assert not queue.paused and queue.state_for(draft)['state'] == 'needs_location'
        if use_default:
            save_default_anchor(library, ANCHOR)
            assert queue.resume_after_default_location()
        else:
            save_anchor(library, track, draft, ANCHOR)
            assert queue.resume_after_location(draft)
        pump(lambda: queue.state_for(draft)['state'] == 'succeeded')
        assert offline_live == [draft] and cleaner.calls == [1]
    finally:
        pump(lambda: not queue.running)
        queue.shutdown()


def test_dismissing_local_items_persists_only_queue_removal(local_setup):
    library, _, track, draft, _, queue = local_setup
    queue.pause()
    key = queue.enqueue(track, draft, '已审核')
    assert not queue.dismiss_item(key)
    for state in ('failed', 'stale', 'needs_location'):
        item = dict(id=state, track=track, draft='deleted-note', state=state)
        queue.items.append(item)
        queue.save()
        assert queue.dismiss_item(state)
        assert [entry['id'] for entry in json.loads(library.db.get(KEY))['items']] == [key]
    state = ContentProgress(library).state(track, draft)
    assert state['copy'] and state['images']


def test_cleaner_can_read_failure_when_second_check_is_no_longer_clean(local_setup, monkeypatch):
    _, _, track, draft, _, queue = local_setup
    checks = iter([dict(clean=True), dict(clean=False)])
    monkeypatch.setattr(queue, '_checked', lambda _: next(checks))
    monkeypatch.setattr(ImageProcessing, 'jobs', lambda *_: [dict(state='failed', message='模拟去暗水印失败')])
    with pytest.raises(ValueError, match='模拟去暗水印失败'):
        queue._process(dict(track=track, draft=draft), 'offline')


@pytest.mark.parametrize('paused', [False, True])
def test_setting_default_releases_all_waiting_notes_and_preserves_pause(local_setup, offline_live, paused):
    library, production, track, draft, cleaner, queue = local_setup
    other = extra_note(library, production, track)
    queue.enqueue(track, draft, '第一篇')
    queue.enqueue(track, other, '第二篇')
    pump(lambda: all(queue.state_for(key)['state'] == 'needs_location' for key in (draft, other)))
    assert cleaner.calls == [1, 1] and not offline_live
    if paused:
        queue.pause()
    save_default_anchor(library, ANCHOR)
    queue.resume_after_default_location()
    if paused:
        APP.processEvents()
        assert queue.paused and all(queue.state_for(key)['state'] == 'queued' for key in (draft, other))
        assert not offline_live
        queue.resume()
    pump(lambda: all(queue.state_for(key)['state'] == 'succeeded' for key in (draft, other)))
    assert cleaner.calls == [1, 1] and offline_live == [draft, other]
    assert all(note_anchor(library, key) == asdict(ANCHOR) for key in (draft, other))


def test_changing_default_only_affects_notes_that_have_not_started_live(local_setup, monkeypatch):
    library, production, track, draft, _, queue = local_setup
    second = extra_note(library, production, track)
    third = extra_note(library, production, track)
    override = PhotoLocation(122, 32, '单篇地址')
    next_address = PhotoLocation(121, 31, '下一批地址')
    save_anchor(library, track, third, override)
    save_default_anchor(library, ANCHOR)
    entered, released = Event(), Event()
    generate = NoteAndroidLive.generate

    def hold_first(service, *args):
        if service.key == draft:
            entered.set()
            if not released.wait(5):
                raise ValueError('测试生成等待超时')
        return generate(service, *args)

    monkeypatch.setattr(NoteAndroidLive, 'generate', hold_first)
    for key in (draft, second, third):
        queue.enqueue(track, key, '待成稿')
    try:
        pump(entered.is_set)
        assert note_anchor(library, draft) == asdict(ANCHOR)
        assert note_anchor(library, second) is None
        save_default_anchor(library, next_address)
    finally:
        released.set()

    pump(lambda: all(queue.state_for(key)['state'] == 'succeeded' for key in (draft, second, third)))
    for key, address in ((draft, ANCHOR), (second, next_address), (third, override)):
        assert note_anchor(library, key) == asdict(address)
        assert NoteAndroidLive(library, key).saved_batch()['signature']['location'] == asdict(address)


def test_local_queue_skips_stale_draft_if_edited_after_enqueue(local_setup, offline_live):
    library, _, track, draft, cleaner, queue = local_setup
    queue.pause()
    queue.enqueue(track, draft, '待处理')
    copy = Copywriting(library)
    current = copy.get(track, draft)['current']
    copy.save(track, draft, current['revision'], dict(title='审核后编辑', body='变化正文', topics=''))
    queue.resume()
    pump(lambda: queue.state_for(draft)['state'] == 'stale')
    assert not cleaner.calls and not offline_live
    assert copy.get(track, draft)['current']['title'] == '审核后编辑'
    assert not ContentProgress(library).state(track, draft)['review']


def test_interrupted_local_item_waits_for_explicit_resume_and_manual_engine(local_setup, offline_live):
    library, _, track, draft, cleaner, queue = local_setup
    save_anchor(library, track, draft, ANCHOR)
    queue.pause()
    queue.enqueue(track, draft, '未完成笔记')
    queue.items[0]['state'] = 'cleaning'
    queue.save()
    queue.shutdown()
    manual_busy = True
    queue = LocalPipelineQueue(library, cleaner, manual_busy=lambda: manual_busy)
    try:
        APP.processEvents()
        assert queue.state_for(draft)['state'] == 'waiting'
        assert not queue.running and not cleaner.calls
        queue.resume()
        queue.dispatch()
        assert queue.state_for(draft)['state'] == 'queued' and not queue.running
        manual_busy = False
        pump(lambda: queue.state_for(draft)['state'] == 'succeeded')
        assert cleaner.calls == [1] and offline_live == [draft]
    finally:
        pump(lambda: not queue.running)
        queue.shutdown()


def test_late_progress_cannot_reopen_completed_local_item(local_setup, monkeypatch):
    library, production, track, draft, _, queue = local_setup
    other = extra_note(library, production, track)
    monkeypatch.setattr(queue, '_process', lambda item, execution: dict(state='succeeded', error=''))
    completed = []
    queue.draft_completed.connect(completed.append)
    queue.enqueue(track, draft, '第一篇')
    queue.enqueue(track, other, '第二篇')
    queue.dispatch()
    execution, _ = queue.active_execution
    future = queue.future
    future.result(timeout=2)

    queue._finished.emit(execution, future)
    queue._stage.emit(execution, {'state': 'confirming', 'stage': 'confirming'})
    pump(lambda: queue.state_for(other)['state'] == 'succeeded')
    assert queue.state_for(draft)['state'] == 'succeeded'
    assert completed == [draft, other]
