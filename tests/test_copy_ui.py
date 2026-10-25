import time
from threading import Event

from PySide6.QtWidgets import QMessageBox, QDialog

from test_production_ui import APP, seed, settle
from xhs_assistant.app import MainWindow
from xhs_assistant.ai_client import DEFAULT_CONFIG
from xhs_assistant.ai_settings import AISettings
from xhs_assistant.copy_ui import CopyWorkbench, CompareDialog, SettingsDialog
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.production import Production
from xhs_assistant.storage import Runtime
from xhs_assistant.importers import Candidate


def build(tmp_path):
    window = MainWindow(Runtime(tmp_path/'data')); host = window.library
    track, other, product, photos = seed(host, tmp_path)
    keys = Production(host.service).create_plan(Production(host.service).preview(track, product, 'spread', 5, 2))
    dialog = CopyWorkbench(window, host.service, track, keys, keys[0]); dialog.show(); APP.processEvents()
    return window, host, dialog, keys


def wait_ai(dialog):
    end = time.monotonic()+8
    while dialog.future is not None and time.monotonic() < end:
        APP.processEvents(); time.sleep(.01)
    assert dialog.future is None


def test_autosave_switch_close_reopen_preserves_all_fields(tmp_path):
    window, host, dialog, keys = build(tmp_path)
    try:
        assert dialog.save_button.isHidden()
        dialog.editors['body'].setPlainText('最新正文✨')
        end = time.monotonic()+3
        while dialog.dirty and time.monotonic() < end: APP.processEvents(); time.sleep(.02)
        assert not dialog.dirty and '已保存' in dialog.save_status.text()
        assert dialog.save_button.isHidden()
        dialog.editors['title'].setPlainText('切换前的标题')
        dialog.tasks.setCurrentIndex(1)
        assert dialog.key == keys[1] and dialog.editors['title'].toPlainText() != '切换前的标题'
        dialog.tasks.setCurrentIndex(0)
        assert dialog.editors['title'].toPlainText() == '切换前的标题'
        assert dialog.editors['body'].toPlainText() == '最新正文✨'
        dialog.editors['topics'].setPlainText('#关闭前保存'); dialog.reject()
        again = CopyWorkbench(window, host.service, dialog.track, keys, keys[0])
        assert again.editors['topics'].toPlainText() == '#关闭前保存'
        again.reject()
    finally: dialog.reject(); window.close(); host.close_service()


def test_running_ai_allows_edits_switch_no_stale_overwrite(tmp_path, monkeypatch):
    window, host, dialog, keys = build(tmp_path)
    entered = Event(); release = Event()
    original = Copywriting.run_job
    class Client:
        def rewrite(self, f, original, rule, product): return '生成的'+f
    def delayed(service, *args):
        entered.set(); assert release.wait(6); return original(service, *args, client=Client())
    monkeypatch.setattr(Copywriting, 'run_job', delayed)
    try:
        AISettings(host.runtime.root).save({**DEFAULT_CONFIG, 'api_key': 'fake-key'})
        dialog.fields['body'].setChecked(False); dialog.fields['topics'].setChecked(False)
        dialog.generate(); assert entered.wait(2)
        dialog.editors['title'].setPlainText('请求期间手动标题')
        dialog.tasks.setCurrentIndex(1)
        assert dialog.key == keys[1]
        dialog.editors['body'].setPlainText('第二篇正文'); dialog.flush()
        release.set(); wait_ai(dialog)
        assert dialog.editors['body'].toPlainText() == '第二篇正文'
        assert dialog.jobs.count() == 0
        dialog.tasks.setCurrentIndex(0)
        assert dialog.editors['title'].toPlainText() == '请求期间手动标题'
        assert dialog.jobs.count() == 1
        monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.No)
        dialog.adopt(); assert dialog.editors['title'].toPlainText() == '请求期间手动标题'
        monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.Yes)
        body = dialog.editors['body'].toPlainText(); dialog.adopt()
        assert dialog.editors['title'].toPlainText() == '生成的title' and dialog.editors['body'].toPlainText() == body
    finally: release.set(); wait_ai(dialog); dialog.reject(); window.close(); host.close_service()


