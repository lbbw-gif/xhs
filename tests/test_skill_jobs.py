import json
import importlib.util
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import pytest
from PIL import Image
from xhs_assistant.skill_jobs import SkillJobs, safe_path
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.library import Library, sha
from xhs_assistant.production import Production
from xhs_assistant.importers import ImageInput, Candidate
from xhs_assistant.image_processing import ImageProcessing


@pytest.fixture
def env(tmp_path):
    runtime=Runtime(tmp_path/'data'); lib=Library(runtime)
    photo=tmp_path/'reference.png';Image.new('RGB',(40,60),'red').save(photo)
    track=lib.save_track('耳饰');product=lib.save_product(track,'one',name='商品',images=[ImageInput(str(photo))])
    lib.import_items(track,[Candidate('note','one','标题','正文',images=[ImageInput(str(photo))]*2,source_key='one',fingerprint='one')])
    production=Production(lib); drafts=production.create_plan(production.preview(track,product,'spread',5,2))
    service=SkillJobs(lib)
    yield service,track,drafts,tmp_path
    runtime.close()


def result(service,batch):
    directory=service.directory(batch);request=json.loads(batch['request']);items=[]
    for target in request['targets']:
        path=directory/'output'/(target['slot_id']+'-1.png');Image.new('RGB',(50,70),'blue').save(path)
        a={'attempt':1,'status':'ready','output':path.relative_to(directory).as_posix(), 'sha256':sha(path),
           'width':50,'height':70,'format':'PNG','issues':[],'tool':'offline-test-fixture','model':None,'created_at':'2026-10-01T00:00:00+00:00'}
        items.append({'slot_id':target['slot_id'],'status':'ready','attempts':[a]})
    value={'protocol_version':1,'batch_id':batch['id'],'draft_id':batch['draft_id'],'request_sha256':batch['request_sha'],
           'state':'awaiting_review','message':'离线合成夹具','updated_at':'2026-10-01T00:00:00+00:00','executor_id':'test-owner','items':items}
    write_json(directory/'result.json',value);return value


def test_independent_reverse_restart_idempotent_adoption_and_backup(env):
    s,t,ds,tmp=env;first=s.prepare(t,ds[0],{});second=s.prepare(t,ds[1],{})
    result(s,second);result(s,first)
    snapshot=s.scan();assert not snapshot['errors'] and len(snapshot['batches'])==2
    s=SkillJobs(s.library);assert len(s.attempts(first['id']))==2
    selected=[(a['slot_id'],a['attempt']) for a in s.attempts(first['id'])]
    s.adopt(first['id'],selected[:1]);s.adopt(first['id'],selected[1:])
    count=len(s.library.query('SELECT * FROM image_versions'));s.adopt(first['id'],selected)
    assert len(s.library.query('SELECT * FROM image_versions'))==count
    archive=tmp/'backup.zip';s.library.backup(archive);Library.restore(archive,tmp/'restored')
    assert sha(tmp/'restored/skill-jobs'/first['id']/'request.json')==first['request_sha']
    runtime=Runtime(tmp/'restored')
    try:
        restored=SkillJobs(Library(runtime));assert len(restored.attempts(first['id']))==2
        assert all(Path(p).is_relative_to(runtime.root) for p in restored.preferences(first['product_id'])['product_paths'])
        assert not restored.scan()['errors']
    finally:runtime.close()
    assert s.production.detail(t,ds[1])['draft']['revision']==second['expected_revision']


@pytest.mark.parametrize('kind',['identity','traversal','absolute','duplicate','unknown','hash','dimensions','mutated','removed','half','simulated','executor'])
def test_reject_bad_results_without_erasing_received(env,kind):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});v=result(s,b);s.receive(b['id']);before=s.attempts(b['id'])
    a=v['items'][0]['attempts'][0]
    if kind=='identity':v['draft_id']='wrong'
    elif kind=='traversal':a['output']='output/../../outside.png'
    elif kind=='absolute':a['output']='C:/outside.png'
    elif kind=='duplicate':v['items'][1]['slot_id']=v['items'][0]['slot_id']
    elif kind=='unknown':v['items'][0]['slot_id']='unknown'
    elif kind=='hash':a['sha256']='0'*64
    elif kind=='dimensions':a['width']=123
    elif kind=='mutated':a['issues']=['changed']
    elif kind=='removed':v['items'][0]['attempts']=[]
    elif kind=='simulated':v['simulated']=True
    elif kind=='executor':del v['executor_id']
    path=s.directory(b)/'result.json';write_json(path,v)
    if kind=='half':path.write_text('{',encoding='utf-8')
    assert b['id'] in s.scan()['errors'];assert s.attempts(b['id'])==before


