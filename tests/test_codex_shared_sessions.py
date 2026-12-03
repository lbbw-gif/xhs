import json
from uuid import uuid5,NAMESPACE_URL
import pytest

from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_runtime import CodexRuntime,settings
from xhs_assistant.codex_sessions import KEY
from xhs_assistant.storage import Runtime
from xhs_assistant.library import Library
from test_codex_formal import sample,fake,wait


def adapter(tmp_path):
    base,generated=fake(tmp_path);commands=[]
    def invoke(args,d,p,s):
        commands.append(args)
        return base(args,d,p,s or str(uuid5(NAMESPACE_URL,p['batch_id'])))
    return invoke,generated,commands


def task(lib,t,number):
    jobs=CodexJobs(lib)
    product=lib.query('SELECT id FROM products WHERE track_id=? LIMIT 1',(t,))[0]['id']
    if number%2:
        # Different products in one shared session, preserving a valid reference image.
        from xhs_assistant.importers import ImageInput
        source=jobs.production.detail(t,lib.query('SELECT id FROM drafts LIMIT 1')[0]['id'])['slots'][0]['path']
        product=lib.save_product(t,'other-'+str(number),name='商品'+str(number),images=[ImageInput(str(source))])
    key=jobs.production.create_plan(jobs.production.preview(t,product,'boost',None,1))[0]
    return key,jobs.prepare(t,key,settings(lib))


def test_five_drafts_share_one_sixth_rotates_revisit_reprepare_restart_and_images(sample,tmp_path):
    runtime,lib,t,_=sample;jobs=CodexJobs(lib);override,generated,commands=adapter(tmp_path)
    runner=CodexRuntime(lib,command_override=override,generated_root=generated);batches=[]
    for n in range(6):
        key,batch=task(lib,t,n);batches.append((key,batch['id']))
        runner.start(batch['id'],'copy');wait(runner)
        assert jobs.rounds(batch['id'])[-1]['state']=='succeeded'
        jobs.adopt_copy(batch['id'],jobs.copies(batch['id'])[0]['id'])
        slot=jobs.production.detail(t,key)['slots'][0]['id']
        runner.start(batch['id'],'image',slot=slot);wait(runner)
        assert jobs.rounds(batch['id'])[-1]['state']=='succeeded'
        # A shared session's older image files must never be imported for this task.
        assert jobs.images(batch['id'])[0]['round_id']==jobs.rounds(batch['id'])[-1]['id']
        assert len(jobs.images(batch['id']))==1
    sessions=[jobs.batch(b)['session_id'] for _,b in batches]
    assert len(set(sessions[:5]))==1 and sessions[5]!=sessions[0]
    assert all('resume' in args for args in commands[1:10])
    assert 'resume' not in commands[0] and 'resume' not in commands[10]
    state=json.loads(lib.db.get(KEY));assert [len(g['drafts']) for g in state['groups']]==[5,1]
    first=batches[0][1];runner.start(first,'copy',feedback='改开头');wait(runner)
    assert jobs.batch(first)['session_id']==sessions[0]
    fresh=jobs.prepare(t,batches[0][0],settings(lib));runner.start(fresh['id'],'copy');wait(runner)
    assert jobs.batch(fresh['id'])['session_id']==sessions[0] and jobs.shared_session(fresh['id'])['count']==5
    # First seed contains common policies; every copy round explicitly repeats current copy/topic rules.
    a=jobs.directory(first)/'rounds/0001-copy';b=jobs.directory(batches[1][1])/'rounds/0001-copy'
    assert json.loads((a/'launch.json').read_text(encoding='utf-8'))['shared_session']['include_rules']
    assert not json.loads((b/'launch.json').read_text(encoding='utf-8'))['shared_session']['include_rules']
    assert '共用字段改写要求' not in (a/'prompt.txt').read_text(encoding='utf-8')
    assert '不同 batch_id 是独立任务' in (b/'prompt.txt').read_text(encoding='utf-8')
    assert '统一文案改写规则' in (b/'prompt.txt').read_text(encoding='utf-8')
    assert '统一话题适配规则' in (b/'prompt.txt').read_text(encoding='utf-8')
    assert '统一文案改写规则' in (jobs.directory(first)/'rounds/0003-copy'/'prompt.txt').read_text(encoding='utf-8')
    runner.shutdown();root=runtime.root;runtime.close()
    reopened=Runtime(root)
    try:
        again=Library(reopened);jobs=CodexJobs(again);key,batch=task(again,t,7)
        runner=CodexRuntime(again,command_override=override,generated_root=generated);runner.start(batch['id'],'copy');wait(runner)
        assert jobs.batch(batch['id'])['session_id']==sessions[5]
        assert jobs.shared_session(batch['id'])['position']==2
    finally:reopened.close()


def test_legacy_session_is_not_reassigned_or_added_to_new_groups(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib))
    legacy='11111111-1111-4111-8111-111111111111'
    lib.db.submit(lambda c:c.execute('UPDATE codex_batches SET session_id=? WHERE id=?',(legacy,batch['id']))).result()
    override,generated,_=adapter(tmp_path);runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'copy');wait(runner)
    assert jobs.batch(batch['id'])['session_id']==legacy and jobs.shared_session(batch['id'])['legacy']
    assert not lib.db.get(KEY)


def test_profile_change_and_busy_round_cannot_silently_rebind_or_consume_a_slot(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));config=settings(lib)
    record=jobs.start_round(batch['id'],'copy',session_config=config)
    before=lib.db.get(KEY);key2,batch2=task(lib,t,2)
    with pytest.raises(ValueError,match='已有 Codex'):jobs.start_round(batch2['id'],'copy',session_config=config)
    assert lib.db.get(KEY)==before
    jobs.set_session(record['id'],'11111111-1111-4111-8111-111111111111')
    jobs.finish_round(record['id'],error='模拟停止')
    with pytest.raises(ValueError,match='共用改写要求已变化'):
        jobs.start_round(batch['id'],'copy',session_config={**config,'model':'other'})
    assert jobs.batch(batch['id'])['session_id']=='11111111-1111-4111-8111-111111111111'


@pytest.mark.parametrize('rule', ['_PERSON', '_CAMERA', '_BACKGROUND', '_IMAGE_ROUND_FLOW'])
def test_image_creative_rule_changes_session_profile(monkeypatch, rule):
    from xhs_assistant import codex_runtime, content_policies
    from xhs_assistant.codex_sessions import profile

    config = dict(model='test', effort='low')
    before = profile({'kind': 'copy'}, config)
    assert before == profile({'kind': 'image', 'image_creative': {'person': 'new'}}, config)

    if rule == '_IMAGE_ROUND_FLOW':
        monkeypatch.setattr(codex_runtime, rule, codex_runtime._IMAGE_ROUND_FLOW + '规则更新')
    else:
        rules = getattr(content_policies, rule)
        key = next(iter(rules))
        monkeypatch.setattr(content_policies, rule, {**rules, key: rules[key] + '规则更新'})
    assert profile({'kind': 'copy'}, config) != before
