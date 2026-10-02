from types import SimpleNamespace
import pytest
from test_xhs_page import chromium,page
from xhs_assistant.integrations.workbench_publisher import PublishingPage
from xhs_assistant.browser_fill import FillError


def prepare(page):
    page.set_content('''<div>发布失败：这是笔记里的文字，不是回执</div><div>发布成功</div>
        <div class="custom-switch-card"><span>定时发布</span><input type="checkbox"></div>
        <xhs-publish-btn submit-text="发布" submit-disabled="false" submit-loading="false"></xhs-publish-btn>
        <div id="result"></div>''')
    page.evaluate('''()=>{window.clicks=0;const host=document.querySelector('xhs-publish-btn');
      host.attachShadow({mode:'closed'}).innerHTML='<button class="ce-btn bg-red">发布</button>';
      const node=host; // store only test state, not a production hook
    }''')
    # CDP binding clicks the closed component; outer click bubbles to the host.
    page.locator('xhs-publish-btn').evaluate("e=>e.onclick=()=>window.clicks++")
    wrapped=SimpleNamespace(page=page,verify=lambda snapshot:{'verified':True})
    publisher=PublishingPage(wrapped);publisher.verify({'draft_id':'synthetic'})
    return publisher


def response(origin='https://edith.xiaohongshu.com',success=True):
    return SimpleNamespace(url=origin+'/web_api/sns/v2/note',status=200,
        request=SimpleNamespace(method='POST',resource_type='xhr'),
        json=lambda:{'success':success,'data':{'id':'0123456789abcdef01234567'}})


def test_real_component_success_response_and_no_duplicate(page):
    p=prepare(page)
    try:
        p.prepare_submit();assert p.read_result() is None
        p.submit();assert page.evaluate('clicks')==1
        p.observe_response(response())
        page.goto('https://creator.xiaohongshu.com/publish/success')
        page.set_content('发布成功')
        result=p.wait_result();assert result.state=='succeeded' and result.note_id=='0123456789abcdef01234567'
        with pytest.raises(FillError):p.submit()
    finally:p.close()


def test_no_id_remains_uncertain_and_analytics_are_not_receipts(page):
    p=prepare(page)
    try:
        p.prepare_submit();p.submit();p.observe_response(response('https://t2.xiaohongshu.com'))
        assert not p.responses
        page.goto('https://creator.xiaohongshu.com/publish/success');page.set_content('发布成功')
        p.controls.timeout=.05
        assert p.wait_result().state=='uncertain'
    finally:p.close()


def test_existing_article_failure_text_is_not_receipt_but_new_error_is(page):
    p=prepare(page)
    try:
        p.prepare_submit();p.submit();assert p.read_result() is None
        page.locator('#result').evaluate("e=>e.innerText='发布失败：图片上传未完成'")
        assert p.wait_result().state=='failed'
    finally:p.close()


def test_schedule_or_changed_verification_blocks_submit(page):
    p=prepare(page)
    try:
        page.locator('input').check()
        with pytest.raises(FillError,match='立即发布'):p.prepare_submit()
        page.locator('input').uncheck();p.wrapped.verify=lambda _: {'verified':False}
        with pytest.raises(FillError,match='变化'):p.prepare_submit()
        assert page.evaluate('clicks')==0
    finally:p.close()
