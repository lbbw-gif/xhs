from threading import Event
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QHeaderView, QMessageBox, QPlainTextEdit, QPushButton

from content_fixtures import reviewed
from test_codex_queue import notes, pump, setup_queue
from test_content_workflow_stages import workspace
from test_local_pipeline_queue import ANCHOR, OfflineCleaner, offline_live, render_stub
from test_production_ui import APP, settle
from xhs_assistant.codex_runtime import settings
from xhs_assistant.codex_queue import KEY as AI_QUEUE_KEY
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.content_unified_ui import LIVE_STAGE
from xhs_assistant.image_processing import default_settings
from xhs_assistant.library import encode
from xhs_assistant.local_pipeline_queue import KEY as LOCAL_QUEUE_KEY
from xhs_assistant.photo_location import default_anchor, note_anchor, save_anchor
from xhs_assistant.storage import Runtime


def queue_row(key, state, *, error='', **values):
    return dict(id=key, draft=key, track='test-track', title=key, state=state, error=error,
                mode='bundle', done=0, rounds=[], priority=1, **values)


def generate_bundle(ui, panel, tmp_path, rows):
    # Reuse the deterministic per-lane session IDs from the real queue tests.
    adapter = setup_queue(panel.runtime, tmp_path)
    adapter.shutdown()
    panel.bulk.submit(rows, 'bundle', [])
    pump(lambda: not panel.bulk.pending)
    assert all(item['state'] == 'succeeded' for item in panel.bulk.items)
    settle(ui.host)


def test_unified_live_address_can_be_set_and_cleared_before_review(workspace, monkeypatch):
    _, host, ui, panel = workspace
    from xhs_assistant.capture_location_ui import LocationDialog
    assert panel.flow.index == 0 and not panel.flow.state['copy']
    assert '未设置' in ui.live_default_button.text()
    choices = iter([ANCHOR, None])

    def choose(dialog):
        assert dialog.windowTitle() == '统一设置 Live 生成地址'
        dialog.apply_location(next(choices))
        return dialog.result()

    monkeypatch.setattr(LocationDialog, 'exec', choose)
    ui.live_default_button.click()
    assert ANCHOR.address in ui.live_default_button.toolTip()
    assert default_anchor(host.service)['address'] == ANCHOR.address
    assert note_anchor(host.service, ui.copy.key) is None
    save_anchor(host.service, ui.copy.track, ui.copy.key, ANCHOR)
    ui.live_default_button.click()
    assert '未设置' in ui.live_default_button.text()
    assert default_anchor(host.service) is None and note_anchor(host.service, ui.copy.key)


def test_approve_all_and_next_adopts_enqueues_local_and_advances_selection(workspace, tmp_path, monkeypatch):
    _, host, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ui.reload(rows[0]['id'])
    settle(host)
    generate_bundle(ui, panel, tmp_path, rows)
    queue = panel.flow.local_queue
    queue.pause()
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: (_ for _ in ()).throw(
        AssertionError('审核成功不能弹窗')))
    draft = ui.copy.key
    assert panel.approve_all_next.isVisible() and panel.approve_all_next.objectName() == 'flowPrimary'
    panel.approve_all_next.click()
    settle(host)
    state = ContentProgress(host.service).state(ui.copy.track, draft)
    assert state['copy'] and state['images']
    assert queue.state_for(draft)['state'] == 'queued'
    assert ui.copy.key == rows[1]['id']
    assert not panel.bulk_window.isVisible()


def test_single_bundle_keeps_review_visible_until_all_images_are_ready(workspace, tmp_path):
    _, _, ui, panel = workspace
    adapter = setup_queue(panel.runtime, tmp_path)
    adapter.shutdown()
    ui.tasks.currentItem().setCheckState(Qt.Checked)
    panel.bulk.copy_ready.connect(panel.bulk.pause)
    panel.bulk_button.menu().actions()[0].trigger()
    pump(lambda: panel.bulk.paused)

    assert panel.candidate
    assert not panel.jobs.images(panel.batch['id'])
    assert panel.approve_all_next.isVisible() and not panel.approve_all_next.isEnabled()
    assert '已完成 1 / 3 轮' in panel.status_label.text()

    panel.bulk.resume()
    pump(lambda: not panel.bulk.pending)
    assert panel.approve_all_next.isVisible() and panel.approve_all_next.isEnabled()
    assert panel.status_label.text() == '图文候选已齐，可以审核。'
    panel.flow.local_queue.pause()
    panel.approve_all_next.click()
    state = ContentProgress(ui.host.service).state(ui.copy.track, ui.copy.key)
    assert state['copy'] and state['images']
    assert panel.flow.local_queue.state_for(ui.copy.key)['state'] == 'queued'


