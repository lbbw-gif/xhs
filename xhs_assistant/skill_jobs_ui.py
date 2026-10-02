"""Skill workspace: independent polling, explicit file handoff, formal adoption."""
import json
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QUrl, Signal, QSize
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QScrollArea, QCheckBox, QLineEdit, QPlainTextEdit, QDialog,
    QDialogButtonBox, QFileDialog, QApplication, QFormLayout, QSizePolicy, QGridLayout, QFrame)
from .skill_jobs import SkillJobs, safe_path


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


class CardGrid(QWidget):
    """Reflow existing cards without recreating their selections or versions."""
    def __init__(self):
        super().__init__(); self.cards = []; self.columns = 0
        self.grid = QGridLayout(self); self.grid.setContentsMargins(0,0,0,0); self.grid.setSpacing(12)

    def reflow(self):
        columns = 2 if self.width() >= 680 else 1
        if columns == self.columns: return
        self.columns = columns
        while self.grid.count(): self.grid.takeAt(0)
        for i in range(self.grid.rowCount()): self.grid.setRowStretch(i,0)
        for i, card in enumerate(self.cards): self.grid.addWidget(card, i//columns, i%columns)
        for i in range((len(self.cards)+columns-1)//columns): self.grid.setRowStretch(i,1)
        self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1 if columns == 2 else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event); self.reflow()


class ResultMessage(QLabel):
    def setText(self, text):
        super().setText(text); self.setVisible(bool(text))

    def clear(self): self.setText('')


class ReferenceDialog(QDialog):
    def __init__(self, parent, detail, config):
        super().__init__(parent); self.setWindowTitle('确认商品参考与修图要求'); self.resize(720,540)
        self.config = config; self.product_paths = list(config.get('product_paths') or map(str,detail['product_paths']))
        self.wearing_paths = list(config.get('wearing_paths',[]))
        layout = QVBoxLayout(self)
        name = QLabel(detail['product']['name']+' · '+detail['product']['external_id']); name.setWordWrap(True); layout.addWidget(name)
        from .library_ui import Gallery
        self.gallery = Gallery(); self.gallery.setMaximumHeight(160); layout.addWidget(self.gallery)
        row = QHBoxLayout(); layout.addLayout(row)
        for label,role in [('选择商品参考图','product'),('补充佩戴参考','wearing')]:
            button = QPushButton(label); row.addWidget(button); button.clicked.connect(lambda _,r=role:self.choose(r))
        clear = QPushButton('清空佩戴参考'); row.addWidget(clear); clear.clicked.connect(self.clear_wearing)
        self.count = QLabel(); layout.addWidget(self.count)
        form = QFormLayout(); layout.addLayout(form)
        self.size = QLineEdit(config.get('product_size',detail['product'].get('specs',''))); form.addRow('尺寸信息',self.size)
        self.instructions = QPlainTextEdit(config.get('instructions','替换耳饰，保留人物、场景、数量与构图。')); form.addRow('修改要求',self.instructions)
        hint = QLabel('本次确认按商品记忆；每篇冻结独立快照。修改后需生成新包，旧包保留。'); hint.setWordWrap(True); layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); layout.addWidget(buttons)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); self.refresh()

    def choose(self, role):
        paths,_ = QFileDialog.getOpenFileNames(self,'选择参考图','','图片 (*.png *.jpg *.jpeg *.webp)')
        if paths:
            if role=='product': self.product_paths=paths
            else: self.wearing_paths=paths
            self.refresh()

    def clear_wearing(self): self.wearing_paths=[]; self.refresh()

    def refresh(self):
        from PySide6.QtWidgets import QListWidgetItem
        from PySide6.QtGui import QIcon
        self.gallery.clear()
        for role,paths in [('商品',self.product_paths),('佩戴',self.wearing_paths)]:
            for path in paths:
                item=QListWidgetItem(QIcon(QPixmap(path)),role); item.setToolTip(path); self.gallery.addItem(item)
        self.count.setText(f'商品参考 {len(self.product_paths)} 张 · 佩戴参考 {len(self.wearing_paths)} 张')

    def value(self):
        return {'product_paths':self.product_paths,'wearing_paths':self.wearing_paths,
                'product_size':self.size.text(),'instructions':self.instructions.toPlainText()}


