"""E04 exact UTF-8 evidence and show_cursor control flow; offline only."""
import hashlib
from types import SimpleNamespace as NS

import pytest

from xhs_assistant.caopanshou_core.cursor import CursorActions
from xhs_assistant.caopanshou_core.page_scripts import (
    UPLOAD_PAGE_STYLE, PRODUCT_MODAL_STYLE, CURSOR_SCRIPT,
)
from xhs_assistant.caopanshou_core.page_actions import PageActions
from xhs_assistant.caopanshou_core.products import ProductActions, RESET_MODAL
from test_caopanshou_pipeline import FakePage


@pytest.mark.parametrize('script,chars,size,digest', [
    (UPLOAD_PAGE_STYLE,481,481,'d054d7c9d9458c9cfc7254ce151c38da2d507b3fd17cb2bad50b9b6d63bd354f'),
    (PRODUCT_MODAL_STYLE,859,885,'01a14b2e7c32862a5042f9e48008f496b67fcb551fbb9c9812d62be06fa505a9'),
    (CURSOR_SCRIPT,644,710,'9a0e89c5553e7b2f767f09514354745e5733dda33234e6c188a3f795174b2d93'),
])
def test_exact_exported_constants(script,chars,size,digest):
    assert len(script)==chars and len(script.encode('utf-8'))==size
    assert hashlib.sha256(script.encode('utf-8')).hexdigest()==digest


@pytest.mark.parametrize('exists', [False, True])
def test_cursor_lookup_precedes_injection_and_prevents_duplicates(exists):
    calls=[]
    def lookup(selector, **kwargs):
        calls.append((selector, kwargs))
        return exists
    cursor=CursorActions()
    cursor.owner=NS(ele=lookup, run_js=lambda value:calls.append(value))
    assert cursor.show_cursor() is None
    assert calls==[('#__pointer__', {'timeout':.5})]+([] if exists else [CURSOR_SCRIPT])


def test_cursor_explicit_owner_and_failure_boundaries():
    cursor=CursorActions()
    cursor.owner=None
    def fail(*args, **kwargs):
        raise OSError('sensitive transport details')
    with pytest.raises(OSError):
        cursor.show_cursor(NS(ele=fail))
    with pytest.raises(RuntimeError,match='网页自动化失败'):
        cursor.show_cursor(NS(ele=lambda *a,**kw:False,run_js=fail))


def actions(page):
    return PageActions(page, keys=NS(), sleep=lambda _:None,
                       uniform=lambda a,b:a, choice=lambda *a,**kw:[])


def test_prepare_uses_exact_default_script_after_cursor():
    page=FakePage()
    actions(page).prepare()
    marker=page.calls.index(('show_cursor',))
    assert page.calls[marker+1]==('js', UPLOAD_PAGE_STYLE)


def test_modal_style_then_reset_only_for_outside_viewport():
    class Outside(FakePage):
        def __call__(self,name,**kw):
            value=super().__call__(name,**kw)
            if value is not None and name=='css:.goods-selector-modal-red':
                value.states.is_whole_in_viewport=False
            return value
    page=Outside()
    ProductActions(actions(page)).add('123')
    scripts=[c[1] for c in page.calls if c[0]=='js']
    assert scripts==[PRODUCT_MODAL_STYLE, RESET_MODAL]
    inside=FakePage()
    ProductActions(actions(inside)).add('123')
    assert [c[1] for c in inside.calls if c[0]=='js']==[RESET_MODAL]
