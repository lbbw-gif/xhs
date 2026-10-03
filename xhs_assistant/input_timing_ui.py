from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox, QPushButton
from . import input_timing


class InputTimingWidget(QWidget):
    def __init__(self, host):
        super().__init__();self.host=host;self.context=None
        box=QVBoxLayout(self);box.setContentsMargins(0,16,0,0)
        row=QHBoxLayout();box.addLayout(row)
        row.addWidget(QLabel('文字输入速度'))
        self.minimum=QSpinBox();self.maximum=QSpinBox()
        for text,control,value in zip(('最低','最高'),(self.minimum,self.maximum),input_timing.DEFAULT_RANGE):
            label=QLabel(text);label.setBuddy(control);row.addWidget(label)
            control.setRange(1,3000);control.setSuffix(' 字/分钟');control.setKeyboardTracking(False)
            control.setValue(value);control.setAccessibleName(text+'输入速度，字每分钟');row.addWidget(control)
        row.addStretch()
        hint=QLabel('每篇笔记在范围内随机一次，标题、正文和话题使用同一速度；不同篇可能抽到相同值。\n修改后自动保存，下次开始发布时使用。按可见字符计数，页面响应和核对可能使实际速度更慢。')
        hint.setWordWrap(True);box.addWidget(hint)
        self.status=QLabel();self.status.setWordWrap(True);box.addWidget(self.status)
        self.retry=QPushButton('重试保存');self.retry.hide();box.addWidget(self.retry)
        self.minimum.valueChanged.connect(self.save);self.maximum.valueChanged.connect(self.save);self.retry.clicked.connect(self.save)

    def showEvent(self,event):
        super().showEvent(event)
        context=str(self.host.service.root)
        if self.context==context and self.retry.isVisible():return
        self.context=context
        try:
            value=input_timing.load(self.host.service)
            with QSignalBlocker(self.minimum),QSignalBlocker(self.maximum):
                self.minimum.setValue(value[0]);self.maximum.setValue(value[1])
            self.status.setText('自动保存 · 当前资料目录内所有商品和窗口共用。');self.retry.hide()
        except Exception as exc:
            self.status.setText('读取失败：'+str(exc));self.retry.show()

    def save(self,*_):
        try:input_timing.save(self.host.service,(self.minimum.value(),self.maximum.value()))
        except Exception as exc:
            self.status.setText('保存失败，尚未生效：'+str(exc));self.retry.show();return
        self.status.setText(f'已保存：{self.minimum.value()}～{self.maximum.value()} 字/分钟 · 每篇独立随机。');self.retry.hide()
