import os,time,json
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QInputDialog,QFileDialog,QDialog,QMessageBox
from PySide6.QtCore import Qt
from xhs_assistant.app import MainWindow
from xhs_assistant.storage import Runtime
from xhs_assistant.library_ui import ProductEditor,ImportPreview
from xhs_assistant.importers import Candidate,ImageInput
from PIL import Image

APP=QApplication.instance() or QApplication([])

def settle(widget):
    end=time.monotonic()+8
    while widget.future is not None and time.monotonic()<end:
        APP.processEvents();time.sleep(.01)
    APP.processEvents();assert widget.future is None


def test_delete_selected_product_confirmation_filter_and_failure(tmp_path,monkeypatch):
    from xhs_assistant.production import Production
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        settle(w);track=w.service.save_track('耳饰')
        target=w.service.save_product(track,'delete-id',name='待删除商品')
        keep=w.service.save_product(track,'keep-id',name='保留商品')
        Production(w.service).save_baseline(track,target,3,'2026-09-30')
        w.refresh_all(track);settle(w)
        assert not w.delete_product_button.isEnabled()
        w.search.setText('delete-id');w.product_list.setCurrentRow(0)
        assert w.delete_product_button.isEnabled()
        accepted=False;prompts=[];messages=[];errors=[]
        def confirm(dialog):
            prompts.append(dialog.text())
            assert dialog.defaultButton().text()=='取消'
            button=next(b for b in dialog.buttons() if b.text()==('删除商品' if accepted else '取消'))
            button.click()
            return 0
        monkeypatch.setattr(QMessageBox,'exec',confirm)
        monkeypatch.setattr(QMessageBox,'information',lambda *a:messages.append(a[-1]))
        monkeypatch.setattr(QMessageBox,'warning',lambda *a:errors.append(a[-1]))
        w.delete_product_button.click();settle(w)
        assert len(w.service.list_products(track))==2
        assert w.service.query('SELECT count(*) AS n FROM publication_baselines')[0]['n']==1
        accepted=True;w.delete_product_button.click();settle(w)
        assert '待删除商品' in prompts[-1] and 'delete-id' in prompts[-1]
        assert '手动录入的历史发布数量' in prompts[-1]
        assert w.service.query('SELECT * FROM publication_baselines')==[]
        assert [p['id'] for p in w.service.list_products(track)]==[keep]
        assert w.product_list.count()==0 and w.product_gallery.count()==0
        assert not w.delete_product_button.isEnabled() and messages
        w.search.clear();w.product_list.setCurrentRow(0)
        Production(w.service).save_baseline(track,keep,0,'2026-09-30')
        w.service.import_items(track,[Candidate('note','n','标题','正文',source_key='n',fingerprint='n')])
        service=Production(w.service);service.create_plan(service.preview(track,keep,'spread',5,1))
        w.delete_product_button.click();settle(w)
        assert errors and '暂不能删除' in errors[-1]
        assert w.product_list.count()==1 and w.service.list_products(track)[0]['id']==keep
    finally:window.close();w.close_service()

def test_library_ui_track_product_note_and_directory_isolation(tmp_path,monkeypatch):
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        window.show();settle(w)
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('耳饰',True))
        w.add_track();settle(w);track=w.current_track();assert w.tracks.currentText()=='耳饰'
        photo=tmp_path/'商品.png';Image.new('RGB',(40,50),'blue').save(photo)
        def edit_exec(dialog):
            dialog.identifier.setText('00001');dialog.name.setText('测试耳饰')
            dialog.images=[ImageInput(str(photo))];dialog.paths=[photo];dialog.submit()
            settle(w)
            return QDialog.Accepted
        monkeypatch.setattr(ProductEditor,'exec',edit_exec)
        w.new_product();settle(w)
        assert w.product_list.count()==1 and '测试耳饰' in w.product_list.item(0).text()
        w.product_list.setCurrentRow(0);assert w.product_gallery.count()==1
        monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
        monkeypatch.setattr(ImportPreview,'exec',lambda *a:QDialog.Accepted)
        candidate=Candidate('note','n1','标题','正文','话题',images=[ImageInput(str(photo))],source_key='n1',fingerprint='test-version')
        w.confirm_import(track,[candidate]);settle(w)
        assert w.note_list.count()==1
        w.tabs.setCurrentIndex(1);w.note_list.setCurrentRow(0);settle(w)
        assert '正文' in w.note_text.toPlainText() and w.note_gallery.count()==1
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('项链',True))
        w.add_track();settle(w)
        assert w.product_list.count()==0 and w.note_list.count()==0
        assert w.note_text.toPlainText()==''
        assert w.note_gallery.count()==0 and w.version.count()==0
        assert w.versions==[] and w.version_paths==[]
        w.tracks.setCurrentIndex(w.tracks.findData(track));settle(w)
        assert w.product_list.count()==1 and w.note_list.count()==1
    finally:window.close();w.close_service()

