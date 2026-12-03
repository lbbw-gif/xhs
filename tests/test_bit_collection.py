from contextlib import contextmanager
from time import monotonic, sleep

import pytest

from xhs_assistant.bit_collection import (
    BitCollectionError, CollectionManager, LOGIN, PLANS, Profile,
)
from xhs_assistant.storage import write_json


class FakeBrowser:
    def __init__(self):
        self.state = 'offline'
        self.tabs = []
        self.features = {'collect-note': True}
        self.feishu = {}
        self.login_attempts = []

    def status(self):
        return self.state

    def login_page_open(self):
        return LOGIN in self.tabs

    def show(self, url):
        self.tabs.append(url)

    def login(self, email, password):
        self.login_attempts.append((email, password))
        self.show(LOGIN)
        return True

    def logout(self):
        self.state = 'offline'

    def feature_settings(self, saved=None):
        if saved is None:
            return dict(self.features)
        self.features = dict(saved)
        return 0

    def feishu_defaults(self, saved=None):
        if saved is None:
            return dict(self.feishu)
        self.feishu.update(saved)
        return 0


class FakeBit:
    def __init__(self):
        self.browsers = {str(index): FakeBrowser() for index in range(10)}

    def profiles(self):
        return [Profile(key, f'环境 {key}', int(key) + 10) for key in self.browsers]

    @contextmanager
    def browser(self, profile_id):
        yield self.browsers[profile_id]


def test_three_seats_then_switch_and_restore_after_login(tmp_path):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    for profile in bit.profiles():
        bit.browsers[profile.id].state = 'online' if int(profile.id) < 3 else 'offline'
        manager.run(profile.id, 'check')
    assert len(manager.list()[0]) == 10

    manager.run('3', 'save')
    bit.browsers['3'].features['collect-note'] = False
    with pytest.raises(BitCollectionError, match='空位'):
        manager.run('3', 'login')
    assert not bit.browsers['3'].tabs

    manager.run('0', 'logout')
    records, _ = manager.run('3', 'login')
    assert records['3']['status'] == 'pending'
    assert bit.browsers['3'].tabs == [LOGIN]
    with pytest.raises(BitCollectionError, match='空位'):
        manager.run('4', 'login')

    manager = CollectionManager(bit, manager.settings)
    records, _ = manager.run('3', 'resume')
    assert records['3']['status'] == 'pending'
    bit.browsers['3'].state = 'online'
    records, _ = manager.run('3', 'resume')
    assert records['3']['status'] == 'online'
    assert bit.browsers['3'].features == {'collect-note': True}
    assert bit.browsers['3'].tabs == [LOGIN, PLANS]


def test_unknown_and_pending_profiles_are_not_assumed_to_be_free(tmp_path):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    with pytest.raises(BitCollectionError, match='空位'):
        manager.run('0', 'login')
    write_json(manager.settings, {key: {'status': 'offline'} for key in bit.browsers})
    manager.run('0', 'login')
    with pytest.raises(BitCollectionError, match='先关闭'):
        manager.run('0', 'cancel')
    bit.browsers['0'].tabs.clear()
    records, _ = manager.run('0', 'cancel')
    assert records['0']['status'] == 'offline'


def test_removed_profile_does_not_block_login(tmp_path):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    records = {key: {'status': 'offline'} for key in bit.browsers}
    records.update({'0': {'status': 'online'}, '1': {'status': 'online'},
                    'removed': {'status': 'pending', 'features': {'collect-note': True}}})
    write_json(manager.settings, records)
    for key in ('0', '1'):
        bit.browsers[key].state = 'online'
    updated, _ = manager.run('2', 'login')
    assert updated['2']['status'] == 'pending'
    assert updated['removed'] == records['removed']
    assert bit.browsers['2'].tabs == [LOGIN]


