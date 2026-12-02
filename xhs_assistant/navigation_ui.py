"""Persistent two-level navigation around the existing business widgets."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget,
    QFrame, QSizePolicy,
)

GROUPS = {
    '批量采集': ('采集总览', '笔记经营', '内容广场', '搜索运营', '商品机会', '趋势热点', '内容题材'),
    '资料管理': ('对标笔记', '话题库', '商品库', '管理赛道', '账号管理'),
    '内容制作': ('任务编排',),
    '发布工作台': ('发布计划', '发布笔记', '发布记录', '商品笔记', '商品精选笔记', '推广计划', '窗口连接', '执行日志'),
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
        top = QHBoxLayout(self.header); top.setContentsMargins(20, 12, 20, 12); top.setSpacing(10)
        from . import manual_notes
        brand = QLabel('手动笔记版' if manual_notes.ENABLED else '小红书助手')
        brand.setObjectName('brand')
        top.addWidget(brand)

        brand_div = QFrame()
        brand_div.setObjectName('headerDivider')
        brand_div.setFrameShape(QFrame.VLine)
        brand_div.setFixedSize(1, 20)
        top.addWidget(brand_div)

        self.top_controls = QWidget()
        self.top_controls.setObjectName('topControls')
        nav = QHBoxLayout(self.top_controls)
        nav.setContentsMargins(6, 0, 0, 0)
        nav.setSpacing(4)
        self.buttons = {}
        for group in GROUPS:
            b = QPushButton(group); b.setCheckable(True); b.setObjectName('primaryNav')
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, g=group: self.navigate(self.last_page[g]))
            nav.addWidget(b); self.buttons[group] = b
        top.addWidget(self.top_controls)
        top.addStretch()
        host.shop.setObjectName('shopBadge')
        top.addWidget(host.shop)
        track_label = QLabel('当前赛道')
        track_label.setObjectName('muted')
        top.addWidget(track_label)
        host.tracks.setMinimumWidth(104); host.tracks.setMaximumWidth(180)
        host.tracks.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        host.tracks.setAccessibleName('当前赛道')
        top.addWidget(host.tracks)
        outer.addWidget(self.header)

        body = QHBoxLayout(); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(0); outer.addLayout(body, 1)
        self.sidebar = QFrame(); self.sidebar.setObjectName('sidebar'); self.sidebar.setFixedWidth(188)
        side = QVBoxLayout(self.sidebar); side.setContentsMargins(12, 18, 12, 14); side.setSpacing(8)
        self.section = QLabel(); self.section.setObjectName('sectionCaption'); side.addWidget(self.section)
        self.items = QListWidget(); self.items.setObjectName('secondaryNav'); self.items.setSpacing(3)
        self.items.currentTextChanged.connect(self.navigate); side.addWidget(self.items, 1)
        hint = QLabel('发布使用当前赛道所选窗口'); hint.setWordWrap(True); hint.setObjectName('sidebarHint'); side.addWidget(hint)
        body.addWidget(self.sidebar)

        content = QWidget(); cv = QVBoxLayout(content); cv.setContentsMargins(20, 16, 20, 12); cv.setSpacing(10)
        row = QHBoxLayout(); self.title = QLabel(); self.title.setObjectName('pageTitle')
        self.title.setFocusPolicy(Qt.StrongFocus); row.addWidget(self.title); row.addStretch()
        self.search_box = QWidget(); self.search_box.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        sr = QHBoxLayout(self.search_box); sr.setContentsMargins(0, 0, 0, 0); sr.setSpacing(6)
        search_label = QLabel('搜索'); search_label.setObjectName('muted'); sr.addWidget(search_label)
        host.search.setMaximumWidth(320); host.search.setMinimumWidth(180)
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
        name = {'账号连接': '窗口连接', '发布前填写': '发布笔记', '填写记录': '执行日志'}.get(name, name)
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
        for key, b in self.buttons.items():
            b.setChecked(key == group)
        self.section.setText(group); self.title.setText(name)
        self.sidebar.setVisible(group != '内容制作')
        self.title.setVisible(group != '内容制作')
        with QSignalBlocker(self.items):
            self.items.clear(); self.items.addItems(GROUPS[group]); self.items.setCurrentRow(GROUPS[group].index(name))
        with QSignalBlocker(self.host.tabs):
            self.host.tabs.setCurrentWidget(self.pages[name])
        if group == '批量采集' and hasattr(self.host, 'peer_collection'):
            self.host.peer_collection.refresh_page(name)
        if name == '管理赛道':
            self.host.refresh_managed_tracks()
        if name == '账号管理':
            self.host.refresh_mobile_accounts()
        if name == '话题库':
            self.host.topic_library.refresh()
        if name == '窗口连接':
            self.host.refresh_account_panel()
        self.search_box.setVisible(name in ('商品库', '对标笔记'))
        if name == '商品笔记':
            self.host.qianfan.refresh()
        if name == '推广计划' and hasattr(self.host, 'qianfan_ads'):
            self.host.qianfan_ads.refresh()
        if name == '商品精选笔记' and hasattr(self.host, 'qianfan_featured'):
            self.host.qianfan_featured.refresh()
        if name == '发布记录':
            self.host.publication_history.refresh()
        if name in ('执行日志', '操作日志'):
            log = self.host.operation_log
            log.source.setCurrentText('全部操作')
            log.changed()
        self.title.setFocus(Qt.OtherFocusReason)
        self.host.update_processing_footer()
        return True

    def restore_selection(self):
        if self.current:
            group = next(g for g, names in GROUPS.items() if self.current in names)
            for key, button in self.buttons.items():
                button.setChecked(key == group)
            with QSignalBlocker(self.items):
                self.items.setCurrentRow(GROUPS[group].index(self.current))

    def sync_legacy_selection(self, index):
        page = self.host.tabs.widget(index)
        if self.pages.get(self.current) is page:
            return
        name = '操作日志' if page is self.host.operation_log else next((n for n, w in self.pages.items() if w is page), None)
        if name and not self.navigate(name):
            with QSignalBlocker(self.host.tabs):
                self.host.tabs.setCurrentWidget(self.pages[self.current])


STYLE = """
QMainWindow, QWidget { background: #F4F5F7; color: #243247; font-family: 'Microsoft YaHei UI'; font-size: 14px; }
QFrame#appHeader { background: #FFFFFF; border: 0; border-bottom: 1px solid #E2E8E4; }
QWidget#topControls { background: transparent; }
QFrame#headerDivider { background: #DCE5DF; border: 0; }
QFrame#sidebar { background: #FFFFFF; border: 0; border-right: 1px solid #E2E8E4; }
QLabel { background: transparent; }
QLabel#brand { font-size: 19px; font-weight: 700; color: #1D3A34; padding-right: 4px; }
QLabel#pageTitle { font-size: 20px; font-weight: 600; color: #1D3A34; }
QLabel#muted { color: #5F716B; font-size: 13px; }
QLabel#shopBadge { color: #4A5D57; font-size: 13px; padding: 3px 10px; background: #F3F7F5; border: 1px solid #E1EAE5; border-radius: 11px; }
QLabel#sectionCaption { color: #6B7D77; font-size: 12px; font-weight: 600; padding: 2px 10px 4px 10px; }
QLabel#sidebarHint { color: #7C8C87; font-size: 12px; padding: 6px 10px; background: #F7F9F8; border-radius: 7px; }
QPushButton { background: #FFFFFF; color: #34483E; border: 1px solid #DCE5DF; border-radius: 7px; padding: 7px 12px; }
QPushButton:hover { background: #EDF5F0; border-color: #9BBCAC; }
QPushButton:pressed, QPushButton:checked { background: #E6F4F0; color: #1D5E52; border-color: #246E60; }
QPushButton:focus, QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QListWidget:focus { border-color: #246E60; }
QPushButton:disabled { color: #7A8780; background: #F2F4F2; border-color: #E2E7E4; }
QPushButton#primaryNav {
    background: transparent;
    color: #465953;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 15px;
    font-weight: 500;
}
QPushButton#primaryNav:hover { background: #F0F6F3; color: #1D5E52; border-color: transparent; }
QPushButton#primaryNav:checked {
    background: #E6F4F0;
    color: #1D5E52;
    border: 1px solid #B7DDD2;
    font-weight: 600;
}
QPushButton#primaryNav:focus { border: 1px solid #246E60; }
QLineEdit, QComboBox, QPlainTextEdit, QListWidget, QTableWidget {
    background: #FFFFFF;
    border: 1px solid #DCE5DF;
    border-radius: 7px;
    padding: 5px 8px;
}
QComboBox::drop-down { border: 0; width: 22px; }
QListWidget::item { padding: 8px 10px; border-radius: 6px; }
QListWidget::item:selected { color: #1D5E52; background: #E6F4F0; }
QListWidget#secondaryNav { background: transparent; border: 0; padding: 0; outline: 0; }
QListWidget#secondaryNav::item {
    color: #34483E;
    padding: 10px 12px;
    border-radius: 8px;
    margin: 1px 0;
}
QListWidget#secondaryNav::item:hover { background: #F2F7F4; color: #1D5E52; }
QListWidget#secondaryNav::item:selected {
    color: #1D5E52;
    background: #E6F4F0;
    font-weight: 600;
}
QListWidget#secondaryNav:focus { border: 0; }
QTabWidget#businessPages::pane { background: #FFFFFF; border: 1px solid #E1E7E3; border-radius: 10px; }
QFrame#workspaceCard, QWidget#copyCard { background: #FFFFFF; border: 1px solid #E1E7E3; border-radius: 10px; }
QLabel#sectionHeading { font-size: 16px; font-weight: 600; color: #1D3A34; }
QScrollArea { border: 0; }
QToolTip { background: #FFFFFF; color: #243247; border: 1px solid #B7DDD2; padding: 4px 6px; border-radius: 4px; }
"""
