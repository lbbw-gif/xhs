"""Product actions from E02 P2 set_products/set_product and captured closure.

No exact-ID comparison is invented: original searches, selects first result,
then checks deletion of the modal and presence of the ID locator.
"""
import re
from .readiness import EvidenceMissing
from .page_scripts import PRODUCT_MODAL_STYLE

LOADING = 'xpath://span[text()="加载中，请稍后..."]'
MODAL = 'css:.goods-selector-modal-red'
RESET_MODAL = "\n        e = document.querySelector('#product_modal')\n        if (e){e.remove()}\n    "


class ProductActions:
    def __init__(self, actions, *, modal_script=PRODUCT_MODAL_STYLE):
        self.a = actions
        self.modal_script = modal_script

    def add(self, product_ids):
        a, t = self.a, self.a.tab
        # Filter-before-strip preserves the original whitespace-only behavior.
        ids = [item.strip() for item in re.split('[,，]', product_ids) if item]
        a.check_pos()
        e = t('xpath://*[contains(text(), " 商业推广 ")]//following-sibling::div[text()=" 展开 "]', timeout=1)
        if e:
            t.mactions.manual_to_see(e, where='top', offset=(0, -100))
            t.mactions.manual_move_to(e)
            t.mactions.click(e)
        store = t('xpath://div[contains(@class, "publish-page-content-business")]//div[contains(text(), "店内商品")]', timeout=.2)
        if store and 'active' not in store.attr('class'):
            t.mactions.manual_to_see(store, where='top', offset=(0, -100))
            t.mactions.manual_move_to(store).click(store).sleep()
        for product_id in ids:
            a.boundary()
            self._one(product_id)

    def _wait_loading(self):
        t = self.a.tab
        e = t(LOADING, timeout=2)
        if e:
            t.wait.ele_hidden(e, timeout=2)
            self.a.sleep(1)

    def _open_modal(self, e):
        a, t = self.a, self.a.tab
        for attempt in range(5):
            a.boundary()
            try:
                a.check_pos()
                t.mactions.manual_to_see(e, where='top', offset=(0, -100))
                t.mactions.manual_move_to(e).click(e)
                if t(MODAL, timeout=2) == None:
                    raise RuntimeError('商品选择页面加载失败')
                return
            except Exception:
                if attempt == 4:
                    raise
                a.sleep(1)

    def _one(self, product_id):
        a, t = self.a, self.a.tab
        e = t('xpath://*[text()="+ 添加商品" or text()=" 添加商品 "]', timeout=1)
        if e == None:
            raise RuntimeError('该账号无法添加商品')
        self._open_modal(e)
        panel = t(MODAL, timeout=2)
        self._wait_loading()
        modal = t(MODAL, timeout=1)
        if not modal.states.is_whole_in_viewport:
            if not self.modal_script:
                raise EvidenceMissing('缺少 set_modal_style 的完整 co_consts[4]')
            t.run_js(self.modal_script)
            a.sleep(.5)
        if '_' in product_id:
            product_id, *specs = product_id.split('_')
        else:
            specs = None
        search = t('css:[placeholder="搜索商品ID 或 商品名称"]', timeout=1)
        t.mactions.manual_move_to(search)
        search.clear()
        a.sleep(1)
        search.input(product_id, True)
        self._wait_loading()
        goods = t('css:.goods-list-container .goods-list-normal')
        empty = t('css:.goods-list-container .goods-list-search-empty')
        if t.wait.ele_displayed(goods, timeout=1):
            # Keep children query: source uses count for diagnostic only.
            len(goods.children(timeout=1))
            e = goods('css:input')
            t.mactions.manual_move_to(e).click(e)
            a.sleep(.5)
            # Source checks the span inside the direct parent, not an ancestor.
            if 'unchecked' in e.parent()('tag:span').attr('class'):
                e.click()
                a.sleep(.5)
            if 'unchecked' in e.parent()('tag:span').attr('class'):
                e.run_js('this.click()')
                a.sleep(.5)
            if specs:
                e = t('xpath://*[contains(@class, "edit-icon")]')
                t.mactions.manual_move_to(e).click(e)
                for i, spec in enumerate(specs):
                    a.boundary()
                    group = t('css:.d-radio-group', index=i + 1, timeout=1)
                    if group == None:
                        raise Exception(f'没有找到第 {i + 1} 个规格参数')
                    try:
                        index = int(spec)
                        index = index if index > 0 else index + 1
                        btn = group('css:.d-radio', index=index, timeout=1)
                        if 'unchecked' in btn('css:.d-radio-simulator').attr('class'):
                            t.mactions.manual_to_see(btn).click(btn)
                    except Exception:
                        raise Exception(f'没有找到第 {i + 1} 个规格参数的第 {int(spec)} 个选项')
                e = t('.variant-footer')(' 确定 ')
                t.mactions.manual_to_see(e).click(e)
                a.sleep(1)
            e = panel('保存')
            t.mactions.manual_move_to(e).click(e)
            if not t.wait.ele_deleted(panel, timeout=5):
                raise RuntimeError(f'商品添加失败({product_id})')
            if not t(product_id, timeout=1):
                raise RuntimeError(f'商品添加失败({product_id})')
        elif t.wait.ele_displayed(empty, timeout=1):
            raise RuntimeError(f'未找到商品({product_id})')
        t.run_js(RESET_MODAL)
