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
from xhs_assistant.caopanshou_publication import task_fields, CoreResult, CaopanshouPublisher
from xhs_assistant.publication_simulation import SimulatedPublisher, SIMULATED_ACCOUNT, plan_account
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


def test_mapping_preserves_structured_paths_and_content(scene):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    snapshot=attempt['snapshot'];paths=service.files(snapshot)
    fields=task_fields(snapshot,paths)
    assert fields.images==tuple(paths)
    assert fields.body==snapshot['copy']['body']
    unusual=[paths[0]+',中文 名称']
    assert task_fields(snapshot,unusual).images==tuple(unusual)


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
    with pytest.raises(FillError,match='模拟账号'):CaopanshouPublisher(SIMULATED_ACCOUNT,tmp_path)
