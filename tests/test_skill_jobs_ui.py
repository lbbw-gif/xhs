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
from content_fixtures import reviewed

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
        ui.copy.editors['title'].setPlainText('已核对标题');ui.copy.flush()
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
        assert len(panel.rows)==2 and all(not r['check'].isChecked() for r in panel.rows)
        panel.copy_instruction();assert '$xhs-app-image-assistant' in APP.clipboard().text()
        assert all(b['state']=='awaiting_review' for b in service.batches())
        ui.check_tasks(False);ui.workspace_switch.setCurrentIndex(1);assert ui.workspaces.currentIndex()==0
        panel.rows[0]['check'].setChecked(True)
        panel.feedback.setText('耳饰比例偏大');panel.copy_instruction(True);assert '仅重做' in APP.clipboard().text()
        w.navigate('任务编排');settle(w)
        window.resize(1180,800);window.show();APP.processEvents()
        window.grab().save(str(tmp_path/'skill-workspace.png'))
        assert panel.adopt_button.isHidden()
        from content_fixtures import visible_content_actions
        assert len(visible_content_actions(ui.content_flow.panel))==1
        assert ui.content_flow.panel.resample_menu.actions()
        assert ui.image_file_tools.isHidden() and ui.image_order_tools.isHidden()
        assert ui.image_scroll.isHidden() and not hasattr(ui.content_flow,'image_manager')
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

