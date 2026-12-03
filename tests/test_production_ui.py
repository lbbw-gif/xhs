import json
import os
import time
from threading import Event

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
from PySide6.QtCore import Qt
from PIL import Image

from xhs_assistant.app import MainWindow
from xhs_assistant.importers import Candidate, ImageInput
from xhs_assistant.production_ui import PlanPreview, ImportImages
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime

APP = QApplication.instance() or QApplication([])


def settle(w):
    end = time.monotonic()+10
    while w.future is not None and time.monotonic() < end:
        APP.processEvents(); time.sleep(.01)
    APP.processEvents(); assert w.future is None


def seed(w, tmp_path, *, external_id='00001'):
    settle(w)
    track = w.service.save_track('耳饰'); other = w.service.save_track('项链')
    photos = []
    for i, color in enumerate(['red', 'blue', 'green']):
        photo = tmp_path/f'图{i}.png'; Image.new('RGB', (70, 80), color).save(photo); photos.append(str(photo))
    product = w.service.save_product(track, external_id, name='测试商品', images=[ImageInput(photos[0])])
    w.service.import_items(track, [Candidate('note', 'n1', '参考笔记', '原文', images=[ImageInput(p) for p in photos[:2]], source_key='n1', fingerprint='v1')])
    w.refresh_all(track); settle(w)
    return track, other, product, photos


def test_start_creation_uses_selected_reference_and_current_product(tmp_path):
    window = MainWindow(Runtime(tmp_path/'data'))
    host, ui = window.library, window.library.production
    try:
        track, _, product, photos = seed(host, tmp_path)
        other_product = host.service.save_product(track, 'other', name='另一个商品')
        host.service.import_items(track, [Candidate('note', 'n2', '较新笔记', '另一篇正文',
                                  images=[ImageInput(photos[2])], source_key='n2', fingerprint='v1')])
        older = host.service.list_notes(track)[1]
        original = host.service.note_versions(older['id'])[0]
        edited_version = host.service.save_note(track, older['id'], original['id'],
                                                '编辑过的较早笔记', '编辑后的正文', '耳饰', original['link'])
        host.service.set_sampling_enabled(track, older['id'], 'title', False)
        host.refresh_all(track)
        settle(host)
        ui.products.setCurrentIndex(ui.products.findData(other_product))
        settle(host)
        assert ui.products.currentData() != product
        assert host.navigate('对标笔记')
        assert [host.note_list.item(i).data(Qt.UserRole)['external_id'] for i in range(2)] == ['n2', 'n1']
        assert not host.start_creation_button.isEnabled()
        host.note_list.setCurrentRow(1)
        settle(host)
        host.version.setCurrentIndex(1)
        assert not host.start_creation_button.isEnabled()
        host.version.setCurrentIndex(0)
        assert host.start_creation_button.isEnabled()
        host.start_creation_button.click()
        settle(host)

        assert host.navigation.current == '任务编排'
        assert ui.products.currentData() == other_product
        draft, = ui.service.list_drafts(track)
        assert ui.copy.key == draft['id'] and draft['product_id'] == other_product
        assert draft['source_version_id'] == edited_version
        assert ui.copy.current['title'] == '编辑过的较早笔记'
        assert ui.copy.current['body'] == '编辑后的正文'
        assert ui.copy.current['topics'] == '耳饰'
        assert [slot['source_asset_id'] for slot in ui.active_slots()] == json.loads(original['images'])

        host.service.import_items(track, [Candidate('note', 'n1', '重新导入的笔记', '新版本',
                                  source_key='n1', fingerprint='v2')])
        assert [note['external_id'] for note in host.service.list_notes(track)] == ['n1', 'n2']
    finally:
        window.close()
        host.close_service()


