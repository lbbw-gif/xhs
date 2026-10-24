import pytest
from PySide6.QtCore import Qt, QEvent, QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu
from test_six_feedback_ui import workspace
from test_review_gallery_movement import preview_workspace
from test_production_ui import APP,settle
from image_menu_helpers import menu_action


def test_right_click_target_order_save_delete_restore_and_blank_area(workspace,monkeypatch):
    _,host,ui,track,keys,_=workspace;panel=ui.skill_workspace;gallery=panel.card_grid.gallery
    ids=[s['id'] for s in ui.active_slots()];gallery.setCurrentRow(0)
    opened=[]
    def choose(menu,*args):
        opened.append([a.data() for a in menu.actions() if not a.isSeparator()])
        next(a for a in menu.actions() if a.data()=='cover').trigger()
    monkeypatch.setattr(QMenu,'popup',choose)
    pos=gallery.visualItemRect(gallery.item(1)).center()
    event=QContextMenuEvent(QContextMenuEvent.Mouse,pos,gallery.viewport().mapToGlobal(pos))
    APP.sendEvent(gallery.viewport(),event);settle(host)
    assert opened==[['previous','next','cover','delete']]
    assert [s['id'] for s in ui.active_slots()]==ids[::-1]
    assert ui.selected_slot()['id']==ids[1]
    gallery=panel.card_grid.gallery
    blank=QPoint(gallery.viewport().width()-1,gallery.viewport().height()-1)
    assert gallery.itemAt(blank) is None
    APP.sendEvent(gallery.viewport(),QContextMenuEvent(QContextMenuEvent.Mouse,blank,gallery.viewport().mapToGlobal(blank)))
    assert len(opened)==1
    files=[s['path'] for s in ui.active_slots()]
    menu_action(panel.image_menu,'delete',0).trigger();settle(host)
    assert len(ui.active_slots())==1 and all(p.is_file() for p in files)
    assert '恢复移除图片' in ui.saved.text()
    ui.restore_slot();settle(host)
    assert len(ui.active_slots())==2
    ui.reload(keys[0]);settle(host)
    assert len(ui.active_slots())==2


@pytest.mark.parametrize('page',['images','review'])
def test_boundaries_keyboard_stale_menu_and_failure(preview_workspace,monkeypatch,page):
    _,host,ui,track,keys,_=preview_workspace
    if page=='images':ui.content_flow.switch(1)
    helper=ui.skill_workspace.image_menu if page=='images' else ui.content_flow.review_preview.image_menu
    assert not menu_action(helper,'previous',0).isEnabled()
    assert not menu_action(helper,'cover',0).isEnabled()
    assert not menu_action(helper,'next',helper.gallery.count()-1).isEnabled()
    stale=menu_action(helper,'delete',0);captured=helper.context()
    ui.move(first=True)  # already at zero, no change
    ui.gallery.setCurrentRow(1);ui.move(first=True);settle(host)
    count=len(ui.active_slots());helper.invoke(captured,'delete');settle(host)
    assert len(ui.active_slots())==count
    assert '变化' in (ui.saved.text() if page=='images' else ui.content_flow.message.text())
    helper=ui.skill_workspace.image_menu if page=='images' else ui.content_flow.review_preview.image_menu
    seen=[]
    monkeypatch.setattr(QMenu,'popup',lambda menu,*args:seen.append([a.text() for a in menu.actions()]))
    helper.gallery.setFocus();QTest.keyClick(helper.gallery,Qt.Key_F10,Qt.ShiftModifier)
    QTest.keyClick(helper.gallery,Qt.Key_Menu)
    assert len(seen)==2
    with monkeypatch.context() as guard:
        guard.setattr(type(ui.copy),'fill_locked',property(lambda self:True))
        assert not menu_action(helper,'delete',0).isEnabled()
    with monkeypatch.context() as guard:
        guard.setattr(type(ui.processing),'running',property(lambda self:True))
        assert not menu_action(helper,'delete',0).isEnabled()
    with monkeypatch.context() as guard:
        guard.setattr(host,'future',object())
        assert not menu_action(helper,'delete',0).isEnabled()
    before=[s['id'] for s in ui.active_slots()]
    monkeypatch.setattr(type(ui.service),'reorder',lambda *args:(_ for _ in ()).throw(OSError('synthetic failure')))
    menu_action(helper,'cover',1).trigger();settle(host)
    assert [s['id'] for s in ui.active_slots()]==before
    assert 'synthetic failure' in ui.saved.text()
