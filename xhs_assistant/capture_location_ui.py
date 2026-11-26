"""In-app map picker and local Amap settings."""
from queue import Empty
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .amap_picker import MapPicker
from .photo_location import config_path, read_config, save_config


def create_map_view(parent, url, load_failed):
    from PySide6.QtWebEngineCore import QWebEngineLoadingInfo
    from PySide6.QtWebEngineWidgets import QWebEngineView

    view = QWebEngineView(parent)
    view.setContextMenuPolicy(Qt.NoContextMenu)
    page = view.page()

    def restrict_navigation(request):
        if request.isMainFrame() and request.url() != url:
            request.reject()

    def report_load_failure(info):
        if info.url() == url and info.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
            load_failed(view)

    page.navigationRequested.connect(restrict_navigation)
    page.loadingChanged.connect(report_load_failure)
    view.renderProcessTerminated.connect(lambda *_: load_failed(view))
    return view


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
    def __init__(self, parent, anchor, save_location, *, previous=None):
        super().__init__(parent)
        self.setWindowTitle('设置照片位置')
        self.anchor = anchor
        self.previous = previous if anchor is None else None
        self.save_location = save_location
        self.picker = None
        self.map_view = None
        self.resize(820, 600)
        self.setMinimumSize(480, 420)
        self.layout_box = QVBoxLayout(self)
        self.status = QLabel('正在打开地图…')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        self.layout_box.addWidget(self.status, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.open_map = QPushButton('重试')
        self.open_map.clicked.connect(self.open_picker)
        buttons.addButton(self.open_map, QDialogButtonBox.ActionRole)
        self.open_map.hide()
        settings = QPushButton('高德地图设置')
        settings.clicked.connect(self.open_settings)
        buttons.addButton(settings, QDialogButtonBox.ActionRole)
        if anchor:
            clear = QPushButton('清除位置')
            clear.clicked.connect(lambda: self.apply_location(None))
            buttons.addButton(clear, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        self.layout_box.addWidget(buttons)
        self.timer = QTimer(self, interval=150)
        self.timer.timeout.connect(self.check_selection)

    def open_settings(self):
        self.timer.stop()
        accepted = MapSettings(self).exec() == QDialog.Accepted
        if not self.isVisible():
            return
        if accepted:
            self.open_picker()
        elif self.picker is not None:
            self.timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        if self.picker is None:
            self.open_picker()

    def open_picker(self):
        self.close_picker()
        self.status.setText('正在打开地图…')
        self.status.show()
        self.open_map.hide()
        try:
            self.picker = MapPicker(read_config(), self.anchor or self.previous, suggested=self.previous is not None)
            url = QUrl(self.picker.url)
            self.map_view = create_map_view(self, url, self.map_load_failed)
        except ImportError:
            self.show_error('当前程序缺少内置地图组件，请重新安装小红书助手。')
            return
        except (OSError, ValueError) as exc:
            self.show_error(str(exc))
            return
        self.layout_box.insertWidget(0, self.map_view, 1)
        self.status.hide()
        self.map_view.show()
        self.timer.start()
        self.map_view.setUrl(url)

    def map_load_failed(self, view):
        if view is self.map_view:
            self.show_error('内置地图加载失败，请重试。')

    def show_error(self, message):
        self.close_picker()
        if self.anchor:
            message += '\n已保存的位置：' + self.anchor['address']
        self.status.setText(message)
        self.status.show()
        self.open_map.show()

    def check_selection(self):
        if self.picker is None or not self.timer.isActive():
            return
        try:
            location = self.picker.result.get_nowait()
        except Empty:
            return
        self.apply_location(location)

    def apply_location(self, location):
        try:
            self.save_location(location)
        except (DatabaseError, OSError, ValueError) as exc:
            self.show_error(f'保存位置失败：{exc}')
            return
        self.accept()

    def close_picker(self, *, dispose_view=True):
        self.timer.stop()
        if self.map_view is not None:
            view, self.map_view = self.map_view, None
            self.layout_box.removeWidget(view)
            view.hide()
            view.stop()
            if dispose_view:
                view.deleteLater()
        if self.picker is not None:
            picker, self.picker = self.picker, None
            picker.close()

    def done(self, result):
        # The dialog owns the view. A second deferred delete can run after
        # the modal dialog has already destroyed its WebEngine child.
        self.close_picker(dispose_view=False)
        super().done(result)
