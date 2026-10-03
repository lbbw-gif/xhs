"""Explicit selected-window entry; generic browser access stays blocked."""
from contextlib import contextmanager
from .bitbrowser import BitBrowser
from .xhs_page import XhsAdapter
from .local_cdp import connect_local_browser
from .window4 import BASE
from ..browser_fill import FillError


class TrackBrowserClient(BitBrowser):
    def __init__(self, sequence, base_url=BASE):
        if type(sequence) is not int or not 0 < sequence <= 2147483647:
            raise FillError('请先选择已绑定的窗口序号。')
        if base_url.rstrip('/') != BASE:
            raise FillError('仅允许本机默认比特浏览器接口。')
        self.sequence = sequence
        super().__init__(BASE)

    def _post(self, endpoint, payload):
        if endpoint == '/browser/list' and set(payload) == {'page','pageSize'}:
            return self._request(endpoint, payload)
        if endpoint == '/browser/open':
            matches = [p for p in self.profiles() if str(p['seq']) == str(self.sequence)]
            if len(matches) != 1 or payload != {'id': matches[0]['id']}:
                raise FillError('窗口序号与环境标识不匹配或不唯一，已停止。')
            return self._request(endpoint, payload)
        raise FillError('该入口不允许此浏览器操作。')


class TrackBrowserAdapter(XhsAdapter):
    def __init__(self, sequence):
        self.sequence = sequence

    @contextmanager
    def browser(self, base_url, profile_id):
        from playwright.sync_api import sync_playwright
        endpoint = TrackBrowserClient(self.sequence, base_url).open_profile(profile_id)
        with sync_playwright() as pw:
            browser = connect_local_browser(pw.chromium, endpoint)
            if len(browser.contexts) != 1:
                raise FillError('浏览器上下文不唯一，已停止。')
            yield browser.contexts[0]

    def bind(self):
        matches = [p for p in TrackBrowserClient(self.sequence).profiles() if str(p['seq']) == str(self.sequence)]
        if len(matches) != 1:
            raise FillError(f'未找到唯一的 {self.sequence} 号窗口，请检查赛道绑定。')
        profile = matches[0]['id']
        with self.browser(BASE, profile):
            pass
        return dict(base_url=BASE, profile_id=profile, sequence=self.sequence, identity_mode='window', account_id='', account_name='')

    @contextmanager
    def connect(self, account):
        if account.get('sequence') != self.sequence:
            raise FillError('已连接账号与所选窗口序号不一致，请重新连接。')
        from .xhs_page import image_publish_page, PUBLISH, XhsPage
        with self.browser(account['base_url'], account['profile_id']) as context:
            candidates = [p for p in context.pages if image_publish_page(p)]
            if len(candidates)>1:raise FillError('所选窗口存在多个图文发布页，请保留一个后再操作。')
            if candidates:page=candidates[0]
            else:
                page=context.new_page();page.goto(PUBLISH,wait_until='domcontentloaded',timeout=30000)
            page.set_default_timeout(12000);page.bring_to_front()
            wrapped=XhsPage(page,None,{**account,'identity_mode':'window','account_id':'','account_name':''})
            if hasattr(self,'input_cpm'):wrapped.input_cpm=self.input_cpm
            yield wrapped
