"""Exact-name topic selection, with a guarded platform create fallback."""
import re
import time
from ..browser_fill import FillError


class CandidateChanged(Exception):
    pass


class TopicSearch:
    def __init__(self, page, guard, click, *, timeout=12, quiet=.4):
        self.page, self.guard, self.click = page, guard, click
        self.timeout, self.quiet = timeout, quiet

    def candidates(self, name):
        rows = self.page.locator('#creator-editor-topic-container:visible .item:visible').filter(
            has=self.page.locator('.name').filter(has_text=re.compile('^'+re.escape('#'+name)+'$')))
        create = rows.filter(has=self.page.get_by_text('新建话题', exact=True))
        existing = rows.filter(has_not=self.page.get_by_text('新建话题', exact=True))
        if existing.count() > 1 or create.count() > 1:
            raise FillError(f'话题“{name}”存在多个同名候选，已停止，未点击。')
        return existing, create

    def choose(self, name, check_pending):
        deadline = time.monotonic()+self.timeout
        stable_since = time.monotonic()
        last = None
        for attempt in range(3):
            while True:
                self.guard(f'查找同名话题：{name}')
                check_pending()
                existing, create = self.candidates(name)
                state = (existing.count(), create.count())
                if state != last:
                    stable_since, last = time.monotonic(), state
                quiet = time.monotonic()-stable_since >= self.quiet
                if state[0] and quiet:
                    mode, option = '选择已有话题', existing
                    break
                if time.monotonic() >= deadline:
                    if state == (0, 1) and quiet:
                        mode, option = '新建话题', create
                        break
                    raise FillError(f'话题“{name}”没有可确认的同名结果或新建入口，请检查候选名称、加载状态；未选择相似话题。')
                self.page.wait_for_timeout(100)
            handle = option.element_handle()
            def validate():
                check_pending()
                current, new = self.candidates(name)
                selected = current if mode == '选择已有话题' else new
                if (mode == '新建话题' and current.count()) or selected.count() != 1:
                    raise CandidateChanged()
                if not selected.evaluate('(e,old)=>e===old', handle):
                    raise CandidateChanged()
            try:
                self.click(option, f'{mode}：{name}', before_click=validate)
                return mode
            except CandidateChanged:
                last = None
                deadline = max(deadline, time.monotonic()+1)
            finally:
                if handle: handle.dispose()
        raise FillError(f'话题“{name}”候选持续变化，已停止，未重复新建。')
