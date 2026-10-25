import json
from pathlib import Path
from threading import Event
import time
import pytest
from PIL import Image
from xhs_assistant.image_processing import ImageProcessing, default_settings
from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.library import Library
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime
from content_fixtures import reviewed


@pytest.fixture
def scene(tmp_path):
    runtime = Runtime(tmp_path/'data'); lib = Library(runtime); p = Production(lib)
    track = lib.save_track('耳饰'); product = lib.save_product(track, '1')
    photo = tmp_path/'input.png'; Image.new('RGB',(64,80),'red').save(photo)
    lib.import_items(track,[Candidate('note','n','标题','正文',images=[ImageInput(str(photo))],source_key='n',fingerprint='1')])
    draft = p.create_plan(p.preview(track,product,'boost',None,1))[0]
    exe = tmp_path/'fake.exe'; exe.write_bytes(b'fixture')
    settings = {**default_settings(),'executable':str(exe)}
    yield runtime, lib, p, ImageProcessing(lib), track, draft, settings
    runtime.close()


def submit(scene):
    _,lib,p,s,t,d,v = scene
    from content_fixtures import reviewed
    reviewed(lib,t,d)
    detail = p.detail(t,d)
    return s.submit(t,d,detail['draft']['revision'],[detail['slots'][0]['id']],v)


def success_runner(exe,requests,directory,event,**kw):
    for request in requests:
        assert request['mode']=='ctrlregen' and request['score_synthid'] is False and request['generate_report'] is False
        output=Path(request['output_dir'])/'done.png'; output.parent.mkdir(parents=True)
        Image.new('RGB',(64,80),'blue').save(output)
        event({'event':'stage','task_id':request['task_id'],'message':'处理中'})
        event({'event':'complete','task_id':request['task_id'],'result':{
            'task_status':'succeeded','mode':'ctrlregen','output_path':str(output)}})


def test_success_updates_current_and_backup_restores_result(scene,tmp_path):
    r,lib,p,s,t,d,v=scene; jobs=submit(scene); before=p.detail(t,d)
    s.run(jobs,v,runner=success_runner); job=s.jobs(t,d)[0]
    assert job['state']=='succeeded'
    after=p.detail(t,d)
    assert after['draft']['revision']==before['draft']['revision']+1
    assert after['slots'][0]['adopted_version_id']==job['output_version']
    s.adopt(t,d,after['draft']['revision'],job['id'])
    assert p.detail(t,d)['slots'][0]['adopted_version_id']==job['output_version']
    archive=tmp_path/'backup.zip'; lib.backup(archive); Library.restore(archive,tmp_path/'restored')
    restored=Runtime(tmp_path/'restored')
    try:
        sl=ImageProcessing(Library(restored)); assert sl.jobs(t,d)[0]['output_version']==job['output_version']
        assert Library(restored).audit_assets()['damaged']==[]
    finally: restored.close()


def test_changed_input_rejects_adoption_but_preserves_result(scene,tmp_path):
    _,lib,p,s,t,d,v=scene; jobs=submit(scene)
    photo=tmp_path/'new.png'; Image.new('RGB',(64,80),'green').save(photo)
    p.import_images(t,d,1,[ImageInput(str(photo))],[jobs[0]['slot_id']])
    s.run(jobs,v,runner=success_runner)
    job=s.jobs(t,d)[0]
    with pytest.raises(ValueError,match='输入图片已改变'): s.adopt(t,d,2,job['id'])
    assert job['state']=='succeeded' and p.detail(t,d)['slots'][0]['adopted_version_id']!=job['output_version']


def test_missing_result_partial_and_retry_do_not_lose_success(scene):
    _,lib,p,s,t,d,v=scene
    first=submit(scene); s.run(first,v,runner=success_runner)
    second=submit(scene)
    s.run(second,v,runner=lambda *a,**k: None)
    assert [j['state'] for j in s.jobs(t,d)]==['failed','succeeded']
    retry=submit(scene); s.run(retry,v,runner=success_runner)
    assert [j['state'] for j in s.jobs(t,d)]==['succeeded','failed','succeeded']


