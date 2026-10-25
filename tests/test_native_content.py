"""Native redesign integration: real persistence and mocked external workers."""
import time
from pathlib import Path
import pytest
from PySide6.QtCore import Qt,QSize
from PySide6.QtWidgets import QPushButton,QListWidget
from xhs_assistant.image_processing import ImageProcessing,default_settings
from xhs_assistant.importers import ImageInput
from xhs_assistant.library import sha
from xhs_assistant.content_audits import require
from test_content_workflow_stages import workspace,finish_images
from test_production_ui import APP,settle
from test_codex_formal import wait,fake
from test_image_processing import success_runner


def main_actions(p):
    return [b for b in (p.generate,p.confirm_generate,p.adopt_images_button,p.recover_image,p.flow.primary) if not b.isHidden()]


def generate_all(p):
    p.set_view(0);p.generate.click();wait(p.runtime)
    assert p.candidate and p.copy_mode=='compare'
    assert not p.ui.copy.editors['body'].isVisible() and p.candidates['body'].isVisible()
    p.confirm_generate.click();finish_images(p)
    assert p.pages.currentIndex()==1


def approve_all(p):
    generate_all(p);p.adopt_images_button.click();APP.processEvents()
    assert p.workflow_state()['copy'] and p.workflow_state()['images']


def install_clean_worker(monkeypatch,tmp_path):
    exe=tmp_path/'offline-engine.exe';exe.write_bytes(b'synthetic fixture')
    settings={**default_settings(),'executable':str(exe)}
    monkeypatch.setattr(ImageProcessing,'settings',lambda _:settings)
    original=ImageProcessing.run
    monkeypatch.setattr(ImageProcessing,'run',lambda self,jobs,config,notify=lambda:None,runner=None:original(self,jobs,config,notify,runner=success_runner))


def finish_clean(h,ui):
    deadline=time.monotonic()+12
    while (h.future is not None or ui.processing.running) and time.monotonic()<deadline:
        APP.processEvents();ui.processing.poll();time.sleep(.01)
    APP.processEvents();assert h.future is None and not ui.processing.running


def test_native_pages_single_dock_and_original_comparison(workspace):
    w,h,ui,p=workspace
    assert p.pages.count()==2 and p.pages.currentIndex()==0
    assert p.gallery.flow()==QListWidget.TopToBottom
    assert p.gallery.height()>p.gallery.width() and not ui.tasks.isHidden()
    assert main_actions(p)==[p.generate]
    assert ui.host.navigation.header.isVisible() and ui.products.isVisible()
    generate_all(p)
    assert main_actions(p)==[p.adopt_images_button]
    assert not any('本张已核对' in b.text() for b in p.findChildren(QPushButton))
    p.set_view(0);p.compare_toggle.click();APP.processEvents()
    # An adopted candidate shows the final draft; request a new candidate to compare.
    p.generate_copy();wait(p.runtime);p.compare_toggle.setChecked(True);p.paint()
    assert ui.copy.editors['body'].isVisible() and p.candidates['body'].isVisible()
    assert p.candidates['body'].toPlainText()!=ui.copy.editors['body'].toPlainText() or p.workflow_state()['reviewing']
    p.set_view(1);APP.processEvents()
    assert p.gallery.isVisible() and not p.stage_scroll.isVisible()


