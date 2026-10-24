from pathlib import Path
from uuid import uuid4


def pytest_configure(config):
    # Isolate samples from system temp and never ask pytest to clean an existing user directory.
    if not config.option.basetemp:
        config.option.basetemp = str(Path(__file__).resolve().parents[1] / "artifacts" / ("pytest-" + uuid4().hex))


import pytest


@pytest.fixture(autouse=True)
def browser_offline_boundary(monkeypatch):
    import DrissionPage
    def denied(*args, **kwargs):
        raise AssertionError('普通测试禁止真实浏览器和系统剪贴板操作')
    for name in ('Chromium', 'ChromiumPage', 'WebPage'):
        monkeypatch.setattr(DrissionPage, name, denied)
    try:
        import pyperclip
    except ImportError:
        pass
    else:
        monkeypatch.setattr(pyperclip, 'copy', denied)




@pytest.fixture(autouse=True)
def dispose_qt_test_windows_on_gui_thread():
    """Closed test windows must not survive to a later worker's cyclic GC."""
    import gc
    # Automatic collection can otherwise run in a SQLite/IO worker while a
    # later test constructs widgets. Collect these test-owned Qt cycles only
    # on pytest's GUI thread, after the test's runtimes have been closed.
    was_enabled=gc.isenabled()
    gc.disable()
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app:
        for widget in app.topLevelWidgets():
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()
    if was_enabled:gc.enable()

@pytest.fixture(autouse=True, scope="session")
def offline_test_boundary():
    """Ordinary tests cannot connect; only the fixed offline harness may launch."""
    import socket
    monkeypatch = pytest.MonkeyPatch()
    # Spawned external-service workers must inherit the same no-network boundary.
    monkeypatch.setenv('XHS_OFFLINE_SERVICES','1')
    original_connect = socket.socket.connect
    original_getaddrinfo = socket.getaddrinfo
    from DrissionPage import WebPage as original_webpage
    def owned_socketpair(family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0):
        # Windows asyncio needs a self-pipe. Only connect the sockets made here;
        # never whitelist arbitrary localhost ports or temporarily lift the gate.
        if family != socket.AF_INET or type != socket.SOCK_STREAM or proto != 0:
            raise ValueError('Only owned IPv4 stream socket pairs are allowed')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            client = socket.socket()
            client.settimeout(5)
            try:
                original_connect(client, listener.getsockname())
                server, _ = listener.accept()
                if server.getpeername() != client.getsockname():
                    server.close()
                    raise RuntimeError('Unexpected self-pipe peer')
                client.settimeout(None)
                return server, client
            except BaseException:
                client.close()
                raise
    monkeypatch.setattr(socket, 'socketpair', owned_socketpair)
    def denied(*args, **kwargs):
        raise RuntimeError('普通测试禁止网络和真实浏览器；请使用模拟适配器。')
    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(socket.socket, 'connect_ex', denied)
    monkeypatch.setattr(socket.socket, 'sendto', denied)
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    from playwright.sync_api import BrowserType
    from playwright.async_api import BrowserType as AsyncBrowserType
    original_launch = BrowserType.launch
    original_persistent = BrowserType.launch_persistent_context
    original_cdp = BrowserType.connect_over_cdp
    for cls in (BrowserType, AsyncBrowserType):
        for method in ('launch', 'launch_persistent_context', 'connect', 'connect_over_cdp'):
            monkeypatch.setattr(cls, method, denied)

    from offline_browser import OfflineHarness
    yield OfflineHarness(original_launch, original_persistent, original_cdp,
                         original_connect, original_getaddrinfo, original_webpage)
    monkeypatch.undo()
