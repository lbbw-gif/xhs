import json
from pathlib import Path
import sys
import time
import pytest
from xhs_assistant.integrations.engine_session import EngineSession


@pytest.fixture
def engine(tmp_path):
    script=tmp_path/'server.py'
    script.write_text('''import json,sys,time
count=0
for line in sys.stdin:
 r=json.loads(line)
 if r['op']=='shutdown':break
 count+=1
 print(json.dumps({'protocol':1,'event':'progress','request_id':r['request_id'],'message':'running'}),flush=True)
 if r['intensity']==.11:
  print(json.dumps({'protocol':1,'event':'result','request_id':r['request_id'],'ok':False,'error':'injected failure'}),flush=True);continue
 if r['intensity']==.13:time.sleep(20)
 print(json.dumps({'protocol':1,'event':'result','request_id':'wrong' if r['intensity']==.12 else r['request_id'],'ok':True,'payload':{'output':r['output'],'model_reused':count>1}}),flush=True)
''',encoding='utf-8')
    key=(sys.executable,str(script),str(tmp_path),'cpu',())
    session=EngineSession(idle_seconds=60,resolver=lambda _:key)
    yield session
    session.close()


def request(tmp_path,key,intensity=.1):
    return {'task_id':key,'input_path':str(tmp_path/'input.png'),'output_dir':str(tmp_path/key),
            'mode':'ctrlregen','score_synthid':False,'parameters':{'intensity':intensity,'steps':50,'seed':12345}}


def test_warm_across_batches_stop_and_idle(engine,tmp_path):
    events=[]
    def on_event(e):
        events.append(e)
        if e['event']=='stage':engine.request_stop()
    engine.prepare();engine('x',[request(tmp_path,'a'),request(tmp_path,'b')],tmp_path/'batch1',on_event)
    pid=engine.process.pid
    assert [e['task_id'] for e in events if e['event']=='complete']==['a']
    assert [e['task_id'] for e in events if e['event']=='cancelled']==['b']
    engine.prepare();events=[]
    engine('x',[request(tmp_path,'c',.2)],tmp_path/'batch2',events.append)
    assert engine.process.pid==pid and events[-1]['result']['pixel_processing']['model_reused']
    engine.idle_seconds=.05
    engine.prepare();engine('x',[request(tmp_path,'d')],tmp_path/'batch3',events.append)
    process=engine.process
    end=time.monotonic()+5
    while engine.process is not None and time.monotonic()<end:time.sleep(.02)
    assert engine.process is None
    end=time.monotonic()+5
    while process.poll() is None and time.monotonic()<end:time.sleep(.02)
    assert process.poll() is not None


@pytest.mark.parametrize('intensity,match',[(.11,'injected'),(.12,'不匹配'),(.13,'超时')])
def test_failure_reclaims_and_does_not_retry(engine,tmp_path,intensity,match):
    events=[]
    with pytest.raises((RuntimeError,ValueError,TimeoutError),match=match):
        engine('x',[request(tmp_path,'a',intensity),request(tmp_path,'b')],tmp_path/'failure',events.append,timeout=.4)
    assert engine.process is None
    assert not any(e.get('task_id')=='b' for e in events)
    assert not any(e['event']=='complete' for e in events)
    engine.prepare();engine('x',[request(tmp_path,'next')],tmp_path/'next',events.append)
    assert not events[-1]['result']['pixel_processing']['model_reused']


def test_identity_change_closes_old_process(engine,tmp_path):
    events=[]
    engine('x',[request(tmp_path,'a')],tmp_path/'one',events.append)
    old=engine.process;key=engine.key
    engine.resolver=lambda _: (*key[:-1],('changed',))
    engine.prepare();engine('x',[request(tmp_path,'b')],tmp_path/'two',events.append)
    assert old.poll() is not None and engine.process.pid!=old.pid
    assert not events[-1]['result']['pixel_processing']['model_reused']
    current=engine.process;engine.close();assert current.poll() is not None


def test_pre_stopped_never_starts_engine(engine,tmp_path):
    engine.request_stop();events=[]
    engine('x',[request(tmp_path,'a')],tmp_path/'one',events.append)
    assert engine.process is None and events==[{'event':'cancelled','task_id':'a'}]


def test_compatibility_mode_stop_boundary(tmp_path,monkeypatch):
    from xhs_assistant.integrations import engine_session
    engine=EngineSession(resolver=lambda _:None);calls=[];events=[]
    def fallback(exe,requests,directory,event,timeout):
        calls.extend(requests);engine.request_stop()
        event({'event':'complete','task_id':requests[0]['task_id']})
    monkeypatch.setattr(engine_session,'run_batch',fallback)
    engine('x',[request(tmp_path,'a'),request(tmp_path,'b')],tmp_path/'compat',events.append)
    assert len(calls)==1 and events[-1]=={'event':'cancelled','task_id':'b'}
    assert '兼容模式' in events[0]['message']
