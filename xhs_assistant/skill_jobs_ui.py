"""Skill workspace: independent polling, explicit file handoff, formal adoption."""
import json
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QUrl, Signal, QSize, QMimeData
from PySide6.QtGui import QDesktopServices, QPixmap, QIcon, QDrag, QPainter, QColor, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QScrollArea, QCheckBox, QLineEdit, QPlainTextEdit, QDialog,
    QDialogButtonBox, QFileDialog, QApplication, QFormLayout, QSizePolicy, QStackedWidget, QListWidget, QListWidgetItem, QFrame,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle)
from .skill_jobs import SkillJobs, safe_path, batch_matches_media


STATES = {'prepared':'已准备／等待执行','running':'修图中','paused':'已暂停','awaiting_review':'等待确认'}
RESULTS = {'pending':'等待','ready':'自检合格','needs_review':'需要复核','failed':'失败','needs_input':'待补充'}


class CardImage(QLabel):
    clicked = Signal()

    def __init__(self):
        super().__init__(); self.source = QPixmap(); self.placeholder = '等待生成'
        self.setMinimumSize(70,80)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setAlignment(Qt.AlignCenter); self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus); self.setToolTip('点击放大对比')
        self.setStyleSheet('background: #f2f5f3; border-radius: 6px;')

    def sizeHint(self): return QSize(120,80)

    def minimumSizeHint(self): return QSize(70,80)

    def display(self, path=None, placeholder='等待生成'):
        self.source = QPixmap(str(path)) if path else QPixmap()
        self.placeholder = placeholder; self.render()

    def render(self):
        if self.source.isNull(): self.clear(); self.setText(self.placeholder)
        else: self.setPixmap(self.source.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event); self.render()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton: self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space): self.clicked.emit(); return
        super().keyPressEvent(event)


class ThumbnailTileDelegate(QStyledItemDelegate):
    def sizeHint(self,option,index): return QSize(140,120)

    def paint(self,painter,option,index):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor
        painter.save();rect=option.rect
        painter.fillRect(rect,QColor('#eaf1fd' if option.state & QStyle.State_Selected else '#ffffff'))
        icon=index.data(Qt.DecorationRole)
        if icon:
            pix=icon.pixmap(QSize(62,70))
            painter.drawPixmap(rect.x()+(rect.width()-pix.width())//2,rect.y()+4,pix)
        brush=index.data(Qt.ForegroundRole)
        painter.setPen(brush.color() if brush else QColor('#314e45'))
        painter.drawText(QRect(rect.x(),rect.y()+76,rect.width(),40),Qt.AlignCenter,index.data(Qt.DisplayRole) or '')
        if option.state & QStyle.State_HasFocus:
            painter.setPen(QColor('#245dc1'));painter.drawRect(rect.adjusted(1,1,-2,-2))
        painter.restore()


class ThumbnailOrderList(QListWidget):
    """Request a persisted reorder; never move the view ahead of the database."""
    orderRequested = Signal(object, object, str)
    MIME = 'application/x-xhs-current-image-order'
    HOLD_MS = 350

    def __init__(self):
        super().__init__()
        self.context = None; self.can_reorder = lambda: True
        self._pressed = None; self._armed = False; self._drag_snapshot = None; self._insertion = None
        self._hold = QTimer(self); self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._arm)
        self._scroll = QTimer(self);self._scroll.setInterval(50);self._scroll.timeout.connect(self._scroll_edge)
        self._hover_point=None
        self.setDragEnabled(True); self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.InternalMove); self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(False);self.setAutoScroll(False)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setToolTip('点击切换图片；按住缩略图约 0.35 秒后拖动排序，第一张为封面。右键可排序或删除图片。')

    def slot_ids(self):
        return [self.item(i).data(Qt.UserRole+1) for i in range(self.count())]

    def _arm(self):
        if self._pressed is not None and self.isEnabled() and self.can_reorder():
            self._armed = True; self.viewport().setCursor(Qt.OpenHandCursor)

    def _reset_press(self):
        self._hold.stop(); self._pressed = None; self._armed = False
        self.viewport().unsetCursor()

    def mousePressEvent(self, event):
        self._reset_press()
        super().mousePressEvent(event)
        if event.button()==Qt.LeftButton and self.itemAt(event.position().toPoint()) and self.can_reorder():
            self._pressed = event.position().toPoint(); self._hold.start(self.HOLD_MS)

    def mouseMoveEvent(self, event):
        if self._pressed is not None and (event.position().toPoint()-self._pressed).manhattanLength()>=QApplication.startDragDistance():
            if self._armed and event.buttons() & Qt.LeftButton:
                self.startDrag(Qt.MoveAction)
            else:
                self._reset_press()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._reset_press(); super().mouseReleaseEvent(event)

    def startDrag(self, supportedActions):
        if not self.isEnabled() or not self._armed or not self.context or not self.can_reorder() or self.count()<2:return
        item=self.currentItem()
        if item is None:return
        self._drag_snapshot=(self.context,tuple(self.slot_ids()),item.data(Qt.UserRole+1))
        drag=QDrag(self);mime=QMimeData();mime.setData(self.MIME,b'1');drag.setMimeData(mime)
        pix=item.icon().pixmap(QSize(62,70));drag.setPixmap(pix);drag.setHotSpot(pix.rect().center())
        self.viewport().setCursor(Qt.ClosedHandCursor)
        try:drag.exec(Qt.MoveAction)
        finally:
            self._scroll.stop()
            self._drag_snapshot=None;self._insertion=None;self.viewport().update();self._reset_press()

    def _accepts(self,event):
        return bool(event.source() is self and event.mimeData().hasFormat(self.MIME)
                    and self.isEnabled() and self.can_reorder() and self._drag_snapshot
                    and self._drag_snapshot[:2]==(self.context,tuple(self.slot_ids())))

    def insertion_at(self,point):
        item=self.itemAt(point)
        if item:
            return self.row(item)+(point.y()>=self.visualItemRect(item).center().y())
        return 0 if self.count() and point.y()<self.visualItemRect(self.item(0)).top() else self.count()

    def dragEnterEvent(self,event):
        if self._accepts(event):event.setDropAction(Qt.MoveAction);event.accept()
        else:event.ignore()

    def dragMoveEvent(self,event):
        if not self._accepts(event):
            self._scroll.stop()
            self._insertion=None;self.viewport().update();event.ignore();return
        self._hover_point=event.position().toPoint()
        self._insertion=self.insertion_at(self._hover_point);self.viewport().update()
        self._scroll.start()
        event.setDropAction(Qt.MoveAction);event.accept()

    def _scroll_edge(self):
        if not self.isEnabled() or not self.can_reorder() or self._hover_point is None:
            self._scroll.stop();return
        y=self._hover_point.y();bar=self.verticalScrollBar()
        step=-18 if y<28 else 18 if y>self.viewport().height()-28 else 0
        if step:
            bar.setValue(bar.value()+step)
            self._insertion=self.insertion_at(self._hover_point);self.viewport().update()

    def dragLeaveEvent(self,event):
        self._scroll.stop()
        self._insertion=None;self.viewport().update();super().dragLeaveEvent(event)

    def dropEvent(self,event):
        self._scroll.stop()
        self._insertion=None;self.viewport().update()
        if not self._accepts(event):event.ignore();return
        insertion=self.insertion_at(event.position().toPoint())
        context,original,moved=self._drag_snapshot;ordered=list(original);index=ordered.index(moved)
        ordered.pop(index);ordered.insert(insertion-(index<insertion),moved)
        event.setDropAction(Qt.MoveAction);event.accept()
        if ordered!=list(original):self.orderRequested.emit(context,ordered,moved)

    def paintEvent(self,event):
        super().paintEvent(event)
        if self._insertion is None or not self.count():return
        rect=self.visualItemRect(self.item(min(self._insertion,self.count()-1)))
        y=rect.top() if self._insertion<self.count() else rect.bottom()
        painter=QPainter(self.viewport());painter.setPen(QPen(QColor('#245dc1'),3))
        painter.drawLine(4,y,self.viewport().width()-4,y);painter.end()


