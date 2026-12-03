"""Offline regressions for optional feedback and identity-bound image edits."""
import json
import time
from test_production_ui import APP,seed,settle
from test_codex_formal import fake,wait
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime


def test_feedback_is_optional_and_image_edits_follow_selected_slot(tmp_path):
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production
    try:
        t,_,product,_=seed(h,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(t,product,'spread',5,2))
        ui.reload(keys[0]);settle(h);h.navigate('任务编排');w.show();APP.processEvents();p=ui.content_flow.panel
        assert p.copy_feedback_toggle.isHidden() and p.copy_feedback_panel.isHidden()
        assert p.image_feedback_toggle.isHidden() and p.image_feedback_panel.isHidden()
        p.runtime.override,p.runtime.generated_root=fake(tmp_path)
        p.generate.click();wait(p.runtime)
        assert not p.copy_feedback_toggle.isHidden() and p.copy_feedback_panel.isHidden()
        for width in (1180, 1920):
            w.resize(width,860);APP.processEvents()
            toggle=p.copy_feedback_toggle
            assert toggle.text()=='修改文案' and toggle.width()>=toggle.sizeHint().width()
            assert abs(toggle.geometry().center().y()-p.current_heading.geometry().center().y())<=1
            assert abs(toggle.geometry().center().y()-p.copy_versions_button.geometry().center().y())<=1
            assert toggle.geometry().right()<p.copy_versions_button.geometry().left()
        assert json.loads(p.jobs.rounds(p.batch['id'])[0]['request'])['feedback']==''
        p.copy_feedback_toggle.click();assert not p.copy_feedback_panel.isHidden()
        assert p.copy_feedback_toggle.text()=='收起修改'
        p.feedback.setText('保留开头');p.copy_feedback_toggle.click();p.copy_feedback_toggle.click()
        assert p.feedback.text()=='保留开头'
        p.rewrite.click();wait(p.runtime)
        assert json.loads(p.jobs.rounds(p.batch['id'])[-1]['request'])['feedback']=='保留开头'
        p.confirm_generate.click();deadline=time.monotonic()+10
        while (p.queue or p.runtime.running) and time.monotonic()<deadline:APP.processEvents();time.sleep(.01)
        APP.processEvents();assert not p.queue and not p.runtime.running
        assert not p.image_feedback_toggle.isHidden() and p.image_feedback_panel.isHidden()
        p.image_feedback_toggle.click();assert not p.image_feedback_panel.isHidden()
        first=p.selected_slot()['id'];p.image_feedback.setText('耳饰小一点');p.save_image_feedback();p.redo.click()
        p.gallery.setCurrentRow(1);APP.processEvents()
        assert p.selected_slot()['id']!=first and p.image_feedback.text()=='' and not p.redo.isChecked()
        p.gallery.setCurrentRow(0);APP.processEvents()
        assert p.image_feedback.text()=='耳饰小一点' and p.redo.isChecked()
        p.image_feedback_toggle.click();assert p.image_feedback_panel.isHidden()
        assert '已勾选 1 张' in p.image_feedback_toggle.text()
        p.image_feedback_toggle.click();p.redo_button.click();wait(p.runtime)
        assert json.loads(p.jobs.rounds(p.batch['id'])[-1]['request'])['feedback']=='耳饰小一点'
        ui.reload(keys[1]);settle(h);p.refresh()
        assert p.feedback.text()=='' and p.copy_feedback_panel.isHidden() and p.image_feedback_panel.isHidden()
        assert p.image_feedback_toggle.isHidden()
    finally:w.close();h.close_service()


def test_thumbnail_caption_has_own_space_at_both_window_sizes(tmp_path):
    w=MainWindow(Runtime(tmp_path/'ui'));h=w.library;ui=h.production
    try:
        t,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(t,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show();p=ui.content_flow.panel
        for width,height in [(1480,980),(1180,800)]:
            w.resize(width,height)
            for _ in range(5):APP.processEvents()
            for row in range(p.gallery.count()):
                image,label=p.gallery.itemDelegate().regions(p.gallery.visualItemRect(p.gallery.item(row)))
                assert image.height()>=80 and image.width()>=76
                assert image.bottom()<label.top() and label.height()>=p.gallery.fontMetrics().height()
            assert p.gallery.viewport().height()>label.bottom()
            assert p.photo.height()>=140
    finally:w.close();h.close_service()
