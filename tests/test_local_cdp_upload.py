"""Exercise production CDP attachment, not just Playwright-launched pages."""
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path

from PIL import Image
import pytest
from playwright.sync_api import Error, TimeoutError as BrowserTimeout

from test_xhs_page import chromium, page, HTML
from xhs_assistant.integrations.bitbrowser import BitBrowser
from xhs_assistant.integrations.xhs_page import XhsAdapter, XhsPage, PUBLISH, read_account
from xhs_assistant.browser_fill import FillError


def test_production_cdp_connection_uploads_over_50_mib(chromium, tmp_path, monkeypatch):
    executable = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files'))/'Google/Chrome/Application/chrome.exe'
    profile = tmp_path/'profile'
    owner = chromium.browser_type.launch_persistent_context(str(profile), executable_path=str(executable),
                headless=True, args=['--remote-debugging-port=0'])
    try:
        port = (profile/'DevToolsActivePort').read_text().splitlines()[0]
        endpoint = f'http://127.0.0.1:{port}'
        files = []
        for i in range(3):
            data = BytesIO()
            Image.new('RGB', (2048, 3072), (i*70, 100, 150)).save(data, format='PNG', compress_level=0)
            path = tmp_path/f'{i:02d}.png'; path.write_bytes(data.getvalue())
            files.append(dict(name=path.name, mimeType='image/png', buffer=data.getvalue(), source_path=str(path)))
        assert sum(len(f['buffer']) for f in files) > 50*1024**2
        # Confirm the previous CDP defaults reproduce the actual failure.
        legacy = chromium.browser_type.connect_over_cdp(endpoint)
        probe = legacy.contexts[0].new_page()
        probe.route('**/*', lambda r: r.fulfill(content_type='text/html', body=HTML))
        probe.goto(PUBLISH)
        with pytest.raises(Error, match='not co-located'):
            probe.locator('input[type=file]').set_input_files([f['source_path'] for f in files])
        probe.close()
        # Exercise the production adapter so removing is_local regresses this test.
        monkeypatch.setattr(BitBrowser, 'open_profile', lambda self, identity: endpoint)
        def run_adapter():
            with XhsAdapter().browser('http://127.0.0.1:54345', 'isolated-profile') as context:
                probe = context.new_page()
                try:
                    probe.route('**/*', lambda r: r.fulfill(content_type='text/html', body=HTML))
                    probe.goto(PUBLISH)
                    probe.evaluate("window.selections=0;document.querySelector('input[type=file]').addEventListener('change',()=>selections++)")
                    adapter = XhsPage(probe, probe, read_account(probe))
                    adapter.upload(files)
                    assert probe.evaluate('selections') == 1
                    assert adapter.image_hashes() == [hashlib.sha256(f['buffer']).hexdigest() for f in files]
                    assert probe.evaluate('window.submitted===true') is False
                finally:
                    probe.close()
        # The app owns its sync Playwright driver on a background thread too.
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(run_adapter).result(timeout=30)
        assert not owner.pages[0].is_closed()  # Disconnect must leave the owning browser alive.
        assert all(Path(f['source_path']).read_bytes() == f['buffer'] for f in files)
    finally:
        owner.close()  # Only this test's own isolated browser.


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
