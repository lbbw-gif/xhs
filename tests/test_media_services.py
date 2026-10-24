import copy
import hashlib
import json
import time
from pathlib import Path
from threading import Event, Timer
import pytest
from PIL import Image
from test_image_processing import scene, submit, success_runner
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
from xhs_assistant.provenance import (Provenance, ProvenanceSettings, parse_result, check_file, matching, summary, ENDPOINT)
from xhs_assistant.media_network import MediaServiceError, run_network
from xhs_assistant.component_updates import (identify, fetch_updates, ComponentUpdates, GitHubSettings, REPOSITORY, BASELINE, update_text)


def response(c2pa='not_detected', synthid='not_detected', validation='not_present', issuer=None):
    return {'object':'content_provenance_check','created_at':1778000000,'results':[
        {'type':'c2pa','outcome':c2pa,'validation_state':validation,'issuer':issuer,'model':None,'generated_at':None},
        {'type':'synthid','outcome':synthid,'model':None,'generated_at':None}]}


class Response:
    def __init__(self, value, status=200, headers=None):
        self.value=value;self.status_code=status;self.headers=headers or {}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def iter_content(self, size):yield json.dumps(self.value).encode()


class Session:
    def __init__(self, values):self.values=iter(values);self.calls=[]
    def post(self, url, **kwargs):
        self.calls.append((url,kwargs));return next(self.values)
    def get(self, url, **kwargs):
        self.calls.append((url,kwargs));return next(self.values)


@pytest.mark.parametrize('c2pa,synthid',[('detected','detected'),('detected','not_detected'),('not_detected','detected'),('not_detected','not_detected')])
def test_upload_exact_bytes_and_independent_results(tmp_path,c2pa,synthid):
    image=tmp_path/'秘密文件名.png';Image.new('RGB',(32,40),'red').save(image)
    data=image.read_bytes();session=Session([Response(response(c2pa,synthid,'valid','Example Camera'))])
    result=check_file(image,hashlib.sha256(data).hexdigest(),{'api_key':'synthetic','timeout':90},session)
    assert result['c2pa']['outcome']==c2pa and result['synthid']['outcome']==synthid
    assert result['c2pa']['issuer']=='Example Camera' and result['c2pa']['validation_state']=='valid'
    url,kwargs=session.calls[0]
    assert url==ENDPOINT and kwargs['files']['file'][1]==data
    assert kwargs['files']['file'][0]=='image.png' and kwargs['files']['file'][2]=='image/png'
    assert kwargs['allow_redirects'] is False and 'Content-Type' not in kwargs['headers']


@pytest.mark.parametrize('edit',['missing','unknown','duplicate','partial','validation','time'])
def test_malformed_response_never_becomes_undetected(edit):
    value=response()
    if edit=='missing':value['results'].pop()
    if edit=='unknown':value['results'][1]['outcome']='uncertain'
    if edit=='duplicate':value['results'].append(value['results'][0])
    if edit=='partial':value['object']='other'
    if edit=='validation':value['results'][0]['validation_state']='unknown'
    if edit=='time':value.pop('created_at')
    with pytest.raises(MediaServiceError):parse_result(value)


def test_mismatched_file_is_never_sent(tmp_path):
    image=tmp_path/'test.png';Image.new('RGB',(32,40)).save(image)
    session=Session([])
    with pytest.raises(MediaServiceError,match='变化'):check_file(image,'0'*64,{'api_key':'synthetic','timeout':90},session)
    assert session.calls==[]


@pytest.mark.parametrize('status,kind',[(400,'file'),(401,'permission'),(403,'permission'),(404,'permission'),(429,'rate_limit'),(500,'file')])
def test_api_errors_are_actionable_and_redact_server_body(tmp_path,status,kind):
    image=tmp_path/'test.png';Image.new('RGB',(32,40)).save(image)
    session=Session([Response({'error':'synthetic-secret'},status,{'Retry-After':'37'})])
    with pytest.raises(MediaServiceError) as error:
        check_file(image,hashlib.sha256(image.read_bytes()).hexdigest(),{'api_key':'synthetic-secret','timeout':90},session)
    assert error.value.kind==kind and 'synthetic-secret' not in str(error.value)
    if status==429:assert error.value.retry_after==37
    assert len(session.calls)==1


def configured(lib, enabled=True):
    service=Provenance(lib)
    service.settings.save({'enabled':enabled,'api_key':'synthetic-only','timeout':15})
    return service


