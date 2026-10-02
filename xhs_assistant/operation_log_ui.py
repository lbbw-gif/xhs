from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QPlainTextEdit,
    QSplitter, QFileDialog, QApplication, QAbstractItemView)

from .operation_log import OperationLog, format_rows, stage_name, safe_text


class OperationLogWidget(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host=host; self.future=None; self.rows=[]; self.pending=False; self.generation=0
        self.loaded_root=None
        layout=QVBoxLayout(self)
        hint=QLabel('统一查看操作历史；各操作区仍保留当前状态。历史状态为升级前保存的最后结果。')
        hint.setWordWrap(True); layout.addWidget(hint)
        filters=QHBoxLayout();layout.addLayout(filters)
        self.source=QComboBox();self.source.addItem('全部操作','')
        for name in ('发布','浏览器填写','AI 文案','图片处理','文案保存','图文制作','任务清单','资料管理','系统'):
            self.source.addItem(name,name)
        self.level=QComboBox();self.level.addItem('全部级别','')
        for name in ('信息','提醒','错误'):self.level.addItem(name,name)
        self.task=QLineEdit();self.task.setPlaceholderText('任务完整 ID（留空查看全部）');self.task.setClearButtonEnabled(True)
        filters.addWidget(self.source);filters.addWidget(self.level);filters.addWidget(self.task,1)
        current=QPushButton('当前任务');current.clicked.connect(self.current_task);filters.addWidget(current)
        split=QSplitter(Qt.Vertical);layout.addWidget(split,1)
        self.table=QTableWidget(0,6);self.table.setHorizontalHeaderLabels(['时间','级别','操作','任务','阶段','说明'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setWordWrap(False);self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i,width in enumerate((150,55,95,170,145,200)):self.table.setColumnWidth(i,width)
        split.addWidget(self.table)
        self.detail=QPlainTextEdit();self.detail.setReadOnly(True);self.detail.setPlaceholderText('选择一条记录查看详情')
        split.addWidget(self.detail);split.setSizes([430,110])
        actions=QHBoxLayout();layout.addLayout(actions)
        self.more=QPushButton('加载更早记录');self.more.clicked.connect(lambda:self.refresh(more=True));actions.addWidget(self.more)
        refresh=QPushButton('刷新');refresh.clicked.connect(lambda:self.refresh());actions.addWidget(refresh)
        copy=QPushButton('复制选中记录');copy.clicked.connect(self.copy_selected);actions.addWidget(copy)
        export=QPushButton('导出已加载记录');export.clicked.connect(self.export);actions.addWidget(export);actions.addStretch()
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.source.currentIndexChanged.connect(self.changed);self.level.currentIndexChanged.connect(self.changed)
        self.debounce=QTimer(self);self.debounce.setSingleShot(True);self.debounce.setInterval(300)
        self.task.textChanged.connect(lambda:self.debounce.start());self.debounce.timeout.connect(self.changed)
        self.timer=QTimer(self);self.timer.setInterval(250);self.timer.timeout.connect(self.poll);self.timer.start()
        self.auto=QTimer(self);self.auto.setInterval(2000);self.auto.timeout.connect(self.auto_refresh);self.auto.start()

    def showEvent(self,event):
        super().showEvent(event);self.refresh()

    def changed(self,*_):
        self.generation+=1;self.rows=[];self.table.setRowCount(0);self.detail.clear();self.refresh()

    def current_task(self):
        detail=self.host.production.detail
        if not detail:self.status.setText('请先在制作页选择任务。');return
        self.task.setText(detail['draft']['id']);self.changed()

    def auto_refresh(self):
        if self.isVisible() and len(self.rows)<=300:self.refresh()

    def refresh(self, more=False):
        if self.future is not None:self.pending=True;return
        runtime=self.host.runtime
        if runtime.db is None:return
        root=str(runtime.root)
        if self.loaded_root!=root:
            self.loaded_root=root;self.generation+=1;self.rows=[];self.task.clear()
            self.table.setRowCount(0);self.detail.clear()
        self.request=(self.generation,root,more)
        self.future=OperationLog(runtime.db).read(self.task.text().strip(),self.level.currentData(),
            self.source.currentData(),before=self.rows[-1]['id'] if more and self.rows else None)

    def poll(self):
        if self.future is None or not self.future.done():return
        future=self.future;self.future=None;generation,root,more=self.request
        try:
            rows=future.result()
            if generation==self.generation and root==str(self.host.runtime.root):
                new=self.rows+rows if more else rows
                if new!=self.rows:self.rows=new;self.render()
                self.more.setEnabled(len(rows)==300)
                self.status.setText(f'已加载 {len(self.rows)} 条 · 新记录在前；导出范围为当前已加载记录。')
        except Exception:
            self.status.setText('日志读取失败，请稍后刷新；操作区的当前状态仍可查看。')
        if self.pending:self.pending=False;self.refresh()

    def render(self):
        selected=self.table.currentRow()
        selected_id=self.table.item(selected,0).data(Qt.UserRole) if selected>=0 and self.table.item(selected,0) else None
        self.table.setRowCount(len(self.rows));restore=-1
        for i,row in enumerate(self.rows):
            try:stamp=datetime.fromisoformat(row['created'].replace('Z','+00:00')).astimezone().strftime('%m-%d %H:%M:%S')
            except ValueError:stamp=row['created']
            task=(row['title'] or row['task_id'][:8]) if row['task_id'] else '—'
            for col,value in enumerate((stamp,row['level'],row['source'],task,stage_name(row['stage']),safe_text(row['message']))):
                item=QTableWidgetItem(value);item.setToolTip(value if col!=3 else row['task_id']+'\n'+safe_text(row['title']))
                item.setData(Qt.UserRole,row['id']);self.table.setItem(i,col,item)
            if row['id']==selected_id:restore=i
        if restore>=0:self.table.selectRow(restore)
        self.show_detail()

    def show_detail(self):
        i=self.table.currentRow()
        self.detail.setPlainText(format_rows([self.rows[i]]) if 0<=i<len(self.rows) else '')

    def copy_selected(self):
        indexes=sorted({i.row() for i in self.table.selectedIndexes()})
        if not indexes:self.status.setText('请先选中需要复制的记录。');return
        QApplication.clipboard().setText(format_rows([self.rows[i] for i in indexes]))
        self.status.setText(f'已复制 {len(indexes)} 条记录。')

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,'导出当前已加载记录','操作日志.txt','文本文件 (*.txt)')
        if not path:return
        try:
            Path(path).write_text(format_rows(self.rows),encoding='utf-8')
            self.status.setText(f'已导出 {len(self.rows)} 条记录。')
        except OSError:self.status.setText('导出失败，请选择可写入的位置。')

    def shutdown(self):
        self.timer.stop();self.auto.stop();self.debounce.stop()
