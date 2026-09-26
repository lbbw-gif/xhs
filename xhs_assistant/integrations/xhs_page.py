"""Creator page adapter, verified against the UI on 2026-09-23. No submit action."""
from contextlib import contextmanager
import json
import re
from urllib.parse import urlsplit

from ..browser_fill import FillError
from .bitbrowser import BitBrowser
from ..title_policy import count_title
from .pointer import move_click
from .product_search import ProductSearch

ORIGIN = 'https://creator.xiaohongshu.com'
HOME = ORIGIN + '/new/home'
PUBLISH = ORIGIN + '/publish/publish?from=homepage&target=image'
EDITOR = '.tiptap[contenteditable=true]'
IMAGE_INPUT = 'input[type=file][multiple][accept=".jpg,.jpeg,.png,.webp"]'
PREVIEWS = '.img-container img.img.preview'


def topic_names(value):
    value = re.sub(r'\[话题\]#?', '', value)
    values = [s.strip().lstrip('#').strip() for s in re.split(r'[,，;；\n#]+', value) if s.strip()]
    values = list(dict.fromkeys(values))
    if len(values) > 10: raise FillError('话题超过 10 个，请先精简话题字段。')
    return values


def validate_content(snapshot):
    text = snapshot['copy']
    if count_title(text['title']) > 20:
        raise FillError('标题超过 20 字，请在制作页修改后再填写；不会自动截断。')
    topics = topic_names(text['topics'])
    if len(text['body']) + sum(len(t)+2 for t in topics) > 1000:
        raise FillError('正文和话题合计过长，请先精简。')
    if len(snapshot['images']) > 18: raise FillError('图片超过当前平台支持的 18 张。')
    for image in snapshot['images']:
        if image['size'] > 32*1024*1024: raise FillError('存在超过 32MB 的图片，请先调整。')
    from ..pinyin_input import dictionary
    for value in (text['title'], text['body'], *topics): dictionary().plan(value)


def creator_page(page, path):
    url = urlsplit(page.url)
    return url.scheme == 'https' and url.netloc == 'creator.xiaohongshu.com' and url.path == path


def read_account(page):
    from playwright.sync_api import expect
    name = page.locator('.user-info .name-box')
    expect(name).to_be_visible(timeout=20000)
    identity = page.locator('.others.description-text').get_by_text(re.compile(r'^小红书账号[:：]'))
    expect(identity).to_be_visible(timeout=15000)
    expect(identity).to_have_text(re.compile(r'^小红书账号[:：]\s*\S+'), timeout=15000)
    account_id = re.sub(r'^小红书账号[:：]\s*', '', identity.inner_text()).strip()
    if not account_id: raise FillError('未能读取实际小红书账号，请检查登录状态。')
    return {'account_id': account_id, 'account_name': name.inner_text().strip()}


class XhsAdapter:
    @contextmanager
    def browser(self, base_url, profile_id):
        from playwright.sync_api import sync_playwright
        endpoint = BitBrowser(base_url).open_profile(profile_id)
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(endpoint, timeout=30000)
            if len(browser.contexts) != 1: raise FillError('浏览器上下文不唯一，请检查所选窗口。')
            yield browser.contexts[0]
            # Stop only our CDP client. Never browser.close().

    def account(self, base_url, profile_id):
        with self.browser(base_url, profile_id) as context:
            home = context.new_page()
            try:
                home.goto(HOME, wait_until='domcontentloaded', timeout=30000)
                return read_account(home)
            finally: home.close()  # Only this newly created helper tab.

    @contextmanager
    def connect(self, account):
        with self.browser(account['base_url'], account['profile_id']) as context:
            home = context.new_page()
            try:
                home.goto(HOME, wait_until='domcontentloaded', timeout=30000)
                if read_account(home)['account_id'] != account['account_id']:
                    raise FillError('所选窗口实际账号已变化，未填写。')
                candidates = [p for p in context.pages if creator_page(p, '/publish/publish')]
                if len(candidates) > 1: raise FillError('存在多个新建发布页，请保留一个目标发布页后重试。')
                if candidates: page = candidates[0]
                else:
                    page = context.new_page()
                    page.goto(PUBLISH, wait_until='domcontentloaded', timeout=30000)
                page.set_default_timeout(12000)
                page.bring_to_front()
                # Leave the event-driven marker in this document after disconnecting.
                # A refresh/navigation removes it naturally; no background client is needed.
                yield XhsPage(page, home, account)
            finally: home.close()


