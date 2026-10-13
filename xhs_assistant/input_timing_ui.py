"""Publication options; no webpage controls or old engine preferences."""
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QCheckBox, QPushButton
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
            from . import manual_notes
            if manual_notes.ENABLED:
                self.bind_product.setChecked(False)
                self.bind_product.setEnabled(False)
            self.status.setText('已载入发布设置。')
        except Exception as exc:
            self.status.setText(str(exc))

    def persist(self):
        try:
            save_config(self.host.service.root, {'bind_product': self.bind_product.isChecked()})
            self.status.setText('已保存：' + ('发布时绑定商品。' if self.bind_product.isChecked() else '发布时不绑定商品。') + '已保存计划不变。')
        except Exception:
            self.status.setText('保存失败，请检查资料目录权限；原设置未确认更改。')
