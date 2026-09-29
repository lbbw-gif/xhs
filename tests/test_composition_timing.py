"""Offline timing trials and explicit corruption injection, never live profiles."""
import pytest
from unittest.mock import Mock
from test_xhs_page import chromium, page, read_account, XhsPage
from xhs_assistant.pinyin_input import CompositionWriter
from xhs_assistant.browser_fill import FillError


@pytest.mark.parametrize('delay', [0, 45, 100])
@pytest.mark.parametrize('trial', range(3))
def test_pinyin_timing_trial(page, delay, trial):
    field = page.locator('.tiptap')
    text = '光线下轻轻转动，显现出若隐若现的细光感'
    writer = CompositionWriter(page, lambda stage: None, delay_ms=delay)
    try:
        writer.write(field, text, '本地节奏对照')
        assert XhsPage(page, page, read_account(page)).read_copy()['body'] == text
    finally:
        writer.close()


@pytest.mark.parametrize('field_name', ['标题', '正文'])
def test_corrupted_text_stops_before_topics(page, monkeypatch, field_name):
    original = CompositionWriter.write
    init = CompositionWriter.__init__
    monkeypatch.setattr(CompositionWriter, '__init__', lambda self,p,c: init(self,p,c,delay_ms=0))
    def injected(self, field, text, stage, **kw):
        result = original(self, field, text, stage, **kw)
        if stage == '拼音填写'+field_name:
            # Deliberate fault: this is not a claim to reproduce the platform cause.
            field.evaluate("e=>{if(e.tagName==='INPUT')e.value+='x';else e.append(document.createTextNode('x'));}")
        return result
    monkeypatch.setattr(CompositionWriter, 'write', injected)
    adapter = XhsPage(page,page,read_account(page))
    topics = Mock();monkeypatch.setattr(adapter, '_fill_topics', topics)
    with pytest.raises(FillError, match=field_name+'输入结果与原文不一致'):
        adapter.fill_copy(dict(title='耳饰',body='轻轻转动，显现出',topics='耳饰分享'))
    topics.assert_not_called()
    assert not page.evaluate('window.submitted === true')
