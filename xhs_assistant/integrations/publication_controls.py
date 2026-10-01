"""One submit click and bounded receipt polling with explicitly supplied page bindings.

Real platform selectors/readers must be verified before wiring these controls to Window4Adapter.
"""
import time
from ..browser_fill import FillError
from ..publication import PublicationResult


class PublicationControls:
    def __init__(self, page, button, read_result, *, timeout=30):
        self.page = page
        self.button = button
        self.read_result = read_result
        self.timeout = timeout
        self.clicked = False

    def prepare_submit(self):
        if self.clicked:
            raise FillError('本次提交已经执行，不重复点击。')
        if self.button.count() != 1 or not self.button.is_visible() or not self.button.is_enabled():
            raise FillError('发布按钮不可用或不唯一，未提交。')
        if self.read_result() is not None:
            raise FillError('页面已有发布结果，未重复提交。')

    def submit(self):
        self.prepare_submit()
        self.clicked = True  # Also latched when a click times out after possible dispatch.
        self.button.click(timeout=5000)

    def wait_result(self):
        if not self.clicked:
            raise FillError('尚未提交，不能确认发布结果。')
        deadline = time.monotonic() + self.timeout
        while True:
            result = self.read_result()
            if result is not None:
                return result
            if time.monotonic() >= deadline:
                return PublicationResult('uncertain', message='等待发布结果超时，请核实。')
            self.page.wait_for_timeout(100)