@pytest.mark.parametrize('status,path_kind',[('partial','valid'),('succeeded','missing'),('succeeded','outside'),('succeeded','corrupt')])
def test_invalid_output_is_not_registered(scene,tmp_path,status,path_kind):
    _,lib,p,s,t,d,v=scene; jobs=submit(scene)
    def runner(exe,requests,directory,event,**kw):
        req=requests[0]; path=(tmp_path/'outside.png') if path_kind=='outside' else Path(req['output_dir'])/'bad.png'
        path.parent.mkdir(parents=True,exist_ok=True)
        if path_kind=='corrupt': path.write_text('not an image')
        elif path_kind!='missing': Image.new('RGB',(64,80)).save(path)
        event({'event':'complete','task_id':req['task_id'],'result':{'task_status':status,'mode':'ctrlregen','output_path':str(path)}})
    s.run(jobs,v,runner=runner)
    assert s.jobs(t,d)[0]['state']=='failed'
    assert len(p.detail(t,d)['slots'][0]['versions'])==1  # Only the explicitly imported test product remains.


def test_pending_blocks_duplicate_and_restart_marks_interrupted(scene):
    runtime,lib,p,s,t,d,v=scene; submit(scene)
    with pytest.raises(ValueError,match='已有图片批次'): submit(scene)
    root=runtime.root; runtime.close(); reopened=Runtime(root)
    try: assert ImageProcessing(Library(reopened)).jobs(t,d)[0]['state']=='interrupted'
    finally: reopened.close()


def test_processing_ui_keeps_copy_and_task_editing_available(tmp_path,monkeypatch):
    from test_production_ui import APP,seed,settle
    from xhs_assistant.app import MainWindow
    from PySide6.QtGui import QCloseEvent
    window=MainWindow(Runtime(tmp_path/'ui')); host=window.library; ui=host.production
    gate=Event(); entered=Event()
    try:
        t,_,product,_=seed(host,tmp_path)
        ui.service.create_plan(ui.service.preview(t,product,'boost',None,2)); ui.reload(); settle(host)
        reviewed(host.service,t,ui.detail['draft']['id']);ui.render_detail(ui.service.detail(t,ui.detail['draft']['id']))
        exe=tmp_path/'fake.exe'; exe.write_bytes(b'fixture')
        ui.processing.service.save_settings({**default_settings(),'executable':str(exe)})
        original=ImageProcessing.run
        def slow(self,jobs,settings,notify):
            entered.set(); gate.wait(5); return original(self,jobs,settings,notify,runner=success_runner)
        monkeypatch.setattr(ImageProcessing,'run',slow)
        window.showMaximized(); host.tabs.setCurrentWidget(ui)
        ui.processing.submit(False); settle(host); assert entered.wait(2)
        assert ui.processing.running and ui.copy.editors['body'].isEnabled() and ui.tasks.isEnabled()
        event=QCloseEvent(); window.closeEvent(event); assert not event.isAccepted()
        host.use_directory(tmp_path/'must-not-open'); assert not (tmp_path/'must-not-open').exists()
        ui.copy.editors['body'].setPlainText('处理中仍然可编辑')
        assert ui.copy.flush()
        ui.tasks.setCurrentRow(1); settle(host); other=ui.detail['draft']['id']
        gate.set(); deadline=time.monotonic()+5
        while ui.processing.running and time.monotonic()<deadline: APP.processEvents(); time.sleep(.02)
        assert not ui.processing.running and ui.detail['draft']['id']==other
        assert ui.processing.records==[]
    finally:
        gate.set()
        if ui.processing.future: ui.processing.future.result(timeout=5); ui.processing.poll()
        window.close(); host.close_service()