def test_formal_clean_preview_queue_and_copy_edit_preserve_clean_results(workspace,tmp_path,monkeypatch):
    _,h,ui,p=workspace;approve_all(p);install_clean_worker(monkeypatch,tmp_path)
    original_candidates={v['id']:v['path'] for v in p.jobs.images(p.batch['id'])}
    p.flow.primary.click();APP.processEvents();assert p.flow.index==2
    p.flow.primary.click();finish_clean(h,ui);p.flow.refresh()
    assert p.flow.state['clean'] and p.flow.state['images'] and p.flow.state['copy']
    p.flow.primary.click();APP.processEvents();assert p.flow.index==3
    assert p.flow.review_preview.gallery.count()==len(p.slots)
    p.flow.primary.click();settle(h)
    key=ui.copy.key;track=ui.copy.track
    assert h.service.query('SELECT * FROM publication_queue WHERE draft_id=?',(key,))
    assert not h.service.query('SELECT * FROM publication_records')
    clean_versions=[s['adopted_version_id'] for s in ui.active_slots()]
    jobs_before=len(ui.processing.service.jobs(track,key));rounds_before=len(p.jobs.rounds(p.batch['id']))
    ui.copy.editors['body'].setPlainText('修改文案，图片和清理结果应保留');assert ui.flush_copy();p.flow.refresh()
    assert not p.flow.state['copy'] and p.flow.state['images'] and p.flow.state['clean']
    assert h.service.query('SELECT * FROM publication_queue WHERE draft_id=?',(key,))
    p.confirm_current_copy();APP.processEvents();p.flow.refresh()
    assert p.flow.state['copy'] and p.flow.state['images'] and p.flow.state['clean']
    p.flow.switch(2);p.flow.primary.click();APP.processEvents();assert p.flow.index==3
    assert len(ui.processing.service.jobs(track,key))==jobs_before
    assert len(p.jobs.rounds(p.batch['id']))==rounds_before
    assert [s['adopted_version_id'] for s in ui.active_slots()]==clean_versions
    assert {v['id']:v['path'] for v in p.jobs.images(p.batch['id'])}==original_candidates


def test_confirm_new_copy_when_all_images_ready_never_regenerates(workspace):
    _,_,ui,p=workspace;generate_all(p)
    count=len(p.jobs.images(p.batch['id']));p.set_view(0);p.generate_copy();wait(p.runtime)
    assert p.confirm_generate.text().startswith('确认文案') and '生成图片' not in p.confirm_generate.text()
    before=len(p.jobs.rounds(p.batch['id']));p.confirm_generate.click();APP.processEvents()
    assert not p.runtime.running and not p.queue
    assert len(p.jobs.rounds(p.batch['id']))==before and len(p.jobs.images(p.batch['id']))==count


def test_manual_import_and_codex_candidates_share_group_confirmation(workspace):
    _,h,ui,p=workspace
    d=ui.detail['draft'];slot=ui.active_slots()[0]
    ui.service.import_images(d['track_id'],d['id'],d['revision'],[ImageInput(str(slot['path']))],[slot['id']])
    ui.reload(d['id']);settle(h);p.confirm_current_copy();p.generate_images();finish_images(p)
    assert len(p.jobs.images(p.batch['id']))==1
    p.adopt_images_button.click();APP.processEvents()
    assert p.workflow_state()['images'] and all(s['adopted_version_id'] for s in ui.active_slots())


def test_import_only_group_confirmation_does_not_create_codex_package(workspace):
    _,h,ui,p=workspace;d=ui.detail['draft'];slots=ui.active_slots()
    ui.service.import_images(d['track_id'],d['id'],d['revision'],[ImageInput(str(s['path'])) for s in slots],[s['id'] for s in slots])
    ui.reload(d['id']);settle(h);p.confirm_current_copy();p.adopt_images_button.click();APP.processEvents()
    assert p.workflow_state()['images'] and p.batch is None
    assert not h.service.query('SELECT * FROM codex_rounds')


def test_failed_candidate_save_keeps_candidate_and_prevents_page_switch(workspace,monkeypatch):
    _,_,_,p=workspace;p.generate.click();wait(p.runtime)
    candidate=p.candidate;p.candidates['body'].setPlainText('候选尚未保存的修改')
    from xhs_assistant.codex_jobs import CodexJobs
    def fail(*args,**kwargs):raise OSError('模拟磁盘错误')
    monkeypatch.setattr(CodexJobs,'save_copy',fail)
    p.set_view(1)
    assert p.pages.currentIndex()==0 and p.candidate==candidate and p.dirty
    assert p.candidates['body'].toPlainText()=='候选尚未保存的修改' and '保存失败' in p.flow.message.text()
    assert '保存' in p.save_label.text() and p.save_label.text()!='已保存'
    assert p.view_buttons[0].isChecked() and not p.view_buttons[1].isChecked()
    p.dirty=False


