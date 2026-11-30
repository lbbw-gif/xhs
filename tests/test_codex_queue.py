import json
import time
from uuid import NAMESPACE_URL, uuid5

import pytest

from xhs_assistant import codex_sessions, image_creative
from xhs_assistant.codex_queue import CodexQueue
from xhs_assistant.codex_runtime import CodexRuntime
from xhs_assistant.content_progress import ContentProgress

from test_codex_formal import fake, sample
from test_content_workflow_stages import workspace
from test_production_ui import APP, settle


def pump(predicate):
    deadline = time.monotonic() + 15
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.01)
    assert predicate()


def setup_queue(runtime, directory, failed_draft=None):
    ok, generated = fake(directory)
    invalid, _ = fake(directory, 'identity')

    def invoke(args, target, payload, session):
        batch = runtime.jobs.batch(payload['batch_id'])
        group = runtime.jobs.shared_session(batch['id'])
        session = session or str(uuid5(NAMESPACE_URL, group['group_id']))
        adapter = invalid if batch['draft_id'] == failed_draft else ok
        return adapter(args, target, payload, session)

    runtime.override, runtime.generated_root = invoke, generated
    return CodexQueue(runtime, None)


def notes(jobs, track, count):
    product = jobs.production.list_drafts(track)[0]['product_id']
    preview = jobs.production.preview(track, product, 'boost', None, count)
    created = jobs.production.create_plan(preview)
    return [row for row in jobs.production.list_drafts(track) if row['id'] in created]


def test_two_sessions_reuse_more_than_five_and_keep_image_affinity(sample, tmp_path, monkeypatch):
    _, library, track, _ = sample
    clock = ['2026-11-21']
    monkeypatch.setattr(codex_sessions, 'workday', lambda: clock[0])
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    try:
        records = notes(jobs, track, 5)
        queue.submit(records, 'copy', ['title'])
        queue.dispatch()
        assert len(queue.active) == 2
        pump(lambda: not queue.pending)
        assert all(item['state'] == 'succeeded' for item in queue.items)
        original = {item['draft']: jobs.batch(item['batch'])['session_id'] for item in queue.items}
        assert sorted(list(original.values()).count(s) for s in set(original.values())) == [2, 3]
        for item in queue.items:
            jobs.adopt_copy(item['batch'], jobs.copies(item['batch'])[0]['id'])
        guided_draft = records[0]['id']
        slot = jobs.production.detail(track, guided_draft)['slots'][0]['id']
        jobs.save_image_guidance(guided_draft, slot, '稍微拉近主体')
        image_creative.save(library, track, guided_draft, dict(image_creative.DEFAULT, person='uploaded'),
                            tmp_path / 'product.png')
        clock[0] = '2026-11-22'
        queue.submit(records, 'image', [])
        queue.dispatch()
        assert len(queue.active) == 2
        pump(lambda: not queue.pending)
        for item in queue.items:
            assert item['state'] == 'succeeded'
            assert jobs.batch(item['batch'])['session_id'] == original[item['draft']]
            assert len(jobs.images(item['batch'])) == 1
            request = json.loads(jobs.rounds(item['batch'])[-1]['request'])
            assert request.get('image_guidance') == ('稍微拉近主体' if item['draft'] == guided_draft else None)
            assert request.get('image_creative', {}).get('person', 'keep') == (
                'uploaded' if item['draft'] == guided_draft else 'keep'
            )
        assert json.loads(library.db.get(codex_sessions.KEY))['launches'] == {'2026-11-21': 2}

        clock[0] = '2026-11-21'
        queue.submit(notes(jobs, track, 7), 'copy', ['title'])
        pump(lambda: not queue.pending)
        state = json.loads(library.db.get(codex_sessions.KEY))
        assert len(state['groups']) == 2
        assert max(len(group['drafts']) for group in state['groups']) > 5
        assert all(item['state'] == 'succeeded' for item in queue.items)
    finally:
        queue.shutdown()


