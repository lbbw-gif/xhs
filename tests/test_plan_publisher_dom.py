from contextlib import contextmanager
import pytest
from test_xhs_page import chromium,page
from xhs_assistant.integrations.plan_publisher import PlanPublisher,PlanWindowError,PlanXhsPage

ACCOUNT=dict(sequence=1,profile_id='offline-only',base_url='http://127.0.0.1:54345',identity_mode='window')


@pytest.mark.parametrize('success',[False,True])
def test_only_owned_new_page_may_close(page,success):
    context=page.context
    page.get_by_placeholder('填写标题会有更多赞哦').fill('existing draft untouched')
    adapter=PlanPublisher(ACCOUNT,lambda:success)
    @contextmanager
    def browser(*_):yield context
    adapter.browser=browser
    before=list(context.pages)
    with adapter.connect(ACCOUNT) as current:
        owned=current.wrapped.page
        assert owned not in before and owned is adapter.owned_page
        assert page.get_by_placeholder('填写标题会有更多赞哦').input_value()=='existing draft untouched'
    assert owned.is_closed()==success
    assert not page.is_closed()
    with adapter.connect(ACCOUNT) as second:
        assert second.wrapped.page is not owned
        assert page.get_by_placeholder('填写标题会有更多赞哦').input_value()=='existing draft untouched'


def test_identity_mismatch_does_not_create_page(page):
    adapter=PlanPublisher(ACCOUNT,lambda:False)
    @contextmanager
    def browser(*_):yield page.context
    adapter.browser=browser
    bad=dict(ACCOUNT,sequence=2)
    with pytest.raises(PlanWindowError):
        with adapter.connect(bad):pass
    assert len(page.context.pages)==1


def test_validation_overlay_holds_window_without_interaction(page):
    wrapped=PlanXhsPage(page,None,ACCOUNT)
    page.evaluate("document.body.insertAdjacentHTML('beforeend','<div role=dialog>请完成验证</div>')")
    with pytest.raises(PlanWindowError):wrapped.guard('test')
    assert page.locator('[role=dialog]').inner_text()=='请完成验证'


def test_navigation_failure_keeps_new_page_and_existing_draft(page):
    adapter=PlanPublisher(ACCOUNT,lambda:False)
    @contextmanager
    def browser(*_):yield page.context
    adapter.browser=browser
    page.context.route('**/*',lambda route:route.abort())
    with pytest.raises(PlanWindowError):
        with adapter.connect(ACCOUNT):pytest.fail('navigation must fail')
    assert not adapter.owned_page.is_closed()
    assert not page.is_closed() and len(page.context.pages)==2


def test_close_failure_only_logs_and_preserves_success(page,monkeypatch):
    logs=[];adapter=PlanPublisher(ACCOUNT,lambda:True,logs.append)
    @contextmanager
    def browser(*_):yield page.context
    adapter.browser=browser
    with adapter.connect(ACCOUNT) as current:
        def fail():raise RuntimeError('offline close failure')
        monkeypatch.setattr(current.wrapped.page,'close',fail)
    assert len(logs)==1 and '不会重发' in logs[0]
    assert not adapter.owned_page.is_closed() and not page.is_closed()
