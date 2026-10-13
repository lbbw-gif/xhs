"""Rebuilt page operations. Offsets refer to E02 cap08 publish_note_v2.

The page's mactions dependency is explicitly supplied, not replaced by VL.
Missing full page-style evidence blocks prepare(), never silently omits it.
"""
from .readiness import EvidenceMissing
from .page_scripts import UPLOAD_PAGE_STYLE

PUBLISH_URL = 'https://creator.xiaohongshu.com/publish/publish'
UPLOAD_TAB = 'xpath://*[text()="上传图文"]/..'
PUBLISH_BUTTON = 'xpath://button[contains(string(), "保存") or contains(string(), "暂存离开")]/following-sibling::button'
TOPIC_CANDIDATE = 'xpath://*[@id="tributeContainer" or @id="quill-mention-list"]//li | //*[@id="creator-editor-topic-container"]/div[contains(@class,"item")]'
REMOVE_SELECTION = "\n        selection = window.getSelection()\n        if (selection.type == 'Range'){\n            selection.removeAllRanges()\n            return true\n        }\n        return false\n    "


class PageActions:
    def __init__(self, tab, *, keys, sleep, uniform, choice, style_script=UPLOAD_PAGE_STYLE,
                 boundary=lambda: None):
        self.tab, self.keys, self.sleep = tab, keys, sleep
        self.uniform, self.choice = uniform, choice
        self.style_script, self.boundary = style_script, boundary

    def pause(self):
        self.sleep(self.uniform(.5, 1))

    def remove_selection(self):
        return self.tab.run_js(REMOVE_SELECTION)

    def check_pos(self):
        t = self.tab
        menu = t('css:.menu-container')
        if 'collapsed' not in menu.attr('class'):
            button = t('css:.d-menu__footer-title')
            t.mactions.manual_move_to((10, 200))
            t.mactions.manual_to_see(button)
            t.mactions.manual_move_to(button).click(button).sleep()
        t.mactions.manual_move_to((menu.rect.size[0] + 20, 100))

    def prepare(self):
        if not self.style_script:
            raise EvidenceMissing('缺少 set_upload_page_style 的完整 co_consts[4]')
        t = self.tab
        if not t.url.startswith(PUBLISH_URL):
            t.get(PUBLISH_URL)
        upload = t.ele(UPLOAD_TAB, timeout=10)
        if not upload or not upload.states.is_displayed:
            t.get(PUBLISH_URL)
        t.mactions.show_cursor()
        t.run_js(self.style_script)
        self.check_pos()
        if not t.ele(UPLOAD_TAB, timeout=10):
            raise RuntimeError('无法打开创作服务平台')

    def upload(self, images):
        t = self.tab
        self.check_pos()
        e = t('xpath://div[not(@style)]/*[text()="上传图文"]')
        t.mactions.manual_to_see(e, where='center', offset=(0, -100))
        t.mactions.manual_move_to(e).click(e)
        # Structured-path host adaptation; no join/split, cover remains first.
        t.set.upload_files(list(images))
        e = t.ele('xpath://*[text()="上传图片"]/..')
        t.mactions.manual_to_see(e, where='center', offset=(0, -100))
        for _ in range(5):
            self.boundary()
            t.mactions.manual_move_to(e).click(e)
            if t.wait.upload_paths_inputted():
                break
            self.pause()
        else:
            raise RuntimeError('图片上传失败')
        if t('图片编辑', timeout=60) == None:
            raise RuntimeError('图片上传失败，请检查图片格式')
        t('css:.progress-container', timeout=5)
        # Source's local progress loop catches query exceptions and retries.
        # The host stop boundary sits OUTSIDE that handler.
        while True:
            self.boundary()
            try:
                if t('css:.progress-container', timeout=1) == None:
                    break
            except Exception:
                continue
        self.pause()

    def title(self, title):
        # P1 set_title body and retry wrapper: 5 attempts, fixed 3000 ms.
        for attempt in range(5):
            self.boundary()
            try:
                self._title(title)
                self.remove_selection()  # wrapper, only after successful body
                return
            except Exception:
                if attempt == 4:
                    raise
                self.sleep(3)

    def _title(self, title):
        t = self.tab
        e = t.ele('css:[placeholder="填写标题会有更多赞哦"]')
        if e.value != '':
            e.clear()
        t.mactions.manual_move_to((100, 200))
        t.mactions.manual_to_see(e, where='top', offset=(0, -100)).click(e)
        e.input(title, True)
        self.pause()

    def focus_description(self):
        t = self.tab
        t.mactions.manual_move_to((100, 200))
        e = t('css:.editor-content')
        t.mactions.manual_to_see(e, where='center').sleep()
        t.mactions.manual_move_to(e).click(e)
        t.mactions.type(self.keys.DOWN * 1000)

    def description(self, text):
        self.focus_description()
        self.tab('css:.editor-content').input(text.strip(), True)
        self.tab.mactions.type(self.keys.DOWN * 1000)
        self.tab.mactions.type(self.keys.ENTER)
        self.pause()
        if self.remove_selection():
            self.focus_description()

    def topics(self, topics):
        self.focus_description()
        for tag in topics:
            self.boundary()
            self.tab.mactions.type('#' + tag.strip())
            for _ in range(50):
                self.boundary()
                e = self.tab.ele(TOPIC_CANDIDATE, timeout=.2)
                if e and e.states.has_rect:
                    break
                self.sleep(.2)
            self.pause()
            self.tab.mactions.type(self.keys.ENTER)
            self.pause()
        self.tab.mactions.type(self.keys.ENTER)
        self.remove_selection()  # set_tags wrapper

    def check_lengths(self):
        e = self.tab('css:.suffix,.max_suffix')
        if 'max_suffix' in e.attr('class'):
            raise RuntimeError(f'标题长度超出限制({e.text})')
        e = self.tab('.max-length').parent()
        if 'length-error' in e.attr('class'):
            raise RuntimeError(f'正文长度超出限制({e.text})')

    def fields_finished(self):
        self.check_pos()
        self.pause()

    def submit_target(self):
        panel = self.tab('css:xhs-publish-btn')
        return (panel.sr if panel else self.tab)(PUBLISH_BUTTON, timeout=1)

    def move_to_submit(self, target):
        return self.tab.mactions.manual_move_to(target)

    def wait_success(self):
        return self.tab.wait.ele_displayed('xpath://*[text()="发布成功"]', timeout=60)

    def finish(self):
        t = self.tab
        t.wait.eles_loaded('xpath://*[text()="上传图文"]')
        try:
            self._inspiration()
        except Exception:
            # publish_note [4906,4928) -> 5360; no whole-note retry.
            t.get(PUBLISH_URL)
            raise  # host adaptation: retain success and pause on cleanup error

    def _inspiration(self):
        t = self.tab
        t.refresh()  # helper @28–50, after confirmed success, not submit retry
        t.mactions.show_cursor()
        e = t('css:.i-icon-inspiration-b')
        t.mactions.manual_move_to(e).click(e)
        tags = t('css:.d-tabs-headers-linear-top', timeout=60)
        if tags == None:
            raise RuntimeError('笔记灵感页面加载失败')
        all_tags = tags.children()
        chosen = list(self.choice(all_tags, 3, replace=False))
        if chosen[0] == all_tags[0]:
            chosen = chosen[-1:] + chosen[:-1]
        self.check_pos()
        for e in chosen:
            e.scroll.to_see()
            t.mactions.manual_move_to(e).click(e)
            self.sleep(self.uniform(1, 3))