def test_image_feedback_and_order_remain_bound_to_slot(workspace):
    _,h,ui,p=workspace;approve_all(p);p.set_view(1)
    first=p.slots[0]['id'];p.image_feedback.setText('只修改第一张');p.save_image_feedback()
    APP.processEvents();assert not p.flow.state['images'] and not p.adopt_images_button.isHidden()
    p.gallery.setCurrentRow(1);APP.processEvents();assert p.image_feedback.text()==''
    p.image_feedback.setText('只修改第二张');p.save_image_feedback()
    p.media_action('cover');settle(h)
    choices={v['slot_id']:v for v in p.jobs.choices(p.batch['id'])}
    assert choices[first]['feedback']=='只修改第一张'
    assert choices[p.slots[0]['id']]['feedback']=='只修改第二张'
    assert not p.workflow_state()['images']


def test_missing_image_feedback_prepares_only_local_storage_without_ai(workspace):
    _,_,_,p=workspace;p.confirm_current_copy();assert p.batch is None
    slot=p.selected_slot()['id'];p.image_feedback.setText('缺图也保留修改意见');assert p.save_image_feedback()
    assert p.batch and p.jobs.rounds(p.batch['id'])==[] and not p.runtime.running
    assert next(v for v in p.jobs.choices(p.batch['id']) if v['slot_id']==slot)['feedback']=='缺图也保留修改意见'
    p.gallery.setCurrentRow(1);APP.processEvents();assert p.image_feedback.text()==''
    p.gallery.setCurrentRow(0);APP.processEvents();assert p.image_feedback.text()=='缺图也保留修改意见'


def test_late_result_changes_only_the_originating_task(workspace,tmp_path):
    _,h,ui,p=workspace;d=ui.detail['draft'];other=ui.service.create_plan(ui.service.preview(d['track_id'],ui.detail['product']['id'],'boost',None,1))[0]
    p.generate.click();origin=p.runtime.record['batch_id']
    ui.reload(other);settle(h);wait(p.runtime);APP.processEvents()
    assert ui.detail['draft']['id']==other and p.key==other and p.candidate is None
    assert p.jobs.batch(origin)['draft_id']==d['id'] and p.jobs.copies(origin)


def test_late_failure_does_not_put_another_tasks_error_in_current_editor(workspace,tmp_path):
    _,h,ui,p=workspace;d=ui.detail['draft'];other=ui.service.create_plan(ui.service.preview(d['track_id'],ui.detail['product']['id'],'boost',None,1))[0]
    p.runtime.override,p.runtime.generated_root=fake(tmp_path,'exit')
    p.generate.click();origin=p.runtime.record['batch_id']
    ui.reload(other);settle(h);wait(p.runtime);APP.processEvents()
    assert ui.detail['draft']['id']==other and p.candidate is None and p.action_error==''
    assert p.jobs.rounds(origin)[-1]['state']=='failed'
    assert not p.image_error.isVisible() and '本轮失败' not in p.flow.message.text()


@pytest.mark.parametrize('size',[(1180,760),(1440,900),(1920,1080)])
def test_native_main_action_and_vertical_strip_are_reachable(workspace,size):
    w,_,_,p=workspace;w.resize(*size);APP.processEvents();p.set_view(1)
    for _ in range(4):APP.processEvents()
    assert len(main_actions(p))==1
    b=main_actions(p)[0];assert w.rect().contains(b.mapTo(w,b.rect().center()))
    assert p.gallery.viewport().height()>=180
    for row in range(p.gallery.count()):
        p.gallery.scrollToItem(p.gallery.item(row));APP.processEvents()
        assert p.gallery.viewport().rect().intersects(p.gallery.visualItemRect(p.gallery.item(row)))