def test_pipeline_progress_reads_and_updates_only_changed_draft(workspace, monkeypatch):
    _, host, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ui.reload(rows[0]['id'])
    settle(host)
    from xhs_assistant.production import Production
    requested, repainted = [], []
    list_drafts = Production.list_drafts
    update_record = ui.tasks.update_record
    other = next(ui.tasks.item(i) for i in range(ui.tasks.count())
                 if ui.tasks.item(i).data(Qt.UserRole)['id'] == rows[1]['id'])
    other.setCheckState(Qt.Checked)

    def list_only_requested(service, track, *, draft_ids=None):
        requested.append(tuple(draft_ids) if draft_ids is not None else None)
        return list_drafts(service, track, draft_ids=draft_ids)

    def update_only_changed(index, record):
        repainted.append(record['id'])
        update_record(index, record)

    monkeypatch.setattr(Production, 'list_drafts', list_only_requested)
    monkeypatch.setattr(ui.tasks, 'update_record', update_only_changed)
    panel.bulk.submit(rows[:1], 'copy', ['title'])
    panel.bulk.pause()
    ui.refresh_pipeline_cards()
    assert requested == [(rows[0]['id'],)]
    assert repainted == [rows[0]['id']]
    assert ui.tasks.item(other.row()) is other and other.checkState() == Qt.Checked


@pytest.mark.parametrize('has_remaining', [False, True])
def test_opening_confirmed_note_defaults_to_review_preview(workspace, tmp_path, offline_live, has_remaining):
    _, host, ui, panel = workspace
    track, draft = ui.copy.track, ui.copy.key
    if has_remaining:
        remaining, = notes(panel.jobs, track, 1)
        ui.reload(draft)
        settle(host)
    reviewed(host.service, track, draft)
    executable = tmp_path/'cleaner.exe'
    executable.touch()
    ui.processing.service.save_settings({**default_settings(), 'executable': str(executable)})
    save_anchor(host.service, track, draft, ANCHOR)
    flow = panel.flow
    flow.local_queue.engine = OfflineCleaner()
    editor = ui.copy.editors['body']
    editor.setFocus()
    APP.processEvents()
    flow.local_queue.enqueue(track, draft, '自动成稿')
    pump(lambda: flow.local_queue.state_for(draft)['state'] == 'succeeded')
    if has_remaining:
        pump(lambda: ui.copy.key == remaining['id'])
        assert ui.task_filter.currentData() == '制作中'
        assert [ui.tasks.item(index).data(Qt.UserRole)['id'] for index in range(ui.tasks.count())] == [remaining['id']]
        ui.task_filter.setCurrentIndex(ui.task_filter.findData('待发布'))
    else:
        pump(lambda: ui.task_filter.currentData() == '待发布')
        assert ui.copy.key == draft
        assert ui.tasks.count() == 1
        assert flow.index == 0 and flow.state['mobile_confirmed']
        assert not flow.primary.isVisible() and flow.buttons[3].isEnabled()
        assert editor.hasFocus()
        assert panel.status_label.text() == '成稿已确认 · 待分发'
        ui.show_task()
    settle(host)
    assert ui.copy.key == draft
    assert flow.index == 3 and ui.workspaces.currentIndex() == 3
    assert flow.mobile_dispatch.isVisible() and flow.buttons[4].isEnabled()