def test_manager_page_lists_ten_environments(tmp_path):
    from test_production_ui import APP, settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.storage import Runtime

    window = MainWindow(Runtime(tmp_path / 'library'))
    try:
        host = window.library
        settle(host)
        page = host.peer_collection.pages['比特采集管理']
        page.manager = CollectionManager(FakeBit(), tmp_path / 'settings.json')
        write_json(page.manager.settings, {'removed': {'status': 'pending'}})
        window.show()
        assert host.navigate('比特采集管理')
        page.refresh_button.click()
        deadline = monotonic() + 3
        while page.busy and monotonic() < deadline:
            APP.processEvents()
            sleep(.02)
        assert page.table.rowCount() == 10
        page.table.selectRow(0)
        assert page.login_button.isEnabled()
        assert page.table.item(0, 0).text() == '10'
        assert page.table.item(0, 2).text() == '待检查'
        assert '0/3' in page.count.text()
    finally:
        window.library.close_service()
        window.close()


def test_standard_can_apply_without_signing_in_and_is_reused_for_restore(tmp_path):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    bit.browsers['0'].features['collect-note'] = False
    note_key = 'xiaohongshu:note:lastFeishuParam'
    note_defaults = {'url': 'https://example.feishu.cn/base/example', 'mode': 'merge', 'shouldUploadMedia': True}
    bit.browsers['0'].feishu[note_key] = note_defaults
    untouched = 'xiaohongshu:comment:lastFeishuParam'
    bit.browsers['9'].feishu[untouched] = {'mode': 'append'}
    manager.run('0', 'set_standard')
    standard = manager.standard()
    assert standard['sequence'] == 10

    records, message = manager.run(None, 'apply_standard')
    assert '9/9' in message
    assert records['9']['applied_standard'] == standard['revision']
    assert all(not browser.tabs and browser.state == 'offline' for browser in bit.browsers.values())
    assert bit.browsers['9'].features == {'collect-note': False}
    assert bit.browsers['9'].feishu == {note_key: note_defaults, untouched: {'mode': 'append'}}

    bit.browsers['9'].features['collect-note'] = True
    bit.browsers['9'].feishu.pop(note_key)
    bit.browsers['9'].state = 'online'
    manager.run('9', 'login')
    assert bit.browsers['9'].features == {'collect-note': False}
    assert bit.browsers['9'].feishu[note_key] == note_defaults
    assert bit.browsers['9'].tabs == [PLANS]


def test_existing_standard_without_feishu_defaults_still_applies_to_one_profile(tmp_path):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    write_json(manager.settings.with_suffix('.standard.json'),
               {'source': '0', 'revision': 'old', 'features': {'collect-note': False}})
    key = 'xiaohongshu:note:lastFeishuParam'
    bit.browsers['1'].feishu[key] = {'mode': 'merge'}
    manager.run('1', 'apply_standard')
    assert bit.browsers['1'].features == {'collect-note': False}
    assert bit.browsers['1'].feishu == {key: {'mode': 'merge'}}
    assert bit.browsers['2'].features == {'collect-note': True}


def test_configured_credentials_submit_once_after_seat_check(tmp_path, monkeypatch):
    bit = FakeBit()
    manager = CollectionManager(bit, tmp_path / 'settings.json')
    monkeypatch.setattr('xhs_assistant.bit_collection.crypt',
                        lambda value, decrypt=False: 'dummy-password' if decrypt else 'encrypted')
    manager.set_account('user@example.com', 'dummy-password')
    assert manager.account_email() == 'user@example.com'
    assert 'dummy-password' not in manager._account_file().read_text(encoding='utf-8')
    with pytest.raises(BitCollectionError, match='空位'):
        manager.run('0', 'login')
    assert bit.browsers['0'].login_attempts == []

    write_json(manager.settings, {key: {'status': 'offline'} for key in bit.browsers})
    manager.run('0', 'login')
    manager.run('0', 'resume')
    assert bit.browsers['0'].login_attempts == [('user@example.com', 'dummy-password')]
    manager.set_account(None, '')
    assert not manager.account_email()