def test_save_failure_keeps_edits_and_blocks_switch_and_close(tmp_path, monkeypatch):
    window, host, dialog, keys = build(tmp_path)
    save = dialog.service.save
    try:
        def fail(*args): raise OSError('模拟写盘失败')
        monkeypatch.setattr(dialog.service, 'save', fail)
        dialog.editors['body'].setPlainText('不能丢失的输入')
        dialog.tasks.setCurrentIndex(1)
        assert dialog.key == keys[0] and dialog.tasks.currentData() == keys[0]
        dialog.reject(); assert dialog.isVisible() and '保存失败' in dialog.save_status.text()
        assert dialog.editors['body'].toPlainText() == '不能丢失的输入'
        assert dialog.save_button.isVisible() and dialog.save_button.text()=='重试保存'
        dialog.save_button.click()
        assert dialog.dirty and dialog.save_button.isVisible()
        monkeypatch.setattr(dialog.service, 'save', save)
        dialog.save_button.click()
        assert not dialog.dirty and dialog.save_button.isHidden()
        assert dialog.service.get(dialog.track,keys[0])['current']['body']=='不能丢失的输入'
    finally:
        monkeypatch.setattr(dialog.service, 'save', save)
        dialog.reject(); window.close(); host.close_service()


def test_reference_preview_cancel_and_adopt(tmp_path, monkeypatch):
    window, host, dialog, keys = build(tmp_path)
    try:
        # Independent title/body sampling requires two different source notes.
        host.service.import_items(dialog.track,[Candidate('note','second','参考笔记','原文',source_key='second',fingerprint='second')])
        dialog.fields['topics'].setChecked(False)
        dialog.editors['body'].setPlainText('手动草稿'); dialog.flush()
        monkeypatch.setattr(CompareDialog, 'exec', lambda self: QDialog.Rejected)
        dialog.random_reference(); assert dialog.editors['body'].toPlainText() == '手动草稿'
        monkeypatch.setattr(CompareDialog, 'exec', lambda self: QDialog.Accepted)
        dialog.random_reference(); assert dialog.editors['body'].toPlainText() == '原文'
        assert '参考笔记' in dialog.sources.text()
        # At minimum size, save and AI status remain inside the workbench.
        dialog.resize(940, 650); APP.processEvents()
        for widget in (dialog.save_status, dialog.ai_status, dialog.generate_button):
            assert dialog.rect().contains(widget.mapTo(dialog, widget.rect().bottomRight()))
    finally: dialog.reject(); window.close(); host.close_service()


def test_unreadable_key_settings_can_be_reentered_without_destroying_old_file(tmp_path):
    import json
    from xhs_assistant.copywriting import DEFAULT_PROMPT, FIELDS
    store = AISettings(tmp_path)
    store.path.write_text(json.dumps({'base_url': DEFAULT_CONFIG['base_url'], 'model': 'custom-model', 'key_encrypted': 'invalid'}), encoding='utf-8')
    before = store.path.read_bytes()
    dialog = SettingsDialog(None, store, {'prompts': {f: DEFAULT_PROMPT for f in FIELDS}})
    assert dialog.key.text() == '' and dialog.model.text() == 'custom-model' and '重新填写' in dialog.status.text()
    assert store.path.read_bytes() == before
    dialog.key.setText('synthetic-new-key'); dialog.save()
    assert store.load()['api_key'] == 'synthetic-new-key'


