from queue import Queue
from sqlite3 import OperationalError

from PySide6.QtWidgets import QDialog

from test_production_ui import APP
from xhs_assistant import capture_location_ui as ui
from xhs_assistant.photo_location import PhotoLocation


def test_picker_reopens_with_new_key_and_reports_database_failure(monkeypatch):
    config = {'web_key': 'old'}
    pickers = []
    saves = []

    class Picker:
        def __init__(self, keys, anchor):
            self.url = 'http://127.0.0.1/'
            self.key = keys['web_key']
            self.result = Queue()
            self.closed = False
            pickers.append(self)

        def close(self):
            self.closed = True

    def change_key(dialog):
        config['web_key'] = 'new'
        return QDialog.Accepted

    def save(location):
        saves.append(location)
        if len(saves) == 1:
            raise OperationalError('模拟写入失败')

    monkeypatch.setattr(ui, 'MapPicker', Picker)
    monkeypatch.setattr(ui, 'read_config', lambda: config.copy())
    monkeypatch.setattr(ui.MapSettings, 'exec', change_key)
    monkeypatch.setattr(ui.QDesktopServices, 'openUrl', lambda _: True)
    dialog = ui.LocationDialog(None, None, save)
    dialog.show()
    dialog.open_picker()
    dialog.open_settings()
    assert pickers[0].closed and not dialog.timer.isActive()
    dialog.open_picker()
    assert [picker.key for picker in pickers] == ['old', 'new']

    location = PhotoLocation(120, 30, '测试位置')
    pickers[-1].result.put_nowait(location)
    dialog.check_selection()
    assert dialog.isVisible() and '模拟写入失败' in dialog.status.text()
    assert pickers[-1].closed

    dialog.open_picker()
    pickers[-1].result.put_nowait(location)
    dialog.check_selection()
    assert saves == [location, location]
    assert dialog.result() == QDialog.Accepted and pickers[-1].closed
    APP.processEvents()
