"""Publication options; no webpage controls or old engine preferences."""
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QCheckBox, QPushButton, QComboBox
from .publication_settings import load_config, save_config
from .caopanshou_core import STATUS_TEXT


class InputTimingWidget(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        form = QFormLayout(self)
        self.bind_product = QCheckBox('发布时绑定商品')
        self.bind_product.setChecked(True)
        self.bind_product.setAccessibleName('发布时绑定商品')
        self.bind_product.setToolTip('勾选时使用成稿关联的商品 ID；取消后保留商品资料，但不传给发布核心。')
        form.addRow(self.bind_product)
        hint = QLabel('保存后用于新开始的单篇和新预览的计划。已保存计划保持原选择；需要修改时请重新预览保存。')
        hint.setWordWrap(True)
        form.addRow(hint)
        self.window_action = QComboBox()
        self.window_action.addItem('最小化窗口', 'minimize')
        self.window_action.addItem('保持窗口原样', 'keep')
        self.window_action.setCurrentIndex(1)
        self.window_action.setAccessibleName('发布完成后窗口处理')
        form.addRow('发布完成后：', self.window_action)
        window_hint = QLabel('从下次开始执行生效。单篇成功或该窗口本批全部成功后处理；失败、待核实和仅填写保留现场。两种方式都会释放本次自动化连接，不关闭浏览器。')
        window_hint.setWordWrap(True)
        form.addRow(window_hint)
        interval_hint = QLabel('同窗间隔跨计划、单篇和重启生效。单篇沿用当前赛道在发布计划中保存的间隔；未设置时为 0 分钟。已有等待时间不会因新计划或修改设置而缩短。')
        interval_hint.setWordWrap(True)
        form.addRow(interval_hint)
        self.save = QPushButton('保存发布设置')
        self.save.clicked.connect(self.persist)
        form.addRow(self.save)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        form.addRow(self.status)
        self.readiness = QLabel(STATUS_TEXT)
        self.readiness.setWordWrap(True)
        form.addRow(self.readiness)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            config = load_config(self.host.service.root)
            self.bind_product.setChecked(config['bind_product'])
            self.window_action.setCurrentIndex(self.window_action.findData(config['after_publish_window']))
            from . import manual_notes
            if manual_notes.ENABLED:
                self.bind_product.setChecked(False)
                self.bind_product.setEnabled(False)
            self.status.setText('已载入发布设置。')
        except Exception as exc:
            self.status.setText(str(exc))

    def persist(self):
        try:
            save_config(self.host.service.root, {'bind_product': self.bind_product.isChecked(),
                                                'after_publish_window': self.window_action.currentData()})
            self.status.setText('已保存：' + ('发布时绑定商品。' if self.bind_product.isChecked() else '发布时不绑定商品。')
                                + '完成后' + self.window_action.currentText() + '，下次执行生效。已保存计划的商品选择不变。')
        except Exception:
            self.status.setText('保存失败，请检查资料目录权限；原设置未确认更改。')
