"""Effective VL configuration; old pinyin settings are not read."""
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QComboBox, QPushButton
from .vl_publication import TYPING_SPEEDS, load_config
from .storage import write_json


class InputTimingWidget(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        form = QFormLayout(self)
        self.speed = QComboBox()
        self.speed.addItems(TYPING_SPEEDS)
        form.addRow('窗口模拟打字速度（字/分钟）', self.speed)
        self.after = QComboBox()
        self.after.addItems(['最小化','保持'])
        form.addRow('发布完成后的窗口', self.after)
        self.save = QPushButton('保存发布设置')
        self.save.clicked.connect(self.persist)
        form.addRow(self.save)
        self.status = QLabel('字速传入 VL 核心；逐字输入和粘贴由原核心决定。填写时可能覆盖剪贴板。')
        self.status.setWordWrap(True)
        form.addRow(self.status)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            config = load_config(self.host.service.root)
            self.speed.setCurrentText(config['typing_speed'])
            self.after.setCurrentText(config['after_action'])
        except Exception as exc:self.status.setText(str(exc))

    def persist(self):
        try:
            write_json(self.host.service.root/'vl-publish-settings.json',
                       dict(typing_speed=self.speed.currentText(),after_action=self.after.currentText()))
            self.status.setText('已保存，将用于下一次开始的发布执行。')
        except Exception:self.status.setText('保存失败，请检查资料目录权限。')