def test_preview_and_adoption_follow_thumbnail_instead_of_last_job(tmp_path):
    from test_production_ui import APP, seed, settle
    from xhs_assistant.app import MainWindow
    window=MainWindow(Runtime(tmp_path/'ui')); host=window.library; ui=host.production
    try:
        track,_,product,photos=seed(host,tmp_path)
        draft=ui.service.create_plan(ui.service.preview(track,product,'boost',None,1))[0]
        # Three image positions; only the first two are processed.
        ui.service.import_images(track,draft,1,[ImageInput(photos[2])])
        ui.reload(draft); settle(host)
        slots=ui.active_slots(); ids=[s['id'] for s in slots]
        exe=tmp_path/'fake.exe'; exe.write_bytes(b'fixture')
        settings={**default_settings(),'executable':str(exe)}
        service=ui.processing.service
        reviewed(host.service,track,draft)
        jobs=service.submit(track,draft,2,ids[:2],settings)
        def distinct_runner(exe,requests,directory,event,**kw):
            for index,request in enumerate(requests):
                output=Path(request['output_dir'])/'done.png'; output.parent.mkdir(parents=True)
                Image.new('RGB',(70,80),['yellow','purple'][index]).save(output)
                event({'event':'complete','task_id':request['task_id'],'result':{
                    'task_status':'succeeded','mode':'ctrlregen','output_path':str(output)}})
        service.run(jobs,settings,runner=distinct_runner)
        ui.update_media_record(ui.service.detail(track,draft))
        panel=ui.processing
        for index in (1,0,1,0):
            ui.gallery.setCurrentRow(index); APP.processEvents()
            assert panel.jobs.count()==1 and panel.selected()['slot_id']==ids[index]
            panel.preview(False)
            assert ui.large_preview.current_path==str(slots[index]['path'])
            panel.preview(True)
            output=host.service.query('SELECT asset_id FROM image_versions WHERE id=?',(panel.selected()['output_version'],))[0]
            assert ui.large_preview.current_path==str(host.service.paths([output['asset_id']])[0])
        ui.gallery.setCurrentRow(2); APP.processEvents()
        before=ui.large_preview.current_path
        assert panel.jobs.count()==0 and panel.selected() is None
        panel.preview(False); panel.preview(True); panel.adopt()
        assert ui.large_preview.current_path==before and '暂无处理记录' in panel.message.text()
        # Keep an explicitly selected earlier attempt through a background refresh.
        retry=service.submit(track,draft,ui.service.detail(track,draft)['draft']['revision'],[ids[0]],settings); service.run(retry,settings,runner=success_runner)
        ui.update_media_record(ui.service.detail(track,draft)); ui.gallery.setCurrentRow(0); panel.refresh()
        assert panel.jobs.count()==2
        panel.jobs.setCurrentIndex(1); chosen=panel.selected()['id']; panel.refresh()
        assert panel.selected()['id']==chosen
        # Selecting a history record does not silently change the main draft preview.
        assert ui.large_preview.current_path == str(ui.selected_slot()['path'])
        # Reordering changes the thumbnail index, not the image identity.
        ui.edit('reorder',ids[::-1]); settle(host)
        assert ui.selected_slot()['id']==ids[0] and panel.selected()['slot_id']==ids[0]
        result=panel.selected()['output_version']; ui.versions.setCurrentIndex(ui.versions.findData(result)); ui.adopt(); settle(host)
        detail=ui.service.detail(track,draft)
        assert next(s for s in detail['slots'] if s['id']==ids[0])['adopted_version_id']==result
        assert next(s for s in detail['slots'] if s['id']==ids[1])['adopted_version_id']==next(j['output_version'] for j in service.jobs(track,draft) if j['slot_id']==ids[1])
    finally: window.close(); host.close_service()


def test_three_redos_use_production_original_and_keep_adoption_guard(scene,tmp_path):
    _,lib,p,s,t,d,v=scene
    photo=tmp_path/'production.png'; Image.new('RGB',(64,80),'orange').save(photo)
    slot=p.detail(t,d)['slots'][0]
    p.import_images(t,d,1,[ImageInput(str(photo))],[slot['id']])
    original=p.detail(t,d)['slots'][0]; original_asset=original['versions'][0]['asset_id']
    for _ in range(3):
        detail=p.detail(t,d); current=detail['slots'][0]['adopted_version_id']
        jobs=submit(scene)
        assert jobs[0]['input_asset']==original_asset and jobs[0]['input_version']==current
        assert jobs[0]['parameters']['original_version']==original['adopted_version_id']
        s.run(jobs,v,runner=success_runner)
        job=s.jobs(t,d)[0]; s.adopt(t,d,detail['draft']['revision'],job['id'])
    jobs=submit(scene)
    replacement=tmp_path/'replacement.png'; Image.new('RGB',(64,80),'pink').save(replacement)
    revision=p.detail(t,d)['draft']['revision']
    p.import_images(t,d,revision,[ImageInput(str(replacement))],[slot['id']])
    s.run(jobs,v,runner=success_runner)
    with pytest.raises(ValueError,match='输入图片已改变'): s.adopt(t,d,revision+1,s.jobs(t,d)[0]['id'])
    next_jobs=submit(scene)
    assert next_jobs[0]['input_asset']!=original_asset
    s.run(next_jobs,v,runner=lambda *a,**k:None)