def test_product_editor_order_and_missing_id(tmp_path):
    pic1=tmp_path/'1.png';pic2=tmp_path/'2.png'
    Image.new('RGB',(10,10),'red').save(pic1);Image.new('RGB',(10,10),'blue').save(pic2)
    d=ProductEditor(None,{'images':json.dumps(['a','b'])},[pic1,pic2])
    d.submit();assert d.payload is None and d.error.text()
    d.identifier.setText('0002');d.gallery.setCurrentRow(1);d.move(-1)
    assert d.images==['b','a'] and d.paths==[pic2,pic1]
    d.submit();assert d.payload['images']==['b','a']

def test_selected_note_does_not_reappear_after_track_switch(tmp_path):
    r=Runtime(tmp_path/'data');window=MainWindow(r);w=window.library
    try:
        settle(w)
        a=w.service.save_track('耳饰');b=w.service.save_track('项链')
        image=tmp_path/'sample.png';Image.new('RGB',(20,20),'red').save(image)
        notes=[Candidate('note',str(i),'标题'+str(i),'正文'+str(i),images=[ImageInput(str(image))],source_key=str(i),fingerprint=str(i)) for i in range(3)]
        w.service.import_items(a,notes);w.refresh_all(a);settle(w)
        window.show();w.tabs.setCurrentIndex(1);w.note_list.setFocus();APP.processEvents();settle(w)
        w.note_list.setCurrentRow(1);settle(w)
        assert w.note_gallery.count()==1
        w.tracks.setCurrentIndex(w.tracks.findData(b));settle(w)
        assert w.note_list.count()==0
        assert w.note_text.toPlainText()==''
        assert w.note_gallery.count()==0 and w.version.count()==0
    finally:window.close();w.close_service()

def test_late_note_response_cannot_restore_filtered_out_detail(tmp_path,monkeypatch):
    from threading import Event
    r=Runtime(tmp_path/'data');window=MainWindow(r);w=window.library
    entered=Event();release=Event()
    try:
        settle(w);track=w.service.save_track('耳饰')
        note=Candidate('note','n','标题','正文',source_key='n',fingerprint='n')
        w.service.import_items(track,[note]);w.refresh_all(track);settle(w)
        original=w.service.note_versions
        def delayed(key):
            entered.set();assert release.wait(5);return original(key)
        monkeypatch.setattr(w.service,'note_versions',delayed)
        w.note_list.setCurrentRow(0)
        assert entered.wait(2)
        w.search.setText('没有匹配的笔记')
        assert w.note_list.count()==0
        release.set();settle(w)
        assert w.note_text.toPlainText()=='' and w.note_gallery.count()==0
        assert w.version.count()==0 and w.versions==[]
    finally:release.set();settle(w);window.close();w.close_service()


def test_manage_tracks_selected_rename_delete_current_and_last(tmp_path,monkeypatch):
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        settle(w);a=w.service.save_track('A');b=w.service.save_track('B')
        w.refresh_all(a);settle(w)
        w.track_list.setCurrentCell(1,2)
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**kw:('B renamed',True))
        w.rename_track();settle(w)
        assert w.current_track()==a and w.tracks.itemText(w.tracks.findData(b))=='B renamed'
        w.select_managed_track();settle(w)
        assert w.current_track()==b
        assert w.track_list.item(1,4).text()=='当前使用'
        accepted=False
        def confirm(dialog):
            assert dialog.defaultButton().text()=='取消'
            next(v for v in dialog.buttons() if v.text()==('删除赛道' if accepted else '取消')).click()
            return 0
        monkeypatch.setattr(QMessageBox,'exec',confirm)
        w.delete_track();settle(w);assert w.tracks.count()==2
        accepted=True
        # Simulate the saved editor preference scope of the outgoing track.
        w.production.copy.track=b
        w.delete_track();settle(w)
        assert w.current_track()==a and w.track_list.rowCount()==1
        w.delete_track();settle(w)
        assert w.tracks.count()==0 and w.track_list.rowCount()==0
        assert not w.delete_track_button.isEnabled() and '暂无赛道' in w.track_hint.text()
        assert w.runtime.db.health().result()['integrity']=='ok'
    finally:window.close();w.close_service()


