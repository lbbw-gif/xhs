"""Explicit window-4-only UI entry. Generic adapters remain blocked."""
from contextlib import contextmanager
from .bitbrowser import BitBrowser
from .xhs_page import XhsAdapter
from .local_cdp import connect_local_browser
from ..browser_fill import FillError

BASE = 'http://127.0.0.1:54345'


class Window4Client(BitBrowser):
    def __init__(self, base_url=BASE):
        if base_url.rstrip('/') != BASE: raise FillError('真实测试仅允许本机默认接口的 4 号窗口。')
        super().__init__(BASE)

    def _post(self, endpoint, payload):
        if endpoint == '/browser/list':
            if set(payload) != {'page','pageSize'}: raise FillError('窗口查询参数不符合限定范围。')
            return self._request(endpoint, payload)
        if endpoint == '/browser/open':
            matches = [p for p in self.profiles() if str(p['seq']) == '4']
            if len(matches) != 1 or payload != {'id':matches[0]['id']}:
                raise FillError('只允许打开唯一的 4 号窗口；窗口映射已变化或不匹配。')
            return self._request(endpoint, payload)
        raise FillError('本次真实测试不允许该浏览器操作。')


class Window4Adapter(XhsAdapter):
    @contextmanager
    def browser(self, base_url, profile_id):
        from playwright.sync_api import sync_playwright
        endpoint = Window4Client(base_url).open_profile(profile_id)
        with sync_playwright() as pw:
            browser = connect_local_browser(pw.chromium, endpoint)
            if len(browser.contexts) != 1: raise FillError('4 号窗口的浏览器上下文不唯一，已停止。')
            yield browser.contexts[0]
            # Disconnect driver only; retain user's browser and editor.

    def bind(self):
        matches = [p for p in Window4Client().profiles() if str(p['seq']) == '4']
        if len(matches) != 1: raise FillError('未找到唯一的 4 号窗口。')
        profile = matches[0]['id']
        return dict(base_url=BASE, profile_id=profile, sequence=4, **self.account(BASE,profile))
