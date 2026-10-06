import json
import pytest
from test_skill_jobs import env,result
from xhs_assistant.skill_jobs import product_matches_request,SkillJobs
from xhs_assistant.storage import write_json,Runtime
from xhs_assistant.library import sha


def legacy_batch(service,track,key):
    batch=service.prepare(track,key,{})
    request=json.loads(batch['request']);request['product_snapshot']['images']='[]'
    path=service.directory(batch)/'request.json';write_json(path,request)
    service.db.submit(lambda c:c.execute('UPDATE skill_batches SET request=?,request_sha=? WHERE id=?',
        (json.dumps(request,ensure_ascii=False),sha(path),batch['id']))).result()
    return service.batch(batch['id'])


def test_migrated_reference_can_copy_instruction_and_adopt(env):
    service,track,keys,_=env
    batch=legacy_batch(service,track,keys[0]);before=(service.directory(batch)/'request.json').read_bytes()
    result(service,batch);service.receive(batch['id'])
    assert batch['id'] in service.instruction(batch['id'])
    service.adopt(batch['id'],[(a['slot_id'],a['attempt']) for a in service.attempts(batch['id'])])
    assert all(s['adopted_version_id'] for s in service.production.detail(track,keys[0])['slots'])
    assert (service.directory(batch)/'request.json').read_bytes()==before


@pytest.mark.parametrize('field,value',[('name','另一个商品'),('specs','2 cm'),('features','新特征'),('images','["different"]'),('updated','new-time')])
def test_real_product_changes_remain_blocked(env,field,value):
    service,track,keys,_=env;batch=legacy_batch(service,track,keys[0])
    result(service,batch);service.receive(batch['id'])
    service.db.submit(lambda c:c.execute(f'UPDATE products SET {field}=? WHERE id=?',(value,batch['product_id']))).result()
    with pytest.raises(ValueError):service.adopt(batch['id'],[(a['slot_id'],1) for a in service.attempts(batch['id'])])


def test_ui_shows_migrated_results_and_stale_results_read_only(tmp_path):
    from test_production_ui import seed,settle,APP
    from test_skill_jobs_ui import drain
    from xhs_assistant.app import MainWindow
    w=MainWindow(Runtime(tmp_path/'data'));host=w.library;ui=host.production;panel=ui.skill_workspace
    try:
        track,_,product,_=seed(host,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(host)
        ui.copy.editors['title'].setPlainText('已核对标题');ui.copy.flush()
        batch=legacy_batch(panel.service,track,key);result(panel.service,batch);drain(panel);drain(panel)
        ui.content_flow.switch(1);APP.processEvents()
        assert panel.batches.currentData()==batch['id'] and panel.batch_current(batch)
        assert len(panel.rows)==2 and all(not r['after'].source.isNull() for r in panel.rows)
        assert not panel.adoption_plan()[1]
        host.service.db.submit(lambda c:c.execute('UPDATE products SET features=? WHERE id=?',('真正改过商品',product))).result()
        ui.reload(key);settle(host);drain(panel)
        assert panel.batches.currentData()==batch['id'] and not panel.batch_current(batch)
        assert all(not r['after'].source.isNull() for r in panel.rows)
        assert '仅查看旧结果' in panel.batches.currentText()
        assert panel.adoption_plan()[1] and not panel.copy_button.isEnabled()
        assert not ui.content_flow.primary.isEnabled()
    finally:w.close();host.close_service()