class CardGrid(QWidget):
    """One comparison at a time; all version and redo controls stay alive."""
    def __init__(self):
        super().__init__(); self.cards = []
        layout=QHBoxLayout(self);layout.setContentsMargins(0,0,0,0)
        self.stack=QStackedWidget();layout.addWidget(self.stack,1)
        self.gallery=ThumbnailOrderList();self.gallery.setViewMode(QListWidget.ListMode)
        self.gallery.setItemDelegate(ThumbnailTileDelegate(self.gallery))
        self.gallery.setIconSize(QSize(62,70));self.gallery.setGridSize(QSize(144,120))
        self.gallery.setWrapping(False);self.gallery.setFixedWidth(164)
        self.gallery.setWordWrap(True);self.gallery.setTextElideMode(Qt.ElideNone)
        self.gallery.setResizeMode(QListWidget.Adjust)
        self.gallery.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.gallery.setAccessibleName('选择要对照的图片，方向键切换')
        layout.insertWidget(0,self.gallery);self.gallery.currentRowChanged.connect(self.select)
        self.previous=QPushButton('‹',self.stack);self.following=QPushButton('›',self.stack)
        for button,title,step in ((self.previous,'上一张',-1),(self.following,'下一张',1)):
            button.setFixedSize(42,64);button.setToolTip(title);button.setAccessibleName(title)
            button.setStyleSheet('QPushButton {background:#314e45;color:white;border-radius:12px;font-size:30px;} QPushButton:disabled {background:#aebbb6;}')
            button.clicked.connect(lambda checked=False,d=step:self.gallery.setCurrentRow(self.gallery.currentRow()+d))
            button.hide()

    def reflow(self):
        for card in self.cards:
            if self.stack.indexOf(card)<0:self.stack.addWidget(card)
        self.position_buttons()

    def position_buttons(self):
        y=max(0,(self.stack.height()-64)//2)
        self.previous.move(12,y);self.following.move(max(12,self.stack.width()-54),y)
        self.previous.raise_();self.following.raise_()

    def select(self,index):
        if not 0<=index<self.stack.count():return
        self.stack.setCurrentIndex(index)
        self.gallery.scrollToItem(self.gallery.item(index),QListWidget.PositionAtCenter)
        self.previous.setEnabled(index>0);self.following.setEnabled(index<self.stack.count()-1)
        self.position_buttons()

    def enterEvent(self,event):
        super().enterEvent(event)
        if self.stack.count()>1:self.previous.show();self.following.show();self.position_buttons()

    def leaveEvent(self,event):
        super().leaveEvent(event);self.previous.hide();self.following.hide()

    def resizeEvent(self,event):
        super().resizeEvent(event);self.position_buttons()


class ResultMessage(QLabel):
    def setText(self, text):
        super().setText(text); self.setVisible(bool(text))

    def clear(self): self.setText('')


class ReferenceDialog(QDialog):
    def __init__(self, parent, detail, config, catalog=()):
        super().__init__(parent); self.setWindowTitle('确认商品参考与修图要求'); self.resize(720,540)
        self.config = config; self.product_paths = list(config.get('product_paths', map(str,detail['product_paths'])))
        self.wearing_paths = list(config.get('wearing_paths',[]))
        layout = QVBoxLayout(self)
        name = QLabel(detail['product']['name']+' · '+detail['product']['external_id']); name.setWordWrap(True); layout.addWidget(name)
        from .library_ui import Gallery
        self.gallery = Gallery(); self.gallery.setMaximumHeight(160); layout.addWidget(self.gallery)
        row = QHBoxLayout(); layout.addLayout(row)
        for label,role in [('选择商品参考图','product'),('补充佩戴参考','wearing')]:
            button = QPushButton(label); row.addWidget(button); button.clicked.connect(lambda _,r=role:self.choose(r))
        clear = QPushButton('清空佩戴参考'); row.addWidget(clear); clear.clicked.connect(self.clear_wearing)
        self.remove_button=QPushButton('移除选中参考');row.addWidget(self.remove_button)
        self.remove_button.clicked.connect(self.remove_selected)
        if catalog:
            catalog_button = QPushButton('从千帆主图选择…')
            row.addWidget(catalog_button)
            catalog_button.clicked.connect(lambda: self.choose_catalog(catalog))
        self.count = QLabel(); layout.addWidget(self.count)
        form = QFormLayout(); layout.addLayout(form)
        self.size = QLineEdit(config.get('product_size',detail['product'].get('specs',''))); form.addRow('尺寸信息',self.size)
        self.instructions = QPlainTextEdit(config.get('instructions','替换耳饰，保留人物、场景、数量与构图。')); form.addRow('修改要求',self.instructions)
        hint = QLabel('商品图和尺寸与商品库共用，保存后同步；佩戴参考与修图要求按商品记忆。旧任务包保留原快照，新包使用新资料。移除不删除原始文件。'); hint.setWordWrap(True); layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); layout.addWidget(buttons)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); self.refresh()
        from . import manual_notes
        if manual_notes.ENABLED:
            self.setWindowTitle('参考图修改 / 生成要求')
            name.setText('当前笔记的图片是主要参考；下方可选补充参考。无需商品 ID。')
            hint.setText('填写希望 Codex 如何修改或生成图片。每张原图对应一张结果，原图保留；补充参考可以留空。')
            if not config.get('instructions'):self.instructions.setPlainText('')
            self.instructions.setPlaceholderText('例如：保留主体和构图，将背景改为浅色室内场景。')
            for button in self.findChildren(QPushButton):
                button.setText(button.text().replace('商品参考图','补充参考图').replace('佩戴参考','场景参考'))

    def choose(self, role):
        paths,_ = QFileDialog.getOpenFileNames(self,'选择参考图','','图片 (*.png *.jpg *.jpeg *.webp)')
        if paths:
            if role=='product': self.product_paths=paths
            else: self.wearing_paths=paths
            self.refresh()

    def choose_catalog(self, paths):
        from .library_ui import Gallery
        dialog = QDialog(self)
        dialog.setWindowTitle('千帆主图')
        layout = QVBoxLayout(dialog)
        gallery = Gallery()
        gallery.set_images(paths)
        layout.addWidget(gallery)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)

        def add(references):
            current = gallery.currentItem()
            if current:
                path = current.data(Qt.UserRole)
                if path not in self.product_paths and path not in self.wearing_paths:
                    references.append(path)
                    self.refresh()
                dialog.accept()

        for label, references in (('加入商品参考', self.product_paths), ('加入佩戴参考', self.wearing_paths)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, target=references: add(target))
            buttons.addWidget(button)
        dialog.exec()

    def clear_wearing(self): self.wearing_paths=[]; self.refresh()

    def remove_selected(self):
        item=self.gallery.currentItem()
        if item is None:return
        role,index=item.data(Qt.UserRole+1)
        paths=self.product_paths if role=='商品' else self.wearing_paths
        paths.pop(index);self.refresh()

    def refresh(self):
        from PySide6.QtWidgets import QListWidgetItem
        from PySide6.QtGui import QIcon
        self.gallery.clear()
        for role,paths in [('商品',self.product_paths),('佩戴',self.wearing_paths)]:
            for index,path in enumerate(paths):
                item=QListWidgetItem(QIcon(QPixmap(path)),role); item.setToolTip(path)
                item.setData(Qt.UserRole,path);item.setData(Qt.UserRole+1,(role,index));self.gallery.addItem(item)
        self.count.setText(f'商品参考 {len(self.product_paths)} 张 · 佩戴参考 {len(self.wearing_paths)} 张')
        from . import manual_notes
        if manual_notes.ENABLED:self.count.setText(f'补充参考 {len(self.product_paths)} 张 · 场景参考 {len(self.wearing_paths)} 张（均可留空）')

    def value(self):
        return {'product_paths':self.product_paths,'wearing_paths':self.wearing_paths,
                'product_size':self.size.text(),'instructions':self.instructions.toPlainText()}


