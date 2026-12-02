import sqlite3
from uuid import uuid4

import pytest
from test_image_processing import scene, submit, success_runner
from xhs_assistant.publication_state import PublicationState as BrowserFill
from xhs_assistant.library import Library, encode, now
from xhs_assistant.publication import Publication
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.publication_plans import PublicationPlans, validate_integrity
from xhs_assistant.review import Review
from xhs_assistant.storage import Runtime


ACCOUNT = dict(base_url='http://127.0.0.1:54345', profile_id='synthetic-window-1',
               sequence=1, identity_mode='window', simulation=True)


def ready(scene, count=1):
    runtime, lib, production, processor, track, first, settings = scene
    product = production.detail(track, first)['draft']['product_id']
    keys = [first]
    for _ in range(count-1):
        keys.extend(production.create_plan(production.preview(track, product, 'boost', None, 1)))
    for key in keys:
        item = (runtime, lib, production, processor, track, key, settings)
        processor.run(submit(item), settings, runner=success_runner)
        review = Review(lib)
        review.approve(track, key, review.preview(track, key)['snapshot'])
    lib.bind_track_browsers(track, [1, 2, 3, 4])
    return PublicationPlans(lib), keys


def save(scene, count=1):
    service, keys = ready(scene, count)
    key = service.save(service.preview(scene[4], keys, {1: count}, 5, 10), simulation=True)
    return service, key, keys


def test_allocation_shortage_surplus_and_roundtrip(scene):
    service, keys = ready(scene, 12); track = scene[4]
    preview = service.preview(track, keys, {1:3,2:3,3:3,4:3}, 5, 10)
    assert [i['sequence'] for i in preview['items']] == [1,2,3,4]*3
    short = service.preview(track, keys[:10], {1:3,2:3,3:3,4:3}, 5, 10)
    assert short['shortage']==2 and short['suggested_quantities']=={1:3,2:3,3:2,4:2}
    with pytest.raises(ValueError, match='篇数不一致'):service.save(short)
    extra = service.preview(track, keys, {1:2,2:2,3:2,4:2}, 5, 10)
    assert extra['surplus']==4
    extra_plan=service.save(extra)
    assert len(service.get(track,extra_plan)["items"])==8
    assert {r["draft_id"] for r in scene[1].query("SELECT draft_id FROM publication_reservations")}==set(keys[:8])
    service.cancel(track,extra_plan,1)
    plan = service.save(preview)
    assert len(service.get(track, plan)['items'])==12
    scene[1].db.submit(validate_integrity).result()


def test_edit_cancel_version_and_old_entry_guards(scene):
    service, plan, keys = save(scene, 2); _,lib,_,_,track,_,_=scene
    data=service.get(track,plan); items=data['items']
    with pytest.raises(ValueError,match='占用'):PublicationPlan(lib).remove(track,keys)
    with pytest.raises(ValueError,match='占用'):BrowserFill(lib).prepare(track,keys[0],ACCOUNT)
    with pytest.raises(ValueError,match='已变化'):service.edit_items(track,plan,0,[])
    service.edit_items(track,plan,1,[(items[1]['id'],2)])
    assert service.get(track,plan)['items'][0]['sequence']==2
    assert lib.query('SELECT draft_id FROM publication_reservations')==[{'draft_id':keys[1]}]
    lib.db.submit(validate_integrity).result()
    service.cancel(track,plan,2)
    assert not lib.query('SELECT * FROM publication_reservations')
    PublicationPlan(lib).remove(track,keys)


def test_confirmed_source_delete_detaches_idle_plan_atomically(scene):
    service, plan, keys = save(scene, 2)
    lib, track = scene[1], scene[4]
    note, = lib.list_notes(track)
    linked = [item['id'] for item in lib.linked_note_tasks([note['id']])]
    assert set(linked) == set(keys)
    with pytest.raises(ValueError, match='关联任务已变化'):
        lib.delete_notes(track,[note['id']],confirmed_tasks=linked[:1])
    assert len(service.get(track,plan)['items'])==2
    assert lib.delete_notes(track,[note['id']],confirmed_tasks=linked)==1
    assert not service.list(track)
    assert not lib.query('SELECT * FROM publication_reservations')
    assert not lib.query('SELECT * FROM drafts')
    assert lib.query('PRAGMA foreign_key_check')==[]


