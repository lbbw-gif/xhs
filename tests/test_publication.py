from contextlib import contextmanager
from threading import Event
import json
import pytest
from test_image_processing import scene
from test_browser_fill import ready, FakePage, ACCOUNT
from test_xhs_page import chromium, page, HTML
from xhs_assistant.publication import Publication, PublicationResult
from xhs_assistant.browser_fill import FillError
from xhs_assistant.publication_plan import PublicationPlan, STATUS_SQL
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from xhs_assistant.integrations.xhs_page import XhsPage, read_account
from xhs_assistant.integrations.publication_controls import PublicationControls


class PublisherPage(FakePage):
    publication_enabled = True
    def __init__(self, lib, result=PublicationResult('succeeded','test-note')):
        super().__init__(); self.lib=lib; self.result=result; self.clicks=0
    def prepare_submit(self): pass
    def submit(self):
        assert self.lib.query('SELECT state FROM publication_records')[0]['state']=='uncertain'
        self.clicks+=1
    def wait_result(self):return self.result


def setup(scene):
    _,attempt=ready(scene)
    return Publication(scene[1]),attempt


def records(lib):return lib.query('SELECT * FROM publication_records')


@pytest.mark.parametrize('state,expected', [('succeeded','已发布'),('failed','未发布'),('uncertain','待核实')])
def test_receipt_updates_queue_and_status_once(scene,state,expected):
    service,attempt=setup(scene);lib=scene[1]
    p=PublisherPage(lib,PublicationResult(state,'test-note' if state=='succeeded' else '',message='测试结果'))
    service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']==state
    assert bool(lib.query('SELECT * FROM publication_queue'))==(state!='succeeded')
    assert lib.query(f'SELECT {STATUS_SQL} AS status FROM drafts d')[0]['status']==expected
    service.run(attempt,p,Event());assert p.clicks==1
    assert lib.query("SELECT * FROM operation_events WHERE source='发布'")
    if state!='failed':
        with pytest.raises(FillError):service.prepare(scene[4],scene[5],ACCOUNT)


def test_stop_before_and_after_submit(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib);stop=Event()
    original=p.submit
    def submit_and_stop():original();stop.set()
    p.submit=submit_and_stop
    service.run(attempt,p,stop)
    assert records(lib)[0]['state']=='succeeded' and p.clicks==1


def test_stop_before_intent_never_clicks(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib);stop=Event()
    p.prepare_submit=stop.set
    service.run(attempt,p,stop)
    assert p.clicks==0 and not records(lib)


