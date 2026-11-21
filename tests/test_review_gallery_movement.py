from image_menu_helpers import menu_action
"""Synthetic Qt regression for the final preview's free-floating thumbnails."""
import pytest
from PySide6.QtCore import QPoint, QPointF, QEvent, Qt
from PySide6.QtGui import QMouseEvent, QFont, QFontDatabase
from PySide6.QtTest import QTest

from test_production_ui import APP, settle
from test_six_feedback_ui import workspace
from content_fixtures import live_ready, reviewed
from xhs_assistant.note_android_live import NoteAndroidLive


@pytest.fixture
def preview_workspace(workspace, monkeypatch):
    # This regression concerns Qt layout/save behavior, not the cleanup engine.
    ui = workspace[2]
    QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    APP.setFont(QFont('Microsoft YaHei', 10))
    original_state = type(ui.content_flow.service).state
    reviewed(ui.host.service,workspace[3],ui.copy.key)
    ui.update_media_record(ui.service.detail(workspace[3], ui.copy.key))
    original_require=type(ui.content_flow.service).require_reviewed
    monkeypatch.setattr(type(ui.content_flow.service),'require_reviewed',lambda self,t,k,clean=False:original_require(self,t,k,clean=False))
    monkeypatch.setattr(type(ui.content_flow.service), 'state',
                        lambda self, *args: {**original_state(self, *args), 'clean': True})
    monkeypatch.setattr(type(ui.content_flow.service), 'require_clean', lambda *args: None)
    live_ready(ui.host.service, workspace[3], ui.copy.key)
    ui.content_flow.switch(3); APP.processEvents()
    assert ui.content_flow.index == 3
    return workspace


@pytest.mark.parametrize('offset', [QPoint(110, 0), QPoint(0, 28)])
def test_preview_drag_cannot_scatter_thumbnails(preview_workspace, offset):
    _, host, ui, track, keys, _ = preview_workspace
    preview = ui.content_flow.review_preview
    gallery = preview.gallery
    assert gallery.movement() == gallery.Movement.Static
    assert gallery.dragDropMode() == gallery.DragDropMode.NoDragDrop
    before = [gallery.visualItemRect(gallery.item(i)) for i in range(gallery.count())]
    revision = ui.detail['draft']['revision']
    start = before[0].center(); end = start + offset
    QTest.mousePress(gallery.viewport(), Qt.LeftButton, pos=start)
    QTest.qWait(400)
    for step in range(1, 6):
        point = QPointF(start + offset * step / 5)
        event = QMouseEvent(QEvent.MouseMove, point, point,
                            Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        APP.sendEvent(gallery.viewport(), event)
    QTest.mouseRelease(gallery.viewport(), Qt.LeftButton, pos=end)
    APP.processEvents()
    assert [gallery.visualItemRect(gallery.item(i)) for i in range(gallery.count())] == before
    assert ui.service.detail(track, keys[0])['draft']['revision'] == revision
    assert host.future is None


def test_preview_buttons_save_order_and_keep_selected_image(preview_workspace, tmp_path):
    window, host, ui, track, keys, _ = preview_workspace
    flow = ui.content_flow
    preview = flow.review_preview
    live = NoteAndroidLive(host.service, keys[0])
    before = live.saved_batch()['files']
    original = [s['id'] for s in preview.slots]
    preview.gallery.setCurrentRow(1)
    menu_action(preview.image_menu,'cover').trigger(); settle(host)
    assert flow.index == 3 and flow.state['copy'] and flow.state['images']
    assert live.saved_batch()['files'] == {'01_MP.jpg': before['02_MP.jpg'], '02_MP.jpg': before['01_MP.jpg']}
    assert flow.current_live_files(verify=True)
    expected = [original[1], original[0]]
    assert [s['id'] for s in preview.slots] == expected
    assert preview.gallery.currentRow() == 0
    assert preview.gallery.item(0).text() == '封面'
    assert ui.selected_slot()['id'] == original[0]
    assert [s['id'] for s in ui.service.detail(track, keys[0])['slots'] if s['active']] == expected
    ui.reload(keys[0]); settle(host)
    ui.content_flow.switch(3); APP.processEvents()
    assert [s['id'] for s in preview.slots] == expected
    preview.gallery.setCurrentRow(0)
    menu_action(preview.image_menu,'next').trigger(); settle(host)
    assert flow.index == 3 and live.saved_batch()['files'] == before
    assert [s['id'] for s in preview.slots] == original
    assert preview.gallery.currentRow() == 1
    for width in (1180, 1920):
        window.showNormal(); window.resize(width, 960); APP.processEvents()
        ui.content_flow.review_page.ensureWidgetVisible(preview.gallery); APP.processEvents()
        rects = [preview.gallery.visualItemRect(preview.gallery.item(i)) for i in range(2)]
        assert rects[0].top() == rects[1].top()
        path = tmp_path / f'preview-{width}.png'
        assert window.grab().save(str(path))
        print(path)
