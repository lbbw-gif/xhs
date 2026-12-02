from datetime import datetime, timedelta
import json
import os
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QItemSelectionModel, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from xhs_assistant import qianfan_edge as edge
from xhs_assistant.library import Library
from xhs_assistant.qianfan import BEIJING
from xhs_assistant.qianfan_ads import (
    BATCH_ACTION_APPEND,
    BATCH_ACTION_CREATE,
    BATCH_ACTION_SMART,
    MANAGED_STRATEGY_MULTI,
    MANAGED_STRATEGY_SINGLE_ALL,
    MANAGED_STRATEGY_SINGLE_SPLIT,
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    R2_DELIVERY_MODE,
    R2_MAX_NOTES_BATCH,
    SYNC_SCOPE_R2,
    SYNC_SCOPE_STANDARD,
    QianfanAds,
    build_append_preview,
    default_r2_config,
    default_standard_config,
)
from xhs_assistant.qianfan_ads_ui import QianfanAdsWidget
from xhs_assistant.qianfan_ui import QianfanWidget
from xhs_assistant.storage import Runtime


def _seed(lib):
    track = lib.save_track('默认')
    p1 = '6b03c2ba7f46d50015481f84'
    lib.save_product(track, p1, '冰川魅蓝水晶耳钉')

    def insert(c):
        for i in range(1, 5):
            nid = f'6b06974c000000002a00e00{i}'
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                (nid, '', 'Sylux.寻光', f'笔记{i}', f'2026-11-25T12:0{i}:00+08:00'),
            )
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (nid, p1))

    lib.db.submit(insert).result()
    return p1


@pytest.fixture
def smart_runner(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('XHS_ENABLE_SOURCE_BRIDGE', '0')
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    host = QWidget()
    ads = None
    try:
        lib = Library(rt)
        old_product = _seed(lib)
        other_products = ('b' * 24, 'c' * 24)

        def insert(c):
            for product_id in other_products:
                for i in range(1, 5):
                    note_id = f'{product_id[0]}{i:023x}'
                    c.execute(
                        'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                        (note_id, '', '测试账号', f'新品笔记{i}', '2026-11-25T11:00:00+08:00'),
                    )
                    c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (note_id, product_id))

        lib.db.submit(insert).result()
        lib.db.set('qianfan_edge', json.dumps({
            'extension': 'a' * 32, 'binding': '1' * 32, 'edge': 'offline-edge.exe', 'profile': 'Default',
        }))
        mailbox = tmp_path / 'mailbox'
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        service = QianfanAds(lib)
        service.save_package('智能分流测试包', default_standard_config())
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()
        ads.refresh()

        def finish_job(state, **result):
            job = ads._active_sync_job or ads._active_job
            edge.write_json(edge.ad_result_path(mailbox, job['id']), {'state': state, **result})
            ads.poll()

        plans = [
            {
                'remote_plan_id': rid, 'plan_name': name, 'product_id': old_product,
                'delivery_mode': '托管plus', 'status': status, 'note_ids': [], 'detail_ok': True,
            }
            for rid, name, status in (('100', '首选计划', '有效'), ('200', '备用计划', '暂停'))
        ]
        yield ads, service, plans, other_products, finish_job
    finally:
        if ads is not None:
            ads.shutdown()
        host.close()
        app.processEvents()
        rt.close()


def test_smart_runner_remote_status_column_scope_and_filters(smart_runner):
    ads, service, plans, _, finish_job = smart_runner
    assert ads._run_action_mode() == BATCH_ACTION_SMART
    assert ads.plan_table.columnCount() == 9
    assert ads.note_table.horizontalHeaderItem(8).text() == '线上计划'
    assert {ads.note_table.item(row, 8).text() for row in range(12)} == {'未同步'}
    for filter_key in ('no_remote', 'has_remote'):
        ads.note_remote_filter.setCurrentIndex(ads.note_remote_filter.findData(filter_key))
        assert ads.note_table.rowCount() == 0
        assert '尚未同步线上计划' in ads.note_count_label.text()
    ads.import_selection([])
    assert ads.note_remote_filter.currentIndex() == 0
    assert ads.note_table.rowCount() == 12
    for action, width in ((BATCH_ACTION_CREATE, 8), (BATCH_ACTION_APPEND, 8), (BATCH_ACTION_SMART, 9)):
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(action))
        assert not ads.append_bar_box.isHidden()
        assert ads.plan_table.columnCount() == width

    service.save_remote_plans([], scope=SYNC_SCOPE_R2)
    r2_id = service.save_package('全域测试包', default_r2_config())
    ads.refresh()
    ads.start_sync_remote_plans()
    finish_job('synced', plans=plans)
    assert '已同步 2 条托管plus' in ads.sync_info_label.text()
    for filter_key, state, count in (('has_remote', '已有 2 条', 4), ('no_remote', '暂无计划', 8)):
        ads.note_remote_filter.setCurrentIndex(ads.note_remote_filter.findData(filter_key))
        assert ads.note_table.rowCount() == count
        assert {ads.note_table.item(row, 8).text() for row in range(count)} == {state}
        if filter_key == 'has_remote':
            tooltip = ads.note_table.item(0, 8).toolTip()
            assert '首选计划 (ID:100) · 有效 · 0 篇' in tooltip
            assert '备用计划 (ID:200) · 暂停 · 0 篇' in tooltip
    ads.run_package.setCurrentIndex(ads.run_package.findData(r2_id))
    assert ads.note_table.rowCount() == 12
    assert ads.note_table.item(0, 8).text() == '暂无计划'


def test_smart_runner_unsynced_and_failed_sync_guard(smart_runner, monkeypatch):
    ads, service, plans, _, finish_job = smart_runner
    ads._check_visible_notes(True)
    clicks = []

    def choose(button_text):
        def exec_dialog(dialog):
            assert '可能重复新建计划' in dialog.text()
            clicks.append(dialog.text())
            next(button for button in dialog.buttons() if button.text() == button_text).click()
        monkeypatch.setattr(QMessageBox, 'exec', exec_dialog)

    choose('取消')
    ads.generate_checklist()
    assert '尚未同步' in clicks[-1] and ads.plan_table.rowCount() == 0

    choose('先去同步')
    ads.generate_checklist()
    assert ads._active_sync_job['kind'] == 'ad_sync_plans'
    finish_job('failed', reason='离线模拟同步失败')
    ads.refresh()
    assert '本次同步失败' in ads.sync_info_label.text()

    service.save_remote_plans(plans)
    choose('仍按现有缓存生成')
    ads.generate_checklist()
    assert '上次同步线上计划失败' in clicks[-1]
    assert ads.plan_table.item(0, 2).text() == '追加计划'
    ads.start_sync_remote_plans()
    finish_job('synced', plans=plans)
    assert '本次同步失败' not in ads.sync_info_label.text()
    assert ads.plan_table.rowCount() == 0
    ads.generate_checklist()
    assert len(clicks) == 3 and ads.plan_table.rowCount() == 5


def test_smart_preview_checks_cache_age_and_records_reasons(smart_runner, monkeypatch):
    ads, service, plans, _, _ = smart_runner
    stamp = datetime.now(BEIJING) - timedelta(hours=25)
    service.save_remote_plans(plans, synced_at=stamp.isoformat())
    ads.refresh()
    ads._check_visible_notes(True)
    clicks = []

    def accept_stale(dialog):
        clicks.append(dialog.text())
        assert '24 小时' in dialog.text()
        next(button for button in dialog.buttons() if button.text() == '仍按现有缓存生成').click()

    monkeypatch.setattr(QMessageBox, 'exec', accept_stale)
    ads.generate_checklist()
    assert len(clicks) == 1
    assert stamp.strftime('%Y-%m-%d %H:%M') in ads.run_status.text()
    assert '匹配到相同投放方式' in ads.plan_table.item(0, 2).toolTip()
    assert '未找到' in ads.plan_table.item(1, 2).toolTip()
    service.save_remote_plans(plans)
    ads.start_execution()
    assert '重新生成智能分流清单' in ads.run_status.text()
    assert not ads.running and not service.list_batches()