def test_reopen_queue_requires_resume_and_does_not_retry_failed_notes(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    rows = notes(runtime.jobs, track, 4)
    queue = setup_queue(runtime, tmp_path, failed_draft=rows[0]['id'])
    try:
        queue.submit(rows, 'copy', ['title'])
        queue.pause()
        queue.shutdown()
        queue = CodexQueue(runtime, None)
        APP.processEvents()
        assert all(item['state'] == 'queued' for item in queue.items)
        queue.resume()
        pump(lambda: not queue.pending)
        assert [item['state'] for item in queue.items].count('failed') == 1
        assert [item['state'] for item in queue.items].count('succeeded') == 3
        failed = queue.items[0]
        assert len(runtime.jobs.rounds(failed['batch'])) == 1
        queue.resume()
        APP.processEvents()
        assert len(runtime.jobs.rounds(failed['batch'])) == 1
    finally:
        queue.shutdown()


def test_delayed_first_launch_counts_after_midnight_and_restores_existing_binding(sample, tmp_path, monkeypatch):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    clock = ['2026-11-21']
    monkeypatch.setattr(codex_sessions, 'workday', lambda: clock[0])
    try:
        rows = notes(runtime.jobs, track, 3)
        queue.submit(rows[:2], 'copy', ['title'])
        queue.pause()
        clock[0] = '2026-11-22'
        queue.resume()
        pump(lambda: not queue.pending)
        jobs = runtime.jobs
        state = json.loads(library.db.get(codex_sessions.KEY))
        assert state['launches'] == {'2026-11-22': 2}
        assert {group['day'] for group in state['groups']} == {'2026-11-21'}
        queue.submit(rows[2:], 'copy', ['title'])
        pump(lambda: not queue.enabled)
        assert queue.items[0]['state'] == 'waiting'
        assert not jobs.rounds(queue.items[0]['batch'])
        held = jobs.latest(rows[0]['id'])
        original = jobs.batch(held['id'])['session_id']
        runtime.start(held['id'], 'copy', daily_day=clock[0])
        pump(lambda: not runtime.running)
        assert jobs.batch(held['id'])['session_id'] == original
        assert json.loads(library.db.get(codex_sessions.KEY))['launches'] == state['launches']
    finally:
        runtime.shutdown()
        queue.shutdown()


def test_parallel_gate_rejects_same_group_and_foreign_session_id(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    try:
        queue.submit(notes(runtime.jobs, track, 3), 'copy', ['title'])
        queue.pause()
        jobs = runtime.jobs
        first, second, third = (item['batch'] for item in queue.items)
        day = codex_sessions.workday()
        round_a = jobs.start_round(first, 'copy', parallel=True, daily_day=day)
        with pytest.raises(ValueError, match='本会话已有'):
            jobs.start_round(third, 'copy', parallel=True, daily_day=day)
        round_b = jobs.start_round(second, 'copy', parallel=True, daily_day=day)
        session = '11111111-1111-4111-8111-111111111111'
        jobs.set_session(round_a['id'], session)
        with pytest.raises(ValueError, match='另一组'):
            jobs.set_session(round_b['id'], session)
    finally:
        queue.shutdown()


@pytest.mark.parametrize('failure', ['missing_cli', 'failed_to_start', 'before_process'])
def test_startup_failure_releases_queue_and_daily_slots(sample, tmp_path, monkeypatch, failure):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = CodexQueue(runtime, None)
    broken = tmp_path/'invalid-codex.exe'
    if failure == 'missing_cli':
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
        library.db.set('codex_settings', json.dumps(dict(codex=str(broken))))
    elif failure == 'failed_to_start':
        broken.write_bytes(b'not an executable')
        runtime.override = lambda *_: [str(broken)]
    else:
        def fail_before_process(*_):
            raise OSError('启动记录写入失败')
        runtime.override = fail_before_process

    rows = notes(runtime.jobs, track, 2)
    try:
        queue.submit(rows, 'copy', ['title'])
        pump(lambda: not queue.pending)
        assert not queue.active
        assert [item['state'] for item in queue.items] == ['failed', 'failed']
        state = json.loads(library.db.get(codex_sessions.KEY))
        assert not state['groups'] and not state.get('launches')
        for item in queue.items:
            rounds = runtime.jobs.rounds(item['batch'])
            if failure == 'missing_cli':
                assert not rounds
            else:
                assert json.loads(rounds[0]['result'])['process_started'] is False
    finally:
        queue.shutdown()

    library.db.set('codex_settings', json.dumps(dict(codex=str(tmp_path/'corrected.exe'))))
    queue = setup_queue(runtime, tmp_path)
    try:
        queue.submit(rows, 'copy', ['title'])
        pump(lambda: not queue.pending)
        assert all(item['state'] == 'succeeded' for item in queue.items)
        assert json.loads(library.db.get(codex_sessions.KEY))['launches'][codex_sessions.workday()] == 2
    finally:
        queue.shutdown()


def test_checked_task_entry_and_confirm_without_starting_images(workspace, tmp_path, monkeypatch):
    _, host, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ui.reload(rows[0]['id'])
    settle(host)
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, 'warning', lambda _parent, _title, message: pytest.fail(message))
    selected = {row['id'] for row in rows}
    for index in range(ui.tasks.count()):
        item = ui.tasks.item(index)
        if item.data(Qt.UserRole)['id'] in selected:
            item.setCheckState(Qt.Checked)
    adapter, generated = fake(tmp_path)
    panel.runtime.override = lambda args, target, payload, session: adapter(
        args, target, payload, session or str(uuid5(NAMESPACE_URL, payload['batch_id'])))
    panel.runtime.generated_root = generated
    panel.submit_bulk('copy')
    pump(lambda: not panel.bulk.pending)
    assert len(panel.bulk.items) == 2
    panel.bulk_window.close()
    panel.confirm_candidate_only.click()
    assert ContentProgress(host.service).state(ui.copy.track, ui.copy.key)['copy']
    assert all(row['kind'] == 'copy' for row in panel.jobs.rounds(panel.batch['id']))
    assert not generated.exists()
    previous = panel.candidate
    panel.submit_bulk('copy')
    pump(lambda: not panel.bulk.pending)
    panel.bulk_window.close()
    latest, *_ = panel.jobs.copies(panel.batch['id'])
    assert panel.candidate == latest['id'] != previous
    assert not panel.confirm_candidate_only.isHidden()
    assert ContentProgress(host.service).state(ui.copy.track, ui.copy.key)['copy']
