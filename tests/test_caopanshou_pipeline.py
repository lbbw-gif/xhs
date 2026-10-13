"""Offline action traces; no browser library or production data is used.

Expected counts/parameters reference E02 publish_note 1440–2068/3092–3340,
set_tags 54–650, E03 setup_browser/get_ratio, P1 set_title and P2 products.
"""
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS

import pytest

from xhs_assistant.publication_contracts import PublishJob
from xhs_assistant.caopanshou_core.lifecycle import WindowLifecycle
from xhs_assistant.caopanshou_core.page_actions import PageActions, REMOVE_SELECTION
from xhs_assistant.caopanshou_core.products import ProductActions
from xhs_assistant.caopanshou_core.pipeline import PublishPipeline
from xhs_assistant.caopanshou_core.screen_geometry import ScreenGeometry
from xhs_assistant.caopanshou_publication import CaopanshouPublisher


class Node:
    def __init__(self, page, name):
        self.page, self.name = page, name
        self.value = 'old title'
        self.text = '--force-device-scale-factor=1.5 '
        self.states = NS(is_displayed=True, has_rect=True, is_whole_in_viewport=True)
        self.rect = NS(size=(80, 20))
        self.scroll = NS(to_see=lambda: page.calls.append(('scroll', name)))

    def __call__(self, name, **kw):
        return self.page(name, **kw)

    def attr(self, name):
        return 'collapsed active checked'

    def parent(self, *args):
        self.page.calls.append(('parent', self.name, args))
        # Distinct nodes prevent ancestor lookup and parent-child lookup from
        # collapsing to the same fake object (especially product checkboxes).
        return Node(self.page, f'{self.name}:parent{args}')

    def children(self, **kw):
        return [Node(self.page, 'one'), Node(self.page, 'two'), Node(self.page, 'three')]

    def input(self, *args):
        self.page.calls.append(('input', self.name, args))

    def clear(self):
        self.page.calls.append(('clear', self.name))

    def click(self):
        self.page.calls.append(('fallback_click', self.name))

    def run_js(self, script):
        self.page.calls.append(('node_js', script))


class Motion:
    def __init__(self, page):
        self.page = page

    def manual_move_to(self, target):
        self.page.calls.append(('move', getattr(target, 'name', target)))
        return self

    def manual_to_see(self, target, **kw):
        self.page.calls.append(('see', target.name, kw))
        return self

    def click(self, target):
        self.page.calls.append(('click', target.name))
        if 'following-sibling::button' in target.name:
            if self.page.on_submit:
                self.page.on_submit()
            if self.page.submit_error:
                raise RuntimeError('synthetic post-dispatch error')
        return self

    def sleep(self):
        self.page.calls.append(('motion_sleep',))
        return self

    def type(self, value):
        self.page.calls.append(('type', value))
        return self

    def show_cursor(self):
        self.page.calls.append(('show_cursor',))


class FakePage:
    def __init__(self):
        self.calls = []
        self.tab = self
        self.url = 'https://creator.xiaohongshu.com/publish/publish'
        self.mactions = Motion(self)
        self.submit_error = False
        self.success = True
        self.finish_error = False
        self.on_submit = None
        self.set = NS(window=NS(size=lambda *v: self.calls.append(('size', v)),
                                location=lambda *v: self.calls.append(('location', v))),
                      activate=lambda: self.calls.append(('activate',)),
                      upload_files=lambda v: self.calls.append(('upload_files', v)))
        self.wait = NS(upload_paths_inputted=lambda: True,
                       ele_displayed=self.displayed,
                       eles_loaded=self.loaded,
                       ele_hidden=lambda *a, **kw: True,
                       ele_deleted=lambda *a, **kw: True)

    def __call__(self, name, **kw):
        self.calls.append(('query', name, kw))
        if name in ('css:xhs-publish-btn', 'css:.progress-container') or '加载中，请稍后' in name:
            return None
        return Node(self, name)

    ele = __call__

    def new_tab(self, url, **kw):
        self.calls.append(('new_tab', url, kw))
        class Version:
            def __call__(_, name, **kw):
                return Node(self, name)
            def close(_):
                self.calls.append(('close_version',))
        self.version = Version()
        return self.version

    def get_tabs(self, **kw):
        return [self.version]

    def get(self, url):
        self.calls.append(('navigate', url))

    def refresh(self):
        self.calls.append(('refresh',))

    def run_js(self, script):
        self.calls.append(('js', script))
        return False if script == REMOVE_SELECTION else None

    def displayed(self, target, **kw):
        self.calls.append(('displayed', getattr(target, 'name', target), kw))
        if isinstance(target, str) and '发布成功' in target:
            return self.success
        return True

    def loaded(self, *args):
        if self.finish_error:
            raise RuntimeError('synthetic cleanup failure')
        return True


