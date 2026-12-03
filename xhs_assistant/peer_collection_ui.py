"""Batch peer-note collection workspace pages (overview + thumbnail card-wall & table collector + placeholders)."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .peer_collection import (
    SOURCE_BY_KEY,
    SOURCES,
    PeerCollection,
    export_notes_excel,
    format_timestamp,
)
from .qianfan import BEIJING
from . import qianfan_edge as edge


PEER_STYLE = """
QWidget#peerPage { background: transparent; color: #243247; }
QFrame#peerCard {
    background: #FFFFFF;
    border: 1px solid #E1E7E3;
    border-radius: 10px;
}
QFrame#peerBanner {
    background: #F4F8F6;
    border: 1px solid #D6E6DF;
    border-radius: 8px;
}
QFrame#peerBanner[tone="running"] {
    background: #EAF1FD;
    border-color: #C5D6F6;
}
QFrame#peerBanner[tone="error"] {
    background: #FCEBEC;
    border-color: #F2B8B5;
}
QLabel#peerBannerText {
    color: #25423B;
    font-size: 13px;
}
QProgressBar#peerProgress {
    background: #DCE8E2;
    border: 0;
    border-radius: 4px;
    max-height: 8px;
    min-height: 8px;
}
QProgressBar#peerProgress::chunk {
    background: #246E60;
    border-radius: 4px;
}
QLabel#peerStatValue {
    font-size: 20px;
    font-weight: 600;
    color: #1D3A34;
}
QLabel#peerStatLabel {
    font-size: 12px;
    color: #5F716B;
}
QLabel#peerSectionTitle {
    font-size: 15px;
    font-weight: 600;
    color: #1D3A34;
}
QLabel#peerPillReady {
    background: #E6F4F0;
    color: #1D5E52;
    border: 1px solid #B7DDD2;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 12px;
    font-weight: 500;
}
QLabel#peerPillPending {
    background: #EEF2F6;
    color: #58677A;
    border: 1px solid #D4DCE5;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 12px;
}
QPushButton#peerPrimary {
    background: #246E60;
    color: #FFFFFF;
    border: 1px solid #246E60;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton#peerPrimary:hover:enabled {
    background: #1D5B4F;
    border-color: #1D5B4F;
}
QPushButton#peerPrimary:disabled {
    background: #F2F4F2;
    color: #7A8780;
    border-color: #DCE5DF;
}
QPushButton#peerDanger {
    background: #FCEBEC;
    color: #B42318;
    border: 1px solid #F2B8B5;
    border-radius: 7px;
    padding: 7px 12px;
    font-weight: 500;
}
QPushButton#peerDanger:hover:enabled {
    background: #F9D7DA;
}
QPushButton#peerDanger:disabled {
    background: #F2F4F2;
    color: #7A8780;
    border-color: #DCE5DF;
}
QPushButton#peerViewToggle {
    background: #FFFFFF;
    color: #465953;
    border: 1px solid #DCE5DF;
    border-radius: 7px;
    padding: 6px 11px;
    font-size: 13px;
}
QPushButton#peerViewToggle:checked {
    background: #E6F4F0;
    color: #1D5E52;
    border-color: #246E60;
    font-weight: 600;
}
QPushButton#peerAccent {
    background: #E6F4F0;
    color: #1D5E52;
    border: 1px solid #96CEBE;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton#peerAccent:hover:enabled {
    background: #D5ECE5;
    border-color: #246E60;
}
QPushButton#peerAccent:disabled {
    background: #F2F4F2;
    color: #7A8780;
    border-color: #DCE5DF;
    font-weight: 400;
}
QComboBox#peerExportFilter {
    background: #F3FAF7;
    color: #1D5E52;
    border: 1px solid #A4D3C5;
    border-radius: 7px;
    padding: 5px 8px;
    font-weight: 600;
}
QComboBox#peerExportFilter:hover {
    border-color: #246E60;
}
QFrame#peerToolbarDivider {
    background: #DCE5DF;
    border: 0;
}
QFrame#peerEmptyCard {
    background: #F7F9F8;
    border: 1px solid #E1E7E3;
    border-radius: 8px;
}
QTableWidget#peerTable {
    background: #FFFFFF;
    border: 1px solid #E1E7E3;
    border-radius: 8px;
    gridline-color: transparent;
    alternate-background-color: #FAFBF9;
}
QTableWidget#peerTable QHeaderView::section {
    background: #F7F9F8;
    color: #4E605B;
    font-weight: 600;
    font-size: 13px;
    padding: 6px 8px;
    border: 0;
    border-bottom: 1px solid #E1E7E3;
}
QTableWidget#peerTable::item {
    padding: 6px 8px;
}
QTableWidget#peerTable::item:selected {
    background: #E6F4F0;
    color: #1D3A34;
}
QListWidget#peerCardGrid {
    background: #F7F9F8;
    border: 1px solid #E1E7E3;
    border-radius: 8px;
    padding: 8px;
    outline: 0;
}
QListWidget#peerCardGrid::item {
    background: transparent;
    border: 0;
    padding: 0;
}
QWidget#peerCellWrap { background: transparent; }
"""


CARD_W = 248
CARD_H = 382
THUMB_W = 236
THUMB_H = 296


def _make_button(text, slot, layout, *, obj_name=None, checkable=False):
    btn = QPushButton(text)
    if obj_name:
        btn.setObjectName(obj_name)
    if checkable:
        btn.setCheckable(True)
    btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    btn.clicked.connect(slot)
    layout.addWidget(btn)
    return btn


def _stat_box(label_text):
    card = QFrame()
    card.setObjectName('peerCard')
    box = QVBoxLayout(card)
    box.setContentsMargins(14, 10, 14, 10)
    box.setSpacing(2)
    value = QLabel('0')
    value.setObjectName('peerStatValue')
    label = QLabel(label_text)
    label.setObjectName('peerStatLabel')
    box.addWidget(value)
    box.addWidget(label)
    return card, value


def _style_table(table, *, row_height=40):
    table.setObjectName('peerTable')
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideRight)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(row_height)


class _ThumbnailCache:
    """Bounded in-memory pixmap cache (zero stat/resolve during paint)."""

    def __init__(self, limit=600):
        self._limit = limit
        self._cache = {}

    def clear(self):
        self._cache.clear()

    def invalidate(self, abs_path):
        if not abs_path:
            return
        prefix = str(abs_path)
        for k in [key for key in self._cache if key[0] == prefix]:
            self._cache.pop(k, None)

    def get(self, abs_path, width, height):
        if not abs_path:
            return None
        path_str = str(abs_path)
        key = (path_str, width, height)
        if key in self._cache:
            return self._cache[key]
        raw = QPixmap(path_str)
        if raw.isNull():
            self._cache[key] = None
            return None
        scaled = raw.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x = max(0, (scaled.width() - width) // 2)
        y = max(0, (scaled.height() - height) // 2)
        cropped = scaled.copy(x, y, min(width, scaled.width()), min(height, scaled.height()))
        if len(self._cache) >= self._limit:
            self._cache.clear()
        self._cache[key] = cropped
        return cropped


class PeerCardGrid(QListWidget):
    """IconMode card wall whose mouse wheel snaps cleanly by one complete row per notch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wheel_remainder = 0

    def row_pitch(self):
        count = self.count()
        if count >= 2:
            model = self.model()
            top0 = self.visualRect(model.index(0, 0)).top()
            for idx in range(1, min(count, 24)):
                top_i = self.visualRect(model.index(idx, 0)).top()
                if top_i > top0:
                    return top_i - top0
        return CARD_H + self.spacing()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        step = self.row_pitch()
        if step > 0:
            self.verticalScrollBar().setSingleStep(step)

    def wheelEvent(self, event: QWheelEvent):
        delta_y = event.angleDelta().y()
        if not delta_y:
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            event.accept()
            return
        step = self.row_pitch()
        if step <= 0:
            super().wheelEvent(event)
            return

        self._wheel_remainder += delta_y
        notches = int(self._wheel_remainder / 120)
        if notches == 0:
            # Handle coarse non-120 wheel devices gracefully
            if abs(self._wheel_remainder) >= 60:
                notches = 1 if self._wheel_remainder > 0 else -1
                self._wheel_remainder = 0
            else:
                event.accept()
                return
        else:
            self._wheel_remainder -= notches * 120

        # Downward wheel (negative delta_y) -> positive row advance
        row_delta = -notches
        current_val = bar.value()
        current_row = round(current_val / step)
        target_row = max(0, current_row + row_delta)
        target_val = max(0, min(bar.maximum(), target_row * step))
        bar.setSingleStep(step)
        bar.setValue(target_val)
        event.accept()


