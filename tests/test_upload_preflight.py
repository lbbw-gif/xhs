"""The account header mounts before the SPA image uploader in the real page."""
import pytest

from test_xhs_page import chromium, page
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.xhs_page import XhsPage, read_account


def adapter(page):
    page.locator('.tiptap').evaluate('e=>e.remove()')
    return XhsPage(page, page, read_account(page))


@pytest.mark.parametrize('initial', ['absent', 'disabled'])
def test_waits_for_late_or_disabled_uploader(page, initial):
    target = adapter(page)
    page.evaluate('''initial => {
        const input = document.querySelector('input[type=file]');
        if(initial === 'absent') input.remove(); else input.disabled = true;
        setTimeout(()=>{input.disabled=false;document.body.append(input);},350);
        window.selections=0;input.onchange=()=>selections++;
    }''', initial)
    assert target.inspect(timeout=2) == {'account_id': 'account-1', 'empty': True, 'ready': True}
    assert page.evaluate('selections') == 0


def test_missing_control_times_out_without_upload(page):
    target = adapter(page)
    page.locator('input[type=file]').evaluate('e=>e.remove()')
    with pytest.raises(FillError, match='等待超时.*尚未上传'):
        target.inspect(timeout=.3)
    assert page.locator('.img-container').count() == 0


def test_stop_during_mount_wait(page):
    target = adapter(page)
    page.locator('input[type=file]').evaluate('e=>e.remove()')
    calls = []
    def checkpoint(stage):
        calls.append(stage)
        if len(calls) == 2: raise FillError('用户停止')
    target.set_checkpoint(checkpoint)
    with pytest.raises(FillError, match='用户停止'): target.inspect(timeout=2)
    assert len(calls) == 2


def test_content_appearing_while_waiting_is_preserved(page):
    target = adapter(page)
    page.evaluate('''() => {
        document.querySelector('input[type=file]').remove();
        setTimeout(()=>{images.innerHTML='<div class="img-container"><img class="img preview"></div>';},100);
    }''')
    assert target.inspect(timeout=2)['empty'] is False
    assert page.locator('.img-container').count() == 1


def test_ambiguous_controls_fail_without_selecting(page):
    target = adapter(page)
    page.evaluate("document.body.append(document.querySelector('input[type=file]').cloneNode(true))")
    with pytest.raises(FillError, match='多个图片上传控件'): target.inspect(timeout=2)


def test_account_change_while_waiting_stops(page):
    target = adapter(page)
    page.evaluate('''() => {
        document.querySelector('input[type=file]').remove();
        setTimeout(()=>document.querySelector('.name-box').innerText='另一账号',100);
    }''')
    with pytest.raises(FillError, match='账号已变化'): target.inspect(timeout=2)