@pytest.mark.parametrize('started', [False, True])
def test_remove_last_pending_item_releases_started_plan_only(scene, started):
    from threading import Event
    from xhs_assistant.publication_simulation import SimulatedPublisher
    from xhs_assistant.workbench_publication import WorkbenchPublication

    service, plan, keys = save(scene, 2)
    lib, production, track = scene[1], scene[2], scene[4]
    first, pending = service.get(track, plan)['items']
    if started:
        attempt = service.prepare_simulated_item(track, plan, 1, first['id'], ACCOUNT)
        WorkbenchPublication(lib).run(attempt, SimulatedPublisher(ACCOUNT, 'normal'), Event())
        service.reconcile(track, plan)
        assert service.get(track, plan)['state'] == 'paused'

    lib.db.submit(lambda c: production.delete_task_records(
        c, track, [pending['draft_id']], source_cascade=True)).result()

    remaining = service.get(track, plan)
    assert remaining['state'] == ('completed' if started else 'ready')
    assert [item['id'] for item in remaining['items']] == [first['id']]
    assert remaining['windows'][0]['quantity'] == 1
    reservations = lib.query('SELECT draft_id FROM publication_reservations')
    assert reservations == ([] if started else [{'draft_id': first['draft_id']}])
    lib.db.submit(validate_integrity).result()


def test_explicit_shortage_reduction_keeps_empty_windows(scene):
    service,keys=ready(scene,2);track=scene[4]
    short=service.preview(track,keys,{1:1,2:1,3:1,4:1},0,0)
    assert short['suggested_quantities']=={1:1,2:1,3:0,4:0}
    reduced=service.preview(track,keys,short['suggested_quantities'],0,0)
    plan=service.save(reduced)
    assert [w['quantity'] for w in service.get(track,plan)['windows']]==[1,1,0,0]
    with pytest.raises(ValueError):service.preview(track,keys,{1:0},0,0)
    scene[1].db.submit(validate_integrity).result()


def test_stale_preview_cross_track_and_conflicts(scene):
    service,keys=ready(scene);lib=scene[1];track=scene[4]
    preview=service.preview(track,keys,{1:1},0,0)
    other=lib.save_track('另一赛道')
    with pytest.raises(ValueError,match='其他赛道'):lib.bind_track_browsers(other,[1])
    lib.db.submit(lambda c:c.execute('INSERT INTO track_browser_bindings VALUES (?,1)',(other,))).result()
    assert len(lib.track_browser_conflicts())==2
    with pytest.raises(ValueError,match='归属冲突'):service.save(preview)
    lib.bind_track_browsers(other,[])
    with pytest.raises(ValueError):service.preview(other,keys,{1:1},0,0)
    lib.db.submit(lambda c:c.execute('UPDATE reviews SET valid=0 WHERE draft_id=?',(keys[0],))).result()
    with pytest.raises(ValueError,match='尚未确认'):service.save(preview)
    assert not lib.query('SELECT * FROM publication_plans')


def test_single_plan_and_sql_reservation_guard(scene):
    service,plan,keys=save(scene);lib=scene[1]
    assert service.candidates(scene[4])[0]['eligible'] is False
    with pytest.raises(sqlite3.IntegrityError):
        lib.db.submit(lambda c:c.execute('INSERT INTO publication_reservations SELECT * FROM publication_reservations')).result()
    with pytest.raises(ValueError):service.preview(scene[4],keys,{1:1},0,0)
    assert len(service.list(scene[4]))==1


