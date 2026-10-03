"""Creator page adapter, verified against the UI on 2026-09-23. No submit action."""
from contextlib import contextmanager
import json
import re
from urllib.parse import urlsplit, parse_qs

from ..browser_fill import FillError
from .bitbrowser import BitBrowser
from ..title_policy import count_title
from .pointer import move_click
from .product_search import ProductSearch
from .image_upload import ImageUpload, IMAGE_INPUT, PREVIEWS
from .local_cdp import connect_local_browser

ORIGIN = 'https://creator.xiaohongshu.com'
HOME = ORIGIN + '/new/home'
PUBLISH = ORIGIN + '/publish/publish?from=menu&target=image'
EDITOR = '.tiptap[contenteditable=true]'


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


def image_publish_page(page):
    return (creator_page(page, '/publish/publish')
            and parse_qs(urlsplit(page.url).query).get('target') == ['image'])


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
        from ..development_safety import reject_real_account
        reject_real_account()
        from playwright.sync_api import sync_playwright
        endpoint = BitBrowser(base_url).open_profile(profile_id)
        with sync_playwright() as pw:
            # BitBrowser validates a loopback endpoint. Both processes share
            # this host's files; otherwise CDP falls back to 50 MiB transfers.
            browser = connect_local_browser(pw.chromium, endpoint)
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
                candidates = [p for p in context.pages if image_publish_page(p)]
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

    def composition_writer(self):
        from ..pinyin_input import CompositionWriter
        writer=CompositionWriter(self.page,self.guard)
        if hasattr(self,'input_cpm'):writer.chars_per_minute=self.input_cpm
        return writer

    def click(self, target, stage='定位页面控件', before_click=lambda: None):
        move_click(self.page, target, lambda: self.guard(stage), before_click)

    def guard(self, stage):
        self.checkpoint(stage)
        if not image_publish_page(self.page):
            raise FillError('发布页面已切换，停止填写。')
        if self.account.get('identity_mode') != 'window' and self.page.locator('.user-info .name-box').inner_text().strip() != self.account['account_name']:
            raise FillError('页面账号已变化，停止填写。')

    def inspect(self, *, timeout=20):
        from playwright.sync_api import expect
        import time
        if self.account.get('identity_mode') != 'window':
            expect(self.page.locator('.user-info .name-box')).to_be_visible(timeout=20000)
        p = self.page
        account_id = '' if self.account.get('identity_mode') == 'window' else read_account(self.home)['account_id']
        deadline = time.monotonic() + timeout
        while True:
            self.guard('等待图文上传控件就绪')
            empty = p.locator(EDITOR).count() == 0 and p.locator(PREVIEWS).count() == 0
            control = p.locator(IMAGE_INPUT)
            count = control.count()
            if not empty:
                return {'account_id': account_id, 'empty': False, 'ready': False}
            if count > 1:
                raise FillError('页面存在多个图片上传控件，无法唯一定位，请检查浏览器。')
            if count == 1 and not control.is_disabled():
                return {'account_id': account_id, 'empty': True, 'ready': True}
            if time.monotonic() >= deadline:
                raise FillError('图文上传控件等待超时，请确认页面加载完成后重试；尚未上传图片。')
            p.wait_for_timeout(200)

    def image_hashes(self):
        import time
        reader = ImageUpload(self.page, self.guard)
        return reader.hashes(reader.state()['sources'], time.monotonic() + 60,
                             lambda: self.guard('回读图片内容和顺序'))

    def upload(self, files):
        self.uploaded_files = files
        ImageUpload(self.page, self.guard).upload(files)

    def fill_copy(self, copy):
        from playwright.sync_api import expect
        self.guard('填写标题和正文')
        p = self.page; editor = p.locator(EDITOR)
        if p.get_by_placeholder('填写标题会有更多赞哦').input_value() or editor.inner_text().strip():
            raise FillError('页面文案已被填写，停止以免覆盖。')
        from ..pinyin_input import CompositionWriter, dictionary
        names = topic_names(copy['topics'])
        for value in (copy['title'], copy['body'], *names): dictionary().plan(value)
        writer = self.composition_writer()
        try:
            writer.write(p.get_by_placeholder('填写标题会有更多赞哦'), copy['title'], '拼音填写标题')
            self.guard('核对标题')
            self.check_text('标题', copy['title'], p.get_by_placeholder('填写标题会有更多赞哦').input_value())
            writer.write(editor, copy['body'] + ('\n\n' if names else ''), '拼音填写正文')
            self.guard('核对正文')
            self.check_text('正文', copy['body'].replace('\r\n','\n').replace('\r','\n').rstrip(), self.read_copy()['body'])
            self._fill_topics(editor, names, writer)
        finally: writer.close()
        self.guard('核对完整文案')
        actual = self.read_copy()
        self.check_text('标题', copy['title'], p.get_by_placeholder('填写标题会有更多赞哦').input_value())
        self.check_text('正文', copy['body'].replace('\r\n','\n').replace('\r','\n').rstrip(), actual['body'])
        if actual['topics'] != names:
            raise FillError('话题回读与任务不一致，已停止；页面内容保留。')

    @staticmethod
    def check_text(label, expected, actual):
        if actual == expected: return
        index = next((i for i,(a,b) in enumerate(zip(expected, actual)) if a != b), min(len(expected),len(actual)))
        raise FillError(f'{label}输入结果与原文不一致，第 {index+1} 个字符起：'
                        f'预期 {expected[index:index+8]!r}，实际 {actual[index:index+8]!r}；已停止，页面内容保留。')

    def resume_topics(self, snapshot, files):
        self.guard('核对未提交图文及已完成话题')
        copy = snapshot['copy']; names = topic_names(copy['topics']); actual = self.read_copy()
        self.check_text('标题', copy['title'], self.page.get_by_placeholder('填写标题会有更多赞哦').input_value())
        self.check_text('正文', copy['body'].replace('\r\n','\n').replace('\r','\n').rstrip(), actual['body'])
        count = len(actual['topics'])
        if (actual['topics'] != names[:count] or len(actual['topic_ids']) != count
            or not all(actual['topic_ids']) or len(set(actual['topic_ids'])) != count):
            raise FillError('已完成话题不是成稿的完整前缀，未继续。')
        if self.page.locator('.draggable-good-card-container').count():
            raise FillError('页面已挂载商品，当前续接仅支持话题阶段停止的页面。')
        self.uploaded_files = files
        if not self.images_match(snapshot):
            raise FillError('原页面图片内容或顺序不一致，未继续。')
        if self.read_copy() != actual or self.page.get_by_placeholder('填写标题会有更多赞哦').input_value() != copy['title']:
            raise FillError('核对期间文案已变化，未继续。')
        from ..pinyin_input import CompositionWriter, dictionary
        for name in names[count:]: dictionary().plan(name)
        writer = self.composition_writer()
        try: self._fill_topics(self.page.locator(EDITOR), names, writer, start_index=count)
        finally: writer.close()

    def _fill_topics(self, editor, names, writer, start_index=0):
        import time
        from ..pinyin_input import SIGNATURE
        from .topic_search import TopicSearch
        class TopicCommitted(Exception):
            """The page has already committed this exact requested topic."""
        p = self.page
        body = self.read_copy()['body']
        for index, name in enumerate(names[start_index:], start_index+1):
            self.guard(f'填写话题 {index}/{len(names)}：{name}')
            previous = self.read_copy()
            def check_tail(tail):
                actual = self.read_copy()
                if (actual['topics'] != names[:index-1] or actual['topic_ids'] != previous['topic_ids']
                    or not actual['body'].endswith(tail)
                    or actual['body'][:-len(tail)].rstrip() != body):
                    raise FillError(f'话题“{name}”输入内容或已有文案不一致，已停止；未新建错误名称。')
            # Finish dictionary composition before introducing the topic trigger.
            # This avoids the popup re-rendering while a pinyin composition is active.
            signature = writer.write(editor, (' ' if index>1 else '')+name,
                                     f'拼音填写话题 {index}/{len(names)}', position_end=True)
            check_tail(name)
            self.guard('核对话题输入')
            moved = editor.evaluate('''(el,args)=>{
                const signature = '''+SIGNATURE+''';
                if(JSON.stringify(signature(el))!==JSON.stringify(args.expected))return false;
                const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
                const nodes=[];let node;
                while(node=walk.nextNode())if(!node.parentElement.closest('a.tiptap-topic'))nodes.push(node);
                const text=nodes.map(n=>n.textContent).join('');
                if(!text.endsWith(args.name))return false;
                let offset=text.length-args.name.length;
                for(const n of nodes){if(offset<n.length){const range=document.createRange();
                    range.setStart(n,offset);range.collapse(true);const s=getSelection();
                    s.removeAllRanges();s.addRange(range);return true;}offset-=n.length;}return false;
            }''', {'name':name,'expected':signature})
            if not moved: raise FillError('话题输入或光标已变化，已停止；未修改原有内容。')
            writer.write(editor, '#', '触发完整话题搜索')
            editor.press('Control+End')
            def check_pending():
                actual = self.read_copy()
                if (actual['topics'] == names[:index] and actual['body'] == body
                    and len(actual['topic_ids']) == index
                    and actual['topic_ids'][:-1] == previous['topic_ids']
                    and actual['topic_ids'][-1]):
                    raise TopicCommitted()
                check_tail('#'+name)
            try:
                check_pending()
                TopicSearch(p, self.guard, self.click).choose(name, check_pending)
            except TopicCommitted:
                # A pending search can become a topic chip before our click.
                # Exact full-copy/prefix/ID checks allow continuing without another click.
                pass
            deadline = time.monotonic()+12
            while True:
                self.guard(f'回读话题 {index}/{len(names)}：{name}')
                actual = self.read_copy()
                if len(actual['topics']) >= index:
                    if (actual['topics'] != names[:index] or actual['body'] != body
                        or actual['topic_ids'][:-1] != previous['topic_ids'] or not actual['topic_ids'][-1]):
                        raise FillError(f'话题“{name}”回读不一致，已停止；未重复新建。')
                    break
                if time.monotonic() >= deadline:
                    raise FillError(f'话题“{name}”选择或新建后未确认成功，请检查浏览器；未重复新建。')
                p.wait_for_timeout(100)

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

    def images_match(self, snapshot):
        import hashlib
        import time
        expected = [im['sha256'] for im in snapshot['images']]
        files = getattr(self, 'uploaded_files', None)
        if files is None:
            return self.image_hashes() == expected
        if [hashlib.sha256(f['buffer']).hexdigest() for f in files] != expected:
            return False
        return ImageUpload(self.page, self.guard).matches(files, time.monotonic()+60,
                                                         lambda: self.guard('回读图片内容和顺序'))

    def verify(self, snapshot):
        self.guard('回读核对')
        p=self.page
        if self.account.get('identity_mode') != 'window':
            self.home.reload(wait_until='domcontentloaded',timeout=30000)
            if read_account(self.home)['account_id']!=snapshot['account']['account_id']:
                raise FillError('实际账号已变化，未通过核对。')
        copy=self.read_copy();card=p.locator('.draggable-good-card-container')
        expected=snapshot['copy']; product=snapshot['product']['external_id']
        verified=(p.get_by_placeholder('填写标题会有更多赞哦').input_value()==expected['title']
                  and copy['body']==expected['body'].replace('\r\n','\n').rstrip()
                  and copy['topics']==topic_names(expected['topics'])
                  and self.images_match(snapshot)
                  and card.count()==1 and card.get_by_text('商品ID: '+product,exact=True).count()==1
                  and card.get_by_text('规格: '+self.selected_spec,exact=True).count()==1)
        return {'verified':verified,'account_id':snapshot['account']['account_id'],
                'product_id':product,'spec':self.selected_spec,'image_count':len(snapshot['images']),
                'topic_ids':copy['topic_ids'],'submitted':False,'product_search':self.product_diagnostics}
