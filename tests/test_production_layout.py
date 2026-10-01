from concurrent.futures import Future
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QComboBox
from tests.test_production_ui import APP,seed,settle
from xhs_assistant.app import MainWindow
from xhs_assistant.production_ui import PlanPreview
from xhs_assistant.storage import Runtime


def test_popup_creates_real_tasks_and_persists_copy(tmp_path,monkeypatch):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path);w.show();h.navigate('任务编排')
        h.service.save_product(track,'another',name='另一个商品');p.reload();settle(h)
        p.products.setCurrentIndex(p.products.findData(product));settle(h)
        assert p.new_note_button.text()=='新建笔记'
        assert h.tabs.indexOf(h.plan_form)==-1
        form=h.plan_form;form.mode.setCurrentIndex(1);form.quantity.setValue(2)
        assert form.findChildren(QComboBox)==[form.mode,form.material_mode]
        QTimer.singleShot(0,form.preview);p.new_note_button.click();settle(h)
        assert not form.isVisible() and h.navigation.current=='任务编排'
        assert len(p.service.list_drafts(track))==2 and '2 篇' in form.result.text()
        h.navigate('任务编排');p.tasks.setCurrentRow(0);settle(h)
        key=p.copy.key;p.copy.editors['title'].setPlainText('第二批保存验证')
        p.tasks.setCurrentRow(1);settle(h)
        assert p.copy.service.get(track,key)['current']['title']=='第二批保存验证'
        assert p.tasks.item(0,3).text()=='第二批保存验证'
        h.navigate('商品库');h.navigate('任务编排')
        assert p.tasks.count()==2
    finally:w.close();h.close_service()
    again=MainWindow(Runtime(tmp_path/'data'))
    try:
        settle(again.library)
        assert again.library.production.copy.service.get(track,key)['current']['title']=='第二批保存验证'
    finally:again.close();again.library.close_service()


def test_responsive_candidate_and_global_stop(tmp_path):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        p.service.create_plan(p.service.preview(track,product,'boost',None,2));p.reload();settle(h)
        w.resize(2100,1000);w.show();h.navigate('任务编排');APP.processEvents()
        assert p.upper.orientation()==Qt.Horizontal
        p.copy.show_candidate({'title':'候选文本'},'候选',True)
        candidate=p.copy.candidate_editors['title']
        original=p.copy.editors['title'].toPlainText()
        w.resize(1180,800);APP.processEvents();APP.processEvents()
        assert p.upper.orientation()==Qt.Horizontal and candidate.isVisible()
        assert not p.content_flow.copy_preview.isVisible()
        assert p.copy.editors['title'].toPlainText()==original
        p.editor_scroll.ensureWidgetVisible(p.copy.save_button);APP.processEvents()
        point=p.copy.save_button.mapTo(p.editor_scroll.viewport(),p.copy.save_button.rect().center())
        assert p.editor_scroll.viewport().rect().contains(point)
        editor=p.copy.editors['body'];editor.setFocus();APP.processEvents()
        body=editor.toPlainText();QTest.keyClick(editor,Qt.Key_Tab)
        assert editor.toPlainText()==body and not editor.hasFocus()
        assert p.tasks.viewport().rect().contains(p.tasks.visualRect(p.tasks.model().index(0,3)))
        p.processing.future=Future();p.processing.stop_button.setEnabled(True)
        p.processing.update_checked();h.navigate('商品库');APP.processEvents()
        assert h.processing_footer.isVisible()
        h.processing_footer_stop.click()
        assert p.processing.engine.stop.is_set() and not h.processing_footer_stop.isEnabled()
    finally:
        p.processing.future=None;w.close();h.close_service()


def test_new_note_cancel_and_busy_guard(tmp_path,monkeypatch):
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path);w.show();h.navigate('任务编排');form=h.plan_form
        form.mode.setCurrentIndex(1);form.quantity.setValue(3)
        QTimer.singleShot(0,form.reject);p.new_plan();settle(h)
        assert p.service.list_drafts(track)==[] and form.quantity.value()==3
        assert h.navigation.current=='任务编排'
        form.show();APP.processEvents();h.future=Future()
        form.reject();assert form.isVisible()
        form.close();assert form.isVisible()
        h.future=None;form.reject();assert not form.isVisible()
        monkeypatch.setattr(p,'flush_copy',lambda:False)
        p.new_plan();assert not form.isVisible()
    finally:h.future=None;w.close();h.close_service()
