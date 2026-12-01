from math import asin, cos, radians, sin, sqrt
from dataclasses import asdict
from queue import Queue
from sqlite3 import OperationalError

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QWidget

from test_production_ui import APP
from test_codex_formal import sample
from xhs_assistant import capture_location_ui as ui
from xhs_assistant import photo_location
from xhs_assistant.photo_location import PhotoLocation


def test_pin_live_anchor_replaces_legacy_null_and_retains_pinned_address(sample):
    _, library, track, draft = sample
    library.db.set('photo_location:' + draft, 'null')
    anchor = PhotoLocation(120.16, 30.26, '测试统一地址')
    photo_location.save_default_anchor(library, anchor)
    assert photo_location.pin_live_anchor(library, track, draft) == asdict(anchor)
    photo_location.save_default_anchor(library, PhotoLocation(121.0, 30.0, '之后更换的统一地址'))
    assert photo_location.note_anchor(library, draft) == asdict(anchor)
    assert photo_location.pin_live_anchor(library, track, draft) == asdict(anchor)


def test_live_pick_points_are_stable_per_image_and_within_200_metres(monkeypatch):
    anchor = dict(lng=120.16, lat=30.26, address='统一地址')
    points = []

    def resolve(lng, lat, key):
        points.append((lng, lat))
        return PhotoLocation(lng, lat, '附近地址')

    monkeypatch.setattr(photo_location, 'resolve_address', resolve)
    for index in [*range(64), 0]:
        photo_location.locate_image(anchor, 'test-note', {'id': str(index), 'adopted_version_id': 'test'}, 'offline')
    assert len(set(points)) == 64 and points[0] == points[-1]
    for lng, lat in points:
        d_lat, d_lng = radians(lat - anchor['lat']), radians(lng - anchor['lng'])
        arc = sqrt(sin(d_lat / 2) ** 2 + cos(radians(lat)) * cos(radians(anchor['lat'])) * sin(d_lng / 2) ** 2)
        assert 2 * 6371008.8 * asin(arc) <= 200


def test_picker_reopens_with_new_key_and_reports_database_failure(monkeypatch):
    config = {'web_key': 'old'}
    pickers = []
    views = []
    saves = []

    class Picker:
        def __init__(self, keys, anchor, *, suggested=False):
            self.url = 'http://127.0.0.1/'
            self.key = keys['web_key']
            self.anchor = anchor
            self.suggested = suggested
            self.result = Queue()
            self.closed = False
            pickers.append(self)

        def close(self):
            self.closed = True

    def change_key(settings):
        config['web_key'] = 'new'
        QTimer.singleShot(250, settings.accept)
        return QDialog.exec(settings)

    class MapView(QWidget):
        disposed = False

        def setUrl(self, url):
            self.url = url.toString()

        def stop(self):
            pass

        def deleteLater(self):
            self.disposed = True
            super().deleteLater()

    def create_view(parent, url, on_failure):
        view = MapView(parent)
        views.append(view)
        return view

    def save(location):
        saves.append(location)
        if len(saves) == 1:
            raise OperationalError('模拟写入失败')

    monkeypatch.setattr(ui, 'MapPicker', Picker)
    monkeypatch.setattr(ui, 'read_config', lambda: config.copy())
    monkeypatch.setattr(ui, 'create_map_view', create_view)
    previous = {'lng': 120, 'lat': 30, 'address': '测试位置'}
    dialog = ui.LocationDialog(None, None, save, previous=previous)
    dialog.show()
    assert views[0].isVisible() and views[0].url == pickers[0].url
    assert pickers[0].anchor == previous and pickers[0].suggested and not saves
    assert dialog.timer.isActive() and not dialog.open_map.isVisible()
    monkeypatch.setattr(ui.MapSettings, 'exec', lambda _: QDialog.Rejected)
    dialog.open_settings()
    assert dialog.map_view is views[0] and not pickers[0].closed and dialog.timer.isActive()
    monkeypatch.setattr(ui.MapSettings, 'exec', change_key)
    location = PhotoLocation(120, 30, '测试位置')
    pickers[0].result.put_nowait(location)
    dialog.open_settings()
    assert dialog.isVisible() and not saves
    assert pickers[0].closed and not views[0].isVisible()
    assert [picker.key for picker in pickers] == ['old', 'new']
    dialog.map_load_failed(views[0])
    assert views[1].isVisible() and dialog.timer.isActive()

    pickers[-1].result.put_nowait(location)
    dialog.check_selection()
    assert dialog.isVisible() and '模拟写入失败' in dialog.status.text()
    assert pickers[-1].closed and dialog.open_map.isVisible() and not dialog.timer.isActive()

    dialog.open_picker()
    pickers[-1].result.put_nowait(location)
    def cancel_settings(settings):
        QTimer.singleShot(250, settings.reject)
        return QDialog.exec(settings)

    monkeypatch.setattr(ui.MapSettings, 'exec', cancel_settings)
    dialog.open_settings()
    assert dialog.isVisible() and saves == [location] and dialog.timer.isActive()
    dialog.check_selection()
    assert saves == [location, location]
    assert dialog.result() == QDialog.Accepted and pickers[-1].closed
    assert views[0].disposed and not views[-1].disposed
    assert views[-1].parent() is dialog
    APP.processEvents()
