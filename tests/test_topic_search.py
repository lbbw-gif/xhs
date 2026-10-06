"""Isolated DOM topic flows; never create topics on the live website."""
import pytest
from test_xhs_page import chromium, page
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.xhs_page import XhsPage, read_account
from xhs_assistant.integrations.topic_search import TopicSearch


@pytest.fixture
def topic_page(page, monkeypatch):
    original_search = TopicSearch.__init__
    monkeypatch.setattr(TopicSearch,'__init__',lambda self,p,g,c: original_search(self,p,g,c,timeout=.6,quiet=.05))
    page.evaluate('''()=>{
      window.topicMode='new';window.topicClicks=[];window.inputEvents=[];window.editorReads=0;
      const box=document.createElement('div');box.id='creator-editor-topic-container';document.body.append(box);
      window.renderTopics=(name,mode)=>{
        box.replaceChildren();
        function add(n,create){const row=document.createElement('div');row.className='item';
          row.style.cssText='padding:12px;width:260px';
          const label=document.createElement('span');label.className='name';label.textContent='#'+n;row.append(label);
          if(create){const button=document.createElement('span');button.textContent='新建话题';row.append(button);}
          row.onmousedown=e=>e.preventDefault();
          row.onclick=()=>{topicClicks.push({name:n,create});if(window.noResult)return;
            const editor=document.querySelector('.tiptap');const tag=document.createElement('a');
            tag.className='tiptap-topic';tag.contentEditable='false';
            const actual=window.wrongResult?'错误话题':n;tag.dataset.topic=JSON.stringify({id:'id-'+n,name:actual});
            tag.textContent='#'+actual;editor.innerHTML=editor.innerHTML.replace('#'+name,tag.outerHTML);box.replaceChildren();};box.append(row);}
        if(mode==='existing'||mode==='both'||mode==='duplicate')add(name,false);
        if(mode==='duplicate')add(name,false);
        if(mode==='new'||mode==='both')add(name,true);
        if(mode==='similar')add(name+'相似',false);
      };
      const editor=document.querySelector('.tiptap');
      for(const type of ['compositionstart','compositionupdate','compositionend','paste','input','keydown'])
        editor.addEventListener(type,e=>inputEvents.push({type:e.type,key:e.key,data:e.data,
          text:editor.innerText,inputType:e.inputType}));
      Object.defineProperty(editor,'editor',{get(){editorReads++;throw Error('Forbidden editor command');}});
      const update=()=>{const copy=editor.cloneNode(true);copy.querySelectorAll('a.tiptap-topic').forEach(e=>e.remove());
        const match=copy.textContent.match(/#([^#\\s]+)$/);if(match)renderTopics(match[1],topicMode);};
      editor.addEventListener('input',update);editor.addEventListener('keyup',update);
    }''')
    return page


@pytest.mark.parametrize('mode,create',[('existing',False),('new',True),('both',False)])
def test_same_name_priority_or_create_and_preserve_copy(topic_page,mode,create):
    p=topic_page;p.evaluate('(v)=>topicMode=v',mode)
    a=XhsPage(p,p,read_account(p))
    stages=[];a.set_checkpoint(stages.append)
    a.fill_copy({'title':'标题','body':'原正文🤍\n第二段','topics':'流苏蝴蝶结耳夹,ABC耳饰'})
    assert a.read_copy()['topics']==['流苏蝴蝶结耳夹','ABC耳饰']
    assert a.read_copy()['body']=='原正文🤍\n第二段'
    assert p.evaluate('topicClicks.map(e=>e.create)')==[create,create]
    assert not any('秒后确认新建' in stage for stage in stages)
    assert p.evaluate('editorReads') == 0


def test_topic_keys_start_with_hash_and_are_separated_without_composition(topic_page):
    p=topic_page;a=XhsPage(p,p,read_account(p))
    a.fill_copy({'title':'标题','body':'正文','topics':'流苏蝴蝶结耳夹,ABC耳饰'})
    events=p.evaluate('inputEvents')
    assert not any(e['type'].startswith('composition') for e in events)
    assert sum(e['type']=='paste' for e in events) == 1  # The complete body only.
    typed=[e['data'] for e in events if e['type']=='input' and e['inputType']=='insertText']
    assert ''.join(typed) == '#流苏蝴蝶结耳夹 #ABC耳饰'
    assert any(e['type']=='keydown' and e['key']=='Enter' for e in events)
    assert p.evaluate('editorReads') == 0


@pytest.mark.parametrize('change',['none','body','topic','id','images','product'])
def test_resume_only_missing_topics_and_reject_changed_page(topic_page,monkeypatch,change):
    p=topic_page;a=XhsPage(p,p,read_account(p))
    copy={'title':'标题','body':'原正文','topics':'耳夹,耳饰'}
    a.fill_copy({**copy,'topics':'耳夹'})
    original=a.read_copy()['topic_ids'][:]
    monkeypatch.setattr(a,'images_match',lambda snapshot:change!='images')
    if change=='body':p.locator('.tiptap').evaluate("e=>e.append('多余文案')")
    if change in ('topic','id'):
        p.locator('a.tiptap-topic').evaluate("(e,field)=>{let t=JSON.parse(e.dataset.topic);t[field]='';e.dataset.topic=JSON.stringify(t)}",'name' if change=='topic' else 'id')
    if change=='product':p.evaluate("()=>{let e=document.createElement('div');e.className='draggable-good-card-container';document.body.append(e)}")
    p.evaluate('topicClicks=[]')
    if change=='none':
        a.resume_topics({'copy':copy},[])
        assert a.read_copy()['topics']==['耳夹','耳饰']
        assert a.read_copy()['topic_ids'][:1]==original
        assert p.evaluate('topicClicks.map(e=>e.name)')==['耳饰']
    else:
        with pytest.raises(FillError):a.resume_topics({'copy':copy},[])
        assert p.evaluate('topicClicks')==[]