def test_legacy_chain_follows_input_not_reference_and_rejects_cycle(scene,tmp_path):
    _,lib,p,s,t,d,v=scene; slot=p.detail(t,d)['slots'][0]
    photo=tmp_path/'production.png'; Image.new('RGB',(64,80),'orange').save(photo)
    p.import_images(t,d,1,[ImageInput(str(photo))],[slot['id']])
    original=p.detail(t,d)['slots'][0]; asset=original['versions'][0]['asset_id']
    jobs=submit(scene); s.run(jobs,v,runner=success_runner); first=s.jobs(t,d)[0]
    # Remove new provenance to model a genuine 0.4.1 processing record.
    lib.db.submit(lambda c:c.execute('UPDATE image_jobs SET parameters=? WHERE id=?',(json.dumps(v),first['id']))).result()
    s.adopt(t,d,2,first['id'])
    second=submit(scene); s.run(second,v,runner=success_runner); latest=s.jobs(t,d)[0]
    first_asset=lib.query('SELECT asset_id FROM image_versions WHERE id=?',(first['output_version'],))[0]['asset_id']
    lib.db.submit(lambda c:c.execute('UPDATE image_jobs SET parameters=?,input_asset=? WHERE id=?',
        (json.dumps(v),first_asset,latest['id']))).result()
    s.adopt(t,d,3,latest['id'])
    assert s.original_input(p.detail(t,d)['slots'][0])==(asset,original['adopted_version_id'])
    output_asset=lib.query('SELECT asset_id FROM image_versions WHERE id=?',(latest['output_version'],))[0]['asset_id']
    lib.db.submit(lambda c:c.execute('UPDATE image_jobs SET input_version=?,input_asset=? WHERE id=?',
        (latest['output_version'],output_asset,latest['id']))).result()
    with pytest.raises(ValueError,match='循环'): submit(scene)


def test_hold_compare_mouse_keyboard_focus_loss_and_switch(tmp_path):
    from test_production_ui import APP
    from xhs_assistant.production_ui import ImagePreview
    from PySide6.QtCore import Qt,QEvent,QPoint
    from PySide6.QtTest import QTest
    before=tmp_path/'before.png'; after=tmp_path/'after.png'; other=tmp_path/'other.png'
    for path,color in [(before,'red'),(after,'blue'),(other,'green')]: Image.new('RGB',(80,100),color).save(path)
    preview=ImagePreview(); preview.resize(300,300); preview.show(); APP.processEvents()
    try:
        preview.set_comparison(before,after)
        QTest.mousePress(preview,Qt.LeftButton,pos=QPoint(100,100))
        assert preview.comparing and preview.current_path==str(before)
        preview.set_comparison(before,after)  # Background refresh must not cancel an active hold.
        assert preview.comparing
        QTest.mouseRelease(preview,Qt.LeftButton,pos=QPoint(-5,-5))
        assert not preview.comparing and preview.current_path==str(after)
        QTest.keyPress(preview,Qt.Key_Space); assert preview.current_path==str(before)
        QTest.keyRelease(preview,Qt.Key_Space); assert preview.current_path==str(after)
        for event in (QEvent.WindowDeactivate,QEvent.UngrabMouse,QEvent.FocusOut):
            preview.begin_compare(); APP.sendEvent(preview,QEvent(event))
            assert not preview.comparing and preview.current_path==str(after)
        preview.begin_compare(); preview.display(other)
        QTest.mouseRelease(preview,Qt.LeftButton)
        assert preview.current_path==str(other) and preview.comparison is None
        preview.set_comparison(before,after); preview.begin_compare(); preview.hide()
        assert not preview.comparing and preview.current_path==str(after)
    finally: preview.close()


