"""Audited synthetic DOM harness. No account/profile/CDP endpoints are accepted."""
from urllib.parse import urlsplit


class OfflineBrowser:
    def __init__(self, browser):
        self._browser = browser

    def new_context(self):
        context = self._browser.new_context(offline=True, service_workers='block',
                                            accept_downloads=False)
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
                and url.path in ('/publish/publish', '/publish/update', '/new/home')):
            route.fulfill(content_type='text/html', body=html)
        else:
            route.abort('blockedbyclient')
    context.route('**/*', handle)


def launch_offline(pw, launch, executable, proxy_port):
    # Playwright launch creates an ephemeral profile and talks through a pipe.
    # A reserved, non-listening loopback port makes the proxy fail closed.
    return launch(pw.chromium, executable_path=str(executable), headless=True,
                  proxy={'server': f'http://127.0.0.1:{proxy_port}'}, args=[
                      '--proxy-bypass-list=<-loopback>',
                      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                      '--disable-background-networking', '--disable-quic',
                      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                      '--disable-features=MediaRouter',
                  ])