def test_auto_detection_is_separate_from_processing_and_backup_restores(scene,tmp_path):
    runtime,lib,p,processing,track,key,settings=scene
    service=configured(lib);processing.run(submit(scene),settings,runner=success_runner)
    GitHubSettings(lib.root).save('github_pat_synthetic_backup_only')
    record=service.records(key)[0];slot=p.detail(track,key)['slots'][0]
    assert record['state']=='queued' and record['version_id']==slot['adopted_version_id']
    assert service.automatic(record['processing_job'])==record['id'] and len(service.records(key))==1
    def failed(*args):raise MediaServiceError('模拟超时','timeout')
    service.run_one(record['id'],Event(),failed)
    assert service.records(key)[0]['state']=='failed'
    assert processing.jobs(track,key)[0]['state']=='succeeded'
    assert p.detail(track,key)['slots'][0]['adopted_version_id']==slot['adopted_version_id']
    retry=service.enqueue(track,key,record['asset_id'],record['version_id'],retry=True)
    service.run_one(retry,Event(),lambda *args:parse_result(response('not_detected','detected','invalid','Camera')))
    saved=service.records(key)[0]
    assert 'SynthID：检出' in summary(saved) and '凭证：无效' in summary(saved)
    archive=tmp_path/'verified.zip';lib.backup(archive);Library.restore(archive,tmp_path/'restored')
    with __import__('zipfile').ZipFile(archive) as zipped:
        assert 'provenance-settings.json' not in zipped.namelist()
        assert 'github-settings.json' not in zipped.namelist()
    restored=Runtime(tmp_path/'restored')
    try:
        restored_service=Provenance(Library(restored))
        assert restored_service.records(key)[0]['result']==saved['result']
        assert not restored_service.settings.path.exists()
    finally:restored.close()


def test_disabled_does_not_upload_or_backfill_old_results(scene):
    _,lib,p,processing,track,key,settings=scene
    processing.run(submit(scene),settings,runner=success_runner)
    assert Provenance(lib).records(key)==[]
    service=configured(lib,False)
    assert service.pending()==[]
    assert service.automatic(processing.jobs(track,key)[0]['id']) is None
    assert service.settings.load()['api_key']=='synthetic-only'
    assert 'synthetic-only' not in service.settings.path.read_text()


def test_old_detection_cannot_attach_to_changed_picture_and_restarts_are_interrupted(scene,tmp_path):
    runtime,lib,p,processing,track,key,settings=scene
    service=configured(lib);processing.run(submit(scene),settings,runner=success_runner)
    record=service.records(key)[0];old_slot=p.detail(track,key)['slots'][0]
    from xhs_assistant.importers import ImageInput
    photo=tmp_path/'new.png';Image.new('RGB',(45,50),'green').save(photo)
    def change_while_running(*args):
        detail=p.detail(track,key)
        p.import_images(track,key,detail['draft']['revision'],[ImageInput(str(photo))],[old_slot['id']])
        return parse_result(response())
    service.run_one(record['id'],Event(),change_while_running)
    slot=p.detail(track,key)['slots'][0]
    assert matching(service.records(key),slot) is None
    assert matching(service.records(key),old_slot)['state']=='completed'
    version=slot['adopted_version_id'];asset=lib.query('SELECT asset_id FROM image_versions WHERE id=?',(version,))[0]['asset_id']
    service.enqueue(track,key,asset,version)
    root=runtime.root;runtime.close();again=Runtime(root)
    try:
        assert Provenance(Library(again)).records(key)[0]['state']=='interrupted'
        assert Provenance(Library(again)).pending()==[]
    finally:again.close()


def test_permission_pauses_queue_and_delete_keeps_integrity(scene):
    _,lib,p,processing,track,key,settings=scene
    service=configured(lib);processing.run(submit(scene),settings,runner=success_runner)
    record=service.records(key)[0]
    def denied(*args):raise MediaServiceError('权限不足','permission')
    pause=service.run_one(record['id'],Event(),denied)
    assert pause['kind']=='permission' and service.records(key)[0]['state']=='failed'
    p.delete_tasks(track,[key])
    assert lib.query('PRAGMA foreign_key_check')==[] and service.records(key)==[]


def test_worker_deadline_cancellation_and_offline_boundary():
    from tests.media_worker_targets import wait_forever
    start=time.monotonic()
    with pytest.raises(MediaServiceError,match='超时'):
        run_network('provenance',{},.15,target=wait_forever)
    assert time.monotonic()-start<4
    cancel=Event();timer=Timer(.15,cancel.set);timer.start()
    try:
        with pytest.raises(MediaServiceError,match='停止'):
            run_network('provenance',{},10,cancel,target=wait_forever)
    finally:timer.join()
    with pytest.raises(MediaServiceError,match='离线'):
        run_network('provenance',{},10)
    assert run_network('probe',{},10)=='ready'


IDENTITY={'known':True,'upstream_version':'0.7.0','commit':BASELINE,'tool_version':'9.0'}
HEAD='a'*40