def test_layout_geometry_at_minimum_window_1180x800(workspace, tmp_path, monkeypatch):
    window, host, ui, panel = workspace
    window.resize(1180, 800)
    APP.processEvents()
    assert window.size().toTuple() == (1180, 800)
    assert panel.flow.pipeline_bar.isHidden()
    adapter = setup_queue(panel.runtime, tmp_path)
    adapter.shutdown()
    ui.tasks.currentItem().setCheckState(Qt.Checked)
    def unexpected_dialog(*args):
        raise AssertionError('提交批量图文制作后不能自动弹窗')
    monkeypatch.setattr(QMessageBox, 'information', unexpected_dialog)
    monkeypatch.setattr(QMessageBox, 'warning', unexpected_dialog)
    command = panel.bulk_button.menu().actions()[0]
    assert command.text() == '批量图文制作（文案 + 首轮图）'
    command.trigger()
    assert panel.bulk.items and not panel.bulk_window.isVisible()
    pump(lambda: not panel.bulk.pending)
    ui.refresh_pipeline_cards()
    APP.processEvents()
    bar = panel.flow.pipeline_bar
    assert bar.isVisible() and bar.height() == 42
    assert window.rect().contains(bar.mapTo(window, QPoint(0, 0)))
    assert window.rect().contains(bar.mapTo(window, bar.rect().bottomRight()))
    assert host.processing_footer.isHidden()
    assert panel.stage_scroll.horizontalScrollBar().maximum() == 0
    for control in (panel.generate, panel.approve_all_next):
        assert control.isVisible() and not panel.stage_scroll.isAncestorOf(control)
        assert control.geometry().top() > panel.stage_scroll.geometry().bottom()
        assert control.width() >= control.sizeHint().width()
        assert panel.rect().contains(control.geometry())
    buttons = [button for button in panel.findChildren(QPushButton) if button.isVisible()
               and button.geometry().top() > panel.stage_scroll.geometry().bottom()]
    assert sum(button.objectName() == 'flowPrimary' for button in buttons) == 1
    if ui.task_pane.isHidden():
        panel.tasks_button.click()
    APP.processEvents()
    assert ui.task_pane.isVisible() and panel.stage_scroll.horizontalScrollBar().maximum() == 0
    item = ui.tasks.item(ui.tasks.currentRow(), 3)
    note = ui.tasks.currentItem().data(Qt.UserRole)
    assert note['pipeline_badge'] == ('待审核', 'amber')
    delegate = ui.tasks.itemDelegateForColumn(3)
    row = ui.tasks.visualItemRect(item)
    title, pill, extra, progress = delegate.geometry(row, 80)
    assert row.height() == 108
    assert not title.intersects(pill) and not pill.intersects(progress)
    assert extra.left() == pill.right() + 8 and not extra.intersects(pill)
    detail = panel.show_bulk()
    APP.processEvents()
    assert not detail.isModal() and detail.tabs.count() == 2
    assert not detail.findChildren(QPlainTextEdit)
    for table in detail.tables:
        assert table.columnCount() == 6 and not table.showGrid()
        assert table.verticalHeader().defaultSectionSize() == 42
        assert table.horizontalHeader().sectionResizeMode(4) == QHeaderView.Stretch
    detail.close()

    error = '会话暂时无法继续，请恢复该笔记的图片并核对后重新提交。' * 5
    ai = panel.bulk
    ai.items.extend([
        queue_row('需重新提交', 'failed', error=error, requires_resubmit=True),
        dict(queue_row('可重试', 'failed', error='启动失败'), batch=ai.items[0]['batch'], rounds=[{'kind': 'copy'}]),
        dict(queue_row('优先排队', 'queued'), priority=0),
    ])
    ai.paused = True
    panel.flow.local_queue.items.extend([
        queue_row('生成实况中', 'live_generating'),
        queue_row('地址缺失', 'needs_location'),
        queue_row('等待审核', 'stale'),
    ])
    ai.changed.emit()
    APP.processEvents()
    assert bar.toggle_pause_btn.text() == '继续'
    assert '失败 2' in bar.alert_chip.text() and bar.retry_failed_btn.text() == '重试失败 (1)'
    assert '其余 1 项需打开笔记处理' in bar.alert_chip.toolTip()
    for button in (bar.ai_chip, bar.local_chip, bar.alert_chip, bar.retry_failed_btn, bar.toggle_pause_btn, bar.details_btn):
        assert button.isVisible()
        assert bar.rect().contains(button.mapTo(bar, QPoint(0, 0)))
        assert bar.rect().contains(button.mapTo(bar, button.rect().bottomRight()))
        assert button.width() >= button.minimumSizeHint().width()
    detail = bar.show_details(0)
    detail.resize(760, 460)
    APP.processEvents()
    table = detail.tables[0]
    row = next(index for index in range(table.rowCount()) if table.item(index, 0).text() == '需重新提交')
    assert table.item(row, 4).text() == error and table.textElideMode() == Qt.ElideNone
    assert table.rowHeight(row) > table.verticalHeader().defaultSectionSize()
    detail.tabs.setCurrentIndex(1)
    APP.processEvents()
    holder = detail.tables[1].cellWidget(1, 5)
    buttons = holder.findChildren(QPushButton)
    assert [button.text() for button in buttons] == ['选地址并继续', '取消排队']
    for button in buttons:
        assert holder.rect().contains(button.geometry())
        assert button.width() >= button.sizeHint().width()
    detail.close()


def test_rapid_review_rolls_back_both_approvals_if_queue_save_fails(workspace, tmp_path, monkeypatch):
    _, host, ui, panel = workspace
    row = ui.tasks.currentItem().data(Qt.UserRole)
    generate_bundle(ui, panel, tmp_path, [row])
    progress = ContentProgress(host.service)
    before = progress.state(ui.copy.track, ui.copy.key)

    def fail(_):
        raise ValueError('测试：队列保存失败')

    monkeypatch.setattr('xhs_assistant.local_pipeline_queue.encode', fail)
    panel.approve_all_next.click()
    after = progress.state(ui.copy.track, ui.copy.key)
    assert after == before
    assert not panel.flow.local_queue.items
    assert '队列保存失败' in panel.flow.message.text()


def test_background_queue_updates_keep_feedback_focus_and_follow_navigation(workspace, tmp_path):
    window, host, ui, panel = workspace
    current = ui.tasks.currentItem().data(Qt.UserRole)
    generate_bundle(ui, panel, tmp_path, [current])
    other = notes(panel.jobs, ui.copy.track, 1)
    panel.copy_feedback_toggle.setChecked(True)
    panel.feedback.setFocus()
    panel.feedback.setText('保留正在编辑的意见')
    panel.feedback.setCursorPosition(2)
    panel.bulk.submit(other, 'bundle', [])
    pump(lambda: panel.bulk.running)
    assert panel.feedback.hasFocus()
    assert panel.feedback.text() == '保留正在编辑的意见'
    assert panel.feedback.cursorPosition() == 2
    assert host.processing_footer.isHidden()
    host.navigate('商品库')
    assert host.processing_footer.isVisible() and 'AI 队列' in host.processing_footer_text.text()
    host.navigate('任务编排')
    assert host.processing_footer.isHidden()
    pump(lambda: not panel.bulk.pending)
    assert ui.copy.key == current['id']
    assert panel.feedback.text() == '保留正在编辑的意见'
    window.resize(1440, 900)
    APP.processEvents()
    assert panel.flow.pipeline_bar.height() == 42