def test_random_ui_uses_selected_fields_and_freezes_candidate_scope(tmp_path, monkeypatch):
    window, host, dialog, keys = build(tmp_path)
    try:
        dialog.editors['body'].setPlainText('保留正文')
        dialog.editors['topics'].setPlainText('保留话题'); dialog.flush()
        dialog.fields['body'].setChecked(False); dialog.fields['topics'].setChecked(False)
        def inspect(preview):
            assert len(preview.columns) == 2
            assert preview.columns[1]['title'].toPlainText() == '参考笔记'
            assert preview.columns[1]['body'].toPlainText() == ''
            assert '本次不变' in preview.columns[1]['body'].placeholderText()
            dialog.fields['body'].setChecked(True)
            return QDialog.Accepted
        monkeypatch.setattr(CompareDialog, 'exec', inspect)
        dialog.random_reference()
        assert dialog.editors['body'].toPlainText() == '保留正文'
        assert dialog.editors['topics'].toPlainText() == '保留话题'
        assert dialog.editors['title'].toPlainText() == '参考笔记'
        for check in dialog.fields.values(): check.setChecked(False)
        dialog.random_reference(); assert '先勾选' in dialog.ai_status.text()
        dialog.tasks.setCurrentIndex(1); assert dialog.previous_reference is None
    finally: dialog.reject(); window.close(); host.close_service()


def test_prompt_only_save_preserves_existing_connection_parameters(tmp_path):
    from xhs_assistant.copywriting import DEFAULT_PROMPT, FIELDS
    store = AISettings(tmp_path)
    config = {**DEFAULT_CONFIG, 'api_key': 'synthetic', 'json_mode': True, 'temperature': .3, 'timeout': 145}
    store.save(config)
    preferences = {'prompts': {f: DEFAULT_PROMPT for f in FIELDS}}
    dialog = SettingsDialog(None, store, preferences)
    assert dialog.connection_toggle.text() == '展开接口配置'
    assert '已填写' in dialog.connection_status.text()
    dialog.prompts['title'].setPlainText('新的提示词'); dialog.save()
    assert store.load() == config
    assert preferences['prompts']['title'] == '新的提示词'
    fresh = AISettings(tmp_path/'fresh').load()
    assert fresh['json_mode'] is False and fresh['temperature'] is None


def build_embedded(tmp_path, quantity=2):
    window = MainWindow(Runtime(tmp_path/'data')); host = window.library
    track, other, product, photos = seed(host, tmp_path)
    keys = Production(host.service).create_plan(Production(host.service).preview(track, product, 'spread', 5, quantity))
    host.production.reload(); settle(host)
    window.show(); host.tabs.setCurrentWidget(host.production); APP.processEvents()
    return window, host, host.production, track, other, product, keys


def test_embedded_select_edit_random_conflict_and_restart(tmp_path):
    window, host, ui, track, other, product, keys = build_embedded(tmp_path)
    try:
        panel = ui.copy; key = panel.key
        assert key and ui.detail['draft']['id'] == key and not panel.isWindow()
        panel.editors['body'].setPlainText('本篇手动正文')
        ui.tasks.setCurrentRow(1); settle(host)
        assert panel.key != key
        ui.tasks.setCurrentRow(0); settle(host)
        assert panel.editors['body'].toPlainText() == '本篇手动正文'
        for f, check in panel.fields.items(): check.setChecked(f == 'title')
        panel.random_reference(); assert panel.random_candidate and not panel.candidate_editors['title'].isHidden()
        panel.reject(); assert panel.editors['title'].isVisible() and panel.random_candidate is None
        panel.random_reference()
        panel.editors['title'].setPlainText('预览后手改')
        panel.adopt_candidate(); assert '草稿已变化' in panel.ai_status.text()
        assert panel.editors['title'].toPlainText() == '预览后手改'
        panel.random_reference(); panel.adopt_candidate()
        assert panel.editors['title'].toPlainText() == '参考笔记'
        assert panel.editors['body'].toPlainText() == '本篇手动正文'
        panel.editors['title'].setPlainText('关闭前保存')
        window.close()
        assert Copywriting(host.service).get(track, key)['current']['title'] == '关闭前保存'
    finally: window.close(); host.close_service()


