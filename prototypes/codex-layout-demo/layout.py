"""Offline interactive layout. Qt timers simulate every operation; no AI/client imports."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import time

from PySide6.QtCore import Qt, QSize, QTimer, Signal, QLockFile, QEvent
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPixmap, QTextCursor
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox,
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
    QTabWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget)

from seed import seed

STYLE = '''
QWidget {font-family:"Microsoft YaHei";font-size:13px;color:#253247;}
QMainWindow, QWidget#shell {background:#f3f5f9;}
QLabel {background:transparent;}
QLabel#title {font-size:23px;font-weight:600;}
QLabel#section {font-size:16px;font-weight:600;}
QLabel#muted {color:#64748b;}
QLabel#badge {color:#1d4ed8;background:#e7efff;border-radius:5px;padding:4px 9px;}
QFrame#card {background:white;border:1px solid #dce3ed;border-radius:9px;}
QFrame#footer {background:white;border-top:1px solid #dce3ed;}
QPushButton {background:white;border:1px solid #cfd8e5;border-radius:6px;padding:8px 12px;min-height:20px;}
QPushButton:hover {background:#f0f5ff;border-color:#9ab7e8;}
QPushButton:focus,QPlainTextEdit:focus,QLineEdit:focus {border:2px solid #5282e9;}
QPushButton:disabled {color:#96a1b2;background:#f4f6f9;border-color:#e2e7ef;}
QPushButton#primary {background:#245bd8;color:white;border-color:#245bd8;font-weight:600;}
QPushButton#primary:hover {background:#174bbf;}
QPushButton#primary:disabled {background:#ced8ed;color:#7b8da8;border-color:#ced8ed;}
QPushButton#step {text-align:left;padding:9px 16px;background:#edf1f7;border-color:transparent;}
QPushButton#step:checked {background:#e8efff;color:#214fbb;border:1px solid #a8bff0;}
QPushButton#link {border:0;background:transparent;color:#245bd8;padding:3px 6px;}
QPlainTextEdit,QLineEdit,QComboBox {background:#fff;border:1px solid #d8e0eb;border-radius:5px;padding:5px;selection-background-color:#d8e7ff;}
QPlainTextEdit:read-only {background:#f8fafc;}
QScrollArea {border:0;background:transparent;}
QScrollArea>QWidget>QWidget {background:transparent;}
QListWidget {background:white;border:0;outline:0;}
QListWidget::item {padding:13px 9px;border-bottom:1px solid #edf1f6;}
QListWidget::item:selected {background:#eaf0ff;color:#214fbb;}
QToolButton {background:#f8fafc;border:1px solid #d8e0eb;border-radius:6px;padding:4px;}
QToolButton:checked {background:#e8efff;border:2px solid #5282e9;}
QCheckBox {spacing:5px;}
QProgressBar {border:0;border-radius:3px;background:#e8edf5;height:6px;text-align:center;}
QProgressBar::chunk {background:#4d79df;border-radius:3px;}
QSplitter::handle {background:#e5eaf2;width:5px;}
QTabWidget::pane {border:1px solid #dce3ed;}
'''


def text(value='', muted=False):
    widget = QLabel(value)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    if muted:
        widget.setObjectName('muted')
    return widget


def button(value, callback, kind=None):
    widget = QPushButton(value)
    if kind:
        widget.setObjectName(kind)
    widget.clicked.connect(lambda checked=False: callback())
    return widget


def card():
    widget = QFrame()
    widget.setObjectName('card')
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    return widget, layout


def dump(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


class Photo(QLabel):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.original = QPixmap()
        self.setMinimumSize(100, 170)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setStyleSheet('background:#f0f3f8;border:1px solid #e2e7ef;border-radius:6px;color:#8491a6;')
        self.setWordWrap(True)

    def show_path(self, path=None, placeholder='文案确认后显示图片结果'):
        self.original = QPixmap(str(path)) if path else QPixmap()
        self.clear()
        if self.original.isNull():
            self.setText(placeholder)
        else:
            self.fit()

    def fit(self):
        if not self.original.isNull():
            self.setPixmap(self.original.scaled(self.size() - QSize(10, 10), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def mouseDoubleClickEvent(self, event):
        self.clicked.emit()


class HoldPhoto(Photo):
    """Show the candidate by default; mouse/space holds reveal the original."""
    mode_changed = Signal()

    def __init__(self):
        super().__init__()
        self.before = None
        self.after = None
        self.displayed_path = None
        self.comparing = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('按住鼠标左键或空格查看原目标图，松开恢复成品；双击打开左右对照。')
        self.setAccessibleName('图片对比：默认成品，按住鼠标左键或空格看原目标图，松开恢复')

    def set_pair(self, before, after):
        self.before, self.after = before, after
        self.comparing = False
        self.displayed_path = after or before
        self.show_path(self.displayed_path)
        self.mode_changed.emit()

    def begin_compare(self):
        if self.after and not self.comparing:
            self.comparing = True
            self.displayed_path = self.before
            self.show_path(self.before)
            self.mode_changed.emit()

    def end_compare(self):
        if getattr(self, 'comparing', False):
            self.comparing = False
            self.displayed_path = self.after or self.before
            self.show_path(self.displayed_path)
            self.mode_changed.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus()
            self.begin_compare()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.end_compare()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self.begin_compare()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self.end_compare()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.end_compare()
        self.clicked.emit()

    def event(self, event):
        if event.type() in (QEvent.WindowDeactivate, QEvent.UngrabMouse, QEvent.Hide, QEvent.FocusOut):
            self.end_compare()
        return super().event(event)


class Layout(QMainWindow):
    def __init__(self, directory, duration=2200):
        super().__init__()
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(self.root / 'layout.lock'))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            raise ValueError('布局原型已打开，请使用已有窗口。')
        self.catalog = seed(self.root)
        self.state_file = self.root / 'layout-state.json'
        self.data = json.loads(self.state_file.read_text(encoding='utf-8')) if self.state_file.exists() else self.initial()
        self.active = None
        self.duration = duration
        self.loading = False
        self.duration_ms = 0
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        for note in self.data['notes']:
            if note['phase'] == 'running':
                note['phase'] = 'paused'
                note['message'] = '上次演示已停止，点击继续才会推进。'
        self.setWindowTitle('图文制作 · 对照布局 V2（不调用 AI）')
        self.resize(1480, 980)
        self.setMinimumSize(1100, 760)
        self.setStyleSheet(STYLE)
        shell = QWidget()
        shell.setObjectName('shell')
        self.setCentralWidget(shell)
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(18, 14, 18, 0)
        outer.setSpacing(12)
        self.build_header(outer)
        self.build_steps(outer)
        self.build_toolbar(outer)
        self.splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(self.splitter, 1)
        self.build_sidebar()
        self.pages = QStackedWidget()
        self.splitter.addWidget(self.pages)
        self.build_workspace()
        self.build_clean()
        self.build_review()
        self.splitter.setSizes([220, 1220])
        self.build_footer(outer)
        self.tasks.currentRowChanged.connect(self.change_note)
        self.tasks.setCurrentRow(self.data['selected'])
        self.refresh()

    def initial(self):
        notes = []
        for i, name in enumerate(('液态素圈 · 日常搭配', '白衬衫与简约耳饰', '周末出门的轻松搭配')):
            current = deepcopy(self.catalog['original'])
            if i:
                current['title'] = name
                current['body'] = '想给日常穿搭加一点小细节，简约的耳饰就很合适。\n搭配自己喜欢的衣服，轻松出门。'
            images = []
            for number, role in enumerate(('target-1', 'product-1', 'product-2')):
                images.append(dict(id=f'image-{number+1}', path=self.catalog['images'][role], role=role,
                                   versions=[], selected=0, rework=False, clean=False, adopted=False))
            notes.append(dict(name=name, current=current, candidate=None, phase='idle', page=0,
                              copy_confirmed=False, images=images, removed=[], selected_image=0,
                              copy_feedback='', image_feedback='', history=[], message='先处理文案，再确认图片。',
                              pending=None, queued=False, revision=0))
        return dict(selected=0, notes=notes, prompts={
            '标题':'结合商品主图改写标题，20字以内，不补造商品事实。',
            '正文':'保留合适的语气，准确描述商品外观，不编造材质、功效与价格。',
            '话题':'围绕商品与使用场景调整，避免无关话题。',
            '图片':'根据商品参考替换耳饰，保留目标图人物、背景、构图及光照。'})

    @property
    def note(self):
        return self.data['notes'][self.data['selected']]

    def save(self):
        if hasattr(self, 'editor_split'):
            sizes = self.editor_split.sizes()
            if all(sizes):
                self.data['compare_sizes'] = sizes
        if hasattr(self, 'fields'):
            self.data['scope'] = [key for key, value in self.fields.items() if value.isChecked()]
        dump(self.state_file, self.data)

    @staticmethod
    def valid_copy(values):
        return bool(values) and all(isinstance(values.get(field), str) and values[field].strip() for field in ('title', 'body'))

    @staticmethod
    def version_signature(image):
        versions = image.get('versions', [])
        selected = image.get('selected', -1)
        if not isinstance(selected, int) or not 0 <= selected < len(versions):
            return None
        return dict(slot=image['id'], source=image['path'], index=selected, version=deepcopy(versions[selected]))

    @classmethod
    def image_signature(cls, note):
        values = [cls.version_signature(image) for image in note['images']]
        return values if values and all(values) else None

    @classmethod
    def review_status(cls, note):
        copy_ok = bool(note['copy_confirmed'] and cls.valid_copy(note['current'])
                       and note.get('copy_review') == note['current'])
        signature = cls.image_signature(note)
        images_ok = bool(signature and note.get('image_review') == signature
                         and all(image['adopted'] and not image['rework'] for image in note['images']))
        clean_ok = bool(signature and all(image['clean'] and image.get('clean_review') == cls.version_signature(image)
                                         for image in note['images']))
        return copy_ok, images_ok, clean_ok

    def require_reviews(self, clean=False):
        copy_ok, images_ok, clean_ok = self.review_status(self.note)
        if not copy_ok or not images_ok:
            missing = []
            if not copy_ok:
                missing.append('当前文案')
            if not images_ok:
                missing.append('全部当前图片')
            self.toast('请先审核确认' + '和'.join(missing) + '；文案、图片两项均通过后才能进入下一步。')
            return False
        if clean and not clean_ok:
            self.toast('还有当前图片版本未完成模拟清理，不能进入成稿预览或加入清单。')
            return False
        return True

    def log(self, message, note=None):
        note = note or self.note
        stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%H:%M:%S')
        note['history'].append(f'{stamp}  {message}')

    def build_header(self, outer):
        row = QHBoxLayout()
        title = text('图文制作工作台')
        title.setObjectName('title')
        row.addWidget(title)
        badge = text('布局 V2 · 不调用 AI')
        badge.setObjectName('badge')
        badge.setWordWrap(False)
        row.addWidget(badge)
        row.addStretch()
        row.addWidget(text('当前赛道', True))
        self.track = QComboBox()
        self.track.addItems(['耳饰', '项链（演示）'])
        self.track.setMinimumWidth(125)
        self.track.currentIndexChanged.connect(lambda: self.toast('赛道选择为布局演示；下方仍使用已复制的耳饰样例。'))
        row.addWidget(self.track)
        outer.addLayout(row)
        outer.addWidget(text('一篇一个工作区：先把文案改满意，再按确认后的内容处理图片。', True))

    def build_steps(self, outer):
        row = QHBoxLayout()
        row.setSpacing(10)
        self.step_buttons = []
        for i, name in enumerate(('图文制作', '去暗水印', '成稿预览')):
            item = button(f'{i+1:02d}   {name}', lambda page=i: self.switch_page(page), 'step')
            item.setCheckable(True)
            item.setMinimumHeight(43)
            self.step_buttons.append(item)
            row.addWidget(item, 1)
        outer.addLayout(row)

    def build_toolbar(self, outer):
        row = QHBoxLayout()
        self.task_toggle = button('收起任务', self.toggle_sidebar)
        row.addWidget(self.task_toggle)
        self.product_label = text('商品：液态素圈耳圈', True)
        row.addWidget(self.product_label, 1)
        for name, callback in (('商品参考', self.references), ('处理要求', self.requirements), ('处理记录', self.records)):
            row.addWidget(button(name, callback))
        row.addWidget(text('演示返回', True))
        self.outcome = QComboBox()
        self.outcome.addItems(['正常', '失败', '超时'])
        row.addWidget(self.outcome)
        more = QPushButton('更多')
        menu = QMenu(more)
        menu.addAction('使用原接口改写（模拟）', lambda: self.run('copy'))
        menu.addAction('文案历史', self.versions)
        menu.addSeparator()
        menu.addAction('重置当前演示', self.reset)
        more.setMenu(menu)
        row.addWidget(more)
        outer.addLayout(row)

    def build_sidebar(self):
        self.sidebar, layout = card()
        self.sidebar.setMinimumWidth(205)
        self.sidebar.setMaximumWidth(250)
        row = QHBoxLayout()
        row.addWidget(text('笔记任务'))
        row.addStretch()
        row.addWidget(text('3 篇', True))
        layout.addLayout(row)
        self.tasks = QListWidget()
        for note in self.data['notes']:
            item = QListWidgetItem(note['name'])
            item.setSizeHint(QSize(180, 83))
            self.tasks.addItem(item)
        layout.addWidget(self.tasks, 1)
        layout.addWidget(text('切换笔记保留本地演示进度。\n可以随时重置，重新体验。', True))
        self.splitter.addWidget(self.sidebar)

    def build_workspace(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editor_split = QSplitter(Qt.Horizontal)
        self.editor_split.setChildrenCollapsible(False)
        self.editor_split.setHandleWidth(10)
        layout.addWidget(self.editor_split, 1)
        self.copy_card, left = card()
        self.copy_card.setMinimumWidth(620)
        self.editor_split.addWidget(self.copy_card)
        row = QHBoxLayout()
        heading = text('文案对照')
        heading.setObjectName('section')
        row.addWidget(heading)
        row.addStretch()
        self.copy_status = text('待处理', True)
        row.addWidget(self.copy_status)
        self.regenerate = button('重新生成', lambda: self.run('copy'), 'link')
        row.addWidget(self.regenerate)
        self.adopt_copy = button('仅采用文案', lambda: self.approve_copy(False), 'link')
        row.addWidget(self.adopt_copy)
        row.addWidget(button('放大对照', self.zoom_copy, 'link'))
        left.addLayout(row)
        self.copy_grid = QGridLayout()
        self.copy_grid.setHorizontalSpacing(12)
        self.copy_grid.setVerticalSpacing(8)
        self.copy_grid.setColumnStretch(1, 1)
        self.copy_grid.setColumnStretch(2, 1)
        self.copy_grid.setRowStretch(2, 1)
        left.addLayout(self.copy_grid, 1)
        self.current_editors = {}
        self.candidate_editors = {}
        header = QHBoxLayout()
        header.addWidget(text('当前文案'))
        header.addStretch()
        header.addWidget(button('历史', self.versions, 'link'))
        self.copy_grid.addLayout(header, 0, 1)
        self.copy_grid.addWidget(text('修改后候选 · 可编辑'), 0, 2)
        for index, (key, name) in enumerate((('title', '标题'), ('body', '正文'), ('topics', '话题')), 1):
            caption = text(name, True)
            caption.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            self.copy_grid.addWidget(caption, index, 0)
            for column, (editors, is_candidate) in enumerate(((self.current_editors, False), (self.candidate_editors, True)), 1):
                editor = QPlainTextEdit()
                editor.setTabChangesFocus(True)
                if key == 'body':
                    editor.setMinimumHeight(110)
                    editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                    if not is_candidate:
                        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                else:
                    editor.setFixedHeight(68 if key == 'topics' else 40)
                editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                editor.setAccessibleName(('修改后候选' if is_candidate else '当前文案') + name)
                editor.setPlaceholderText('生成后显示，可直接修改' if is_candidate else name)
                editor.textChanged.connect(lambda field=key, candidate=is_candidate: self.edit_copy(field, candidate))
                editors[key] = editor
                self.copy_grid.addWidget(editor, index, column)
        self.scroll_syncing = False
        for source, target in ((self.current_editors['body'], self.candidate_editors['body']),
                               (self.candidate_editors['body'], self.current_editors['body'])):
            source.verticalScrollBar().valueChanged.connect(lambda value, a=source, b=target: self.sync_body_scroll(a, b, value))
        left.addWidget(text('红色删除线：删改内容    绿色：新增内容    正文两栏联动滚动', True))
        self.fields = {}
        for key, name in (('title', '标题'), ('body', '正文'), ('topics', '话题')):
            check = QCheckBox(name, self)
            check.setChecked(key in self.data.get('scope', ['title', 'body', 'topics']))
            check.hide()
            self.fields[key] = check
        feedback_tools = QHBoxLayout()
        feedback_tools.addWidget(text('文案修改意见'))
        feedback_tools.addStretch()
        self.rewrite = button('按意见重写', lambda: self.run('rewrite'))
        self.use_current = button('使用当前文案开始图片', self.use_current_copy)
        feedback_tools.addWidget(self.rewrite)
        feedback_tools.addWidget(self.use_current)
        left.addLayout(feedback_tools)
        self.copy_feedback = QPlainTextEdit()
        self.copy_feedback.setFixedHeight(52)
        self.copy_feedback.setPlaceholderText('例如：正文自然一点，保留第二段，标题再短一些。')
        self.copy_feedback.textChanged.connect(self.edit_feedback)
        left.addWidget(self.copy_feedback)
        self.image_card, right = card()
        self.image_card.setMinimumWidth(330)
        self.editor_split.addWidget(self.image_card)
        self.editor_split.setStretchFactor(0, 7)
        self.editor_split.setStretchFactor(1, 3)
        self.editor_split.setSizes(self.data.get('compare_sizes', [840, 360]))
        row = QHBoxLayout()
        heading = text('图片')
        heading.setObjectName('section')
        row.addWidget(heading)
        row.addStretch()
        self.image_status = text('待确认文案', True)
        row.addWidget(self.image_status)
        row.addWidget(button('放大对比', self.zoom_images, 'link'))
        right.addLayout(row)
        self.image_scroll = QScrollArea()
        self.image_scroll.setWidgetResizable(True)
        right.addWidget(self.image_scroll, 1)
        image_body = QWidget()
        self.image_scroll.setWidget(image_body)
        image_main = QVBoxLayout(image_body)
        image_main.setContentsMargins(0, 0, 4, 0)
        image_main.setSpacing(8)
        self.image_hint = text('先检查文案，再开始本篇图片处理。', True)
        image_main.addWidget(self.image_hint)
        self.photo_caption = text('目标原图 · 等待候选', True)
        image_main.addWidget(self.photo_caption)
        self.comparison_photo = HoldPhoto()
        self.comparison_photo.clicked.connect(self.zoom_images)
        self.comparison_photo.mode_changed.connect(self.update_photo_caption)
        image_main.addWidget(self.comparison_photo, 1)
        self.film_scroll = QScrollArea()
        self.film_scroll.setWidgetResizable(True)
        self.film_scroll.setFixedHeight(105)
        self.film_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        image_main.addWidget(self.film_scroll)
        controls = QHBoxLayout()
        self.rework = QCheckBox('这张需要重做')
        self.rework.toggled.connect(self.toggle_rework)
        controls.addWidget(self.rework)
        controls.addStretch()
        controls.addWidget(text('候选版本', True))
        self.image_version = QComboBox()
        self.image_version.setMinimumWidth(130)
        self.image_version.currentIndexChanged.connect(self.choose_version)
        controls.addWidget(self.image_version)
        image_main.addLayout(controls)
        right.addWidget(text('图片修改意见'))
        self.image_feedback = QPlainTextEdit()
        self.image_feedback.setFixedHeight(58)
        self.image_feedback.setPlaceholderText('例如：只调整耳饰大小，背景和手部保持原样。')
        self.image_feedback.textChanged.connect(self.edit_feedback)
        right.addWidget(self.image_feedback)
        row = QHBoxLayout()
        self.redo = button('重做勾选图片', lambda: self.run('redo'))
        row.addWidget(self.redo)
        row.addStretch()
        row.addWidget(button('添加示例图', self.add_image, 'link'))
        right.addLayout(row)
        self.pages.addWidget(page)

    def sync_body_scroll(self, source, target, value):
        if self.scroll_syncing:
            return
        self.scroll_syncing = True
        try:
            before, after = source.verticalScrollBar(), target.verticalScrollBar()
            after.setValue(round(value / max(1, before.maximum()) * after.maximum()))
        finally:
            self.scroll_syncing = False

    def update_photo_caption(self):
        photo = self.comparison_photo
        self.photo_caption.setText('原目标图 · 松开恢复成品' if photo.comparing else
            ('AI 成品 · 按住鼠标或空格看原图' if photo.after else '目标原图 · 等待候选'))

    def build_clean(self):
        page, layout = card()
        title = text('去暗水印')
        title.setObjectName('section')
        layout.addWidget(title)
        layout.addWidget(text('选择需要处理的当前图片版本。此页只演示操作与状态，不运行本地引擎。', True))
        self.clean_summary = text()
        layout.addWidget(self.clean_summary)
        self.clean_list = QListWidget()
        self.clean_list.setIconSize(QSize(95, 110))
        layout.addWidget(self.clean_list, 1)
        self.clean_list.itemChanged.connect(lambda item: self.update_actions())
        self.pages.addWidget(page)

    def build_review(self):
        page, layout = card()
        heading = text('成稿预览')
        heading.setObjectName('section')
        layout.addWidget(heading)
        layout.addWidget(text('最后检查图片顺序、标题、正文和话题。加入的是原型内演示清单。', True))
        row = QHBoxLayout()
        self.review_photo = Photo()
        self.review_photo.setMaximumWidth(380)
        row.addWidget(self.review_photo, 1)
        self.review_copy = QPlainTextEdit()
        self.review_copy.setReadOnly(True)
        row.addWidget(self.review_copy, 1)
        layout.addLayout(row, 1)
        self.review_film = QWidget()
        self.review_film_layout = QHBoxLayout(self.review_film)
        self.review_film_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.review_film)
        self.review_count = text('', True)
        layout.addWidget(self.review_count)
        self.pages.addWidget(page)

    def build_footer(self, outer):
        footer = QFrame()
        footer.setObjectName('footer')
        box = QVBoxLayout(footer)
        box.setContentsMargins(12, 10, 12, 12)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        box.addWidget(self.progress)
        row = QHBoxLayout()
        self.message = text()
        self.message.setMinimumWidth(160)
        row.addWidget(self.message, 1)
        self.stop_button = button('停止', self.stop)
        row.addWidget(self.stop_button)
        self.back = button('返回图文制作', lambda: self.switch_page(0))
        row.addWidget(self.back)
        self.primary = button('生成文案', self.primary_action, 'primary')
        self.primary.setMinimumWidth(205)
        row.addWidget(self.primary)
        box.addLayout(row)
        outer.addWidget(footer)

    def change_note(self, index):
        if index < 0 or self.loading:
            return
        self.data['selected'] = index
        self.refresh()

    def refresh(self):
        self.loading = True
        note = self.note
        copy_ok, images_ok, clean_ok = self.review_status(note)
        if note['page'] > 0 and (not (copy_ok and images_ok) or (note['page'] == 2 and not clean_ok)):
            note.update(page=0 if not (copy_ok and images_ok) else 1, queued=False,
                        message='当前版本审核或清理状态已变化，请重新核对后再继续。')
        if note['queued'] and not (copy_ok and images_ok and clean_ok):
            note['queued'] = False
        for i, record in enumerate(self.data['notes']):
            reviewed_copy, reviewed_images, _ = self.review_status(record)
            status = '已加入清单' if record['queued'] else ('图文均已审核' if reviewed_copy and reviewed_images else ('文案已审核' if reviewed_copy else '图文待审核'))
            self.tasks.item(i).setText(f'{i+1:02d}  {record["name"]}\n{status} · {len(record["images"])} 张图')
        for key in self.current_editors:
            self.current_editors[key].setPlainText(note['current'][key])
            self.candidate_editors[key].setPlainText((note['candidate'] or {}).get(key, ''))
        self.copy_feedback.setPlainText(note['copy_feedback'])
        self.image_feedback.setPlainText(note['image_feedback'])
        self.pages.setCurrentIndex(note['page'])
        for i, b in enumerate(self.step_buttons):
            b.setChecked(note['page'] == i)
        self.fill_images()
        self.fill_clean()
        if note['images']:
            image = note['images'][0]
            path = self.image_result(image) or image['path']
            self.review_photo.show_path(self.root / path)
        self.review_copy.setPlainText(note['current']['title'] + '\n\n' + note['current']['body'] + '\n\n' + note['current']['topics'])
        while self.review_film_layout.count():
            old = self.review_film_layout.takeAt(0).widget()
            if old:
                old.deleteLater()
        for i, image in enumerate(note['images']):
            self.review_film_layout.addWidget(button('封面' if i == 0 else f'图 {i+1}', lambda index=i: self.select_review_image(index)))
        self.review_film_layout.addStretch()
        self.review_count.setText(f'共 {len(note["images"])} 张图片 · 图文确认及清理状态均为原型模拟')
        self.copy_status.setText('已审核' if copy_ok else ('建议待审核' if note['candidate'] else '待审核'))
        self.loading = False
        self.paint_diff()
        self.update_actions()
        self.save()

    def paint_diff(self):
        for key in self.current_editors:
            left, right = self.current_editors[key], self.candidate_editors[key]
            a, b = left.toPlainText(), right.toPlainText()
            removed, added = [], []
            if self.note['candidate']:
                for tag, i, j, k, end in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                    if tag != 'equal':
                        removed.append((i, j))
                        added.append((k, end))
            for editor, value, spans, color in ((left, a, removed, '#ffe0df'), (right, b, added, '#daf2e1')):
                selections = []
                for start, end in spans:
                    if end <= start:
                        continue
                    selection = QTextEdit.ExtraSelection()
                    selection.cursor = QTextCursor(editor.document())
                    selection.cursor.setPosition(len(value[:start].encode('utf-16-le')) // 2)
                    selection.cursor.setPosition(len(value[:end].encode('utf-16-le')) // 2, QTextCursor.KeepAnchor)
                    selection.format.setBackground(QColor(color))
                    if editor is left:
                        selection.format.setFontStrikeOut(True)
                    selections.append(selection)
                editor.setExtraSelections(selections)

    def edit_copy(self, field, candidate):
        if self.loading:
            return
        if candidate and self.note['candidate'] is None:
            self.note['candidate'] = dict(self.note['current'])
        target = self.note['candidate'] if candidate else self.note['current']
        target[field] = (self.candidate_editors if candidate else self.current_editors)[field].toPlainText()
        self.note['copy_confirmed'] = False
        self.note['copy_review'] = None
        self.note['queued'] = False
        if not candidate:
            self.note['message'] = '当前文案已修改；开始图片前请重新确认。'
        self.paint_diff()
        self.update_actions()
        self.save()

    def edit_feedback(self):
        if not self.loading:
            self.note['copy_feedback'] = self.copy_feedback.toPlainText()
            self.note['image_feedback'] = self.image_feedback.toPlainText()
            self.update_actions()
            self.save()

    def selected_image(self):
        return self.note['images'][self.note['selected_image']]

    def image_result(self, image):
        return image['versions'][image['selected']]['path'] if image['versions'] else None

    def fill_images(self):
        note = self.note
        note['selected_image'] = min(note['selected_image'], len(note['images']) - 1)
        image = self.selected_image()
        result = self.image_result(image)
        self.comparison_photo.set_pair(self.root / image['path'], self.root / result if result else None)
        made = sum(bool(x['versions']) for x in note['images'])
        self.image_status.setText(f'{made} / {len(note["images"])} 张有候选')
        self.image_hint.setText(f'图 {note["selected_image"]+1} / {len(note["images"])}' + (' · 第一张为封面' if note['selected_image'] == 0 else '') + (' · 参考样图占位' if image['role'] != 'target-1' else ' · 可双击放大'))
        self.rework.setChecked(image['rework'])
        self.image_version.clear()
        self.image_version.addItems([f'第 {i+1} 版（演示）' for i in range(len(image['versions']))] or ['暂无候选'])
        self.image_version.setCurrentIndex(image['selected'] if image['versions'] else 0)
        film = QWidget()
        row = QHBoxLayout(film)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(8)
        self.thumbnails = []
        self.thumbs_group = QButtonGroup(film)
        for i, value in enumerate(note['images']):
            thumb = QToolButton()
            thumb.setText(('封面' if i == 0 else f'图 {i+1}') + (' · 重做' if value['rework'] else (' · 就绪' if value['versions'] else '')))
            from PySide6.QtGui import QIcon
            thumb.setIcon(QIcon(str(self.root / (self.image_result(value) or value['path']))))
            thumb.setIconSize(QSize(58, 62))
            thumb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            thumb.setCheckable(True)
            thumb.setChecked(i == note['selected_image'])
            thumb.setContextMenuPolicy(Qt.CustomContextMenu)
            thumb.customContextMenuRequested.connect(lambda pos, index=i, widget=thumb: self.image_menu(index, widget, pos))
            thumb.clicked.connect(lambda checked=False, index=i: self.select_image(index))
            self.thumbs_group.addButton(thumb)
            self.thumbnails.append(thumb)
            row.addWidget(thumb)
        row.addStretch()
        old = self.film_scroll.takeWidget()
        if old:
            old.deleteLater()
        self.film_scroll.setWidget(film)

    def select_image(self, index):
        self.note['selected_image'] = index
        self.loading = True
        self.fill_images()
        self.loading = False
        self.update_actions()
        self.save()

    def toggle_rework(self, checked):
        if not self.loading:
            self.selected_image()['rework'] = checked
            self.note['image_review'] = None
            self.note['queued'] = False
            self.select_image(self.note['selected_image'])

    def choose_version(self, index):
        if not self.loading and index >= 0 and self.selected_image()['versions']:
            self.selected_image()['selected'] = index
            self.selected_image()['clean'] = False
            self.selected_image()['adopted'] = False
            self.note['image_review'] = None
            self.note['queued'] = False
            self.select_image(self.note['selected_image'])

    def fill_clean(self):
        from PySide6.QtGui import QIcon
        self.clean_list.clear()
        for i, image in enumerate(self.note['images']):
            item = QListWidgetItem(f'图 {i+1}  ' + ('已模拟清理' if image['clean'] else '待处理当前版本'))
            item.setIcon(QIcon(str(self.root / (self.image_result(image) or image['path']))))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            if self.active and self.active['mode'] == 'clean' and self.active['index'] == self.data['selected']:
                checked = image['id'] in self.active['targets'] and not image['clean']
            else:
                checked = not image['clean']
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            item.setSizeHint(QSize(200, 125))
            self.clean_list.addItem(item)
        count = sum(x['clean'] for x in self.note['images'])
        self.clean_summary.setText(f'已模拟处理 {count} / {len(self.note["images"])} 张；只有全部当前版本就绪后才可预览。')

    def toast(self, message):
        self.note['message'] = message
        self.update_actions()
        self.save()

    def update_actions(self):
        if self.loading:
            return
        note = self.note
        busy = self.active is not None
        own = busy and self.active['index'] == self.data['selected']
        phase = note['phase']
        copy_ok, images_ok, clean_ok = self.review_status(note)
        valid = self.valid_copy(note['current'])
        candidate_valid = self.valid_copy(note['candidate'])
        can_images = copy_ok and self.image_signature(note) is not None
        redo_count = sum(x['rework'] for x in note['images'])
        label, enabled = '生成文案', valid
        if phase in ('failed', 'timeout', 'paused'):
            label = '继续本阶段（模拟）'
        elif phase == 'running':
            label, enabled = '处理中，请稍候', False
        elif note['page'] == 2:
            label, enabled = ('已加入演示清单', False) if note['queued'] else ('确认成稿并加入清单', copy_ok and images_ok and clean_ok)
        elif note['page'] == 1:
            clean = clean_ok
            selected = sum(self.clean_list.item(i).checkState() == Qt.Checked for i in range(self.clean_list.count()))
            label, enabled = ('检查整篇成稿', True) if clean else (f'处理选中图片（{selected} 张）', selected > 0)
            enabled = enabled and copy_ok and images_ok
        elif can_images:
            label, enabled = '确认图片并去暗水印', redo_count == 0
        elif copy_ok:
            label = '开始图片处理'
        elif note['candidate']:
            label, enabled = '采用文案并开始图片', candidate_valid
        self.primary.setText(label)
        self.primary.setEnabled(enabled and not busy)
        self.stop_button.setVisible(busy)
        self.back.setVisible(note['page'] > 0)
        self.back.setEnabled(not busy)
        self.rewrite.setEnabled(candidate_valid and bool(note['copy_feedback'].strip()) and not busy)
        self.regenerate.setEnabled(not busy)
        self.adopt_copy.setEnabled(candidate_valid and not busy)
        self.use_current.setEnabled(valid and not busy)
        self.redo.setText(f'重做勾选图片（{redo_count} 张）')
        self.redo.setEnabled(redo_count > 0 and bool(note['image_feedback'].strip()) and not busy and can_images)
        self.rework.setEnabled(bool(self.selected_image()['versions']) and not busy)
        self.image_version.setEnabled(not busy and bool(self.selected_image()['versions']))
        for editor in self.current_editors.values():
            editor.setReadOnly(own)
        for editor in self.candidate_editors.values():
            editor.setReadOnly(own or note['candidate'] is None)
        self.copy_feedback.setReadOnly(own)
        self.image_feedback.setReadOnly(own)
        message = note['message']
        if own:
            message = self.active['label'] + f' · {time.monotonic()-self.active["started"]:.1f} 秒 · 模拟返回'
        elif busy:
            message = '另一篇正在模拟处理；本篇输入可编辑。'
        elif can_images and redo_count:
            message = '请先重做勾选图片，或取消勾选后采用。'
        audits = ('文案已审核' if copy_ok else '文案待审核') + ' · ' + ('图片已审核' if images_ok else '图片待审核')
        self.message.setText(audits + '\n' + message)
        self.progress.setVisible(busy)

    def primary_action(self):
        note = self.note
        if self.active:
            return
        if note['page'] > 0 and not self.require_reviews(clean=note['page'] == 2):
            return
        if note['phase'] in ('failed', 'timeout', 'paused'):
            self.run(note['pending'])
        elif note['page'] == 2:
            note.update(queued=True, phase='queued', message='已加入原型内演示清单；没有发布。')
            self.log('确认成稿，加入演示清单')
            self.refresh()
        elif note['page'] == 1:
            if self.review_status(note)[2]:
                self.switch_page(2)
            else:
                self.run('clean')
        elif self.review_status(note)[0] and self.image_signature(note) is not None:
            if any(image['rework'] for image in note['images']):
                self.toast('仍有图片标记需要重做，请先处理并重新审核。')
                return
            for image in note['images']:
                image['adopted'] = True
            note['image_review'] = self.image_signature(note)
            if not self.require_reviews():
                return
            note.update(page=1, phase='images_adopted', message='图片已采用（模拟），可开始去暗水印。')
            self.log('采用全部图片候选（模拟）')
            self.refresh()
        elif self.review_status(note)[0]:
            self.run('images')
        elif note['candidate']:
            self.approve_copy(True)
        else:
            self.run('copy')

    def approve_copy(self, start_images):
        if self.active:
            return
        if not self.valid_copy(self.note['candidate']):
            self.toast('请先填写有效的标题和正文，再审核确认文案。')
            return
        self.note['current'] = dict(self.note['candidate'])
        self.note.update(copy_confirmed=True, phase='copy_adopted', message='文案已确认，可以开始图片处理。')
        self.note['copy_review'] = deepcopy(self.note['current'])
        self.log('采用并确认文案：' + self.note['current']['title'])
        self.refresh()
        if start_images:
            self.run('images')

    def use_current_copy(self):
        if self.active:
            return
        if not self.valid_copy(self.note['current']):
            self.toast('请先填写有效的标题和正文，再审核确认文案。')
            return
        self.note.update(copy_confirmed=True, phase='copy_adopted', message='已确认使用当前文案。')
        self.note['copy_review'] = deepcopy(self.note['current'])
        self.log('保留当前文案并开始图片（模拟）')
        self.refresh()
        self.run('images')

    def run(self, mode):
        if self.active or mode is None:
            return
        note = self.note
        if mode in ('images', 'redo') and not self.review_status(note)[0]:
            self.toast('请先审核确认当前文案，再开始图片处理。')
            return
        if mode == 'clean' and not self.require_reviews():
            return
        if mode == 'rewrite' and not note['copy_feedback'].strip():
            self.toast('请先填写文案修改意见。')
            return
        labels = dict(copy='正在生成文案', rewrite='正在按意见重写文案', images='正在逐张处理图片', redo='正在重做勾选图片', clean='正在去暗水印')
        targets = [x['id'] for x in note['images'] if mode == 'images' or (mode == 'redo' and x['rework'])]
        if mode == 'clean':
            targets = [image['id'] for i, image in enumerate(note['images']) if self.clean_list.item(i).checkState() == Qt.Checked]
        if mode in ('copy', 'rewrite'):
            note.update(copy_confirmed=False, copy_review=None, queued=False)
        elif mode in ('images', 'redo'):
            note.update(image_review=None, queued=False)
        note.update(phase='running', pending=mode)
        self.active = dict(index=self.data['selected'], mode=mode, label=labels[mode],
                           started=time.monotonic(), outcome=self.outcome.currentText(), targets=targets, completed=0,
                           fields=[key for key, value in self.fields.items() if value.isChecked()])
        self.log(labels[mode] + '（模拟）' + (('；意见：' + note['copy_feedback']) if mode == 'rewrite' else (('；意见：' + note['image_feedback']) if mode == 'redo' else '')))
        self.progress.setValue(0)
        self.timer.start()
        self.refresh()

    def tick(self):
        if not self.active:
            return
        job = self.active
        note = self.data['notes'][job['index']]
        ratio = min(1, (time.monotonic()-job['started']) / (self.duration / 1000))
        self.progress.setValue(round(ratio * 100))
        if job['outcome'] != '正常' and ratio >= 0.6:
            note.update(phase='failed' if job['outcome'] == '失败' else 'timeout',
                        message='模拟' + job['outcome'] + '；输入和已有候选保留，不自动重试。')
            self.log(note['message'], note)
            self.active = None
            self.timer.stop()
            self.refresh()
            return
        mode = job['mode']
        if mode in ('images', 'redo', 'clean'):
            count = int(ratio * len(job['targets']))
            for identity in job['targets'][job['completed']:count]:
                image = next(x for x in note['images'] if x['id'] == identity)
                if mode == 'clean':
                    image['clean'] = True
                    image['clean_review'] = self.version_signature(image)
                else:
                    path = self.catalog['images']['candidate'] if image['role'] == 'target-1' else image['path']
                    image['versions'].append(dict(path=path, simulated=True))
                    image.update(selected=len(image['versions'])-1, rework=False, adopted=False, clean=False)
            if count != job['completed']:
                job['completed'] = count
                if job['index'] == self.data['selected']:
                    self.loading = True
                    self.fill_images()
                    self.loading = False
        if ratio < 1:
            self.update_actions()
            return
        if mode in ('copy', 'rewrite'):
            candidate = dict(note['candidate'] or note['current'])
            for field in self.fields:
                if field in job['fields']:
                    candidate[field] = self.catalog['candidate'][field]
            if mode == 'rewrite':
                if 'title' in job['fields']:
                    candidate['title'] = '简单日常，喜欢这对素圈'
                if 'body' in job['fields']:
                    candidate['body'] = '最近很喜欢这对不规则素圈，银色亮面，搭配日常衣服就很顺眼。\n\n有一点小细节，也不会太抢眼。出门前随手戴上，轻松又自然。'
            note.update(candidate=candidate, phase='copy_review', copy_confirmed=False,
                        message='修改建议已返回（模拟），可编辑、反馈或确认。')
            self.log('返回文案（模拟）：\n' + '\n\n'.join(candidate[field] for field in ('title', 'body', 'topics')), note)
        else:
            note.update(phase='clean_done' if mode == 'clean' else 'image_review',
                        message='模拟处理结束，请核对结果后继续。')
        self.log('本轮模拟完成，等待用户审核。', note)
        self.active = None
        self.timer.stop()
        self.refresh()

    def stop(self):
        if self.active:
            note = self.data['notes'][self.active['index']]
            note.update(phase='paused', message='已停止模拟，输入和已有候选保留。')
            self.log('用户停止模拟处理。', note)
            self.active = None
            self.timer.stop()
            self.refresh()

    def switch_page(self, page):
        if self.active:
            self.toast('请等待当前模拟结束，或先停止。')
            return
        if page >= 1 and not self.require_reviews(clean=page == 2):
            return
        self.note['page'] = page
        self.refresh()

    def select_review_image(self, index):
        image = self.note['images'][index]
        self.review_photo.show_path(self.root / (self.image_result(image) or image['path']))
        self.review_count.setText(f'第 {index+1} / {len(self.note["images"])} 张 · 顺序与封面保持不变 · 原型模拟')

    def toggle_sidebar(self):
        visible = self.sidebar.isVisible()
        self.sidebar.setVisible(not visible)
        self.task_toggle.setText('展开任务' if visible else '收起任务')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'sidebar') and self.width() < 1280 and self.sidebar.isVisible():
            self.sidebar.hide()
            self.task_toggle.setText('展开任务')

    def image_menu(self, index, widget, position):
        if self.active:
            return
        menu = QMenu(self)
        for label, action in (('前移', 'previous'), ('后移', 'next'), ('设为封面', 'cover'), ('移除图片', 'remove')):
            menu.addAction(label, lambda checked=False, value=action: self.move_image(index, value))
        menu.exec(widget.mapToGlobal(position))

    def move_image(self, index, action):
        if self.active:
            return
        images = self.note['images']
        if action == 'remove':
            if len(images) == 1:
                self.toast('本篇至少保留一张图片。')
                return
            self.note['removed'].append(images.pop(index))
            target = min(index, len(images)-1)
        else:
            target = 0 if action == 'cover' else max(0, min(len(images)-1, index + (-1 if action == 'previous' else 1)))
            images.insert(target, images.pop(index))
        self.note['selected_image'] = target
        self.note['image_review'] = None
        self.note['queued'] = False
        self.refresh()

    def add_image(self):
        if self.active:
            return
        if self.note['removed']:
            self.note['images'].append(self.note['removed'].pop())
            self.note['image_review'] = None
            self.refresh()
        else:
            self.toast('当前三张样图已齐；可先右键移除，再从这里恢复。')

    def dialog(self, title, minimum=(760, 580)):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(*minimum)
        layout = QVBoxLayout(dialog)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText('关闭')
        close.rejected.connect(dialog.reject)
        return dialog, layout, close

    def zoom_images(self):
        dialog, layout, close = self.dialog('图片放大对比', (1020, 780))
        layout.addWidget(text('原图与当前候选 · 原型中的演示素材', True))
        row = QHBoxLayout()
        for title, path in (('原图', self.selected_image()['path']), ('当前候选', self.image_result(self.selected_image()))):
            column = QVBoxLayout()
            column.addWidget(text(title))
            photo = Photo()
            photo.show_path(self.root / path if path else None)
            column.addWidget(photo, 1)
            row.addLayout(column, 1)
        layout.addLayout(row, 1)
        layout.addWidget(close)
        dialog.exec()

    def zoom_copy(self):
        dialog, layout, close = self.dialog('文案放大对照', (1000, 720))
        row = QHBoxLayout()
        for title, values in (('当前文案', self.note['current']), ('修改建议', self.note['candidate'] or {})):
            column = QVBoxLayout()
            column.addWidget(text(title))
            edit = QPlainTextEdit('\n\n'.join(values.get(f, '') for f in ('title', 'body', 'topics')))
            edit.setReadOnly(True)
            column.addWidget(edit, 1)
            row.addLayout(column, 1)
        layout.addLayout(row, 1)
        layout.addWidget(close)
        dialog.exec()

    def references(self):
        dialog, layout, close = self.dialog('商品参考 · 文案和图片共用', (820, 620))
        layout.addWidget(text(self.catalog['product']['name']))
        layout.addWidget(text('两张商品图来自已复制的隔离样本。这里只调整查看布局。', True))
        row = QHBoxLayout()
        for role in ('product-1', 'product-2'):
            photo = Photo()
            photo.show_path(self.root / self.catalog['images'][role])
            row.addWidget(photo, 1)
        layout.addLayout(row, 1)
        layout.addWidget(close)
        dialog.exec()

    def requirements(self):
        dialog, layout, close = self.dialog('处理要求', (780, 580))
        layout.addWidget(text('文案与图片分别设置，使用共同的商品参考。', True))
        scope = QHBoxLayout()
        scope.addWidget(text('改写范围'))
        chosen = {}
        for key, name in (('title', '标题'), ('body', '正文'), ('topics', '话题')):
            check = QCheckBox(name)
            check.setChecked(self.fields[key].isChecked())
            chosen[key] = check
            scope.addWidget(check)
        scope.addStretch()
        layout.addLayout(scope)
        tabs = QTabWidget()
        editors = {}
        for key, value in self.data['prompts'].items():
            editor = QPlainTextEdit(value)
            editors[key] = editor
            tabs.addTab(editor, key + '要求')
        layout.addWidget(tabs, 1)
        save = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        save.button(QDialogButtonBox.Save).setText('保存要求')
        save.button(QDialogButtonBox.Cancel).setText('取消')
        save.accepted.connect(dialog.accept)
        save.rejected.connect(dialog.reject)
        layout.addWidget(save)
        if dialog.exec() == QDialog.Accepted:
            for key, check in chosen.items():
                self.fields[key].setChecked(check.isChecked())
            self.data['prompts'] = {k: v.toPlainText() for k, v in editors.items()}
            self.toast('处理要求已保存到原型目录。演示返回仍为固定样例。')

    def records(self):
        dialog, layout, close = self.dialog('本篇处理记录（模拟）')
        view = QPlainTextEdit('\n\n'.join(self.note['history']) or '尚无处理记录。生成、反馈和确认后会记录在这里。')
        view.setReadOnly(True)
        layout.addWidget(view, 1)
        layout.addWidget(close)
        dialog.exec()

    def versions(self):
        dialog, layout, close = self.dialog('文案历史（原型）')
        view = QPlainTextEdit('初始样例\n\n' + '\n\n'.join(self.catalog['original'][f] for f in ('title', 'body', 'topics')))
        view.setReadOnly(True)
        layout.addWidget(view, 1)
        restore = button('恢复初始文案', lambda: (self.restore_copy(), dialog.accept()))
        layout.addWidget(restore)
        layout.addWidget(close)
        dialog.exec()

    def restore_copy(self):
        if self.active:
            self.toast('请先停止当前模拟，再恢复历史文案。')
            return
        self.note['current'] = dict(self.catalog['original'])
        self.note.update(copy_confirmed=False, queued=False, phase='copy_review' if self.note['candidate'] else 'idle', page=0)
        self.log('恢复原型初始文案。')
        self.refresh()

    def reset(self):
        if self.active:
            self.toast('先停止当前模拟，再重置演示。')
            return
        question = QMessageBox(self)
        question.setWindowTitle('重置当前演示')
        question.setText('只清空当前笔记的原型进度和修改，重新体验；不会改动正式资料。')
        confirm = question.addButton('重置当前演示', QMessageBox.AcceptRole)
        question.addButton('取消', QMessageBox.RejectRole)
        question.exec()
        if question.clickedButton() == confirm:
            self.reset_note()

    def reset_note(self):
        index = self.data['selected']
        self.data['notes'][index] = self.initial()['notes'][index]
        self.refresh()

    def closeEvent(self, event):
        self.stop()
        self.save()
        self.lock.unlock()
        event.accept()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=Path(__file__).resolve().parents[2] / 'artifacts/codex-layout-demo-20261024-02')
    parser.add_argument('--windowed', action='store_true')
    args = parser.parse_args()
    app = QApplication([])
    directory = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for name in ('msyh.ttc', 'msyhbd.ttc'):
        QFontDatabase.addApplicationFont(str(directory / name))
    app.setFont(QFont('Microsoft YaHei', 10))
    try:
        window = Layout(args.data)
    except Exception as error:
        QMessageBox.critical(None, '布局原型未打开', str(error))
        return 1
    window.show() if args.windowed else window.showMaximized()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
