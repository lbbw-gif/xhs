"""Negative checks use reserved example domains and reject every transport."""
import pytest
from playwright.sync_api import Error
from test_xhs_page import chromium, page


def test_synthetic_page_blocks_fetch_websocket_and_service_worker(page):
    results = page.evaluate('''async () => {
      const fetches = await Promise.all([
        'https://example.invalid/private', 'http://127.0.0.1:54345/browser/list'
      ].map(url => fetch(url, {signal: AbortSignal.timeout(1500)}).then(() => 'connected', () => 'blocked')));
      const worker = await Promise.race([navigator.serviceWorker.register('/worker.js')
        .then(value => value ? 'registered' : 'blocked', () => 'blocked'),
        new Promise(resolve => setTimeout(() => resolve('inactive'), 500))]);
      const ws = await new Promise(resolve => {
        let ws;
        try { ws = new WebSocket('ws://127.0.0.1:54345/not-a-browser'); }
        catch (_) { resolve('blocked'); return; }
        ws.onopen = () => resolve('connected');
        ws.onclose = ws.onerror = () => resolve('blocked');
        setTimeout(() => resolve('timeout'), 2000);
      });
      return {fetches, worker, ws, online: navigator.onLine};
    }''')
    assert results['fetches'] == ['blocked', 'blocked']
    assert results['worker'] in ('blocked', 'inactive')
    assert results['ws'] == 'blocked'
    assert page.context.service_workers == []


def test_route_removal_cannot_enable_network_and_contexts_start_clean(chromium):
    first = chromium.new_context()
    second = chromium.new_context()
    try:
        first.add_cookies([dict(name='synthetic', value='one', url='https://example.invalid')])
        assert second.cookies() == []
        second.unroute_all()
        p = second.new_page()
        for url in ('https://example.invalid/', 'http://127.0.0.1:54345/'):
            with pytest.raises(Error, match='ERR_INTERNET_DISCONNECTED'):
                p.goto(url, timeout=3000)
    finally:
        first.close()
        second.close()


def test_windows_self_pipe_does_not_allow_arbitrary_connections():
    import socket
    left, right = socket.socketpair()
    try:
        left.sendall(b'local')
        assert right.recv(5) == b'local'
        with socket.socket() as other:
            with pytest.raises(RuntimeError, match='普通测试禁止'):
                other.connect(left.getsockname())
    finally:
        left.close()
        right.close()


def test_proxy_fails_closed_even_if_context_offline_is_accidentally_removed(chromium):
    import socket
    # Our own canary only: never probe an existing localhost service.
    with socket.socket() as canary:
        canary.bind(('127.0.0.1', 0))
        canary.listen(1)
        canary.settimeout(0.2)
        context = chromium.new_context()
        try:
            context.unroute_all()
            context.set_offline(False)
            with pytest.raises(Error, match='ERR_PROXY_CONNECTION_FAILED'):
                context.new_page().goto(f'http://127.0.0.1:{canary.getsockname()[1]}/', timeout=3000)
            with pytest.raises(TimeoutError):
                connection, _ = canary.accept()
                connection.close()
        finally:
            context.close()