def test_window_stays_open_during_local_processing(workspace, monkeypatch):
    window, host, _, panel = workspace
    with monkeypatch.context() as patch:
        patch.setattr(type(panel.flow.local_queue), 'running', property(lambda _: True))
        event = QCloseEvent()
        window.closeEvent(event)
        assert not event.isAccepted()
        assert '本地后处理正在进行' in host.status.text()


@pytest.mark.parametrize('proceed', [True, False])
def test_close_suspends_local_dispatch_during_save_prompt(workspace, monkeypatch, proceed):
    window, host, ui, panel = workspace
    track, draft = ui.copy.track, ui.copy.key
    reviewed(host.service, track, draft)
    queue = panel.flow.local_queue
    attempts = []

    def process(item, _):
        attempts.append(item['draft'])
        return dict(state='needs_location', error='')

    monkeypatch.setattr(queue, '_process', process)
    queue.enqueue(track, draft, '准备处理')
    assert queue.timer.isActive()
    ui.copy.editors['body'].setPlainText('关闭前编辑的正文')
    assert ui.copy.dirty
    host.plan_workspace.dirty = True
    prompts = []

    def answer(*_):
        prompts.append(True)
        APP.processEvents()
        queue.dispatch()
        assert queue.dispatch_suspended and not queue.running and not attempts
        return QMessageBox.Yes if proceed else QMessageBox.No

    monkeypatch.setattr(QMessageBox, 'question', answer)
    assert window.close() == proceed and prompts == [True]
    if proceed:
        assert queue.closing and not queue.timer.isActive() and not attempts
        assert queue.state_for(draft)['state'] == 'queued'
    else:
        assert not queue.dispatch_suspended and not queue.paused
        pump(lambda: queue.state_for(draft)['state'] == 'needs_location')
        assert attempts == [draft]
        host.plan_workspace.dirty = False


@pytest.mark.parametrize('open_succeeds', [True, False])
def test_switch_directory_suspends_old_dispatch_and_refreshes_both_queues(workspace, tmp_path, monkeypatch, open_succeeds):
    _, host, ui, panel = workspace
    target = tmp_path / 'second-test-library'
    new = Runtime(target)
    try:
        new.db.set(AI_QUEUE_KEY, encode({'items': [queue_row('new-ai', 'failed', error='新库失败')]}))
        new.db.set(LOCAL_QUEUE_KEY, encode({'items': [queue_row('new-local', 'needs_location')]}))
    finally:
        new.close()
    track, draft = ui.copy.track, ui.copy.key
    reviewed(host.service, track, draft)
    flow = panel.flow
    old_local, old_ai = flow.local_queue, panel.bulk
    old_ai.data['items'] = [queue_row('old-ai', 'failed'), queue_row('old-ai-2', 'failed')]
    old_ai.save()
    attempts = []

    def process(item, _):
        attempts.append(item['draft'])
        return dict(state='needs_location', error='')

    monkeypatch.setattr(old_local, '_process', process)
    old_local.enqueue(track, draft, '旧库等待派发')
    assert old_local.timer.isActive()
    dialog = flow.pipeline_bar.show_details(0)
    entered, release = Event(), Event()

    def open_runtime(*args, **kwargs):
        entered.set()
        if not release.wait(8) or not open_succeeds:
            raise OSError('模拟新库打开失败')
        return Runtime(*args, **kwargs)

    def leave_prompt(*_):
        APP.processEvents()
        assert old_local.dispatch_suspended and not old_local.running and not attempts
        return QMessageBox.Yes

    observed = []
    refresh = host.refresh_all

    def observe_cutover(*args):
        observed.append((flow.local_queue.library, panel.bulk.library, dict(flow.pipeline_card_states),
                         flow.pipeline_bar.alert_chip.text()))
        return refresh(*args)

    warnings = []
    host.plan_workspace.dirty = True
    monkeypatch.setattr('xhs_assistant.library_ui.Runtime', open_runtime)
    monkeypatch.setattr(QMessageBox, 'question', leave_prompt)
    monkeypatch.setattr(QMessageBox, 'warning', lambda _, title, error: warnings.append(error))
    monkeypatch.setattr(host, 'refresh_all', observe_cutover)
    try:
        host.use_directory(target)
        pump(entered.is_set)
        old_local.dispatch()
        APP.processEvents()
        assert old_local.dispatch_suspended and not old_local.running and not attempts
    finally:
        release.set()
    settle(host)
    if open_succeeds:
        assert not warnings and not attempts and not dialog.isVisible()
        assert host.runtime.root == target and flow.local_queue is not old_local and panel.bulk is not old_ai
        local_lib, ai_lib, snapshot, alert = observed[0]
        assert local_lib is ai_lib is host.service
        assert set(snapshot) == {'new-ai', 'new-local'} and set(flow.pipeline_card_states) == set(snapshot)
        assert alert == '失败 1 · 待选地址 1' and not flow.pipeline_bar.isHidden()
        assert flow.pipeline_bar.toggle_pause_btn.isHidden() and flow.pipeline_bar.retry_failed_btn.isHidden()
        assert ui.processing.local_queue is flow.local_queue
    else:
        assert warnings == ['模拟新库打开失败'] and not observed
        assert flow.local_queue is old_local and panel.bulk is old_ai
        assert not old_local.dispatch_suspended and not old_local.paused
        pump(lambda: old_local.state_for(draft)['state'] == 'needs_location')
        assert attempts == [draft]
        dialog.close()