def test_embedded_save_failure_blocks_task_product_track_and_close(tmp_path, monkeypatch):
    window, host, ui, track, other, product, keys = build_embedded(tmp_path)
    panel = ui.copy; save = panel.service.save
    try:
        another = host.service.save_product(track, '00002', name='另一个商品')
        Production(host.service).create_plan(Production(host.service).preview(track, another, 'spread', 5, 1))
        ui.reload(); settle(host)
        key = panel.key
        monkeypatch.setattr(panel.service, 'save', lambda *args: (_ for _ in ()).throw(OSError('模拟保存失败')))
        panel.editors['body'].setPlainText('未能保存的手改')
        ui.tasks.setCurrentRow(1); assert panel.key == key
        ui.products.setCurrentIndex(ui.products.findData(another)); assert ui.products.currentData() == product
        host.tracks.setCurrentIndex(host.tracks.findData(other)); assert host.current_track() == track
        window.close(); assert window.isVisible()
        assert panel.editors['body'].toPlainText() == '未能保存的手改'
    finally:
        monkeypatch.setattr(panel.service, 'save', save); window.close(); host.close_service()


def test_embedded_ai_cross_track_and_image_edit_preserves_text(tmp_path, monkeypatch):
    window, host, ui, track, other, product, keys = build_embedded(tmp_path)
    panel = ui.copy; entered = Event(); release = Event(); original = Copywriting.run_job
    class Client:
        def rewrite(self, *args): return '原任务生成标题'
    def delayed(service, *args):
        entered.set(); assert release.wait(8); return original(service, *args, client=Client())
    monkeypatch.setattr(Copywriting, 'run_job', delayed)
    try:
        other_product = host.service.save_product(other, 'other', name='另赛道商品')
        other_key = Production(host.service).create_plan(Production(host.service).preview(other, other_product, 'spread', 5, 1))[0]
        panel.editors['body'].setPlainText('图片排序时仍保留')
        ui.gallery.setCurrentRow(1); ui.move(first=True); settle(host)
        assert panel.editors['body'].toPlainText() == '图片排序时仍保留'
        original_key = panel.key
        AISettings(host.runtime.root).save({**DEFAULT_CONFIG, 'api_key': 'fake-key'})
        for f, check in panel.fields.items(): check.setChecked(f == 'title')
        panel.generate(); assert entered.wait(2)
        root = host.runtime.root
        host.use_directory(tmp_path/'blocked-directory')
        assert host.runtime.root == root and not (tmp_path/'blocked-directory').exists()
        host.tracks.setCurrentIndex(host.tracks.findData(other)); settle(host)
        assert panel.key == other_key and panel.track == other
        panel.editors['body'].setPlainText('另赛道当前文案')
        window.close(); assert window.isVisible()
        release.set(); wait_ai(panel)
        assert panel.editors['body'].toPlainText() == '另赛道当前文案'
        assert panel.jobs.count() == 0
        host.tracks.setCurrentIndex(host.tracks.findData(track)); settle(host)
        assert panel.key == original_key and panel.jobs.count() == 1
        assert panel.candidate_editors['title'].toPlainText() == '原任务生成标题'
        assert panel.editors['title'].toPlainText() != '原任务生成标题'
        panel.adopt_candidate(); assert panel.editors['title'].toPlainText() == '原任务生成标题'
    finally: release.set(); wait_ai(panel); window.close(); host.close_service()