@pytest.mark.parametrize('count',[1,8,18])
def test_variable_image_counts_and_long_copy_preserve_identity_and_scrolling(workspace,count):
    w,h,ui,p=workspace;d=ui.detail['draft'];track,key=d['track_id'],d['id']
    if count==1:ui.service.keep_images(track,key,d['revision'],[ui.active_slots()[0]['id']])
    else:ui.service.import_images(track,key,d['revision'],[ImageInput(str(ui.active_slots()[0]['path'])) for _ in range(count-2)])
    ui.reload(key);settle(h);ui.copy.editors['body'].setPlainText('长文案完整保留与滚动检查。\n'*150);assert ui.flush_copy()
    expected=[s['id'] for s in ui.active_slots()];assert len(expected)==count
    for size in ((1180,760),(1920,1080)):
        w.resize(*size);APP.processEvents();p.set_view(1);APP.processEvents()
        assert p.gallery.slot_ids()==expected
        for row in (0,count-1):
            p.gallery.setCurrentRow(row);p.gallery.scrollToItem(p.gallery.item(row));APP.processEvents()
            assert p.selected_slot()['id']==expected[row]
            assert p.gallery.viewport().rect().intersects(p.gallery.visualItemRect(p.gallery.item(row)))
        p.set_view(0);APP.processEvents()
        assert ui.copy.editors['body'].toPlainText().count('长文案')==150


def test_failed_save_restores_top_step_check_state(workspace,monkeypatch):
    _,_,ui,p=workspace
    monkeypatch.setattr(ui,'flush_copy',lambda:False)
    p.flow.buttons[2].click();APP.processEvents()
    assert p.flow.index==0 and p.flow.buttons[0].isChecked() and not p.flow.buttons[2].isChecked()


def test_empty_image_set_offers_import_and_keeps_restore_reachable(workspace,monkeypatch):
    _,h,ui,p=workspace;d=ui.detail['draft'];key=d['id'];track=d['track_id']
    for slot in list(ui.active_slots()):
        current=ui.service.detail(track,key)['draft'];ui.service.set_active(track,key,current['revision'],slot['id'],False)
    ui.reload(key);settle(h);p.confirm_current_copy();APP.processEvents()
    assert p.gallery.count()==0 and '暂无图片' in p.image_heading.text()
    assert p.flow.primary.text().startswith('导入图片') and p.adopt_images_button.isHidden()
    called=[];monkeypatch.setattr(ui,'import_images',lambda:called.append(True));p.flow.primary.click()
    assert called==[True]
    assert any(a.text()=='恢复移除图片' for a in p.image_more.menu().actions())


def test_late_receipt_is_visible_after_start_guard_blocks_a_new_request(workspace,monkeypatch):
    import xhs_assistant.codex_image_handoff as handoff
    _,_,_,p=workspace;p.generate.click();wait(p.runtime)
    original=handoff.write_json
    def fail(path,value):
        if path.name=='image-result.json':raise OSError('模拟清单写入失败')
        return original(path,value)
    with monkeypatch.context() as patch:
        patch.setattr(handoff,'write_json',fail)
        p.confirm_generate.click();wait(p.runtime)
    record=p.jobs.rounds(p.batch['id'])[-1]
    directory=p.jobs.directory(p.batch['id'])/f"rounds/{record['ordinal']:04d}-image"
    receipt=directory/'image-receipt.json';held=directory/'receipt-held.json';receipt.rename(held)
    for path in p.runtime.generated_root.rglob('*.png'):path.rename(path.with_suffix('.held'))
    p.recovery_signature=None;p.flow.refresh();assert p.pending_image is None
    held.rename(receipt)
    p.runtime.override=lambda *a:pytest.fail('Existing receipt must block CLI')
    count=len(p.jobs.rounds(p.batch['id']));p.confirm_generate.click();APP.processEvents()
    assert p.pending_image and not p.recover_image.isHidden()
    assert len(p.jobs.rounds(p.batch['id']))==count
    p.recover_image.click();APP.processEvents()
    assert len(p.jobs.images(p.batch['id']))==1
