"""Skill workspace: independent polling, explicit file handoff, formal adoption."""
import json
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QScrollArea, QCheckBox, QLineEdit, QPlainTextEdit, QDialog,
    QDialogButtonBox, QFileDialog, QApplication, QFormLayout, QSizePolicy)
from .skill_jobs import SkillJobs, safe_path


STATES = {'prepared':'已准备／等待执行','running':'修图中','paused':'已暂停','awaiting_review':'等待确认'}
RESULTS = {'pending':'等待','ready':'自检合格','needs_review':'需要复核','failed':'失败','needs_input':'待补充'}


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
        self.source=None; self.last_error=''
        layout=QVBoxLayout(self); layout.setContentsMargins(8,8,8,8)
        self.summary=QLabel('选择一篇笔记，准备独立修图任务包。'); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        top=QHBoxLayout(); layout.addLayout(top)
        self.prepare_button=QPushButton('准备任务包'); top.addWidget(self.prepare_button); self.prepare_button.clicked.connect(lambda:self.prepare(False))
        self.copy_button=QPushButton('复制 Skill 指令'); top.addWidget(self.copy_button); self.copy_button.clicked.connect(self.copy_instruction)
        open_button=QPushButton('打开任务目录'); top.addWidget(open_button); open_button.clicked.connect(self.open_directory)
        self.batches=QComboBox(); self.batches.setMinimumContentsLength(12); layout.addWidget(self.batches)
        self.batches.currentIndexChanged.connect(self.render)
        self.status=QLabel(); self.status.setWordWrap(True); self.status.setTextFormat(Qt.PlainText); layout.addWidget(self.status)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); layout.addWidget(self.scroll,1)
        self.feedback=QLineEdit(); self.feedback.setPlaceholderText('选择需重做的图片，在此填写反馈'); self.feedback.setAccessibleName('重做反馈'); layout.addWidget(self.feedback)
        bottom=QHBoxLayout(); layout.addLayout(bottom)
        self.adopt_button=QPushButton('采用选中成品'); bottom.addWidget(self.adopt_button); self.adopt_button.clicked.connect(self.adopt)
        redo=QPushButton('复制重做指令'); bottom.addWidget(redo); redo.clicked.connect(lambda:self.copy_instruction(True))
        refresh=QPushButton('刷新结果'); bottom.addWidget(refresh); refresh.clicked.connect(lambda:self.poll(True))
        self.message=QLabel(); self.message.setTextFormat(Qt.PlainText); self.message.setWordWrap(True); layout.addWidget(self.message)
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
            self.signature=None; self.feedback.clear(); self.message.clear()
        self.prepare_button.setEnabled(bool(detail)); self.sync_batches()

    def sync_batches(self):
        selected=self.batches.currentData(); draft=self.detail['draft']['id'] if self.detail else None
        with QSignalBlocker(self.batches):
            self.batches.clear()
            for b in self.snapshot.get('batches',[]):
                if b['draft_id']==draft:self.batches.addItem(b['created'][:19]+' · '+b['id'][:8]+' · '+STATES.get(b['state'],b['state']),b['id'])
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

    def render(self, *_):
        key=self.batches.currentData(); self.copy_button.setEnabled(bool(key))
        b=next((b for b in self.snapshot.get('batches',[]) if b['id']==key),None)
        self.summary.setText((self.detail['product']['name']+' · 每篇独立执行，其他篇可继续准备。') if self.detail else '选择一篇笔记。')
        values=self.snapshot.get('attempts',{}).get(key,[])
        error=self.snapshot.get('errors',{}).get(key,'')
        self.status.setText((STATES.get(b['state'],'')+' · '+b['message'] if b else '尚未准备任务包')+(' · 拒收：'+error if error else ''))
        if b and self.detail and (self.detail['draft']['revision']!=b['expected_revision'] or self.detail['product']!=json.loads(b['request'])['product_snapshot']):
            self.status.setText(self.status.text()+' · 图片或商品已变化，请重新准备任务包；旧候选保留。')
        related_jobs={a['processing_job']:self.snapshot.get('jobs',{}).get(a['processing_job']) for a in values if a['processing_job']}
        signature=(key,encode_view(values),encode_view(related_jobs))
        if signature==self.signature:return
        previous={r['slot']: (r['check'].isChecked(),r['combo'].currentData(),r['combo'].itemData(0)) for r in self.rows}
        if self.signature and self.signature[0]!=key:previous={}
        self.signature=signature; self.rows=[]
        content=QWidget(); box=QVBoxLayout(content)
        if b:
            request=json.loads(b['request'])
            reference_panel=QWidget();reference_box=QVBoxLayout(reference_panel);reference_box.setContentsMargins(0,0,0,0)
            toggle=QPushButton('查看本批商品参考、尺寸与要求');toggle.setCheckable(True);box.addWidget(toggle)
            box.addWidget(reference_panel);reference_panel.hide();toggle.toggled.connect(reference_panel.setVisible)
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
            for target in request['targets']:
                row={'slot':target['slot_id']}; heading=QHBoxLayout();box.addLayout(heading)
                row['check']=QCheckBox('图 '+str(target['position'])); heading.addWidget(row['check'])
                row['combo']=QComboBox(); heading.addWidget(row['combo'],1)
                enlarge=QPushButton('放大对比');heading.addWidget(enlarge)
                enlarge.clicked.connect(lambda _,r=row,t=target,batch=b:self.compare(batch,t,r['combo'].currentData()))
                candidates=[a for a in values if a['slot_id']==target['slot_id']]
                for a in candidates:
                    job=self.snapshot.get('jobs',{}).get(a['processing_job'],{})
                    phase=(' · 去暗水印 '+{'succeeded':'完成','failed':'失败','interrupted':'中断','queued':'等待','running':'处理中'}.get(job.get('state'),job.get('state','')) if job else ' · 已采用，待处理' if a['adopted_version'] else '')
                    row['combo'].addItem(f"尝试 {a['attempt']} · {RESULTS[a['value']['status']]}"+phase,a['attempt'])
                if not candidates:row['combo'].addItem('尚无结果',None)
                old=previous.get(row['slot'])
                if old and candidates and (old[2] is None or candidates[0]['attempt']>old[2]):old=None
                if old and row['combo'].findData(old[1])>=0:row['combo'].setCurrentIndex(row['combo'].findData(old[1]))
                row['check'].setChecked(old[0] if old else bool(candidates and candidates[0]['value']['status']=='ready' and not candidates[0]['adopted_version']))
                pictures=QHBoxLayout();box.addLayout(pictures)
                row['before']=QLabel();row['after']=QLabel()
                for caption,label in (('原目标图',row['before']),('AI 成品',row['after'])):
                    column=QVBoxLayout();pictures.addLayout(column,1);column.addWidget(QLabel(caption))
                    label.setMinimumHeight(130);label.setMinimumWidth(80);label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);label.setAlignment(Qt.AlignCenter);column.addWidget(label)
                try:row['before'].setPixmap(QPixmap(str(safe_path(self.service.directory(b),target['path']))).scaled(260,200,Qt.KeepAspectRatio,Qt.SmoothTransformation))
                except Exception:row['before'].setText('原图缺失')
                row['issues']=QLabel();row['issues'].setTextFormat(Qt.PlainText);row['issues'].setWordWrap(True);box.addWidget(row['issues'])
                def show(_,r=row,items=candidates,batch=b):
                    a=next((a for a in items if a['attempt']==r['combo'].currentData()),None)
                    r['after'].clear();r['issues'].clear()
                    if a:
                        v=a['value']; r['issues'].setText('；'.join(v['issues']) or '自检无问题，采用前请对照原图确认。')
                        if v.get('output'):
                            try:r['after'].setPixmap(QPixmap(str(safe_path(self.service.directory(batch),v['output'],True))).scaled(260,200,Qt.KeepAspectRatio,Qt.SmoothTransformation))
                            except Exception:r['after'].setText('结果文件不可用')
                row['combo'].currentIndexChanged.connect(show);show(0);self.rows.append(row)
        box.addStretch(); old=self.scroll.takeWidget()
        if old:old.deleteLater()
        self.scroll.setWidget(content)

    def compare(self, batch, target, attempt):
        from .production_ui import ImagePreview
        candidate=next((a for a in self.snapshot.get('attempts',{}).get(batch['id'],[])
                        if a['slot_id']==target['slot_id'] and a['attempt']==attempt),None)
        dialog=QDialog(self);dialog.setWindowTitle('原目标图 / AI 成品 · 放大对比');dialog.resize(1040,720)
        layout=QVBoxLayout(dialog);images=QHBoxLayout();layout.addLayout(images,1)
        paths=[('原目标图',target['path']),('AI 成品',candidate['value'].get('output') if candidate else None)]
        try:
            for title,path in paths:
                column=QVBoxLayout();images.addLayout(column,1);column.addWidget(QLabel(title))
                preview=ImagePreview();column.addWidget(preview,1)
                if path:preview.display(safe_path(self.service.directory(batch),path))
            close=QPushButton('关闭');close.clicked.connect(dialog.accept);layout.addWidget(close)
            dialog.exec()
        except Exception as exc:self.message.setText('图片无法预览：'+str(exc))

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

    def adopt(self):
        if self.ui.host.future is not None or self.ui.processing.running or not self.ui.flush_copy():return
        key=self.batches.currentData();selected=[(r['slot'],r['combo'].currentData()) for r in self.rows if r['check'].isChecked()]
        if not key or not selected:self.message.setText('请勾选要采用的候选图片。');return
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
        self.ui.host.busy(work,ready,lambda e:self.message.setText('采用未完成：'+str(e)),controls=self.ui.local_controls()+[self])



def encode_view(value): return json.dumps(value,sort_keys=True,ensure_ascii=False)
