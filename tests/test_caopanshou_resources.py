"""Connection ownership and non-destructive release, with isolated browser only."""
from threading import Event
from types import SimpleNamespace as NS
import pytest
from xhs_assistant.caopanshou_core.resources import RuntimeResources


@pytest.fixture
def fake_caches(monkeypatch):
    from DrissionPage._base.chromium import Chromium
    from DrissionPage._base.driver import BrowserDriver
    from DrissionPage._pages.chromium_page import ChromiumPage
    from DrissionPage._pages.chromium_tab import ChromiumTab
    from xhs_assistant.caopanshou_core import resources
    for cls, name in ((Chromium, '_BROWSERS'), (BrowserDriver, 'BROWSERS'),
                      (ChromiumPage, '_PAGES'), (ChromiumTab, '_TABS')):
        monkeypatch.setattr(cls, name, {})
    monkeypatch.setattr(resources, '_LEASES', {})
    monkeypatch.setattr(resources, '_QUARANTINED', {})
    return Chromium, BrowserDriver, ChromiumPage


class FakeDriver:
    def __init__(self):
        self.is_running = True
        self.event_handlers = {'event': object()}
        self.immediate_event_handlers = {}
        self._ws = None

    def _stop(self):
        self.is_running = False


def fake_browser(caches, address='owned'):
    chromium, driver_cache, pages = caches
    browser = NS(id=address, _chromium_options=NS(address=address),
                 _driver=FakeDriver(), _drivers={}, _all_drivers={})
    browser._driver.owner = browser
    browser._driver.address = address
    chromium._BROWSERS[address] = browser
    driver_cache.BROWSERS[address] = browser._driver
    return browser


def test_late_target_callback_keeps_quarantine_until_retry(fake_caches):
    from xhs_assistant.caopanshou_core.resources import _QUARANTINED
    browser = fake_browser(fake_caches)
    thread = NS(alive=True, is_alive=lambda: thread.alive, join=lambda timeout: None)
    browser._driver._handle_event_th = thread
    owner = RuntimeResources(None, lambda: None)
    owner.browsers[id(browser)] = browser
    assert 'driver_cleanup_incomplete' in owner.close()
    assert not owner.closed and _QUARANTINED['owned'] is owner
    assert fake_caches[0]._BROWSERS['owned'] is browser
    with pytest.raises(RuntimeError, match='尚未完整释放'):
        RuntimeResources(lambda **k: pytest.fail('cannot reconnect'), lambda: None).construct_page(
            chromium_options=NS(address='owned'))
    # The already-running target callback returns after our first snapshot.
    late = FakeDriver()
    browser._all_drivers['late'] = {late}
    thread.alive = False
    assert owner.close() == []
    assert not late.is_running and owner.closed and not _QUARANTINED
    assert not fake_caches[0]._BROWSERS


def test_failed_stop_retains_owner_and_retries(fake_caches):
    browser = fake_browser(fake_caches)
    original = browser._driver._stop
    browser._driver._stop = lambda: (_ for _ in ()).throw(OSError('failed'))
    owner = RuntimeResources(None, lambda: None)
    owner.browsers[id(browser)] = browser
    assert 'driver_cleanup_failed' in owner.close()
    assert not owner.closed and fake_caches[0]._BROWSERS['owned'] is browser
    browser._driver._stop = original
    assert owner.close() == [] and owner.closed


def test_partial_page_is_removed_before_connector_retry(fake_caches):
    calls = []
    def construct(**kwargs):
        calls.append(1)
        # Simulate the cache-before-_frame_id initialization order of DP.
        assert not fake_caches[2]._PAGES
        browser = fake_browser(fake_caches)
        fake_caches[2]._PAGES['owned'] = NS(_browser=browser)
        if len(calls) == 1:
            raise OSError('half constructed')
        return NS(_browser=browser, browser=browser)
    owner = RuntimeResources(construct, lambda: None)
    with pytest.raises(OSError, match='half constructed'):
        owner.construct_page(chromium_options=NS(address='owned'))
    assert not fake_caches[2]._PAGES
    owner.construct_page(chromium_options=NS(address='owned'))
    assert len(calls) == 2 and owner.close() == []


