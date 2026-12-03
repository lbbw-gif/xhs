"""Offline Qt gestures and persisted image ordering, with synthetic media only."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent, QMimeData, QSize
from PySide6.QtGui import QMouseEvent, QDrag
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QListWidgetItem

from test_six_feedback_ui import workspace
from test_production_ui import APP, settle
from xhs_assistant.importers import ImageInput
from xhs_assistant.skill_jobs_ui import ThumbnailOrderList


class Drop:
    def __init__(self, gallery, point, source=None):
        self.gallery=gallery;self.point=point;self.accepted=False
        self.origin=gallery if source is None else source
        self.mime=QMimeData();self.mime.setData(gallery.MIME,b'1')

    def source(self):return self.origin
    def mimeData(self):return self.mime
    def position(self):return QPointF(self.point)
    def setDropAction(self, action):assert action==Qt.MoveAction
    def accept(self):self.accepted=True
    def ignore(self):self.accepted=False


def gallery_of(ui):
    return ui.skill_workspace.card_grid.gallery


def drop_at(gallery, source, insertion):
    gallery.setCurrentRow(source)
    gallery._drag_snapshot=(gallery.context,tuple(gallery.slot_ids()),gallery.slot_ids()[source])
    if insertion==gallery.count():
        point=gallery.visualItemRect(gallery.item(insertion-1)).bottomLeft()
    else:point=gallery.visualItemRect(gallery.item(insertion)).topLeft()
    event=Drop(gallery,point);gallery.dropEvent(event)
    gallery._drag_snapshot=None  # QDrag.exec unwinds immediately after an actual drop.
    return event


def test_drag_saves_order_cover_selection_and_survives_reload(workspace):
    _,host,ui,track,keys,photos=workspace
    ui.edit('import_images',[ImageInput(photos[2])],None);settle(host)
    gallery=gallery_of(ui);before=gallery.slot_ids();revision=ui.detail['draft']['revision']
    assert drop_at(gallery,2,0).accepted
    # No optimistic change to the old view before the worker commits.
    assert gallery.slot_ids()==before
    settle(host)
    after=[before[2],before[0],before[1]]
    assert [s['id'] for s in ui.active_slots()]==after
    assert ui.selected_slot()['id']==before[2]
    assert gallery_of(ui).currentRow()==0 and gallery_of(ui).item(0).text().startswith('封面')
    assert ui.detail['draft']['revision']==revision+1
    assert [s['id'] for s in ui.service.detail(track,keys[0])['slots'] if s['active']]==after
    ui.reload(keys[0]);settle(host)
    assert gallery_of(ui).slot_ids()==after
    assert drop_at(gallery_of(ui),0,3).accepted;settle(host)
    assert gallery_of(ui).slot_ids()==before
    assert ui.selected_slot()['id']==before[2]


def test_drag_gesture_requires_hold_then_movement_and_can_cancel(workspace,monkeypatch):
    _,host,ui,*_=workspace;gallery=gallery_of(ui)
    start=gallery.visualItemRect(gallery.item(0)).center();calls=[]
    def move():
        point=QPointF(start+QPoint(0,25))
        event=QMouseEvent(QEvent.MouseMove,point,point,Qt.NoButton,Qt.LeftButton,Qt.NoModifier)
        APP.sendEvent(gallery.viewport(),event)
    def execute(drag,*args):
        calls.append(drag.source()._drag_snapshot)
        return Qt.IgnoreAction  # Escape/outside: no drop and no save.
    monkeypatch.setattr(QDrag,'exec',execute)
    QTest.mousePress(gallery.viewport(),Qt.LeftButton,pos=start);move()
    QTest.mouseRelease(gallery.viewport(),Qt.LeftButton,pos=start)
    assert not calls
    QTest.mousePress(gallery.viewport(),Qt.LeftButton,pos=start)
    QTest.qWait(gallery.HOLD_MS+50);assert gallery._armed
    move();QTest.mouseRelease(gallery.viewport(),Qt.LeftButton,pos=start)
    assert len(calls)==1
    assert calls[0][1]==tuple(gallery.slot_ids())
    assert gallery._drag_snapshot is None and not gallery._armed and not gallery._hold.isActive()
    assert host.future is None


def test_noop_and_external_drop_do_not_save(workspace):
    _,host,ui,*_=workspace;gallery=gallery_of(ui);revision=ui.detail['draft']['revision']
    assert drop_at(gallery,0,1).accepted
    event=Drop(gallery,QPoint(4,4),source=object());gallery.dropEvent(event)
    assert not event.accepted and host.future is None and ui.detail['draft']['revision']==revision


@pytest.mark.parametrize('lock',['fill','processing','busy','stale_revision','stale_task'])
def test_locked_or_stale_reorder_cannot_write(workspace,lock):
    _,host,ui,*_=workspace;gallery=gallery_of(ui);ids=gallery.slot_ids();context=gallery.context
    if lock=='fill':ui.copy.fill_locked_key=ui.copy.key
    elif lock=='processing':ui.processing.future=SimpleNamespace()
    elif lock=='busy':host.future=SimpleNamespace()
    elif lock=='stale_revision':context=(*context[:2],context[2]-1)
    else:context=(context[0],'different-task',context[2])
    try:
        ui.reorder_images(context,list(reversed(ids)),ids[1])
        assert gallery.slot_ids()==ids
        if lock=='busy':assert isinstance(host.future,SimpleNamespace)
        else:assert host.future is None
    finally:
        ui.copy.fill_locked_key=None;ui.processing.future=None
        if lock=='busy':host.future=None


def test_failed_save_leaves_view_and_database_order(workspace,monkeypatch):
    _,host,ui,track,keys,_=workspace;gallery=gallery_of(ui);ids=gallery.slot_ids()
    def fail(*args):raise RuntimeError('synthetic save failure')
    monkeypatch.setattr(type(ui.service),'reorder',fail)
    assert drop_at(gallery,1,0).accepted;settle(host)
    assert gallery_of(ui).slot_ids()==ids
    assert [s['id'] for s in ui.service.detail(track,keys[0])['slots'] if s['active']]==ids
    assert 'synthetic save failure' in ui.saved.text()


def test_compact_toolbar_at_small_and_large_sizes(workspace):
    window,_,ui,*_=workspace;panel=ui.content_flow.panel
    for width in (1180,1920):
        window.showNormal();window.resize(width,860);APP.processEvents()
        tools=panel.image_more.parentWidget()
        buttons={b.text():b for b in tools.findChildren(QPushButton)}
        ordered=[buttons[t] for t in ('放大对比','随机图片','查看来源','图片管理')]
        positions=[b.mapTo(tools,QPoint(0,0)) for b in ordered]
        assert all(tools.rect().contains(b.mapTo(tools,b.rect().bottomRight())) for b in ordered)
        viewport=panel.stage_scroll.viewport()
        assert ordered[-1].mapTo(viewport,ordered[-1].rect().bottomRight()).x()<viewport.width()
        assert positions==sorted(positions,key=lambda p:p.x())
        assert len({p.y() for p in positions})==1
        assert all(button.width() >= button.sizeHint().width() for button in ordered)
        gaps=[positions[i+1].x()-positions[i].x()-ordered[i].width() for i in range(len(ordered)-1)]
        assert min(gaps)>=10 and max(gaps)-min(gaps)<=2


def test_edge_scroll_indicator_and_stale_drop():
    gallery=ThumbnailOrderList();gallery.resize(164,250);gallery.context=('track','task',1)
    try:
        for i in range(12):
            item=QListWidgetItem(str(i));item.setData(Qt.UserRole+1,str(i));item.setSizeHint(QSize(140,120));gallery.addItem(item)
        gallery.show();APP.processEvents()
        gallery._drag_snapshot=(gallery.context,tuple(gallery.slot_ids()),'0')
        event=Drop(gallery,QPoint(40,gallery.viewport().height()-5))
        gallery.dragMoveEvent(event);assert event.accepted
        QTest.qWait(180)
        assert gallery.verticalScrollBar().value()>0 and gallery._insertion is not None
        gallery.grab()  # Also exercises the visible insertion line.
        gallery.context=('track','task',2)
        gallery.dropEvent(event)
        assert not event.accepted and not gallery._scroll.isActive() and gallery._insertion is None
    finally:gallery.close()


def test_poll_cancels_drag_before_replacing_source_widget(workspace,monkeypatch):
    _,host,ui,*_=workspace;panel=ui.skill_workspace;gallery=gallery_of(ui);calls=[]
    gallery._drag_snapshot=(gallery.context,tuple(gallery.slot_ids()),gallery.slot_ids()[0])
    monkeypatch.setattr(QDrag,'cancel',lambda:calls.append('cancel'))
    panel.signature=None;panel.render()
    assert calls==['cancel'] and gallery_of(ui) is gallery
    gallery._drag_snapshot=None;QTest.qWait(80)
    assert gallery_of(ui) is not gallery and host.future is None