def test_redo_dialog_submits_new_parameters_without_changing_defaults(tmp_path,monkeypatch):
    from test_production_ui import APP,seed,settle
    from xhs_assistant.app import MainWindow
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDoubleSpinBox,QDialogButtonBox,QApplication
    window=MainWindow(Runtime(tmp_path/'ui')); host=window.library; ui=host.production
    try:
        t,_,product,_=seed(host,tmp_path)
        ui.service.create_plan(ui.service.preview(t,product,'boost',None,1)); ui.reload(); settle(host)
        exe=tmp_path/'fake.exe'; exe.write_bytes(b'fixture')
        settings={**default_settings(),'executable':str(exe)}
        ui.processing.service.save_settings(settings); captured=[]
        monkeypatch.setattr(ui.processing,'submit',lambda single,settings=None:captured.append((single,settings)))
        def edit():
            dialog=QApplication.activeModalWidget()
            dialog.findChild(QDoubleSpinBox).setValue(.06)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
        QTimer.singleShot(0,edit); ui.processing.settings_dialog(redo=True)
        assert captured[0][0] is True and captured[0][1]['intensity']==.06
        assert ui.processing.service.settings()['intensity']==.1
    finally: window.close(); host.close_service()


def test_checked_queue_atomic_scope_and_reuse(scene, tmp_path):
    _, lib, p, s, t, d, settings = scene
    product = p.detail(t, d)['draft']['product_id']
    second = p.create_plan(p.preview(t, product, 'boost', None, 1))[0]
    with pytest.raises(ValueError): s.submit_checked(t, product, [], settings)
    with pytest.raises(ValueError): s.submit_checked(t, product, [d, d], settings)
    other_product = lib.save_product(t, 'other')
    foreign = p.create_plan(p.preview(t, other_product, 'boost', None, 1))[0]
    with pytest.raises(ValueError, match='当前商品'):
        s.submit_checked(t, product, [d, foreign], settings)
    assert not s.jobs(t, d)
    photo = tmp_path/'second.png'; Image.new('RGB', (64, 80), 'yellow').save(photo)
    detail = p.detail(t, second)
    p.import_images(t, second, detail['draft']['revision'], [ImageInput(str(photo))], [detail['slots'][0]['id']])
    detail = p.detail(t, second); path = Path(detail['slots'][0]['path']); data = path.read_bytes()
    path.write_bytes(b'broken')
    with pytest.raises(ValueError, match='损坏'):
        s.submit_checked(t, product, [d, second], settings)
    assert not s.jobs(t, d) and not s.jobs(t, second)
    path.write_bytes(data)
    reviewed(lib,t,d);reviewed(lib,t,second)
    submitted = s.submit_checked(t, product, [d, second], settings)
    assert {j['draft_id'] for j in submitted['jobs']} == {d, second}
    calls = []
    def runner(*args, **kw):
        calls.append(args[1]); success_runner(*args, **kw)
    with pytest.raises(ValueError, match='已有图片批次'):
        s.submit_checked(t, product, [d], settings)
    s.run(submitted['jobs'], settings, runner=runner)
    assert len(calls) == 1 and len(calls[0]) == 2
    reused = s.submit_checked(t, product, [d, second], settings)
    assert reused == {'jobs': [], 'skipped': 2}
    job = s.jobs(t, d)[0]
    s.adopt(t, d, p.detail(t,d)['draft']['revision'], job['id'])
    assert s.submit_checked(t, product, [d], settings)['skipped'] == 1
    changed = s.submit_checked(t, product, [d], {**settings, 'intensity': .2})
    assert len(changed['jobs']) == 1 and changed['skipped'] == 0
    s.run(changed['jobs'], settings, runner=success_runner)
    # Explicit single-image redo bypasses the normal bulk reuse rule.
    detail = p.detail(t,d)
    assert len(s.submit(t,d,detail['draft']['revision'],[detail['slots'][0]['id']],settings)) == 1


def test_checked_queue_does_not_reuse_damaged_output(scene):
    _,lib,p,s,t,d,settings=scene
    jobs=submit(scene);s.run(jobs,settings,runner=success_runner)
    job=s.jobs(t,d)[0]
    asset=lib.query('SELECT asset_id FROM image_versions WHERE id=?',(job['output_version'],))[0]['asset_id']
    lib.paths([asset])[0].write_bytes(b'broken')
    with pytest.raises(ValueError,match='图片文件'):
        s.submit_checked(t,p.detail(t,d)['draft']['product_id'],[d],settings)
    assert len(s.jobs(t,d))==1  # Damaged approved image must be reviewed/replaced before retrying.


