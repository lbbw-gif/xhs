"""Original E04 JS on an owned temporary Chrome and synthetic DOM only."""
from pathlib import Path
import socket
import pytest
from playwright.sync_api import sync_playwright
from offline_browser import OfflineBrowser, launch_offline
from xhs_assistant.caopanshou_core.page_scripts import UPLOAD_PAGE_STYLE, PRODUCT_MODAL_STYLE, CURSOR_SCRIPT
from xhs_assistant.caopanshou_core.products import RESET_MODAL


@pytest.fixture
def local_page(offline_test_boundary):
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1',0))
        browser=launch_offline(pw,offline_test_boundary,
            Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),proxy.getsockname()[1])
        context=OfflineBrowser(browser).new_context()
        page=context.new_page()
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        try:
            yield page
            assert not errors
        finally:
            browser.close()


def test_original_overlay_style_keeps_unrelated_input_and_cursor_nonblocking(local_page):
    page=local_page
    page.set_content('''<div id="creator-feedback-wrapper">feedback</div>
      <div class="cover-example-popover">cover</div><div class="chat-fab-wrap">chat</div>
      <div class="chat-drawer-overlay">drawer</div><div class="pk-cover-guide-popover">guide</div>
      <div class="d-popover"><span class="feature-guide">feature</span></div>
      <div class="d-popover-tooltip">tooltip</div><input placeholder="填写标题会有更多赞哦">''')
    page.evaluate('()=>{'+UPLOAD_PAGE_STYLE+'}')
    assert page.locator('body > div:visible').count()==0
    assert page.locator('input').is_visible()
    page.evaluate('()=>{'+CURSOR_SCRIPT+'}')
    page.mouse.move(123,145)
    assert page.locator('#__pointer__').evaluate('(e)=>[e.style.left,e.style.top,e.style.pointerEvents]')==['123px','145px','none']
    page.locator('input').fill('合成页面测试')
    assert page.locator('input').input_value()=='合成页面测试'


def test_original_product_style_reset_restores_local_modal_dimensions(local_page):
    page=local_page
    page.set_content('<style>.d-modal{width:200px;height:100px}</style><div class="d-modal">商品</div>')
    page.evaluate('()=>{'+PRODUCT_MODAL_STYLE+'}')
    assert page.locator('.d-modal').evaluate('(e)=>e.getBoundingClientRect().width')==page.evaluate('innerWidth')
    assert page.locator('#product_modal').count()==1
    page.evaluate('()=>{'+RESET_MODAL+'}')
    assert page.locator('#product_modal').count()==0
    assert page.locator('.d-modal').evaluate('(e)=>e.getBoundingClientRect().width')==200
