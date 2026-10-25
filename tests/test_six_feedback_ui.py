from image_menu_helpers import menu_action
"""Offline regression for the six Word feedback items, using isolated synthetic media."""
import copy

import pytest
from PIL import Image
from PySide6.QtWidgets import QFileDialog, QPushButton, QLabel

from test_production_ui import APP, seed, settle
from test_skill_jobs import result
from xhs_assistant.app import MainWindow
from xhs_assistant.importers import ImageInput
from xhs_assistant.library import sha
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.content_progress import ContentProgress
from content_fixtures import reviewed


@pytest.fixture
def workspace(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    try:
        track,_,product,photos=seed(host,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,2))
        ui.reload(keys[0]);settle(host)
        ui.copy.editors['title'].setPlainText('已编辑标题');ui.copy.flush()
        ContentProgress(host.service).confirm(track,keys[0],'copy',ui.copy.current['revision'])
        host.navigate('任务编排');ui.content_flow.switch(1)
        window.show();APP.processEvents();ui.skill_workspace.suspend()
        yield window,host,ui,track,keys,photos
    finally:
        settle(host);window.close();host.close_service()


def receive(panel,service,batch,value):
    write_json(service.directory(batch)/'result.json',value)
    panel.snapshot=service.scan()
    assert not panel.snapshot['errors']
    panel.sync_batches()


def append_attempt(service,batch,value,number,status='ready',slot=0):
    item=value['items'][slot];attempt=copy.deepcopy(item['attempts'][0])
    attempt.update(attempt=number,status=status)
    if status in ('ready','needs_review'):
        path=service.directory(batch)/'output'/f'{item["slot_id"]}-{number}.png'
        Image.new('RGB',(50,70),'yellow').save(path)
        attempt.update(output=path.relative_to(service.directory(batch)).as_posix(),sha256=sha(path),width=50,height=70,format='PNG')
    else:
        attempt.update(output=None,sha256=None,width=None,height=None,format=None)
    item['attempts'].append(attempt);item['status']=status
    return attempt


def test_legacy_target_does_not_limit_new_creation(workspace):
    _,host,ui,track,_,_=workspace
    product=ui.products.currentData()
    old=ui.service.create_plan(ui.service.preview(track,product,'spread',1,1))[0]
    ui.service.save_creation_preferences(track,dict(mode='spread',target=1,quantity=1,material_mode='same',topic_quantity=[1,2]))
    form=host.plan_form;form.sync();form.quantity.setValue(3)
    form.preview();settle(host)
    assert form.result.text()=='已创建 3 篇笔记。'
    plans=host.service.query('SELECT p.mode,i.target FROM production_plans p JOIN plan_items i ON i.plan_id=p.id ORDER BY p.rowid')
    assert plans[-1]==dict(mode='boost',target=None)
    assert next(d for d in ui.service.list_drafts(track) if d['id']==old)['mode']=='spread'
    assert ui.service.creation_preferences(track)['target']==1
    assert all('累计发布目标' not in label.text() for label in form.findChildren(QLabel))
    assert '建议补量' not in ui.summary.text()


def test_visible_image_actions_follow_slot_through_reorder_remove_restore(workspace,monkeypatch):
    _,host,ui,track,keys,photos=workspace;panel=ui.skill_workspace
    flow=ui.content_flow
    flow.panel.set_view(1);APP.processEvents()
    assert flow.panel.image_more.isVisible() and ui.image_scroll.isHidden()
    assert not hasattr(flow,'image_manager') and not hasattr(panel,'reference_toggle')
    actions={a.text():a for a in flow.panel.image_more.menu().actions()}
    assert {'导入成品','替换单张','恢复移除图片','仅换图片（保留文案）'}<=actions.keys()
    first,second=[s['id'] for s in ui.active_slots()]
    flow.panel.gallery.setCurrentRow(1)
    assert ui.selected_slot()['id']==second
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**k:(photos[2],''))
    actions['替换单张'].trigger();settle(host)
    assert len(ui.active_slots()[1]['versions'])==1 and not ui.active_slots()[0]['versions']
    menu_action(panel.image_menu,'cover').trigger();settle(host)
    assert [s['id'] for s in ui.active_slots()]==[second,first]
    assert [r['slot'] for r in panel.rows]==[second,first]
    assert ui.selected_slot()['id']==second and panel.card_grid.gallery.currentRow()==0
    menu_action(panel.image_menu,'delete').trigger();settle(host)
    assert [r['slot'] for r in panel.rows]==[first]
    ui.restore_slot();settle(host)
    assert {r['slot'] for r in panel.rows}=={first,second}
    before=ui.detail['draft']['revision']
    ui.edit('import_images',[ImageInput(photos[0])],None);settle(host)
    assert len(panel.rows)==3 and ui.detail['draft']['revision']>before
    panel.card_grid.gallery.setCurrentRow(2)
    assert ui.selected_slot()['id']==panel.rows[2]['slot']
    assert ui.service.detail(track,keys[0])['draft']['revision']==ui.detail['draft']['revision']


