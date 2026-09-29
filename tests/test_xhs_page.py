"""Real DOM checks on an isolated Chromium page, never the user's logged-in profile."""
import hashlib
import os
from pathlib import Path
from io import BytesIO

import pytest
from test_image_processing import scene
from PIL import Image
from xhs_assistant.integrations.xhs_page import XhsPage, PUBLISH, read_account
from xhs_assistant.browser_fill import FillError
from offline_browser import OfflineBrowser, launch_offline, serve_document

HTML = '''<meta charset="utf-8"><div class="user-info"><span class="name-box">测试账号</span></div>
<div class="others description-text"><div>小红书账号: account-1</div></div>
<input type="file" multiple accept=".jpg,.jpeg,.png,.webp">
<input placeholder="填写标题会有更多赞哦">
<div class="tiptap" contenteditable="true"></div>
<div id="images"></div><button id="add">添加商品</button>
<div class="d-modal" id="goods" style="display:none"><h6>选择商品</h6>
<input placeholder="搜索商品ID 或 商品名称">
<div class="good-card-container"><div class="sku-id"><div>商品ID: exact-id</div><div>规格: 银色</div></div>
<div class="good-selected" onclick="this.querySelector('input').checked=true"><input type="checkbox"></div></div>
<button id="save">保存</button></div><div id="selected"></div>
<button id="submit" onclick="window.submitted=true">发布</button>
<script>
document.querySelector('input[type=file]').onchange=e=>{for(const file of e.target.files){
 const div=document.createElement('div');div.className='img-container';
 const image=document.createElement('img');image.className='img preview';image.src=URL.createObjectURL(file);
 div.append(image);const edit=document.createElement('button');edit.className='edit-btn';div.append(edit);images.append(div);
}};
add.onclick=()=>goods.style.display='block';
save.onclick=()=>{goods.style.display='none';selected.innerHTML='<div class="draggable-good-card-container"><div>商品ID: exact-id</div><div>规格: 银色</div></div>';};
</script>'''


@pytest.fixture(scope='module')
def chromium(offline_test_boundary):
    import socket
    from playwright.sync_api import sync_playwright
    executable=Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Google/Chrome/Application/chrome.exe'
    if not executable.exists(): pytest.fail('Local Chrome required for isolated DOM tests')
    with socket.socket() as proxy_guard, sync_playwright() as pw:
        proxy_guard.bind(('127.0.0.1', 0))
        browser = launch_offline(pw, offline_test_boundary, executable, proxy_guard.getsockname()[1])
        try:
            yield OfflineBrowser(browser)
        finally:
            browser.close()


@pytest.fixture
def page(chromium):
    context=chromium.new_context()
    serve_document(context, HTML)
    p=context.new_page();p.goto(PUBLISH);p.set_default_timeout(1000)
    yield p
    context.close()


def test_upload_content_order_default_spec_and_no_submit(page):
    account=read_account(page);adapter=XhsPage(page,page,account)
    files=[];hashes=[]
    for i,color in enumerate(['red','blue']):
        data=BytesIO();Image.new('RGB',(24,32),color).save(data,format='PNG');content=data.getvalue()
        files.append({'name':f'{i}.png','mimeType':'image/png','buffer':content})
        hashes.append(hashlib.sha256(content).hexdigest())
    adapter.upload(files)
    assert adapter.image_hashes()==hashes
    assert adapter.inspect()['empty'] is False
    adapter.attach_product({'external_id':'exact-id','specs':''})
    assert adapter.selected_spec=='银色'
    assert page.locator('.draggable-good-card-container').count()==1
    assert page.evaluate('window.submitted === true') is False
    with pytest.raises(FillError,match='图片数量'):adapter.upload(files)


