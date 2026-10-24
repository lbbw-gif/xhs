import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QDialog
from test_production_ui import APP
from test_image_processing import scene
from test_publication_plans import ready
from xhs_assistant.app import MainWindow
from xhs_assistant.publication_plan import PublicationPlan
from xhs_assistant.publication_plans import PublicationPlans
from xhs_assistant.publication_plans_ui import DraftPicker, DraftPreview


def settle(host):
    end=time.monotonic()+12
    while time.monotonic()<end:
        APP.processEvents();time.sleep(.01)
        if host.future is None and not host.plan_workspace.retry.isActive():
            APP.processEvents();return
    raise AssertionError('Plan page did not settle')


@pytest.fixture
def ui(scene,monkeypatch):
    from PySide6.QtGui import QFont, QFontDatabase
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei',10))
    service,keys=ready(scene,4); runtime,lib,_,_,track,_,_=scene
    PublicationPlan(lib).add(track,keys)
    window=MainWindow(runtime);host=window.library
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    try:
        settle(host);host.refresh_all(track);settle(host)
        window.show();host.navigate('发布计划');settle(host)
        yield window,host,host.plan_workspace,service,keys
    finally:
        host.plan_workspace.dirty=False;settle(host);window.close();host.close_service()


def generate(ui,quantities=None):
    _,host,page,_,_=ui
    quantities=quantities or {1:2,2:2}
    for row in range(page.window_table.rowCount()):
        sequence=page.window_table.item(row,0).data(Qt.UserRole)
        page.window_table.item(row,0).setCheckState(Qt.Checked if sequence in quantities else Qt.Unchecked)
        page.window_table.cellWidget(row,2).setValue(quantities.get(sequence,1))
    page.gap_min.setValue(0);page.gap_max.setValue(1)
    page.set_stage(0);page.generate_button.click();settle(host)


def test_native_allocate_move_save_reopen_cancel_history(ui):
    _,host,page,service,keys=ui;track=host.current_track()
    assert page.selected_keys==keys
    assert not page.start_button.isEnabled() and page.simulate_button.isHidden()
    generate(ui);assert len(page.items)==4 and page.save_button.isEnabled()
    page.detail_table.setCurrentCell(0,0);moved=page.selected_item()['draft_id']
    page.target.setCurrentIndex(page.target.findData(2));page.move_button.click()
    page.save_button.click();settle(host)
    identity=page.plan['id'];saved=service.get(track,identity)
    assert next(i for i in saved['items'] if i['draft_id']==moved)['sequence']==2
    assert not page.dirty
    host.navigate('商品库');host.navigate('发布计划');settle(host)
    assert page.plan['id']==identity
    page.detail_table.setCurrentCell(0,0);removed=page.selected_item()['draft_id'];page.remove_button.click()
    page.save_button.click();settle(host)
    assert len(page.items)==3 and removed not in [i['draft_id'] for i in page.items]
    page.cancel_button.click();settle(host)
    assert page.plan['state']=='cancelled' and not page.save_button.isEnabled()
    page.new_button.click();settle(host)
    assert page.plan is None
    page.history.setCurrentIndex(page.history.findData(identity));settle(host)
    assert page.plan['state']=='cancelled' and not page.setup.isEnabled()


def test_shortage_surplus_and_unsaved_context_guards(ui,monkeypatch):
    window,host,page,_,_=ui
    generate(ui,{1:3,2:3})
    assert page.shrink_button.isVisible() and not page.save_button.isEnabled()
    page.shrink_button.click();settle(host)
    assert page.quantities()=={1:2,2:2} and len(page.items)==4
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
    assert not host.navigate('商品库') and page.dirty
    original=host.current_track();other=host.service.save_track('另一个赛道')
    host.tracks.addItem('另一个赛道',other);host.tracks.setCurrentIndex(host.tracks.findData(other));settle(host)
    assert host.current_track()==original and page.dirty
    window.close();assert window.isVisible()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    assert host.navigate('商品库')


