"""Real key/paste events on owned, offline Chromium; no system clipboard access."""
import pytest

from test_xhs_page import chromium, page, XhsPage, read_account
from xhs_assistant.browser_fill import FillError
from xhs_assistant.text_input import TextWriter, validate_text


def record_input_events(page):
    page.evaluate('''()=>{
      window.inputEvents=[];window.editorReads=0;
      for(const type of ['keydown','paste','input','compositionstart','compositionupdate','compositionend'])
        document.addEventListener(type,e=>inputEvents.push({type:e.type,key:e.key,
          ctrl:e.ctrlKey,data:e.data,inputType:e.inputType,
          pasted:e.clipboardData?.getData('text/plain')}));
      Object.defineProperty(document.querySelector('.tiptap'),'editor',{get(){
        editorReads++;throw Error('Editor internals must not be used');
      }});
    }''')


@pytest.mark.parametrize('text', ['👩🏻‍💻', '👨‍👩‍👧‍👦', '🇨🇳', '1️⃣', '❤️', 'e\u0301', '\U00031350'])
def test_text_validation_preserves_unicode_without_dictionary_lookup(text):
    assert validate_text(text) == text


def test_text_validation_normalizes_only_line_endings():
    assert validate_text('四叶草\r\n925银针\r第二段 👩🏻‍💻') == '四叶草\n925银针\n第二段 👩🏻‍💻'


@pytest.mark.parametrize('text', ['正文\t正文', '正文\x00', '\x1b'])
def test_control_characters_fail_before_any_input(page, text):
    record_input_events(page)
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='控制字符'):
            writer.write(field,text,'测试输入',replace=True)
    finally:
        writer.close()
    assert field.input_value()==''
    assert page.evaluate('inputEvents')==[]


