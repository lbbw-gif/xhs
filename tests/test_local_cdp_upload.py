"""Exercise production CDP attachment, not just Playwright-launched pages."""
from io import BytesIO
import hashlib
from pathlib import Path

from PIL import Image
import pytest
from playwright.sync_api import Error, TimeoutError as BrowserTimeout

from test_xhs_page import chromium, page, HTML
from xhs_assistant.integrations.xhs_page import XhsPage, PUBLISH, read_account
from xhs_assistant.browser_fill import FillError


def test_production_cdp_connection_uploads_over_50_mib(offline_test_boundary, tmp_path):
    from offline_browser import serve_document
    from xhs_assistant.integrations.local_cdp import connect_local_browser
    with offline_test_boundary.owned_cdp(tmp_path) as owned:
        files = []
        for i in range(3):
            data = BytesIO()
            Image.new('RGB', (2048, 3072), (i*70, 100, 150)).save(data, format='PNG', compress_level=0)
            path = tmp_path/f'{i:02d}.png'; path.write_bytes(data.getvalue())
            files.append(dict(name=path.name, mimeType='image/png', buffer=data.getvalue(), source_path=str(path)))
        assert sum(len(f['buffer']) for f in files) > 50*1024**2
        legacy = owned.connect_over_cdp(owned.endpoint)
        context = legacy.contexts[0]
        serve_document(context, HTML)
        probe = context.new_page(); probe.goto(PUBLISH)
        with pytest.raises(Error, match='not co-located'):
            probe.locator('input[type=file]').set_input_files([f['source_path'] for f in files])
        probe.close()
        # The real window-4 adapter calls this same production attachment helper.
        browser = connect_local_browser(owned, owned.endpoint)
        context = browser.contexts[0]
        serve_document(context, HTML)
        probe = context.new_page()
        try:
            probe.goto(PUBLISH)
            probe.evaluate("window.selections=0;document.querySelector('input[type=file]').addEventListener('change',()=>selections++)")
            adapter = XhsPage(probe, probe, read_account(probe))
            adapter.upload(files)
            assert probe.evaluate('selections') == 1
            assert adapter.image_hashes() == [hashlib.sha256(f['buffer']).hexdigest() for f in files]
            assert probe.evaluate('window.submitted===true') is False
        finally:
            probe.close()
        assert not owned.owner.pages[0].is_closed()
        assert all(Path(f['source_path']).read_bytes() == f['buffer'] for f in files)


def test_owned_cdp_rejects_other_endpoints_and_expired_owner(offline_test_boundary, tmp_path):
    with offline_test_boundary.owned_cdp(tmp_path) as owned:
        for endpoint in ('http://127.0.0.1:54345', 'http://127.0.0.1:9222',
                         'https://example.com', owned.endpoint + '-changed'):
            with pytest.raises(RuntimeError, match='not the live instance'):
                owned.connect_over_cdp(endpoint)
        with pytest.raises(FileExistsError):
            with offline_test_boundary.owned_cdp(tmp_path):
                pytest.fail('must not reuse a profile')
    with pytest.raises(RuntimeError, match='not the live instance'):
        owned.connect_over_cdp(owned.endpoint)


def test_owned_cdp_proxy_blocks_own_canary_even_without_routes(offline_test_boundary, tmp_path):
    import socket
    with offline_test_boundary.owned_cdp(tmp_path) as owned, socket.socket() as canary:
        canary.bind(('127.0.0.1', 0)); canary.listen(1); canary.settimeout(.2)
        browser = owned.connect_over_cdp(owned.endpoint, is_local=True)
        context = browser.contexts[0]
        assert context.cookies() == []
        assert context.service_workers == []
        owned.owner.unroute_all()
        context.unroute_all()
        probe = context.new_page()
        address = f'http://127.0.0.1:{canary.getsockname()[1]}/'
        with pytest.raises(Error, match='ERR_INTERNET_DISCONNECTED'):
            probe.goto(address, timeout=3000)
        owned.owner.set_offline(False)
        context.set_offline(False)
        with pytest.raises(Error, match='ERR_PROXY_CONNECTION_FAILED'):
            probe.goto(address, timeout=3000)
        with pytest.raises(TimeoutError):
            connection, _ = canary.accept()
            connection.close()


@pytest.mark.parametrize('error,message', [
    (Error('Cannot transfer files larger than 50Mb to a browser not co-located with the server'), '同机'),
    (Error('Cannot set buffer larger than 50Mb'), '内存提交'),
    (BrowserTimeout('Timeout 45000ms exceeded'), '提交超时'),
    (Error('Target page, context or browser has been closed'), '连接已关闭'),
    (Error('Cookie: secret-token'), '提交未完成'),
])
def test_upload_errors_explain_known_causes_without_leaking_raw_text(page, tmp_path, monkeypatch, error, message):
    path = tmp_path/'test.png'; Image.new('RGB', (16,16), 'red').save(path)
    def fail(*args, **kwargs): raise error
    monkeypatch.setattr(type(page.locator('input')), 'set_input_files', fail)
    adapter = XhsPage(page, page, read_account(page))
    with pytest.raises(FillError, match=message) as exc:
        adapter.upload([dict(name=path.name, buffer=path.read_bytes(), source_path=str(path))])
    assert 'secret-token' not in str(exc.value)
    assert page.locator('.img-container').count() == 0