def test_stale_package_gallery_tracks_current_slots(workspace):
    _,host,ui,track,keys,photos=workspace;panel=ui.skill_workspace;s=SkillJobs(host.service)
    b=s.prepare(track,keys[0],{});v=result(s,b);receive(panel,s,b,v)
    panel.card_grid.gallery.setCurrentRow(1);second=ui.selected_slot()['id']
    ui.move(first=True);settle(host)
    assert panel.rows[0]['slot']==second and ui.selected_slot()['id']==second
    ui.remove();settle(host)
    ui.edit('import_images',[ImageInput(photos[2])],None);settle(host)
    assert [r['slot'] for r in panel.rows]==[slot['id'] for slot in ui.active_slots()]
    assert '已过期' in panel.status.text()
    assert '旧任务包' in panel.adoption_plan()[1]


@pytest.mark.parametrize('initial',['failed','ready'])
def test_new_success_selects_once_without_changing_current_image_or_adopting(workspace,initial):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace;s=SkillJobs(host.service)
    b=s.prepare(track,keys[0],{});v=result(s,b)
    if initial=='failed':
        v['items'][0]['status']='failed'
        v['items'][0]['attempts'][0].update(status='failed',output=None,sha256=None,width=None,height=None,format=None)
    receive(panel,s,b,v);panel.card_grid.gallery.setCurrentRow(1)
    append_attempt(s,b,v,2);receive(panel,s,b,v)
    assert panel.rows[0]['combo'].currentData()==2
    assert panel.rows[0]['result_status']=='ready' and not panel.rows[0]['after'].source.isNull()
    assert panel.card_grid.gallery.currentRow()==1
    assert not host.service.query('SELECT * FROM image_versions')
    assert not host.service.query('SELECT * FROM image_jobs')
    panel.rows[0]['combo'].setCurrentIndex(panel.rows[0]['combo'].findData(1))
    panel.signature=None;panel.render()
    assert panel.rows[0]['combo'].currentData()==1
    append_attempt(s,b,v,3);receive(panel,s,b,v)
    assert panel.rows[0]['combo'].currentData()==3
    panel.card_grid.gallery.setCurrentRow(0)
    assert ui.selected_slot()['id']==panel.rows[0]['slot']


@pytest.mark.parametrize('status',['failed','needs_input','needs_review','missing','corrupt'])
def test_unsuitable_new_result_preserves_success(workspace,status):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace;s=SkillJobs(host.service)
    b=s.prepare(track,keys[0],{});v=result(s,b);receive(panel,s,b,v)
    attempt=append_attempt(s,b,v,2,'ready' if status in ('missing','corrupt') else status)
    write_json(s.directory(b)/'result.json',v);panel.snapshot=s.scan()
    assert not panel.snapshot['errors']
    if status=='missing':(s.directory(b)/attempt['output']).unlink()
    if status=='corrupt':(s.directory(b)/attempt['output']).write_bytes(b'broken image')
    panel.sync_batches()
    assert panel.rows[0]['combo'].currentData()==1
    assert panel.rows[0]['display_status']=='已生成'


def test_background_result_does_not_navigate_and_is_selected_on_return(workspace):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace;s=SkillJobs(host.service)
    b=s.prepare(track,keys[0],{});v=result(s,b);receive(panel,s,b,v)
    ui.reload(keys[1]);settle(host)
    append_attempt(s,b,v,2);receive(panel,s,b,v)
    assert ui.detail['draft']['id']==keys[1]
    ui.reload(keys[0]);settle(host)
    assert panel.rows[0]['combo'].currentData()==2
    assert not host.service.query('SELECT * FROM image_versions')


def test_new_success_while_another_stage_is_open_survives_return(workspace):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace;s=SkillJobs(host.service)
    b=s.prepare(track,keys[0],{});v=result(s,b);receive(panel,s,b,v)
    s.adopt(b['id'],[(a['slot_id'],1) for a in s.attempts(b['id'])])
    reviewed(host.service,track,keys[0],materialize=False)
    ui.update_media_record(s.production.detail(track,keys[0]))
    panel.snapshot=s.scan();panel.sync_batches();ui.content_flow.switch(2)
    append_attempt(s,b,v,2);receive(panel,s,b,v)
    assert ui.content_flow.index==2
    ui.content_flow.switch(1)
    assert panel.rows[0]['combo'].currentData()==2
    assert all(slot['adopted_version_id'] for slot in ui.active_slots())
    assert len(host.service.query('SELECT * FROM image_versions'))==2