def test_service_error_preserves_unsaved_preview(ui):
    _,host,page,_,keys=ui;generate(ui)
    host.service.db.submit(lambda c:c.execute('UPDATE reviews SET valid=0 WHERE draft_id=?',(keys[0],))).result()
    page.save_button.click();settle(host)
    assert page.dirty and len(page.items)==4 and '尚未确认' in page.status.text()
    assert not host.service.query('SELECT * FROM publication_plans')


def test_start_includes_connection_in_layout_tab_order_and_state(ui):
    _,host,page,_,_=ui
    runner=page.runner
    from PySide6.QtWidgets import QHBoxLayout
    row=next(layout for layout in page.execution.findChildren(QHBoxLayout) if layout.indexOf(page.save_button)>=0)
    assert [row.itemAt(i).widget() for i in range(4)]==[
        page.save_button,page.cancel_button,page.start_button,runner.pause_button]
    assert not hasattr(runner,'connect_button')
    assert page.cancel_button.nextInFocusChain() is page.start_button
    assert page.start_button.nextInFocusChain() is runner.pause_button
    assert not runner.accounts and runner.checked_context is None
    generate(ui);page.save_button.click();settle(host)
    assert page.start_button.isEnabled() and not runner.accounts
    assert page.start_button.isEnabled() and page.start_button.text()=='开始计划'
    page.plan['state']='paused';runner.controls()
    assert page.start_button.isEnabled() and page.start_button.text()=='继续计划'
    runner.reset();runner.controls()
    assert page.start_button.isEnabled()


def test_picker_filters_and_snapshot_preview(ui):
    _,host,page,_,keys=ui
    records=[*page.candidates,dict(draft_id='unavailable',title='待核实示例',eligible=False,in_queue=False,reason='结果待核实')]
    picker=DraftPicker(page,host.service.root,records,keys[:1])
    assert picker.selected()==keys[:1]
    picker.search.setText('待核实');picker.check_visible(True)
    assert picker.selected()==keys[:1]
    picker.search.clear();picker.check_visible(True);assert picker.selected()==keys
    snapshot=records[0]['snapshot'];preview=DraftPreview(page,host.service.root,snapshot)
    assert preview.windowTitle()=='成稿快照'
    preview.close();picker.close()


@pytest.mark.parametrize('scenario,expected',[('normal','succeeded'),('publish_failed','failed'),('uncertain','uncertain')])
def test_development_only_simulation_uses_formal_receipt(ui,scenario,expected):
    _,host,page,_,_=ui
    host.runtime.publication_simulation=True;generate(ui);page.save_button.click();settle(host)
    assert page.plan['simulation'] and page.simulate_button.isVisible()
    page.detail_table.setCurrentCell(0,0);key=page.selected_item()['draft_id']
    page.scenario.setCurrentIndex(page.scenario.findData(scenario));page.simulate_button.click();settle(host)
    item=next(i for i in page.items if i['draft_id']==key)
    assert item['state']==expected and page.plan['state']=='paused'
    assert not page.setup.isEnabled() and page.start_button.isEnabled()
    assert not page.runner.accounts
    attempts=host.service.query('SELECT * FROM browser_fill_attempts')
    assert len(attempts)==1
    host.production.browser.connect_selected()
    assert '禁用真实' in host.production.browser.status.text()
    before=host.runtime.root;host.use_directory(before.parent/'never-opened')
    assert host.runtime.root==before


def test_layout_screenshots(ui,tmp_path):
    window,host,page,_,_=ui;generate(ui)
    for width,height in [(1920,1080),(1440,900),(1180,800)]:
        window.resize(width,height);APP.processEvents()
        assert page.detail_table.height()>=80
        for control in (page.setup_toggle,page.save_button,page.start_button):
            assert control.isVisible() and control.width()>30
            assert page.rect().contains(control.mapTo(page,control.rect().bottomRight()))
        assert window.grab().save(str(tmp_path/f'plan-{width}.png'))


def test_seeded_developer_entry(tmp_path):
    from uuid import uuid4
    from xhs_assistant.publication_dev import initialize,seed
    from xhs_assistant.storage import Runtime
    from xhs_assistant.library import Library
    root=Path(__file__).resolve().parents[1]/'artifacts'/'publication-plans-dev'/uuid4().hex
    initialize(root);runtime=Runtime(root)
    try:
        with pytest.raises(ValueError):seed(runtime)
        runtime.publication_simulation=True
        track,keys=seed(runtime)
        candidates=PublicationPlans(Library(runtime)).candidates(track)
        assert len(keys)==12 and len(candidates)==12 and all(c['eligible'] for c in candidates)
        with pytest.raises(ValueError):seed(runtime)
    finally:runtime.close()


