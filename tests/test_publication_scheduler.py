from datetime import datetime, timezone, timedelta
from threading import Event
import json
import pytest

from test_image_processing import scene
from test_publication_plans import ready
from xhs_assistant.local_fill import LocalPlanAdapter
from xhs_assistant.publication_scheduler import PublicationScheduler
from xhs_assistant.workbench_publication import WorkbenchPublication
from xhs_assistant.publication_plans import recover,validate_integrity
from xhs_assistant.integrations.plan_publisher import PlanWindowError


def build(scene,count=4,gap=0,scenarios=None):
    plans,keys=ready(scene,count);track=scene[4];lib=scene[1]
    quantities={1:(count+1)//2,2:count//2}
    plan=plans.save(plans.preview(track,keys,quantities,gap,gap),simulation=True)
    accounts={i:LocalPlanAdapter(Event(),i).expected_account for i in quantities}
    calls=[]
    def factory(attempt):
        seq=attempt['snapshot']['account']['sequence'];calls.append(seq)
        adapter=LocalPlanAdapter(Event(),seq,(scenarios or {}).get(seq,'normal'))
        return adapter
    clock=[datetime(2026,10,3,tzinfo=timezone.utc)]
    scheduler=PublicationScheduler(lib,track,plan,accounts,factory,clock=lambda:clock[0])
    return scheduler,plans,plan,keys,calls,clock


def test_serial_round_robin_and_global_owner(scene):
    s,p,plan,keys,calls,_=build(scene,12);s.start(1)
    with pytest.raises(ValueError):WorkbenchPublication(scene[1]).prepare(scene[4],keys[0],s.accounts[1])
    s.run()
    result=p.get(scene[4],plan)
    assert calls==[1,2]*6
    assert result['state']=='completed' and all(i['state']=='succeeded' for i in result['items'])
    assert len(scene[1].query('SELECT * FROM publication_records'))==12
    assert not scene[1].query('SELECT * FROM publication_execution_owner')
    scene[1].db.submit(validate_integrity).result()


def execute(s):
    item=s.next_item();assert item['kind']=='attempt'
    adapter=s.adapter_factory(item['attempt'])
    WorkbenchPublication(s.library).run(item['attempt'],adapter,Event())
    s.finish_attempt(item['item'])
    return item,adapter


def test_wait_pause_resume_keeps_draw_and_target(scene):
    s,p,plan,keys,calls,clock=build(scene,gap=5);s.start(1)
    execute(s);execute(s)
    assert s.next_item()==dict(kind='wait',seconds=300)
    before=p.get(scene[4],plan)['windows']
    s.pause();assert p.get(scene[4],plan)['state']=='paused'
    clock[0]+=timedelta(minutes=2)
    s.start(p.get(scene[4],plan)['revision'])
    assert s.next_item()==dict(kind='wait',seconds=180)
    assert p.get(scene[4],plan)['windows']==before
    clock[0]+=timedelta(minutes=3);s.run()
    assert calls==[1,2,1,2]


@pytest.mark.parametrize('scenario,state',[('publish_failed','failed'),('uncertain','uncertain')])
def test_receipt_failure_or_uncertain_never_retried(scene,scenario,state):
    s,p,plan,_,calls,_=build(scene,scenarios={1:scenario});s.start(1);s.run()
    result=p.get(scene[4],plan)
    assert calls==[1,2,1,2] and result['state']=='completed'
    assert [i['state'] for i in result['items'] if i['sequence']==1]==[state,state]


@pytest.mark.parametrize('scope',['window','system'])
def test_window_hold_vs_system_pause(scene,scope):
    s,p,plan,_,calls,_=build(scene);original=s.adapter_factory
    def factory(attempt):
        adapter=original(attempt)
        if adapter.expected_account['sequence']==1:
            def fail(*args):raise PlanWindowError('断连') if scope=='window' else RuntimeError('unexpected')
            adapter.upload=fail
        return adapter
    s.adapter_factory=factory;s.start(1);s.run();result=p.get(scene[4],plan)
    assert calls==([1,2,2] if scope=='window' else [1])
    assert result['state']=='paused'
    assert bool(result['windows'][0]['held_reason'])==(scope=='window')


def test_pause_and_end_wait_for_current_receipt(scene):
    s,p,plan,_,calls,_=build(scene)
    original=s.adapter_factory
    def factory(attempt):
        adapter=original(attempt);submit=adapter.submit
        def wrapped():s.request_end();submit()
        adapter.submit=wrapped;return adapter
    s.adapter_factory=factory;s.start(1);s.run()
    result=p.get(scene[4],plan)
    assert calls==[1] and result['state']=='cancelled'
    assert sum(i['state']=='succeeded' for i in result['items'])==1
    assert sum(i['state']=='cancelled' for i in result['items'])==3


def test_receipt_before_plan_write_recovery_no_repeat(scene):
    s,p,plan,_,calls,_=build(scene,gap=5);s.start(1)
    entry=s.next_item();adapter=s.adapter_factory(entry['attempt'])
    WorkbenchPublication(scene[1]).run(entry['attempt'],adapter,Event())
    scene[1].db.submit(recover).result()
    result=p.get(scene[4],plan)
    assert result['state']=='paused' and result['items'][0]['state']=='succeeded'
    due=result['windows'][0]['next_due'];assert due
    scene[1].db.submit(recover).result()
    assert p.get(scene[4],plan)['windows'][0]['next_due']==due
    assert adapter.clicks==1


def test_changed_snapshot_skipped_and_invalid_start_rejected(scene):
    s,p,plan,keys,calls,_=build(scene)
    s.accounts[2]['profile_id']=s.accounts[1]['profile_id']
    with pytest.raises(ValueError,match='同一环境'):s.start(1)
    s.accounts[2]=LocalPlanAdapter(Event(),2).expected_account
    scene[1].db.submit(lambda c:c.execute('UPDATE reviews SET valid=0 WHERE draft_id=?',(keys[0],))).result()
    s.start(1);s.run()
    assert len(calls)==3 and p.get(scene[4],plan)['state']=='completed'
    assert next(i for i in p.get(scene[4],plan)['items'] if i['draft_id']==keys[0])['state']=='stale'


def test_disconnect_after_submit_holds_only_that_window(scene):
    s,p,plan,_,calls,_=build(scene);original=s.adapter_factory
    def factory(attempt):
        adapter=original(attempt)
        if adapter.expected_account['sequence']==1:
            def fail():raise PlanWindowError('回执断连')
            adapter.wait_result=fail
        return adapter
    s.adapter_factory=factory;s.start(1);s.run()
    result=p.get(scene[4],plan)
    assert calls==[1,2,2] and result['state']=='paused'
    assert result['windows'][0]['held_reason']
    assert result['items'][0]['state']=='uncertain'
