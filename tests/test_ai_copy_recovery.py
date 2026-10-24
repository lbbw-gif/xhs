import time
from concurrent.futures import Future

import pytest

from ai_worker_targets import hangs, returns, exits, initialization_fails
from test_copy_ui import build_embedded, wait_ai
from test_production_ui import APP
from xhs_assistant.ai_client import DEFAULT_CONFIG
from xhs_assistant.ai_settings import AISettings
from xhs_assistant.ai_worker import ProcessChatClient


def test_deadline_terminates_owned_process_and_cannot_commit_late(tmp_path):
    marker = tmp_path/'late.txt'
    client = ProcessChatClient({**DEFAULT_CONFIG, 'api_key': 'synthetic', 'timeout': 1}, target=hangs)
    started = time.monotonic()
    with pytest.raises(ValueError, match='改写超时'):
        client.rewrite('title', str(marker), '', {})
    assert time.monotonic()-started < 5
    assert marker.with_suffix('.pid').exists()
    assert not marker.exists()
    # No child survives timeout, including before a user can retry.
    import multiprocessing
    assert not any(p.pid == int(marker.with_suffix('.pid').read_text()) for p in multiprocessing.active_children())
    assert ProcessChatClient({**DEFAULT_CONFIG, 'timeout': 5}, target=returns).rewrite('title', 'next result', '', {}) == 'next result'


def test_worker_initialization_error_and_unexpected_exit_are_explicit():
    config = {**DEFAULT_CONFIG, 'api_key': 'sensitive-only', 'timeout': 5}
    with pytest.raises(ValueError, match='接口初始化失败') as error:
        ProcessChatClient(config, target=initialization_fails).rewrite('title', 'x', '', {})
    assert 'OSError' in str(error.value)
    assert 'sensitive' not in str(error.value)
    with pytest.raises(ValueError, match='进程意外结束'):
        ProcessChatClient(config, target=exits).rewrite('title', 'x', '', {})


def test_total_deadline_prevents_starting_another_field():
    client = ProcessChatClient(DEFAULT_CONFIG, deadline=time.monotonic()-1, target=returns)
    with pytest.raises(ValueError, match='总时限'):
        client.rewrite('title', 'x', '', {})


def test_real_child_probe_initializes_without_sending_a_request():
    config = {**DEFAULT_CONFIG, 'api_key': 'synthetic-only', 'timeout': 10}
    assert ProcessChatClient(config).probe() == 'ready'


def prepare(tmp_path):
    window, host, ui, *rest = build_embedded(tmp_path)
    panel = ui.copy
    AISettings(host.runtime.root).save({**DEFAULT_CONFIG, 'api_key': 'synthetic-only'})
    for check in panel.fields.values(): check.setChecked(True)
    return window, host, ui, panel


def test_initialization_failure_releases_ui_and_can_retry(tmp_path, monkeypatch):
    window, host, ui, panel = prepare(tmp_path)
    def fail(config, **kwargs): raise OSError('hidden secret')
    monkeypatch.setattr('xhs_assistant.ai_worker.ProcessChatClient', fail)
    try:
        before = panel.service.get(panel.track, panel.key)['current']
        panel.generate(); wait_ai(panel)
        record = panel.service.get(panel.track, panel.key)['jobs'][0]
        assert record['state'] == 'failed'
        assert '初始化失败' in record['error'] and 'OSError' in record['error']
        assert 'hidden secret' not in record['error']
        assert '请求失败' in panel.jobs.currentText()
        assert panel.generate_button.isEnabled()
        panel.generate(); wait_ai(panel)
        assert len(panel.service.get(panel.track, panel.key)['jobs']) == 2
        assert panel.service.get(panel.track, panel.key)['current'] == before
    finally:
        wait_ai(panel); window.close(); host.close_service()


