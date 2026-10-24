"""Separately approved 3/4 window appearance test. No production page actions.

The browser-level CDP allowlist has no DOM, screenshot, input, navigation,
publication or browser-close command. The one Runtime expression is restricted
to a newly owned chrome://version/ target and reads only its command line.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.caopanshou_core.bit_api import BitAPI
from xhs_assistant.caopanshou_core.desktop_layout import WindowLayoutPlan, measure_layout
from xhs_assistant.caopanshou_core.lifecycle import WindowLifecycle, VERSION_URL

APPROVED_SEQUENCES=(3,4)
VERSION_EXPRESSION="location.href === 'chrome://version/' ? (document.getElementById('command_line')?.textContent || '') : ''"
RECT_KEYS=('left','top','width','height')


def local_debug_address(address):
    value=urlsplit('http://'+str(address).removeprefix('http://'))
    if (value.scheme!='http' or value.hostname!='127.0.0.1' or not value.port
            or value.username or value.password or value.path not in ('','/') or value.query or value.fragment):
        raise ValueError('调试地址必须是指定环境的本机端口')
    return f'127.0.0.1:{value.port}'


class BrowserOnlyCDP:
    def __init__(self, wire):
        self.wire=wire;self.serial=0;self.targets=set();self.primary=None;self.window_id=None
        self.original=None;self.normal_bounds=None;self.local_target=None;self.local_session=None

    def call(self, method, params=None, *, session=None):
        params=params or {}
        allowed=False
        if method=='Target.getTargets':allowed=not params and session is None
        elif method=='Browser.getWindowForTarget':
            allowed=set(params)=={'targetId'} and params['targetId'] in self.targets and session is None
        elif method=='Browser.setWindowBounds':
            bounds=params.get('bounds',{});state=bounds.get('windowState')
            allowed=(self.original is not None and self.window_id is not None and session is None
                and set(params)=={'windowId','bounds'} and params['windowId']==self.window_id
                and bool(bounds) and not set(bounds)-set(RECT_KEYS)-{'windowState'}
                and (state is None or state in ('normal','minimized','maximized','fullscreen'))
                and all(type(bounds[key]) is int and abs(bounds[key])<100000 for key in RECT_KEYS if key in bounds)
                and all(bounds[key]>0 for key in ('width','height') if key in bounds))
        elif method=='Target.createTarget':
            allowed=(session is None and self.original is not None and self.local_target is None
                and params==dict(url=VERSION_URL,background=True,newWindow=False))
        elif method=='Target.attachToTarget':
            allowed=(self.local_target is not None and session is None
                and params==dict(targetId=self.local_target,flatten=True))
        elif method=='Runtime.evaluate':
            allowed=(self.local_session is not None and session==self.local_session
                and params==dict(expression=VERSION_EXPRESSION,returnByValue=True))
        elif method=='Target.closeTarget':
            allowed=self.local_target is not None and session is None and params=={'targetId':self.local_target}
        if not allowed:raise ValueError('窗口外观验收拒绝超范围 CDP 指令')
        self.serial+=1;identifier=self.serial
        payload=dict(id=identifier,method=method,params=params)
        if session is not None:payload['sessionId']=session
        self.wire.send(json.dumps(payload))
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            response=json.loads(self.wire.recv())
            if response.get('id')!=identifier:continue
            if 'error' in response:raise RuntimeError('窗口控制指令未成功：'+method)
            return response.get('result',{})
        raise TimeoutError('窗口控制指令超时')

    def discover(self):
        # Drop URLs/titles immediately; do not store or report page metadata.
        self.targets={item['targetId'] for item in self.call('Target.getTargets').get('targetInfos',[])
                      if item.get('type')=='page' and isinstance(item.get('targetId'),str)}
        if not self.targets:raise ValueError('指定环境没有可核对的浏览器窗口')
        windows={}
        for target in sorted(self.targets):
            info=self.call('Browser.getWindowForTarget',{'targetId':target})
            windows.setdefault(info['windowId'],[]).append(target)
        if len(windows)!=1:raise ValueError('指定环境包含多个实体窗口，停止以免选错')
        self.window_id,targets=next(iter(windows.items()));self.primary=targets[0]

    def info(self):return self.call('Browser.getWindowForTarget',{'targetId':self.primary})

    def wait_bounds(self, predicate):
        deadline=time.monotonic()+3
        while True:
            bounds=self.info()['bounds']
            if predicate(bounds) or time.monotonic()>=deadline:return bounds
            time.sleep(.1)

    def set_bounds(self,bounds):
        return self.call('Browser.setWindowBounds',dict(windowId=self.window_id,bounds=bounds))

    def snapshot(self, recorder=None):
        self.original=deepcopy(self.info()['bounds'])
        if recorder:recorder(dict(visible=deepcopy(self.original),normal=None))
        if self.original['windowState']!='normal':
            self.set_bounds({'windowState':'normal'})
        self.normal_bounds=deepcopy(self.wait_bounds(lambda b:b['windowState']=='normal'))
        if self.normal_bounds['windowState']!='normal':raise RuntimeError('未能记录窗口恢复后的原始大小')
        return dict(visible=deepcopy(self.original),normal=deepcopy(self.normal_bounds))

    def close_local_version(self):
        if self.local_target is not None:
            result=self.call('Target.closeTarget',{'targetId':self.local_target})
            if result.get('success') is not True:raise RuntimeError('本次版本页未能关闭')
            self.local_target=None;self.local_session=None

    def restore(self):
        local_error=None
        try:self.close_local_version()
        except Exception as exc:local_error=type(exc).__name__
        if self.original is None:return None
        self.set_bounds({'windowState':'normal'})
        saved=self.normal_bounds or self.original
        self.set_bounds({key:saved[key] for key in RECT_KEYS})
        if self.original['windowState']!='normal':self.set_bounds({'windowState':self.original['windowState']})
        actual=self.wait_bounds(lambda b:all(b.get(key)==self.original.get(key) for key in (*RECT_KEYS,'windowState')))
        return dict(actual=actual,local_cleanup_error=local_error,
                    verified=all(actual.get(key)==self.original.get(key) for key in (*RECT_KEYS,'windowState')))


class LocalVersionTab:
    def __init__(self, cdp):self.cdp=cdp;self.tab_id=cdp.local_target
    def __call__(self, selector, **kwargs):
        if selector!='#command_line':raise ValueError('仅允许读取本次本地版本页的缩放参数')
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            result=self.cdp.call('Runtime.evaluate',dict(expression=VERSION_EXPRESSION,returnByValue=True),session=self.cdp.local_session)
            value=result.get('result',{}).get('value')
            if isinstance(value,str) and value:return SimpleNamespace(text=value)
            time.sleep(.1)
        raise TimeoutError('本地版本页未就绪')
    def close(self):self.cdp.close_local_version()


class WindowOnlyPage:
    """Small owner for the same DrissionPage WindowSetter used by production.

    It has no application-page DOM reader, input, JS or screenshot operation.
    """
    def __init__(self, cdp):
        from DrissionPage._units.setter import WindowSetter
        self.cdp=cdp;self.tab_id=cdp.primary;self.tab=self
        self.set=SimpleNamespace(window=WindowSetter(self),activate=self.activate)
    def _run_cdp(self, method, **params):
        if method=='Browser.getWindowForTarget' and not params:return self.cdp.info()
        if method=='Browser.setWindowBounds':return self.cdp.call(method,params)
        raise ValueError('只允许窗口尺寸与位置指令')
    def activate(self):
        # Opening the selected Bit environment already shows its window. Do
        # not activate an arbitrary old tab merely to test window geometry.
        pass
    def new_tab(self, url, *, background):
        if url!=VERSION_URL or background is not True:raise ValueError('只允许创建本次后台本地版本页')
        self.cdp.local_target=self.cdp.call('Target.createTarget',dict(url=VERSION_URL,background=True,newWindow=False))['targetId']
        self.cdp.local_session=self.cdp.call('Target.attachToTarget',dict(targetId=self.cdp.local_target,flatten=True))['sessionId']
        return LocalVersionTab(self.cdp)
    def get_tabs(self, *, url):
        if url!=VERSION_URL:raise ValueError('只允许查找本次创建的版本页')
        return [LocalVersionTab(self.cdp)] if self.cdp.local_target is not None else []


def run_acceptance(*, approved, sequences, api, connect, workspace, save, observe, notify):
    if approved is not True or tuple(sequences)!=APPROVED_SEQUENCES or any(type(seq) is not int for seq in sequences):
        raise ValueError('本次授权只允许 3、4 号窗口的外观验收')
    profiles={seq:api.lookup(seq) for seq in APPROVED_SEQUENCES}
    if len(set(profiles.values()))!=2:raise ValueError('窗口环境重复，停止')
    save('authorization.json',dict(sequences=list(APPROVED_SEQUENCES),profiles=profiles,
        purpose='window_layout_only',page_content=False,screenshots=False,fill=False,publish=False))
    layouts=WindowLayoutPlan(APPROVED_SEQUENCES,'tile',measure=lambda:workspace)
    connections={};pages={};before={};after={};restored={};cleanup_errors={};error=None
    notify('scope_resolved')
    try:
        for seq in APPROVED_SEQUENCES:
            response=api.open(profiles[seq],[f'--force-device-scale-factor={workspace.geometry.target_ratio}'])
            if response.get('success') is not True:raise RuntimeError('指定比特环境未能连接')
            cdp=connect(local_debug_address(response['data']['http']));connections[seq]=cdp
            cdp.discover()
        for seq,cdp in connections.items():
            def recorded(value,sequence=seq):before[sequence]=value;save('before.json',before)
            before[seq]=cdp.snapshot(recorder=recorded);save('before.json',before)
            pages[seq]=WindowOnlyPage(cdp)
        for seq in APPROVED_SEQUENCES:
            slot=layouts.get(seq);warnings=[]
            def lookup(number):
                if number not in APPROVED_SEQUENCES:raise ValueError('窗口超出授权范围')
                return api.lookup(number)
            def selected(profile,args, *, sequence=seq):
                if profile!=profiles[sequence]:raise ValueError('环境超出授权范围')
                return pages[sequence]
            lifecycle=WindowLifecycle(lookup=lookup,connect=selected,geometry=slot.geometry,
                size=slot.size,location=slot.location,warning=warnings.append)
            lifecycle.acquire(SimpleNamespace(sequence=seq,profile_id=profiles[seq]))
            if warnings:raise RuntimeError('窗口尺寸换算未成功，停止并恢复')
            factor=slot.geometry.ratio/pages[seq].ratio
            expected=dict(left=int(slot.location[0]*factor)-8,top=int(slot.location[1]*factor),
                          width=int(slot.size[0]*factor)-16,height=int(slot.size[1]*factor)+7,windowState='normal')
            actual=connections[seq].wait_bounds(lambda b:all(b.get(key)==value for key,value in expected.items()))
            after[seq]=dict(actual=actual,expected=expected,browser_ratio=pages[seq].ratio,
                            matched=all(actual.get(key)==value for key,value in expected.items()))
            save('tiled.json',after)
            if not after[seq]['matched']:raise RuntimeError('实际窗口尺寸与排列目标不一致，停止并恢复')
        notify('tiled');observe();notify('restoring')
    except BaseException as exc:
        error=type(exc).__name__
    finally:
        for seq,cdp in reversed(list(connections.items())):
            try:
                restored[seq]=cdp.restore();save('restored.json',restored)
            except Exception as exc:cleanup_errors[seq]=type(exc).__name__
            finally:
                try:cdp.wire.close()
                except Exception:cleanup_errors[seq]='connection_close_failed'
    passed=not error and not cleanup_errors and len(after)==2 and all(v and v['verified'] and not v['local_cleanup_error'] for v in restored.values()) and len(restored)==2
    report=dict(passed=passed,error_type=error,cleanup_errors=cleanup_errors,sequences=list(APPROVED_SEQUENCES),
                tiled=after,restored=restored,page_content_read=False,screenshots=False,filled=False,published=False,
                tab_activation=False,scope='Browser bounds only; shared grid, lifecycle geometry and WindowSetter; no publication pipeline')
    save('result.json',report);notify('finished')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approved-layout-3-4',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--observe-seconds',type=int,default=25)
    args=parser.parse_args()
    if not args.approved_layout_3_4 or not 5<=args.observe_seconds<=30:
        parser.error('Requires this session approval for windows 3/4; observation 5–30 seconds')
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    import requests
    import websocket
    session=requests.Session();session.trust_env=False
    allowed=set()
    def save(name,value):
        (output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    def notify(stage):print(json.dumps({'stage':stage}),flush=True)
    def post(path,payload):
        if path=='/browser/list':
            if set(payload)!={'page','pageSize'}:raise ValueError('禁止超范围列表请求')
        elif path=='/browser/open':
            if payload.get('id') not in allowed or set(payload)-{'id','queue','args'}:raise ValueError('禁止打开其他环境')
        else:raise ValueError('禁止其他比特 API')
        response=session.post('http://127.0.0.1:54345'+path,json=payload,timeout=(5,30),allow_redirects=False)
        response.raise_for_status();return response.json()
    api=BitAPI(post=post,sleep=time.sleep,randint=lambda a,b:a)
    original_lookup=api.lookup
    def scoped_lookup(seq):
        if seq not in APPROVED_SEQUENCES or type(seq) is not int:raise ValueError('禁止查询其他编号')
        profile=original_lookup(seq)
        # Freeze the ID on first resolution; a later remap never grants a new ID.
        if seq in resolved and resolved[seq]!=profile:raise ValueError('窗口映射变化，停止')
        resolved[seq]=profile;allowed.add(profile);return profile
    resolved={};api.lookup=scoped_lookup
    def connect(address):
        response=session.get('http://'+address+'/json/version',timeout=(5,10),allow_redirects=False)
        response.raise_for_status();endpoint=response.json()['webSocketDebuggerUrl'];parsed=urlsplit(endpoint)
        if (parsed.scheme!='ws' or parsed.netloc!=address or not parsed.path.startswith('/devtools/browser/')
                or parsed.query or parsed.fragment or parsed.username or parsed.password):
            raise ValueError('浏览器控制地址不匹配指定环境')
        return BrowserOnlyCDP(websocket.create_connection(endpoint,timeout=8,suppress_origin=True,http_no_proxy=['127.0.0.1']))
    try:
        report=run_acceptance(approved=True,sequences=APPROVED_SEQUENCES,api=api,connect=connect,
            workspace=measure_layout(),save=save,observe=lambda:time.sleep(args.observe_seconds),notify=notify)
    except BaseException as exc:
        report=dict(passed=False,error_type=type(exc).__name__,page_content_read=False,filled=False,published=False)
        save('result.json',report)
    finally:session.close()
    print(json.dumps(report,ensure_ascii=True),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
