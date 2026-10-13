"""Actual DrissionPage on an owned offline Chrome, no production endpoints."""
import base64
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
import numpy as np
import pytest
from PIL import Image
from DrissionPage._functions.keys import Keys
from xhs_assistant.caopanshou_core.manual_actions import ManualActions
from xhs_assistant.caopanshou_core.page_actions import PageActions
from xhs_assistant.caopanshou_core.products import ProductActions
from xhs_assistant.caopanshou_core.pipeline import PublishPipeline
from xhs_assistant.caopanshou_core.assembly import assemble
from xhs_assistant.caopanshou_core.screen_geometry import ScreenGeometry
from xhs_assistant.publication_contracts import PublishJob
from test_image_processing import scene


def test_owned_drission_smoke(offline_test_boundary, tmp_path):
    with offline_test_boundary.owned_drission(tmp_path) as page:
        url='data:text/html;base64,'+base64.b64encode(b'<input id="test"><h1>offline</h1>').decode()
        page.get(url)
        page('#test').input('offline',True)
        assert page('#test').value=='offline'
        # The only socket exception belongs to this new test instance.
        import socket
        with socket.socket() as sock, pytest.raises(RuntimeError,match='普通测试禁止'):
            sock.connect(('127.0.0.1',54345))
        from xhs_assistant.caopanshou_core.lifecycle import WindowLifecycle
        page.get('chrome://version/')
        primary_id=page.tab_id
        warnings=[]
        lifecycle=WindowLifecycle(lookup=None,connect=None,geometry=None,size=None,location=None,warning=warnings.append)
        assert lifecycle._ratio(page)==1
        assert page.tab_id==primary_id and page.url=='chrome://version/'
        assert warnings==['primary_version_tab_preserved']


@pytest.fixture
def browser_flow(offline_test_boundary,tmp_path,monkeypatch):
    html=Path(__file__).with_name('fixtures').joinpath('caopanshou_publish.html').read_bytes()
    url='data:text/html;base64,'+base64.b64encode(html).decode()
    # Only this owned page address changes; production URL is never contacted.
    monkeypatch.setattr('xhs_assistant.caopanshou_core.page_actions.PUBLISH_URL',url)
    with offline_test_boundary.owned_drission(tmp_path) as page:
        page.set.timeouts(base=.3,page_load=5,script=5)
        page.get(url)
        images=[]
        for name in ('第一张,中文.png','second.png'):
            path=tmp_path/name;Image.new('RGB',(80,100),'green').save(path);images.append(str(path))
        def post(path,payload):
            if path=='/browser/list':return {'success':True,'data':{'list':[{'seq':4,'id':'owned'}]}}
            if path=='/browser/open':return {'success':True,'data':{'driver':'unused','http':'owned-only'}}
            return {'success':True,'data':{'owned':1}}
        core=assemble(post=post,options_factory=lambda:NS(set_address=lambda _:None,set_browser_path=lambda _:None),
            page_factory=lambda **kw:page,actions_factory=ManualActions,keys=Keys,
            geometry=ScreenGeometry(1280,720,1,1),size=(1280,720),location=(0,0),
            sleep=lambda _:None,randint=lambda a,b:a,uniform=lambda a,b:a,choice=np.random.choice,
            warning=lambda _:None,simulated=True)
        job=PublishJob('local',4,'owned',tuple(images),('a','b'),'标题\n&',' 正文\n测试 ',('话题甲','话题乙'),True,'123')
        yield core,page,job


def test_actual_driver_upload_fields_topics_product_and_fill_stop(browser_flow):
    core,page,job=browser_flow
    result=core.run(job,Event(),lambda _:None,'fill',fill_only=True)
    assert result['status']=='success',str(result)
    assert result['filled'] and not result['attempted']
    assert page.run_js('return window.uploaded')==['第一张,中文.png','second.png']
    # Actual DrissionPage input(..., True) converts this newline to a space in
    # a single-line HTML input; the host still passes the unchanged task value.
    assert page('css:[placeholder="填写标题会有更多赞哦"]').value=='标题 &'
    assert '正文' in page('.editor-content').text and '话题甲' in page('.editor-content').text
    assert page('#attached').text=='123'
    assert page.run_js('return window.topicEnters')==4
    assert page.run_js('return Number(window.name||0)')==0


