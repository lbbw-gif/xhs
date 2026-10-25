"""Combined production workspace backed by formal revisions and Codex packages."""
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QSize, QRect, QPoint
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QSizePolicy,
    QSplitter,QPlainTextEdit,QLineEdit,QComboBox,QCheckBox,QMenu,QDialog,QFormLayout,
    QSpinBox,QDialogButtonBox,QFileDialog,QTabWidget,QScrollArea)

from .content_workspace import ContentWorkspace as LegacyFlow
from .copywriting import FIELDS, LABELS
from .copy_diff import paint_pair
from .topic_ui import TopicEditor
from .codex_jobs import CodexJobs
from .codex_runtime import CodexRuntime, settings, validate_settings, DEFAULTS


def text(value):
    item=QLabel(value);item.setTextFormat(Qt.PlainText);item.setWordWrap(True);return item


def action(caption, callback, layout):
    item=QPushButton(caption);item.clicked.connect(callback);layout.addWidget(item);return item


class CodexSettings(QDialog):
    def __init__(self,panel):
        super().__init__(panel);self.panel=panel;self.setWindowTitle('Codex 与改写要求');self.resize(700,600)
        box=QVBoxLayout(self);form=QFormLayout();box.addLayout(form)
        value=settings(panel.ui.host.service)
        self.cli=QLineEdit(value['codex']);row=QHBoxLayout();row.addWidget(self.cli,1)
        action('选择 codex.exe',self.pick,row);form.addRow('本机 Codex CLI',row)
        self.model=QComboBox();self.model.setEditable(True);self.model.addItems([DEFAULTS['model'],'gpt-6-luna'])
        self.model.setEditText(value['model']);self.model.setAccessibleName('Codex 模型');form.addRow('模型',self.model)
        form.addRow('',text('可从下拉列表选择或输入名称；实际可用模型以当前 Codex 账号为准。'))
        self.effort=QComboBox();self.effort.addItems(['low','medium','high','xhigh']);self.effort.setCurrentText(value['effort']);form.addRow('推理强度',self.effort)
        self.copy_time=QSpinBox();self.copy_time.setRange(30,600);self.copy_time.setValue(value['copy_timeout']);self.copy_time.setSuffix(' 秒');form.addRow('文案限时',self.copy_time)
        self.image_time=QSpinBox();self.image_time.setRange(60,1800);self.image_time.setValue(value['image_timeout']);self.image_time.setSuffix(' 秒');form.addRow('每张图片限时',self.image_time)
        box.addWidget(text('使用本机 Codex 已有的 ChatGPT 登录。每轮完成后结束进程，审核期间不持续等待；失败或超时不自动重试。'))
        self.preferences=panel.ui.copy.service.preferences(panel.ui.copy.track)
        tabs=QTabWidget();box.addWidget(tabs,1);self.prompts={}
        for field in FIELDS:
            edit=QPlainTextEdit(self.preferences['prompts'][field]);tabs.addTab(edit,LABELS[field]+'要求');self.prompts[field]=edit
        self.error=text('');box.addWidget(self.error)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(self.save);buttons.rejected.connect(self.reject);box.addWidget(buttons)

    def pick(self):
        path,_=QFileDialog.getOpenFileName(self,'选择 Codex CLI',self.cli.text(),'程序 (*.exe)')
        if path:self.cli.setText(path)

    def save(self):
        try:
            value=dict(codex=self.cli.text().strip(),model=self.model.currentText().strip(),effort=self.effort.currentText(),copy_timeout=self.copy_time.value(),image_timeout=self.image_time.value())
            validate_settings(value)
            self.panel.ui.host.service.db.set('codex_settings',json.dumps(value,ensure_ascii=False))
            self.preferences['prompts']={f:e.toPlainText() for f,e in self.prompts.items()}
            self.panel.ui.copy.service.save_preferences(self.panel.ui.copy.track,self.preferences)
            self.panel.ui.copy.preferences=self.preferences
            self.accept()
        except Exception as exc:self.error.setText(str(exc))