def test_smart_preview_rechecks_age_before_creating_plans(smart_runner, monkeypatch):
    ads, service, plans, _, _ = smart_runner
    clock = [datetime.now(BEIJING)]

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    monkeypatch.setattr('xhs_assistant.qianfan_ads_ui.datetime', TestClock)
    service.save_remote_plans(plans, synced_at=(clock[0] - timedelta(hours=23)).isoformat())
    ads.refresh()
    ads._check_visible_notes(True)
    ads.generate_checklist()
    assert ads.plan_table.rowCount() > 1

    clock[0] += timedelta(hours=1)
    prompts = []

    def cancel_execution(dialog):
        prompts.append(dialog.text())
        assert any(button.text() == '仍按现有缓存执行' for button in dialog.buttons())
        next(button for button in dialog.buttons() if button.text() == '取消').click()

    monkeypatch.setattr(QMessageBox, 'exec', cancel_execution)
    ads.start_execution()
    assert len(prompts) == 1 and not ads.running and not service.list_batches()


def test_smart_runner_offers_alternative_when_preferred_plan_has_all_notes(smart_runner):
    ads, service, plans, _, _ = smart_runner
    product = plans[0]['product_id']
    notes = [row['note_id'] for row in service.ledger_entries(product_id=product)]
    plans[0]['note_ids'] = notes
    service.save_remote_plans(plans)
    ads.refresh()
    ads.import_selection([(product, note) for note in notes])
    ads.generate_checklist()

    assert '追加 0 条、新建 0 条' in ads.run_status.text()
    assert '切换候选计划' in ads.run_status.text()
    assert ads._collect_checked_plans() == []
    selector = ads.plan_table.cellWidget(0, 3)
    selector.setCurrentIndex(selector.findData('200'))
    assert [plan['remote_plan_id'] for plan in ads._collect_checked_plans()] == ['200']


@pytest.mark.parametrize('stop_early, second_append', [(False, False), (True, True), (True, False)])
def test_smart_runner_mixed_checklist_execution(smart_runner, monkeypatch, stop_early, second_append):
    ads, service, plans, other_products, finish_job = smart_runner
    if second_append:
        plans.append({**plans[0], 'remote_plan_id': '300', 'product_id': other_products[0]})
    service.save_remote_plans(plans)
    ads.refresh()
    ads._check_visible_notes(True)
    assert len(ads._selected_pairs) == 12
    ads.generate_checklist()
    table = ads.plan_table
    append_count, create_count = (2, 2) if second_append else (1, 4)
    assert [table.item(row, 2).text() for row in range(table.rowCount())] == (
        ['追加计划'] * append_count + ['新建计划'] * create_count
    )
    combo = table.cellWidget(0, 3)
    combo.setCurrentIndex(combo.findData('200'))
    assert table.item(0, 4).text() == '暂停'
    table.item(append_count, 3).setText('已编辑的计划')

    # An invalid new row rolls back the append batch as well.
    table.item(append_count, 4).setText('invalid')
    ads.start_execution()
    assert not ads.running and not service.list_batches()

    table.item(append_count, 4).setText('1.5')
    low_bid_prompts = []

    def confirm_low_bid(_parent, title, message):
        low_bid_prompts.append((title, message))
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, 'question', confirm_low_bid)
    table.selectRow(append_count)
    ads.start_execution(submit=False)
    assert ads._active_job['kind'] == 'ad_plan'
    assert ads._active_job['submit'] is False
    assert ads._active_job['plan_name'] == '已编辑的计划'
    assert ads._active_job['bid'] == '1.5'
    finish_job('filled', reason='试填完成')
    assert not ads.running and table.item(append_count, 7).text() == '已预填（未发布）'

    ads.start_execution()
    assert len(low_bid_prompts) == 2 and '1.5' in low_bid_prompts[-1][1]
    assert ads._active_job['kind'] == 'ad_append_notes'
    assert ads._active_job['remote_plan_id'] == '200'
    assert not combo.isEnabled()
    append_id, create_id = ads._active_batch_ids
    if stop_early:
        ads.stop_running()
        assert [p['state'] for p in service.batch_plans(append_id)] == (
            ['running', 'cancelled'] if second_append else ['running']
        )
        assert [p['state'] for p in service.batch_plans(create_id)] == ['cancelled'] * create_count
    finish_job('published', reason='追加成功')
    assert (table.item(0, 7).text(), table.item(0, 8).text()) == ('已发布', '追加成功')

    if stop_early:
        assert [table.item(row, 7).text() for row in range(1, table.rowCount())] == ['已停止'] * (table.rowCount() - 1)
    else:
        for row in range(append_count, table.rowCount()):
            assert ads._active_job['kind'] == 'ad_plan'
            assert ads._active_job['submit'] is True
            finish_job('published', reason='新建成功')
            assert (table.item(row, 7).text(), table.item(row, 8).text()) == ('已发布', '新建成功')
        cached = {plan['remote_plan_id']: plan for plan in service.list_remote_plans()}
        assert cached['200']['note_count'] == 4
        assert '再次同步乘风计划' in ads.run_status.text()

    assert not ads.running and not ads._active_batch_ids
    history = {batch['id']: batch for batch in service.list_batches()}
    assert history[append_id]['action_type'] == BATCH_ACTION_APPEND
    assert history[create_id]['action_type'] == BATCH_ACTION_CREATE
    assert history[append_id]['state'] == ('cancelled' if second_append else 'completed')
    assert history[create_id]['state'] == ('cancelled' if stop_early else 'completed')


