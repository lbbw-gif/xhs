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
from xhs_assistant.qianfan_ads import PLUS_STRATEGY_SINGLE, PLUS_STRATEGY_SPLIT, QianfanAds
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
        assert not ads.pkg_managed_split_host.isHidden()
        assert ads.pkg_plus_split_hint.isHidden()
        assert ads.pkg_max_products.isEnabled()
        assert ads.pkg_max_products.maximum() == 18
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

        # Reloading a 托管 package after 托管plus must preserve max_products_per_plan > 1
        ads.new_package()
        ads.pkg_name.setText('托管3品包')
        ads.pkg_mode.setCurrentText('托管')
        ads.pkg_max_products.setValue(3)
        ads.save_current_package()
        ads._load_package(next(p for p in ads._packages if p['name'] == '标准ROI包'))
        assert ads.pkg_max_products.value() == 1
        ads._load_package(next(p for p in ads._packages if p['name'] == '托管3品包'))
        assert ads.pkg_max_products.value() == 3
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
