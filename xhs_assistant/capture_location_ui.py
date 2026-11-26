"""Desktop status and local settings for the browser map picker."""
from queue import Empty
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .amap_picker import MapPicker
from .photo_location import config_path, read_config, save_config


class MapSettings(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('高德地图设置')
        layout = QFormLayout(self)
        self.fields = {}
        try:
            saved = read_config()
        except ValueError:
            saved = {}
        for key, label in (('js_key', 'Web 端 JS API Key'), ('js_secret', 'JS 安全密钥'), ('web_key', 'Web 服务 API Key')):
            field = QLineEdit(saved.get(key, ''))
            field.setEchoMode(QLineEdit.Password)
            layout.addRow(label, field)
            self.fields[key] = field
        feedback = QLabel(f'配置保存在本机。\n{config_path()}')
        feedback.setTextFormat(Qt.PlainText)
        feedback.setWordWrap(True)
        layout.addRow(feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addRow(buttons)

        def save():
            try:
                save_config({key: field.text().strip() for key, field in self.fields.items()})
            except (OSError, ValueError) as exc:
                feedback.setText(str(exc))
                return
            self.accept()

        buttons.accepted.connect(save)
        buttons.rejected.connect(self.reject)


class LocationDialog(QDialog):
    def __init__(self, parent, anchor, save_location):
        super().__init__(parent)
        self.setWindowTitle('设置照片位置')
        self.anchor = anchor
        self.save_location = save_location
        self.picker = None
        self.resize(410, 170)
        layout = QVBoxLayout(self)
        self.status = QLabel(anchor['address'] if anchor else '当前笔记未设置位置。')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.open_map = QPushButton('打开地图选点')
        self.open_map.clicked.connect(self.open_picker)
        buttons.addButton(self.open_map, QDialogButtonBox.ActionRole)
        settings = QPushButton('高德地图设置')
        settings.clicked.connect(self.open_settings)
        buttons.addButton(settings, QDialogButtonBox.ActionRole)
        if anchor:
            clear = QPushButton('清除位置')
            clear.clicked.connect(lambda: self.apply_location(None))
            buttons.addButton(clear, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QTimer(self, interval=150)
        self.timer.timeout.connect(self.check_selection)

    def open_settings(self):
        self.close_picker()
        self.open_map.setText('打开地图选点')
        if MapSettings(self).exec() == QDialog.Accepted:
            self.status.setText('高德配置已保存，请重新打开地图选点。')
        else:
            self.status.setText(self.anchor['address'] if self.anchor else '当前笔记未设置位置。')

    def open_picker(self):
        try:
            if self.picker is None:
                self.picker = MapPicker(read_config(), self.anchor)
                self.timer.start()
            if not QDesktopServices.openUrl(QUrl(self.picker.url)):
                raise ValueError('默认浏览器无法打开。')
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.open_map.setText('重新打开选点页')
        self.status.setText('在浏览器中选点并点击「使用此位置」。')

    def check_selection(self):
        try:
            location = self.picker.result.get_nowait()
        except Empty:
            return
        self.apply_location(location)

    def apply_location(self, location):
        try:
            self.save_location(location)
        except (DatabaseError, OSError, ValueError) as exc:
            self.close_picker()
            self.open_map.setText('打开地图选点')
            self.status.setText(f'保存位置失败：{exc}')
            return
        self.accept()

    def close_picker(self):
        self.timer.stop()
        if self.picker is not None:
            picker, self.picker = self.picker, None
            picker.close()

    def done(self, result):
        self.close_picker()
        super().done(result)
