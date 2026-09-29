"""Small, complete M1 library UI; long operations stay off the Qt thread."""
from .status_hint import StatusHint
import json
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from PySide6.QtCore import Qt, QTimer, QSize, QSignalBlocker
from PySide6.QtGui import QPixmap, QIcon
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,
    QLineEdit,QPlainTextEdit,QListWidget,QListWidgetItem,QTabWidget,QSplitter,QDialog,
    QDialogButtonBox,QFormLayout,QFileDialog,QMessageBox,QInputDialog,QTableWidget,
    QTableWidgetItem,QAbstractItemView,QHeaderView,QScrollArea,QSizePolicy)
from .library import Library
from .importers import ImageInput
from .storage import Runtime


def button(text, slot, layout):
    b=QPushButton(text); b.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed); b.clicked.connect(slot); layout.addWidget(b); return b

class Gallery(QListWidget):
    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode); self.setIconSize(QSize(120,120))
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
        layout.addWidget(QLabel('图片可逐步补充。第一张作为列表主图；双击可放大。'))
        self.gallery=Gallery(); layout.addWidget(self.gallery); self.refresh()
        tools=QHBoxLayout(); layout.addLayout(tools)
        button('添加图片',self.add,tools); button('移除选中',self.remove,tools)
        button('前移',lambda:self.move(-1),tools); button('后移',lambda:self.move(1),tools)
        self.error=QLabel(); self.error.setWordWrap(True); layout.addWidget(self.error)
        self.box=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        self.box.button(QDialogButtonBox.Save).setText('保存商品'); self.box.button(QDialogButtonBox.Cancel).setText('取消')
        self.box.accepted.connect(self.submit); self.box.rejected.connect(self.reject); layout.addWidget(self.box)
    def refresh(self): self.gallery.set_images(self.paths)
    def add(self):
        paths,_=QFileDialog.getOpenFileNames(self,'选择商品图片','','图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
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

class ImportPreview(QDialog):
    def __init__(self,parent,items,track_name):
        super().__init__(parent); self.setWindowTitle('确认导入到：'+track_name); self.resize(1050,600)
        self.items=items; layout=QVBoxLayout(self)
        layout.addWidget(QLabel('勾选需要导入的记录。商品 ID 可双击修改；缺失项会保留提示。原文件不移动。'))
        self.table=QTableWidget(len(items),6); self.table.setHorizontalHeaderLabels(['导入','ID','标题 / 名称','图片数','处理方式','需要核对'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5,QHeaderView.Stretch)
        for r,item in enumerate(items):
            check=QTableWidgetItem(); check.setFlags(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if item.selected else Qt.Unchecked); self.table.setItem(r,0,check)
            for col,text in enumerate([item.external_id,item.title,str(len(item.images)),item.status,'；'.join(item.warnings)],1):
                cell=QTableWidgetItem(text)
                if not (item.kind=='product' and col in (1,2)): cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r,col,cell)
        layout.addWidget(self.table)
        layout.addWidget(QLabel(f'共 {len(items)} 条；相同笔记自动跳过，变化内容保留新来源版本。已有商品不自动覆盖。'))
        box=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText('确认导入'); box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(self.accept);box.rejected.connect(self.reject);layout.addWidget(box)
    def selected_items(self):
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
        button('新增商品',self.new_product,pt);button('编辑选中商品',self.edit_product,pt);button('导入商品 ID 文件夹',self.import_products,pt);pt.addStretch()
        split=QSplitter();pv.addWidget(split,1);self.product_list=QListWidget();self.product_list.setIconSize(QSize(80,80));split.addWidget(self.product_list)
        detail=QWidget();dv=QVBoxLayout(detail);self.product_detail=QLabel('先创建赛道，再添加商品。');self.product_detail.setWordWrap(True);self.product_detail.setTextFormat(Qt.PlainText);dv.addWidget(self.product_detail)
        self.product_gallery=Gallery();dv.addWidget(self.product_gallery);split.addWidget(detail);split.setSizes([470,570]);self.tabs.addTab(product,'商品库')
        note=QWidget();nv=QVBoxLayout(note);nt=QHBoxLayout();nv.addLayout(nt)
        button('导入飞书表格与附件',self.import_notes,nt);nt.addStretch();nv.addWidget(QLabel('参考笔记长期保留，可重复使用。这里只显示当前赛道的资料。'))
        ns=QSplitter();nv.addWidget(ns,1);self.note_list=QListWidget();ns.addWidget(self.note_list)
        nd=QWidget();ndv=QVBoxLayout(nd);self.version=QComboBox();ndv.addWidget(self.version)
        self.note_text=QPlainTextEdit();self.note_text.setReadOnly(True);ndv.addWidget(self.note_text)
        self.note_gallery=Gallery();ndv.addWidget(self.note_gallery);ns.addWidget(nd);ns.setSizes([400,640]);self.tabs.addTab(note,'对标笔记')
        from .production_ui import ProductionWidget
        self.production=ProductionWidget(self);self.tabs.addTab(self.production,'制作与图文编排')
        from .operation_log_ui import OperationLogWidget
        self.operation_log=OperationLogWidget(self);self.tabs.addTab(self.operation_log,'操作日志')
        self.search.textChanged.connect(self.production.filter_product)
        settings=QWidget();sv=QVBoxLayout(settings);self.path_label=QLabel();self.path_label.setWordWrap(True);sv.addWidget(self.path_label)
        sv.addWidget(QLabel('完整备份包含商品、笔记、图片及关联关系。恢复到新目录后可以切换使用。'))
        button('创建完整备份',self.backup,sv);button('从备份恢复到新目录',self.restore,sv);button('切换数据目录',self.switch_directory,sv);button('检查素材完整性',self.audit,sv);sv.addStretch();self.tabs.addTab(settings,'数据与备份')
        self.build_navigation(layout, product, note, settings)
        self.status=StatusHint('正在读取资料…');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.tracks.currentIndexChanged.connect(self.refresh);self.search.textChanged.connect(self.render_lists)
        self.product_list.currentRowChanged.connect(self.show_product);self.product_list.itemDoubleClicked.connect(self.edit_product)
        self.note_list.currentRowChanged.connect(self.show_note);self.version.currentIndexChanged.connect(self.show_version)
        self.refresh_all()

    def build_navigation(self, layout, product, note, settings):
        from .navigation_ui import WorkspaceNavigation
        from .development_safety import BLOCKED_REASON
        def page(text):
            widget=QWidget(); box=QVBoxLayout(widget); box.setContentsMargins(20,20,20,20);box.setSpacing(16)
            hint=QLabel(text);hint.setWordWrap(True);box.addWidget(hint)
            return widget,box
        tracks,tv=page('赛道用于区分商品、参考笔记和任务。切换入口始终保留在左侧。')
        actions=QHBoxLayout();tv.addLayout(actions)
        button('新建赛道',self.add_track,actions)
        button('重命名当前赛道',self.rename_track,actions);actions.addStretch()
        self.track_list=QListWidget();tv.addWidget(self.track_list,1)
        button('切换到选中赛道',self.select_managed_track,tv)
        self.track_list.itemDoubleClicked.connect(self.select_managed_track)
        self.tabs.addTab(tracks,'管理赛道')
        from .production_layout import ProductionPlanWidget
        plan=ProductionPlanWidget(self.production);self.plan_form=plan
        self.tabs.addTab(plan,'制作计划')
        from .publish_workspace import PublishWorkspace
        fill=PublishWorkspace(self.production);self.publish_workspace=fill
        self.tabs.addTab(fill,'发布前填写')
        account,av=page('填写仅限比特浏览器 4 号窗口。点击后读取账号；只填写，不点击发布。')
        self.account_summary=QLabel('尚未连接。启动软件不会自动读取真实账号。')
        self.account_summary.setTextFormat(Qt.PlainText);self.account_summary.setWordWrap(True);av.addWidget(self.account_summary)
        self.account_connect=button('连接并读取 4 号窗口',self.production.browser.connect_window4,av)
        button('返回发布前填写',lambda:self.navigate('发布前填写'),av);av.addStretch()
        self.tabs.addTab(account,'账号连接')
        general,gv=page('店铺名称用于本地资料管理。修改后会同步显示在窗口右上方。')
        self.shop_name=QLabel();self.shop_name.setTextFormat(Qt.PlainText);gv.addWidget(self.shop_name)
        button('修改店铺名称',self.rename_shop,gv);gv.addStretch();self.tabs.addTab(general,'通用设置')
        ai,ai_v=page('配置文案改写与本地图片处理。AI 配置中的“测试连接”会请求真实模型服务。')
        button('文案改写配置',self.production.copy.settings,ai_v)
        button('图片处理配置',self.production.processing.settings_dialog,ai_v);ai_v.addStretch()
        self.tabs.addTab(ai,'AI 与图片处理配置')
        self.navigation=WorkspaceNavigation(self,{
            '商品库':product,'对标笔记':note,'管理赛道':tracks,
            '任务编排':self.production,'制作计划':plan,'发布前填写':fill,
            '账号连接':account,'填写记录':self.operation_log,'通用设置':general,
            'AI 与图片处理配置':ai,'数据与备份':settings,'操作日志':self.operation_log})
        layout.addWidget(self.navigation,1)
        self.processing_footer=QWidget();footer=QHBoxLayout(self.processing_footer)
        footer.setContentsMargins(24,8,24,8)
        self.processing_footer_text=QLabel();self.processing_footer_text.setWordWrap(True)
        self.processing_footer_text.setTextFormat(Qt.PlainText);footer.addWidget(self.processing_footer_text,1)
        button('返回图片处理',lambda:self.navigate('任务编排'),footer)
        self.processing_footer_stop=button('停止后续',self.production.processing.stop_queue,footer)
        layout.addWidget(self.processing_footer);self.processing_footer.hide()
        self.browser_footer=QWidget();bf=QHBoxLayout(self.browser_footer);bf.setContentsMargins(24,8,24,8)
        self.browser_footer_text=QLabel();self.browser_footer_text.setWordWrap(True);self.browser_footer_text.setTextFormat(Qt.PlainText)
        bf.addWidget(self.browser_footer_text,1)
        button('返回填写工作台',lambda:self.navigate('发布前填写'),bf)
        self.browser_footer_stop=button('停止填写',self.production.browser.request_stop,bf)
        layout.addWidget(self.browser_footer);self.browser_footer.hide()

    def refresh_account_panel(self):
        if not hasattr(self,'account_summary'): return
        panel=self.production.browser;account=panel.bound_account
        self.account_connect.setEnabled(not panel.running)
        self.account_summary.setText(('4 号窗口 · '+account['account_name']+'\n账号标识：'+account['account_id'])
                                     if account else panel.status.text())

    def update_browser_footer(self):
        if not hasattr(self,'browser_footer'):return
        panel=self.production.browser
        self.browser_footer.setVisible(panel.running)
        self.browser_footer_text.setText(panel.status.text())
        self.browser_footer_stop.setEnabled(panel.cancel.isEnabled())

    def update_processing_footer(self):
        if not hasattr(self,'processing_footer'):return
        panel=self.production.processing
        self.processing_footer.setVisible(panel.running)
        self.processing_footer_text.setText(panel.progress.text() or '图片处理中…')
        self.processing_footer_stop.setEnabled(panel.stop_button.isEnabled())
        self.processing_footer_stop.setText(panel.stop_button.text())

    def navigate(self, name):
        return self.navigation.navigate(name)

    def set_navigation_enabled(self, enabled):
        for widget in self.navigation.controls: widget.setEnabled(enabled)

    def sync_track_list(self):
        for i in range(self.track_list.count()):
            if self.track_list.item(i).data(Qt.UserRole)==self.current_track():
                self.track_list.setCurrentRow(i);break

    def select_managed_track(self,*_):
        if self.future is not None:return
        item=self.track_list.currentItem()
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
            self.track_list.clear()
            for track in data['tracks']:
                item=QListWidgetItem(track['name']); item.setData(Qt.UserRole,track['id']); self.track_list.addItem(item)
            self.shop_name.setText(data['shop']['name'])
            i=self.tracks.findData(old)
            if i>=0:self.tracks.setCurrentIndex(i)
            self.tracks.blockSignals(False);self.sync_track_list();self.path_label.setText('当前数据目录：\n'+str(self.runtime.root));self.refresh()
        self.busy(self.service.overview,finish)
    def refresh(self,*args):
        if not self.production.flush_copy():
            with QSignalBlocker(self.tracks): self.tracks.setCurrentIndex(self.tracks.findData(self.production.copy.track))
            return
        track=self.current_track()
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
            self.production.reload()
        self.busy(load,finish)
    def render_lists(self,*args):
        # Clear/populate without selection signals starting a load for an outgoing item.
        product_blocker=QSignalBlocker(self.product_list)
        note_blocker=QSignalBlocker(self.note_list)
        text=self.search.text().strip().casefold(); self.product_list.clear();self.note_list.clear()
        self.product_detail.setText('选择商品查看资料。');self.product_gallery.clear()
        self.clear_note_detail()
        for p in self.products:
            if text and text not in (p['external_id']+' '+p['name']+' '+p['features']).casefold():continue
            item=QListWidgetItem((p['name'] or '未命名商品')+'\nID：'+p['external_id'])
            paths=self.product_paths.get(p['id'],[])
            if paths:item.setIcon(QIcon(QPixmap(str(paths[0])).scaled(90,90,Qt.KeepAspectRatio,Qt.SmoothTransformation)))
            item.setData(Qt.UserRole,p);self.product_list.addItem(item)
        for n in self.notes:
            if text and text not in (n['external_id']+' '+n['title']+' '+n['body']).casefold():continue
            warnings=json.loads(n['warnings']);label=n['title'] or '无标题'
            item=QListWidgetItem(label+'\n'+str(len(json.loads(n['images'])))+' 张图片'+(' · 有缺失项' if warnings else ''))
            item.setData(Qt.UserRole,n);self.note_list.addItem(item)
    def show_product(self,*args):
        item=self.product_list.currentItem()
        if not item:return
        p=item.data(Qt.UserRole);self.product_detail.setText((p['name'] or '未命名商品')+'\n商品 ID：'+p['external_id']+'\n\n特征：'+p['features']+'\n规格：'+p['specs'])
        self.product_gallery.set_images(self.product_paths.get(p['id'],[]))
    def clear_note_detail(self):
        self.detail_generation+=1
        self.versions=[];self.version_paths=[]
        blocker=QSignalBlocker(self.version)
        self.version.clear();self.note_text.clear();self.note_gallery.clear()

    def show_note(self,*args):
        self.clear_note_detail()
        item=self.note_list.currentItem()
        if not item:return
        record=item.data(Qt.UserRole)
        track=self.current_track()
        if record['track_id']!=track:return
        key=record['id'];generation=self.detail_generation
        def work():
            versions=self.service.note_versions(key)
            return versions,[self.service.paths(v['images']) for v in versions]
        def finish(data):
            current=self.note_list.currentItem()
            if (generation!=self.detail_generation or track!=self.current_track()
                    or current is None or current.data(Qt.UserRole)['id']!=key):return
            self.versions,self.version_paths=data;self.version.blockSignals(True);self.version.clear()
            for i,v in enumerate(self.versions):self.version.addItem(('最新版本' if i==0 else '历史版本')+' · '+v['created'][:19])
            self.version.blockSignals(False);self.show_version()
        self.busy(work,finish)
    def show_version(self,*args):
        i=self.version.currentIndex()
        if not 0<=i<len(self.versions):return
        v=self.versions[i]; warnings=json.loads(v['warnings'])
        self.note_text.setPlainText(v['title']+'\n\n'+v['body'].replace('\\n','\n')+'\n\n话题：'+v['topics']+'\n\n来源：'+v['link']+('\n\n需核对：'+'；'.join(warnings) if warnings else ''))
        self.note_gallery.set_images(self.version_paths[i])
    def rename_shop(self):
        name,ok=QInputDialog.getText(self,'店铺名称','名称',text=self.shop.text())
        if ok and self.future is None:self.busy(lambda:self.service.save_shop(name),lambda _:self.refresh_all())
    def add_track(self):
        if self.future is not None:return
        name,ok=QInputDialog.getText(self,'新建赛道','例如：耳饰、项链')
        if ok:self.busy(lambda:self.service.save_track(name),lambda key:self.refresh_all(key))
    def rename_track(self):
        track=self.require_track()
        if not track or self.future is not None:return
        name,ok=QInputDialog.getText(self,'重命名赛道','名称',text=self.tracks.currentText())
        if ok:self.busy(lambda:self.service.save_track(name,track),lambda _:self.refresh_all(track))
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
    def import_notes(self):
        track=self.require_track()
        if not track:return
        workbook,_=QFileDialog.getOpenFileName(self,'选择飞书导出表格','','Excel (*.xlsx)')
        if not workbook:return
        choice,ok=QInputDialog.getItem(self,'附件来源','请选择附件形式',['解压后的文件夹','附件 ZIP'],0,False)
        if not ok:return
        if choice=='附件 ZIP':attachments,_=QFileDialog.getOpenFileName(self,'选择附件 ZIP',str(Path(workbook).parent),'ZIP (*.zip)')
        else:attachments=QFileDialog.getExistingDirectory(self,'选择附件图片目录',str(Path(workbook).parent))
        if attachments:self.busy(lambda:self.service.preview(track,'note',workbook,attachments),lambda items:self.confirm_import(track,items))
    def confirm_import(self,track,items):
        name=self.tracks.itemText(self.tracks.findData(track));dialog=ImportPreview(self,items,name)
        if dialog.exec()!=QDialog.Accepted:return
        selected=dialog.selected_items()
        def finish(report):
            message=f"新增 {report['added']} 条，新增来源版本 {report['versions']} 条，跳过 {report['skipped']} 条。"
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
        self.busy(lambda:Library.restore(archive,target),finish,operation='恢复资料')
    def switch_directory(self):
        path=QFileDialog.getExistingDirectory(self,'选择已有助手数据目录或空目录')
        if path:self.use_directory(path)
    def use_directory(self,path):
        if self.production.browser.running:
            self.status.setText('浏览器正在操作，请先停止并等待结束后切换资料目录。');return
        if self.production.processing.running:
            self.status.setText('图片正在处理，请等待完成后切换资料目录。');return
        if not self.production.copy.can_leave():
            self.status.setText('暂不能切换资料目录：请处理制作页的保存提示，或等待当前 AI 请求结束。');return
        if Path(path).resolve()==self.runtime.root:return
        if (Path(path)/'RESTORE_FAILED.txt').exists():QMessageBox.warning(self,'无法切换','该目录包含失败的恢复记录。');return
        if not (Path(path)/'xhs.sqlite3').exists() and any(Path(path).iterdir()):
            QMessageBox.warning(self,'无法切换','请选择已有助手数据目录或空目录。');return
        def work():
            new=Runtime(Path(path), settings_path=self.runtime.settings_path)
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
            old=self.runtime;self.runtime=new;self.service=Library(new)
            copy=self.production.copy;copy.clear_view();copy.track=None;copy.library=self.service
            from .copywriting import Copywriting
            from .production import Production
            from .ai_settings import AISettings
            copy.service=Copywriting(self.service);copy.production=Production(self.service);copy.store=AISettings(new.root)
            old.close()
            self.refresh_all()
            self.publish_workspace.refresh()
            self.refresh_account_panel()
        self.busy(work,finish)
    def audit(self):
        def finish(report):
            QMessageBox.information(self,'素材检查',f"损坏或缺失：{len(report['damaged'])} 个\n未登记文件：{len(report['unregistered'])} 个\n未登记文件会保留，不自动删除。"+('\n'+'\n'.join(report['damaged'][:20]) if report['damaged'] else ''))
        self.busy(self.service.audit_assets,finish,operation='素材完整性检查')
    def close_service(self):
        self.operation_log.shutdown()
        self.production.browser.shutdown()
        self.production.processing.shutdown()
        self.production.copy.shutdown()
        self.pool.shutdown(wait=True)
        self.runtime.close()
