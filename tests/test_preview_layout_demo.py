from pathlib import Path
import json
import socket
from playwright.sync_api import sync_playwright
from offline_browser import launch_offline, OfflineBrowser


def test_preview_layout(offline_test_boundary, tmp_path):
    folder = Path('prototypes/preview-layout-demo')
    if (folder / 'index.html').exists():
        source = (folder / 'index.html').read_text(encoding='utf-8')
    else:
        import base64
        from io import BytesIO
        from PIL import Image
        stream = BytesIO()
        Image.new('RGB', (120, 160), '#a3c0b1').save(stream, format='PNG')
        photo = 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode()
        source = (folder / 'demo.template.html').read_text(encoding='utf-8').replace(
            '__DEMO_ASSETS__', json.dumps({'notes': [[photo] * 4], 'product': [photo]}))
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(pw, offline_test_boundary, Path('C:/Program Files/Google/Chrome/Application/chrome.exe'), proxy.getsockname()[1])
        try:
            page = OfflineBrowser(browser).new_context().new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.set_viewport_size({'width': 1440, 'height': 900})
            page.set_content(source)
            assert page.locator('.card').count() == 4
            assert page.locator('.card').last.bounding_box()['y'] + page.locator('.card').last.bounding_box()['height'] < page.locator('#image-footer').bounding_box()['y']
            page.screenshot(path=str(tmp_path / 'images.png'))
            page.locator('[data-open="2"]').first.click()
            assert page.locator('#compare').is_visible()
            page.locator('#next-image').click()
            assert '4 / 4' in page.locator('#dialog-title').inner_text()
            page.locator('#close').click()
            page.locator('#pending').click()
            assert page.locator('.empty').count() == 4
            page.locator('#simulate').click()
            page.locator('#select-all').click()
            page.locator('#adopt').click()
            assert page.locator('option:checked').all_text_contents() == ['版本 1 · 已采用'] * 4
            page.locator('[data-check="1"]').check()
            page.locator('#feedback').fill('耳饰缩小一些')
            page.locator('#redo').click()
            assert page.locator('[data-version="1"]').input_value() == '2'
            page.locator('[data-version="1"]').select_option('1')
            page.locator('[data-tab="copy"]').click()
            page.locator('#topics').fill('#银饰 #日常穿搭')
            assert page.locator('#preview-topics').inner_text() == '#银饰\n#日常穿搭'
            page.locator('#title').fill('<测试标题>')
            assert page.locator('#preview-title').inner_text() == '<测试标题>'
            page.screenshot(path=str(tmp_path / 'copy.png'))
            page.locator('#topics').fill('')
            assert page.locator('#preview-topics').inner_text() == '暂无话题'
            for width in (1180, 960, 680, 420):
                page.set_viewport_size({'width': width, 'height': 820})
                for tab in ('copy', 'images'):
                    page.locator(f'[data-tab="{tab}"]').click()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors
        finally:
            browser.close()