def test_notes_delete_ui_then_product_and_track_complete_flow(tmp_path,monkeypatch):
    from xhs_assistant.production import Production
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        settle(w);track=w.service.save_track('完整清理')
        w.service.import_items(track,[Candidate('note','n','对标','正文',source_key='n',fingerprint='v1')])
        product=w.service.save_product(track,'p');p=Production(w.service)
        keys=p.create_plan(p.preview(track,product,'spread',5,1))
        w.refresh_all(track);settle(w)
        messages=[];accepted=False
        def confirm(dialog):
            assert dialog.defaultButton().text()=='取消'
            next(b for b in dialog.buttons() if (dialog.buttonRole(b)==QMessageBox.AcceptRole if accepted else b.text()=='取消')).click()
            return 0
        monkeypatch.setattr(QMessageBox,'exec',confirm)
        monkeypatch.setattr(QMessageBox,'warning',lambda *a:messages.append(a[-1]))
        monkeypatch.setattr(QMessageBox,'information',lambda *a:None)
        w.delete_notes();assert '请先勾选' in w.status.text()
        w.check_notes(True);w.delete_notes();settle(w)
        assert w.note_list.count()==1
        accepted=True;w.delete_notes();settle(w)
        assert '任务引用' in messages[-1] and keys[0][:8] in messages[-1]
        ui=w.production;ui.check_tasks(True);ui.delete_checked_tasks();settle(w)
        w.note_list.setCurrentRow(0);settle(w);w.check_notes(True)
        w.delete_notes();settle(w)
        assert w.note_list.count()==0 and w.note_text.toPlainText()=='' and w.note_gallery.count()==0
        w.product_list.setCurrentRow(0);w.delete_product();settle(w)
        w.refresh_managed_tracks();assert w.track_list.item(0,1).text()=='0'
        w.delete_track();settle(w)
        assert w.track_list.rowCount()==0 and w.tracks.count()==0
        assert w.service.query('PRAGMA foreign_key_check')==[]
    finally:window.close();w.close_service()


def test_bind_track_ui_edits_selected_without_connecting(tmp_path,monkeypatch):
    runtime=Runtime(tmp_path/'data');window=MainWindow(runtime);w=window.library
    try:
        settle(w);a=w.service.save_track('A');b=w.service.save_track('B');w.refresh_all(a);settle(w)
        w.track_list.setCurrentCell(1,0)
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('7',True))
        w.bind_track_button.click();settle(w)
        assert w.current_track()==a and w.service.track_browser_sequence(b)==7
        assert w.track_list.item(1,5).text()=='7' and w.production.browser.bound_account is None
        monkeypatch.setattr(QInputDialog,'getText',lambda *a,**k:('',True))
        w.bind_track_button.click();settle(w)
        assert w.service.track_browser_sequence(b) is None
    finally:window.close();w.close_service()


def test_product_count_tracks_search_and_refresh(tmp_path):
    window=MainWindow(Runtime(tmp_path/'data'));w=window.library
    try:
        settle(w);track=w.service.save_track('数量')
        first=w.service.save_product(track,'1',name='耳饰');w.service.save_product(track,'2',name='项链')
        w.refresh_all(track);settle(w)
        assert w.product_count.text()=='当前赛道共 2 件商品'
        w.search.setText('耳饰')
        assert w.product_count.text()=='当前赛道共 2 件商品 · 搜索结果 1 件'
        w.service.delete_product(track,first);w.refresh();settle(w)
        assert w.product_count.text()=='当前赛道共 1 件商品 · 搜索结果 0 件'
        w.search.clear();assert w.product_count.text()=='当前赛道共 1 件商品'
    finally:window.close();w.close_service()
