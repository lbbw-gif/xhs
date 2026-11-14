"""Persistent two-level navigation around the existing business widgets."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget,
    QFrame, QSizePolicy,
)

GROUPS = {
    '资料管理': ('对标笔记', '话题库', '商品库', '管理赛道', '账号管理'),
    '内容制作': ('任务编排',),
    '发布工作台': ('发布计划', '发布笔记', '发布记录', '商品笔记', '窗口连接', '执行日志'),
    '系统设置': ('通用设置', 'AI 与图片处理配置', '数据与备份', '操作日志'),
}


class WorkspaceNavigation(QWidget):
    def __init__(self, host, pages):
        super().__init__()
        self.host, self.pages = host, pages
        self.current = ''
        self.last_page = {group: names[0] for group, names in GROUPS.items()}
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.header = QFrame(); self.header.setObjectName('appHeader')
        top = QHBoxLayout(self.header); top.setContentsMargins(24, 16, 24, 16); top.setSpacing(12)
        from . import manual_notes
        brand = QLabel('手动笔记版' if manual_notes.ENABLED else '小红书助手'); brand.setObjectName('brand'); top.addWidget(brand)
        self.top_controls = QWidget(); nav = QHBoxLayout(self.top_controls); nav.setContentsMargins(24, 0, 0, 0)
        self.buttons = {}
        for group in GROUPS:
            b = QPushButton(group); b.setCheckable(True); b.setObjectName('primaryNav')
            b.clicked.connect(lambda checked=False, g=group: self.navigate(self.last_page[g]))
            nav.addWidget(b); self.buttons[group] = b
        top.addWidget(self.top_controls); top.addStretch(); top.addWidget(host.shop)
        outer.addWidget(self.header)
        body = QHBoxLayout(); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(0); outer.addLayout(body, 1)
        self.sidebar = QFrame(); self.sidebar.setObjectName('sidebar'); self.sidebar.setFixedWidth(184)
        side = QVBoxLayout(self.sidebar); side.setContentsMargins(16, 24, 16, 16); side.setSpacing(12)
        top.addWidget(QLabel('当前赛道')); host.tracks.setMinimumWidth(100);host.tracks.setMaximumWidth(180)
        host.tracks.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        host.tracks.setAccessibleName('当前赛道'); top.addWidget(host.tracks)
        self.section = QLabel(); self.section.setObjectName('muted'); side.addWidget(self.section)
        self.items = QListWidget(); self.items.setObjectName('secondaryNav'); self.items.setSpacing(3)
        self.items.currentTextChanged.connect(self.navigate); side.addWidget(self.items, 1)
        hint = QLabel('发布使用当前赛道所选窗口'); hint.setWordWrap(True); hint.setObjectName('muted'); side.addWidget(hint)
        body.addWidget(self.sidebar)
        content = QWidget(); cv = QVBoxLayout(content); cv.setContentsMargins(24, 20, 24, 12); cv.setSpacing(12)
        row = QHBoxLayout(); self.page_row=row; self.title = QLabel(); self.title.setObjectName('pageTitle')
        self.title.setFocusPolicy(Qt.StrongFocus); row.addWidget(self.title); row.addStretch()
        self.search_box = QWidget(); self.search_box.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed); sr = QHBoxLayout(self.search_box); sr.setContentsMargins(0, 0, 0, 0)
        sr.addWidget(QLabel('搜索')); host.search.setMaximumWidth(320); host.search.setMinimumWidth(180)
        host.search.setAccessibleName('搜索当前赛道资料'); sr.addWidget(host.search)
        row.addWidget(self.search_box); cv.addLayout(row)
        host.tabs.tabBar().hide(); host.tabs.setObjectName('businessPages'); cv.addWidget(host.tabs, 1)
        body.addWidget(content, 1)
        host.tabs.currentChanged.connect(self.sync_legacy_selection)
        self.navigate('任务编排' if manual_notes.ENABLED else '对标笔记')

    @property
    def controls(self):
        return [self.top_controls, self.items]

    def navigate(self, name):
        name={'账号连接':'窗口连接','发布前填写':'发布笔记','填写记录':'执行日志'}.get(name,name)
        if name not in self.pages:
            return False
        # Programmatic callers must respect the same operation lock as clicks.
        if self.current and (not self.host.tabs.isEnabled() or not self.top_controls.isEnabled()):
            self.restore_selection()
            return False
        if name != self.current and self.current and not self.host.production.flush_copy():
            self.restore_selection()
            return False
        if name != self.current and self.current == '发布计划' and not self.host.plan_workspace.can_leave():
            self.restore_selection()
            return False
        group = next(g for g, names in GROUPS.items() if name in names)
        self.current = name; self.last_page[group] = name
        for key, b in self.buttons.items(): b.setChecked(key == group)
        self.section.setText(group); self.title.setText(name)
        self.sidebar.setVisible(group != '内容制作')
        self.title.setVisible(group != '内容制作')
        with QSignalBlocker(self.items):
            self.items.clear(); self.items.addItems(GROUPS[group]); self.items.setCurrentRow(GROUPS[group].index(name))
        with QSignalBlocker(self.host.tabs): self.host.tabs.setCurrentWidget(self.pages[name])
        if name == '管理赛道': self.host.refresh_managed_tracks()
        if name == '账号管理': self.host.refresh_mobile_accounts()
        if name == '话题库': self.host.topic_library.refresh()
        if name == '窗口连接': self.host.refresh_account_panel()
        self.search_box.setVisible(name in ('商品库', '对标笔记', '任务编排'))
        if name == '任务编排':
            self.host.production.layout().itemAt(0).layout().addWidget(self.search_box)
        else: self.page_row.addWidget(self.search_box)
        if name == '商品笔记': self.host.qianfan.refresh()
        if name == '发布记录':self.host.publication_history.refresh()
        if name in ('执行日志', '操作日志'):
            log = self.host.operation_log
            log.source.setCurrentText('全部操作')
            log.changed()
        self.title.setFocus(Qt.OtherFocusReason)
        return True

    def restore_selection(self):
        if self.current:
            group = next(g for g, names in GROUPS.items() if self.current in names)
            for key, button in self.buttons.items(): button.setChecked(key == group)
            with QSignalBlocker(self.items): self.items.setCurrentRow(GROUPS[group].index(self.current))

    def sync_legacy_selection(self, index):
        page = self.host.tabs.widget(index)
        if self.pages.get(self.current) is page: return
        name = '操作日志' if page is self.host.operation_log else next((n for n, w in self.pages.items() if w is page), None)
        if name and not self.navigate(name):
            with QSignalBlocker(self.host.tabs): self.host.tabs.setCurrentWidget(self.pages[self.current])


STYLE = """
QMainWindow, QWidget { background: #F5F6F8; color: #243247; font-family: 'Microsoft YaHei UI'; font-size: 14px; }
QFrame#appHeader, QFrame#sidebar { background: white; border: 0; }
QFrame#appHeader { border-bottom: 1px solid #DCE2E9; }
QFrame#sidebar { border-right: 1px solid #DCE2E9; }
QLabel { background: transparent; }
QLabel#brand { font-size: 21px; font-weight: 600; }
QLabel#pageTitle { font-size: 23px; font-weight: 600; }
QLabel#muted { color: #58677A; }
QPushButton { background: white; border: 2px solid #DCE2E9; border-radius: 6px; padding: 7px 12px; }
QPushButton:hover { background: #EAF1FD; }
QPushButton:pressed, QPushButton:checked { background: #EAF1FD; color: #245DC1; border-color: #245DC1; }
QPushButton:focus, QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QListWidget:focus { border-color: #245DC1; }
QPushButton:disabled { color: #677588; background: #EEF0F3; }
QPushButton#primaryNav { background: transparent; border-color: transparent; padding: 10px 14px; }
QPushButton#primaryNav:checked { color: #245DC1; background: #EAF1FD; border-bottom-color: #245DC1; }
QPushButton#primaryNav:focus { border-color: #245DC1; }
QLineEdit, QComboBox, QPlainTextEdit, QListWidget, QTableWidget { background: white; border: 2px solid #DCE2E9; border-radius: 6px; padding: 4px; }
QListWidget::item { padding: 8px; border-radius: 4px; }
QListWidget::item:selected { color: #245DC1; background: #EAF1FD; }
QListWidget#secondaryNav { background: transparent; border-color: transparent; padding: 0; }
QListWidget#secondaryNav::item { padding: 12px 6px; }
QListWidget#secondaryNav:focus { border-color: #245DC1; }
QTabWidget#businessPages::pane { background: white; border: 1px solid #DCE2E9; border-radius: 8px; }
QFrame#workspaceCard, QWidget#copyCard { background: white; border: 1px solid #DCE2E9; border-radius: 8px; }
QLabel#sectionHeading { font-size: 16px; font-weight: 600; }
QScrollArea { border: 0; }
QToolTip { background: white; color: #243247; border: 1px solid #58677A; }
"""
