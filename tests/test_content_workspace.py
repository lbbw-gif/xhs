import json
import sqlite3
import pytest
from test_image_processing import scene, submit, success_runner
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime
from content_fixtures import live_ready, reviewed


def test_view_text_sources_and_remove_from_library(tmp_path, monkeypatch):
    from test_production_ui import APP, seed, settle
    from PySide6.QtWidgets import QCheckBox, QDialog, QMessageBox
    from xhs_assistant.app import MainWindow
    from xhs_assistant.importers import Candidate

    w=MainWindow(Runtime(tmp_path/'data'))
    host=w.library
    ui=host.production
    try:
        track,_,product,_=seed(host,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        source=Copywriting(host.service).get(track,key)['sources']['title']
        newer=host.service.save_note(track,source['note_id'],source['id'],'其他标题','其他正文','','')
        host.service.import_items(track,[Candidate('note','body','另篇标题','另篇正文',
            source_key='body',fingerprint='v1')])
        body_note=next(note for note in host.service.list_notes(track) if note['external_id']=='body')
        body,=host.service.note_versions(body_note['id'])
        host.service.db.submit(lambda c: c.execute(
            "UPDATE copy_drafts SET sources=json_set(sources,'$.body',?),body=? WHERE draft_id=?",
            (body['id'], body['body'], key))).result()
        host.refresh_all(track);settle(host)
        ui.reload(key);settle(host)
        host.navigate('任务编排')
        w.show()
        APP.processEvents()
        command=ui.content_flow.panel.source_actions['title']
        assert command.isEnabled()
        with monkeypatch.context() as patch:
            patch.setattr(ui.copy,'flush',lambda:False)
            command.click()
            assert host.navigation.current=='任务编排'
        ui.content_flow.panel.source_actions['body'].click()
        settle(host)
        assert host.versions[host.version.currentIndex()]['id']==body['id']
        assert host.note_text.toPlainText()==body['body'] and host.note_text.textCursor().position()==0
        assert host.navigate('任务编排')
        command.click()
        settle(host)
        assert host.versions[host.version.currentIndex()]['id']==source['id']
        assert host.note_title.selectedText()==source['title']

        def select_title(dialog):
            checks=dialog.findChildren(QCheckBox)
            assert not any(check.isChecked() for check in checks)
            next(check for check in checks if check.text()=='标题').setChecked(True)
            return QDialog.Accepted

        def remove(prompt):
            assert prompt.defaultButton().text()=='取消'
            assert '1 个引用所选素材的制作中任务' in prompt.text()
            next(b for b in prompt.buttons() if b.text()=='永久删除').click()

        monkeypatch.setattr(QDialog,'exec',select_title)
        monkeypatch.setattr(QMessageBox,'exec',remove)
        host.remove_source_button.click()
        settle(host)
        assert host.navigation.current=='对标笔记' and host.note_title.text()==''
        assert not ui.records and not ui.service.list_drafts(track)
        versions={item['id']:item for item in host.service.note_versions(source['note_id'])}
        assert versions[source['id']]['title']=='' and versions[newer]['title']=='其他标题'
        assert host.service.note_versions(body_note['id'])[0]['body']==body['body']
    finally:
        w.close()


def test_confirmation_revisions_restart_backup_and_delete(scene, tmp_path):
    runtime, lib, production, processing, track, key, settings = scene
    progress = ContentProgress(lib)
    assert not progress.state(track,key)['copy']
    progress.confirm(track,key,'copy',1)  # Explicit approval may keep valid original wording.
    with pytest.raises(ValueError,match='采用或导入'):progress.confirm(track,key,'image',1)
    Copywriting(lib).save(track,key,1,{'title':'已核对标题'})
    progress.confirm(track,key,'copy',2)
    reviewed(lib,track,key)
    assert progress.state(track,key)['copy'] and progress.state(track,key)['images']
    archive=tmp_path/'confirmed.zip'; lib.backup(archive);Library.restore(archive,tmp_path/'restored')
    restored=Runtime(tmp_path/'restored')
    try: assert ContentProgress(Library(restored)).state(track,key)['copy']
    finally: restored.close()
    Copywriting(lib).save(track,key,2,{'title':'修改标题'})
    assert not progress.state(track,key)['copy']
    with pytest.raises(ValueError,match='变化'):progress.confirm(track,key,'copy',1)
    with pytest.raises(ValueError,match='赛道'):progress.confirm('other',key,'copy',2)
    jobs=submit(scene);processing.run(jobs,settings,runner=success_runner)
    assert progress.state(track,key)['clean']
    detail=production.detail(track,key);slot=detail['slots'][0]
    production.set_active(track,key,detail['draft']['revision'],slot['id'],False)
    assert not progress.state(track,key)['clean']
    production.delete_tasks(track,[key])
    assert lib.query('SELECT * FROM content_confirmations')==[]
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_production_steps_use_real_services_and_isolate_notes(tmp_path,monkeypatch):
    from test_production_ui import APP, seed, settle
    from PySide6.QtWidgets import QDialog
    from PySide6.QtGui import QFont, QFontDatabase
    from xhs_assistant.app import MainWindow
    from xhs_assistant.content_unified_ui import LIVE_STAGE
    from xhs_assistant.skill_jobs import SkillJobs
    from test_skill_jobs import result
    from test_skill_jobs_ui import drain
    from xhs_assistant.image_processing import default_settings
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');APP.setFont(QFont('Microsoft YaHei',10))
    w=MainWindow(Runtime(tmp_path/'data'));h=w.library;ui=h.production;flow=ui.content_flow
    try:
        track,_,product,photos=seed(h,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'boost',None,2))
        ui.reload(keys[0]);settle(h);h.navigate('任务编排');w.resize(1440,980);w.show();APP.processEvents()
        assert [flow.buttons[i].text().splitlines()[0].split('  ')[1] for i in (0,2,3)]==['图文制作','去暗水印','成稿预览']
        assert not flow.state['copy']
        ui.copy.editors['title'].setPlainText('日常耳饰搭配');ui.copy.editors['body'].setPlainText('保留修改后的正文与话题。')
        flow.panel.confirm_current_copy();APP.processEvents()
        assert flow.index==0 and flow.state['copy'] and not flow.primary.isEnabled()
        assert ui.copy.service.get(track,keys[0])['current']['title']=='日常耳饰搭配'
        service=SkillJobs(h.service);batch=service.prepare(track,keys[0],{})
        result(service,batch);drain(ui.skill_workspace);drain(ui.skill_workspace)
        ui.skill_workspace.adopt();settle(h)
        assert not flow.state['images'] and not flow.state['clean']
        assert not h.service.query('SELECT * FROM image_jobs')
        APP.processEvents();w.grab().save(str(tmp_path/'images.png'))
        flow.confirm_images(dict(ui.detail['draft']));settle(h);APP.processEvents();assert flow.index==2, flow.message.text()
        w.grab().save(str(tmp_path/'clean.png'))
        fake=tmp_path/'fake.exe';fake.write_bytes(b'fixture')
        settings={**default_settings(),'executable':str(fake)}
        monkeypatch.setattr('xhs_assistant.image_processing.ImageProcessing.settings',lambda _:settings)
        monkeypatch.setattr('xhs_assistant.integrations.engine_session.EngineSession.__call__',lambda self,*a,**kw:success_runner(*a,**kw))
        flow.primary.click();settle(h)
        import time
        end=time.monotonic()+10
        while ui.processing.running and time.monotonic()<end:
            APP.processEvents();time.sleep(.02)
        APP.processEvents();flow.refresh()
        assert flow.state['clean'] and not flow.state['review']
        count = len(ui.active_slots())
        assert flow.primary.text() == '进入本地 Live'
        bar = flow.steps.layout()
        assert [bar.indexOf(flow.buttons[i]) for i in (0, 2, LIVE_STAGE, 3)] == [1, 3, 4, 5]
        assert not flow.buttons[3].isEnabled()
        flow.switch(3)
        assert flow.index == 2 and '请先生成' in flow.message.text()
        flow.switch(LIVE_STAGE)
        assert flow.live_preview.gallery.count() == count
        assert not flow.live_preview.play_button.isEnabled() and not flow.primary.isEnabled()
        flow.switch(2)
        exports = []

        def generate(service, selected_track, motion, progress):
            exports.append((selected_track, service.key, motion))
            if service.output.exists():
                return service.output, True, count
            progress(1, count)
            live_ready(h.service, selected_track, service.key, motion)
            return service.output, False, count

        monkeypatch.setattr('xhs_assistant.note_android_live.NoteAndroidLive.generate', generate)
        flow.primary.click()
        assert flow.index == LIVE_STAGE
        settle(h)
        assert not exports and not flow.live_open.isVisible() and not flow.primary.isEnabled()
        footer = flow.footer.layout()
        assert flow.live_export.isVisible() and footer.indexOf(flow.live_export) == footer.count() - 1
        assert flow.live_export.isEnabled() and flow.live_export.text() == '设置 Live 生成地址'
        flow.live_motion.setCurrentText('缓慢缩小')
        assert not exports and not flow.primary.isEnabled()
        assert '请设置统一地址或本篇地址' in flow.message.text()

        from xhs_assistant.capture_location_ui import LocationDialog
        from xhs_assistant.library import encode
        from xhs_assistant.photo_location import PhotoLocation, default_anchor, note_anchor
        location = PhotoLocation(120, 30, '测试地址')
        legacy_address = {'lng': 121, 'lat': 31, 'address': '旧版保存的地址'}
        h.service.db.set('photo_location:' + keys[1], encode(legacy_address))
        flow.refresh()
        with monkeypatch.context() as location_patch:
            def cancel_address(dialog):
                assert dialog.anchor == legacy_address and dialog.previous is None
                return QDialog.Rejected

            location_patch.setattr(LocationDialog, 'exec', cancel_address)
            ui.live_default_button.click()
            assert '统一地址' in flow.live_address.text()
            assert note_anchor(h.service, keys[0]) is None and default_anchor(h.service) == legacy_address

            def save_address(dialog):
                assert dialog.anchor is None and dialog.previous == legacy_address
                dialog.apply_location(location)
                return dialog.result()

            location_patch.setattr(LocationDialog, 'exec', save_address)
            flow.live_address.linkActivated.emit('edit')
            assert location.address in flow.live_address.text() and flow.live_export.isEnabled()
            assert flow.live_export.text().startswith('生成安卓 Live')
            assert default_anchor(h.service) == legacy_address
            assert note_anchor(h.service, keys[1]) == legacy_address
            assert not exports

            def clear_address(dialog):
                assert dialog.anchor['address'] == location.address and dialog.previous is None
                dialog.apply_location(None)
                return dialog.result()

            location_patch.setattr(LocationDialog, 'exec', clear_address)
            flow.live_address.linkActivated.emit('edit')
            assert '统一地址' in flow.live_address.text()
            assert note_anchor(h.service, keys[0]) is None and default_anchor(h.service) == legacy_address
        with monkeypatch.context() as failure_patch:
            def fail_generate(*args):
                assert note_anchor(h.service, keys[0]) == legacy_address
                raise ValueError('模拟 Live 生成失败')

            failure_patch.setattr('xhs_assistant.note_android_live.NoteAndroidLive.generate', fail_generate)
            flow.live_export.click()
            settle(h)
            assert flow.index == LIVE_STAGE and flow.live_export.isEnabled()
            assert '模拟 Live 生成失败' in flow.live_feedback.text()
        with monkeypatch.context() as location_patch:
            def change_default(dialog):
                dialog.apply_location(location)
                return dialog.result()
            location_patch.setattr(LocationDialog, 'exec', change_default)
            ui.live_default_button.click()
        assert location.address in ui.live_default_button.text()
        assert note_anchor(h.service, keys[0]) == legacy_address
        flow.live_export.click()
        settle(h)
        assert exports == [(track, keys[0], '缓慢缩小')]
        assert flow.index == 3 and ui.workspaces.currentIndex() == 3
        assert flow.live_export.isHidden() and flow.primary.text() == '确认成稿'
        flow.switch(LIVE_STAGE)
        assert flow.live_open.isVisible()
        assert flow.live_preview.gallery.count() == count and flow.live_preview.play_button.isEnabled()
        assert flow.live_preview.still.current_path.endswith('01_MP.jpg')
        flow.live_preview.gallery.setCurrentRow(1)
        assert flow.live_preview.still.current_path.endswith('02_MP.jpg')
        flow.live_motion.setCurrentText('缓慢放大')
        assert not flow.primary.isEnabled() and not flow.live_preview.play_button.isEnabled()
        flow.live_motion.setCurrentText('缓慢缩小')
        assert flow.primary.isEnabled()
        assert w.grab().save(str(tmp_path/'android-live.png'))
        assert f'已生成并回读 {count} 张' in flow.live_feedback.text()
        opened = []
        monkeypatch.setattr('xhs_assistant.content_unified_ui.QDesktopServices.openUrl',
                            lambda url: opened.append(url.toLocalFile()))
        flow.live_export.click()
        settle(h)
        assert flow.index == 3 and flow.live_export.isHidden()
        flow.switch(LIVE_STAGE)
        assert not opened and '已核对已有成品' in flow.live_feedback.text()
        assert flow.live_preview.still.current_path.endswith('02_MP.jpg')
        flow.live_open.click()
        assert opened == [(tmp_path/'data'/'cache'/'android-live'/keys[0]/'成品').as_posix()]
        flow.primary.click();assert flow.index==3
        preview = flow.review_preview
        assert not preview.issues.isVisible()
        assert preview.image.comparison
        preview.gallery.setCurrentRow(1)
        expected_path = str(ui.active_slots()[1]['path'])
        assert preview.image.current_path == expected_path
        preview.image.begin_compare()
        assert preview.image.current_path != expected_path
        preview.image.end_compare()
        assert preview.image.current_path == expected_path
        flow.refresh()
        assert preview.gallery.currentRow() == 1
        assert preview.image.current_path == expected_path
        with monkeypatch.context() as reveal_patch:
            from xhs_assistant import content_review_ui
            opened = []
            reveal_patch.setattr(content_review_ui.subprocess, 'Popen', opened.append)
            reveal_patch.setattr(content_review_ui.QDesktopServices, 'openUrl',
                                 lambda url: opened.append(url.toLocalFile()) or True)
            preview.open_directory.click()
            if content_review_ui.sys.platform == 'win32':
                assert opened == [f'explorer.exe /select,"{expected_path}"']
            else:
                assert opened == [str(ui.active_slots()[1]['path'].parent)]
        def inspect_zoom(dialog):
            from PySide6.QtWidgets import QPushButton, QScrollArea
            toggle = next(b for b in dialog.findChildren(QPushButton) if b.text() == '查看处理前')
            assert toggle.isEnabled()
            canvas = dialog.findChild(QScrollArea).widget()
            assert not canvas.pixmap().isNull()
            toggle.click(); assert toggle.text() == '返回最终图片'
            toggle.click(); assert toggle.text() == '查看处理前'
            return QDialog.Accepted
        with monkeypatch.context() as zoom_patch:
            zoom_patch.setattr(QDialog, 'exec', inspect_zoom)
            preview.enlarge()
        def open_confirmed_note():
            ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'))
            settle(h)
            flow.switch(3)
            assert ui.copy.key == keys[0]
        flow.primary.click();settle(h)
        assert ui.task_filter.currentData()=='制作中' and ui.copy.key==keys[1]
        assert ui.tasks.count()==1 and flow.index==0
        open_confirmed_note()
        assert flow.state['mobile_confirmed'] and 'queued' not in flow.state
        assert flow.mobile_dispatch.isVisible() and not hasattr(flow, 'web_queue')
        from image_menu_helpers import menu_action
        old_order = [s['id'] for s in ui.active_slots()]
        menu_action(preview.image_menu, 'cover', 1).trigger()
        settle(h)
        assert flow.index == 3 and ui.copy.key == keys[0]
        assert [s['id'] for s in ui.active_slots()] == [old_order[1], old_order[0], *old_order[2:]]
        assert all(flow.state[k] for k in ('copy', 'images', 'clean'))
        assert not flow.state['mobile_confirmed'] and not flow.state['review']
        assert flow.primary.text() == '确认成稿' and flow.primary.isEnabled()
        flow.primary.click();settle(h)
        assert ui.task_filter.currentData()=='制作中' and ui.copy.key==keys[1]
        open_confirmed_note()
        assert flow.state['mobile_confirmed'] and len(exports) == 2
        from xhs_assistant.mobile_distribution import MobileDistribution
        from xhs_assistant.mobile_distribution_ui import MobileDistributionDialog
        account_folder = tmp_path/'手机测试'
        account_folder.mkdir()
        MobileDistribution(h.service).save_account('手机测试', str(account_folder))
        MobileDistribution(h.service).save_account('备用手机')
        assert not list(account_folder.iterdir())
        from PySide6.QtCore import Qt
        def select_account(dialog):
            assert not dialog.confirm.isEnabled()
            dialog.accounts.item(0).setCheckState(Qt.Checked)
            assert dialog.confirm.isEnabled()
            dialog.accounts.item(1).setCheckState(Qt.Checked)
            assert dialog.accounts.item(0).checkState() == Qt.Unchecked
            dialog.accounts.item(0).setCheckState(Qt.Checked)
            assert dialog.accounts.item(1).checkState() == Qt.Unchecked
            assert w.grab().save(str(tmp_path/'mobile-distribution.png'))
            return QDialog.Accepted
        monkeypatch.setattr(MobileDistributionDialog, 'exec', select_account)
        for stage in (0, 2, LIVE_STAGE, 3):
            flow.switch(stage)
            assert flow.mobile_dispatch.isVisible() and flow.mobile_dispatch.isEnabled()
            assert flow.primary.isHidden()
        flow.switch(0)
        assert flow.index == 0 and flow.message.text() == '成稿已确认，请点击「分发到手机」扫码领取或写入同步目录。'
        flow.mobile_dispatch.click();settle(h)
        sent, = account_folder.iterdir()
        assert (sent/'发布文案.txt').is_file()
        dialog = MobileDistributionDialog(ui, MobileDistribution(h.service), '测试')
        assert '上次分发：20' in dialog.accounts.item(0).text()
        assert '上次分发：暂无记录' in dialog.accounts.item(1).text()
        dialog.close()
        assert not h.service.query('SELECT * FROM publication_queue')
        flow.switch(3)
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('all'));settle(h)
        ui.tasks.setCurrentRow(next(i for i in range(ui.tasks.count()) if ui.tasks.item(i).data(Qt.UserRole)['id']==keys[0]));settle(h)
        assert all(flow.state[k] for k in ('copy','images','clean','review'))
        assert 'queued' not in flow.state
        assert not h.service.query('SELECT * FROM publication_queue')
        assert not h.service.query('SELECT * FROM publication_records')
        w.grab().save(str(tmp_path/'review.png'))
        flow.switch(0);APP.processEvents();w.grab().save(str(tmp_path/'copy.png'))
        ui.copy.editors['title'].setPlainText('再次修改');APP.processEvents()
        assert not flow.state['copy'] and not flow.state['review']
        assert flow.mobile_dispatch.isHidden()
        assert ui.copy.flush()
        flow.refresh()
        assert flow.state['copy'] and not flow.state['review']
        def choose_history(dialog):
            from PySide6.QtWidgets import QComboBox, QPushButton
            versions = dialog.findChild(QComboBox)
            assert versions.count() > 1
            versions.setCurrentIndex(1)
            next(b for b in dialog.findChildren(QPushButton) if b.text()=='恢复此版本').click()
            return QDialog.Accepted
        monkeypatch.setattr(QDialog,'exec',choose_history)
        flow.copy_history();assert not flow.state['copy']
        from PySide6.QtCore import Qt
        other_row=next(i for i in range(ui.tasks.count()) if ui.tasks.item(i).data(Qt.UserRole)['id'] != keys[0])
        ui.tasks.setCurrentRow(other_row);settle(h);assert not flow.state['copy']
        assert not flow.state['images'] and not flow.state['clean']
        flow.switch(3);APP.processEvents()
        assert flow.index!=3 and ui.workspaces.currentIndex()==flow.index
        assert any(hint in flow.message.text() for hint in ('才能进入下一步', '两项完成后才能继续'))
        assert not preview.isVisible()
        ui.check_tasks(True);APP.processEvents()
        assert ui.workspaces.currentIndex()==flow.index and flow.primary.isVisible()
        assert ui.workspaces.count()==5 and not hasattr(ui, 'skill_prepare_checked')
        flow.switch(0); APP.processEvents()
        current=ui.copy.key; others=[r['id'] for r in ui.checked_tasks() if r['id']!=current]
        ui.copy.editors['title'].setPlainText('已核对第二篇')
        flow.panel.confirm_current_copy();settle(h);assert flow.index==0 and flow.state['copy']
        assert all(not flow.service.state(track,key)['copy'] for key in others)
        assert not ui.skill_workspace.prepare_button.isHidden()
        assert ui.processing.start.isHidden()
        w.grab().save(str(tmp_path/'batch.png'))
        ui.check_tasks(False);APP.processEvents()
        for width in (1440,1180):
            w.resize(width,850);APP.processEvents()
            for step in range(4):
                flow.switch(step);APP.processEvents()
                assert flow.primary.isVisible()
                assert ui.width() <= w.width()
                w.grab().save(str(tmp_path/f'{width}-step-{step}.png'))
        monkeypatch.setattr(ui,'flush_copy',lambda:False)
        old=flow.index;flow.switch(0);assert flow.index==old
    finally:settle(h);w.close();h.close_service()


