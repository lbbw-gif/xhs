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
        form=h.plan_form;form.sync();form.quantity.setValue(2)
        assert form.findChildren(QComboBox)==[form.material_mode]
        QTimer.singleShot(0,form.preview);p.new_note_button.click();settle(h)
        assert not form.isVisible() and h.navigation.current=='任务编排'
        assert len(p.service.list_drafts(track))==2 and form.result.text()=='已创建 2 篇笔记。'
        assert p.queue_hint.text()=='已创建 2 篇笔记。'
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
        assert p.content_flow.panel.splitter.orientation()==Qt.Horizontal
        from test_codex_formal import fake,wait
        panel=p.content_flow.panel
        assert panel.candidates['title'].isHidden()  # No empty comparison before generation.
        panel.runtime.override,panel.runtime.generated_root=fake(tmp_path)
        panel.generate.click();wait(panel.runtime)
        candidate=p.content_flow.panel.candidates['title']
        original=p.copy.editors['title'].toPlainText()
        w.resize(1180,800);APP.processEvents();APP.processEvents()
        assert p.content_flow.panel.splitter.orientation()==Qt.Horizontal and candidate.isVisible()
        assert p.content_flow.panel.tasks_button.isVisible() and p.task_pane.isHidden()
        assert p.copy.editors['title'].toPlainText()==original
        assert p.copy.save_button.isHidden()
        p.content_flow.panel.stage_scroll.ensureWidgetVisible(p.copy.save_status);APP.processEvents()
        point=p.content_flow.primary.mapTo(w,p.content_flow.primary.rect().center())
        assert w.rect().contains(point)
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
        form.sync();form.quantity.setValue(3)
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


def test_new_note_settings_shared_across_products_and_restart(tmp_path):
    from xhs_assistant.library import Library
    from xhs_assistant.production import Production
    from PySide6.QtGui import QFontDatabase,QFont
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;p=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        other=h.service.save_product(track,'other-settings',name='其他商品')
        p.reload();settle(h);p.products.setCurrentIndex(p.products.findData(product));settle(h)
        p.service.save_creation_preferences(track,dict(mode='spread',target=12,quantity=1,material_mode='same',topic_quantity=[3,6]))
        f=h.plan_form;f.sync();f.quantity.setValue(2)
        f.material_mode.setCurrentIndex(1);f.topic_quantity.setValue((3,6))
        expected=p.service.creation_preferences(track)
        assert expected==dict(mode='spread',target=12,quantity=2,material_mode='mixed',topic_quantity=[3,6])
        p.products.setCurrentIndex(p.products.findData(other));settle(h);f.sync()
        assert f.quantity.value()==2
        assert not hasattr(f,'mode') and not hasattr(f,'target') and f.material_mode.currentData()=='mixed'
        assert f.topic_quantity.value()==(3,6)
        f.quantity.setValue(7);f.topic_quantity.setValue((4,8))
        p.products.setCurrentIndex(p.products.findData(product));settle(h);f.sync()
        assert f.quantity.value()==7 and f.topic_quantity.value()==(4,8)
        expected.update(quantity=7,topic_quantity=[4,8])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
        f.show();APP.processEvents();assert f.grab().save(str(tmp_path/'product-settings.png'))
        from PySide6.QtWidgets import QLabel
        for text,control in (('最少',f.topic_quantity.minimum),('最多',f.topic_quantity.maximum)):
            caption=next(x for x in f.topic_quantity.findChildren(QLabel) if x.text()==text)
            assert 0<=control.x()-(caption.x()+caption.width())<=8
        f.close()
    finally:w.close();h.close_service()
    runtime=Runtime(tmp_path/'data')
    try:
        service=Production(Library(runtime))
        assert service.creation_preferences(track)==expected
    finally:runtime.close()
