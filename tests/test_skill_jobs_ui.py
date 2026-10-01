import time
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtCore import Qt
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.skill_jobs_ui import ReferenceDialog
from test_production_ui import seed,settle
from test_skill_jobs import result

APP=QApplication.instance() or QApplication([])


def drain(panel):
    deadline=time.monotonic()+10
    panel.poll()
    while panel.future and not panel.future.done() and time.monotonic()<deadline:
        APP.processEvents();time.sleep(.01)
    panel.poll();APP.processEvents()


def test_workspace_batch_prepare_receive_no_focus_steal(tmp_path,monkeypatch):
    from PySide6.QtGui import QFont, QFontDatabase
    prior_font=APP.font()
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    window=MainWindow(Runtime(tmp_path/'data'));w=window.library;ui=w.production;panel=ui.skill_workspace
    try:
        track,_,product,_=seed(w,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'spread',5,2))
        ui.reload(keys[0]);settle(w)
        panel.prepare(True);assert '勾选' in panel.message.text()
        ui.check_tasks(True); confirmations=[]
        def confirm(dialog):confirmations.append(dialog.value());return QDialog.Accepted
        monkeypatch.setattr(ReferenceDialog,'exec',confirm)
        panel.prepare(True);settle(w)
        assert len(confirmations)==1
        service=SkillJobs(w.service);batches=service.batches();assert len(batches)==2
        selected=ui.detail['draft']['id'];title=ui.copy.editors['title'].toPlainText()
        for b in reversed(batches):result(service,b)
        drain(panel);drain(panel)
        assert ui.detail['draft']['id']==selected and ui.copy.editors['title'].toPlainText()==title
        assert len(panel.rows)==2 and all(r['check'].isChecked() for r in panel.rows)
        panel.copy_instruction();assert '$xhs-app-image-assistant' in APP.clipboard().text()
        assert all(b['state']=='awaiting_review' for b in service.batches())
        ui.check_tasks(False);ui.workspace_switch.setCurrentIndex(1);assert ui.workspaces.currentIndex()==1
        panel.feedback.setText('耳饰比例偏大');panel.copy_instruction(True);assert '仅重做' in APP.clipboard().text()
        w.navigate('任务编排');settle(w)
        window.resize(1180,800);window.show();APP.processEvents()
        window.grab().save(str(tmp_path/'skill-workspace.png'))
        assert panel.adopt_button.isVisible()
        assert all(ui.tasks.item(i).data(Qt.UserRole).get('skill_status') for i in range(ui.tasks.count()))
        def preview_dialog(dialog):
            from xhs_assistant.production_ui import ImagePreview
            assert len(dialog.findChildren(ImagePreview))==2
            dialog.show();APP.processEvents()
            dialog.grab().save(str(tmp_path/'skill-comparison.png'));dialog.hide()
            return QDialog.Accepted
        monkeypatch.setattr(QDialog,'exec',preview_dialog)
        b=service.batch(panel.batches.currentData())
        import json
        panel.compare(b,json.loads(b['request'])['targets'][0],1)
    finally:window.close();w.close_service();APP.setFont(prior_font)


def test_workspace_adopt_without_cleaner_keeps_ai_and_retry(tmp_path,monkeypatch):
    window=MainWindow(Runtime(tmp_path/'data'));w=window.library;ui=w.production;panel=ui.skill_workspace
    try:
        track,_,product,_=seed(w,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'spread',5,1))[0]
        ui.reload(key);settle(w);s=SkillJobs(w.service);b=s.prepare(track,key,{})
        result(s,b);drain(panel);drain(panel)
        monkeypatch.setattr('xhs_assistant.image_processing.ImageProcessing.settings',lambda _: {'executable':'','intensity':.1,'steps':50,'seed':1})
        panel.adopt();settle(w)
        assert 'AI 成品已采用' in panel.message.text() and '单独启动' in panel.message.text()
        assert w.service.query('SELECT * FROM image_jobs')==[]
        assert not ui.processing.running
        before=w.service.query('SELECT * FROM image_versions');assert len(before)==2
        panel.adopt();settle(w);assert w.service.query('SELECT * FROM image_versions')==before
    finally:window.close();w.close_service()