def test_custom_layout_saved_atomically_and_invalid_target_rolls_back(scene):
    service,keys=ready(scene,4);track=scene[4]
    value=service.preview(track,keys,{1:2,2:2},0,0)
    with pytest.raises(ValueError):service.save(value,layout=[(keys[0],999)])
    assert service.list(track)==[] and not scene[1].query('SELECT * FROM publication_reservations')
    key=service.save(value,layout=[(keys[2],2),(keys[0],2),(keys[3],1)])
    saved=service.get(track,key)
    assert [i['draft_id'] for i in saved['items'] if i['sequence']==2]==[keys[2],keys[0]]
    assert len(saved['items'])==3
    candidates=service.candidates(track,plan_id=key)
    assert all(c['eligible'] for c in candidates)


def test_window_selection_skips_conflicts_and_picker_inverts_visible(ui):
    _,host,page,_,keys=ui
    blocked=page.window_table.item(3,0);blocked.setFlags(Qt.NoItemFlags)
    page.select_windows.click()
    assert set(page.quantities())=={1,2,3}
    page.invert_windows.click();assert page.quantities()=={}
    page.invert_windows.click();assert set(page.quantities())=={1,2,3}
    picker=DraftPicker(page,host.service.root,page.candidates,keys[:1])
    picker.invert_visible();assert picker.selected()==keys[1:]
    picker.search.setText('no-matches');picker.invert_visible();assert picker.selected()==keys[1:]
    picker.close()


def test_demo_window_cards_filter_real_items(ui):
    _,host,page,_,_=ui;generate(ui)
    assert len(page.card_buttons)==2
    page.card_buttons[1].click();APP.processEvents()
    assert page.window_filter.currentData()==2
    assert page.detail_table.rowCount()==2
    assert all(page.detail_table.item(row,1).text()=='2 号' for row in range(2))
    assert page.card_buttons[1].isChecked()
    assert not page.detail_table.item(0,0).icon().isNull()
    page.window_filter.setCurrentIndex(0);APP.processEvents()
    assert page.detail_table.rowCount()==4


def test_steps_arrow_clicks_and_visible_actions(ui):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QStyle,QStyleOptionSpinBox
    window,host,page,_,_=ui
    window.resize(1180,800);APP.processEvents()
    assert page.stages.currentIndex()==0 and not page.detail_table.isVisible()
    for control in (page.uniform,page.gap_min,page.gap_max,page.window_table.cellWidget(0,2)):
        page.select_windows.click();APP.processEvents()
        control.setValue(5);APP.processEvents()
        option=QStyleOptionSpinBox();control.initStyleOption(option)
        for subcontrol,expected in ((QStyle.SC_SpinBoxUp,6),(QStyle.SC_SpinBoxDown,5)):
            hit=control.style().subControlRect(QStyle.CC_SpinBox,option,subcontrol,control)
            QTest.mouseClick(control,Qt.LeftButton,pos=hit.center());APP.processEvents()
            assert control.value()==expected
    generate(ui);APP.processEvents()
    assert not page.setup.isVisible() and page.detail_table.isVisible()
    for control in (page.preview_button,page.move_button,page.up_button,page.down_button,page.remove_button,page.save_button):
        assert page.rect().contains(control.mapTo(page,control.rect().bottomRight()))
    assert page.scroll.verticalScrollBar().maximum()==0, [(type(w).__name__,w.height(),w.minimumHeight(),w.minimumSizeHint().height()) for w in (page.scroll,page.scroll.widget(),page.stages,page.setup,page.review_page,page.detail_table)]
    page.setup_toggle.click();APP.processEvents()
    assert page.setup.isVisible() and not page.detail_table.isVisible()
    assert page.generate_button.text()=='返回检查'
    page.set_stage(0);page.uniform.setValue(7);page.apply_button.click()
    assert page.generate_button.text()=='重新生成并检查'


