"""Local feedback: persistent errors, brief successes, no empty reserved row."""
from PySide6.QtCore import QTimer, Qt,Signal
from PySide6.QtWidgets import QLabel


class StatusHint(QLabel):
    textChanged=Signal(str)
    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self.expiry=QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.clear)
        self.setTextFormat(Qt.PlainText)
        self.setText(text)

    def setText(self, text):
        self.expiry.stop()
        super().setText(text)
        self.setVisible(bool(text))
        self.textChanged.emit(text)

    def clear(self):
        self.setText('')

    def success(self, text):
        self.setText(text)
        self.expiry.start(6000)