@pytest.mark.parametrize('kind',['reorder','remove','replace','copy','product'])
def test_conflicts_preserve_candidate_and_current_images(env,kind):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});result(s,b);s.receive(b['id'])
    d=s.production.detail(t,ds[0]);slot=d['slots'][0]
    if kind=='reorder':s.production.reorder(t,ds[0],d['draft']['revision'],[x['id'] for x in reversed(d['slots'])])
    elif kind=='remove':s.production.set_active(t,ds[0],d['draft']['revision'],slot['id'],False)
    elif kind=='replace':s.production.import_images(t,ds[0],d['draft']['revision'],[ImageInput(str(tmp/'reference.png'))],[slot['id']])
    elif kind=='copy':s.db.submit(lambda c:c.execute('UPDATE copy_drafts SET revision=revision+1 WHERE draft_id=?',(ds[0],))).result()
    elif kind=='product':s.db.submit(lambda c:c.execute("UPDATE products SET name='新商品名' WHERE id=?",(b['product_id'],))).result()
    elif kind=='new_batch':s.prepare(t,ds[0],{})
    before=s.production.detail(t,ds[0])
    with pytest.raises(ValueError):s.adopt(b['id'],[(slot['id'],1)])
    assert s.production.detail(t,ds[0])==before
    assert len(s.attempts(b['id']))==2


def test_processing_uses_ai_asset_retry_and_partial_adoption(env):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});result(s,b);s.receive(b['id']);pairs=[(a['slot_id'],1) for a in s.attempts(b['id'])]
    s.adopt(b['id'],pairs[:1]);exe=tmp/'cleaner.exe';exe.write_bytes(b'fake')
    settings={'executable':str(exe),'intensity':.1,'steps':50,'seed':12345}
    jobs=s.queue_processing(b['id'],pairs[:1],settings)
    version=s.attempts(b['id'])[0]['adopted_version']
    assert jobs[0]['input_version']==version and jobs[0]['parameters']['original_version']==version
    assert jobs[0]['input_asset']!=s.production.detail(t,ds[0])['slots'][0]['source_asset_id']
    assert s.queue_processing(b['id'],pairs[:1],settings)==[]
    processor=ImageProcessing(s.library)
    processor._state(jobs[0]['id'],'failed','故障')
    retry=s.queue_processing(b['id'],pairs[:1],settings);assert retry[0]['input_asset']==jobs[0]['input_asset']
    output=tmp/'processed.png';Image.new('RGB',(50,70),'green').save(output)
    processor._complete(retry[0]['id'],output,[])
    assert s.queue_processing(b['id'],pairs[:1],settings)==[]
    s.adopt(b['id'],pairs[1:]);assert len(s.library.query("SELECT * FROM image_versions WHERE origin='Skill AI 成品'"))==2


def test_parallel_receive_adopt_no_duplicates(env):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});result(s,b)
    with ThreadPoolExecutor(2) as pool:list(pool.map(lambda _:s.receive(b['id']),range(2)))
    pairs=[(a['slot_id'],1) for a in s.attempts(b['id'])]
    with ThreadPoolExecutor(2) as pool:list(pool.map(lambda _:s.adopt(b['id'],pairs),range(2)))
    assert len(s.library.query('SELECT * FROM image_versions'))==2


