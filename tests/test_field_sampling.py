"""Real isolated SQLite eligibility, all sampling paths and transactional guards."""
import json
import sqlite3
import pytest
from tests.test_production import setup
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.material_sampling import MaterialSampling
from xhs_assistant.importers import Candidate
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime


@pytest.mark.parametrize('field', ['title', 'body'])
def test_delete_source_text_is_scoped_to_matching_versions_and_current_task(setup, field):
    lib,p,track,other,product,_=setup
    cw=Copywriting(lib)
    current,second=MaterialSampling(p).create(track,product,'boost',None,2)['keys']
    before=cw.get(track,current)
    source=before['sources'][field]
    note_id=source['note_id']
    values={name:source[name] for name in ('title','body','topics','link')}
    values['link']='另一来源链接'
    duplicate=lib.save_note(track,note_id,source['id'],**values)
    values[field]='另一版本内容'
    latest=lib.save_note(track,note_id,duplicate,**values)
    other_note=lib.list_notes(other)[0]

    with pytest.raises(ValueError,match='已变化'):
        cw.delete_source_text(track,current,before['current']['revision'],field,source['id'],'错误预览')
    assert cw.get(track,current)==before

    count=cw.delete_source_text(track,current,before['current']['revision'],field,source['id'],source[field])
    assert count==2
    versions={v['id']:v for v in lib.note_versions(note_id)}
    assert versions[latest][field]=='另一版本内容'
    for version in (source['id'],duplicate):
        assert versions[version][field]==''
        assert versions[version]['images']==source['images']
    after=cw.get(track,current)
    assert after['current'][field]=='' and after['sources'][field] is None
    assert after['current']['revision']==before['current']['revision']+1
    other_field='body' if field=='title' else 'title'
    assert after['current'][other_field]==before['current'][other_field]
    assert cw.get(track,second)['current'][field]==source[field]
    assert lib.note_versions(other_note['id'])[0][field]==source[field]
    assert cw.independent_preview(track,[field])['values'][field]=='另一版本内容'


@pytest.mark.parametrize('fields', [('title',), ('body',), ('title', 'body')])
def test_library_removes_only_tasks_referencing_the_selected_fields(setup, fields):
    lib,p,track,_,product,_=setup
    title_task,body_task,published,uncertain=MaterialSampling(p).create(track,product,'boost',None,4)['keys']
    source=Copywriting(lib).get(track,title_task)['sources']['title']
    duplicate=lib.save_note(track,source['note_id'],source['id'],source['title'],source['body'],source['topics'],'新链接')
    latest=lib.save_note(track,source['note_id'],duplicate,'新版标题','新版正文',source['topics'],'')

    def split_sources(c):
        c.execute("UPDATE copy_drafts SET sources=json_set(sources,'$.body',?) WHERE draft_id=?",(latest,title_task))
        c.execute("UPDATE copy_drafts SET sources=json_set(sources,'$.title',?) WHERE draft_id=?",(latest,body_task))
        c.executemany('INSERT INTO publication_records VALUES (?,?,?,?,?)',
                      [('published',published,'succeeded','{}','now'), ('uncertain',uncertain,'uncertain','{}','now')])

    lib.db.submit(split_sources).result()
    selected={field:source[field] for field in fields}
    args=track,source['note_id'],source['id'],selected
    plan=lib.preview_source_material_removal(*args)
    expected={key for field,key in [('title',title_task),('body',body_task)] if field in fields}
    assert {task['id'] for task in plan['tasks'] if task['category']=='制作中'}==expected
    assert lib.remove_source_materials(*args,None,confirmed=plan)==(len(expected),False)
    assert {task['id'] for task in p.list_drafts(track)}=={title_task,body_task,published,uncertain}-expected
    assert len(lib.query('SELECT id FROM publication_records'))==2
    versions={item['id']:item for item in lib.note_versions(source['note_id'])}
    for field in ('title','body'):
        assert versions[source['id']][field]==versions[duplicate][field]==('' if field in fields else source[field])
        assert versions[latest][field]!=source[field]


