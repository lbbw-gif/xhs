"""Standalone GUI design preview. No production imports, disk data or network.

Run: .venv/Scripts/python.exe prototypes/gui_redesign.py
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QFont
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QFormLayout, QStackedWidget, QScrollArea,
    QListWidget, QLineEdit, QPlainTextEdit, QComboBox, QSpinBox,
    QDoubleSpinBox, QCheckBox, QDialog, QDialogButtonBox, QSplitter,
    QProgressBar, QGroupBox, QSizePolicy, QInputDialog,
)

COLORS = dict(bg='#F5F6F8', surface='#FFFFFF', text='#243247', muted='#58677A',
              border='#D9E0E9', primary='#245DC1', selected='#EAF1FD')
NAV = {
    '资料管理': ['商品库', '对标笔记', '管理赛道'],
    '内容制作': ['任务编排', '制作计划'],
    '发布工作台': ['发布前填写', '账号连接', '填写记录'],
    '系统设置': ['通用设置', 'AI 与图片处理配置', '数据与备份', '操作日志'],
}
STYLE = """
QWidget { color: %(text)s; font-family: 'Microsoft YaHei UI'; font-size: 14px; }
QMainWindow, QWidget#canvas { background: %(bg)s; }
QFrame#header, QFrame#sidebar, QFrame#card { background: %(surface)s; }
QFrame#header { border-bottom: 1px solid %(border)s; }
QFrame#sidebar { border-right: 1px solid %(border)s; }
QFrame#card { border: 1px solid %(border)s; border-radius: 10px; }
QLabel { background: transparent; }
QLabel#brand { font-size: 19px; font-weight: 700; }
QLabel#title { font-size: 23px; font-weight: 700; }
QLabel#section { font-size: 16px; font-weight: 600; }
QLabel#muted { color: %(muted)s; }
QLabel#badge { background: %(selected)s; color: %(primary)s; padding: 5px 9px; border-radius: 5px; }
QPushButton { background: white; border: 2px solid %(border)s; border-radius: 6px; padding: 7px 12px; min-height: 20px; }
QPushButton:hover { background: #F0F4FA; border-color: #96AED2; }
QPushButton:pressed { background: #DFE9F8; }
QPushButton:focus, QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QListWidget:focus { border: 2px solid %(primary)s; }
QPushButton:disabled { color: #64748B; background: #EDF0F4; }
QPushButton#primary { background: %(primary)s; color: white; border-color: %(primary)s; }
QPushButton#primary:hover { background: #1D4D9F; }
QPushButton#primary:disabled { background: #64748B; border-color: #64748B; }
QPushButton#topnav, QPushButton#subnav { border: 2px solid transparent; background: transparent; }
QPushButton#topnav { padding: 10px 14px; font-weight: 600; }
QPushButton#subnav { text-align: left; padding: 10px 14px; }
QPushButton#topnav:checked, QPushButton#subnav:checked { background: %(selected)s; color: %(primary)s; }
QPushButton#topnav:focus, QPushButton#subnav:focus { border: 2px solid %(primary)s; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: white; border: 2px solid %(border)s; border-radius: 5px; padding: 7px; selection-background-color: %(primary)s; }
QListWidget { border: 2px solid transparent; border-radius: 6px; padding: 4px; background: white; outline: none; }
QListWidget::item { margin: 2px; padding: 10px 6px; border: 1px solid transparent; border-bottom: 1px solid #EDF0F4; }
QListWidget::item:selected { background: %(selected)s; color: %(primary)s; border-radius: 5px; }
QListWidget::indicator, QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #7B8CA3; border-radius: 3px; background: white; }
QListWidget::indicator:checked, QCheckBox::indicator:checked { background: %(primary)s; border-color: %(primary)s; image: url('%(check_icon)s'); }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QSplitter::handle { background: transparent; width: 10px; height: 10px; }
QProgressBar { border: none; border-radius: 4px; background: #E1E8F2; min-height: 6px; max-height: 6px; }
QProgressBar::chunk { background: %(primary)s; border-radius: 4px; }
QGroupBox { border: 1px solid %(border)s; border-radius: 6px; margin-top: 12px; padding: 16px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; }
""" % {**COLORS, 'check_icon': (Path(__file__).resolve().parent / 'check.svg').as_posix()}


def label(text, role=None):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setTextFormat(Qt.PlainText)
    if role: w.setObjectName(role)
    return w


def button(text, action=None, role=None):
    w = QPushButton(text)
    w.setSizePolicy(QSizePolicy.Fixed if role != 'subnav' else QSizePolicy.Expanding, QSizePolicy.Fixed)
    w.setCursor(Qt.PointingHandCursor)
    if action: w.clicked.connect(action)
    if role: w.setObjectName(role)
    return w


def row(*widgets):
    box = QHBoxLayout(); box.setSpacing(8)
    for w in widgets: box.addWidget(w)
    if all(isinstance(w, QPushButton) for w in widgets): box.addStretch()
    return box


def card(title=None, subtitle=None):
    w = QFrame(); w.setObjectName('card')
    v = QVBoxLayout(w); v.setContentsMargins(18, 18, 18, 18); v.setSpacing(12)
    if title: v.addWidget(label(title, 'section'))
    if subtitle: v.addWidget(label(subtitle, 'muted'))
    return w, v


def combo(items):
    w = QComboBox(); w.addItems(items); return w


@dataclass
class Task:
    title: str
    body: str
    topics: str
    track: str = '耳饰'
    images: list[int] = field(default_factory=lambda: [0, 1, 2])
    slot: int = 0
    queued: bool = True
    simulated_images: set[int] = field(default_factory=set)


class JewelryPreview(QWidget):
    """Locally drawn schematic fixture; deliberately not a real product photo."""
    def __init__(self):
        super().__init__(); self.variant = 0
        self.setMinimumSize(160, 155)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName('演示耳饰示意图，非真实商品照片')

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(['#EEEAE4', '#E5EBE7', '#E9E6EC'][self.variant % 3]))
        p.translate(self.width()/2, self.height()/2)
        scale = min(self.width()/300, self.height()/240)
        p.scale(scale, scale)
        p.setPen(Qt.NoPen); p.setBrush(QColor('#F9F7F3'))
        p.drawRoundedRect(QRectF(-105, -84, 210, 168), 8, 8)
        p.setPen(QPen(QColor('#A48250'), 3))
        for x in (-42, 42):
            p.drawEllipse(QRectF(x-14, -40, 28, 40))
            p.setBrush(QColor('#FFFFFF'))
            p.drawEllipse(QRectF(x-19, -3, 38, 43))
        p.setPen(QColor('#58677A')); p.setFont(QFont('Microsoft YaHei UI', 9))
        p.drawText(QRectF(-110, 64, 220, 20), Qt.AlignCenter, 'DEMO  /  耳饰示意图')


class Prototype(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('小红书助手 · GUI 改版原型 04 · 演示数据')
        self.resize(1440, 900); self.setMinimumSize(980, 700)
        self.setStyleSheet(STYLE)
        self.tasks = [
            Task('通勤也能戴的小珍珠耳饰', '最近出门常戴的这对小耳饰。\n\n珍珠配上细细的金色线条，简单衬衫也能搭配。\n把细节和上耳效果放在后面几张啦。', '#珍珠耳饰 #日常穿搭'),
            Task('衬衫和珍珠，刚刚好的搭配', '今天试了浅色衬衫和小珍珠的搭配。\n\n想保留一点温柔，又不想太隆重。', '#耳饰分享 #通勤穿搭'),
            Task('把小细节留给耳边', '一组耳饰细节记录。\n\n简单的款式，日常也可以慢慢搭配。', '#饰品分享 #穿搭记录', queued=False),
            Task('日常项链搭配记录', '这里是另一赛道的示例文案。', '#项链 #穿搭', track='项链', images=[]),
        ]
        self.selected = 0; self.loading = False; self.running = False; self.step = 0
        self.checked_ids = set(); self.image_states = {}; self.operation = None
        self.image_jobs = []; self.stop_after_image = False
        self.track_materials = {
            '耳饰': [['P001  小珍珠耳饰', 'P002  细圈耳饰'], ['轻通勤 · 衬衫搭配', '细节展示 · 简约耳饰', '日常记录 · 穿搭分享']],
            '项链': [['P003  日常项链'], ['项链搭配参考']],
        }
        self.log_entries = [('系统', '原型已启动；使用内置演示数据。')]
        self.last_sub = {key: values[0] for key, values in NAV.items()}
        self.pages = {}; self.top_buttons = {}; self.side_buttons = {}
        root = QWidget(); root.setObjectName('canvas'); self.setCentralWidget(root)
        outer = QVBoxLayout(root); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        header = QFrame(); header.setObjectName('header'); header.setMinimumHeight(72)
        h = QHBoxLayout(header); h.setContentsMargins(24, 10, 24, 10); h.setSpacing(8)
        h.addWidget(label('小红书助手', 'brand')); h.addSpacing(20)
        for name in NAV:
            b = button(name, lambda checked=False, n=name: self.navigate(n), 'topnav')
            b.setCheckable(True); self.top_buttons[name] = b; h.addWidget(b)
        h.addStretch(); h.addWidget(label('演示数据', 'badge'))
        outer.addWidget(header)
        body = QHBoxLayout(); body.setSpacing(0); outer.addLayout(body, 1)
        sidebar = QFrame(); sidebar.setObjectName('sidebar'); sidebar.setFixedWidth(184)
        side = QVBoxLayout(sidebar); side.setContentsMargins(12, 20, 12, 16); side.setSpacing(8)
        side.addWidget(label('示例店铺', 'section')); side.addWidget(label('当前赛道', 'muted'))
        self.track = combo(['耳饰', '项链']); self.track.setAccessibleName('当前赛道'); side.addWidget(self.track)
        side.addSpacing(20); self.side_title = label('', 'muted'); side.addWidget(self.side_title)
        self.side_stack = QStackedWidget(); side.addWidget(self.side_stack, 1)
        for group, names in NAV.items():
            panel = QWidget(); pv = QVBoxLayout(panel); pv.setContentsMargins(0, 0, 0, 0); pv.setSpacing(6)
            for name in names:
                b = button(name, lambda checked=False, g=group, n=name: self.navigate(g, n), 'subnav')
                b.setCheckable(True); pv.addWidget(b); self.side_buttons[name] = b
            pv.addStretch(); self.side_stack.addWidget(panel)
        side.addWidget(label('GUI 原型  /  04', 'muted'))
        side.addWidget(label('改动仅在本次会话保留', 'muted')); body.addWidget(sidebar)
        main = QWidget(); mv = QVBoxLayout(main); mv.setContentsMargins(24, 22, 24, 16); mv.setSpacing(16)
        self.crumb = label('', 'muted'); mv.addWidget(self.crumb)
        self.heading = label('', 'title'); mv.addWidget(self.heading)
        self.stack = QStackedWidget(); mv.addWidget(self.stack, 1); body.addWidget(main, 1)
        self.build_materials(); self.build_track_manager(); self.build_editor(); self.build_plan(); self.build_publish(); self.build_account(); self.build_settings(); self.build_logs()
        for editor in self.findChildren(QPlainTextEdit):
            editor.setTabChangesFocus(True)
        footer = QFrame(); footer.setObjectName('header'); fl = QHBoxLayout(footer); fl.setContentsMargins(20, 8, 20, 8)
        self.status = label('演示模式 · 编辑仅保存在内存中', 'muted'); fl.addWidget(self.status, 1)
        self.progress = QProgressBar(); self.progress.setFixedWidth(150); self.progress.setTextVisible(False); self.progress.hide(); fl.addWidget(self.progress)
        self.stop_button = button('停止模拟', self.stop_fill); self.stop_button.hide(); fl.addWidget(self.stop_button)
        fl.addWidget(button('查看日志', lambda: self.navigate('系统设置', '操作日志'))); outer.addWidget(footer)
        self.timer = QTimer(self); self.timer.setInterval(1000); self.timer.timeout.connect(self.tick)
        self.track.currentTextChanged.connect(self.change_track)
        self.refresh_tasks(); self.navigate('内容制作')

    def add_page(self, name, widget):
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(widget)
        self.pages[name] = scroll; self.stack.addWidget(scroll)

    def navigate(self, group, sub=None):
        sub = sub or self.last_sub[group]; self.last_sub[group] = sub
        for name, b in self.top_buttons.items(): b.setChecked(name == group)
        for name, b in self.side_buttons.items(): b.setChecked(name == sub)
        self.side_stack.setCurrentIndex(list(NAV).index(group)); self.side_title.setText(group)
        self.crumb.setText(f'{group}  /  {sub}'); self.heading.setText(sub)
        self.stack.setCurrentWidget(self.pages[sub])
        if group == '发布工作台': self.refresh_publish()
        if sub in ('操作日志', '填写记录'): self.render_logs()

    def notify(self, message, category='系统'):
        self.status.setText(message); self.log_entries.append((category, message)); self.render_logs()

    def dialog(self, title, text):
        d = QDialog(self); d.setWindowTitle(title); d.resize(520, 240)
        v = QVBoxLayout(d); v.addWidget(label(text)); v.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok); buttons.accepted.connect(d.accept); v.addWidget(buttons)
        d.exec()

    def build_materials(self):
        self.material_lists = []
        for name, entries in [('商品库', ['P001  小珍珠耳饰', 'P002  细圈耳饰']), ('对标笔记', ['轻通勤 · 衬衫搭配', '细节展示 · 简约耳饰', '日常记录 · 穿搭分享'])]:
            w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0)
            search = QLineEdit(); search.setPlaceholderText('搜索当前赛道的名称、ID 或正文'); search.setAccessibleName(name+'搜索')
            v.addLayout(row(search, button('导入资料', lambda: self.dialog('导入资料 · 原型', '正式版入口映射：商品 ID 文件夹导入，或飞书表格与附件导入。\n\n原型仅演示入口，不读取本地资料。'))))
            split = QSplitter(); v.addWidget(split, 1)
            left, lv = card('当前赛道资料'); items = QListWidget(); items.addItems(entries); lv.addWidget(items); split.addWidget(left)
            right, rv = card('资料详情', '保留列表与详情的对照，减少反复打开弹窗。')
            detail = label(entries[0], 'section'); rv.addWidget(detail)
            preview = JewelryPreview(); rv.addWidget(preview, 1); rv.addWidget(label('示例资料  ·  可重复用于制作', 'muted'))
            rv.addWidget(button('去制作任务', lambda: self.navigate('内容制作', '任务编排'))); split.addWidget(right); split.setSizes([320, 600])
            items.currentTextChanged.connect(lambda text, target=detail: target.setText(text or '没有匹配资料'))
            items.currentRowChanged.connect(lambda index, target=preview: target.setVisible(index >= 0))
            search.textChanged.connect(lambda text, target=items: self.filter_list(target, text))
            items.setCurrentRow(0); self.material_lists.append((items, entries)); self.add_page(name, w)

    def build_track_manager(self):
        c, cv = card('管理赛道', '按赛道整理商品和参考笔记。日常切换仍使用左侧的常驻选择框。')
        cv.addLayout(row(button('新建赛道', self.add_track_dialog, 'primary'), button('重命名选中赛道', self.rename_track_dialog)))
        self.track_list = QListWidget(); self.track_list.setAccessibleName('赛道列表'); cv.addWidget(self.track_list, 1)
        self.track_info = label('', 'muted'); cv.addWidget(self.track_info)
        self.track_list.currentRowChanged.connect(self.show_track_info)
        cv.addWidget(button('切换到选中赛道', self.use_selected_track))
        cv.addWidget(label('原型中的赛道变更仅在本次会话保留。', 'badge'))
        self.add_page('管理赛道', c); self.refresh_track_manager()

    def refresh_track_manager(self, selected=None):
        selected = selected or self.track.currentText()
        self.track_list.clear(); self.track_list.addItems(list(self.track_materials))
        self.track_list.setCurrentRow(list(self.track_materials).index(selected))

    def show_track_info(self, *_):
        item = self.track_list.currentItem()
        if not item: self.track_info.clear(); return
        name = item.text(); materials = self.track_materials[name]
        self.track_info.setText(f'{name}  ·  商品 {len(materials[0])} 个  ·  参考笔记 {len(materials[1])} 篇  ·  任务 {sum(t.track == name for t in self.tasks)} 篇')

    def use_selected_track(self):
        if self.running: return
        item = self.track_list.currentItem()
        if item:
            name = item.text(); self.track.setCurrentText(name); self.notify('当前赛道已切换为：'+name)

    def update_track(self, name, old=None):
        if self.running: return False
        name = name.strip()
        if not name or len(name) > 40:
            self.notify('赛道名称请输入 1—40 个字符。'); return False
        if name in self.track_materials and name != old:
            self.notify('已存在同名赛道，请换一个名称。'); return False
        if old:
            if old not in self.track_materials: return False
            self.track_materials = {name if key == old else key: value for key, value in self.track_materials.items()}
            for task in self.tasks:
                if task.track == old: task.track = name
            index = self.track.findText(old); self.track.blockSignals(True); self.track.setItemText(index, name); self.track.blockSignals(False)
            self.change_track()
        else:
            self.track_materials[name] = [[], []]; self.track.addItem(name)
        self.refresh_track_manager(name)
        self.notify(('赛道已重命名：' if old else '已新建赛道：')+name)
        return True

    def add_track_dialog(self):
        if self.running: return
        name, accepted = QInputDialog.getText(self, '新建赛道', '赛道名称（例如：耳饰、项链）')
        if accepted: self.update_track(name)

    def rename_track_dialog(self):
        if self.running: return
        item = self.track_list.currentItem()
        if not item: return
        old = item.text(); name, accepted = QInputDialog.getText(self, '重命名赛道', '新名称', text=old)
        if accepted: self.update_track(name, old)

    @staticmethod
    def filter_list(items, text):
        for i in range(items.count()): items.item(i).setHidden(text.casefold() not in items.item(i).text().casefold())

    def build_editor(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(12)
        self.edit_status = label('同一篇任务，图片与文案一起编辑。', 'muted')
        v.addLayout(row(self.edit_status, button('新建制作计划', lambda: self.navigate('内容制作', '制作计划')), button('去发布前填写', lambda: self.navigate('发布工作台', '发布前填写'), 'primary')))
        batch, bv = card(); bv.setContentsMargins(12, 10, 12, 10); bv.setSpacing(8)
        self.batch_count = label('勾选左侧任务，批量处理图片。', 'muted')
        self.check_all_button = button('全选当前列表', lambda: self.check_tasks(True))
        self.uncheck_button = button('清空勾选', lambda: self.check_tasks(False))
        self.batch_start = button('处理勾选任务', self.start_images, 'primary')
        self.batch_settings = button('处理设置', lambda: self.navigate('系统设置', 'AI 与图片处理配置'))
        self.batch_stop = button('停止后续', self.stop_fill); self.batch_stop.hide()
        bv.addLayout(row(self.batch_count, self.check_all_button, self.uncheck_button, self.batch_start, self.batch_settings, self.batch_stop))
        self.batch_message = label('仅模拟图片处理；勾选任务与“加入本次清单”相互独立。', 'muted'); bv.addWidget(self.batch_message)
        v.addWidget(batch)
        self.editor_outer = QSplitter(); self.editor_outer.setChildrenCollapsible(False); v.addWidget(self.editor_outer, 1)
        tasks, tv = card('任务清单'); tasks.setMinimumWidth(250); tasks.setMaximumWidth(330)
        self.task_search = QLineEdit(); self.task_search.setPlaceholderText('搜索任务'); self.task_search.setAccessibleName('搜索任务'); tv.addWidget(self.task_search)
        self.task_filter = combo(['全部任务', '本次清单']); self.task_filter.setAccessibleName('任务范围'); tv.addWidget(self.task_filter)
        self.task_list = QListWidget(); self.task_list.setWordWrap(False)
        self.task_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tv.addWidget(self.task_list, 1); self.editor_outer.addWidget(tasks)
        self.editor_split = QSplitter(); self.editor_split.setChildrenCollapsible(False); self.editor_outer.addWidget(self.editor_split)
        images, iv = card('图片', '示意图仅用于预览界面布局'); self.image_card = images
        self.preview = JewelryPreview(); iv.addWidget(self.preview, 1)
        self.image_choices = combo(['01  首图', '02  细节', '03  搭配']); self.image_choices.setAccessibleName('当前图片'); iv.addWidget(self.image_choices)
        iv.addLayout(row(button('设为首图', self.cover), button('更多操作', self.image_actions)))
        self.editor_split.addWidget(images)
        text, cv = card('文案', '标题、正文和话题随任务保存到原型内存。')
        self.title_edit = QLineEdit(); self.title_edit.setAccessibleName('任务标题')
        self.body_edit = QPlainTextEdit(); self.body_edit.setMinimumHeight(155); self.body_edit.setAccessibleName('任务正文')
        self.topic_edit = QPlainTextEdit(); self.topic_edit.setFixedHeight(80); self.topic_edit.setAccessibleName('任务话题')
        cv.addWidget(label('标题')); cv.addWidget(self.title_edit)
        cv.addWidget(label('正文')); cv.addWidget(self.body_edit, 1)
        cv.addWidget(label('话题')); cv.addWidget(self.topic_edit)
        cv.addWidget(button('AI 改写设置', lambda: self.navigate('系统设置', 'AI 与图片处理配置')))
        self.queued = QCheckBox('加入本次清单'); cv.addWidget(self.queued)
        self.editor_split.addWidget(text); self.editor_split.setSizes([340, 460]); self.editor_outer.setSizes([300, 850])
        self.task_list.currentRowChanged.connect(self.select_task)
        self.task_list.itemChanged.connect(self.task_checked)
        self.task_search.textChanged.connect(self.refresh_tasks); self.task_filter.currentIndexChanged.connect(self.refresh_tasks)
        self.image_choices.currentIndexChanged.connect(self.select_image)
        self.title_edit.textChanged.connect(self.save_edit); self.body_edit.textChanged.connect(self.save_edit); self.topic_edit.textChanged.connect(self.save_edit)
        self.queued.toggled.connect(self.save_edit); self.add_page('任务编排', w)

    def refresh_tasks(self, *_):
        self.task_list.blockSignals(True); self.task_list.clear()
        self.visible_tasks = [i for i, t in enumerate(self.tasks) if t.track == self.track.currentText() and self.task_search.text().casefold() in (t.title + t.body).casefold() and (self.task_filter.currentIndex() == 0 or t.queued)]
        for i in self.visible_tasks:
            t = self.tasks[i]; self.task_list.addItem(f'{t.title}\n{len(t.images)} 张图片  ·  '+('本次清单' if t.queued else '制作中')+'\n'+self.image_states.get(i, '图片未处理'))
            item = self.task_list.item(self.task_list.count()-1)
            item.setToolTip(t.title); item.setData(Qt.UserRole, i)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if i in self.checked_ids else Qt.Unchecked)
        target = self.visible_tasks.index(self.selected) if self.selected in self.visible_tasks else -1
        self.task_list.setCurrentRow(target); self.task_list.blockSignals(False)
        self.update_batch()

    def task_checked(self, item):
        if self.running: return
        key = item.data(Qt.UserRole)
        if item.checkState() == Qt.Checked: self.checked_ids.add(key)
        else: self.checked_ids.discard(key)
        self.update_batch()

    def check_tasks(self, checked):
        if self.running: return
        if checked: self.checked_ids.update(self.visible_tasks)
        else: self.checked_ids.clear()
        self.refresh_tasks()

    def checked_tasks(self):
        return [i for i in self.visible_tasks if i in self.checked_ids]

    def update_batch(self):
        ids = self.checked_tasks(); count = sum(len(self.tasks[i].images) for i in ids)
        self.batch_count.setText(f'已勾选 {len(ids)} 篇 / {count} 张')
        self.batch_count.setToolTip('仅处理当前列表可见且已勾选的任务；切换筛选不会处理隐藏的勾选项。')
        self.batch_start.setEnabled(count > 0 and not self.running)
        self.batch_start.setText('处理勾选任务' if not self.running or self.operation != 'images' else '正在处理…')
        for control in (self.check_all_button, self.uncheck_button, self.batch_settings): control.setEnabled(not self.running)
        active = self.running and self.operation == 'images'
        self.batch_stop.setVisible(active); self.batch_stop.setEnabled(active and not self.stop_after_image)

    def start_images(self):
        if self.running: return
        ids = self.checked_tasks()
        self.image_jobs = [(i, image_id) for i in ids for image_id in self.tasks[i].images if image_id not in self.tasks[i].simulated_images]
        total = sum(len(self.tasks[i].images) for i in ids)
        if not total: return
        skipped = total - len(self.image_jobs)
        if not self.image_jobs:
            self.batch_message.setText(f'演示图片均已有模拟结果，跳过 {skipped} 张。')
            self.notify(self.batch_message.text(), '图片处理'); return
        self.running = True; self.operation = 'images'; self.step = 0; self.stop_after_image = False
        for i in {i for i, _ in self.image_jobs}: self.image_states[i] = '等待模拟处理'
        self.image_states[self.image_jobs[0][0]] = '模拟处理中'
        self.batch_message.setText(f'模拟处理 0/{len(self.image_jobs)} 张 · 跳过已有模拟结果 {skipped} 张')
        self.editor_outer.setEnabled(False); self.track.setEnabled(False)
        self.pages['制作计划'].setEnabled(False); self.pages['管理赛道'].setEnabled(False)
        self.stop_button.setText('停止后续'); self.stop_button.setEnabled(True); self.stop_button.show()
        self.batch_stop.setText('停止后续')
        self.progress.setValue(0); self.progress.show(); self.refresh_tasks(); self.refresh_publish()
        self.notify(self.batch_message.text(), '图片处理'); self.timer.start()

    def tick_images(self):
        task_id, image_id = self.image_jobs[self.step]
        task = self.tasks[task_id]; task.simulated_images.add(image_id); self.step += 1
        done = len(task.simulated_images.intersection(task.images))
        self.image_states[task_id] = f'模拟已处理 {done}/{len(task.images)} 张'
        self.progress.setValue(round(self.step * 100 / len(self.image_jobs)))
        message = f'模拟图片处理：{self.step}/{len(self.image_jobs)} 张'
        if self.stop_after_image and self.step < len(self.image_jobs):
            for key in {i for i, _ in self.image_jobs[self.step:]}:
                t = self.tasks[key]; self.image_states[key] = f'已停止 · 模拟已处理 {len(t.simulated_images.intersection(t.images))}/{len(t.images)} 张'
            message += f' · 已停止后续 {len(self.image_jobs)-self.step} 张'
            self.finish_fill()
        elif self.step == len(self.image_jobs):
            message += ' · 模拟完成'; self.finish_fill()
        else:
            self.image_states[self.image_jobs[self.step][0]] = '模拟处理中'
        self.batch_message.setText(message); self.refresh_tasks(); self.notify(message, '图片处理')

    def select_task(self, index):
        if index < 0: return
        self.selected = self.visible_tasks[index]; self.load_task()

    def load_task(self):
        if self.selected is None:
            self.loading = True; self.title_edit.clear(); self.body_edit.clear(); self.topic_edit.clear(); self.queued.setChecked(False)
            self.image_choices.clear(); self.preview.hide(); self.editor_split.setEnabled(False)
            self.edit_status.setText('当前赛道还没有任务，先到商品库添加资料。')
            self.loading = False; self.refresh_publish(); return
        self.editor_split.setEnabled(True)
        self.loading = True; t = self.tasks[self.selected]
        self.title_edit.setText(t.title); self.body_edit.setPlainText(t.body); self.topic_edit.setPlainText(t.topics); self.queued.setChecked(t.queued)
        self.image_choices.clear()
        self.image_choices.addItems([f'{i+1:02}  '+('首图' if i == 0 else '图片') for i in range(len(t.images))])
        self.image_choices.setCurrentIndex(t.slot if t.images else -1)
        self.preview.setVisible(bool(t.images)); self.preview.variant = t.images[t.slot] if t.images else 0; self.preview.update()
        self.edit_status.setText('会话内已保存 · '+t.title); self.loading = False
        self.refresh_publish()

    def save_edit(self, *_):
        if self.loading or self.selected is None: return
        t = self.tasks[self.selected]; t.title = self.title_edit.text(); t.body = self.body_edit.toPlainText(); t.topics = self.topic_edit.toPlainText(); t.queued = self.queued.isChecked()
        self.edit_status.setText('会话内已保存 · 正式资料未改动'); self.refresh_tasks(); self.refresh_publish()

    def select_image(self, index):
        if self.loading or self.selected is None or index < 0: return
        t = self.tasks[self.selected]; t.slot = index; self.preview.variant = t.images[index]; self.preview.update()

    def cover(self):
        if self.selected is None: return
        t = self.tasks[self.selected]
        if not t.images: return
        t.images.insert(0, t.images.pop(t.slot)); t.slot = 0; self.load_task(); self.notify('已调整演示图片顺序。', '制作')

    def image_actions(self):
        d = QDialog(self); d.setWindowTitle('图片操作 · 原型'); d.resize(440, 260)
        v = QVBoxLayout(d); v.addWidget(label('常用操作留在工作区，低频操作集中在这里。', 'muted'))
        for name in ['导入成品 / 替换单张', '换参考组', '图片版本与恢复', '处理当前图片']:
            v.addWidget(button(name, lambda checked=False, n=name: self.dialog(n+' · 演示入口', '正式功能将继续使用现有流程。\n原型不读取或处理真实图片。')))
        v.addWidget(button('关闭', d.accept)); d.exec()

    def build_plan(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0)
        c, cv = card('新建制作计划', '先确定商品与参考组，再进入逐篇图文编排。'); v.addWidget(c)
        form = QFormLayout(); form.setSpacing(16); cv.addLayout(form)
        self.plan_product = combo(['P001  小珍珠耳饰', 'P002  细圈耳饰']); form.addRow('制作商品', self.plan_product)
        self.plan_reference = combo(['轻通勤 · 衬衫搭配', '细节展示 · 简约耳饰']); form.addRow('参考组', self.plan_reference)
        self.plan_count = QSpinBox(); self.plan_count.setRange(1, 20); self.plan_count.setValue(3); form.addRow('制作篇数', self.plan_count)
        cv.addWidget(button('创建演示任务', self.create_tasks, 'primary')); v.addStretch(); self.add_page('制作计划', w)

    def create_tasks(self):
        if not self.plan_product.count():
            self.notify('当前赛道还没有商品，请先到商品库添加资料。'); return
        start = len(self.tasks)
        for i in range(self.plan_count.value()):
            self.tasks.append(Task(f'{self.plan_product.currentText()} · 新任务 {i+1}', '参考组：'+self.plan_reference.currentText()+'\n\n在这里编辑你的正文。', '#日常分享', track=self.track.currentText()))
        self.selected = start; self.task_search.clear(); self.task_filter.setCurrentIndex(0); self.refresh_tasks(); self.load_task()
        self.navigate('内容制作', '任务编排'); self.notify('已创建演示任务，仅保存在本次会话。', '制作')

    def build_publish(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(16)
        c, cv = card('当前任务', '从内容制作带入同一篇任务，修改后无需再次选择。')
        self.publish_title = label('', 'section'); cv.addWidget(self.publish_title)
        self.publish_body = label(''); cv.addWidget(self.publish_body)
        cv.addWidget(button('返回编辑', lambda: self.navigate('内容制作', '任务编排'))); v.addWidget(c)
        c, cv = card('填写检查'); self.checks = label(''); cv.addWidget(self.checks)
        cv.addWidget(label('当前能力：上传图片、填写文案与话题、挂载商品，停在提交前。', 'muted'))
        cv.addWidget(label('本原型仅模拟进度，不连接浏览器。', 'badge'))
        self.fill_button = button('模拟填写当前任务', self.start_fill, 'primary')
        cv.addLayout(row(self.fill_button, button('账号连接设置', lambda: self.navigate('发布工作台', '账号连接')))); v.addWidget(c); v.addStretch(); self.add_page('发布前填写', w)

    def refresh_publish(self):
        if not hasattr(self, 'publish_title'): return
        if self.selected is None:
            self.publish_title.setText('当前赛道暂无任务'); self.publish_body.clear(); self.checks.setText('先准备资料并创建制作任务。'); self.fill_button.setEnabled(False); return
        t = self.tasks[self.selected]; self.publish_title.setText(t.title or '未填写标题')
        self.publish_body.setText(t.body+'\n\n'+t.topics)
        self.checks.setText(f'示例账号：演示店铺\n图片：{len(t.images)} 张　｜　标题：{len(t.title)} 字　｜　正文：{len(t.body)} 字\n'+('已具备演示填写内容' if t.title.strip() and t.body.strip() and t.images else '请先补齐标题、正文和图片'))
        self.fill_button.setEnabled(not self.running and bool(t.title.strip() and t.body.strip() and t.images))

    def start_fill(self):
        if self.running or not self.fill_button.isEnabled(): return
        self.running = True; self.operation = 'fill'; self.step = 0; self.run_title = self.tasks[self.selected].title
        self.stop_button.setText('停止模拟'); self.stop_button.setEnabled(True)
        self.progress.setValue(0); self.progress.show(); self.stop_button.show(); self.track.setEnabled(False)
        self.pages['任务编排'].setEnabled(False); self.pages['制作计划'].setEnabled(False)
        self.pages['管理赛道'].setEnabled(False)
        self.refresh_publish(); self.notify('模拟填写：准备中 · '+self.run_title, '填写'); self.timer.start()

    def tick(self):
        if not self.running: return
        if self.operation == 'images': self.tick_images(); return
        self.step += 1; self.progress.setValue(self.step * 20)
        states = ['图片检查', '上传图片', '填写文案与话题', '核对商品', '已到提交前，模拟完成']
        self.notify('模拟填写：'+states[self.step-1], '填写')
        if self.step == 5: self.finish_fill()

    def finish_fill(self):
        self.timer.stop(); self.running = False; self.stop_button.hide(); self.progress.hide(); self.track.setEnabled(True)
        self.operation = None; self.editor_outer.setEnabled(True); self.update_batch()
        self.pages['任务编排'].setEnabled(True); self.pages['制作计划'].setEnabled(True); self.refresh_publish()
        self.pages['管理赛道'].setEnabled(True)

    def stop_fill(self):
        if self.running and self.operation == 'images':
            self.stop_after_image = True; self.stop_button.setEnabled(False)
            self.batch_stop.setText('等待当前图结束'); self.update_batch()
            self.batch_message.setText('正在停止后续；等当前图模拟完成后停止。')
            self.notify(self.batch_message.text(), '图片处理'); return
        if self.running: self.finish_fill(); self.notify('已停止模拟填写，未执行任何浏览器操作。', '填写')

    def build_account(self):
        c, cv = card('单账号连接', '选择一个比特浏览器窗口，再核对实际登录账号。')
        form = QFormLayout(); form.setSpacing(16); cv.addLayout(form)
        form.addRow('本地 API', QLineEdit('http://127.0.0.1:54345'))
        form.addRow('比特窗口', combo(['演示窗口 01']))
        self.account_status = label('演示账号：示例店铺　 /　未连接真实浏览器', 'muted'); cv.addWidget(self.account_status)
        cv.addWidget(button('模拟连接并核对', lambda: self.account_status.setText('模拟核对完成：示例店铺。未发起网络请求。'), 'primary'))
        cv.addStretch(); self.add_page('账号连接', c)

    def build_settings(self):
        c, cv = card('店铺设置', '设置店铺的显示名称。')
        form = QFormLayout(); cv.addLayout(form); form.addRow('店铺名称', QLineEdit('示例店铺'))
        cv.addWidget(button('保存演示设置', lambda: self.notify('演示设置已保留在本次会话。')))
        cv.addWidget(label('店铺名称为演示设置；赛道管理已移至“资料管理”。', 'muted')); cv.addStretch(); self.add_page('通用设置', c)
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(16)
        c, cv = card('文案改写', '常用要求直接展示，接口参数按需展开。')
        self.prompt = QPlainTextEdit('保留原意，语气自然，避免夸大。'); self.prompt.setAccessibleName('文案改写要求'); self.prompt.setMaximumHeight(110); cv.addWidget(self.prompt)
        self.advanced_button = button('展开接口配置'); cv.addWidget(self.advanced_button)
        self.advanced = QWidget(); av = QFormLayout(self.advanced)
        av.addRow('接口地址', QLineEdit('https://example.invalid/v1')); av.addRow('模型', QLineEdit('示例模型'))
        key = QLineEdit(); key.setEchoMode(QLineEdit.Password); key.setPlaceholderText('原型无需填写真实密钥'); av.addRow('API Key', key)
        cv.addWidget(self.advanced); self.advanced.hide(); self.advanced_button.clicked.connect(self.toggle_advanced); v.addWidget(c)
        c, cv = card('图片处理', '保留原有 CtrlRegen 配置入口。'); form = QFormLayout(); cv.addLayout(form)
        intensity = QDoubleSpinBox(); intensity.setRange(0, 1); intensity.setSingleStep(.05); intensity.setValue(.3); form.addRow('处理强度（示例）', intensity)
        steps = QSpinBox(); steps.setRange(1, 100); steps.setValue(20); form.addRow('步数（示例）', steps)
        cv.addWidget(button('保存演示配置', lambda: self.notify('演示配置已保留在本次会话；未调用外部服务。'))); v.addWidget(c); v.addStretch(); self.add_page('AI 与图片处理配置', w)
        c, cv = card('数据与备份', '完整备份包含数据库、图片及关联关系。')
        cv.addWidget(label('当前：原型演示内存，没有连接正式资料目录。', 'badge'))
        for name in ['创建完整备份', '从备份恢复到新目录', '切换数据目录', '检查素材完整性']:
            cv.addWidget(button(name, lambda checked=False, n=name: self.dialog(n+' · 演示入口', '正式迁移将复用现有数据维护流程。\n\n本原型不会访问、复制或修改正式资料。')))
        cv.addStretch(); self.add_page('数据与备份', c)

    def toggle_advanced(self):
        visible = self.advanced.isHidden(); self.advanced.setVisible(visible)
        self.advanced_button.setText('收起接口配置' if visible else '展开接口配置')

    def build_logs(self):
        self.log_views = {}
        for name in ['填写记录', '操作日志']:
            c, cv = card(name, '统一日志的筛选视图；记录均来自本次原型会话。')
            f = combo(['填写'] if name == '填写记录' else ['全部', '制作', '图片处理', '填写', '系统'])
            f.setAccessibleName(name+'分类筛选'); cv.addWidget(f)
            view = QPlainTextEdit(); view.setReadOnly(True); view.setAccessibleName(name); cv.addWidget(view, 1)
            self.log_views[name] = (f, view); f.currentTextChanged.connect(self.render_logs); self.add_page(name, c)

    def render_logs(self, *_):
        for f, view in getattr(self, 'log_views', {}).values():
            lines = [f'{i+1:02}  [{category}]  {text}' for i, (category, text) in enumerate(self.log_entries) if f.currentText() in ('全部', category)]
            view.setPlainText('\n\n'.join(lines) or '暂无记录。完成一次模拟操作后，记录会显示在这里。')

    def change_track(self):
        self.selected = next((i for i, t in enumerate(self.tasks) if t.track == self.track.currentText()), None)
        self.task_search.clear(); self.task_filter.setCurrentIndex(0); self.refresh_tasks(); self.load_task()
        materials = self.track_materials[self.track.currentText()]
        for index, (items, _) in enumerate(self.material_lists):
            items.clear(); items.addItems(materials[index]); items.setCurrentRow(0 if items.count() else -1)
        self.plan_product.clear(); self.plan_product.addItems(materials[0])
        self.plan_reference.clear(); self.plan_reference.addItems(materials[1])
        self.refresh_track_manager()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'editor_split'):
            compact = self.width() < 1280
            self.editor_split.setOrientation(Qt.Vertical if compact else Qt.Horizontal)
            self.image_card.setMinimumHeight(390 if compact else 0)
            self.pages['任务编排'].widget().setMinimumHeight(1220 if compact else 0)


def smoke(window, app, out):
    """Exercise real widget interactions and capture the native rendered pages."""
    out.mkdir(parents=True, exist_ok=True)
    results = []
    def check(condition, name):
        if not condition: raise AssertionError(name)
        results.append(name)
    window.load_task(); app.processEvents()
    check(window.isMaximized(), '默认最大化启动')
    from PySide6.QtTest import QTest
    window.body_edit.setFocus(); original_body = window.body_edit.toPlainText()
    QTest.keyClick(window.body_edit, Qt.Key_Tab); app.processEvents()
    check(app.focusWidget() is not window.body_edit and window.body_edit.toPlainText() == original_body, '正文按Tab移动焦点且不改文案')
    window.title_edit.setText('验证：任务在制作和填写之间保持一致')
    window.navigate('发布工作台', '发布前填写')
    check(window.publish_title.text() == window.tasks[0].title, '编辑同步到发布预览')
    window.start_fill(); window.timer.stop(); window.tick()
    window.navigate('系统设置', '操作日志')
    check(window.stop_button.isVisible() and window.running, '跨页面保留停止入口')
    window.stop_button.click(); check(not window.running, '可从其他页面停止模拟')
    window.navigate('发布工作台', '发布前填写'); window.start_fill(); window.timer.stop()
    for _ in range(5): window.tick()
    check(not window.running and '模拟完成' in window.status.text(), '完成后恢复交互')
    window.navigate('系统设置', 'AI 与图片处理配置'); window.advanced_button.click()
    check(not window.advanced.isHidden(), '高级设置展开'); window.advanced_button.click()
    check(window.advanced.isHidden(), '高级设置收起')
    window.navigate('内容制作', '任务编排'); window.task_list.setCurrentRow(1)
    check(window.selected == 1, '任务选择联动')
    window.image_choices.setCurrentIndex(2); window.cover(); check(window.tasks[1].images[0] == 2, '首图顺序修改')
    window.track.setCurrentText('项链'); check(window.selected == 3 and not window.fill_button.isEnabled(), '赛道切换及无图片填写拦截')
    window.track.setCurrentText('耳饰'); window.plan_count.setValue(2); count = len(window.tasks); window.create_tasks()
    check(len(window.tasks) == count+2, '演示制作计划生成任务')
    window.task_search.setText('不存在的示例关键词'); check(window.task_list.count() == 0, '任务搜索空结果')
    window.task_search.clear()
    check(not window.update_track('  '), '拒绝空赛道名')
    check(not window.update_track('耳饰'), '拒绝重复赛道名')
    check(window.update_track('手链'), '新建演示赛道')
    window.use_selected_track(); check(window.track.currentText() == '手链', '管理页切换同步常驻选择框')
    check(window.selected is None and not window.fill_button.isEnabled(), '新赛道显示空状态')
    check(window.update_track('日常手链', '手链') and window.track.currentText() == '日常手链', '空赛道重命名同步选择框')
    window.track.setCurrentText('耳饰'); count = len(window.tasks)
    check(window.update_track('日常耳饰', '耳饰') and len(window.tasks) == count and window.tasks[0].track == '日常耳饰', '重命名保留关联任务')
    window.update_track('耳饰', '日常耳饰')
    window.navigate('内容制作', '任务编排'); window.check_tasks(False)
    check(not window.batch_start.isEnabled(), '只选中编辑任务不代表勾选批处理')
    window.task_list.item(0).setCheckState(Qt.Checked); window.task_list.item(2).setCheckState(Qt.Checked)
    check(window.checked_tasks() == [0, 2] and '2 篇 / 6 张' in window.batch_count.text(), '勾选多篇计数与张数')
    check(not window.tasks[2].queued, '图片勾选不改变本次清单成员')
    window.refresh_tasks(); check(window.task_list.item(2).checkState() == Qt.Checked, '刷新列表保留勾选')
    window.task_search.setText(window.tasks[0].title)
    check(window.checked_tasks() == [0] and '1 篇 / 3 张' in window.batch_count.text(), '搜索隐藏任务不参与当前批次')
    window.task_search.clear(); window.batch_start.click(); window.timer.stop()
    check(window.running and window.operation == 'images' and len(window.image_jobs) == 6, '按勾选任务冻结六张图片队列')
    check(not window.track.isEnabled() and not window.fill_button.isEnabled(), '处理期间保护赛道与发布填写')
    app.processEvents(); check(window.grab().save(str(out / 'batch-running.png')), '批处理运行状态截图')
    window.tick(); window.navigate('系统设置', '操作日志'); window.stop_button.click()
    check(window.running and window.stop_after_image, '停止后续等待当前图结束')
    window.tick(); check(not window.running and len(window.tasks[0].simulated_images) == 2 and not window.tasks[2].simulated_images, '当前图结束后停止剩余任务')
    window.navigate('内容制作', '任务编排'); window.batch_start.click(); window.timer.stop()
    check(len(window.image_jobs) == 4, '再次提交跳过已有模拟结果')
    for _ in range(4): window.tick()
    check(not window.running and len(window.tasks[0].simulated_images) == 3 and len(window.tasks[2].simulated_images) == 3 and not window.tasks[1].simulated_images, '仅勾选任务模拟完成并恢复操作')
    window.batch_start.click(); check(not window.running and '跳过 6 张' in window.batch_message.text(), '全部已有结果时直接提示跳过')
    window.uncheck_button.click(); check(not window.checked_ids and not window.batch_start.isEnabled(), '清空勾选禁用处理入口')
    window.check_all_button.click(); check(set(window.checked_tasks()) == set(window.visible_tasks), '全选当前可见列表')
    window.uncheck_button.click(); window.track.setCurrentText('项链'); window.check_all_button.click()
    check(not window.batch_start.isEnabled(), '仅勾选无图片任务不能开始处理')
    window.track.setCurrentText('耳饰'); window.uncheck_button.click()
    window.task_list.item(0).setCheckState(Qt.Checked); window.task_list.item(1).setCheckState(Qt.Checked)
    window.batch_message.setText('仅模拟图片处理；勾选任务与“加入本次清单”相互独立。')
    def close_dialog():
        active = app.activeModalWidget()
        if active: active.accept()
    QTimer.singleShot(50, close_dialog)
    window.image_actions(); check(app.activeModalWidget() is None, '图片操作弹窗可关闭')
    QTimer.singleShot(50, close_dialog)
    window.dialog('验证弹窗', '这是原型弹窗。'); check(app.activeModalWidget() is None, '说明弹窗可关闭')
    window.selected = 0; window.tasks[0].title = '通勤也能戴的小珍珠耳饰'; window.refresh_tasks(); window.load_task()
    for group, pages in NAV.items():
        for name in pages:
            window.navigate(group, name); window.top_buttons[group].setFocus(); app.processEvents()
            check(window.stack.currentWidget() is window.pages[name], '导航：'+name)
    window.showNormal(); app.processEvents()
    for width, height in [(1440, 900), (1180, 800)]:
        window.resize(width, height); app.processEvents()
        for group, name, slug in [('内容制作', '任务编排', 'editor'), ('发布工作台', '发布前填写', 'publish'), ('系统设置', 'AI 与图片处理配置', 'settings'), ('资料管理', '商品库', 'library'), ('资料管理', '管理赛道', 'tracks')]:
            window.navigate(group, name); window.top_buttons[group].setFocus(); app.processEvents()
            check(window.grab().save(str(out / f'{slug}-{width}.png')), f'截图：{slug}-{width}')
            check(window.pages[name].horizontalScrollBar().maximum() == 0, f'无横向溢出：{slug}-{width}')
        if width == 1180:
            window.navigate('内容制作', '任务编排'); app.processEvents()
            check(window.editor_split.orientation() == Qt.Vertical, '小窗口图文上下排列')
            check(window.preview.height() >= window.preview.minimumHeight(), '小窗口图片无控件遮盖')
            area = window.pages['任务编排']; area.verticalScrollBar().setValue(area.verticalScrollBar().maximum()); app.processEvents()
            check(window.grab().save(str(out / 'editor-1180-bottom.png')), '小窗口底部文案截图')
    (out / 'checks.json').write_text(json.dumps({'passed': True, 'checks': results, 'boundary': '仅原型交互与渲染，不证明正式业务或外部服务行为'}, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--check', type=Path)
    parser.add_argument('--page', choices=[name for names in NAV.values() for name in names])
    args = parser.parse_args()
    app = QApplication(sys.argv[:1]); app.setStyle('Fusion')
    window = Prototype(); window.showMaximized(); window.load_task()
    if args.page:
        window.navigate(next(group for group, names in NAV.items() if args.page in names), args.page)
    if args.check:
        smoke(window, app, args.check); window.close(); return 0
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
