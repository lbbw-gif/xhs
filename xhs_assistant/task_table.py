"""Task rows keep selection separate from processing checkboxes."""
from PySide6.QtCore import Qt, Signal, QSignalBlocker, QSize, QRect
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QStyledItemDelegate, QStyle
from .task_status import TASK_LABELS


CAPSULES = {
    'teal': ('#E6F4F0', '#1D5E52', '#B7DDD2'),
    'slate': ('#EEF2F6', '#4A5A6D', '#D4DCE5'),
    'amber': ('#FEF5E7', '#9A5B13', '#F3D3A0'),
    'coral': ('#FDEEEB', '#B83B28', '#F3C2B8'),
    'blue': ('#EAF1FD', '#245DC1', '#C5D6F6'),
    'green': ('#E5F5EC', '#1E6F43', '#B4DEC6'),
    'danger': ('#FCEBEC', '#B42318', '#F2B8B5'),
}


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
            self.verticalHeader().setDefaultSectionSize(108)
            palette = self.palette()
            palette.setColor(QPalette.Highlight, QColor('#EDF5F2'))
            self.setPalette(palette)
            self.setStyleSheet('QTableWidget::item:selected { background: #EDF5F2; color: #243247; }')
            self.setItemDelegateForColumn(3, TaskCardDelegate(self))
            self.setAccessibleName('任务清单；复选框用于删除或管理本次清单，点击标题切换当前笔记')

    def count(self): return self.rowCount()
    def item(self,row,column=0): return super().item(row,column)
    def currentItem(self): return self.item(self.currentRow(),0)
    def setCurrentRow(self,row): self.setCurrentCell(row,0)
    def clear(self): self.setRowCount(0)

    def add_record(self,record, *, index=None):
        row=self.rowCount() if index is None else index
        self.insertRow(row)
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
    @staticmethod
    def geometry(rect, pill_width):
        area = rect.adjusted(6, 0, -8, 0)
        title = QRect(area.x(), area.y()+8, area.width(), 22)
        pill = QRect(area.x(), area.y()+34, min(area.width(), pill_width), 22)
        x = pill.right() + 8 if pill_width else area.x()
        width = max(0, area.right() - x)
        extra = QRect(x, pill.y(), width, 22) if width >= 36 else QRect()
        progress = QRect(area.x(), area.y()+62, area.width(), 18)
        return title, pill, extra, progress

    def paint(self, painter, option, index):
        record = index.siblingAtColumn(0).data(Qt.UserRole) or {}
        painter.save()
        painter.setClipRect(option.rect)
        selected = option.state & QStyle.State_Selected
        painter.fillRect(option.rect, QColor('#EDF5F2' if selected else '#FFFFFF'))
        if selected:
            painter.fillRect(QRect(option.rect.topLeft(), QSize(3, 108)), QColor('#246E60'))
        caption, tone = record.get('pipeline_badge') or ('', '')
        font = QFont(option.font)
        font.setPixelSize(12)
        metrics = QFontMetrics(font)
        title, pill, extra, progress = self.geometry(
            option.rect, max(56, metrics.horizontalAdvance(caption)+16) if caption else 0)
        title_font = QFont(font)
        title_font.setPointSizeF(13.5 * 72 / painter.device().logicalDpiY())
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor('#243247'))
        label = (record.get('copy_title') or '未填写标题').replace('\n', ' ')
        painter.drawText(title, Qt.AlignVCenter, QFontMetrics(title_font).elidedText(label, Qt.ElideRight, title.width()))
        painter.setFont(font)
        if caption and pill.width() > 0:
            bg, fg, border = CAPSULES[tone]
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setBrush(QColor(bg))
            painter.setPen(QColor(border))
            painter.drawRoundedRect(pill.adjusted(0, 0, -1, -1), 10, 10)
            painter.setPen(QColor(fg))
            painter.drawText(pill, Qt.AlignCenter, metrics.elidedText(caption, Qt.ElideRight, pill.width()-12))
        painter.setPen(QColor('#58677A'))
        mode='铺品' if record.get('mode')=='spread' else '怼款'
        status=record.get('task_category',record.get('publication_status','未发布'))
        status=TASK_LABELS.get(status,status)
        counts = f"成品 {record.get('result_count',0)}/{record.get('image_count',0)} · {mode}"
        subtitle = record.get('pipeline_progress') or record.get('pending_step') or status
        for rect, label in ((extra, counts), (progress, subtitle)):
            if rect.isValid():
                painter.drawText(rect, Qt.AlignVCenter, metrics.elidedText(label, Qt.ElideRight, rect.width()))
        painter.setPen(QColor('#EEF1F4'))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        painter.restore()

    def sizeHint(self, option, index):return QSize(210,108)
