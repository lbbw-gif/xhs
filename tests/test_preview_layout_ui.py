"""Actual combined layout and the preserved secondary v1 image viewer."""
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtWidgets import QDialog
from test_production_ui import APP,seed,settle
from test_skill_jobs import result
from test_skill_jobs_ui import drain
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.skill_jobs import SkillJobs
from xhs_assistant.topic_ui import TopicEditor
from content_fixtures import reviewed


def test_comparison_gallery_topics_and_preserved_actions(tmp_path,monkeypatch):
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;flow=ui.content_flow;p=flow.panel
    try:
        track,_,product,_=seed(h,tmp_path);key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(h);h.navigate('任务编排');w.show()
        topics=ui.copy.editors['topics'];assert isinstance(topics,TopicEditor) and topics.allow_add
        topics.setPlainText('银色耳饰,日常搭配,简约风');ui.copy.flush();flow.refresh()
        assert topics.names==['银色耳饰','日常搭配','简约风']
        topics.remove('简约风');assert topics.names==['银色耳饰','日常搭配']
        ui.copy.editors['body'].setPlainText('保留完整正文。\n'*40);ui.copy.flush()
        for width in (1180,1920):
            w.resize(width,900);APP.processEvents();APP.processEvents()
            # Initial copy has not been reviewed and no request is running.
            assert p.confirm_generate.isHidden() and p.stop_button.isHidden()
            assert p.generate.isVisible()
            from content_fixtures import visible_content_actions
            for control in visible_content_actions(p):
                assert w.rect().contains(control.mapTo(w,control.rect().bottomRight()))
            assert p.pages.count()==2 and p.gallery.count()==2
            w.grab().save(str(tmp_path/f'combined-{width}.png'))
        flow.switch(2);assert flow.index==0 and '审核' in flow.message.text()
        service=SkillJobs(h.service);batch=service.prepare(track,key,{});result(service,batch)
        panel=ui.skill_workspace;drain(panel);drain(panel)
        def inspect(dialog):
            assert panel.parentWidget() is dialog and not panel.adopt_button.isHidden()
            dialog.show();APP.processEvents()
            assert len(panel.rows)==2 and all(not r['after'].source.isNull() for r in panel.rows)
            panel.card_grid.gallery.setCurrentRow(1);assert panel.card_grid.stack.currentIndex()==1
            panel.rows[0]['check'].setChecked(True);assert panel.adoption_plan()[1]
            panel.rows[0]['check'].setChecked(False);assert not panel.adoption_plan()[1]
            dialog.hide();return QDialog.Accepted
        monkeypatch.setattr(QDialog,'exec',inspect);p.legacy_images()
        assert panel.parentWidget() is flow.images_page and panel.adopt_button.isHidden()
        panel.adopt();settle(h);assert all(s['adopted_version_id'] for s in ui.active_slots())
        assert not flow.state['images']
        reviewed(h.service,track,key,materialize=False);flow.switch(2)
        assert flow.index==2 and len(flow.clean_cards.rows)==2
        assert not h.service.query('SELECT * FROM image_jobs')
    finally:w.close();h.close_service()