def setup_core(page=None, *, style='/* synthetic test page style, NOT original */'):
    page = page or FakePage()
    seen = []
    def lookup(seq):
        seen.append(seq)
        return f'id-{seq}'
    def connect(profile, arguments):
        page.calls.append(('connect', profile, arguments))
        return page
    lifecycle = WindowLifecycle(lookup=lookup, connect=connect,
        geometry=ScreenGeometry(1920, 1040, 1.5, 1), size=(900, 700),
        location=(-10, 20), warning=lambda code: page.calls.append(('warning', code)))
    def factory(tab, boundary):
        return PageActions(tab, keys=NS(DOWN='<DOWN>', ENTER='<ENTER>'),
            sleep=lambda v: page.calls.append(('sleep', v)), uniform=lambda a, b: a,
            choice=lambda items, n, replace: items[:n], style_script=style, boundary=boundary)
    core = PublishPipeline(lifecycle, factory, ProductActions, simulated=True)
    return core, page, seen


def job(**kw):
    return replace(PublishJob('snapshot', 4, 'id-4', ('中文,图片.png', 'b.png'),
                             ('hash-a', 'hash-b'), '标题\n&', ' 正文\n内容 ', ('甲', '乙'), True, '123'), **kw)


def submit_clicks(page):
    return [c for c in page.calls if c[0] == 'click' and 'following-sibling::button' in c[1]]


@pytest.mark.parametrize('bind', [True, False])
def test_actual_actions_joined_through_lifecycle_and_pipeline(bind):
    core, page, seen = setup_core()
    events = []
    result = core.run(job(bind_product=bind, product_id='123' if bind else None), Event(), events.append, 'one')
    assert result['status'] == 'success' and result['success_page'] and result['simulated']
    assert seen == [4]
    assert ('size', (900, 700)) in page.calls and ('location', (-10, 20)) in page.calls
    assert ('upload_files', ['中文,图片.png', 'b.png']) in page.calls
    assert ('input', 'css:[placeholder="填写标题会有更多赞哦"]', ('标题\n&', True)) in page.calls
    assert ('input', 'css:.editor-content', ('正文\n内容', True)) in page.calls
    enters = [x for x in page.calls if x == ('type', '<ENTER>')]
    assert len(enters) == 4  # description 1 + topics N+1 = 3
    searches = [x for x in page.calls if x[0] == 'input' and '搜索商品ID' in x[1]]
    assert bool(searches) is bind
    assert len(submit_clicks(page)) == 1
    assert events.index('submit_intent') < events.index('success_page')
    assert ('refresh',) in page.calls  # only post-success inspiration helper
    assert not [c for c in page.calls if c[0] == 'fallback_click']


def test_intent_persistence_failure_means_zero_clicks():
    core, page, _ = setup_core()
    def event(stage):
        if stage == 'submit_intent':
            raise OSError('disk full')
    result = core.run(job(), Event(), event, 'disk-full')
    assert not result['attempted'] and not submit_clicks(page)


@pytest.mark.parametrize('failure', ['click', 'timeout', 'cleanup', 'success_callback'])
def test_result_boundary_preserved_without_retry(failure):
    core, page, _ = setup_core()
    page.submit_error = failure == 'click'
    page.success = failure != 'timeout'
    page.finish_error = failure == 'cleanup'
    def event(stage):
        if failure == 'success_callback' and stage == 'success_page':
            raise OSError('result receiver failed')
    result = core.run(job(), Event(), event, 'error')
    assert result['attempted'] and len(submit_clicks(page)) == 1
    assert result['success_page'] is (failure in ('cleanup', 'success_callback'))
    assert result['error_type'] == ('post_publish' if result['success_page'] else 'uncertain')
    with pytest.raises(RuntimeError, match='执行 ID'):
        core.run(job(), Event(), event, 'error')
    assert len(submit_clicks(page)) == 1