def test_checked_ui_scope_selection_and_background_queue(tmp_path, monkeypatch):
    from tests.test_production_ui import APP, seed, settle
    from xhs_assistant.app import MainWindow
    from PySide6.QtCore import Qt
    window=MainWindow(Runtime(tmp_path/'data')); host=window.library; ui=host.production
    release=Event(); entered=Event(); calls=[]
    original=ImageProcessing.run
    # Keep the original implementation available inside the replacement.
    def slow(self,jobs,settings,notify):
        calls.append(jobs); entered.set(); release.wait(10)
        original(self,jobs,settings,notify,runner=success_runner)
    monkeypatch.setattr(ImageProcessing,'run',slow)
    try:
        t,other,product,_=seed(host,tmp_path)
        ui.service.create_plan(ui.service.preview(t,product,'boost',None,3)); ui.reload(); settle(host)
        for record in ui.records:reviewed(host.service,t,record['id'])
        exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture')
        ui.processing.service.save_settings({**default_settings(),'executable':str(exe)})
        assert not ui.processing.start.isEnabled()
        ui.tasks.item(0).setCheckState(Qt.Checked);ui.tasks.item(2).setCheckState(Qt.Checked)
        ids={r['id'] for r in ui.checked_tasks()}
        assert '2 篇 / 4 张' in ui.processing.start.text()
        ui.tasks.setCurrentRow(1);settle(host)
        selected=ui.detail['draft']['id'];assert selected not in ids
        ui.processing.start.click();settle(host);assert entered.wait(3)
        assert {j['draft_id'] for j in calls[0]}==ids and len(calls[0])==4
        ui.check_tasks(False)
        assert not ui.processing.start.isEnabled() and ui.detail['draft']['id']==selected
        release.set()
        end=time.monotonic()+10
        while ui.processing.running and time.monotonic()<end:
            APP.processEvents();time.sleep(.02)
        assert not ui.processing.running
        assert ui.detail['draft']['id']==selected
        assert not ui.processing.service.jobs(t,selected)
        assert not ui.processing.progress.text() and ui.processing.progress_bar.isHidden()
        ui.check_tasks(True);assert len(ui.checked_tasks())==3
        ui.filter_product();settle(host)
        assert not ui.checked_tasks() and not ui.processing.start.isEnabled()
    finally:
        release.set()
        if ui.processing.future:ui.processing.future.result(timeout=10);ui.processing.poll()
        window.close();host.close_service()


def test_stopped_queue_preserves_success_and_manual_resume(scene):
    _,lib,p,s,t,d,settings=scene
    product=p.detail(t,d)['draft']['product_id']
    other=p.create_plan(p.preview(t,product,'boost',None,1))[0]
    reviewed(lib,t,d);reviewed(lib,t,other)
    jobs=s.submit_checked(t,product,[d,other],settings)['jobs']
    def runner(exe,requests,directory,event,**kw):
        success_runner(exe,requests[:1],directory,event)
        event({'event':'cancelled','task_id':requests[1]['task_id']})
    s.run(jobs,settings,runner=runner)
    assert s.jobs(t,d)[0]['state']=='succeeded'
    assert s.jobs(t,other)[0]['state']=='cancelled'
    assert p.detail(t,other)['slots'][0]['versions'][0]['origin']=='测试导入成品'
    resumed=s.submit_checked(t,product,[d,other],settings)
    assert resumed['skipped']==1 and len(resumed['jobs'])==1
    assert resumed['jobs'][0]['draft_id']==other


