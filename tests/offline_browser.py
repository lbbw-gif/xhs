"""Audited synthetic DOM harness. No account/profile/CDP endpoints are accepted."""
from urllib.parse import urlsplit
from contextlib import contextmanager
from pathlib import Path
import os
import socket
import time
import re
import weakref


OWNED_CONTEXTS = weakref.WeakSet()


class OfflineClipboard:
    """Headless browser's clipboard, never the user's Windows clipboard."""
    def __init__(self, page):
        if page.context not in OWNED_CONTEXTS:
            raise RuntimeError('Clipboard fixture requires an owned offline context')
        self.page = page

    def lease(self):
        from contextlib import nullcontext
        return nullcontext()

    def write(self, text):
        self.page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        self.page.evaluate('(text)=>navigator.clipboard.writeText(text)', text)
        return text

    def matches(self, token):
        # Chromium exposes Windows clipboard line endings as CRLF; compare
        # the same text convention without ignoring any other content change.
        actual = self.page.evaluate('()=>navigator.clipboard.readText()')
        return actual.replace('\r\n', '\n') == token.replace('\r\n', '\n')


class OfflineHarness:
    """Keep the ordinary gate closed; own every profile and endpoint we attach."""
    def __init__(self, launch, persistent, cdp, connect=None, resolve=None, webpage=None):
        self._launch = launch
        self._persistent = persistent
        self._cdp = cdp
        self._socket_connect, self._resolve, self._webpage = connect, resolve, webpage

    @contextmanager
    def owned_drission(self, directory, *, headed=False):
        """Attach only to the newly created profile's live DevTools endpoint.

        Network gate remains closed for every other address, including Bit API.
        This test helper accepts no endpoint, profile path, account or credentials.
        """
        import pytest
        from xhs_assistant.caopanshou_core.existing_instance import existing_options
        with self.owned_cdp(directory,headed=headed) as owned:
            endpoint = urlsplit(owned.endpoint)
            address = ('127.0.0.1', endpoint.port)
            prior_connect, prior_resolve = socket.socket.connect, socket.getaddrinfo
            active = [True]
            def resolve(host, port, *args, **kw):
                if active[0] and host == address[0] and str(port) == str(address[1]):
                    return self._resolve(host, port, *args, **kw)
                return prior_resolve(host, port, *args, **kw)
            def connect(sock, target):
                if active[0] and target == address:
                    return self._socket_connect(sock, target)
                return prior_connect(sock, target)
            def connect_ex(sock, target):
                try:
                    connect(sock, target)
                    return 0
                except OSError as exc:
                    return exc.errno
            page = None
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(socket, 'getaddrinfo', resolve)
                patch.setattr(socket.socket, 'connect', connect)
                patch.setattr(socket.socket, 'connect_ex', connect_ex)
                try:
                    opts = existing_options().set_address(f'{address[0]}:{address[1]}')
                    page = self._webpage(chromium_options=opts)
                    yield page
                finally:
                    if page is not None:
                        page.disconnect()
                    active[0] = False

    def __call__(self, *args, **kwargs):
        return self._launch(*args, **kwargs)

    @contextmanager
    def owned_cdp(self, directory, *, headed=False):
        from playwright.sync_api import sync_playwright
        # Never accept an existing profile or caller-supplied CDP address.
        profile = Path(directory).resolve() / 'owned-cdp-profile'
        profile.mkdir(exist_ok=False)
        executable = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
        with socket.socket() as proxy_guard, sync_playwright() as pw:
            proxy_guard.bind(('127.0.0.1', 0))
            owner = self._persistent(pw.chromium, str(profile), executable_path=str(executable),
                headless=not headed, viewport=None if headed else {'width':1280,'height':720},
                offline=True, service_workers='block', accept_downloads=False,
                proxy={'server': f'http://127.0.0.1:{proxy_guard.getsockname()[1]}'},
                args=offline_args() + ['--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1', '--force-device-scale-factor=1'])
            active = [True]
            try:
                isolate_context(owner)
                marker = profile / 'DevToolsActivePort'
                deadline = time.monotonic() + 10
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(.02)
                token = marker.read_text()
                port, path = token.splitlines()
                if not (port.isdigit() and 0 < int(port) < 65536 and
                        re.fullmatch(r'/devtools/browser/[a-zA-Z0-9-]+', path)):
                    raise RuntimeError('Invalid owned CDP endpoint')
                endpoint = f'ws://127.0.0.1:{port}{path}'
                original_cdp = self._cdp

                class OwnedConnection:
                    def connect_over_cdp(self, address, **kwargs):
                        if (not active[0] or address != endpoint or marker.read_text() != token
                                or not owner.pages or owner.pages[0].is_closed()):
                            raise RuntimeError('CDP endpoint is not the live instance owned by this test')
                        if set(kwargs) - {'is_local', 'timeout'}:
                            raise RuntimeError('Unsupported test connection options')
                        browser = original_cdp(pw.chromium, endpoint, **kwargs)
                        if len(browser.contexts) != 1:
                            raise RuntimeError('Owned context not unique')
                        isolate_context(browser.contexts[0])
                        return browser

                connection = OwnedConnection()
                connection.endpoint = endpoint
                connection.owner = owner
                yield connection
            finally:
                active[0] = False
                owner.close()


def offline_args():
    return [
        '--proxy-bypass-list=<-loopback>',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
        '--disable-background-networking', '--disable-quic',
        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
        '--disable-features=MediaRouter',
    ]


def isolate_context(context):
    OWNED_CONTEXTS.add(context)
    context.set_offline(True)
    context.route('**/*', lambda route: route.abort('blockedbyclient'))
    context.route_web_socket('**/*', lambda ws: None)
    context.add_init_script("window.WebSocket = class { constructor() { throw new Error('Offline test: WebSocket blocked'); } };")


class OfflineBrowser:
    def __init__(self, browser):
        self._browser = browser

    def new_context(self):
        context = self._browser.new_context(offline=True, service_workers='block',
                                            accept_downloads=False)
        OWNED_CONTEXTS.add(context)
        context.route('**/*', lambda route: route.abort('blockedbyclient'))
        # A routed socket never connects unless connect_to_server is called.
        context.route_web_socket('**/*', lambda ws: None)
        context.add_init_script("window.WebSocket = class { constructor() { throw new Error('Offline test: WebSocket blocked'); } };")
        return context


def serve_document(context, html):
    # The production URL is only a DOM guard fixture. Never forward a request.
    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if (request.method == 'GET' and request.resource_type == 'document'
                and url.scheme == 'https' and url.netloc == 'creator.xiaohongshu.com'
                and url.path in ('/publish/publish', '/publish/update', '/publish/success', '/new/home')):
            route.fulfill(content_type='text/html', body=html)
        else:
            route.abort('blockedbyclient')
    context.route('**/*', handle)


def launch_offline(pw, launch, executable, proxy_port):
    # Playwright launch creates an ephemeral profile and talks through a pipe.
    # A reserved, non-listening loopback port makes the proxy fail closed.
    return launch(pw.chromium, executable_path=str(executable), headless=True,
                  proxy={'server': f'http://127.0.0.1:{proxy_port}'}, args=offline_args())