def test_update_page_guard_and_body_readback_preserve_linebreaks(page):
    adapter=XhsPage(page,page,read_account(page))
    html = """<p>正文🤍</p><p><br class="ProseMirror-trailingBreak"></p><p>第二段</p><p></p><p><a class="tiptap-topic" data-topic='{"id":"one","name":"耳饰"}'>#耳饰<span>[话题]#</span></a>&nbsp;</p>"""
    page.locator('.tiptap').evaluate('(e,html)=>e.innerHTML=html',html)
    assert adapter.read_copy()=={'body':'正文🤍\n\n第二段','topics':['耳饰'],'topic_ids':['one']}
    page.goto('https://creator.xiaohongshu.com/publish/update?id=existing')
    with pytest.raises(FillError,match='已切换'):adapter.guard('检查')


def test_composition_mixed_body_and_title_no_paste(page, monkeypatch):
    from xhs_assistant.pinyin_input import CompositionWriter
    original = CompositionWriter.__init__
    monkeypatch.setattr(CompositionWriter, '__init__', lambda self,p,c: original(self,p,c,delay_ms=0))
    page.evaluate('''()=>{window.inputs=[];for(const t of ['compositionend','paste','input'])
      document.addEventListener(t,e=>inputs.push({type:e.type,data:e.data}));}''')
    adapter = XhsPage(page,page,read_account(page))
    copy = dict(title='四叶草耳饰', body='正文👩🏻‍💻 (｡･ω･｡)ﾉ♡\n\n925银针\n第二段🇨🇳❤️', topics='')
    adapter.fill_copy(copy)
    assert adapter.read_copy()['body'] == copy['body']
    events = page.evaluate('window.inputs')
    assert not any(e['type'] == 'paste' for e in events)
    assert any(e['type'] == 'compositionend' and e['data'] == '四叶草' for e in events)
    assert any(e['type'] == 'input' and e['data'] == '👩🏻‍💻' for e in events)
    assert not page.evaluate('window.submitted === true')


def test_stop_cancels_only_uncommitted_composition(page):
    from xhs_assistant.pinyin_input import CompositionWriter
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    def stop(stage):
        if field.input_value() == 'li': raise FillError('停止')
    writer = CompositionWriter(page, stop, delay_ms=0)
    try:
        with pytest.raises(FillError, match='停止'): writer.write(field, '林', '标题')
        assert field.input_value() == ''
    finally: writer.close()


def test_user_edit_is_preserved_and_stops_writer(page):
    from xhs_assistant.pinyin_input import CompositionWriter
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    def interrupt(stage):
        if field.input_value() == 'li': field.fill('用户修改')
    writer = CompositionWriter(page, interrupt, delay_ms=0)
    try:
        with pytest.raises(FillError, match='已变化'): writer.write(field, '林', '标题')
        assert field.input_value() == '用户修改'
    finally: writer.close()


def test_topic_matching_after_composition_keeps_body(page, monkeypatch):
    from xhs_assistant.pinyin_input import CompositionWriter
    original = CompositionWriter.__init__
    monkeypatch.setattr(CompositionWriter, '__init__', lambda self,p,c: original(self,p,c,delay_ms=0))
    page.evaluate('''()=>{
      const box=document.createElement('div');box.id='creator-editor-topic-container';document.body.append(box);
      for(const name of ['耳','耳饰','小众']){
        const option=document.createElement('button');option.className='item';
        const label=document.createElement('span');label.className='name';label.textContent='#'+name;option.append(label);
        option.onclick=()=>{
          const e=document.querySelector('.tiptap');const walk=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);
          let n,last;while(n=walk.nextNode())if(n.textContent.includes('#'))last=n;
          const text=last.textContent;last.textContent=text.slice(0,text.lastIndexOf('#'));
          const tag=document.createElement('a');tag.className='tiptap-topic';tag.contentEditable='false';
          tag.dataset.topic=JSON.stringify({id:name,name});tag.textContent='#'+name;last.after(tag);
        };box.append(option);
      }
    }''')
    adapter = XhsPage(page,page,read_account(page))
    adapter.fill_copy(dict(title='耳饰',body='正文👩🏻‍💻\n第二段',topics='耳饰,小众'))
    assert adapter.read_copy()['topics'] == ['耳饰','小众']
    assert adapter.read_copy()['body'] == '正文👩🏻‍💻\n第二段'