def test_confirm_images_adopts_before_navigation_and_blocks_missing_results(tmp_path, monkeypatch):
    from test_production_ui import APP, seed, settle
    from test_skill_jobs_ui import drain
    from test_skill_jobs import result
    from xhs_assistant.app import MainWindow
    from xhs_assistant.skill_jobs import SkillJobs
    window=MainWindow(Runtime(tmp_path/'data'));h=window.library;ui=h.production;flow=ui.content_flow
    try:
        track,_,product,_=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        ui.reload(key);settle(h)
        ui.copy.editors['title'].setPlainText('已核对图片任务');ui.copy.flush();flow.panel.confirm_current_copy()
        flow.confirm_images(dict(ui.detail['draft']));assert flow.index==0 and '未生成' in flow.message.text()
        service=SkillJobs(h.service);batch=service.prepare(track,key,{})
        drain(ui.skill_workspace);drain(ui.skill_workspace)
        flow.confirm_images(dict(ui.detail['draft']));assert flow.index==0
        result(service,batch);drain(ui.skill_workspace);drain(ui.skill_workspace)
        ui.skill_workspace.rows[0]['check'].setChecked(True)
        APP.processEvents();assert not flow.primary.isEnabled()
        flow.confirm_images(dict(ui.detail['draft']));settle(h);assert flow.index==0 and not any(s['adopted_version_id'] for s in ui.active_slots())
        ui.skill_workspace.rows[0]['check'].setChecked(False)
        APP.processEvents();assert not ui.skill_workspace.adoption_plan()[1]
        with monkeypatch.context() as patch:
            def fail(*args):raise ValueError('模拟采用失败')
            patch.setattr(SkillJobs,'adopt',fail)
            flow.confirm_images(dict(ui.detail['draft']));settle(h);assert flow.index==0
        # A newer empty task must not block explicitly choosing this batch.
        service.prepare(track,key,{})
        drain(ui.skill_workspace);drain(ui.skill_workspace)
        ui.skill_workspace.batches.setCurrentIndex(ui.skill_workspace.batches.findData(batch['id']))
        flow.confirm_images(dict(ui.detail['draft']));settle(h);APP.processEvents()
        assert flow.index==2 and all(s['adopted_version_id'] for s in ui.active_slots())
        assert ui.large_preview.current_path==str(ui.selected_slot()['path'])
        assert not h.service.query('SELECT * FROM image_jobs')
        assert all(s['versions'][0]['origin']=='Skill AI 成品' for s in ui.active_slots())
    finally:window.close();h.close_service()