def test_actual_driver_submit_success_cleanup_and_second_article(browser_flow):
    core,page,job=browser_flow
    from dataclasses import replace
    events=[]
    for i in range(2):
        result=core.run(replace(job,bind_product=False,product_id=None,topics=()),Event(),events.append,f'publish-{i}')
        assert result['success_page'] and result['status']=='success',str(result)
    assert page.run_js('return Number(window.name)')==2
    assert events.count('submit_intent')==2 and events.count('success_page')==2


def test_actual_driver_intent_failure_has_zero_submit_clicks(browser_flow):
    core,page,job=browser_flow
    def event(stage):
        if stage=='submit_intent':raise OSError('synthetic journal failure')
    result=core.run(job,Event(),event,'intent-failure')
    assert not result['attempted'] and result['status']=='failed'
    assert result['stage']=='submit_intent',str(result)
    assert page.run_js('return Number(window.name||0)')==0


def test_actual_driver_timeout_is_uncertain_no_retry_and_screenshot(browser_flow,tmp_path,monkeypatch):
    from xhs_assistant.caopanshou_core.diagnostics import FailureDiagnostics
    from dataclasses import replace
    core,page,job=browser_flow
    core.diagnostics=FailureDiagnostics(tmp_path/'failure-evidence')
    page.run_js('window.syntheticTimeout=true')
    original=page.wait.ele_displayed
    calls=[]
    def shortened(loc,timeout=None,**kw):
        if loc=='xpath://*[text()="发布成功"]':
            calls.append(timeout)
            return original(loc,timeout=.2,**kw)
        return original(loc,timeout=timeout,**kw)
    monkeypatch.setattr(page.wait,'ele_displayed',shortened)
    result=core.run(replace(job,bind_product=False,topics=()),Event(),lambda _:None,'timeout')
    assert result['attempted'] and result['error_type']=='uncertain',str(result)
    assert calls==[60] and page.run_js('return Number(window.name)')==1
    assert len(result['screenshots'])==1 and Path(result['screenshots'][0]).stat().st_size>100
    with pytest.raises(RuntimeError,match='执行 ID'):
        core.run(job,Event(),lambda _:None,'timeout')


def test_actual_driver_stop_at_field_boundary_does_not_submit(browser_flow):
    core,page,job=browser_flow
    stop=Event()
    def event(stage):
        if stage=='topics':stop.set()
    result=core.run(job,stop,event,'stopped')
    assert result['status']=='cancelled' and not result['attempted'],str(result)
    assert page.run_js('return Number(window.name||0)')==0


def test_host_database_single_and_plan_use_actual_local_browser(browser_flow,scene):
    from test_caopanshou_publication import ready
    from xhs_assistant.publication import Publication
    from xhs_assistant.publication_plans import PublicationPlans
    from xhs_assistant.publication_scheduler import PublicationScheduler
    from xhs_assistant.publication_simulation import plan_account
    from xhs_assistant.caopanshou_publication import CaopanshouPublisher
    from xhs_assistant.caopanshou_core.diagnostics import FailureDiagnostics
    core,page,_=browser_flow
    keys=ready(scene,3);lib=scene[1];track=scene[4];seen=[]
    def factory(fields,folder):
        seen.append(fields.sequence)
        core.lifecycle.lookup=lambda seq:fields.profile_id
        core.check_alive=lambda profile:profile==fields.profile_id
        core.diagnostics=FailureDiagnostics(folder)
        return core
    account=plan_account(1);service=Publication(lib)
    attempt=service.prepare(track,keys[0],account)
    service.run(attempt,CaopanshouPublisher(account,lib.root,offline_core_factory=factory),Event())
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
    plans=PublicationPlans(lib)
    pid=plans.save(plans.preview(track,keys[1:],{1:1,2:1},0,0),simulation=True)
    scheduler=PublicationScheduler(lib,track,pid,{i:plan_account(i) for i in (1,2)},offline_core_factory=factory)
    scheduler.start(1);scheduler.run()
    assert [i['state'] for i in plans.get(track,pid)['items']]==['succeeded','succeeded']
    assert seen==[1,1,2]
    assert page.run_js('return Number(window.name)')==3
    assert len(lib.query("SELECT * FROM publication_records WHERE state='succeeded'"))==3


def test_actual_product_specification_indices(browser_flow):
    from dataclasses import replace
    core,page,job=browser_flow
    result=core.run(replace(job,product_id='123_2_0',topics=()),Event(),lambda _:None,'specs',fill_only=True)
    assert result['status']=='success',str(result)
    assert page.run_js('return window.lastSpecs')==['2','1']
    assert page('#attached').text=='123'