def test_local_queue_changes_update_clean_and_live_controls_on_the_current_stage(workspace, tmp_path):
    _, host, ui, panel = workspace
    track, draft = ui.copy.track, ui.copy.key
    reviewed(host.service, track, draft)
    ui.render_detail(ui.service.detail(track, draft))
    flow = panel.flow
    queue = flow.local_queue
    flow.switch(2)
    APP.processEvents()
    assert flow.index == 2 and flow.primary.isEnabled()
    try:
        queue.future = object()
        queue.changed.emit()
        assert ui.processing.engine_busy and not flow.primary.isEnabled()
        assert '后台本地后处理' in flow.primary.toolTip() and flow.primary.toolTip() in flow.message.text()
    finally:
        queue.future = None
        queue.changed.emit()
    assert flow.primary.isEnabled() and not flow.primary.toolTip()

    executable = tmp_path / 'cleaner.exe'
    executable.touch()
    ui.processing.service.save_settings({**default_settings(), 'executable': str(executable)})
    queue.engine = OfflineCleaner()
    queue.enqueue(track, draft, '先完成去暗水印')
    pump(lambda: queue.state_for(draft)['state'] == 'needs_location')
    ui.render_detail(ui.service.detail(track, draft))
    flow.switch(LIVE_STAGE)
    assert flow.index == LIVE_STAGE and flow.live_export.isEnabled() and flow.live_address.isEnabled()
    item, = queue.items
    try:
        queue.future = object()
        queue.changed.emit()
        assert not flow.live_export.isEnabled() and flow.live_address.isEnabled()
        item['state'] = 'live_generating'
        queue.changed.emit()
        assert not flow.live_address.isEnabled()
    finally:
        item['state'] = 'needs_location'
        queue.future = None
        queue.changed.emit()
    assert flow.index == LIVE_STAGE and flow.live_export.isEnabled() and flow.live_address.isEnabled()


def test_rejected_single_request_keeps_the_running_notes_lock(workspace):
    _, host, ui, panel = workspace
    first = ui.copy.key
    second, = notes(panel.jobs, ui.copy.track, 1)
    ui.reload(first)
    settle(host)
    batch = panel.jobs.prepare(ui.copy.track, second['id'], settings(host.service))
    panel.generate.click()
    assert panel.runtime.running and panel.current_busy

    with pytest.raises(ValueError, match='Codex 正在处理'):
        panel.start_single(batch['id'], 'copy', fields=['title'])
    assert panel.single_draft == first and panel.current_busy
    pump(lambda: not panel.runtime.running)


def test_generate_images_queues_other_note_while_single_note_is_running(workspace, tmp_path):
    _, host, ui, panel = workspace
    first = ui.copy.key
    second, = notes(panel.jobs, ui.copy.track, 1)
    ui.reload(second['id'])
    settle(host)
    panel.confirm_current_copy()
    ui.reload(first)
    settle(host)
    panel.confirm_current_copy()

    adapter = setup_queue(panel.runtime, tmp_path)
    adapter.shutdown()
    launch = panel.runtime.override
    release = tmp_path / 'release-first'
    image_starts = []

    def launch_in_order(args, directory, payload, session):
        command = launch(args, directory, payload, session)
        image_starts.append(payload['batch_id'])
        if len(image_starts) == 1:
            code = (
                'import runpy, sys, time\nfrom pathlib import Path\n'
                f'gate = Path({str(release)!r})\n'
                'deadline = time.monotonic() + 15\n'
                'while not gate.exists() and time.monotonic() < deadline: time.sleep(.02)\n'
                'if not gate.exists(): sys.exit(1)\n'
                'sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n'
            )
            return [command[0], '-c', code, *command[1:]]
        return command

    panel.runtime.override = launch_in_order
    try:
        panel.confirm_generate.click()
        assert panel.runtime.running and panel.queue
        first_batch = panel.queue_batch
        row = next(i for i in range(ui.tasks.count())
                   if ui.tasks.item(i).data(Qt.UserRole)['id'] == second['id'])
        ui.tasks.setCurrentRow(row)
        settle(host)
        assert ui.copy.key == second['id'] and panel.runtime.running
        panel.confirm_generate.click()
        item = panel.bulk.state_for(second['id'])
        assert item and item['state'] == 'queued' and not panel.action_error
        assert '已排队' in panel.status_label.text()
        assert panel.queue_batch == first_batch
    finally:
        release.touch()

    pump(lambda: not panel.runtime.running and not panel.queue and not panel.bulk.pending)
    assert panel.bulk.state_for(second['id'])['state'] == 'succeeded'
    assert image_starts == [first_batch] * 2 + [item['batch']] * len(item['rounds'])


