from datetime import datetime, timedelta
import json
import os
from types import SimpleNamespace

from PySide6.QtCore import QItemSelectionModel, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from xhs_assistant import qianfan_edge as edge
from xhs_assistant.library import Library
from xhs_assistant.qianfan import BEIJING
from xhs_assistant.qianfan_ads import (
    BATCH_ACTION_APPEND,
    BATCH_ACTION_CREATE,
    MANAGED_STRATEGY_MULTI,
    MANAGED_STRATEGY_SINGLE_ALL,
    MANAGED_STRATEGY_SINGLE_SPLIT,
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    QianfanAds,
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

        # 8) reset_for_library from append mode resets run_action_mode back to create
        ads.reset_for_library()
        assert ads._run_action_mode() == BATCH_ACTION_CREATE
        assert ads.append_bar_box.isHidden()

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