def test_image_management_locates_and_removes_exact_source(tmp_path, monkeypatch):
    window = MainWindow(Runtime(tmp_path/'data'))
    host, ui = window.library, window.library.production
    try:
        track, _, product, paths = seed(host, tmp_path)
        note, = host.service.list_notes(track)
        original, = host.service.note_versions(note['id'])
        draft, = ui.service.create_plan(ui.service.preview(track, product, 'boost', None, 1))
        asset = ui.service.detail(track, draft)['slots'][1]['source_asset_id']
        first_image_only, = ui.service.create_from_note(track, product, original['id'])
        keep_detail = ui.service.detail(track, first_image_only)
        ui.service.set_active(track, first_image_only, keep_detail['draft']['revision'],
                              keep_detail['slots'][1]['id'], False)
        host.service.save_note(track, note['id'], original['id'], '新版标题', '正文', '', '')
        host.service.import_items(track, [Candidate('note', 'other', '另一篇笔记', '正文',
            images=[ImageInput(paths[1])], source_key='other', fingerprint='v1')])
        other = next(row for row in host.service.list_notes(track) if row['id']!=note['id'])
        other_version, = host.service.note_versions(other['id'])
        shared_image_task, = ui.service.create_from_note(track, product, other_version['id'])
        host.refresh_all(track)
        settle(host)
        ui.reload(draft)
        settle(host)
        assert host.navigate('任务编排')
        panel = ui.content_flow.panel
        panel.gallery.setCurrentRow(1)
        assert panel.image_source_button.isEnabled() and panel.image_source_button.text() == '查看来源'
        assert '查看来源' not in [action.text() for action in panel.image_more.menu().actions()]
        panel.image_source_button.click()
        settle(host)
        assert host.navigation.current == '对标笔记'
        assert host.versions[host.version.currentIndex()]['id'] == original['id']
        assert host.note_gallery.currentRow() == 1

        def choose(dialog, role):
            next(button for button in dialog.buttons() if dialog.buttonRole(button)==role).click()

        from PySide6.QtWidgets import QCheckBox
        def select_image(dialog):
            options = dialog.findChildren(QCheckBox)
            assert not any(option.isChecked() for option in options)
            next(option for option in options if option.text() == '选中的原图（第 2 张）').setChecked(True)
            return QDialog.Accepted
        monkeypatch.setattr(QDialog, 'exec', select_image)
        monkeypatch.setattr(QMessageBox, 'exec', lambda dialog: choose(dialog, QMessageBox.RejectRole))
        host.remove_source_button.click()
        settle(host)
        assert host.note_gallery.count() == 2
        monkeypatch.setattr(QMessageBox, 'exec', lambda dialog: choose(dialog, QMessageBox.DestructiveRole))
        host.remove_source_button.click()
        settle(host)
        assert host.note_gallery.count() == 1
        assert all(asset not in v['images'] for v in host.service.note_versions(note['id']))
        other = next(row for row in host.service.list_notes(track) if row['id']!=note['id'])
        assert asset in other['images']
        assert {record['id'] for record in ui.service.list_drafts(track)} == {first_image_only, shared_image_task}
        assert host.service.paths([asset])[0].is_file()
    finally:
        window.close()
        host.close_service()