def test_stop_after_intent_still_waits_for_result():
    core, page, _ = setup_core()
    stop = Event()
    result = core.run(job(), stop, lambda stage: stop.set() if stage == 'submit_intent' else None, 'stop')
    assert result['success_page'] and len(submit_clicks(page)) == 1


def test_fill_only_and_empty_fields_do_not_submit_or_add_topics():
    core, page, _ = setup_core()
    result = core.run(job(title='', body='', topics=(), bind_product=False, product_id=None),
                      Event(), lambda _: None, 'fill', fill_only=True)
    assert result['filled'] and not result['attempted']
    assert not submit_clicks(page) and not [c for c in page.calls if c[0] == 'type']


def test_same_window_second_article_and_cross_window_recheck_each_time():
    core, page, seen = setup_core()
    for i, seq in enumerate([4, 4, 5]):
        assert core.run(job(sequence=seq, profile_id=f'id-{seq}'), Event(), lambda _: None, str(i))['success_page']
    assert seen == [4, 4, 5]
    assert sum(c[0] == 'close_version' for c in page.calls) == 3
    assert len(submit_clicks(page)) == 3
    # No task interval: only source intra-action waits .5/1 etc.
    assert not [c for c in page.calls if c[0] == 'sleep' and c[1] >= 60]


def test_changed_id_prevents_connection():
    core, page, _ = setup_core()
    result = core.run(job(profile_id='old-id'), Event(), lambda _: None, 'changed')
    assert result['status'] == 'failed'
    assert not page.calls


def test_missing_style_fails_before_any_page_action():
    core, page, _ = setup_core(style=None)
    result = core.run(job(), Event(), lambda _: None, 'missing')
    assert result['error_type'] == 'evidence_missing'
    assert not [c for c in page.calls if c[0] in ('click', 'navigate', 'js')]


def test_adapter_uses_core_flags_after_success_receiver_failure(tmp_path):
    core, page, _ = setup_core()
    account = {'base_url': 'http://127.0.0.1:54345', 'profile_id': 'id-4', 'sequence': 4}
    publisher = CaopanshouPublisher(account, tmp_path, offline_core=core)
    def event(stage):
        if stage == 'success_page':
            raise OSError('synthetic save failure')
    result = publisher.execute(job(), Event(), event, 'adapter')
    assert result.attempted and result.success_page and result.post_warning
    assert result.config['simulation'] is True


def test_upload_partial_failure_never_reaches_submit():
    core, page, _ = setup_core()
    page.wait.upload_paths_inputted = lambda: False
    result = core.run(job(), Event(), lambda _: None, 'upload-fail')
    assert not result['attempted'] and not submit_clicks(page)
    assert len([c for c in page.calls if c[0] == 'click' and '上传图片' in c[1]]) == 5


def test_stop_during_source_progress_retry_exits_without_submit():
    core, page, _ = setup_core()
    stop = Event()
    original = page.__class__.__call__
    class QueryPage(FakePage):
        def __call__(self, name, **kw):
            if name == 'css:.progress-container':
                stop.set()
                return Node(self, name)
            return original(self, name, **kw)
    page = QueryPage()
    core, page, _ = setup_core(page)
    result = core.run(job(), stop, lambda _: None, 'progress-stop')
    assert result['status'] == 'cancelled' and not submit_clicks(page)


def test_topic_candidate_exhaustion_preserves_source_enter_sequence():
    core, page, _ = setup_core()
    actions = core.actions_factory(page, lambda: None)
    page.ele = lambda *args, **kw: None
    actions.topics(('甲',))
    assert page.calls.count(('sleep', .2)) == 50
    assert page.calls.count(('type', '<ENTER>')) == 2


def test_title_retry_wrapper_has_five_attempts_and_four_waits():
    core, page, _ = setup_core()
    actions = core.actions_factory(page, lambda: None)
    count = []
    def broken(*args, **kw):
        count.append(1)
        raise RuntimeError('synthetic title failure')
    page.ele = broken
    with pytest.raises(RuntimeError):
        actions.title('x')
    assert len(count) == 5 and page.calls.count(('sleep', 3)) == 4