def test_topic_decoration_rewrap_and_class_changes_are_not_user_edits(page):
    from xhs_assistant.pinyin_input import CompositionWriter
    field = page.locator('.tiptap')
    page.evaluate('''()=>{
      const e=document.querySelector('.tiptap');
      e.addEventListener('compositionend',()=>setTimeout(()=>{
        const span=document.createElement('span');span.className='suggestion';
        span.dataset.decorationId=String(Math.random());
        while(e.firstChild)span.append(e.firstChild);e.append(span);
        const r=document.createRange();r.selectNodeContents(e);r.collapse(false);
        const s=getSelection();s.removeAllRanges();s.addRange(r);
      },25));
    }''')
    writer = CompositionWriter(page, lambda stage: None, delay_ms=50)
    try:
        writer.write(field, '#耳饰分享', '正文')
        assert field.inner_text() == '#耳饰分享'
    finally: writer.close()


def test_caret_move_still_stops_without_changing_text(page):
    from xhs_assistant.pinyin_input import CompositionWriter
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    def move(stage):
        if field.input_value() == 'li': field.evaluate('e=>e.setSelectionRange(0,0)')
    writer = CompositionWriter(page, move, delay_ms=0)
    try:
        with pytest.raises(FillError, match='已变化'): writer.write(field, '林', '标题')
        assert field.input_value() == 'li'
    finally: writer.close()


def test_pointer_emits_movement_before_click_and_can_stop(page):
    from xhs_assistant.integrations.pointer import move_click
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    page.evaluate('''()=>{window.pointerLog=[];for(const t of ['mousemove','mousedown','mouseup'])
      document.addEventListener(t,e=>pointerLog.push({type:e.type,x:e.clientX,y:e.clientY}));}''')
    move_click(page, field)
    events = page.evaluate('pointerLog')
    down = next(i for i,e in enumerate(events) if e['type']=='mousedown')
    movement = [e for e in events[:down] if e['type']=='mousemove']
    assert len({(e['x'], e['y']) for e in movement}) > 2
    assert [e['type'] for e in events if e['type']!='mousemove'] == ['mousedown','mouseup']
    box = field.bounding_box()
    assert box['x'] <= events[down]['x'] <= box['x']+box['width']
    assert box['y'] <= events[down]['y'] <= box['y']+box['height']
    assert field.evaluate('e=>document.activeElement===e')
    page.evaluate('pointerLog=[]')
    calls = 0
    def stop():
        nonlocal calls
        calls += 1
        if calls == 3: raise FillError('停止移动')
    with pytest.raises(FillError): move_click(page, field, stop)
    assert not any(e['type']=='mousedown' for e in page.evaluate('pointerLog'))


def test_paragraph_command_avoids_topic_enter_handler(page):
    from xhs_assistant.pinyin_input import CompositionWriter
    field = page.locator('.tiptap')
    page.evaluate('''()=>{
      const e=document.querySelector('.tiptap');window.newlines=0;window.enterKeys=0;
      e.editor={commands:{splitBlock:()=>{window.newlines++;return document.execCommand('insertParagraph');}}};
      e.addEventListener('keydown',ev=>{if(ev.key==='Enter'){window.enterKeys++;ev.preventDefault();}});
    }''')
    writer = CompositionWriter(page, lambda stage: None, delay_ms=0)
    try:
        writer.write(field, '#耳饰\n#小众', '正文')
        assert page.evaluate('newlines') == 1
        assert page.evaluate('enterKeys') == 0
        assert XhsPage(page,page,read_account(page)).read_copy()['body'] == '#耳饰\n#小众'
    finally: writer.close()