def test_library_removes_ctrl_and_shift_selected_source_images_together(tmp_path, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QCheckBox

    window = MainWindow(Runtime(tmp_path/'data'))
    host, ui = window.library, window.library.production
    try:
        track, _, product, paths = seed(host, tmp_path)
        fourth = tmp_path/'第四张.png'
        Image.new('RGB', (70, 80), 'yellow').save(fourth)
        host.service.import_items(track, [Candidate('note', 'n1', '参考笔记', '原文',
            images=[ImageInput(p) for p in [*paths, str(fourth)]], source_key='n1', fingerprint='v2')])
        note, = host.service.list_notes(track)
        latest, older = host.service.note_versions(note['id'])
        draft, = ui.service.create_from_note(track, product, latest['id'])
        original_ids = json.loads(latest['images'])
        unique_paths = host.service.paths(original_ids[2:])
        window.resize(1440, 900)
        window.show()
        host.refresh_all(track)
        settle(host)
        host.locate_note_source(note['id'], latest['id'])
        settle(host)
        gallery = host.note_gallery

        def click(row, modifiers=Qt.NoModifier):
            QTest.mouseClick(gallery.viewport(), Qt.LeftButton, modifiers,
                             gallery.visualItemRect(gallery.item(row)).center())

        click(1)
        click(3, Qt.ShiftModifier)
        assert sorted(index.row() for index in gallery.selectedIndexes()) == [1, 2, 3]
        click(2, Qt.ControlModifier)
        click(0, Qt.ControlModifier)
        assert sorted(index.row() for index in gallery.selectedIndexes()) == [0, 1, 3]
        assert '已选 3 张' in host.note_image_selection_hint.text()

        def select_images(dialog):
            check = next(box for box in dialog.findChildren(QCheckBox) if '第 1、2、4 张' in box.text())
            check.setChecked(True)
            return QDialog.Accepted

        def confirm(prompt):
            assert '第 1、2、4 张' in prompt.text()
            assert '1 个引用所选素材的制作中任务' in prompt.text()
            next(button for button in prompt.buttons() if button.text() == '永久删除').click()

        monkeypatch.setattr(QDialog, 'exec', select_images)
        monkeypatch.setattr(QMessageBox, 'exec', confirm)
        host.remove_source_button.click()
        settle(host)
        latest_after, older_after = host.service.note_versions(note['id'])
        assert latest_after['id'] == latest['id'] and older_after['id'] == older['id']
        assert json.loads(latest_after['images']) == [original_ids[2]]
        assert json.loads(older_after['images']) == []
        assert gallery.count() == 1
        assert host.service.paths([original_ids[0]])[0].is_file()
        assert unique_paths[0].is_file() and not unique_paths[1].exists()
        assert draft not in {record['id'] for record in ui.service.list_drafts(track)}
    finally:
        window.close()
        host.close_service()


def test_library_search_does_not_hide_tasks_or_change_selection(tmp_path):
    window = MainWindow(Runtime(tmp_path/'data')); host = window.library; ui = host.production
    try:
        track, _, product, _ = seed(host, tmp_path)
        keys = ui.service.create_plan(ui.service.preview(track, product, 'spread', 5, 2))
        ui.reload(keys[0]); settle(host)
        assert host.navigate('任务编排')
        assert ui.tasks.count() == 2 and ui.copy.key == keys[0]

        assert host.navigate('对标笔记')
        host.search.setText('原文')
        assert host.note_list.count() == 1
        assert host.navigate('任务编排')
        settle(host)
        assert ui.search.text() == ''
        assert ui.tasks.count() == 2 and ui.copy.key == keys[0]

        ui.search.setText(keys[1]); settle(host)
        assert ui.tasks.count() == 1 and ui.copy.key == keys[1]
        assert host.navigate('对标笔记')
        assert host.search.text() == '原文'
        assert host.navigate('任务编排')
        assert ui.search.text() == keys[1] and ui.tasks.count() == 1
        ui.search.clear(); settle(host)
        assert ui.tasks.count() == 2
    finally:
        window.close(); host.close_service()


def test_delete_task_buttons_cancel_batch_and_product_cleanup(tmp_path,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    window=MainWindow(Runtime(tmp_path/'data'));w=window.library;ui=w.production
    try:
        track,_,product,_=seed(w,tmp_path)
        keys=ui.service.create_plan(ui.service.preview(track,product,'spread',5,2))
        ui.reload(keys[0]);settle(w)
        ui.delete_checked_button.click();settle(w)
        assert '请先勾选' in ui.queue_hint.text()
        ui.tasks.currentItem().setCheckState(Qt.Checked)
        accepted=False
        def confirm(dialog):
            assert dialog.defaultButton().text()=='取消'
            next(b for b in dialog.buttons() if b.text()==('删除任务' if accepted else '取消')).click()
            return 0
        monkeypatch.setattr(QMessageBox,'exec',confirm)
        ui.delete_checked_button.click();settle(w)
        assert len(ui.service.list_drafts(track))==2
        accepted=True;ui.copy.editors['title'].setPlainText('删除前尚未自动保存')
        ui.delete_checked_button.click();settle(w)
        assert len(ui.service.list_drafts(track))==1 and ui.tasks.count()==1
        ui.check_tasks(True);ui.delete_checked_button.click();settle(w)
        assert ui.tasks.count()==0 and ui.copy.key is None and ui.detail is None
        w.service.delete_product(track,product)
        assert w.service.list_products(track)==[]
    finally:window.close();w.close_service()


def test_plan_preview_import_single_replace_versions_and_switch(tmp_path, monkeypatch):
    window = MainWindow(Runtime(tmp_path/'data')); w = window.library; ui = w.production
    try:
        track, other, product, photos = seed(w, tmp_path)
        window.show(); w.tabs.setCurrentWidget(ui)
        form=w.plan_form;form.sync();form.quantity.setValue(2)
        form.preview();settle(w)
        assert ui.tasks.count() == 2 and ui.gallery.count() == 2
        assert '补采未完成' in ui.summary.text() and '商品 ID：00001' in ui.info.text()
        key = ui.detail['draft']['id']; original_slots = [s['id'] for s in ui.active_slots()]
        def import_exec(dialog):
            dialog.gallery.setCurrentRow(1); dialog.move(first=True)
            dialog.on_save(); settle(w); return QDialog.Accepted
        monkeypatch.setattr(ImportImages, 'exec', import_exec)
        monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a, **k: (photos[:2], ''))
        ui.import_images(); settle(w)
        assert all('成品图' in ui.gallery.item(i).text() for i in range(2))
        unchanged = ui.active_slots()[1]['adopted_version_id']
        monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (photos[2], ''))
        ui.gallery.setCurrentRow(0); ui.replace_one(); settle(w)
        assert len(ui.active_slots()[0]['versions']) == 2
        assert ui.active_slots()[1]['adopted_version_id'] == unchanged
        ui.versions.setCurrentIndex(1); ui.adopt(); settle(w)
        assert ui.active_slots()[0]['adopted_version_id'] == ui.active_slots()[0]['versions'][1]['id']
        ui.gallery.setCurrentRow(1); ui.move(first=True); settle(w)
        assert [s['id'] for s in ui.active_slots()] == original_slots[::-1]
        ui.remove(); settle(w); assert ui.gallery.count() == 1 and ui.removed.count() == 1
        ui.restore_slot(); settle(w); assert ui.gallery.count() == 2 and ui.removed.count() == 0
        assert ui.detail['draft']['id'] == key
        w.tracks.setCurrentIndex(w.tracks.findData(other)); settle(w)
        assert ui.tasks.count() == 0 and ui.gallery.count() == 0 and ui.detail is None and ui.versions.count() == 0
        w.tracks.setCurrentIndex(w.tracks.findData(track)); settle(w)
        assert ui.tasks.count() == 2
    finally: window.close(); w.close_service()