def test_continue_ignores_local_notes_waiting_for_an_address(workspace):
    _, _, ui, panel = workspace
    bar = panel.flow.pipeline_bar
    ai, local = bar.ai, bar.local
    ai.submit([ui.tasks.currentItem().data(Qt.UserRole)], 'copy', ['title'])
    ai.pause()
    local.items.append(dict(state='needs_location'))
    bar.refresh()

    assert bar.toggle_pause_btn.text() == '继续'
    bar.toggle_pause_btn.click()
    assert ai.enabled and not ai.paused and not local.paused
    local.items.clear()
    ai.cancel_pending()


def test_queue_title_opens_note_in_its_own_track(workspace):
    _, host, ui, panel = workspace
    track, draft = ui.copy.track, ui.copy.key
    reviewed(host.service, track, draft)
    queue = panel.flow.local_queue
    queue.pause()
    queue.enqueue(track, draft, '另一个赛道的任务')
    other_index = next(i for i in range(host.tracks.count()) if host.tracks.itemData(i) != track)
    host.tracks.setCurrentIndex(other_index)
    settle(host)
    assert host.current_track() != track and ui.copy.key != draft
    ui.search.setText('隐藏目标笔记')

    dialog = panel.flow.pipeline_bar.show_details(1)
    dialog.tables[1].cellClicked.emit(0, 0)
    settle(host)
    assert host.current_track() == track
    assert ui.copy.key == draft
    assert ui.tasks.currentItem().data(Qt.UserRole)['id'] == draft
    dialog.close()


@pytest.mark.parametrize('paused', [False, True])
def test_cancelling_last_ai_item_clears_running_state_and_footers(workspace, paused, monkeypatch):
    _, host, ui, panel = workspace
    queue = panel.bulk
    monkeypatch.setattr(queue, 'primary_queue_owner', lambda: 'busy-primary')
    assert queue.submit(ui.service.list_drafts(ui.copy.track), 'copy', ['title']) == (1, 0)
    if paused:
        queue.pause()
    else:
        assert queue.enabled and queue.timer.isActive() and queue.primary_busy
    item, = queue.items
    host.navigate('商品库')
    if not paused:
        assert not host.processing_footer.isHidden()
    queue.cancel_item(item['id'])
    assert item['state'] == 'cancelled'
    assert not queue.enabled and not queue.paused and not queue.timer.isActive()
    assert not panel.codex_running and host.processing_footer.isHidden()
    bar = panel.flow.pipeline_bar
    assert not bar.was_active and bar.toggle_pause_btn.isHidden()
    bar.linger.stop()
    bar.refresh()
    assert bar.isHidden()


def test_approval_reports_other_notes_still_in_ai_queue(workspace, tmp_path):
    _, host, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ui.reload(rows[0]['id'])
    settle(host)
    generate_bundle(ui, panel, tmp_path, rows[:1])
    panel.bulk.submit(rows[1:], 'bundle', [])
    panel.bulk.pause()
    panel.flow.local_queue.pause()

    panel.approve_all_next.click()
    assert ui.copy.key == rows[0]['id']
    assert panel.flow.local_queue.state_for(ui.copy.key)['state'] == 'queued'
    assert panel.flow.message.text() == '本篇已送后台，当前暂无可审笔记，另有 1 篇待 AI 生成完成（本地后处理队列当前已暂停，请点击底部「继续」）'


def test_failure_actions_explain_resubmission_and_report_retries(workspace, tmp_path, monkeypatch):
    _, _, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ai = panel.bulk
    adapter = setup_queue(panel.runtime, tmp_path)
    adapter.shutdown()
    with monkeypatch.context() as patch:
        def missing_reference(*args):
            raise ValueError('请先添加参考图。')
        patch.setattr(panel.runtime.jobs, 'prepare', missing_reference)
        assert ai.submit(rows[:1], 'copy', ['title']) == (0, 0)

    assert ai.submit(rows[1:], 'copy', ['title']) == (1, 0)
    ai.pause()
    blocked, retryable = ai.items
    retryable.update(state='failed', error='模拟启动失败')
    dialog = panel.show_bulk()
    table = dialog.tables[0]
    assert table.cellWidget(0, 5).findChild(QPushButton).text() == '打开笔记'
    assert table.cellWidget(1, 5).findChild(QPushButton).text() == '重试'
    panel.flow.pipeline_bar.retry_failed_btn.click()
    message = dialog.feedback.text()
    assert '已重新入队 1 项' in message and '需打开笔记修正后重新提交' in message
    pump(lambda: not ai.pending)
    assert retryable['state'] == 'succeeded'
    assert blocked['state'] == 'failed'
    dialog.close()


