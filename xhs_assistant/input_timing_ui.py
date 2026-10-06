"""Read-only input method notice; legacy pacing settings are no longer used."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel


class InputTimingWidget(QWidget):
    def __init__(self, host):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 16, 0, 0)
        box.addWidget(QLabel('文字输入方式'))
        self.status = QLabel('标题与正文粘贴，话题按键输入。\n填写时会覆盖系统剪贴板中的内容。')
        self.status.setWordWrap(True)
        box.addWidget(self.status)
