"""Task rows keep selection separate from processing checkboxes."""
from PySide6.QtCore import Qt, Signal, QSignalBlocker, QSize, QRect
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QStyledItemDelegate, QStyle, QStyleOptionViewItem


class TaskTable(QTableWidget):
    currentRowChanged = Signal(int)

    def __init__(self, compact=False):
        super().__init__(0, 7)
        self.compact = compact
        self.setHorizontalHeaderLabels(['勾选', '方式', '任务 ID', '笔记标题', '成品图 / 总图', '发布状态', '图片处理状态'])
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setStyleSheet('QTableWidget { gridline-color: #e5e7eb; } QTableWidget::item:selected { background: #e8f0ff; color: #172b4d; }')
        self.setAlternatingRowColors(True); self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(30)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setSectionResizeMode(3,QHeaderView.Stretch)
        for col,width in [(0,46),(1,60),(2,90),(4,105),(5,80),(6,180)]: self.setColumnWidth(col,width)
        self.setSortingEnabled(False)
        self.currentCellChanged.connect(lambda row,col,old,old_col: self.currentRowChanged.emit(row) if row != old else None)
        self.horizontalHeaderItem(4).setToolTip('已有采用版本的图片数 / 活动图片总数；不等同于去水印完成数')
        self.horizontalHeaderItem(5).setToolTip('依据逐篇发布结果记录；已制作不等于已发布')
        self.horizontalHeaderItem(6).setToolTip('当前图片的最新处理状态；处理成功后仍需检查并采用')

        if compact:
            self.horizontalHeader().hide()
            self.setShowGrid(False); self.setAlternatingRowColors(False)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setWordWrap(False)
            for column in (1,2,4,5,6):self.setColumnHidden(column,True)
            self.setColumnWidth(0,32)
            self.verticalHeader().setDefaultSectionSize(102)
            self.setItemDelegateForColumn(3, TaskCardDelegate(self))
            self.setAccessibleName('任务清单；复选框用于删除或管理本次清单，点击标题切换当前笔记')

    def count(self): return self.rowCount()
    def item(self,row,column=0): return super().item(row,column)
    def currentItem(self): return self.item(self.currentRow(),0)
    def setCurrentRow(self,row): self.setCurrentCell(row,0)
    def clear(self): self.setRowCount(0)

    def add_record(self,record):
        row=self.rowCount(); self.insertRow(row)
        for col in range(7): self.setItem(row,col,QTableWidgetItem())
        item=self.item(row); item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Unchecked)
        self.update_record(row,record)
        self.item(row,6).setText('未处理')

    def update_record(self,row,record):
        with QSignalBlocker(self):
            self.item(row).setData(Qt.UserRole,record)
            texts={1:'铺品' if record['mode']=='spread' else '怼款',2:record['id'][:8],
                   3:(record.get('copy_title') or '未填写标题').replace('\n',' '),
                   4:f"{record['result_count']}/{record['image_count']}",5:record.get('publication_status', '未发布')}
            for col,text in texts.items():
                self.item(row,col).setText(text); self.item(row,col).setToolTip(record['id'] if col==2 else text)
            from .title_policy import count_title, title_hint
            from PySide6.QtGui import QColor
            title=record.get('copy_title') or ''
            self.item(row,3).setToolTip(title+'\n'+title_hint(title))
            self.item(row,3).setForeground(QColor('#b42318' if count_title(title)>20 else '#253449'))


class TaskCardDelegate(QStyledItemDelegate):
    """Compact presentation only: all seven data columns remain available."""
    def paint(self, painter, option, index):
        from PySide6.QtGui import QColor
        opt=QStyleOptionViewItem(option);self.initStyleOption(opt,index)
        opt.text='';opt.widget.style().drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
        record=index.siblingAtColumn(0).data(Qt.UserRole) or {}
        painter.save();painter.setClipRect(option.rect)
        area=option.rect.adjusted(6,8,-8,-4)
        painter.setPen(QColor('#222' if opt.widget.property('monochrome') else '#245DC1' if option.state & QStyle.State_Selected else '#243247'))
        title=record.get('copy_title') or '未填写标题'
        painter.drawText(QRect(area.x(),area.y(),area.width(),23),Qt.AlignVCenter,
                         option.fontMetrics.elidedText(title.replace('\n',' '),Qt.ElideRight,area.width()))
        painter.setPen(QColor('#666' if opt.widget.property('monochrome') else '#58677A'))
        mode='铺品' if record.get('mode')=='spread' else '怼款'
        status=record.get('task_category',record.get('publication_status','未发布'))
        lines=[f"{mode} · {status} · 成品 {record.get('result_count',0)}/{record.get('image_count',0)}",
               record.get('pending_step') or index.siblingAtColumn(6).data() or '未处理',
               ('本次清单 · ' if record.get('in_queue') else '')+(record.get('skill_status') or '任务 '+record.get('id','')[:8])]
        for i,line in enumerate(lines):
            painter.drawText(QRect(area.x(),area.y()+25+i*20,area.width(),20),Qt.AlignVCenter,
                             option.fontMetrics.elidedText(line,Qt.ElideRight,area.width()))
        painter.restore()

    def sizeHint(self, option, index):return QSize(210,102)