def test_replace_uses_select_all_then_single_paste(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('先前的值')
    record_input_events(page)
    writer=TextWriter(page,lambda stage:None)
    try:
        writer.write(field,'新标题🤍','填写标题',replace=True)
    finally:
        writer.close()
    assert field.input_value()=='新标题🤍'
    events=page.evaluate('inputEvents')
    assert [e['pasted'] for e in events if e['type']=='paste']==['新标题🤍']
    assert [e['key'].lower() for e in events if e['type']=='keydown' and e['ctrl'] and e['key'].lower() in ('a','v')]==['a','v']
    assert not any(e['type'].startswith('composition') for e in events)


@pytest.mark.parametrize('text',['X','林','🤍'])
def test_single_character_uses_character_input_without_paste(page,text):
    record_input_events(page)
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    writer=TextWriter(page,lambda stage:None)
    try:
        writer.write(field,text,'单字符标题',replace=True)
    finally:
        writer.close()
    assert field.input_value()==text
    events=page.evaluate('inputEvents')
    assert not any(e['type']=='paste' or e['type'].startswith('composition') for e in events)
    assert ''.join(e['data'] or '' for e in events if e['type']=='input')==text


@pytest.mark.parametrize('text',[
    '正文👩🏻‍💻\n\n925银针\n第二段🇨🇳❤️',
    '\n前导空行\n\n中段\n\n\n尾段',
    '第一行\n第二行',
])
def test_multiline_paste_does_not_invoke_enter_or_internal_editor_commands(page,text):
    record_input_events(page)
    field=page.locator('.tiptap')
    # An editor may bind Enter to accepting a suggestion. Clipboard paragraph
    # insertion must still preserve all blank lines without that key handler.
    field.evaluate("e=>e.addEventListener('keydown',ev=>{if(ev.key==='Enter')ev.preventDefault();})")
    writer=TextWriter(page,lambda stage:None)
    try:
        writer.write(field,text,'填写正文',replace=True)
    finally:
        writer.close()
    assert XhsPage(page,page,read_account(page)).read_copy()['body']==text, field.evaluate(
        'e=>({html:e.innerHTML,text:e.innerText})')
    events=page.evaluate('inputEvents')
    assert [e['pasted'].replace('\r\n','\n') for e in events if e['type']=='paste']==[text]
    assert not any(e['type']=='keydown' and e['key']=='Enter' for e in events)
    assert page.evaluate('editorReads')==0


def test_product_insert_replaces_query_without_paste_or_composition(page):
    page.locator('#add').click()
    field=page.get_by_placeholder('搜索商品ID 或 商品名称')
    field.fill('old-id')
    record_input_events(page)
    writer=TextWriter(page,lambda stage:None)
    try:
        writer.write(field,'exact-id','输入商品 ID',replace=True,mode='insert')
        writer.press(field,'Enter','搜索商品')
    finally:
        writer.close()
    assert field.input_value()=='exact-id'
    events=page.evaluate('inputEvents')
    assert not any(e['type']=='paste' or e['type'].startswith('composition') for e in events)
    assert any(e['type']=='keydown' and e['key']=='Enter' for e in events)


@pytest.mark.parametrize('change',['stop','text','caret','focus'])
def test_interruption_preserves_current_input_and_never_types_next_key(page,change):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    record_input_events(page)
    def interrupt(stage):
        if field.input_value()!='A':
            return
        if change=='stop':
            raise FillError('用户停止')
        if change=='text':
            field.fill('用户修改')
        elif change=='caret':
            field.evaluate('e=>e.setSelectionRange(0,0)')
        elif change=='focus':
            page.locator('.tiptap').focus()
    writer=TextWriter(page,interrupt)
    try:
        with pytest.raises(FillError,match='停止|已变化'):
            writer.write(field,'ABC','逐键输入',mode='keys')
    finally:
        writer.close()
    assert field.input_value()==('用户修改' if change=='text' else 'A')
    assert page.locator('.tiptap').inner_text()==''
    assert not any(e['type']=='keydown' and e['key'] in ('B','C') for e in page.evaluate('inputEvents'))


def test_focus_change_during_select_all_stops_before_paste(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('先前的值')
    record_input_events(page)
    field.evaluate('''e=>e.addEventListener('keydown',ev=>{
      if(ev.ctrlKey&&ev.key.toLowerCase()==='a')document.querySelector('.tiptap').focus();
    })''')
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='焦点'):
            writer.write(field,'替换标题','填写标题',replace=True)
    finally:
        writer.close()
    assert field.input_value()=='先前的值'
    assert page.locator('.tiptap').inner_text()==''
    assert not any(e['type']=='paste' for e in page.evaluate('inputEvents'))


def test_existing_copy_is_not_overwritten_when_empty_field_is_required(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('用户已有标题')
    record_input_events(page)
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='已有内容'):
            writer.write(field,'任务标题','填写标题',replace=True,require_empty=True)
    finally:
        writer.close()
    assert field.input_value()=='用户已有标题'
    assert not any(e['type']=='paste' for e in page.evaluate('inputEvents'))


def test_user_edit_during_pointer_approach_is_not_overwritten(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    record_input_events(page)
    page.evaluate('''()=>document.addEventListener('mousemove',()=>{
      document.querySelector('input[placeholder]').value='用户刚写的标题';
    },{once:true})''')
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='已变化|已有内容'):
            writer.write(field,'任务标题','填写标题',replace=True,require_empty=True)
    finally:
        writer.close()
    assert field.input_value()=='用户刚写的标题'
    assert not any(e['type']=='paste' for e in page.evaluate('inputEvents'))


def test_intercepted_select_all_never_pastes_into_partial_selection(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('用户已有标题')
    record_input_events(page)
    field.evaluate('''e=>e.addEventListener('keydown',ev=>{
      if(ev.ctrlKey&&ev.key.toLowerCase()==='a')ev.preventDefault();
    })''')
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='完整选中'):
            writer.write(field,'任务标题','填写标题',replace=True)
    finally:
        writer.close()
    assert field.input_value()=='用户已有标题'
    assert not any(e['type']=='paste' for e in page.evaluate('inputEvents'))


def test_intercepted_end_key_stops_without_scripted_caret_repair(page):
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('ABC')
    field.evaluate('e=>e.setSelectionRange(0,0)')
    record_input_events(page)
    field.evaluate('''e=>e.addEventListener('keydown',ev=>{
      if(ev.ctrlKey&&ev.key==='End')ev.preventDefault();
    })''')
    writer=TextWriter(page,lambda stage:None)
    try:
        with pytest.raises(FillError,match='移到正文末尾'):
            writer.write(field,'#耳饰','输入话题',position_end=True,mode='keys')
    finally:
        writer.close()
    assert field.input_value()=='ABC'
    assert field.evaluate('e=>[e.selectionStart,e.selectionEnd]')==[0,0]


def test_changed_clipboard_is_not_pasted_or_restored(page):
    # The provider uses navigator.clipboard in this headless test context only.
    from xhs_assistant import text_input
    provider=text_input.clipboard_for(page)
    class ObservedClipboard:
        wrote=False
        def lease(self):return provider.lease()
        def write(self,text):
            token=provider.write(text)
            self.wrote=True
            return token
        def matches(self,token):return provider.matches(token)
    clipboard=ObservedClipboard()
    field=page.get_by_placeholder('填写标题会有更多赞哦')
    field.fill('先前的值')
    record_input_events(page)
    def user_copies(stage):
        if clipboard.wrote:
            clipboard.wrote=False
            page.evaluate("navigator.clipboard.writeText('用户刚复制的内容')")
    writer=TextWriter(page,user_copies,clipboard)
    try:
        with pytest.raises(FillError,match='剪贴板内容已变化'):
            writer.write(field,'任务标题','填写标题',replace=True)
    finally:
        writer.close()
    assert field.input_value()=='先前的值'
    assert not any(e['type']=='paste' for e in page.evaluate('inputEvents'))
    assert page.evaluate('navigator.clipboard.readText()')=='用户刚复制的内容'


@pytest.mark.parametrize('field_name',['标题','正文'])
def test_page_corrupts_pasted_text_stops_before_topics_without_second_paste(page,field_name):
    record_input_events(page)
    page.evaluate('''label=>{
      const field=label==='标题'?document.querySelector('input[placeholder]'):document.querySelector('.tiptap');
      field.addEventListener('input',()=>{
        if(field.tagName==='INPUT')field.value+='x';else field.append('x');
      },{once:true});
    }''',field_name)
    adapter=XhsPage(page,page,read_account(page))
    def no_topics(*args,**kwargs):
        pytest.fail('Corrupted copy must stop before topic lookup or creation')
    adapter._fill_topics=no_topics
    with pytest.raises(FillError,match=field_name+'输入结果与原文不一致'):
        adapter.fill_copy(dict(title='耳饰',body='轻轻转动，显现出',topics='耳饰分享'))
    pastes=[e for e in page.evaluate('inputEvents') if e['type']=='paste']
    assert len(pastes)==(1 if field_name=='标题' else 2)
    assert not page.evaluate('window.submitted===true')