def test_partial_skill_adoption_then_cleaning_keeps_remaining_candidates(tmp_path):
    from test_production_ui import seed, settle
    from xhs_assistant.app import MainWindow
    from xhs_assistant.skill_jobs import SkillJobs
    from test_skill_jobs import result
    from xhs_assistant.image_processing import ImageProcessing, default_settings
    window=MainWindow(Runtime(tmp_path/'data'));h=window.library;ui=h.production
    try:
        track,_,product,_=seed(h,tmp_path)
        key=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        skill=SkillJobs(h.service);batch=skill.prepare(track,key,{})
        result(skill,batch);skill.scan()
        attempts=skill.attempts(batch['id'])
        selected=[(a['slot_id'],a['attempt']) for a in attempts]
        fake=tmp_path/'fake.exe';fake.write_bytes(b'fixture')
        settings={**default_settings(),'executable':str(fake)}
        processing=ImageProcessing(h.service)
        revision=ui.service.detail(track,key)['draft']['revision']
        with pytest.raises(ValueError,match='全部图片成品'):ContentProgress(h.service).confirm(track,key,'image',revision)
        with pytest.raises(ValueError,match='采用 AI 成品'):
            processing.submit_confirmed(track,key,revision,settings)
        assert not h.service.query('SELECT * FROM image_jobs')
        skill.adopt(batch['id'],selected[:1])
        revision=ui.service.detail(track,key)['draft']['revision']
        with pytest.raises(ValueError,match='全部图片成品'):ContentProgress(h.service).confirm(track,key,'image',revision)
        with pytest.raises(ValueError,match='审核确认'):processing.submit_confirmed(track,key,revision,settings)
        assert not h.service.query('SELECT * FROM image_jobs')
        skill.adopt(batch['id'],selected[1:])
        reviewed(h.service,track,key,materialize=False)
        revision=ui.service.detail(track,key)['draft']['revision']
        jobs=processing.submit_confirmed(track,key,revision,settings)['jobs']
        assert len(jobs)==2
        from xhs_assistant.library import sha
        chosen=next(a for a in attempts if a['slot_id']==jobs[0]['slot_id'])
        assert sha(jobs[0]['path'])==chosen['value']['sha256']
        current=next(s for s in ui.service.detail(track,key)['slots'] if s['id']==jobs[0]['slot_id'])
        assert jobs[0]['input_asset']!=current['source_asset_id']
        processing.run(jobs,settings,runner=success_runner)
        assert skill.batch(batch['id'])['expected_revision']==ui.service.detail(track,key)['draft']['revision']
        assert skill.attempts(batch['id'])[0]['processing_job'] or skill.attempts(batch['id'])[1]['processing_job']
        state=ContentProgress(h.service).state(track,key)
        assert state['images'] and state['clean'] and state['processed']==2
        revision=ui.service.detail(track,key)['draft']['revision']
        pending=processing.submit_confirmed(track,key,revision,settings)
        assert len(pending['jobs'])==0 and pending['skipped']==2
        processing.run(pending['jobs'],settings,runner=success_runner)
        assert ContentProgress(h.service).state(track,key)['clean']
    finally:window.close();h.close_service()


