"""Publication options; no webpage controls or old engine preferences."""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QCheckBox, QPushButton, QComboBox
from .publication_settings import load_config, save_config
from .caopanshou_core import STATUS_TEXT


class InputTimingWidget(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.loaded_root = host.service.root
        self.pending = False
        form = QFormLayout(self)
        self.bind_product = QCheckBox('发布时绑定商品')
        self.bind_product.setChecked(True)
        self.bind_product.setAccessibleName('发布时绑定商品')
        self.bind_product.setToolTip('勾选时使用成稿关联的商品 ID；取消后保留商品资料，但不传给发布核心。')
        form.addRow(self.bind_product)
        hint = QLabel('修改后自动保存，用于新开始的单篇和新预览的计划。已保存计划保持原选择；需要修改时请重新预览保存。')
        hint.setWordWrap(True)
        form.addRow(hint)
        visibility_hint = QLabel('执行前会先恢复最小化并将指定窗口显示到前台，主要操作步骤前也会检查；未能显示到前台时，本篇停止并提示，不继续后台填写。')
        visibility_hint.setWordWrap(True)
        form.addRow(visibility_hint)
        self.browser_layout = QComboBox()
        self.browser_layout.addItem('自动平铺', 'tile')
        self.browser_layout.addItem('保持当前位置', 'keep')
        self.browser_layout.setAccessibleName('浏览器排列')
        form.addRow('浏览器排列：', self.browser_layout)
        layout_hint = QLabel('修改后自动保存，下次开始或继续执行时生效。自动平铺按本批窗口数分格：两窗左右排列，三至四窗四宫格；每个窗口轮到执行时调整，批内位置固定。保持当前位置只保留大小和位置，执行前仍会恢复并显示窗口。')
        layout_hint.setWordWrap(True)
        form.addRow(layout_hint)
        self.window_action = QComboBox()
        self.window_action.addItem('最小化窗口', 'minimize')
        self.window_action.addItem('保持窗口原样', 'keep')
        self.window_action.setCurrentIndex(1)
        self.window_action.setAccessibleName('发布完成后窗口处理')
        form.addRow('发布完成后：', self.window_action)
        window_hint = QLabel('从下次开始执行生效。单篇成功或该窗口本批全部成功后处理；失败、待核实和仅填写保留现场。两种方式都会释放本次自动化连接，不关闭浏览器。')
        window_hint.setWordWrap(True)
        form.addRow(window_hint)
        interval_hint = QLabel('同窗间隔只用于同一批计划中、同一个窗口的前后两篇，从前一篇执行结束后计时。手动开始新一批时，各窗口首篇无需等待上一批；单篇手动发布不受批次间隔限制。同一批暂停或重启后继续，保留该批尚未结束的间隔。')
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
        self.bind_product.toggled.connect(self.persist)
        self.window_action.currentIndexChanged.connect(self.persist)
        self.browser_layout.currentIndexChanged.connect(self.persist)

    def showEvent(self, event):
        super().showEvent(event)
        root = self.host.service.root
        if self.loaded_root == root and self.pending:
            return  # Keep the user's unsaved choice and error visible for retry.
        self.loaded_root = root
        self.pending = False
        try:
            config = load_config(root)
            from . import manual_notes
            # Loading a page must never write defaults or another directory's settings.
            with QSignalBlocker(self.bind_product), QSignalBlocker(self.window_action), QSignalBlocker(self.browser_layout):
                self.bind_product.setChecked(False if manual_notes.ENABLED else config['bind_product'])
                self.bind_product.setEnabled(not manual_notes.ENABLED)
                self.window_action.setCurrentIndex(self.window_action.findData(config['after_publish_window']))
                self.browser_layout.setCurrentIndex(self.browser_layout.findData(config['browser_layout']))
            self.status.setText('已载入发布设置，修改后自动保存。')
        except Exception as exc:
            self.status.setText(str(exc))

    def persist(self, *_):
        if self.loaded_root != self.host.service.root:
            self.status.setText('资料目录已变化，请重新进入通用设置后再修改。')
            return
        self.pending = True
        try:
            save_config(self.host.service.root, {'bind_product': self.bind_product.isChecked(),
                                                'after_publish_window': self.window_action.currentData(),
                                                'browser_layout': self.browser_layout.currentData()})
            self.pending = False
            self.status.setText('已保存：' + ('发布时绑定商品。' if self.bind_product.isChecked() else '发布时不绑定商品。')
                                + '浏览器' + self.browser_layout.currentText() + '；完成后' + self.window_action.currentText() + '，下次执行生效。已保存计划的商品选择不变。')
        except Exception:
            self.status.setText('保存失败，当前选择尚未生效；已保留选择，请检查资料目录权限后点击“保存发布设置”重试。')
