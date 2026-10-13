"""Offline dependency behavior and core assembly; never creates a browser."""
from types import SimpleNamespace as NS
from threading import Event
from pathlib import Path
import pytest
from DrissionPage._base.base import BaseElement
from DrissionPage._functions.keys import Keys
from xhs_assistant.caopanshou_core.manual_actions import ManualActions, _steps
from xhs_assistant.caopanshou_core.bit_api import BitAPI
from xhs_assistant.caopanshou_core.assembly import assemble
from xhs_assistant.caopanshou_core.diagnostics import FailureDiagnostics
from xhs_assistant.caopanshou_core.screen_geometry import ScreenGeometry
from test_caopanshou_pipeline import FakePage, Motion, job, setup_core, submit_clicks


def test_original_scroll_sign_and_zero_remainder():
    assert _steps(-80,40)==[-40,-40,0]
    assert _steps(85,40)==[40,40,5]
    assert _steps(0,40)==[]


def test_reconstructed_move_preserves_delta_and_duration(monkeypatch):
    a=ManualActions(NS(driver=None))
    calls=[]
    a.move=lambda *args:calls.append(args)
    monkeypatch.setattr('numpy.random.random',lambda:.1)
    monkeypatch.setattr('numpy.random.normal',lambda size:__import__('numpy').zeros(size))
    monkeypatch.setattr('numpy.random.randint',lambda low,high,size:__import__('numpy').zeros(size))
    assert a.manual_move_to((30,40), accurate_ends=True) is a
    assert len(calls)==1
    assert calls[0]==pytest.approx((30,40,50/3000))
    with pytest.raises(ValueError):a.manual_move_to()


def test_scroll_position_uses_original_offset_sign_and_axis_order():
    calls=[]
    e=BaseElement()
    e.rect=NS(viewport_midpoint=(100,200),size=(20,40))
    e.wait=NS(stop_moving=lambda:calls.append('wait'))
    a=ManualActions(NS(driver=None,run_js=lambda _: [800,600]))
    a.scroll=lambda *args,**kw:calls.append(args)
    a.manual_to_see(e,where='top',offset=(0,-100),speed=40)
    assert calls==[(40.,),(40.,),(0.,),'wait','wait']
    with pytest.raises(TypeError):a.manual_to_see(5)


def test_real_dependency_keyboard_dispatch_is_local_fake_cdp(monkeypatch):
    calls=[]
    a=ManualActions(NS(driver=None,_run_cdp=lambda name,**kw:calls.append((name,dict(kw)))))
    monkeypatch.setattr('DrissionPage._units.actions.sleep',lambda _:None)
    a.type(Keys.ENTER)
    assert [kw['type'] for _,kw in calls]==['keyDown','keyUp']
    assert all(name=='Input.dispatchKeyEvent' for name,_ in calls)


def test_manual_sleep_default_and_invalid_value(monkeypatch):
    calls=[]
    monkeypatch.setattr('xhs_assistant.caopanshou_core.manual_actions.time.sleep',calls.append)
    monkeypatch.setattr('numpy.random.uniform',lambda a,b:(a+b)/2)
    a=ManualActions(NS(driver=None))
    assert a.sleep() is a
    a.sleep(2);a.sleep('ignored')
    assert calls==[.5,2]


def test_api_zero_calls_for_absent_id_and_exact_open_fields():
    calls=[]
    api=BitAPI(post=lambda path,payload:calls.append((path,payload)) or {},sleep=lambda _:None,randint=lambda a,b:a)
    with pytest.raises(ValueError):api.open('',[])
    assert not calls
    assert api.open('known',['--scale'])=={'id':'known'}
    assert calls==[('/browser/open',{'id':'known','queue':True,'args':['--scale']})]


def test_api_pagination_duplicate_detection_and_alive_retries():
    rows=[{'id':'a','seq':3},{'id':'b','seq':4}]
    calls=[]
    def post(path,data):
        calls.append(data)
        return {'success':True,'data':{'list':rows[data['page']:data['page']+1]}}
    api=BitAPI(post=post,sleep=lambda _:None,randint=lambda a,b:a,page_size=1)
    assert api.lookup(4)=='b' and len(calls)==3
    rows[1]['id']='a'
    with pytest.raises(RuntimeError):api.lookup(4)
    attempts=[];waits=[]
    def fail(*args):
        attempts.append(1)
        raise OSError
    api=BitAPI(post=fail,sleep=waits.append,randint=lambda a,b:750)
    with pytest.raises(OSError):api.alive('b')
    assert len(attempts)==5 and waits==[.75]*4
    api.post=lambda *args:{'success':True,'data':{}}
    assert api.alive('b') is False


def test_assembled_window_api_and_actions_fill_only():
    page=FakePage();calls=[]
    def post(path,data):
        calls.append((path,data))
        if path=='/browser/list':return {'success':True,'data':{'list':[{'seq':4,'id':'id-4'}]}}
        if path=='/browser/open':return {'success':True,'data':{'driver':'offline','http':'unused'}}
        return {'success':True,'data':{'id-4':1}}
    options=lambda:NS(set_browser_path=lambda _:None,set_address=lambda _:None)
    core=assemble(post=post,options_factory=options,page_factory=lambda **kw:page,
        actions_factory=Motion,keys=Keys,geometry=ScreenGeometry(1920,1040,1.5,1),
        size=(900,700),location=(0,0),sleep=lambda _:None,randint=lambda a,b:a,
        uniform=lambda a,b:a,choice=lambda items,n,replace:items[:n],warning=lambda _:None,simulated=True)
    assert not calls
    result=core.run(job(),Event(),lambda _:None,'assembled',fill_only=True)
    assert result['status']=='success' and result['filled'] and not submit_clicks(page)
    assert [p for p,d in calls]==['/browser/list','/browser/open','/browser/pids']


@pytest.mark.parametrize('screenshot_error',[False,True])
def test_diagnostics_never_replace_uncertain_result(tmp_path,screenshot_error):
    core,page,_=setup_core()
    core.diagnostics=FailureDiagnostics(tmp_path)
    page.success=False
    def capture(*,path):
        if screenshot_error:raise OSError('private details')
        Path(path).write_bytes(b'synthetic screenshot')
    page.get_screenshot=capture
    result=core.run(job(),Event(),lambda _:None,'timeout')
    assert result['attempted'] and result['error_type']=='uncertain'
    assert len(submit_clicks(page))==1
    assert bool(result['screenshots']) is not screenshot_error
    assert result['diagnostic_error']==('OSError' if screenshot_error else None)


def test_closed_window_fails_before_any_page_action():
    core,page,_=setup_core()
    core.check_alive=lambda _:False
    result=core.run(job(),Event(),lambda _:None,'closed')
    assert not result['attempted'] and not any(c[0]=='show_cursor' for c in page.calls)


def test_production_runtime_gate_precedes_transport_construction(monkeypatch):
    import requests
    from xhs_assistant.caopanshou_core.runtime import create_runtime
    from xhs_assistant.caopanshou_core.readiness import EvidenceMissing
    def forbidden():
        raise AssertionError('Session must not be constructed')
    monkeypatch.setattr(requests,'Session',forbidden)
    with pytest.raises(ValueError,match='冻结任务'):
        create_runtime(geometry=None,size=None,location=None,folder=None,warning=None)
