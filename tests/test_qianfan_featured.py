import json
from pathlib import Path
import socket

from xhs_assistant import qianfan_edge, qianfan_featured_edge as bridge
from xhs_assistant.library import Library
from xhs_assistant.qianfan_featured import FeaturedLedger
from xhs_assistant.storage import Runtime


def test_featured_mailbox_claim_stop_and_recover(tmp_path, monkeypatch):
    root = tmp_path / 'mailbox'
    root.mkdir()
    monkeypatch.setattr(qianfan_edge, 'mailbox', lambda: root)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    extension, binding = 'a' * 32, '1' * 32
    settings = {'extension': extension, 'binding': binding}
    (root / f'{extension}.{binding}.fixture.listener').touch()
    runtime = Runtime(tmp_path / 'data')
    try:
        ledger = FeaturedLedger(Library(runtime))
        product = 'b' * 24
        note = 'c' * 24

        def add_local(conn):
            conn.execute('INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                         (note, 'account', '账号', '笔记', '2026-12-02'))
            conn.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (note, product))

        ledger.library.db.submit(add_local).result()
        initial = ledger.start()
        assert initial['priority'] == [product]
        job = bridge.enqueue(initial, settings)
        assert qianfan_edge.request(root, extension, '2' * 32, {'method': 'featured_next'}) == {}
        assert qianfan_edge.request(root, extension, binding, {'method': 'featured_next'})['id'] == job['id']
        assert qianfan_edge.request(root, extension, binding, {'method': 'featured_next'}) == {}
        intent = {'status': 'pending', 'product_id': product, 'intent': {'before': [], 'wanted': [note]}}
        request = {'method': 'featured_intent', 'id': job['id'], 'event': intent}
        assert qianfan_edge.request(root, extension, binding, request)['accepted']
        assert not qianfan_edge.request(root, extension, binding, request)['accepted']
        bridge.stop(root, job['id'])
        assert qianfan_edge.request(root, extension, binding, {
            'method': 'featured_heartbeat', 'id': job['id'], 'event': {},
        })['cancelled']
        for phase, payload, file in bridge.events(root, job['id']):
            ledger.record(job['id'], phase, payload)
            file.unlink()
        ledger.record(job['id'], 'finish', {'status': 'stopped'})
        bridge.release(root, job['id'])
        assert ledger.products(job['id'])[0]['status'] == 'pending'
        recovered = ledger.start()
        assert recovered['priority'] == [product]
        assert recovered['recovery'] == {product: intent['intent']}
        ledger.record(recovered['id'], 'outcome', {
            'product_id': product, 'status': 'selected', 'before_count': 1,
        })
        ledger.record(recovered['id'], 'finish', {'status': 'done'})
        assert ledger.start()['priority'] == []
    finally:
        runtime.close()


def test_featured_desktop_entry_and_result(tmp_path, monkeypatch):
    from tests.test_library_ui import APP, settle
    from xhs_assistant.app import MainWindow

    root = tmp_path / 'mailbox'
    root.mkdir()
    monkeypatch.setattr(qianfan_edge, 'mailbox', lambda: root)
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    extension, binding = 'a' * 32, '1' * 32
    (root / f'{extension}.{binding}.fixture.listener').touch()
    window = MainWindow(Runtime(tmp_path / 'data'))
    try:
        host = window.library
        settle(host)
        host.service.db.set('qianfan_edge', json.dumps({'extension': extension, 'binding': binding}))
        assert host.navigate('商品精选笔记')
        page = host.qianfan_featured
        page.start_btn.click()
        APP.processEvents()
        job = qianfan_edge.request(root, extension, binding, {'method': 'featured_next'})
        assert job['kind'] == bridge.KIND and page.running
        for method, event in (
            ('featured_outcome', {'status': 'added', 'product_id': 'b'*24, 'title': '耳钉', 'before_count': 7, 'added_count': 1}),
            ('featured_finish', {'status': 'done', 'products': 1}),
        ):
            assert qianfan_edge.request(root, extension, binding, {'method': method, 'id': job['id'], 'event': event})['accepted']
        page.poll()
        assert not page.running
        assert '1 件补选成功，新增 1 篇' in page.summary.text()
        assert page.table.item(0, 1).text() == '7'
    finally:
        window.close()


