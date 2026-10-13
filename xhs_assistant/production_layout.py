"""Layout for the real production workspace; business controllers remain shared."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QPushButton, QSplitter, QScrollArea, QDialog, QSizePolicy, QFrame, QMenu, QStackedWidget, QCheckBox)


def build_workspace(ui):
    from .library_ui import Gallery, button
    from .production_ui import ImagePreview
    from .status_hint import StatusHint
    from .task_table import TaskTable
    from .image_processing_ui import ProcessingPanel
    from .copy_ui import CopyWorkbench
    from .browser_fill_ui import BrowserPanel

    layout = QVBoxLayout(ui); layout.setContentsMargins(12,12,12,12); layout.setSpacing(12)
    top = QHBoxLayout(); layout.addLayout(top)
    from . import manual_notes
    top.addWidget(QLabel('手动笔记 · 发布不挂商品' if manual_notes.ENABLED else '商品'))
    from .product_widgets import ProductComboBox
    ui.products = ProductComboBox(); ui.products.setMinimumWidth(260); ui.products.setMaximumWidth(520)
    ui.products.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed); top.addWidget(ui.products,1)
    if manual_notes.ENABLED: ui.products.hide()
    button('历史发布数',ui.baseline,top); ui.new_note_button=button('新建笔记',ui.new_plan,top); top.addStretch()
    ui.review_button = QPushButton(ui); ui.review_button.hide()
    ui.summary = QLabel(); ui.summary.setWordWrap(True); layout.addWidget(ui.summary)

    ui.workspace = QSplitter(Qt.Horizontal); ui.workspace.setChildrenCollapsible(False)
    ui.task_pane = QFrame(); ui.task_pane.setObjectName('workspaceCard')
    ui.task_pane.setMinimumWidth(260); ui.task_pane.setMaximumWidth(340)
    tasks = QVBoxLayout(ui.task_pane); tasks.setContentsMargins(12,12,12,12);tasks.setSpacing(8)
    heading = QLabel('任务清单');heading.setObjectName('sectionHeading');tasks.addWidget(heading)
    ui.task_filter = QComboBox();ui.task_filter.setAccessibleName('任务状态筛选')
    for label,value in [('制作中','制作中'),('待发布','待发布'),('已发布','已发布'),('待核实','待核实'),('全部','all')]:ui.task_filter.addItem(label,value)
    tasks.addWidget(ui.task_filter)
    ui.queue_only = QCheckBox('仅看本次清单'); tasks.addWidget(ui.queue_only)
    ui.queue_only.setToolTip('与上方状态筛选同时生效；选择“全部”可查看本次清单中的所有笔记。')
    ui.queue_only.toggled.connect(ui.filter_product)
    checks=QHBoxLayout();tasks.addLayout(checks)
    ui.check_all=button('全选',lambda:ui.check_tasks(True),checks)
    ui.uncheck_all=button('清空勾选',lambda:ui.check_tasks(False),checks)
    ui.delete_checked_button=button('删除勾选任务',ui.delete_checked_tasks,checks)
    checks.addStretch()
    ui.tasks=TaskTable(compact=True);ui.tasks.setMinimumHeight(120);tasks.addWidget(ui.tasks,1)
    ui.empty_tasks=QLabel('暂无任务\n请先选择商品，再点击“新建笔记”。');ui.empty_tasks.setWordWrap(True);tasks.addWidget(ui.empty_tasks)
    queue=QHBoxLayout();tasks.addLayout(queue)
    button('加入本次清单',ui.add_to_queue,queue);button('移出清单',ui.remove_from_queue,queue);queue.addStretch()
    ui.queue_hint=StatusHint();ui.queue_hint.setWordWrap(True);tasks.addWidget(ui.queue_hint)
    ui.workspace.addWidget(ui.task_pane)

    ui.editor_pane=QWidget();editor_layout=QVBoxLayout(ui.editor_pane)
    editor_layout.setContentsMargins(0,0,0,0);editor_layout.setSpacing(10)
    ui.editor_header=QFrame();ui.editor_header.setObjectName('workspaceCard')
    header=QHBoxLayout(ui.editor_header);header.setContentsMargins(16,10,16,10)
    heading=QLabel('笔记编辑');heading.setObjectName('sectionHeading');header.addWidget(heading);header.addStretch()
    scope=QLabel('仅当前笔记');scope.setObjectName('muted');header.addWidget(scope)
    ui.resample_button=QPushButton('重新随机');ui.resample_button.setEnabled(False)
    ui.resample_button.setToolTip('预览并采用当前笔记的随机候选，不影响左侧勾选的其他任务')
    ui.resample_button.setStyleSheet('QPushButton { background: #edf2ff; color: #315fd4; border: 1px solid #c5d3f4; padding: 7px 16px; border-radius: 6px; } QPushButton:hover { background: #dfe8ff; } QPushButton:disabled { color: #8491a8; background: #f2f4f7; border-color: #dce3ed; }')
    resample_menu=QMenu(ui.resample_button)
    from .material_sampling import LABELS
    for kind,label in LABELS.items():
        resample_menu.addAction(label,lambda checked=False,k=kind:ui.resample(k))
    ui.resample_button.setMenu(resample_menu);header.addWidget(ui.resample_button)
    editor_layout.addWidget(ui.editor_header)
    from .skill_jobs_ui import SkillWorkspace
    ui.workspaces=QStackedWidget()
    ui.workspace_switch=QComboBox();ui.workspace_switch.addItems(['文案','图片制作','去暗水印','成稿确认']);ui.workspace_switch.hide()
    # Navigation is provided by the horizontal production steps.
    ui.editor_scroll=QScrollArea();ui.editor_scroll.setWidgetResizable(True)
    ui.editor_scroll.setFrameShape(QFrame.NoFrame);ui.editor_scroll.setMinimumWidth(480)
    ui.editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    ui.upper=QSplitter(Qt.Horizontal);ui.upper.setChildrenCollapsible(False)
    ui.editor_scroll.setWidget(ui.upper);ui.workspaces.addWidget(ui.editor_scroll)
    ui.skill_workspace=SkillWorkspace(ui);ui.workspaces.addWidget(ui.skill_workspace)
    editor_layout.addWidget(ui.workspaces,1);ui.workspace.addWidget(ui.editor_pane)
    ui.workspace.setStretchFactor(0,0);ui.workspace.setStretchFactor(1,1);ui.workspace.setSizes([300,1500])
    pane=QFrame();pane.setObjectName('workspaceCard');ui.image_pane=pane
    rv=QVBoxLayout(pane);rv.setContentsMargins(16,16,16,16);rv.setSpacing(10)
    image_heading=QLabel('图片');image_heading.setObjectName('sectionHeading');rv.addWidget(image_heading)
    ui.info=QLabel('选择任务继续制作。');ui.info.setTextFormat(Qt.PlainText);ui.info.setWordWrap(True)
    ui.info.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);rv.addWidget(ui.info)
    ui.large_preview=ImagePreview();ui.large_preview.setMinimumHeight(180);rv.addWidget(ui.large_preview,1)
    ui.image_order_tools=QWidget();edits=QHBoxLayout(ui.image_order_tools);edits.setContentsMargins(0,0,0,0);edits.setSpacing(12);rv.addWidget(ui.image_order_tools)
    edits.addWidget(QLabel('图片顺序'));edits.addStretch()
    button('前移',lambda:ui.move(-1),edits);button('后移',lambda:ui.move(1),edits)
    button('设为首图',lambda:ui.move(first=True),edits)
    ui.gallery=Gallery();ui.gallery.setIconSize(QSize(64,64));ui.gallery.setSpacing(4)
    ui.gallery.setGridSize(QSize(120,104));ui.gallery.setWordWrap(False)
    ui.gallery.setTextElideMode(Qt.ElideRight)
    ui.gallery.setMinimumHeight(116);ui.gallery.setMaximumHeight(116);ui.gallery.setWrapping(False);rv.addWidget(ui.gallery)
    rv.addSpacing(6)
    divider=QFrame();divider.setFrameShape(QFrame.HLine);divider.setStyleSheet('color: #dce3ed;');rv.addWidget(divider)
    ui.image_file_tools=QWidget();actions=QHBoxLayout(ui.image_file_tools);actions.setContentsMargins(0,0,0,0);actions.setSpacing(12);rv.addWidget(ui.image_file_tools)
    file_label=QLabel('图片文件');file_label.setMinimumWidth(56);actions.addWidget(file_label)
    button('导入成品',ui.import_images,actions);button('替换单张',ui.replace_one,actions)
    more=QPushButton('更多操作');menu=QMenu(more)
    menu.addAction('移除当前图片',ui.remove)
    menu.addAction('恢复移除图片',lambda:ui.restore_dialog.exec())
    menu.addAction('图片版本与处理历史',lambda:ui.version_dialog.exec())
    more.setMenu(menu);actions.addWidget(more);actions.addStretch()
    ui.version_dialog=QDialog(ui);ui.version_dialog.setWindowTitle('图片版本与恢复');ui.version_dialog.resize(650,240)
    vv=QVBoxLayout(ui.version_dialog);version_row=QHBoxLayout();vv.addLayout(version_row)
    ui.versions=QComboBox();version_row.addWidget(ui.versions,1)
    button('预览版本',ui.preview_version,version_row);button('设为当前图片',ui.adopt,version_row)
    button('关闭',ui.version_dialog.reject,vv)
    ui.restore_dialog=QDialog(ui);ui.restore_dialog.setWindowTitle('恢复移除的图片')
    restore_layout=QVBoxLayout(ui.restore_dialog);removed_row=QHBoxLayout();restore_layout.addLayout(removed_row)
    ui.removed=QComboBox();removed_row.addWidget(ui.removed,1)
    button('预览移除图',ui.preview_removed,removed_row);button('恢复图片',ui.restore_slot,removed_row)
    ui.saved=StatusHint();ui.saved.setWordWrap(True)
    ui.processing=ProcessingPanel(ui)
    rv.addSpacing(4)
    ui.single_processing=QWidget();single=QHBoxLayout(ui.single_processing);single.setContentsMargins(0,0,0,0);single.setSpacing(12);rv.addWidget(ui.single_processing)
    processing_label=QLabel('图片处理');processing_label.setMinimumWidth(56);single.addWidget(processing_label)
    single.addWidget(ui.processing.retry)
    button('版本与处理历史',lambda:ui.version_dialog.exec(),single);single.addStretch()
    rv.addWidget(ui.processing)
    rv.addWidget(ui.saved)
    ui.image_scroll=QScrollArea();ui.image_scroll.setWidgetResizable(True);ui.image_scroll.setFrameShape(QFrame.NoFrame)
    ui.image_scroll.setMinimumWidth(400);ui.image_scroll.setWidget(pane);ui.upper.addWidget(ui.image_scroll)
    ui.copy=CopyWorkbench(ui,ui.host.service,None,[],None,embedded=True)
    ui.copy.setObjectName('copyCard');ui.copy.setMinimumWidth(460);ui.upper.addWidget(ui.copy)
    ui.upper.setSizes([520,760])
    ui.browser=BrowserPanel(ui);ui.browser.hide()  # Controller kept; no account controls in content editing.

    ui.processing.start.hide()  # Production proceeds one note at a time.
    # The publication shortcut lives on the confirmation page.
    layout.addWidget(ui.processing.progress);layout.addWidget(ui.processing.progress_bar)
    layout.addWidget(ui.workspace,1)
    ui.loading_cover=QWidget(ui);ui.loading_cover.setFocusPolicy(Qt.StrongFocus)
    ui.loading_cover.setStyleSheet('background: transparent;');ui.loading_cover.hide()
    ui.upper.installEventFilter(ui);ui.editor_scroll.viewport().installEventFilter(ui)
    ui.workspace.splitterMoved.connect(lambda *_:ui.adapt_workspace())
    ui.products.currentIndexChanged.connect(ui.filter_product)
    ui.task_filter.currentIndexChanged.connect(ui.filter_product)
    ui.tasks.itemChanged.connect(lambda _:ui.processing.update_checked())
    ui.processing.update_checked()
    ui.tasks.currentRowChanged.connect(ui.show_task);ui.gallery.currentRowChanged.connect(ui.show_versions)
    from .content_workspace import ContentWorkspace
    ui.content_flow=ContentWorkspace(ui,layout,editor_layout,header)

class ProductionPlanWidget(QDialog):
    """Modal note creation using the original preview/save service."""
    def __init__(self, production):
        from PySide6.QtWidgets import QFormLayout, QSpinBox
        from .library_ui import button
        super().__init__(production.host); self.ui=production;self.product_id=None;self.loading_preferences=False
        self.setWindowTitle('新建笔记');self.resize(740,440)
        outer=QVBoxLayout(self);outer.setContentsMargins(20,20,20,20);outer.setSpacing(16)
        card=QFrame();card.setObjectName('workspaceCard');card.setMaximumWidth(820)
        box=QVBoxLayout(card);box.setContentsMargins(24,24,24,24);box.setSpacing(16)
        title=QLabel('新建笔记');title.setObjectName('sectionHeading');box.addWidget(title)
        form=QFormLayout();form.setSpacing(16);box.addLayout(form)
        self.mode=QComboBox();self.mode.addItem('铺品：设置累计发布目标','spread');self.mode.addItem('怼款：本轮追加制作','boost')
        form.addRow('制作方式',self.mode)
        self.target=QSpinBox();self.target.setRange(1,1000000);self.target.setValue(5);form.addRow('累计发布目标',self.target)
        self.quantity=QSpinBox();self.quantity.setRange(1,1000000);form.addRow('本次制作篇数',self.quantity)
        self.material_mode=QComboBox();self.material_mode.addItem('同篇参考','same');self.material_mode.addItem('独立混合','mixed');form.addRow('初始取材方式',self.material_mode)
        from .topic_ui import TopicRange
        self.topic_quantity=TopicRange();form.addRow('每篇话题数量',self.topic_quantity)
        self.material_hint=QLabel('同篇参考：标题、正文和整组图片来自同一篇。独立混合：三者分别取自不同笔记。每篇分别在所填范围内随机决定话题数量，再从话题库抽取；不同篇可能抽到相同数量。');self.material_hint.setWordWrap(True);box.addWidget(self.material_hint)
        self.message=QLabel();self.message.setWordWrap(True);box.addWidget(self.message)
        actions=QHBoxLayout();box.addLayout(actions)
        self.preview_button=button('创建 1 篇笔记',self.preview,actions)
        button('修改历史发布数',self.baseline,actions);actions.addStretch()
        self.preference_status=QLabel('设置自动保存，同一赛道的商品共用。');self.preference_status.setWordWrap(True);box.addWidget(self.preference_status)
        self.result=QLabel('创建后直接进入任务编排，逐篇编辑或重新取材。');self.result.setWordWrap(True);box.addWidget(self.result)
        outer.addWidget(card)
        self.resize(740,self.sizeHint().height())
        self.quantity.valueChanged.connect(lambda n:self.preview_button.setText(f'创建 {n} 篇笔记'))
        self.mode.currentIndexChanged.connect(self.suggestion);self.target.valueChanged.connect(self.suggestion)
        for control in (self.mode,self.material_mode):control.currentIndexChanged.connect(self.save_settings)
        for control in (self.target,self.quantity):control.valueChanged.connect(self.save_settings)
        self.topic_quantity.valueChanged.connect(self.save_settings)

    def sync(self):
        product=self.ui.products.currentData()
        if not product:return
        self.product_id=product
        from .topics import Topics
        prefs=self.ui.service.creation_preferences(self.ui.host.current_track())
        self.loading_preferences=True
        try:
            self.mode.setCurrentIndex(self.mode.findData(prefs.get('mode','spread')))
            self.target.setValue(prefs.get('target',5));self.quantity.setValue(prefs.get('quantity',1))
            self.material_mode.setCurrentIndex(self.material_mode.findData(prefs.get('material_mode','same')))
            self.topic_quantity.setValue(prefs.get('topic_quantity',Topics(self.ui.host.service).quantity_range(self.ui.host.current_track())))
        finally:self.loading_preferences=False
        self.suggestion();self.save_settings()
        if not self.ui.service.references(self.ui.host.current_track()):self.result.setText('没有参考笔记：同篇参考将创建空白草稿；独立混合需补充参考。')

    def save_settings(self,*_):
        if self.loading_preferences or not self.product_id or self.product_id!=self.ui.products.currentData():return True
        try:
            self.ui.service.save_creation_preferences(self.ui.host.current_track(),
                dict(mode=self.mode.currentData(),target=self.target.value(),quantity=self.quantity.value(),
                     material_mode=self.material_mode.currentData(),topic_quantity=self.topic_quantity.value()))
        except Exception as exc:
            self.preference_status.setText('设置未保存：'+str(exc));return False
        self.preference_status.setText('设置已自动保存，同一赛道的商品共用。');return True

    def showEvent(self,event):
        self.sync();super().showEvent(event)

    def reject(self):
        if self.ui.host.future is None and self.save_settings():super().reject()

    def closeEvent(self,event):
        if self.ui.host.future is not None or not self.save_settings():event.ignore()
        else:super().closeEvent(event)

    def suggestion(self,*_):
        stats=self.ui.stats.get(self.product_id)
        self.preview_button.setEnabled(bool(stats))
        spread=self.mode.currentData()=='spread';self.target.setEnabled(spread)
        if not stats:self.message.setText('当前赛道暂无商品，请先到商品库添加。');return
        if not spread:self.message.setText('按本轮追加数制作，不受当天发布容量限制。');return
        if stats['published'] is None:
            self.message.setText(f"历史已发布数未知；已有制作中 {stats['making']} 篇。请手动指定本次制作数。");return
        gap=max(0,self.target.value()-stats['published']);existing=stats['making']+stats.get('pending',0)+stats['available']
        self.message.setText(f'距离发布目标差 {gap} 篇；扣除制作中、待审核及可用成稿共 {existing} 篇，建议再制作 {max(0,gap-existing)} 篇。可手动调整。')

    def preview(self):
        host=self.ui.host;track=host.current_track();key=self.product_id
        if not key or host.future is not None:return
        mode,target,quantity=self.mode.currentData(),self.target.value(),self.quantity.value()
        self.setEnabled(False)
        material_mode=self.material_mode.currentData();number=self.topic_quantity.value()
        from .material_sampling import MaterialSampling
        def ready(value):
            self.setEnabled(True)
            self.result.setText(f"已创建 {len(value['keys'])} 篇笔记。")
            self.accept()
            self.ui.creation_finished(value['keys'])
            self.ui.queue_hint.setText(self.result.text())
        def failed(exc):self.setEnabled(True);self.result.setText('创建失败，填写内容已保留：'+str(exc))
        if not host.busy(lambda:MaterialSampling(self.ui.service).create(track,key,mode,target,quantity,material_mode,number),ready,failed):self.setEnabled(True)

    def baseline(self):
        if self.product_id:self.ui.baseline(key=self.product_id)
