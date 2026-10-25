"""A package stays usable across order-only edits, including edits saved by old EXEs."""
import json

import pytest

from test_skill_jobs import env, result
from test_six_feedback_ui import workspace, receive
from test_production_ui import settle
from xhs_assistant.library import sha
from xhs_assistant.skill_jobs import SkillJobs


def test_existing_package_adopts_by_identity_after_saved_reorders(env):
    service,track,drafts,_=env;batch=service.prepare(track,drafts[0],{})
    result(service,batch);service.receive(batch['id'])
    original=json.loads(batch['request']);request_hash=sha(service.directory(batch)/'request.json')
    order=[t['slot_id'] for t in reversed(original['targets'])]
    for ids in (order,list(reversed(order)),order):
        d=service.production.detail(track,drafts[0])
        service.production.reorder(track,drafts[0],d['draft']['revision'],ids)
    # New service simulates loading a package already marked expired in 0.9.5/0.9.6.
    service=SkillJobs(service.library)
    assert '$xhs-app-image-assistant' in service.instruction(batch['id'])
    pairs=[(a['slot_id'],a['attempt']) for a in service.attempts(batch['id'])]
    service.adopt(batch['id'],pairs)
    detail=service.production.detail(track,drafts[0])
    assert [s['id'] for s in detail['slots'] if s['active']]==order
    attempts={a['slot_id']:a for a in service.attempts(batch['id'])}
    assert all(s['adopted_version_id']==attempts[s['id']]['adopted_version'] for s in detail['slots'])
    assert sha(service.directory(batch)/'request.json')==request_hash
    assert json.loads(service.batch(batch['id'])['request'])==original
    count=len(service.library.query('SELECT * FROM image_versions'))
    service.adopt(batch['id'],pairs)
    assert len(service.library.query('SELECT * FROM image_versions'))==count


def test_reorder_between_partial_adoptions(env):
    service,track,drafts,_=env;batch=service.prepare(track,drafts[0],{})
    result(service,batch);service.receive(batch['id'])
    pairs=[(a['slot_id'],1) for a in service.attempts(batch['id'])]
    service.adopt(batch['id'],pairs[:1]);detail=service.production.detail(track,drafts[0])
    order=[s['id'] for s in reversed(detail['slots'])]
    service.production.reorder(track,drafts[0],detail['draft']['revision'],order)
    service.adopt(batch['id'],pairs[1:])
    assert [s['id'] for s in service.production.detail(track,drafts[0])['slots']]==order
    assert all(a['adopted_version'] for a in service.attempts(batch['id']))


@pytest.mark.parametrize('method',['button','drag'])
def test_swap_cover_keeps_current_package_and_continue_enabled(workspace,method):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace
    service=SkillJobs(host.service);batch=service.prepare(track,keys[0],{})
    value=result(service,batch)
    value['items'][1]['status']='needs_review';value['items'][1]['attempts'][0]['status']='needs_review'
    receive(panel,service,batch,value)
    old=[s['id'] for s in ui.active_slots()];panel.card_grid.gallery.setCurrentRow(1)
    if method=='button':ui.move(first=True)
    else:ui.reorder_images(panel.order_context(),list(reversed(old)),old[1])
    settle(host);ui.content_flow.refresh()
    ui.reload(keys[0]);settle(host);ui.content_flow.refresh()
    assert panel.batch_current(service.batch(batch['id']))
    assert '已过期' not in panel.status.text()
    assert panel.copy_button.isEnabled() and panel.redo_button.isEnabled()
    assert not panel.adoption_plan()[1] and not ui.content_flow.state['images']
    ui.content_flow.switch(2);assert ui.content_flow.index==0  # Navigation still cannot bypass group review.
    assert [r['slot'] for r in panel.rows]==list(reversed(old))
    ui.content_flow.confirm_images(dict(ui.detail['draft']));settle(host)
    assert ui.content_flow.index==2
    assert all(s['adopted_version_id'] for s in ui.active_slots())
    assert [s['id'] for s in ui.active_slots()]==list(reversed(old))


@pytest.mark.parametrize('kind',['missing_history','non_order_edit'])
def test_revision_exception_requires_complete_order_only_history(env,kind):
    service,track,drafts,_=env;batch=service.prepare(track,drafts[0],{})
    result(service,batch);service.receive(batch['id'])
    detail=service.production.detail(track,drafts[0])
    service.production.reorder(track,drafts[0],detail['draft']['revision'],[s['id'] for s in reversed(detail['slots'])])
    revision=detail['draft']['revision']+1
    if kind=='missing_history':
        service.db.submit(lambda c:c.execute('DELETE FROM draft_revisions WHERE draft_id=? AND revision=?',(drafts[0],revision))).result()
    else:
        service.db.submit(lambda c:c.execute("UPDATE draft_revisions SET reason='导入外部成品图片' WHERE draft_id=? AND revision=?",(drafts[0],revision))).result()
    with pytest.raises(ValueError):service.instruction(batch['id'])
    with pytest.raises(ValueError):service.adopt(batch['id'],[(a['slot_id'],1) for a in service.attempts(batch['id'])])


def test_remove_then_restore_same_slots_is_not_mistaken_for_reorder(env):
    service,track,drafts,_=env;batch=service.prepare(track,drafts[0],{})
    result(service,batch);service.receive(batch['id'])
    detail=service.production.detail(track,drafts[0]);slot=detail['slots'][0]['id']
    service.production.set_active(track,drafts[0],detail['draft']['revision'],slot,False)
    detail=service.production.detail(track,drafts[0])
    service.production.set_active(track,drafts[0],detail['draft']['revision'],slot,True)
    assert {s['id'] for s in service.production.detail(track,drafts[0])['slots'] if s['active']}=={t['slot_id'] for t in json.loads(batch['request'])['targets']}
    with pytest.raises(ValueError):service.instruction(batch['id'])
    with pytest.raises(ValueError):service.adopt(batch['id'],[(slot,1)])