def test_window_geometry_failure_still_activates_but_activation_error_propagates():
    core, page, _ = setup_core()
    page.set.window.size = lambda *args: (_ for _ in ()).throw(ValueError('bounds'))
    core.lifecycle.acquire(job())
    assert ('warning', 'window_geometry_warning') in page.calls
    assert ('activate',) in page.calls
    page.set.activate = lambda: (_ for _ in ()).throw(RuntimeError('activate'))
    with pytest.raises(RuntimeError, match='activate'):
        core.lifecycle.acquire(job())


def test_new_connection_retry_is_local_to_two_attempts():
    from xhs_assistant.caopanshou_core.connection_attempt import PageConnector
    attempts, waits = [], []
    def opened(*args):
        attempts.append(args)
        raise OSError('offline failure')
    connector = PageConnector(open_browser=opened, options_factory=object, page_factory=object,
                              sleep=waits.append, randint=lambda low, high: 1500)
    with pytest.raises(RuntimeError):
        connector('id-4', [])
    assert len(attempts) == 2 and waits == [1.5]


def test_product_confirmation_failure_halts_before_submit():
    core, page, _ = setup_core()
    page.wait.ele_deleted = lambda *args, **kw: False
    result = core.run(job(), Event(), lambda _: None, 'product-fail')
    assert result['status'] == 'failed' and not result['attempted']
    assert not submit_clicks(page)


def test_product_outside_viewport_requires_evidence_not_guessed_css():
    core, page, _ = setup_core()
    actions = core.actions_factory(page, lambda: None)
    original = FakePage.__call__
    class Outside(FakePage):
        def __call__(self, name, **kw):
            e = original(self, name, **kw)
            if e is not None and name == 'css:.goods-selector-modal-red':
                e.states.is_whole_in_viewport = False
            return e
    page = Outside()
    actions = core.actions_factory(page, lambda: None)
    from xhs_assistant.caopanshou_core.readiness import EvidenceMissing
    with pytest.raises(EvidenceMissing, match='set_modal_style'):
        ProductActions(actions, modal_script=None).add('123')


@pytest.mark.parametrize('works_on,ancestor', [
    ('manual', 'unchecked'),  # A misleading ancestor must not cause extra clicks.
    ('element', 'checked'),  # A misleading ancestor must not suppress recovery.
    ('js', 'checked'),       # Both state checks must use the inner span.
    ('manual', None),        # No span ancestor is needed by the original selector.
])
def test_product_checkbox_state_uses_span_inside_direct_parent(works_on, ancestor):
    from DrissionPage._elements.session_element import make_session_ele

    class Checkbox(Node):
        checked = False

        def parent(self, *args):
            state = 'checked' if self.checked else 'unchecked'
            html = f'<label><input id="box"><span class="{state}"></span></label>'
            if ancestor:
                html = f'<span class="{ancestor}">{html}</span>'
            # Parse a string only: no browser or HTTP session. Real selector
            # semantics distinguish ancestor spans from a sibling status span.
            return make_session_ele(html).ele('#box').parent(*args)

        def attempt(self, kind):
            self.page.checkbox_attempts.append(kind)
            if kind == works_on:
                self.checked = not self.checked

        def click(self):
            self.attempt('element')

        def run_js(self, script):
            assert script == 'this.click()'
            self.attempt('js')

    class Goods(Node):
        def __call__(self, locator, **kw):
            if locator == 'css:input':
                return self.page.checkbox
            return super().__call__(locator, **kw)

    class ProductMotion(Motion):
        def click(self, target):
            if target is self.page.checkbox:
                target.attempt('manual')
            return super().click(target)

    class ProductPage(FakePage):
        def __init__(self):
            super().__init__()
            self.checkbox_attempts = []
            self.checkbox = Checkbox(self, 'checkbox')
            self.mactions = ProductMotion(self)

        def __call__(self, name, **kw):
            if name == 'css:.goods-list-container .goods-list-normal':
                return Goods(self, name)
            return super().__call__(name, **kw)

    page = ProductPage()
    core, _, _ = setup_core(page)
    ProductActions(core.actions_factory(page, lambda: None)).add('123')
    assert page.checkbox.checked
    expected = ['manual', 'element', 'js']
    assert page.checkbox_attempts == expected[:expected.index(works_on) + 1]