@pytest.mark.parametrize('blocker', ['ai_queue','local_queue','status_changed'])
def test_library_removal_aborts_entire_batch_on_queue_or_status_change(setup, blocker):
    from xhs_assistant.codex_queue import KEY as AI_QUEUE
    from xhs_assistant.local_pipeline_queue import KEY as LOCAL_QUEUE

    lib,p,track,_,product,_=setup
    keys=MaterialSampling(p).create(track,product,'boost',None,2)['keys']
    source=Copywriting(lib).get(track,keys[0])['sources']['title']
    args=track,source['note_id'],source['id'],{'title':source['title']}
    plan=lib.preview_source_material_removal(*args)
    before=lib.note_versions(source['note_id'])
    if blocker=='status_changed':
        lib.db.submit(lambda c:c.execute("INSERT INTO publication_records VALUES ('r',?,'uncertain','{}','now')",
                                          (keys[0],))).result()
        reason='关联任务已变化'
    else:
        lib.db.set(AI_QUEUE if blocker=='ai_queue' else LOCAL_QUEUE,
                   json.dumps({'items':[{'draft':keys[0],'state':'queued'}]}))
        reason='排队或处理中'
    with pytest.raises(ValueError,match=reason):
        lib.remove_source_materials(*args,None,confirmed=plan)
    assert lib.note_versions(source['note_id'])==before
    assert {task['id'] for task in p.list_drafts(track)}==set(keys)


@pytest.mark.parametrize('fields',[('title',),('body',),('title','body')])
def test_same_source_blanks_cancel_adopt_and_restore(setup,fields):
    lib,p,track,other,product,_=setup;svc=MaterialSampling(p);cw=Copywriting(lib)
    key=svc.create(track,product,'boost',None,1)['keys'][0]
    before=cw.get(track,key);note=lib.list_notes(track)[0];original=lib.note_versions(note['id'])
    for field in fields:lib.set_sampling_enabled(track,note['id'],field,False)
    assert cw.get(track,key)==before and lib.note_versions(note['id'])==original
    candidate=svc.candidate(track,key,'same')
    assert cw.get(track,key)==before  # cancel has no side effect
    for field in fields:
        assert candidate['values'][field]=='' and candidate['sources'][field] is None
        assert '留空' in ''.join(candidate['hints'])
        with pytest.raises(ValueError):svc.candidate(track,key,field)
        with pytest.raises(ValueError):cw.independent_preview(track,[field])
        with pytest.raises(ValueError):cw.random_preview(track,[field])
    assert svc.candidate(track,key,'images')['values']['images']
    svc.adopt(track,key,candidate)
    row=cw.get(track,key)['current']
    for field in fields:assert row[field]=='' and json.loads(row['sources'])[field] is None
    new=svc.create(track,product,'boost',None,1)['keys'][0]
    for field in fields:assert cw.get(track,new)['current'][field]==''
    for field in fields:lib.set_sampling_enabled(track,note['id'],field,True)
    assert svc.candidate(track,key,'same')['values']['title']==original[0]['title']
    assert lib.note_versions(note['id'])==original


def test_mixed_separate_pools_and_legacy_paths(setup):
    lib,p,track,other,product,photos=setup;svc=MaterialSampling(p);cw=Copywriting(lib)
    for i in range(2,5):
        lib.import_items(track,[Candidate('note',f'n{i}',f'标题{i}',f'正文{i}',images=photos,
                                        source_key=f'n{i}',fingerprint='v1')])
    notes=lib.list_notes(track);allowed_title=notes[0]['id'];allowed_body=notes[1]['id']
    for note in notes:
        if note['id']!=allowed_title:lib.set_sampling_enabled(track,note['id'],'title',False)
        if note['id']!=allowed_body:lib.set_sampling_enabled(track,note['id'],'body',False)
    for _ in range(5):
        for candidate in (svc.sample(track,'mixed',1),cw.independent_preview(track,['title','body'])):
            for field,note_id in [('title',allowed_title),('body',allowed_body)]:
                assert lib.note_versions(note_id)[0]['id']==candidate['sources'][field]
    legacy=p.preview(track,product,'boost',None,1)
    from xhs_assistant.production_ui import PlanPreview
    from test_production_ui import APP
    dialog=PlanPreview(None,legacy)
    try:
        ref=dialog.refs[dialog.entry()['source_version_id']]
        for field in ('title','body'):
            if not ref['sampling'][field]['enabled']:
                assert dialog.entry()['values'][field]=='' and dialog.entry()['sources'][field] is None
        p.create_plan(legacy)
    finally:dialog.deleteLater();APP.processEvents()