def test_schema14_upgrade_adds_confirmation_table_and_preserves_content(tmp_path):
    from xhs_assistant.production import Production
    from xhs_assistant.importers import Candidate
    root=tmp_path/'migration';runtime=Runtime(root);lib=Library(runtime)
    track=lib.save_track('测试');product=lib.save_product(track,'migration-product')
    lib.import_items(track,[Candidate('note','n','旧标题','旧正文',source_key='n',fingerprint='v1')])
    key=Production(lib).create_plan(Production(lib).preview(track,product,'boost',None,1))[0]
    lib.db.submit(lambda c:c.execute('DROP TABLE content_confirmations')).result()
    lib.db.submit(lambda c:(c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=14'))).result()
    runtime.close()
    again=Runtime(root)
    try:
        library=Library(again)
        from xhs_assistant.storage import SCHEMA_VERSION
        assert library.query('PRAGMA user_version')[0]['user_version']==SCHEMA_VERSION
        assert Copywriting(library).get(track,key)['current']['title']=='旧标题'
        assert library.query('SELECT * FROM content_confirmations')==[]
        assert list((root/'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'))
    finally:again.close()


def test_topic_completion_updates_without_recreating_popup():
    from test_production_ui import APP
    from xhs_assistant.topic_ui import TopicEditor
    from PySide6.QtWidgets import QCompleter
    editor=TopicEditor();editor.show();editor.input.setText('保留正在输入的词')
    try:
        original=editor.input.completer()
        for i in range(100):
            editor.set_suggestions([f'耳饰{i}',f'搭配{i}']);APP.processEvents()
            assert editor.input.completer() is original
        assert len(editor.findChildren(QCompleter))==1
        assert editor.input.text()=='保留正在输入的词'
        assert original.model().stringList()==['耳饰99','搭配99']
    finally:editor.close()
