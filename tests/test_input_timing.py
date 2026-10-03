from types import SimpleNamespace
from contextlib import contextmanager
import pytest
from test_production_ui import APP
from test_xhs_page import chromium,page
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
from xhs_assistant import input_timing
from xhs_assistant.input_timing_ui import InputTimingWidget
from xhs_assistant.integrations.plan_publisher import PlanPublisher
from xhs_assistant.integrations.track_browser import TrackBrowserAdapter


def test_saved_delay_reopens_and_other_directory_keeps_default(tmp_path,monkeypatch):
    root=tmp_path/'settings'
    runtime=Runtime(root);lib=Library(runtime)
    widget=InputTimingWidget(SimpleNamespace(service=lib));widget.show();APP.processEvents()
    try:
        assert widget.minimum.value()==200 and widget.maximum.value()==300
        widget.minimum.setValue(220)
        assert input_timing.load(lib)==(220,300) and '已保存' in widget.status.text()
        original=lib.db.set
        monkeypatch.setattr(lib.db,'set',lambda *_:(_ for _ in ()).throw(OSError('disk test')))
        widget.maximum.setValue(400)
        assert input_timing.load(lib)==(220,300) and widget.maximum.value()==400
        assert '尚未生效' in widget.status.text() and not widget.retry.isHidden()
        monkeypatch.setattr(lib.db,'set',original);widget.retry.click()
        assert input_timing.load(lib)==(220,400) and widget.retry.isHidden()
    finally:widget.close();runtime.close()
    runtime=Runtime(root)
    try:assert input_timing.load(Library(runtime))==(220,400)
    finally:runtime.close()
    runtime=Runtime(tmp_path/'other')
    try:assert input_timing.load(Library(runtime))==(200,300)
    finally:runtime.close()


@pytest.mark.parametrize('value',[(0,100),(100,99),(True,100),(100,3001),'45'])
def test_reject_invalid_delay(value):
    with pytest.raises(ValueError):input_timing.validate(value)


@pytest.mark.parametrize('plan',[False,True])
def test_saved_pacing_reaches_owned_page_writer_without_identity_change(page,plan):
    account=dict(sequence=1,profile_id='offline',base_url='http://127.0.0.1:54345',identity_mode='window',account_id='',account_name='')
    adapter=PlanPublisher(account,lambda:False) if plan else TrackBrowserAdapter(1)
    adapter.input_cpm=123
    @contextmanager
    def browser(*_):yield page.context
    adapter.browser=browser
    with adapter.connect(account) as wrapped:
        writer=wrapped.composition_writer()
        try:assert writer.chars_per_minute==123
        finally:writer.close()
        assert wrapped.account==account


def test_range_draws_per_note_and_keeps_legacy_setting(tmp_path,monkeypatch):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime)
    try:
        lib.db.set('publication_input_delay_ms','80')
        assert input_timing.load(lib)==(200,300)
        input_timing.save(lib,(180,320))
        values=iter([180,320,210])
        monkeypatch.setattr(input_timing.random,'randint',lambda low,high:next(values))
        assert [input_timing.sample(input_timing.load(lib)) for _ in range(3)]==[180,320,210]
        assert lib.db.get('publication_input_delay_ms')=='80'
    finally:runtime.close()


def test_invalid_range_does_not_replace_saved_value(tmp_path):
    runtime=Runtime(tmp_path/'data');lib=Library(runtime)
    widget=InputTimingWidget(SimpleNamespace(service=lib));widget.show();APP.processEvents()
    try:
        widget.minimum.setValue(400)
        assert input_timing.load(lib)==(200,300)
        assert '尚未生效' in widget.status.text()
        widget.maximum.setValue(500)
        assert input_timing.load(lib)==(400,500)
    finally:widget.close();runtime.close()


def test_character_pacing_handles_pinyin_and_emoji(page,monkeypatch):
    from xhs_assistant.pinyin_input import CompositionWriter,graphemes
    page.locator('.tiptap').click()
    clock=[0.0];waits=[]
    monkeypatch.setattr('xhs_assistant.pinyin_input.time.monotonic',lambda:clock[0])
    def wait(ms):waits.append(ms);clock[0]+=ms/1000
    monkeypatch.setattr(page,'wait_for_timeout',wait)
    writer=CompositionWriter(page,lambda _:None);writer.chars_per_minute=120
    text='耳环A👩🏻‍💻'
    try:
        writer.write(page.locator('.tiptap'),text,'offline')
        assert clock[0]==pytest.approx(len(list(graphemes(text)))*.5)
        assert max(waits)<=100
        assert page.locator('.tiptap').inner_text()==text
    finally:writer.close()