class UnifiedPanel(QWidget):
    def __init__(self,flow):
        super().__init__();self.flow=flow;self.ui=flow.ui;self.loading=True;self.batch=None;self.key=None
        self.candidate=None;self.dirty=False;self.candidate_revision=None;self.slots=[];self.queue=[];self.queue_batch=None;self.image_signature=None;self.image_views={};self.legacy_input_note='';self.legacy_input_signature=None
        self.action_error='';self.pending_image=None;self.recovery_signature=None
        self.runtime=CodexRuntime(self.ui.host.service,self)
        self.runtime.changed.connect(self.status);self.runtime.completed.connect(self.completed)
        from .content_native_views import build_panel
        self.view_choices={}
        build_panel(self)
        self.save_timer=QTimer(self);self.save_timer.setSingleShot(True);self.save_timer.setInterval(500);self.save_timer.timeout.connect(self.flush)
        self.paint_timer=QTimer(self);self.paint_timer.setSingleShot(True);self.paint_timer.timeout.connect(self.paint)
        self.loading=False

    @property
    def jobs(self):return CodexJobs(self.ui.host.service)

    def toggle_tasks(self):
        self.ui.task_pane.setVisible(not self.ui.task_pane.isVisible())

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.flow.ready:self.flow.adapt()
        if hasattr(self,'image_feedback_toggle') and self.image_feedback_toggle.isChecked():QTimer.singleShot(0,self,self.reveal_image_feedback)
        elif hasattr(self,'copy_feedback_toggle') and self.copy_feedback_toggle.isChecked():QTimer.singleShot(0,self,self.reveal_copy_feedback)

    def set_view(self,index):
        if index not in (0,1):return
        if not self.flush() or not self.ui.flush_copy():
            for i,b in enumerate(self.view_buttons):
                with QSignalBlocker(b):b.setChecked(i==self.pages.currentIndex())
            return
        self.pages.setCurrentIndex(index)
        if self.key:self.view_choices[self.key]=index
        for i,b in enumerate(self.view_buttons):
            with QSignalBlocker(b):b.setChecked(i==index)
        self.status()

    def paint_later(self):
        if hasattr(self,'paint_timer'):self.paint_timer.start(0)

    def toggle_copy_feedback(self,expanded):
        self.copy_feedback_panel.setVisible(expanded)
        self.copy_feedback_toggle.setText('收起文案修改' if expanded else '修改文案…')
        if expanded:
            self.feedback.setFocus();QTimer.singleShot(0,self,self.reveal_copy_feedback)
        else:self.stage_scroll.verticalScrollBar().setValue(0)

    def reveal_copy_feedback(self):
        if self.copy_feedback_toggle.isChecked():self.stage_scroll.ensureWidgetVisible(self.feedback)

    def toggle_image_feedback(self,expanded):
        self.image_feedback_panel.setVisible(expanded)
        self.image_feedback_toggle.setText('收起图片修改' if expanded else '修改 / 重做图片…')
        self.status()
        if expanded:QTimer.singleShot(0,self,self.reveal_image_feedback)
        else:self.stage_scroll.verticalScrollBar().setValue(0)

    def reveal_image_feedback(self):
        if self.image_feedback_toggle.isChecked():self.image_scroll.ensureWidgetVisible(self.redo_button)
    def paint(self):
        self.update_copy_mode()
        for field in FIELDS:paint_pair(self.ui.copy.editors[field],self.candidates[field],self.copy_mode=='compare' and self.compare_toggle.isChecked(),monochrome=True)
        self.status()

    def update_copy_mode(self):
        if not hasattr(self,'candidates'):return
        from .content_audits import status
        approved=bool(self.ui.detail and self.ui.host.service.db.submit(lambda c:status(c,self.key)['copy']).result())
        record=next((v for v in self.jobs.copies(self.batch['id']) if v['id']==self.candidate),None) if self.batch else None
        reviewing=bool(record and (record['adopted_revision'] is None or self.dirty))
        self.copy_mode='compare' if reviewing else ('final' if approved else 'original')
        reviewing=self.copy_mode=='compare';compare=reviewing and self.compare_toggle.isChecked()
        self.current_heading.setText('原稿与候选对照' if compare else '候选文案 · 可编辑' if reviewing else '最终文案 · 已确认' if approved else '原文 / 当前文案')
        self.candidate_heading.setVisible(compare)
        for row,field in enumerate(FIELDS):
            current=self.ui.copy.editors[field];candidate=self.candidates[field]
            self.copy_grid.removeWidget(current);self.copy_grid.removeWidget(candidate)
            self.copy_grid.addWidget(current,row*2+2,0,1,1 if compare else 2)
            self.copy_grid.addWidget(candidate,row*2+2,1 if compare else 0,1,1 if compare else 2)
            current.setVisible(not reviewing or compare);candidate.setVisible(reviewing)
        copies=self.jobs.copies(self.batch['id']) if self.batch else []
        self.history.setVisible(bool(copies))
        self.copy_versions_button.setVisible(bool(copies or (self.ui.copy.current and self.ui.copy.current['revision']>1)))
        self.compare_toggle.setVisible(reviewing)
        self.copy_feedback_toggle.setVisible(bool(self.candidate))
        if not self.candidate:self.copy_feedback_toggle.setChecked(False)

    def candidate_changed(self):
        if self.loading or not self.candidate:return
        self.dirty=True;self.save_timer.start();self.paint();self.status()

    def current_changed(self):
        if self.ui.copy.loading:return
        record=self.runtime.record
        if record and record['kind']=='image' and self.ui.detail and self.jobs.batch(record['batch_id'])['draft_id']==self.ui.detail['draft']['id']:
            self.queue=[];self.runtime.stop('当前文案已修改，图片处理停止；请重新审核文案。')

    def flush(self):
        self.save_timer.stop()
        if not self.dirty:return True
        try:
            values={f:e.toPlainText() for f,e in self.candidates.items()}
            self.candidate_revision=self.jobs.save_copy(self.candidate,self.candidate_revision,values)
            self.dirty=False;self.flow.schedule_refresh();return True
        except Exception as exc:
            self.action_error='候选保存失败，编辑内容仍保留：'+str(exc);self.flow.message.setText(self.action_error);return False

    def refresh(self):
        if self.runtime.jobs.library is not self.ui.host.service:
            self.runtime.shutdown();self.runtime.jobs=CodexJobs(self.ui.host.service);self.batch=None;self.key=None
        detail=self.ui.detail;key=detail['draft']['id'] if detail else None
        batch=self.jobs.latest(key) if key else None
        batch_id=batch['id'] if batch else None
        if key!=self.key or batch_id!=(self.batch['id'] if self.batch else None):
            if not self.flush():return
            self.key=key;self.batch=batch;self.candidate=None;self.candidate_revision=None;self.image_signature=None
            self.action_error='';self.pending_image=None;self.recovery_signature=None
            previous_rounds=self.jobs.rounds(batch_id) if batch else []
            default_view=1 if any(r['kind']=='image' for r in previous_rounds) else 0
            self.pages.setCurrentIndex(self.view_choices.get(key,default_view))
            for i,b in enumerate(self.view_buttons):
                with QSignalBlocker(b):b.setChecked(i==self.pages.currentIndex())
            self.compare_toggle.setChecked(False)
            self.feedback.clear();self.copy_feedback_toggle.setChecked(False)
            with QSignalBlocker(self.image_feedback_toggle):self.image_feedback_toggle.setChecked(True)
            self.loading=True
            for f,c in self.scopes.items():
                with QSignalBlocker(c):c.setChecked(self.ui.copy.fields[f].isChecked())
            for e in self.candidates.values():e.setPlainText('')
            self.loading=False
        else:self.batch=batch
        self.refresh_pending_image()
        rounds=self.jobs.rounds(batch_id) if batch and batch['state']=='failed' else []
        last=rounds[-1] if rounds else None
        signature=(batch_id,last['id'],last['updated']) if last else None
        if signature!=self.legacy_input_signature:
            from .codex_records_ui import legacy_input_note
            self.legacy_input_note=legacy_input_note(self.jobs.directory(batch_id)/'rounds'/f"{last['ordinal']:04d}-{last['kind']}") if last and last['state']=='failed' else ''
            self.legacy_input_signature=signature
        if detail:
            shared=self.jobs.shared_session(batch_id) if batch else {'legacy':True}
            suffix=(' · 共用会话第 '+str(shared['position'])+'/5 组') if not shared['legacy'] else ''
            self.product_label.setText(('会话 '+batch['session_id'][:8] if batch and batch['session_id'] else '新会话')+suffix)
            from .topics import Topics
            self.candidates['topics'].set_suggestions([t['name'] for t in Topics(self.ui.host.service).list(self.ui.copy.track) if t['enabled']])
        else:self.product_label.setText('选择笔记开始')
        copies=self.jobs.copies(batch_id) if batch else []
        signature=tuple((v['id'],v['revision']) for v in copies)
        if signature!=getattr(self,'copy_signature',None) or self.history.property('draft')!=key:
            previous=self.candidate
            with QSignalBlocker(self.history):
                self.history.clear();self.history.addItem('选择文案候选',None)
                for i,v in enumerate(copies):self.history.addItem(f"候选 {len(copies)-i} · {v['created'][:19]}",v['id'])
                self.history.setProperty('draft',key)
                self.history.setCurrentIndex(max(0,self.history.findData(previous or (copies[0]['id'] if copies else None))))
            self.copy_signature=signature
            if self.history.currentData()!=self.candidate:self.choose_copy()
        slots=[s for s in detail['slots'] if s['active']] if detail else []
        views=self.resolve_image_views(slots)
        image_signature=(key,tuple((s['id'],str(s['path']),str(views[s['id']]['after']),views[s['id']]['candidate_id']) for s in slots),
                         tuple((v['id'],v['adopted_version']) for v in self.jobs.images(batch_id)) if batch else ())
        if image_signature!=self.image_signature:
            if self.gallery._drag_snapshot:
                from PySide6.QtGui import QDrag
                QDrag.cancel();self.flow.refresh_timer.start(80);return
            current=self.ui.selected_slot()
            previous=current['id'] if current else (self.slots[self.gallery.currentRow()]['id'] if 0<=self.gallery.currentRow()<len(self.slots) else None)
            same_slots=self.gallery.slot_ids()==[s['id'] for s in slots]
            self.slots=slots;self.image_signature=image_signature;self.image_views=views
            with QSignalBlocker(self.gallery):
                if not same_slots:self.gallery.set_images([views[s['id']]['after'] for s in slots])
                for i,s in enumerate(slots):
                    self.gallery.update_image(i,views[s['id']]['after'])
                    self.gallery.item(i).setText('封面' if i==0 else str(i+1));self.gallery.item(i).setData(Qt.UserRole+1,s['id'])
                self.gallery.setCurrentRow(next((i for i,s in enumerate(slots) if s['id']==previous),0) if slots else -1)
            self.select_slot()
        if detail:
            d=detail['draft'];self.gallery.context=(d['track_id'],d['id'],d['revision'])
        self.note_title.setText(self.ui.copy.values()['title'] if detail else '')
        self.paint();self.status()

    def refresh_pending_image(self):
        rounds=self.jobs.rounds(self.batch['id']) if self.batch else []
        images=self.jobs.images(self.batch['id']) if self.batch else []
        signature=(self.batch['id'] if self.batch else None,str(self.runtime.generated_root),
                   tuple((r['id'],r['state'],r['updated']) for r in rounds),tuple(v['round_id'] for v in images))
        if signature!=self.recovery_signature and not self.runtime.running:
            self.pending_image=self.runtime.pending_handoff(self.batch['id']) if self.batch else None
            self.recovery_signature=signature

    def choose_copy(self,*_):
        selected=self.history.currentData()
        if selected==self.candidate:return
        previous=self.candidate
        if not self.flush():
            with QSignalBlocker(self.history):self.history.setCurrentIndex(self.history.findData(previous))
            return
        record=next((x for x in self.jobs.copies(self.batch['id']) if x['id']==selected),None) if self.batch else None
        self.candidate=selected;self.candidate_revision=record['revision'] if record else None
        self.loading=True;values=json.loads(record['values_json']) if record else {}
        for f,e in self.candidates.items():e.setPlainText(values.get(f,''));e.setReadOnly(not record)
        self.loading=False;self.paint();self.status()

    def selected_slot(self):
        row=self.gallery.currentRow();return self.slots[row] if 0<=row<len(self.slots) else None

    def resolve_image_views(self,slots):
        """Use persisted candidate selection for both the large image and every thumbnail."""
        images={v['id']:v for v in self.jobs.images(self.batch['id'])} if self.batch else {}
        choices={v['slot_id']:v for v in self.jobs.choices(self.batch['id'])} if self.batch else {}
        views={}
        for slot in slots:
            before=slot['path'];after=slot['path'];candidate=images.get(choices.get(slot['id'],{}).get('selected_id'))
            if candidate and candidate['slot_id']!=slot['id']:candidate=None
            try:before,_=self.ui.service.original_image(slot)
            except (ValueError,OSError):before=None
            if candidate:after=self.ui.host.service.root/candidate['path']
            views[slot['id']]=dict(before=before,after=after,candidate_id=candidate['id'] if candidate else None,
                                  review=candidate.get('image_review') if candidate else None)
        return views

    def select_slot(self,*_):
        slot=self.selected_slot();row=self.gallery.currentRow()
        self.ui.gallery.setCurrentRow(row)
        with QSignalBlocker(self.versions),QSignalBlocker(self.redo),QSignalBlocker(self.image_feedback):
            self.versions.clear();self.versions.addItem('当前图片',None)
            values=[v for v in self.jobs.images(self.batch['id']) if slot and v['slot_id']==slot['id']] if self.batch else []
            choice=next((v for v in self.jobs.choices(self.batch['id']) if slot and v['slot_id']==slot['id']),{}) if self.batch else {}
            for i,value in enumerate(values):self.versions.addItem(f"Codex 候选 {len(values)-i} · {value['created'][:19]}",value['id'])
            self.versions.setCurrentIndex(max(0,self.versions.findData(choice.get('selected_id'))))
            self.redo.setChecked(bool(choice.get('redo')));self.image_feedback.setText(choice.get('feedback',''))
        self.feedback_context=(self.batch['id'],slot['id']) if self.batch and slot else None
        self.show_photo();self.status()

    def show_photo(self):
        slot=self.selected_slot()
        self.image_quality.clear();self.image_quality.hide()
        if not slot:self.photo.display();self.image_heading.setText('图片 · 暂无图片');return
        view=self.image_views[slot['id']];before=view['before'];after=view['after'];selected=bool(view['candidate_id'])
        review=view['review']
        if review and review.get('state')=='needs_review':
            detail='；'.join(review.get('checks',{}).values())
            planned='expected_count' in review;before_count=review.get('expected_count') if planned else review.get('target_count');after_count=review.get('result_count')
            count_note=f"耳饰件数：{'预期' if planned else '原图'} {before_count if before_count is not None else '未知'}，成品 {after_count if after_count is not None else '未知'}。" if before_count!=after_count else ''
            self.image_quality.setText(count_note+'生成后自检待复核，请对照原图与参考图检查后再审核。');self.image_quality.setToolTip(detail);self.image_quality.show()
        if before is None or (not selected and not slot['adopted_version_id']) or Path(before).resolve()==Path(after).resolve():self.photo.display(after)
        else:self.photo.set_comparison(before,after)
        caption='按住看最初原图' if self.photo.comparison else '最初原图不可用' if before is None else '当前图片' if selected or slot['adopted_version_id'] else '当前原图'
        self.image_heading.setText(f'图片 {self.gallery.currentRow()+1} / {len(self.slots)} · '+caption)

    def execute(self,work):
        try:
            if not self.ui.detail:raise ValueError('请先选择笔记。')
            if self.runtime.running or self.ui.host.future is not None or self.ui.copy.fill_locked or self.ui.processing.running:raise ValueError('当前任务正在处理，请等待或停止。')
            if not self.ui.flush_copy():return
            self.action_error=''
            work();self.ui.refresh_review_states(follow_current=False);self.flow.refresh()
            return True
        except Exception as exc:
            self.action_error=str(exc);self.recovery_signature=None;self.flow.refresh();self.flow.message.setText(self.action_error)
            return False

    def ensure_batch(self):
        if not self.batch:self.prepare()
        self.jobs.compatible(self.batch)
        return self.batch['id']

    def prepare(self):
        d=self.ui.detail['draft'];self.jobs.prepare(d['track_id'],d['id'],settings(self.ui.host.service));self.batch=None
        self.copy_signature=None;self.image_signature=None;self.refresh()

    def new_batch(self):self.execute(self.prepare)

    def generate_copy(self):
        def start():
            key=self.ensure_batch();fields=[f for f,c in self.scopes.items() if c.isChecked()]
            self.runtime.start(key,'copy',fields=fields)
        self.execute(start)

    def rewrite_copy(self):
        def start():
            if not self.candidate or not self.feedback.text().strip():raise ValueError('请先选择文案候选并填写反馈。')
            self.runtime.start(self.ensure_batch(),'copy',fields=[f for f,c in self.scopes.items() if c.isChecked()],
                candidate={f:e.toPlainText() for f,e in self.candidates.items()},feedback=self.feedback.text().strip())
        self.execute(start)

    def confirm_current_copy(self):
        def confirm():
            if self.batch:self.jobs.adopt_copy(self.batch['id'])
            else:
                d=self.ui.detail['draft'];self.flow.service.confirm(d['track_id'],d['id'],'copy',self.ui.copy.current['revision'])
            with QSignalBlocker(self.history):self.history.setCurrentIndex(0)
            self.candidate=None;self.candidate_revision=None
            self.set_view(1)
        self.execute(confirm)

    def workflow_state(self):
        """Read persisted approvals and current candidate identities for UI and actions."""
        from .content_audits import status
        audit=self.ui.host.service.db.submit(lambda c:status(c,self.key)).result() if self.ui.detail else {}
        copies=self.jobs.copies(self.batch['id']) if self.batch else []
        candidate=next((v for v in copies if v['id']==self.candidate),None)
        reviewing=bool(candidate and (candidate['adopted_revision'] is None or self.dirty))
        choices={v['slot_id']:v for v in self.jobs.choices(self.batch['id'])} if self.batch else {}
        images={v['id']:v for v in self.jobs.images(self.batch['id'])} if self.batch else {}
        def ready(slot):
            choice=choices.get(slot['id'],{});image=images.get(choice.get('selected_id'))
            return bool((image and image['slot_id']==slot['id'] or slot['adopted_version_id']) and not choice.get('redo'))
        pending=[s['id'] for s in self.slots if not ready(s)]
        missing=[s['id'] for s in self.slots if choices.get(s['id'],{}).get('selected_id') not in images and not s['adopted_version_id']]
        return dict(copy=bool(audit.get('copy') and not self.ui.copy.dirty),images=bool(audit.get('images')),
                    reviewing=reviewing,pending=pending,missing=missing,ready=bool(self.slots) and not pending)

    def generate_images(self):
        def start():
            if not self.flush():return
            stage=self.workflow_state()
            if not(stage['reviewing'] or stage['copy']):
                raise ValueError('请先生成并检查文案；如不使用 AI，请从“更多处理方式”选择“直接使用当前文案（跳过 AI）”。')
            key=self.ensure_batch();self.paint();self.jobs.adopt_copy(key,self.candidate if stage['reviewing'] else None)
            self.ui.copy.switch_task();self.batch=self.jobs.batch(key)
            self.set_view(1)
            self.queue_batch=key
            choices={c['slot_id']:c for c in self.jobs.choices(key)}
            self.queue=[s['id'] for s in self.slots if s['id'] in stage['pending']]
            if not self.queue:
                self.flow.message.setText('文案已确认，请检查当前全部图片后审核。');return
            self.next_image()
        self.execute(start)

    def next_image(self):
        if not self.queue:return
        slot=self.queue.pop(0)
        choices={c['slot_id']:c for c in self.jobs.choices(self.queue_batch)}
        try:self.runtime.start(self.queue_batch,'image',slot=slot,feedback=choices.get(slot,{}).get('feedback',''))
        except Exception as exc:
            self.queue=[];self.action_error='图片未启动：'+str(exc);self.recovery_signature=None;self.flow.refresh()

    def redo_images(self):
        def start():
            self.ensure_batch();self.save_image_feedback()
            self.queue_batch=self.batch['id']
            marked={c['slot_id'] for c in self.jobs.choices(self.batch['id']) if c['redo']}
            self.queue=[s['id'] for s in self.slots if s['id'] in marked]
            if not self.queue:raise ValueError('请先勾选需要重做的图片。')
            self.next_image()
        self.execute(start)

    def adopt_images(self):
        def adopt():
            if self.batch:self.jobs.adopt_images(self.ensure_batch())
            else:
                d=self.ui.detail['draft'];self.flow.service.confirm(d['track_id'],d['id'],'image',d['revision'])
            detail=self.ui.service.detail(self.ui.detail['draft']['track_id'],self.key)
            self.ui.update_media_record(detail);self.ui.render_detail(detail);self.ui.refresh_review_states()
        self.execute(adopt)

    def confirm_current_images(self):
        def confirm():
            d=self.ui.detail['draft'];self.flow.service.confirm(d['track_id'],d['id'],'image',d['revision'])
        self.execute(confirm)

    def choose_image(self,*_):
        slot=self.selected_slot();candidate=self.versions.currentData()
        if self.batch and slot:
            self.execute(lambda:self.jobs.select_image(self.batch['id'],slot['id'],candidate_id=candidate,clear=candidate is None))
        self.show_photo()

    def mark_redo(self,value):
        slot=self.selected_slot()
        if slot:
            expanded=self.image_feedback_toggle.isChecked();feedback=self.image_feedback.text()
            self.execute(lambda:self.jobs.select_image(self.ensure_batch(),slot['id'],redo=value,feedback=feedback))
            self.select_slot()
            if expanded:self.image_feedback_toggle.setChecked(True)

    def save_image_feedback(self):
        slot=self.selected_slot()
        if not slot or self.runtime.running or self.loading:return False
        value=self.image_feedback.text()
        if not self.batch and value.strip():
            try:
                key=self.ensure_batch()
                self.feedback_context=(key,slot['id'])
                with QSignalBlocker(self.image_feedback):self.image_feedback.setText(value)
                self.set_view(1)
            except Exception as exc:
                self.action_error='图片意见未保存，输入仍保留：'+str(exc);self.status();return False
        context=getattr(self,'feedback_context',None)
        if self.batch and slot and context==(self.batch['id'],slot['id']) and not self.runtime.running:
            try:
                self.jobs.select_image(context[0],context[1],feedback=value)
                if self.action_error.startswith('图片意见未保存'):self.action_error=''
                self.flow.schedule_refresh()
                return True
            except Exception as exc:
                self.action_error='图片意见未保存，输入仍保留：'+str(exc);self.status();return False

    def completed(self,result):
        if result['state']!='succeeded':self.queue=[]
        if result['state']=='succeeded' and result['kind']=='copy' and self.batch and self.batch['id']==result['batch_id']:
            self.candidate=None;self.candidate_revision=None;self.copy_signature=None
        self.recovery_signature=None
        self.flow.refresh()
        if not(self.batch and self.batch['id']==result['batch_id']):
            self.ui.refresh_review_states(follow_current=False)
            if self.queue:QTimer.singleShot(0,self.next_image)
            return
        if result['state']!='succeeded':
            prefix='暂未生成图片，需补充信息：' if result['state']=='needs_input' else '本轮已停止：' if result['state']=='stopped' else '本轮失败：'
            self.flow.message.setText(prefix+result.get('error','请求失败'));return
        if self.queue:QTimer.singleShot(0,self.next_image)
        else:self.flow.message.setText('候选已返回，请在软件中对比并审核。')

    def status(self):
        if not hasattr(self,'stop_button'):return
        busy=self.runtime.running or bool(self.queue);available=bool(self.ui.detail) and self.ui.host.future is None and not self.ui.copy.fill_locked and not self.ui.processing.running
        for control in (self.generate,self.confirm_generate,self.adopt_images_button,self.settings_button,self.references,self.more,self.redo_button,self.versions,self.redo,self.image_feedback,self.random_images,self.image_more,self.ui.resample_button):control.setEnabled(available and not busy)
        stage=self.workflow_state()
        self.generate.setText('生成文案候选')
        count=len(stage['pending'])
        self.confirm_generate.setText(('确认文案并生成图片' if count else '确认文案') if stage['reviewing'] else f'继续生成（{count} 张）')
        self.adopt_images_button.setText('确认全部图片')
        self.copy_versions_button.setEnabled(available and not busy)
        self.history.setEnabled(available and not busy)
        self.rewrite.setEnabled(available and not busy and bool(self.candidate))
        self.copy_feedback_toggle.setEnabled(available and not busy and bool(self.candidate))
        self.feedback.setEnabled(available and not busy and bool(self.candidate))
        slot=self.selected_slot()
        values=[v for v in self.jobs.images(self.batch['id']) if slot and v['slot_id']==slot['id']] if self.batch else []
        choice=next((v for v in self.jobs.choices(self.batch['id']) if slot and v['slot_id']==slot['id']),{}) if self.batch else {}
        can_modify=bool(slot)
        self.image_feedback_toggle.setVisible(can_modify)
        self.image_feedback_toggle.setEnabled(available and not busy)
        self.image_feedback_panel.setVisible(can_modify and self.image_feedback_toggle.isChecked())
        self.versions.setEnabled(available and not busy and bool(slot))
        for edit in self.candidates.values():edit.setReadOnly(busy or not self.candidate)
        if busy:
            if self.runtime.record and self.runtime.record['kind']=='copy':
                self.status_label.setText(f'正在生成文案 · {self.runtime.elapsed} 秒 / {getattr(self.runtime,"limit",0)} 秒（本轮不生成图片）')
            else:self.status_label.setText(f'正在生成图片 · {self.runtime.elapsed} 秒 / {getattr(self.runtime,"limit",0)} 秒 · 后续 {len(self.queue)} 张')
            if self.runtime.record and (not self.batch or self.runtime.record['batch_id']!=self.batch['id']):self.status_label.setText('正在处理另一篇笔记；当前笔记未修改。'+self.status_label.text())
        elif self.flow.index!=0:pass
        elif self.action_error:self.status_label.setText(self.action_error)
        elif self.pending_image:self.status_label.setText('已有生成图片待接收，请点击图片区的“恢复已有图片”，再继续生成缺图。')
        elif self.batch:self.status_label.setText('暂未出图，请查看下方的补充信息提示。' if self.batch['state']=='needs_input' or self.legacy_input_note else self.batch['message'])
        else:self.status_label.setText('先生成并检查文案，再确认生成图片')
        for editor in self.ui.copy.editors.values():editor.setReadOnly(busy or self.ui.copy.fill_locked or not self.ui.detail or self.ui.host.future is not None)
        if self.flow.ready:
            from .content_native_views import update_dock
            update_dock(self.flow,stage,available,busy)
        self.ui.host.update_processing_footer()

    def stop(self):self.queue=[];self.runtime.stop()

    def configure(self):
        if self.ui.detail and self.ui.flush_copy():CodexSettings(self).exec()

    def edit_references(self):self.ui.skill_workspace.edit_references()

    def api_copy(self):
        if not self.ui.detail or not self.ui.flush_copy():return
        from .copy_ui import CopyWorkbench
        dialog=CopyWorkbench(self.ui.host,self.ui.host.service,self.ui.copy.track,[self.ui.copy.key],self.ui.copy.key)
        dialog.exec();dialog.shutdown();self.ui.copy.switch_task();self.flow.refresh()

    def legacy_images(self):
        if not self.ui.detail or not self.ui.flush_copy():return
        panel=self.ui.skill_workspace;parent=panel.parentWidget();dialog=QDialog(self);dialog.setWindowTitle('旧图片任务包与采用');dialog.resize(1150,760)
        box=QVBoxLayout(dialog);box.addWidget(panel);panel.show();panel.adopt_button.show();action('关闭',dialog.accept,box)
        dialog.exec();panel.adopt_button.hide();panel.setParent(parent);parent.layout().addWidget(panel);panel.show();self.flow.refresh()

    def media_action(self,kind):
        if self.runtime.running:return
        if kind=='random':self.ui.resample('images');return
        row=self.gallery.currentRow();self.ui.gallery.setCurrentRow(row)
        if kind=='cover':self.ui.move(first=True)
        elif kind in ('previous','next'):self.ui.move(-1 if kind=='previous' else 1)
        else:
            slot=self.selected_slot()
            if slot:self.ui.save_media(dict(self.ui.detail['draft']),'set_active',(slot['id'],False),lambda:None)

    def enlarge(self):
        if not self.selected_slot():return
        dialog=QDialog(self);dialog.setWindowTitle('图片放大对比');dialog.resize(1100,780);box=QVBoxLayout(dialog);row=QHBoxLayout();box.addLayout(row,1)
        from .production_ui import ImagePreview
        pair=self.photo.comparison
        for caption,path in [('原图',pair[0] if pair else self.selected_slot()['path']),('候选 / 当前图片',pair[1] if pair else self.selected_slot()['path'])]:
            col=QVBoxLayout();row.addLayout(col,1);col.addWidget(text(caption));picture=ImagePreview();picture.display(path);col.addWidget(picture,1)
        action('关闭',dialog.accept,box);dialog.exec()

    def recover_pending_image(self):
        def recover():
            self.recovery_signature=None;self.refresh_pending_image()
            if not self.pending_image:raise ValueError('当前没有等待接收的图片。')
            self.runtime.recover_handoff(self.pending_image['id'])
            self.recovery_signature=None;self.image_signature=None
        if self.execute(recover):self.flow.message.setText('已有图片已恢复，请检查结果；点击“生成图片”继续生成剩余缺图。')

    def shutdown(self):self.queue=[];self.paint_timer.stop();self.runtime.shutdown();self.flush()