def test_disconnect_and_reopen_never_repeats(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    def disconnect():raise RuntimeError('Cookie: secret-token')
    p.wait_result=disconnect
    service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']=='uncertain'
    assert 'secret-token' not in records(lib)[0]['evidence']
    root=lib.root;scene[0].close();r=Runtime(root)
    try:
        restored=Library(r)
        with pytest.raises(FillError):Publication(restored).prepare(scene[4],scene[5],ACCOUNT)
        with pytest.raises(ValueError):PublicationPlan(restored).add(scene[4],[scene[5]])
    finally:r.close()


def test_receipt_write_failure_keeps_intent_and_queue(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    lib.db.submit(lambda c:c.execute("CREATE TRIGGER fail_receipt BEFORE UPDATE ON publication_records BEGIN SELECT RAISE(ABORT,'disk simulation'); END")).result()
    assert '保存未完成' in service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']=='uncertain'
    assert lib.query('SELECT * FROM publication_queue')


def test_intent_write_failure_never_clicks(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    lib.db.submit(lambda c:c.execute("CREATE TRIGGER fail_intent BEFORE INSERT ON publication_records BEGIN SELECT RAISE(ABORT,'disk simulation'); END")).result()
    service.run(attempt,p,Event())
    assert p.clicks==0 and not records(lib)


def test_unwired_real_adapter_refused_before_connection(scene):
    from xhs_assistant.integrations.window4 import Window4Adapter
    service,attempt=setup(scene)
    with pytest.raises(FillError,match='未连接'):service.run(attempt,Window4Adapter(),Event())


class DOMPublisher(XhsPage):
    publication_enabled=True
    @contextmanager
    def connect(self, account):yield self
    def prepare_submit(self):self.controls.prepare_submit()
    def submit(self):self.controls.submit()
    def wait_result(self):return self.controls.wait_result()


@pytest.mark.parametrize('outcome', ['succeeded','failed','uncertain'])
def test_dom_full_fill_click_receipt_and_database(scene,page,outcome):
    service,attempt=setup(scene);lib=scene[1]
    page.set_content(HTML.replace('exact-id','1')+'<style>.tiptap{min-height:100px;width:600px;border:1px solid gray}</style><div id="receipt"></div>')
    page.evaluate('''outcome=>{
      window.clicks=0;
      const editor=document.querySelector('.tiptap');const title=document.querySelector('input[placeholder]');
      editor.remove();title.remove();
      document.querySelector('input[type=file]').addEventListener('change',()=>{
        document.body.append(title,editor);
      });
      document.querySelector('#submit').onclick=()=>{
        window.clicks++;window.submitted=true;
        if(outcome==='succeeded')document.querySelector('#receipt').innerHTML='<a data-note-id="synthetic-note" href="https://example.invalid/note/synthetic-note">发布成功</a>';
        if(outcome==='failed')document.querySelector('#receipt').textContent='发布失败：测试图片不符合要求';
      };
    }''',outcome)
    def receipt():
        success=page.locator('#receipt a');message=page.locator('#receipt').inner_text()
        if success.count()==1:
            return PublicationResult('succeeded',success.get_attribute('data-note-id'),success.get_attribute('href'),message)
        if message.startswith('发布失败：'):return PublicationResult('failed',message=message)
        return None
    home=page.context.new_page();home.goto('https://creator.xiaohongshu.com/new/home')
    page.bring_to_front();page.set_default_timeout(5000)
    adapter=DOMPublisher(page,home,read_account(home))
    adapter.controls=PublicationControls(page,page.locator('#submit'),receipt,timeout=.2)
    message=service.run(attempt,adapter,Event())
    assert page.evaluate('clicks')==1,(message,service.history(scene[4],scene[5])[0]['stage'])
    assert records(lib)[0]['state']==outcome
    assert page.locator('.img-container').count()==len(attempt['snapshot']['images'])
    assert page.locator('.draggable-good-card-container').count()==1
    assert bool(lib.query('SELECT * FROM publication_queue'))==(outcome!='succeeded')
    with pytest.raises(FillError,match='不重复'):adapter.controls.submit()

@pytest.mark.parametrize('result', [PublicationResult('succeeded'), PublicationResult('unknown'), None])
def test_incomplete_receipt_never_marks_published(scene,result):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib,result)
    service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']=='uncertain'
    assert lib.query('SELECT * FROM publication_queue')


def test_click_timeout_does_not_retry(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    def timeout():
        p.clicks+=1
        raise TimeoutError('response lost after click')
    p.submit=timeout
    service.run(attempt,p,Event());service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']=='uncertain'


def test_stop_after_durable_intent_before_click(scene,monkeypatch):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib);stop=Event()
    log=service.log
    def cancel(c,key,stage,message):
        log(c,key,stage,message)
        if stage=='待核实':stop.set()
    monkeypatch.setattr(service,'log',cancel)
    service.run(attempt,p,stop)
    assert p.clicks==0 and records(lib)[0]['state']=='failed'
    assert lib.query('SELECT * FROM publication_queue')


def test_queue_update_failure_rolls_back_success(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    lib.db.submit(lambda c:c.execute("CREATE TRIGGER fail_queue BEFORE DELETE ON publication_queue BEGIN SELECT RAISE(ABORT,'disk simulation'); END")).result()
    service.run(attempt,p,Event())
    assert p.clicks==1 and records(lib)[0]['state']=='uncertain'
    assert lib.query('SELECT * FROM publication_queue')


def test_unresolved_attempt_not_hidden_by_older_success(scene):
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib,PublicationResult('uncertain'))
    service.run(attempt,p,Event())
    lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',('older',scene[5],'succeeded','{}','2000-01-01'))).result()
    assert lib.query(f'SELECT {STATUS_SQL} AS status FROM drafts d')[0]['status']=='待核实'


def test_changed_copy_between_verification_and_submission_stops(scene):
    from xhs_assistant.copywriting import Copywriting
    service,attempt=setup(scene);lib=scene[1];p=PublisherPage(lib)
    p.prepare_submit=lambda:Copywriting(lib).save(scene[4],scene[5],attempt['snapshot']['copy_revision'],{'body':'changed'})
    service.run(attempt,p,Event())
    assert p.clicks==0 and not records(lib)
