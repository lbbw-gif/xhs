"""Scoped appearance entry: mock all Bit calls, keep ordinary gates closed."""
from copy import deepcopy
import json
from unittest.mock import Mock
from types import SimpleNamespace

import pytest
from scripts.run_authorized_window_layout import (
    BrowserOnlyCDP, WindowOnlyPage, VERSION_EXPRESSION, local_debug_address, run_acceptance)
from xhs_assistant.caopanshou_core.desktop_layout import layout_from_measurements, grid_layouts
from xhs_assistant.caopanshou_core.lifecycle import WindowLifecycle


class Wire:
    def __init__(self,sequence,state='normal', *, fail_size=False):
        self.sequence=sequence;self.commands=[];self.closed=False;self.fail_size=fail_size
        self.state=state;self.normal=dict(left=sequence*20,top=30,width=1000,height=750)
        self.original=self.bounds();self.user_version=f'user-version-{sequence}'
    def bounds(self):
        if self.state in ('maximized','fullscreen'):
            return dict(left=-8,top=-8,width=2576,height=1456,windowState=self.state)
        return dict(self.normal,windowState=self.state)
    def send(self,value):self.request=json.loads(value);self.commands.append(self.request)
    def recv(self):
        r=self.request;method=r['method'];p=r['params'];result={}
        if method=='Target.getTargets':result={'targetInfos':[
            dict(targetId=f'primary-{self.sequence}',type='page',title='private title',url='private URL'),
            dict(targetId=self.user_version,type='page',title='version',url='chrome://version/')]}
        elif method=='Browser.getWindowForTarget':result=dict(windowId=self.sequence,bounds=self.bounds())
        elif method=='Browser.setWindowBounds':
            if self.fail_size and p['bounds'].get('width')==1264:
                self.fail_size=False
                return json.dumps(dict(id=r['id'],error={'message':'synthetic failure'}))
            b=p['bounds'];self.state=b.get('windowState',self.state)
            self.normal.update({k:v for k,v in b.items() if k!='windowState'})
        elif method=='Target.createTarget':result=dict(targetId=f'owned-version-{self.sequence}')
        elif method=='Target.attachToTarget':result=dict(sessionId=f'owned-session-{self.sequence}')
        elif method=='Runtime.evaluate':result=dict(result=dict(value='--force-device-scale-factor=1 '))
        elif method=='Target.closeTarget':result=dict(success=True)
        return json.dumps(dict(id=r['id'],result=result))
    def close(self):self.closed=True


def workspace():
    return layout_from_measurements(raw_width=2560,raw_height=1440,screen_height=1440,work_area=(0,0,2560,1400))


def setup_run(*,fail_size=False):
    api=Mock();api.lookup.side_effect=lambda seq:f'allowed-{seq}'
    api.open.side_effect=lambda profile,args:dict(success=True,data=dict(http='127.0.0.1:'+profile[-1]))
    wires={3:Wire(3,'maximized'),4:Wire(4,'minimized',fail_size=fail_size)}
    saved={};stages=[]
    def save(name,value):saved[name]=deepcopy(value)
    def connect(address):return BrowserOnlyCDP(wires[int(address.rsplit(':',1)[1])])
    return api,wires,saved,stages,dict(api=api,connect=connect,workspace=workspace(),save=save,
        observe=lambda:stages.append('observed'),notify=stages.append)


@pytest.mark.parametrize('approved,sequences',[(False,(3,4)),(True,(1,4)),(True,(3,5)),(True,(3,3)),(True,(3,4,5))])
def test_unauthorized_or_extra_window_fails_before_any_dependency(approved,sequences):
    dependency=Mock(side_effect=AssertionError('must not call'))
    with pytest.raises(ValueError):run_acceptance(approved=approved,sequences=sequences,
        api=dependency,connect=dependency,workspace=workspace(),save=dependency,observe=dependency,notify=dependency)
    assert not dependency.mock_calls


@pytest.mark.parametrize('address',['localhost:9222','192.168.1.1:9222','127.0.0.1:9222/path',
                                      'user:secret@127.0.0.1:9222','127.0.0.1:9222?x=1'])
def test_external_or_extended_debug_address_rejected(address):
    with pytest.raises(ValueError):local_debug_address(address)


