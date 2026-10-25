"""Horizontal version of the existing identity-bound hold-to-drag thumbnails."""
from PySide6.QtCore import Qt,QSize,QRect
from PySide6.QtGui import QIcon,QPixmap,QPainter,QColor,QPen,QPalette
from PySide6.QtWidgets import QListWidget,QListWidgetItem,QStyledItemDelegate,QStyleOptionViewItem,QStyle
from .skill_jobs_ui import ThumbnailOrderList


class ThumbnailDelegate(QStyledItemDelegate):
    """Reserve separate image and caption rectangles at every display scale."""
    def regions(self,rect):
        caption_height=self.parent().fontMetrics().height()+6
        return rect.adjusted(8,6,-8,-caption_height-6),QRect(rect.left()+4,rect.bottom()-caption_height-3,rect.width()-8,caption_height)

    def paint(self,painter,option,index):
        styled=QStyleOptionViewItem(option);self.initStyleOption(styled,index)
        icon=QIcon(styled.icon);caption=styled.text;styled.icon=QIcon();styled.text=''
        style=styled.widget.style();style.drawControl(QStyle.CE_ItemViewItem,styled,painter,styled.widget)
        picture,label=self.regions(option.rect)
        icon.paint(painter,picture,Qt.AlignCenter,QIcon.Normal,QIcon.On if option.state & QStyle.State_Selected else QIcon.Off)
        painter.save();painter.setPen(option.palette.color(QPalette.Text))
        painter.drawText(label,Qt.AlignCenter,caption);painter.restore()


class Filmstrip(ThumbnailOrderList):
    def __init__(self,vertical=False):
        super().__init__();self.vertical=vertical;self.setViewMode(QListWidget.IconMode);self.setFlow(QListWidget.TopToBottom if vertical else QListWidget.LeftToRight)
        self.setWrapping(False);self.setIconSize(QSize(76,92));self.setGridSize(QSize(96,120))
        self.setItemDelegate(ThumbnailDelegate(self))
        self.setHorizontalScrollMode(QListWidget.ScrollPerPixel);self.setResizeMode(QListWidget.Adjust)
        if vertical:
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.setVerticalScrollMode(QListWidget.ScrollPerPixel)

    def set_images(self,paths):
        self.clear()
        for path in paths:
            item=QListWidgetItem(QIcon(QPixmap(str(path))), '');item.setData(Qt.UserRole,str(path));self.addItem(item)

    def update_image(self,row,path):
        """Refresh display pixels without changing slot identity, selection or scroll."""
        item=self.item(row);path=str(path)
        if item and item.data(Qt.UserRole)!=path:
            item.setIcon(QIcon(QPixmap(path)));item.setData(Qt.UserRole,path)

    def insertion_at(self,point):
        item=self.itemAt(point)
        if item:return self.row(item)+((point.y()>=self.visualItemRect(item).center().y()) if self.vertical else (point.x()>=self.visualItemRect(item).center().x()))
        return 0 if self.count() and (point.y()<self.visualItemRect(self.item(0)).top() if self.vertical else point.x()<self.visualItemRect(self.item(0)).left()) else self.count()

    def _scroll_edge(self):
        if not self.isEnabled() or not self.can_reorder() or self._hover_point is None:self._scroll.stop();return
        x=self._hover_point.y() if self.vertical else self._hover_point.x();bar=self.verticalScrollBar() if self.vertical else self.horizontalScrollBar()
        limit=self.viewport().height() if self.vertical else self.viewport().width()
        step=-18 if x<28 else 18 if x>limit-28 else 0
        if step:
            bar.setValue(bar.value()+step);self._insertion=self.insertion_at(self._hover_point);self.viewport().update()

    def paintEvent(self,event):
        QListWidget.paintEvent(self,event)
        if self._insertion is None or not self.count():return
        rect=self.visualItemRect(self.item(min(self._insertion,self.count()-1)))
        painter=QPainter(self.viewport());painter.setPen(QPen(QColor('#333' if self.vertical else '#245dc1'),3))
        if self.vertical:
            y=rect.top() if self._insertion<self.count() else rect.bottom();painter.drawLine(4,y,self.viewport().width()-4,y)
        else:
            x=rect.left() if self._insertion<self.count() else rect.right();painter.drawLine(x,4,x,self.viewport().height()-4)
        painter.end()