def test_reopen_restores_adopted_batch_attempt_after_cleaning(tmp_path):
    import json
    from PIL import Image
    from xhs_assistant.storage import write_json
    from xhs_assistant.library import sha
    from xhs_assistant.image_processing import ImageProcessing,default_settings
    from test_image_processing import success_runner
    root=tmp_path/'persisted'
    window=MainWindow(Runtime(root));host=window.library;ui=host.production
    try:
        track,_,product,_=seed(host,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        from xhs_assistant.copywriting import Copywriting
        Copywriting(host.service).save(track,key,1,{'title':'已核对标题'})
        service=SkillJobs(host.service);batch=service.prepare(track,key,{})
        value=result(service,batch);service.receive(batch['id'])
        service.adopt(batch['id'],[(a['slot_id'],1) for a in service.attempts(batch['id'])])
        for item in value['items']:
            out=service.directory(batch)/'output'/(item['slot_id']+'-2.png');Image.new('RGB',(50,70),'yellow').save(out)
            item['attempts'].append({**item['attempts'][0],'attempt':2,'output':out.relative_to(service.directory(batch)).as_posix(),'sha256':sha(out)})
        write_json(service.directory(batch)/'result.json',value);service.receive(batch['id'])
        service.prepare(track,key,{})
        processor=ImageProcessing(host.service);exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture');settings={**default_settings(),'executable':str(exe)}
        detail=service.production.detail(track,key)
        reviewed(host.service,track,key,materialize=False)
        jobs=processor.submit_adopted(track,key,detail['draft']['revision'],[s['id'] for s in detail['slots']],settings)['jobs']
        processor.run(jobs,settings,runner=success_runner)
    finally:settle(host);window.close();host.close_service()
    window=MainWindow(Runtime(root));host=window.library;ui=host.production;panel=ui.skill_workspace
    try:
        host.refresh_all(track);settle(host);ui.reload(key);settle(host);drain(panel);drain(panel)
        ui.content_flow.switch(1)
        assert panel.batches.currentData()==batch['id']
        assert all(r['combo'].currentData()==1 for r in panel.rows)
        assert all(not r['check'].isChecked() for r in panel.rows)
        panel.rows[0]['combo'].setCurrentIndex(panel.rows[0]['combo'].findData(2))
        drain(panel);assert panel.rows[0]['combo'].currentData()==2
        ui.content_flow.switch(2)
        card=ui.content_flow.clean_cards.rows[0];picture=card['picture']
        assert picture.comparison and picture.comparison[0]==str(card['original'])
        picture.begin_compare();assert picture.current_path==str(card['original'])
        picture.end_compare();assert picture.current_path==str(card['slot']['path'])
        ui.content_flow.switch(1)
        assert panel.rows[0]['combo'].currentData()==2
        assert all(not r['after'].source.isNull() for r in panel.rows)
        ui.content_flow.switch(2);cards=ui.content_flow.clean_cards
        assert cards.notice.isHidden()
        ui.content_flow.switch(3);assert ui.content_flow.index==3
        service=SkillJobs(host.service);new=service.prepare(track,key,{})
        result(service,new);service.receive(new['id'])
        target=ui.active_slots()[0]['id'];service.adopt(new['id'],[(target,1)])
        reviewed(host.service,track,key,materialize=False)
        ui.update_media_record(service.production.detail(track,key));ui.content_flow.refresh()
        assert '图 1：' in cards.notice.text() and not cards.notice.isHidden()
        assert ui.content_flow.index==2
        ui.content_flow.buttons[3].click();assert ui.content_flow.index==2
        assert '图 1' in ui.content_flow.message.text() and '不能进入下一步' in ui.content_flow.message.text()
        ui.workspace_switch.setCurrentIndex(3);assert ui.workspace_switch.currentIndex()==2
        from xhs_assistant.review import Review
        assert Review(host.service).preview(track,key)['errors']
        assert cards.rows[0]['status'].text()=='此版本尚未去暗水印'
        assert all(r['status'].text()=='本地处理完成' for r in cards.rows[1:])
        current=service.production.detail(track,key);processor=ImageProcessing(host.service)
        jobs=processor.submit_adopted(track,key,current['draft']['revision'],[target],settings)['jobs']
        processor.run(jobs,settings,runner=success_runner)
        ui.update_media_record(service.production.detail(track,key));ui.content_flow.refresh()
        assert cards.notice.isHidden()
        assert all(r['status'].text()=='本地处理完成' for r in cards.rows)
        ui.content_flow.switch(3);assert ui.content_flow.index==3

    finally:settle(host);window.close();host.close_service()

def test_redo_selection_and_returned_version_block_default_adoption(tmp_path):
    from PIL import Image
    from xhs_assistant.storage import write_json
    from xhs_assistant.library import sha
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production;panel=ui.skill_workspace;flow=ui.content_flow
    try:
        track,_,product,_=seed(host,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'spread',5,2))
        ui.reload(keys[0]);settle(host)
        ui.copy.editors['title'].setPlainText('已核对标题');ui.copy.flush();flow.switch(1)
        flow.panel.confirm_current_copy()
        service=SkillJobs(host.service);batch=service.prepare(track,keys[0],{})
        value=result(service,batch)
        # A partially returned package must not adopt even its available image.
        import copy
        full_items=copy.deepcopy(value['items'])
        value['items'][1].update(status='pending',attempts=[])
        write_json(service.directory(batch)/'result.json',value)
        drain(panel);drain(panel);flow.refresh()
        assert not flow.primary.isEnabled() and '1 张图片未生成' in panel.adoption_plan()[1]
        flow.advance();settle(host)
        assert not any(s['adopted_version_id'] for s in ui.active_slots())
        value['items']=full_items;write_json(service.directory(batch)/'result.json',value)
        drain(panel);drain(panel);flow.refresh()
        assert not flow.primary.isEnabled() and not panel.adoption_plan()[1]
        panel.rows[0]['check'].setChecked(True);APP.processEvents()
        assert not flow.primary.isEnabled() and '取消勾选' in panel.adoption_plan()[1]
        panel.feedback.setText('调整比例');panel.copy_instruction(True)
        assert full_items[0]['slot_id'] in APP.clipboard().text()
        ui.reload(keys[1]);settle(host);ui.reload(keys[0]);settle(host);drain(panel)
        flow.switch(1)
        assert panel.rows[0]['check'].isChecked()
        item=full_items[0];out=service.directory(batch)/'output'/'redo.png'
        Image.new('RGB',(50,70),'green').save(out)
        item['attempts'].append({**item['attempts'][0],'attempt':2,'output':'output/redo.png','sha256':sha(out)})
        write_json(service.directory(batch)/'result.json',value)
        drain(panel);drain(panel);APP.processEvents()
        assert panel.rows[0]['combo'].currentData()==2
        assert panel.rows[0]['check'].isChecked() and not flow.primary.isEnabled()
        flow.confirm_images(dict(ui.detail['draft']));settle(host);assert flow.index==0
        panel.rows[0]['check'].setChecked(False);APP.processEvents()
        assert not panel.adoption_plan()[1]
        flow.confirm_images(dict(ui.detail['draft']));settle(host)
        assert flow.index==2
        attempts=service.attempts(batch['id'])
        assert next(a for a in attempts if a['slot_id']==item['slot_id'] and a['attempt']==2)['adopted_version']
        assert not next(a for a in attempts if a['slot_id']==item['slot_id'] and a['attempt']==1)['adopted_version']
    finally:window.close();host.close_service()