class XhsPage:
    def __init__(self, page, home, account):
        self.page = page; self.home = home; self.account = account
        self.checkpoint = lambda stage: None
        self.product_diagnostics = []

    def set_checkpoint(self, callback): self.checkpoint = callback

    def click(self, target, stage='定位页面控件', before_click=lambda: None):
        move_click(self.page, target, lambda: self.guard(stage), before_click)

    def guard(self, stage):
        self.checkpoint(stage)
        if not creator_page(self.page, '/publish/publish'):
            raise FillError('发布页面已切换，停止填写。')
        if self.page.locator('.user-info .name-box').inner_text().strip() != self.account['account_name']:
            raise FillError('页面账号已变化，停止填写。')

    def inspect(self):
        from playwright.sync_api import expect
        expect(self.page.locator('.user-info .name-box')).to_be_visible(timeout=20000)
        self.guard('检查页面')
        p = self.page
        empty = p.locator(EDITOR).count() == 0 and p.locator(PREVIEWS).count() == 0
        ready = p.locator(IMAGE_INPUT).count() == 1
        return {'account_id': read_account(self.home)['account_id'], 'empty': empty, 'ready': ready}

    def image_hashes(self):
        return self.page.locator(PREVIEWS).evaluate_all('''async images => {
            const results=[];
            for(const image of images){
                const bytes=await (await fetch(image.src)).arrayBuffer();
                const hash=await crypto.subtle.digest('SHA-256',bytes);
                results.push(Array.from(new Uint8Array(hash)).map(v=>v.toString(16).padStart(2,'0')).join(''));
            }
            return results;
        }''')

    def upload(self, files):
        from playwright.sync_api import expect
        import hashlib
        accepted = []
        for index, file in enumerate(files, 1):
            self.guard(f'上传第 {index}/{len(files)} 张图片')
            if self.page.locator(PREVIEWS).count() != index-1:
                raise FillError('页面图片数量已变化，停止上传以免错序。')
            self.page.locator(IMAGE_INPUT).set_input_files(file, timeout=45000)
            expect(self.page.locator(PREVIEWS)).to_have_count(index, timeout=60000)
            expect(self.page.locator('.img-container .edit-btn')).to_have_count(index, timeout=60000)
            accepted.append(hashlib.sha256(file['buffer']).hexdigest())
            if self.image_hashes() != accepted: raise FillError('图片内容或顺序不一致，请在浏览器检查。')

    def fill_copy(self, copy):
        from playwright.sync_api import expect
        self.guard('填写标题和正文')
        p = self.page; editor = p.locator(EDITOR)
        if p.get_by_placeholder('填写标题会有更多赞哦').input_value() or editor.inner_text().strip():
            raise FillError('页面文案已被填写，停止以免覆盖。')
        from ..pinyin_input import CompositionWriter, dictionary
        names = topic_names(copy['topics'])
        for value in (copy['title'], copy['body'], *names): dictionary().plan(value)
        writer = CompositionWriter(p, self.guard)
        try:
            writer.write(p.get_by_placeholder('填写标题会有更多赞哦'), copy['title'], '拼音填写标题')
            writer.write(editor, copy['body'] + ('\n\n' if names else ''), '拼音填写正文')
            self._fill_topics(editor, names, writer)
        finally: writer.close()
        actual = self.read_copy()
        if (p.get_by_placeholder('填写标题会有更多赞哦').input_value() != copy['title']
            or actual['body'] != copy['body'].replace('\r\n','\n').replace('\r','\n').rstrip()
            or actual['topics'] != names):
            raise FillError('拼音输入结果与原文不一致，已停止，请检查浏览器内容。')

    def _fill_topics(self, editor, names, writer):
        from playwright.sync_api import expect
        p = self.page
        for index, name in enumerate(names, 1):
            self.guard(f'填写话题 {index}/{len(names)}：{name}')
            writer.write(editor, (' ' if index>1 else '')+'#'+name, f'拼音填写话题 {index}/{len(names)}', position_end=True)
            option = p.locator('#creator-editor-topic-container .name').filter(has_text=re.compile('^'+re.escape('#'+name)+'$'))
            try: expect(option).to_be_visible(timeout=12000)
            except Exception as exc: raise FillError(f'未找到完全匹配的话题“{name}”，请在浏览器核对；未替换为相似话题。') from exc
            self.click(option, '选择匹配话题')
            expect(editor.locator('a.tiptap-topic')).to_have_count(index)

    def attach_product(self, product):
        from playwright.sync_api import expect
        self.guard('查找商品')
        p=self.page; identity=product['external_id'].strip()
        if p.locator('.draggable-good-card-container').count():raise FillError('页面已挂载商品，停止以免覆盖。')
        self.click(p.get_by_text('添加商品',exact=True), '打开商品选择')
        modal=p.locator('.d-modal:visible').filter(has=p.get_by_text('选择商品',exact=True))
        search=modal.get_by_placeholder('搜索商品ID 或 商品名称');self.click(search, '定位商品搜索');search.fill(identity);search.press('Enter')
        results=ProductSearch(p,modal,search,identity,lambda: self.guard('等待商品搜索结果稳定'), self.product_diagnostics.append)
        card=results.wait()
        results.validate(checked=False)
        spec_text=card.locator('.sku-id').inner_text()
        match=re.search(r'规格[:：]\s*([^\n]+)',spec_text)
        if not match:raise FillError('无法读取平台默认规格，请在浏览器核对。')
        selected=match.group(1).strip()
        requested=product.get('specs','').strip()
        if requested and requested != selected:
            self.click(card.locator('.edit-icon'), '打开指定规格', lambda: results.validate(checked=False))
            spec=p.locator('.d-modal:visible').filter(has=p.get_by_text('修改规格',exact=True))
            expect(spec.locator('input[type=radio]').first).to_be_attached(timeout=15000)
            options=spec.locator('input[type=radio]').evaluate_all('(es)=>es.map(e=>e.value)')
            if requested not in options or len(set(options)) != len(options):
                raise FillError('指定规格无法唯一匹配，请核对商品规格：'+'、'.join(options))
            self.click(spec.locator('.d-radio').filter(has=p.get_by_text(requested,exact=True)), '选择指定规格')
            self.click(spec.get_by_role('button',name='确定',exact=True), '确认指定规格')
            expect(spec).not_to_be_visible()
            selected=requested
            results.wait()
        self.guard('挂载指定商品和规格')
        self.click(card.locator('.good-selected'), '选中商品', lambda: results.validate(selected, checked=False))
        expect(card.locator('input[type=checkbox]')).to_be_checked()
        self.click(modal.get_by_role('button',name='保存',exact=True), '保存商品挂载', lambda: results.validate(selected, checked=True))
        expect(modal).not_to_be_visible()
        attached=p.locator('.draggable-good-card-container')
        expect(attached).to_have_count(1)
        expect(attached.get_by_text('商品ID: '+identity,exact=True)).to_have_count(1)
        expect(attached.get_by_text('规格: '+selected,exact=True)).to_have_count(1)
        self.selected_spec=selected

    def read_copy(self):
        return self.page.locator(EDITOR).evaluate('''el=>{
            const topics=Array.from(el.querySelectorAll('a.tiptap-topic')).map(e=>JSON.parse(e.dataset.topic));
            const copy=el.cloneNode(true);
            copy.querySelectorAll('a.tiptap-topic,.ProseMirror-separator,.ProseMirror-trailingBreak').forEach(e=>e.remove());
            const read=n=>{if(n.nodeType===3)return n.textContent;if(n.nodeName==='BR')return '\\n';
                let out='';for(const child of n.childNodes){
                    if(['P','DIV'].includes(child.nodeName)&&out&&!out.endsWith('\\n'))out+='\\n';
                    out+=read(child);
                    if(['P','DIV'].includes(child.nodeName))out+='\\n';
                }return out;};
            return {body:read(copy).replaceAll('\\u00a0',' ').trimEnd(),topics:topics.map(t=>t.name),topic_ids:topics.map(t=>t.id)};
        }''')

    def verify(self, snapshot):
        self.guard('回读核对')
        p=self.page; self.home.reload(wait_until='domcontentloaded',timeout=30000)
        if read_account(self.home)['account_id']!=snapshot['account']['account_id']:
            raise FillError('实际账号已变化，未通过核对。')
        copy=self.read_copy();card=p.locator('.draggable-good-card-container')
        expected=snapshot['copy']; product=snapshot['product']['external_id']
        verified=(p.get_by_placeholder('填写标题会有更多赞哦').input_value()==expected['title']
                  and copy['body']==expected['body'].replace('\r\n','\n').rstrip()
                  and copy['topics']==topic_names(expected['topics'])
                  and self.image_hashes()==[im['sha256'] for im in snapshot['images']]
                  and card.count()==1 and card.get_by_text('商品ID: '+product,exact=True).count()==1
                  and card.get_by_text('规格: '+self.selected_spec,exact=True).count()==1)
        return {'verified':verified,'account_id':snapshot['account']['account_id'],
                'product_id':product,'spec':self.selected_spec,'image_count':len(snapshot['images']),
                'topic_ids':copy['topic_ids'],'submitted':False,'product_search':self.product_diagnostics}