HTML = """<!doctype html><meta charset="utf-8">
<style>
.note-list .d-table__content {height:160px;overflow:auto}
.note-list tr {height:60px}
.note-material-relate-drawer {display:block}
</style>
<h6 class="d-tabs-header-label">精选笔记</h6>
<button id="reset">重置</button>
<div id="ark-app-itemark-mount-container"></div>
<script>
const mount = document.querySelector('#ark-app-itemark-mount-container');
const id = value => value.toString(16).padStart(24,'0');
const cases = [
  {id:id(10), name:'混合样本', original:[1,2,3,4,5,6,7], notes:[1,2,3,4,5,6,7,8], ordinary:[9], reviews:[50]},
  {id:id(11), name:'遇到平台限额', original:[30], notes:[31,31,32,33,34], ordinary:[35], capacity:2, disabled:32},
  {id:id(12), name:'单件加载失败', original:[], notes:[13], ordinary:[13], error:true},
  {id:id(13), name:'无候选', original:[], notes:[]},
];
let currentPage=1;
let drawer=null;
let mode='';
let saves=[];
let intents=[];
const vnode = (name, el, props, children=[]) => ({component:{type:{name},props,subTree:{el,children}}});
const productPage = () => cases.slice((currentPage-1)*2,currentPage*2);

function renderList() {
  mount.innerHTML='<table><thead><tr><th>笔记关联状态</th></tr></thead><tbody></tbody></table>'+
    '<div class="d-pagination"><span class="d-pagination-total">共 4 条，2 页</span>'+
    '<div id="prev" class="d-pagination-page '+(currentPage===1?'disabled':'')+'">上页</div>'+
    '<div class="d-pagination-page --color-primary"><span class="d-pagination-page-content">'+currentPage+'</span></div>'+
    '<div id="next" class="d-pagination-page '+(currentPage===2?'disabled':'')+'">下页</div></div>';
  for(const entry of productPage()){
    const tr=document.createElement('tr');
    tr.innerHTML='<td class="product-info-cell"><span class="product-title">'+entry.name+'</span> 商品ID: '+entry.id+'</td>'+
      '<td>'+(entry.original.length?'已关联：'+entry.original.length+'篇':'未关联笔记')+'</td>'+
      '<td><button>管理精选笔记</button></td>';
    tr.querySelector('button').onclick=()=>openDrawer(entry);
    mount.querySelector('tbody').append(tr);
  }
  document.querySelector('#prev').onclick=()=>{currentPage=1;renderList()};
  document.querySelector('#next').onclick=()=>{currentPage=2;renderList()};
}
function closeDrawer(){
  drawer.remove();
  drawer=null;
  mount._vnode=null;
}
function openDrawer(entry){
  if(entry.error) return;
  drawer=document.createElement('div');
  drawer.className='note-material-relate-drawer';
  document.body.append(drawer);
  const selected = new Set(entry.original);
  drawer.innerHTML='<div class="note-list"><div class="d-segment-item active">商品笔记</div>'+
    '<div class="sort-table-list"><div class="d-table__content"><table><tbody class="d-table__body"></tbody></table></div></div></div>'+
    '<div class="selected-list"><h6></h6><div class="selected-list-content"></div><button>取消</button><button>确定操作</button></div>';
  const list = drawer.querySelector('.note-list');
  const table = drawer.querySelector('.sort-table-list');
  const wrap = drawer.querySelector('.selected-list-content');
  let noteNodes=[];
  let notes=entry.notes;
  let loading=false;
  function redraw(waitingForExisting=false){
    wrap.replaceChildren();
    const right=[];
    const shown = waitingForExisting ? [] : [...selected];
    drawer.querySelector('h6').textContent=shown.length?'已关联的笔记（'+shown.length+'）':'已关联的笔记';
    if(!shown.length) wrap.innerHTML='<p>暂无关联笔记</p><p>请从左侧表格中选择</p>';
    for(const n of shown){
      const item=document.createElement('div');
      item.className='selected-list-item';
      const inner=document.createElement('span');
      inner.textContent='笔记 '+n;
      item.append(inner);
      wrap.append(item);
      right.push(vnode('NoteItem',inner,{noteInfo:{noteId:id(n)}}));
    }
    mount._vnode=vnode('NoteRelateDrawer',drawer,{itemId:entry.id,visible:true},[
      vnode('BaseTable',table,{loading,dataSource:notes.map(n=>({noteId:id(n)}))},noteNodes),
      ...right,
    ]);
  }
  function renderCandidates(category){
    notes = (category==='商品笔记'?entry.notes:category==='普通笔记'?entry.ordinary:entry.reviews)||[];
    const tbody=list.querySelector('tbody');
    tbody.replaceChildren();
    table.querySelector('.empty-candidate')?.remove();
    if(!notes.length){
      const empty=document.createElement('p');
      empty.className='empty-candidate';
      empty.textContent='暂无'+category;
      table.append(empty);
    }
    noteNodes=[];
    for (const n of notes) {
    const row = document.createElement('tr');
    row.innerHTML='<td><div class="d-checkbox"><input type="checkbox"></div></td><td class="title-link-text">笔记 '+n+'</td>';
    const checkbox = row.querySelector('input');
    checkbox.checked = selected.has(n);
    checkbox.disabled = entry.disabled===n;
    row.querySelector('.d-checkbox').onclick=()=>{
      if(checkbox.disabled || selected.has(n)) return;
      if(entry.capacity&&selected.size>=entry.capacity){
        const toast=document.createElement('div');
        toast.setAttribute('role','alert');
        toast.textContent='已达到精选笔记上限';
        document.body.append(toast);
        setTimeout(()=>toast.remove(),1800);
        return;
      }
      selected.add(n);
      checkbox.checked=true;
      redraw();
    };
    tbody.append(row);
    noteNodes.push(vnode('Tr', row,{rowData:{noteId:id(n)}}));
    }
  }
  const productCategory=list.querySelector('.d-segment-item');
  for(const label of ['晒单笔记','普通笔记']){
    const option=document.createElement('div');
    option.className='d-segment-item';
    option.textContent=label;
    productCategory.parentElement.insertBefore(option,table);
    option.onclick=()=>{
      list.querySelector('.d-segment-item.active')?.classList.remove('active');
      option.classList.add('active');
      loading=true;
      redraw();
      setTimeout(()=>{loading=false; renderCandidates(label); redraw()},250);
    };
  }
  renderCandidates('商品笔记');
  const buttons=drawer.querySelectorAll('button');
  buttons[0].onclick=closeDrawer;
  buttons[1].onclick=()=>{
    if (!intents.some(i=>i.product_id===entry.id)) throw Error('意图必须先保存');
    const prompt=document.createElement('div');
    prompt.className='d-popconfirm';
    prompt.innerHTML='<div class="d-popconfirm-header">确定设置为精选笔记</div>'+
      '<p>设置后该笔记将在商品详情页作为「精选笔记」展示。</p><button>取消</button><button>确定</button>';
    document.body.append(prompt);
    const [cancel,confirm]=prompt.querySelectorAll('button');
    cancel.onclick=()=>prompt.remove();
    confirm.onclick=()=>{
      prompt.remove();
      saves.push(entry.id);
      entry.original=[...selected];
      if(mode==='disconnect'&&entry.id===id(10)) window.outcomesBlocked=true;
      closeDrawer();
      renderList();
    };
  };
  if(entry.id===id(11)&&entry.original.length===1){
    redraw(true);
    setTimeout(()=>redraw(),350);
  }else redraw();
}
document.querySelector('#reset').onclick=()=>{currentPage=1;renderList()};
renderList();
window.prepare = kind => {mode=kind;saves=[];intents=[];window.outcomes=[];window.outcomesBlocked=false;};
window.getSaves=()=>saves;
window.chrome = {runtime: {
  onMessage:{addListener(fn){window.featuredListener=fn}},
  sendMessage: async ({method,event}) => {
    if (method==='featured_intent') intents.push(event);
    if (method==='featured_outcome') {
      if (window.outcomesBlocked) return {accepted:false};
      window.outcomes.push(event);
    }
    if (mode==='stop'&&method==='featured_heartbeat'&&event.message.includes('核对待保存')){
      return {accepted:true,cancelled:true};
    }
    if (mode==='stop-confirm'&&method==='featured_heartbeat'&&event.message.includes('等待确认')){
      return {accepted:true,cancelled:true};
    }
    return {accepted:true,cancelled:false};
  },
}};
window.setError = value => {cases[2].error=value};
window.getOriginal = () => cases.map(entry=>entry.original);
window.getIntent = () => intents;
</script>"""