class SkillWorkspace(QWidget):
    def __init__(self, ui):
        super().__init__(ui); self.ui=ui; self.detail=None; self.snapshot={}; self.rows=[]; self.signature=None
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='skill-receive'); self.future=None; self.closed=False
        self.source=None; self.last_error=''; self.restore_selection=True; self.redo_choices={}
        self.result_views={}; self.restore_adopted=False
        layout=QVBoxLayout(self); layout.setContentsMargins(8,8,8,8)
        self.summary=QLabel('选择一篇笔记，准备独立修图任务包。'); self.summary.setWordWrap(True); self.summary.hide()
        top=QHBoxLayout(); layout.addLayout(top)
        self.prepare_button=QPushButton('准备任务包'); top.addWidget(self.prepare_button); self.prepare_button.clicked.connect(lambda:self.prepare(False))
        from . import manual_notes
        self.copy_button=QPushButton('复制 Codex 制图指令' if manual_notes.ENABLED else '复制 Skill 指令'); top.addWidget(self.copy_button); self.copy_button.clicked.connect(self.copy_instruction)
        open_button=QPushButton('打开任务目录'); top.addWidget(open_button); open_button.clicked.connect(self.open_directory)
        self.batches=QComboBox(); self.batches.setMinimumContentsLength(12)
        self.batches.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.batches.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);top.insertWidget(0,self.batches,1)
        self.batches.setAccessibleName('当前用图对应的任务包')
        self.batches.setPlaceholderText('按已选图片准备任务包')
        self.batches.currentIndexChanged.connect(self.render)
        status_row=QHBoxLayout();layout.addLayout(status_row)
        self.status=QLabel(); self.status.setWordWrap(True); self.status.setTextFormat(Qt.PlainText); status_row.addWidget(self.status,1)
        self.edit_references_button=QPushButton('编辑商品参考、尺寸与要求');status_row.addWidget(self.edit_references_button)
        if manual_notes.ENABLED:self.edit_references_button.setText('编辑补充参考与要求')
        self.edit_references_button.clicked.connect(self.edit_references)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); layout.addWidget(self.scroll,1)
        bottom=QHBoxLayout(); layout.addLayout(bottom)
        self.feedback=QLineEdit(); self.feedback.setPlaceholderText('选择需重做的图片，在此填写反馈'); self.feedback.setAccessibleName('重做反馈'); bottom.addWidget(self.feedback,1)
        self.adopt_button=QPushButton('采用选中成品'); bottom.addWidget(self.adopt_button); self.adopt_button.clicked.connect(self.adopt)
        redo=QPushButton('复制重做指令'); self.redo_button=redo; bottom.addWidget(redo); redo.clicked.connect(lambda:self.copy_instruction(True))
        refresh=QPushButton('刷新结果'); bottom.addWidget(refresh); refresh.clicked.connect(lambda:self.poll(True))
        self.message=ResultMessage(); self.message.setTextFormat(Qt.PlainText); self.message.setWordWrap(True); layout.addWidget(self.message);self.message.hide()
        self.timer=QTimer(self); self.timer.setInterval(2000); self.timer.timeout.connect(self.poll); self.timer.start()

    @property
    def service(self): return SkillJobs(self.ui.host.service)

    def suspend(self):
        self.timer.stop()
        if self.future:
            self.future.result(); self.future=None
        self.snapshot={}; self.signature=None
        self.result_views.clear()

    def shutdown(self):
        if self.closed:return
        self.suspend(); self.closed=True; self.pool.shutdown(wait=True)

    def poll(self, force=False):
        if self.closed:return
        if self.future:
            if not self.future.done():return
            try:
                result=self.future.result()
                if self.source is self.ui.host.service:
                    self.snapshot=result; self.sync_batches(); self.update_states()
            except Exception as exc:self.message.setText('接收未完成：'+str(exc))
            self.future=None
        service=self.service; self.source=self.ui.host.service
        self.future=self.pool.submit(service.scan,force)

    def activate(self, detail):
        old=self.detail['draft']['id'] if self.detail else None
        self.detail=detail
        if old != (detail['draft']['id'] if detail else None):
            self.signature=None; self.rows=[]; self.restore_selection=True; self.feedback.clear(); self.message.clear()
        self.prepare_button.setEnabled(bool(detail)); self.sync_batches()

    def confirmed_versions(self):
        from .image_processing import ImageProcessing
        versions = {}
        for slot in (self.detail['slots'] if self.detail else []):
            if slot['active'] and slot['adopted_version_id']:
                try: versions[slot['id']] = ImageProcessing(self.ui.host.service).original_input(slot)[1]
                except ValueError: versions[slot['id']] = slot['adopted_version_id']
        return versions

    def restore_confirmed(self):
        self.restore_selection=True; self.restore_adopted=True; self.signature=None; self.rows=[]; self.sync_batches()

    def sync_batches(self):
        selected=self.batches.currentData(); draft=self.detail['draft']['id'] if self.detail else None
        versions=self.confirmed_versions()
        candidates=[b for b in self.snapshot.get('batches',[]) if b['draft_id']==draft]
        candidates.sort(key=lambda b:not self.batch_current(b))
        if self.restore_selection or not selected:
            scored=[(sum(bool(a['adopted_version']) and a['adopted_version']==versions.get(a['slot_id']) for a in self.snapshot.get('attempts',{}).get(b['id'],[])),b['id']) for b in candidates]
            if scored and max(n for n,_ in scored)>0:selected=max(scored,key=lambda pair:pair[0])[1]
            if candidates:self.restore_selection=False
        with QSignalBlocker(self.batches):
            self.batches.clear()
            for b in candidates:
                self.batches.addItem(b['created'][:19]+' · '+b['id'][:8]+' · '+STATES.get(b['state'],b['state'])+(' · 仅查看旧结果' if not self.batch_current(b) else ''),b['id'])
            index=self.batches.findData(selected); self.batches.setCurrentIndex(index if index>=0 else 0)
        self.render()

    def update_states(self):
        latest={}
        for b in self.snapshot.get('batches',[]):latest.setdefault(b['draft_id'],b)
        with QSignalBlocker(self.ui.tasks):
            for i in range(self.ui.tasks.count()):
                record=dict(self.ui.tasks.item(i).data(Qt.UserRole)); b=latest.get(record['id'])
                if not b:continue
                returned=len({a['slot_id'] for a in self.snapshot['attempts'][b['id']] if a['value'].get('output')})
                total=len(json.loads(b['request'])['targets'])
                record['skill_status']=f"修图 {STATES.get(b['state'],b['state'])} · {returned}/{total}"
                self.ui.tasks.item(i).setData(Qt.UserRole,record)
        self.ui.tasks.viewport().update()

    def batch_current(self, batch):
        if not batch or not self.detail: return False
        copy=self.ui.copy
        return (batch_matches_media(batch,self.detail)
                and copy.current and not copy.dirty and copy.current['revision']==batch['copy_revision'])

    def render(self, *_):
        key=self.batches.currentData(); self.copy_button.setEnabled(bool(key))
        b=next((b for b in self.snapshot.get('batches',[]) if b['id']==key),None)
        current=self.batch_current(b)
        self.copy_button.setEnabled(bool(current));self.redo_button.setEnabled(bool(current))
        self.summary.setText((self.detail['product']['name']+' · 每篇独立执行，其他篇可继续准备。') if self.detail else '选择一篇笔记。')
        values=self.snapshot.get('attempts',{}).get(key,[])
        confirmed=self.confirmed_versions()
        error=self.snapshot.get('errors',{}).get(key,'')
        self.status.setText((STATES.get(b['state'],'')+' · '+b['message'] if b else '尚未准备任务包')+(' · 拒收：'+error if error else ''))
        if b and not current:
            self.status.setText('所选任务包已过期，无法复制执行指令。请按当前用图重新准备任务包；旧结果保留。')
        self.status.setStyleSheet('color:#a65b00;font-weight:bold;' if b and not current else '')
        related_jobs={a['processing_job']:self.snapshot.get('jobs',{}).get(a['processing_job']) for a in values if a['processing_job']}
        signature=(key,encode_view(values),encode_view(related_jobs),current,
                   tuple((s['id'],str(s['path'])) for s in self.detail['slots'] if s['active']) if self.detail else ())
        if hasattr(self,'card_grid'):
            self.card_grid.gallery.context=self.order_context()
        if signature==self.signature:return
        if hasattr(self,'card_grid') and self.card_grid.gallery._drag_snapshot is not None:
            # Polls/task switches can arrive inside QDrag's event loop. Keep its
            # source alive until cancellation unwinds, then rebuild from saved data.
            QDrag.cancel();QTimer.singleShot(50,self.render);return
        previous={r['slot']: (r['check'].isChecked(),r['combo'].currentData(),r['combo'].itemData(0)) for r in self.rows}
        if self.signature and self.signature[0]!=key:previous={}
        same_batch=bool(self.signature and self.signature[0]==key)
        selected_slot=None
        if same_batch and hasattr(self,'card_grid'):
            index=self.card_grid.gallery.currentRow()
            if 0<=index<len(self.rows):selected_slot=self.rows[index]['slot']
        self.signature=signature; self.rows=[]
        scroll_position=self.scroll.verticalScrollBar().value()
        content=QWidget(); box=QVBoxLayout(content); box.setContentsMargins(4,4,4,4)
        self.card_grid=CardGrid()
        self.card_grid.gallery.context=self.order_context()
        self.card_grid.gallery.can_reorder=lambda:bool(self.ui.detail) and self.ui.host.future is None and not self.ui.copy.fill_locked and not self.ui.processing.running
        self.card_grid.gallery.orderRequested.connect(self.ui.reorder_images)
        from .image_context_menu import ImageContextMenu,production_context,editable
        gallery=self.card_grid.gallery
        self.image_menu=ImageContextMenu(gallery,
            lambda:production_context(self.ui,gallery,self.ui.active_slots()) if self.card_grid.gallery is gallery else None,
            lambda:editable(self.ui),lambda action:self.ui.content_flow.change_image(action),
            lambda text:self.ui.saved.setText(text))
        if b or self.detail:
            request=json.loads(b['request']) if b else dict(references=[],instructions='',targets=[dict(slot_id=s['id'],position=i+1,path=str(s['path'])) for i,s in enumerate(s for s in self.detail['slots'] if s['active'])])
            box.addWidget(self.card_grid,1)
            originals={t['slot_id']:t for t in request['targets']}
            targets=[]
            for i,slot in enumerate(self.ui.active_slots()):
                target=dict(originals[slot['id']]) if current and slot['id'] in originals else dict(slot_id=slot['id'],path=str(slot['path']),live=True)
                target['position']=i+1;targets.append(target)
            for target in targets:
                card=QFrame();card.setObjectName('skillImageCard')
                card.setStyleSheet('QFrame#skillImageCard {background: white; border: 1px solid #dce5e1; border-radius: 10px;}')
                self.card_grid.cards.append(card)
                thumb=QListWidgetItem();thumb.setData(Qt.UserRole+1,target['slot_id']);self.card_grid.gallery.addItem(thumb)
                card_box=QVBoxLayout(card);card_box.setContentsMargins(10,10,10,10);card_box.setSpacing(6)
                row={'slot':target['slot_id'], 'card':card, 'thumb':thumb, 'position':target['position']}; heading=QHBoxLayout();card_box.addLayout(heading)
                heading.addWidget(QLabel('图 '+str(target['position'])+(' · 封面' if target['position']==1 else '')))
                heading.addStretch()
                row['check']=QCheckBox('需要重做');row['check'].setAccessibleName('需要重做图 '+str(target['position']));heading.addWidget(row['check'])
                row['check'].setEnabled(bool(current))
                row['combo']=QComboBox();row['combo'].setMinimumContentsLength(8)
                row['combo'].setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                row['combo'].setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
                row['combo'].setAccessibleName('图 '+str(target['position'])+' 版本')
                enlarge=QPushButton('放大对比')
                enlarge.clicked.connect(lambda _,r=row,t=target,batch=b:self.compare(batch,t,r['combo'].currentData()))
                candidates=[a for a in values if a['slot_id']==target['slot_id']]
                row['check'].setVisible(bool(candidates))
                for a in candidates:
                    job=self.snapshot.get('jobs',{}).get(a['processing_job'],{})
                    phase=(' · 去暗水印 '+{'succeeded':'完成','failed':'失败','interrupted':'中断','queued':'等待','running':'处理中'}.get(job.get('state'),job.get('state','')) if job else ' · 已采用，待处理' if a['adopted_version'] else '')
                    row['combo'].addItem(f"尝试 {a['attempt']} · {RESULTS[a['value']['status']]}"+phase,a['attempt'])
                if not candidates:row['combo'].addItem('尚无结果',None)
                view_key=(key,row['slot'])
                cached=self.result_views.get(view_key,{})
                old=previous.get(row['slot'])
                chosen=old[1] if old else cached.get('choice')
                usable=[a for a in candidates if self.usable_result(b,a)]
                latest=max(usable,key=lambda a:a['attempt'],default=None)
                latest_number=latest['attempt'] if latest else None
                adopted=next((a for a in candidates if a['adopted_version'] and a['adopted_version']==confirmed.get(row['slot'])),None)
                if chosen is None:chosen=adopted['attempt'] if adopted else latest_number
                if self.restore_adopted and adopted and not cached.get('follow_new'):chosen=adopted['attempt']
                # A fresh successful arrival wins once; unchanged polls preserve history browsing.
                fresh=bool(latest and cached and latest_number>cached.get('latest',0))
                if fresh:chosen=latest_number
                index=row['combo'].findData(chosen)
                if index>=0:row['combo'].setCurrentIndex(index)
                self.result_views[view_key]={'choice':row['combo'].currentData(),'latest':max(latest_number or 0,cached.get('latest',0)),
                                           'follow_new':fresh or bool(cached.get('follow_new') and chosen==latest_number)}
                row['check'].setChecked(bool(b) and self.redo_choices.get((key,row['slot']),False))
                row['check'].toggled.connect(lambda checked,k=key,slot=row['slot']:self.set_redo(k,slot,checked))
                pictures=QHBoxLayout();card_box.addLayout(pictures,1)
                row['before']=CardImage();row['after']=CardImage()
                row['before'].setMinimumHeight(180);row['after'].setMinimumHeight(180)
                row['before'].setAlignment(Qt.AlignRight|Qt.AlignVCenter)
                row['after'].setAlignment(Qt.AlignLeft|Qt.AlignVCenter)
                for image in (row['before'],row['after']):
                    image.setStyleSheet('background:transparent;')
                for caption,label in ((('任务包原图' if b and not target.get('live') else '当前笔记用图'),row['before']),('AI 成品',row['after'])):
                    column=QVBoxLayout();pictures.addLayout(column,1)
                    caption_label=QLabel(caption)
                    caption_label.setAlignment(Qt.AlignRight if label is row['before'] else Qt.AlignLeft)
                    column.addWidget(caption_label)
                    label.setAccessibleName('图 '+str(target['position'])+' '+caption+'，点击放大');column.addWidget(label)
                    label.clicked.connect(lambda r=row,t=target,batch=b:self.compare(batch,t,r['combo'].currentData()))
                overview=QWidget();overview.setFixedWidth(170);overview_box=QVBoxLayout(overview)
                overview_box.addStretch()
                row['overview']=QLabel();row['overview'].setWordWrap(True)
                row['overview'].setStyleSheet('color:#314e45;font-size:14px;')
                overview_box.addWidget(row['overview'])
                row['next_pending']=QPushButton('查看下一张待处理')
                row['next_pending'].clicked.connect(self.next_pending)
                overview_box.addWidget(row['next_pending']);overview_box.addStretch()
                pictures.addWidget(overview)
                try:row['before'].display(safe_path(self.service.directory(b),target['path']) if b and not target.get('live') else target['path'], '原图缺失')
                except Exception:row['before'].display(placeholder='原图缺失')
                actions=QHBoxLayout();card_box.addLayout(actions);actions.addWidget(row['combo'],1);actions.addWidget(enlarge)
                row['issues']=QLabel();row['issues'].setTextFormat(Qt.PlainText);row['issues'].setWordWrap(True);card_box.addWidget(row['issues'])
                def show(_,r=row,items=candidates,batch=b,vkey=view_key):
                    view=self.result_views.setdefault(vkey,{})
                    view['choice']=r['combo'].currentData()
                    if view['choice']!=view.get('latest'):view['follow_new']=False
                    a=next((a for a in items if a['attempt']==r['combo'].currentData()),None)
                    r['result_status']=a['value']['status'] if a else 'pending'
                    r['after'].display(placeholder='等待生成' if batch else '请按当前用图准备任务包');r['issues'].clear();r['issues'].hide()
                    if a:
                        v=a['value']; r['issues'].setText('；'.join(v['issues']));r['issues'].setVisible(bool(v['issues']))
                        r['combo'].setToolTip(r['combo'].currentText()+'\n'+('；'.join(v['issues']) or '采用前请对照原图确认。'))
                        if v.get('output'):
                            try:r['after'].display(safe_path(self.service.directory(batch),v['output'],True), '结果文件不可用')
                            except Exception:r['after'].display(placeholder='结果文件不可用')
                        else:r['after'].display(placeholder=RESULTS.get(v['status'],'暂无成品'))
                    self.update_thumbnail(r)
                    self.update_overview()
                row['combo'].currentIndexChanged.connect(show)
                row['combo'].currentIndexChanged.connect(self.notify_flow)
                show(0);self.rows.append(row)
            if b:self.restore_adopted=False
        else:
            hint=QLabel('准备任务包后，在此逐张对照原图与 AI 成品。');hint.setWordWrap(True);box.addWidget(hint)
        self.card_grid.reflow()
        self.update_overview()
        self.card_grid.gallery.currentRowChanged.connect(self.select_current_image)
        self.card_grid.gallery.setCurrentRow(next((i for i,r in enumerate(self.rows) if r['slot']==selected_slot),0) if self.rows else -1)
        if not self.rows: box.addStretch()
        old=self.scroll.takeWidget()
        if old:old.deleteLater()
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(scroll_position)
        self.notify_flow()

    def usable_result(self,batch,attempt):
        value=attempt['value']
        if not batch or value['status']!='ready' or not value.get('output'):return False
        try:
            from .library import sha
            path=safe_path(self.service.directory(batch),value['output'],True)
            return sha(path)==value['sha256'] and not QPixmap(str(path)).isNull()
        except (OSError,ValueError,KeyError):return False

    def select_current_image(self,index):
        if not 0<=index<len(self.rows):return
        slot=self.rows[index]['slot']
        for i in range(self.ui.gallery.count()):
            if self.ui.gallery.item(i).data(Qt.UserRole+1)==slot:
                self.ui.gallery.setCurrentRow(i);return

    def order_context(self):
        d=self.detail['draft'] if self.detail else None
        return (d['track_id'],d['id'],d['revision']) if d else None

    def select_slot(self,slot):
        if not hasattr(self,'card_grid'):return
        index=next((i for i,r in enumerate(self.rows) if r['slot']==slot),-1)
        if index>=0 and self.card_grid.gallery.currentRow()!=index:
            # During media refresh the two views may briefly have different orders.
            # Reflect selection without feeding the stale row back into the source.
            with QSignalBlocker(self.card_grid.gallery):
                self.card_grid.gallery.setCurrentRow(index)
            self.card_grid.select(index)

    def notify_flow(self, *_):
        if hasattr(self.ui, 'content_flow'): self.ui.content_flow.schedule_refresh()

    def update_thumbnail(self,row):
        from PySide6.QtGui import QIcon, QColor
        pix=row['after'].source if not row['after'].source.isNull() else row['before'].source
        row['thumb'].setIcon(QIcon(pix.scaled(62,70,Qt.KeepAspectRatio,Qt.SmoothTransformation)))
        label='封面' if row['position']==1 else '图 '+str(row['position'])
        status=row.get('result_status','pending')
        available=not row['after'].source.isNull()
        if row['check'].isChecked():state,color='需要重做','#a04a14'
        elif status=='failed':state,color='生成失败','#bd3535'
        elif status=='needs_input':state,color='待补充','#a04a14'
        elif available and status=='needs_review':state,color='已生成 · 需复核','#a46a0a'
        elif available and status=='ready':state,color='已生成','#23764d'
        elif status in ('ready','needs_review'):state,color='文件异常','#bd3535'
        else:state,color='待生成','#697782'
        row['display_status']=state
        row['thumb'].setText(label+'\n'+state)
        row['thumb'].setForeground(QColor(color))
        row['thumb'].setToolTip(label+' · '+row['combo'].currentText())
        row['thumb'].setSizeHint(QSize(140,120))

    def update_overview(self):
        counts={}
        for row in self.rows:
            state=row.get('display_status','待生成');counts[state]=counts.get(state,0)+1
        generated=sum(not r['after'].source.isNull() and r.get('result_status') in ('ready','needs_review') for r in self.rows)
        summary=f'本篇生成进度\n\n已有 AI 图 {generated} / {len(self.rows)}\n\n'+'\n'.join(f'{state}：{count} 张' for state,count in counts.items())
        for row in self.rows:
            row['overview'].setText(summary)
            row['next_pending'].setEnabled(any(r.get('display_status')!='已生成' for r in self.rows))

    def next_pending(self):
        index=self.card_grid.gallery.currentRow();count=len(self.rows)
        for step in range(1,count+1):
            candidate=(index+step)%count
            if self.rows[candidate].get('display_status')!='已生成':
                self.card_grid.gallery.setCurrentRow(candidate);return

    def set_redo(self, batch, slot, checked):
        self.redo_choices[batch,slot]=checked
        for row in self.rows:
            if row['slot']==slot:self.update_thumbnail(row)
        self.update_overview()
        self.notify_flow()

    def adoption_plan(self):
        """Use displayed versions; redo and missing results block the entire action."""
        batch=next((b for b in self.snapshot.get('batches',[]) if b['id']==self.batches.currentData()),None)
        if batch and not self.batch_current(batch):
            return [], '所选为旧任务包，仅可查看；当前图文或商品已变化，请重新准备任务包。'
        if any(r['check'].isChecked() for r in self.rows):
            return [], '请完成重做并检查结果后取消勾选，或取消“需要重做”后继续。'
        key=self.batches.currentData()
        attempts=self.snapshot.get('attempts',{}).get(key,[])
        rows={r['slot']:r for r in self.rows}
        selected=[]; missing=[]
        for i,slot in enumerate(self.ui.active_slots()):
            row=rows.get(slot['id'])
            attempt=row['combo'].currentData() if row else None
            candidate=next((a for a in attempts if a['slot_id']==slot['id'] and a['attempt']==attempt),None)
            if candidate:
                if candidate['value']['status'] in ('ready','needs_review') and candidate['value'].get('output'):
                    selected.append((slot['id'],attempt))
                else: missing.append(str(i+1))
            elif not slot['adopted_version_id']: missing.append(str(i+1))
        if missing: return [], f'还有 {len(missing)} 张图片未生成可用成品（图 '+ '、'.join(missing)+'），请生成或通过图片管理导入成品。'
        if not self.ui.active_slots(): return [], '请先选择笔记用图。'
        return selected, ''

    def compare(self, batch, target, attempt):
        from .production_ui import ImagePreview
        if target.get('live'):batch=None
        if batch is None:
            dialog=QDialog(self);dialog.setWindowTitle('当前笔记用图');dialog.resize(800,700)
            box=QVBoxLayout(dialog);picture=ImagePreview();box.addWidget(picture);picture.display(target['path']);dialog.exec();return
        targets=json.loads(batch['request'])['targets']
        index=next(i for i,t in enumerate(targets) if t['slot_id']==target['slot_id'])
        dialog=QDialog(self);dialog.setWindowTitle('原目标图 / AI 成品 · 放大对比');dialog.resize(1040,720)
        layout=QVBoxLayout(dialog);heading=QLabel();layout.addWidget(heading)
        images=QHBoxLayout();layout.addLayout(images,1);previews=[]
        for title in ('原目标图','AI 成品'):
            column=QVBoxLayout();images.addLayout(column,1);column.addWidget(QLabel(title))
            preview=ImagePreview();column.addWidget(preview,1);previews.append(preview)
        actions=QHBoxLayout();layout.addLayout(actions)
        previous=QPushButton('上一张');following=QPushButton('下一张');close=QPushButton('关闭')
        actions.addWidget(previous);actions.addWidget(following);actions.addStretch();actions.addWidget(close)
        close.clicked.connect(dialog.accept)
        def show(step=0):
            nonlocal index
            index=max(0,min(len(targets)-1,index+step));t=targets[index]
            row=next((r for r in self.rows if r['slot']==t['slot_id']),None)
            chosen=row['combo'].currentData() if row else attempt
            candidate=next((a for a in self.snapshot.get('attempts',{}).get(batch['id'],[])
                if a['slot_id']==t['slot_id'] and a['attempt']==chosen),None)
            heading.setText(f"图 {t['position']} / {len(targets)} · "+(f'尝试 {chosen}' if candidate else '等待生成'))
            paths=[t['path'],candidate['value'].get('output') if candidate else None]
            for preview,path in zip(previews,paths):
                try:preview.display(safe_path(self.service.directory(batch),path) if path else None)
                except Exception:preview.display();preview.setText('图片文件不可用')
            previous.setEnabled(index>0);following.setEnabled(index<len(targets)-1)
        previous.clicked.connect(lambda:show(-1));following.clicked.connect(lambda:show(1))
        show();dialog.exec()

    def refresh_product_views(self, *, reload=True):
        host=self.ui.host;track=host.current_track()
        host.products=host.service.list_products(track)
        host.product_paths={p['id']:host.service.paths(p['images']) for p in host.products}
        host.render_lists()
        if reload and self.detail:self.ui.reload(self.detail['draft']['id'])

    def edit_references(self):
        if not self.detail or self.ui.host.future is not None or not self.ui.flush_copy():return
        track=self.ui.host.current_track();key=self.detail['draft']['id']
        detail=self.service.production.detail(track,key);product=detail['product']['id']
        from .qianfan_products import gallery_paths
        dialog=ReferenceDialog(self,detail,self.service.preferences(product),gallery_paths(self.service.library,product))
        dialog.setWindowTitle('编辑商品参考、尺寸与要求')
        from . import manual_notes
        if manual_notes.ENABLED:dialog.setWindowTitle('编辑补充参考与要求')
        if dialog.exec()!=QDialog.Accepted:return
        config=dialog.value()
        def ready(_):
            self.refresh_product_views()
            self.message.setText('商品资料已同步保存；旧任务包参考保持不变，准备新包时使用新资料。')
        self.ui.host.busy(lambda:self.service.save_references(track,product,config),ready,
            lambda e:self.message.setText('保存失败：'+str(e)),controls=self.ui.local_controls()+[self])

    def prepare(self, checked=False):
        if self.ui.host.future is not None or not self.ui.flush_copy():return
        records=self.ui.checked_tasks() if checked else ([self.detail['draft']] if self.detail else [])
        if not records:self.message.setText('请先勾选笔记。' if checked else '请先选择笔记。');return
        service=self.service; track=self.ui.host.current_track(); configs={}
        for record in records:
            detail=service.production.detail(track,record['id']); product=detail['product']['id']
            if product not in configs:
                dialog=ReferenceDialog(self,detail,service.preferences(product))
                if dialog.exec()!=QDialog.Accepted:return
                configs[product]=dialog.value()
        def work():
            made=[];errors=[]
            for r in records:
                try:made.append(service.prepare(track,r['id'],configs[r['product_id']]))
                except Exception as exc:errors.append(r['id'][:8]+': '+str(exc))
            return made,errors,service.scan()
        def ready(result):
            self.message.setText(f'已准备 {len(result[0])} 篇。'+('；'.join(result[1])))
            self.signature=None; self.snapshot=result[2];self.sync_batches();self.update_states()
            if result[0]:self.batches.setCurrentIndex(0)
            self.refresh_product_views()
        self.ui.host.busy(work,ready,lambda e:self.message.setText(str(e)),controls=self.ui.local_controls()+[self])

    def copy_instruction(self, redo=False):
        if not self.ui.flush_copy():return
        key=self.batches.currentData()
        if not key:return
        try:
            slots=[r['slot'] for r in self.rows if r['check'].isChecked()] if redo else None
            if redo and not slots:raise ValueError('请勾选需要重做的图片')
            QApplication.clipboard().setText(self.service.instruction(key,slots,self.feedback.text()))
            self.message.setText('指令已复制，粘贴到 Codex 执行；尚未开始修图。')
        except Exception as exc:self.message.setText(str(exc))

    def open_directory(self):
        key=self.batches.currentData()
        if key:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.service.directory(key))))

    def adopt(self, on_done=None, on_error=None):
        if self.ui.host.future is not None or self.ui.processing.running or not self.ui.flush_copy():return
        key=self.batches.currentData();selected,error=self.adoption_plan()
        if error:self.message.setText(error);return
        if not key or not selected:self.message.setText('当前没有待采用的 AI 成品。');return
        service=self.service
        def work():
            service.adopt(key,selected)
            batch=service.batch(key)
            return service.production.detail(batch['track_id'],batch['draft_id'])
        def ready(detail):
            self.source=None  # Ignore a scan started before this adoption committed.
            self.snapshot=service.scan();self.signature=None
            self.ui.update_media_record(detail)
            self.message.setText('AI 成品已采用并保存。请进入“去暗水印”步骤，单独启动本地模型处理。')
            self.poll(True)
            if callable(on_done): on_done()
        self.ui.host.busy(work,ready,on_error if callable(on_error) else lambda e:self.message.setText('采用未完成：'+str(e)),controls=self.ui.local_controls()+[self])



def encode_view(value): return json.dumps(value,sort_keys=True,ensure_ascii=False)
