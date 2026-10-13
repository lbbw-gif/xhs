import json
from copy import deepcopy
from threading import Event
from concurrent.futures import Future
import pytest
from test_image_processing import scene, submit, success_runner
from xhs_assistant.review import Review
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.publication import Publication
from xhs_assistant.publication_state import FillError
from xhs_assistant.vl_publication import task_fields, CoreResult, VLPublisher
from xhs_assistant.vl_simulation import SimulatedPublisher, SIMULATED_ACCOUNT, plan_account
from xhs_assistant.publication_plans import PublicationPlans
from xhs_assistant.publication_scheduler import PublicationScheduler


def ready(scene, count=1):
    runtime, lib, production, processor, track, first, settings = scene
    product = production.detail(track,first)['draft']['product_id']
    keys = [first]
    for _ in range(count-1):keys += production.create_plan(production.preview(track,product,'boost',None,1))
    for key in keys:
        item = (runtime,lib,production,processor,track,key,settings)
        processor.run(submit(item),settings,runner=success_runner)
        review = Review(lib)
        review.approve(track,key,review.preview(track,key)['snapshot'])
    lib.bind_track_browsers(track,[1,2])
    PublicationPlan(lib).add(track,keys)
    return keys


@pytest.mark.parametrize('scenario,expected,scope',[
    ('normal','succeeded','item'),('uncertain','uncertain','system'),
    ('post_failure','succeeded','system'),('upload_failed','failed','item'),
    ('window_error','failed','window'),('login_required','failed','window'),('unknown','failed','system')])
def test_result_boundary_no_id(scene,scenario,expected,scope):
    ready(scene);lib=scene[1];service=Publication(lib)
    attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    adapter=SimulatedPublisher(scenario=scenario)
    service.run(attempt,adapter,Event())
    record=lib.query('SELECT * FROM publication_records')[0]
    evidence=json.loads(record['evidence'])
    assert record['state']==expected
    assert evidence['failure_scope']==scope and 'note_id' not in evidence and 'url' not in evidence
    service.run(attempt,adapter,Event())
    assert adapter.calls==1
    if expected in ('succeeded','uncertain'):
        with pytest.raises(FillError):service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)


def test_fill_only_and_manual_resolution(scene):
    ready(scene);lib=scene[1];service=Publication(lib)
    attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    service.run(attempt,SimulatedPublisher(),Event(),fill_only=True)
    assert not lib.query('SELECT * FROM publication_records')
    attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    service.run(attempt,SimulatedPublisher(scenario='uncertain'),Event())
    record=service.pending(scene[4])[0]
    service.resolve(scene[4],record['id'],record['evidence'],'succeeded','人工看见已发布')
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'


def test_mapping_preserves_order_and_rejects_delimited_paths(scene):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    snapshot=attempt['snapshot'];paths=service.files(snapshot)
    fields=task_fields(snapshot,paths)
    assert fields['图片视频素材'].split(',')==paths
    assert fields['正文']==snapshot['copy']['body'] and fields['封面']==''
    with pytest.raises(FillError,match='无损'):task_fields(snapshot,[paths[0]+',other'])


@pytest.mark.parametrize('where',['intent','finish'])
def test_database_failure_never_retries(scene,monkeypatch,where):
    ready(scene);lib=scene[1];service=Publication(lib)
    attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    submit_db=lib.db.submit
    def fail(fn,*args,**kwargs):
        if fn.__name__==where:
            f=Future();f.set_exception(OSError('injected disk failure'));return f
        return submit_db(fn,*args,**kwargs)
    monkeypatch.setattr(lib.db,'submit',fail)
    adapter=SimulatedPublisher()
    if where=='finish':
        with pytest.raises(OSError):service.run(attempt,adapter,Event())
        record=lib.query('SELECT * FROM publication_records')[0]
        assert record['state']=='uncertain' and json.loads(record['evidence'])['phase']=='submit_intent'
    else:
        service.run(attempt,adapter,Event())
        assert not json.loads(lib.query('SELECT evidence FROM publication_records')[0]['evidence'])['attempted']
    service.run(attempt,adapter,Event());assert adapter.calls==1


@pytest.mark.parametrize('scenario,states',[
    ('normal',['succeeded']*4),('uncertain',['uncertain','queued','queued','queued']),
    ('post_failure',['succeeded','queued','queued','queued']),
    ('window_error',['failed','queued','succeeded','succeeded'])])