def test_featured_browser_paging_capacity_stop_and_resume(offline_test_boundary):
    from playwright.sync_api import sync_playwright
    from offline_browser import OfflineBrowser, launch_offline

    url = 'https://ark.xiaohongshu.com/app-item/material/management'
    extension = Path(__file__).resolve().parents[1] / 'edge-qianfan'
    with socket.socket() as proxy, sync_playwright() as playwright:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(
            playwright, offline_test_boundary, Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
            proxy.getsockname()[1],
        )
        try:
            context = OfflineBrowser(browser).new_context()
            context.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=HTML))
            page = context.new_page()
            page.goto(url)
            for name in ('featured_notes_main.js', 'featured_notes.js'):
                page.add_script_tag(content=(extension / name).read_text(encoding='utf-8'))

            def run(mode, recovery=None):
                page.evaluate('window.prepare', mode)
                return page.evaluate('''recovery => new Promise(resolve => window.featuredListener(
                    {kind:'featured_notes',id:'test',recovery}, {}, resolve))''', recovery or {})

            assert run('stop')['status'] == 'stopped'
            assert page.evaluate('window.getSaves()') == []
            assert page.locator('.note-material-relate-drawer').count() == 0

            assert run('stop-confirm')['status'] == 'stopped'
            assert page.evaluate('window.getSaves()') == []
            assert page.locator('.d-popconfirm, .note-material-relate-drawer').count() == 0

            first_product = f'{10:024x}'
            assert run('disconnect')['status'] == 'failed'
            assert page.evaluate('window.getSaves()') == [first_product]
            intent, = page.evaluate('window.getIntent()')
            assert intent['before_count'] == 7
            assert intent['intent']['wanted'] == [f'{8:024x}', f'{9:024x}']

            completed = run('normal', {first_product: intent['intent']})
            assert completed == {'status': 'done', 'products': 4}
            outcomes = page.evaluate('window.outcomes')
            assert [r['status'] for r in outcomes] == ['selected', 'partial', 'review', 'empty']
            assert '上轮待复核中已查实 2 篇' in outcomes[0]['reason']
            assert outcomes[1]['before_count'] == 1
            assert '上限' in outcomes[1]['reason'] and '不可补选' in outcomes[1]['reason']
            assert '身份不明确' in outcomes[1]['reason']
            assert '普通笔记：已达精选上限' in outcomes[1]['reason']
            assert page.evaluate('window.getOriginal()')[:2] == [list(range(1, 10)), [30, 33]]
            assert page.evaluate('window.getSaves()') == [f'{11:024x}']

            page.evaluate('window.setError(false)')
            assert run('normal')['status'] == 'done'
            assert page.evaluate('window.getSaves()') == [f'{12:024x}']
            assert page.evaluate('window.outcomes').pop()['status'] == 'empty'
            repaired = next(row for row in page.evaluate('window.outcomes') if row['product_id'] == f'{12:024x}')
            assert (repaired['status'], repaired['before_count'], repaired['added_count']) == ('added', 0, 1)
            assert run('normal')['status'] == 'done'
            assert page.evaluate('window.getSaves()') == []
        finally:
            browser.close()