def test_dismissing_failed_and_blocked_rows_removes_alert_and_then_hides_bar(workspace):
    _, _, _, panel = workspace
    flow = panel.flow
    panel.bulk.data['items'] = [
        queue_row('ai-resubmit', 'failed', requires_resubmit=True),
        dict(queue_row('ai-retry', 'failed'), batch='test-batch', rounds=[{'kind': 'copy'}]),
    ]
    flow.local_queue.items[:] = [
        queue_row('deleted-local', 'failed'),
        queue_row('local-stale', 'stale'),
        queue_row('local-address', 'needs_location'),
    ]
    flow.pipeline_changed()
    bar = flow.pipeline_bar
    assert bar.linger.interval() == 3500
    bar.linger.setInterval(25)
    assert bar.alert_chip.isVisible() and '失败 3' in bar.alert_chip.text()
    actions = (
        (('打开笔记', '移除'), ('重试', '移除')),
        (('重试', '移除'), ('打开笔记', '移除'), ('选地址并继续', '取消排队')),
    )
    for tab, rows in enumerate(actions):
        dialog = bar.show_details(tab)
        table = dialog.tables[tab]
        for expected in rows:
            buttons = table.cellWidget(0, 5).findChildren(QPushButton)
            assert [button.text() for button in buttons] == list(expected)
            buttons[-1].click()
    assert not panel.bulk.items and not flow.local_queue.items
    assert bar.alert_chip.isHidden() and bar.linger.isActive()
    pump(bar.isHidden)
    assert not flow.pipeline_card_states
    dialog.close()


def test_superseded_ai_failure_does_not_hide_current_progress(workspace):
    _, _, ui, panel = workspace
    row = ui.tasks.currentItem().data(Qt.UserRole)
    panel.bulk.data['items'] = [dict(draft=row['id'], state='failed', error='旧任务失败')]
    assert ui.pipeline_record(row, dict(reviewable=True))['pipeline_badge'] == ('待审核', 'amber')
    assert ui.pipeline_record(dict(row, task_category='待发布'), {})['pipeline_badge'] == ('待分发', 'green')
    assert ui.pipeline_record(row, {})['pipeline_badge'] == ('生成失败', 'danger')


def test_paused_queue_notices_and_submit_all_redos_guards(workspace, tmp_path, monkeypatch):
    _, host, ui, panel = workspace
    monkeypatch.setattr(QMessageBox, 'warning', lambda _, title, msg: (_ for _ in ()).throw(AssertionError(f'{title}: {msg}')))
    rows = notes(panel.jobs, ui.copy.track, 3)
    try:
        ui.reload(rows[0]['id'])
        settle(host)
        generate_bundle(ui, panel, tmp_path, rows[:2])

        ui.reload(rows[2]['id'])
        settle(host)
        ui.tasks.currentItem().setCheckState(Qt.Checked)
        panel.bulk.submit(rows[2:], 'copy', ['title'])
        panel.bulk.pause()
        assert panel.bulk.paused

        # Submit bulk while paused -> notice must mention paused state.
        extra, = notes(panel.jobs, ui.copy.track, 1)
        ui.reload(extra['id'])
        settle(host)
        ui.tasks.currentItem().setCheckState(Qt.Checked)
        panel.submit_bulk('copy')
        assert '已暂停' in panel.queue_notice and '已暂停' in panel.status_label.text()

        # Redo single while paused -> notice mentions paused state.
        ui.reload(rows[0]['id'])
        settle(host)
        panel.mark_redo(True)
        panel.redo_images(enqueue=True)
        assert '已暂停' in panel.queue_notice

        # Submit all redos while fill_locked -> blocked with error message.
        with monkeypatch.context() as patch:
            patch.setattr(type(ui.copy), 'fill_locked', property(lambda _: True))
            panel.submit_all_redos()
            assert '请先等待当前操作结束' in panel.flow.message.text()

        # Submit all redos when 0 notes can be enqueued -> friendly empty notice (no "0 篇 / 0 张").
        with monkeypatch.context() as patch:
            patch.setattr(panel.bulk, 'enqueue_all_redos', lambda *_: (0, 0))
            panel.submit_all_redos()
            assert '0 篇' not in panel.queue_notice and '暂无可加入队列的重做图' in panel.queue_notice

        # Submit all redos with remaining redo while AI queue is paused -> notice mentions paused state.
        ui.reload(rows[1]['id'])
        settle(host)
        panel.mark_redo(True)
        panel.submit_all_redos()
        assert '已暂停' in panel.queue_notice

        # Local queue paused + advancing to next reviewable -> message mentions paused state.
        panel.bulk.cancel_pending()
        panel.flow.local_queue.pause()
        ui.reload(rows[0]['id'])
        settle(host)
        panel.mark_redo(False)
        ui.reload(rows[1]['id'])
        settle(host)
        panel.mark_redo(False)
        panel.approve_all_next.click()
        assert '已暂停' in panel.flow.message.text()
        settle(host)
        assert ui.copy.key == rows[0]['id']
    finally:
        settle(host)