@pytest.mark.parametrize('change', ['exact', 'wrong_name', 'changed_body', 'missing_id'])
def test_topic_committed_during_pending_search(topic_page,change):
    p=topic_page
    p.evaluate('''mode=>{
      topicMode='missing';window.autoCommits=0;
      const editor=document.querySelector('.tiptap');
      editor.addEventListener('input',()=>{
        const match=editor.textContent.match(/#([^#\\s]+)$/);
        if(!match)return;
        const name=match[1];
        setTimeout(()=>{
          if(!editor.textContent.endsWith('#'+name))return;
          const tag=document.createElement('a');tag.className='tiptap-topic';tag.contentEditable='false';
          const actual=mode==='wrong_name'?'相似错误话题':name;
          tag.dataset.topic=JSON.stringify({id:mode==='missing_id'?'':'auto-'+name,name:actual});
          tag.textContent='#'+actual;
          editor.innerHTML=editor.innerHTML.replace('#'+name,tag.outerHTML);
          if(mode==='changed_body')editor.prepend(document.createTextNode('变更正文'));
          autoCommits++;
        },150);
      });
    }''',change)
    a=XhsPage(p,p,read_account(p));clicks=[]
    a.click=lambda *args,**kwargs:clicks.append(args)
    value={'title':'标题','body':'原正文🤍\n第二段','topics':'液态素圈耳扣,耳饰分享'}
    if change=='exact':
        a.fill_copy(value)
        assert a.read_copy()=={'body':value['body'],'topics':['液态素圈耳扣','耳饰分享'],
                               'topic_ids':['auto-液态素圈耳扣','auto-耳饰分享']}
        assert p.evaluate('autoCommits')==2
    else:
        with pytest.raises(FillError):a.fill_copy(value)
        assert p.evaluate('autoCommits')==1
    assert not clicks and not p.evaluate('topicClicks')


@pytest.mark.parametrize('mode',['similar','missing','duplicate'])
def test_no_similar_wrong_or_ambiguous_click(topic_page,mode):
    p=topic_page;p.evaluate('(v)=>topicMode=v',mode)
    a=XhsPage(p,p,read_account(p))
    with pytest.raises(FillError):a.fill_copy({'title':'标题','body':'正文','topics':'耳饰'})
    assert p.evaluate('topicClicks')==[]


def test_wrong_new_topic_readback_stops_without_retry(topic_page):
    p=topic_page;p.evaluate('wrongResult=true')
    with pytest.raises(FillError,match='回读不一致'):
        XhsPage(p,p,read_account(p)).fill_copy({'title':'标题','body':'正文','topics':'耳饰,小众'})
    assert len(p.evaluate('topicClicks'))==1


def test_residual_or_user_edit_never_creates(topic_page):
    p=topic_page
    p.evaluate('''()=>document.querySelector('.tiptap').addEventListener('input',e=>{
      if(e.currentTarget.textContent.endsWith('#耳饰'))e.currentTarget.append('额外输入');
    })''')
    with pytest.raises(FillError,match='输入内容'):
        XhsPage(p,p,read_account(p)).fill_copy({'title':'标题','body':'正文','topics':'耳饰'})
    assert p.evaluate('topicClicks')==[]


def test_exact_arrives_during_create_movement_wins(topic_page):
    p=topic_page;p.evaluate("renderTopics('耳饰','new')")
    clicks=[]
    def click(option,stage,before_click):
        if not clicks:
            p.evaluate("renderTopics('耳饰','existing')")
            clicks.append('changed')
        before_click()
        clicks.append(stage)
    result=TopicSearch(p,lambda stage:None,click).choose('耳饰',lambda:None)
    assert result=='选择已有话题'
    assert clicks==['changed','选择已有话题：耳饰']


def test_polling_can_stop(topic_page):
    p=topic_page;count=0
    def guard(stage):
        nonlocal count
        count+=1
        if count==2:raise FillError('用户停止')
    with pytest.raises(FillError,match='用户停止'):
        TopicSearch(p,guard,lambda *a,**k:pytest.fail('must not click')).choose('耳饰',lambda:None)


def test_delayed_existing_prevents_creation(topic_page):
    p=topic_page
    p.evaluate("renderTopics('耳饰','new');setTimeout(()=>renderTopics('耳饰','existing'),200)")
    stages=[]
    def click(option,stage,before_click):
        before_click();stages.append(stage)
    assert TopicSearch(p,lambda s:None,click).choose('耳饰',lambda:None)=='选择已有话题'
    assert stages==['选择已有话题：耳饰']


def test_mismatched_create_name_never_clicked(topic_page):
    p=topic_page;p.evaluate("renderTopics('lius耳饰','new')")
    with pytest.raises(FillError,match='新建入口'):
        TopicSearch(p,lambda s:None,lambda *a,**k:pytest.fail('wrong topic')).choose('耳饰',lambda:None)


def test_create_without_confirmation_never_retried(topic_page):
    p=topic_page;p.evaluate('noResult=true')
    with pytest.raises(FillError,match='未确认成功'):
        XhsPage(p,p,read_account(p)).fill_copy({'title':'标题','body':'正文','topics':'耳饰,小众'})
    assert len(p.evaluate('topicClicks'))==1