def test_address_lease_precedes_factory_cache_creation(fake_caches):
    other = RuntimeResources(lambda **k: pytest.fail('second factory'), lambda: None)
    def construct(**kwargs):
        with pytest.raises(RuntimeError, match='其他执行器'):
            other.construct_page(chromium_options=NS(address='owned'))
        browser = fake_browser(fake_caches)
        return NS(_browser=browser, browser=browser)
    owner = RuntimeResources(construct, lambda: None)
    owner.construct_page(chromium_options=NS(address='owned'))
    assert owner.close() == []


def test_partial_constructor_failed_cleanup_blocks_second_factory(fake_caches):
    made = []
    def construct(**kwargs):
        browser = fake_browser(fake_caches)
        made.append(browser)
        fake_caches[2]._PAGES['owned'] = NS(_browser=browser)
        browser._driver._stop = lambda: (_ for _ in ()).throw(OSError('stop failed'))
        raise ValueError('incomplete constructor')
    owner = RuntimeResources(construct, lambda: None)
    with pytest.raises(ValueError, match='incomplete constructor'):
        owner.construct_page(chromium_options=NS(address='owned'))
    with pytest.raises(RuntimeError, match='尚未完整释放'):
        owner.construct_page(chromium_options=NS(address='owned'))
    assert len(made) == 1
    made[0]._driver._stop = lambda: setattr(made[0]._driver, 'is_running', False)
    assert owner.close() == []


def test_owned_all_targets_stop_and_reconnect(offline_test_boundary, tmp_path):
    from DrissionPage._base.chromium import Chromium
    from DrissionPage._base.driver import BrowserDriver
    from DrissionPage._pages.chromium_page import ChromiumPage
    from DrissionPage._pages.chromium_tab import ChromiumTab
    from xhs_assistant.caopanshou_core.existing_instance import existing_options
    with offline_test_boundary.owned_drission(tmp_path) as page:
        page.get('data:text/html,<title>kept</title><p>offline</p>')
        other = page.new_tab('data:text/html,<title>also-kept</title>')
        browser = page.browser
        address, browser_id, ids = browser.address, browser.id, set(browser.tab_ids)
        drivers = {browser._driver}
        for group in browser._all_drivers.values():
            drivers.update(group)
        resources = RuntimeResources(offline_test_boundary._webpage, lambda: None)
        # Harness created this instance for this test; explicitly transfer ownership.
        resources.pages.append(page)
        resources.browsers[id(browser)] = browser
        assert resources.close() == []
        assert resources.close() == []
        assert all(not d.is_running for d in drivers)
        assert all(not d.event_handlers and not d.immediate_event_handlers for d in drivers)
        assert all(not getattr(d, n).is_alive() for d in drivers
                   for n in ('_recv_th', '_handle_event_th'))
        assert browser_id not in Chromium._BROWSERS
        assert browser_id not in BrowserDriver.BROWSERS
        assert browser_id not in ChromiumPage._PAGES
        assert other.tab_id not in ChromiumTab._TABS
        again = RuntimeResources(offline_test_boundary._webpage, lambda: None)
        restored = again.construct_page(chromium_options=existing_options().set_address(address))
        assert restored.browser is not browser
        assert set(restored.browser.tab_ids) == ids
        assert restored.get_tab(page.tab_id)('tag:p').text == 'offline'
        assert again.close() == []