def test_final_commit_failure_is_reconciled_without_repeating_request(tmp_path, monkeypatch):
    window, host, ui, panel = prepare(tmp_path)
    original_submit = host.runtime.db.submit
    calls = []
    class Client:
        def __init__(self, *args, **kwargs): pass
        def rewrite(self, field, *args): calls.append(field); return 'result'
    monkeypatch.setattr('xhs_assistant.ai_worker.ProcessChatClient', Client)
    fail_commit = True
    def submit(work):
        def wrapped(connection):
            class Proxy:
                def execute(self, sql, *args):
                    nonlocal fail_commit
                    if 'result=?,state=?,error=?' in sql and fail_commit:
                        fail_commit = False
                        raise OSError('synthetic disk failure')
                    return connection.execute(sql, *args)
            return work(Proxy())
        return original_submit(wrapped)
    monkeypatch.setattr(host.runtime.db, 'submit', submit)
    try:
        panel.generate(); wait_ai(panel)
        record = panel.service.get(panel.track, panel.key)['jobs'][0]
        assert record['state'] == 'failed' and '状态保存失败' in record['error']
        assert calls == ['title', 'body', 'topics']
        assert panel.generate_button.isEnabled()
    finally:
        monkeypatch.setattr(host.runtime.db, 'submit', original_submit)
        wait_ai(panel); window.close(); host.close_service()


def test_unavailable_status_storage_keeps_lock_then_recovers(tmp_path, monkeypatch):
    window, host, ui, panel = prepare(tmp_path)
    original_reconcile = panel.service.reconcile_job
    def crashed(*args): raise RuntimeError('synthetic worker failure')
    monkeypatch.setattr(panel.service, 'run_job', crashed)
    unavailable = True
    def reconcile(*args):
        if unavailable: raise OSError('storage unavailable')
        return original_reconcile(*args)
    monkeypatch.setattr(panel.service, 'reconcile_job', reconcile)
    try:
        panel.generate()
        end = time.monotonic()+5
        while panel.recovery_retry_at is None and time.monotonic() < end:
            APP.processEvents(); time.sleep(.01)
        assert panel.recovery_retry_at is not None
        assert panel.future is not None and not panel.generate_button.isEnabled()
        assert not panel.can_leave()
        assert panel.service.get(panel.track, panel.key)['jobs'][0]['state'] == 'running'
        unavailable = False
        panel.recovery_retry_at = time.monotonic()
        wait_ai(panel)
        assert panel.service.get(panel.track, panel.key)['jobs'][0]['state'] == 'failed'
        assert panel.generate_button.isEnabled()
    finally:
        unavailable = False
        if panel.recovery_retry_at: panel.recovery_retry_at = time.monotonic()
        wait_ai(panel); window.close(); host.close_service()


def test_settings_timeout_is_editable_and_preserves_other_parameters(tmp_path):
    from xhs_assistant.copy_ui import SettingsDialog
    from xhs_assistant.copywriting import FIELDS, DEFAULT_PROMPT
    store = AISettings(tmp_path)
    store.save({**DEFAULT_CONFIG, 'api_key': 'synthetic-only', 'temperature': .4})
    dialog = SettingsDialog(None, store, {'prompts': {f: DEFAULT_PROMPT for f in FIELDS}})
    dialog.timeout.setValue(35); dialog.save()
    assert store.load()['timeout'] == 35
    assert store.load()['temperature'] == .4


def test_reconciliation_preserves_a_success_that_already_committed(tmp_path, monkeypatch):
    window, host, ui, panel = prepare(tmp_path)
    original_run = panel.service.run_job
    calls = []
    class Client:
        def rewrite(self, field, *args): calls.append(field); return 'candidate-'+field
    def commit_then_raise(job, payload, config):
        original_run(job, payload, config, Client())
        raise OSError('synthetic post-commit failure')
    monkeypatch.setattr(panel.service, 'run_job', commit_then_raise)
    try:
        before = panel.service.get(panel.track, panel.key)['current']
        panel.generate(); wait_ai(panel)
        assert panel.service.get(panel.track, panel.key)['jobs'][0]['state'] == 'succeeded'
        assert calls == ['title', 'body', 'topics']
        assert panel.service.get(panel.track, panel.key)['current'] == before
        assert panel.candidate_adoptable and panel.generate_button.isEnabled()
    finally:
        wait_ai(panel); window.close(); host.close_service()
