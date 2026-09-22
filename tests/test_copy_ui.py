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
        dialog.editors['body'].setPlainText('最新正文✨')
        end = time.monotonic()+3
        while dialog.dirty and time.monotonic() < end: APP.processEvents(); time.sleep(.02)
        assert not dialog.dirty and '已保存' in dialog.save_status.text()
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
    finally:
        monkeypatch.setattr(dialog.service, 'save', save)
        dialog.reject(); window.close(); host.close_service()


def test_reference_preview_cancel_and_adopt(tmp_path, monkeypatch):
    window, host, dialog, keys = build(tmp_path)
    try:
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
    assert not dialog.connection_toggle.isChecked()
    dialog.prompts['title'].setPlainText('新的提示词'); dialog.save()
    assert store.load() == config
    assert preferences['prompts']['title'] == '新的提示词'
    fresh = AISettings(tmp_path/'fresh').load()
    assert fresh['json_mode'] is False and fresh['temperature'] is None