def test_constructor_failure_still_releases_owned_connections(offline_test_boundary, tmp_path):
    from DrissionPage._base.chromium import Chromium
    from xhs_assistant.caopanshou_core.existing_instance import existing_options
    with offline_test_boundary.owned_drission(tmp_path) as page:
        address = page.browser.address
        initial = RuntimeResources(None, lambda: None)
        initial.browsers[id(page.browser)] = page.browser
        initial.pages.append(page)
        assert initial.close() == []
        made = []
        def fails_after_connect(**kw):
            made.append(offline_test_boundary._webpage(**kw))
            raise ValueError('after construction')
        resources = RuntimeResources(fails_after_connect, lambda: None)
        with pytest.raises(ValueError, match='after construction'):
            resources.construct_page(chromium_options=existing_options().set_address(address))
        browser = made[0].browser
        assert resources.close() == []
        assert not browser._driver.is_running
        assert browser.id not in Chromium._BROWSERS


def test_foreign_connection_rejected_without_cleanup(offline_test_boundary, tmp_path):
    from xhs_assistant.caopanshou_core.existing_instance import existing_options
    with offline_test_boundary.owned_drission(tmp_path) as page:
        resources = RuntimeResources(lambda **kw: pytest.fail('must not attach'), lambda: None)
        with pytest.raises(RuntimeError, match='其他执行器'):
            resources.construct_page(chromium_options=existing_options().set_address(page.browser.address))
        assert resources.close() == []
        assert page.browser._driver.is_running


@pytest.mark.parametrize('status,success,fill_only,expected', [
    ('success', True, False, True), ('success', True, True, False),
    ('failed', False, False, False), ('unknown', False, False, False),
    ('cancelled', False, False, False)])
def test_entry_cleanup_preserves_result_and_minimize_conditions(monkeypatch, tmp_path,
                                                               status, success, fill_only, expected):
    from xhs_assistant.caopanshou_core import entry, runtime
    calls = []
    raw = dict(status=status, success_page=success, attempted=True)
    def close():
        calls.append('close')
        return ['driver_cleanup_incomplete']
    close.finish_window = lambda action: calls.append(action)
    monkeypatch.setattr(runtime, 'create_runtime', lambda **kw: (NS(run=lambda *a, **k: raw), close))
    result = entry.execute(None, Event(), lambda _: None, 'test', folder=tmp_path,
                           fill_only=fill_only, window_action='minimize')
    assert result is raw and result['attempted'] is True and result['success_page'] == success
    assert calls == (['minimize', 'close'] if expected else ['close'])
    assert result['cleanup_warnings'] == ['driver_cleanup_incomplete']


def test_entry_release_failure_does_not_mask_submit_or_exception(monkeypatch, tmp_path):
    from xhs_assistant.caopanshou_core import entry, runtime
    def close():
        raise OSError('cleanup')
    monkeypatch.setattr(runtime, 'create_runtime', lambda **kw: (
        NS(run=lambda *a, **k: {'status': 'success', 'success_page': True, 'attempted': True}), close))
    result = entry.execute(None, Event(), lambda _: None, 'test', folder=tmp_path)
    assert result['success_page'] and result['attempted']
    assert result['cleanup_warnings'] == ['runtime_cleanup_failed']
    def failed(*a, **kw):
        raise ValueError('original failure')
    monkeypatch.setattr(runtime, 'create_runtime', lambda **kw: (NS(run=failed), close))
    with pytest.raises(ValueError, match='original failure'):
        entry.execute(None, Event(), lambda _: None, 'test', folder=tmp_path)


def test_minimize_failure_still_disconnects_and_preserves_success(monkeypatch, tmp_path):
    from xhs_assistant.caopanshou_core import entry, runtime
    calls = []
    def close():
        calls.append('closed')
        return []
    def minimize(action):
        raise OSError('window disappeared')
    close.finish_window = minimize
    monkeypatch.setattr(runtime, 'create_runtime', lambda **kw: (
        NS(run=lambda *a, **k: {'status': 'success', 'success_page': True, 'attempted': True}), close))
    result = entry.execute(None, Event(), lambda _: None, 'test', folder=tmp_path, window_action='minimize')
    assert result['status'] == 'success' and result['attempted'] and result['success_page']
    assert result['cleanup_warnings'] == ['window_finish_failed'] and calls == ['closed']
