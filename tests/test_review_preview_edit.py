from image_menu_helpers import menu_action
from pathlib import Path

from PySide6.QtWidgets import QDialog, QPlainTextEdit, QPushButton, QLabel
from test_copy_ui import build_embedded
from test_production_ui import APP, settle
from test_image_processing import success_runner
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.image_processing import default_settings
from xhs_assistant.ai_client import DEFAULT_CONFIG
from content_fixtures import live_ready, reviewed


def test_completed_copy_hides_history_but_new_and_manual_candidates_open(tmp_path):
    w, h, ui, track, _, _, _ = build_embedded(tmp_path)
    panel = ui.copy; key = panel.key
    try:
        config = {**DEFAULT_CONFIG, 'api_key': 'fake'}
        job, payload = panel.service.start_job(track, key, ['title'], {'title': '改写'}, config)
        class Client:
            def rewrite(self, *args): return '候选标题'
        panel.service.run_job(job, payload, config, client=Client())
        progress = ContentProgress(h.service)
        panel.editors['body'].setPlainText('已手动核对正文');panel.flush()
        progress.confirm(track, key, 'copy', panel.current['revision'])
        panel.clear_view(); panel.activate(track, key)
        assert panel.jobs.count() == 1 and panel.candidate_title.isHidden()
        panel.toggle_candidate(); assert not panel.candidate_title.isHidden()
        assert panel.candidate_editors['title'].toPlainText() == '候选标题'
        panel.hide_candidate(); panel.refresh_jobs()
        assert not panel.candidate_title.isHidden()
    finally: w.close(); h.close_service()