def test_lock_exclusive_independent_and_recovery(env):
    spec=importlib.util.spec_from_file_location('batch_lock',Path('skills/xhs-app-image-assistant/scripts/batch_lock.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    s,t,ds,tmp=env;a=s.prepare(t,ds[0],{});b=s.prepare(t,ds[1],{})
    module.execute('acquire',s.directory(a),'owner-a');module.execute('acquire',s.directory(b),'owner-b')
    with pytest.raises(FileExistsError):module.execute('acquire',s.directory(a),'owner-c')
    with pytest.raises(ValueError):module.execute('release',s.directory(a),'owner-c')
    with pytest.raises(ValueError):module.execute('recover',s.directory(a),'owner-a')
    module.execute('recover',s.directory(a),'owner-a',confirmed_stopped=True)
    module.execute('acquire',s.directory(a),'owner-c')
    value=result(s,a);candidate=tmp/'candidate.json';write_json(candidate,value)
    module.execute('publish',s.directory(a),'owner-c',candidate=candidate)
    assert json.loads((s.directory(a)/'result.json').read_text(encoding='utf-8'))['executor_id']=='owner-c'
    module.execute('release',s.directory(a),'owner-c')


def test_new_attempt_explicitly_adopted_old_version_retained(env):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});v=result(s,b);s.receive(b['id']);slot=v['items'][0]['slot_id']
    s.adopt(b['id'],[(slot,1)]);a=dict(v['items'][0]['attempts'][0]);a['attempt']=2
    new=s.directory(b)/'output'/'redo.png';Image.new('RGB',(50,70),'yellow').save(new)
    a.update(output='output/redo.png',sha256=sha(new));v['items'][0]['attempts'].append(a)
    write_json(s.directory(b)/'result.json',v);s.receive(b['id']);s.adopt(b['id'],[(slot,2)])
    assert len(s.library.query('SELECT * FROM image_versions WHERE slot_id=?',(slot,)))==2


def test_adoption_transaction_rolls_back_every_slot(env,monkeypatch):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{});result(s,b);s.receive(b['id'])
    pairs=[(a['slot_id'],1) for a in s.attempts(b['id'])];original=s.production._slot;calls=[]
    def fail_second(*args):
        calls.append(1)
        if len(calls)==2:raise ValueError('事务故障注入')
        return original(*args)
    monkeypatch.setattr(s.production,'_slot',fail_second)
    with pytest.raises(ValueError,match='故障'):s.adopt(b['id'],pairs)
    assert not s.library.query('SELECT * FROM image_versions')
    assert not any(a['adopted_version'] for a in s.attempts(b['id']))
    assert s.batch(b['id'])['expected_revision']==b['expected_revision']


def test_schema_13_upgrade_backup_preserves_drafts(tmp_path):
    import sqlite3
    runtime=Runtime(tmp_path/'data');lib=Library(runtime);track=lib.save_track('迁移前赛道');runtime.close()
    with sqlite3.connect(tmp_path/'data/xhs.sqlite3') as c:
        for table in ('skill_attempts','skill_batches','skill_preferences'):c.execute('DROP TABLE '+table)
        c.execute('PRAGMA user_version=13')
    runtime=Runtime(tmp_path/'data')
    try:
        lib=Library(runtime);assert lib.query('SELECT id FROM tracks')[0]['id']==track
        from xhs_assistant.storage import SCHEMA_VERSION
        assert list((runtime.root/'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))
        assert lib.query('PRAGMA user_version')[0]['user_version']==SCHEMA_VERSION
        assert SkillJobs(lib).batches()==[]
    finally:runtime.close()


def test_backup_refuses_executing_skill_without_partial_archive(env):
    s,t,ds,tmp=env;b=s.prepare(t,ds[0],{})
    (s.directory(b)/'execution.lock').write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='执行锁'):s.library.backup(tmp/'busy.zip')
    assert not (tmp/'busy.zip').exists()
    assert not list((s.library.root/'cache').glob('backup-*'))


def test_older_batch_with_results_can_be_adopted_when_new_batch_is_empty(env):
    s,t,ds,tmp=env
    old=s.prepare(t,ds[0],{});result(s,old);s.receive(old['id'])
    new=s.prepare(t,ds[0],{})
    pairs=[(a['slot_id'],a['attempt']) for a in s.attempts(old['id'])]
    assert not s.attempts(new['id'])
    s.adopt(old['id'],pairs)
    assert all(x['adopted_version_id'] for x in s.production.detail(t,ds[0])['slots'])
    assert all(a['adopted_version'] for a in s.attempts(old['id']))
    assert len(s.batches(ds[0]))==2
