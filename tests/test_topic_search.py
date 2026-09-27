"""Isolated DOM topic flows; never create topics on the live website."""
import pytest
from test_xhs_page import chromium, page
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.xhs_page import XhsPage, read_account
from xhs_assistant.integrations.topic_search import TopicSearch
from xhs_assistant.pinyin_input import CompositionWriter


@pytest.fixture
def topic_page(page, monkeypatch):
    original = CompositionWriter.__init__
    monkeypatch.setattr(CompositionWriter,'__init__',lambda self,p,c: original(self,p,c,delay_ms=0))
    original_search = TopicSearch.__init__
    monkeypatch.setattr(TopicSearch,'__init__',lambda self,p,g,c: original_search(self,p,g,c,timeout=.6,quiet=.05))
    page.evaluate('''()=>{
      window.topicMode='new';window.topicClicks=[];window.composedWithHash=false;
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
      editor.addEventListener('compositionstart',()=>{if(editor.innerText.includes('#'))composedWithHash=true;});
      const update=()=>{const copy=editor.cloneNode(true);copy.querySelectorAll('a.tiptap-topic').forEach(e=>e.remove());
        const match=copy.textContent.match(/#([^#\\s]+)$/);if(match)renderTopics(match[1],topicMode);};
      editor.addEventListener('input',update);editor.addEventListener('keyup',update);
    }''')
    return page


@pytest.mark.parametrize('mode,create',[('existing',False),('new',True),('both',False)])
def test_same_name_priority_or_create_and_preserve_copy(topic_page,mode,create):
    p=topic_page;p.evaluate('(v)=>topicMode=v',mode)
    a=XhsPage(p,p,read_account(p))
    a.fill_copy({'title':'标题','body':'原正文🤍\n第二段','topics':'流苏蝴蝶结耳夹,ABC耳饰'})
    assert a.read_copy()['topics']==['流苏蝴蝶结耳夹','ABC耳饰']
    assert a.read_copy()['body']=='原正文🤍\n第二段'
    assert p.evaluate('topicClicks.map(e=>e.create)')==[create,create]
    # The topic name is composed before the # trigger; no popup-active composition.
    # The second topic still has an existing tag containing #, so test first separately below.


def test_first_topic_no_composition_with_hash(topic_page):
    p=topic_page;a=XhsPage(p,p,read_account(p))
    a.fill_copy({'title':'标题','body':'正文','topics':'流苏蝴蝶结耳夹'})
    assert p.evaluate('composedWithHash') is False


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


def test_residual_or_user_edit_never_creates(topic_page, monkeypatch):
    original=CompositionWriter.write
    def corrupt(self,field,text,stage,**kwargs):
        result=original(self,field,text,stage,**kwargs)
        if stage.startswith('拼音填写话题'):
            field.evaluate("e=>e.append(document.createTextNode('lius'))")
        return result
    monkeypatch.setattr(CompositionWriter,'write',corrupt)
    p=topic_page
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
