"""Local-only searchable publication/product mapping table."""
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QComboBox,
    QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QPushButton,QPlainTextEdit,
    QFileDialog,QApplication,QSplitter)
from .publication_history import PublicationHistory


def display_time(value):
    try:return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError,TypeError):return value or '未记录'


class PublicationHistoryWidget(QWidget):
    def __init__(self,host):
        super().__init__();self.host=host;self.records=[];self.context=None
        layout=QVBoxLayout(self);layout.setContentsMargins(20,20,20,20);layout.setSpacing(12)
        hint=QLabel('保存发布时的笔记与商品对应关系，供后续计划查询。修改当前商品或文案不会改变历史记录。')
        hint.setWordWrap(True);layout.addWidget(hint)
        filters=QHBoxLayout();layout.addLayout(filters)
        filters.addWidget(QLabel('结果'))
        self.state=QComboBox()
        for label,value in [('已发布','succeeded'),('待核实','uncertain'),('发布失败','failed'),('全部结果','')]:self.state.addItem(label,value)
        filters.addWidget(self.state);filters.addWidget(QLabel('搜索'))
        self.search=QLineEdit();self.search.setPlaceholderText('笔记 ID、商品 ID、标题、商品或窗口');self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('搜索发布记录');filters.addWidget(self.search,1)
        refresh=QPushButton('刷新');refresh.clicked.connect(self.refresh);filters.addWidget(refresh)
        split=QSplitter(Qt.Vertical);layout.addWidget(split,1)
        self.table=QTableWidget(0,8);self.table.setHorizontalHeaderLabels(['提交时间','结果','笔记标题','笔记 ID','商品 ID','商品','账号','窗口'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection);self.table.setWordWrap(False);self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for i,width in enumerate((165,75,225,220,220,170,130,60)):self.table.setColumnWidth(i,width)
        self.table.setAccessibleName('笔记与商品关联记录');split.addWidget(self.table)
        self.detail=QPlainTextEdit();self.detail.setReadOnly(True);self.detail.setPlaceholderText('选择一条记录，查看完整 ID、商品、账号及发布结果。')
        split.addWidget(self.detail);split.setSizes([400,145])
        actions=QHBoxLayout();layout.addLayout(actions)
        self.copy_note=QPushButton('复制笔记 ID');self.copy_product=QPushButton('复制商品 ID')
        self.copy_note.clicked.connect(lambda:self.copy_field('note_id'));self.copy_product.clicked.connect(lambda:self.copy_field('product_id'))
        actions.addWidget(self.copy_note);actions.addWidget(self.copy_product)
        self.export_button=QPushButton('导出查询结果');self.export_button.clicked.connect(self.export)
        actions.addWidget(self.export_button);actions.addStretch()
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        self.debounce=QTimer(self);self.debounce.setSingleShot(True);self.debounce.setInterval(250)
        self.search.textChanged.connect(self.filters_changed);self.debounce.timeout.connect(self.refresh)
        self.state.currentIndexChanged.connect(self.refresh);self.table.itemSelectionChanged.connect(self.select)
        self.clear()

    def clear(self):
        self.records=[];self.table.setRowCount(0);self.detail.clear()
        self.copy_note.setEnabled(False);self.copy_product.setEnabled(False);self.export_button.setEnabled(False)

    def ensure_context(self):
        context=(str(self.host.service.root),self.host.current_track())
        if self.context!=context:
            self.context=context;self.clear();self.status.setText('请刷新当前赛道的发布记录。')
            if self.isVisible():self.debounce.start()

    def filters_changed(self):
        self.clear();self.status.setText('正在筛选…');self.debounce.start()

    def showEvent(self,event):super().showEvent(event);self.refresh()

    def refresh(self,*_):
        self.debounce.stop();self.ensure_context()
        selected=self.selected();identity=selected['record_id'] if selected else None
        self.clear()
        try:self.records=PublicationHistory(self.host.service).list(self.host.current_track(),self.search.text(),self.state.currentData())
        except Exception:
            self.status.setText('发布记录读取失败，请稍后刷新。');return
        self.table.setRowCount(len(self.records))
        for row,r in enumerate(self.records):
            values=(display_time(r['submitted_at']),r['status'],r['title'],r['note_id'],r['product_id'],r['product_name'],r['account_name'],r['window'])
            for col,value in enumerate(values):
                item=QTableWidgetItem(value or '未记录');item.setToolTip(value or '历史记录未保存此字段，不推测关联。');self.table.setItem(row,col,item)
            if r['record_id']==identity:self.table.setCurrentCell(row,0)
        if self.records and self.table.currentRow()<0:self.table.setCurrentCell(0,0)
        self.export_button.setEnabled(bool(self.records));self.select()
        self.status.setText(f'共 {len(self.records)} 条真实记录 · 当前赛道 · 商品与标题取自发布时快照。' if self.records
                            else '当前条件下没有发布记录。发布成功后会自动保存笔记 ID 与商品 ID；本地模拟不计入。')

    def selected(self):
        row=self.table.currentRow()
        return self.records[row] if 0<=row<len(self.records) else None

    def select(self):
        r=self.selected();self.copy_note.setEnabled(bool(r and r['note_id']));self.copy_product.setEnabled(bool(r and r['product_id']))
        if not r:self.detail.clear();return
        self.detail.setPlainText('\n'.join([f"{r['status']} · {r['title'] or '标题未记录'}",
            f"笔记 ID：{r['note_id'] or '未取得'}    商品 ID：{r['product_id'] or '未记录'}",
            f"商品：{r['product_name'] or '未记录'}",
            f"账号：{r['account_name'] or '未记录'}（{r['account_id'] or '未记录'}）  窗口：{r['window'] or '未记录'}",
            f"提交时间：{display_time(r['submitted_at'])}    任务：{r['draft_id']}",
            f"链接：{r['url'] or '未记录'}",r['message'],
            '' if r['association_complete'] else '关联信息尚不完整，请先核实；不会用当前商品资料猜测历史关联。']))

    def copy_field(self,field):
        self.ensure_context();r=self.selected()
        if r and r[field]:QApplication.clipboard().setText(r[field]);self.status.setText('已复制'+('笔记 ID' if field=='note_id' else '商品 ID')+'。')

    def export(self):
        self.ensure_context()
        if not self.records:return
        path,_=QFileDialog.getSaveFileName(self,'导出笔记与商品关联','笔记商品关联.json','JSON 文件 (*.json)')
        if not path:return
        try:PublicationHistory.export(Path(path),self.records);self.status.setText(f'已导出当前查询的 {len(self.records)} 条记录；ID 保持文本格式。')
        except Exception:self.status.setText('导出失败，请检查目标位置权限；查询记录仍保留。')