class SkillWorkspace(QWidget):
    def __init__(self, ui):
        super().__init__(ui); self.ui=ui; self.detail=None; self.snapshot={}; self.rows=[]; self.signature=None
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='skill-receive'); self.future=None; self.closed=False
        self.source=None; self.last_error=''; self.restore_selection=True; self.redo_choices={}
        layout=QVBoxLayout(self); layout.setContentsMargins(8,8,8,8)
        self.summary=QLabel('选择一篇笔记，准备独立修图任务包。'); self.summary.setWordWrap(True); self.summary.hide()
        top=QHBoxLayout(); layout.addLayout(top)
        self.prepare_button=QPushButton('准备任务包'); top.addWidget(self.prepare_button); self.prepare_button.clicked.connect(lambda:self.prepare(False))
        self.copy_button=QPushButton('复制 Skill 指令'); top.addWidget(self.copy_button); self.copy_button.clicked.connect(self.copy_instruction)
        open_button=QPushButton('打开任务目录'); top.addWidget(open_button); open_button.clicked.connect(self.open_directory)
        self.batches=QComboBox(); self.batches.setMinimumContentsLength(12)
        self.batches.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.batches.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);top.insertWidget(0,self.batches,1)
        self.batches.setAccessibleName('当前用图对应的任务包')
        self.batches.setPlaceholderText('按已选图片准备任务包')
        self.batches.currentIndexChanged.connect(self.render)
        status_row=QHBoxLayout();layout.addLayout(status_row)
        self.status=QLabel(); self.status.setWordWrap(True); self.status.setTextFormat(Qt.PlainText); status_row.addWidget(self.status,1)
        self.reference_toggle=QPushButton('商品参考、尺寸与要求');self.reference_toggle.setCheckable(True);status_row.addWidget(self.reference_toggle)
        self.reference_panel=None
        self.reference_toggle.toggled.connect(lambda shown:self.reference_panel.setVisible(shown) if self.reference_panel else None)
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
        self.restore_selection=True; self.signature=None; self.rows=[]; self.sync_batches()

    def sync_batches(self):
        selected=self.batches.currentData(); draft=self.detail['draft']['id'] if self.detail else None
        versions=self.confirmed_versions()
        candidates=[b for b in self.snapshot.get('batches',[]) if b['draft_id']==draft and self.batch_current(b)]
        if self.restore_selection or not selected:
            scored=[(sum(bool(a['adopted_version']) and a['adopted_version']==versions.get(a['slot_id']) for a in self.snapshot.get('attempts',{}).get(b['id'],[])),b['id']) for b in candidates]
            if scored and max(n for n,_ in scored)>0:selected=max(scored,key=lambda pair:pair[0])[1]
            if candidates:self.restore_selection=False
        with QSignalBlocker(self.batches):
            self.batches.clear()
            for b in candidates:
                self.batches.addItem(b['created'][:19]+' · '+b['id'][:8]+' · '+STATES.get(b['state'],b['state']),b['id'])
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
        request=json.loads(batch['request']);copy=self.ui.copy
        return (self.detail['draft']['revision']==batch['expected_revision']
                and self.detail['product']==request['product_snapshot']
                and copy.current and not copy.dirty and copy.current['revision']==batch['copy_revision']
                and [s['id'] for s in self.detail['slots'] if s['active']]==[t['slot_id'] for t in request['targets']])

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
        if not current:b=None;values=[]
        related_jobs={a['processing_job']:self.snapshot.get('jobs',{}).get(a['processing_job']) for a in values if a['processing_job']}
        signature=(key,encode_view(values),encode_view(related_jobs),current,
                   tuple((s['id'],str(s['path'])) for s in self.detail['slots'] if s['active']) if self.detail else ())
        if signature==self.signature:return
        previous={r['slot']: (r['check'].isChecked(),r['combo'].currentData(),r['combo'].itemData(0)) for r in self.rows}
        if self.signature and self.signature[0]!=key:previous={}
        same_batch=bool(self.signature and self.signature[0]==key)
        self.signature=signature; self.rows=[]
        scroll_position=self.scroll.verticalScrollBar().value()
        reference_open=getattr(self, 'reference_toggle', None)
        reference_open=bool(reference_open and reference_open.isChecked() and same_batch)
        content=QWidget(); box=QVBoxLayout(content); box.setContentsMargins(4,4,4,4)
        self.card_grid=CardGrid()
        self.reference_toggle.setVisible(bool(b))
        with QSignalBlocker(self.reference_toggle): self.reference_toggle.setChecked(reference_open)
        self.reference_panel=None
        if b or self.detail:
            request=json.loads(b['request']) if b else dict(references=[],instructions='',targets=[dict(slot_id=s['id'],position=i+1,path=str(s['path'])) for i,s in enumerate(s for s in self.detail['slots'] if s['active'])])
            reference_panel=QWidget();reference_box=QVBoxLayout(reference_panel);reference_box.setContentsMargins(0,0,0,0)
            self.reference_panel=reference_panel
            box.addWidget(reference_panel);reference_panel.setVisible(reference_open)
            info=QLabel('尺寸：'+(request.get('product_size') or '按参考核对')+'\n要求：'+request['instructions']); info.setWordWrap(True); info.setTextFormat(Qt.PlainText); reference_box.addWidget(info)
            from .library_ui import Gallery
            from PySide6.QtWidgets import QListWidgetItem
            from PySide6.QtGui import QIcon
            from PySide6.QtCore import QSize
            references=Gallery();references.setIconSize(QSize(56,56));references.setFixedHeight(104);references.setWrapping(False);reference_box.addWidget(references)
            for ref in request['references']:
                item=QListWidgetItem('商品参考' if ref['role']=='product' else '佩戴参考')
                try:item.setIcon(QIcon(QPixmap(str(safe_path(self.service.directory(b),ref['path'])))))
                except Exception:item.setText('缺少参考')
                references.addItem(item)
            box.addWidget(self.card_grid,1)
            for target in request['targets']:
                card=QFrame();card.setObjectName('skillImageCard')
                card.setStyleSheet('QFrame#skillImageCard {background: white; border: 1px solid #dce5e1; border-radius: 10px;}')
                self.card_grid.cards.append(card)
                card_box=QVBoxLayout(card);card_box.setContentsMargins(10,10,10,10);card_box.setSpacing(6)
                row={'slot':target['slot_id'], 'card':card}; heading=QHBoxLayout();card_box.addLayout(heading)
                heading.addWidget(QLabel('图 '+str(target['position'])+(' · 封面' if target['position']==1 else '')))
                heading.addStretch()
                row['check']=QCheckBox('需要重做');row['check'].setAccessibleName('需要重做图 '+str(target['position']));heading.addWidget(row['check'])
                row['check'].setEnabled(bool(b))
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
                old=previous.get(row['slot'])
                adopted=next((a for a in candidates if a['adopted_version'] and a['adopted_version']==confirmed.get(row['slot'])),None)
                if old and old[1] is None and candidates:old=None
                if not old and adopted:row['combo'].setCurrentIndex(row['combo'].findData(adopted['attempt']))
                if old and row['combo'].findData(old[1])>=0:row['combo'].setCurrentIndex(row['combo'].findData(old[1]))
                row['check'].setChecked(bool(b) and self.redo_choices.get((key,row['slot']),False))
                if row['check'].isChecked() and candidates and (not old or candidates[0]['attempt'] != old[2]):
                    row['combo'].setCurrentIndex(0)
                row['check'].toggled.connect(lambda checked,k=key,slot=row['slot']:self.set_redo(k,slot,checked))
                pictures=QHBoxLayout();card_box.addLayout(pictures,1)
                row['before']=CardImage();row['after']=CardImage()
                for caption,label in ((('任务包原图' if b else '当前笔记用图'),row['before']),('AI 成品',row['after'])):
                    column=QVBoxLayout();pictures.addLayout(column,1);column.addWidget(QLabel(caption))
                    label.setAccessibleName('图 '+str(target['position'])+' '+caption+'，点击放大');column.addWidget(label)
                    label.clicked.connect(lambda r=row,t=target,batch=b:self.compare(batch,t,r['combo'].currentData()))
                try:row['before'].display(safe_path(self.service.directory(b),target['path']) if b else target['path'], '原图缺失')
                except Exception:row['before'].display(placeholder='原图缺失')
                actions=QHBoxLayout();card_box.addLayout(actions);actions.addWidget(row['combo'],1);actions.addWidget(enlarge)
                row['issues']=QLabel();row['issues'].setTextFormat(Qt.PlainText);row['issues'].setWordWrap(True);card_box.addWidget(row['issues'])
                def show(_,r=row,items=candidates,batch=b):
                    a=next((a for a in items if a['attempt']==r['combo'].currentData()),None)
                    r['after'].display(placeholder='等待生成' if batch else '请按当前用图准备任务包');r['issues'].clear();r['issues'].hide()
                    if a:
                        v=a['value']; r['issues'].setText('；'.join(v['issues']));r['issues'].setVisible(bool(v['issues']))
                        r['combo'].setToolTip(r['combo'].currentText()+'\n'+('；'.join(v['issues']) or '采用前请对照原图确认。'))
                        if v.get('output'):
                            try:r['after'].display(safe_path(self.service.directory(batch),v['output'],True), '结果文件不可用')
                            except Exception:r['after'].display(placeholder='结果文件不可用')
                        else:r['after'].display(placeholder=RESULTS.get(v['status'],'暂无成品'))
                row['combo'].currentIndexChanged.connect(show)
                row['combo'].currentIndexChanged.connect(self.notify_flow)
                show(0);self.rows.append(row)
        else:
            hint=QLabel('准备任务包后，在此逐张对照原图与 AI 成品。');hint.setWordWrap(True);box.addWidget(hint)
        self.card_grid.reflow()
        if not self.rows: box.addStretch()
        old=self.scroll.takeWidget()
        if old:old.deleteLater()
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(scroll_position)
        self.notify_flow()

    def notify_flow(self, *_):
        if hasattr(self.ui, 'content_flow'): self.ui.content_flow.schedule_refresh()

    def set_redo(self, batch, slot, checked):
        self.redo_choices[batch,slot]=checked
        self.notify_flow()

    def adoption_plan(self):
        """Use displayed versions; redo and missing results block the entire action."""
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
            self.snapshot=service.scan();self.signature=None
            self.ui.update_media_record(detail)
            self.message.setText('AI 成品已采用并保存。请进入“去暗水印”步骤，单独启动本地模型处理。')
            self.poll(True)
            if callable(on_done): on_done()
        self.ui.host.busy(work,ready,on_error if callable(on_error) else lambda e:self.message.setText('采用未完成：'+str(e)),controls=self.ui.local_controls()+[self])



def encode_view(value): return json.dumps(value,sort_keys=True,ensure_ascii=False)
