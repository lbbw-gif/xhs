"""Host session wiring, explicit layout and scoped pre-submit entry checks."""
from threading import Event
from unittest.mock import Mock
import pytest
from xhs_assistant.publication_contracts import FillTestScope
from xhs_assistant.caopanshou_core.desktop_layout import layout_from_measurements
from xhs_assistant.caopanshou_core import entry, runtime
from xhs_assistant.caopanshou_publication import CaopanshouPublisher
from test_caopanshou_pipeline import job, setup_core
from test_caopanshou_publication import ready
from test_image_processing import scene
from xhs_assistant.publication import Publication
from xhs_assistant.publication_plans import PublicationPlans
from xhs_assistant.publication_scheduler import PublicationScheduler
from xhs_assistant.publication_simulation import plan_account


def test_layout_preserves_work_area_origin_and_source_scale():
    layout=layout_from_measurements(raw_width=2560,raw_height=1440,screen_height=960,
                                    work_area=(-40,20,1660,920))
    assert layout.location==(-40,20) and layout.size==(1700,900)
    assert layout.geometry.ratio==1.5 and layout.geometry.target_ratio==1


def test_existing_options_cannot_launch_or_reconfigure_profile():
    from xhs_assistant.caopanshou_core.existing_instance import existing_options
    options=existing_options()
    assert options.is_existing_only and not options._new_env and options._ua_set
    assert not any(arg.startswith('--user-agent') for arg in options.arguments)


@pytest.mark.parametrize('change',[{'sequence':9},{'profile_id':'other'},{'snapshot_id':'changed'},{}])
def test_scope_rejects_wrong_task_or_publish_before_runtime(monkeypatch,tmp_path,change):
    from dataclasses import replace
    j=job();scope=FillTestScope(j.sequence,j.profile_id,j.snapshot_id)
    build=Mock(side_effect=AssertionError('must not construct'))
    monkeypatch.setattr(runtime,'create_runtime',build)
    with pytest.raises(ValueError):
        entry.execute(replace(j,**change),Event(),lambda _:None,'scope',
                      fill_only=bool(change),folder=tmp_path,fill_test_scope=scope)
    build.assert_not_called()


def test_scope_runs_only_fill_and_closes_transport(monkeypatch,tmp_path):
    core,page,_=setup_core();j=job();close=Mock()
    build=Mock(return_value=(core,close));monkeypatch.setattr(runtime,'create_runtime',build)
    scope=FillTestScope(j.sequence,j.profile_id,j.snapshot_id)
    result=entry.execute(j,Event(),lambda _:None,'fill-scope',fill_only=True,folder=tmp_path,fill_test_scope=scope)
    assert result['filled'] and not result['attempted']
    close.assert_called_once()
    assert build.call_args.kwargs['fill_test_scope']==scope


def test_scoped_binding_checks_identity_without_opening(monkeypatch):
    j=job();scope=FillTestScope(j.sequence,j.profile_id,j.snapshot_id);calls=[];close=Mock()
    def post(path,payload):
        calls.append(path)
        return {'success':True,'data':{'list':[{'seq':j.sequence,'id':j.profile_id}]}}
    monkeypatch.setattr(runtime,'_local_transport',lambda _: (post,close))
    account=entry.bind_window(j.sequence,fill_test_scope=scope)
    assert account['profile_id']==j.profile_id and calls==['/browser/list']
    close.assert_called_once()
    with pytest.raises(ValueError):entry.bind_window(99,fill_test_scope=scope)
    assert len(calls)==1


def test_scoped_transport_rejects_other_environment_before_request(monkeypatch):
    import requests
    session=Mock();monkeypatch.setattr(requests,'Session',lambda:session)
    j=job();post,close=runtime._local_transport(FillTestScope(j.sequence,j.profile_id,j.snapshot_id))
    for path,payload in [('/browser/open',{'id':'other'}),('/browser/pids',{'ids':[j.profile_id,'other']}),('/browser/delete',{})]:
        with pytest.raises(ValueError):post(path,payload)
    session.post.assert_not_called()


def test_fill_scope_discovery_requires_explicit_approval_and_only_lists(monkeypatch):
    calls=[];close=Mock()
    def post(path,payload):
        calls.append(path)
        return {'success':True,'data':{'list':[{'seq':3,'id':'selected'}]}}
    transport=Mock(return_value=(post,close))
    monkeypatch.setattr(runtime,'_local_transport',transport)
    with pytest.raises(ValueError):runtime.prepare_fill_scope(3,'snapshot')
    transport.assert_not_called()
    scope=runtime.prepare_fill_scope(3,'snapshot',explicitly_approved=True)
    assert scope==FillTestScope(3,'selected','snapshot')
    assert calls==['/browser/list']
    close.assert_called_once()