def test_pointer_retargets_after_layout_moves(page):
    from xhs_assistant.integrations.pointer import move_click
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    page.evaluate('''()=>{window.moves=0;document.addEventListener('mousemove',()=>{
      moves++;if(moves===8)document.querySelector('input[placeholder]').style.marginTop='120px';
    });}''')
    validations = []
    move_click(page, field, before_click=lambda: validations.append(field.bounding_box()))
    assert len(validations) >= 4  # Initial move was rejected, then relocated and revalidated.
    assert validations[-1]['y'] > validations[0]['y']
    assert field.evaluate("e=>e.style.marginTop") == '120px'
    assert field.evaluate('e=>document.activeElement===e')


def product_results(page):
    from xhs_assistant.integrations.product_search import ProductSearch
    page.locator('#add').click()
    modal = page.locator('#goods')
    search = modal.locator('input[placeholder]')
    search.fill('exact-id')
    return ProductSearch(page, modal, search, 'exact-id', lambda: None)


def test_product_different_ids_selects_only_exact(page):
    page.evaluate('''() => {
      const row=document.querySelector('.good-card-container').cloneNode(true);
      row.innerHTML=row.innerHTML.replace('exact-id','other-id');goods.append(row);
    }''')
    XhsPage(page,page,read_account(page)).attach_product({'external_id':'exact-id'})
    assert page.locator('.good-card-container input:checked').count() == 1
    assert not page.locator('.good-card-container').last.locator('input').is_checked()


@pytest.mark.parametrize('mode', ['duplicate', 'empty', 'loading'])
def test_product_ambiguous_empty_loading_stop(page, mode):
    results = product_results(page)
    page.evaluate('''mode => {
      const row=document.querySelector('.good-card-container');
      if(mode==='duplicate')goods.append(row.cloneNode(true));
      if(mode==='empty')row.remove();
      if(mode==='loading')goods.setAttribute('aria-busy','true');
    }''', mode)
    with pytest.raises(FillError, match='未稳定'):
        results.wait(timeout=.35, quiet=.1)
    assert page.locator('.draggable-good-card-container').count() == 0


def test_product_late_results_restart_settling_and_preclick_guard(page):
    results = product_results(page)
    page.evaluate('''() => {
      setTimeout(()=>{const row=document.querySelector('.good-card-container').cloneNode(true);
        row.id='late';row.innerHTML=row.innerHTML.replace('exact-id','old-id');goods.append(row);},80);
      setTimeout(()=>document.querySelector('#late').remove(),180);
    }''')
    results.wait(timeout=2, quiet=.25)
    assert len(results.settled['rows']) == 1
    page.evaluate("document.querySelector('.good-card-container').append(document.createTextNode('changed'))")
    with pytest.raises(FillError, match='结果已变化'): results.validate()


def test_product_changed_query_and_stop(page):
    results = product_results(page)
    results.search.fill('next-id')
    with pytest.raises(FillError, match='搜索框'): results.wait(timeout=.4)
    results.search.fill('exact-id')
    def stop(): raise FillError('用户停止')
    results.checkpoint = stop
    with pytest.raises(FillError, match='用户停止'): results.wait()


def test_product_late_duplicate_during_mouse_movement_never_clicks(page):
    from xhs_assistant.integrations.pointer import move_click
    results = product_results(page)
    card = results.wait(quiet=.1)
    page.evaluate('''() => {
      document.addEventListener('mousemove',()=>{
        goods.append(document.querySelector('.good-card-container').cloneNode(true));
      },{once:true});
      window.downs=0;document.addEventListener('mousedown',()=>downs++);
    }''')
    with pytest.raises(FillError, match='结果已变化'):
        move_click(page,card.locator('.good-selected'),before_click=results.validate)
    assert page.evaluate('downs') == 0


