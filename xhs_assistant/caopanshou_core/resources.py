"""Release owned DrissionPage 4.1.0.17 connections without closing tabs.

The public page.disconnect() leaves browser and other target drivers alive.
This adapter is deliberately version-specific and sends no browser commands.
"""
from threading import current_thread, Lock

# Strong references intentionally survive a failed release. A later runtime
# cannot reuse a browser while its former callbacks may still be running.
_QUARANTINED = {}
_LEASES = {}
_LEASE_LOCK = Lock()


class RuntimeResources:
    def __init__(self, page_factory, transport_close):
        self.page_factory = page_factory
        self.transport_close = transport_close
        self.browsers = {}
        self.pages = []
        self.closed = False
        self.addresses = set()

    def construct_page(self, *, chromium_options):
        if self.closed:
            raise RuntimeError('执行资源已关闭，不能再次连接')
        from DrissionPage._base.chromium import Chromium
        from DrissionPage._base.driver import BrowserDriver
        address = chromium_options.address
        with _LEASE_LOCK:
            if address in _QUARANTINED:
                raise RuntimeError('该浏览器上次连接尚未完整释放，请先完成清理')
            if address in _LEASES and _LEASES[address] is not self:
                raise RuntimeError('该浏览器已有其他执行器连接，请先结束其任务')
            existing = [browser for browser in list(Chromium._BROWSERS.values())
                        if getattr(getattr(browser, '_chromium_options', None), 'address', None) == address]
            foreign_driver = any(getattr(driver, 'address', None) == address
                                 and id(getattr(driver, 'owner', None)) not in self.browsers
                                 for driver in list(BrowserDriver.BROWSERS.values()))
            if foreign_driver or any(id(browser) not in self.browsers for browser in existing):
                raise RuntimeError('该浏览器已有其他执行器连接，请先结束其任务')
            _LEASES[address] = self
            self.addresses.add(address)
        try:
            page = self.page_factory(chromium_options=chromium_options)
            self.pages.append(page)
            self.browsers[id(page.browser)] = page.browser
            return page
        except BaseException:
            # A constructor can fail after opening its browser websocket.
            for browser in list(Chromium._BROWSERS.values()):
                options = getattr(browser, '_chromium_options', None)
                if getattr(options, 'address', None) == address:
                    self.browsers[id(browser)] = browser
            from DrissionPage._pages.chromium_page import ChromiumPage
            for page in list(ChromiumPage._PAGES.values()):
                if id(getattr(page, '_browser', None)) in self.browsers and page not in self.pages:
                    self.pages.append(page)
            # Never let the connector retry into a cached half-created page:
            # ChromiumPage.__new__ would otherwise wait for _frame_id forever.
            self._release_browsers()
            raise

    def finish_window(self, action):
        if action == 'minimize' and self.pages:
            self.pages[-1].set.window.mini()

    def close(self):
        if self.closed:
            return []
        warnings = self._release_browsers()
        try:
            self.transport_close()
        except Exception:
            warnings.append('transport_cleanup_failed')
        self.closed = not warnings
        if self.closed:
            with _LEASE_LOCK:
                for address in self.addresses:
                    if _LEASES.get(address) is self:
                        _LEASES.pop(address, None)
        return list(dict.fromkeys(warnings))

    def _release_browsers(self):
        warnings = []
        for key, browser in list(self.browsers.items()):
            address = getattr(getattr(browser, '_chromium_options', None), 'address', None)
            try:
                complete = _disconnect_browser(browser, self.pages, warnings)
            except Exception:
                warnings.append('browser_cleanup_failed')
                complete = False
            if complete:
                self.browsers.pop(key, None)
                self.pages = [p for p in self.pages if getattr(p, '_browser', None) is not browser]
                with _LEASE_LOCK:
                    if _QUARANTINED.get(address) is self:
                        _QUARANTINED.pop(address, None)
            else:
                with _LEASE_LOCK:
                    _QUARANTINED[address] = self
        return warnings


def _stop_driver(driver, warnings):
    if driver is None:
        return True
    complete = True
    # Clear immediate callbacks too: dependency _stop only clears ordinary ones.
    for name in ('event_handlers', 'immediate_event_handlers'):
        getattr(driver, name, {}).clear()
    for name in ('event_queue', 'immediate_event_queue'):
        queue = getattr(driver, name, None)
        if queue is not None:
            with queue.mutex:
                queue.queue.clear()
    try:
        driver._stop()
    except Exception:
        warnings.append('driver_cleanup_failed')
        complete = False
    # _stop sets is_running=False before closing its websocket; if close threw,
    # a later _stop is a no-op. Explicitly retry that orphaned socket close.
    if not getattr(driver, 'is_running', False) and getattr(driver, '_ws', None) is not None:
        try:
            driver._ws.close()
            driver._ws = None
        except Exception:
            warnings.append('driver_socket_cleanup_failed')
            complete = False
    for name in ('_recv_th', '_handle_event_th', '_handle_immediate_event_th'):
        thread = getattr(driver, name, None)
        if thread is not None and thread is not current_thread() and thread.is_alive():
            thread.join(timeout=2)
            if thread.is_alive():
                warnings.append('driver_cleanup_incomplete')
                complete = False
        elif thread is current_thread():
            warnings.append('driver_cleanup_incomplete')
            complete = False
    if getattr(driver, 'is_running', False):
        warnings.append('driver_cleanup_incomplete')
        complete = False
    return complete


def _disconnect_browser(browser, pages, warnings):
    from DrissionPage._base.chromium import Chromium
    from DrissionPage._base.driver import BrowserDriver
    from DrissionPage._pages.chromium_page import ChromiumPage
    from DrissionPage._pages.chromium_tab import ChromiumTab
    # Suppress the dependency's disconnect callback auto-port directory removal.
    browser._disconnect_flag = True
    browser_drivers = {value for value in list(BrowserDriver.BROWSERS.values())
                       if getattr(value, 'owner', None) is browser}
    if getattr(browser, '_driver', None) is not None:
        browser_drivers.add(browser._driver)
    complete = True
    for driver in browser_drivers:
        complete = _stop_driver(driver, warnings) and complete
    drivers = set(getattr(browser, '_drivers', {}).values())
    for group in list(getattr(browser, '_all_drivers', {}).values()):
        drivers.update(group)
    for page in pages:
        if getattr(page, '_browser', None) is browser:
            driver = getattr(page, '_driver', None)
            if driver is not None:
                drivers.add(driver)
            session = getattr(page, '_session', None)
            if session is not None:
                try:
                    session.close()
                except Exception:
                    warnings.append('page_session_cleanup_failed')
                    complete = False
    for driver in drivers:
        complete = _stop_driver(driver, warnings) and complete
    if not complete:
        # Preserve the registries and ownership until all callbacks are joined.
        # A late Target callback can still register a driver in these maps;
        # a subsequent close() will collect it after the callback has finished.
        return False
    # Remove only this runtime's objects; never globally clear driver caches.
    for cache in (Chromium._BROWSERS, ChromiumPage._PAGES, ChromiumTab._TABS):
        for key, value in list(cache.items()):
            if value is browser or getattr(value, '_browser', None) is browser:
                if cache.get(key) is value:
                    cache.pop(key, None)
    for key, value in list(BrowserDriver.BROWSERS.items()):
        if value in browser_drivers:
            BrowserDriver.BROWSERS.pop(key, None)
    for name in ('_drivers', '_all_drivers'):
        getattr(browser, name, {}).clear()
    return True