def test_qianfan_ads_ui_package_checklist_and_offline_batch_execution(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1 = _seed(lib)
        settings = {
            'extension': 'a' * 32,
            'binding': '1' * 32,
            'edge': 'offline-edge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
        }
        lib.db.set('qianfan_edge', json.dumps(settings))

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)

        host = QWidget()
        host.service = lib
        navigated = []
        allow_nav = {'ok': True}
        host.navigate = lambda name: (navigated.append(name) or True) if allow_nav['ok'] else False
        ads = QianfanAdsWidget(host)
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_CREATE))
        ads.timer.stop()
        host.qianfan_ads = ads
        ledger = QianfanWidget(host)
        ledger.timer.stop()
        ledger.refresh()

        # 1) Create package & test mode cascade (fixed fields removed from UI)
        assert not hasattr(ads, 'pkg_goal')
        assert not hasattr(ads, 'pkg_scene')
        assert not hasattr(ads, 'pkg_ad_type')
        assert not hasattr(ads, 'pkg_time_mode')
        assert not hasattr(ads, 'pkg_start_date')
        assert not hasattr(ads, 'pkg_end_date')
        ads.new_package()
        ads.pkg_name.setText('标准ROI包')

        # Mouse wheel must not accidentally alter ComboBox / SpinBox
        before_mode = ads.pkg_mode.currentText()
        wheel = QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        )
        ads.pkg_mode.wheelEvent(wheel)
        assert ads.pkg_mode.currentText() == before_mode

        # Budget row turns disabled when 日预算 == 不限
        ads.pkg_budget_mode.setCurrentText('不限')
        assert not ads.pkg_budget_row.isEnabled()
        assert not ads.pkg_daily_budget.isEnabled()
        assert not ads.pkg_delivery_speed.isEnabled()
        ads.pkg_budget_mode.setCurrentText('自定义预算')
        assert ads.pkg_budget_row.isEnabled()

        # Bid < 2.0 shows warning and prompts confirmation
        ads.pkg_bid.setText('1.85')
        assert not ads.pkg_bid_warn.isHidden()
        monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.No)
        ads.save_current_package()
        assert '已取消保存' in ads.pkg_status.text()
        assert len(QianfanAds(lib).list_packages()) == 0

        # Bid validator rejects >2 decimal places
        assert ads.pkg_bid.validator().validate('3.125', 5)[0] != ads.pkg_bid.validator().State.Acceptable
        assert ads.pkg_bid.validator().validate('3.12', 4)[0] == ads.pkg_bid.validator().State.Acceptable
        ads.pkg_mode.setCurrentText('托管plus')
        assert ads.pkg_managed_split_host.isHidden()
        assert not ads.pkg_plus_split_hint.isHidden()
        assert not ads.pkg_max_products.isEnabled()
        assert ads.pkg_max_products.value() == 1
        assert ads.pkg_expansion.isEnabled()

        ads.pkg_mode.setCurrentText('托管')
        assert ads.pkg_managed_split_host.isHidden()
        assert not ads.pkg_plus_split_hint.isHidden()
        assert '18 个商品' in ads.pkg_plus_split_hint.text()
        assert not ads.pkg_expansion.isEnabled()

        ads.pkg_mode.setCurrentText('托管plus')
        ads.pkg_bid.setText('4.5')
        assert not ads.pkg_pin_comment.isChecked()
        ads.pkg_pin_comment.setChecked(True)
        ads.save_current_package()
        assert '已保存' in ads.pkg_status.text()
        assert '置顶评论区' in ads.package_summary.text()
        saved_plus = next(p for p in QianfanAds(lib).list_packages() if p['name'] == '标准ROI包')
        assert saved_plus['config']['pin_comment_component'] is True

        # Saving a 托管 package succeeds and switches runner controls cleanly
        ads.new_package()
        ads.pkg_name.setText('托管默认包')
        ads.pkg_mode.setCurrentText('托管')
        ads.save_current_package()
        ads._refresh_packages(select_id=next(p for p in ads._packages if p['name'] == '标准ROI包')['id'])

        # 2) Send 3 rows from 商品笔记 to 推广计划 (and respect blocked navigate())
        sel_model = ledger.table.selectionModel()
        sel_model.clearSelection()
        for r in (1, 2, 3):
            sel_model.select(
                ledger.table.model().index(r, 0),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        allow_nav['ok'] = False
        ledger.send_to_ads()
        assert len(ads._selected_pairs) == 0

        allow_nav['ok'] = True
        ledger.send_to_ads()
        assert navigated[-1] == '推广计划'
        assert ads._selected_pairs == {
            (p1, '6b06974c000000002a00e001'),
            (p1, '6b06974c000000002a00e002'),
            (p1, '6b06974c000000002a00e003'),
        }
        assert not ads.plus_split_box.isHidden()
        assert ads.managed_split_box.isHidden()

        # 托管plus strategy A: 单品全装 1 条 disables per-plan spinboxes and packs all 3 notes into 1 plan
        ads.run_plus_strategy.setCurrentIndex(ads.run_plus_strategy.findData(PLUS_STRATEGY_SINGLE))
        assert not ads.run_plus_notes_per_plan.isEnabled()
        assert not ads.run_plus_max_plans.isEnabled()
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['note_count'] == 3

        # 托管plus strategy B: 单品拆分多计划 with cap=1 keeps overflow warning
        ads.run_plus_strategy.setCurrentIndex(ads.run_plus_strategy.findData(PLUS_STRATEGY_SPLIT))
        assert ads.run_plus_notes_per_plan.isEnabled()
        assert ads.run_plus_max_plans.isEnabled()
        ads.run_plus_notes_per_plan.setValue(2)
        ads.run_plus_max_plans.setValue(1)
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert '未排入' in ads.run_status.text()

        # Restore cap=5: 3 notes @ 2 per plan => 2 plans (2 + 1)
        ads.run_plus_max_plans.setValue(5)
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2

        # Inline edit plan 1 bid and uncheck plan 2 (remainder)
        ads.plan_table.item(0, 3).setText('5.0')
        ads.plan_table.item(1, 0).setCheckState(Qt.Unchecked)

        # 3) Offline mode blocks real Edge dispatch
        monkeypatch.setenv('XHS_OFFLINE_SERVICES', '1')
        ads.start_execution(submit=True)
        assert '离线模式' in ads.run_status.text()
        assert not ads.running

        # 4) Simulated bridge execution runs only checked plan #1 and updates promoted state
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
        ads.start_execution(submit=True)
        assert ads.running
        job = ads._active_job
        assert job['bid'] == '5'
        assert job['submit'] is True
        edge.write_json(edge.ad_result_path(mailbox, job['id']), {'state': 'published', 'reason': '发布成功'})
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(0, 6).text() == '已发布'

        # Promoted notes hidden when 仅看未推广 is checked AND removed from _selected_pairs
        # (ledger is ordered by published_at DESC, so plan #1 published e003 & e002; e001 stayed unpromoted)
        assert len(QianfanAds(lib).promoted_note_counts()) == 2
        assert (p1, '6b06974c000000002a00e003') not in ads._selected_pairs
        assert (p1, '6b06974c000000002a00e002') not in ads._selected_pairs
        assert (p1, '6b06974c000000002a00e001') in ads._selected_pairs
        ads.only_unpromoted.setChecked(True)
        ads._refresh_note_table()
        assert ads.note_table.rowCount() == 2

        # Re-generating checklist with 仅看未推广 must only include unpromoted notes (no ghost re-promotion)
        ads._selected_pairs.add((p1, '6b06974c000000002a00e004'))
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['note_count'] == 2

        # 5) Stopping mid-batch cancels only subsequent queued plans and waits for active Edge plan result
        ads.run_plus_notes_per_plan.setValue(1)
        ads.run_plus_max_plans.setValue(5)
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2
        ads.start_execution(submit=True)
        assert ads.running
        active_job = ads._active_job
        assert active_job is not None
        ads.stop_running()
        assert ads.running
        assert not ads.stop_btn.isEnabled()
        assert ads.plan_table.item(1, 6).text() == '已停止'
        assert (mailbox / edge.AD_JOB_FILE).exists()
        edge.write_json(edge.ad_result_path(mailbox, active_job['id']), {'state': 'published', 'reason': '发布成功'})
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(0, 6).text() == '已发布'
        assert ads.plan_table.item(1, 6).text() == '已停止'
        assert len(QianfanAds(lib).promoted_note_counts()) == 3

        # 6) 试填选中 1 条 must respect checkboxes (must NOT run unchecked currentRow)
        ads.only_unpromoted.setChecked(False)
        ads._selected_pairs = {
            (p1, '6b06974c000000002a00e001'),
            (p1, '6b06974c000000002a00e002'),
        }
        ads.run_plus_notes_per_plan.setValue(1)
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2
        ads.plan_table.item(0, 0).setCheckState(Qt.Unchecked)
        ads.plan_table.setCurrentCell(0, 2)
        picked = ads._collect_checked_plans(single_only=True)
        assert len(picked) == 1 and picked[0]['row_index'] == 1
        ads.plan_table.item(1, 0).setCheckState(Qt.Unchecked)
        assert ads._collect_checked_plans(single_only=True) == []

        # 7) Timeout marks plan uncertain (never failed) & Tab 3 retry UX closure
        ads.plan_table.item(0, 0).setCheckState(Qt.Checked)
        ads.start_execution(submit=True)
        ads._active_job['expires'] = (datetime.now(BEIJING) - timedelta(seconds=5)).isoformat()
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(0, 6).text() == '待核实'

        # Retry a failed plan from Tab 3 updates buttons, status, and preserves selected row
        ads.plan_table.item(0, 0).setCheckState(Qt.Checked)
        ads.start_execution(submit=True)
        fail_job = ads._active_job
        edge.write_json(edge.ad_result_path(mailbox, fail_job['id']), {'state': 'failed', 'reason': '模拟失败'})
        ads.poll()
        ads._refresh_history()
        ads.batch_table.selectRow(0)
        ads.retry_failed_in_selected_batch()
        assert ads.running
        assert not ads.retry_btn.isEnabled()
        assert ads.history_stop_btn.isEnabled()
        retry_job = ads._active_job
        edge.write_json(edge.ad_result_path(mailbox, retry_job['id']), {'state': 'published', 'reason': 'ok'})
        ads.poll()
        assert not ads.running
        assert ads.retry_btn.isEnabled()
        assert not ads.history_stop_btn.isEnabled()
        assert '全部完成' in ads.history_status.text()

        # 8) Switching package clears stale checklist & 放量投放 disables bid cell editing
        ads.new_package()
        ads.pkg_name.setText('放量托管plus包')
        ads.pkg_mode.setCurrentText('托管plus')
        ads.pkg_bidding_way.setCurrentText('放量投放')
        ads.save_current_package()
        assert ads.plan_table.rowCount() == 0
        # e002 was published via Tab 3 retry and auto-removed from _selected_pairs; e001 remains
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert not bool(ads.plan_table.item(0, 3).flags() & Qt.ItemIsEditable)
        assert ads.plan_table.item(0, 3).text() == ''

        # 9) reset_for_library clears selections and stale checklist
        ads.reset_for_library()
        assert ads._selected_pairs == set()
        assert ads.plan_table.rowCount() == 0

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_qianfan_ads_ui_sync_and_append_notes_workflow(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1 = _seed(lib)
        settings = {
            'extension': 'a' * 32,
            'binding': '1' * 32,
            'edge': 'offline-edge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
        }
        lib.db.set('qianfan_edge', json.dumps(settings))

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()

        # Save a 托管plus package with pin_comment_component=True
        ads.new_package()
        ads.pkg_name.setText('日常托管plus包')
        ads.pkg_mode.setCurrentText('托管plus')
        ads.pkg_bid.setText('4.5')
        ads.pkg_pin_comment.setChecked(True)
        ads.save_current_package()

        # Switch to 已有计划加笔记 mode
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_APPEND))
        assert not ads.append_bar_box.isHidden()
        assert ads.plus_split_box.isHidden()
        assert '置顶评论区：开启' in ads.package_summary.text()

        # 1) Sync active plans via Edge mailbox
        ads.start_sync_remote_plans()
        assert ads.running
        sync_job = ads._active_sync_job
        assert sync_job['kind'] == 'ad_sync_plans'
        edge.write_json(
            edge.ad_result_path(mailbox, sync_job['id']),
            {
                'state': 'synced',
                'reason': '已同步 2 条托管plus计划。',
                'plans': [
                    {
                        'remote_plan_id': '238764762',
                        'plan_name': '通投-托管plus__20261126_01',
                        'product_id': p1,
                        'delivery_mode': '托管plus',
                        'status': '有效',
                        'note_ids': ['6b06974c000000002a00e001'],
                        'note_count': 1,
                        'edit_url': 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764762?from=manage',
                        'created_at': '2026-11-26 21:51:10',
                    },
                    {
                        'remote_plan_id': '238764700',
                        'plan_name': '通投-托管plus__20261125_01',
                        'product_id': p1,
                        'delivery_mode': '托管plus',
                        'status': '已暂停',
                        'note_ids': ['6b06974c000000002a00e002'],
                        'note_count': 1,
                        'edit_url': 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764700?from=manage',
                        'created_at': '2026-11-25 10:00:00',
                    },
                ],
            },
        )
        ads.poll()
        assert not ads.running
        assert '已同步 2 条托管plus' in ads.sync_info_label.text()

        # 2) Select 3 notes (e001 is already in plan 238764762) and generate append checklist
        ads._selected_pairs = {
            (p1, '6b06974c000000002a00e001'),
            (p1, '6b06974c000000002a00e002'),
            (p1, '6b06974c000000002a00e003'),
        }
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['remote_plan_id'] == '238764762'
        assert set(ads._preview_plans[0]['items'][0]['note_ids']) == {
            '6b06974c000000002a00e002',
            '6b06974c000000002a00e003',
        }

        # Switch candidate dropdown to plan 238764700 -> e002 deduped, e001 & e003 remain
        combo = ads.plan_table.cellWidget(0, 2)
        assert combo is not None
        combo.setCurrentIndex(combo.findData('238764700'))
        assert ads._preview_plans[0]['remote_plan_id'] == '238764700'
        assert set(ads._preview_plans[0]['items'][0]['note_ids']) == {
            '6b06974c000000002a00e001',
            '6b06974c000000002a00e003',
        }

        # Switch back to active plan 238764762 and run dry-run (submit=False)
        combo.setCurrentIndex(combo.findData('238764762'))
        ads.start_execution(submit=False)
        assert ads.running
        dry_job = ads._active_job
        assert dry_job['kind'] == 'ad_append_notes'
        assert dry_job['remote_plan_id'] == '238764762'
        assert dry_job['pin_comment_component'] is True
        assert dry_job['submit'] is False
        edge.write_json(edge.ad_result_path(mailbox, dry_job['id']), {'state': 'filled', 'reason': '已预填'})
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(0, 6).text() == '已预填（未发布）'

        # 3) Run auto-save (submit=True) -> failure -> retry from History tab -> published
        ads.start_execution(submit=True)
        fail_job = ads._active_job
        assert fail_job['kind'] == 'ad_append_notes'
        assert fail_job['submit'] is True
        edge.write_json(edge.ad_result_path(mailbox, fail_job['id']), {'state': 'failed', 'reason': '网络抖动'})
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(0, 6).text() == '失败'

        ads._refresh_history()
        assert ads.batch_table.item(0, 2).text() == '追加-自动保存'
        ads.batch_table.selectRow(0)
        ads.retry_failed_in_selected_batch()
        assert ads.running
        retry_job = ads._active_job
        assert retry_job['kind'] == 'ad_append_notes'
        assert retry_job['remote_plan_id'] == '238764762'
        edge.write_json(edge.ad_result_path(mailbox, retry_job['id']), {'state': 'published', 'reason': '已追加保存'})
        ads.poll()
        assert not ads.running
        promoted = QianfanAds(lib).promoted_note_counts()
        assert (p1, '6b06974c000000002a00e002') in promoted
        assert (p1, '6b06974c000000002a00e003') in promoted
        assert (p1, '6b06974c000000002a00e002') not in ads._selected_pairs
        assert (p1, '6b06974c000000002a00e003') not in ads._selected_pairs
        # Remote plan cache updated with appended notes
        refreshed = next(r for r in QianfanAds(lib).list_remote_plans() if r['remote_plan_id'] == '238764762')
        assert refreshed['note_count'] == 3

        # 4) Sync job can be cancelled via stop_btn without deadlock
        ads.start_sync_remote_plans()
        assert ads.running
        assert ads.stop_btn.isEnabled()
        assert ads.stop_btn.text() == '取消同步'
        ads.stop_running()
        assert not ads.running
        assert not (mailbox / edge.AD_JOB_FILE).exists()
        assert ads.stop_btn.text() == '停止后续'
        assert '已取消同步' in ads.run_status.text()

        # 5) Missing note reported in evidence must stay selected, unpromoted, and absent from remote cache
        n_ok = '6b06974c000000002a00e004'
        n_miss = '6b06974c000000002a00e999'
        lib.db.submit(lambda c: (
            c.execute("INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)",
                      (n_miss, '', '测试号', '未命中笔记', '2026-11-26 10:00:00')),
            c.execute("INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)", (n_miss, p1)),
        )).result()
        ads._selected_pairs = {(p1, n_ok), (p1, n_miss)}
        ads.generate_checklist()
        ads.start_execution(submit=True)
        partial_job = ads._active_job
        edge.write_json(
            edge.ad_result_path(mailbox, partial_job['id']),
            {
                'state': 'published',
                'reason': '已追加保存（有 1 篇笔记未在千帆批量搜索中命中）',
                'evidence': {
                    'notes': [{
                        'product_id': p1,
                        'requested': 2,
                        'matched': [n_ok],
                        'missing': [n_miss],
                        'matched_count': 1,
                        'missing_count': 1,
                    }],
                },
            },
        )
        ads.poll()
        assert not ads.running
        promoted_after = QianfanAds(lib).promoted_note_counts()
        assert (p1, n_ok) in promoted_after
        assert (p1, n_miss) not in promoted_after
        assert (p1, n_ok) not in ads._selected_pairs
        assert (p1, n_miss) in ads._selected_pairs
        cached_after = next(r for r in QianfanAds(lib).list_remote_plans() if r['remote_plan_id'] == '238764762')
        assert n_ok in cached_after['note_ids']
        assert n_miss not in cached_after['note_ids']

        # 6) Multi-candidate dropdown locked while running, plus package save keeps append checklist
        ads._selected_pairs = {(p1, '6b06974c000000002a00e001')}
        # Both 238764762 (has e001) and 238764700 (has e002) exist -> default 238764762 has 0 fresh notes
        ads.generate_checklist()
        assert '切换到其他候选计划' in ads.run_status.text()
        ads.save_current_package()
        assert ads.plan_table.rowCount() == 1
        combo2 = ads.plan_table.cellWidget(0, 2)
        assert combo2 is not None
        combo2.setCurrentIndex(combo2.findData('238764700'))
        ads.start_execution(submit=False)
        assert ads.running
        assert not combo2.isEnabled()
        lock_job = ads._active_job
        edge.write_json(edge.ad_result_path(mailbox, lock_job['id']), {'state': 'filled', 'reason': '已预填'})
        ads.poll()
        assert not ads.running
        assert combo2.isEnabled()

        # 7) Empty sync updates label to 上次同步无在投托管计划
        ads.start_sync_remote_plans()
        empty_sync_job = ads._active_sync_job
        edge.write_json(
            edge.ad_result_path(mailbox, empty_sync_job['id']),
            {'state': 'synced', 'reason': '已同步 0 条在投计划。', 'plans': []},
        )
        ads.poll()
        assert '上次同步无在投托管计划' in ads.sync_info_label.text()

        # 8) reset_for_library from append mode resets run_action_mode back to smart
        ads.reset_for_library()
        assert ads._run_action_mode() == BATCH_ACTION_SMART
        assert not ads.append_bar_box.isHidden()

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_qianfan_ads_ui_managed_create_sync_and_merged_append_workflow(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1 = _seed(lib)
        p2 = '6af5b8f0de1d8200152f6e7b'
        p3 = '6af5b8f0de1d8200152f6e7c'
        track = lib.query('SELECT id FROM tracks LIMIT 1')[0]['id']
        lib.save_product(track, p2, '简约藤蔓缠绕耳环')
        lib.save_product(track, p3, '新品蝴蝶耳骨夹')
        lib.db.submit(lambda c: (
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                ('6b05279f0000000023010c01', '', 'Sylux.寻光', '藤蔓笔记1', '2026-11-26T10:00:00+08:00'),
            ),
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', ('6b05279f0000000023010c01', p2)),
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                ('6b06974c000000002a00f001', '', 'Sylux.寻光', '蝴蝶笔记1', '2026-11-26T11:00:00+08:00'),
            ),
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', ('6b06974c000000002a00f001', p3)),
        )).result()

        settings = {
            'extension': 'a' * 32,
            'binding': '1' * 32,
            'edge': 'offline-edge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
        }
        lib.db.set('qianfan_edge', json.dumps(settings))

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_CREATE))
        ads.timer.stop()

        # Save a 托管 package and verify runner managed controls switch cleanly
        ads.new_package()
        ads.pkg_name.setText('普通托管包')
        ads.pkg_mode.setCurrentText('托管')
        ads.pkg_bid.setText('4.0')
        ads.save_current_package()
        ads.run_package.setCurrentIndex(ads.run_package.findText('普通托管包'))

        assert ads.plus_split_box.isHidden()
        assert not ads.managed_split_box.isHidden()
        assert not ads.run_managed_max_products.isHidden()
        assert not ads.run_managed_notes_per_product.isHidden()
        assert ads.run_managed_notes_per_plan.isHidden()

        # 1) Create strategies in Runner: multi-product packing -> 1 plan with {商品ID} == 2品
        ads._selected_pairs = {
            (p1, '6b06974c000000002a00e001'),
            (p1, '6b06974c000000002a00e002'),
            (p2, '6b05279f0000000023010c01'),
        }
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['product_count'] == 2
        assert '_2品_' in ads._preview_plans[0]['plan_name']

        # Switch strategy to 单品拆分多计划 -> reveals 每条放几篇, hides 多品 controls
        ads.run_managed_strategy.setCurrentIndex(ads.run_managed_strategy.findData(MANAGED_STRATEGY_SINGLE_SPLIT))
        assert ads.run_managed_max_products.isHidden()
        assert not ads.run_managed_notes_per_plan.isHidden()
        ads.run_managed_notes_per_plan.setValue(1)
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 3

        # Switch strategy to 单品全装 1 条 -> hides all spinboxes, creates 2 plans
        ads.run_managed_strategy.setCurrentIndex(ads.run_managed_strategy.findData(MANAGED_STRATEGY_SINGLE_ALL))
        assert ads.run_managed_max_products.isHidden()
        assert ads.run_managed_notes_per_plan.isHidden()
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2

        # 2) Append mode in 托管: syncs mixed plans, isolates to 托管, supports manual_select + merged execution
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_APPEND))
        assert '仅匹配「托管」计划' in ads.package_summary.text()

        ads.start_sync_remote_plans()
        sync_job = ads._active_sync_job
        edge.write_json(
            edge.ad_result_path(mailbox, sync_job['id']),
            {
                'state': 'synced',
                'reason': '已同步 1 条托管plus计划、1 条托管计划。',
                'plans': [
                    {
                        'remote_plan_id': '800001',
                        'plan_name': 'plus干扰计划',
                        'product_id': p1,
                        'product_ids': [p1],
                        'delivery_mode': '托管plus',
                        'status': '有效',
                        'note_ids': ['6b06974c000000002a00e004'],
                        'note_count': 1,
                        'created_at': '2026-11-27 09:00:00',
                    },
                    {
                        'remote_plan_id': '900001',
                        'plan_name': '托管2品计划',
                        'product_id': p1,
                        'product_ids': [p1, p2],
                        'product_notes': {
                            p1: ['6b06974c000000002a00e001'],
                            p2: ['6b05279f0000000023010c01'],
                        },
                        'delivery_mode': '托管',
                        'status': '有效',
                        'note_ids': ['6b06974c000000002a00e001', '6b05279f0000000023010c01'],
                        'note_count': 2,
                        'created_at': '2026-11-27 10:00:00',
                    },
                ],
            },
        )
        ads.poll()
        assert '已同步 1 条托管plus / 1 条托管计划' in ads.sync_info_label.text()

        # Select e002 for p1 (matched to 900001) and f001 for new p3 (manual_select)
        ads._selected_pairs = {
            (p1, '6b06974c000000002a00e002'),
            (p3, '6b06974c000000002a00f001'),
        }
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2
        row_p1 = next(i for i, t in enumerate(ads._preview_plans) if t['items'][0]['product_id'] == p1)
        row_p3 = next(i for i, t in enumerate(ads._preview_plans) if t['items'][0]['product_id'] == p3)
        assert ads.plan_table.item(row_p1, 0).checkState() == Qt.Checked
        assert ads.plan_table.item(row_p3, 0).checkState() == Qt.Unchecked
        assert not bool(ads.plan_table.item(row_p3, 0).flags() & Qt.ItemIsUserCheckable)

        # User chooses 900001 from p3's manual_select dropdown -> row enables & auto-checks
        p3_combo = ads.plan_table.cellWidget(row_p3, 2)
        assert p3_combo is not None
        assert p3_combo.itemData(0) == ''
        p3_combo.setCurrentIndex(p3_combo.findData('900001'))
        assert ads.plan_table.item(row_p3, 0).checkState() == Qt.Checked
        assert '新加品' in ads.plan_table.item(row_p3, 4).text()

        # Execute merges both UI rows into 1 ad_append_notes Edge job with delivery_mode=='托管'
        ads.start_execution(submit=True)
        assert ads.running
        merged_job = ads._active_job
        assert merged_job['kind'] == 'ad_append_notes'
        assert merged_job['delivery_mode'] == '托管'
        assert merged_job['remote_plan_id'] == '900001'
        assert {it['product_id'] for it in merged_job['items']} == {p1, p3}
        assert ads.plan_table.item(row_p1, 6).text() == '搭建中'
        assert ads.plan_table.item(row_p3, 6).text() == '搭建中'

        edge.write_json(edge.ad_result_path(mailbox, merged_job['id']), {'state': 'published', 'reason': '已追加并保存'})
        ads.poll()
        assert not ads.running
        assert ads.plan_table.item(row_p1, 6).text() == '已发布'
        assert ads.plan_table.item(row_p3, 6).text() == '已发布'

        refreshed = next(r for r in QianfanAds(lib).list_remote_plans(delivery_mode='托管') if r['remote_plan_id'] == '900001')
        assert refreshed['product_count'] == 3
        assert p3 in refreshed['product_ids']

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_managed_append_manual_select_truncation_notice_and_sync_clears_stale_checklist(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1 = _seed(lib)
        p3 = '6af5b8f0de1d8200152f6e7c'
        track = lib.query('SELECT id FROM tracks LIMIT 1')[0]['id']
        lib.save_product(track, p3, '新品蝴蝶耳骨夹')
        many_nids = [f'6b06974c000000002a02{i:04x}' for i in range(105)]

        def seed_many(c):
            for idx, nid in enumerate(many_nids):
                c.execute(
                    'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                    (nid, '', 'Sylux.寻光', f'批量笔记{idx}', f'2026-11-26T10:{idx // 60:02d}:{idx % 60:02d}+08:00'),
                )
                c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', (nid, p3))

        lib.db.submit(seed_many).result()

        settings = {
            'extension': 'a' * 32,
            'binding': '1' * 32,
            'edge': 'offline-edge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
        }
        lib.db.set('qianfan_edge', json.dumps(settings))

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()

        ads.new_package()
        ads.pkg_name.setText('普通托管包')
        ads.pkg_mode.setCurrentText('托管')
        ads.pkg_bid.setText('4.0')
        ads.save_current_package()
        ads.run_package.setCurrentIndex(ads.run_package.findText('普通托管包'))
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_APPEND))

        ads.start_sync_remote_plans()
        sync_job = ads._active_sync_job
        edge.write_json(
            edge.ad_result_path(mailbox, sync_job['id']),
            {
                'state': 'synced',
                'plans': [{
                    'remote_plan_id': '900001',
                    'plan_name': '托管1品计划',
                    'product_id': p1,
                    'product_ids': [p1],
                    'delivery_mode': '托管',
                    'status': '有效',
                    'note_ids': ['6b06974c000000002a00e001'],
                    'note_count': 1,
                    'created_at': '2026-11-27 10:00:00',
                }],
            },
        )
        ads.poll()

        ads._selected_pairs = {(p3, nid) for nid in many_nids}
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['match_status'] == 'manual_select'
        assert ads._preview_plans[0]['note_count'] == 100
        assert '100' in ads.run_status.text()

        combo = ads.plan_table.cellWidget(0, 2)
        combo.setCurrentIndex(combo.findData('900001'))
        assert '100' in ads.plan_table.item(0, 7).text()
        assert '100' in ads.run_status.text()
        combo.setCurrentIndex(combo.findData(''))
        assert ads._preview_plans[0]['note_count'] == 100
        assert ads.plan_table.item(0, 0).checkState() == Qt.Unchecked

        # Re-syncing clears stale append checklist and prompts to regenerate
        ads.start_sync_remote_plans()
        sync_job2 = ads._active_sync_job
        edge.write_json(
            edge.ad_result_path(mailbox, sync_job2['id']),
            {
                'state': 'synced',
                'reason': '已同步 0 条托管plus计划、1 条托管计划。',
                'plans': [{
                    'remote_plan_id': '900001',
                    'plan_name': '托管1品计划',
                    'product_id': p1,
                    'product_ids': [p1],
                    'delivery_mode': '托管',
                    'status': '有效',
                    'note_ids': ['6b06974c000000002a00e001'],
                    'note_count': 1,
                    'created_at': '2026-11-27 10:00:00',
                }],
            },
        )
        ads.poll()
        assert ads._preview_plans == []
        assert ads.plan_table.rowCount() == 0
        assert '生成追加清单' in ads.run_status.text()

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_r2_ui_package_independent_unpromoted_create_sync_and_append(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        p1 = _seed(lib)
        p2 = '6af5b8f0de1d8200152f6e7b'
        track = lib.query('SELECT id FROM tracks LIMIT 1')[0]['id']
        lib.save_product(track, p2, '简约藤蔓缠绕耳环')
        lib.db.submit(lambda c: (
            c.execute(
                'INSERT INTO qianfan_notes(id,account_id,account_name,title,published_at) VALUES (?,?,?,?,?)',
                ('6b05279f0000000023010c01', '', 'Sylux.寻光', '藤蔓笔记1', '2026-11-24T12:01:00+08:00'),
            ),
            c.execute('INSERT INTO qianfan_products(note_id,product_id) VALUES (?,?)', ('6b05279f0000000023010c01', p2)),
        )).result()

        settings = {
            'extension': 'a' * 32,
            'binding': '1' * 32,
            'edge': 'offline-edge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
        }
        lib.db.set('qianfan_edge', json.dumps(settings))
        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)
        monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)

        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_CREATE))
        ads.timer.stop()

        # 1) Create a 托管plus package and a 全域推广 package; verify UI form cascades
        ads.new_package()
        ads.pkg_name.setText('Plus包')
        ads.pkg_mode.setCurrentText('托管plus')
        ads.pkg_bid.setText('4.0')
        ads.save_current_package()

        ads.new_package()
        ads.pkg_name.setText('全域主力包')
        ads.pkg_mode.setCurrentText(R2_DELIVERY_MODE)
        assert ads.pkg_split_group.isHidden()
        assert ads.pkg_target_group.isHidden()
        assert ads.pkg_bid_label.text() == '目标整体ROI'
        assert ads.pkg_budget_mode.currentText() == '不限'
        assert not ads.pkg_fast_new.isChecked()
        assert ads.pkg_delivery_speed.isHidden()

        ads.pkg_bid.setText('4.44')
        ads.pkg_budget_mode.setCurrentText('自定义预算')
        ads.pkg_daily_budget.setText('400')
        ads.pkg_fast_new.setChecked(True)
        ads.save_current_package()
        assert '已保存' in ads.pkg_status.text()

        saved_r2 = next(p for p in QianfanAds(lib).list_packages() if p['name'] == '全域主力包')
        assert saved_r2['config']['ad_mode'] == 'r2'
        assert saved_r2['config']['daily_budget'] == '400'
        assert saved_r2['config']['fast_new_customer'] is True

        # 2) Publish 1 note under Plus -> 全域推广 still sees all 5 notes as unpromoted!
        ads.run_package.setCurrentIndex(ads.run_package.findText('Plus包'))
        assert '双击「计划名称 / 出价」' in ads.plan_box.title()
        ads._selected_pairs = {(p1, '6b06974c000000002a00e001')}
        ads.generate_checklist()
        ads.start_execution(submit=True)
        plus_job = ads._active_job
        edge.write_json(edge.ad_result_path(mailbox, plus_job['id']), {'state': 'published', 'reason': 'ok'})
        ads.poll()
        assert ads.note_table.rowCount() == 4  # 5 seeded - 1 promoted in Plus

        ads.run_package.setCurrentIndex(ads.run_package.findText('全域主力包'))
        assert '双击「目标整体ROI」' in ads.plan_box.title()
        assert '计划名称 / 出价' not in ads.plan_box.title()
        assert ads.plus_split_box.isHidden()
        assert ads.managed_split_box.isHidden()
        assert ads.sync_plans_btn.text() == '同步乘风全域计划'
        assert ads.note_table.rowCount() == 5
        plus_cell = next(
            ads.note_table.item(r, 7).text()
            for r in range(ads.note_table.rowCount())
            if ads.note_table.item(r, 2).text() == '6b06974c000000002a00e001'
        )
        assert plus_cell == 'Plus 1'

        # 3) R2 create checklist + soft warning when remote R2 plan exists (without unchecking)
        QianfanAds(lib).save_remote_plans([{
            'remote_plan_id': '880001',
            'plan_name': '全域_冰川魅蓝水晶耳钉',
            'product_id': p1,
            'delivery_mode': R2_DELIVERY_MODE,
            'status': '有效',
            'note_ids': ['6b06974c000000002a00e004'],
            'note_count': 1,
        }], scope=SYNC_SCOPE_R2)
        QianfanAds(lib).save_remote_plans([{
            'remote_plan_id': '238764762',
            'plan_name': 'Plus标准计划',
            'product_id': p1,
            'delivery_mode': '托管plus',
            'status': '有效',
            'note_ids': ['6b06974c000000002a00e001'],
            'note_count': 1,
        }], scope=SYNC_SCOPE_STANDARD)

        ads._selected_pairs = {(p1, '6b06974c000000002a00e001'), (p2, '6b05279f0000000023010c01')}
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 2
        assert '已有线上在投全域计划' in ads.run_status.text()
        assert ads.plan_table.item(0, 0).checkState() == Qt.Checked
        assert not (ads.plan_table.item(0, 2).flags() & Qt.ItemIsEditable)
        assert bool(ads.plan_table.item(0, 3).flags() & Qt.ItemIsEditable)

        ads.plan_table.item(1, 0).setCheckState(Qt.Unchecked)
        questions = []
        monkeypatch.setattr(
            QMessageBox, 'question',
            lambda _parent, title, message: questions.append((title, message)) or QMessageBox.No,
        )
        ads.plan_table.item(0, 3).setText('1.5')
        ads.start_execution(submit=False)
        [(title, message)] = questions
        assert title == '目标整体ROI偏低确认'
        assert '目标整体ROI低于 2.0' in message
        assert '（目标整体ROI 1.5）' in message
        assert '核对任务清单中的目标整体ROI' in ads.run_status.text()
        assert ads._active_job is None
        ads.plan_table.item(0, 3).setText('4.88')
        ads.start_execution(submit=False)
        r2_job = ads._active_job
        assert r2_job['config']['ad_mode'] == 'r2'
        assert r2_job['bid'] == '4.88'
        assert r2_job['submit'] is False
        edge.write_json(edge.ad_result_path(mailbox, r2_job['id']), {'state': 'filled', 'reason': '已预填'})
        ads.poll()
        assert ads.plan_table.item(0, 6).text() == '已预填（未发布）'

        # 4) Scoped R2 sync & R2 append keep standard remote plans untouched
        ads.run_action_mode.setCurrentIndex(ads.run_action_mode.findData(BATCH_ACTION_APPEND))
        assert '追加笔记任务清单' in ads.plan_box.title()
        ads.start_sync_remote_plans()
        sync_job = ads._active_sync_job
        assert sync_job['scope'] == SYNC_SCOPE_R2
        edge.write_json(edge.ad_result_path(mailbox, sync_job['id']), {
            'state': 'synced',
            'scope': 'r2',
            'reason': '已同步 1 条全域推广计划。',
            'plans': [{
                'remote_plan_id': '880001',
                'plan_name': '全域_冰川魅蓝水晶耳钉',
                'product_id': p1,
                'delivery_mode': R2_DELIVERY_MODE,
                'status': '有效',
                'note_ids': ['6b06974c000000002a00e004'],
                'note_count': 1,
                'edit_url': 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage',
            }],
        })
        ads.poll()
        assert len(QianfanAds(lib).list_remote_plans(delivery_mode='托管plus')) == 1
        assert '已同步 1 条全域推广计划' in ads.sync_info_label.text()

        ads._selected_pairs = {(p1, '6b06974c000000002a00e002'), (p1, '6b06974c000000002a00e004')}
        ads.generate_checklist()
        assert ads.plan_table.rowCount() == 1
        assert ads._preview_plans[0]['items'][0]['note_ids'] == ['6b06974c000000002a00e002']
        ads.start_execution(submit=True)
        app_job = ads._active_job
        assert app_job['delivery_mode'] == R2_DELIVERY_MODE
        assert app_job['edit_url'] == 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage'
        edge.write_json(edge.ad_result_path(mailbox, app_job['id']), {'state': 'published', 'reason': '已追加保存'})
        ads.poll()
        assert ads.plan_table.item(0, 6).text() == '已发布'

        requested = [f'6b06974c000000002a02{i:04x}' for i in range(R2_MAX_NOTES_BATCH + 5)]
        candidates = [
            {
                'remote_plan_id': rid,
                'plan_name': f'全域_{rid}',
                'product_id': p1,
                'delivery_mode': R2_DELIVERY_MODE,
                'status': '有效',
                'note_ids': [requested[0]],
            }
            for rid in ('880001', '880002')
        ]
        ads._preview_plans = build_append_preview(
            [{'product_id': p1, 'note_id': nid} for nid in requested],
            candidates,
            delivery_mode=R2_DELIVERY_MODE,
        )['plans']
        ads._render_append_table()
        combo = ads.plan_table.cellWidget(0, 2)
        combo.setCurrentIndex(-1)
        task = ads._preview_plans[0]
        assert task['remote_plan_id'] == ''
        assert task['note_count'] == R2_MAX_NOTES_BATCH
        assert task['items'][0]['note_ids'] == requested[:R2_MAX_NOTES_BATCH]
        assert ads.plan_table.item(0, 0).checkState() == Qt.Unchecked
        combo.setCurrentIndex(combo.findData('880002'))
        assert task['items'][0]['note_ids'] == requested[1:R2_MAX_NOTES_BATCH + 1]
        assert ads.plan_table.item(0, 0).checkState() == Qt.Checked

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_package_edit_state_banner_save_as_new_and_overwrite_guard(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    lib = Library(rt)
    try:
        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()

        # 1) Empty initial state / new_package shows 新建状态 & 保存为新计划包
        ads.new_package()
        assert '新建计划包' in ads.pkg_edit_banner.text()
        assert ads.pkg_save_btn.text() == '保存为新计划包'
        assert ads.pkg_save_as_new_btn.isHidden()

        ads.pkg_name.setText('托管plus默认')
        ads.pkg_mode.setCurrentText('托管plus')
        ads.pkg_bid.setText('4.0')
        ads.save_current_package()
        assert len(QianfanAds(lib).list_packages()) == 1
        assert '正在编辑「托管plus默认」' in ads.pkg_edit_banner.text()
        assert ads.pkg_save_btn.text() == '保存修改'
        assert not ads.pkg_save_as_new_btn.isHidden()

        # 2) Modifying only bid updates in place without triggering overwrite guard
        called_guard = []
        monkeypatch.setattr(
            ads,
            '_confirm_package_save_target',
            lambda *a, **kw: called_guard.append(a) or 'overwrite',
        )
        ads.pkg_bid.setText('4.5')
        ads.save_current_package()
        assert called_guard == []
        pkgs = QianfanAds(lib).list_packages()
        assert len(pkgs) == 1
        assert pkgs[0]['config']['default_bid'] == '4.5'

        bid_questions = []
        monkeypatch.setattr(
            QMessageBox, 'question',
            lambda *args: bid_questions.append(args) or QMessageBox.Yes,
        )
        ads.pkg_name.setText('   ')
        ads.pkg_mode.setCurrentText(R2_DELIVERY_MODE)
        ads.pkg_bid.setText('1.5')
        ads.save_current_package()
        assert ads.pkg_status.text() == '请输入计划包名称。'
        assert called_guard == []
        assert bid_questions == []
        assert QianfanAds(lib).list_packages() == pkgs

        # 3) Explicit 另存为新计划包 (force_new=True) creates a second package without touching original
        ads.pkg_name.setText('全域5')
        ads.pkg_mode.setCurrentText(R2_DELIVERY_MODE)
        ads.pkg_bid.setText('5')
        ads.save_current_package(force_new=True)
        assert '已保存为新计划包' in ads.pkg_status.text()
        pkgs = {p['name']: p for p in QianfanAds(lib).list_packages()}
        assert set(pkgs.keys()) == {'托管plus默认', '全域5'}
        assert pkgs['托管plus默认']['config']['delivery_mode'] == '托管plus'
        assert pkgs['全域5']['config']['delivery_mode'] == R2_DELIVERY_MODE

        # 4) Changing name/mode while editing prompts guard:
        #    a) 'cancel' makes no changes
        ads._refresh_packages(select_id=pkgs['托管plus默认']['id'])
        ads.pkg_name.setText('新托管包')
        ads.pkg_mode.setCurrentText('托管')
        monkeypatch.setattr(ads, '_confirm_package_save_target', lambda *a, **kw: 'cancel')
        ads.save_current_package()
        assert '已取消保存' in ads.pkg_status.text()
        assert set(p['name'] for p in QianfanAds(lib).list_packages()) == {'托管plus默认', '全域5'}

        #    b) 'new' creates a 3rd package and keeps original intact
        monkeypatch.setattr(ads, '_confirm_package_save_target', lambda *a, **kw: 'new')
        ads.save_current_package()
        assert set(p['name'] for p in QianfanAds(lib).list_packages()) == {'托管plus默认', '全域5', '新托管包'}

        #    c) 'overwrite' updates the selected package in place
        ads._refresh_packages(select_id=pkgs['全域5']['id'])
        ads.pkg_name.setText('全域5-改')
        monkeypatch.setattr(ads, '_confirm_package_save_target', lambda *a, **kw: 'overwrite')
        ads.save_current_package()
        assert set(p['name'] for p in QianfanAds(lib).list_packages()) == {'托管plus默认', '全域5-改', '新托管包'}

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_sync_summary_formats_beijing_time_and_marks_sync_failure(tmp_path, monkeypatch):
    if 'QT_QPA_PLATFORM' not in os.environ:
        monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.delenv('XHS_OFFLINE_SERVICES', raising=False)
    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        lib.db.set('qianfan_edge', json.dumps({
            'edge': r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            'profile': 'Default',
            'store': 'Sylux.寻光的店',
            'extension': 'a' * 32,
            'binding': 'b' * 32,
            'enabled': True,
            'accepted': True,
        }))
        service = QianfanAds(lib)
        service.save_remote_plans([{
            'remote_plan_id': '238796429',
            'plan_name': '托管plus_test',
            'product_id': 'a' * 24,
            'delivery_mode': '托管plus',
            'status': '有效',
            'note_ids': ['1' * 24],
            'note_count': 1,
            'detail_ok': True,
            'edit_url': 'https://chengfeng.xiaohongshu.com/cf/ad/create/238796429?from=manage',
        }])
        lib.db.set('qianfan_ad_remote_plans_synced_at', '2026-11-27T04:23:26.242236+00:00')

        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        monkeypatch.setattr(edge.subprocess, 'Popen', lambda *a, **kw: None)

        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()
        ads._refresh_remote_plans_summary()

        assert '2026-11-27 12:23' in ads.sync_info_label.text()

        ads.start_sync_remote_plans()
        job = ads._active_sync_job
        assert job is not None
        edge.ad_result_path(mailbox, job['id']).write_text(
            json.dumps({'state': 'failed', 'reason': '乘风计划列表分页未完整加载'}),
            encoding='utf-8',
        )
        ads.poll()
        assert '本次同步失败' in ads.sync_info_label.text()
        assert '2026-11-27 12:23' in ads.sync_info_label.text()
        assert '分页未完整加载' in ads.run_status.text()

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()


def test_ad_plan_receipt_exception_preserves_edit_url_and_published_on_sqlite_error(tmp_path, monkeypatch):
    import sqlite3

    app = QApplication.instance() or QApplication([])
    rt = Runtime(tmp_path / 'data')
    try:
        lib = Library(rt)
        mailbox = tmp_path / 'mailbox'
        mailbox.mkdir()
        monkeypatch.setattr(edge, 'mailbox', lambda: mailbox)
        host = QWidget()
        host.service = lib
        ads = QianfanAdsWidget(host)
        ads.timer.stop()
        svc = QianfanAds(lib)
        item = {'product_id': '6b03c2ba7f46d50015481f84', 'product_name': '测试品', 'note_ids': ['6b06974c000000002a00e001']}

        # 1) Corrupt receipt on submit=True preserves edit_url evidence when falling back to uncertain
        batch1_id, plan1_ids = svc.create_batch('方案1', 'auto_publish', default_standard_config(), [{'plan_name': '计划1', 'bid': '1.0', 'items': [item]}])
        plan1_id = plan1_ids[0]
        svc.mark_plan_running(plan1_id)
        edit_url = 'https://chengfeng.xiaohongshu.com/cf/ad/create/238796429?from=manage'
        job1 = {'id': 'corrupt-job-1', 'submit': True, 'edit_url': edit_url, 'expires': '2099-01-01T00:00:00+08:00'}
        edge.ad_result_path(mailbox, job1['id']).write_text('{not-json', encoding='utf-8')
        ads._active_job = job1
        ads._active_plan_id = plan1_id
        ads._active_queue = [{'plan_id': plan1_id, 'row_index': None}]
        ads._active_library = lib
        ads._active_batch_id = batch1_id
        ads._active_batch_ids = [batch1_id]
        ads.poll()
        saved1 = svc.get_plan(plan1_id)
        assert saved1['state'] == 'uncertain'
        assert saved1['evidence'].get('edit_url') == edit_url

        # 2) sqlite3.Error after published recorded keeps DB state published and cleanly finishes batch
        batch2_id, plan2_ids = svc.create_batch('方案2', 'auto_publish', default_standard_config(), [{'plan_name': '计划2', 'bid': '1.0', 'items': [item]}])
        plan2_id = plan2_ids[0]
        svc.mark_plan_running(plan2_id)
        job2 = {'id': 'pub-sqlite-err-1', 'submit': True, 'expires': '2099-01-01T00:00:00+08:00'}
        edge.ad_result_path(mailbox, job2['id']).write_text(json.dumps({'state': 'published'}), encoding='utf-8')
        ads._active_job = job2
        ads._active_plan_id = plan2_id
        ads._active_queue = [{'plan_id': plan2_id, 'row_index': None}]
        ads._active_library = lib
        ads._active_batch_id = batch2_id
        ads._active_batch_ids = [batch2_id]
        calls = [0]
        orig_refresh = ads._refresh_note_table

        def flaky_refresh():
            calls[0] += 1
            if calls[0] == 1:
                raise sqlite3.OperationalError('transient db busy')
            return orig_refresh()

        monkeypatch.setattr(ads, '_refresh_note_table', flaky_refresh)
        ads.poll()
        assert svc.get_plan(plan2_id)['state'] == 'published'
        assert ads._active_job is None

        ads.shutdown()
        host.close()
        app.processEvents()
    finally:
        rt.close()