@pytest.mark.parametrize('failed', [False, True])
def test_adapter_exit_keeps_pointer_until_refresh(page, monkeypatch, failed):
    from contextlib import contextmanager
    from xhs_assistant.integrations.xhs_page import XhsAdapter
    from xhs_assistant.integrations.pointer import move_click
    from test_browser_fill import ACCOUNT
    @contextmanager
    def browser(self, base_url, profile_id):
        yield page.context
    monkeypatch.setattr(XhsAdapter, 'browser', browser)
    adapter=XhsAdapter()
    try:
        with adapter.connect(ACCOUNT):
            move_click(page,page.get_by_placeholder('填写标题会有更多赞哦'))
            if failed:raise FillError('模拟中断')
    except FillError:
        assert failed
    dot=page.locator('#__xhs-assistant-pointer')
    assert dot.count()==1 and dot.is_visible()
    assert page.context.pages==[page]  # Only the helper tab was closed.
    page.mouse.move(110,120)
    assert dot.evaluate('e=>e.style.left')=='110px'
    assert dot.evaluate('e=>e.style.top')=='120px'
    with adapter.connect(ACCOUNT):
        move_click(page,page.get_by_placeholder('填写标题会有更多赞哦'))
    assert dot.count()==1  # Reconnecting must not duplicate the marker/listeners.
    page.reload()
    assert dot.count()==0 and page.evaluate('window.__xhsPointer === undefined')
    assert page.evaluate('window.submitted===true') is False


def test_pointer_visual_tracks_events_does_not_block_and_cleans_up(page):
    from xhs_assistant.integrations.pointer import move_click, remove_pointer
    field = page.get_by_placeholder('填写标题会有更多赞哦')
    move_click(page,field)
    dot = page.locator('#__xhs-assistant-pointer')
    assert dot.is_visible()
    assert dot.evaluate("e=>getComputedStyle(e).pointerEvents") == 'none'
    assert field.evaluate('e=>document.activeElement===e')
    box = field.bounding_box()
    x = float(dot.evaluate('e=>parseFloat(e.style.left)'))
    assert box['x'] < x < box['x']+box['width']
    assert x == page.evaluate('window.__xhsPointerState.x')
    remove_pointer(page)
    assert dot.count() == 0
    assert page.evaluate('window.__xhsPointer === undefined')


def test_full_service_fill_and_log_on_isolated_dom(chromium, scene, monkeypatch):
    from contextlib import contextmanager
    from threading import Event
    from test_browser_fill import ready
    from xhs_assistant.operation_log import OperationLog
    from xhs_assistant.pinyin_input import CompositionWriter
    original=CompositionWriter.__init__
    monkeypatch.setattr(CompositionWriter,'__init__',lambda self,p,c:original(self,p,c,delay_ms=0))
    service,attempt=ready(scene)
    context=chromium.new_context()
    # Fixture starts with an empty editor; no user's logged-in profile is used.
    serve_document(context, HTML.replace('exact-id','1'))
    page=context.new_page();page.goto(PUBLISH)
    home=context.new_page();home.goto('https://creator.xiaohongshu.com/new/home')
    class Adapter:
        @contextmanager
        def connect(self,account):
            yield XhsPage(page,home,{'account_name':'测试账号','account_id':'account-1'})
    # inspect correctly rejects existing content; the test's empty editor is visible
    # solely to model the platform editor that appears after upload.
    page.locator('.tiptap').evaluate('e=>e.remove()')
    page.locator('input[type=file]').evaluate('''e=>e.addEventListener('change',()=>{
      if(!document.querySelector('.tiptap')){
        const d=document.createElement('div');d.className='tiptap';d.contentEditable='true';document.body.append(d);
      }
    })''')
    try:
        assert '待浏览器检查' in service.run(attempt,Adapter(),Event())
        result=service.history(attempt['snapshot']['track_id'],attempt['snapshot']['draft_id'])[0]
        assert result['state']=='filled'
        import json
        assert json.loads(result['evidence'])['verified'] is True
        assert page.evaluate('window.submitted===true') is False
        rows=OperationLog(scene[0].db).read(attempt['snapshot']['draft_id'],source='浏览器填写').result()
        assert rows[0]['stage']=='已填写'
        assert not any(row['level']=='错误' for row in rows)
    finally:context.close()
