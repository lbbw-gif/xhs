"""Publish workspace: real local task data, explicit account connection and execution results."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit


class PublishWorkspace(QWidget):
    def __init__(self, production):
        super().__init__(); self.production = production; self.loaded_root = production.host.service.root
        layout = QVBoxLayout(self);layout.setContentsMargins(20,20,20,20);layout.setSpacing(16)
        hint = QLabel()
        hint.setTextFormat(Qt.PlainText);hint.setWordWrap(True);layout.addWidget(hint);self.hint=hint
        self.task = QLabel();self.task.setTextFormat(Qt.PlainText);self.task.setWordWrap(True);layout.addWidget(self.task)
        row=QHBoxLayout();layout.addLayout(row)
        back=QPushButton('返回任务编排');back.clicked.connect(lambda:production.host.navigate('任务编排'))
        row.addWidget(back)
        self.resolve_button=QPushButton('待核实记录');self.resolve_button.clicked.connect(self.resolve_records);row.addWidget(self.resolve_button);row.addStretch()
        panel=production.browser;panel.setParent(self);layout.addWidget(panel);panel.show()
        self.result_title = QLabel('发布结果');self.result_title.setWordWrap(True);layout.addWidget(self.result_title)
        self.preview = QPlainTextEdit();self.preview.setReadOnly(True)
        self.preview.setPlaceholderText('此处显示执行结果；历史对应关系在“发布记录”中查询。')
        layout.addWidget(self.preview,1)
        self.refresh()

    def resolve_records(self):
        p=self.production
        if p.browser.running or p.host.future is not None or not p.flush_copy():return
        track=p.host.current_track()
        if not track:return
        from .publication_resolution_ui import ResolutionDialog
        ResolutionDialog(self,p.host.service,track).exec()
        key=p.detail['draft']['id'] if p.detail else None
        p.reload(key);self.refresh()
        if hasattr(p.host,'publication_history'):p.host.publication_history.refresh()

    def showEvent(self, event):
        self.refresh();super().showEvent(event)

    def refresh(self):
        p=self.production;panel=p.browser
        if self.loaded_root != p.host.service.root and not panel.running:
            self.loaded_root = p.host.service.root
            panel.active_key = panel.last_key = panel.current_adapter = panel.bound_account = None
            panel.last_preview = ''
            panel.status.setText('已切换资料目录，请选择任务并重新连接赛道窗口。')
        panel.sync_binding()
        self.resolve_button.setEnabled(not panel.running and p.host.future is None and bool(p.host.current_track()))
        real=panel.real_mode
        account = panel.bound_account
        account_text = ('当前发布窗口：' + str(account['sequence']) + ' 号窗口') if account else '尚未连接窗口，请先到窗口连接页连接赛道绑定窗口。'
        from .caopanshou_core import STATUS_TEXT
        self.hint.setText(STATUS_TEXT if real else '本地模拟发布 · 只验证助手任务协议，不代表操盘手网页已复刻。')
        if panel.running:
            self.task.setText(f'正在执行：{panel.active_key or "窗口连接"}\n切换页面不会重启流程；可在底部随时停止。')
        elif p.detail:
            key=p.detail['draft']['id']
            copy=p.copy.editors['title'].toPlainText()
            product=p.detail.get('product',{})
            self.task.setText(f'当前笔记：{copy}\n商品：{product.get("name", "")} · 商品 ID：{product.get("external_id", "")}\n任务：{key}\n开始前检查成稿确认、本次清单、图片和所选窗口。')
            from .publication_settings import freeze_options
            try:
                binding = freeze_options(p.host.service.root, {})['bind_product']
                self.task.setText(self.task.text() + ('\n发布选项：绑定商品' if binding else '\n发布选项：不绑定商品'))
            except ValueError:
                self.task.setText(self.task.text() + '\n发布设置无效，请重新保存。')
            from . import manual_notes
            if manual_notes.ENABLED:self.task.setText(f'当前笔记：{copy}\n发布方式：普通图文，不挂商品\n开始前检查成稿确认、本次清单、图片和所选窗口。')
        else:self.task.setText('尚未选择任务，请先返回任务编排。')
        plan=getattr(p.host,'plan_workspace',None)
        idle=not (plan and plan.runner.running)
        panel.start.setEnabled(not panel.running and bool(p.detail) and p.host.future is None
                               and idle and (not real or bool(account)))
        panel.fill_test.setEnabled(panel.start.isEnabled())
        if real:
            panel.start.setToolTip('填写、点击发布并保存结果。')
            panel.fill_test.setToolTip('填写当前成稿，停在发布前。')
        self.result_title.setText(('发布结果' if real else '模拟结果') + (f' · 任务 {panel.last_key}' if panel.last_key else ''))
        if self.preview.toPlainText() != panel.last_preview:self.preview.setPlainText(panel.last_preview)
        if hasattr(p.host,'publication_history'):p.host.publication_history.ensure_context()