def test_review_image_order_delete_and_copy_save_cancel_failure(tmp_path, monkeypatch):
    from PySide6.QtGui import QFont, QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei', 10))
    # This test edits the completed note; remaining-task navigation has its own tests.
    w, h, ui, track, _, _, _ = build_embedded(tmp_path, quantity=1)
    key = ui.copy.key; flow = ui.content_flow; preview = flow.review_preview
    try:
        fake = tmp_path/'fake.exe'; fake.write_bytes(b'fixture')
        settings = {**default_settings(), 'executable': str(fake)}
        slots = ui.active_slots(); ids = [s['id'] for s in slots]
        processing = ui.processing.service
        reviewed(h.service,track,key)
        jobs = processing.submit(track, key, ui.detail['draft']['revision'], ids, settings)
        processing.run(jobs, settings, runner=success_runner)
        ui.reload(key); settle(h)
        ui.copy.editors['title'].setPlainText('已核对成稿标题');ui.copy.flush()
        flow.service.confirm(track, key, 'copy', ui.copy.current['revision'])
        live_ready(h.service, track, key)
        flow.switch(3); APP.processEvents(); assert flow.index == 3
        assert not preview.product_image.pixmap().isNull()
        flow.advance(); settle(h); assert flow.state['review']
        assert ui.task_filter.currentData() == '待发布'
        assert ui.tasks.count() == 1 and ui.copy.key == key
        assert next(r for r in ui.records if r['id'] == key)['pending_step'] == '成稿已确认'
        preview.gallery.setCurrentRow(1)
        menu_action(preview.image_menu,'cover').trigger(); settle(h)
        assert flow.index==0 and not flow.state['images']
        reviewed(h.service,track,key,materialize=False);live_ready(h.service,track,key);flow.switch(3)
        assert [s['id'] for s in ui.active_slots()] == ids[::-1], (flow.message.text(),preview.gallery.currentRow(),menu_action(preview.image_menu,'cover').isEnabled(),ui.copy.fill_locked,ui.processing.running)
        assert preview.gallery.currentRow() == 0 and not flow.state['review']
        assert ui.task_filter.currentData() == '制作中' and ui.copy.key == key
        assert next(r for r in ui.records if r['id'] == key)['pending_step'] in ('待审核图片','待核对成稿')
        assert not menu_action(preview.image_menu,'previous').isEnabled()
        menu_action(preview.image_menu,'next').trigger(); settle(h)
        reviewed(h.service,track,key,materialize=False);live_ready(h.service,track,key);flow.switch(3)
        assert [s['id'] for s in ui.active_slots()] == ids
        assert preview.gallery.currentRow() == 1
        menu_action(preview.image_menu,'previous').trigger(); settle(h)
        reviewed(h.service,track,key,materialize=False);live_ready(h.service,track,key);flow.switch(3)
        assert [s['id'] for s in ui.active_slots()] == ids[::-1]
        paths = [Path(s['path']) for s in ui.active_slots()]
        menu_action(preview.image_menu,'delete').trigger(); settle(h)
        reviewed(h.service,track,key,materialize=False);live_ready(h.service,track,key);flow.switch(3)
        assert len(ui.active_slots()) == 1 and all(p.is_file() for p in paths)
        assert not next(s for s in ui.detail['slots'] if s['id'] == ids[1])['active']
        assert flow.index == 3
        before = ui.copy.values()
        def cancel(dialog):
            dialog.findChildren(QPlainTextEdit)[0].setPlainText('取消的输入')
            dialog.reject(); return QDialog.Rejected
        monkeypatch.setattr(QDialog, 'exec', cancel)
        preview.edit_copy.click(); assert ui.copy.values() == before
        original = ui.copy.service.save
        def edit(dialog):
            editors = dialog.findChildren(QPlainTextEdit)
            for editor, value in zip(editors, ('预览修改标题', '修改正文', '#耳饰 #日常')):
                editor.setPlainText(value)
            save = next(b for b in dialog.findChildren(QPushButton) if b.text() == '保存修改')
            for title, body in [('中'*21, '正文'), ('有效标题', ''), ('', '正文')]:
                editors[0].setPlainText(title); editors[1].setPlainText(body); save.click()
                assert ui.copy.values() == before
                assert dialog.result() != QDialog.Accepted
            editors[0].setPlainText('预览修改标题'); editors[1].setPlainText('修改正文')
            def fail(*args, **kwargs): raise OSError('模拟写盘失败')
            monkeypatch.setattr(ui.copy.service, 'save', fail)
            save.click()
            assert any('保存失败' in label.text() for label in dialog.findChildren(QLabel))
            assert editors[0].toPlainText() == '预览修改标题'
            monkeypatch.setattr(ui.copy.service, 'save', original)
            save.click(); return QDialog.Accepted
        monkeypatch.setattr(QDialog, 'exec', edit)
        preview.edit_copy.click(); APP.processEvents()
        assert ui.copy.values()['title'] == '预览修改标题'
        assert not flow.state['copy'] and not flow.state['review']
        assert next(r for r in ui.records if r['id'] == key)['pending_step'] == '待确认文案'
        ui.copy.clear_view(); ui.copy.activate(track, key)
        assert ui.copy.values() == {'title': '预览修改标题', 'body': '修改正文', 'topics': '#耳饰 #日常'}
        w.resize(1440, 980); flow.refresh(); APP.processEvents()
        h.navigate('任务编排'); w.show(); APP.processEvents()
        w.grab().save(str(tmp_path/'review-edit.png'))
        assert flow.index == 0 and not flow.primary.isEnabled()
        flow.panel.confirm_current_copy();flow.switch(3)
        assert flow.index==3 and flow.primary.isEnabled()
        image_versions = [s['adopted_version_id'] for s in ui.active_slots()]
        flow.primary.click(); settle(h)
        assert flow.index == 3 and flow.state['copy'] and flow.state['mobile_confirmed'] and not flow.state['queued']
        assert ui.task_filter.currentData() == '待发布'
        assert image_versions == [s['adopted_version_id'] for s in ui.active_slots()]
        confirmation = h.service.query('SELECT copy_revision FROM content_confirmations WHERE draft_id=?', (key,))[0]
        assert confirmation['copy_revision'] == ui.copy.current['revision']
    finally: settle(h); w.close(); h.close_service()