def test_connection_disclosure_is_button_and_status_independent(tmp_path):
    from PySide6.QtWidgets import QPushButton
    from xhs_assistant.copywriting import FIELDS, DEFAULT_PROMPT
    store = AISettings(tmp_path); prefs = {'prompts': {f: DEFAULT_PROMPT for f in FIELDS}}
    dialog = SettingsDialog(None, store, prefs)
    assert isinstance(dialog.connection_toggle, QPushButton) and not dialog.connection_toggle.isCheckable()
    assert '未填完整' in dialog.connection_status.text()
    dialog.key.setText('fake-only'); assert '已填写' in dialog.connection_status.text()
    dialog.toggle_connection(); assert dialog.connection_toggle.text() == '展开接口配置'
    assert '已填写' in dialog.connection_status.text()
    dialog.save()
    again = SettingsDialog(None, store, prefs)
    assert '已填写' in again.connection_status.text() and again.connection_toggle.text() == '展开接口配置'
    again.reject()


def test_media_save_is_local_keeps_candidates_editor_and_list(tmp_path, monkeypatch):
    window, host, ui, track, other, product, keys = build_embedded(tmp_path)
    panel = ui.copy; entered = Event(); release = Event(); original = Production.reorder
    def delayed(service, *args):
        entered.set(); assert release.wait(8); return original(service, *args)
    monkeypatch.setattr(Production, 'reorder', delayed)
    try:
        for f, check in panel.fields.items(): check.setChecked(f == 'title')
        panel.random_reference(); candidate = panel.random_candidate
        task_item = ui.tasks.currentItem(); task_scroll = ui.tasks.verticalScrollBar().value()
        second_image = ui.gallery.item(1); old_icon = second_image.icon().cacheKey()
        monkeypatch.setattr(ui, 'reload', lambda *args: (_ for _ in ()).throw(AssertionError('不应重载清单')))
        monkeypatch.setattr(panel, 'activate', lambda *args: (_ for _ in ()).throw(AssertionError('不应重载文案')))
        ui.gallery.setCurrentRow(1); ui.move(first=True); assert entered.wait(2)
        assert host.tabs.isEnabled() and panel.isEnabled() and panel.editors['body'].isEnabled()
        assert not ui.tasks.isEnabled() and not ui.products.isEnabled()
        assert ui.gallery.count() == 2 and ui.large_preview.pixmap() is not None
        panel.editors['body'].setPlainText('图片保存期间新输入'); panel.flush()
        release.set(); settle(host)
        assert ui.tasks.currentItem() is task_item and ui.tasks.verticalScrollBar().value() == task_scroll
        assert ui.gallery.item(0) is second_image and ui.gallery.item(0).icon().cacheKey() == old_icon
        assert panel.random_candidate == candidate and not panel.candidate_editors['title'].isHidden()
        assert panel.editors['body'].toPlainText() == '图片保存期间新输入'
        assert ui.tasks.isEnabled() and host.tracks.isEnabled() and host.tabs.tabBar().isEnabled()
    finally: release.set(); settle(host); window.close(); host.close_service()


def test_media_failure_retains_view_and_unlocks_retry(tmp_path, monkeypatch):
    window, host, ui, track, other, product, keys = build_embedded(tmp_path)
    original = Production.set_active
    try:
        before = [s['id'] for s in ui.active_slots()]; task_item = ui.tasks.currentItem()
        def fail(*args): raise OSError('模拟图片保存失败')
        monkeypatch.setattr(Production, 'set_active', fail)
        ui.remove(); settle(host)
        assert [s['id'] for s in ui.active_slots()] == before and ui.gallery.count() == 2
        assert ui.tasks.currentItem() is task_item and ui.tasks.isEnabled() and ui.copy.isEnabled()
        assert '模拟图片保存失败' in ui.saved.text()
        monkeypatch.setattr(Production, 'set_active', original)
        ui.remove(); settle(host)
        assert ui.gallery.count() == 1 and '0/1' in ui.tasks.item(ui.tasks.currentRow(),4).text()
        ui.restore_slot(); settle(host)
        assert ui.gallery.count() == 2 and '0/2' in ui.tasks.item(ui.tasks.currentRow(),4).text()
        assert ui.tasks.currentItem() is task_item
    finally: window.close(); host.close_service()