def test_late_draft_detail_cannot_restore_filtered_result(tmp_path, monkeypatch):
    window = MainWindow(Runtime(tmp_path/'data')); w = window.library; ui = w.production
    entered = Event(); release = Event()
    try:
        track, _, product, _ = seed(w, tmp_path)
        ui.service.create_plan(ui.service.preview(track, product, 'spread', 5, 1)); ui.reload(); settle(w)
        original = Production.detail
        def delayed(service, *args):
            entered.set(); assert release.wait(5); return original(service, *args)
        monkeypatch.setattr(Production, 'detail', delayed)
        ui.show_task(); assert entered.wait(2)
        ui.search.setText('不存在的商品'); release.set(); settle(w)
        assert ui.tasks.count() == 0 and ui.detail is None and ui.gallery.count() == 0
    finally: release.set(); settle(w); window.close(); w.close_service()


def test_failed_plan_save_keeps_preview_and_input(tmp_path, monkeypatch):
    window = MainWindow(Runtime(tmp_path/'data')); w = window.library; ui = w.production
    try:
        track, _, product, _ = seed(w, tmp_path)
        form=w.plan_form;form.sync();form.quantity.setValue(2);form.show()
        def fail(*args): raise OSError('模拟磁盘写入失败')
        with monkeypatch.context() as m:
            m.setattr(Production, 'create_plan', fail)
            form.preview();settle(w)
            assert form.isEnabled() and form.isVisible()
            assert '模拟磁盘写入失败' in form.result.text() and form.quantity.value()==2
        assert ui.tasks.count() == 0
        form.preview();settle(w);assert ui.tasks.count()==2 and not form.isVisible()
    finally: window.close(); w.close_service()