def test_plan_timing_and_expanded_controls_fit(ui,tmp_path):
    from PySide6.QtWidgets import QSpinBox,QPushButton,QComboBox
    window,host,page,_,_=ui
    page.gap_min.setValue(40);page.gap_max.setValue(50)
    page.select_windows.click();page.uniform.setValue(1);page.apply_button.click()
    page.set_stage(0);page.generate_button.click();settle(host)
    assert page.detail_table.columnCount()==5
    assert '40～50' in page.summary.text()
    assert '手动开始' in page.detail_table.item(0,3).text()
    page.detail_table.setCurrentCell(1,0);page.target.setCurrentIndex(page.target.findData(1));page.move_button.click()
    moved=next(i for i in page.items if i['sequence']==1 and i is not page.items[0])
    assert page.timing(moved,2)==('40～50 分钟','本窗上篇结束后 + 间隔')
    assert not page.window_table.alternatingRowColors() and not page.detail_table.alternatingRowColors()
    for width,height in [(1440,900),(1180,800)]:
        window.resize(width,height)
        for expanded in (True,False):
            page.set_stage(0 if expanded else 1);APP.processEvents();page.fit_window_controls();APP.processEvents()
            for row in range(page.window_table.rowCount()):
                control=page.window_table.cellWidget(row,2)
                rect=page.window_table.visualRect(page.window_table.model().index(row,2))
                assert rect.contains(control.geometry())
                assert control.width()>=control.minimumSizeHint().width()
                assert control.height()>=control.minimumSizeHint().height()
            for control in [widget for kind in (QSpinBox,QPushButton,QComboBox) for widget in page.findChildren(kind)]:
                if control.isVisible() and not page.window_table.isAncestorOf(control):
                    assert control.width()>=control.minimumSizeHint().width()
                    content=page.scroll.widget()
                    boundary=content if content.isAncestorOf(control) else page
                    assert boundary.rect().contains(control.mapTo(boundary,control.rect().bottomRight()))
            page.scroll.verticalScrollBar().setValue(0);APP.processEvents()
            assert window.grab().save(str(tmp_path/f'feedback-{width}-{expanded}.png'))
    picker=DraftPicker(page,host.service.root,page.candidates,page.selected_keys);picker.show();APP.processEvents()
    for control in picker.findChildren(QPushButton):
        assert picker.rect().contains(control.mapTo(picker,control.rect().bottomRight()))
        assert control.width()>=control.minimumSizeHint().width()
    assert picker.grab().save(str(tmp_path/'picker.png'));picker.close()


def test_two_page_selection_validation_and_roundtrip(ui,tmp_path,monkeypatch):
    window,host,page,service,keys=ui
    window.resize(1180,800);APP.processEvents()
    assert page.stages.count()==2
    assert page.picker.isVisible() and page.window_table.isVisible() and page.gap_min.isVisible()
    page.picker.search.setText('no-matches');page.picker.invert_visible()
    assert page.selected_keys==keys and page.picker.empty.isVisible()
    page.picker.search.clear();page.picker.check_visible(False)
    assert not page.generate_button.isEnabled()
    page.picker.check_visible(True);page.select_windows.click()
    assert '数量匹配' in page.balance.text() and not page.generate_button.isEnabled()
    page.gap_min.setValue(50);page.gap_max.setValue(40)
    assert '不能大于' in page.gap_error.text() and not page.generate_button.isEnabled()
    page.gap_max.setValue(60);page.generate_button.click();settle(host)
    assert page.stages.currentIndex()==1 and '未保存' in page.saved_state.text()
    page.detail_table.setCurrentCell(0,0);page.target.setCurrentIndex(page.target.findData(2));page.move_button.click()
    layout=[(i['draft_id'],i['sequence']) for i in page.items]
    page.setup_toggle.click()
    assert page.generate_button.text()=='返回检查'
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:pytest.fail('Unchanged settings must not regenerate'))
    page.generate_button.click();APP.processEvents()
    assert page.stages.currentIndex()==1 and [(i['draft_id'],i['sequence']) for i in page.items]==layout
    page.save_button.click();settle(host)
    assert page.saved_state.text()=='已保存' and not page.save_button.isEnabled()
    for stage in range(2):
        page.set_stage(stage);APP.processEvents()
        assert page.stages.currentIndex()==stage
        assert page.scroll.verticalScrollBar().maximum()==0
        assert page.scroll.horizontalScrollBar().maximum()==0
        assert window.grab().save(str(tmp_path/f'two-page-{stage+1}.png'))
    page.set_stage(0);page.gap_min.setValue(30)
    assert page.generate_button.text()=='重新生成并检查' and '需重新生成' in page.saved_state.text()
    assert page.generate_button.text()=='重新生成并检查'
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
    page.generate_button.click();settle(host)
    assert page.stages.currentIndex()==0 and [(i['draft_id'],i['sequence']) for i in page.items]==[(i['draft_id'],i['sequence']) for i in page.plan['items']]
    page.gap_min.setValue(50)
    assert page.generate_button.text()=='返回检查' and not page.dirty
    page.gap_min.setValue(30)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    page.generate_button.click();settle(host);page.save_button.click();settle(host)
    assert service.get(host.current_track(),page.plan['id'])['gap_min']==30


