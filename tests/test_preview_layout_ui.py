import json
from pathlib import Path
from PySide6.QtCore import QPoint
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QDialog, QPushButton
from test_production_ui import APP, seed, settle
from test_skill_jobs import result
from test_skill_jobs_ui import drain
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.importers import ImageInput
from xhs_assistant.skill_jobs import SkillJobs


def test_comparison_gallery_topics_and_preserved_actions(tmp_path, monkeypatch):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    prior_font=APP.font();APP.setFont(QFont('Microsoft YaHei', 10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;flow=ui.content_flow
    try:
        track,_,product,photos=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        detail=ui.service.detail(track,key)
        ui.service.import_images(track,key,detail['draft']['revision'],[ImageInput(p) for p in photos[:2]])
        ui.reload(key);settle(h);h.navigate('任务编排');w.resize(1440,980);w.show();APP.processEvents()
        flow.switch(0)
        assert ui.resample_button.isVisible()
        ui.copy.editors['topics'].setPlainText('银色耳饰, 日常搭配, 简约风')
        ui.copy.editors['body'].setPlainText('完整正文。\n'*40)
        APP.processEvents();flow.refresh();APP.processEvents()
        assert '#银色耳饰' in flow.preview_topics.text()
        for _ in range(4): APP.processEvents()
        flow.copy_preview.ensureWidgetVisible(flow.preview_topics);APP.processEvents()
        assert flow.preview_topics.visibleRegion().isEmpty() is False
        ui.copy.editors['topics'].clear();APP.processEvents();flow.refresh()
        assert flow.preview_topics.text()=='暂无话题'
        ui.copy.editors['body'].setPlainText('日常耳饰搭配。\n简简单单的一点银色光泽。')
        ui.copy.editors['topics'].setPlainText('银色耳饰, 日常搭配')
        APP.processEvents();flow.refresh();APP.processEvents()
        for _ in range(6): APP.processEvents()
        w.grab().save(str(tmp_path/'copy.png'))
        flow.switch(1);APP.processEvents();assert not ui.image_scroll.isVisible()
        flow.image_manager.click();APP.processEvents();assert ui.image_scroll.isVisible()
        flow.image_manager.click();APP.processEvents()
        flow.switch(2);APP.processEvents()
        ui.gallery.setCurrentRow(0);APP.processEvents()
        assert flow.clean_all.isVisible() and flow.clean_all.text().startswith('处理选中图片')
        assert sum(b.isVisible() and b.text().startswith('处理选中图片') for b in ui.findChildren(QPushButton))==1
        assert ui.image_file_tools.isHidden() and ui.image_order_tools.isHidden()
        assert not ui.single_processing.isVisible()
        assert ui.resample_button.isHidden()
        assert '尚未采用 AI 成品' in ui.large_preview.text()
        assert ui.gallery.item(0).icon().isNull()
        assert not ui.processing.retry.isEnabled()
        flow.switch(1);APP.processEvents()
        assert not ui.gallery.item(0).icon().isNull()
        service=SkillJobs(h.service);batch=service.prepare(track,key,{})
        panel=ui.skill_workspace;drain(panel);drain(panel)
        assert len(panel.rows)==4 and all(r['after'].text()=='等待生成' for r in panel.rows)
        result(service,batch);drain(panel);drain(panel);APP.processEvents()
        viewer=panel.card_grid
        assert viewer.gallery.count()==4 and viewer.stack.currentIndex()==0
        assert not viewer.previous.isEnabled()
        assert all(r['display_status']=='已生成' for r in panel.rows)
        assert '已有 AI 图 4 / 4' in panel.rows[0]['overview'].text()
        viewer.following.click();assert viewer.stack.currentIndex()==1
        panel.rows[1]['check'].setChecked(True)
        viewer.gallery.setCurrentRow(3);assert not viewer.following.isEnabled()
        assert panel.rows[1]['check'].isChecked() and '重做' in viewer.gallery.item(1).text()
        panel.next_pending();assert viewer.gallery.currentRow()==1
        viewer.gallery.setCurrentRow(3)
        panel.rows[1]['check'].setChecked(False)
        assert not panel.rows[0]['after'].source.isNull()
        panel.rows[0]['check'].setChecked(False)
        panel.reference_toggle.setChecked(True);panel.signature=(panel.signature[0],'changed','changed');panel.render()
        APP.processEvents();assert not panel.rows[0]['check'].isChecked()
        assert panel.card_grid.gallery.currentRow()==3
        assert panel.reference_toggle.isChecked();panel.reference_toggle.setChecked(False);APP.processEvents()
        w.grab().save(str(tmp_path/'images.png'))
        # Size changes must reflow existing controls, retaining user selection.
        for width in (1920,1180):
            w.resize(width,1080 if width==1920 else 860);APP.processEvents();APP.processEvents()
            assert not panel.rows[0]['check'].isChecked()
            assert panel.rows[-1]['card'].width() <= panel.scroll.viewport().width()
            if width==1920:
                card=panel.rows[-1]['card']
                assert card.mapTo(panel.scroll.viewport(),QPoint(0,card.height())).y() <= panel.scroll.viewport().height()
            w.grab().save(str(tmp_path/f'images-{width}.png'))
        w.resize(1920,1440)
        for _ in range(6): APP.processEvents()
        assert panel.rows[-1]['before'].height()>200
        last=panel.rows[-1]['card']
        assert panel.card_grid.gallery.geometry().right()<panel.card_grid.stack.geometry().left()
        assert panel.card_grid.gallery.isVisible()
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QEnterEvent
        from PySide6.QtCore import QPointF
        APP.sendEvent(panel.card_grid,QEnterEvent(QPointF(),QPointF(),QPointF()))
        assert panel.card_grid.previous.isVisible() and panel.card_grid.following.isVisible()
        APP.sendEvent(panel.card_grid,QEvent(QEvent.Leave))
        assert panel.card_grid.previous.isHidden()
        w.grab().save(str(tmp_path/'images-tall.png'))
        def inspect(dialog):
            following=next(b for b in dialog.findChildren(QPushButton) if b.text()=='下一张')
            following.click()
            from xhs_assistant.production_ui import ImagePreview
            assert len(dialog.findChildren(ImagePreview))==2
            assert Path(dialog.findChildren(ImagePreview)[0].current_path).as_posix().endswith(json.loads(batch['request'])['targets'][1]['path'])
            return QDialog.Accepted
        monkeypatch.setattr(QDialog,'exec',inspect)
        panel.compare(batch,json.loads(batch['request'])['targets'][0],1)
        panel.rows[0]['check'].setChecked(True)
        panel.feedback.setText('缩小耳饰比例');panel.copy_instruction(True)
        assert '仅重做' in APP.clipboard().text()
        panel.adopt();settle(h)
        assert len(h.service.query('SELECT * FROM skill_attempts WHERE adopted_version IS NOT NULL'))==0
        panel.rows[0]['check'].setChecked(False)
        panel.adopt();settle(h)
        assert len(h.service.query('SELECT * FROM skill_attempts WHERE adopted_version IS NOT NULL'))==4
        flow.switch(2);APP.processEvents();assert flow.clean_cards.isVisible() and not ui.image_scroll.isVisible()
        ui.gallery.setCurrentRow(1);APP.processEvents()
        assert ui.large_preview.current_path==str(ui.selected_slot()['path'])
        assert ui.gallery.item(1).text().endswith('已采用成品')
        w.grab().save(str(tmp_path/'clean-adopted.png'))
        flow.switch(1);APP.processEvents();assert not ui.image_scroll.isVisible()
    finally:
        w.close();h.close_service();APP.setFont(prior_font)