def test_same_lifecycle_and_window_setter_tile_then_restore_normal_and_visible_state():
    api,wires,saved,stages,kwargs=setup_run()
    report=run_acceptance(approved=True,sequences=(3,4),**kwargs)
    assert report['passed'] and stages==['scope_resolved','tiled','observed','restoring','finished']
    assert [call.args[0] for call in api.open.call_args_list]==['allowed-3','allowed-4']
    assert set(saved['before.json'])=={3,4}
    for sequence,wire in wires.items():
        assert wire.closed and wire.bounds()==wire.original
        assert wire.normal==dict(left=sequence*20,top=30,width=1000,height=750)
        closes=[c['params']['targetId'] for c in wire.commands if c['method']=='Target.closeTarget']
        assert closes==[f'owned-version-{sequence}'] and wire.user_version not in closes
        evaluations=[c for c in wire.commands if c['method']=='Runtime.evaluate']
        assert len(evaluations)==1 and evaluations[0]['sessionId']==f'owned-session-{sequence}'
        assert evaluations[0]['params']['expression']==VERSION_EXPRESSION
    assert 'private title' not in json.dumps(saved) and 'private URL' not in json.dumps(saved)
    assert not report['page_content_read'] and not report['published'] and not report['filled']


def test_partial_failure_restores_both_connections_and_does_not_observe_or_fallback():
    api,wires,saved,stages,kwargs=setup_run(fail_size=True)
    report=run_acceptance(approved=True,sequences=(3,4),**kwargs)
    assert not report['passed'] and report['error_type']=='RuntimeError'
    assert 'observed' not in stages
    assert all(wire.closed and wire.bounds()==wire.original for wire in wires.values())
    assert all(value['verified'] for value in report['restored'].values())
    assert api.open.call_count==2


@pytest.mark.parametrize('method,params,session',[
    ('Page.captureScreenshot',{},None),('DOM.getDocument',{},None),('Input.insertText',{'text':'no'},None),
    ('Browser.close',{},None),('Target.closeTarget',{'targetId':'primary-3'},None),
    ('Target.activateTarget',{'targetId':'primary-3'},None),
    ('Runtime.evaluate',dict(expression=VERSION_EXPRESSION,returnByValue=True),'other-session'),
    ('Runtime.evaluate',dict(expression='document.body.innerText',returnByValue=True),'owned-session-3'),
    ('Browser.setWindowBounds',dict(windowId=4,bounds={'width':800}),None),
])
def test_cdp_allowlist_rejects_content_and_other_targets_before_transmission(method,params,session):
    wire=Wire(3);cdp=BrowserOnlyCDP(wire);cdp.discover();cdp.snapshot()
    cdp.local_target='owned-version-3';cdp.local_session='owned-session-3'
    before=len(wire.commands)
    with pytest.raises(ValueError):cdp.call(method,params,session=session)
    assert len(wire.commands)==before


def test_cli_flag_required_before_http_client_or_directory(tmp_path,monkeypatch):
    import sys
    import requests
    from scripts import run_authorized_window_layout as module
    client=Mock(side_effect=AssertionError('must not construct'))
    monkeypatch.setattr(requests,'Session',client)
    monkeypatch.setattr(sys,'argv',['appearance','--output',str(tmp_path/'never-created')])
    with pytest.raises(SystemExit):module.main()
    client.assert_not_called();assert not (tmp_path/'never-created').exists()


def test_owned_offline_browser_bounds_only_and_original_target_preserved(offline_test_boundary,tmp_path):
    import requests
    import websocket
    with offline_test_boundary.owned_drission(tmp_path) as page:
        # Only this test's temporary instance is connectable through the gate.
        address=page.browser.address
        session=requests.Session();session.trust_env=False
        try:
            endpoint=session.get('http://'+address+'/json/version',timeout=5).json()['webSocketDebuggerUrl']
            wire=websocket.create_connection(endpoint,timeout=5,suppress_origin=True,http_no_proxy=['127.0.0.1'])
            cdp=BrowserOnlyCDP(wire)
            try:
                cdp.discover();before=cdp.snapshot();proxy=WindowOnlyPage(cdp)
                slot=grid_layouts(workspace(),[3,4])[4]
                lifecycle=WindowLifecycle(lookup=lambda _: 'owned',connect=lambda *args:proxy,
                    geometry=slot.geometry,size=slot.size,location=slot.location,warning=lambda value:pytest.fail(value))
                lifecycle.acquire(SimpleNamespace(sequence=4,profile_id='owned'))
                actual=cdp.info()['bounds'];assert actual['left']==1272 and actual['width']==1264
                restored=cdp.restore();assert restored['verified'] and not restored['local_cleanup_error']
                assert set(cdp.info()['bounds'])==set(before['visible'])
            finally:
                cdp.restore();wire.close()
        finally:session.close()