def test_single_redo_progress_survives_task_switch(tmp_path,monkeypatch):
    from tests.test_production_ui import APP, seed, settle
    from xhs_assistant.app import MainWindow
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    release=Event();entered=Event();original=ImageProcessing.run
    def slow(self,jobs,settings,notify):
        def runner(exe,requests,directory,event,**kw):
            event({'event':'stage','task_id':requests[0]['task_id'],'message':'推理中：测试阶段 3/10'})
            entered.set();release.wait(10)
            success_runner(exe,requests,directory,event)
        original(self,jobs,settings,notify,runner=runner)
    monkeypatch.setattr(ImageProcessing,'run',slow)
    try:
        track,_,product,_=seed(host,tmp_path)
        ui.service.create_plan(ui.service.preview(track,product,'boost',None,2));ui.reload();settle(host)
        window.showMaximized();host.tabs.setCurrentWidget(ui);APP.processEvents()
        draft=ui.detail['draft']['id']
        reviewed(host.service,track,draft);ui.render_detail(ui.service.detail(track,draft))
        exe=tmp_path/'fake.exe';exe.write_bytes(b'fixture')
        ui.processing.service.save_settings({**default_settings(),'executable':str(exe)})
        ui.processing.submit(True);settle(host);assert entered.wait(3)
        ui.processing.poll()
        for index in (1,0,1):
            ui.tasks.setCurrentRow(index);settle(host);ui.processing.poll();APP.processEvents()
            assert ui.processing.running and ui.processing.progress_bar.isVisible()
            assert draft[:8] in ui.processing.progress.text()
            assert '测试阶段 3/10' in ui.processing.progress.text()
            assert ui.processing.progress_bar.maximum()==0
            assert window.rect().contains(ui.processing.progress.mapTo(window,ui.processing.progress.rect().bottomRight()))
        selected=ui.detail['draft']['id'];assert selected!=draft
        # Reading a task may be pending; global status must still refresh independently.
        saved=host.future;host.future=object()
        ui.processing.service._state(ui.processing.queue_ids[0],'running','推理中：测试阶段 7/10')
        try:ui.processing.poll();assert '7/10' in ui.processing.progress.text()
        finally:host.future=saved
        release.set()
        end=time.monotonic()+10
        while ui.processing.running and time.monotonic()<end:
            APP.processEvents();time.sleep(.02)
        assert not ui.processing.running and ui.detail['draft']['id']==selected
        assert ui.processing.progress_bar.value()==1
        assert ui.processing.progress.isHidden() and ui.processing.progress_bar.isHidden()
    finally:
        release.set()
        if ui.processing.future:ui.processing.future.result(timeout=10);ui.processing.poll()
        window.close();host.close_service()


def test_task_table_separates_statuses_and_preserves_checks(tmp_path,monkeypatch):
    from tests.test_production_ui import APP,seed,settle
    from xhs_assistant.app import MainWindow
    from PySide6.QtCore import Qt
    window=MainWindow(Runtime(tmp_path/'data'));host=window.library;ui=host.production
    try:
        t,_,product,_=seed(host,tmp_path)
        ui.service.create_plan(ui.service.preview(t,product,'boost',None,2));ui.reload();settle(host)
        window.showMaximized();host.tabs.setCurrentWidget(ui);APP.processEvents()
        assert [ui.tasks.horizontalHeaderItem(i).text() for i in (5,6)]==['发布状态','图片处理状态']
        assert ui.processing.start.isHidden()
        assert ui.processing.retry.parentWidget() is ui.single_processing
        assert ui.processing.retry.text()=='处理当前图片'
        ui.tasks.item(0).setCheckState(Qt.Checked)
        record=ui.tasks.item(0).data(Qt.UserRole);draft=record['id']
        settings={**default_settings(),'executable':str(tmp_path/'fake.exe')}
        Path(settings['executable']).write_bytes(b'fixture')
        service=ui.processing.service
        reviewed(host.service,t,draft)
        result=service.submit_checked(t,product,[draft],settings)
        service._state(result['jobs'][0]['id'],'running','测试运行')
        ui.processing.update_task_states()
        assert ui.tasks.item(0,5).text()=='未发布'
        assert ui.tasks.item(0,6).text().startswith('处理中')
        assert ui.tasks.item(0,3).text()==record['copy_title']
        ui.tasks.setCurrentCell(1,3);settle(host)
        assert ui.detail['draft']['id']==ui.tasks.item(1).data(Qt.UserRole)['id']
        assert [r['id'] for r in ui.checked_tasks()]==[draft]
        service.run(result['jobs'],settings,runner=success_runner)
        # No active queue IDs: status still comes from persisted image history.
        ui.processing.queue_ids=[];ui.processing.update_task_states()
        assert ui.tasks.item(0,6).text()=='处理完成（成功 2/2）'
        ui.update_task_title(draft,'更新标题');assert ui.tasks.item(0,3).text()=='更新标题'
        assert ui.tasks.item(0,6).text()=='处理完成（成功 2/2）'
        ui.update_media_record(ui.service.detail(t,draft))
        assert ui.tasks.item(0).checkState()==Qt.Checked
        ui.filter_product();settle(host)
        assert ui.tasks.item(0,6).text()=='处理完成（成功 2/2）'
        assert not ui.checked_tasks()
    finally:window.close();host.close_service()