def update_responses(tag='v0.7.0', head=HEAD, comparison='ahead'):
    responses=[Response({'tag_name':tag,'draft':False,'prerelease':False},headers={'ETag':'release-tag'}),Response({'sha':head})]
    if head!=BASELINE:responses.append(Response({'status':comparison,'ahead_by':2}))
    return responses


def test_updates_distinguish_release_commits_and_cache(tmp_path):
    session=Session(update_responses())
    result=fetch_updates(IDENTITY,session=session)
    assert result['source_new'] and not result['release_new']
    assert all(url.startswith('https://api.github.com/repos/guillaumemeyer/watermarks-remover/') for url,_ in session.calls)
    assert all(kwargs['allow_redirects'] is False for _,kwargs in session.calls)
    store=ComponentUpdates(tmp_path);store.mark_attempt();assert not store.due()
    assert not store.accept(IDENTITY,result) and not store.accept(IDENTITY,result)
    assert '未发现正式新版' in update_text(IDENTITY,result)
    assert '源码参考' in update_text(IDENTITY,result)
    unchanged=Session([Response(None,304),Response(None,304),Response(None,304)])
    cached=fetch_updates(IDENTITY,result,unchanged)
    assert cached['head']==HEAD and unchanged.calls[0][1]['headers']['If-None-Match']=='release-tag'
    new=fetch_updates(IDENTITY,session=Session(update_responses('v0.8.0','b'*40)))
    assert new['release_new'] and new['source_new'] and store.accept(IDENTITY,new)


@pytest.mark.parametrize('tag,new',[('v0.7.0',False),('v0.8.0',True),('v0.6.0',False)])
def test_automatic_release_check_needs_no_head_or_compare(tag,new):
    session=Session(update_responses(tag))
    result=fetch_updates(IDENTITY,session=session,include_source=False)
    assert result['release_new'] is new and result['head'] is None and not result['source_checked']
    assert len(session.calls)==1 and session.calls[0][0].endswith('/releases/latest')
    assert '源码参考' not in update_text(IDENTITY,result)


def test_old_commit_notifications_never_block_new_release_or_create_source_alerts(tmp_path):
    store=ComponentUpdates(tmp_path)
    store.path.write_text(json.dumps({'seen':['commit:'+HEAD]}),encoding='utf-8')
    source=fetch_updates(IDENTITY,session=Session(update_responses()))
    assert not store.accept(IDENTITY,source)
    release=fetch_updates(IDENTITY,session=Session(update_responses('v0.8.0')))
    assert store.accept(IDENTITY,release) and not store.accept(IDENTITY,release)
    source['head']='c'*40
    assert not store.accept(IDENTITY,source)


def test_missing_or_nonfinal_release_cannot_trigger_upgrade(tmp_path):
    store=ComponentUpdates(tmp_path)
    result=fetch_updates(IDENTITY,session=Session([Response({},404)]),include_source=False)
    assert not store.accept(IDENTITY,result) and '未找到上游正式发布' in update_text(IDENTITY,result)
    for field in ('draft','prerelease'):
        release={'tag_name':'v9.0.0','draft':False,'prerelease':False,field:True}
        with pytest.raises(MediaServiceError):
            fetch_updates(IDENTITY,session=Session([Response(release)]),include_source=False)


@pytest.mark.parametrize('case',['identical','diverged','limited','malformed','unknown'])
def test_update_failure_is_not_false_no_updates(case):
    values=update_responses(head=BASELINE) if case=='identical' else update_responses(comparison='diverged')
    if case=='limited':values=[Response({},429)]
    if case=='malformed':values[1]=Response({'sha':'bad'})
    session=Session(values)
    if case=='identical':
        result=fetch_updates(IDENTITY,session=session)
        assert not result['source_new'] and not result['release_new']
    else:
        with pytest.raises(MediaServiceError):fetch_updates({'known':False} if case=='unknown' else IDENTITY,session=session)
        if case=='unknown':assert session.calls==[]


@pytest.mark.parametrize('status,headers,body,kind,delay',[
    (403,{'X-RateLimit-Remaining':'0','X-RateLimit-Reset':'1300'},{'message':'IP synthetic-private'},'rate_limit',300),
    (403,{'Retry-After':'125'},{'message':'You have exceeded a secondary rate limit. synthetic-private'},'rate_limit',125),
    (429,{'Retry-After':'Thu, 01 Jan 1970 00:18:40 GMT'},{},'rate_limit',120),
    (403,{}, {'message':'Access denied. synthetic-private'},'network',0),
    (403,{}, ['synthetic-private'],'network',0),
])
def test_github_errors_distinguish_limits_and_never_expose_server_body(monkeypatch,status,headers,body,kind,delay):
    monkeypatch.setattr('xhs_assistant.component_updates.time.time',lambda:1000)
    session=Session([Response(body,status,headers)])
    with pytest.raises(MediaServiceError) as error:fetch_updates(IDENTITY,session=session)
    assert error.value.kind==kind and error.value.retry_after==delay
    assert 'synthetic-private' not in str(error.value) and '未判定为无更新' in str(error.value)
    assert len(session.calls)==1