def test_simulated_prepare_atomic_target_lock_and_no_real(scene):
    service,plan,keys=save(scene,2);lib=scene[1];track=scene[4];items=service.get(track,plan)['items']
    for account in ({**ACCOUNT,'simulation':False},{**ACCOUNT,'sequence':2}):
        with pytest.raises(ValueError):service.prepare_simulated_item(track,plan,1,items[0]['id'],account)
    assert not lib.query('SELECT * FROM publication_draft_targets')
    assert not lib.query('SELECT * FROM publication_execution_owner')
    attempt=service.prepare_simulated_item(track,plan,1,items[0]['id'],ACCOUNT)
    with pytest.raises(ValueError):service.edit_items(track,plan,2,[])
    with pytest.raises(ValueError):service.cancel(track,plan,2)
    with pytest.raises(ValueError):lib.bind_track_browsers(track,[1])
    BrowserFill(lib).update(attempt['id'],'failed','模拟失败')
    service.reconcile(track,plan)
    paused=service.get(track,plan);assert paused['state']=='paused'
    revision=paused['revision'];service.reconcile(track,plan)
    assert service.get(track,plan)['revision']==revision
    with pytest.raises(ValueError,match='环境 ID'):service.prepare_simulated_item(track,plan,revision,items[1]['id'],{**ACCOUNT,'profile_id':'changed'})
    service.cancel(track,plan,revision)
    with pytest.raises(ValueError,match='固定'):service.preview(track,[keys[0]],{2:1},0,0)
    with pytest.raises(ValueError,match='固定'):BrowserFill(lib).prepare(track,keys[0],{**ACCOUNT,'profile_id':'changed'})
    lib.db.submit(validate_integrity).result()


@pytest.mark.parametrize('receipt',[None,'uncertain','succeeded'])
def test_restart_reconciles_receipts_without_reexecution(scene,receipt):
    service,plan,keys=save(scene,2);runtime,lib,_,_,track,_,_=scene
    item=service.get(track,plan)['items'][0]
    attempt=service.prepare_simulated_item(track,plan,1,item['id'],ACCOUNT)
    if receipt:
        lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',
            (attempt['id'],keys[0],receipt,encode({'phase':'submit_intent','simulation':True}),now()))).result()
    root=runtime.root;runtime.close();again=Runtime(root)
    try:
        reopened=Library(again);plans=PublicationPlans(reopened);data=plans.get(track,plan)
        assert data['state']=='paused'
        assert data['items'][0]['state']==(receipt or 'failed')
        assert data['items'][1]['state']=='queued'
        assert not reopened.query('SELECT * FROM publication_execution_owner')
        assert not reopened.query('SELECT * FROM publication_reservations')
        assert len(reopened.query('SELECT * FROM browser_fill_attempts'))==1
        if receipt=='uncertain':
            row=reopened.query('SELECT * FROM publication_records')[0]
            Publication(reopened).resolve(track,row['id'],row['evidence'],'failed','离线核实未提交')
            assert plans.get(track,plan)['items'][0]['state']=='failed'
        assert not reopened.query('PRAGMA foreign_key_check')
    finally:again.close()


def test_backup_restores_plan_with_legacy_snapshot_mismatch(scene,tmp_path):
    service,plan,keys=save(scene);lib=scene[1];track=scene[4]
    lib.db.submit(lambda c:c.execute("UPDATE publication_plan_items SET snapshot=json_set(snapshot,'$.track_id','wrong')")).result()
    archive=tmp_path/'plans.zip';lib.backup(archive)
    restored=Runtime(Library.restore(archive,tmp_path/'restored'))
    try:
        assert PublicationPlans(Library(restored)).get(track,plan)==service.get(track,plan)
    finally:restored.close()