def test_pipeline_card_refresh_flushes_on_select_and_preserves_other_updates_when_dirty(workspace, tmp_path, monkeypatch):
    _, host, ui, panel = workspace
    rows = notes(panel.jobs, ui.copy.track, 2)
    ui.reload(rows[0]['id'])
    settle(host)
    first, second = rows[0]['id'], rows[1]['id']
    panel.bulk.submit([rows[1]], 'copy', ['title'])
    panel.bulk.pause()

    # Simulate dirty current note switching to 待发布 while flush_copy fails, alongside second note updating.
    from xhs_assistant.production import Production
    ui.copy.dirty = True
    real_list = Production.list_drafts
    with monkeypatch.context() as patch:
        patch.setattr(ui, 'flush_copy', lambda: False)

        def fake_list_drafts(service, track, *, draft_ids=None):
            result = real_list(service, track, draft_ids=draft_ids)
            for row in result:
                if row['id'] == first:
                    row['task_category'] = '待发布'
            return result

        patch.setattr(Production, 'list_drafts', fake_list_drafts)
        ui.pipeline_dirty_drafts.update({first, second})
        ui.refresh_pipeline_cards()

        # First was deferred back into pipeline_dirty_drafts, while second was still updated in the table.
        assert first in ui.pipeline_dirty_drafts
        second_row = next(ui.tasks.item(i).data(Qt.UserRole) for i in range(ui.tasks.count())
                          if ui.tasks.item(i).data(Qt.UserRole)['id'] == second)
        assert second_row['pipeline_badge'] == ('AI 排队中', 'slate')

    # select_pipeline_row flushes active pipeline_refresh_timer before locating the row.
    ui.copy.dirty = False

    def fake_list_second_published(service, track, *, draft_ids=None):
        result = real_list(service, track, draft_ids=draft_ids)
        for row in result:
            if row['id'] == second:
                row['task_category'] = '待发布'
        return result

    monkeypatch.setattr(Production, 'list_drafts', fake_list_second_published)
    ui.schedule_pipeline_refresh({second})
    assert ui.pipeline_refresh_timer.isActive()
    try:
        assert ui.select_pipeline_row(second)
        assert not ui.pipeline_refresh_timer.isActive()
        assert ui.task_filter.currentData() == '待发布'
        assert ui.tasks.currentItem().data(Qt.UserRole)['id'] == second
    finally:
        settle(host)
    assert ui.copy.key == second


def test_media_action_and_approve_guards(workspace, monkeypatch):
    _, host, ui, panel = workspace
    first = ui.copy.key
    second, = notes(panel.jobs, ui.copy.track, 1)
    ui.reload(first)
    settle(host)

    calls = []
    monkeypatch.setattr(ui, 'save_media', lambda *args: calls.append(args[1]) or True)

    # Simulate single run on first note -> media_action blocked on first, allowed on second.
    with monkeypatch.context() as patch:
        patch.setattr(panel.runtime, 'record', {'id': 'dummy-round', 'kind': 'copy'})
        panel.single_draft = first
        assert panel.runtime.running and panel.current_busy
        panel.media_action('cover')
        assert calls == []

        row = next(i for i in range(ui.tasks.count())
                   if ui.tasks.item(i).data(Qt.UserRole)['id'] == second['id'])
        ui.tasks.setCurrentRow(row)
        settle(host)
        assert ui.copy.key == second['id'] and panel.runtime.running and not panel.current_busy
        panel.media_action('delete')
        assert calls == ['set_active']
    panel.single_draft = None

    # approve_and_next respects fill_locked and processing.running.
    enqueued = []
    monkeypatch.setattr(panel.flow.local_queue, 'enqueue', lambda *a, **kw: enqueued.append(a))
    with monkeypatch.context() as patch:
        patch.setattr(type(ui.copy), 'fill_locked', property(lambda _: True))
        panel.approve_and_next()
    with monkeypatch.context() as patch:
        patch.setattr(type(ui.processing), 'running', property(lambda _: True))
        panel.approve_and_next()
    assert enqueued == []


def test_bulk_running_note_shows_live_elapsed_progress_in_status_label(workspace):
    _, _, ui, panel = workspace
    draft = ui.copy.key
    worker = panel.bulk.workers[0]
    item = dict(id='live-1', draft=draft, track=ui.copy.track, product_id='p1', title='测试',
                state='running', mode='redo', priority=0, seq=0, done=0,
                rounds=[{'kind': 'image', 'slot': 's1'}], error='')
    panel.bulk.data['items'] = [item]
    panel.bulk.active[worker] = (item, 'lane-1')
    try:
        worker.record = {'id': 'round-1', 'kind': 'image'}
        worker.started = time.monotonic() - 12
        worker.limit = 600
        panel.queue_notice = '已将本篇 1 张重做图插队送入后台，可直接切换下一篇继续审核'

        worker.changed.emit()
        assert panel.queue_notice == ''
        text = panel.status_label.text()
        assert '正在重做图片' in text and '秒 / 600 秒' in text and '后续 0 张' in text

        item.update(mode='bundle', done=0, rounds=[{'kind': 'copy'}, {'kind': 'image', 'slot': 's1'}])
        worker.record = {'id': 'round-2', 'kind': 'copy'}
        worker.started = time.monotonic() - 5
        worker.limit = 180
        worker.changed.emit()
        text = panel.status_label.text()
        assert '正在生成文案' in text and '秒 / 180 秒' in text and '已完成 0 / 2 轮' in text

        item['done'] = 1
        worker.record = {'id': 'round-3', 'kind': 'image'}
        worker.started = time.monotonic() - 8
        worker.limit = 600
        worker.changed.emit()
        text = panel.status_label.text()
        assert '正在生成图片' in text and '秒 / 600 秒' in text and '已完成 1 / 2 轮' in text and '后续 0 张' in text
    finally:
        panel.bulk.active.clear()
        panel.bulk.data['items'] = []
        worker.record = None