@pytest.mark.parametrize('path',['material','copy','creation','legacy'])
def test_eligibility_changed_then_restored_invalidates_candidate_atomically(setup,path):
    lib,p,track,other,product,_=setup;svc=MaterialSampling(p);cw=Copywriting(lib)
    key=svc.create(track,product,'boost',None,1)['keys'][0];note=lib.list_notes(track)[0]
    if path=='material':candidate=svc.candidate(track,key,'same')
    elif path=='copy':candidate=cw.independent_preview(track,['title'])
    else:
        candidate=p.preview(track,product,'boost',None,2)
        if path=='creation':
            from xhs_assistant.production_ui import PlanPreview
            dialog=PlanPreview(None,candidate);dialog.deleteLater()
    before=(p.detail(track,key),cw.get(track,key),len(p.list_drafts(track)))
    lib.set_sampling_enabled(track,note['id'],'title',False)
    lib.set_sampling_enabled(track,note['id'],'title',True)
    with pytest.raises(ValueError,match='资格'):
        if path=='material':svc.adopt(track,key,candidate)
        elif path=='copy':cw.adopt_reference(track,key,before[1]['current']['revision'],candidate)
        else:p.create_plan(candidate)
    assert before==(p.detail(track,key),cw.get(track,key),len(p.list_drafts(track)))


def test_persistence_new_versions_import_restore_backup_and_migration(setup,tmp_path):
    lib,p,track,other,product,photos=setup;note=lib.list_notes(track)[0];key=note['id']
    original=lib.note_versions(key)[0];lib.set_sampling_enabled(track,key,'body',False)
    with pytest.raises(ValueError,match='赛道'):lib.set_sampling_enabled(other,key,'title',False)
    with pytest.raises(ValueError):lib.set_sampling_enabled(track,key,'topics',False)
    lib.save_note(track,key,original['id'],'编辑标题','编辑正文','','')
    lib.import_items(track,[Candidate('note','n1','重新导入','重新导入正文',images=photos,source_key='n1',fingerprint='v2')])
    current=lib.note_versions(key)[0]
    lib.save_note(track,key,current['id'],*(original[f] for f in ('title','body','topics','link')))
    assert not lib.sampling_state(track,key)['body']['enabled']
    draft=MaterialSampling(p).create(track,product,'boost',None,1)['keys'][0]
    assert Copywriting(lib).get(track,draft)['current']['body']==''
    archive=tmp_path/'backup.zip';lib.backup(archive);target=tmp_path/'restored'
    Library.restore(archive,target)
    for _ in range(2):
        r=Runtime(target)
        try:
            restored=Library(r)
            assert restored.sampling_state(track,key)==lib.sampling_state(track,key)
            assert restored.note_versions(key)==lib.note_versions(key)
            assert Copywriting(restored).get(track,draft)['current']==Copywriting(lib).get(track,draft)['current']
        finally:r.close()
    # An actual v18 schema, with migration backup and default eligibility.
    database=target/'xhs.sqlite3'
    with sqlite3.connect(database) as c:
        c.execute('DROP TABLE note_field_sampling');c.execute('PRAGMA user_version=18')
    r=Runtime(target)
    try:
        from xhs_assistant.schema import VERSION
        assert r.db.health().result()['schema_version']==VERSION
        assert all(s['enabled'] for s in Library(r).sampling_state(track,key).values())
        assert list((target/'backups').glob(f'before-v{VERSION}-*.sqlite3'))
    finally:r.close()


def test_eligibility_save_failure_rolls_back_state_and_revision(setup):
    lib,_,track,_,_,_=setup;note=lib.list_notes(track)[0]['id']
    before=lib.sampling_state(track,note)
    lib.db.submit(lambda c:c.execute('''CREATE TRIGGER reject_sampling_log BEFORE INSERT ON operation_events
        WHEN NEW.stage='随机池管理' BEGIN SELECT RAISE(ABORT,'synthetic failure'); END''')).result()
    with pytest.raises(sqlite3.IntegrityError,match='synthetic failure'):
        lib.set_sampling_enabled(track,note,'title',False)
    assert lib.sampling_state(track,note)==before
    lib.db.submit(lambda c:c.execute('DROP TRIGGER reject_sampling_log')).result()
    assert not lib.set_sampling_enabled(track,note,'title',False)['title']['enabled']