def test_many_windows_use_internal_scroll_and_keep_actions(ui):
    window,host,page,_,_=ui
    host.service.bind_track_browsers(host.current_track(),list(range(1,31)))
    page.refresh();settle(host);window.resize(1180,800);page.set_stage(0);APP.processEvents()
    assert page.window_table.rowCount()==30 and page.window_table.verticalScrollBar().maximum()>0
    assert page.scroll.verticalScrollBar().maximum()==0
    assert page.rect().contains(page.generate_button.mapTo(page,page.generate_button.rect().bottomRight()))


def test_surplus_ui_and_saved_preferences_new_plan(ui):
    _,host,page,service,keys=ui
    from PySide6.QtWidgets import QPushButton
    assert not any(b.text() in ('1  准备计划','2  检查与调整') for b in page.findChildren(QPushButton))
    generate(ui,{1:1,2:1})
    assert len(page.items)==2 and page.stages.currentIndex()==1
    assert page.selected_keys==keys
    assert service.preferences(host.current_track())['quantities']=={'1':1,'2':1}
    page.setup_toggle.click();assert '其余 2 篇留待下次' in page.balance.text()
    page.generate_button.click();page.save_button.click();settle(host)
    assert len(service.get(host.current_track(),page.plan['id'])['items'])==2
    page.cancel_button.click();settle(host);page.new_button.click();settle(host)
    assert page.quantities()=={1:1,2:1} and page.gap_max.value()==1
    page.gap_min.setValue(40);page.gap_max.setValue(50);page.uniform.setValue(3)
    assert page.flush_preferences();settle(host)
    page.dirty=False;page.refresh();settle(host)
    assert page.gap_min.value()==40 and page.gap_max.value()==50 and page.uniform.value()==3


def test_preference_autosave_and_close_flush(ui,monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton
    _,host,page,service,_=ui
    assert not any(b.text()=='保存这些设置' for b in page.findChildren(QPushButton))
    page.select_windows.click();page.gap_min.setValue(40);page.gap_max.setValue(50)
    QTest.qWait(500)
    assert service.preferences(host.current_track())['gap_max']==50
    assert not page.dirty
    page.gap_max.setValue(60)
    assert page.can_leave()
    assert service.preferences(host.current_track())['gap_max']==60
    page.gap_min.setValue(70);QTest.qWait(500)
    assert service.preferences(host.current_track())['gap_min']==40
    page.gap_min.setValue(30)
    real=PublicationPlans.save_preferences
    monkeypatch.setattr(PublicationPlans,'save_preferences',lambda *a,**k:(_ for _ in ()).throw(OSError('write failure')))
    assert not page.can_leave() and page.pending_preferences
    assert '保存失败' in page.preferences_status.text()
    monkeypatch.setattr(PublicationPlans,'save_preferences',real)
    assert page.can_leave() and service.preferences(host.current_track())['gap_min']==30
    page.check_windows(True);assert page.can_leave()
    assert service.preferences(host.current_track())['quantities']=={}