def test_no_capture_runtime_never_installs_screenshot_diagnostics(monkeypatch,tmp_path):
    from xhs_assistant.caopanshou_core import assembly, diagnostics
    j=job();scope=FillTestScope(j.sequence,j.profile_id,j.snapshot_id)
    build=Mock(return_value=object());capture=Mock(side_effect=AssertionError('no screenshots'))
    monkeypatch.setattr(assembly,'assemble',build)
    monkeypatch.setattr(diagnostics,'FailureDiagnostics',capture)
    monkeypatch.setattr(runtime,'_local_transport',lambda _: (Mock(),Mock()))
    runtime.create_runtime(geometry=object(),size=(100,100),location=(0,0),
        folder=tmp_path,warning=Mock(),fill_test_scope=scope,job=j,fill_only=True,
        capture_failures=False)
    assert build.call_args.kwargs['diagnostics'] is None
    from xhs_assistant.caopanshou_core.foreground import ForegroundController
    foreground = build.call_args.kwargs['foreground']
    assert isinstance(foreground, ForegroundController) and foreground.backend is None
    capture.assert_not_called()


def test_no_capture_option_reaches_runtime(monkeypatch,tmp_path):
    j=job();core,_,_=setup_core();build=Mock(return_value=(core,Mock()))
    monkeypatch.setattr(runtime,'create_runtime',build)
    entry.execute(j,Event(),lambda _:None,'private-fill',fill_only=True,
        folder=tmp_path,fill_test_scope=FillTestScope(j.sequence,j.profile_id,j.snapshot_id),
        capture_failures=False)
    assert build.call_args.kwargs['capture_failures'] is False


def test_authorized_runner_freezes_content_and_forces_no_product_no_capture(scene,monkeypatch,tmp_path):
    import runpy
    import sys
    from pathlib import Path
    key=ready(scene)[0];lib=scene[1]
    review=lib.query('SELECT id FROM reviews WHERE draft_id=? AND valid=1',(key,))[0]['id']
    resolve=Mock(return_value=FillTestScope(3,'selected',review))
    execute=Mock(return_value={'status':'success','filled':True,'attempted':False})
    monkeypatch.setattr(runtime,'prepare_fill_scope',resolve)
    monkeypatch.setattr(entry,'execute',execute)
    output=tmp_path/'run'
    monkeypatch.setattr(sys,'argv',['runner','--data-dir',str(lib.root),'--review-id',review,
        '--sequence','3','--output',str(output),'--approved-fill-only'])
    script=Path(__file__).resolve().parents[1]/'scripts/run_authorized_caopanshou_fill.py'
    assert runpy.run_path(str(script))['main']()==0
    submitted=execute.call_args.args[0]
    assert submitted.bind_product is False and submitted.product_id is None
    assert all(Path(p).parent==output for p in submitted.images)
    assert execute.call_args.kwargs['capture_failures'] is False
    assert execute.call_args.kwargs['fill_only'] is True
    assert not (output/'failure.png').exists()


def test_single_and_serial_plan_share_new_core_and_persist_receipts(scene):
    keys=ready(scene,3);lib=scene[1];track=scene[4];made=[]
    def factory(fields,folder):
        core,page,_=setup_core()
        core.lifecycle.lookup=lambda seq:fields.profile_id
        made.append((fields.sequence,folder,page))
        return core
    account=plan_account(1)
    service=Publication(lib)
    attempt=service.prepare(track,keys[0],account)
    service.run(attempt,CaopanshouPublisher(account,lib.root,offline_core_factory=factory),Event())
    assert lib.query('SELECT state FROM publication_records')[0]['state']=='succeeded'
    plans=PublicationPlans(lib)
    pid=plans.save(plans.preview(track,keys[1:],{1:1,2:1},0,0),simulation=True)
    accounts={i:plan_account(i) for i in (1,2)}
    scheduler=PublicationScheduler(lib,track,pid,accounts,offline_core_factory=factory)
    scheduler.start(1);scheduler.run()
    assert [i['state'] for i in plans.get(track,pid)['items']]==['succeeded','succeeded']
    assert [seq for seq,_,_ in made]==[1,1,2]
    assert len({folder for _,folder,_ in made})==3
    assert all(r['state']=='succeeded' for r in lib.query('SELECT state FROM publication_records'))
