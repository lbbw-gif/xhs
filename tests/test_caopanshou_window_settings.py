"""Local settings and host dispatch; no browser calls."""
import json
from threading import Event
import pytest
from xhs_assistant.publication_settings import load_config, save_config, freeze_options
from xhs_assistant.caopanshou_publication import CaopanshouPublisher
from xhs_assistant.publication_contracts import PublishJob


def test_existing_settings_keep_window_and_new_selection_survives_binding_save(tmp_path):
    (tmp_path / 'caopanshou-publish-settings.json').write_text(json.dumps({'bind_product': True}))
    assert load_config(tmp_path)['after_publish_window'] == 'keep'
    save_config(tmp_path, {'bind_product': True, 'after_publish_window': 'minimize'})
    save_config(tmp_path, {'bind_product': False})
    assert load_config(tmp_path) == {'bind_product': False, 'after_publish_window': 'minimize', 'browser_layout': 'tile'}
    # Window preference does not invalidate already frozen content/product snapshots.
    assert freeze_options(tmp_path, {}) == {'bind_product': False}
    with pytest.raises(ValueError):
        save_config(tmp_path, {'bind_product': False, 'after_publish_window': 'close'})
    assert load_config(tmp_path)['after_publish_window'] == 'minimize'


@pytest.mark.parametrize('completion,fill_only,expected', [
    (True, False, 'minimize'), (False, False, 'keep'), (True, True, 'keep')])
def test_host_dispatches_window_action_only_on_completion(tmp_path, monkeypatch, completion, fill_only, expected):
    save_config(tmp_path, {'bind_product': False, 'after_publish_window': 'minimize'})
    account = {'sequence': 1, 'profile_id': 'test', 'base_url': 'http://127.0.0.1:54345'}
    publisher = CaopanshouPublisher(account, tmp_path)
    publisher.set_window_completion(completion)
    calls = []
    def execute(*args, **kwargs):
        calls.append(kwargs)
        return {'status': 'success', 'attempted': not fill_only, 'success_page': not fill_only,
                'cleanup_warnings': ['driver_stop_failed']}
    monkeypatch.setattr('xhs_assistant.caopanshou_core.entry.execute', execute)
    job = PublishJob('snap', 1, 'test', (), (), '', '', (), False, None)
    result = publisher.execute(job, Event(), lambda stage: None, 'local', fill_only=fill_only)
    assert calls[0]['window_action'] == expected
    assert result.post_warning
    assert result.attempted == (not fill_only)
    assert result.success_page == (not fill_only)