def test_serial_plan_pause_or_hold(scene,scenario,states):
    keys=ready(scene,4);lib=scene[1];track=scene[4];plans=PublicationPlans(lib)
    pid=plans.save(plans.preview(track,keys,{1:2,2:2},0,0),simulation=True)
    accounts={n:plan_account(n) for n in (1,2)}
    def factory(attempt):
        account=attempt['snapshot']['account']
        return SimulatedPublisher(account,scenario if account['sequence']==1 else 'normal')
    scheduler=PublicationScheduler(lib,track,pid,accounts,factory)
    scheduler.start(1);scheduler.run()
    assert [item['state'] for item in plans.get(track,pid)['items']]==states


def test_same_core_fill_and_publish_lifecycle(tmp_path,monkeypatch):
    from xhs_assistant.vl_core import rpa_bitbrowser_api as api, rpa_multithreading_run as life
    from xhs_assistant.vl_core import rpa_publish_orchestrator as entry
    calls=[]
    account={**SIMULATED_ACCOUNT,'simulation':False}
    monkeypatch.setattr(api,'find_window_by_seq',lambda *a:calls.append('lookup') or dict(id=account['profile_id']))
    monkeypatch.setattr(life,'launch_or_reuse_window_cancellable',lambda *a,**k:calls.append('open') or 'ws://fake')
    def run(*args,**kwargs):
        calls.append('run')
        task=kwargs['task_config']
        if not task['_fill_only']:
            task['_host_notify']('submit_intent');task['_host_notify']('success_page')
        return {'status':'success'}
    monkeypatch.setattr(entry,'run_publish_rpa_on_window',run)
    publisher=VLPublisher(account,tmp_path)
    fields={'笔记类型':'图文','执行类型':'立即执行','发布平台':'小红书'}
    one=publisher.execute(fields,Event(),lambda s:None,'a',fill_only=True)
    two=publisher.execute(fields,Event(),lambda s:None,'b')
    assert calls==['lookup','open','run','run']
    assert not one.attempted and two.success_page


def test_cancel_and_success_evidence_survive_callback_failure(scene):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    stop=Event()
    class Adapter(SimulatedPublisher):
        def execute(self,fields,stop,notify,identity,**kwargs):
            notify('submit_intent')
            notify('success_page')
            stop.set()
            raise RuntimeError('post-publish transport disconnected')
    service.run(attempt,Adapter(),stop)
    record=scene[1].query('SELECT * FROM publication_records')[0]
    assert record['state']=='succeeded'
    assert json.loads(record['evidence'])['failure_scope']=='system'


def test_stop_before_submit_never_creates_uncertainty(scene):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    stop=Event();stop.set();adapter=SimulatedPublisher()
    service.run(attempt,adapter,stop)
    assert adapter.calls==0
    assert scene[1].query('SELECT state FROM publication_records')[0]['state']=='failed'


def test_last_uncertain_item_pauses_until_manual_resolution(scene):
    keys=ready(scene);plans=PublicationPlans(scene[1]);pid=plans.save(plans.preview(scene[4],keys,{1:1},0,0),simulation=True)
    account=plan_account(1)
    scheduler=PublicationScheduler(scene[1],scene[4],pid,{1:account},lambda a:SimulatedPublisher(account,'uncertain'))
    scheduler.start(1);scheduler.run()
    plan=plans.get(scene[4],pid)
    assert plan['state']=='paused'
    with pytest.raises(ValueError,match='核实'):scheduler.start(plan['revision'])


def test_simulation_cannot_fall_back_to_real_engine(tmp_path):
    with pytest.raises(FillError,match='模拟账号'):VLPublisher(SIMULATED_ACCOUNT,tmp_path)


@pytest.mark.parametrize('change',['body','control','images'])
def test_unrepresentable_content_fails_before_connection(scene,change):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    snapshot=deepcopy(attempt['snapshot']);paths=service.files(snapshot)
    if change=='body':snapshot['copy']['body']='文'*1001
    elif change=='control':snapshot['copy']['body']='正文\t制表符'
    else:snapshot['images'][0]['size']=33*1024*1024
    with pytest.raises(FillError):task_fields(snapshot,paths)