class ContentWorkspace(LegacyFlow):
    def __init__(self,ui,outer,editor,header):
        self.ready=False
        super().__init__(ui,outer,editor,header)
        # Keep legacy controllers alive for history, manual imports and old task packs.
        old=ui.editor_scroll.takeWidget();old.setParent(ui);old.hide()
        self.panel=UnifiedPanel(self)
        ui.saved.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);ui.saved.setWordWrap(True)
        self.footer.layout().insertWidget(1,ui.saved,1)
        self.preview_gallery=self.panel.gallery;self.preview_image=self.panel.photo;self.random_images=self.panel.random_images
        ui.workspaces.removeWidget(ui.editor_scroll);ui.editor_scroll.setParent(ui);ui.editor_scroll.hide()
        ui.workspaces.insertWidget(0,self.panel)
        self.buttons[1].hide();self.history_button.hide();self.copy_preview.hide()
        ui.layout().setSpacing(6);ui.layout().setContentsMargins(8,8,8,8)
        ui.products.setFixedHeight(48)
        self.steps.layout().setContentsMargins(12,6,12,6)
        for b in self.buttons:b.setMinimumHeight(42)
        self.footer.layout().setContentsMargins(12,6,12,6)
        self.narrow=None
        from .content_native_views import STYLE,install_dock,finish_workspace
        ui.setStyleSheet(STYLE);ui.tasks.setStyleSheet('QTableWidget {background:white;color:#222;border:0;} QTableWidget::item:selected {background:#eee;color:#111;}')
        install_dock(self)
        finish_workspace(self)
        self.ready=True;self.refresh()

    def switch(self,index):
        if not self.ready:return super().switch(index)
        if index not in (0,1,2,3):return
        if index==1:index=0
        ui=self.ui
        if ui.host.future is not None or not ui.flush_copy():
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
            for i,b in enumerate(self.buttons):
                with QSignalBlocker(b):b.setChecked(i==self.index)
            return
        try:
            if index in (2,3):
                if not ui.detail:raise ValueError('请先选择笔记。')
                d=ui.detail['draft'];self.service.require_reviewed(d['track_id'],d['id'],clean=index==3)
            self.index=index
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(index)
            self.refresh()
        except Exception as exc:
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
            for i,b in enumerate(self.buttons):b.setChecked(i==self.index)
            self.message.setText(str(exc))

    def refresh(self):
        if not self.ready:return super().refresh()
        if self.refreshing:return
        self.refreshing=True
        try:
            ui=self.ui;detail=ui.detail;self.state={}
            if detail:
                d=detail['draft'];self.state=self.service.state(d['track_id'],d['id'])
                if ui.copy.dirty:self.state.update(copy=False,review=False)
            state=self.state
            if self.index in (2,3) and not(state.get('copy') and state.get('images')):self.index=0
            if self.index==3 and (not state.get('clean') or state.get('running')):self.index=2
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
            ui.workspaces.setCurrentIndex(self.index);ui.editor_header.setVisible(self.index!=0)
            self.history_button.hide();ui.resample_button.hide();ui.saved.hide()
            self.heading.setText('去暗水印' if self.index==2 else '成稿预览')
            combined=bool(state.get('copy') and state.get('images'))
            stages=[(0,'图文制作',combined),(2,'去暗水印',state.get('clean')),(3,'成稿预览',state.get('review'))]
            for number,(index,caption,done) in enumerate(stages,1):
                b=self.buttons[index];b.setText(f'{number}  {caption}\n'+('已完成' if done else '待确认'));b.setChecked(self.index==index);b.setEnabled(bool(detail))
            self.progress_label.setText(f'笔记制作流程\n已完成 {sum(bool(s[2]) for s in stages)} / 3 步')
            busy=self.panel.runtime.running or bool(self.panel.queue)
            self.primary.setText(('进入去暗水印' if combined else '进入去暗水印（需双审核）') if self.index==0 else ('检查整篇成稿' if state.get('clean') else f'处理选中图片（{len(self.clean_cards.selected())} 张）') if self.index==2 else '确认成稿并加入清单')
            enabled=bool(detail) and ui.host.future is None and not ui.processing.running and not ui.copy.fill_locked and not busy
            if self.index==0:enabled=enabled and combined
            elif self.index==2:enabled=enabled and (state.get('clean') or bool(self.clean_cards.selected()))
            else:enabled=enabled and state.get('clean') and not(state.get('review') and state.get('queued'))
            self.primary.setEnabled(bool(enabled))
            self.message.setText(('文案：'+('已审核' if state.get('copy') else '待审核')+'　图片：'+('全部已审核' if state.get('images') else '待审核')+'　两项完成后才能继续') if detail and self.index==0 else f"本地处理完成 {state.get('processed',0)} / {state.get('total',0)} 张" if self.index==2 else '核对最终图片与文案后确认，加入清单不会立即发布' if detail else '选择一篇笔记开始')
            ui.processing.setVisible(self.index==2);ui.single_processing.hide()
            if self.index==2:self.clean_cards.refresh()
            self.clean_hint.setText(f"已采用 {state.get('made',0)} / {state.get('total',0)} 张；本地处理与官方检测分别记录。原图和历史版本保留。")
            self.primary.setText(self.primary.text().removesuffix('  →')+'  →')
            self.panel.refresh()
            if self.index==0 and self.panel.legacy_input_note:
                self.message.setText('暂未生成图片，需补充信息：'+self.panel.legacy_input_note+'（原失败记录保留）')
            elif self.index==0 and self.panel.batch and self.panel.batch['state']=='needs_input':
                self.message.setText('暂未生成图片，需补充信息：'+self.panel.batch['message'])
            if self.index==0 and self.panel.action_error:self.message.setText(self.panel.action_error)
            self.preview_slots=self.panel.slots
            if detail:
                from .topics import parse_topics
                self.preview_topics.setText('  '.join('#'+t for t in parse_topics(ui.copy.values()['topics'])) or '暂无话题')
            if self.index==3:self.review_preview.refresh(detail,ui.copy.values(),state,ui.active_slots())
            self.adapt();self.refresh_clean_sources()
        finally:self.refreshing=False

    def advance(self):
        if not self.ready:return super().advance()
        if self.index==0:
            action=getattr(self,'primary_action','')
            if action=='copy':self.panel.set_view(0)
            elif action=='images':self.panel.set_view(1)
            elif action=='import':self.ui.import_images()
            elif action=='clean':self.switch(2)
        elif self.index==2:
            if not self.ui.detail or not self.ui.flush_copy():return
            if self.state.get('clean'):self.switch(3)
            else:self.process_current(dict(self.ui.detail['draft']))
        else:super().advance()

    def adapt(self):
        if not self.ready:return super().adapt()
        if hasattr(self.ui.host,'navigation') and not self.ui.host.navigation.header.property('native_content'):
            header=self.ui.host.navigation.header;header.setProperty('native_content',True)
            header.setStyleSheet('QFrame#appHeader {background:white;border-bottom:1px solid #ddd;} QPushButton#primaryNav:checked {color:#111;background:white;border-bottom:2px solid #222;} QPushButton#primaryNav:focus {border-color:#333;}')
        narrow=self.ui.width()<1350
        if narrow!=self.narrow:
            self.narrow=narrow;self.ui.task_pane.setVisible(not narrow)
        self.panel.tasks_button.setVisible(narrow)
        self.ui.loading_cover.setGeometry(QRect(self.ui.workspaces.mapTo(self.ui,QPoint(0,0)),self.ui.workspaces.size()))
        self.progress_label.hide()
        self.review_preview.adapt(self.review_page.viewport().width())
