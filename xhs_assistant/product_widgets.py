"""Product image rows and a searchable selector backed by the existing product IDs."""
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QRect, QPoint, QEvent
from PySide6.QtGui import QPixmap, QPixmapCache, QPainter, QColor
from PySide6.QtWidgets import (QStyledItemDelegate, QStyle, QStyleOptionViewItem,
    QStyleOptionComboBox, QComboBox, QFrame, QVBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QLabel, QApplication)

PRODUCT_ROLE = Qt.UserRole + 20
PENDING_STATUSES_ROLE = Qt.UserRole + 21


def thumbnail(path, size):
    try:
        stamp = Path(path).stat().st_mtime_ns
    except OSError:
        return QPixmap()
    key = f'product:{path}:{stamp}:{size}'
    cached = QPixmapCache.find(key)
    if cached is not None:
        return cached
    pix = QPixmap(str(path)).scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    QPixmapCache.insert(key, pix)
    return pix


class ProductDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, strip=False):
        super().__init__(parent)
        self.strip = strip

    def sizeHint(self, option, index):
        data = index.data(PRODUCT_ROLE) or {}
        return QSize(260, 128 if self.strip and data.get('paths') else 76)

    def paint(self, painter, option, index):
        data = index.data(PRODUCT_ROLE)
        if not data:
            return super().paint(painter, option, index)
        painter.save()
        painter.setClipRect(option.rect)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''; opt.icon = type(opt.icon)()
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, option.widget)
        padding=7 if option.rect.height()>=70 else 2
        r = option.rect.adjusted(10, padding, -10, -padding)
        paths = data.get('paths', [])
        if not self.strip:
            edge=max(1,min(56,r.height(),r.width()))
            self.draw_image(painter, QRect(r.x(),r.y()+(r.height()-edge)//2,edge,edge),
                            paths[0] if paths else None, pending=bool(index.data(PENDING_STATUSES_ROLE)))
            r.adjust(edge+12, 0, 0, 0)
        painter.setPen(QColor('#172b4d'))
        title = painter.fontMetrics().elidedText(data['name'] or '未命名商品', Qt.ElideRight, max(0, r.width()))
        if not self.strip and r.height()<47:
            painter.drawText(r,Qt.AlignVCenter,title)
            painter.restore();return
        painter.drawText(QRect(r.x(), r.y(), r.width(), 25), Qt.AlignVCenter, title)
        painter.setPen(QColor('#52647d'))
        subtitle = 'ID：' + data['external_id']
        if not self.strip:
            subtitle += f' · 共 {len(paths)} 张图' if paths else ' · 未添加图片'
        subtitle = painter.fontMetrics().elidedText(subtitle, Qt.ElideMiddle, max(0, r.width()))
        painter.drawText(QRect(r.x(), r.y()+25, r.width(), 22), Qt.AlignVCenter, subtitle)
        if self.strip and paths:
            slots = max(1, r.width() // 64)
            shown = min(len(paths), slots if len(paths) <= slots else max(0, slots-1))
            for i, path in enumerate(paths[:shown]):
                self.draw_image(painter, QRect(r.x()+i*64, r.y()+50, 56, 56), path)
            if shown < len(paths):
                box = QRect(r.x()+shown*64, r.y()+50, 56, 56)
                painter.fillRect(box, QColor('#edf1f7'))
                painter.drawText(box, Qt.AlignCenter, f'+{len(paths)-shown} 张')
        elif self.strip:
            painter.drawText(QRect(r.x(), r.y()+46, r.width(), 18), Qt.AlignVCenter, '未添加图片')
        painter.restore()

    @staticmethod
    def draw_image(painter, rect, path, *, pending=False):
        painter.fillRect(rect, QColor('#edf1f7'))
        pix = thumbnail(path, rect.width()) if path else QPixmap()
        x, y = rect.x(), rect.y()
        if pix.isNull():
            painter.setPen(QColor('#52647d'))
            painter.drawText(rect, Qt.AlignCenter, '图片失效' if path else '暂无图片')
        else:
            x += (rect.width()-pix.width())//2
            y += (rect.height()-pix.height())//2
            painter.drawPixmap(x, y, pix)
        if pending:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QColor('#ffffff'))
            painter.setBrush(QColor('#d92d20'))
            painter.drawEllipse(QRect(x+1, y+1, 9, 9))
            painter.restore()


class ProductComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(76)
        self.setAccessibleName('选择商品')
        self.delegate = ProductDelegate(self)
        self.popup = QFrame(self, Qt.Popup)
        layout = QVBoxLayout(self.popup)
        self.search = QLineEdit(); self.search.setPlaceholderText('搜索商品标题 / 商品 ID')
        self.search.setAccessibleName('搜索商品标题或商品 ID')
        layout.addWidget(self.search)
        self.results = QListWidget(); self.results.setItemDelegate(ProductDelegate(self.results))
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.results)
        self.empty = QLabel('没有匹配的商品'); layout.addWidget(self.empty)
        self.search.textChanged.connect(lambda: self.filter_results())
        self.results.itemClicked.connect(self.choose)
        self.results.itemActivated.connect(self.choose)
        self.search.returnPressed.connect(lambda: self.choose(self.results.currentItem()))
        self.search.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down:
            self.results.setFocus()
            if self.results.currentRow() < 0: self.results.setCurrentRow(0)
            return True
        return super().eventFilter(obj, event)

    def showPopup(self):
        self.search.clear(); self.filter_results()
        screen = self.screen().availableGeometry()
        width = min(max(self.width(), 500), screen.width())
        height = min(440, screen.height())
        point = self.mapToGlobal(QPoint(0, self.height()))
        x = max(screen.left(), min(point.x(), screen.right()-width+1))
        y = point.y() if point.y()+height <= screen.bottom()+1 else max(screen.top(), self.mapToGlobal(QPoint()).y()-height)
        self.popup.setGeometry(x, y, width, height)
        self.popup.show(); self.search.setFocus()

    def hidePopup(self):
        self.popup.hide()
        super().hidePopup()

    def set_pending_statuses(self, statuses_by_product):
        changed = False
        for i in range(self.count()):
            statuses = statuses_by_product.get(self.itemData(i), '')
            if statuses != (self.itemData(i, PENDING_STATUSES_ROLE) or ''):
                self.setItemData(i, statuses, PENDING_STATUSES_ROLE)
                changed = True
        if changed:
            self.update()
            if self.popup.isVisible():
                highlighted = self.results.currentItem()
                self.filter_results(highlighted_id=highlighted.data(Qt.UserRole) if highlighted else None)

    def filter_results(self, *, highlighted_id=None):
        text = self.search.text().strip().casefold()
        self.results.clear()
        matching = []
        current = self.currentIndex()
        for i in range(self.count()):
            data = self.itemData(i, PRODUCT_ROLE)
            if data and (not text or text in (data['name']+' '+data['external_id']).casefold()):
                statuses = self.itemData(i, PENDING_STATUSES_ROLE)
                priority = (0 if i == current else 1) if statuses else 2
                matching.append((priority, i, data, statuses))

        matching.sort()
        selected = None
        prioritize_pending = highlighted_id is None and matching and matching[0][0] < 2
        if highlighted_id is None:
            highlighted_id = self.currentData()
        for _, i, data, statuses in matching:
            product_id = self.itemData(i)
            item = QListWidgetItem(self.itemText(i))
            item.setData(Qt.UserRole, product_id); item.setData(PRODUCT_ROLE, data)
            tooltip = data['name']+'\nID：'+data['external_id']
            if statuses:
                item.setData(PENDING_STATUSES_ROLE, statuses)
                item.setData(Qt.AccessibleDescriptionRole, statuses)
                tooltip += '\n'+statuses
            item.setToolTip(tooltip)
            self.results.addItem(item)
            if product_id == highlighted_id:
                selected = item
        self.empty.setVisible(self.results.count() == 0)
        if selected: self.results.setCurrentItem(selected)
        elif self.results.count(): self.results.setCurrentRow(0)
        if prioritize_pending: self.results.scrollToTop()

    def choose(self, item):
        if item is None: return
        index = self.findData(item.data(Qt.UserRole))
        if index >= 0:
            self.setCurrentIndex(index)
            self.activated.emit(index)
        self.hidePopup(); self.setFocus()

    def paintEvent(self, event):
        if self.currentIndex() < 0 or not self.currentData(PRODUCT_ROLE):
            return super().paintEvent(event)
        with QPainter(self) as painter:
            combo = QStyleOptionComboBox(); self.initStyleOption(combo)
            self.style().drawComplexControl(QStyle.CC_ComboBox, combo, painter, self)
            option = QStyleOptionViewItem(); option.initFrom(self)
            option.rect = self.style().subControlRect(QStyle.CC_ComboBox, combo, QStyle.SC_ComboBoxEditField, self)
            option.widget = self
            self.delegate.paint(painter, option, self.model().index(self.currentIndex(), self.modelColumn()))