def test_github_cooldown_survives_restart_and_keeps_successful_cache(tmp_path,monkeypatch):
    monkeypatch.setattr('xhs_assistant.component_updates.time.time',lambda:1000)
    store=ComponentUpdates(tmp_path)
    result=fetch_updates(IDENTITY,session=Session(update_responses()))
    store.accept(IDENTITY,result)
    store.failure({'kind':'rate_limit','message':'匿名 API 额度已用完','retry_after':300})
    again=ComponentUpdates(tmp_path)
    assert again.cooldown()==300 and not again.due()
    assert again.cached()==result and '可手动重试时间' in again.cooldown_text()
    monkeypatch.setattr('xhs_assistant.component_updates.time.time',lambda:1301)
    assert again.cooldown()==0 and '等待已结束' in again.cooldown_text()
    again.accept(IDENTITY,result)
    assert again.cooldown_text()=='' and again.cached()==result


def test_component_manifest_verifies_selected_files(tmp_path):
    exe=tmp_path/'Tool.exe';exe.write_bytes(b'tool')
    script=tmp_path/'_internal/engine_scripts/ctrlregen_batch.py';script.parent.mkdir(parents=True);script.write_bytes(b'script')
    assert not identify(str(exe))['known']
    manifest={'repository':REPOSITORY,'commit':BASELINE,'upstream_version':'0.7.0','tool_version':'10',
              'files':{'Tool.exe':hashlib.sha256(exe.read_bytes()).hexdigest(),
                       '_internal/engine_scripts/ctrlregen_batch.py':hashlib.sha256(script.read_bytes()).hexdigest()}}
    (tmp_path/'component-manifest.json').write_text(json.dumps(manifest))
    assert identify(str(exe))['known']
    script.write_bytes(b'replaced')
    assert not identify(str(exe))['known']


def test_github_token_encrypted_roundtrip_clear_and_bad_config(tmp_path):
    settings=GitHubSettings(tmp_path);assert settings.load()==''
    settings.save(' github_pat_synthetic_only ')
    assert GitHubSettings(tmp_path).load()=='github_pat_synthetic_only'
    assert 'github_pat_synthetic_only' not in settings.path.read_text()
    settings.save('');assert settings.load()==''
    settings.path.write_text('{bad',encoding='utf-8')
    with pytest.raises(ValueError,match='配置无法读取'):settings.load()
    settings.save('replacement');assert settings.load()=='replacement'


@pytest.mark.parametrize('bad',['one\ntwo','one two','中文','x'*513])
def test_invalid_github_token_never_starts_request(bad):
    session=Session([])
    with pytest.raises(ValueError):fetch_updates(IDENTITY,session=session,token=bad)
    assert session.calls==[]


def test_github_token_is_sent_only_as_header_and_never_cached():
    session=Session(update_responses());token='github_pat_synthetic_only'
    result=fetch_updates(IDENTITY,session=session,token=token)
    assert len(session.calls)==3
    assert all(kwargs['headers']['Authorization']=='Bearer '+token and not kwargs['allow_redirects'] for _,kwargs in session.calls)
    assert token not in json.dumps(result)
    with pytest.raises(MediaServiceError,match='认证 API 请求额度已用完'):
        fetch_updates(IDENTITY,session=Session([Response({},403,{'X-RateLimit-Remaining':'0'})]),token=token)
    denied=Session([Response({'message':token},401)])
    with pytest.raises(MediaServiceError,match='Token 无效') as error:fetch_updates(IDENTITY,session=denied,token=token)
    assert token not in str(error.value) and len(denied.calls)==1


def test_token_change_clears_only_old_anonymous_primary_limit(tmp_path):
    updates=ComponentUpdates(tmp_path)
    for message,cleared in [('匿名 API 请求额度已用完',True),('认证 API 请求额度已用完',False),('API 请求触发限流',False)]:
        updates.failure({'kind':'rate_limit','message':message,'retry_after':300})
        updates.credential_changed('new-synthetic-token')
        assert bool(updates.cooldown()) is not cleared
    updates.credential_changed('');assert updates.cooldown()>0


@pytest.mark.parametrize('stamp',[float('nan'),float('inf'),-1,10**20])
def test_unrepresentable_api_time_is_incomplete(stamp):
    value=response();value['created_at']=stamp
    with pytest.raises(MediaServiceError):parse_result(value)
