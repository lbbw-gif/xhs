"""Qianfan / Chengfeng standard promotion packages, task checklist, and execution UI."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
import sqlite3

from PySide6.QtCore import QRegularExpression, Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from . import qianfan_edge as edge
from .qianfan import BEIJING, beijing_time
from .qianfan_ads import (
    AGE_GROUPS,
    AGE_MODES,
    BATCH_ACTION_APPEND,
    BATCH_ACTION_CREATE,
    BATCH_ACTION_SMART,
    BUDGET_MODES,
    DAILY_SALE_GOALS,
    DELIVERY_MODES,
    DELIVERY_SPEEDS,
    EXPANSION_MODES,
    FIXED_AD_TYPE,
    FIXED_DELIVERY_TIME_MODE,
    FIXED_MARKETING_GOAL,
    FIXED_MARKETING_SCENE,
    GENDERS,
    MANAGED_MAX_PRODUCTS,
    MANAGED_STRATEGY_MULTI,
    MANAGED_STRATEGY_SINGLE_ALL,
    MANAGED_STRATEGY_SINGLE_SPLIT,
    MAX_NOTES_BATCH,
    MAX_PRODUCTS_BY_MODE,
    PLUS_MAX_PLANS_PER_PRODUCT,
    PLUS_STRATEGY_SINGLE,
    PLUS_STRATEGY_SPLIT,
    R2_DELIVERY_MODE,
    R2_MAX_NOTES_BATCH,
    SYNC_SCOPE_R2,
    SYNC_SCOPE_STANDARD,
    QianfanAds,
    bidding_ways_for_scene,
    build_append_preview,
    build_managed_plan_preview,
    build_plus_plan_preview,
    build_r2_plan_preview,
    build_smart_plan_preview,
    classify_entries_by_remote_plans,
    default_r2_config,
    default_standard_config,
    extract_missing_note_pairs,
    has_bid_input,
    is_low_bid,
    is_r2_mode,
    max_notes_for_mode,
    merge_append_tasks,
    normalize_remote_delivery_mode,
)


class NoWheelComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class NoWheelSpinBox(QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


DISABLED_STYLE = """
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background: #EEF0F3;
    color: #8C96A5;
    border-color: #DCE2E9;
}
QLabel:disabled {
    color: #8C96A5;
}
"""

PLAN_STATE_LABELS = {
    'queued': '待搭建',
    'running': '搭建中',
    'filled': '已预填（未发布）',
    'published': '已发布',
    'failed': '失败',
    'uncertain': '待核实',
    'cancelled': '已停止',
}

BATCH_STATE_LABELS = {
    'ready': '待执行',
    'running': '执行中',
    'paused': '已暂停',
    'completed': '已结束',
    'cancelled': '已停止',
}

CREATE_PLAN_HEADERS = [
    '跑', '序号', '计划名称（≤50字，可编辑）', '出价（可编辑）', '商品明细', '笔记明细', '状态', '结果说明',
]
R2_CREATE_PLAN_HEADERS = [
    '跑', '序号', '展示名称（全域网页不填）', '目标整体ROI（可编辑）', '商品明细', '笔记明细', '状态', '结果说明',
]
APPEND_PLAN_HEADERS = [
    '跑', '序号', '目标线上计划（多条可下拉切换）', '线上状态', '商品（已有篇数）', '本次新增笔记', '状态', '结果说明',
]
SMART_PLAN_HEADERS = [
    '跑', '序号', '动作', '目标计划 / 计划名称', '出价 / 线上状态',
    '商品（已有篇数）', '本次笔记', '状态', '结果说明',
]


def _plain_label(text=''):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    return widget


def _styled_table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(34)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class QianfanAdsWidget(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self._packages = []
        self._current_package_id = None
        self._last_pkg_mode = '托管plus'
        self._checklist_package_id = None
        self._checklist_delivery_mode = '托管plus'
        self._active_note_filter_mode = '托管plus'
        self._ledger_rows = []
        self._selected_pairs = set()
        self._preview_plans = []
        self._preview_mode = BATCH_ACTION_SMART
        self._smart_preview_cache = None
        self._all_remote_plans = []
        self._remote_plans = []
        self._last_sync_failed_scopes = set()
        self._active_batch_id = None
        self._active_batch_ids = []
        self._active_action_type = BATCH_ACTION_CREATE
        self._active_queue = []
        self._active_plan_id = None
        self._active_job = None
        self._active_sync_job = None
        self._active_submit = True
        self._active_from_history = False
        self._created_plans_published = False
        self._stop_requested = False
        self._active_library = None
        self._recovered_library = None

        self.setStyleSheet(DISABLED_STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_runner_tab()
        self._build_packages_tab()
        self._build_history_tab()
        self._on_run_action_mode_changed()

        self.timer = QTimer(self, interval=1500)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    @property
    def running(self):
        return bool(self._active_job or self._active_queue or self._active_sync_job)

    def _service(self):
        return QianfanAds(self.host.service)

    def _edge_settings(self):
        return json.loads(self.host.service.db.get('qianfan_edge', '{}'))

    # ------------------------------------------------------------------
    # Tab 1: 搭建推广计划
    # ------------------------------------------------------------------
    def _build_runner_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(QLabel('操作'))
        self.run_action_mode = NoWheelComboBox()
        self.run_action_mode.addItem('智能分流（已有追加 + 新建）', BATCH_ACTION_SMART)
        self.run_action_mode.addItem('新建推广计划', BATCH_ACTION_CREATE)
        self.run_action_mode.addItem('已有计划加笔记', BATCH_ACTION_APPEND)
        self.run_action_mode.currentIndexChanged.connect(self._on_run_action_mode_changed)
        top.addWidget(self.run_action_mode)

        top.addWidget(QLabel('计划包'))
        self.run_package = NoWheelComboBox()
        self.run_package.setMinimumWidth(120)
        self.run_package.setMaximumWidth(190)
        self.run_package.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.run_package.currentIndexChanged.connect(self._on_run_package_changed)
        top.addWidget(self.run_package, 1)

        manage_btn = QPushButton('管理计划包')
        manage_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        top.addWidget(manage_btn)

        self.append_bar_box = QWidget()
        append_bar_layout = QHBoxLayout(self.append_bar_box)
        append_bar_layout.setContentsMargins(0, 0, 0, 0)
        append_bar_layout.setSpacing(8)
        self.sync_plans_btn = QPushButton('同步乘风在投计划')
        self.sync_plans_btn.clicked.connect(self.start_sync_remote_plans)
        append_bar_layout.addWidget(self.sync_plans_btn)
        self.sync_info_label = _plain_label('尚未同步线上计划')
        self.sync_info_label.setObjectName('muted')
        append_bar_layout.addWidget(self.sync_info_label, 1)

        self.strategy_box = QWidget()
        strategy_layout = QHBoxLayout(self.strategy_box)
        strategy_layout.setContentsMargins(0, 0, 0, 0)
        # 托管plus专属现场搭建方式控件
        self.plus_split_box = QWidget()
        plus_split_layout = QHBoxLayout(self.plus_split_box)
        plus_split_layout.setContentsMargins(0, 0, 0, 0)
        plus_split_layout.setSpacing(6)
        plus_split_layout.addWidget(QLabel('搭建方式'))
        self.run_plus_strategy = NoWheelComboBox()
        self.run_plus_strategy.addItem('单品拆分多计划', PLUS_STRATEGY_SPLIT)
        self.run_plus_strategy.addItem('单品全装 1 条', PLUS_STRATEGY_SINGLE)
        self.run_plus_strategy.currentIndexChanged.connect(self._sync_run_plus_controls)
        plus_split_layout.addWidget(self.run_plus_strategy)

        self.run_plus_notes_label = QLabel('每条放几篇')
        plus_split_layout.addWidget(self.run_plus_notes_label)
        self.run_plus_notes_per_plan = NoWheelSpinBox()
        self.run_plus_notes_per_plan.setRange(1, MAX_NOTES_BATCH)
        self.run_plus_notes_per_plan.setValue(3)
        plus_split_layout.addWidget(self.run_plus_notes_per_plan)

        self.run_plus_plans_label = QLabel('单品最多建几条')
        plus_split_layout.addWidget(self.run_plus_plans_label)
        self.run_plus_max_plans = NoWheelSpinBox()
        self.run_plus_max_plans.setRange(1, PLUS_MAX_PLANS_PER_PRODUCT)
        self.run_plus_max_plans.setValue(PLUS_MAX_PLANS_PER_PRODUCT)
        plus_split_layout.addWidget(self.run_plus_max_plans)
        strategy_layout.addWidget(self.plus_split_box)

        # 普通「托管」模式现场搭建方式控件
        self.managed_split_box = QWidget()
        managed_split_layout = QHBoxLayout(self.managed_split_box)
        managed_split_layout.setContentsMargins(0, 0, 0, 0)
        managed_split_layout.setSpacing(6)
        managed_split_layout.addWidget(QLabel('搭建方式'))
        self.run_managed_strategy = NoWheelComboBox()
        self.run_managed_strategy.addItem('多品合并（最多18品）', MANAGED_STRATEGY_MULTI)
        self.run_managed_strategy.addItem('单品全装 1 条', MANAGED_STRATEGY_SINGLE_ALL)
        self.run_managed_strategy.addItem('单品拆分多计划', MANAGED_STRATEGY_SINGLE_SPLIT)
        self.run_managed_strategy.currentIndexChanged.connect(self._sync_run_managed_controls)
        managed_split_layout.addWidget(self.run_managed_strategy)

        self.run_managed_max_products_label = QLabel('每条最多商品数')
        managed_split_layout.addWidget(self.run_managed_max_products_label)
        self.run_managed_max_products = NoWheelSpinBox()
        self.run_managed_max_products.setRange(2, MANAGED_MAX_PRODUCTS)
        self.run_managed_max_products.setValue(MANAGED_MAX_PRODUCTS)
        managed_split_layout.addWidget(self.run_managed_max_products)

        self.run_managed_notes_per_product_label = QLabel('每品最多几篇')
        managed_split_layout.addWidget(self.run_managed_notes_per_product_label)
        self.run_managed_notes_per_product = NoWheelSpinBox()
        self.run_managed_notes_per_product.setRange(0, MAX_NOTES_BATCH)
        self.run_managed_notes_per_product.setSpecialValueText('不限')
        self.run_managed_notes_per_product.setValue(0)
        managed_split_layout.addWidget(self.run_managed_notes_per_product)

        self.run_managed_notes_label = QLabel('每条放几篇')
        managed_split_layout.addWidget(self.run_managed_notes_label)
        self.run_managed_notes_per_plan = NoWheelSpinBox()
        self.run_managed_notes_per_plan.setRange(1, MAX_NOTES_BATCH)
        self.run_managed_notes_per_plan.setValue(3)
        managed_split_layout.addWidget(self.run_managed_notes_per_plan)

        self._sync_run_managed_controls()
        self.managed_split_box.hide()
        strategy_layout.addWidget(self.managed_split_box)
        strategy_layout.addStretch()

        self.generate_btn = QPushButton('生成任务清单')
        self.generate_btn.clicked.connect(self.generate_checklist)
        top.addWidget(self.generate_btn)
        top.addSpacing(4)
        top.addWidget(self.append_bar_box, 2)
        layout.addWidget(self.strategy_box)

        self.package_summary = _plain_label('')
        self.package_summary.setObjectName('muted')
        layout.addWidget(self.package_summary)

        splitter = QSplitter(Qt.Vertical)
        layout.addWidget(splitter, 1)

        # Upper pane: Note selector
        note_box = QGroupBox('1. 选择商品关联笔记')
        note_layout = QVBoxLayout(note_box)
        filters = QHBoxLayout()
        note_layout.addLayout(filters)
        self.note_search = QLineEdit()
        self.note_search.setPlaceholderText('搜索标题、笔记 ID、商品 ID、商品名或日期')
        self.note_search.textChanged.connect(self._refresh_note_table)
        filters.addWidget(self.note_search, 1)

        self.note_product_filter = NoWheelComboBox()
        self.note_product_filter.setMinimumWidth(145)
        self.note_product_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.note_product_filter.currentIndexChanged.connect(self._refresh_note_table)
        filters.addWidget(self.note_product_filter)

        self.note_account_filter = NoWheelComboBox()
        self.note_account_filter.setMinimumWidth(106)
        self.note_account_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.note_account_filter.currentIndexChanged.connect(self._refresh_note_table)
        filters.addWidget(self.note_account_filter)

        self.only_unpromoted = QCheckBox('仅看未推广')
        self.only_unpromoted.setChecked(True)
        self.only_unpromoted.toggled.connect(self._refresh_note_table)
        filters.addWidget(self.only_unpromoted)

        self.note_remote_filter = NoWheelComboBox()
        self.note_remote_filter.setAccessibleName('线上计划状态筛选')
        self.note_remote_filter.addItem('全部线上状态', None)
        self.note_remote_filter.addItem('已有线上计划（可追加）', 'has_remote')
        self.note_remote_filter.addItem('暂无线上计划（需新建）', 'no_remote')
        self.note_remote_filter.currentIndexChanged.connect(self._refresh_note_table)
        filters.addWidget(self.note_remote_filter)

        sel_all_btn = QPushButton('全选可见')
        sel_all_btn.clicked.connect(lambda: self._check_visible_notes(True))
        filters.addWidget(sel_all_btn)

        clear_btn = QPushButton('清空勾选')
        clear_btn.clicked.connect(lambda: self._check_visible_notes(False, all_rows=True))
        filters.addWidget(clear_btn)

        refresh_notes_btn = QPushButton('刷新列表')
        refresh_notes_btn.clicked.connect(self.refresh)
        filters.addWidget(refresh_notes_btn)

        self.note_table = _styled_table(
            ['选', '标题', '笔记 ID', '关联商品', '商品 ID', '发布账号', '发布时间', '推广次数', '线上计划']
        )
        self.note_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.note_table.setColumnWidth(0, 42)
        for col, width in enumerate((110, 110, 104, 110, 87, 114, 69, 89), 1):
            self.note_table.setColumnWidth(col, width)
        self.note_table.itemChanged.connect(self._on_note_item_changed)
        note_layout.addWidget(self.note_table, 1)

        self.note_count_label = _plain_label('')
        self.note_count_label.setObjectName('muted')
        note_layout.addWidget(self.note_count_label)
        splitter.addWidget(note_box)

        # Lower pane: Task checklist & execution
        self.plan_box = QGroupBox('2. 推广任务清单（勾选后一键搭建并发布；双击「计划名称 / 出价」可微调）')
        plan_layout = QVBoxLayout(self.plan_box)

        actions = QHBoxLayout()
        plan_layout.addLayout(actions)
        btn_check_all = QPushButton('全选清单')
        btn_check_all.clicked.connect(lambda: self._set_all_plans_checked(True))
        actions.addWidget(btn_check_all)

        btn_uncheck_all = QPushButton('取消全选')
        btn_uncheck_all.clicked.connect(lambda: self._set_all_plans_checked(False))
        actions.addWidget(btn_uncheck_all)

        actions.addSpacing(12)
        self.start_btn = QPushButton('开始搭建并发布')
        self.start_btn.clicked.connect(lambda: self.start_execution(submit=True))
        actions.addWidget(self.start_btn)

        self.dry_run_btn = QPushButton('试填选中 1 条（不点发布）')
        self.dry_run_btn.setToolTip('仅在 Edge 预填所选第 1 条计划并停在「发布推广」前，方便首次核对。')
        self.dry_run_btn.clicked.connect(lambda: self.start_execution(submit=False))
        actions.addWidget(self.dry_run_btn)

        self.stop_btn = QPushButton('停止后续')
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_running)
        actions.addWidget(self.stop_btn)
        actions.addStretch()

        self.run_status = _plain_label('选择计划包与商品笔记，点击「生成任务清单」开始。')
        plan_layout.addWidget(self.run_status)

        self.plan_table = _styled_table(SMART_PLAN_HEADERS)
        self.plan_table.setColumnWidth(0, 42)
        self.plan_table.setColumnWidth(1, 52)
        plan_layout.addWidget(self.plan_table, 1)
        splitter.addWidget(self.plan_box)
        splitter.setSizes([320, 320])

        self.tabs.addTab(page, '搭建推广计划')

    # ------------------------------------------------------------------
    # Tab 2: 计划包管理
    # ------------------------------------------------------------------
    def _build_packages_tab(self):
        page = QWidget()
        outer = QHBoxLayout(page)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(_plain_label('已保存计划包'))
        pkg_btns = QHBoxLayout()
        for text, cb in [('新建', self.new_package), ('复制', self.duplicate_package), ('删除', self.delete_package)]:
            btn = QPushButton(text)
            btn.clicked.connect(cb)
            pkg_btns.addWidget(btn)
        left_layout.addLayout(pkg_btns)
        self.pkg_list = QListWidget()
        self.pkg_list.currentRowChanged.connect(self._on_pkg_selected)
        left_layout.addWidget(self.pkg_list, 1)
        left.setMaximumWidth(280)
        outer.addWidget(left)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        form_host = QWidget()
        form_outer = QVBoxLayout(form_host)
        form_outer.setContentsMargins(8, 4, 8, 12)
        form_outer.setSpacing(12)

        self.pkg_edit_banner = _plain_label('')
        self.pkg_edit_banner.setStyleSheet(
            'background: #F4F6F9; border: 1px solid #DCE2E9; border-radius: 6px; padding: 8px 10px; color: #334155;'
        )
        form_outer.addWidget(self.pkg_edit_banner)

        # Basic package name + delivery mode (goal/scene/ad_type are fixed and auto-verified on web)
        basic_group = QGroupBox('基础信息（标准推广）')
        self.pkg_basic_group = basic_group
        basic_form = QFormLayout(basic_group)
        self.pkg_name = QLineEdit()
        self.pkg_name.setPlaceholderText('例如：日常ROI-托管plus-单品3笔记')
        basic_form.addRow('计划包名称', self.pkg_name)

        self.pkg_mode = NoWheelComboBox()
        self.pkg_mode.addItems(DELIVERY_MODES)
        self.pkg_mode.currentTextChanged.connect(self._on_pkg_mode_changed)
        basic_form.addRow('投放模式', self.pkg_mode)

        fixed_hint = _plain_label('固定基础项：商品推广 · 日常销售 · 通投广告 · 长期投放（搭建时自动检查网页已选中）')
        fixed_hint.setObjectName('muted')
        self.pkg_fixed_hint = fixed_hint
        basic_form.addRow('', fixed_hint)
        form_outer.addWidget(basic_group)

        # Naming & splitting (托管plus hides split numbers here; chosen on Runner tab)
        split_group = QGroupBox('命名与拆分规则')
        self.pkg_split_group = split_group
        split_outer = QVBoxLayout(split_group)
        split_outer.setSpacing(8)

        self.pkg_plus_split_hint = _plain_label(
            '托管plus 固定每条计划 1 个商品（同商品最多 5 条计划）；「单品拆分多计划 / 单品全装 1 条」在「搭建推广计划」页现场选择。'
        )
        self.pkg_plus_split_hint.setObjectName('muted')
        split_outer.addWidget(self.pkg_plus_split_hint)

        self.pkg_managed_split_host = QWidget()
        managed_form = QFormLayout(self.pkg_managed_split_host)
        managed_form.setContentsMargins(0, 0, 0, 0)
        self.pkg_max_products = NoWheelSpinBox()
        self.pkg_max_products.setRange(1, 18)
        managed_form.addRow('每条计划最多商品数', self.pkg_max_products)

        self.pkg_mode_hint = _plain_label('')
        self.pkg_mode_hint.setObjectName('muted')
        managed_form.addRow('', self.pkg_mode_hint)

        self.pkg_max_notes_product = NoWheelSpinBox()
        self.pkg_max_notes_product.setRange(1, MAX_NOTES_BATCH)
        managed_form.addRow('每个商品最多笔记数', self.pkg_max_notes_product)

        self.pkg_max_notes_plan = NoWheelSpinBox()
        self.pkg_max_notes_plan.setRange(1, MAX_NOTES_BATCH)
        managed_form.addRow('每条计划最多总笔记数', self.pkg_max_notes_plan)
        split_outer.addWidget(self.pkg_managed_split_host)

        name_form = QFormLayout()
        name_form.setContentsMargins(0, 0, 0, 0)
        self.pkg_name_template = QLineEdit()
        self.pkg_name_template.setPlaceholderText('{计划包}_{商品ID}_{日期}_{序号}')
        name_form.addRow('计划名称模板', self.pkg_name_template)
        name_form.addRow('', _plain_label('可用变量：{计划包} {商品名} {商品ID} {场景} {日期} {时间} {序号} {商品数} {笔记数}（自动截断≤50字）'))
        split_outer.addLayout(name_form)
        form_outer.addWidget(split_group)

        # Delivery config
        delivery_group = QGroupBox('投放设置')
        delivery_form = QFormLayout(delivery_group)
        self.pkg_delivery_form = delivery_form
        self.pkg_promote_goal = NoWheelComboBox()
        self.pkg_promote_goal.addItems(DAILY_SALE_GOALS)
        delivery_form.addRow('推广目标', self.pkg_promote_goal)

        self.pkg_bidding_way = NoWheelComboBox()
        self.pkg_bidding_way.addItems(bidding_ways_for_scene(FIXED_MARKETING_SCENE))
        self.pkg_bidding_way.currentTextChanged.connect(self._sync_pkg_cascades)
        delivery_form.addRow('投放方式', self.pkg_bidding_way)

        decimal2_validator = QRegularExpressionValidator(QRegularExpression(r'^\d*(\.\d{0,2})?$'), self)
        self.pkg_bid_label = QLabel('默认出价')
        self.pkg_bid = QLineEdit()
        self.pkg_bid.setValidator(decimal2_validator)
        self.pkg_bid.setPlaceholderText('例如：4.0（最多两位小数，控成本投放时填写）')
        self.pkg_bid.textChanged.connect(self._update_bid_warning)
        delivery_form.addRow(self.pkg_bid_label, self.pkg_bid)

        self.pkg_bid_warn = _plain_label('')
        self.pkg_bid_warn.setStyleSheet('color: #C25E00;')
        self.pkg_bid_warn.hide()
        delivery_form.addRow('', self.pkg_bid_warn)

        fast_row = QWidget()
        fast_box = QHBoxLayout(fast_row)
        fast_box.setContentsMargins(0, 0, 0, 0)
        self.pkg_fast_live = QCheckBox('直播快投')
        self.pkg_fast_search = QCheckBox('搜索快投')
        self.pkg_fast_new = QCheckBox('新客快投')
        for cb in (self.pkg_fast_live, self.pkg_fast_search, self.pkg_fast_new):
            fast_box.addWidget(cb)
        fast_box.addStretch()
        delivery_form.addRow('快投开关', fast_row)

        self.pkg_budget_mode = NoWheelComboBox()
        self.pkg_budget_mode.addItems(BUDGET_MODES)
        self.pkg_budget_mode.currentTextChanged.connect(self._sync_pkg_cascades)
        delivery_form.addRow('日预算', self.pkg_budget_mode)

        self.pkg_budget_row = QWidget()
        budget_box = QHBoxLayout(self.pkg_budget_row)
        budget_box.setContentsMargins(0, 0, 0, 0)
        self.pkg_daily_budget = QLineEdit()
        self.pkg_daily_budget.setValidator(decimal2_validator)
        self.pkg_daily_budget.setPlaceholderText('如 300')
        self.pkg_budget_speed_label = _plain_label('元 · 速率')
        self.pkg_delivery_speed = NoWheelComboBox()
        self.pkg_delivery_speed.addItems(DELIVERY_SPEEDS)
        budget_box.addWidget(self.pkg_daily_budget)
        budget_box.addWidget(self.pkg_budget_speed_label)
        budget_box.addWidget(self.pkg_delivery_speed)
        delivery_form.addRow('预算金额与速率', self.pkg_budget_row)

        self.pkg_one_click = QCheckBox('开启一键起量')
        delivery_form.addRow('一键起量', self.pkg_one_click)
        form_outer.addWidget(delivery_group)

        # Targeting + Content + AI Optimize
        target_group = QGroupBox('定向、投放内容与 AI 智能优化')
        self.pkg_target_group = target_group
        target_form = QFormLayout(target_group)
        self.pkg_gender = NoWheelComboBox()
        self.pkg_gender.addItems(GENDERS)
        target_form.addRow('性别', self.pkg_gender)

        self.pkg_age_mode = NoWheelComboBox()
        self.pkg_age_mode.addItems(AGE_MODES)
        self.pkg_age_mode.currentTextChanged.connect(self._sync_pkg_cascades)
        target_form.addRow('年龄', self.pkg_age_mode)

        age_row = QWidget()
        age_box = QHBoxLayout(age_row)
        age_box.setContentsMargins(0, 0, 0, 0)
        self.pkg_age_checks = {}
        for age in AGE_GROUPS:
            cb = QCheckBox(age)
            self.pkg_age_checks[age] = cb
            age_box.addWidget(cb)
        age_box.addStretch()
        target_form.addRow('年龄段', age_row)

        self.pkg_expansion = NoWheelComboBox()
        self.pkg_expansion.addItems(EXPANSION_MODES)
        target_form.addRow('定向拓展（仅托管plus）', self.pkg_expansion)

        self.pkg_smart_notes = QCheckBox('开启「智能优选账户笔记」')
        target_form.addRow('投放内容', self.pkg_smart_notes)

        self.pkg_pin_comment = QCheckBox('勾选「置顶评论区」（为计划下所有创意开启）')
        target_form.addRow('转化组件', self.pkg_pin_comment)

        ai_row = QWidget()
        ai_box = QHBoxLayout(ai_row)
        ai_box.setContentsMargins(0, 0, 0, 0)
        self.pkg_ai_master = QCheckBox('总开关')
        self.pkg_ai_master.toggled.connect(self._sync_pkg_cascades)
        self.pkg_ai_note = QCheckBox('AI智能笔记')
        self.pkg_ai_cover = QCheckBox('封面优化')
        self.pkg_ai_title = QCheckBox('标题优化')
        for cb in (self.pkg_ai_master, self.pkg_ai_note, self.pkg_ai_cover, self.pkg_ai_title):
            ai_box.addWidget(cb)
        ai_box.addStretch()
        target_form.addRow('AI智能优化', ai_row)
        form_outer.addWidget(target_group)

        save_row = QHBoxLayout()
        self.pkg_save_btn = QPushButton('保存为新计划包')
        self.pkg_save_btn.clicked.connect(lambda: self.save_current_package(force_new=False))
        save_row.addWidget(self.pkg_save_btn)
        self.pkg_save_as_new_btn = QPushButton('另存为新计划包')
        self.pkg_save_as_new_btn.clicked.connect(lambda: self.save_current_package(force_new=True))
        self.pkg_save_as_new_btn.setVisible(False)
        save_row.addWidget(self.pkg_save_as_new_btn)
        self.pkg_status = _plain_label('')
        save_row.addWidget(self.pkg_status, 1)
        form_outer.addLayout(save_row)
        form_outer.addStretch()

        scroll.setWidget(form_host)
        outer.addWidget(scroll, 1)

        self._load_config_to_form(default_standard_config())
        self._sync_pkg_edit_state()
        self.tabs.addTab(page, '计划包管理')

    # ------------------------------------------------------------------
    # Tab 3: 推广记录
    # ------------------------------------------------------------------
    def _build_history_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        layout.addLayout(top)
        refresh_btn = QPushButton('刷新记录')
        refresh_btn.clicked.connect(self._refresh_history)
        top.addWidget(refresh_btn)

        self.retry_btn = QPushButton('重跑当前批次失败项')
        self.retry_btn.clicked.connect(self.retry_failed_in_selected_batch)
        top.addWidget(self.retry_btn)

        self.history_stop_btn = QPushButton('停止后续')
        self.history_stop_btn.setEnabled(False)
        self.history_stop_btn.clicked.connect(self.stop_running)
        top.addWidget(self.history_stop_btn)
        top.addStretch()

        self.history_status = _plain_label('')
        top.addWidget(self.history_status)

        splitter = QSplitter(Qt.Vertical)
        layout.addWidget(splitter, 1)

        self.batch_table = _styled_table(['创建时间', '计划包', '方式', '总条数', '已发布', '已预填', '失败/待核实', '状态'])
        self.batch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.batch_table.currentCellChanged.connect(lambda row, *_: self._show_batch_detail(row))
        splitter.addWidget(self.batch_table)

        self.batch_detail_table = _styled_table(['序号', '计划名称', '出价', '商品', '笔记数', '状态', '结果说明'])
        self.batch_detail_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        splitter.addWidget(self.batch_detail_table)
        splitter.setSizes([240, 320])

        self.tabs.addTab(page, '推广记录')

    # ------------------------------------------------------------------
    # Data Refresh & Package Form Logic
    # ------------------------------------------------------------------
    def refresh(self):
        if not self.running and self._recovered_library is not self.host.service:
            self._service().recover_interrupted()
            self._recovered_library = self.host.service
        self._refresh_packages()
        self._refresh_filter_choices()
        self._refresh_note_table()
        self._refresh_history()

    def reset_for_library(self):
        """Clear in-memory selections, checklist, and active state after switching data directory."""
        self._cancel_active_batches()
        if self._active_job:
            edge.release_ad_plan(self._active_job)
            self._active_job = None
        if self._active_sync_job:
            edge.release_ad_plan(self._active_sync_job)
            self._active_sync_job = None
        self._packages = []
        self._current_package_id = None
        self._last_pkg_mode = '托管plus'
        self._checklist_package_id = None
        self._checklist_delivery_mode = '托管plus'
        self._active_note_filter_mode = '托管plus'
        self._ledger_rows = []
        self._selected_pairs.clear()
        self._preview_plans = []
        self._preview_mode = BATCH_ACTION_SMART
        self._smart_preview_cache = None
        self._all_remote_plans = []
        self._remote_plans = []
        self._last_sync_failed_scopes.clear()
        self._history_batches = []
        self._active_batch_id = None
        self._active_batch_ids.clear()
        self._active_action_type = BATCH_ACTION_CREATE
        self._active_queue = []
        self._active_plan_id = None
        self._active_from_history = False
        self._created_plans_published = False
        self._stop_requested = False
        self._active_library = None
        self._recovered_library = None
        with QSignalBlocker(self.note_search):
            self.note_search.clear()
        with QSignalBlocker(self.run_action_mode):
            self.run_action_mode.setCurrentIndex(self.run_action_mode.findData(BATCH_ACTION_SMART))
        with QSignalBlocker(self.note_remote_filter):
            self.note_remote_filter.setCurrentIndex(0)
        self.batch_table.setRowCount(0)
        self.batch_detail_table.setRowCount(0)
        self.history_status.setText('')
        self._set_running_ui(False)
        self._on_run_action_mode_changed()
        self.refresh()

    def import_selection(self, pairs, *, already_refreshed=False):
        """Receive (product_id, note_id) pairs sent from the 商品笔记 page."""
        self._selected_pairs.update(pairs)
        with QSignalBlocker(self.only_unpromoted):
            self.only_unpromoted.setChecked(False)
        with QSignalBlocker(self.note_remote_filter):
            self.note_remote_filter.setCurrentIndex(0)
        self.tabs.setCurrentIndex(0)
        if already_refreshed:
            self._refresh_note_table()
        else:
            self.refresh()
        self.run_status.setText(f'已从商品笔记带入 {len(pairs)} 条商品-笔记关联，可选择计划包后点击「生成任务清单」。')

    def _refresh_packages(self, select_id=None):
        service = self._service()
        self._packages = service.list_packages()
        target_id = select_id or self._current_package_id

        with QSignalBlocker(self.pkg_list):
            self.pkg_list.clear()
            selected_row = -1
            for index, pkg in enumerate(self._packages):
                item = QListWidgetItem(f"{pkg['name']}（{pkg['config'].get('delivery_mode', '')}）")
                item.setData(Qt.UserRole, pkg['id'])
                self.pkg_list.addItem(item)
                if pkg['id'] == target_id:
                    selected_row = index
            if selected_row >= 0:
                self.pkg_list.setCurrentRow(selected_row)
            elif self._packages:
                self.pkg_list.setCurrentRow(0)
                self._current_package_id = self._packages[0]['id']
            else:
                self._current_package_id = None

        current_run_id = self.run_package.currentData()
        with QSignalBlocker(self.run_package):
            self.run_package.clear()
            for pkg in self._packages:
                self.run_package.addItem(pkg['name'], pkg['id'])
            idx = self.run_package.findData(select_id or current_run_id)
            if idx >= 0:
                self.run_package.setCurrentIndex(idx)
            elif self._packages:
                self.run_package.setCurrentIndex(0)

        if self._packages and self.pkg_list.currentRow() >= 0:
            self._load_package(self._packages[self.pkg_list.currentRow()])
        else:
            self._sync_pkg_edit_state()
        self._on_run_package_changed()

    def _on_pkg_selected(self, row):
        if 0 <= row < len(self._packages):
            self._load_package(self._packages[row])

    def _sync_pkg_edit_state(self):
        orig = (
            next((p for p in self._packages if p['id'] == self._current_package_id), None)
            if self._current_package_id
            else None
        )
        if orig:
            self.pkg_edit_banner.setText(
                f"当前状态：正在编辑「{orig['name']}」（点「保存修改」会覆盖它；要建新包请点「另存为新计划包」或左侧「新建」）"
            )
            self.pkg_save_btn.setText('保存修改')
            self.pkg_save_as_new_btn.setVisible(True)
        else:
            self.pkg_edit_banner.setText('当前状态：新建计划包（保存后将新增一条，不会覆盖已有计划包）')
            self.pkg_save_btn.setText('保存为新计划包')
            self.pkg_save_as_new_btn.setVisible(False)

    def _load_package(self, pkg):
        self._current_package_id = pkg['id']
        self.pkg_name.setText(pkg['name'])
        self._load_config_to_form(pkg['config'])
        self._sync_pkg_edit_state()
        self.pkg_status.setText('')

    def _load_config_to_form(self, raw_config):
        base = default_r2_config() if is_r2_mode(raw_config or {}) else default_standard_config()
        cfg = default_standard_config()
        cfg.update(base)
        cfg.update(raw_config or {})
        self._last_pkg_mode = cfg['delivery_mode']
        with QSignalBlocker(self.pkg_promote_goal):
            self.pkg_promote_goal.setCurrentText(
                cfg['promote_goal'] if cfg['promote_goal'] in DAILY_SALE_GOALS else DAILY_SALE_GOALS[0]
            )
        ways = bidding_ways_for_scene(FIXED_MARKETING_SCENE)
        with QSignalBlocker(self.pkg_bidding_way):
            self.pkg_bidding_way.setCurrentText(cfg['bidding_way'] if cfg['bidding_way'] in ways else ways[0])
        with QSignalBlocker(self.pkg_mode):
            self.pkg_mode.setCurrentText(cfg['delivery_mode'])
        self.pkg_max_products.setMaximum(MAX_PRODUCTS_BY_MODE.get(cfg['delivery_mode'], 1))
        self.pkg_max_products.setValue(int(cfg['max_products_per_plan']))
        self.pkg_max_notes_product.setValue(min(MAX_NOTES_BATCH, int(cfg['max_notes_per_product'])))
        self.pkg_max_notes_plan.setValue(min(MAX_NOTES_BATCH, int(cfg['max_notes_per_plan'])))
        self.pkg_name_template.setText(cfg['name_template'])
        self.pkg_bid.setText(str(cfg.get('default_bid') or ''))
        self.pkg_fast_live.setChecked(bool(cfg['fast_live']))
        self.pkg_fast_search.setChecked(bool(cfg['fast_search']))
        self.pkg_fast_new.setChecked(bool(cfg['fast_new_customer']))
        with QSignalBlocker(self.pkg_budget_mode):
            self.pkg_budget_mode.setCurrentText(cfg['budget_mode'])
        self.pkg_daily_budget.setText(str(cfg.get('daily_budget') or ''))
        self.pkg_delivery_speed.setCurrentText(cfg.get('delivery_speed') or '加速投放')
        self.pkg_one_click.setChecked(bool(cfg['one_click_boost']))
        self.pkg_gender.setCurrentText(cfg.get('gender') or '不限')
        with QSignalBlocker(self.pkg_age_mode):
            self.pkg_age_mode.setCurrentText(cfg.get('age_mode') or '不限')
        chosen_ages = set(cfg.get('ages') or [])
        for age, cb in self.pkg_age_checks.items():
            cb.setChecked(age in chosen_ages)
        self.pkg_expansion.setCurrentText(cfg.get('targeting_expansion') or '开启')
        self.pkg_smart_notes.setChecked(bool(cfg['smart_notes']))
        self.pkg_pin_comment.setChecked(bool(cfg.get('pin_comment_component', False)))
        with QSignalBlocker(self.pkg_ai_master):
            self.pkg_ai_master.setChecked(bool(cfg['ai_optimize']))
        self.pkg_ai_note.setChecked(bool(cfg['ai_smart_note']))
        self.pkg_ai_cover.setChecked(bool(cfg['ai_cover_optimize']))
        self.pkg_ai_title.setChecked(bool(cfg['ai_title_optimize']))
        self._sync_pkg_cascades()
        self._update_bid_warning()

    def _on_pkg_mode_changed(self, mode):
        if not self._current_package_id and mode == R2_DELIVERY_MODE and self._last_pkg_mode != R2_DELIVERY_MODE:
            with QSignalBlocker(self.pkg_budget_mode):
                self.pkg_budget_mode.setCurrentText('不限')
            self.pkg_daily_budget.setText('')
            self.pkg_fast_new.setChecked(False)
        self._last_pkg_mode = mode
        self._sync_pkg_cascades()

    def _update_bid_warning(self, *_):
        if self.pkg_bid.isEnabled() and is_low_bid(self.pkg_bid.text()):
            label = '目标整体ROI' if self.pkg_mode.currentText() == R2_DELIVERY_MODE else '默认出价'
            self.pkg_bid_warn.setText(f'提醒：当前{label}低于 2.0，请确认是否为预期数值（防止误填）。')
            self.pkg_bid_warn.show()
        else:
            self.pkg_bid_warn.hide()

    def _sync_pkg_cascades(self, *_):
        mode = self.pkg_mode.currentText() or '托管plus'
        is_plus = mode == '托管plus'
        is_r2 = mode == R2_DELIVERY_MODE
        self.pkg_basic_group.setTitle('基础信息（全域推广）' if is_r2 else '基础信息（标准推广）')
        self.pkg_fixed_hint.setText(
            '固定基础项：商品推广 · 单品单计划（最多 200 篇笔记） · 自动开启「手动上传笔记」 · 智能优惠券保持网页默认'
            if is_r2
            else '固定基础项：商品推广 · 日常销售 · 通投广告 · 长期投放（搭建时自动检查网页已选中）'
        )
        self.pkg_split_group.setVisible(not is_r2)
        self.pkg_target_group.setVisible(not is_r2)
        self.pkg_delivery_form.setRowVisible(self.pkg_promote_goal, not is_r2)
        self.pkg_delivery_form.setRowVisible(self.pkg_bidding_way, not is_r2)
        self.pkg_delivery_form.setRowVisible(self.pkg_one_click, not is_r2)
        self.pkg_bid_label.setText('目标整体ROI' if is_r2 else '默认出价')
        self.pkg_bid.setPlaceholderText(
            '例如：4.0（最多两位小数，必填）' if is_r2 else '例如：4.0（最多两位小数，控成本投放时填写）'
        )
        self.pkg_fast_live.setVisible(not is_r2)
        self.pkg_fast_search.setVisible(not is_r2)
        self.pkg_fast_new.setVisible(True)
        self.pkg_budget_speed_label.setText('元' if is_r2 else '元 · 速率')
        self.pkg_delivery_speed.setVisible(not is_r2)

        max_prod = MAX_PRODUCTS_BY_MODE.get(mode, 1)
        self.pkg_plus_split_hint.setVisible(True)
        self.pkg_managed_split_host.setVisible(False)
        self.pkg_plus_split_hint.setText(
            '托管plus 固定每条计划 1 个商品（同商品最多 5 条计划）；「单品拆分多计划 / 单品全装 1 条」在「搭建推广计划」页现场选择。'
            if is_plus
            else '托管模式每条计划最多支持 18 个商品；「多品合并 / 单品全装 1 条 / 单品拆分多计划」在「搭建推广计划」页现场选择。'
        )
        self.pkg_max_products.setMaximum(max_prod)
        if self.pkg_max_products.value() > max_prod:
            self.pkg_max_products.setValue(max_prod)
        self.pkg_max_products.setEnabled(max_prod > 1)
        self.pkg_mode_hint.setText(
            '「托管plus」平台限制每条计划最多 1 个商品。'
            if max_prod == 1
            else '「托管」模式每条计划最多支持 18 个商品，可按需搭配。'
        )
        self.pkg_expansion.setEnabled(is_plus)

        bid_enabled = True if is_r2 else has_bid_input({
            'marketing_scene': FIXED_MARKETING_SCENE,
            'ad_type': FIXED_AD_TYPE,
            'bidding_way': self.pkg_bidding_way.currentText(),
        })
        self.pkg_bid.setEnabled(bid_enabled)
        self._update_bid_warning()

        custom_budget = self.pkg_budget_mode.currentText() == '自定义预算'
        self.pkg_budget_row.setEnabled(custom_budget)
        self.pkg_daily_budget.setEnabled(custom_budget)
        self.pkg_delivery_speed.setEnabled(custom_budget and not is_r2)

        custom_age = self.pkg_age_mode.currentText() == '自定义'
        for cb in self.pkg_age_checks.values():
            cb.setEnabled(custom_age)

        ai_on = self.pkg_ai_master.isChecked()
        for cb in (self.pkg_ai_note, self.pkg_ai_cover, self.pkg_ai_title):
            cb.setEnabled(ai_on)

    def _collect_form_config(self):
        if self.pkg_mode.currentText() == R2_DELIVERY_MODE:
            return {
                'ad_mode': 'r2',
                'marketing_goal': FIXED_MARKETING_GOAL,
                'delivery_mode': R2_DELIVERY_MODE,
                'default_bid': self.pkg_bid.text().strip(),
                'budget_mode': self.pkg_budget_mode.currentText(),
                'daily_budget': self.pkg_daily_budget.text().strip(),
                'fast_new_customer': self.pkg_fast_new.isChecked(),
                'manual_notes': True,
                'max_products_per_plan': 1,
                'max_notes_per_product': R2_MAX_NOTES_BATCH,
                'max_notes_per_plan': R2_MAX_NOTES_BATCH,
            }
        return {
            'ad_mode': 'standard',
            'marketing_goal': FIXED_MARKETING_GOAL,
            'marketing_scene': FIXED_MARKETING_SCENE,
            'ad_type': FIXED_AD_TYPE,
            'delivery_mode': self.pkg_mode.currentText(),
            'promote_goal': self.pkg_promote_goal.currentText(),
            'bidding_way': self.pkg_bidding_way.currentText(),
            'default_bid': self.pkg_bid.text().strip() if self.pkg_bid.isEnabled() else '',
            'fast_live': self.pkg_fast_live.isChecked(),
            'fast_search': self.pkg_fast_search.isChecked(),
            'fast_new_customer': self.pkg_fast_new.isChecked(),
            'delivery_time_mode': FIXED_DELIVERY_TIME_MODE,
            'start_date': '',
            'end_date': '',
            'budget_mode': self.pkg_budget_mode.currentText(),
            'daily_budget': self.pkg_daily_budget.text().strip(),
            'delivery_speed': self.pkg_delivery_speed.currentText(),
            'one_click_boost': self.pkg_one_click.isChecked(),
            'smart_notes': self.pkg_smart_notes.isChecked(),
            'pin_comment_component': self.pkg_pin_comment.isChecked(),
            'crowd_mode': '智能定向',
            'gender': self.pkg_gender.currentText(),
            'age_mode': self.pkg_age_mode.currentText(),
            'ages': [age for age, cb in self.pkg_age_checks.items() if cb.isChecked()],
            'targeting_expansion': self.pkg_expansion.currentText(),
            'ai_optimize': self.pkg_ai_master.isChecked(),
            'ai_smart_note': self.pkg_ai_note.isChecked(),
            'ai_cover_optimize': self.pkg_ai_cover.isChecked(),
            'ai_title_optimize': self.pkg_ai_title.isChecked(),
            'max_products_per_plan': self.pkg_max_products.value(),
            'max_notes_per_product': self.pkg_max_notes_product.value(),
            'max_notes_per_plan': self.pkg_max_notes_plan.value(),
            'name_template': self.pkg_name_template.text().strip(),
        }

    def new_package(self):
        self._current_package_id = None
        with QSignalBlocker(self.pkg_list):
            self.pkg_list.clearSelection()
        self.pkg_name.setText('')
        self._load_config_to_form(default_standard_config())
        self._sync_pkg_edit_state()
        self.pkg_status.setText('新建计划包：填写名称并配置选项后点击「保存为新计划包」。')
        self.pkg_name.setFocus()

    def _confirm_package_save_target(self, orig, new_name, new_mode):
        box = QMessageBox(self)
        box.setWindowTitle('保存为新计划包还是覆盖原计划包？')
        box.setIcon(QMessageBox.Question)
        orig_mode = (orig.get('config') or {}).get('delivery_mode', '')
        box.setText(
            f"当前正在编辑计划包「{orig['name']}」（{orig_mode}），\n"
            f"但你已将名称或模式改为「{new_name}」（{new_mode}）。\n\n"
            '你希望保存为一条新计划包，还是覆盖原计划包？'
        )
        new_btn = box.addButton('另存为新计划包（推荐）', QMessageBox.AcceptRole)
        overwrite_btn = box.addButton('覆盖原计划包', QMessageBox.DestructiveRole)
        cancel_btn = box.addButton('取消', QMessageBox.RejectRole)
        box.setDefaultButton(new_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked == new_btn:
            return 'new'
        if clicked == overwrite_btn:
            return 'overwrite'
        if clicked == cancel_btn or clicked is None:
            return 'cancel'
        return 'cancel'

    def save_current_package(self, *, force_new=False):
        new_name = self.pkg_name.text().strip()
        if not new_name:
            self.pkg_status.setText('请输入计划包名称。')
            self.pkg_name.setFocus()
            return
        cfg = self._collect_form_config()
        if self.pkg_bid.isEnabled() and is_low_bid(cfg.get('default_bid')):
            bid_label = '目标整体ROI' if cfg.get('delivery_mode') == R2_DELIVERY_MODE else '默认出价'
            answer = QMessageBox.question(
                self,
                '低出价确认',
                f"当前{bid_label}为 {cfg['default_bid']}（小于 2.0），请确认不是误填，是否继续保存？",
            )
            if answer != QMessageBox.Yes:
                self.pkg_status.setText(f'已取消保存，请核对{bid_label}。')
                return
        target_pkg_id = None if force_new else self._current_package_id
        if target_pkg_id:
            orig = next((p for p in self._packages if p['id'] == target_pkg_id), None)
            orig_mode = (orig.get('config') or {}).get('delivery_mode', '') if orig else ''
            if orig and (new_name != orig['name'] or cfg['delivery_mode'] != orig_mode):
                choice = self._confirm_package_save_target(orig, new_name, cfg['delivery_mode'])
                if choice == 'cancel':
                    self.pkg_status.setText('已取消保存。')
                    return
                if choice == 'new':
                    target_pkg_id = None
        try:
            saved_id = self._service().save_package(
                new_name,
                cfg,
                package_id=target_pkg_id,
            )
        except ValueError as exc:
            self.pkg_status.setText(str(exc))
            return
        self._current_package_id = saved_id
        self._refresh_packages(select_id=saved_id)
        if (
            self._preview_plans
            and self._preview_mode != BATCH_ACTION_APPEND
            and saved_id == self._checklist_package_id
            and not self.running
        ):
            self._preview_plans = []
            self._checklist_package_id = None
            with QSignalBlocker(self.plan_table):
                self._reset_plan_table(self._checklist_headers(self._preview_mode, self._current_target_delivery_mode()))
            self.run_status.setText(f'计划包配置已更新，请重新点击「{self.generate_btn.text()}」。')
        self.pkg_status.setText('已保存为新计划包。' if target_pkg_id is None else '已保存修改。')

    def duplicate_package(self):
        if not self._current_package_id:
            self.pkg_status.setText('请先选择要复制的计划包。')
            return
        try:
            new_id = self._service().duplicate_package(self._current_package_id)
        except ValueError as exc:
            self.pkg_status.setText(str(exc))
            return
        self._refresh_packages(select_id=new_id)
        self.pkg_status.setText('已复制为新计划包。')

    def delete_package(self):
        if not self._current_package_id:
            return
        answer = QMessageBox.question(self, '删除计划包', '确定删除当前计划包吗？（历史推广记录会保留）')
        if answer != QMessageBox.Yes:
            return
        self._service().delete_package(self._current_package_id)
        self._current_package_id = None
        self._refresh_packages()
        if not self._packages:
            self.new_package()
        self.pkg_status.setText('计划包已删除。')

    # ------------------------------------------------------------------
    # Runner: Note Filtering & Plan Checklist
    # ------------------------------------------------------------------
    def _run_action_mode(self):
        return self.run_action_mode.currentData() or BATCH_ACTION_SMART

    def _selected_run_package(self):
        pkg_id = self.run_package.currentData()
        return next((pkg for pkg in self._packages if pkg['id'] == pkg_id), None)

    def _current_target_delivery_mode(self):
        pkg = self._selected_run_package()
        if not pkg:
            return '托管plus'
        return normalize_remote_delivery_mode(pkg['config'].get('delivery_mode')) or '托管plus'

    def _current_sync_scope(self):
        return SYNC_SCOPE_R2 if self._current_target_delivery_mode() == R2_DELIVERY_MODE else SYNC_SCOPE_STANDARD

    def _refresh_remote_plans_summary(self):
        service = self._service()
        self._all_remote_plans = service.list_remote_plans(delivery_mode=None)
        target_mode = self._current_target_delivery_mode()
        scope = self._current_sync_scope()
        self._remote_plans = [p for p in self._all_remote_plans if p.get('delivery_mode') == target_mode]
        synced_at = service.remote_plans_synced_at(scope=scope)
        ts = ''
        if synced_at:
            try:
                ts = beijing_time(synced_at).strftime('%Y-%m-%d %H:%M')
            except ValueError:
                ts = synced_at[:16].replace('T', ' ')
        suffix = f' · {ts}' if ts else ''
        if scope == SYNC_SCOPE_R2:
            self.sync_plans_btn.setText('同步乘风全域计划')
            r2_count = sum(1 for p in self._all_remote_plans if p.get('delivery_mode') == R2_DELIVERY_MODE)
            if r2_count:
                self.sync_info_label.setText(f'已同步 {r2_count} 条全域推广计划{suffix}')
            elif synced_at:
                self.sync_info_label.setText(f'上次同步无在投全域计划{suffix}')
            else:
                self.sync_info_label.setText('尚未同步线上全域计划')
        else:
            self.sync_plans_btn.setText('同步乘风标准计划')
            plus_count = sum(1 for p in self._all_remote_plans if p.get('delivery_mode') == '托管plus')
            managed_count = sum(1 for p in self._all_remote_plans if p.get('delivery_mode') == '托管')
            if plus_count or managed_count:
                self.sync_info_label.setText(f'已同步 {plus_count} 条托管plus / {managed_count} 条托管计划{suffix}')
            elif synced_at:
                self.sync_info_label.setText(f'上次同步无在投托管计划{suffix}')
            else:
                self.sync_info_label.setText('尚未同步线上标准计划')
        if scope in self._last_sync_failed_scopes:
            self.sync_info_label.setText(f'{self.sync_info_label.text()} · 本次同步失败')

    def _plan_table_columns(self, mode=None):
        offset = int((mode or self._preview_mode) == BATCH_ACTION_SMART)
        return {
            'action': 2 if offset else None,
            'target': 2 + offset,
            'bid': 3 + offset,
            'product': 4 + offset,
            'notes': 5 + offset,
            'state': 6 + offset,
            'message': 7 + offset,
        }

    def _reset_plan_table(self, headers, row_count=0):
        for row in range(self.plan_table.rowCount()):
            for col in (2, 3):
                self.plan_table.removeCellWidget(row, col)
        self.plan_table.setRowCount(0)
        self.plan_table.setColumnCount(len(headers))
        self.plan_table.setHorizontalHeaderLabels(headers)
        if headers == SMART_PLAN_HEADERS:
            widths = (76, 180, 100, 115, 94, 68, 105)
        else:
            widths = (260, 120, 220, 220, 110)
        for col, width in enumerate(widths, 2):
            self.plan_table.setColumnWidth(col, width)
        self.plan_table.setRowCount(row_count)

    def _checklist_headers(self, mode, target_mode):
        if mode == BATCH_ACTION_SMART:
            return SMART_PLAN_HEADERS
        if mode == BATCH_ACTION_APPEND:
            return APPEND_PLAN_HEADERS
        return R2_CREATE_PLAN_HEADERS if target_mode == R2_DELIVERY_MODE else CREATE_PLAN_HEADERS

    def _on_run_action_mode_changed(self, *_):
        action = self._run_action_mode()
        is_append = action == BATCH_ACTION_APPEND
        if not self.running:
            self._preview_plans = []
            self._preview_mode = action
            self._checklist_package_id = None
            self.run_status.setText(
                '同步线上在投计划并勾选未推广商品笔记，点击「生成追加清单」开始。'
                if is_append
                else '选择计划包与商品笔记，点击「生成任务清单」开始。'
            )
        self.generate_btn.setText('生成追加清单' if is_append else '生成任务清单')
        self.start_btn.setText('开始追加并保存' if is_append else '开始搭建并发布')
        self.dry_run_btn.setText('试填选中 1 条（不点保存）' if is_append else '试填选中 1 条（不点发布）')
        if action == BATCH_ACTION_SMART:
            self.start_btn.setText('开始执行（先追加后新建）')
            self.dry_run_btn.setText('试填选中 1 条（不点发布/保存）')
        self._on_run_package_changed()

    def _sync_run_plus_controls(self, *_):
        is_split = self.run_plus_strategy.currentData() == PLUS_STRATEGY_SPLIT
        self.run_plus_notes_label.setEnabled(is_split)
        self.run_plus_notes_per_plan.setEnabled(is_split)
        self.run_plus_plans_label.setEnabled(is_split)
        self.run_plus_max_plans.setEnabled(is_split)

    def _sync_run_managed_controls(self, *_):
        strategy = self.run_managed_strategy.currentData() or MANAGED_STRATEGY_MULTI
        is_multi = strategy == MANAGED_STRATEGY_MULTI
        is_split = strategy == MANAGED_STRATEGY_SINGLE_SPLIT
        for widget in (
            self.run_managed_max_products_label,
            self.run_managed_max_products,
            self.run_managed_notes_per_product_label,
            self.run_managed_notes_per_product,
        ):
            widget.setVisible(is_multi)
            widget.setEnabled(is_multi)
        for widget in (
            self.run_managed_notes_label,
            self.run_managed_notes_per_plan,
        ):
            widget.setVisible(is_split)
            widget.setEnabled(is_split)

    def _on_run_package_changed(self, *_):
        pkg = self._selected_run_package()
        action = self._run_action_mode()
        is_append = action == BATCH_ACTION_APPEND
        is_smart = action == BATCH_ACTION_SMART
        target_mode = self._current_target_delivery_mode()
        editable_fields = '目标整体ROI' if target_mode == R2_DELIVERY_MODE else '计划名称 / 出价'
        self.plan_box.setTitle(
            '2. 追加笔记任务清单（仅追加新笔记，不改动原计划预算、出价与人群定向）'
            if is_append
            else f'2. 推广任务清单（勾选后一键搭建并发布；双击「{editable_fields}」可微调）'
        )
        mode_changed = target_mode != getattr(self, '_active_note_filter_mode', None)
        self._active_note_filter_mode = target_mode
        self.append_bar_box.setVisible(True)
        self.strategy_box.setVisible(not is_append and target_mode != R2_DELIVERY_MODE)
        self._refresh_remote_plans_summary()
        if mode_changed:
            self._refresh_note_table()
        if (
            self._preview_plans
            and not self.running
            and (
                self._checklist_delivery_mode != target_mode
                or (not is_append and (not pkg or pkg['id'] != self._checklist_package_id))
            )
        ):
            self._preview_plans = []
            self._checklist_package_id = None
            self.run_status.setText(f'已切换计划包，请重新点击「{self.generate_btn.text()}」。')
        if not self._preview_plans and not self.running:
            with QSignalBlocker(self.plan_table):
                self._reset_plan_table(self._checklist_headers(action, target_mode))
        if is_append:
            self.plus_split_box.setVisible(False)
            self.managed_split_box.setVisible(False)
            if target_mode == R2_DELIVERY_MODE:
                self.package_summary.setText(
                    '追加模式（仅匹配「全域推广」计划 · 单计划上限 200 篇） · 仅追加手动上传笔记；原计划目标整体ROI、日预算与新客快投保持不变。'
                )
            elif pkg:
                pin_state = '开启' if pkg['config'].get('pin_comment_component') else '关闭'
                self.package_summary.setText(
                    f"追加模式（仅匹配「{target_mode}」计划） · 沿用计划包「{pkg['name']}」的「置顶评论区：{pin_state}」（仅作用于本次新增创意）；原计划预算、出价、人群定向保持不变。"
                )
            else:
                self.package_summary.setText(
                    '追加模式（默认仅匹配「托管plus」计划） · 未选择计划包时默认不勾选新增创意「置顶评论区」；原计划预算、出价、人群定向保持不变。'
                )
            return
        if not pkg:
            self.plus_split_box.setVisible(True)
            self.managed_split_box.setVisible(False)
            self._sync_run_plus_controls()
            self.package_summary.setText('尚未创建计划包，请先点击「管理计划包」新建并保存一个计划包。')
            return
        cfg = pkg['config']
        is_r2 = cfg['delivery_mode'] == R2_DELIVERY_MODE
        is_plus = cfg['delivery_mode'] == '托管plus'
        self.plus_split_box.setVisible(is_plus)
        self.managed_split_box.setVisible(not is_plus and not is_r2)
        budget_desc = f"日预算 {cfg['daily_budget']}元" if cfg['budget_mode'] == '自定义预算' else '日预算不限'
        if is_r2:
            if is_smart:
                self.package_summary.setText(
                    f"智能分流：已有「全域推广」计划的商品自动追加手动笔记。"
                    f"无计划的商品按「{pkg['name']}」新建（目标整体ROI {cfg['default_bid']} · {budget_desc}）。"
                )
                return
            fast_new_desc = ' · 新客快投' if cfg.get('fast_new_customer') else ''
            self.package_summary.setText(
                f"当前计划包：全域推广 · 商品推广 · 目标整体ROI {cfg['default_bid']} · {budget_desc}{fast_new_desc} · 手动上传笔记（单品 1 条，≤200 篇）"
            )
            return
        if is_plus:
            self._sync_run_plus_controls()
        else:
            self._sync_run_managed_controls()
        bid_desc = f"出价 {cfg['default_bid']}" if cfg.get('default_bid') else cfg['bidding_way']
        if is_smart:
            pin_state = '开启' if cfg.get('pin_comment_component') else '关闭'
            self.package_summary.setText(
                f"智能分流：已有「{target_mode}」计划的商品自动追加（置顶评论区：{pin_state}）。"
                f"无计划的商品按「{pkg['name']}」和所选搭建方式新建（{bid_desc} · {budget_desc}）。"
            )
            return
        pin_desc = ' · 置顶评论区' if cfg.get('pin_comment_component') else ''
        self.package_summary.setText(
            f"当前计划包：{cfg['marketing_scene']} · {cfg['ad_type']} · {cfg['delivery_mode']} · "
            f"{cfg['promote_goal']} · {bid_desc} · {budget_desc}{pin_desc}"
        )

    def _refresh_filter_choices(self):
        all_rows = self._service().ledger_entries()
        products = {}
        accounts = set()
        for row in all_rows:
            pid = row['product_id']
            if pid not in products:
                label = f"{row['product_name']} ({pid[-6:]})" if row['product_name'] else pid
                products[pid] = label
            if row['account_name']:
                accounts.add(row['account_name'])

        current_prod = self.note_product_filter.currentData()
        with QSignalBlocker(self.note_product_filter):
            self.note_product_filter.clear()
            self.note_product_filter.addItem('全部商品', None)
            for pid, label in products.items():
                self.note_product_filter.addItem(label, pid)
            idx = self.note_product_filter.findData(current_prod)
            if idx >= 0:
                self.note_product_filter.setCurrentIndex(idx)

        current_acc = self.note_account_filter.currentData()
        with QSignalBlocker(self.note_account_filter):
            self.note_account_filter.clear()
            self.note_account_filter.addItem('全部账号', None)
            for acc in sorted(accounts):
                self.note_account_filter.addItem(acc, acc)
            idx = self.note_account_filter.findData(current_acc)
            if idx >= 0:
                self.note_account_filter.setCurrentIndex(idx)

    def _refresh_note_table(self, *_):
        active_mode = self._current_target_delivery_mode()
        service = self._service()
        rows = service.ledger_entries(
            search=self.note_search.text(),
            product_id=self.note_product_filter.currentData(),
            account_name=self.note_account_filter.currentData(),
            only_unpromoted=self.only_unpromoted.isChecked(),
            delivery_mode=active_mode,
        )
        remote_by_product = classify_entries_by_remote_plans(
            (), self._remote_plans, delivery_mode=active_mode,
        )['remote_by_product']
        unsynced = not self._remote_plans and not service.remote_plans_synced_at(scope=self._current_sync_scope())
        remote_filter = self.note_remote_filter.currentData()
        self._remote_filter_needs_sync = bool(unsynced and remote_filter)
        if self._remote_filter_needs_sync:
            rows = []
        elif remote_filter:
            rows = [
                row for row in rows
                if (row['product_id'] in remote_by_product) == (remote_filter == 'has_remote')
            ]
        self._ledger_rows = rows
        with QSignalBlocker(self.note_table):
            self.note_table.setRowCount(len(rows))
            for idx, row in enumerate(rows):
                pair = (row['product_id'], row['note_id'])
                chk = QTableWidgetItem('')
                chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                chk.setCheckState(Qt.Checked if pair in self._selected_pairs else Qt.Unchecked)
                chk.setData(Qt.UserRole, pair)
                self.note_table.setItem(idx, 0, chk)
                by_mode = row.get('promoted_by_mode') or {}
                plus_cnt = int(by_mode.get('托管plus', 0) or 0)
                managed_cnt = int(by_mode.get('托管', 0) or 0)
                r2_cnt = int(by_mode.get(R2_DELIVERY_MODE, 0) or 0)
                parts = []
                if plus_cnt:
                    parts.append(f'Plus {plus_cnt}')
                if managed_cnt:
                    parts.append(f'托管 {managed_cnt}')
                if r2_cnt:
                    parts.append(f'全域 {r2_cnt}')
                promo_text = ' / '.join(parts) if parts else '未推广'
                candidates = remote_by_product.get(row['product_id'], ())
                remote_text = f'已有 {len(candidates)} 条' if candidates else ('未同步' if unsynced else '暂无计划')
                values = (
                    row['title'],
                    row['note_id'],
                    row['product_name'] or '（未命名商品）',
                    row['product_id'],
                    row['account_name'],
                    row['published_at'],
                    promo_text,
                    remote_text,
                )
                for col, text in enumerate(values, 1):
                    item = QTableWidgetItem(str(text))
                    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    if col == 7:
                        item.setToolTip(f'托管plus：{plus_cnt} 次\n托管：{managed_cnt} 次\n全域推广：{r2_cnt} 次')
                    elif col == 8 and candidates:
                        item.setToolTip('\n'.join(
                            f"{plan['plan_name']} (ID:{plan['remote_plan_id']}) · {plan['status'] or '—'} · {plan['note_count']} 篇"
                            for plan in candidates
                        ))
                    elif col < 7:
                        item.setToolTip(str(text))
                    self.note_table.setItem(idx, col, item)
        self._update_note_count()

    def _on_note_item_changed(self, item):
        if item.column() != 0:
            return
        pair = item.data(Qt.UserRole)
        if not pair:
            return
        if item.checkState() == Qt.Checked:
            self._selected_pairs.add(pair)
        else:
            self._selected_pairs.discard(pair)
        self._update_note_count()

    def _check_visible_notes(self, checked, *, all_rows=False):
        if all_rows and not checked:
            self._selected_pairs.clear()
        with QSignalBlocker(self.note_table):
            for row_idx in range(self.note_table.rowCount()):
                item = self.note_table.item(row_idx, 0)
                if not item:
                    continue
                pair = item.data(Qt.UserRole)
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                if checked:
                    self._selected_pairs.add(pair)
                else:
                    self._selected_pairs.discard(pair)
        self._update_note_count()

    def _update_note_count(self):
        visible_pairs = {(row['product_id'], row['note_id']) for row in self._ledger_rows}
        hidden_selected = len(self._selected_pairs - visible_pairs)
        suffix = f'（含当前筛选外 {hidden_selected} 条）' if hidden_selected else ''
        if getattr(self, '_remote_filter_needs_sync', False):
            suffix += ' · 尚未同步线上计划，请先同步后再按线上状态筛选。'
        self.note_count_label.setText(
            f'当前显示 {len(self._ledger_rows)} 条商品笔记 · 已勾选 {len(self._selected_pairs)} 条{suffix}'
        )

    def _smart_sync_status(self):
        scope = self._current_sync_scope()
        synced_at = self._service().remote_plans_synced_at(scope=scope)
        status = 'fresh'
        label = '未同步'
        if synced_at:
            try:
                moment = beijing_time(synced_at)
                label = moment.strftime('%Y-%m-%d %H:%M')
                if not timedelta(0) <= datetime.now(BEIJING) - moment < timedelta(hours=24):
                    status = 'stale'
            except (TypeError, ValueError):
                label, status = '时间无效', 'stale'
        else:
            status = 'missing'
        if scope in self._last_sync_failed_scopes:
            status = 'failed'
        return scope, synced_at, status, label

    def _confirm_smart_sync_status(self, cache, *, executing=False):
        _, _, status, label = cache
        if status == 'fresh':
            return True
        reason = {
            'failed': f'上次同步线上计划失败。上次成功同步：{label}。',
            'missing': '当前尚未同步线上计划。',
            'stale': f'线上计划缓存已过旧或时间无效。上次成功同步：{label}。建议先同步，缓存时效为 24 小时。',
        }[status]
        dialog = QMessageBox(QMessageBox.Warning, '请确认线上计划同步状态', (
            f'{reason} 继续时，缓存中没有匹配计划的商品会视为新商品。'
            '如果缓存为空，所有商品都会按新商品处理，可能重复新建计划。'
        ), parent=self)
        sync_button = dialog.addButton('先去同步', QMessageBox.ActionRole)
        generate_button = dialog.addButton('仍按现有缓存执行' if executing else '仍按现有缓存生成',
                                           QMessageBox.AcceptRole)
        cancel_button = dialog.addButton('取消', QMessageBox.RejectRole)
        dialog.setDefaultButton(sync_button)
        dialog.setEscapeButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is sync_button:
            self.start_sync_remote_plans()
        return dialog.clickedButton() is generate_button

    def generate_checklist(self):
        if self.running:
            self.run_status.setText('当前有推广任务正在执行，请等待完成或先点击「停止后续」。')
            return
        action = self._run_action_mode()
        pkg = self._selected_run_package()
        if action != BATCH_ACTION_APPEND and not pkg:
            self.run_status.setText('请先在「计划包管理」中创建并保存至少一个计划包。')
            return
        only_unpromoted = self.only_unpromoted.isChecked()
        target_mode = self._current_target_delivery_mode()
        eligible_rows = self._service().ledger_entries(
            only_unpromoted=only_unpromoted,
            delivery_mode=target_mode,
        )
        eligible_pairs = {(row['product_id'], row['note_id']) for row in eligible_rows}
        if only_unpromoted:
            stale_pairs = self._selected_pairs - eligible_pairs
            if stale_pairs:
                self._selected_pairs.difference_update(stale_pairs)
                self._update_note_count()
        chosen = [row for row in eligible_rows if (row['product_id'], row['note_id']) in self._selected_pairs]
        if not chosen:
            self.run_status.setText('请先在上方勾选要推广的商品关联笔记。')
            return

        if action == BATCH_ACTION_APPEND:
            self._refresh_remote_plans_summary()
            target_mode = self._current_target_delivery_mode()
            result = build_append_preview(chosen, self._remote_plans, delivery_mode=target_mode)
            tasks = result['plans']
            warnings = result['warnings']
            self._preview_plans = tasks
            self._preview_mode = BATCH_ACTION_APPEND
            self._checklist_delivery_mode = target_mode
            self._checklist_package_id = pkg['id'] if pkg else None
            self._render_append_table()
            matched_count = sum(
                1 for t in tasks if t['match_status'] not in ('missing', 'manual_select') and t['note_count'] > 0
            )
            manual_count = sum(1 for t in tasks if t['match_status'] == 'manual_select')
            has_switchable_dup = any(t['match_status'] == 'multiple' and t['note_count'] == 0 for t in tasks)
            if matched_count and manual_count:
                summary = (
                    f'已生成 {matched_count} 条自动匹配任务，另有 {manual_count} 个新商品可从第3列下拉框手动选择未满 18 品的托管计划加入。'
                )
            elif matched_count:
                summary = f'已生成 {matched_count} 条待追加{target_mode}计划任务（共 {len(tasks)} 个商品）。核对后点击「开始追加并保存」即可自动跑完。'
            elif manual_count:
                summary = f'有 {manual_count} 个新商品未命中已有托管计划，请从第3列下拉框手动选择目标托管计划后再点击「开始追加并保存」。'
            elif has_switchable_dup:
                summary = '默认首选线上计划已包含所选笔记，可在下方下拉框切换到其他候选计划后执行。'
            elif tasks:
                summary = f'当前商品未匹配到线上{target_mode}计划，请先点击「同步乘风在投计划」或切回「新建推广计划」。'
            else:
                summary = '所选笔记已全部在线上计划中，无需重复追加。'
            if warnings:
                summary += ' ' + '；'.join(warnings)
            self.run_status.setText(summary)
            return

        if action == BATCH_ACTION_SMART:
            self._refresh_remote_plans_summary()
            cache = self._smart_sync_status()
            try:
                result = build_smart_plan_preview(
                    pkg['name'], pkg['config'], chosen, self._remote_plans,
                    plus_strategy=self.run_plus_strategy.currentData(),
                    plus_notes_per_plan=self.run_plus_notes_per_plan.value(),
                    plus_max_plans=self.run_plus_max_plans.value(),
                    managed_strategy=self.run_managed_strategy.currentData(),
                    managed_notes_per_plan=self.run_managed_notes_per_plan.value(),
                    managed_max_products=self.run_managed_max_products.value(),
                    managed_notes_per_product=self.run_managed_notes_per_product.value(),
                    existing_plus_plan_counts=self._service().published_plus_plan_counts() if target_mode == '托管plus' else None,
                    existing_r2_product_ids=self._service().published_r2_product_ids() if target_mode == R2_DELIVERY_MODE else None,
                )
            except ValueError as exc:
                self.run_status.setText(str(exc))
                return
            if (result['create_count'] or cache[2] in ('missing', 'failed')) and not self._confirm_smart_sync_status(cache):
                return
            self._smart_preview_cache = cache
            self._preview_plans = result['plans']
            self._preview_mode = action
            self._checklist_package_id = pkg['id']
            self._checklist_delivery_mode = target_mode
            self._render_smart_table(bid_editable=has_bid_input(pkg['config']), is_r2=is_r2_mode(pkg['config']))
            summary = f"已生成智能分流清单：追加 {result['append_count']} 条、新建 {result['create_count']} 条。"
            cache_hint = {'stale': '（缓存过旧）', 'failed': '（最近一次同步失败）'}.get(cache[2], '')
            summary += f'线上计划同步（北京时间）：{cache[3]}{cache_hint}。匹配同投放方式的可追加计划则追加，缓存无匹配则新建。'
            switchable = sum(
                plan.get('match_status') == 'multiple' and plan['note_count'] == 0 for plan in self._preview_plans
            )
            if switchable:
                summary += f'有 {switchable} 条追加项的首选计划已包含全部所选笔记，可在「目标计划」下拉框切换候选计划。'
            if result['append_count'] or result['create_count']:
                summary += '核对后点击「开始执行（先追加后新建）」即可连续跑完。'
            self.run_status.setText(' '.join([summary, *result['warnings']]))
            return
        warnings = []
        is_r2 = pkg['config']['delivery_mode'] == R2_DELIVERY_MODE
        try:
            if is_r2:
                self._refresh_remote_plans_summary()
                result = build_r2_plan_preview(
                    pkg['name'],
                    pkg['config'],
                    chosen,
                    existing_r2_product_ids=self._service().published_r2_product_ids(),
                    remote_r2_plans=[p for p in self._all_remote_plans if p.get('delivery_mode') == R2_DELIVERY_MODE],
                )
                plans = result['plans']
                warnings = result['warnings']
            elif pkg['config']['delivery_mode'] == '托管plus':
                result = build_plus_plan_preview(
                    pkg['name'],
                    pkg['config'],
                    chosen,
                    strategy=self.run_plus_strategy.currentData(),
                    notes_per_plan=self.run_plus_notes_per_plan.value(),
                    max_plans_per_product=self.run_plus_max_plans.value(),
                    existing_plus_plan_counts=self._service().published_plus_plan_counts(),
                )
                plans = result['plans']
                warnings = result['warnings']
            else:
                result = build_managed_plan_preview(
                    pkg['name'],
                    pkg['config'],
                    chosen,
                    strategy=self.run_managed_strategy.currentData(),
                    notes_per_plan=self.run_managed_notes_per_plan.value(),
                    max_products_per_plan=self.run_managed_max_products.value(),
                    max_notes_per_product=self.run_managed_notes_per_product.value(),
                )
                plans = result['plans']
                warnings = result['warnings']
        except ValueError as exc:
            self.run_status.setText(str(exc))
            return
        self._preview_plans = plans
        self._preview_mode = BATCH_ACTION_CREATE
        self._checklist_package_id = pkg['id']
        self._checklist_delivery_mode = pkg['config']['delivery_mode']
        self._render_plan_table(bid_editable=has_bid_input(pkg['config']), is_r2=is_r2)
        summary = f'已生成 {len(plans)} 条推广任务清单。核对勾选、出价和计划名称后，点击「开始搭建并发布」即可自动跑完。'
        if is_r2:
            summary = f'已生成 {len(plans)} 条全域推广任务清单。核对勾选与目标整体ROI后，点击「开始搭建并发布」即可自动跑完。'
        if warnings:
            summary += ' ' + '；'.join(warnings)
        self.run_status.setText(summary)

    def _render_plan_table(self, *, bid_editable=True, is_r2=False):
        self._render_checklist(
            R2_CREATE_PLAN_HEADERS if is_r2 else CREATE_PLAN_HEADERS,
            bid_editable=bid_editable,
            is_r2=is_r2,
        )

    def _render_append_table(self):
        self._render_checklist(APPEND_PLAN_HEADERS)

    def _render_smart_table(self, *, bid_editable, is_r2):
        self._render_checklist(SMART_PLAN_HEADERS, bid_editable=bid_editable, is_r2=is_r2)

    def _render_checklist(self, headers, *, bid_editable=True, is_r2=False):
        columns = self._plan_table_columns()
        with QSignalBlocker(self.plan_table):
            self._reset_plan_table(headers, len(self._preview_plans))
            for idx, task in enumerate(self._preview_plans):
                is_append = task.get('task_action', self._preview_mode) == BATCH_ACTION_APPEND
                can_run = not is_append or bool(task.get('remote_plan_id') and task['note_count'])
                chk = QTableWidgetItem('')
                chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
                             if can_run else Qt.ItemIsSelectable)
                chk.setCheckState(Qt.Checked if can_run else Qt.Unchecked)
                chk.setData(Qt.UserRole, idx)
                self.plan_table.setItem(idx, 0, chk)

                pos_item = QTableWidgetItem(str(task['position']))
                pos_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                self.plan_table.setItem(idx, 1, pos_item)
                if columns['action'] is not None:
                    action_item = QTableWidgetItem('追加计划' if is_append else '新建计划')
                    action_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    reason = ('该商品匹配到相同投放方式的可追加线上计划。' if is_append else
                              '当前缓存未找到该商品在相同投放方式下可追加的线上计划。')
                    action_item.setToolTip(f'线上计划同步：{self._smart_preview_cache[3]}\n{reason}')
                    self.plan_table.setItem(idx, columns['action'], action_item)
                if is_append:
                    self._render_append_target(idx, task, columns)
                else:
                    self._render_create_row(idx, task, columns, bid_editable=bid_editable, is_r2=is_r2)

    def _render_create_row(self, idx, plan, columns, *, bid_editable, is_r2):
        name_item = QTableWidgetItem(plan['plan_name'])
        if is_r2:
            name_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            name_item.setToolTip('全域推广网页无计划名称输入框，此处仅作本地展示辨识')
        else:
            name_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
        self.plan_table.setItem(idx, columns['target'], name_item)

        if bid_editable:
            bid_item = QTableWidgetItem(str(plan['bid']))
            bid_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
        else:
            bid_item = QTableWidgetItem('')
            bid_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            bid_item.setToolTip('放量投放无需设置出价')
        self.plan_table.setItem(idx, columns['bid'], bid_item)

        prod_summary = '；'.join(
            f"{item['product_name'] or item['product_id'][-6:]}({len(item['note_ids'])}篇)"
            for item in plan['items']
        )
        prod_item = QTableWidgetItem(f"{plan['product_count']}品：{prod_summary}")
        prod_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        prod_item.setToolTip('\n'.join(f"{it['product_id']} · {it['product_name']}" for it in plan['items']))
        self.plan_table.setItem(idx, columns['product'], prod_item)

        all_notes = [nid for item in plan['items'] for nid in item['note_ids']]
        note_item = QTableWidgetItem(f"{plan['note_count']}篇：" + ', '.join(all_notes[:2]) + ('…' if len(all_notes) > 2 else ''))
        note_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        note_item.setToolTip('\n'.join(all_notes))
        self.plan_table.setItem(idx, columns['notes'], note_item)

        state_item = QTableWidgetItem(PLAN_STATE_LABELS.get(plan.get('state', 'queued'), '待搭建'))
        state_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.plan_table.setItem(idx, columns['state'], state_item)

        msg_item = QTableWidgetItem(plan.get('message', ''))
        msg_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.plan_table.setItem(idx, columns['message'], msg_item)

    def _render_append_target(self, idx, task, columns):
        is_manual = task['match_status'] == 'manual_select'
        candidates = task.get('candidate_plans') or []
        if is_manual or len(candidates) > 1:
            combo = NoWheelComboBox()
            combo.setAccessibleName(f"第 {task['position']} 条任务的目标线上计划")
            if is_manual:
                combo.addItem('（未匹配，可手动选托管计划加入）', '')
            for cand in candidates:
                status_tag = f"·{cand['status']}" if cand.get('status') else ''
                prod_tag = (
                    f"·{cand.get('product_count', 1)}/{MANAGED_MAX_PRODUCTS}品"
                    if cand.get('delivery_mode') == '托管'
                    else ''
                )
                label = f"{cand['plan_name']} (ID:{cand['remote_plan_id']}{status_tag}{prod_tag}·{cand['note_count']}篇)"
                combo.addItem(label, cand['remote_plan_id'])
            sel_idx = combo.findData(task.get('remote_plan_id', ''))
            if sel_idx >= 0:
                combo.setCurrentIndex(sel_idx)
            combo.currentIndexChanged.connect(lambda _=0, r=idx, cb=combo: self._on_append_candidate_changed(r, cb))
            self.plan_table.setCellWidget(idx, columns['target'], combo)
            placeholder = QTableWidgetItem(task.get('plan_name', ''))
            placeholder.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.plan_table.setItem(idx, columns['target'], placeholder)
        else:
            mode_label = task.get('delivery_mode') or '托管plus'
            target_text = (
                f"{task['plan_name']} (ID:{task['remote_plan_id']})"
                if task.get('remote_plan_id')
                else f'（未找到线上{mode_label}计划）'
            )
            target_item = QTableWidgetItem(target_text)
            target_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.plan_table.setItem(idx, columns['target'], target_item)

        self._refresh_append_row_cells(idx, task)

    def _refresh_append_row_cells(self, idx, task):
        columns = self._plan_table_columns()
        is_missing = task['match_status'] == 'missing'
        unselected_manual = task['match_status'] == 'manual_select' and not task.get('remote_plan_id')
        status_text = (
            '未匹配'
            if is_missing
            else ('待手选' if unselected_manual else (task.get('remote_status') or '—'))
        )
        status_item = QTableWidgetItem(status_text)
        status_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.plan_table.setItem(idx, columns['bid'], status_item)

        item = task['items'][0]
        prod_label = item['product_name'] or item['product_id'][-6:]
        if is_missing:
            prod_text = f"{prod_label}（无在投计划）"
        elif unselected_manual:
            prod_text = f"{prod_label}（新加品·未选计划）"
        elif task.get('is_new_product'):
            prod_text = f"{prod_label}（新加品 → 已有 {task.get('existing_product_count', 0)}/{MANAGED_MAX_PRODUCTS}品）"
        elif task.get('delivery_mode') == '托管':
            prod_text = (
                f"{prod_label}（计划 {task.get('existing_product_count', 1)}/{MANAGED_MAX_PRODUCTS}品·"
                f"{task['existing_note_count']} 篇）"
            )
        else:
            prod_text = f"{prod_label}（已有 {task['existing_note_count']} 篇）"
        prod_item = QTableWidgetItem(prod_text)
        prod_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        prod_item.setToolTip(f"{item['product_id']} · {item['product_name']}")
        self.plan_table.setItem(idx, columns['product'], prod_item)

        notes = item['note_ids']
        note_text = (
            f"+{len(notes)}篇：" + ', '.join(notes[:2]) + ('…' if len(notes) > 2 else '')
            if notes
            else '0篇（均已在计划中）'
        )
        note_item = QTableWidgetItem(note_text)
        note_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        note_item.setToolTip('\n'.join(notes))
        self.plan_table.setItem(idx, columns['notes'], note_item)

        if is_missing:
            state_label = '未匹配'
        elif unselected_manual:
            state_label = '待选计划'
        elif task.get('state', 'queued') == 'queued':
            state_label = '待追加'
        else:
            state_label = PLAN_STATE_LABELS.get(task.get('state'), task.get('state'))
        state_item = QTableWidgetItem(state_label)
        state_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.plan_table.setItem(idx, columns['state'], state_item)

        if is_missing:
            default_msg = '请先同步在投计划或切回新建'
        elif unselected_manual:
            default_msg = f"请先从第{columns['target'] + 1}列下拉框选择目标托管计划"
        elif not notes:
            default_msg = '所选笔记已全部在该计划中'
        else:
            default_msg = task.get('message', '')
        msg_item = QTableWidgetItem(default_msg)
        msg_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.plan_table.setItem(idx, columns['message'], msg_item)

    def _on_append_candidate_changed(self, row_idx, combo):
        if self.running or not 0 <= row_idx < len(self._preview_plans):
            return
        target_col = self._plan_table_columns()['target']
        if self.plan_table.cellWidget(row_idx, target_col) is not combo:
            return
        task = self._preview_plans[row_idx]
        target_rid = combo.currentData() or ''
        requested = task.get('requested_note_ids') or task['items'][0]['note_ids']
        note_limit = max_notes_for_mode(task.get('delivery_mode'))
        if not target_rid:
            task['remote_plan_id'] = ''
            task['plan_name'] = ''
            task['remote_status'] = ''
            task['edit_url'] = ''
            task['existing_product_count'] = 0
            task['existing_product_ids'] = []
            task['existing_note_count'] = 0
            task['existing_note_ids'] = []
            task['skipped_existing_count'] = 0
            task['items'][0]['note_ids'] = list(requested[:note_limit])
            task['note_count'] = len(task['items'][0]['note_ids'])
            task['message'] = ''
            target_item = self.plan_table.item(row_idx, target_col)
            if target_item:
                target_item.setText('')
            chk = self.plan_table.item(row_idx, 0)
            if chk:
                chk.setFlags(Qt.ItemIsSelectable)
                chk.setCheckState(Qt.Unchecked)
            self._refresh_append_row_cells(row_idx, task)
            return

        cand = next((c for c in (task.get('candidate_plans') or []) if c['remote_plan_id'] == target_rid), None)
        if not cand:
            return
        existing_set = set(cand.get('note_ids') or ())
        all_fresh = [nid for nid in requested if nid not in existing_set]
        fresh_notes = all_fresh[:note_limit]
        task['remote_plan_id'] = cand['remote_plan_id']
        task['plan_name'] = cand['plan_name']
        task['remote_status'] = cand.get('status', '')
        task['edit_url'] = cand.get('edit_url', '')
        cand_pids = list(cand.get('product_ids') or ([cand['product_id']] if cand.get('product_id') else []))
        task['existing_product_count'] = cand.get('product_count', len(cand_pids))
        task['existing_product_ids'] = cand_pids
        task['existing_note_count'] = cand.get('note_count', len(existing_set))
        task['existing_note_ids'] = list(existing_set)
        task['skipped_existing_count'] = len(requested) - len(all_fresh)
        task['items'][0]['note_ids'] = fresh_notes
        task['note_count'] = len(fresh_notes)
        notes_msgs = []
        if len(all_fresh) > note_limit:
            notes_msgs.append(
                f'本次待加超过 {note_limit} 篇，已截断前 {note_limit} 篇（剩余 {len(all_fresh) - note_limit} 篇保留勾选）'
            )
        if task['existing_note_count'] + len(fresh_notes) > note_limit:
            notes_msgs.append(
                f'线上已有 {task["existing_note_count"]} 篇，本次再加 {len(fresh_notes)} 篇可能超单计划 {note_limit} 篇上限'
            )
        task['message'] = '；'.join(notes_msgs)
        if notes_msgs:
            self.run_status.setText(f'提示：{task["plan_name"]} — ' + '；'.join(notes_msgs))
        target_item = self.plan_table.item(row_idx, target_col)
        if target_item:
            target_item.setText(cand['plan_name'])
        chk = self.plan_table.item(row_idx, 0)
        if chk:
            can_run = len(fresh_notes) > 0
            chk.setFlags(
                (Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                if can_run
                else Qt.ItemIsSelectable
            )
            chk.setCheckState(Qt.Checked if can_run else Qt.Unchecked)
        self._refresh_append_row_cells(row_idx, task)

    def _set_all_plans_checked(self, checked):
        for row_idx in range(self.plan_table.rowCount()):
            item = self.plan_table.item(row_idx, 0)
            if item and bool(item.flags() & Qt.ItemIsUserCheckable):
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    # ------------------------------------------------------------------
    # Execution Engine (Sync / Create / Append)
    # ------------------------------------------------------------------
    def start_sync_remote_plans(self):
        if self.running:
            self.run_status.setText('当前有推广任务正在执行，请等待完成后再同步。')
            return
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            self.run_status.setText('离线模式禁止连接真实 Edge 同步线上计划。')
            return
        settings = self._edge_settings()
        if not settings.get('extension') or not edge.valid_binding(settings.get('binding')):
            self.run_status.setText('请先在「商品笔记 → 配置 Edge」中完成 Edge 扩展 ID 与绑定码设置。')
            return
        scope = self._current_sync_scope()
        try:
            job = edge.enqueue_ad_sync(settings, scope=scope)
        except (OSError, ValueError) as exc:
            self._last_sync_failed_scopes.add(scope)
            self._refresh_remote_plans_summary()
            self.run_status.setText(str(exc))
            return
        self._active_sync_job = job
        self._active_library = self.host.service
        self._set_running_ui(True)
        self.stop_btn.setText('取消同步')
        self.history_stop_btn.setEnabled(False)
        self.sync_info_label.setText('正在同步乘风在投计划…')
        self.run_status.setText(
            '正在 Edge 打开乘风全域推广管理同步全域推广计划…'
            if scope == SYNC_SCOPE_R2
            else '正在 Edge 打开乘风推广管理同步托管plus与托管计划…'
        )

    def _collect_checked_plans(self, *, single_only=False):
        checked = []
        mode = self._preview_mode
        columns = self._plan_table_columns()
        selected_row = self.plan_table.currentRow()
        for row_idx in range(self.plan_table.rowCount()):
            chk = self.plan_table.item(row_idx, 0)
            if not chk or chk.checkState() != Qt.Checked:
                continue
            base = self._preview_plans[row_idx]
            action = base.get('task_action', mode)
            plan = {'row_index': row_idx, 'items': base['items'], 'task_action': action}
            if action == BATCH_ACTION_APPEND:
                if not base.get('remote_plan_id') or not base.get('note_count'):
                    continue
                plan.update(
                    remote_plan_id=base['remote_plan_id'],
                    plan_name=base['plan_name'],
                    edit_url=base.get('edit_url', ''),
                    existing_product_ids=list(base.get('existing_product_ids') or ()),
                )
            else:
                plan.update(
                    plan_name=self.plan_table.item(row_idx, columns['target']).text().strip(),
                    bid=self.plan_table.item(row_idx, columns['bid']).text().strip(),
                )
            checked.append(plan)

        selected = None
        if single_only and checked:
            selected = next((plan for plan in checked if plan['row_index'] == selected_row), checked[0])
        if selected and selected['task_action'] == BATCH_ACTION_CREATE:
            return [selected]
        append = [plan for plan in checked if plan['task_action'] == BATCH_ACTION_APPEND]
        create = [plan for plan in checked if plan['task_action'] == BATCH_ACTION_CREATE]
        if selected:
            append = [plan for plan in append if plan['remote_plan_id'] == selected['remote_plan_id']]
            create = []
        if append:
            append = merge_append_tasks(
                append,
                delivery_mode=self._checklist_delivery_mode,
                remote_plans_by_id={p['remote_plan_id']: p for p in self._all_remote_plans},
            )
            for plan in append:
                plan['task_action'] = BATCH_ACTION_APPEND
        return append + create

    def start_execution(self, *, submit=True):
        if self.running:
            self.run_status.setText('已有推广任务正在执行中，请稍候。')
            return
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            self.run_status.setText('离线模式禁止连接真实 Edge 搭建推广计划。')
            return
        settings = self._edge_settings()
        if not settings.get('extension') or not edge.valid_binding(settings.get('binding')):
            self.run_status.setText('请先在「商品笔记 → 配置 Edge」中完成 Edge 扩展 ID 与绑定码设置。')
            return

        is_append = self._preview_mode == BATCH_ACTION_APPEND
        pkg = self._selected_run_package()
        if not is_append and not pkg:
            self.run_status.setText('请先选择计划包。')
            return

        try:
            chosen = self._collect_checked_plans(single_only=not submit)
        except ValueError as exc:
            self.run_status.setText(str(exc))
            return
        if not chosen:
            self.run_status.setText(
                '请在追加清单中至少勾选一条可追加的线上计划。'
                if is_append
                else '请在任务清单中至少勾选一条推广计划。'
            )
            return

        append_chosen = [item for item in chosen if item['task_action'] == BATCH_ACTION_APPEND]
        create_chosen = [item for item in chosen if item['task_action'] == BATCH_ACTION_CREATE]
        if create_chosen and self._preview_mode == BATCH_ACTION_SMART:
            cache = self._smart_sync_status()
            if cache[:2] != self._smart_preview_cache[:2]:
                self.run_status.setText('线上计划缓存已更新，请重新生成智能分流清单后再执行。')
                return
            if cache[2] != self._smart_preview_cache[2] and not self._confirm_smart_sync_status(cache, executing=True):
                return
        if create_chosen:
            is_r2 = pkg['config']['delivery_mode'] == R2_DELIVERY_MODE
            bid_label = '目标整体ROI' if is_r2 else '出价'
            low_bids = [
                f"{item['plan_name']}（{bid_label} {item['bid']}）"
                for item in create_chosen
                if is_low_bid(item.get('bid'))
            ]
            if low_bids:
                preview_lines = '\n'.join(low_bids[:5]) + ('\n…' if len(low_bids) > 5 else '')
                prompt = (
                    '以下计划的目标整体ROI低于 2.0，确认继续搭建？'
                    if is_r2
                    else '以下计划出价低于 2.0，请确认不是误填，是否继续搭建？'
                )
                answer = QMessageBox.question(
                    self,
                    '目标整体ROI偏低确认' if is_r2 else '低出价确认',
                    f'{prompt}\n\n{preview_lines}',
                )
                if answer != QMessageBox.Yes:
                    self.run_status.setText(f'已取消执行，请核对任务清单中的{bid_label}。')
                    return

        if pkg:
            pkg_args = (pkg['id'], pkg['name'], pkg['config'])
        else:
            default_config = default_r2_config if self._checklist_delivery_mode == R2_DELIVERY_MODE else default_standard_config
            pkg_args = (None, '已有计划加笔记', default_config())
        service = self._service()
        execution_mode = 'auto_publish' if submit else 'fill_only'
        try:
            if append_chosen and create_chosen:
                batches = service.create_smart_batches(
                    *pkg_args, append_chosen, create_chosen, execution_mode=execution_mode,
                )
            elif append_chosen:
                batches = [service.create_append_batch(*pkg_args, append_chosen, execution_mode=execution_mode)]
            else:
                batches = [service.create_batch(*pkg_args, create_chosen, execution_mode=execution_mode)]
        except (ValueError, sqlite3.Error) as exc:
            self.run_status.setText(str(exc))
            return

        self._active_batch_ids = [batch_id for batch_id, _ in batches]
        self._active_batch_id = self._active_batch_ids[0]
        plan_ids = [plan_id for _, ids in batches for plan_id in ids]
        self._active_library = self.host.service
        self._active_submit = bool(submit)
        self._active_from_history = False
        self._created_plans_published = False
        self._stop_requested = False
        self._active_queue = [
            {
                'plan_id': pid,
                'row_index': item.get('row_index'),
                'row_indices': list(
                    item.get('row_indices')
                    or ([item['row_index']] if item.get('row_index') is not None else [])
                ),
            }
            for pid, item in zip(plan_ids, chosen)
        ]
        self._set_running_ui(True)
        self._dispatch_next()

    def _set_running_ui(self, active):
        self.start_btn.setEnabled(not active)
        self.dry_run_btn.setEnabled(not active)
        self.generate_btn.setEnabled(not active)
        self.run_action_mode.setEnabled(not active)
        self.run_package.setEnabled(not active)
        self.sync_plans_btn.setEnabled(not active)
        self.stop_btn.setEnabled(active)
        if not active:
            self.stop_btn.setText('停止后续')
        self.retry_btn.setEnabled(not active)
        self.history_stop_btn.setEnabled(active)
        for row_idx in range(self.plan_table.rowCount()):
            for col in (2, 3):
                widget = self.plan_table.cellWidget(row_idx, col)
                if widget is not None:
                    widget.setEnabled(not active)

    def _update_row_status(self, row_ref, state, message):
        columns = self._plan_table_columns()
        indices = row_ref if isinstance(row_ref, (list, tuple)) else [row_ref]
        for row_index in indices:
            if row_index is None or not 0 <= row_index < self.plan_table.rowCount():
                continue
            self.plan_table.item(row_index, columns['state']).setText(PLAN_STATE_LABELS.get(state, state))
            self.plan_table.item(row_index, columns['message']).setText(message)

    def _cancel_active_batches(self):
        if self._active_batch_ids and self._active_library is self.host.service:
            service = self._service()
            for batch_id in self._active_batch_ids:
                service.cancel_batch(batch_id)

    def _dispatch_next(self):
        if self._stop_requested or not self._active_queue:
            was_stopped = self._stop_requested
            from_history = self._active_from_history
            if was_stopped and self._active_queue:
                self._cancel_active_batches()
                for pending in self._active_queue:
                    self._update_row_status(
                        pending.get('row_indices') or pending.get('row_index'),
                        'cancelled',
                        '已停止',
                    )
            self._active_queue = []
            self._active_batch_id = None
            self._active_batch_ids.clear()
            self._active_library = None
            self._active_action_type = BATCH_ACTION_CREATE
            self._active_plan_id = None
            self._active_job = None
            self._stop_requested = False
            self._active_from_history = False
            self._set_running_ui(False)
            self._refresh_remote_plans_summary()
            self._refresh_note_table()
            self._refresh_history()
            done_msg = (
                '已停止后续计划任务（当前计划已返回最终结果）。'
                if was_stopped
                else '本次推广任务清单已全部执行完毕。'
            )
            if self._created_plans_published:
                done_msg += ' 再次同步乘风计划后，刚发布的新计划即可用于匹配追加任务。'
            self._created_plans_published = False
            self.run_status.setText(done_msg)
            if from_history:
                self.history_status.setText(
                    '已停止后续失败项重跑（当前计划已返回最终结果）。'
                    if was_stopped
                    else '本批失败项重跑已全部完成。'
                )
            return

        entry = self._active_queue[0]
        entry_rows = entry.get('row_indices') or entry.get('row_index')
        plan = self._service().get_plan(entry['plan_id'])
        if not plan:
            self._active_queue.pop(0)
            self._dispatch_next()
            return
        batches = self._service().library.query(
            'SELECT package_snapshot, action_type FROM qianfan_ad_batches WHERE id=?',
            (plan['batch_id'],),
        )
        config = json.loads(batches[0]['package_snapshot']) if batches else default_standard_config()
        action_type = (batches[0].get('action_type') if batches else None) or BATCH_ACTION_CREATE
        self._active_action_type = action_type
        try:
            self._service().mark_plan_running(plan['id'])
            if action_type == BATCH_ACTION_APPEND:
                job = edge.enqueue_ad_append(
                    {
                        'plan_id': plan['id'],
                        'remote_plan_id': plan.get('remote_plan_id', ''),
                        'plan_name': plan['plan_name'],
                        'delivery_mode': config.get('delivery_mode', '托管plus'),
                        'edit_url': (plan.get('evidence') or {}).get('edit_url', ''),
                        'items': plan['items'],
                        'pin_comment_component': bool(config.get('pin_comment_component')),
                        'submit': self._active_submit,
                    },
                    self._edge_settings(),
                )
            else:
                job = edge.enqueue_ad_plan(
                    {
                        'plan_id': plan['id'],
                        'plan_name': plan['plan_name'],
                        'bid': plan['bid'],
                        'config': config,
                        'items': plan['items'],
                        'submit': self._active_submit,
                    },
                    self._edge_settings(),
                )
        except (OSError, ValueError) as exc:
            edit_url = (plan.get('evidence') or {}).get('edit_url', '')
            fail_evidence = {'edit_url': edit_url} if edit_url else None
            self._service().record_plan_result(plan['id'], 'failed', message=str(exc), evidence=fail_evidence)
            self._update_row_status(entry_rows, 'failed', str(exc))
            self._active_queue.pop(0)
            self._dispatch_next()
            return

        self._active_plan_id = plan['id']
        self._active_job = job
        verb = '追加笔记' if action_type == BATCH_ACTION_APPEND else '搭建'
        self._update_row_status(entry_rows, 'running', f'正在 Edge {verb}…')
        progress_msg = f"正在 Edge {verb}第 {plan['position']} 条计划：{plan['plan_name']}…"
        self.run_status.setText(progress_msg)
        if self._active_from_history:
            self.history_status.setText(progress_msg)

    def poll(self):
        if self._active_sync_job:
            if self._active_library is not self.host.service:
                self.shutdown()
                self._set_running_ui(False)
                return
            job = self._active_sync_job
            scope = job.get('scope') or SYNC_SCOPE_STANDARD
            result_file = edge.ad_result_path(edge.mailbox(), job['id'])
            if not result_file.exists() and datetime.now(BEIJING) < datetime.fromisoformat(job['expires']):
                return
            try:
                if result_file.exists():
                    result = json.loads(result_file.read_text(encoding='utf-8'))
                else:
                    result = {'state': 'failed', 'reason': '等待 Edge 同步线上计划超时，请检查 Edge 登录状态后重试。'}
                if not isinstance(result, dict):
                    raise ValueError('同步结果格式无效。')
                if result.get('state') == 'synced':
                    saved = self._service().save_remote_plans(result.get('plans') or [], scope=scope)
                    self._last_sync_failed_scopes.discard(scope)
                    self._refresh_remote_plans_summary()
                    self._refresh_note_table()
                    base_msg = result.get('reason') or f'已同步 {saved} 条线上计划。'
                    if (
                        self._preview_plans
                        and self._preview_mode in (BATCH_ACTION_APPEND, BATCH_ACTION_SMART)
                        and scope == self._current_sync_scope()
                    ):
                        self._preview_plans = []
                        self._checklist_package_id = None
                        with QSignalBlocker(self.plan_table):
                            self._reset_plan_table(self._checklist_headers(self._preview_mode, self._checklist_delivery_mode))
                        base_msg += f' 线上计划已更新，请重新点击「{self.generate_btn.text()}」。'
                    self.run_status.setText(base_msg)
                else:
                    self._last_sync_failed_scopes.add(scope)
                    self._refresh_remote_plans_summary()
                    self.run_status.setText(result.get('reason') or '同步乘风在投计划失败。')
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                self._last_sync_failed_scopes.add(scope)
                self._refresh_remote_plans_summary()
                self.run_status.setText(f'同步线上计划出错：{exc}')
            finally:
                edge.release_ad_plan(job)
                result_file.unlink(missing_ok=True)
                self._active_sync_job = None
                self._active_library = None
                self._set_running_ui(False)
            return

        if not self._active_job:
            return
        if self._active_library is not self.host.service:
            self.shutdown()
            self._set_running_ui(False)
            return
        job = self._active_job
        result_file = edge.ad_result_path(edge.mailbox(), job['id'])
        if not result_file.exists() and datetime.now(BEIJING) < datetime.fromisoformat(job['expires']):
            return
        entry = self._active_queue.pop(0) if self._active_queue else {'plan_id': self._active_plan_id, 'row_index': None}
        entry_rows = entry.get('row_indices') or entry.get('row_index')
        published_recorded = False
        try:
            if result_file.exists():
                result = json.loads(result_file.read_text(encoding='utf-8'))
            else:
                result = {
                    'state': 'uncertain',
                    'reason': '等待 Edge 扩展返回结果超时，计划可能已在网页中提交，请在千帆推广管理核实后再决定是否重跑。',
                }
            state = result.get('state') if result.get('state') in PLAN_STATE_LABELS else 'failed'
            message = result.get('reason') or PLAN_STATE_LABELS.get(state, state)
            evidence_payload = result.get('evidence') or result
            if isinstance(evidence_payload, dict) and job.get('edit_url') and not evidence_payload.get('edit_url'):
                evidence_payload = {**evidence_payload, 'edit_url': job['edit_url']}
            self._service().record_plan_result(
                entry['plan_id'],
                state,
                message=message,
                evidence=evidence_payload,
            )
            if state == 'published':
                published_recorded = True
                if self._active_action_type == BATCH_ACTION_CREATE:
                    self._created_plans_published = True
                published_plan = self._service().get_plan(entry['plan_id'])
                if published_plan:
                    missing_pairs = extract_missing_note_pairs(evidence_payload)
                    appended_notes = []
                    appended_items = []
                    for item in published_plan['items']:
                        pid = item['product_id']
                        kept_notes = []
                        for note_id in item['note_ids']:
                            if (pid, note_id) in missing_pairs:
                                continue
                            self._selected_pairs.discard((pid, note_id))
                            appended_notes.append(note_id)
                            kept_notes.append(note_id)
                        if kept_notes:
                            appended_items.append({'product_id': pid, 'note_ids': kept_notes})
                    if published_plan.get('remote_plan_id') and appended_notes:
                        self._service().mark_remote_plan_notes_appended(
                            published_plan['remote_plan_id'],
                            appended_notes,
                            items=appended_items,
                        )
                        self._refresh_remote_plans_summary()
                    self._refresh_note_table()
            self._update_row_status(entry_rows, state, message)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            if published_recorded:
                self._update_row_status(entry_rows, 'published', f'已发布，本地显示或缓存刷新失败：{exc}')
            else:
                state = 'uncertain' if job.get('submit') else 'failed'
                message = f'回执处理失败，请核对线上结果：{exc}'
                fail_evidence = {'edit_url': job['edit_url']} if job.get('edit_url') else None
                self._service().record_plan_result(entry['plan_id'], state, message=message, evidence=fail_evidence)
                self._update_row_status(entry_rows, state, message)
        finally:
            edge.release_ad_plan(job)
            result_file.unlink(missing_ok=True)
            self._active_job = None
            self._active_plan_id = None
        self._dispatch_next()

    def stop_running(self):
        if self._active_sync_job:
            sync_job = self._active_sync_job
            edge.release_ad_plan(sync_job)
            edge.ad_result_path(edge.mailbox(), sync_job['id']).unlink(missing_ok=True)
            self._active_sync_job = None
            self._active_library = None
            self._stop_requested = False
            self._set_running_ui(False)
            self._refresh_remote_plans_summary()
            self.run_status.setText('已取消同步线上计划。')
            return
        self._stop_requested = True
        self.stop_btn.setEnabled(False)
        self.history_stop_btn.setEnabled(False)
        if self._active_job:
            pending_rest = self._active_queue[1:]
            self._active_queue = self._active_queue[:1]
            if pending_rest:
                self._cancel_active_batches()
            for pending in pending_rest:
                self._update_row_status(
                    pending.get('row_indices') or pending.get('row_index'),
                    'cancelled',
                    '已停止',
                )
            wait_msg = '已停止后续待执行计划，正在等待当前这条计划在 Edge 中返回结果…'
            self.run_status.setText(wait_msg)
            if self._active_from_history:
                self.history_status.setText(wait_msg)
            return
        self._dispatch_next()

    def shutdown(self):
        self.timer.stop()
        self._cancel_active_batches()
        if self._active_job:
            edge.release_ad_plan(self._active_job)
            self._active_job = None
        if self._active_sync_job:
            edge.release_ad_plan(self._active_sync_job)
            self._active_sync_job = None
        self._active_batch_id = None
        self._active_batch_ids.clear()
        self._active_library = None
        self._active_action_type = BATCH_ACTION_CREATE
        self._active_queue = []
        self._active_plan_id = None
        self._active_from_history = False
        self._created_plans_published = False
        self._stop_requested = False

    # ------------------------------------------------------------------
    # History Tab
    # ------------------------------------------------------------------
    def _refresh_history(self):
        prev_row = self.batch_table.currentRow()
        prev_batch_id = (
            self._history_batches[prev_row]['id']
            if hasattr(self, '_history_batches') and 0 <= prev_row < len(self._history_batches)
            else None
        )
        batches = self._service().list_batches(limit=40)
        self._history_batches = batches
        with QSignalBlocker(self.batch_table):
            self.batch_table.setRowCount(len(batches))
            for idx, batch in enumerate(batches):
                is_append_batch = batch.get('action_type') == BATCH_ACTION_APPEND
                if is_append_batch:
                    mode_label = '追加-自动保存' if batch['execution_mode'] == 'auto_publish' else '追加-预填核对'
                else:
                    mode_label = '新建-自动发布' if batch['execution_mode'] == 'auto_publish' else '新建-预填核对'
                values = (
                    batch['created'][:19].replace('T', ' '),
                    batch['package_name'],
                    mode_label,
                    str(batch['total_count']),
                    str(batch['published_count']),
                    str(batch['filled_count']),
                    str(batch['failed_count']),
                    BATCH_STATE_LABELS.get(batch['state'], batch['state']),
                )
                for col, text in enumerate(values):
                    self.batch_table.setItem(idx, col, QTableWidgetItem(text))
        if batches:
            target_row = next((i for i, b in enumerate(batches) if b['id'] == prev_batch_id), 0)
            self.batch_table.selectRow(target_row)
            self._show_batch_detail(target_row)
        else:
            self.batch_detail_table.setRowCount(0)

    def _show_batch_detail(self, row):
        if not hasattr(self, '_history_batches') or not 0 <= row < len(self._history_batches):
            self.batch_detail_table.setRowCount(0)
            return
        batch = self._history_batches[row]
        plans = self._service().batch_plans(batch['id'])
        self.batch_detail_table.setRowCount(len(plans))
        for idx, plan in enumerate(plans):
            products = '；'.join(
                f"{item['product_name'] or item['product_id'][-6:]}({len(item['note_ids'])}篇)"
                for item in plan['items']
            )
            note_count = sum(len(item['note_ids']) for item in plan['items'])
            rid = str(plan.get('remote_plan_id') or '').strip()
            display_name = (
                f"{plan['plan_name']} (ID:{rid})"
                if rid and rid not in plan['plan_name']
                else plan['plan_name']
            )
            values = (
                str(plan['position']),
                display_name,
                plan['bid'],
                products,
                str(note_count),
                PLAN_STATE_LABELS.get(plan['state'], plan['state']),
                plan['message'],
            )
            for col, text in enumerate(values):
                self.batch_detail_table.setItem(idx, col, QTableWidgetItem(text))

    def retry_failed_in_selected_batch(self):
        if self.running:
            self.history_status.setText('当前已有批次正在执行，请稍后再试。')
            return
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            self.history_status.setText('离线模式禁止连接真实 Edge。')
            return
        row = self.batch_table.currentRow()
        if not hasattr(self, '_history_batches') or not 0 <= row < len(self._history_batches):
            self.history_status.setText('请先选择一个历史批次。')
            return
        batch = self._history_batches[row]
        plans = [p for p in self._service().batch_plans(batch['id']) if p['state'] in ('failed', 'cancelled')]
        if not plans:
            self.history_status.setText('该批次没有失败或已停止的计划需要重跑。')
            return
        settings = self._edge_settings()
        if not settings.get('extension') or not edge.valid_binding(settings.get('binding')):
            self.history_status.setText('请先在「商品笔记」配置 Edge 扩展绑定。')
            return
        for plan in plans:
            self._service().reset_plan_for_retry(plan['id'])
        self._active_batch_id = batch['id']
        self._active_batch_ids = [batch['id']]
        self._active_library = self.host.service
        self._active_submit = batch['execution_mode'] == 'auto_publish'
        self._active_from_history = True
        self._created_plans_published = False
        self._stop_requested = False
        self._active_queue = [{'plan_id': p['id'], 'row_index': None} for p in plans]
        self._set_running_ui(True)
        self.history_status.setText(f'已开始重跑 {len(plans)} 条失败计划…')
        self._dispatch_next()
