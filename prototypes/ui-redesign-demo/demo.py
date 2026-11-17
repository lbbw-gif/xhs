"""小红书助手 · 原生 Qt 界面 Demo。

纯本地模拟：不连接 AI、图片引擎、正式数据库或正式素材。
界面使用 PySide6，白底、黑灰单色，不加载网页或外部资源。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

STATE_VERSION = 2
APP_TITLE = '小红书助手 · 界面 Demo（原生 Qt／模拟数据）'
INK = '#1f1f1f'
MUTED = '#6f6f6f'
FAINT = '#9b9b9b'
LINE = '#e4e4e4'
ERROR = '#b42318'
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = PROJECT_ROOT / 'artifacts' / 'ui-redesign-demo'

QSS = '''
QWidget {background:#ffffff;color:#1f1f1f;font-family:"Microsoft YaHei UI","Microsoft YaHei";font-size:13px;}
QMainWindow {background:#ffffff;}
QFrame#topbar {background:#ffffff;border-bottom:1px solid #d8d8d8;}
QFrame#notebar {background:#ffffff;}
QFrame#dock {background:#ffffff;border-top:1px solid #d8d8d8;}
QFrame#rail {background:#ffffff;border-right:1px solid #d8d8d8;}
QFrame#hline {background:#e8e8e8;min-height:1px;max-height:1px;border:0;}
QLabel {background:transparent;}
QLabel#brand {font-size:16px;font-weight:600;}
QLabel#brandSub,QLabel#muted,QLabel#tiny {color:#6f6f6f;}
QLabel#tiny {font-size:11px;}
QLabel#noteTitle {font-size:20px;font-weight:600;}
QLabel#pageTitle {font-size:18px;font-weight:600;}
QLabel#section {font-size:14px;font-weight:600;}
QLabel#error {color:#b42318;}
QLabel#badge {border:1px solid #e2e2e2;border-radius:10px;padding:3px 8px;color:#555;font-size:11px;}
QLabel#review {color:#555;font-size:11px;}
QLabel#chip {border:1px solid #e4e4e4;border-radius:10px;padding:3px 8px;color:#555;font-size:11px;}
QPushButton {background:#ffffff;border:1px solid #cfcfcf;border-radius:6px;padding:6px 12px;min-height:20px;}
QPushButton:hover {background:#f5f5f5;border-color:#bdbdbd;}
QPushButton:pressed {background:#efefef;}
QPushButton:focus {border:1px solid #1f1f1f;}
QPushButton:disabled {color:#a2a2a2;border-color:#ededed;background:#fafafa;}
QPushButton#primary {background:#1f1f1f;color:#ffffff;border-color:#1f1f1f;font-weight:600;font-size:13px;padding:10px 20px;}
QPushButton#primary:hover {background:#000000;}
QPushButton#primary:disabled {background:#ececec;color:#999999;border-color:#ececec;}
QPushButton#ghost {border-color:transparent;background:transparent;color:#555555;padding:5px 8px;}
QPushButton#ghost:hover {background:#f5f5f5;}
QPushButton#action {background:#ffffff;border-color:#b9b9b9;color:#1f1f1f;font-weight:600;padding:6px 12px;}
QPushButton#action:hover {background:#f4f4f4;border-color:#1f1f1f;}
QPushButton#action:checked {background:#f0f0f0;border-color:#1f1f1f;}
QPushButton#link {border-color:transparent;background:transparent;color:#3f3f3f;padding:4px 6px;}
QPushButton#link:hover {background:#f5f5f5;color:#1f1f1f;}
QPushButton#link:checked {background:#efefef;color:#1f1f1f;}
QPushButton#danger {color:#b42318;border-color:#e4c7c4;background:#ffffff;}
QPushButton#danger:hover {background:#faf6f6;}
QPushButton#step {border:0;border-bottom:2px solid transparent;border-radius:0;padding:6px 10px;background:transparent;color:#777777;text-align:left;}
QPushButton#step:checked {color:#1f1f1f;border-bottom:2px solid #1f1f1f;font-weight:600;}
QPushButton#tab {border:0;border-bottom:2px solid transparent;border-radius:0;padding:8px 10px;background:transparent;color:#777777;}
QPushButton#tab:checked {color:#1f1f1f;border-bottom:2px solid #1f1f1f;font-weight:600;}
QPushButton#filter {border:0;background:transparent;color:#777777;padding:5px 7px;border-radius:4px;}
QPushButton#filter:checked {background:#f3f3f3;color:#1f1f1f;font-weight:600;}
QPushButton#mode {padding:4px 10px;min-height:18px;}
QPushButton#mode:checked {background:#f3f3f3;border-color:#1f1f1f;font-weight:600;}
QPushButton#chip {border:1px solid #e4e4e4;border-radius:10px;padding:3px 8px;color:#555555;font-size:11px;}
QPushButton#chip:hover {background:#f7f7f7;color:#1f1f1f;}
QPushButton#previewThumb {padding:3px;border:1px solid #e4e4e4;}
QPushButton#previewThumb:checked {border:2px solid #1f1f1f;}
QLineEdit,QTextEdit,QComboBox {background:#ffffff;border:1px solid #d8d8d8;border-radius:5px;padding:6px;selection-background-color:#e9e9e9;}
QLineEdit:focus,QTextEdit:focus,QComboBox:focus {border-color:#1f1f1f;}
QLineEdit#titleEdit {border:0;font-size:24px;font-weight:600;padding:6px 2px;}
QTextEdit#bodyEdit {border:0;font-size:14px;padding:6px 2px;}
QListWidget {border:0;background:#ffffff;outline:0;selection-background-color:#f5f5f5;selection-color:#1f1f1f;}
QListWidget::item {border-bottom:1px solid #f0f0f0;padding:6px;}
QListWidget::item:selected,QListWidget::item:selected:active,QListWidget::item:selected:!active {background:#f5f5f5;color:#1f1f1f;}
QFrame#card {background:#ffffff;border:1px solid #d9d9d9;border-radius:8px;}
QFrame#paper {background:#ffffff;border:1px solid #d9d9d9;border-radius:8px;}
QFrame#errorBox {background:#ffffff;border:1px solid #e4c7c4;border-left:3px solid #b42318;border-radius:4px;}
QFrame#noticeBox {background:#ffffff;border:1px solid #e6e6e6;border-radius:6px;}
QLabel#photo {background:#f7f7f7;border:1px solid #cfcfcf;border-radius:6px;}
QListWidget#film {background:#f7f7f7;border:1px solid #dcdcdc;border-radius:6px;padding:4px;}
QProgressBar {border:0;background:#ededed;height:4px;border-radius:2px;}
QProgressBar::chunk {background:#1f1f1f;border-radius:2px;}
QScrollArea {border:0;background:#ffffff;}
QScrollArea>QWidget>QWidget {background:#ffffff;}
QMenu {background:#ffffff;border:1px solid #dddddd;padding:4px;}
QMenu::item {padding:6px 22px 6px 10px;border-radius:4px;}
QMenu::item:selected {background:#f4f4f4;}
QCheckBox {spacing:6px;}
QComboBox QAbstractItemView {background:#ffffff;border:1px solid #dddddd;selection-background-color:#f0f0f0;}
'''


def now_text() -> str:
    return datetime.now().strftime('%H:%M')


def today_time() -> str:
    return f'今天 {now_text()}'


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


def line() -> QFrame:
    widget = QFrame()
    widget.setObjectName('hline')
    widget.setFixedHeight(1)
    return widget


def label(text: str = '', name: str | None = None, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(wrap)
    if name:
        widget.setObjectName(name)
    return widget


def button(text: str, slot, name: str | None = None, checkable: bool = False) -> QPushButton:
    widget = QPushButton(text)
    widget.setCheckable(checkable)
    if name:
        widget.setObjectName(name)
    widget.clicked.connect(slot)
    return widget


# ---------------------------------------------------------------------------
# 本地占位图：白底黑灰线稿，不用彩色素材
# ---------------------------------------------------------------------------

PHOTO_CACHE: dict[tuple[int, str], QPixmap] = {}


def make_photo(index: int, variant: str = 'original') -> QPixmap:
    key = (index, variant)
    if key in PHOTO_CACHE:
        return PHOTO_CACHE[key]
    pixmap = QPixmap(720, 960)
    pixmap.fill(QColor('#ffffff'))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QPen(QColor('#eeeeee'), 2))
    painter.drawRoundedRect(QRectF(50, 50, 620, 860), 18, 18)
    painter.setPen(QPen(QColor('#e3e3e3'), 2))
    painter.drawArc(QRectF(145, 130, 430, 620), 0, 180 * 16)
    painter.setPen(QPen(QColor('#f0f0f0'), 1))
    painter.drawEllipse(QPointF(360, 820), 215, 18)

    painter.save()
    painter.translate(360, 265)
    painter.setPen(QPen(QColor('#2a2a2a'), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    painter.drawArc(QRectF(-26, -8, 52, 62), 30 * 16, 220 * 16)
    painter.drawLine(0, 50, 0, 140)

    if index == 0:
        painter.setBrush(QColor('#dedede'))
        painter.drawEllipse(QPointF(0, 208), 58, 58)
        painter.setBrush(QColor('#eeeeee'))
        painter.drawEllipse(QPointF(0, 330), 48, 48)
        painter.setBrush(QColor('#d5d5d5'))
        painter.drawEllipse(QPointF(0, 430), 36, 36)
        painter.setPen(QPen(QColor('#ffffff'), 6, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(QRectF(-42, 168, 84, 84), 25 * 16, 95 * 16)
    elif index == 1:
        painter.setBrush(QColor('#ececec'))
        painter.setPen(QPen(QColor('#333333'), 3))
        for angle, center in ((0, (0, 250)), (120, (-52, 320)), (240, (52, 320)), (0, (0, 380))):
            painter.save()
            painter.translate(center[0], center[1])
            painter.rotate(angle)
            painter.drawEllipse(QRectF(-46, -26, 92, 52))
            painter.restore()
        painter.setBrush(QColor('#cfcfcf'))
        painter.drawEllipse(QPointF(0, 315), 20, 20)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor('#555555'), 2))
        painter.drawLine(0, 360, 0, 445)
    else:
        painter.setBrush(QColor('#ededed'))
        painter.setPen(QPen(QColor('#333333'), 3))
        path = QPainterPath()
        path.moveTo(20, 180)
        path.cubicTo(-70, 255, -75, 390, 18, 470)
        path.cubicTo(-30, 390, -30, 280, 20, 180)
        painter.drawPath(path)
        painter.setBrush(QColor('#d6d6d6'))
        painter.drawEllipse(QPointF(30, 470), 18, 18)
        painter.setBrush(QColor('#f4f4f4'))
        painter.drawEllipse(QPointF(30, 540), 7, 7)

    painter.restore()

    painter.setFont(QFont('Microsoft YaHei', 11))
    painter.setPen(QColor('#8c8c8c'))
    names = {'original': '原图', 'result': '成品', 'clean': '已清理'}
    painter.drawText(QRectF(80, 860, 560, 30), Qt.AlignLeft | Qt.AlignVCenter,
                     f'模拟占位图 · {names.get(variant, "原图")} {index + 1:02d}')

    if variant == 'result':
        painter.save()
        painter.translate(360, 500)
        painter.rotate(-24)
        painter.setFont(QFont('Microsoft YaHei', 42, QFont.Bold))
        painter.setPen(QColor(40, 40, 40, 26))
        painter.drawText(QRectF(-240, -60, 480, 120), Qt.AlignCenter, 'SAMPLE')
        painter.restore()
    if variant == 'clean':
        painter.setFont(QFont('Microsoft YaHei', 11))
        painter.setPen(QColor('#666666'))
        painter.drawText(QRectF(80, 895, 560, 28), Qt.AlignLeft | Qt.AlignVCenter, '去暗水印模拟结果 · 无水印')
    painter.end()
    PHOTO_CACHE[key] = pixmap
    return pixmap


def thumb_for(item: dict) -> QPixmap:
    index = item['index']
    if item['status'] == 'done':
        variant = 'clean' if item.get('clean') else 'result'
        base = make_photo(index, variant)
    elif item['status'] == 'failed':
        base = make_photo(index, 'original').copy()
        painter = QPainter(base)
        painter.fillRect(base.rect(), QColor(255, 255, 255, 185))
        painter.setFont(QFont('Microsoft YaHei', 12))
        painter.setPen(QColor('#777777'))
        painter.drawText(base.rect(), Qt.AlignCenter, '生成中断')
        painter.end()
    else:
        base = make_photo(index, 'original').copy()
        painter = QPainter(base)
        painter.fillRect(base.rect(), QColor(255, 255, 255, 185))
        painter.setFont(QFont('Microsoft YaHei', 12))
        painter.setPen(QColor('#8a8a8a'))
        painter.drawText(base.rect(), Qt.AlignCenter, '待生成')
        painter.end()
    return base.scaled(120, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)


# ---------------------------------------------------------------------------
# 模拟数据与审核快照
# ---------------------------------------------------------------------------

SOURCE_A = {
    'title': '夏末的云，落在耳畔',
    'body': '轻一点的银，适合把夏天戴在耳边。\n\n云朵轮廓不夸张，通勤和约会都能戴。',
    'topics': ['耳饰分享', '夏日穿搭', '银饰'],
}
CANDIDATE_A = {
    'title': '夏末的云，落在耳畔',
    'body': '轻一点的银，像把夏天收在耳边。\n\n云朵轮廓不夸张，通勤、约会都合适。',
    'topics': ['耳饰分享', '夏日穿搭', '银饰', '小众设计'],
}
SOURCE_B = {
    'title': '把温柔戴在耳垂上',
    'body': '珍珠不需要很多，一颗就够。\n\n暖金色耳钩把光收得很柔和，搭针织和衬衫都好看。',
    'topics': ['珍珠耳饰', '通勤穿搭', '温柔风'],
}
CANDIDATE_B = {
    'title': '把温柔戴在耳垂上',
    'body': '珍珠不用多，一颗就够。\n\n暖金耳钩把光收得很柔和，搭针织、衬衫都好看。',
    'topics': ['珍珠耳饰', '通勤穿搭', '温柔风', '耳饰分享'],
}
SOURCE_C = {
    'title': '山茶花开在耳边',
    'body': '白色山茶花停在耳垂上，像把春天留了一小块。\n\n花瓣有层次，但整体很轻。',
    'topics': ['山茶花', '耳饰分享', '春日穿搭'],
}
CANDIDATE_C = {
    'title': '山茶花开在耳边',
    'body': '白色山茶花停在耳垂上，像把春天留了一小块。\n\n花瓣有层次，但整体很轻，走路时会轻轻晃。',
    'topics': ['山茶花', '耳饰分享', '春日穿搭', '手工感'],
}
SOURCE_D = {
    'title': '月光落在耳畔',
    'body': '银色弯月贴着耳垂，光一动，轮廓就亮起来。\n\n不抢衣服的风头，适合安静的晚上。',
    'topics': ['月光耳饰', '银色系', '约会穿搭'],
}
CANDIDATE_D = {
    'title': '月光落在耳畔',
    'body': '银色弯月贴着耳垂，光一动，轮廓就亮起来。\n\n不抢衣服的风头，适合安静的晚上，也适合一件简单的白衬衫。',
    'topics': ['月光耳饰', '银色系', '约会穿搭', '极简配饰'],
}


def copy_hash(task: dict) -> str:
    d = task['copy']['draft']
    return json.dumps([d['title'].strip(), d['body'].strip(), [t.strip() for t in d['topics']]], ensure_ascii=False)


def image_hash(task: dict) -> str:
    # 审核绑定图片集合、顺序、版本、重做和意见；是否已清理不是审核快照的一部分。
    return json.dumps([
        [i['id'], i['status'], i['version'], bool(i['redo']), i['feedback'].strip()]
        for i in task['images']
    ], ensure_ascii=False)


def copy_valid(task: dict) -> bool:
    review = task['copy'].get('reviewed')
    return bool(review and review.get('hash') == copy_hash(task))


def image_ready(task: dict) -> bool:
    return bool(task['images']) and all(i['status'] == 'done' and not i['redo'] for i in task['images'])


def image_valid(task: dict) -> bool:
    review = task.get('image_reviewed')
    return bool(review and review.get('hash') == image_hash(task) and image_ready(task))


def both_valid(task: dict) -> bool:
    return copy_valid(task) and image_valid(task)


def pending_work(task: dict) -> list[dict]:
    return [i for i in task['images'] if i['status'] != 'done' or i['redo']]


def make_copy(source: dict, candidate: dict | None) -> dict:
    versions = []
    if candidate:
        versions.append({'created': f'今天 14:05', 'values': deepcopy(candidate)})
    active = 0 if versions else None
    return {
        'source': deepcopy(source),
        'versions': versions,
        'active': active,
        'draft': deepcopy(candidate if candidate else source),
        'suggestion': deepcopy(candidate if candidate else CANDIDATE_A),
        'feedback': '',
        'scope': {'title': True, 'body': True, 'topics': True},
        'reviewed': None,
        'invalidated': False,
    }


def make_image(index: int, status: str = 'missing', version: int = 0, clean: bool = False) -> dict:
    return {
        'id': f'i{index + 1}',
        'index': index,
        'status': status,
        'version': version,
        'feedback': '',
        'redo': False,
        'clean': clean,
    }


def seed_tasks() -> list[dict]:
    t0 = {
        'id': 't0', 'title': '云朵耳饰 · 夏末上新', 'product': '云朵耳饰', 'variant': '银色',
        'note_no': '0008', 'session': '共用会话 1/5', 'updated': '14:02', 'view': 'copy',
        'copy': make_copy(SOURCE_A, None),
        'images': [make_image(i) for i in range(3)],
        'active_image': 0, 'image_reviewed': None, 'clean_done': False, 'queued': False,
        'error': None, 'pending': None, 'notice': None,
    }
    t1 = deepcopy(t0)
    t1.update(id='t1', title='云朵耳饰 · 文案待确认', note_no='0010', updated='14:06')
    t1['copy'] = make_copy(SOURCE_A, CANDIDATE_A)

    t2 = deepcopy(t0)
    t2.update(id='t2', title='珍珠耳饰 · 补第 2、3 张', product='珍珠耳饰', variant='暖金',
              note_no='0013', session='共用会话 2/5', updated='14:18', view='images')
    t2['copy'] = make_copy(SOURCE_B, CANDIDATE_B)
    t2['images'] = [make_image(0, 'done', 2), make_image(1), make_image(2)]
    t2['active_image'] = 1

    t3 = deepcopy(t2)
    t3.update(id='t3', title='山茶花耳饰 · 生成中断', product='山茶花耳饰', variant='珍珠白',
              note_no='0017', session='共用会话 3/5', updated='14:27')
    t3['copy'] = make_copy(SOURCE_C, CANDIDATE_C)
    t3['images'] = [make_image(0, 'done', 1), make_image(1, 'failed'), make_image(2)]
    t3['active_image'] = 1
    t3['error'] = {
        'slot': 'i2',
        'message': '连接在等待结果时断开。已完成图片已保留，本轮不会自动重试。',
        'pending': True,
    }
    t3['pending'] = 'i2'

    t4 = deepcopy(t0)
    t4.update(id='t4', title='月光耳饰 · 待去暗水印', product='月光耳饰', variant='银蓝',
              note_no='0021', session='共用会话 4/5', updated='14:36', view='images')
    t4['copy'] = make_copy(SOURCE_D, CANDIDATE_D)
    t4['images'] = [make_image(i, 'done', 1) for i in range(3)]
    t4['active_image'] = 1

    tasks = [t0, t1, t2, t3, t4]
    for task in tasks:
        task['copy']['reviewed'] = None
        task['image_reviewed'] = None

    for task in (t2, t3, t4):
        task['copy']['reviewed'] = {'at': '今天 14:12', 'hash': copy_hash(task)}
        task['copy']['invalidated'] = False
    t4['image_reviewed'] = {'at': '今天 14:38', 'hash': image_hash(t4)}
    return tasks


def initial_state() -> dict:
    return {
        'version': STATE_VERSION,
        'active': 't0',
        'filter': 'active',
        'tasks': seed_tasks(),
    }


# ---------------------------------------------------------------------------
# 小型控件
# ---------------------------------------------------------------------------

class PhotoLabel(QLabel):
    def __init__(self, minimum=(120, 160)):
        super().__init__()
        self.setObjectName('photo')
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(*minimum)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._pixmap = QPixmap()
        self._placeholder = '暂无图片'

    def set_photo(self, pixmap: QPixmap | None, placeholder: str = '暂无图片') -> None:
        self._pixmap = pixmap if pixmap and not pixmap.isNull() else QPixmap()
        self._placeholder = placeholder
        self._fit()

    def _fit(self) -> None:
        if self._pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self._placeholder)
            return
        self.setText('')
        target = self.size() - QSize(20, 20)
        if target.width() <= 0 or target.height() <= 0:
            return
        self.setPixmap(self._pixmap.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class DockProgress(QWidget):
    def __init__(self):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(5)
        self.text = label('', 'muted', True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        box.addWidget(self.text)
        box.addWidget(self.bar)


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class DemoWindow(QMainWindow):
    def __init__(self, data_dir: Path | None = None, fast: bool = False):
        super().__init__()
        self.data_dir = Path(data_dir or DEFAULT_DATA).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        app = QApplication.instance()
        if app is not None:
            palette = app.palette()
            for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
                palette.setColor(group, QPalette.Window, QColor('#ffffff'))
                palette.setColor(group, QPalette.Base, QColor('#ffffff'))
                palette.setColor(group, QPalette.Button, QColor('#ffffff'))
                palette.setColor(group, QPalette.Text, QColor('#1f1f1f'))
                palette.setColor(group, QPalette.WindowText, QColor('#1f1f1f'))
                palette.setColor(group, QPalette.ButtonText, QColor('#1f1f1f'))
                palette.setColor(group, QPalette.Highlight, QColor('#f5f5f5'))
                palette.setColor(group, QPalette.HighlightedText, QColor('#1f1f1f'))
            app.setPalette(palette)
        self.state_path = self.data_dir / 'native-state.json'
        self.lock = QLockFile(str(self.data_dir / 'native-demo.lock'))
        self.lock.setStaleLockTime(30000)
        if not self.lock.tryLock(0):
            raise RuntimeError('界面 Demo 已有一个窗口在运行；请先关闭已有窗口。')
        self.fast = fast
        self.state = self.load_state()
        self.loading = False
        self.running: dict | None = None
        self.fail_next = False
        self.image_mode = 'result'
        self.feedback_open = False
        self.copy_key = None
        self.preview_index = 0
        self.module = 'make'
        self.clean_index = 0
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(350)
        self.save_timer.timeout.connect(self.save_state)
        self.setWindowTitle(APP_TITLE)
        self.resize(1440, 900)
        self.setMinimumSize(1080, 700)
        self.setStyleSheet(QSS)
        self.build_ui()
        self.refresh_all(scroll_top=True)
        self.load_save_label()

    # ---------------- 状态持久化 ----------------

    def load_state(self) -> dict:
        try:
            if self.state_path.exists():
                raw = json.loads(self.state_path.read_text(encoding='utf-8'))
                if raw.get('version') == STATE_VERSION and raw.get('tasks'):
                    for task in raw['tasks']:
                        task.setdefault('notice', None)
                        task.setdefault('image_reviewed', None)
                    return raw
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        return initial_state()

    def save_state(self) -> None:
        try:
            temporary = self.state_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(self.state_path)
            self.save_label.setText(f'已保存 {now_text()}')
            self.save_label.setStyleSheet(f'color:{MUTED};')
        except OSError as error:
            self.save_label.setText('保存失败')
            self.save_label.setStyleSheet(f'color:{ERROR};')
            self.save_label.setToolTip(str(error))

    def schedule_save(self) -> None:
        self.save_label.setText('保存中…')
        self.save_label.setStyleSheet(f'color:{MUTED};')
        self.save_timer.start()

    def load_save_label(self) -> None:
        self.save_label.setText(f'已保存 {now_text()}')
        self.save_label.setStyleSheet(f'color:{MUTED};')

    # ---------------- 数据访问 ----------------

    @property
    def task(self) -> dict:
        for task in self.state['tasks']:
            if task['id'] == self.state.get('active'):
                return task
        self.state['active'] = self.state['tasks'][0]['id']
        return self.state['tasks'][0]

    def touch(self) -> None:
        self.task['updated'] = now_text()

    def active_image(self) -> dict:
        images = self.task['images']
        index = max(0, min(int(self.task.get('active_image', 0)), len(images) - 1))
        self.task['active_image'] = index
        return images[index]

    def invalidate_copy(self) -> None:
        task = self.task
        had = bool(task['copy'].get('reviewed') or task.get('image_reviewed'))
        task['copy']['reviewed'] = None
        if had:
            task['copy']['invalidated'] = True
        task['image_reviewed'] = None
        task['clean_done'] = False
        task['queued'] = False
        for image in task['images']:
            image['clean'] = False

    def invalidate_images(self) -> None:
        task = self.task
        task['image_reviewed'] = None
        task['clean_done'] = False
        task['queued'] = False
        for image in task['images']:
            image['clean'] = False

    def invalidated_copy(self) -> bool:
        task = self.task
        return bool(task['copy'].get('reviewed') or task['copy'].get('invalidated'))

    def status_for(self, task: dict) -> str:
        if task.get('queued'):
            return '已加入清单'
        if task.get('error'):
            return '生成中断'
        if both_valid(task) and task.get('clean_done'):
            return '成稿待确认'
        if both_valid(task):
            return '待去暗水印'
        if not copy_valid(task):
            if not task['copy']['versions']:
                return '文案待开始'
            if task['copy'].get('invalidated'):
                return '文案确认失效'
            return '文案待确认'
        done = sum(1 for image in task['images'] if image['status'] == 'done')
        if done == 0:
            return '图片待生成'
        if done < len(task['images']):
            return f'图片 {done}/{len(task["images"])}'
        if not image_ready(task):
            return '有待重做图片'
        if not image_valid(task):
            return '图片待整组确认'
        return '待去暗水印'

    # ---------------- UI 构建 ----------------

    def build_ui(self) -> None:
        shell = QWidget()
        self.setCentralWidget(shell)
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.build_topbar())
        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.rail = self.build_rail()
        body_layout.addWidget(self.rail)
        self.main = QWidget()
        main_layout = QVBoxLayout(self.main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.note_bar = self.build_note_bar()
        main_layout.addWidget(self.note_bar)
        self.stack = QStackedWidget()
        self.copy_page = self.build_copy_page()
        self.image_page = self.build_image_page()
        self.clean_page = self.build_clean_page()
        self.preview_page = self.build_preview_page()
        self.stack.addWidget(self.copy_page)
        self.stack.addWidget(self.image_page)
        self.stack.addWidget(self.clean_page)
        self.stack.addWidget(self.preview_page)
        main_layout.addWidget(self.stack, 1)
        self.dock = self.build_dock()
        main_layout.addWidget(self.dock)
        body_layout.addWidget(self.main, 1)
        outer.addWidget(body, 1)
        self.rail_toggle.clicked.connect(self.toggle_rail)

    def build_topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName('topbar')
        bar.setFixedHeight(56)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(12)
        mark = label('小', 'brand')
        mark.setFixedSize(28, 28)
        mark.setAlignment(Qt.AlignCenter)
        mark.setStyleSheet('background:#1f1f1f;color:#ffffff;border-radius:7px;font-size:13px;font-weight:600;')
        layout.addWidget(mark)
        brand_box = QVBoxLayout()
        brand_box.setSpacing(0)
        brand_box.addWidget(label('小红书助手', 'brand'))
        sub = label('内容制作台', 'brandSub')
        sub.setStyleSheet('font-size:10px;color:#8a8a8a;')
        brand_box.addWidget(sub)
        layout.addLayout(brand_box)
        layout.addSpacing(18)

        self.step_buttons = []
        for index, text in enumerate(('1  图文制作\n待生成文案', '2  去暗水印\n需双审核', '3  成稿预览\n需清理')):
            step = button(text, lambda checked=False, i=index: self.go_step(i), 'step', checkable=True)
            step.setMinimumWidth(128)
            self.step_buttons.append(step)
            layout.addWidget(step)
        layout.addStretch()

        badge = label('界面 Demo · 模拟数据', 'badge')
        layout.addWidget(badge)
        self.demo_button = button('演示控制', lambda: self.show_demo_menu(self.demo_button), 'link')
        layout.addWidget(self.demo_button)
        self.settings_button = button('设置', self.show_settings, 'link')
        layout.addWidget(self.settings_button)
        return bar

    def build_rail(self) -> QFrame:
        rail = QFrame()
        rail.setObjectName('rail')
        rail.setFixedWidth(266)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(14, 14, 10, 10)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head_box = QVBoxLayout()
        head_box.setSpacing(0)
        small = label('任务', 'tiny')
        small.setStyleSheet('font-size:10px;letter-spacing:1px;color:#8a8a8a;')
        head_box.addWidget(small)
        head_box.addWidget(label('制作清单', 'section'))
        head.addLayout(head_box)
        head.addStretch()
        add = button('+', self.create_task, 'ghost')
        add.setFixedWidth(30)
        add.setToolTip('新建模拟任务')
        head.addWidget(add)
        layout.addLayout(head)

        filters = QHBoxLayout()
        filters.setSpacing(2)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons = {}
        for key, text in (('active', '制作中'), ('queued', '待发布'), ('all', '全部')):
            btn = button(text, lambda checked=False, k=key: self.set_filter(k), 'filter', checkable=True)
            self.filter_group.addButton(btn)
            self.filter_buttons[key] = btn
            filters.addWidget(btn)
            if key == self.state.get('filter', 'active'):
                btn.setChecked(True)
        filters.addStretch()
        layout.addLayout(filters)

        self.task_list = QListWidget()
        self.task_list.setIconSize(QSize(44, 56))
        self.task_list.setSpacing(0)
        self.task_list.setAlternatingRowColors(False)
        self.task_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.task_list.setStyleSheet(
            'QListWidget::item:selected,QListWidget::item:selected:active,'
            'QListWidget::item:selected:!active {background:#f5f5f5;color:#1f1f1f;}'
        )
        task_palette = self.task_list.palette()
        for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
            task_palette.setColor(group, QPalette.Highlight, QColor('#f5f5f5'))
            task_palette.setColor(group, QPalette.HighlightedText, QColor('#1f1f1f'))
        self.task_list.setPalette(task_palette)
        self.task_list.itemClicked.connect(
            lambda item: self.change_task(self.task_list.row(item))
        )
        layout.addWidget(self.task_list, 1)

        foot = QHBoxLayout()
        self.queue_label = label('本次清单 0 篇', 'tiny')
        foot.addWidget(self.queue_label)
        foot.addStretch()
        manage = button('管理', self.manage_tasks, 'ghost')
        foot.addWidget(manage)
        layout.addLayout(foot)
        return rail

    def build_note_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName('notebar')
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(20, 10, 20, 0)
        layout.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.rail_toggle = button('任务', self.toggle_rail, 'ghost')
        self.rail_toggle.setVisible(False)
        top.addWidget(self.rail_toggle)
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        self.note_kicker = label('', 'muted')
        self.note_kicker.setStyleSheet('font-size:10px;color:#8a8a8a;')
        title_box.addWidget(self.note_kicker)
        self.note_title = label('', 'noteTitle')
        title_box.addWidget(self.note_title)
        top.addLayout(title_box, 1)
        self.save_label = label('', 'tiny')
        top.addWidget(self.save_label)
        self.note_more_btn = button('更多', lambda: self.show_note_menu(self.note_more_btn), 'link')
        top.addWidget(self.note_more_btn)
        layout.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(4)
        self.copy_tab = button('文案', lambda: self.set_view('copy'), 'tab', checkable=True)
        self.image_tab = button('图片', lambda: self.set_view('images'), 'tab', checkable=True)
        self.copy_tab.setChecked(True)
        bottom.addWidget(self.copy_tab)
        bottom.addWidget(self.image_tab)
        bottom.addSpacing(14)
        self.product_label = label('', 'tiny')
        bottom.addWidget(self.product_label)
        bottom.addStretch()
        refs = button('参考与要求', self.show_references, 'link')
        bottom.addWidget(refs)
        layout.addLayout(bottom)
        layout.addWidget(line())
        return bar

    def build_copy_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label('文案', 'section'))
        head.addStretch()
        self.version_combo = QComboBox()
        self.version_combo.setMinimumWidth(170)
        self.version_combo.currentIndexChanged.connect(self.change_version)
        head.addWidget(self.version_combo)
        self.compare_btn = button('对照原稿', self.toggle_compare, 'action', checkable=True)
        head.addWidget(self.compare_btn)
        self.feedback_btn = button('修改文案', self.toggle_feedback, 'action')
        head.addWidget(self.feedback_btn)
        self.copy_more_btn = button('更多', lambda: self.show_copy_menu(self.copy_more_btn), 'link')
        head.addWidget(self.copy_more_btn)
        layout.addLayout(head)
        layout.addWidget(line())

        self.copy_notice = label('', 'muted', True)
        self.copy_notice.setStyleSheet('color:#6f6f6f;font-size:11px;')
        self.copy_notice.setVisible(False)
        layout.addWidget(self.copy_notice)

        self.feedback_panel = QFrame()
        self.feedback_panel.setObjectName('card')
        feedback_box = QVBoxLayout(self.feedback_panel)
        feedback_box.setContentsMargins(14, 10, 14, 10)
        feedback_box.setSpacing(6)
        fh = QHBoxLayout()
        fh.addWidget(label('修改文案', 'section'))
        hint = label('按意见重写，或直接改正文', 'tiny')
        fh.addWidget(hint)
        fh.addStretch()
        close_feedback = button('收起', self.toggle_feedback, 'link')
        fh.addWidget(close_feedback)
        feedback_box.addLayout(fh)
        self.feedback_edit = QTextEdit()
        self.feedback_edit.setPlaceholderText('例如：开头更口语一点，保留“云”的意象。')
        self.feedback_edit.setFixedHeight(68)
        self.feedback_edit.textChanged.connect(self.copy_feedback_changed)
        feedback_box.addWidget(self.feedback_edit)
        ff = QHBoxLayout()
        self.scope_title = QCheckBox('标题')
        self.scope_body = QCheckBox('正文')
        self.scope_topics = QCheckBox('话题')
        for cb in (self.scope_title, self.scope_body, self.scope_topics):
            cb.setChecked(True)
            cb.toggled.connect(self.scope_changed)
        ff.addWidget(label('重写范围', 'tiny'))
        ff.addWidget(self.scope_title)
        ff.addWidget(self.scope_body)
        ff.addWidget(self.scope_topics)
        ff.addStretch()
        self.feedback_error = label('', 'error')
        self.feedback_error.setVisible(False)
        ff.addWidget(self.feedback_error)
        self.rewrite_btn = button('按意见重写', self.rewrite_copy, 'primary')
        ff.addWidget(self.rewrite_btn)
        feedback_box.addLayout(ff)
        self.feedback_panel.setVisible(False)
        layout.addWidget(self.feedback_panel)

        self.copy_row = QHBoxLayout()
        self.copy_row.setSpacing(12)
        self.copy_paper = QFrame()
        self.copy_paper.setObjectName('paper')
        self.copy_paper.setMaximumWidth(1100)
        paper = QVBoxLayout(self.copy_paper)
        paper.setContentsMargins(28, 20, 28, 20)
        paper.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.addWidget(label('标题', 'tiny'))
        title_row.addStretch()
        self.title_count = label('', 'tiny')
        title_row.addWidget(self.title_count)
        paper.addLayout(title_row)
        self.title_edit = QLineEdit()
        self.title_edit.setObjectName('titleEdit')
        self.title_edit.setMaxLength(20)
        self.title_edit.textChanged.connect(self.copy_title_changed)
        paper.addWidget(self.title_edit)
        paper.addWidget(line())
        body_row = QHBoxLayout()
        body_row.addWidget(label('正文', 'tiny'))
        body_row.addStretch()
        self.body_count = label('', 'tiny')
        body_row.addWidget(self.body_count)
        paper.addLayout(body_row)
        self.body_edit = QTextEdit()
        self.body_edit.setObjectName('bodyEdit')
        self.body_edit.setMinimumHeight(190)
        self.body_edit.setMaximumHeight(16777215)
        self.body_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.body_edit.setTabChangesFocus(True)
        self.body_edit.textChanged.connect(self.copy_body_changed)
        paper.addWidget(self.body_edit)
        paper.addWidget(line())
        topic_row = QHBoxLayout()
        topic_row.addWidget(label('话题', 'tiny'))
        topic_row.addStretch()
        self.topic_count = label('', 'tiny')
        topic_row.addWidget(self.topic_count)
        paper.addLayout(topic_row)
        self.topic_layout = QHBoxLayout()
        self.topic_layout.setSpacing(5)
        paper.addLayout(self.topic_layout)
        self.copy_row.addWidget(self.copy_paper, 1)

        self.source_panel = QFrame()
        self.source_panel.setObjectName('card')
        self.source_panel.setFixedWidth(292)
        source = QVBoxLayout(self.source_panel)
        source.setContentsMargins(14, 12, 14, 12)
        source.setSpacing(8)
        sh = QHBoxLayout()
        sh.addWidget(label('原稿', 'section'))
        sh.addStretch()
        sh.addWidget(label('只读', 'tiny'))
        source.addLayout(sh)
        self.source_title = label('', 'muted', True)
        self.source_body = label('', 'muted', True)
        self.source_topics = label('', 'muted', True)
        for title, widget in (('标题', self.source_title), ('正文', self.source_body), ('话题', self.source_topics)):
            source.addWidget(label(title, 'tiny'))
            source.addWidget(widget)
        source.addStretch()
        self.source_panel.setVisible(False)
        self.copy_row.addWidget(self.source_panel)
        layout.addLayout(self.copy_row, 1)
        scroll.setWidget(content)
        return scroll

    def build_image_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label('图片', 'section'))
        self.image_sub = label('', 'tiny')
        head.addWidget(self.image_sub)
        head.addStretch()
        self.image_tools_btn = button('图片工具 ▾', lambda: self.show_image_tools(self.image_tools_btn), 'action')
        head.addWidget(self.image_tools_btn)
        layout.addLayout(head)
        layout.addWidget(line())

        self.error_frame = QFrame()
        self.error_frame.setObjectName('errorBox')
        error_box = QHBoxLayout(self.error_frame)
        error_box.setContentsMargins(12, 9, 10, 9)
        error_box.setSpacing(10)
        error_text_box = QVBoxLayout()
        error_text_box.setSpacing(2)
        self.error_title = label('', 'section')
        self.error_text = label('', 'muted', True)
        error_text_box.addWidget(self.error_title)
        error_text_box.addWidget(self.error_text)
        error_box.addLayout(error_text_box, 1)
        self.recover_btn = button('恢复已有图片', self.recover_pending, 'action')
        error_box.addWidget(self.recover_btn)
        self.error_detail_btn = button('查看原因', self.show_error_detail, 'action')
        error_box.addWidget(self.error_detail_btn)
        self.error_frame.setVisible(False)
        layout.addWidget(self.error_frame)
        self.image_notice = label('', 'muted', True)
        self.image_notice.setStyleSheet('color:#6f6f6f;font-size:11px;')
        self.image_notice.setVisible(False)
        layout.addWidget(self.image_notice)

        main_row = QHBoxLayout()
        main_row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(6)
        photo_col = QVBoxLayout()
        photo_col.setSpacing(6)
        self.photo = PhotoLabel((320, 300))
        self.photo.setMinimumHeight(330)
        photo_col.addWidget(self.photo, 1)
        self.photo_caption = label('', 'tiny')
        photo_col.addWidget(self.photo_caption)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_result = button('成品', lambda: self.set_image_mode('result'), 'mode', checkable=True)
        self.mode_original = button('原图', lambda: self.set_image_mode('original'), 'mode', checkable=True)
        self.mode_group.addButton(self.mode_result)
        self.mode_group.addButton(self.mode_original)
        mode_row.addWidget(label('查看', 'tiny'))
        mode_row.addWidget(self.mode_result)
        mode_row.addWidget(self.mode_original)
        mode_row.addStretch()
        self.group_hint = label('', 'tiny')
        mode_row.addWidget(self.group_hint)
        photo_col.addLayout(mode_row)

        self.film = QListWidget()
        self.film.setObjectName('film')
        self.film.setViewMode(QListWidget.IconMode)
        self.film.setFlow(QListWidget.TopToBottom)
        self.film.setWrapping(False)
        self.film.setResizeMode(QListWidget.Adjust)
        self.film.setMovement(QListWidget.Static)
        self.film.setIconSize(QSize(60, 74))
        self.film.setFixedWidth(104)
        self.film.setFixedHeight(300)
        self.film.setSpacing(2)
        self.film.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.film.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.film.setSelectionMode(QAbstractItemView.NoSelection)
        self.film.setStyleSheet(
            'QListWidget::item:selected,QListWidget::item:selected:active,'
            'QListWidget::item:selected:!active {background:#f5f5f5;color:#1f1f1f;border:2px solid #1f1f1f;}'
        )
        film_palette = self.film.palette()
        for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
            film_palette.setColor(group, QPalette.Highlight, QColor('#f5f5f5'))
            film_palette.setColor(group, QPalette.HighlightedText, QColor('#1f1f1f'))
        self.film.setPalette(film_palette)
        self.film.itemClicked.connect(
            lambda item: self.change_image(self.film.row(item))
        )
        stage_row = QHBoxLayout()
        stage_row.setSpacing(10)
        stage_row.addWidget(self.film)
        stage_row.addLayout(photo_col, 1)
        left.addLayout(stage_row, 1)
        main_row.addLayout(left, 1)

        inspector = QFrame()
        inspector.setObjectName('card')
        inspector.setFixedWidth(300)
        ins = QVBoxLayout(inspector)
        ins.setContentsMargins(14, 12, 14, 12)
        ins.setSpacing(8)
        ih = QHBoxLayout()
        self.inspector_title = label('', 'section')
        ih.addWidget(self.inspector_title)
        ih.addStretch()
        self.image_status = label('', 'tiny')
        ih.addWidget(self.image_status)
        ins.addLayout(ih)
        ins.addWidget(line())
        ins.addWidget(label('顺序与封面', 'tiny'))
        order_row = QHBoxLayout()
        self.previous_btn = button('前移', lambda: self.move_image(-1))
        self.next_btn = button('后移', lambda: self.move_image(1))
        self.cover_btn = button('设为封面', self.set_cover, 'action')
        for btn in (self.previous_btn, self.next_btn, self.cover_btn):
            btn.setStyleSheet('padding:5px 4px;')
            order_row.addWidget(btn)
        ins.addLayout(order_row)
        ins.addWidget(line())
        ins.addWidget(label('成品版本', 'tiny'))
        self.image_version = QComboBox()
        self.image_version.currentIndexChanged.connect(self.change_image_version)
        ins.addWidget(self.image_version)
        ins.addWidget(label('修改意见', 'tiny'))
        self.image_feedback = QTextEdit()
        self.image_feedback.setPlaceholderText('例如：耳垂位置略高，保留发丝。')
        self.image_feedback.setFixedHeight(94)
        self.image_feedback.textChanged.connect(self.image_feedback_changed)
        ins.addWidget(self.image_feedback)
        self.image_hint = label('修改意见、版本、重做或顺序变化后，需要重新确认整组。', 'tiny', True)
        ins.addWidget(self.image_hint)
        ins.addStretch()
        self.redo_btn = button('重做这张', self.toggle_redo, 'link', checkable=True)
        ins.addWidget(self.redo_btn)
        main_row.addWidget(inspector)
        layout.addLayout(main_row, 1)
        scroll.setWidget(content)
        return scroll

    def build_clean_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(10)
        layout.addWidget(label('去暗水印', 'pageTitle'))
        lead = label('本地模拟：逐张移除占位水印，不调用正式清理引擎。', 'muted', True)
        lead.setStyleSheet('color:#6f6f6f;font-size:11px;')
        layout.addWidget(lead)
        layout.addWidget(line())
        self.clean_cards = []
        card_row = QHBoxLayout()
        card_row.setSpacing(12)
        for index in range(3):
            card = QFrame()
            card.setObjectName('card')
            box = QVBoxLayout(card)
            box.setContentsMargins(10, 10, 10, 10)
            photo = PhotoLabel((180, 220))
            photo.setMinimumSize(180, 240)
            box.addWidget(photo)
            title = label(f'第 {index + 1} 张', 'section')
            box.addWidget(title)
            status = label('待处理', 'tiny')
            box.addWidget(status)
            self.clean_cards.append((photo, status))
            card_row.addWidget(card, 1)
        layout.addLayout(card_row, 1)
        self.clean_summary = label('', 'muted', True)
        layout.addWidget(self.clean_summary)
        scroll.setWidget(content)
        return scroll

    def build_preview_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(10)
        layout.addWidget(label('成稿预览', 'pageTitle'))
        lead = label('发布前最后核对。加入清单不会立即发布；本 Demo 不连接平台。', 'muted', True)
        lead.setStyleSheet('color:#6f6f6f;font-size:11px;')
        layout.addWidget(lead)
        layout.addWidget(line())
        row = QHBoxLayout()
        row.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(8)
        self.preview_cover = PhotoLabel((300, 400))
        self.preview_cover.setMinimumSize(300, 400)
        left.addWidget(self.preview_cover, 1)
        row.addLayout(left)
        right = QVBoxLayout()
        right.setSpacing(8)
        self.preview_title = label('', 'pageTitle')
        self.preview_title.setWordWrap(True)
        right.addWidget(self.preview_title)
        right.addWidget(line())
        self.preview_body = label('', 'muted', True)
        self.preview_body.setStyleSheet('font-size:14px;color:#3c3c3c;')
        right.addWidget(self.preview_body)
        right.addWidget(line())
        self.preview_topics = label('', 'muted', True)
        right.addWidget(self.preview_topics)
        self.preview_meta = label('', 'tiny')
        right.addWidget(self.preview_meta)
        self.preview_status = label('', 'section', True)
        right.addWidget(self.preview_status)
        info = QFrame()
        info.setObjectName('card')
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(12, 10, 12, 10)
        info_layout.setSpacing(6)
        info_layout.addWidget(label('成稿信息', 'section'))
        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(16)
        info_grid.setVerticalSpacing(5)
        info_grid.setColumnStretch(0, 0)
        info_grid.setColumnStretch(1, 1)
        info_grid.setColumnMinimumWidth(0, 44)
        self.preview_info_cover = label('', 'muted', True)
        self.preview_info_images = label('', 'muted', True)
        self.preview_info_topics = label('', 'muted', True)
        self.preview_info_output = label('', 'muted', True)
        for info_value in (self.preview_info_cover, self.preview_info_images,
                           self.preview_info_topics, self.preview_info_output):
            info_value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for row_index, (key, value) in enumerate((
            ('封面', self.preview_info_cover),
            ('图片', self.preview_info_images),
            ('话题', self.preview_info_topics),
            ('去向', self.preview_info_output),
        )):
            info_grid.addWidget(label(key, 'tiny'), row_index, 0)
            info_grid.addWidget(value, row_index, 1)
        info_layout.addLayout(info_grid)
        right.addWidget(info)
        right.addStretch()
        row.addLayout(right, 1)
        layout.addLayout(row, 1)
        layout.addWidget(line())
        strip_head = QHBoxLayout()
        strip_head.addWidget(label('全部图片（点缩略图切换预览）', 'section'))
        strip_head.addStretch()
        strip_head.addWidget(label('顺序即发布顺序', 'tiny'))
        layout.addLayout(strip_head)
        self.preview_thumbs = QHBoxLayout()
        self.preview_thumbs.setSpacing(8)
        layout.addLayout(self.preview_thumbs)
        scroll.setWidget(content)
        return scroll

    def build_dock(self) -> QFrame:
        dock = QFrame()
        dock.setObjectName('dock')
        dock.setFixedHeight(78)
        layout = QHBoxLayout(dock)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.dock_hint = label('', 'muted', True)
        self.dock_hint.setStyleSheet('font-size:13px;color:#1f1f1f;')
        left.addWidget(self.dock_hint)
        self.dock_review = label('', 'review')
        left.addWidget(self.dock_review)
        self.dock_progress = DockProgress()
        self.dock_progress.setVisible(False)
        left.addWidget(self.dock_progress)
        layout.addLayout(left, 1)
        self.stop_btn = button('停止', self.stop_runtime, 'danger')
        self.stop_btn.setVisible(False)
        self.secondary_btn = button('', self.on_secondary, 'action')
        self.secondary_btn.setVisible(False)
        self.primary_btn = button('', self.on_primary, 'primary')
        self.primary_btn.setMinimumWidth(180)
        self.primary_btn.setMinimumHeight(40)
        right = QVBoxLayout()
        right.setSpacing(4)
        self.dock_eyebrow = label('下一步', 'tiny')
        self.dock_eyebrow.setStyleSheet('font-size:10px;font-weight:600;letter-spacing:1px;color:#1f1f1f;')
        right.addWidget(self.dock_eyebrow, 0, Qt.AlignRight)
        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        action_row.addWidget(self.stop_btn)
        action_row.addWidget(self.secondary_btn)
        action_row.addWidget(self.primary_btn)
        right.addLayout(action_row)
        layout.addLayout(right)
        self.primary_action = ''
        self.secondary_action = ''
        return dock

    # ---------------- 顶部/任务/笔记刷新 ----------------

    def set_filter(self, key: str) -> None:
        self.state['filter'] = key
        self.refresh_tasks()
        self.schedule_save()

    def refresh_tasks(self) -> None:
        if not hasattr(self, 'task_list'):
            return
        self.task_list.blockSignals(True)
        self.task_list.clear()
        mode = self.state.get('filter', 'active')
        visible = []
        for task in self.state['tasks']:
            if mode == 'active' and task.get('queued'):
                continue
            if mode == 'queued' and not task.get('queued'):
                continue
            visible.append(task)
        for task in visible:
            item = QListWidgetItem(QIcon(thumb_for(task['images'][0])),
                                   f"{task['title']}\n{self.status_for(task)} · {task['updated']}")
            item.setSizeHint(QSize(0, 68))
            item.setData(Qt.UserRole, task['id'])
            item.setToolTip(f"{task['title']}\n{self.status_for(task)}")
            active = task['id'] == self.task['id']
            item.setBackground(QBrush(QColor('#f2f2f2' if active else '#ffffff')))
            font = item.font()
            font.setBold(active)
            item.setFont(font)
            self.task_list.addItem(item)
        self.task_list.blockSignals(False)
        for key, btn in self.filter_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(self.state.get('filter', 'active') == key)
            btn.blockSignals(False)
        self.queue_label.setText(f"本次清单 {sum(1 for t in self.state['tasks'] if t.get('queued'))} 篇")

    def refresh_top_steps(self) -> None:
        task = self.task
        c_valid = copy_valid(task)
        i_valid = image_valid(task)
        clean_ready = c_valid and i_valid
        if both_valid(task) and task.get('clean_done'):
            step1_state = '已完成'
        elif both_valid(task):
            step1_state = '双审核完成'
        elif task.get('error'):
            step1_state = '图片中断'
        elif not c_valid:
            step1_state = '待确认文案' if task['copy']['versions'] else '待生成文案'
        else:
            done = sum(1 for image in task['images'] if image['status'] == 'done')
            step1_state = f'图片 {done}/{len(task["images"])}'
        step2_state = '已完成' if task.get('clean_done') else ('可进入' if clean_ready else '需双审核')
        if task.get('queued'):
            step3_state = '已加入清单'
        elif task.get('clean_done'):
            step3_state = '可预览'
        else:
            step3_state = '需清理'
        texts = [f'1  图文制作\n{step1_state}', f'2  去暗水印\n{step2_state}', f'3  成稿预览\n{step3_state}']
        for index, button_ in enumerate(self.step_buttons):
            button_.setText(texts[index])
            button_.setChecked((self.module == 'make' and index == 0) or (self.module == 'clean' and index == 1) or (self.module == 'preview' and index == 2))

    def refresh_note(self) -> None:
        task = self.task
        self.note_kicker.setText(f"商品笔记 · {task['session']} · 自动保存")
        self.note_title.setText(task['title'])
        self.product_label.setText(f"商品：{task['product']} / {task['variant']}   素材：{len(task['images'])} 张")
        self.copy_tab.setChecked(self.module == 'make' and task['view'] == 'copy')
        self.image_tab.setChecked(self.module == 'make' and task['view'] == 'images')
        self.copy_tab.setVisible(self.module == 'make')
        self.image_tab.setVisible(self.module == 'make')

    def refresh_all(self, scroll_top: bool = False, reload_copy: bool = True) -> None:
        self.refresh_top_steps()
        self.refresh_note()
        self.refresh_tasks()
        if reload_copy:
            self.load_copy_page()
        if self.module == 'make':
            self.stack.setCurrentIndex(0 if self.task['view'] == 'copy' else 1)
        elif self.module == 'clean':
            self.stack.setCurrentIndex(2)
            self.load_clean_page()
        else:
            self.stack.setCurrentIndex(3)
            self.load_preview_page()
        if self.module == 'make' and self.task['view'] == 'images':
            self.load_image_page()
        self.refresh_dock()
        if scroll_top:
            if self.module == 'make':
                (self.copy_page if self.task['view'] == 'copy' else self.image_page).verticalScrollBar().setValue(0)
            elif self.module == 'clean':
                self.clean_page.verticalScrollBar().setValue(0)
            else:
                self.preview_page.verticalScrollBar().setValue(0)

    # ---------------- 文案页 ----------------

    def load_copy_page(self) -> None:
        task = self.task
        copy = task['copy']
        key = (task['id'], copy['active'])
        self.loading = True
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        self.version_combo.addItem('原稿')
        for index, version in enumerate(copy['versions']):
            self.version_combo.addItem(f"候选 {index + 1} · {version['created'].replace('今天 ', '')}")
        self.version_combo.setCurrentIndex(0 if copy['active'] is None else copy['active'] + 1)
        self.version_combo.blockSignals(False)

        if self.copy_key != key:
            self.title_edit.setText(copy['draft']['title'])
            self.body_edit.setPlainText(copy['draft']['body'])
            self.copy_key = key
        self.title_count.setText(f"{len(copy['draft']['title'])}/20")
        self.body_count.setText(f"{len(copy['draft']['body'])}/1000")
        self.topic_count.setText(f"{len(copy['draft']['topics'])}/10")
        self.rebuild_topics()
        self.feedback_edit.blockSignals(True)
        self.feedback_edit.setPlainText(copy['feedback'])
        self.feedback_edit.blockSignals(False)
        self.scope_title.setChecked(copy['scope']['title'])
        self.scope_body.setChecked(copy['scope']['body'])
        self.scope_topics.setChecked(copy['scope']['topics'])
        self.feedback_panel.setVisible(self.feedback_open)
        self.feedback_btn.setText('收起修改' if self.feedback_open else '修改文案')
        self.compare_btn.setChecked(self.source_panel.isVisible())
        self.source_panel.setVisible(self.compare_btn.isChecked())
        self.load_source_panel()
        self.refresh_copy_notice()
        self.set_copy_enabled(not self.running)
        self.loading = False

    def rebuild_topics(self) -> None:
        clear_layout(self.topic_layout)
        for index, topic in enumerate(self.task['copy']['draft']['topics']):
            chip = button(f"#{topic} ×", lambda checked=False, i=index: self.remove_topic(i), 'chip')
            chip.setToolTip('点击移除话题')
            self.topic_layout.addWidget(chip)
        add = button('+ 添加话题', self.add_topic, 'ghost')
        self.topic_layout.addWidget(add)
        self.topic_layout.addStretch()

    def load_source_panel(self) -> None:
        source = self.task['copy']['source']
        draft = self.task['copy']['draft']
        self.source_title.setText(source['title'] + ('   [已修改]' if source['title'] != draft['title'] else ''))
        self.source_body.setText(source['body'] + ('\n\n[已修改]' if source['body'] != draft['body'] else ''))
        self.source_topics.setText('  '.join('#' + topic for topic in source['topics'])
                                  + ('   [已修改]' if source['topics'] != draft['topics'] else ''))

    def set_copy_enabled(self, enabled: bool) -> None:
        for widget in (self.title_edit, self.body_edit, self.feedback_edit, self.version_combo,
                       self.compare_btn, self.feedback_btn, self.rewrite_btn,
                       self.scope_title, self.scope_body, self.scope_topics):
            widget.setEnabled(enabled)

    def copy_title_changed(self, value: str) -> None:
        if self.loading:
            return
        self.task['copy']['draft']['title'] = value[:20]
        active = self.task['copy']['active']
        if active is not None:
            self.task['copy']['versions'][active]['values']['title'] = value[:20]
        self.invalidate_copy()
        self.touch()
        self.title_count.setText(f"{len(value[:20])}/20")
        self.after_edit()

    def copy_body_changed(self) -> None:
        if self.loading:
            return
        value = self.body_edit.toPlainText()
        self.task['copy']['draft']['body'] = value
        active = self.task['copy']['active']
        if active is not None:
            self.task['copy']['versions'][active]['values']['body'] = value
        self.invalidate_copy()
        self.touch()
        self.body_count.setText(f"{len(value)}/1000")
        self.after_edit()

    def copy_feedback_changed(self) -> None:
        if self.loading:
            return
        self.task['copy']['feedback'] = self.feedback_edit.toPlainText()
        self.schedule_save()

    def scope_changed(self) -> None:
        if self.loading:
            return
        self.task['copy']['scope'] = {
            'title': self.scope_title.isChecked(),
            'body': self.scope_body.isChecked(),
            'topics': self.scope_topics.isChecked(),
        }
        self.schedule_save()

    def after_edit(self) -> None:
        self.topics_refresh_count()
        self.refresh_copy_notice()
        self.refresh_top_steps()
        self.refresh_note()
        self.refresh_tasks()
        self.refresh_dock()
        self.schedule_save()

    def refresh_copy_notice(self) -> None:
        task = self.task
        copy = task['copy']
        if copy.get('invalidated') and not copy_valid(task):
            self.copy_notice.setText('修改已保存。重新确认文案后，才能继续处理图片。')
            self.copy_notice.setVisible(True)
        elif task.get('notice_area') == 'copy' and task.get('notice'):
            self.copy_notice.setText(task['notice'])
            self.copy_notice.setVisible(True)
        else:
            self.copy_notice.setVisible(False)

    def topics_refresh_count(self) -> None:
        self.topic_count.setText(f"{len(self.task['copy']['draft']['topics'])}/10")

    def change_version(self, index: int) -> None:
        if self.loading:
            return
        copy = self.task['copy']
        if index <= 0:
            copy['active'] = None
            copy['draft'] = deepcopy(copy['source'])
        else:
            copy['active'] = index - 1
            copy['draft'] = deepcopy(copy['versions'][index - 1]['values'])
        self.invalidate_copy()
        self.feedback_open = False
        self.copy_key = None
        self.touch()
        self.schedule_save()
        self.refresh_all(reload_copy=True)
        self.refresh_dock()

    def toggle_compare(self) -> None:
        visible = self.compare_btn.isChecked()
        self.source_panel.setVisible(visible)
        if visible:
            self.load_source_panel()

    def toggle_feedback(self) -> None:
        self.feedback_open = not self.feedback_open
        self.feedback_panel.setVisible(self.feedback_open)
        self.feedback_btn.setText('收起修改' if self.feedback_open else '修改文案')
        if self.feedback_open:
            self.feedback_edit.setFocus()

    def rewrite_copy(self) -> None:
        if not self.task['copy']['feedback'].strip():
            self.feedback_error.setText('请先填写修改意见。')
            self.feedback_error.setVisible(True)
            self.feedback_edit.setFocus()
            return
        self.feedback_error.setVisible(False)
        self.start_runtime('rewrite')

    def add_topic(self) -> None:
        if len(self.task['copy']['draft']['topics']) >= 10:
            QMessageBox.information(self, '话题已满', '最多保留 10 个话题。')
            return
        value, ok = QInputDialog.getText(self, '添加话题', '话题（不需要输入 #）：')
        value = value.strip().lstrip('#')
        if not ok or not value:
            return
        if value in self.task['copy']['draft']['topics']:
            return
        self.task['copy']['draft']['topics'].append(value)
        active = self.task['copy']['active']
        if active is not None:
            self.task['copy']['versions'][active]['values']['topics'].append(value)
        self.invalidate_copy()
        self.touch()
        self.rebuild_topics()
        self.topics_refresh_count()
        self.after_edit()

    def remove_topic(self, index: int) -> None:
        topics = self.task['copy']['draft']['topics']
        if 0 <= index < len(topics):
            topics.pop(index)
            active = self.task['copy']['active']
            if active is not None:
                self.task['copy']['versions'][active]['values']['topics'] = deepcopy(topics)
            self.invalidate_copy()
            self.touch()
            self.rebuild_topics()
            self.topics_refresh_count()
            self.after_edit()

    def show_copy_menu(self, anchor=None) -> None:
        menu = QMenu(self)
        generate = menu.addAction('重新生成候选')
        generate.triggered.connect(lambda: self.start_runtime('generate'))
        use = menu.addAction('使用当前文案（跳过 AI）')
        use.triggered.connect(self.use_current_copy)
        history = menu.addAction('文案版本记录')
        history.triggered.connect(self.show_copy_history)
        menu.addSeparator()
        legacy = menu.addAction('旧版文字 API 改写（占位）')
        legacy.triggered.connect(lambda: self.placeholder('旧版文字 API 改写', '正式软件保留旧文字 API 改写；Demo 不调用 AI。'))
        swap = menu.addAction('换整篇素材（占位）')
        swap.triggered.connect(lambda: self.placeholder('换整篇素材', '正式软件可重取整篇素材；Demo 不读取资料库。'))
        self.popup_menu(menu, anchor)

    def show_copy_history(self) -> None:
        copy = self.task['copy']
        if not copy['versions']:
            text = '还没有 AI 候选。'
        else:
            lines = []
            for index, version in enumerate(reversed(copy['versions']), 1):
                lines.append(f"候选 {len(copy['versions']) - index + 1} · {version['created']}\n{version['values']['title']}")
            text = '\n\n'.join(lines)
        QMessageBox.information(self, '文案版本记录', text)

    # ---------------- 图片页 ----------------

    def load_image_page(self) -> None:
        task = self.task
        self.loading = True
        self.film.blockSignals(True)
        self.film.clear()
        for index, image in enumerate(task['images']):
            label_text = '封面' if index == 0 else str(index + 1)
            item = QListWidgetItem(QIcon(thumb_for(image)), label_text)
            item.setSizeHint(QSize(76, 92))
            item.setData(Qt.UserRole, index)
            active = index == task['active_image']
            item.setBackground(QBrush(QColor('#ededed' if active else '#ffffff')))
            font = item.font()
            font.setBold(active)
            item.setFont(font)
            self.film.addItem(item)
        self.film.blockSignals(False)
        self.load_image_inspector()
        self.load_error()
        self.group_hint.setText(self.group_hint_text())
        if self.task.get('notice_area') == 'images' and self.task.get('notice'):
            self.image_notice.setText(self.task['notice'])
            self.image_notice.setVisible(True)
        else:
            self.image_notice.setVisible(False)
        self.set_image_enabled(not self.running)
        self.loading = False

    def load_image_inspector(self) -> None:
        image = self.active_image()
        self.inspector_title.setText(f"第 {image['index'] + 1} 张" + (' · 封面' if image['index'] == 0 else ''))
        status = {'done': '已有成品', 'failed': '生成中断', 'missing': '待生成'}[image['status']]
        self.image_status.setText(status)
        self.image_status.setStyleSheet(f"color:{ERROR};" if image['status'] == 'failed' else f"color:{MUTED};")
        self.previous_btn.setEnabled(image['index'] > 0)
        self.next_btn.setEnabled(image['index'] < len(self.task['images']) - 1)
        self.cover_btn.setEnabled(image['index'] > 0)
        self.image_version.blockSignals(True)
        self.image_version.clear()
        if image['status'] == 'done':
            for version in range(max(1, image['version']), 0, -1):
                self.image_version.addItem(f'成品 v{version}' + ('（当前）' if version == image['version'] else ''), version)
        else:
            self.image_version.addItem('生成后可选版本')
        self.image_version.setEnabled(image['status'] == 'done')
        self.image_version.blockSignals(False)
        self.image_feedback.blockSignals(True)
        self.image_feedback.setPlainText(image['feedback'])
        self.image_feedback.blockSignals(False)
        self.redo_btn.blockSignals(True)
        self.redo_btn.setChecked(bool(image['redo']))
        self.redo_btn.setText('取消重做' if image['redo'] else '重做这张')
        self.redo_btn.setEnabled(image['status'] == 'done')
        self.redo_btn.blockSignals(False)
        if image['status'] == 'done':
            variant = 'clean' if image.get('clean') else 'result'
            self.photo.set_photo(make_photo(image['index'], variant))
            caption = '当前图片' + ('（已清理）' if image.get('clean') else '（模拟成品）')
        else:
            self.photo.set_photo(make_photo(image['index'], 'original'), '第 %d 张尚未生成' % (image['index'] + 1))
            caption = '当前显示原图 · 成品尚未生成' if image['status'] == 'missing' else '当前显示原图 · 成品生成中断'
        self.photo_caption.setText(caption)
        mode = self.image_mode if image['status'] == 'done' else 'original'
        self.mode_result.setEnabled(image['status'] == 'done')
        self.mode_result.setChecked(mode == 'result')
        self.mode_original.setChecked(mode == 'original')
        self.set_mode_buttons(mode)

    def set_mode_buttons(self, mode: str) -> None:
        self.mode_result.setChecked(mode == 'result')
        self.mode_original.setChecked(mode == 'original')

    def set_image_enabled(self, enabled: bool) -> None:
        for widget in (self.film, self.image_feedback, self.previous_btn, self.next_btn,
                       self.cover_btn, self.image_version, self.redo_btn,
                       self.mode_result, self.mode_original):
            widget.setEnabled(enabled)

    def group_hint_text(self) -> str:
        task = self.task
        if image_valid(task):
            return '整组已确认'
        done = sum(1 for image in task['images'] if image['status'] == 'done')
        if done == len(task['images']) and image_ready(task):
            return '整组已生成，请在底栏确认整组'
        return f'整组 {done}/{len(task["images"])} 完成'

    def change_image(self, row: int) -> None:
        if self.loading or row < 0:
            return
        self.task['active_image'] = row
        self.image_mode = 'result'
        self.load_image_inspector()
        self.group_hint.setText(self.group_hint_text())
        self.refresh_tasks()
        self.refresh_dock()
        self.schedule_save()

    def set_image_mode(self, mode: str) -> None:
        image = self.active_image()
        if image['status'] != 'done':
            mode = 'original'
        self.image_mode = mode
        self.set_mode_buttons(mode)
        if image['status'] == 'done':
            variant = 'clean' if image.get('clean') else 'result'
            self.photo.set_photo(make_photo(image['index'], variant if mode == 'result' else 'original'))
        else:
            self.photo.set_photo(make_photo(image['index'], 'original'))

    def image_feedback_changed(self) -> None:
        if self.loading:
            return
        image = self.active_image()
        image['feedback'] = self.image_feedback.toPlainText()
        self.invalidate_images()
        self.touch()
        self.group_hint.setText(self.group_hint_text())
        self.refresh_tasks()
        self.refresh_top_steps()
        self.refresh_dock()
        self.schedule_save()

    def toggle_redo(self) -> None:
        image = self.active_image()
        if image['status'] != 'done':
            self.redo_btn.setChecked(False)
            return
        image['redo'] = not image['redo']
        if image['redo']:
            image['clean'] = False
        self.invalidate_images()
        self.touch()
        self.redo_btn.setText('取消重做' if image['redo'] else '重做这张')
        self.group_hint.setText(self.group_hint_text())
        self.refresh_tasks()
        self.refresh_top_steps()
        self.refresh_dock()
        self.schedule_save()

    def move_image(self, delta: int) -> None:
        task = self.task
        index = task['active_image']
        target = index + delta
        if target < 0 or target >= len(task['images']):
            return
        task['images'][index], task['images'][target] = task['images'][target], task['images'][index]
        for number, image in enumerate(task['images']):
            image['index'] = number
        task['active_image'] = target
        self.invalidate_images()
        self.touch()
        self.load_image_page()
        self.refresh_tasks()
        self.refresh_top_steps()
        self.refresh_dock()
        self.schedule_save()

    def set_cover(self) -> None:
        task = self.task
        index = task['active_image']
        if index <= 0:
            return
        image = task['images'].pop(index)
        task['images'].insert(0, image)
        for number, entry in enumerate(task['images']):
            entry['index'] = number
        task['active_image'] = 0
        self.invalidate_images()
        self.touch()
        self.load_image_page()
        self.refresh_tasks()
        self.refresh_top_steps()
        self.refresh_dock()
        self.schedule_save()

    def change_image_version(self, index: int) -> None:
        if self.loading:
            return
        image = self.active_image()
        value = self.image_version.itemData(index)
        if not value:
            return
        image['version'] = int(value)
        self.invalidate_images()
        self.touch()
        self.refresh_tasks()
        self.refresh_top_steps()
        self.refresh_dock()
        self.schedule_save()

    def load_error(self) -> None:
        error = self.task.get('error')
        if not error:
            self.error_frame.setVisible(False)
            return
        self.error_frame.setVisible(True)
        self.error_title.setText('生成中断')
        self.error_text.setText(error.get('message', '请求中断。'))
        self.recover_btn.setVisible(bool(self.task.get('pending')))

    def show_error_detail(self) -> None:
        error = self.task.get('error')
        if not error:
            return
        QMessageBox.information(self, '生成中断', error.get('message', '请求中断。') + '\n\n已完成图片、原图和版本都会保留；不会自动重试。')

    def show_image_tools(self, anchor=None) -> None:
        menu = QMenu(self)
        replace = menu.addAction('替换这张（占位）')
        replace.triggered.connect(lambda: self.placeholder('替换单张', '正式软件支持替换当前图片并保留版本记录。Demo 不读取本地文件。'))
        remove = menu.addAction('移除这张（占位）')
        remove.triggered.connect(lambda: self.placeholder('移除这张', '正式软件保留移除记录并可恢复。Demo 不修改正式图片。'))
        menu.addSeparator()
        import_ = menu.addAction('导入成品（占位）')
        import_.triggered.connect(lambda: self.placeholder('导入成品', '正式软件支持导入成品；Demo 不读取文件。'))
        restore = menu.addAction('恢复已移除图片（占位）')
        restore.triggered.connect(lambda: self.placeholder('恢复已移除图片', 'Demo 没有真实删除，因此没有可恢复项。'))
        history = menu.addAction('版本与处理历史')
        history.triggered.connect(self.show_image_history)
        menu.addSeparator()
        swap = menu.addAction('仅换图片（保留文案，占位）')
        swap.triggered.connect(lambda: self.placeholder('仅换图片', '正式软件可重取整套图片并保留文案；Demo 不读取资料库。'))
        self.popup_menu(menu, anchor)

    def show_image_history(self) -> None:
        lines = []
        for image in self.task['images']:
            lines.append(f"第 {image['index'] + 1} 张 · {image['status']} · v{image['version']} · {image['feedback'] or '暂无修改意见'}")
        QMessageBox.information(self, '图片版本与处理历史', '\n'.join(lines))

    def recover_pending(self) -> None:
        task = self.task
        if not task.get('pending'):
            return
        slot = task['pending']
        image = next((i for i in task['images'] if i['id'] == slot), None)
        if not image:
            return
        image['status'] = 'done'
        image['version'] = max(1, image['version'] + 1)
        image['clean'] = False
        image['redo'] = False
        task['pending'] = None
        task['error'] = None
        task['notice'] = '已恢复已有图片，请核对后继续缺图。'
        task['notice_area'] = 'images'
        self.invalidate_images()
        self.touch()
        self.load_image_page()
        self.refresh_all()
        self.schedule_save()

    # ---------------- 去暗水印 / 成稿预览 ----------------

    def load_clean_page(self) -> None:
        for index, image in enumerate(self.task['images']):
            photo, status = self.clean_cards[index]
            if image.get('clean'):
                photo.set_photo(make_photo(index, 'clean'))
                status.setText('已清理（模拟）')
            elif image['status'] == 'done':
                photo.set_photo(make_photo(index, 'result'))
                status.setText('待处理')
            else:
                photo.set_photo(make_photo(index, 'original'), '暂时没有成品')
                status.setText('无成品')
        clean_count = sum(1 for image in self.task['images'] if image.get('clean'))
        self.clean_summary.setText(f"已清理 {clean_count} / {len(self.task['images'])} 张。正式接入时在这里逐张处理并保留处理记录。")

    def load_preview_page(self) -> None:
        images = self.task['images']
        self.preview_index = max(0, min(self.preview_index, len(images) - 1))
        image = images[self.preview_index]
        variant = 'clean' if image.get('clean') else ('result' if image['status'] == 'done' else 'original')
        self.preview_cover.set_photo(make_photo(image['index'], variant))
        copy = self.task['copy']['draft']
        self.preview_title.setText(copy['title'] or '未填写标题')
        self.preview_body.setText(copy['body'] or '未填写正文')
        self.preview_topics.setText('  '.join('#' + topic for topic in copy['topics']))
        self.preview_meta.setText('本次为模拟成稿，不会连接平台。')
        self.preview_info_cover.setText(f"第 {image['index'] + 1} 张")
        self.preview_info_images.setText(f"{len(images)} 张" + (' · 已清理（模拟）' if self.task.get('clean_done') else ''))
        self.preview_info_topics.setText(f"{len(copy['topics'])} 个")
        self.preview_info_output.setText('发布清单（模拟）' if self.task.get('queued') else '未加入')
        if self.task.get('queued'):
            self.preview_status.setText('已加入发布清单（模拟）')
        elif self.task.get('clean_done'):
            self.preview_status.setText('可以加入发布清单；不会立即发布。')
        else:
            self.preview_status.setText('尚未完成去暗水印。')
        clear_layout(self.preview_thumbs)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for index, entry in enumerate(images):
            thumb = button(str(index + 1), lambda checked=False, i=index: self.select_preview(i), 'previewThumb', checkable=True)
            thumb.setIcon(QIcon(thumb_for(entry)))
            thumb.setIconSize(QSize(58, 76))
            thumb.setFixedSize(78, 104)
            thumb.setChecked(index == self.preview_index)
            group.addButton(thumb)
            self.preview_thumbs.addWidget(thumb)
        self.preview_thumbs.addStretch()

    def select_preview(self, index: int) -> None:
        self.preview_index = index
        self.load_preview_page()

    # ---------------- 底部操作栏 ----------------

    def refresh_dock(self) -> None:
        task = self.task
        if self.running:
            self.primary_btn.setVisible(False)
            self.secondary_btn.setVisible(False)
            self.stop_btn.setVisible(True)
            self.dock_progress.setVisible(True)
            self.dock_review.setVisible(False)
            self.dock_hint.setVisible(False)
            self.dock_eyebrow.setText('生成中')
            kind = self.running['kind']
            if kind == 'copy':
                self.dock_progress.text.setText('正在生成文案候选…')
            elif kind == 'rewrite':
                self.dock_progress.text.setText('正在按意见重写…')
            elif kind == 'clean':
                current = self.running.get('index', 0)
                total = self.running.get('total', len(task['images']))
                self.dock_progress.text.setText(f'正在模拟去暗水印 {current}/{total}…')
            else:
                image = self.active_image()
                self.dock_progress.text.setText(f"正在生成第 {image['index'] + 1} 张，共 {len(task['images'])} 张…")
            return

        self.stop_btn.setVisible(False)
        self.dock_progress.setVisible(False)
        self.dock_hint.setVisible(True)
        self.dock_review.setVisible(True)
        self.primary_btn.setVisible(True)
        self.secondary_btn.setVisible(False)
        self.secondary_action = ''
        c_valid = copy_valid(task)
        i_valid = image_valid(task)
        self.dock_eyebrow.setText('下一步')
        self.dock_review.setText(self.review_text())

        if self.module == 'clean':
            self.dock_hint.setText('本地模拟去暗水印，不调用正式引擎。' if not task.get('clean_done') else '全部图片已清理，可以检查成稿。')
            if task.get('clean_done'):
                self.primary_action = 'go_preview'
                self.primary_btn.setText('进入成稿预览')
                self.primary_btn.setEnabled(True)
            else:
                self.primary_action = 'start_clean'
                self.primary_btn.setText('开始去暗水印' if not any(i.get('clean') for i in task['images']) else '继续去暗水印')
                self.primary_btn.setEnabled(both_valid(task))
            self.finish_dock()
            return

        if self.module == 'preview':
            self.dock_hint.setText('核对最终文案、封面和全部图片；加入清单不会立即发布。')
            if task.get('queued'):
                self.primary_action = ''
                self.primary_btn.setText('已加入发布清单（模拟）')
                self.primary_btn.setEnabled(False)
            else:
                self.primary_action = 'queue'
                self.primary_btn.setText('确认成稿并加入清单')
                self.primary_btn.setEnabled(bool(task.get('clean_done') and both_valid(task)))
            self.secondary_action = 'back_to_make'
            self.secondary_btn.setText('返回修改')
            self.secondary_btn.setVisible(True)
            self.finish_dock()
            return

        if task['view'] == 'copy':
            if not task['copy']['versions']:
                self.dock_hint.setText('先生成文案候选；也可以直接使用当前文案，不会调用 AI。')
                self.primary_action = 'generate_copy'
                self.primary_btn.setText('生成文案候选')
                self.primary_btn.setEnabled(True)
                self.secondary_action = 'use_current'
                self.secondary_btn.setText('使用当前文案')
                self.secondary_btn.setVisible(True)
            elif not c_valid:
                self.dock_hint.setText('检查标题、正文和话题，确认后开始生成缺图。')
                self.primary_action = 'confirm_copy'
                self.primary_btn.setText('确认文案并生成图片')
                self.primary_btn.setEnabled(True)
            else:
                self.dock_hint.setText('文案已确认，下一步检查图片。')
                self.primary_action = 'view_images'
                self.primary_btn.setText('去处理图片')
                self.primary_btn.setEnabled(True)
            self.finish_dock()
            return

        # 图片页
        if not c_valid:
            self.dock_hint.setText('先确认文案，图片生成和整组审核才会解锁。')
            self.primary_action = 'view_copy'
            self.primary_btn.setText('去确认文案')
        elif task.get('error'):
            slot = task['error'].get('slot', '')
            index = next((i['index'] for i in task['images'] if i['id'] == slot), 0)
            self.dock_hint.setText('先恢复本轮已有图片，或重试当前图片；不会自动重试。' if task.get('pending')
                                   else '重试当前图片；原有成品和版本已保留，不会自动重试。')
            self.primary_action = 'retry'
            self.primary_btn.setText(f'重试第 {index + 1} 张')
        elif pending_work(task):
            count = len(pending_work(task))
            self.dock_hint.setText(f'还有 {count} 张待处理；可先逐张填写意见，再一起续做。')
            self.primary_action = 'generate_images'
            self.primary_btn.setText(f'继续生成（{count} 张）')
        elif i_valid:
            self.dock_hint.setText('文案和整组图片都已确认，可以进入去暗水印。')
            self.primary_action = 'go_clean'
            self.primary_btn.setText('进入去暗水印')
        elif image_ready(task):
            self.dock_hint.setText('整组图片已生成。请核对封面、顺序和全部图片后，一次确认整组。')
            self.primary_action = 'confirm_images'
            self.primary_btn.setText('确认全部图片')
        else:
            self.dock_hint.setText('等待图片生成。')
            self.primary_action = 'view_images'
            self.primary_btn.setText('去处理图片')
        self.primary_btn.setEnabled(True)
        self.finish_dock()

    def finish_dock(self) -> None:
        if self.primary_btn.isEnabled():
            text = self.primary_btn.text().rstrip()
            if not text.endswith('→'):
                self.primary_btn.setText(f'{text}  →')

    def review_text(self) -> str:
        task = self.task
        if copy_valid(task):
            copy_text = '文案 已确认'
        elif task['copy'].get('reviewed') or task['copy'].get('invalidated'):
            copy_text = '文案 已失效'
        else:
            copy_text = '文案 待确认'
        if image_valid(task):
            image_text = f'图片 已确认（整组 {len(task["images"])} 张）'
        else:
            done = sum(1 for image in task['images'] if image['status'] == 'done')
            if done == len(task['images']) and image_ready(task):
                image_text = f'图片 {done}/{len(task["images"])} 完成 · 待整组确认'
            else:
                image_text = f'图片 {done}/{len(task["images"])} 完成'
        return f'{copy_text}     {image_text}'

    # ---------------- 动作 ----------------

    def on_primary(self) -> None:
        action = getattr(self, 'primary_action', '')
        if not action:
            return
        {
            'generate_copy': lambda: self.start_runtime('generate'),
            'use_current': self.use_current_copy,
            'confirm_copy': self.confirm_copy,
            'view_images': lambda: self.set_view('images'),
            'view_copy': lambda: self.set_view('copy'),
            'generate_images': self.start_image_queue,
            'confirm_images': self.confirm_images,
            'retry': self.retry_failed,
            'go_clean': lambda: self.set_module('clean'),
            'go_preview': lambda: self.set_module('preview'),
            'start_clean': self.start_clean,
            'queue': self.add_to_queue,
        }.get(action, lambda: None)()

    def on_secondary(self) -> None:
        if self.secondary_action == 'use_current':
            self.use_current_copy()
        elif self.secondary_action == 'back_to_make':
            self.set_module('make')
            self.task['view'] = 'images'
            self.refresh_all()

    def set_view(self, view: str) -> None:
        if self.module != 'make':
            self.module = 'make'
        self.task['view'] = view
        self.copy_tab.setChecked(view == 'copy')
        self.image_tab.setChecked(view == 'images')
        self.load_image_page() if view == 'images' else self.load_copy_page()
        self.stack.setCurrentIndex(0 if view == 'copy' else 1)
        self.refresh_dock()
        self.schedule_save()

    def go_step(self, index: int) -> None:
        if index == 0:
            self.set_module('make')
        elif index == 1:
            if both_valid(self.task):
                self.set_module('clean')
            else:
                self.show_gate('去暗水印')
        else:
            if self.task.get('clean_done'):
                self.set_module('preview')
            else:
                self.show_gate('成稿预览')

    def set_module(self, module: str) -> None:
        self.module = module
        self.refresh_top_steps()
        self.refresh_note()
        if module == 'make':
            self.stack.setCurrentIndex(0 if self.task['view'] == 'copy' else 1)
        elif module == 'clean':
            self.stack.setCurrentIndex(2)
            self.load_clean_page()
        else:
            self.stack.setCurrentIndex(3)
            self.load_preview_page()
        self.refresh_dock()
        if module == 'make':
            self.copy_page.verticalScrollBar().setValue(0) if self.task['view'] == 'copy' else self.image_page.verticalScrollBar().setValue(0)

    def show_gate(self, target: str) -> None:
        task = self.task
        if target == '去暗水印':
            if not copy_valid(task):
                text = '文案尚未确认。请先检查并确认当前文案。'
            else:
                text = '图片尚未完成整组确认。请检查全部图片后，点底栏“确认全部图片”。'
        else:
            text = '去暗水印尚未完成。请先处理全部图片。'
        self.refresh_top_steps()
        QMessageBox.information(self, f'还不能进入{target}', text)

    def start_runtime(self, kind: str) -> None:
        if self.running:
            return
        if kind in ('generate', 'rewrite'):
            rewrite = kind == 'rewrite'
            self.running = {
                'kind': 'copy',
                'rewrite': rewrite,
                'start': datetime.now(),
                'duration': 0.15 if self.fast else (1.5 if rewrite else 1.8),
            }
            self.primary_action = ''
        elif kind == 'images':
            queue = [image['id'] for image in pending_work(self.task)]
            if not queue:
                return
            if self.task.get('pending'):
                answer = self.ask_pending()
                if answer == 'recover':
                    self.recover_pending()
                    return
                if answer != 'discard':
                    return
                self.task['pending'] = None
                self.task['error'] = None
            self.task['error'] = None
            self.task['notice'] = None
            self.running = {'kind': 'images', 'queue': queue, 'current': None, 'start': None,
                            'duration': 0.15 if self.fast else 2.6, 'index': 0, 'total': len(queue)}
            self.begin_image()
        elif kind == 'clean':
            if not both_valid(self.task):
                self.show_gate('去暗水印')
                return
            queue = [image['id'] for image in self.task['images'] if not image.get('clean')]
            if not queue:
                self.task['clean_done'] = True
                self.refresh_all()
                return
            self.running = {'kind': 'clean', 'queue': queue, 'current': None, 'start': None,
                            'duration': 0.12 if self.fast else 0.8, 'index': 0, 'total': len(queue)}
            self.task['clean_done'] = False
            self.begin_clean()
        self.stack.setEnabled(False)
        self.timer.start()
        self.refresh_dock()

    def tick(self) -> None:
        if not self.running:
            self.timer.stop()
            return
        running = self.running
        if running['kind'] == 'copy':
            if not running.get('start'):
                running['start'] = datetime.now()
            elapsed = (datetime.now() - running['start']).total_seconds()
            self.set_progress(elapsed / running['duration'])
            if elapsed >= running['duration']:
                self.finish_copy(bool(running.get('rewrite')))
            return
        if running['kind'] == 'images':
            if running.get('current') is None:
                return
            if not running.get('start'):
                running['start'] = datetime.now()
            elapsed = (datetime.now() - running['start']).total_seconds()
            self.set_progress(elapsed / running['duration'])
            if elapsed >= running['duration']:
                self.complete_image()
            return
        if running['kind'] == 'clean':
            if running.get('current') is None:
                return
            if not running.get('start'):
                running['start'] = datetime.now()
            elapsed = (datetime.now() - running['start']).total_seconds()
            self.set_progress(elapsed / running['duration'])
            if elapsed >= running['duration']:
                self.complete_clean()

    def set_progress(self, ratio: float) -> None:
        if hasattr(self, 'dock_progress'):
            self.dock_progress.bar.setValue(max(0, min(100, int(ratio * 100))))

    def begin_image(self) -> None:
        if not self.running:
            return
        queue = self.running['queue']
        if not queue:
            self.finish_images()
            return
        slot = queue.pop(0)
        self.running['current'] = slot
        self.running['start'] = None
        self.running['index'] += 1
        index = next((i for i in self.task['images'] if i['id'] == slot), None)
        if index:
            self.task['active_image'] = self.task['images'].index(index)
        self.load_image_page()
        self.refresh_dock()

    def complete_image(self) -> None:
        if not self.running:
            return
        slot = self.running.get('current')
        image = next((i for i in self.task['images'] if i['id'] == slot), None)
        self.running['current'] = None
        if image is None:
            self.finish_images()
            return
        if self.fail_next:
            self.fail_next = False
            had = image['status'] == 'done'
            if not had:
                image['status'] = 'failed'
            image['clean'] = False
            self.task['error'] = {
                'slot': slot,
                'message': ('重做时连接中断。原有成品和版本已保留，本轮不会自动重试。' if had
                            else '连接在等待结果时断开。已完成图片已保留，本轮不会自动重试。'),
                'pending': not had,
            }
            if not had:
                self.task['pending'] = slot
            else:
                self.task['pending'] = None
            self.invalidate_images()
            self.running = None
            self.timer.stop()
            self.stack.setEnabled(True)
            self.touch()
            self.save_state()
            self.refresh_all()
            return
        image['status'] = 'done'
        image['version'] = max(1, image['version'] + 1)
        image['redo'] = False
        image['clean'] = False
        self.task['error'] = None
        self.task['pending'] = None
        self.task['notice'] = None
        self.invalidate_images()
        self.touch()
        self.save_state()
        self.refresh_all()
        if self.running and self.running.get('queue'):
            QTimer.singleShot(120, self.begin_image)
        else:
            self.finish_images()

    def finish_images(self) -> None:
        self.running = None
        self.timer.stop()
        self.stack.setEnabled(True)
        self.task['notice'] = '本轮图片处理完成。请核对整组后一次确认。'
        self.task['notice_area'] = 'images'
        self.touch()
        self.save_state()
        self.refresh_all()
        self.refresh_dock()

    def begin_clean(self) -> None:
        if not self.running:
            return
        queue = self.running['queue']
        if not queue:
            self.finish_clean()
            return
        slot = queue.pop(0)
        self.running['current'] = slot
        self.running['start'] = None
        self.running['index'] += 1
        self.load_clean_page()
        self.refresh_dock()

    def complete_clean(self) -> None:
        if not self.running:
            return
        slot = self.running.get('current')
        image = next((i for i in self.task['images'] if i['id'] == slot), None)
        self.running['current'] = None
        if image:
            image['clean'] = True
            self.task['active_image'] = self.task['images'].index(image)
        self.touch()
        self.save_state()
        self.load_clean_page()
        self.refresh_dock()
        if self.running and self.running.get('queue'):
            QTimer.singleShot(100, self.begin_clean)
        else:
            self.finish_clean()

    def finish_clean(self) -> None:
        self.running = None
        self.timer.stop()
        self.stack.setEnabled(True)
        self.task['clean_done'] = all(image.get('clean') for image in self.task['images'])
        self.touch()
        self.save_state()
        self.refresh_all()
        self.refresh_dock()

    def finish_copy(self, rewrite: bool) -> None:
        self.running = None
        self.timer.stop()
        self.stack.setEnabled(True)
        copy = self.task['copy']
        if rewrite:
            values = self.apply_rewrite()
        else:
            values = deepcopy(copy.get('suggestion') or copy['source'])
        had_review = bool(copy.get('reviewed') or self.task.get('image_reviewed'))
        copy['versions'].append({'created': today_time(), 'values': values})
        copy['active'] = len(copy['versions']) - 1
        copy['draft'] = deepcopy(values)
        copy['reviewed'] = None
        copy['invalidated'] = had_review
        self.task['image_reviewed'] = None
        self.task['clean_done'] = False
        self.task['queued'] = False
        self.task['notice'] = '新候选已返回，请重新检查并确认。'
        self.task['notice_area'] = 'copy'
        for image in self.task['images']:
            image['clean'] = False
        self.feedback_open = False
        self.copy_key = None
        self.touch()
        self.save_state()
        self.refresh_all()
        self.dock_hint.setText('新候选已返回，请重新检查并确认。')
        self.refresh_dock()
        self.copy_page.verticalScrollBar().setValue(0)

    def apply_rewrite(self) -> dict:
        values = deepcopy(self.task['copy']['draft'])
        feedback = self.task['copy']['feedback']
        title_map = {
            '夏末的云，落在耳畔': '夏末的云，停在耳畔',
            '把温柔戴在耳垂上': '温柔，落在耳垂上',
            '山茶花开在耳边': '耳边，开了一朵山茶',
            '月光落在耳畔': '让月光停在耳畔',
        }
        if self.task['copy']['scope'].get('title'):
            values['title'] = title_map.get(values['title'], values['title'])
        if self.task['copy']['scope'].get('body'):
            body = values['body']
            body = body.replace('适合把夏天戴在耳边', '很适合把夏天戴在耳边')
            body = body.replace('通勤、约会都合适', '通勤、约会都很搭')
            body = body.replace('搭针织、衬衫都好看', '搭针织、衬衫都很搭')
            if any(word in feedback for word in ('口语', '自然', '轻松')):
                body = body.replace('像把夏天收在耳边', '就像把夏天收在耳边')
            if '不用费心搭配' not in body:
                body += '\n\n不用费心搭配，戴上就能出门。'
            values['body'] = body
        if self.task['copy']['scope'].get('topics'):
            values['topics'] = list(dict.fromkeys(values['topics'] + ['日常好搭']))[:10]
        return values

    def stop_runtime(self) -> None:
        if not self.running:
            return
        kind = self.running['kind']
        if kind == 'images' and self.running.get('current'):
            image = next((i for i in self.task['images'] if i['id'] == self.running['current']), None)
            if image and image['status'] != 'done':
                image['status'] = 'missing'
        if kind == 'clean':
            self.task['notice'] = '已停止去暗水印，已处理图片保留。'
        elif kind == 'copy':
            self.task['notice'] = '已停止生成文案，原内容保留。'
            self.task['notice_area'] = 'copy'
        else:
            self.task['notice'] = '已停止生成，已完成图片保留。'
            self.task['notice_area'] = 'images'
        self.running = None
        self.timer.stop()
        self.stack.setEnabled(True)
        self.touch()
        self.save_state()
        self.refresh_all()

    # ---------------- 审核/确认 ----------------

    def confirm_copy(self) -> None:
        task = self.task
        task['copy']['reviewed'] = {'at': today_time(), 'hash': copy_hash(task)}
        task['copy']['invalidated'] = False
        task['image_reviewed'] = None
        task['clean_done'] = False
        task['queued'] = False
        task['notice'] = None
        task['notice_area'] = None
        task['view'] = 'images'
        self.touch()
        self.save_state()
        self.load_image_page()
        if pending_work(task):
            self.start_runtime('images')
        else:
            self.refresh_all()
            self.dock_hint.setText('文案已确认。请检查整组图片。')

    def use_current_copy(self) -> None:
        task = self.task
        task['copy']['reviewed'] = {'at': today_time(), 'hash': copy_hash(task)}
        task['copy']['invalidated'] = False
        task['image_reviewed'] = None
        task['clean_done'] = False
        task['queued'] = False
        task['notice'] = None
        task['notice_area'] = None
        task['view'] = 'images'
        self.touch()
        self.save_state()
        self.refresh_all()
        if not self.fast:
            QMessageBox.information(self, '已使用当前文案', '没有调用 AI。图片仍需要生成并整组确认。')

    def start_image_queue(self) -> None:
        self.start_runtime('images')

    def retry_failed(self) -> None:
        task = self.task
        error = task.get('error')
        if not error:
            return
        slot = error.get('slot')
        image = next((i for i in task['images'] if i['id'] == slot), None)
        if image and image['status'] != 'done':
            image['status'] = 'missing'
        self.start_runtime('images')

    def confirm_images(self) -> None:
        task = self.task
        if not copy_valid(task):
            QMessageBox.information(self, '先确认文案', '文案确认已失效，请先重新确认文案。')
            return
        if not image_ready(task):
            QMessageBox.information(self, '还不能确认整组', '全部当前图片都完成后，才能一次确认整组。')
            return
        task['image_reviewed'] = {'at': today_time(), 'hash': image_hash(task)}
        task['clean_done'] = False
        task['queued'] = False
        self.touch()
        self.save_state()
        self.refresh_all()
        self.dock_hint.setText('整组图片已确认。下一步进入去暗水印。')

    def start_clean(self) -> None:
        if not both_valid(self.task):
            self.show_gate('去暗水印')
            return
        self.start_runtime('clean')

    def add_to_queue(self) -> None:
        task = self.task
        if not task.get('clean_done') or not both_valid(task):
            QMessageBox.information(self, '还不能加入清单', '需要完成文案、整组图片和去暗水印。')
            return
        task['queued'] = True
        self.state['filter'] = 'all'
        self.touch()
        self.save_state()
        self.refresh_all()
        if not self.fast:
            QMessageBox.information(self, '已加入发布清单（模拟）', '这是本地模拟，没有发布或上传。\n返回图文制作修改内容会取消清单状态。')

    def ask_pending(self) -> str:
        box = QMessageBox(self)
        box.setWindowTitle('有一张图片可以恢复')
        box.setText('本轮已经有图片落盘。先恢复不会重新生成；如果仍然重试，会放弃这次恢复机会。')
        recover = box.addButton('先恢复已有图片', QMessageBox.AcceptRole)
        discard = box.addButton('仍然重新生成', QMessageBox.DestructiveRole)
        box.addButton('取消', QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == recover:
            return 'recover'
        if box.clickedButton() == discard:
            return 'discard'
        return 'cancel'

    # ---------------- 任务切换/导航 ----------------

    def change_task(self, row: int) -> None:
        if self.loading or row < 0:
            return
        item = self.task_list.item(row)
        if not item:
            return
        task_id = item.data(Qt.UserRole)
        if task_id == self.task['id']:
            return
        if self.running:
            self.stop_runtime()
        self.save_state()
        self.state['active'] = task_id
        self.module = 'make'
        self.feedback_open = False
        self.copy_key = None
        self.preview_index = 0
        self.refresh_all(scroll_top=True)
        self.schedule_save()

    def select_task(self, task_id: str) -> None:
        if self.running:
            self.stop_runtime()
        if not any(task['id'] == task_id for task in self.state['tasks']):
            return
        self.state['active'] = task_id
        self.module = 'make'
        self.feedback_open = False
        self.copy_key = None
        self.preview_index = 0
        self.refresh_all(scroll_top=True)
        self.save_state()

    def toggle_rail(self) -> None:
        if self.rail.isVisible():
            self.rail.setVisible(False)
            self.rail_toggle.setText('任务')
        else:
            self.rail.setVisible(True)
            self.rail_toggle.setText('收起任务')

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        narrow = self.width() < 1200
        if narrow:
            self.rail.setVisible(False)
            self.rail_toggle.setVisible(True)
            self.rail_toggle.setText('任务')
        else:
            self.rail.setVisible(True)
            self.rail_toggle.setVisible(False)
        if hasattr(self, 'source_panel'):
            self.source_panel.setVisible(self.compare_btn.isChecked())
        if hasattr(self, 'photo'):
            compact = self.height() < 820
            self.photo.setMinimumHeight(200 if compact else 330)

    def create_task(self) -> None:
        self.save_state()
        task = deepcopy(seed_tasks()[0])
        task['id'] = f'new-{len(self.state["tasks"]) + 1}'
        task['title'] = '新建耳饰笔记 · 模拟'
        task['note_no'] = f'NEW{len(self.state["tasks"]) + 1}'
        task['session'] = '新会话'
        task['updated'] = now_text()
        task['view'] = 'copy'
        task['copy']['reviewed'] = None
        task['copy']['invalidated'] = False
        task['image_reviewed'] = None
        task['clean_done'] = False
        task['queued'] = False
        self.state['tasks'].insert(0, task)
        self.state['active'] = task['id']
        self.state['filter'] = 'all'
        self.module = 'make'
        self.refresh_all(scroll_top=True)
        self.save_state()

    def manage_tasks(self) -> None:
        QMessageBox.information(self, '任务管理', '正式接入后，全选、移出清单、删除等批量操作收在“管理”中。\nDemo 只提供任务切换与新建模拟任务。')

    def set_filter(self, key: str) -> None:
        self.state['filter'] = key
        self.refresh_tasks()
        self.schedule_save()

    # ---------------- 菜单/占位 ----------------

    def show_note_menu(self, anchor=None) -> None:
        menu = QMenu(self)
        refs = menu.addAction('参考与修图要求')
        refs.triggered.connect(self.show_references)
        records = menu.addAction('处理记录')
        records.triggered.connect(lambda: self.placeholder('处理记录', 'Demo 只记录本地模拟操作；正式软件保留生成、审核和处理历史。'))
        menu.addSeparator()
        swap = menu.addAction('换整篇素材（占位）')
        swap.triggered.connect(lambda: self.placeholder('换整篇素材', '正式软件可重取整篇素材；Demo 不读取资料库。'))
        settings = menu.addAction('生成设置（占位）')
        settings.triggered.connect(self.show_settings)
        reprepare = menu.addAction('重新准备任务包（占位）')
        reprepare.triggered.connect(lambda: self.placeholder('重新准备任务包', 'Demo 不启动子进程或生成任务包。'))
        legacy = menu.addAction('旧图片任务包与采用（占位）')
        legacy.triggered.connect(lambda: self.placeholder('旧图片任务包', '正式软件保留旧图片包；Demo 不读取旧资料。'))
        self.popup_menu(menu, anchor)

    def show_demo_menu(self, anchor=None) -> None:
        menu = QMenu(self)
        fail = QAction('下一次图片生成失败', self)
        fail.setCheckable(True)
        fail.setChecked(self.fail_next)
        fail.toggled.connect(self.set_fail_next)
        menu.addAction(fail)
        interrupt = menu.addAction('立即中断当前生成')
        interrupt.setEnabled(bool(self.running))
        interrupt.triggered.connect(self.stop_runtime)
        menu.addSeparator()
        reset = menu.addAction('重置当前任务')
        reset.triggered.connect(self.reset_current)
        reset_all = menu.addAction('重置全部')
        reset_all.triggered.connect(self.reset_all)
        export = menu.addAction('导出模拟状态')
        export.triggered.connect(self.export_state)
        quick = menu.addMenu('快速场景')
        for task_id, text in (('t1', '文案待确认'), ('t2', '1/3 已出图'), ('t3', '生成中断'), ('t4', '双审核完成')):
            action = quick.addAction(text)
            action.triggered.connect(lambda checked=False, tid=task_id: self.select_task(tid))
        self.popup_menu(menu, anchor)

    def popup_menu(self, menu: QMenu, anchor=None) -> None:
        if anchor is not None:
            point = anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
            menu_width = menu.sizeHint().width()
            button_right = anchor.mapToGlobal(QPoint(anchor.width(), 0)).x()
            if point.x() + menu_width > button_right:
                point.setX(button_right - menu_width)
            window_rect = self.frameGeometry()
            if point.x() + menu_width > window_rect.right():
                point.setX(window_rect.right() - menu_width - 6)
            if point.x() < window_rect.left() + 6:
                point.setX(window_rect.left() + 6)
            screen = anchor.screen().availableGeometry()
            if point.x() + menu_width > screen.right():
                point.setX(screen.right() - menu_width)
            if point.x() < screen.left():
                point.setX(screen.left())
        else:
            point = self.mapToGlobal(self.rect().center())
        menu.exec(point)

    def set_fail_next(self, checked: bool) -> None:
        self.fail_next = checked

    def show_settings(self) -> None:
        QMessageBox.information(self, '设置', 'Demo 不读取 Codex 配置、模型、凭据或浏览器设置。\n正式接入后再接入现有设置。')

    def show_references(self) -> None:
        QMessageBox.information(self, '参考与修图要求',
                                '商品参考：佩戴比例、耳饰结构、发丝与肤色保留。\n'
                                '固定要求：不改变商品件数；从最初原图重做；可见标识在成稿前清理。\n\n'
                                '这是 Demo 文本，不读取正式商品资料。')

    def placeholder(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text + '\n\n本轮 Demo 不执行正式业务。')

    def export_state(self) -> None:
        path = self.data_dir / 'exported-state.json'
        path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding='utf-8')
        QMessageBox.information(self, '已导出模拟状态', str(path))

    def reset_current(self) -> None:
        task = self.task
        seed = seed_tasks()
        replacement = next((t for t in seed if t['id'] == task['id']), seed[0])
        task.clear()
        task.update(deepcopy(replacement))
        self.module = 'make'
        self.feedback_open = False
        self.copy_key = None
        self.refresh_all(scroll_top=True)
        self.save_state()

    def reset_all(self) -> None:
        if self.running:
            self.stop_runtime()
        self.state = initial_state()
        self.module = 'make'
        self.feedback_open = False
        self.copy_key = None
        self.refresh_all(scroll_top=True)
        self.save_state()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.running:
            self.stop_runtime()
        self.save_state()
        self.lock.unlock()
        event.accept()


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=DEFAULT_DATA)
    parser.add_argument('--windowed', action='store_true')
    parser.add_argument('--fast', action='store_true')
    args = parser.parse_args()
    app = QApplication([])
    app.setStyle('Fusion')
    fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for name in ('msyh.ttc', 'msyhbd.ttc'):
        if (fonts / name).exists():
            QFontDatabase.addApplicationFont(str(fonts / name))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    try:
        window = DemoWindow(args.data, fast=args.fast)
    except Exception as error:
        QMessageBox.critical(None, 'Demo 未打开', str(error))
        return 1
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