class PeerNoteCardDelegate(QStyledItemDelegate):
    """Paints a crisp 3:4 thumbnail card with rank badge, check indicator, and 2-line title."""

    def __init__(self, page, cache, parent=None):
        super().__init__(parent)
        self.page = page
        self.cache = cache

    def sizeHint(self, option, index):
        return QSize(CARD_W, CARD_H)

    def paint(self, painter, option, index):
        row_id = index.data(Qt.UserRole)
        row = self.page._row_by_id.get(row_id) if isinstance(row_id, str) else None
        if not isinstance(row, dict):
            return
        checked = row['id'] in self.page.checked_ids
        rect = option.rect.adjusted(3, 3, -3, -3)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # Card background & border
        card_path = QPainterPath()
        card_path.addRoundedRect(QRectF(rect), 11, 11)
        bg = QColor('#EDF6F2') if checked else QColor('#FFFFFF')
        border = QColor('#246E60') if checked else QColor('#E1E7E3')
        painter.fillPath(card_path, bg)
        painter.setPen(QPen(border, 2.2 if checked else 1.0))
        painter.drawPath(card_path)

        # Large 3:4 thumbnail frame
        thumb_rect = QRect(rect.left() + 5, rect.top() + 5, rect.width() - 10, THUMB_H)
        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(QRectF(thumb_rect), 8, 8)

        pix = self.cache.get(row.get('_thumb_abs') or '', thumb_rect.width(), thumb_rect.height())
        painter.save()
        painter.setClipPath(thumb_path)
        if pix is not None:
            painter.drawPixmap(thumb_rect.topLeft(), pix)
        else:
            painter.fillRect(thumb_rect, QColor('#EFF4F1'))
            painter.setPen(QColor('#7A8D86'))
            placeholder_font = QFont('Microsoft YaHei UI', 10)
            painter.setFont(placeholder_font)
            hint = '缩略图下载中…' if row.get('cover_url') and self.page.controller.downloading_thumbs else (
                '暂无缩略图' if not row.get('cover_url') else '未下载缩略图'
            )
            painter.drawText(thumb_rect, Qt.AlignCenter, hint)
        painter.restore()

        # Top-left badge (rank + media type)
        badge_parts = []
        if row.get('rank_position'):
            badge_parts.append(f"No.{row['rank_position']}")
        ctype = row.get('content_type') or ''
        if ctype == '视频':
            badge_parts.append('▶ 视频')
        elif ctype:
            badge_parts.append(ctype)
        if badge_parts:
            badge_text = ' · '.join(badge_parts)
            badge_font = QFont('Microsoft YaHei UI', 9)
            badge_font.setBold(True)
            painter.setFont(badge_font)
            fm = QFontMetrics(badge_font)
            bw = min(thumb_rect.width() - 44, fm.horizontalAdvance(badge_text) + 16)
            badge_rect = QRect(thumb_rect.left() + 8, thumb_rect.top() + 8, bw, 24)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(22, 34, 31, 184))
            painter.drawRoundedRect(badge_rect, 12, 12)
            painter.setPen(QColor('#FFFFFF'))
            painter.drawText(badge_rect, Qt.AlignCenter, fm.elidedText(badge_text, Qt.ElideRight, bw - 8))

        if row.get('exported_at'):
            status_font = QFont('Microsoft YaHei UI', 8.5)
            status_font.setBold(True)
            painter.setFont(status_font)
            label = '✓ 已导出'
            width = QFontMetrics(status_font).horizontalAdvance(label) + 16
            status_rect = QRect(thumb_rect.left() + 8, thumb_rect.bottom() - 30, width, 22)
            painter.setPen(QPen(QColor(255, 255, 255, 110), 1.0))
            painter.setBrush(QColor(29, 94, 82, 220))
            painter.drawRoundedRect(status_rect, 11, 11)
            painter.setPen(QColor('#FFFFFF'))
            painter.drawText(status_rect, Qt.AlignCenter, label)

        # Top-right check circle
        chk_rect = QRect(thumb_rect.right() - 32, thumb_rect.top() + 8, 24, 24)
        if checked:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#246E60'))
            painter.drawEllipse(chk_rect)
            painter.setPen(QPen(QColor('#FFFFFF'), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            cx, cy = chk_rect.left(), chk_rect.top()
            painter.drawLine(cx + 6, cy + 12, cx + 11, cy + 17)
            painter.drawLine(cx + 11, cy + 17, cx + 18, cy + 8)
        else:
            painter.setBrush(QColor(255, 255, 255, 220))
            painter.setPen(QPen(QColor('#9EB0A9'), 1.6))
            painter.drawEllipse(chk_rect)

        # Title (up to 2 lines)
        title_rect = QRect(rect.left() + 10, thumb_rect.bottom() + 8, rect.width() - 20, 42)
        title_font = QFont('Microsoft YaHei UI', 10)
        title_font.setWeight(QFont.Medium)
        painter.setFont(title_font)
        painter.setPen(QColor('#1F2E2B'))
        title = str(row.get('title') or '无笔记标题').replace('\n', ' ')
        fm_t = QFontMetrics(title_font)
        w_avail = title_rect.width()
        if fm_t.horizontalAdvance(title) <= w_avail:
            line1, line2 = title, ''
        else:
            cut = len(title)
            while cut > 1 and fm_t.horizontalAdvance(title[:cut]) > w_avail:
                cut -= 1
            line1 = title[:cut]
            line2 = fm_t.elidedText(title[cut:], Qt.ElideRight, w_avail)
        painter.drawText(QRect(title_rect.left(), title_rect.top(), w_avail, 21), Qt.AlignLeft | Qt.AlignVCenter, line1)
        if line2:
            painter.drawText(
                QRect(title_rect.left(), title_rect.top() + 21, w_avail, 21),
                Qt.AlignLeft | Qt.AlignVCenter,
                line2,
            )

        # Subtitle meta (biz_type + rank_type)
        meta_rect = QRect(rect.left() + 10, rect.bottom() - 24, rect.width() - 20, 18)
        meta_font = QFont('Microsoft YaHei UI', 8.5)
        painter.setFont(meta_font)
        painter.setPen(QColor('#6A7B75'))
        meta_parts = [p for p in (row.get('biz_type'), row.get('rank_type')) if p]
        meta_text = ' · '.join(meta_parts) if meta_parts else format_timestamp(row.get('collected_at'))
        fm_m = QFontMetrics(meta_font)
        painter.drawText(meta_rect, Qt.AlignLeft | Qt.AlignVCenter, fm_m.elidedText(meta_text, Qt.ElideRight, meta_rect.width()))

        painter.restore()


class PeerOverviewPage(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.setObjectName('peerPage')
        self.setStyleSheet(PEER_STYLE)
        self._runs = []

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.track_hint = QLabel('当前赛道：未选择')
        self.track_hint.setObjectName('peerSectionTitle')
        top.addWidget(self.track_hint)
        top.addStretch()
        self.export_all_btn = _make_button(
            '导出本赛道全部 (Excel)', self.export_all, top, obj_name='peerPrimary'
        )
        _make_button('配置 Edge 扩展', self.controller.configure_edge, top)
        root.addLayout(top)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        c1, self.stat_total = _stat_box('本赛道累计保留笔记')
        c2, self.stat_runs = _stat_box('累计采集次数')
        c3, self.stat_last = _stat_box('最近采集时间')
        self.stat_last.setText('尚未采集')
        stats_row.addWidget(c1, 1)
        stats_row.addWidget(c2, 1)
        stats_row.addWidget(c3, 1)
        root.addLayout(stats_row)

        src_title = QLabel('采集入口一览（按实用顺序）')
        src_title.setObjectName('peerSectionTitle')
        root.addWidget(src_title)

        self.source_table = QTableWidget(0, 6)
        self.source_table.setHorizontalHeaderLabels(
            ['采集入口', '状态', '上次采集日期', '保留 / 未导出', '最近一次筛选 / 统计', '快捷操作']
        )
        _style_table(self.source_table)
        self.source_table.setSelectionMode(QAbstractItemView.NoSelection)
        header = self.source_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.source_table.setColumnWidth(0, 100)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        self.source_table.setColumnWidth(1, 88)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        self.source_table.setColumnWidth(2, 138)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.source_table.setColumnWidth(3, 112)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        self.source_table.setColumnWidth(5, 196)
        self.source_table.setFixedHeight(284)
        self.source_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.source_table)

        run_title = QLabel('近期采集记录')
        run_title.setObjectName('peerSectionTitle')
        root.addWidget(run_title)

        self.run_table = QTableWidget(0, 6)
        self.run_table.setHorizontalHeaderLabels(
            ['采集时间', '入口', '筛选条件', '页数', '扫描 / 新增 / 跳过', '操作']
        )
        _style_table(self.run_table)
        self.run_table.setSelectionMode(QAbstractItemView.SingleSelection)
        r_header = self.run_table.horizontalHeader()
        r_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        r_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        r_header.setSectionResizeMode(2, QHeaderView.Stretch)
        r_header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        r_header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        r_header.setSectionResizeMode(5, QHeaderView.Fixed)
        self.run_table.setColumnWidth(5, 128)
        root.addWidget(self.run_table, 1)

    def refresh(self):
        track_id = self.controller.current_track()
        track_name = self.controller.current_track_name()
        self.track_hint.setText(f'当前赛道：{track_name}' if track_id else '请先新建或选择赛道')

        stats = self.controller.service.source_stats(track_id)
        runs = self.controller.service.list_runs(track_id, limit=30)
        self._runs = runs

        total_notes = sum(item['total_notes'] for item in stats)
        total_runs = sum(item['run_count'] for item in stats)
        latest_ts = max((item['last_collected_at'] for item in stats if item['last_collected_at']), default='')
        self.stat_total.setText(str(total_notes))
        self.stat_runs.setText(str(total_runs))
        self.stat_last.setText(format_timestamp(latest_ts))
        self.export_all_btn.setEnabled(bool(track_id and total_notes > 0))

        self.source_table.setRowCount(len(stats))
        for row_idx, item in enumerate(stats):
            self.source_table.setItem(row_idx, 0, QTableWidgetItem(item['name']))
            status_wrap = QWidget()
            status_wrap.setObjectName('peerCellWrap')
            status_layout = QHBoxLayout(status_wrap)
            status_layout.setContentsMargins(6, 4, 6, 4)
            pill = QLabel('已接入' if item['supported'] else '待接入')
            pill.setObjectName('peerPillReady' if item['supported'] else 'peerPillPending')
            status_layout.addWidget(pill)
            status_layout.addStretch()
            self.source_table.setCellWidget(row_idx, 1, status_wrap)

            self.source_table.setItem(row_idx, 2, QTableWidgetItem(format_timestamp(item['last_collected_at'])))
            cnt_item = QTableWidgetItem(f"{item['total_notes']} / {item['unexported_notes']}")
            cnt_item.setToolTip(f"已导出 {item['exported_notes']} 条")
            cnt_item.setTextAlignment(Qt.AlignCenter)
            self.source_table.setItem(row_idx, 3, cnt_item)

            if item['last_collected_at']:
                summary = item['last_filter_summary'] or '—'
                detail = f"{summary}（新增 {item['last_added']} / 跳过 {item['last_skipped']}）"
            else:
                detail = item['description']
            summary_item = QTableWidgetItem(detail)
            summary_item.setToolTip(detail)
            self.source_table.setItem(row_idx, 4, summary_item)

            op_wrap = QWidget()
            op_wrap.setObjectName('peerCellWrap')
            op_layout = QHBoxLayout(op_wrap)
            op_layout.setContentsMargins(4, 2, 4, 2)
            op_layout.setSpacing(6)
            open_btn = QPushButton('打开网页')
            open_btn.setStyleSheet('padding: 3px 8px; font-size: 12px;')
            open_btn.clicked.connect(lambda _=False, url=item['url']: self.controller.open_url(url))
            op_layout.addWidget(open_btn)
            enter_btn = QPushButton('进入采集' if item['supported'] else '查看')
            enter_btn.setStyleSheet('padding: 3px 8px; font-size: 12px;')
            enter_btn.clicked.connect(lambda _=False, name=item['name']: self.controller.host.navigate(name))
            op_layout.addWidget(enter_btn)
            op_layout.addStretch()
            self.source_table.setCellWidget(row_idx, 5, op_wrap)

        self.run_table.setRowCount(len(runs))
        for row_idx, run in enumerate(runs):
            src = SOURCE_BY_KEY.get(run['source_key'], {})
            self.run_table.setItem(row_idx, 0, QTableWidgetItem(format_timestamp(run['collected_at'])))
            self.run_table.setItem(row_idx, 1, QTableWidgetItem(src.get('name', run['source_key'])))
            cond = run['filter_summary'] or run['message'] or '—'
            cond_item = QTableWidgetItem(cond)
            cond_item.setToolTip(run['message'] or cond)
            self.run_table.setItem(row_idx, 2, cond_item)
            unit = '批' if run['source_key'] == 'content_square' and run['page_count'] > 0 else '页'
            page_item = QTableWidgetItem(f"{run['page_count']} {unit}")
            page_item.setTextAlignment(Qt.AlignCenter)
            self.run_table.setItem(row_idx, 3, page_item)
            counts_text = (
                f"{run['scanned_count']} / +{run['added_count']} / 跳{run['skipped_count']}"
                if run['state'] != 'failed'
                else '失败'
            )
            counts_item = QTableWidgetItem(counts_text)
            counts_item.setTextAlignment(Qt.AlignCenter)
            self.run_table.setItem(row_idx, 4, counts_item)

            op_wrap = QWidget()
            op_wrap.setObjectName('peerCellWrap')
            op_layout = QHBoxLayout(op_wrap)
            op_layout.setContentsMargins(4, 2, 4, 2)
            exp_btn = QPushButton('导出本批新增')
            exp_btn.setStyleSheet('padding: 3px 8px; font-size: 12px;')
            exp_btn.setEnabled(run['added_count'] > 0)
            exp_btn.clicked.connect(lambda _=False, r=run: self.controller.export_run_excel(r))
            op_layout.addWidget(exp_btn)
            op_layout.addStretch()
            self.run_table.setCellWidget(row_idx, 5, op_wrap)

    def export_all(self):
        track_id = self.controller.current_track()
        if not track_id:
            return
        rows = self.controller.service.list_notes(track_id)
        self.controller.prompt_export_excel(rows, default_prefix=f'{self.controller.current_track_name()}-全部采集笔记')


class PeerSourcePage(QWidget):
    """Full collector & thumbnail-screening page for a supported source (e.g. 笔记经营)."""

    def __init__(self, controller, source):
        super().__init__()
        self.controller = controller
        self.source = source
        self.source_key = source['key']
        self.setObjectName('peerPage')
        self.setStyleSheet(PEER_STYLE)
        self._rows = []
        self._row_by_id = {}
        self._table_row_by_id = {}
        self._grid_dirty = True
        self._table_dirty = True
        self._last_run = None
        self._exported_count = 0
        self.checked_ids = set()
        self._view_mode = 'grid'
        self._thumb_cache = _ThumbnailCache()

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        # Top action bar
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)
        self.start_btn = _make_button('开始采集', self.start_collect, action_bar, obj_name='peerPrimary')
        self.stop_btn = _make_button('停止采集', self.controller.cancel_collect, action_bar, obj_name='peerDanger')
        self.stop_btn.setVisible(False)
        if self.source_key == 'content_square':
            limit_label = QLabel('采集上限')
            limit_label.setObjectName('peerStatLabel')
            action_bar.addWidget(limit_label)
            self.limit_combo = QComboBox()
            self.limit_combo.setAccessibleName('采集上限')
            for label, value in (('全部（采到页底）', 0), ('100 条', 100), ('200 条', 200), ('300 条', 300), ('500 条', 500)):
                self.limit_combo.addItem(label, value)
            self.limit_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
            self.limit_combo.setMinimumWidth(116)
            self.limit_combo.setToolTip('设置每次自动向下滚动加载的笔记条数上限')
            action_bar.addWidget(self.limit_combo)
        _make_button(f"打开{source['name']}网页", lambda: self.controller.open_url(source['url']), action_bar)
        _make_button('配置 Edge', self.controller.configure_edge, action_bar)
        self.retry_thumbs_btn = _make_button('补下缩略图', self.retry_missing_thumbnails, action_bar)
        self.retry_thumbs_btn.setVisible(False)
        action_bar.addStretch()
        self.summary_label = QLabel('上次采集：尚未采集 · 保留 0 条')
        self.summary_label.setObjectName('peerStatLabel')
        action_bar.addWidget(self.summary_label)
        root.addLayout(action_bar)

        # Status / guidance banner with live progress bar
        self.banner = QFrame()
        self.banner.setObjectName('peerBanner')
        banner_layout = QVBoxLayout(self.banner)
        banner_layout.setContentsMargins(12, 8, 12, 8)
        banner_layout.setSpacing(6)
        if self.source_key == 'content_square':
            guidance = '先在 Edge 的「内容广场」选好筛选条件，再点击「开始采集」。默认滚动至页底并下载缩略图。采集中请勿切换筛选或最小化 Edge，点击「停止采集」可保留已采结果。'
        else:
            guidance = f"操作步骤：先在 Edge 打开「{source['name']}」选好条件，再点「开始采集」自动翻页并下载缩略图；单击卡片勾选不需要的笔记删除，最后导出两列 Excel。"
        self.banner_text = QLabel(guidance)
        self.banner_text.setObjectName('peerBannerText')
        self.banner_text.setWordWrap(True)
        banner_layout.addWidget(self.banner_text)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName('peerProgress')
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        banner_layout.addWidget(self.progress_bar)
        root.addWidget(self.banner)

        # Single-row unified filter + view mode + action bar
        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(6)
        self.export_filter = QComboBox()
        self.export_filter.setObjectName('peerExportFilter')
        self.export_filter.setAccessibleName('导出状态筛选')
        self.export_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.export_filter.setMinimumWidth(104)
        for label, value in (
            ('未导出', 'unexported'), ('仅本次新增', 'latest_run'),
            ('已导出', 'exported'), ('全部', 'all'),
        ):
            self.export_filter.addItem(label, value)
        self.export_filter.setToolTip('切换查看未导出、仅本次新增、已导出或全部笔记')
        self.export_filter.currentIndexChanged.connect(self.reload_view)
        filter_bar.addWidget(self.export_filter)

        self.biz_filter = QComboBox()
        self.biz_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.biz_filter.setMinimumWidth(122)
        self.biz_filter.currentIndexChanged.connect(self.reload_view)
        filter_bar.addWidget(self.biz_filter)

        self.content_filter = QComboBox()
        self.content_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.content_filter.setMinimumWidth(90)
        self.content_filter.currentIndexChanged.connect(self.reload_view)
        filter_bar.addWidget(self.content_filter)

        self.rank_filter = QComboBox()
        self.rank_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.rank_filter.setMinimumWidth(90)
        self.rank_filter.currentIndexChanged.connect(self.reload_view)
        filter_bar.addWidget(self.rank_filter)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText('搜索标题 / ID / 作者')
        self.search_input.setMinimumWidth(110)
        self.search_input.setMaximumWidth(180)
        self.search_input.textChanged.connect(self.reload_view)
        filter_bar.addWidget(self.search_input)

        self.grid_mode_btn = _make_button(
            '图墙', lambda: self.set_view_mode('grid'), filter_bar, obj_name='peerViewToggle', checkable=True
        )
        self.table_mode_btn = _make_button(
            '列表', lambda: self.set_view_mode('table'), filter_bar, obj_name='peerViewToggle', checkable=True
        )
        self.grid_mode_btn.setChecked(True)

        filter_bar.addStretch()

        divider = QFrame()
        divider.setObjectName('peerToolbarDivider')
        divider.setFrameShape(QFrame.VLine)
        divider.setFixedSize(1, 20)
        filter_bar.addWidget(divider)

        self.clear_check_btn = _make_button('清空勾选', self.clear_checks, filter_bar)
        self.clear_check_btn.setVisible(False)
        self.delete_btn = _make_button('删除勾选', self.delete_checked, filter_bar, obj_name='peerDanger')
        self.mark_exported_btn = _make_button('标记已导出', self.change_export_status, filter_bar)
        self.export_latest_btn = _make_button('导出本次新增', self.export_latest_run, filter_bar)
        self.export_view_btn = _make_button('导出 Excel', self.export_current_or_checked, filter_bar, obj_name='peerAccent')
        root.addLayout(filter_bar)

        # Stacked view: 0 = thumbnail card wall, 1 = table view with thumbnails
        self.view_stack = QStackedWidget()

        self.card_grid = PeerCardGrid()
        self.card_grid.setObjectName('peerCardGrid')
        self.card_grid.setViewMode(QListWidget.IconMode)
        self.card_grid.setResizeMode(QListWidget.Adjust)
        self.card_grid.setMovement(QListWidget.Static)
        self.card_grid.setWrapping(True)
        self.card_grid.setSpacing(12)
        self.card_grid.setUniformItemSizes(True)
        self.card_grid.setSelectionMode(QAbstractItemView.NoSelection)
        self.card_grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.card_delegate = PeerNoteCardDelegate(self, self._thumb_cache, self.card_grid)
        self.card_grid.setItemDelegate(self.card_delegate)
        self.card_grid.itemClicked.connect(self._on_card_clicked)
        self.card_grid.itemDoubleClicked.connect(self._on_card_double_clicked)
        self.view_stack.addWidget(self.card_grid)

        self.table = QTableWidget(0, 8)
        source_column = '榜单 · 排序' if self.source_key == 'content_square' else '商笔/普笔 · 榜单'
        self.table.setHorizontalHeaderLabels(
            ['选择', '缩略图', '笔记标题', source_column, '类型', '排名', '采集时间', '跳转链接']
        )
        _style_table(self.table, row_height=76)
        self.table.setIconSize(QSize(50, 66))
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 44)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 66)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        if self.source_key == 'content_square':
            self.table.setColumnHidden(5, True)
        header.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.Fixed)
        self.table.setColumnWidth(7, 200)
        self.table.itemChanged.connect(self._on_table_item_changed)
        self.table.itemDoubleClicked.connect(self.open_item_link)
        self.view_stack.addWidget(self.table)

        # Page 2: friendly empty state when all notes in unexported view are already exported
        self.empty_card = QFrame()
        self.empty_card.setObjectName('peerEmptyCard')
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(24, 32, 24, 32)
        empty_layout.setSpacing(10)
        empty_layout.addStretch()
        self.empty_title = QLabel('当前没有未导出的笔记')
        self.empty_title.setObjectName('peerSectionTitle')
        self.empty_title.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.empty_title)
        self.empty_desc = QLabel()
        self.empty_desc.setObjectName('peerStatLabel')
        self.empty_desc.setAlignment(Qt.AlignCenter)
        self.empty_desc.setWordWrap(True)
        empty_layout.addWidget(self.empty_desc)
        empty_btn_row = QHBoxLayout()
        empty_btn_row.addStretch()
        self.view_exported_btn = _make_button(
            '查看已导出笔记',
            lambda: self.export_filter.setCurrentIndex(self.export_filter.findData('exported')),
            empty_btn_row,
            obj_name='peerAccent',
        )
        empty_btn_row.addStretch()
        empty_layout.addLayout(empty_btn_row)
        empty_layout.addStretch()
        self.view_stack.addWidget(self.empty_card)

        root.addWidget(self.view_stack, 1)

        footer = QHBoxLayout()
        self.count_label = QLabel('当前显示 0 条')
        self.count_label.setObjectName('peerStatLabel')
        footer.addWidget(self.count_label)
        footer.addStretch()
        hint = QLabel('图墙中单击卡片即可勾选/取消，双击打开网页；删除后的笔记后续采集会自动跳过；导出 Excel 仅含「笔记标题」「跳转链接」两列。')
        hint.setObjectName('peerStatLabel')
        footer.addWidget(hint)
        root.addLayout(footer)

    def _show_empty_exported_state(self):
        return (
            not self._rows
            and self.export_filter.currentData() == 'unexported'
            and self._exported_count > 0
            and not self.search_input.text().strip()
            and not self.biz_filter.currentData()
            and not self.content_filter.currentData()
            and not self.rank_filter.currentData()
        )

    def _sync_view_stack_page(self):
        if self._show_empty_exported_state():
            self.empty_desc.setText(
                f'历史已导出 {self._exported_count} 条（后续采集会自动去重）；采集新一批后将直接展示在这里。'
            )
            self.view_exported_btn.setText(f'查看已导出 ({self._exported_count} 条)')
            self.view_stack.setCurrentIndex(2)
        else:
            self.view_stack.setCurrentIndex(1 if self._view_mode == 'table' else 0)

    def set_view_mode(self, mode):
        target = 'table' if mode == 'table' else 'grid'
        self._view_mode = target
        self.grid_mode_btn.setChecked(target == 'grid')
        self.table_mode_btn.setChecked(target == 'table')
        if target == 'grid':
            if self._grid_dirty:
                self._render_grid()
            else:
                self.card_grid.viewport().update()
        else:
            if self._table_dirty:
                self._render_table()
            else:
                self._sync_table_checks()
        self._sync_view_stack_page()

    def set_banner(self, text, tone='idle'):
        self.banner_text.setText(text)
        self.banner.setProperty('tone', tone)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    def set_progress(self, value=None, maximum=None):
        if value is None or maximum is None:
            self.progress_bar.setVisible(False)
            return
        self.progress_bar.setRange(0, max(0, int(maximum)))
        self.progress_bar.setValue(max(0, int(value)))
        self.progress_bar.setVisible(True)

    def sync_running_state(self):
        running = self.controller.running
        is_this = running and self.controller.active_source == self.source_key
        has_track = bool(self.controller.current_track())
        self.start_btn.setEnabled(has_track and not running)
        self.stop_btn.setVisible(is_this)
        self.stop_btn.setEnabled(bool(is_this and not self.controller.job.get('stop_deadline')))
        if hasattr(self, 'limit_combo'):
            self.limit_combo.setEnabled(has_track and not running)
        self.sync_thumbnail_retry()

    def sync_thumbnail_retry(self):
        track_id = self.controller.current_track()
        count = 0
        if track_id and not self.controller.running and not self.controller.downloading_thumbs:
            count = len(self.controller.service.pending_thumbnails(track_id, source_key=self.source_key))
        self.retry_thumbs_btn.setVisible(count > 0)
        if count:
            self.retry_thumbs_btn.setText(f'补下缩略图 ({count})')

    def retry_missing_thumbnails(self):
        self.controller.ensure_missing_thumbnails(self.controller.current_track(), self.source_key, force=True)

    def start_collect(self):
        max_items = self.limit_combo.currentData() if hasattr(self, 'limit_combo') else None
        self.controller.start_collect(self.source_key, max_items=max_items)

    def _populate_combo(self, combo, all_label, values):
        current = combo.currentData()
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(all_label, '')
            for val in values:
                combo.addItem(val, val)
            idx = combo.findData(current)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            combo.blockSignals(False)

    def refresh(self):
        track_id = self.controller.current_track()
        stats = next(
            (item for item in self.controller.service.source_stats(track_id) if item['key'] == self.source_key),
            None,
        )
        runs = self.controller.service.list_runs(track_id, source_key=self.source_key, limit=1)
        self._last_run = runs[0] if runs else None

        stats = stats or {}
        self._exported_count = int(stats.get('exported_notes') or 0)
        last_collected = stats.get('last_collected_at')
        last_str = format_timestamp(last_collected) if last_collected else '尚未采集'
        extra = (
            f" · 最近新增 {stats['last_added']} 条"
            if last_collected and stats.get('last_state') != 'failed'
            else ''
        )
        self.summary_label.setText(
            f"上次采集：{last_str} · 保留 {stats.get('total_notes', 0)} 条"
            f"（未导出 {stats.get('unexported_notes', 0)} 条）{extra}"
        )

        opts = self.controller.service.filter_options(track_id, source_key=self.source_key)
        biz_label = '全部榜单' if self.source_key == 'content_square' else '全部商笔/普笔'
        rank_label = '全部排序' if self.source_key == 'content_square' else '全部榜单'
        self._populate_combo(self.biz_filter, biz_label, opts['biz_types'])
        self._populate_combo(self.content_filter, '全部类型', opts['content_types'])
        self._populate_combo(self.rank_filter, rank_label, opts['rank_types'])

        self.export_latest_btn.setEnabled(bool(self._last_run and self._last_run['added_count'] > 0))
        self.sync_running_state()
        self.reload_view()
        self.controller.ensure_missing_thumbnails(track_id, self.source_key)

    def reload_view(self):
        track_id = self.controller.current_track()
        export_status = self.export_filter.currentData()
        latest_only = export_status == 'latest_run'
        rows = [] if latest_only and not self._last_run else self.controller.service.list_notes(
            track_id,
            source_key=self.source_key,
            run_id=self._last_run['id'] if latest_only else None,
            export_status='all' if latest_only else export_status,
            biz_type=self.biz_filter.currentData() or None,
            content_type=self.content_filter.currentData() or None,
            rank_type=self.rank_filter.currentData() or None,
            keyword=self.search_input.text(),
        )
        # Pre-resolve local thumbnail paths once off the paint path
        svc = self.controller.service
        for row in rows:
            resolved = svc.resolve_thumbnail(row.get('cover_path'))
            row['_thumb_abs'] = str(resolved) if resolved is not None else ''
        self._rows = rows
        self._row_by_id = {row['id']: row for row in rows}
        self._grid_dirty = True
        self._table_dirty = True
        visible_ids = set(self._row_by_id)
        self.checked_ids.intersection_update(visible_ids)
        self._render_active_view()
        self._sync_selection_controls()

    def apply_downloaded_thumbnails(self, saved_pairs):
        """Update newly downloaded thumbnails in-place without rebuilding 300+ list/table items."""
        if not saved_pairs:
            return
        svc = self.controller.service
        changed_any = False
        for row_id, rel_path in saved_pairs:
            row = self._row_by_id.get(row_id)
            if row is None:
                continue
            resolved = svc.resolve_thumbnail(rel_path)
            abs_str = str(resolved) if resolved is not None else ''
            row['cover_path'] = rel_path
            row['_thumb_abs'] = abs_str
            self._thumb_cache.invalidate(abs_str)
            changed_any = True
            if not self._table_dirty and row_id in self._table_row_by_id:
                row_idx = self._table_row_by_id[row_id]
                cell = self.table.item(row_idx, 1)
                if cell is not None and abs_str:
                    pix = self._thumb_cache.get(abs_str, 50, 66)
                    if pix is not None:
                        cell.setText('')
                        cell.setIcon(QIcon(pix))
        if changed_any and self._view_mode == 'grid' and not self._grid_dirty:
            self.card_grid.viewport().update()

    def _render_active_view(self):
        if self._view_mode == 'grid':
            self._render_grid()
        else:
            self._render_table()
        self._sync_view_stack_page()

    def _render_grid(self):
        scroll_val = self.card_grid.verticalScrollBar().value()
        self.card_grid.setUpdatesEnabled(False)
        try:
            self.card_grid.clear()
            for item in self._rows:
                li = QListWidgetItem()
                li.setSizeHint(QSize(CARD_W, CARD_H))
                li.setData(Qt.UserRole, item['id'])
                li.setToolTip(f"{item['title']}\n{item['url']}")
                self.card_grid.addItem(li)
            self._grid_dirty = False
        finally:
            self.card_grid.setUpdatesEnabled(True)
            step = self.card_grid.row_pitch()
            if step > 0:
                self.card_grid.verticalScrollBar().setSingleStep(step)
            self.card_grid.verticalScrollBar().setValue(scroll_val)

    def _render_table(self):
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(self._rows))
            self._table_row_by_id = {}
            for row_idx, item in enumerate(self._rows):
                self._table_row_by_id[item['id']] = row_idx
                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                chk.setCheckState(Qt.Checked if item['id'] in self.checked_ids else Qt.Unchecked)
                chk.setData(Qt.UserRole, item['id'])
                self.table.setItem(row_idx, 0, chk)

                thumb_item = QTableWidgetItem()
                pix = self._thumb_cache.get(item.get('_thumb_abs') or '', 50, 66)
                if pix is not None:
                    thumb_item.setIcon(QIcon(pix))
                else:
                    thumb_item.setText('—')
                    thumb_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row_idx, 1, thumb_item)

                title_item = QTableWidgetItem(item['title'])
                title_item.setToolTip(item['title'])
                self.table.setItem(row_idx, 2, title_item)

                cat = ' · '.join(p for p in (item['biz_type'], item['rank_type']) if p) or '—'
                self.table.setItem(row_idx, 3, QTableWidgetItem(cat))

                ctype_item = QTableWidgetItem(item['content_type'] or '—')
                ctype_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row_idx, 4, ctype_item)

                rank_text = f"No.{item['rank_position']}" if item['rank_position'] else '—'
                rank_item = QTableWidgetItem(rank_text)
                rank_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row_idx, 5, rank_item)

                collected_at = format_timestamp(item['collected_at'])
                export_stamp = item['exported_at']
                time_item = QTableWidgetItem(f'{collected_at}\n已导出' if export_stamp else collected_at)
                if export_stamp:
                    time_item.setForeground(QColor('#1D5E52'))
                    time_item.setToolTip(f'导出时间：{format_timestamp(export_stamp)}')
                self.table.setItem(row_idx, 6, time_item)

                url_item = QTableWidgetItem(item['url'])
                url_item.setToolTip(item['url'])
                self.table.setItem(row_idx, 7, url_item)
            self._table_dirty = False
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)

    def _sync_table_checks(self):
        self.table.blockSignals(True)
        try:
            for row_idx in range(self.table.rowCount()):
                cell = self.table.item(row_idx, 0)
                if cell is None:
                    continue
                row_id = cell.data(Qt.UserRole)
                desired = Qt.Checked if row_id in self.checked_ids else Qt.Unchecked
                if cell.checkState() != desired:
                    cell.setCheckState(desired)
        finally:
            self.table.blockSignals(False)

    def _sync_selection_controls(self):
        n_checked = len(self.checked_ids)
        total = len(self._rows)
        export_status = self.export_filter.currentData()
        count_text = f'当前显示 {total} 条'
        if n_checked:
            count_text += f' · 已勾选 {n_checked} 条'
        elif not total and export_status == 'unexported' and self._exported_count:
            count_text = f'当前筛选下未导出 0 条 · 历史已导出 {self._exported_count} 条，可切换筛选查看'
        self.count_label.setText(count_text)
        self.delete_btn.setText(f'删除勾选 ({n_checked})' if n_checked else '删除勾选')
        self.delete_btn.setEnabled(n_checked > 0)
        self.clear_check_btn.setVisible(n_checked > 0)
        restoring = export_status == 'exported'
        self.mark_exported_btn.setText('恢复未导出' if restoring else '标记已导出')
        self.mark_exported_btn.setEnabled(bool(self._export_status_rows()))
        if n_checked:
            self.export_view_btn.setText(f'导出勾选 ({n_checked})')
        elif export_status == 'unexported':
            self.export_view_btn.setText(f'导出 Excel ({total})' if total else '导出 Excel')
        else:
            self.export_view_btn.setText(f'导出当前 ({total})' if total else '导出当前')
        self.export_view_btn.setEnabled(total > 0)

    def _on_card_clicked(self, list_item):
        row_id = list_item.data(Qt.UserRole)
        if not isinstance(row_id, str) or row_id not in self._row_by_id:
            return
        if row_id in self.checked_ids:
            self.checked_ids.remove(row_id)
        else:
            self.checked_ids.add(row_id)
        self.card_grid.viewport().update()
        self._sync_selection_controls()

    def _on_card_double_clicked(self, list_item):
        row_id = list_item.data(Qt.UserRole)
        row = self._row_by_id.get(row_id) if isinstance(row_id, str) else None
        if isinstance(row, dict) and row.get('url'):
            self.controller.open_url(row['url'])

    def _on_table_item_changed(self, item):
        if item.column() != 0:
            return
        row_id = item.data(Qt.UserRole)
        if not row_id:
            return
        if item.checkState() == Qt.Checked:
            self.checked_ids.add(row_id)
        else:
            self.checked_ids.discard(row_id)
        self._sync_selection_controls()

    def clear_checks(self):
        self.checked_ids.clear()
        if self._view_mode == 'grid':
            self.card_grid.viewport().update()
        else:
            self._sync_table_checks()
        self._sync_selection_controls()

    def _checked_rows(self):
        return [item for item in self._rows if item['id'] in self.checked_ids]

    def _export_status_rows(self):
        restoring = self.export_filter.currentData() == 'exported'
        candidates = self._checked_rows() if self.checked_ids else self._rows
        return [row for row in candidates if bool(row['exported_at']) == restoring]

    def change_export_status(self):
        rows = self._export_status_rows()
        if not rows:
            return
        track_id = rows[0]['track_id']
        restoring = self.export_filter.currentData() == 'exported'
        action = '恢复未导出' if restoring else '标记已导出'
        if not self.checked_ids and QMessageBox.question(
            self, action, f'确定将当前筛选中的 {len(rows)} 条笔记{action}吗？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        service = self.controller.service
        update = service.clear_exported if restoring else service.mark_exported
        try:
            count = update(track_id, [row['id'] for row in rows])
        except Exception as exc:
            QMessageBox.warning(self, f'{action}失败', str(exc))
            return
        self.controller.refresh_all_pages()
        result = f'已将 {count} 条笔记恢复为未导出' if restoring else f'已将 {count} 条笔记标记为已导出'
        self.controller.host.status.setText(result)

    def export_latest_run(self):
        if not self._last_run:
            return
        self.controller.export_run_excel(self._last_run)

    def export_current_or_checked(self):
        checked = self._checked_rows()
        rows = checked if checked else list(self._rows)
        if not rows:
            QMessageBox.information(self, '暂无数据', '当前没有可导出的笔记记录。')
            return
        tag = f'已勾选{len(rows)}条' if checked else f'筛选{len(rows)}条'
        self.controller.prompt_export_excel(
            rows,
            default_prefix=f"{self.controller.current_track_name()}-{self.source['name']}-{tag}",
        )

    def delete_checked(self):
        checked = self._checked_rows()
        if not checked:
            QMessageBox.information(self, '未勾选记录', '请先单击卡片或勾选要删除的笔记。')
            return
        if QMessageBox.question(
            self,
            '确认删除不符合要求的笔记',
            f'确定删除勾选的 {len(checked)} 条笔记吗？\n'
            '删除后会清理本地缩略图并从列表和导出中移除，且本赛道后续采集到相同笔记时会自动跳过。',
        ) != QMessageBox.Yes:
            return
        track_id = self.controller.current_track()
        self.controller.service.delete_notes(track_id, [row['id'] for row in checked])
        self.checked_ids.clear()
        self.controller.refresh_all_pages()

    def open_item_link(self, item):
        row_idx = item.row()
        if 0 <= row_idx < len(self._rows):
            url = self._rows[row_idx].get('url')
            if url:
                self.controller.open_url(url)


class PeerPlaceholderPage(QWidget):
    """Clean placeholder page for the 5 upcoming source pages."""

    def __init__(self, controller, source):
        super().__init__()
        self.controller = controller
        self.source = source
        self.setObjectName('peerPage')
        self.setStyleSheet(PEER_STYLE)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName('peerCard')
        cv = QVBoxLayout(card)
        cv.setContentsMargins(24, 22, 24, 22)
        cv.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel(source['name'])
        title.setObjectName('peerSectionTitle')
        head.addWidget(title)
        pill = QLabel('待接入自动采集')
        pill.setObjectName('peerPillPending')
        head.addWidget(pill)
        head.addStretch()
        cv.addLayout(head)

        desc = QLabel(source['description'])
        desc.setWordWrap(True)
        cv.addWidget(desc)

        url_label = QLabel(f"入口地址：{source['url']}")
        url_label.setObjectName('peerStatLabel')
        url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cv.addWidget(url_label)

        self.stat_label = QLabel('上次采集：尚未采集')
        self.stat_label.setObjectName('peerStatLabel')
        cv.addWidget(self.stat_label)

        actions = QHBoxLayout()
        _make_button(f"打开{source['name']}网页", lambda: self.controller.open_url(source['url']), actions, obj_name='peerPrimary')
        _make_button('返回采集总览', lambda: self.controller.host.navigate('采集总览'), actions)
        actions.addStretch()
        cv.addLayout(actions)

        root.addWidget(card)
        root.addStretch()

    def refresh(self):
        track_id = self.controller.current_track()
        stats = next(
            (item for item in self.controller.service.source_stats(track_id) if item['key'] == self.source['key']),
            None,
        )
        if stats and stats['last_collected_at']:
            self.stat_label.setText(
                f"上次采集：{format_timestamp(stats['last_collected_at'])} · 保留 {stats['total_notes']} 条"
            )
        else:
            self.stat_label.setText('上次采集：尚未采集（待后续版本接入自动采集）')


class PeerCollectionController(QWidget):
    """Owns the batch collection pages and Edge collection jobs."""

    thumbs_progress = Signal(object, str, int, int, int, object)
    thumbs_finished = Signal(object, str, dict)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.service = PeerCollection(host.service)
        self.job = None
        self.active_source = None
        self.active_track = None
        self._thumb_stop = Event()
        self._thumb_thread = None
        self._thumb_track = None
        self._thumb_base_msg = ''
        self._thumb_queue = []
        self._suppress_auto_thumbs = False

        self.overview_page = PeerOverviewPage(self)
        self.source_pages = {}
        from .bit_collection_ui import BitCollectionPage
        self.pages = {'采集总览': self.overview_page, '比特采集管理': BitCollectionPage(self)}
        for src in SOURCES:
            if src['supported']:
                page = PeerSourcePage(self, src)
            else:
                page = PeerPlaceholderPage(self, src)
            self.source_pages[src['key']] = page
            self.pages[src['name']] = page

        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.poll)

        self.thumbs_progress.connect(self._on_thumbs_progress)
        self.thumbs_finished.connect(self._on_thumbs_finished)

    @property
    def running(self):
        return self.job is not None

    @property
    def downloading_thumbs(self):
        return self._thumb_thread is not None

    def current_track(self):
        return self.host.current_track()

    def current_track_name(self):
        idx = self.host.tracks.currentIndex()
        return self.host.tracks.itemText(idx) if idx >= 0 else '未选择赛道'

    def open_url(self, url):
        QDesktopServices.openUrl(QUrl(url))

    def configure_edge(self):
        if hasattr(self.host, 'qianfan'):
            self.host.qianfan.configure()

    def _stop_thumbnails(self):
        self._thumb_stop.set()
        self._thumb_queue.clear()
        thread = self._thumb_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thumb_thread = None
        self._thumb_track = None

    def reset_for_library(self):
        self.cancel_collect(silent=True)
        self._stop_thumbnails()
        self.service = PeerCollection(self.host.service)
        for page in self.source_pages.values():
            if isinstance(page, PeerSourcePage):
                page._thumb_cache.clear()
                page.checked_ids.clear()
        self.refresh_all_pages()

    def refresh_page(self, name):
        if self.service.library is not self.host.service:
            self.service = PeerCollection(self.host.service)
        page = self.pages.get(name)
        if page is not None and hasattr(page, 'refresh'):
            page.refresh()

    def refresh_all_pages(self):
        if self.service.library is not self.host.service:
            self.service = PeerCollection(self.host.service)
        for page in self.pages.values():
            if hasattr(page, 'refresh'):
                page.refresh()

    def start_thumbnail_download(self, track_id, source_key, items, *, base_message=''):
        if not track_id or not items:
            return
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            return
        if self.downloading_thumbs:
            for index, (queued_track, queued_source, queued_items, queued_message) in enumerate(self._thumb_queue):
                if (queued_track, queued_source) == (track_id, source_key):
                    merged = {row['id']: row for row in (*queued_items, *items)}
                    self._thumb_queue[index] = (track_id, source_key, list(merged.values()), base_message or queued_message)
                    break
            else:
                self._thumb_queue.append((track_id, source_key, list(items), base_message))
            return
        self._thumb_stop = Event()
        self._thumb_track = track_id
        self._thumb_base_msg = base_message
        stop_event = self._thumb_stop
        service = self.service
        page = self.source_pages.get(source_key)
        if isinstance(page, PeerSourcePage) and track_id == self.current_track() and source_key != self.active_source:
            prefix = f'{base_message} · ' if base_message else ''
            page.set_banner(f'{prefix}正在下载缩略图 0 / {len(items)}…', tone='running')
            page.set_progress(0, len(items))

        def worker():
            def on_prog(done, total, downloaded, failed, saved_pairs=()):
                if not stop_event.is_set():
                    self.thumbs_progress.emit(stop_event, source_key, done, total, downloaded, saved_pairs)

            try:
                res = service.download_thumbnails(track_id, items, on_progress=on_prog, stop_event=stop_event)
            except Exception:
                res = {'downloaded': 0, 'failed': len(items)}
            if not stop_event.is_set():
                self.thumbs_finished.emit(stop_event, source_key, res)

        self._thumb_thread = Thread(target=worker, daemon=True, name='peer-thumb-loader')
        self._thumb_thread.start()
        self._sync_thumbnail_retries()

    def _sync_thumbnail_retries(self):
        for page in self.source_pages.values():
            if isinstance(page, PeerSourcePage):
                page.sync_thumbnail_retry()

    def ensure_missing_thumbnails(self, track_id, source_key, *, force=False):
        if (
            (self._suppress_auto_thumbs and not force)
            or not track_id
            or self.downloading_thumbs
            or self.running
            or os.environ.get('XHS_OFFLINE_SERVICES') == '1'
        ):
            return
        missing = self.service.pending_thumbnails(track_id, source_key=source_key)
        if missing:
            self.start_thumbnail_download(track_id, source_key, missing, base_message='正在补全缩略图')

    def _on_thumbs_progress(self, stop_event, source_key, done, total, downloaded, saved_pairs):
        if stop_event is not self._thumb_stop or stop_event.is_set() or self._thumb_track != self.current_track():
            return
        page = self.source_pages.get(source_key)
        if isinstance(page, PeerSourcePage):
            if source_key != self.active_source:
                prefix = f'{self._thumb_base_msg} · ' if self._thumb_base_msg else ''
                pct = int(done * 100 / total) if total else 0
                page.set_banner(f'{prefix}正在下载缩略图 {done} / {total}（{pct}%，已就绪 {downloaded} 张）…', tone='running')
                page.set_progress(done, total)
            page.apply_downloaded_thumbnails(saved_pairs)

    def _on_thumbs_finished(self, stop_event, source_key, result):
        if stop_event is not self._thumb_stop or stop_event.is_set():
            return
        track_id = self._thumb_track
        self._thumb_thread = None
        self._thumb_track = None
        page = self.source_pages.get(source_key)
        if isinstance(page, PeerSourcePage) and track_id == self.current_track() and source_key != self.active_source:
            prefix = f'{self._thumb_base_msg} · ' if self._thumb_base_msg else ''
            downloaded = result.get('downloaded', 0)
            failed = result.get('failed', 0)
            tail = f'缩略图已下载 {downloaded} 张' + (f'（{failed} 张跳过）' if failed else '')
            page.set_banner(f'{prefix}{tail}。可直接在图墙中单击勾选不需要的笔记删除。', tone='idle')
            page.set_progress(None, None)
            if page._view_mode == 'grid':
                page.card_grid.viewport().update()
        if self._thumb_queue:
            next_track, next_source, items, base_message = self._thumb_queue.pop(0)
            self.start_thumbnail_download(next_track, next_source, items, base_message=base_message)
        else:
            self._sync_thumbnail_retries()

    def start_collect(self, source_key, *, max_items=None):
        if self.running:
            return
        track_id = self.current_track()
        if not track_id:
            QMessageBox.warning(self.host, '请先选择赛道', '请先在右上角选择一个赛道后再开始采集。')
            return
        page = self.source_pages.get(source_key)
        settings = self.host.qianfan.settings() if hasattr(self.host, 'qianfan') else {}
        try:
            job = edge.enqueue_peer_collect(source_key, settings, max_items=max_items)
        except Exception as exc:
            if isinstance(page, PeerSourcePage):
                page.set_banner(f'无法启动采集：{exc}', tone='error')
            else:
                QMessageBox.warning(self.host, '无法启动采集', str(exc))
            return

        self.job = job
        self.active_source = source_key
        self.active_track = track_id
        if isinstance(page, PeerSourcePage):
            name = SOURCE_BY_KEY[source_key]['name']
            page.set_banner(f'已向 Edge「小红书助手」扩展发送采集指令，正在读取「{name}」页面…', tone='running')
            page.set_progress(0, 0)
            page.sync_running_state()
        self._sync_thumbnail_retries()
        self.timer.start()

    def cancel_collect(self, silent=False):
        if not self.job:
            return
        job = self.job
        source_key = self.active_source
        if not silent:
            if not job.get('stop_deadline'):
                try:
                    edge.peer_stop_path(edge.mailbox(), job['id']).touch()
                except OSError as exc:
                    page = self.source_pages.get(source_key)
                    if isinstance(page, PeerSourcePage):
                        page.set_banner(f'发送停止指令失败：{exc}', tone='error')
                    return
                job['stop_deadline'] = monotonic() + 20
            page = self.source_pages.get(source_key)
            if isinstance(page, PeerSourcePage):
                page.set_banner('正在停止采集并保存已完成的页面…', tone='running')
                page.sync_running_state()
            self.poll()
            return
        edge.release_peer_collect(job)
        self.timer.stop()
        self.job = None
        self.active_source = None
        self.active_track = None
        page = self.source_pages.get(source_key)
        if isinstance(page, PeerSourcePage):
            page.set_progress(None, None)
            page.sync_running_state()

    def poll(self):
        if not self.job:
            self.timer.stop()
            return
        job = self.job
        source_key = self.active_source
        track_id = self.active_track
        page = self.source_pages.get(source_key)

        progress = edge.read_peer_progress(job['id'])
        if progress and not job.get('stop_deadline') and isinstance(page, PeerSourcePage):
            msg = str(progress.get('message') or '').strip()
            if msg:
                page.set_banner(msg, tone='running')
            p_cur = progress.get('page')
            p_tot = progress.get('pageCount')
            if isinstance(p_cur, int) and isinstance(p_tot, int) and p_tot > 0:
                page.set_progress(p_cur, p_tot)
            elif isinstance(progress.get('collected'), int):
                collected, target = progress['collected'], progress.get('target')
                if isinstance(target, int) and target > 0:
                    page.set_progress(min(collected, target), target)
                else:
                    page.set_progress(0, 0)

        result = edge.read_peer_result(job['id'])
        if result is not None:
            checkpoint = (progress or {}).get('checkpoint')
            if source_key == 'content_square' and result.get('interrupted') and checkpoint:
                reason = result.get('reason') or '内容广场采集断开连接。'
                result = {**checkpoint, 'reason': f'{reason} 已保留上次进度中的笔记。'}
            self._finish_job(job, source_key, track_id, result)
            return
        if job.get('stop_deadline') and monotonic() >= job['stop_deadline']:
            checkpoint = (progress or {}).get('checkpoint') or {
                'state': 'failed', 'reason': '已停止采集，尚未收到可保存的页面。'}
            self._finish_job(job, source_key, track_id, checkpoint)
            return

        expires = edge.peer_job_expiration(edge.mailbox(), job)
        if expires and datetime.now(BEIJING) >= expires:
            if (progress or {}).get('checkpoint'):
                self._finish_job(job, source_key, track_id, progress['checkpoint'])
                return
            name = SOURCE_BY_KEY[source_key]['name']
            self._finish_job(
                job,
                source_key,
                track_id,
                {
                    'state': 'failed',
                    'reason': f'等待 Edge 扩展响应超时。请确认 Edge 已打开「{name}」页且「小红书助手」扩展已重载并绑定。',
                },
            )

    def _finish_job(self, job, source_key, track_id, result):
        self.timer.stop()
        self.job = None
        self.active_source = None
        self.active_track = None
        page = self.source_pages.get(source_key)

        is_square = source_key == 'content_square'
        summary = None
        try:
            if not (is_square and result.get('state') == 'failed'):
                summary = self.service.record_result(track_id, source_key, result)
        except Exception as exc:
            result_path = edge.peer_result_path(edge.mailbox(), job['id'])
            if not result_path.exists():
                edge.write_json(result_path, result)
            if isinstance(page, PeerSourcePage):
                page.set_progress(None, None)
                page.set_banner(f'保存采集结果失败：{exc}', tone='error')
                page.sync_running_state()
            return
        finally:
            edge.release_peer_collect(job)

        try:
            edge.peer_result_path(edge.mailbox(), job['id']).unlink(missing_ok=True)
        except OSError:
            pass
        base_msg = ''
        if isinstance(page, PeerSourcePage):
            page.set_progress(None, None)
            if summary is None or summary['state'] == 'failed':
                message = result.get('reason') if summary is None else summary['message']
                page.set_banner(f"采集未完成：{message or '未知错误'}", tone='error')
            else:
                tag = f"（{summary['filter_summary']}）" if summary['filter_summary'] else ''
                prefix = '采集完成' if summary['state'] == 'complete' else '部分采集完成'
                base_msg = (
                    f"{prefix}{tag}：共扫描 {summary['scanned']} 条，新增 {summary['added']} 条，跳过重复 {summary['skipped']} 条"
                )
                if summary.get('healed_thumbs'):
                    base_msg += f"，补全封面 {summary['healed_thumbs']} 条"
                missing = summary.get('missing_cover_urls', 0)
                if 0 < missing < summary['scanned']:
                    base_msg += f'，另有 {missing} 条未获取到封面地址（可稍后重采补全，不会重复入库）'
                if summary['message'] and (summary['state'] == 'partial' or (is_square and not summary['scanned'])):
                    base_msg += f"。{summary['message'].rstrip('。')}"
                if missing >= summary['scanned'] > 0:
                    if is_square:
                        page.set_banner(base_msg + '。这些卡片的封面尚未加载，可在封面显示后重新采集补全。', tone='idle')
                    else:
                        page.set_banner(
                            base_msg + '。未获取到缩略图地址：请先在 Edge 重载「小红书助手」扩展并刷新「笔记经营」网页，再重新点击一次「开始采集」即可自动补全缩略图（不会重复入库）。',
                            tone='error',
                        )
                else:
                    page.set_banner(base_msg + '。', tone='idle')
        if summary is None:
            if isinstance(page, PeerSourcePage):
                page.sync_running_state()
            self._sync_thumbnail_retries()
            return
        self._suppress_auto_thumbs = True
        try:
            self.refresh_all_pages()
        finally:
            self._suppress_auto_thumbs = False
        thumb_rows = summary.get('thumb_rows') or []
        if thumb_rows:
            self.start_thumbnail_download(track_id, source_key, thumb_rows, base_message=base_msg)

    def export_run_excel(self, run):
        track_id = run.get('track_id') or self.current_track()
        rows = self.service.list_notes(track_id, run_id=run['id'])
        if not rows:
            QMessageBox.information(self.host, '暂无可导出记录', '该批次没有保留的可导出笔记（可能已全部删除）。')
            return
        src_name = SOURCE_BY_KEY.get(run.get('source_key'), {}).get('name', '采集')
        stamp = format_timestamp(run.get('collected_at')).replace(':', '').replace(' ', '_')
        self.prompt_export_excel(rows, default_prefix=f'{self.current_track_name()}-{src_name}-新增{len(rows)}条-{stamp}')

    def prompt_export_excel(self, rows, *, default_prefix='采集笔记'):
        if not rows:
            QMessageBox.information(self.host, '暂无数据', '没有可导出的笔记记录。')
            return
        safe_name = ''.join(ch if ch not in r'\/:*?"<>|' else '_' for ch in default_prefix).strip('._ ') or '采集笔记'
        stamp = datetime.now(BEIJING).strftime('%Y%m%d-%H%M')
        suggested = str(Path.home() / 'Desktop' / f'{safe_name}-{stamp}.xlsx')
        destination, _ = QFileDialog.getSaveFileName(
            self.host,
            '导出采集笔记（两列：笔记标题 + 跳转链接）',
            suggested,
            'Excel 文件 (*.xlsx)',
        )
        if not destination:
            return
        if not destination.lower().endswith('.xlsx'):
            destination += '.xlsx'
        try:
            export_notes_excel(rows, destination)
        except Exception as exc:
            QMessageBox.warning(self.host, '导出失败', str(exc))
            return
        track_id = rows[0].get('track_id') or self.current_track()
        row_ids = [row['id'] for row in rows if row.get('id')]
        try:
            marked = self.service.mark_exported(track_id, row_ids)
        except Exception as exc:
            self.host.status.setText(f'已导出 {len(rows)} 条笔记到 {destination}，更新导出状态失败')
            QMessageBox.warning(self.host, '更新导出状态失败', str(exc))
            return
        self.refresh_all_pages()
        self.host.status.setText(f'已导出 {len(rows)} 条笔记到 {destination}，其中 {marked} 条已标记为已导出')

    def shutdown(self):
        self.pages['比特采集管理'].shutdown()
        self.cancel_collect(silent=True)
        self._stop_thumbnails()
