"""Small, complete M1 library UI; long operations stay off the Qt thread."""
from .status_hint import StatusHint
import json
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from PySide6.QtCore import Qt, QTimer, QSize, QSignalBlocker
from PySide6.QtGui import QPixmap, QIcon, QTextCursor
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,
    QLineEdit,QPlainTextEdit,QListWidget,QListWidgetItem,QTabWidget,QSplitter,QDialog,
    QDialogButtonBox,QFormLayout,QFileDialog,QMessageBox,QInputDialog,QTableWidget,
    QTableWidgetItem,QAbstractItemView,QHeaderView,QScrollArea,QSizePolicy,QFrame,QCheckBox,QSpinBox)
from .library import Library
from .importers import ImageInput
from .storage import Runtime
from .product_widgets import ProductDelegate, PRODUCT_ROLE


def button(text, slot, layout):
    b=QPushButton(text); b.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed); b.clicked.connect(slot); layout.addWidget(b); return b

class Gallery(QListWidget):
    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode); self.setIconSize(QSize(120,120))
        # IconMode defaults to free positioning, which never updates saved order.
        # Galleries use explicit ordering controls; drag sorting has its own widget.
        self.setMovement(QListWidget.Static)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setResizeMode(QListWidget.Adjust); self.setSpacing(8)
        self.setMinimumHeight(160)
        self.itemDoubleClicked.connect(self.enlarge)
    def set_images(self, paths):
        self.clear()
        for n,path in enumerate(paths,1):
            pix=QPixmap(str(path))
            item=QListWidgetItem(QIcon(pix.scaled(180,180,Qt.KeepAspectRatio,Qt.SmoothTransformation)) if not pix.isNull() else QIcon(),str(n))
            item.setData(Qt.UserRole,str(path)); item.setToolTip(str(path)); self.addItem(item)
    def enlarge(self,item):
        dialog=QDialog(self); dialog.setWindowTitle('图片预览'); dialog.resize(850,850)
        layout=QVBoxLayout(dialog); label=QLabel(); label.setAlignment(Qt.AlignCenter)
        label.setPixmap(QPixmap(item.data(Qt.UserRole)).scaled(800,780,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        layout.addWidget(label); dialog.exec()

class ProductEditor(QDialog):
    def __init__(self,parent,record=None,paths=()):
        super().__init__(parent); self.setWindowTitle('编辑商品' if record else '新增商品'); self.resize(680,650)
        self.on_save=None
        self.record=record or {}; self.images=json.loads(self.record.get('images','[]'))
        self.paths=list(paths); self.payload=None
        layout=QVBoxLayout(self); form=QFormLayout(); layout.addLayout(form)
        self.identifier=QLineEdit(self.record.get('external_id','')); self.name=QLineEdit(self.record.get('name',''))
        self.features=QPlainTextEdit(self.record.get('features','')); self.features.setMaximumHeight(80)
        self.specs=QLineEdit(self.record.get('specs',''))
        form.addRow('商品 ID（必填）',self.identifier); form.addRow('名称',self.name)
        form.addRow('特征 / 卖点',self.features); form.addRow('规格',self.specs)
        layout.addWidget(QLabel('可按 Ctrl / Shift 一次选择多张图片。第一张用于商品选择器；双击图片可放大。'))
        self.gallery=Gallery(); layout.addWidget(self.gallery); self.refresh()
        tools=QHBoxLayout(); layout.addLayout(tools)
        button('添加图片（可多选）',self.add,tools); button('移除选中',self.remove,tools)
        button('前移',lambda:self.move(-1),tools); button('后移',lambda:self.move(1),tools)
        self.error=QLabel(); self.error.setWordWrap(True); layout.addWidget(self.error)
        self.box=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        self.box.button(QDialogButtonBox.Save).setText('保存商品'); self.box.button(QDialogButtonBox.Cancel).setText('取消')
        self.box.accepted.connect(self.submit); self.box.rejected.connect(self.reject); layout.addWidget(self.box)
    def refresh(self): self.gallery.set_images(self.paths)
    def add(self):
        paths,_=QFileDialog.getOpenFileNames(self,'选择商品图片（Ctrl / Shift 多选）','','图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        for p in paths: self.images.append(ImageInput(p)); self.paths.append(Path(p))
        self.refresh()
    def remove(self):
        i=self.gallery.currentRow()
        if i>=0: self.images.pop(i); self.paths.pop(i); self.refresh()
    def move(self,step):
        i=self.gallery.currentRow(); j=i+step
        if i>=0 and 0<=j<len(self.images):
            self.images[i],self.images[j]=self.images[j],self.images[i]
            self.paths[i],self.paths[j]=self.paths[j],self.paths[i]; self.refresh(); self.gallery.setCurrentRow(j)
    def submit(self):
        if not self.identifier.text().strip(): self.error.setText('请输入商品 ID。'); return
        self.payload={'external_id':self.identifier.text(),'name':self.name.text(),
                      'features':self.features.toPlainText(),'specs':self.specs.text(),
                      'images':self.images,'product_id':self.record.get('id')}
        if self.on_save:self.on_save(self.payload)
        else:self.accept()

class NoteEditor(QDialog):
    def __init__(self,parent,record,on_save):
        super().__init__(parent);self.setWindowTitle('编辑对标笔记');self.resize(760,560)
        self.on_save=on_save
        layout=QVBoxLayout(self);form=QFormLayout();layout.addLayout(form,1)
        self.title=QLineEdit(record['title']);self.body=QPlainTextEdit(record['body'])
        self.topics=QPlainTextEdit(record['topics']);self.topics.setMaximumHeight(90)
        self.link=QLineEdit(record['link'])
        for label,field in [('标题',self.title),('正文',self.body),('标签',self.topics),('来源',self.link)]:
            form.addRow(label,field);field.setAccessibleName(label)
        self.topics.setPlaceholderText('多个标签用逗号或换行分隔')
        layout.addWidget(QLabel('保存为新版本，保留历史版本和图片；已有任务不变。'))
        self.error=QLabel();self.error.setWordWrap(True);self.error.setTextFormat(Qt.PlainText);layout.addWidget(self.error)
        box=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText('保存');box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(self.submit);box.rejected.connect(self.reject);layout.addWidget(box)

    def submit(self):
        try:self.on_save(self.title.text(),self.body.toPlainText(),self.topics.toPlainText(),self.link.text())
        except Exception as exc:self.error.setText('保存失败：'+str(exc));return
        self.accept()


class ImportPreview(QDialog):
    def __init__(self,parent,items,track_name):
        super().__init__(parent)
        self.items=items
        self.workbench=None
        self.table=None
        self._confirmed_discard=False
        layout=QVBoxLayout(self)
        is_note_batch=bool(items) and any(item.kind=='note' for item in items)
        if is_note_batch:
            from .note_import_preview_ui import NoteImportWorkbench
            self.setWindowTitle('导入预览与预编辑 — '+track_name)
            self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
            self.resize(1320,840)
            self.setMinimumSize(940,620)
            self.workbench=NoteImportWorkbench(items,track_name,self)
            layout.addWidget(self.workbench,1)
            footer=QHBoxLayout()
            self.summary_label=QLabel()
            self.summary_label.setTextFormat(Qt.PlainText)
            self.summary_label.setWordWrap(True)
            footer.addWidget(self.summary_label,1)
            box=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
            self.ok_button=box.button(QDialogButtonBox.Ok)
            self.cancel_button=box.button(QDialogButtonBox.Cancel)
            self.cancel_button.setText('取消')
            for btn in (self.ok_button,self.cancel_button):
                btn.setAutoDefault(False); btn.setDefault(False)
            box.accepted.connect(self.accept); box.rejected.connect(self.reject)
            footer.addWidget(box)
            layout.addLayout(footer)
            self.workbench.state_changed.connect(self._sync_note_footer)
            self._sync_note_footer()
            return

        self.setWindowTitle('确认导入到：'+track_name); self.resize(1050,600)
        layout.addWidget(QLabel('勾选需要导入的记录。商品 ID 可双击修改；缺失项会保留提示。原文件不移动。'))
        self.table=QTableWidget(len(items),6); self.table.setHorizontalHeaderLabels(['导入','ID','标题 / 名称','图片数','处理方式','需要核对'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5,QHeaderView.Stretch)
        for r,item in enumerate(items):
            check=QTableWidgetItem(); check.setFlags(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if item.selected else Qt.Unchecked); self.table.setItem(r,0,check)
            for col,text in enumerate([item.external_id,item.title,str(len(item.images)),item.status,'；'.join(item.warnings)],1):
                cell=QTableWidgetItem(text)
                cell.setToolTip(item.image_match if col==3 and item.image_match else text)
                if not (item.kind=='product' and col in (1,2)): cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r,col,cell)
        products=bool(items) and all(item.kind=='product' for item in items)
        if products:
            self.table.setColumnHidden(3,True)
            self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
            self.table.horizontalHeader().setSectionResizeMode(5,QHeaderView.Interactive)
        if products:self.table.setColumnHidden(5,not any(item.warnings for item in items))
        if any(item.warnings for item in items):self.table.setColumnWidth(5,280)
        layout.addWidget(self.table)
        summary='已有商品自动跳过，不覆盖；图片可在商品编辑中手动添加。' if products else '相同笔记自动跳过，变化内容保留新来源版本。'
        layout.addWidget(QLabel(f'共 {len(items)} 条；'+summary))
        box=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText('确认导入'); box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(self.accept);box.rejected.connect(self.reject);layout.addWidget(box)

    def _sync_note_footer(self):
        if self.workbench is None:
            return
        counts=self.workbench.import_counts()
        self.summary_label.setText(self.workbench.commit_summary_text())
        if counts['sampling_only'] and not (counts['new'] or counts['version']):
            self.ok_button.setText(f'确认更新随机池（{counts["sampling_only"]} 篇）')
        elif counts['effective']==0 and counts['newly_excluded']>0:
            self.ok_button.setText(f'确认并记住剔除（{counts["newly_excluded"]} 篇）')
        else:
            self.ok_button.setText(f'确认导入（{counts["effective"]} 篇）')
        self.ok_button.setEnabled(counts['effective']>0 or counts['newly_excluded']>0)

    def reject(self):
        if self.workbench is not None and not self._confirmed_discard and self.workbench.has_modifications():
            prompt=QMessageBox(self)
            prompt.setWindowTitle('放弃预编辑改动')
            prompt.setIcon(QMessageBox.Question)
            prompt.setTextFormat(Qt.PlainText)
            prompt.setText('当前已有预编辑或勾选改动，确定放弃并关闭吗？\n原 Excel 和 ZIP 文件不会被修改。')
            discard=prompt.addButton('放弃修改',QMessageBox.DestructiveRole)
            keep=prompt.addButton('继续编辑',QMessageBox.RejectRole)
            prompt.setDefaultButton(keep)
            prompt.setEscapeButton(keep)
            prompt.exec()
            if prompt.clickedButton()!=discard:
                return
            self._confirmed_discard=True
        super().reject()

    def selected_items(self):
        if self.workbench is not None:
            return self.workbench.apply_all()
        for r,item in enumerate(self.items):
            item.selected=self.table.item(r,0).checkState()==Qt.Checked
            if item.kind=='product': item.external_id=self.table.item(r,1).text().strip(); item.title=self.table.item(r,2).text()
        return self.items

class LibraryWidget(QWidget):
    def __init__(self,runtime):
        super().__init__(); self.runtime=runtime; self.service=Library(runtime)
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='library-io'); self.future=None; self.callback=None
        self.timer=QTimer(self); self.timer.setInterval(40); self.timer.timeout.connect(self.poll)
        self.products=[];self.notes=[];self.product_paths={};self.versions=[];self.version_paths=[];self.detail_generation=0
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
        self.shop=QLabel(); self.shop.setTextFormat(Qt.PlainText);self.shop.setMaximumWidth(180);self.shop.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.tracks=QComboBox()
        self.search=QLineEdit();self.search.setPlaceholderText('名称、ID 或正文')
        self.tabs=QTabWidget()
        product=QWidget();pv=QVBoxLayout(product);pt=QHBoxLayout();pv.addLayout(pt)
        button('新增商品',self.new_product,pt);button('编辑选中商品',self.edit_product,pt)
        self.delete_product_button=button('删除选中商品',self.delete_product,pt)
        self.delete_product_button.setEnabled(False)
        button('导入商品 Excel',self.import_product_excel,pt)
        pt.addStretch()
        self.product_count=QLabel('当前赛道共 0 件商品');pt.addWidget(self.product_count)
        split=QSplitter();pv.addWidget(split,1);self.product_list=QListWidget();self.product_list.setIconSize(QSize(80,80));split.addWidget(self.product_list)
        self.product_list.setItemDelegate(ProductDelegate(self.product_list, strip=True))
        self.product_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail=QWidget();dv=QVBoxLayout(detail);self.product_detail=QLabel('先创建赛道，再添加商品。');self.product_detail.setWordWrap(True);self.product_detail.setTextFormat(Qt.PlainText);dv.addWidget(self.product_detail)
        self.product_gallery=Gallery();dv.addWidget(self.product_gallery);split.addWidget(detail);split.setSizes([470,570]);self.tabs.addTab(product,'商品库')
        note=QWidget();nv=QVBoxLayout(note);nt=QHBoxLayout();nv.addLayout(nt)
        button('导入对标笔记（Excel + ZIP）',self.import_notes,nt)
        button('全选当前列表',lambda:self.check_notes(True),nt)
        button('清空勾选',lambda:self.check_notes(False),nt)
        self.delete_notes_button=button('删除勾选笔记',self.delete_notes,nt);nt.addStretch()
        self.note_count=QLabel('当前赛道共 0 篇笔记 · 已勾选 0 篇');nt.addWidget(self.note_count)
        nv.addWidget(QLabel('这里只显示当前赛道的对标笔记。删除笔记时可一并删除关联任务。'))
        ns=QSplitter();nv.addWidget(ns,1);self.note_list=QListWidget();ns.addWidget(self.note_list)
        nd=QWidget();ndv=QVBoxLayout(nd);self.version=QComboBox();ndv.addWidget(self.version)
        actions=QHBoxLayout();ndv.addLayout(actions)
        self.edit_note_button=button('编辑笔记',self.edit_note,actions)
        self.restore_note_button=button('恢复此版本',self.restore_note,actions);actions.addStretch()
        self.start_creation_button = button('开始创作', self.start_note_creation, actions)
        self.start_creation_button.setToolTip('使用笔记的最新版本，为内容制作中当前选中的商品创建任务。')
        self.start_creation_button.setEnabled(False)
        form=QFormLayout();ndv.addLayout(form,1)
        self.note_title=QLineEdit();self.note_text=QPlainTextEdit();self.note_topics=QPlainTextEdit();self.note_link=QLineEdit()
        self.note_topics.setMaximumHeight(90)
        self.note_sampling={};self.sampling_buttons={};self.sampling_labels={}
        for label,field in [('标题',self.note_title),('正文',self.note_text),('标签',self.note_topics),('来源',self.note_link)]:
            field.setReadOnly(True);field.setAccessibleName(label)
            key={'标题':'title','正文':'body'}.get(label)
            if key:
                row=QWidget();line=QHBoxLayout(row);line.setContentsMargins(0,0,0,0);line.addWidget(field,1)
                controls=QVBoxLayout();line.addLayout(controls)
                hint=QLabel();hint.setTextFormat(Qt.PlainText);controls.addWidget(hint)
                action=QPushButton('移出随机池');action.setAccessibleName(label+'随机资格')
                action.setToolTip('仅影响本篇的后续随机；保留原文、历史版本和已有任务。')
                action.clicked.connect(lambda checked=False,f=key:self.toggle_sampling(f))
                controls.addWidget(action);controls.addStretch()
                self.sampling_buttons[key]=action;self.sampling_labels[key]=hint;form.addRow(label,row)
            else:form.addRow(label,field)
        self.note_warning=QLabel();self.note_warning.setWordWrap(True);self.note_warning.setTextFormat(Qt.PlainText);ndv.addWidget(self.note_warning)
        self.note_gallery=Gallery();ndv.addWidget(self.note_gallery)
        self.note_gallery.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.note_gallery.setAccessibleName('笔记原图')
        removal_controls = QHBoxLayout()
        ndv.addLayout(removal_controls)
        self.remove_source_button=button('永久删除素材…',self.remove_source_materials,removal_controls)
        self.note_image_selection_hint = QLabel()
        self.note_image_selection_hint.setWordWrap(True)
        removal_controls.addWidget(self.note_image_selection_hint, 1)
        self.remove_source_button.setEnabled(False)
        self.source_removal_status=StatusHint()
        ndv.addWidget(self.source_removal_status)
        self.note_gallery.itemSelectionChanged.connect(self.update_source_removal)
        ns.addWidget(nd);ns.setSizes([400,640]);self.tabs.addTab(note,'对标笔记')
        from .production_ui import ProductionWidget
        self.production=ProductionWidget(self);self.tabs.addTab(self.production,'制作与图文编排')
        from .operation_log_ui import OperationLogWidget
        self.operation_log=OperationLogWidget(self);self.tabs.addTab(self.operation_log,'操作日志')
        settings=QWidget();sv=QVBoxLayout(settings);self.path_label=QLabel();self.path_label.setWordWrap(True);sv.addWidget(self.path_label)
        sv.addWidget(QLabel('完整备份包含商品、笔记、图片及关联关系。恢复到新目录后可以切换使用。'))
        button('创建完整备份',self.backup,sv);button('从备份恢复到新目录',self.restore,sv);button('切换数据目录',self.switch_directory,sv);button('检查素材完整性',self.audit,sv);sv.addStretch();self.tabs.addTab(settings,'数据与备份')
        self.build_navigation(layout, product, note, settings)
        self.status=StatusHint('正在读取资料…');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.tracks.currentIndexChanged.connect(self.refresh);self.search.textChanged.connect(self.render_lists)
        self.product_list.currentRowChanged.connect(self.show_product);self.product_list.itemDoubleClicked.connect(self.edit_product)
        self.note_list.currentRowChanged.connect(self.show_note);self.version.currentIndexChanged.connect(self.show_version)
        self.note_list.itemChanged.connect(self.update_note_count)
        self.refresh_all()

    def build_navigation(self, layout, product, note, settings):
        from .navigation_ui import WorkspaceNavigation
        def page(text):
            widget=QWidget(); box=QVBoxLayout(widget); box.setContentsMargins(20,20,20,20);box.setSpacing(16)
            hint=QLabel(text);hint.setWordWrap(True);box.addWidget(hint)
            return widget,box
        tracks,tv=page('赛道用于区分商品、参考笔记和任务。切换入口始终保留在右上方。')
        actions=QHBoxLayout();tv.addLayout(actions)
        button('新建赛道',self.add_track,actions)
        self.rename_track_button=button('重命名',self.rename_track,actions)
        self.delete_track_button=button('删除赛道',self.delete_track,actions)
        self.switch_track_button=button('切换赛道',self.select_managed_track,actions);actions.addStretch()
        self.track_list=QTableWidget(0,5);self.track_list.setHorizontalHeaderLabels(['赛道名称','商品数','对标笔记数','任务数','状态'])
        self.track_list.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.track_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.track_list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.track_list.verticalHeader().hide();self.track_list.verticalHeader().setDefaultSectionSize(44)
        self.track_list.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.track_list.horizontalHeader().setMinimumSectionSize(100)
        self.track_list.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        for col in range(1,5):self.track_list.horizontalHeader().setSectionResizeMode(col,QHeaderView.ResizeToContents)
        self.track_list.setShowGrid(False);self.track_list.setAlternatingRowColors(True)
        self.track_list.setStyleSheet('QTableWidget { border: 1px solid #dce3ed; } QTableWidget::item:selected { background: #e8f0ff; color: #172b4d; }')
        tv.addWidget(self.track_list,1)
        self.track_hint=QLabel('选中一行后可重命名、删除或切换；只有空赛道可以删除。');tv.addWidget(self.track_hint)
        self.track_list.itemSelectionChanged.connect(self.update_track_actions)
        self.track_list.itemDoubleClicked.connect(self.select_managed_track)
        self.tabs.addTab(tracks,'管理赛道')
        from .production_layout import ProductionPlanWidget
        from .topic_ui import TopicLibrary
        self.topic_library=TopicLibrary(self);self.tabs.addTab(self.topic_library,'话题库')
        plan=ProductionPlanWidget(self.production);self.plan_form=plan
        from .publication_history_ui import PublicationHistoryWidget
        self.publication_history=PublicationHistoryWidget(self);self.tabs.addTab(self.publication_history,'发布记录')
        from .qianfan_ui import QianfanWidget
        self.qianfan = QianfanWidget(self)
        self.tabs.addTab(self.qianfan, '商品笔记')
        from .qianfan_ads_ui import QianfanAdsWidget
        self.qianfan_ads = QianfanAdsWidget(self)
        self.tabs.addTab(self.qianfan_ads, '推广计划')
        from .qianfan_featured_ui import FeaturedNotesWidget
        self.qianfan_featured = FeaturedNotesWidget(self)
        self.tabs.addTab(self.qianfan_featured, '商品精选笔记')
        general=QWidget();gv=QVBoxLayout(general);gv.setContentsMargins(20,20,20,20);gv.setSpacing(16)
        def setting_card(title, description):
            card=QFrame();card.setObjectName('workspaceCard');card.setMaximumWidth(720)
            cv=QVBoxLayout(card);cv.setContentsMargins(20,18,20,18);cv.setSpacing(10)
            heading=QLabel(title);heading.setObjectName('sectionHeading');cv.addWidget(heading)
            desc=QLabel(description);desc.setObjectName('muted');desc.setWordWrap(True);cv.addWidget(desc)
            return card,cv
        shop_card,shop_v=setting_card('店铺名称','用于本地资料管理，修改后会同步显示在窗口右上方。')
        shop_row=QHBoxLayout();shop_row.setSpacing(12)
        shop_prefix=QLabel('当前店铺：');shop_prefix.setObjectName('muted');shop_row.addWidget(shop_prefix)
        self.shop_name=QLabel();self.shop_name.setTextFormat(Qt.PlainText);self.shop_name.setStyleSheet('font-weight: 600; color: #1D3A34;')
        shop_row.addWidget(self.shop_name);shop_row.addStretch()
        button('修改店铺名称',self.rename_shop,shop_row)
        shop_v.addLayout(shop_row);gv.addWidget(shop_card)
        phone_card,phone_v=setting_card('手机分发账号','管理各部手机的同步目录、Live 实况格式以及绑定的小红书发布账号。')
        phone_row=QHBoxLayout()
        button('手机分发账号', self.manage_mobile_accounts, phone_row);phone_row.addStretch()
        phone_v.addLayout(phone_row);gv.addWidget(phone_card)
        avoid_card,avoid_v=setting_card('随机取材避重','新建笔记或随机更换标题、正文、图片组时，当前赛道最近 N 篇内优先不重复抽到同一参考笔记；素材不足时自动回退到最久未使用的来源。设为 0 可关闭避重。')
        avoid_row=QHBoxLayout();avoid_row.setSpacing(12)
        avoid_label=QLabel('同赛道避重篇数：');avoid_label.setObjectName('muted');avoid_row.addWidget(avoid_label)
        self.recent_avoid_spin=QSpinBox();self.recent_avoid_spin.setRange(0,100);self.recent_avoid_spin.setSuffix(' 篇')
        self.recent_avoid_spin.setAccessibleName('取材避重篇数');avoid_label.setBuddy(self.recent_avoid_spin)
        avoid_row.addWidget(self.recent_avoid_spin)
        button('保存',self.save_recent_avoid_setting,avoid_row)
        self.recent_avoid_hint=QLabel();self.recent_avoid_hint.setObjectName('muted');avoid_row.addWidget(self.recent_avoid_hint,1)
        avoid_v.addLayout(avoid_row);gv.addWidget(avoid_card)
        self.sync_recent_avoid_setting()
        gv.addStretch();self.tabs.addTab(general,'通用设置')
        ai=QWidget();ai_v=QVBoxLayout(ai);ai_v.setContentsMargins(20,20,20,20);ai_v.setSpacing(16)
        img_card,img_v=setting_card('本地图片处理与溯源检测','配置去暗水印工具路径、检测参数及相关本地媒体服务。')
        img_row=QHBoxLayout()
        button('图片处理配置',self.production.processing.settings_dialog,img_row);img_row.addStretch()
        img_v.addLayout(img_row);ai_v.addWidget(img_card);ai_v.addStretch()
        self.tabs.addTab(ai,'AI 与图片处理配置')
        from .mobile_distribution import MobileDistribution
        from .mobile_distribution_ui import MobileAccountsWidget
        self.mobile_accounts = MobileAccountsWidget(self, MobileDistribution(self.service))
        self.tabs.addTab(self.mobile_accounts, '账号管理')
        from .peer_collection_ui import PeerCollectionController
        self.peer_collection = PeerCollectionController(self)
        for peer_name, peer_widget in self.peer_collection.pages.items():
            self.tabs.addTab(peer_widget, peer_name)
        nav_pages = {
            **self.peer_collection.pages,
            '商品库':product,'对标笔记':note,'话题库':self.topic_library,'管理赛道':tracks,
            '账号管理':self.mobile_accounts,
            '任务编排':self.production,'商品笔记':self.qianfan,'商品精选笔记':self.qianfan_featured,
            '推广计划':self.qianfan_ads,'发布记录':self.publication_history,'通用设置':general,
            'AI 与图片处理配置':ai,'数据与备份':settings,'操作日志':self.operation_log,
        }
        self.navigation=WorkspaceNavigation(self, nav_pages)
        layout.addWidget(self.navigation,1)
        self.processing_footer=QWidget();footer=QHBoxLayout(self.processing_footer)
        footer.setContentsMargins(24,8,24,8)
        self.processing_footer_text=QLabel();self.processing_footer_text.setWordWrap(True)
        self.processing_footer_text.setTextFormat(Qt.PlainText);footer.addWidget(self.processing_footer_text,1)
        button('返回图片处理',lambda:self.navigate('任务编排'),footer)
        self.processing_footer_stop=button('停止后续',self.stop_processing,footer)
        layout.addWidget(self.processing_footer);self.processing_footer.hide()

    def manage_mobile_accounts(self):
        self.navigate('账号管理')

    def refresh_mobile_accounts(self):
        from .mobile_distribution import MobileDistribution
        if self.mobile_accounts.service.library is not self.service:
            self.mobile_accounts.service = MobileDistribution(self.service)
            self.mobile_accounts.feedback.clear()
        self.mobile_accounts.refresh()

    def update_processing_footer(self):
        if not hasattr(self,'processing_footer'):return
        if getattr(getattr(self, 'navigation', None), 'current', None) == '任务编排':
            self.processing_footer.hide()
            return
        flow=getattr(self.production,'content_flow',None)
        codex=getattr(flow,'panel',None)
        if codex and (codex.bulk.running or codex.bulk.enabled or flow.local_queue.running
                      or flow.local_queue.pending and not flow.local_queue.paused
                      and any(item['state'] == 'queued' for item in flow.local_queue.items)):
            from .pipeline_status_bar import queue_counts
            self.processing_footer.show()
            self.processing_footer_text.setText('后台运行中：' + queue_counts(codex.bulk, flow.local_queue))
            self.processing_footer_stop.setText('返回任务编排')
            self.processing_footer_stop.setEnabled(True)
            return
        if codex and (codex.runtime.running or codex.queue):
            self.processing_footer.show();self.processing_footer_text.setText(codex.status_label.text())
            self.processing_footer_stop.setText('停止 Codex');self.processing_footer_stop.setEnabled(not codex.runtime.reason)
            return
        panel=self.production.processing
        self.processing_footer.setVisible(panel.running)
        self.processing_footer_text.setText(panel.progress.text() or '图片处理中…')
        self.processing_footer_stop.setEnabled(panel.stop_button.isEnabled())
        self.processing_footer_stop.setText(panel.stop_button.text())

    def stop_processing(self):
        codex=self.production.content_flow.panel
        if self.processing_footer_stop.text() == '返回任务编排':self.navigate('任务编排')
        elif codex.runtime.running or codex.queue:codex.stop()
        else:self.production.processing.stop_queue()

    def navigate(self, name):
        return self.navigation.navigate(name)

    def set_navigation_enabled(self, enabled):
        for widget in self.navigation.controls: widget.setEnabled(enabled)

    def sync_track_list(self):
        for i in range(self.track_list.rowCount()):
            active=self.track_list.item(i,0).data(Qt.UserRole)==self.current_track()
            self.track_list.item(i,4).setText('当前使用' if active else '—')
        self.update_track_actions()

    def selected_managed_track(self):
        row=self.track_list.currentRow()
        return self.track_list.item(row,0) if row>=0 else None

    def update_track_actions(self):
        item=self.selected_managed_track()
        self.rename_track_button.setEnabled(item is not None)
        self.delete_track_button.setEnabled(item is not None)
        self.switch_track_button.setEnabled(item is not None and item.data(Qt.UserRole)!=self.current_track())

    def render_tracks(self, records):
        old=self.selected_managed_track()
        selected=old.data(Qt.UserRole) if old else self.current_track()
        self.track_list.setRowCount(0)
        for record in records:
            row=self.track_list.rowCount();self.track_list.insertRow(row)
            for col,value in enumerate((record['name'],record['products'],record['notes'],record['tasks'],'')):
                item=QTableWidgetItem(str(value));self.track_list.setItem(row,col,item)
                if col in (1,2,3):item.setTextAlignment(Qt.AlignCenter)
            self.track_list.item(row,0).setData(Qt.UserRole,record['id'])
            if record['id']==selected:self.track_list.setCurrentCell(row,0)
        self.sync_track_list()
        if self.track_list.currentRow()<0 and records:
            row=next((i for i,r in enumerate(records) if r['id']==self.current_track()),0)
            self.track_list.setCurrentCell(row,0)
        self.track_hint.setText('选中一行后可重命名、删除或切换；只有空赛道可以删除。' if records else '暂无赛道，请点击“新建赛道”。')

    def refresh_managed_tracks(self):
        if self.future is None:self.render_tracks(self.service.track_overview())

    def select_managed_track(self,*_):
        if self.future is not None:return
        item=self.selected_managed_track()
        if item:self.tracks.setCurrentIndex(self.tracks.findData(item.data(Qt.UserRole)))

    def open_plan(self):
        if self.navigate('任务编排'):self.production.new_plan()

    def busy(self,work,callback=None,on_error=None,controls=None,operation=''):
        if self.future is not None: return False
        if not self.production.flush_copy(): return False
        self.busy_controls = [(widget, widget.isEnabled()) for widget in controls] if controls is not None else []
        if controls is None: self.set_navigation_enabled(False);self.tabs.setEnabled(False);self.tracks.setEnabled(False)
        else:
            for widget, _ in self.busy_controls: widget.setEnabled(False)
        self.status.setText('正在处理，请稍候…');self.callback=callback;self.error_callback=on_error
        self.operation=operation
        self.future=self.pool.submit(work);self.timer.start()
        return True
    def poll(self):
        if self.future is None or not self.future.done(): return
        future=self.future; callback=self.callback;error_callback=self.error_callback;self.future=None;self.callback=None;self.timer.stop()
        operation=self.operation
        # Restore this operation's controls before a callback starts another operation.
        for widget, enabled in self.busy_controls: widget.setEnabled(enabled)
        self.busy_controls = []
        try:
            value=future.result(); self.status.clear()
            if operation:
                from .operation_log import OperationLog
                OperationLog(self.runtime.db).record('资料管理',operation,'已完成')
            if callback: callback(value)
        except Exception as exc:
            self.status.clear()
            from .operation_log import OperationLog
            OperationLog(self.runtime.db).record('资料管理',operation or '操作未完成',str(exc),level='错误')
            if error_callback:error_callback(exc)
            else:QMessageBox.warning(self,'操作未完成',str(exc))
        finally:
            if self.future is None:
                self.tabs.setEnabled(True);self.tracks.setEnabled(True);self.set_navigation_enabled(True)
    def current_track(self): return self.tracks.currentData()
    def require_track(self):
        track=self.current_track()
        if not track: QMessageBox.information(self,'选择赛道','请先新建并选择一个赛道。')
        return track
    def refresh_all(self,selected=None):
        def finish(data):
            old=selected or self.current_track();self.shop.setText(data['shop']['name']);self.shop.setToolTip(data['shop']['name'])
            self.tracks.blockSignals(True);self.tracks.clear()
            for track in data['tracks']: self.tracks.addItem(track['name'],track['id'])
            self.shop_name.setText(data['shop']['name'])
            self.sync_recent_avoid_setting()
            i=self.tracks.findData(old)
            if i>=0:self.tracks.setCurrentIndex(i)
            self.render_tracks(data['tracks'])
            self.tracks.blockSignals(False);self.sync_track_list();self.path_label.setText('当前数据目录：\n'+str(self.runtime.root));self.refresh()
        self.busy(self.service.overview,finish)
    def refresh(self,*args,pipeline_note=None):
        if not self.production.flush_copy():
            with QSignalBlocker(self.tracks): self.tracks.setCurrentIndex(self.tracks.findData(self.production.copy.track))
            return
        track=self.current_track()
        if hasattr(self,'topic_library'):self.topic_library.refresh()
        if hasattr(self,'peer_collection'):self.peer_collection.refresh_all_pages()
        self.publication_history.ensure_context()
        self.sync_track_list()
        self.production.clear()
        self.products=[];self.notes=[];self.product_paths={};self.render_lists()
        if not track:
            self.status.setText('请到“资料管理 → 管理赛道”新建赛道，例如耳饰或项链。');return
        def load():
            products=self.service.list_products(track);notes=self.service.list_notes(track)
            return products,notes,{p['id']:self.service.paths(p['images']) for p in products}
        def finish(value):
            self.products,self.notes,self.product_paths=value;self.render_lists()
            self.status.clear()
            self.production.reload(pipeline_note=pipeline_note)
        self.busy(load,finish)
    def render_lists(self,*args):
        # Clear/populate without selection signals starting a load for an outgoing item.
        product_blocker=QSignalBlocker(self.product_list)
        note_blocker=QSignalBlocker(self.note_list)
        text=self.search.text().strip().casefold(); self.product_list.clear();self.note_list.clear()
        self.delete_product_button.setEnabled(False)
        self.product_detail.setText('选择商品查看资料。');self.product_gallery.clear()
        self.clear_note_detail()
        for p in self.products:
            if text and text not in (p['external_id']+' '+p['name']+' '+p['features']).casefold():continue
            item=QListWidgetItem((p['name'] or '未命名商品')+'\nID：'+p['external_id'])
            paths=self.service.product_preview_paths(p, self.product_paths.get(p['id'],[]))
            item.setData(PRODUCT_ROLE, dict(name=p['name'],external_id=p['external_id'],paths=[str(path) for path in paths]))
            item.setToolTip((p['name'] or '未命名商品')+'\nID：'+p['external_id']+f'\n共 {len(paths)} 张图片；选中后在右侧查看全部图片')
            item.setData(Qt.UserRole,p);self.product_list.addItem(item)
        self.product_count.setText(f'当前赛道共 {len(self.products)} 件商品'+(f' · 搜索结果 {self.product_list.count()} 件' if text else ''))
        for n in self.notes:
            if text and text not in (n['external_id']+' '+n['title']+' '+n['body']).casefold():continue
            warnings=json.loads(n['warnings']);label=n['title'] or '无标题'
            item=QListWidgetItem(label+'\n'+str(len(json.loads(n['images'])))+' 张图片'+(' · 有缺失项' if warnings else ''))
            item.setData(Qt.UserRole,n);item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked);self.note_list.addItem(item)
        self.update_note_count()

    def update_note_count(self, *_):
        checked=sum(self.note_list.item(i).checkState()==Qt.Checked for i in range(self.note_list.count()))
        filtered=f' · 搜索结果 {self.note_list.count()} 篇' if self.search.text().strip() else ''
        self.note_count.setText(f'当前赛道共 {len(self.notes)} 篇笔记'+filtered+f' · 已勾选 {checked} 篇')

    def show_product(self,*args):
        item=self.product_list.currentItem()
        self.delete_product_button.setEnabled(item is not None)
        if not item:return
        p=item.data(Qt.UserRole)
        from .qianfan_products import gallery_paths
        catalog = gallery_paths(self.service, p['id'])
        paths = list(dict.fromkeys([*catalog, *self.product_paths.get(p['id'], [])]))
        summary = f'\n千帆主图：{len(catalog)} 张' if catalog else ''
        self.product_detail.setText((p['name'] or '未命名商品')+'\n商品 ID：'+p['external_id']+summary+'\n\n特征：'+p['features']+'\n规格：'+p['specs'])
        self.product_gallery.set_images(paths)
    def clear_note_detail(self):
        self.detail_generation+=1
        self.versions=[];self.version_paths=[]
        blocker=QSignalBlocker(self.version)
        self.version.clear();self.note_text.clear();self.note_gallery.clear()
        self.note_title.clear();self.note_topics.clear();self.note_link.clear();self.note_warning.clear()
        self.edit_note_button.setEnabled(False);self.restore_note_button.setEnabled(False)
        self.start_creation_button.setEnabled(False)
        self.update_source_removal()
        self.source_removal_status.clear()
        self.note_sampling={}
        for field,control in self.sampling_buttons.items():
            control.setEnabled(False);self.sampling_labels[field].clear()

    def check_notes(self, checked):
        for i in range(self.note_list.count()):
            self.note_list.item(i).setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def delete_notes(self):
        if self.future is not None:return
        records=[self.note_list.item(i).data(Qt.UserRole) for i in range(self.note_list.count())
                 if self.note_list.item(i).checkState()==Qt.Checked]
        if not records:self.status.setText('请先勾选要删除的对标笔记。');return
        track=self.current_track();keys=[r['id'] for r in records]
        tasks=self.service.linked_note_tasks(keys)
        prompt=QMessageBox(self);prompt.setWindowTitle('删除对标笔记');prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText(f'确定删除 {len(keys)} 篇对标笔记及全部历史版本？\n\n'+
                       '\n'.join((r['title'] or '无标题') for r in records[:8])+
                       (f'\n\n同时删除 {len(tasks)} 个关联任务及本地制作和发布记录，详见下方。'
                        '\n图片文件和小红书上的帖子会保留。' if tasks else '\n\n图片文件和原始导入文件会保留。')+
                       '\n已删除的笔记会记为「曾剔除」，后续再次导入时将自动跳过（可在导入预览的「曾剔除」中重新勾选恢复）。'+
                       '\n删除后无法直接撤销。')
        details='\n'.join(r['external_id']+' · '+(r['title'] or '无标题') for r in records)
        if tasks:
            details+='\n\n关联任务\n'+'\n'.join(t['id'][:8]+' · '+(t['title'] or '未填写标题') for t in tasks)
        prompt.setDetailedText(details)
        yes=prompt.addButton('删除笔记及任务' if tasks else '删除笔记',QMessageBox.AcceptRole)
        cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel);prompt.exec()
        if prompt.clickedButton()!=yes:return
        def success(count):
            self.refresh()
            if tasks:
                self.qianfan.refresh()
                if self.publication_history.isVisible():self.publication_history.refresh()
            message=f'已删除 {count} 篇对标笔记'
            if tasks:
                message+=f'和 {len(tasks)} 个关联任务'
            QMessageBox.information(self,'删除完成',message+'。')
        self.busy(lambda:self.service.delete_notes(track,keys,confirmed_tasks=[t['id'] for t in tasks]),
                  success,operation='删除对标笔记')

    def locate_note_source(self, note_id, version, *, field=None, asset=None, loaded=None):
        if self.future is not None or (self.navigation.current != '对标笔记' and not self.navigate('对标笔记')):
            return
        self.search.clear()
        for row in range(self.note_list.count()):
            item = self.note_list.item(row)
            if item.data(Qt.UserRole)['id'] == note_id:
                with QSignalBlocker(self.note_list):
                    self.note_list.setCurrentRow(row)
                self.note_list.scrollToItem(item)
                self.show_note(source_version=version, source_field=field, source_asset=asset, loaded=loaded)
                return
        self.status.setText('当前资料库找不到这篇来源笔记。')

    def show_note(self,*args,source_version=None,source_field=None,source_asset=None,loaded=None):
        self.clear_note_detail()
        item=self.note_list.currentItem()
        if not item:return
        record=item.data(Qt.UserRole)
        track=self.current_track()
        if record['track_id']!=track:return
        key=record['id'];generation=self.detail_generation
        def focus_source(widget):
            if generation==self.detail_generation and self.navigation.current=='对标笔记':
                widget.setFocus()

        def work():
            versions=self.service.note_versions(key)
            return versions,[self.service.paths(v['images']) for v in versions],self.service.sampling_state(track,key)
        def finish(data):
            current=self.note_list.currentItem()
            if (generation!=self.detail_generation or track!=self.current_track()
                    or current is None or current.data(Qt.UserRole)['id']!=key):return
            self.versions,self.version_paths,self.note_sampling=data;self.version.blockSignals(True);self.version.clear()
            for i,v in enumerate(self.versions):self.version.addItem(('最新版本' if i==0 else '历史版本')+' · '+v['created'][:19])
            if source_version:
                index = next((i for i, v in enumerate(self.versions) if v['id']==source_version), -1)
                self.version.setCurrentIndex(index)
            self.version.blockSignals(False);self.show_version()
            if source_version and self.version.currentIndex() < 0:
                self.status.setText('当前资料库找不到这个来源版本。')
            elif source_asset and self.version.currentIndex() >= 0:
                assets = json.loads(self.versions[self.version.currentIndex()]['images'])
                if source_asset in assets:
                    self.note_gallery.setCurrentRow(assets.index(source_asset))
                    self.note_gallery.scrollToItem(self.note_gallery.currentItem())
                    QTimer.singleShot(0, lambda: focus_source(self.note_gallery))
                else:
                    self.status.setText('这张来源图已从资料库移除。')
            elif source_field:
                editor = self.note_title if source_field == 'title' else self.note_text
                QTimer.singleShot(0, lambda: focus_source(editor))
                if source_field == 'title':
                    editor.selectAll()
                else:
                    editor.moveCursor(QTextCursor.Start)
        if loaded is None:
            self.busy(work,finish)
        else:
            finish(loaded)
    def show_version(self,*args):
        i=self.version.currentIndex()
        if not 0<=i<len(self.versions):return
        v=self.versions[i]; warnings=json.loads(v['warnings'])
        self.note_title.setText(v['title']);self.note_text.setPlainText(v['body'].replace('\\n','\n'))
        self.note_topics.setPlainText(v['topics']);self.note_link.setText(v['link'])
        self.note_warning.setText('需核对：'+'；'.join(warnings) if warnings else '')
        self.edit_note_button.setEnabled(i==0);self.restore_note_button.setEnabled(i>0)
        self.start_creation_button.setEnabled(i == 0)
        for field,control in self.sampling_buttons.items():
            enabled=self.note_sampling.get(field,{}).get('enabled',True)
            control.setText('移出随机池' if enabled else '恢复随机');control.setEnabled(i==0)
            self.sampling_labels[field].setText('参与随机' if enabled else '已移出随机池')
        self.note_gallery.set_images(self.version_paths[i])
        self.update_source_removal()

    def start_note_creation(self):
        if self.future is not None or self.version.currentIndex() != 0 or not self.versions:
            return
        track = self.current_track()
        product = self.production.products.currentData()
        if not product:
            self.status.setText('当前赛道还没有商品，请先到商品库添加商品。')
            return
        version = self.versions[0]['id']

        def done(keys):
            if self.navigate('任务编排'):
                self.production.creation_finished(keys, product_id=product)

        controls = [self.start_creation_button, self.note_list, self.version, self.search,
                    self.tracks, *self.navigation.controls]
        self.busy(lambda: self.production.service.create_from_note(track, product, version), done,
                  lambda exc: self.status.setText(f'创建任务失败：{exc}'), controls=controls)

    def update_source_removal(self, *_):
        index = self.version.currentIndex()
        version = self.versions[index] if 0 <= index < len(self.versions) else None
        count = len(self.note_gallery.selectedItems())
        self.note_image_selection_hint.setVisible(bool(self.note_gallery.count()))
        self.note_image_selection_hint.setText(
            (f'已选 {count} 张。' if count else '') + '按住 Ctrl 多选，按住 Shift 连选。')
        self.remove_source_button.setEnabled(bool(version and (
            version['title'].strip() or version['body'].strip() or count)))

    def remove_source_materials(self):
        index = self.version.currentIndex()
        if self.future is not None or not 0 <= index < len(self.versions) or not self.production.flush_copy():
            return
        version = self.versions[index]
        images = json.loads(version['images'])
        selected_assets = {images[item.row()] for item in self.note_gallery.selectedIndexes()
                           if 0 <= item.row() < len(images)}
        rows = [row for row, asset in enumerate(images) if asset in selected_assets]
        image_label = f'选中的原图（第 {rows[0]+1} 张）' if len(rows) == 1 else (
            f'原图（共 {len(rows)} 张，第 ' + '、'.join(str(row+1) for row in rows) + ' 张）')
        dialog = QDialog(self)
        dialog.setWindowTitle('永久删除素材')
        layout = QVBoxLayout(dialog)
        checks = {}
        labels = {'title': '标题', 'body': '正文',
                  'images': image_label if selected_assets else '原图（请先在图片列表中选择）'}
        for field in ('title', 'body', 'images'):
            check = QCheckBox(labels[field])
            check.setEnabled(bool(selected_assets if field == 'images' else version[field].strip()))
            checks[field] = check
            layout.addWidget(check)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        next_button = buttons.button(QDialogButtonBox.Ok)
        next_button.setText('核对删除范围…')
        next_button.setEnabled(False)
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        for check in checks.values():
            check.toggled.connect(lambda: next_button.setEnabled(any(item.isChecked() for item in checks.values())))
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        fields = {field: version[field] for field in ('title', 'body') if checks[field].isChecked()}
        assets = selected_assets if checks['images'].isChecked() else ()
        track, key, version_id = self.current_track(), version['note_id'], version['id']
        service = self.service

        def confirm(plan):
            tasks = [task for task in plan['tasks'] if task['category'] == '制作中']
            names = '、'.join(labels[field] for field in plan['versions'])
            lines = [f"{task['title'] or '未填写标题'} · {task['id'][:8]}" for task in tasks]
            prompt = QMessageBox(QMessageBox.Warning, '确认永久删除素材',
                f'将永久删除「{version["title"] or "未命名笔记"}」的{names}，'
                f'并删除 {len(tasks)} 个引用所选素材的制作中任务。此操作无法撤销。', parent=self)
            prompt.setTextFormat(Qt.PlainText)
            if lines:
                prompt.setInformativeText('\n'.join(lines[:5]) + ('\n其余任务见详细信息。' if len(lines) > 5 else ''))
                prompt.setDetailedText('\n'.join(lines))
            remove = prompt.addButton('永久删除', QMessageBox.DestructiveRole)
            cancel = prompt.addButton('取消', QMessageBox.RejectRole)
            prompt.setDefaultButton(cancel)
            prompt.setEscapeButton(cancel)
            prompt.exec()
            if prompt.clickedButton() != remove:
                return

            def work():
                result = service.remove_source_materials(track, key, version_id, fields, assets, confirmed=plan)
                versions = service.note_versions(key)
                detail = versions, [service.paths(v['images']) for v in versions], service.sampling_state(track,key)
                return result, service.list_notes(track), detail

            def done(value):
                (count, failed), self.notes, detail = value
                removed = {task['id'] for task in tasks}
                if self.production.copy.key in removed:
                    self.production.copy.clear_view()
                self.render_lists()
                self.topic_library.refresh()
                self.locate_note_source(key, version_id, loaded=detail)
                self.production.reload()
                self.source_removal_status.success(f'已删除所选素材及 {count} 个制作中任务。'
                                                   + ('部分本地图片文件清理失败。' if failed else ''))

            panel = self.production.content_flow.panel
            if panel.single_draft in {task['id'] for task in tasks} and (panel.runtime.running or panel.queue):
                self.status.setText('关联任务正在处理。请先停止，再重新确认。')
                return
            self.busy(work, done, operation='删除来源素材')

        self.busy(lambda:service.preview_source_material_removal(track,key,version_id,fields,assets), confirm)

    def toggle_sampling(self,field):
        if self.future is not None or self.version.currentIndex()!=0 or not self.versions:return
        track=self.current_track();key=self.versions[0]['note_id']
        enabled=not self.note_sampling[field]['enabled']
        def done(value):
            if track==self.current_track() and self.versions and self.versions[0]['note_id']==key:
                self.note_sampling=value;self.show_version()
            self.status.success(('标题' if field=='title' else '正文')+('已恢复随机。' if enabled else '已移出随机池，原文和已有任务保留。'))
        self.busy(lambda:self.service.set_sampling_enabled(track,key,field,enabled),done,operation='更新随机资格')

    def reload_edited_note(self,key,*,select=True):
        self.notes=self.service.list_notes(self.current_track());self.render_lists()
        self.topic_library.refresh()
        if not select:return
        for row in range(self.note_list.count()):
            if self.note_list.item(row).data(Qt.UserRole)['id']==key:
                self.note_list.setCurrentRow(row);break

    def edit_note(self):
        if self.future is not None or self.version.currentIndex()!=0 or not self.versions:return
        record=dict(self.versions[0]);track=self.current_track();key=record['note_id']
        dialog=NoteEditor(self,record,lambda *values:self.service.save_note(track,key,record['id'],*values))
        if dialog.exec()==QDialog.Accepted:self.reload_edited_note(key)

    def restore_note(self):
        i=self.version.currentIndex()
        if self.future is not None or not 0<i<len(self.versions):return
        record=self.versions[i];latest=self.versions[0]
        if QMessageBox.question(self,'恢复笔记版本','将此版本的标题、正文、标签和来源保存为最新版本？历史版本和已有任务保留。')!=QMessageBox.Yes:return
        try:self.service.save_note(self.current_track(),record['note_id'],latest['id'],*(record[k] for k in ('title','body','topics','link')))
        except Exception as exc:QMessageBox.warning(self,'未恢复',str(exc));return
        self.reload_edited_note(record['note_id'])
    def rename_shop(self):
        name,ok=QInputDialog.getText(self,'店铺名称','名称',text=self.shop.text())
        if ok and self.future is None:self.busy(lambda:self.service.save_shop(name),lambda _:self.refresh_all())
    def sync_recent_avoid_setting(self):
        if not hasattr(self,'recent_avoid_spin'):return
        from .material_sampling import recent_avoid_count
        value=recent_avoid_count(self.service)
        with QSignalBlocker(self.recent_avoid_spin):self.recent_avoid_spin.setValue(value)
        self.recent_avoid_hint.setText(f'当前：近 {value} 篇内优先不重复' if value else '当前：已关闭避重')
    def save_recent_avoid_setting(self):
        from .material_sampling import save_recent_avoid_count
        try:
            value=save_recent_avoid_count(self.service,int(self.recent_avoid_spin.value()))
            self.recent_avoid_hint.setText(f'已保存：近 {value} 篇内优先不重复' if value else '已保存：已关闭避重')
        except Exception as exc:QMessageBox.warning(self,'保存失败',str(exc))
    def add_track(self):
        if self.future is not None:return
        name,ok=QInputDialog.getText(self,'新建赛道','例如：耳饰、项链')
        if ok:self.busy(lambda:self.service.save_track(name),lambda key:self.refresh_all(key))
    def rename_track(self):
        item=self.selected_managed_track()
        if item is None or self.future is not None:return
        track=item.data(Qt.UserRole)
        name,ok=QInputDialog.getText(self,'重命名赛道','名称',text=item.text())
        if ok:self.busy(lambda:self.service.save_track(name,track),lambda _:self.refresh_all())

    def delete_track(self):
        item=self.selected_managed_track()
        if item is None or self.future is not None:return
        track=item.data(Qt.UserRole);name=item.text()
        prompt=QMessageBox(self);prompt.setWindowTitle('删除赛道');prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText);prompt.setText('确定删除赛道“'+name+'”？\n仅空赛道可删除；已有商品、对标笔记或任务会阻止删除。此操作无法直接撤销。')
        yes=prompt.addButton('删除赛道',QMessageBox.AcceptRole);cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel);prompt.exec()
        if prompt.clickedButton()==yes:
            def success(_):
                if self.production.copy.track==track:
                    self.production.copy.clear_view();self.production.copy.track=None
                self.refresh_all()
            self.busy(lambda:self.service.delete_track(track),success,operation='删除赛道 '+name)
    def delete_product(self):
        if self.future is not None:return
        item=self.product_list.currentItem()
        if item is None:return
        record=item.data(Qt.UserRole);track=self.current_track()
        if record['track_id']!=track:return
        prompt=QMessageBox(self)
        prompt.setWindowTitle('删除商品');prompt.setIcon(QMessageBox.Warning)
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText('确定删除以下本地商品资料？\n\n'+(record['name'] or '未命名商品')+
                       '\n商品 ID：'+record['external_id']+
                       '\n\n将删除本软件中的商品记录及商品本地资料。'
                       '\n一并删除该商品独占的商品图和佩戴参考图。共用图片及导入前的源文件保留。'
                       '\n有关联制作任务时将阻止删除。对标笔记保留。删除后无法直接撤销。')
        confirm=prompt.addButton('删除商品',QMessageBox.AcceptRole)
        cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel);prompt.setEscapeButton(cancel)
        prompt.exec()
        if prompt.clickedButton()!=confirm:return
        def success(result):
            self.refresh()
            removed, retained, failed = result
            message = f'商品已从本地商品库删除。已删除 {removed} 张图片。'
            if retained:
                message += f'\n保留 {retained} 张图片。'
            if failed:
                message += '\n以下图片文件未能删除：\n' + '\n'.join(failed)
                QMessageBox.warning(self, '商品已删除，图片清理未完成', message)
            else:
                QMessageBox.information(self, '删除完成', message)
        self.busy(lambda:self.service.delete_product(track,record['id']),success,
                  operation='删除商品 '+record['external_id'])

    def new_product(self):self.edit_product(new=True)
    def edit_product(self,*args,new=False):
        track=self.require_track()
        if not track:return
        item=self.product_list.currentItem();record=None if new else (item.data(Qt.UserRole) if item else None)
        if not new and record is None:return
        dialog=ProductEditor(self,record,self.product_paths.get(record['id'],[]) if record else [])
        def save(payload):
            dialog.setEnabled(False)
            def success(_):
                dialog.setEnabled(True);dialog.accept();self.refresh()
            def failure(exc):
                dialog.setEnabled(True);dialog.error.setText('保存失败：'+str(exc))
            self.busy(lambda:self.service.save_product(track,**payload),success,failure)
        dialog.on_save=save
        dialog.exec()
    def import_products(self):
        track=self.require_track()
        if not track:return
        path=QFileDialog.getExistingDirectory(self,'选择包含商品 ID 子文件夹的目录（也可选单个商品文件夹）')
        if path:self.busy(lambda:self.service.preview(track,'product',path),lambda items:self.confirm_import(track,items))

    def import_product_excel(self):
        track=self.require_track()
        if not track or self.future is not None:return
        path,_=QFileDialog.getOpenFileName(self,'选择商品表格（itemId、商品标题）','','Excel (*.xlsx)')
        if path:self.busy(lambda:self.service.preview(track,'product',path),lambda items:self.confirm_import(track,items))
    def import_notes(self):
        track=self.require_track()
        if not track:return
        workbook,_=QFileDialog.getOpenFileName(self,'第 1 步：选择对标笔记 Excel 表格','','Excel (*.xlsx)')
        if not workbook:return
        attachments,_=QFileDialog.getOpenFileName(self,'第 2 步：选择图片附件 ZIP（无需解压）',str(Path(workbook).parent),'ZIP (*.zip)')
        if attachments:self.busy(lambda:self.service.preview(track,'note',workbook,attachments),lambda items:self.confirm_import(track,items))
    def confirm_import(self,track,items):
        name=self.tracks.itemText(self.tracks.findData(track));dialog=ImportPreview(self,items,name)
        if dialog.exec()!=QDialog.Accepted:return
        selected=dialog.selected_items()
        def finish(report):
            parts = [f"新增 {report['added']} 条"]
            if report['versions']:
                parts.append(f"新增来源版本 {report['versions']} 条")
            parts.append(f"跳过 {report['skipped']} 条")
            message = '，'.join(parts) + '。'
            if report.get('excluded'):
                message += f" 其中已记住剔除 {report['excluded']} 条，后续再次导入将自动跳过。"
            if report.get('sampling_updated'):
                message += f" 另有 {report['sampling_updated']} 条仅更新了随机池设置。"
            if report['failed']:message+='\n\n失败项：\n'+'\n'.join(r['item']+'：'+r['error'] for r in report['failed'])
            QMessageBox.information(self,'导入结果',message);self.refresh()
        self.busy(lambda:self.service.import_items(track,selected),finish)
    def backup(self):
        proposed=str(self.runtime.root/'backups'/('资料库-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.zip'))
        path,_=QFileDialog.getSaveFileName(self,'创建完整备份',proposed,'ZIP (*.zip)')
        if path:self.busy(lambda:self.service.backup(path),lambda result:QMessageBox.information(self,'备份完成',result),operation='完整备份')
    def restore(self):
        archive,_=QFileDialog.getOpenFileName(self,'选择完整备份','','ZIP (*.zip)')
        if not archive:return
        parent=QFileDialog.getExistingDirectory(self,'选择恢复位置（将在其中创建新文件夹）')
        if not parent:return
        target=Path(parent)/('助手恢复-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
        def finish(path):
            if QMessageBox.question(self,'恢复完成','资料已恢复到：\n'+path+'\n\n现在切换到这份资料？')==QMessageBox.Yes:self.use_directory(path)
        self.busy(lambda:Library.restore(archive,target,original_root=self.runtime.root),finish,operation='恢复资料')
    def switch_directory(self):
        path=QFileDialog.getExistingDirectory(self,'选择已有助手数据目录或空目录')
        if path:self.use_directory(path)
    def use_directory(self,path):
        if self.future is not None:return
        flow = self.production.content_flow
        queue = flow.local_queue
        if hasattr(self, 'qianfan_ads') and self.qianfan_ads.running:
            self.status.setText('千帆推广计划正在搭建，请先停止并等待结束后切换资料目录。');return
        if hasattr(self, 'peer_collection') and self.peer_collection.running:
            self.status.setText('批量采集正在进行，请先停止后再切换资料目录。');return
        if self.qianfan_featured.running:
            self.status.setText('商品精选笔记正在处理，请先停止后再切换资料目录。');return
        if self.production.processing.running or queue.running:
            self.status.setText('图片正在处理，请等待完成后切换资料目录。');return
        if flow.panel.codex_running:
            self.status.setText('Codex 正在处理，请先点击停止，等待结束后切换资料目录。');return
        if not queue.suspend_dispatch():
            return
        submitted = False
        try:
            if not self.production.copy.can_leave() or not flow.panel.flush():
                self.status.setText('暂不能切换资料目录：请处理制作页的保存提示，或等待当前 AI 请求结束。')
                return
            if flow.panel.codex_running:
                self.status.setText('Codex 正在处理，请先点击停止，等待结束后切换资料目录。')
                return
            target = Path(path).resolve()
            if target == self.runtime.root:
                return
            if (target/'RESTORE_FAILED.txt').exists():
                QMessageBox.warning(self, '无法切换', '该目录包含失败的恢复记录。')
                return
            if not (target/'xhs.sqlite3').exists() and any(target.iterdir()):
                QMessageBox.warning(self, '无法切换', '请选择已有助手数据目录或空目录。')
                return
            submitted = self.open_data_directory(target, queue)
        finally:
            if not submitted:
                queue.restore_dispatch()

    def open_data_directory(self, target, queue):
        def work():
            new=Runtime(target, settings_path=self.runtime.settings_path)
            try:
                new.db.health().result()
                if new.settings_path is not None:
                    from .storage import write_json
                    write_json(new.settings_path, {'data_dir': str(new.root)})
            except Exception:new.close();raise
            return new
        def finish(new):
            # Persisted successfully before replacing the active library; isolated launches stay session-local.
            self.production.processing.release_engine()
            self.production.skill_workspace.suspend()
            old=self.runtime;self.runtime=new;self.service=Library(new)
            self.production.processing.media.switch_library(self.service)
            copy=self.production.copy;copy.clear_view();copy.track=None;copy.library=self.service
            from .copywriting import Copywriting
            from .production import Production
            copy.service=Copywriting(self.service);copy.production=Production(self.service)
            self.production.clear()
            old.close()
            self.production.skill_workspace.timer.start()
            self.refresh_all()
            if hasattr(self, 'qianfan_ads'):
                self.qianfan_ads.reset_for_library()
            if hasattr(self, 'peer_collection'):
                self.peer_collection.reset_for_library()
            self.qianfan_featured.reset_for_library()
        def failed(error):
            queue.restore_dispatch()
            QMessageBox.warning(self, '操作未完成', str(error))

        return self.busy(work, finish, failed)
    def audit(self):
        def finish(report):
            QMessageBox.information(self,'素材检查',f"损坏或缺失：{len(report['damaged'])} 个\n未登记文件：{len(report['unregistered'])} 个\n未登记文件会保留，不自动删除。"+('\n'+'\n'.join(report['damaged'][:20]) if report['damaged'] else ''))
        self.busy(self.service.audit_assets,finish,operation='素材完整性检查')
    def close_service(self):
        self.qianfan.timer.stop()
        self.qianfan.cancel()
        if hasattr(self, 'qianfan_ads'):
            self.qianfan_ads.shutdown()
        if hasattr(self, 'peer_collection'):
            self.peer_collection.shutdown()
        self.qianfan_featured.shutdown()
        self.production.pipeline_refresh_timer.stop()
        self.production.content_flow.local_queue.shutdown()
        self.production.content_flow.panel.shutdown()
        self.production.skill_workspace.shutdown()
        self.operation_log.shutdown()
        self.production.processing.shutdown()
        self.production.copy.shutdown()
        self.pool.shutdown(wait=True)
        self.runtime.close()
