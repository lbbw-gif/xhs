"""Conservative DOM settling and revalidation; does not infer request completion."""
import logging
import re
import time

from ..browser_fill import FillError

log = logging.getLogger(__name__)


class ProductSearch:
    def __init__(self, page, modal, search, identity, checkpoint, record=lambda event: None):
        self.page, self.modal, self.search = page, modal, search
        self.identity, self.checkpoint = identity, checkpoint
        self.card = modal.locator('.good-card-container').filter(
            has=page.get_by_text('商品ID: ' + identity, exact=True))
        self.settled = None
        self.record = record

    def snapshot(self):
        if self.search.input_value() != self.identity:
            raise FillError('商品搜索框内容已变化，已停止以免选错商品。')
        return self.modal.evaluate('''el => {
          const visible = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
          return {
            loading: el.getAttribute('aria-busy') === 'true' || [...el.querySelectorAll('[aria-busy="true"], [role="progressbar"], .d-loading, .loading')].some(visible),
            rows: [...el.querySelectorAll('.good-card-container')].map(e => e.innerText)
          };
        }''')

    def wait(self, timeout=15, quiet=.8):
        deadline = time.monotonic() + timeout
        previous, since = None, time.monotonic()
        while time.monotonic() < deadline:
            self.checkpoint()
            current = self.snapshot()
            if current != previous:
                # Record IDs/counts only, never headers, cookies or full page text.
                ids = [re.findall(r'商品ID[:：]\s*([^\s]+)', row) for row in current['rows']]
                log.info('商品搜索 target=%s loading=%s ids=%s', self.identity, current['loading'], ids[:30])
                self.record({'time': time.time(), 'target': self.identity, 'loading': current['loading'],
                             'ids': ids[:30], 'count': len(ids)})
                previous, since = current, time.monotonic()
            if not current['loading'] and time.monotonic() - since >= quiet and self.card.count() == 1:
                self.settled = current
                return self.card
            self.page.wait_for_timeout(80)
        raise FillError(f'商品搜索结果未稳定或没有唯一匹配的商品 ID（匹配 {self.card.count()} 项），已停止。')

    def validate(self, spec=None, checked=None):
        self.checkpoint()
        current = self.snapshot()
        if current['loading'] or current != self.settled or self.card.count() != 1:
            raise FillError('商品搜索结果已变化，已停止，请重新核对商品。')
        if spec is not None:
            match = re.search(r'规格[:：]\s*([^\n]+)', self.card.locator('.sku-id').inner_text())
            if not match or match.group(1).strip() != spec:
                raise FillError('商品规格已变化，已停止挂载。')
        selected = self.modal.locator('.good-card-container input[type=checkbox]:checked').count()
        if checked is False and selected:
            raise FillError('商品列表已有勾选，已停止以免额外挂载。')
        if checked is True and (selected != 1 or not self.card.locator('input[type=checkbox]').is_checked()):
            raise FillError('勾选商品不唯一或已变化，已停止保存。')