def test_schema16_upgrade_preserves_old_queue_records_and_conflicts(scene):
    runtime,lib,_,_,track,key,_=scene
    PublicationPlan(lib).add(track,[key]);other=lib.save_track('历史冲突')
    lib.db.submit(lambda c:c.executemany('INSERT INTO track_browser_bindings VALUES (?,1)',[(track,),(other,)])).result()
    lib.db.submit(lambda c:c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',('old',key,'failed','{}',now()))).result()
    root=runtime.root;runtime.close()
    with sqlite3.connect(root/'xhs.sqlite3') as c:
        for table in ('publication_execution_owner','publication_item_images','publication_draft_targets',
                      'publication_reservations','publication_plan_items','publication_plan_windows','publication_plans'):
            c.execute('DROP TABLE '+table)
        (c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=16'))
    again=Runtime(root)
    try:
        fresh=Library(again)
        from xhs_assistant.schema import VERSION
        assert fresh.query('PRAGMA user_version')[0]['user_version']==VERSION
        assert fresh.query('SELECT draft_id FROM publication_queue')==[{'draft_id':key}]
        assert fresh.query('SELECT id FROM publication_records')==[{'id':'old'}]
        assert len(fresh.track_browser_conflicts())==2
        assert list((root/'backups').glob(f'before-v{VERSION}-*.sqlite3'))
    finally:again.close()


def test_developer_initializer_refuses_existing_or_outside_paths(tmp_path):
    from pathlib import Path
    from xhs_assistant.publication_dev import initialize
    with pytest.raises(ValueError):initialize(tmp_path/'outside')
    with pytest.raises(ValueError):initialize('relative')
    target=Path(__file__).resolve().parents[1]/'artifacts'/'publication-plans-dev'/uuid4().hex
    result=initialize(target)
    from xhs_assistant.schema import VERSION
    assert result['mode']=='offline-simulation-only' and result['schema_version']==VERSION
    with pytest.raises(FileExistsError):initialize(target)


@pytest.mark.parametrize('scenario,expected',[('normal','succeeded'),('publish_failed','failed'),('uncertain','uncertain')])
def test_formal_single_note_service_with_offline_adapter(scene,scenario,expected):
    from contextlib import contextmanager
    from threading import Event
    from xhs_assistant.publication_simulation import SimulatedPublisher
    from xhs_assistant.workbench_publication import WorkbenchPublication
    service,plan,keys=save(scene);lib=scene[1];track=scene[4]
    item=service.get(track,plan)['items'][0]
    attempt=service.prepare_simulated_item(track,plan,1,item['id'],ACCOUNT)
    adapter=SimulatedPublisher(ACCOUNT,scenario)
    publisher=WorkbenchPublication(lib)
    publisher.run(attempt,adapter,Event())
    publisher.run(attempt,adapter,Event())
    assert adapter.calls==1
    service.reconcile(track,plan)
    assert service.get(track,plan)['state']==('paused' if expected=='uncertain' else 'completed')
    assert service.get(track,plan)['items'][0]['state']==expected
    assert bool(lib.query('SELECT * FROM publication_reservations'))==(expected=='uncertain')
    lib.db.submit(validate_integrity).result()
    if expected in ('succeeded','uncertain'):
        with pytest.raises(ValueError):service.preview(track,keys,{1:1},0,0)


def test_delete_published_tasks_cleans_history_and_unlocks_product(scene):
    from threading import Event
    from xhs_assistant.publication_simulation import SimulatedPublisher
    from xhs_assistant.workbench_publication import WorkbenchPublication

    lib, production, track = scene[1], scene[2], scene[4]
    service, keys = ready(scene, 2)
    plan = service.save(service.preview(track, keys, {1: 2}, 0, 0), simulation=True)
    for item in service.get(track, plan)['items']:
        attempt = service.prepare_simulated_item(track, plan, service.get(track, plan)['revision'], item['id'], ACCOUNT)
        WorkbenchPublication(lib).run(attempt, SimulatedPublisher(ACCOUNT, 'normal'), Event())
        service.reconcile(track, plan)
    assert service.get(track, plan)['state'] == 'completed'
    snapshot = Review(lib).preview(track, keys[0])['snapshot']
    final_path = lib.paths([snapshot['images'][0]['asset_id']])[0]
    reference_path = lib.paths(lib.list_notes(track)[0]['images'])[0]

    assert production.delete_tasks(track, [keys[0]], report_images=True) == (1, 0, [])
    assert final_path.is_file()
    assert lib.query('SELECT draft_id FROM publication_records') == [{'draft_id': keys[1]}]
    remaining = service.get(track, plan)
    assert remaining['windows'][0]['quantity'] == 1
    assert [(item['draft_id'], item['position']) for item in remaining['items']] == [(keys[1], 0)]
    lib.db.submit(validate_integrity).result()

    assert production.delete_tasks(track, [keys[1]], report_images=True) == (1, 1, [])
    lib.delete_product(track, snapshot['product']['id'])
    for table in ('publication_plans', 'publication_plan_windows', 'publication_plan_items',
                  'publication_item_images', 'publication_draft_targets', 'publication_records', 'browser_fill_attempts'):
        assert not lib.query('SELECT * FROM ' + table)
    assert not final_path.exists() and reference_path.is_file()
    assert lib.query('PRAGMA foreign_key_check') == []


def test_global_owner_blocks_unreserved_legacy_and_second_plan(scene):
    service,keys=ready(scene,3);lib=scene[1];track=scene[4]
    first=service.save(service.preview(track,keys[:2],{1:2},0,0),simulation=True)
    with pytest.raises(ValueError,match='未结束计划'):
        service.save(service.preview(track,keys[2:],{2:1},0,0))
    PublicationPlan(lib).add(track,keys[2:])
    item=service.get(track,first)['items'][0]
    service.prepare_simulated_item(track,first,1,item['id'],ACCOUNT)
    with pytest.raises(ValueError,match='已有计划运行'):BrowserFill(lib).prepare(track,keys[2],ACCOUNT)
    assert len(lib.query('SELECT * FROM browser_fill_attempts'))==1


def test_restore_rejects_rehashed_corrupt_browser_attempt(scene,tmp_path):
    import hashlib
    import json
    from zipfile import ZipFile
    from xhs_assistant.operation_log import safe_text
    service, plan, _ = save(scene)
    item, = service.get(scene[4], plan)['items']
    service.prepare_simulated_item(scene[4], plan, 1, item['id'], ACCOUNT)
    archive=tmp_path/'good.zip';scene[1].backup(archive)
    with ZipFile(archive) as z:contents={name:z.read(name) for name in z.namelist()}
    database=tmp_path/'corrupt.sqlite3';database.write_bytes(contents['xhs.sqlite3'])
    with sqlite3.connect(database) as c:
        c.create_function('log_safe', 1, safe_text, deterministic=True)
        c.execute("UPDATE browser_fill_attempts SET snapshot=json_set(snapshot,'$.track_id','wrong')")
    c.close()
    contents['xhs.sqlite3']=database.read_bytes()
    manifest=json.loads(contents['manifest.json'])
    manifest['files']['xhs.sqlite3']=hashlib.sha256(contents['xhs.sqlite3']).hexdigest()
    contents['manifest.json']=json.dumps(manifest).encode()
    corrupted=tmp_path/'corrupt.zip'
    with ZipFile(corrupted,'w') as z:
        for name,content in contents.items():z.writestr(name,content)
    with pytest.raises(ValueError,match='快照'):Library.restore(corrupted,tmp_path/'rejected')
    assert (tmp_path/'rejected'/'RESTORE_FAILED.txt').exists()


def test_plan_preferences_are_track_scoped_and_persist(scene):
    service,keys=ready(scene,3);track=scene[4];lib=scene[1]
    assert service.preferences(track)=={}
    service.save_preferences(track,{1:1,2:2},40,50,2)
    assert PublicationPlans(lib).preferences(track)==dict(quantities={'1':1,'2':2},gap_min=40,gap_max=50,uniform=2)
    other=lib.save_track('其他配置赛道')
    assert service.preferences(other)=={}
    with pytest.raises(ValueError):service.save_preferences(track,{99:1},40,50)
    with pytest.raises(ValueError):service.save_preferences(track,{1:1},50,40)
    assert service.preferences(track)['gap_min']==40


def test_surplus_drafts_remain_available_even_if_unused_snapshot_changes(scene):
    service,keys=ready(scene,5);track=scene[4]
    preview=service.preview(track,keys,{1:1,2:1},40,50)
    assert preview['keys']==keys[:2] and preview['surplus']==3
    scene[1].db.submit(lambda c:c.execute('UPDATE reviews SET valid=0 WHERE draft_id=?',(keys[-1],))).result()
    plan=service.save(preview)
    assert len(service.get(track,plan)['items'])==2
    candidates={c['draft_id']:c for c in service.candidates(track)}
    assert candidates[keys[2]]['eligible'] and candidates[keys[3]]['eligible']


def test_candidate_release_reasons_are_distinct(scene):
    service,keys=ready(scene,2);lib=scene[1];track=scene[4]
    from xhs_assistant.library import now
    def write(c):
        for key,state in zip(keys,('succeeded','uncertain')):
            c.execute('INSERT INTO publication_records VALUES (?,?,?,?,?)',(uuid4().hex,key,state,'{}',now()))
    lib.db.submit(write).result()
    reasons={r['draft_id']:r['reason'] for r in service.candidates(track)}
    assert keys[0] not in reasons
    assert len(lib.query("SELECT * FROM publication_records WHERE state='succeeded'"))==1
    with pytest.raises(ValueError,match='已发布'):service.preview(track,[keys[0]],{1:1},0,0)
    assert '待核实' in reasons[keys[1]] and '已发布' not in reasons[keys[1]]
