"""Selected-window production adapter; no connection until explicit GUI action."""
from contextlib import contextmanager
from urllib.parse import urlsplit
import time
from .track_browser import TrackBrowserAdapter
from .xhs_page import image_publish_page
from .shadow_publish_button import ShadowPublishButton
from .publication_controls import PublicationControls
from ..browser_fill import FillError
from ..publication import PublicationResult
from ..publication_receipt import classify_receipt


class PublishingPage:
    def __init__(self,wrapped):
        self.wrapped=wrapped;self.snapshot=None;self.controls=None
        self.responses=[];self.success_page='';self.submitted_at=None
        self.before_lines=set()
        self.button=None
        wrapped.page.on('response',self.observe_response)

    def __getattr__(self,name):return getattr(self.wrapped,name)

    def verify(self,snapshot):
        result=self.wrapped.verify(snapshot)
        if result.get('verified'):self.snapshot=snapshot
        return result

    def observe_response(self,response):
        if not self.controls or not self.controls.clicked:return
        url=urlsplit(response.url)
        if (url.scheme!='https' or url.hostname!='edith.xiaohongshu.com' or url.path!='/web_api/sns/v2/note'
            or response.request.method!='POST' or response.request.resource_type not in ('fetch','xhr')):return
        record={'origin':'https://edith.xiaohongshu.com','path':url.path,'http_status':response.status}
        try:
            value=response.json();data=value.get('data')
            record['receipt_fields']={'success':value.get('success'),
                                     'data':{'id':data.get('id')} if isinstance(data,dict) else {}}
        except Exception:record['receipt_fields']={}
        self.responses.append(record)

    def prepare_submit(self):
        if not self.snapshot:raise FillError('缺少图文回读结果，未提交。')
        if not self.wrapped.verify(self.snapshot).get('verified'):
            raise FillError('提交前图文、账号或商品已变化，未提交。')
        # This workbench implements immediate publication only.
        schedule=self.wrapped.page.get_by_text('定时发布',exact=True)
        if schedule.count()!=1:raise FillError('无法核对定时发布设置，未提交。')
        checkbox=schedule.locator('xpath=ancestor::div[contains(concat(" ",normalize-space(@class)," ")," custom-switch-card ")]').locator('input[type=checkbox]')
        if checkbox.count()!=1 or checkbox.is_checked():raise FillError('请关闭页面定时发布；当前工作台仅支持立即发布。')
        self.before_lines=set(self.wrapped.page.locator('body').inner_text().splitlines())
        self.button=ShadowPublishButton(self.wrapped.page)
        self.controls=PublicationControls(self.wrapped.page,self.button,self.read_result,timeout=45)
        self.controls.prepare_submit()

    def read_result(self):
        p=self.wrapped.page;text=p.locator('body').inner_text();url=urlsplit(p.url)
        if url.hostname=='creator.xiaohongshu.com' and url.path=='/publish/success' and '发布成功' in text:
            self.success_page=p.url
        if not self.controls or not self.controls.clicked:
            return PublicationResult('uncertain',message='当前页面已有发布结果，未重复提交。') if self.success_page else None
        new_text='\n'.join(line for line in text.splitlines() if line not in self.before_lines)
        result=classify_receipt('发布成功' if self.success_page else new_text,[],self.responses,self.success_page or p.url)
        # Allow the response callback to finish and keep the success-page evidence
        # across its five-second automatic return. Never infer success from an empty editor.
        if result and result.state=='uncertain' and self.success_page:return None
        return result

    def submit(self):
        self.submitted_at=time.monotonic();self.controls.submit()

    def wait_result(self):
        result=self.controls.wait_result()
        if result.state=='uncertain' and self.success_page:
            return PublicationResult('uncertain',message='页面显示发布成功，但未取得唯一笔记 ID；请核实，禁止自动重发。')
        return result

    def close(self):
        self.wrapped.page.remove_listener('response',self.observe_response)
        if self.button:
            try:self.button.close()
            except Exception:pass


class WorkbenchPublisher(TrackBrowserAdapter):
    publication_enabled=True
    def __init__(self,account):
        super().__init__(account['sequence']);self.expected_account=dict(account)

    @contextmanager
    def connect(self,account):
        if account!=self.expected_account:raise FillError('发布账号发生变化，未连接。')
        with super().connect(account) as wrapped:
            if len([p for p in wrapped.page.context.pages if image_publish_page(p)])!=1:
                raise FillError('所选窗口存在多个图文发布页，请保留一个后再操作。')
            page=PublishingPage(wrapped)
            try:yield page
            finally:page.close()
