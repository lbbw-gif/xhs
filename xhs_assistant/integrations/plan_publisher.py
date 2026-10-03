"""Own exactly one new page per plan attempt; never adopt existing browser pages."""
from contextlib import contextmanager
import re
from ..browser_fill import FillError
from .track_browser import TrackBrowserAdapter
from .workbench_publisher import PublishingPage
from .xhs_page import XhsPage, PUBLISH, image_publish_page


class PlanWindowError(FillError):
    failure_scope='window'


class PlanXhsPage(XhsPage):
    def guard(self,stage):
        self.checkpoint(stage)
        if not image_publish_page(self.page):raise PlanWindowError('发布页已离开，可能需要登录或重新核对窗口。')
        challenges=self.page.locator('[role="dialog"]').filter(has_text=re.compile('安全验证|滑块验证|请完成验证|登录'))
        frames=self.page.locator('iframe[src*="captcha"], iframe[src*="verify"]')
        if any(node.is_visible() for node in challenges.all()+frames.all()):
            raise PlanWindowError('页面要求登录或验证，请人工处理后重新核对窗口。')


class PlanPublishingPage(PublishingPage):
    def submit(self):
        try:return super().submit()
        except Exception as exc:
            if self.wrapped.page.is_closed() or not self.wrapped.page.context.browser.is_connected():
                raise PlanWindowError('提交时连接中断，请核实该篇结果。') from exc
            raise

    def wait_result(self):
        try:result=super().wait_result()
        except Exception as exc:
            if self.wrapped.page.is_closed() or not self.wrapped.page.context.browser.is_connected():
                raise PlanWindowError('等待回执时连接中断，请核实该篇结果。') from exc
            raise
        if result.state=='uncertain' and (self.wrapped.page.is_closed() or not self.wrapped.page.context.browser.is_connected()):
            raise PlanWindowError('提交后连接中断，请核实该篇结果。')
        return result

    def inspect(self):
        try:
            status=self.wrapped.inspect()
            if not status.get('ready') or not status.get('empty'):
                raise PlanWindowError('新建页面未就绪或已有内容，请检查登录、验证和窗口。')
            return status
        except Exception as exc:
            raise PlanWindowError('无法核对新建发布页，请检查该窗口。') from exc


class PlanPublisher(TrackBrowserAdapter):
    publication_enabled=True

    def __init__(self, account, persisted_success, log=lambda message:None):
        super().__init__(account['sequence']);self.expected_account=dict(account)
        self.persisted_success=persisted_success;self.log=log

    @contextmanager
    def connect(self, account):
        if account!=self.expected_account:raise PlanWindowError('窗口身份变化，未连接。')
        entered=False
        try:
            with self.browser(account['base_url'],account['profile_id']) as context:
                page=context.new_page()
                self.owned_page=page
                page.goto(PUBLISH,wait_until='domcontentloaded',timeout=30000)
                page.set_default_timeout(12000);page.bring_to_front()
                wrapped=PlanPublishingPage(PlanXhsPage(page,None,{**account,'identity_mode':'window','account_id':'','account_name':''}))
                if hasattr(self,'input_cpm'):wrapped.wrapped.input_cpm=self.input_cpm
                try:
                    entered=True
                    yield wrapped
                finally:
                    try:wrapped.close()
                    except Exception:self.log('页面监听清理失败，未改变发布结果。')
                    if self.persisted_success():
                        try:page.close()
                        except Exception:self.log('发布已成功保存，但本篇页面关闭失败；不会重发。')
        except Exception as exc:
            if not entered:raise PlanWindowError('无法建立独立发布页或窗口映射变化，请重新核对窗口。') from exc
            try:alive=not page.is_closed() and context.browser.is_connected()
            except Exception:alive=False
            if not alive:raise PlanWindowError('窗口连接已断开，后续任务暂停。') from exc
            raise
