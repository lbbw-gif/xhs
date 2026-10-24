"""Native publication planning backed by the formal plan service; no browser access."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QSpinBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QMessageBox, QSplitter, QGroupBox, QScrollArea, QFrame, QGridLayout, QProgressBar, QStackedWidget, QStyleFactory, QLayout)

from .publication_plans import PublicationPlans, TERMINAL


STATES = dict(ready='待执行', running='执行中', paused='已暂停', completed='已结束',
              cancelled='已取消', queued='待发布', succeeded='成功', failed='失败',
              uncertain='待核实', stale='成稿已变化')


class PlanSpinBox(QSpinBox):
    """Use one Qt style for both arrow painting and hit testing on Windows."""
    def __init__(self):
        super().__init__()
        self._control_style=QStyleFactory.create('Fusion')
        self._control_style.setParent(self)
        self.setStyle(self._control_style)
        self.setMinimumWidth(100)


class PlanSteps(QStackedWidget):
    def hasHeightForWidth(self):return False

    def heightForWidth(self,width):return -1

    def minimumSizeHint(self):
        return self.currentWidget().minimumSizeHint() if self.currentWidget() else QSize(0,0)

    def sizeHint(self):
        return self.minimumSizeHint()


def label(text=''):
    result=QLabel(text); result.setTextFormat(Qt.PlainText); result.setWordWrap(True)
    return result


def button(text, callback, layout):
    result=QPushButton(text); result.clicked.connect(callback); layout.addWidget(result)
    return result


def table(headers):
    result=QTableWidget(0,len(headers)); result.setHorizontalHeaderLabels(headers)
    result.setEditTriggers(QAbstractItemView.NoEditTriggers)
    result.setSelectionBehavior(QAbstractItemView.SelectRows)
    result.setSelectionMode(QAbstractItemView.SingleSelection)
    result.verticalHeader().hide(); result.verticalHeader().setDefaultSectionSize(40)
    result.setAlternatingRowColors(False); result.setShowGrid(False)
    result.setStyleSheet('''QTableWidget { background: white; selection-background-color: #EAF1FD; selection-color: #243247; }
        QTableWidget::item { background: white; border-bottom: 1px solid #E3E8EF; padding: 4px; }
        QTableWidget::item:selected { background: #EAF1FD; color: #243247; border-bottom: 1px solid #8BAEE5; }
        QTableWidget::item:focus { border: 1px solid #245DC1; }
        QHeaderView::section { background: white; color: #243247; padding: 5px; border: 0; border-bottom: 1px solid #DCE2E9; }''')
    result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    result.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
    return result


class DraftPreview(QDialog):
    def __init__(self, parent, root, snapshot, publication_info=''):
        super().__init__(parent); self.setWindowTitle('成稿快照'); self.resize(740,620)
        box=QVBoxLayout(self)
        if publication_info:box.addWidget(label(publication_info))
        box.addWidget(label(snapshot['copy']['title']))
        text=QPlainTextEdit(); text.setReadOnly(True)
        text.setPlainText(snapshot['copy']['body']+'\n\n'+snapshot['copy']['topics'])
        box.addWidget(text,1)
        product=snapshot['product']; box.addWidget(label('商品：'+(product.get('name') or product['external_id'])))
        images=QListWidget(); images.setViewMode(QListWidget.IconMode); images.setIconSize(QSize(100,120))
        images.setMaximumHeight(165); images.setAccessibleName('发布图片顺序')
        for index,image in enumerate(snapshot['images'],1):
            path=(Path(root)/image['path']).resolve()
            icon=QIcon(str(path)) if path.is_relative_to(Path(root).resolve()) else QIcon()
            images.addItem(QListWidgetItem(icon,str(index)))
        box.addWidget(images); button('关闭',self.accept,box)


class DraftPicker(QDialog):
    def __init__(self,parent,root,candidates,selected,embedded=False):
        super().__init__(parent); self.root=root; self.candidates=candidates
        if embedded:self.setWindowFlags(Qt.Widget)
        self.setWindowTitle('选择本批成稿'); self.resize(850,620)
        box=QVBoxLayout(self); filters=QHBoxLayout(); box.addLayout(filters)
        filters.addWidget(label('标题 / 商品')); self.search=QLineEdit(); filters.addWidget(self.search,1)
        self.product=QComboBox(); self.product.addItem('全部商品',None); filters.addWidget(self.product)
        products={c['snapshot']['product']['id']:c['snapshot']['product'] for c in candidates if c.get('snapshot')}
        for key,p in products.items():self.product.addItem(p.get('name') or p['external_id'],key)
        self.entries=QListWidget(); self.entries.setAccessibleName('可选成稿及不可选原因'); box.addWidget(self.entries,1)
        self.entries.setTextElideMode(Qt.ElideRight);self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for candidate in candidates:
            snapshot=candidate.get('snapshot'); product=snapshot['product'] if snapshot else {}
            text=candidate['title']+' · '+(product.get('name') or product.get('external_id',''))
            text+='\n'+('已确认 · 未发布' if candidate['eligible'] else candidate['reason'])
            item=QListWidgetItem(text); item.setData(Qt.UserRole,candidate)
            item.setToolTip(text); item.setSizeHint(QSize(0,66))
            if snapshot and snapshot.get('images'):
                cover=(Path(root)/snapshot['images'][0]['path']).resolve()
                if cover.is_relative_to(Path(root).resolve()):item.setIcon(QIcon(str(cover)))
            if candidate['eligible']:
                item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if candidate['draft_id'] in selected else Qt.Unchecked)
            self.entries.addItem(item)
        self.entries.setIconSize(QSize(48,48))
        self.empty=label();box.addWidget(self.empty)
        actions=QHBoxLayout(); box.addLayout(actions)
        button('全选可见',lambda:self.check_visible(True),actions)
        button('反选可见',self.invert_visible,actions)
        button('清空选择',lambda:self.check_visible(False,all_rows=True),actions)
        button('预览成稿',self.preview,actions); actions.addStretch()
        if not embedded:
            button('取消',self.reject,actions); button('使用所选成稿',self.accept,actions)
        self.count=label(); box.addWidget(self.count)
        self.search.textChanged.connect(self.filter); self.product.currentIndexChanged.connect(self.filter)
        self.entries.itemChanged.connect(self.update_count); self.entries.itemDoubleClicked.connect(self.preview)
        self.update_count();self.filter()

    def selected(self):
        return [self.entries.item(i).data(Qt.UserRole)['draft_id'] for i in range(self.entries.count())
                if self.entries.item(i).checkState()==Qt.Checked]

    def update_count(self,*_):self.count.setText(f'已选 {len(self.selected())} 篇；不可选项目会显示原因。')

    def filter(self,*_):
        query=self.search.text().strip().casefold(); product=self.product.currentData()
        for i in range(self.entries.count()):
            item=self.entries.item(i); record=item.data(Qt.UserRole)
            item.setHidden(bool(query and query not in item.text().casefold()) or bool(product and record.get('snapshot',{}).get('product',{}).get('id')!=product))
        visible=any(not self.entries.item(i).isHidden() for i in range(self.entries.count()))
        self.empty.setText('没有匹配的成稿，请调整搜索或商品筛选。' if self.candidates else '当前赛道暂无待发布成稿。已发布内容请到发布记录查看。')
        self.empty.setVisible(not visible)

    def check_visible(self,checked,all_rows=False):
        for i in range(self.entries.count()):
            item=self.entries.item(i)
            if item.data(Qt.UserRole)['eligible'] and (all_rows or not item.isHidden()):
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def preview(self,*_):
        item=self.entries.currentItem()
        if item and item.data(Qt.UserRole).get('snapshot'):
            DraftPreview(self,self.root,item.data(Qt.UserRole)['snapshot']).exec()

    def invert_visible(self):
        for i in range(self.entries.count()):
            item=self.entries.item(i)
            if item.data(Qt.UserRole)['eligible'] and not item.isHidden():
                item.setCheckState(Qt.Unchecked if item.checkState()==Qt.Checked else Qt.Checked)


class PublicationPlansWidget(QWidget):
    def __init__(self,host):
        super().__init__(); self.host=host; self.context=None; self.closed=False
        self.dirty=False; self.needs_preview=False; self.plan=None; self.preview_data=None
        self.settings_baseline=None;self.layout_dirty=False
        self.items=[]; self.candidates=[]; self.selected_keys=[]; self.windows=[]; self.loading=False
        outer=QVBoxLayout(self); outer.setContentsMargins(0,0,0,0)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(self.scroll); content=QWidget(); self.scroll.setWidget(content)
        box=QVBoxLayout(content); box.setContentsMargins(16,10,16,10); box.setSpacing(8)
        self.setStyleSheet('''
            QWidget { background: white; }
            QFrame#planCard { background: white; border: 1px solid #DFE5EE; border-radius: 10px; }
            QGroupBox { background: white; border: 1px solid #DFE5EE; border-radius: 10px; margin-top: 18px; padding-top: 18px; font-weight: 600; }
            QGroupBox::title { subcontrol-origin: margin; left: 20px; padding: 0 6px; color: #243247; }
            QLabel { background: transparent; border: none; }
            QLabel#muted { color: #637287; font-size: 12px; }
            QLabel#sectionTitle { font-size: 17px; font-weight: 600; }
            QLabel#selectedCount { color: #245DC1; font-size: 30px; font-weight: 600; }
            QPushButton { background: white; border: 1px solid #CCD6E4; border-radius: 7px; padding: 8px 12px; color: #243247; }
            QPushButton:hover { background: #EDF3FD; border-color: #7F9ECC; }
            QPushButton:focus { border: 2px solid #245DC1; }
            QPushButton:disabled { color: #93A0B1; background: #F5F6F8; border-color: #E3E8EF; }
            QPushButton#primary { background: #245DC1; color: white; border-color: #245DC1; font-weight: 600; }
            QPushButton#primary:disabled { background: #E8EEF6; color: #8A9BB2; border-color: #DFE5EE; }
            QPushButton:checked { background: #EFF6FF; color: #2563EB; border-color: #2563EB; }
            QPushButton#windowCard { text-align: left; padding: 15px; border-radius: 9px; }
            QPushButton#windowCard:checked { background: #F8FBFF; border: 2px solid #245DC1; }
            QSpinBox { padding: 2px; min-height: 22px; }
            QProgressBar { background: #EBEFF5; border: none; border-radius: 3px; max-height: 6px; }
            QProgressBar::chunk { background: #245DC1; border-radius: 3px; }
            QScrollArea { border: none; background: transparent; }
        ''')
        row=QHBoxLayout(); box.addLayout(row)
        row.addWidget(label('本次 / 历史批次')); self.history=QComboBox(); self.history.setMinimumContentsLength(18)
        row.addWidget(self.history,1); self.refresh_button=button('刷新',self.refresh,row)
        self.new_button=button('新建下一批',self.new_plan,row)
        context_row=QHBoxLayout();box.addLayout(context_row)
        self.context_label=label();self.context_label.setObjectName('sectionTitle');context_row.addWidget(self.context_label,1)
        self.saved_state=label('新建计划');context_row.addWidget(self.saved_state)
        self.banner=label('选择成稿、设置窗口和间隔，检查并保存后开始计划；软件会先自动核对本批所需窗口。')
        self.banner.setObjectName('muted');box.addWidget(self.banner)
        self.stages=PlanSteps();self.stages.layout().setSizeConstraint(QLayout.SetNoConstraint);box.addWidget(self.stages,1)
        self.setup=QWidget();preparation=QHBoxLayout(self.setup);preparation.setContentsMargins(0,8,0,0);preparation.setSpacing(20)
        self.stages.addWidget(self.setup)
        self.pick_area=QWidget();self.pick_layout=QVBoxLayout(self.pick_area);self.pick_layout.setContentsMargins(0,0,0,0);self.pick_layout.setSpacing(8)
        preparation.addWidget(self.pick_area,3)
        self.selected_label=label('选择本批成稿');self.selected_label.setObjectName('sectionTitle');self.pick_layout.addWidget(self.selected_label)
        self.picker=None
        self.window_page=QWidget();form=QVBoxLayout(self.window_page);form.setContentsMargins(0,0,0,0);form.setSpacing(8)
        preparation.addWidget(self.window_page,2)
        heading=label('参与窗口与篇数');heading.setObjectName('sectionTitle');form.addWidget(heading)
        row=QHBoxLayout();form.addLayout(row)
        self.select_windows=button('全选窗口',lambda:self.check_windows(False),row)
        self.invert_windows=button('反选窗口',lambda:self.check_windows(True),row);row.addStretch()
        row=QHBoxLayout();form.addLayout(row)
        row.addWidget(label('统一篇数'));self.uniform=PlanSpinBox();self.uniform.setRange(1,100);row.addWidget(self.uniform)
        self.apply_button=button('应用到勾选窗口',self.apply_quota,row);row.addStretch()
        self.window_table=table(['参与','窗口','目标篇数','归属检查'])
        self.window_table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Fixed)
        self.window_table.horizontalHeader().setSectionResizeMode(3,QHeaderView.Stretch);form.addWidget(self.window_table,1)
        self.window_table.setMinimumHeight(125)
        self.window_empty=label('当前赛道尚未绑定窗口，请在窗口管理中配置。');form.addWidget(self.window_empty)
        self.interval_area=QWidget();gap_box=QVBoxLayout(self.interval_area);gap_box.setContentsMargins(0,8,0,0);gap_box.setSpacing(6)
        form.addWidget(self.interval_area)
        heading=label('同窗发布间隔');heading.setObjectName('sectionTitle');gap_box.addWidget(heading)
        row=QHBoxLayout();gap_box.addLayout(row)
        self.gap_min=PlanSpinBox();self.gap_max=PlanSpinBox()
        for control,name in ((self.gap_min,'最小间隔'),(self.gap_max,'最大间隔')):
            row.addWidget(label('最小' if control is self.gap_min else '最大'))
            control.setRange(-1,1440);control.setSpecialValueText('请填写');control.setValue(-1)
            control.setAccessibleName(name);control.setToolTip(name+'（分钟）');row.addWidget(control)
            control.valueChanged.connect(self.settings_changed)
        row.addWidget(label('分钟'));row.addStretch()
        self.gap_error=label();gap_box.addWidget(self.gap_error)
        self.preferences_status=label('设置变动后自动保存，按赛道记忆。');gap_box.addWidget(self.preferences_status)
        hint=label('窗口、篇数和间隔会自动保存；发布计划仍需在检查页确认保存。')
        hint.setObjectName('muted');gap_box.addWidget(hint)
        self.review_page=QWidget();review_box=QVBoxLayout(self.review_page);review_box.setContentsMargins(0,0,0,0);review_box.setSpacing(8);self.stages.addWidget(self.review_page)
        row=QHBoxLayout();review_box.addLayout(row)
        heading=label('检查与调整');heading.setObjectName('sectionTitle');row.addWidget(heading)
        self.window_filter=QComboBox();row.addWidget(self.window_filter);row.addStretch()
        self.setup_toggle=button('返回修改',self.toggle_setup,row)
        self.summary=label();self.summary.setObjectName('muted');review_box.addWidget(self.summary)
        self.timing_hint=label('间隔仅限本批同一窗口：首篇在手动开始后轮到此窗时执行，不等待上一批；后续从本窗上篇结束后计时，具体时刻受执行耗时和排队影响。')
        self.timing_hint.setObjectName('muted');review_box.addWidget(self.timing_hint)
        self.review_split=QSplitter(Qt.Horizontal);review_box.addWidget(self.review_split,1)
        self.window_cards=QWidget();self.cards_layout=QGridLayout(self.window_cards);self.cards_layout.setContentsMargins(0,0,12,0);self.cards_layout.setSpacing(8)
        self.card_scroll=QScrollArea();self.card_scroll.setWidgetResizable(True);self.card_scroll.setWidget(self.window_cards)
        self.card_scroll.setMinimumWidth(190);self.card_scroll.setMaximumWidth(270);self.review_split.addWidget(self.card_scroll)
        self.card_buttons=[]
        details=QFrame();details.setObjectName('planCard');details_box=QVBoxLayout(details);details_box.setContentsMargins(12,12,12,12);self.review_split.addWidget(details)
        self.review_split.setStretchFactor(1,1)
        self.detail_heading=label('全部笔记');self.detail_heading.setObjectName('sectionTitle');details_box.addWidget(self.detail_heading)
        self.detail_table=table(['标题 / 商品','目标窗口','顺序','发布时间 / 安排','状态'])
        self.detail_table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.detail_table.setMinimumHeight(100);self.detail_table.setIconSize(QSize(48,48));self.detail_table.verticalHeader().setDefaultSectionSize(72)
        details_box.addWidget(self.detail_table,1)
        row=QHBoxLayout();details_box.addLayout(row)
        self.preview_button=button('查看成稿',self.preview_item,row)
        self.target=QComboBox();row.addWidget(self.target)
        self.move_button=button('移到窗口',self.move,row)
        self.up_button=button('上移',lambda:self.reorder(-1),row);self.down_button=button('下移',lambda:self.reorder(1),row)
        self.remove_button=button('移出计划',self.remove,row);row.addStretch()
        self.wizard_footer=QWidget();row=QHBoxLayout(self.wizard_footer);row.setContentsMargins(16,8,16,8);outer.addWidget(self.wizard_footer)
        self.balance=label();row.addWidget(self.balance,1)
        self.shrink_button=button('按现有稿数缩减',self.shrink,row);self.shrink_button.hide()
        self.generate_button=button('生成分配并检查',self.prepare_review,row);self.generate_button.setObjectName('primary')
        execution=QFrame();self.execution=execution;execution.setObjectName('planCard');execution_box=QVBoxLayout(execution);execution_box.setContentsMargins(16,8,16,8);outer.addWidget(execution)
        self.execution_summary=label('确认窗口分配后，保存本次计划。');execution_box.addWidget(self.execution_summary)
        self.progress=QProgressBar();self.progress.setTextVisible(False);self.progress.setRange(0,100);self.progress.setValue(0);self.progress.hide()
        row=QHBoxLayout(); execution_box.addLayout(row)
        self.save_button=button('保存计划',self.save,row)
        self.save_button.setObjectName('primary')
        self.cancel_button=button('结束 / 取消本批',self.cancel,row)
        self.start_button=button('开始计划',lambda:None,row); self.start_button.setEnabled(False)
        from .publication_execution_ui import PlanExecution
        self.runner=PlanExecution(self,row)
        self.scenario=QComboBox()
        for text,value in [('模拟成功','normal'),('模拟失败','publish_failed'),('模拟待核实','uncertain')]:self.scenario.addItem(text,value)
        row.addWidget(self.scenario); self.simulate_button=button('模拟执行所选一篇',self.simulate,row)
        row.addStretch(); self.status=label(); self.status.setObjectName('muted');self.status.setFocusPolicy(Qt.StrongFocus); outer.addWidget(self.status)
        self.history.currentIndexChanged.connect(self.history_changed)
        self.window_filter.currentIndexChanged.connect(self.render_items)
        self.detail_table.itemSelectionChanged.connect(self.actions)
        self.detail_table.itemDoubleClicked.connect(self.preview_item)
        self.window_table.itemChanged.connect(self.settings_changed)
        self.retry=QTimer(self); self.retry.setSingleShot(True); self.retry.setInterval(80); self.retry.timeout.connect(self.refresh)
        self.preferences_timer=QTimer(self);self.preferences_timer.setSingleShot(True);self.preferences_timer.setInterval(400)
        self.preferences_timer.timeout.connect(self.flush_preferences)
        self.pending_preferences=None;self.last_preferences=None
        self.uniform.valueChanged.connect(self.schedule_preferences)
        self.actions()
        self.set_stage(0)

    def current_context(self):return (str(self.host.service.root),self.host.current_track())

    def can_leave(self):
        if self.runner.running:
            self.status.setText('计划正在连接或执行，请先暂停并等待当前篇结束后离开。');return False
        if not self.flush_preferences():return False
        if not self.dirty:return True
        if QMessageBox.question(self,'尚未保存','本次分配尚未保存。放弃修改并离开？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return False
        self.dirty=False; return True

    def context_changed(self):
        if self.context==self.current_context():return
        self.runner.reset()
        self.context=self.current_context(); self.plan=None; self.preview_data=None; self.items=[]
        self.candidates=[]; self.selected_keys=[]; self.dirty=False; self.needs_preview=False
        self.history.blockSignals(True); self.history.clear(); self.history.blockSignals(False)
        self.window_table.setRowCount(0); self.detail_table.setRowCount(0)
        self.summary.clear(); self.status.setText('正在读取当前赛道…'); self.actions()
        if self.isVisible():self.retry.start()

    def showEvent(self,event):
        super().showEvent(event)
        self.fit_window_controls()
        if not self.dirty:self.retry.start()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'window_table'):self.fit_window_controls()

    def fit_window_controls(self):
        controls=[self.window_table.cellWidget(row,2) for row in range(self.window_table.rowCount())]
        controls=[control for control in controls if control]
        width=max([110]+[control.minimumSizeHint().width()+16 for control in controls])
        height=max([44]+[control.minimumSizeHint().height()+12 for control in controls])
        self.window_table.setColumnWidth(2,width)
        self.window_table.verticalHeader().setDefaultSectionSize(height)
        for row in range(self.window_table.rowCount()):self.window_table.setRowHeight(row,height)
        if hasattr(self,'card_buttons'):
            self.card_scroll.setVisible(self.width()>=1150 and bool(self.card_buttons))
            for index,card in enumerate(self.card_buttons):self.cards_layout.addWidget(card,index,0)
            self.cards_layout.setRowStretch(len(self.card_buttons),1)

    def _run(self,work,done):
        context=self.current_context()
        def finish(value):
            if not self.closed and context==self.current_context():done(value)
        def error(exc):
            if context==self.current_context():self.status.setText(str(exc)); self.status.setFocus(); self.actions()
        return self.host.busy(work,finish,on_error=error)

    def refresh(self,*_,selected=None,status_message=None):
        if self.closed:return
        if self.host.future is not None:
            if self.isVisible():self.retry.start()
            return
        if self.dirty and not self.can_leave():return
        self.context_changed(); library=self.host.service; track=self.host.current_track()
        if not track:self.status.setText('请先创建并选择赛道。');return
        service=PublicationPlans(library)
        def work():
            plans=service.list(track); current=next((p for p in plans if p['id']==selected),None)
            current=current or next((p for p in plans if p['state'] not in TERMINAL),None)
            plan=service.get(track,current['id']) if current else None
            candidates=service.candidates(track,plan_id=plan['id'] if plan and not plan['started'] and plan['state']=='ready' else None)
            return plans,plan,candidates,library.track_browser_sequences(track),library.track_browser_conflicts(),service.preferences(track)
        def finish(value):
            plans,plan,self.candidates,self.windows,conflicts,preferences=value
            self.loading=True; self.plan=plan; self.preview_data=None; self.dirty=False; self.needs_preview=False
            with QSignalBlocker(self.history):
                self.history.clear(); self.history.addItem('新建计划',None)
                for p in plans:self.history.addItem(p['created'][:16].replace('T',' ')+' · '+STATES[p['state']]+(' · 模拟' if p['simulation'] else ''),p['id'])
                self.history.setCurrentIndex(self.history.findData(plan['id'] if plan else None))
            self.items=deepcopy(plan['items']) if plan else []
            self.selected_keys=[i['draft_id'] for i in self.items] if plan else [c['draft_id'] for c in self.candidates if c['eligible'] and c['in_queue']]
            config={w['sequence']:w['quantity'] for w in plan['windows']} if plan else {int(k):v for k,v in preferences.get('quantities',{}).items() if int(k) in self.windows}
            blocked={c['sequence'] for c in conflicts}; self.window_table.setRowCount(0)
            for seq in sorted(set(self.windows)|set(config)):
                row=self.window_table.rowCount(); self.window_table.insertRow(row)
                choice=QTableWidgetItem(); choice.setData(Qt.UserRole,seq)
                choice.setFlags(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable)
                choice.setCheckState(Qt.Checked if seq in config else Qt.Unchecked)
                if seq in blocked or seq not in self.windows:choice.setFlags(Qt.NoItemFlags);choice.setCheckState(Qt.Unchecked)
                self.window_table.setItem(row,0,choice); self.window_table.setItem(row,1,QTableWidgetItem(f'{seq} 号'))
                quantity=PlanSpinBox(); quantity.setRange(0,100); quantity.setValue(config.get(seq,1)); quantity.setAccessibleName(f'{seq} 号窗口篇数')
                quantity.setStyleSheet('QSpinBox { margin: 3px; }')
                quantity.valueChanged.connect(self.settings_changed); self.window_table.setCellWidget(row,2,quantity)
                self.window_table.setItem(row,3,QTableWidgetItem('归属冲突，请到管理赛道整理' if seq in blocked else '已解除绑定' if seq not in self.windows else '当前赛道'))
            previous=plan or preferences or (plans[0] if plans else {})
            self.uniform.setValue(preferences.get('uniform',1))
            self.gap_min.setValue(previous.get('gap_min',-1)); self.gap_max.setValue(previous.get('gap_max',-1))
            self.target.clear()
            for seq in self.windows:
                if seq not in blocked:self.target.addItem(f'{seq} 号',seq)
            self.last_preferences=self.preference_values()
            self.preferences_status.setText('设置变动后自动保存，按赛道记忆。')
            self.settings_baseline=self.settings_signature();self.layout_dirty=False
            self.loading=False; self.fit_window_controls(); self.render_items()
            self.install_picker(); self.set_stage(1 if plan else 0)
            self.status.setText(status_message or ('已读取计划；点击开始或继续后，会先自动核对本批所需窗口。' if plan and plan['state'] not in TERMINAL else '本批已结束，结果已保存。' if plan else '先选成稿，再勾选参与窗口并设置篇数。'))
            self.shrink_button.hide(); self.actions()
        self._run(work,finish)

    def history_changed(self,*_):
        if self.loading:return
        identity=self.history.currentData()
        if self.dirty and not self.can_leave():
            with QSignalBlocker(self.history):self.history.setCurrentIndex(self.history.findData(self.plan['id'] if self.plan else None))
            return
        if identity is None:self.new_plan()
        else:self.refresh(selected=identity)

    def new_plan(self):
        if not self.can_leave():return
        # An unfinished plan is intentionally reopened instead of creating a duplicate.
        self.refresh()

    def editable(self):return not self.runner.running and (not self.plan or (not self.plan['started'] and self.plan['state']=='ready'))

    def toggle_setup(self):
        self.set_stage(0)

    def install_picker(self):
        if self.picker:
            self.pick_layout.removeWidget(self.picker);self.picker.hide();self.picker.deleteLater()
        self.picker=DraftPicker(self,self.host.service.root,self.candidates,self.selected_keys,embedded=True)
        self.pick_layout.addWidget(self.picker,1)
        self.picker.entries.itemChanged.connect(self.selection_changed)
        self.picker.layout().setContentsMargins(0,0,0,0)
        self.picker.product.setMaximumWidth(125)

    def selection_changed(self,*_):
        self.selected_keys=self.picker.selected();self.settings_changed()

    def set_stage(self,index):
        if index not in (0,1):return
        if index==0 and not self.editable():return
        if index==1 and (not self.items or self.needs_preview):return
        self.stages.setCurrentIndex(index);self.stages.updateGeometry()
        self.execution.setVisible(index==1);self.wizard_footer.setVisible(index==0)
        self.actions();self.fit_window_controls();self.scroll.verticalScrollBar().setValue(0)

    def review_existing(self):
        self.set_stage(1)

    def prepare_review(self):
        if self.items and not self.needs_preview:self.review_existing()
        else:self.generate()

    def actions(self):
        editable=self.editable(); selected=self.selected_item() is not None
        index=self.stages.currentIndex()
        minimum,maximum=self.gap_min.value(),self.gap_max.value()
        gap_error='请填写最小和最大间隔。' if min(minimum,maximum)<0 else '最小间隔不能大于最大间隔。' if minimum>maximum else ''
        self.gap_error.setText(gap_error);self.gap_error.setVisible(bool(gap_error));self.gap_error.setStyleSheet('color: #B45309;')
        has_layout=bool(self.items) and not self.needs_preview
        self.generate_button.setText('返回检查' if has_layout else '重新生成并检查' if self.items else '生成分配并检查')
        self.generate_button.setEnabled(editable and (has_layout or bool(self.selected_keys) and any(self.quantities().values()) and not gap_error))
        self.window_page.setEnabled(editable);self.interval_area.setEnabled(editable)
        state='未保存 · 需重新生成' if self.dirty and self.needs_preview else '未保存' if self.dirty else ('历史批次 · 只读' if self.plan and self.plan['state'] in TERMINAL else '已保存' if self.plan else '新建计划')
        self.saved_state.setText(state)
        self.context_label.setText('发布计划 · '+self.host.tracks.currentText())
        self.window_empty.setVisible(self.window_table.rowCount()==0)
        self.setup_toggle.setEnabled(editable)
        self.new_button.setEnabled(not self.plan or self.plan['state'] in TERMINAL)
        self.new_button.setToolTip('请先结束当前批次，再新建下一批。' if self.plan and self.plan['state'] not in TERMINAL else '新建下一批发布计划')
        self.setup.setEnabled(editable); self.save_button.setEnabled(editable and bool(self.items) and self.dirty and not self.needs_preview)
        for control in (self.move_button,self.up_button,self.down_button,self.remove_button):control.setEnabled(editable and selected and not self.needs_preview)
        self.preview_button.setEnabled(selected)
        simulated=bool(getattr(self.host.runtime,'publication_simulation',False))
        self.scenario.setVisible(simulated); self.simulate_button.setVisible(simulated)
        item=self.selected_item()
        self.simulate_button.setEnabled(bool(simulated and self.plan and self.plan['simulation'] and self.plan['state'] in ('ready','paused') and not self.dirty and item and item['state']=='queued'))
        self.cancel_button.setEnabled(bool(self.plan and self.plan['state'] not in TERMINAL and self.plan['state']!='running'))
        self.selected_label.setText(f'选择成稿 · 已选 {len(self.selected_keys)} 篇')
        self.runner.controls()
        chosen=len(self.selected_keys);required=sum(self.quantities().values());difference=chosen-required
        match='数量匹配' if difference==0 else f'本次安排 {required} 篇，其余 {difference} 篇留待下次' if difference>0 else f'缺 {-difference} 篇，请补选或在生成时缩减目标'
        self.balance.setText(f'已选 {chosen} 篇 · 目标 {required} 篇 · {match}'+('\n设置已变更，需要重新生成分配。' if self.items and self.needs_preview else ''))

    def settings_changed(self,*_):
        if self.loading:return
        self.needs_preview=self.settings_signature()!=self.settings_baseline
        selection_changed=self.settings_baseline is None or tuple(self.selected_keys)!=self.settings_baseline[0]
        self.dirty=self.layout_dirty or (self.needs_preview and (bool(self.items) or selection_changed))
        self.shrink_button.hide(); self.actions();self.schedule_preferences()

    def settings_signature(self):
        return (tuple(self.selected_keys),tuple(sorted(self.quantities().items())),self.gap_min.value(),self.gap_max.value())

    def apply_quota(self):
        for row in range(self.window_table.rowCount()):
            choice=self.window_table.item(row,0)
            if choice.flags() & Qt.ItemIsEnabled and choice.checkState()==Qt.Checked:self.window_table.cellWidget(row,2).setValue(self.uniform.value())

    def check_windows(self,invert=False):
        if not self.editable():return
        with QSignalBlocker(self.window_table):
            for row in range(self.window_table.rowCount()):
                item=self.window_table.item(row,0)
                if item.flags() & Qt.ItemIsEnabled:
                    item.setCheckState(Qt.Unchecked if invert and item.checkState()==Qt.Checked else Qt.Checked)
        self.settings_changed()

    def pick(self):
        dialog=DraftPicker(self,self.host.service.root,self.candidates,self.selected_keys)
        if dialog.exec()==QDialog.Accepted:
            self.selected_keys=dialog.selected(); self.settings_changed()

    def quantities(self):
        return {self.window_table.item(row,0).data(Qt.UserRole):self.window_table.cellWidget(row,2).value()
                for row in range(self.window_table.rowCount()) if self.window_table.item(row,0).checkState()==Qt.Checked}

    def preference_values(self):
        return (tuple(sorted(self.quantities().items())),self.gap_min.value(),self.gap_max.value(),self.uniform.value())

    def schedule_preferences(self,*_):
        if self.loading or self.closed or not self.editable():return
        values=self.preference_values()
        self.preferences_timer.stop();self.pending_preferences=None
        if values==self.last_preferences:
            self.preferences_status.setText('设置已自动保存。');return
        if not 0<=values[1]<=values[2]<=1440:
            self.preferences_status.setText('间隔填写完整且有效后自动保存；此前设置保留。');return
        self.pending_preferences=(self.host.service,self.host.current_track(),values)
        self.preferences_status.setText('正在等待输入完成…');self.preferences_timer.start()

    def flush_preferences(self):
        self.preferences_timer.stop()
        if not self.pending_preferences:return True
        library,track,values=self.pending_preferences
        try:
            PublicationPlans(library).save_preferences(track,dict(values[0]),values[1],values[2],values[3])
        except Exception as exc:
            self.preferences_status.setText('设置保存失败：'+str(exc));return False
        self.last_preferences=values;self.pending_preferences=None
        self.preferences_status.setText('设置已自动保存。');return True

    def generate(self):
        if not self.editable():return
        if self.items and QMessageBox.question(self,'重新分配','重新生成将覆盖当前手动分配，继续？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        service=PublicationPlans(self.host.service); track=self.host.current_track(); keys=list(self.selected_keys)
        quantities=self.quantities(); minimum=self.gap_min.value(); maximum=self.gap_max.value(); identity=self.plan['id'] if self.plan else None
        def finish(value):
            self.preview_data=value
            if value['shortage']:
                self.status.setText(f"已选 {value['selected']} 篇，目标 {value['required']} 篇。"+('缺稿，请补选或确认缩减。' if value['shortage'] else '其余成稿留待下次。'))
                self.shrink_button.setVisible(bool(value['shortage'])); self.needs_preview=True; self.actions();return
            self.items=[{**i,'id':i['draft_id'],'state':'queued'} for i in value['items']]
            self.settings_baseline=self.settings_signature();self.layout_dirty=True
            self.needs_preview=False; self.dirty=True; self.layout_dirty=True; self.render_items(); self.shrink_button.hide()
            self.set_stage(1)
            self.status.setText('分配预览尚未保存。检查后点击“保存计划”。'); self.actions()
        uniform=self.uniform.value()
        def work():
            value=service.preview(track,keys,quantities,minimum,maximum,plan_id=identity)
            service.save_preferences(track,quantities,minimum,maximum,uniform)
            return value
        self._run(work,finish)

    def shrink(self):
        value=self.preview_data
        if not value or not value['shortage']:return
        description='、'.join(f'{seq} 号 {qty} 篇' for seq,qty in value['suggested_quantities'].items())
        if QMessageBox.question(self,'确认缩减','按实际成稿调整为：'+description+'？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self.loading=True
        for row in range(self.window_table.rowCount()):
            seq=self.window_table.item(row,0).data(Qt.UserRole)
            if seq in value['suggested_quantities']:self.window_table.cellWidget(row,2).setValue(value['suggested_quantities'][seq])
        self.loading=False; self.items=[]; self.generate()

    def render_items(self,*_):
        selected=self.selected_item(); selected_id=selected['id'] if selected else None
        active=self.window_filter.currentData(); sequences=sorted({i['sequence'] for i in self.items}|set(self.quantities()))
        with QSignalBlocker(self.window_filter):
            self.window_filter.clear(); self.window_filter.addItem('全部窗口',None)
            for seq in sequences:self.window_filter.addItem(f'{seq} 号窗口',seq)
            self.window_filter.setCurrentIndex(max(0,self.window_filter.findData(active)))
        active=self.window_filter.currentData(); self.detail_table.setRowCount(0); counts={seq:0 for seq in sequences}
        for item in self.items:
            counts[item['sequence']]+=1
            if active is not None and item['sequence']!=active:continue
            snapshot=item['snapshot']; product=snapshot['product']; row=self.detail_table.rowCount();self.detail_table.insertRow(row)
            interval,timing=self.timing(item,counts[item['sequence']])
            values=(snapshot['copy']['title']+' / '+(product.get('name') or product['external_id']),f"{item['sequence']} 号",str(counts[item['sequence']]),timing,STATES[item['state']])
            for col,value in enumerate(values):
                cell=QTableWidgetItem(value); cell.setToolTip(value); self.detail_table.setItem(row,col,cell)
            self.detail_table.item(row,0).setText(snapshot['copy']['title']+'\n'+(product.get('name') or product['external_id']))
            bind = snapshot.get('publication_options', {}).get('bind_product')
            bind_label = '绑定商品' if bind is True else '不绑定商品' if bind is False else '旧计划：需重新预览商品绑定选项'
            self.detail_table.item(row,0).setText(self.detail_table.item(row,0).text() + '\n' + bind_label)
            if snapshot.get('images'):
                root=Path(self.host.service.root).resolve();cover=(root/snapshot['images'][0]['path']).resolve()
                if cover.is_relative_to(root):self.detail_table.item(row,0).setIcon(QIcon(str(cover)))
            self.detail_table.item(row,0).setData(Qt.UserRole,item['id'])
            if item['id']==selected_id:self.detail_table.setCurrentCell(row,0)
        state_counts={state:sum(i['state']==state for i in self.items) for state in ('queued','succeeded','failed','uncertain')}
        for card in self.card_buttons:card.hide();self.cards_layout.removeWidget(card);card.deleteLater()
        self.card_buttons=[]
        for seq,count in counts.items():
            completed=sum(i['sequence']==seq and i['state']=='succeeded' for i in self.items)
            failed=sum(i['sequence']==seq and i['state']=='failed' for i in self.items)
            uncertain=sum(i['sequence']==seq and i['state']=='uncertain' for i in self.items)
            card=QPushButton()
            card_box=QVBoxLayout(card);card_box.setContentsMargins(12,6,12,6);card_box.setSpacing(2)
            for text,style in ((f'{seq} 号窗口','font-size: 15px; font-weight: 600;'),
                    (f'{count} 篇','font-size: 21px; font-weight: 600;'),
                    (f'成功 {completed} · 失败 {failed} · 待核实 {uncertain}','font-size: 12px; color: #637287;')):
                caption=label(text);caption.setStyleSheet(style);caption.setAttribute(Qt.WA_TransparentForMouseEvents);card_box.addWidget(caption)
            card.setObjectName('windowCard');card.setCheckable(True);card.setChecked(active==seq)
            card.setAccessibleName(f'查看 {seq} 号窗口分配');card.setMinimumHeight(80)
            window=next((w for w in (self.plan or {}).get('windows',[]) if w['sequence']==seq),{})
            if window.get('held_reason'):
                held=label('已挂起 · 需重新核对');held.setToolTip(window['held_reason']);card_box.addWidget(held)
            card.clicked.connect(lambda checked=False,sequence=seq:self.window_filter.setCurrentIndex(self.window_filter.findData(sequence)))
            self.card_buttons.append(card)
        self.fit_window_controls()
        self.window_cards.setVisible(bool(self.card_buttons))
        self.detail_heading.setText(('全部笔记' if active is None else f'{active} 号窗口的笔记')+f' · {self.detail_table.rowCount()} 篇')
        self.execution_summary.setText(f"共 {len(self.items)} 篇 · 成功 {state_counts['succeeded']} · 失败 {state_counts['failed']} · 待核实 {state_counts['uncertain']}" if self.items else '确认窗口分配后，保存本次计划。')
        self.progress.setValue(round(100*state_counts['succeeded']/len(self.items)) if self.items else 0)
        self.summary.setText(f'共 {len(self.items)} 篇 · {len(counts)} 个窗口 · 同窗间隔 {self.gap_min.value()}～{self.gap_max.value()} 分钟' if self.items else '尚未生成分配。')
        if self.detail_table.rowCount() and self.detail_table.currentRow()<0:self.detail_table.setCurrentCell(0,0)
        self.actions()

    def selected_item(self):
        row=self.detail_table.currentRow(); cell=self.detail_table.item(row,0) if row>=0 else None
        return next((i for i in self.items if cell and i['id']==cell.data(Qt.UserRole)),None)

    def preview_item(self,*_):
        item=self.selected_item()
        if item:
            position=[i for i in self.items if i['sequence']==item['sequence']].index(item)+1
            interval,timing=self.timing(item,position)
            DraftPreview(self,self.host.service.root,item['snapshot'],
                f"{item['sequence']} 号窗口 · 第 {position} 篇 · {STATES[item['state']]}\n发布间隔：{interval}\n发布时间 / 安排：{timing}\n具体时刻由开始、执行耗时和排队情况决定。").exec()

    def timing(self,item,position):
        source=self.preview_data if self.preview_data and not self.needs_preview else self.plan
        minimum=source['gap_min'] if source else self.gap_min.value()
        maximum=source['gap_max'] if source else self.gap_max.value()
        interval='首篇不等待' if position==1 else f'{minimum}～{maximum} 分钟'
        if item['state']=='queued':
            timing='手动开始后轮到此窗' if position==1 else '本窗上篇结束后 + 间隔'
            window=next((w for w in (self.plan or {}).get('windows',[]) if w['sequence']==item['sequence']),{})
            if window.get('held_reason'):timing='窗口已挂起：'+window['held_reason']
            elif window.get('next_due'):
                from datetime import datetime
                timing='最早 '+datetime.fromisoformat(window['next_due']).astimezone().strftime('%m-%d %H:%M:%S')+'，轮到本窗时执行'
        else:
            timing={'running':'正在执行','succeeded':'已完成，实际时刻未记录',
                    'failed':'未发布成功','uncertain':'结果待核实，禁止重发',
                    'stale':'成稿已变化，需重新安排','cancelled':'本批已取消'}.get(item['state'],'尚未安排')
        return interval,timing

    def move(self):
        item=self.selected_item(); sequence=self.target.currentData()
        if item and sequence is not None:
            self.items.remove(item);item['sequence']=sequence; self.items.append(item)
            self.dirty=True; self.layout_dirty=True; self.render_items()

    def reorder(self,direction):
        item=self.selected_item()
        if not item:return
        siblings=[i for i in self.items if i['sequence']==item['sequence']]; index=siblings.index(item)+direction
        if not 0<=index<len(siblings):return
        first=self.items.index(item); second=self.items.index(siblings[index])
        self.items[first],self.items[second]=self.items[second],self.items[first]
        self.dirty=True; self.layout_dirty=True; self.render_items()

    def remove(self):
        item=self.selected_item()
        if item:
            if QMessageBox.question(self,'移出计划','将所选成稿移出本次计划？成稿本身会保留。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            self.items.remove(item); self.selected_keys.remove(item['draft_id']); self.dirty=True; self.layout_dirty=True; self.settings_baseline=self.settings_signature(); self.install_picker(); self.render_items()

    def save(self):
        if not self.editable() or self.needs_preview or not self.items:return
        service=PublicationPlans(self.host.service); track=self.host.current_track(); plan=deepcopy(self.plan)
        preview=deepcopy(self.preview_data); items=deepcopy(self.items)
        simulated=bool(getattr(self.host.runtime,'publication_simulation',False))
        def work():
            if preview:
                return service.save(preview,revision=plan['revision'] if plan else None,simulation=bool(plan['simulation'] if plan else simulated),layout=[(i['draft_id'],i['sequence']) for i in items])
            service.edit_items(track,plan['id'],plan['revision'],[(i['id'],i['sequence']) for i in items]); return plan['id']
        def finish(key):self.dirty=False; self.refresh(selected=key)
        self._run(work,finish)

    def cancel(self):
        if not self.plan or self.plan['state'] in TERMINAL:return
        if QMessageBox.question(self,'结束本批','结束后释放成稿占用，历史记录保留。继续？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if self.runner.running:
            self.runner.end();return
        service=PublicationPlans(self.host.service); track=self.host.current_track(); plan=deepcopy(self.plan)
        def finish(_):self.dirty=False; self.refresh(selected=plan['id'])
        self._run(lambda:service.cancel(track,plan['id'],plan['revision']),finish)

    def simulate(self):
        if not getattr(self.host.runtime,'publication_simulation',False) or self.dirty or not self.plan or not self.plan['simulation']:return
        item=deepcopy(self.selected_item())
        if not item or item['state']!='queued':return
        from threading import Event
        from .publication_simulation import SimulatedPublisher, plan_account
        from .workbench_publication import WorkbenchPublication
        service=PublicationPlans(self.host.service); publisher=WorkbenchPublication(self.host.service)
        plan=deepcopy(self.plan); track=self.host.current_track(); stop=Event()
        adapter=SimulatedPublisher(plan_account(item['sequence']),self.scenario.currentData())
        def work():
            attempt=service.prepare_simulated_item(track,plan['id'],plan['revision'],item['id'],adapter.expected_account)
            try:publisher.run(attempt,adapter,stop)
            finally:service.reconcile(track,plan['id'])
        self._run(work,lambda _:self.refresh(selected=plan['id']))

    def shutdown(self):
        self.runner.shutdown()
        self.flush_preferences();self.closed=True;self.retry.stop();self.preferences_timer.stop()
