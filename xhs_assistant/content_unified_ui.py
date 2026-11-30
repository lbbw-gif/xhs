"""Combined production workspace backed by formal revisions and Codex packages."""
from html import escape
import json
from pathlib import Path
from queue import Empty, SimpleQueue

from PySide6.QtCore import Qt, QTimer, QSignalBlocker, QSize, QRect, QPoint, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,QSizePolicy,
    QSplitter,QPlainTextEdit,QLineEdit,QComboBox,QCheckBox,QMenu,QDialog,QFormLayout,
    QSpinBox,QDialogButtonBox,QFileDialog,QTabWidget,QScrollArea,QMessageBox)

from .content_workspace import ContentWorkspace as LegacyFlow
from .copywriting import FIELDS, LABELS
from .copy_diff import paint_pair
from .topic_ui import TopicEditor
from .codex_jobs import CodexJobs
from .codex_runtime import CodexRuntime, settings, validate_settings, DEFAULTS
from .local_live import MOTIONS
from .note_android_live import DEFAULT_MOTION, NoteAndroidLive
from .photo_location import last_anchor, note_anchor, save_anchor
from .mobile_distribution import MobileDistribution
from . import image_creative, manual_notes


LIVE_STAGE = 4
LIVE_MOTION_PREFERENCE = 'local_live_motion'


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


class ImageCreativeChoice(QComboBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class ImageCreativeControls(QWidget):
    def __init__(self):
        super().__init__()
        self.context = None
        self.value = image_creative.DEFAULT.copy()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        box.addLayout(form)
        self.choices = {}
        for key, title, options, row, column, span in (
            ('camera', '拍摄', image_creative.LEVELS.items(), 0, 0, 1),
            ('background', '背景', image_creative.LEVELS.items(), 0, 2, 1),
            ('person', '人物', image_creative.PEOPLE.items(), 1, 0, 3),
        ):
            control = ImageCreativeChoice()
            control.setFocusPolicy(Qt.StrongFocus)
            for value, label in options:
                control.addItem(label, value)
            control.setAccessibleName(title)
            label = text(title)
            label.setBuddy(control)
            form.addWidget(label, row, column)
            form.addWidget(control, row, column + 1, 1, span)
            self.choices[key] = control
        self.model_panel = QWidget()
        model_box = QHBoxLayout(self.model_panel)
        model_box.setContentsMargins(0, 0, 0, 0)
        self.preview = text('未上传模特图')
        self.preview.setAccessibleName('指定模特图')
        self.preview.setAlignment(Qt.AlignCenter)
        model_box.addWidget(self.preview, 1)
        self.upload_model = action('上传模特图…', self.pick, model_box)
        self.remove_model = action('移除', self.remove, model_box)
        box.addWidget(self.model_panel)
        self.error = text('')
        box.addWidget(self.error)
        self.error.hide()
        for key in ('camera', 'background'):
            self.choices[key].setToolTip('所有笔记共用，修改后自动保存')
            self.choices[key].currentIndexChanged.connect(self.save_levels)
        self.choices['person'].setToolTip('自动记住上次选择，上传的模特图按笔记保存')
        self.choices['person'].currentIndexChanged.connect(self.save_person)
        self.refresh_model()

    def set_draft(self, library, draft):
        context = (library, draft['track_id'], draft['id']) if draft else None
        if context == self.context:
            return
        self.context = context
        self.value = image_creative.preferences(library, context[2]) if context else image_creative.DEFAULT.copy()
        self.error.hide()
        self.show_saved_values()

    def show_saved_values(self):
        for key, control in self.choices.items():
            with QSignalBlocker(control):
                control.setCurrentIndex(control.findData(self.value[key]))
        self.refresh_model()

    def refresh_model(self):
        self.model_panel.setVisible(bool(self.context) and self.value['person'] == 'uploaded')
        has_model = bool(self.value['model_asset'])
        self.remove_model.setEnabled(has_model)
        self.upload_model.setText('替换模特图…' if has_model else '上传模特图…')
        if self.model_panel.isHidden():
            return
        if not has_model:
            self.preview.setText('未上传模特图')
            return
        try:
            path = image_creative.model_path(self.context[0], self.value)
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            image = reader.read()
            if image.isNull():
                raise ValueError('模特图无法预览')
            self.preview.setPixmap(QPixmap.fromImage(image).scaled(56, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except (ValueError, OSError):
            self.preview.setText('模特图无法读取，请重新上传')

    def save_levels(self, _index):
        if not self.context:
            return
        camera = self.choices['camera'].currentData()
        background = self.choices['background'].currentData()
        try:
            image_creative.save_levels(self.context[0], camera, background)
            self.value.update(camera=camera, background=background)
            self.error.hide()
        except Exception as exc:
            self.show_save_error(exc)

    def pick(self):
        context = self.context
        path,_ = QFileDialog.getOpenFileName(self, '选择指定模特图', '', '图片 (*.jpg *.jpeg *.png *.webp *.bmp)')
        if path and context == self.context and self.isEnabled():
            self.save_person(upload=Path(path))

    def remove(self):
        self.save_person(remove=True)

    def save_person(self, _index=None, *, upload=None, remove=False):
        if not self.context:
            return
        try:
            value = {**self.value, 'person': self.choices['person'].currentData()}
            if remove:
                value['model_asset'] = None
            image_creative.save(*self.context, value, upload)
            self.value = image_creative.preferences(self.context[0], self.context[2])
            self.show_saved_values()
            self.error.hide()
        except Exception as exc:
            self.show_save_error(exc)

    def show_save_error(self, error):
        self.show_saved_values()
        self.error.setText('未能保存图片设置：'+str(error))
        self.error.show()


class UnifiedPanel(QWidget):
    def __init__(self,flow):
        super().__init__();self.flow=flow;self.ui=flow.ui;self.loading=True;self.batch=None;self.key=None
        self.candidate=None;self.dirty=False;self.candidate_revision=None;self.slots=[];self.queue=[];self.queue_batch=None;self.image_signature=None;self.image_views={};self.legacy_input_note='';self.legacy_input_signature=None
        self.action_error='';self.pending_image=None;self.recovery_signature=None;self.queue_creative=None
        self.runtime=CodexRuntime(self.ui.host.service,self)
        self.runtime.changed.connect(self.status);self.runtime.completed.connect(self.completed)
        from .codex_queue import CodexQueue
        self.bulk=CodexQueue(self.runtime,self)
        self.bulk.changed.connect(self.bulk_changed)
        self.bulk.copy_ready.connect(self.select_new_copy)
        outer=QVBoxLayout(self);outer.setContentsMargins(12,8,12,8);outer.setSpacing(8)
        tools=QHBoxLayout();outer.addLayout(tools)
        self.tasks_button=action('任务清单',self.toggle_tasks,tools)
        self.bulk_button=QPushButton('批量二创');tools.addWidget(self.bulk_button)
        bulk_menu=QMenu(self.bulk_button);self.bulk_button.setMenu(bulk_menu)
        bulk_menu.addAction('批量生成文案',lambda:self.submit_bulk('copy'))
        bulk_menu.addAction('批量生成图片',lambda:self.submit_bulk('image'))
        bulk_menu.addAction('查看批量进度',self.show_bulk)
        self.product_label=text('选择笔记开始');self.product_label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);tools.addWidget(self.product_label,1)
        self.references=action('商品参考与修图要求',self.edit_references,tools)
        self.settings_button=action('Codex 设置',self.configure,tools)
        more=QPushButton('更多处理方式');menu=QMenu(more);more.setMenu(menu);tools.addWidget(more)
        menu.addAction('原文字 API 改写',self.api_copy)
        menu.addAction('旧图片任务包与采用',self.legacy_images)
        menu.addAction('直接使用当前文案（跳过 AI）',self.confirm_current_copy)
        menu.addAction('审核确认当前全部图片（导入 / 旧包）',self.confirm_current_images)
        menu.addAction('重新准备 Codex 任务包',self.new_batch)
        self.restore_images_action=menu.addAction('恢复上一任务包的图片候选',self.restore_previous_images)
        menu.aboutToShow.connect(self.update_restore_images_action)
        self.more=more
        self.splitter=QSplitter(Qt.Horizontal);self.splitter.setChildrenCollapsible(False)
        self.stage_scroll=QScrollArea();self.stage_scroll.setWidgetResizable(True);self.stage_scroll.setFrameShape(QScrollArea.NoFrame)
        self.stage_scroll.setWidget(self.splitter);outer.addWidget(self.stage_scroll,1)
        left=QWidget();left.setMinimumWidth(420);self.splitter.addWidget(left)
        box=QVBoxLayout(left);box.setContentsMargins(0,0,8,0);box.setSpacing(8)
        heading=QHBoxLayout();box.addLayout(heading)
        self.current_heading=text('原文');self.candidate_heading=text('Codex 候选 · 可编辑')
        heading.addWidget(self.current_heading,1);heading.addWidget(self.candidate_heading,1)
        self.copy_versions_button=QPushButton('文案版本');self.copy_versions_button.clicked.connect(flow.copy_history)
        self.history=QComboBox();self.history.setMinimumContentsLength(10);self.history.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.history.setMaximumWidth(260);self.history.setAccessibleName('文案候选版本');self.history.currentIndexChanged.connect(self.choose_copy)
        grid=QGridLayout();self.copy_grid=grid;grid.setContentsMargins(0,0,0,0);grid.setHorizontalSpacing(10);box.addLayout(grid,1)
        self.candidates={};self.scopes={};self.source_actions={}
        for row,field in enumerate(FIELDS):
            check=QCheckBox(LABELS[field]);check.setChecked(True);self.scopes[field]=check
            if field == 'topics':
                grid.addWidget(check,row*2,0,1,2)
            else:
                label_row=QHBoxLayout()
                label_row.addWidget(check)
                more_text=QPushButton('⋯')
                more_text.setAccessibleName(LABELS[field]+'来源操作')
                more_text.setToolTip(LABELS[field]+'来源操作')
                source_menu=QMenu(more_text)
                self.source_actions[field]=source_menu.addAction(
                    '永久删除来源'+LABELS[field]+'…',lambda f=field:self.delete_source_text(f))
                more_text.setMenu(source_menu)
                label_row.addWidget(more_text)
                label_row.addStretch()
                grid.addLayout(label_row,row*2,0,1,2)
            check.toggled.connect(lambda value,f=field:self.ui.copy.fields[f].setChecked(value))
            current=self.ui.copy.editors[field]
            if field=='topics':
                current.allow_add=True;current.inline_add=True;current.setReadOnly(current.isReadOnly())
                candidate=TopicEditor(allow_add=True,inline_add=True)
            else:
                candidate=QPlainTextEdit();candidate.setTabChangesFocus(True)
                if field=='title':
                    for edit in (current,candidate):
                        # Leave room for one full line plus the editor and stylesheet padding.
                        edit.setFixedHeight(52)
                        edit.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                        edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                else:current.setMinimumHeight(110);candidate.setMinimumHeight(110)
            grid.addWidget(current,row*2+1,0);grid.addWidget(candidate,row*2+1,1)
            self.candidates[field]=candidate;candidate.textChanged.connect(self.candidate_changed)
            current.textChanged.connect(self.paint_later)
        grid.setColumnStretch(0,1);grid.setColumnStretch(1,1);grid.setRowStretch(3,1)
        a=self.ui.copy.editors['body'].verticalScrollBar();b=self.candidates['body'].verticalScrollBar()
        def sync(source,target):
            with QSignalBlocker(target):target.setValue(round(source.value()*target.maximum()/max(1,source.maximum())))
        a.valueChanged.connect(lambda:sync(a,b));b.valueChanged.connect(lambda:sync(b,a))
        hints=QHBoxLayout();hints.addWidget(self.ui.copy.title_count,1);hints.addWidget(self.ui.copy.save_status);box.addLayout(hints)
        self.splitter.addWidget(self.image_panel());self.splitter.setStretchFactor(0,7);self.splitter.setStretchFactor(1,3);self.splitter.setSizes([850,365])
        copy_actions=QHBoxLayout();box.insertLayout(1,copy_actions)
        self.copy_feedback_toggle=action('修改文案…',lambda:None,copy_actions)
        self.copy_feedback_toggle.setCheckable(True);copy_actions.addStretch()
        copy_actions.addWidget(self.copy_versions_button);copy_actions.addWidget(self.history)
        self.copy_feedback_panel=QWidget();feedback=QVBoxLayout(self.copy_feedback_panel);feedback.setContentsMargins(0,0,0,0)
        label=text('文案修改意见');feedback.addWidget(label)
        row=QHBoxLayout();feedback.addLayout(row)
        self.feedback=QLineEdit();self.feedback.setPlaceholderText('例如：更口语，保留原来的开头');label.setBuddy(self.feedback);row.addWidget(self.feedback,1)
        self.rewrite=action('按反馈重写',self.rewrite_copy,row);box.insertWidget(2,self.copy_feedback_panel)
        self.copy_feedback_panel.hide();self.copy_feedback_toggle.toggled.connect(self.toggle_copy_feedback)
        buttons=QHBoxLayout();outer.addLayout(buttons)
        self.confirm_generate=action('确认文案并生成图片',self.generate_images,buttons)
        self.confirm_candidate_only=action('仅确认文案',self.adopt_candidate_only,buttons)
        self.confirm_edited=action('确认当前文案',self.confirm_current_copy,buttons)
        self.adopt_images_button=action('审核采用全部图片',self.adopt_images,buttons)
        self.generate=action('生成文案',self.generate_copy,buttons)
        buttons.addStretch();self.status_label=text('');buttons.addWidget(self.status_label,1)
        self.stop_button=action('停止',self.stop,buttons)
        self.save_timer=QTimer(self);self.save_timer.setSingleShot(True);self.save_timer.setInterval(500);self.save_timer.timeout.connect(self.flush)
        self.paint_timer=QTimer(self);self.paint_timer.setSingleShot(True);self.paint_timer.timeout.connect(self.paint)
        self.loading=False

    @property
    def jobs(self):return CodexJobs(self.ui.host.service)

    def toggle_tasks(self):
        self.ui.task_pane.setVisible(not self.ui.task_pane.isVisible())

    @property
    def codex_running(self):
        return self.runtime.running or bool(self.queue) or self.bulk.running or self.bulk.enabled

    @property
    def current_busy(self):
        return self.runtime.running or bool(self.queue) or self.bulk.holds(self.key)

    def submit_bulk(self,kind):
        try:
            if self.codex_running or self.ui.host.future is not None:
                raise ValueError('请先等待当前操作结束。')
            if not self.ui.flush_copy() or not self.flush():
                return
            checked=self.ui.checked_tasks()
            if any(row['task_category']!='制作中' for row in checked):
                raise ValueError('请勾选制作中的笔记。')
            self.bulk.submit(checked,kind,[field for field,box in self.scopes.items() if box.isChecked()])
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,'无法开始批量二创',str(exc))
            return
        self.show_bulk()

    def bulk_changed(self):
        self.flow.refresh()

    def select_new_copy(self,batch_id):
        if self.batch and self.batch['id']==batch_id and not self.dirty:
            self.candidate=None;self.candidate_revision=None;self.copy_signature=None

    def show_bulk(self):
        if getattr(self,'bulk_window',None):
            self.bulk_window.raise_()
            return
        dialog=QDialog(self);self.bulk_window=dialog;dialog.setWindowTitle('批量二创进度');dialog.resize(680,390)
        box=QVBoxLayout(dialog);summary=text('');box.addWidget(summary)
        entries=QPlainTextEdit();entries.setReadOnly(True);box.addWidget(entries)
        row=QHBoxLayout();box.addLayout(row)
        pause=action('暂停队列',self.bulk.pause,row)
        resume=action('继续队列',lambda:self.resume_bulk(dialog),row)
        cancel=action('取消等待中的任务',self.bulk.cancel_pending,row)
        action('关闭',dialog.close,row)
        names=dict(queued='排队',running='处理中',succeeded='已完成',failed='失败',
                   waiting='待继续',skipped='已跳过',cancelled='已取消')

        def refresh():
            items=self.bulk.items
            kind=self.bulk.data.get('kind')
            done=sum(item['state']=='succeeded' for item in items)
            failed=sum(item['state']=='failed' for item in items)
            pending=sum(item['state'] in ('queued','waiting','running') for item in items)
            counts=f'完成 {done} 篇 · 失败 {failed} 篇 · 待处理或运行 {pending} 篇'
            if kind=='image':
                counts+=f" · 图片 {sum(item['done'] for item in items)}/{sum(len(item['rounds']) for item in items)} 张"
            summary.setText((('批量文案' if kind=='copy' else '批量图片')+' · '+counts) if items else '暂无批量任务。')
            reference_draft=self.bulk.reference_draft
            entries.setPlainText('\n'.join(
                item['title']+' · '+('正在选商品参考图' if item['draft']==reference_draft else names[item['state']])
                +(f" · {item['done']}/{len(item['rounds'])} 张" if kind=='image' else '')
                +(' · '+item['error'] if item['error'] else '') for item in items))
            pause.setEnabled(self.bulk.enabled)
            resume.setEnabled(bool(pending and not self.bulk.enabled))
            cancel.setEnabled(any(item['state'] in ('queued','waiting') for item in items))

        def closed():
            self.bulk.changed.disconnect(refresh)
            self.bulk_window=None
            dialog.deleteLater()

        self.bulk.changed.connect(refresh)
        dialog.finished.connect(closed)
        refresh();dialog.show()

    def resume_bulk(self,dialog):
        try:
            if self.runtime.running or self.queue:
                raise ValueError('请等单篇生成结束后再继续。')
            self.bulk.resume()
        except (ValueError,OSError) as exc:
            QMessageBox.warning(dialog,'无法继续队列',str(exc))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.flow.ready:self.flow.adapt()
        if hasattr(self,'image_feedback_toggle') and self.image_feedback_toggle.isChecked():QTimer.singleShot(0,self,self.reveal_image_feedback)
        elif hasattr(self,'copy_feedback_toggle') and self.copy_feedback_toggle.isChecked():QTimer.singleShot(0,self,self.reveal_copy_feedback)

    def image_panel(self):
        from .production_ui import ImagePreview
        from .content_filmstrip import Filmstrip
        right=QWidget();right.setMinimumWidth(255);box=QVBoxLayout(right);box.setContentsMargins(8,0,0,0);box.setSpacing(6)
        self.image_heading=text('图片 · 默认成品，按住看原图');box.addWidget(self.image_heading)
        self.creative_controls=ImageCreativeControls()
        self.creative_controls.setVisible(not manual_notes.ENABLED)
        box.addWidget(self.creative_controls)
        self.photo=ImagePreview();self.photo.setMinimumHeight(140);box.addWidget(self.photo,1)
        self.recover_image=action('恢复已有图片（不重新生成）',self.recover_pending_image,box);self.recover_image.hide()
        row=QHBoxLayout();box.addLayout(row)
        action('放大对比',self.enlarge,row)
        self.random_images=action('随机图片',lambda:self.media_action('random'),row)
        more=QPushButton('图片管理');menu=QMenu(more);more.setMenu(menu);row.addWidget(more)
        self.image_more=more
        self.image_source_action=menu.addAction('定位原图来源…',self.locate_image_source)
        menu.aboutToShow.connect(self.update_image_source_action)
        menu.addSeparator()
        for caption,callback in [('导入成品',self.ui.import_images),('替换单张',self.ui.replace_one),('恢复移除图片',lambda:self.ui.restore_dialog.exec()),('图片版本与恢复',lambda:self.ui.version_dialog.exec())]:menu.addAction(caption,callback)
        self.gallery=Filmstrip();self.gallery.setFixedHeight(146)
        self.gallery.can_reorder=lambda:bool(self.ui.detail) and self.ui.host.future is None and not self.current_busy and not self.ui.copy.fill_locked and not self.ui.processing.running
        self.gallery.orderRequested.connect(self.ui.reorder_images)
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff);box.addWidget(self.gallery)
        self.gallery.currentRowChanged.connect(self.select_slot)
        self.gallery.itemDoubleClicked.connect(lambda *_:self.enlarge())
        from .image_context_menu import ImageContextMenu,production_context
        self.image_menu=ImageContextMenu(self.gallery,lambda:production_context(self.ui,self.gallery,self.slots),self.gallery.can_reorder,
            self.media_action,lambda value:self.flow.message.setText(value))
        self.image_guidance_button = action('添加生图前指导…', self.edit_image_guidance, box)
        self.image_feedback_toggle=action('修改 / 重做图片…',lambda:None,box);self.image_feedback_toggle.setCheckable(True)
        self.image_feedback_panel=QWidget();details=QVBoxLayout(self.image_feedback_panel);details.setContentsMargins(0,0,0,0);details.setSpacing(6)
        self.versions=QComboBox();self.versions.setAccessibleName('当前图片与生成候选');details.addWidget(self.versions);self.versions.currentIndexChanged.connect(self.choose_image)
        self.redo=QCheckBox('这一张需要重做');self.redo.toggled.connect(self.mark_redo);details.addWidget(self.redo)
        label=text('重做意见（始终从最初原图生成）');details.addWidget(label)
        self.image_feedback=QLineEdit();self.image_feedback.setPlaceholderText('例如：按佩戴参考调整耳垂位置，保留发丝');label.setBuddy(self.image_feedback)
        self.image_feedback.textChanged.connect(self.image_feedback.setToolTip)
        self.image_feedback.editingFinished.connect(self.save_image_feedback);details.addWidget(self.image_feedback)
        self.redo_button=action('只重做已勾选图片',self.redo_images,details)
        box.addWidget(self.image_feedback_panel);self.image_feedback_panel.hide();self.image_feedback_toggle.toggled.connect(self.toggle_image_feedback)
        self.ui.image_file_tools.hide();self.ui.image_order_tools.hide()
        return right

    def paint_later(self):
        if hasattr(self,'paint_timer'):self.paint_timer.start(0)

    def delete_source_text(self, field):
        copy=self.ui.copy
        if not self.source_actions[field].isEnabled() or not copy.flush():
            return
        source=copy.state['sources'].get(field)
        if not source or not source[field].strip():
            return
        key,track,revision=copy.key,copy.track,copy.current['revision']
        label=LABELS[field]
        prompt=QMessageBox(QMessageBox.Warning,'永久删除来源'+label,
            '将从同一篇对标笔记的当前及历史版本中删除这段原文，并清空当前任务的'+label+'。\n'
            '其他任务及文案版本中的副本会保留。此操作无法撤销。',parent=self)
        prompt.setTextFormat(Qt.PlainText)
        original=source[field]
        preview=original if len(original)<=240 else original[:240]+'…'
        prompt.setInformativeText('资料库原文\n'+preview)
        prompt.setDetailedText(original)
        remove=prompt.addButton('永久删除并清空',QMessageBox.DestructiveRole)
        cancel=prompt.addButton('取消',QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        if prompt.clickedButton()!=remove:
            return
        try:
            count=copy.service.delete_source_text(track,key,revision,field,source['id'],original)
        except Exception as exc:
            QMessageBox.warning(self,'未删除',str(exc))
            return
        copy.switch_task()
        self.ui.host.reload_edited_note(source['note_id'],select=False)
        self.ui.update_task_title(key,copy.current['title'])
        self.flow.refresh()
        copy.save_status.setText(f'已从资料库删除来源{label}（{count} 个版本），当前{label}已清空')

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
        if self.image_feedback_toggle.isChecked():self.stage_scroll.ensureWidgetVisible(self.redo_button)

    def edit_image_guidance(self):
        slot = self.selected_slot()
        if not slot or not self.image_guidance_button.isEnabled():
            return
        draft, slot_id = self.key, slot['id']
        dialog = QDialog(self)
        dialog.setWindowTitle(f'第 {self.gallery.currentRow() + 1} 张图的生图前指导')
        dialog.resize(450, 260)
        box = QVBoxLayout(dialog)
        label = text('给这张原图的调整意见')
        box.addWidget(label)
        editor = QPlainTextEdit(self.jobs.image_guidance(draft).get(slot_id, ''))
        editor.setPlaceholderText('例如：耳饰只放在耳垂，略微露出被发丝挡住的耳饰。')
        label.setBuddy(editor)
        box.addWidget(editor)
        box.addWidget(text('生成时只应用到这张图。清空后保存可移除指导。'))
        error = text('')
        error.hide()
        box.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存指导')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        box.addWidget(buttons)

        def save():
            try:
                self.jobs.save_image_guidance(draft, slot_id, editor.toPlainText())
            except Exception as exc:
                error.setText('未能保存：' + str(exc))
                error.show()
                return
            dialog.accept()

        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        editor.setFocus()
        result = dialog.exec()
        dialog.deleteLater()
        if result:
            self.status()
    def paint(self):
        self.update_copy_mode()
        for field in FIELDS:paint_pair(self.ui.copy.editors[field],self.candidates[field],self.copy_mode=='compare')
        self.status()

    def update_copy_mode(self):
        if not hasattr(self,'candidates'):return
        from .content_audits import status
        approved=bool(self.ui.detail and self.ui.host.service.db.submit(lambda c:status(c,self.key)['copy']).result())
        record=next((v for v in self.jobs.copies(self.batch['id']) if v['id']==self.candidate),None) if self.batch else None
        reviewing=bool(record and (record['adopted_revision'] is None or self.dirty))
        self.copy_mode='compare' if reviewing else ('final' if approved else 'original')
        compare=self.copy_mode=='compare'
        self.current_heading.setText('当前文案' if compare else ('最终文案 · 已确认' if approved else '原文 / 当前文案'))
        self.candidate_heading.setVisible(compare)
        for row,field in enumerate(FIELDS):
            current=self.ui.copy.editors[field]
            self.copy_grid.removeWidget(current)
            self.copy_grid.addWidget(current,row*2+1,0,1,1 if compare else 2)
            self.candidates[field].setVisible(compare)
        copies=self.jobs.copies(self.batch['id']) if self.batch else []
        self.history.setVisible(bool(copies))
        self.copy_versions_button.setVisible(bool(copies or (self.ui.copy.current and self.ui.copy.current['revision']>1)))
        if hasattr(self,'confirm_generate'):
            self.confirm_generate.setText('生成图片' if approved and not compare else '确认文案并生成图片')
            self.copy_feedback_toggle.setVisible(bool(self.candidate))
            if not self.candidate:self.copy_feedback_toggle.setChecked(False)

    def candidate_changed(self):
        if self.loading or not self.candidate:return
        self.dirty=True;self.save_timer.start();self.paint();self.status()

    def flush(self):
        self.save_timer.stop()
        if not self.dirty:return True
        try:
            values={f:e.toPlainText() for f,e in self.candidates.items()}
            self.candidate_revision=self.jobs.save_copy(self.candidate,self.candidate_revision,values)
            self.dirty=False;self.flow.schedule_refresh();return True
        except Exception as exc:self.flow.message.setText('候选保存失败，编辑内容仍保留：'+str(exc));return False

    def refresh(self):
        if self.runtime.jobs.library is not self.ui.host.service:
            if getattr(self,'bulk_window',None):
                self.bulk_window.close()
            self.bulk.shutdown();self.bulk.deleteLater()
            self.runtime.shutdown();self.runtime.jobs=CodexJobs(self.ui.host.service);self.batch=None;self.key=None
            from .codex_queue import CodexQueue
            self.bulk=CodexQueue(self.runtime,self);self.bulk.changed.connect(self.bulk_changed)
            self.bulk.copy_ready.connect(self.select_new_copy)
        detail=self.ui.detail;key=detail['draft']['id'] if detail else None
        batch=self.jobs.latest(key) if key else None
        batch_id=batch['id'] if batch else None
        if key!=self.key or batch_id!=(self.batch['id'] if self.batch else None):
            if not self.flush():return
            self.key=key;self.batch=batch;self.candidate=None;self.candidate_revision=None;self.image_signature=None
            self.action_error='';self.pending_image=None;self.recovery_signature=None
            self.feedback.clear();self.copy_feedback_toggle.setChecked(False);self.image_feedback_toggle.setChecked(False);self.loading=True
            for f,c in self.scopes.items():
                with QSignalBlocker(c):c.setChecked(self.ui.copy.fields[f].isChecked())
            for e in self.candidates.values():e.setPlainText('')
            self.loading=False
        else:self.batch=batch
        if not manual_notes.ENABLED:
            self.creative_controls.set_draft(self.ui.host.service, detail['draft'] if detail else None)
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
            suffix=(f" · 共用会话第 {shared['position']}" + (f"/{shared['limit']}" if shared['limit'] else '')+' 篇') if not shared['legacy'] else ''
            self.product_label.setText(detail['product']['name']+' · '+('会话 '+batch['session_id'][:8] if batch and batch['session_id'] else '新会话')+suffix)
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
                    self.gallery.item(i).setData(Qt.UserRole+1,s['id'])
                self.gallery.setCurrentRow(next((i for i,s in enumerate(slots) if s['id']==previous),0) if slots else -1)
            self.select_slot()
        if detail:
            d=detail['draft'];self.gallery.context=(d['track_id'],d['id'],d['revision'])
        self.paint();self.status()

    def refresh_pending_image(self):
        rounds=self.jobs.rounds(self.batch['id']) if self.batch else []
        images=self.jobs.images(self.batch['id']) if self.batch else []
        signature=(self.batch['id'] if self.batch else None,str(self.runtime.generated_root),
                   tuple(s['id'] for s in self.ui.detail['slots'] if s['active']) if self.ui.detail else (),
                   tuple((r['id'],r['state'],r['updated']) for r in rounds),tuple(v['round_id'] for v in images))
        if signature!=self.recovery_signature and not self.current_busy:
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

    def current_note_image_source(self, slot):
        draft = self.ui.detail['draft']
        return self.ui.host.service.note_image_source(
            draft['track_id'], draft['source_version_id'], slot['source_asset_id'])

    def update_image_source_action(self):
        slot = self.selected_slot()
        if not slot or not self.ui.detail:
            label, enabled = '定位原图来源…', False
        elif slot['source_asset_id']:
            source = self.current_note_image_source(slot)
            label = '原图来源 · 资料库中未找到该图'
            if source:
                title = ' '.join(source['title'].split()) or '未命名笔记'
                title = (title[:28] + '…' if len(title)>28 else title).replace('&','&&')
                label = f'定位原图来源 · 「{title}」第 {source["position"]} 张…'
            enabled = bool(source)
        else:
            label = '查看原图来源 · 本地导入…'
            enabled = any(version['origin']=='外部成品导入' for version in slot['versions'])
        self.image_source_action.setText(label)
        self.image_source_action.setEnabled(enabled and self.ui.host.future is None)

    def locate_image_source(self):
        slot = self.selected_slot()
        if not slot or not self.ui.detail or self.ui.host.future is not None:
            return
        if slot['source_asset_id']:
            source = self.current_note_image_source(slot)
            if source:
                self.ui.host.locate_note_image(source['note_id'],source['id'],slot['source_asset_id'])
            return
        try:
            path, origin = self.ui.service.original_image(slot)
        except (OSError, ValueError) as error:
            self.flow.message.setText(str(error))
            return
        stored = self.ui.host.service.query('SELECT source FROM assets WHERE id=?',(origin['origin_asset_id'],))
        dialog = QMessageBox(self)
        dialog.setWindowTitle('本地导入原图')
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(stored[0]['source'] if stored and stored[0]['source'] else str(path))
        dialog.setIconPixmap(QPixmap(str(path)).scaled(160,160,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        dialog.exec()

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
            views[slot['id']]=dict(before=before,after=after,candidate_id=candidate['id'] if candidate else None)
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
        self.image_feedback.setToolTip(self.image_feedback.text())
        self.show_photo();self.status()

    def show_photo(self):
        slot=self.selected_slot()
        if not slot:self.photo.display();return
        view=self.image_views[slot['id']];before=view['before'];after=view['after'];selected=bool(view['candidate_id'])
        if before is None or (not selected and not slot['adopted_version_id']) or Path(before).resolve()==Path(after).resolve():self.photo.display(after)
        else:self.photo.set_comparison(before,after)
        caption='按住看最初原图' if self.photo.comparison else '最初原图不可用' if before is None else '当前图片' if selected or slot['adopted_version_id'] else '当前原图'
        self.image_heading.setText(f'图片 {self.gallery.currentRow()+1} / {len(self.slots)} · '+caption)

    def execute(self,work):
        try:
            if not self.ui.detail:raise ValueError('请先选择笔记。')
            if self.current_busy or self.ui.host.future is not None or self.ui.copy.fill_locked or self.ui.processing.running:raise ValueError('当前任务正在处理，请等待或停止。')
            if not self.ui.flush_copy():return
            self.action_error=''
            work();self.ui.refresh_review_states(follow_current=False);self.flow.refresh()
            return True
        except Exception as exc:
            self.action_error=str(exc);self.flow.refresh();self.flow.message.setText(self.action_error)
            return False

    def ensure_batch(self):
        if not self.batch:self.prepare()
        self.jobs.compatible(self.batch)
        return self.batch['id']

    def prepare(self):
        d=self.ui.detail['draft'];self.jobs.prepare(d['track_id'],d['id'],settings(self.ui.host.service));self.batch=None
        self.copy_signature=None;self.image_signature=None;self.refresh()

    def new_batch(self):self.execute(self.prepare)

    def update_restore_images_action(self):
        self.restore_images_action.setVisible(bool(self.batch and self.jobs.previous_image_batch(self.batch)))

    def restore_previous_images(self):
        if self.execute(lambda: self.jobs.restore_previous_images(self.batch['id'])):
            self.flow.message.setText('已恢复上一任务包的图片候选和重做勾选。')

    def generate_copy(self):
        def start():
            key=self.ensure_batch();fields=[f for f,c in self.scopes.items() if c.isChecked()]
            self.start_single(key,'copy',fields=fields)
        self.execute(start)

    def rewrite_copy(self):
        def start():
            if not self.candidate or not self.feedback.text().strip():raise ValueError('请先选择文案候选并填写反馈。')
            self.start_single(self.ensure_batch(),'copy',fields=[f for f,c in self.scopes.items() if c.isChecked()],
                candidate={f:e.toPlainText() for f,e in self.candidates.items()},feedback=self.feedback.text().strip())
        self.execute(start)

    def confirm_current_copy(self):
        def confirm():
            d=self.ui.detail['draft'];self.flow.service.confirm(d['track_id'],d['id'],'copy',self.ui.copy.current['revision'])
            with QSignalBlocker(self.history):self.history.setCurrentIndex(0)
            self.candidate=None;self.candidate_revision=None
        self.execute(confirm)

    def adopt_candidate_only(self):
        def confirm():
            if self.flush():
                self.jobs.adopt_copy(self.ensure_batch(),self.candidate)
                self.ui.copy.switch_task()
        self.execute(confirm)

    def start_single(self,batch,kind,**options):
        if self.bulk.running or self.bulk.enabled:
            raise ValueError('请先等待批量队列结束，或暂停队列并等待当前请求结束。')
        from .codex_sessions import workday
        self.runtime.start(batch,kind,daily_day=workday(),**options)

    def workflow_state(self):
        """Read persisted approvals and current candidate identities for UI and actions."""
        from .content_audits import status
        def read(c):
            audit = status(c,self.key)
            audit['previous_copy_confirmation'] = bool(c.execute(
                'SELECT 1 FROM content_confirmations WHERE draft_id=? AND copy_revision IS NOT NULL',
                (self.key,)).fetchone())
            return audit
        audit=self.ui.host.service.db.submit(read).result() if self.ui.detail else {}
        copies=self.jobs.copies(self.batch['id']) if self.batch else []
        candidate=next((v for v in copies if v['id']==self.candidate),None)
        reviewing=bool(candidate and (candidate['adopted_revision'] is None or self.dirty))
        choices={v['slot_id']:v for v in self.jobs.choices(self.batch['id'])} if self.batch else {}
        images={v['id']:v for v in self.jobs.images(self.batch['id'])} if self.batch else {}
        def ready(slot):
            choice=choices.get(slot['id'],{});image=images.get(choice.get('selected_id'))
            return bool(image and image['slot_id']==slot['id'] and not choice.get('redo'))
        pending=[s['id'] for s in self.slots if not ready(s)]
        missing=[s['id'] for s in self.slots if choices.get(s['id'],{}).get('selected_id') not in images]
        return dict(copy=bool(audit.get('copy') and not self.ui.copy.dirty),images=bool(audit.get('images')),
                    previous_copy_confirmation=bool(audit.get('previous_copy_confirmation')),
                    reviewing=reviewing,pending=pending,missing=missing,ready=bool(self.slots) and not pending,
                    marked=sum(bool(choices.get(s['id'],{}).get('redo')) for s in self.slots))

    def generate_images(self):
        def start():
            if self.bulk.running or self.bulk.enabled:
                raise ValueError('请先等待批量队列结束，再启动单篇生图。')
            if not self.flush():return
            stage=self.workflow_state()
            if not(stage['reviewing'] or stage['copy']):
                raise ValueError('请先生成并检查文案；如不使用 AI，请从“更多处理方式”选择“直接使用当前文案（跳过 AI）”。')
            self.queue_creative = (image_creative.snapshot(self.ui.host.service, self.key)
                                   if stage['pending'] and not manual_notes.ENABLED else None)
            key=self.ensure_batch();self.paint();self.jobs.adopt_copy(key,self.candidate if stage['reviewing'] else None)
            self.ui.copy.switch_task();self.batch=self.jobs.batch(key)
            self.queue_batch=key
            choices={c['slot_id']:c for c in self.jobs.choices(key)}
            self.queue=[s['id'] for s in self.slots if not choices.get(s['id'],{}).get('selected_id') or choices.get(s['id'],{}).get('redo')]
            if not self.queue:
                self.flow.message.setText('文案已确认，请检查当前全部图片后审核。');return
            self.next_image()
        self.execute(start)

    def next_image(self):
        if not self.queue:return
        slot=self.queue.pop(0)
        choices={c['slot_id']:c for c in self.jobs.choices(self.queue_batch)}
        try:self.start_single(self.queue_batch,'image',slot=slot,feedback=choices.get(slot,{}).get('feedback',''),creative=self.queue_creative)
        except Exception as exc:
            self.queue=[];self.action_error='图片未启动：'+str(exc);self.flow.refresh()

    def redo_images(self):
        def start():
            self.ensure_batch();self.save_image_feedback()
            self.queue_batch=self.batch['id']
            marked={c['slot_id'] for c in self.jobs.choices(self.batch['id']) if c['redo']}
            self.queue=[s['id'] for s in self.slots if s['id'] in marked]
            if not self.queue:raise ValueError('请先勾选需要重做的图片。')
            try:
                self.queue_creative = None if manual_notes.ENABLED else image_creative.snapshot(self.ui.host.service,self.key)
            except Exception:
                self.queue=[]
                raise
            self.next_image()
        self.execute(start)

    def adopt_images(self):
        def adopt():
            self.jobs.adopt_images(self.ensure_batch());detail=self.ui.service.detail(self.ui.detail['draft']['track_id'],self.key)
            self.ui.update_media_record(detail);self.ui.render_detail(detail);self.ui.refresh_review_states()
        self.execute(adopt)

    def confirm_current_images(self):
        def confirm():
            d=self.ui.detail['draft'];self.flow.service.confirm(d['track_id'],d['id'],'image',d['revision'])
        self.execute(confirm)

    def choose_image(self,*_):
        slot=self.selected_slot();candidate=self.versions.currentData()
        if self.batch and slot:
            feedback = self.image_feedback.text()
            self.execute(lambda:self.jobs.select_image(self.batch['id'],slot['id'],candidate_id=candidate,
                                                      clear=candidate is None,feedback=feedback))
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
        if self.batch and slot and not self.current_busy:
            try:self.jobs.select_image(self.batch['id'],slot['id'],feedback=self.image_feedback.text())
            except Exception as exc:self.flow.message.setText(str(exc))

    def completed(self,result):
        if result['state']!='succeeded':self.queue=[]
        if result['state']=='succeeded' and result['kind']=='copy':
            self.select_new_copy(result['batch_id'])
        self.flow.refresh()
        if result['state']!='succeeded':
            prefix='暂未生成图片，需补充信息：' if result['state']=='needs_input' else '本轮已停止：' if result['state']=='stopped' else '本轮失败：'
            self.flow.message.setText(prefix+result.get('error','请求失败'));return
        if self.queue:QTimer.singleShot(0,self.next_image)
        else:self.flow.message.setText('候选已返回，请在软件中对比并审核。')

    def status(self):
        if not hasattr(self,'stop_button'):return
        busy=self.current_busy;available=bool(self.ui.detail) and self.ui.host.future is None and not self.ui.copy.fill_locked and not self.ui.processing.running
        self.bulk_button.setText('批量二创 · 待继续' if self.bulk.pending and not (self.bulk.enabled or self.bulk.running) else '批量二创')
        copy=self.ui.copy
        for field,command in self.source_actions.items():
            source=copy.state['sources'].get(field) if copy.state else None
            command.setEnabled(bool(available and not busy and copy.future is None
                                    and copy.key==self.key and source and source[field].strip()))
        for control in (self.generate,self.confirm_generate,self.confirm_edited,self.adopt_images_button,self.settings_button,self.references,self.more,self.redo_button,self.versions,self.redo,self.image_feedback,self.random_images,self.image_more,self.ui.resample_button,self.creative_controls):control.setEnabled(available and not busy)
        stage=self.workflow_state()
        self.generate.setVisible(bool(self.ui.detail) and not busy)
        self.generate.setText('重新生成文案' if self.candidate or stage['previous_copy_confirmation'] else '生成文案')
        self.confirm_edited.setVisible(not busy and stage['previous_copy_confirmation'] and not stage['copy'])
        self.confirm_candidate_only.setVisible(not busy and stage['reviewing'])
        self.confirm_candidate_only.setEnabled(available and bool(self.candidate))
        self.confirm_generate.setVisible(not busy and (stage['reviewing'] or (stage['copy'] and bool(stage['missing']))))
        self.confirm_generate.setText(('确认文案并生成图片' if stage['pending'] else '确认文案') if stage['reviewing'] else '生成图片')
        self.adopt_images_button.setVisible(not busy and stage['ready'] and not stage['images'])
        primary = self.confirm_generate if not self.confirm_generate.isHidden() else (
            self.confirm_edited if not self.confirm_edited.isHidden() else
            self.adopt_images_button if not self.adopt_images_button.isHidden() else self.generate
        )
        reviewed = stage['copy'] and stage['images']
        if reviewed:
            primary = None
        for control in (self.confirm_generate, self.confirm_edited, self.adopt_images_button, self.generate):
            name = 'flowPrimary' if control is primary else ''
            if reviewed and control is self.generate:
                name = 'flowTextAction'
            if control.objectName() != name:
                control.setObjectName(name)
                control.style().unpolish(control)
                control.style().polish(control)
        self.copy_versions_button.setEnabled(available and not busy)
        self.history.setEnabled(available and not busy)
        self.rewrite.setEnabled(available and not busy and bool(self.candidate))
        self.copy_feedback_toggle.setEnabled(available and not busy and bool(self.candidate))
        self.feedback.setEnabled(available and not busy and bool(self.candidate))
        slot=self.selected_slot()
        images = self.jobs.images(self.batch['id']) if self.batch else []
        generated_slots = {image['slot_id'] for image in images}
        guidance = self.jobs.image_guidance(self.key) if self.key else {}
        guidance_slots = {
            image['id'] for image in self.slots
            if image['id'] not in generated_slots and not image['adopted_version_id']
            and self.image_views.get(image['id'], {}).get('before')
        }
        for index, image in enumerate(self.slots):
            caption = '封面' if index == 0 else str(index + 1)
            if image['id'] in guidance_slots and image['id'] in guidance:
                caption += ' · 有指导'
            item = self.gallery.item(index)
            if item is not None:
                item.setText(caption)
        can_guide = bool(slot and slot['id'] in guidance_slots)
        self.image_guidance_button.setVisible(can_guide)
        self.image_guidance_button.setEnabled(available and not busy and can_guide)
        self.image_guidance_button.setText('编辑生图前指导…' if slot and slot['id'] in guidance else '添加生图前指导…')
        choice=next((v for v in self.jobs.choices(self.batch['id']) if slot and v['slot_id']==slot['id']),{}) if self.batch else {}
        # Missing images remain editable throughout a partially completed batch.
        can_modify=bool(slot and (stage['copy'] or images or slot['adopted_version_id'] or choice.get('redo') or choice.get('feedback')))
        self.image_feedback_toggle.setVisible(can_modify)
        self.image_feedback_toggle.setEnabled(available and not busy)
        if not can_modify:self.image_feedback_toggle.setChecked(False)
        marked=stage['marked']
        if not self.image_feedback_toggle.isChecked():
            self.image_feedback_toggle.setText(f'修改 / 重做图片…（已勾选 {marked} 张）' if marked else '修改 / 重做图片…')
        self.stop_button.setEnabled(self.runtime.running or bool(self.queue))
        self.stop_button.setVisible(self.runtime.running or bool(self.queue))
        self.recover_image.setVisible(bool(self.pending_image) and not busy)
        self.recover_image.setEnabled(available and not busy)
        for edit in self.candidates.values():edit.setReadOnly(busy or not self.candidate)
        if busy:
            if self.runtime.record and self.runtime.record['kind']=='reference':
                self.status_label.setText('正在为商品选择参考图，选好后将继续本次制作。')
            elif self.runtime.record and self.runtime.record['kind']=='copy':
                self.status_label.setText(f'正在生成文案 · {self.runtime.elapsed} 秒 / {getattr(self.runtime,"limit",0)} 秒（本轮不生成图片）')
            elif self.runtime.running or self.queue:self.status_label.setText(f'正在生成图片 · {self.runtime.elapsed} 秒 / {getattr(self.runtime,"limit",0)} 秒 · 后续 {len(self.queue)} 张')
            else:self.status_label.setText('本篇在批量队列中，请查看批量进度。')
        elif self.action_error:self.status_label.setText(self.action_error)
        elif self.pending_image:self.status_label.setText('已有生成图片待接收，请点击图片区的“恢复已有图片”，再继续生成缺图。')
        elif self.batch:self.status_label.setText('暂未出图，请查看下方的补充信息提示。' if self.batch['state']=='needs_input' or self.legacy_input_note else self.batch['message'])
        else:self.status_label.setText('点击「生成文案」，检查候选后再生成图片。' if self.ui.detail else '选择笔记开始。')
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

    def shutdown(self):self.queue=[];self.bulk.shutdown();self.paint_timer.stop();self.runtime.shutdown();self.flush()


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
        self.setup_live_stage()
        self.web_queue = action('加入网页版发布清单', self.add_current_to_web, self.footer.layout())
        self.mobile_dispatch = action('分发到手机', self.distribute_mobile, self.footer.layout())
        self.mobile_dispatch.setObjectName('flowPrimary')
        self.live_export = action('', self.advance_live, self.footer.layout())
        self.live_export.setObjectName('flowPrimary')
        self.jpg_export = action('导出 JPG', self.export_jpeg, self.review_preview.image_toolbar)
        ui.layout().setSpacing(6);ui.layout().setContentsMargins(8,8,8,8)
        ui.products.setFixedHeight(48)
        self.steps.layout().setContentsMargins(12,6,12,6)
        for b in self.buttons:b.setMinimumHeight(42)
        self.footer.layout().setContentsMargins(12,6,12,6)
        self.narrow=None
        self.ready=True;self.refresh()

    def setup_live_stage(self):
        ui = self.ui
        page = QWidget()
        layout = QVBoxLayout(page)
        from .live_preview_ui import LivePreview
        tools = QHBoxLayout()
        layout.addLayout(tools)
        motion_label = text('镜头动效')
        self.live_motion = QComboBox()
        self.live_motion.addItems(list(MOTIONS))
        self.live_motion.setCurrentText(self.preferred_live_motion())
        motion_label.setBuddy(self.live_motion)
        self.live_motion.setAccessibleName('镜头动效')
        self.live_motion.currentTextChanged.connect(self.live_motion_changed)
        tools.addWidget(motion_label)
        tools.addWidget(self.live_motion)
        self.live_open = action('打开成品目录', self.open_live_output, tools)
        self.live_open.hide()
        tools.addWidget(text('地址'))
        self.live_address = text('未设置')
        self.live_address.setTextFormat(Qt.RichText)
        self.live_address.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        self.live_address.linkActivated.connect(lambda _: self.choose_live_location())
        tools.addWidget(self.live_address, 1)
        self.live_feedback = text('')
        layout.addWidget(self.live_feedback)
        self.live_preview = LivePreview()
        layout.addWidget(self.live_preview, 1)
        self.live_note = None
        self.live_running = False
        self.live_result = None
        self.live_updates = SimpleQueue()
        self.live_timer = QTimer(ui)
        self.live_timer.setInterval(100)
        self.live_timer.timeout.connect(self.show_live_progress)
        ui.workspaces.addWidget(page)
        ui.workspace_switch.addItem('本地 Live')
        button = QPushButton()
        button.setCheckable(True)
        button.clicked.connect(lambda: self.switch(LIVE_STAGE))
        button.setObjectName('flowStep')
        row = self.steps.layout()
        row.insertWidget(row.indexOf(self.buttons[3]), button, 1)
        self.buttons.append(button)

    def live_context(self):
        ui = self.ui
        if not ui.detail:
            return None
        draft = ui.detail['draft']
        service = NoteAndroidLive(ui.host.service, draft['id'])
        versions = tuple(slot['adopted_version_id'] for slot in ui.active_slots())
        return service, draft['track_id'], versions

    def preferred_live_motion(self):
        motion = self.ui.host.service.db.get(LIVE_MOTION_PREFERENCE)
        return motion if motion in MOTIONS else DEFAULT_MOTION

    def live_motion_changed(self, motion):
        if self.ready and motion in MOTIONS:
            self.ui.host.service.db.set(LIVE_MOTION_PREFERENCE, motion)
            self.refresh()

    def current_live_files(self, *, verify=False):
        context = self.live_context()
        if not context:
            return ()
        service, _, versions = context
        if self.live_note != service.output:
            self.live_note = service.output
            # Keep a finished batch playable even when the default for new batches changes.
            files = service.current_files(versions, verify=verify)
            saved_motion = service.saved_motion(versions)
            with QSignalBlocker(self.live_motion):
                self.live_motion.setCurrentText(saved_motion or self.preferred_live_motion())
            return files
        return service.current_files(versions, self.live_motion.currentText(), verify=verify)

    def refresh_live_result(self, files):
        if self.live_running:
            return
        context = self.live_context()
        if not context:
            self.live_open.hide()
            self.live_feedback.clear()
            self.live_preview.refresh(None, (), False)
            return
        service, _, versions = context
        motion = self.live_motion.currentText()
        output = service.existing_output().is_dir()
        self.live_open.setVisible(output)
        if self.live_result and self.live_result[:3] == (service.output, versions, motion):
            self.live_feedback.setText(self.live_result[3])
        elif files:
            self.live_feedback.setText(f'已生成 {len(files)} 张安卓实况 · 每张 3 秒')
        elif output:
            self.live_feedback.setText('目录中保留上次成品。请按当前地址、图片和动效重新生成。')
        else:
            self.live_feedback.setText('生成整批安卓实况后，可逐张播放并进入成稿预览。')
        paths = files or [slot['path'] for slot in self.ui.active_slots() if slot['path']]
        try:
            revision = service.receipt.stat().st_mtime_ns if files else versions
        except OSError:
            revision = versions
        self.live_preview.refresh(service.output, paths, bool(files), revision)

    def open_live_output(self):
        context = self.live_context()
        if context and context[0].existing_output().is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(context[0].existing_output())))

    def choose_live_location(self):
        context = self.live_context()
        if self.index != LIVE_STAGE or not context or self.live_running or self.ui.host.future is not None:
            return
        from .capture_location_ui import LocationDialog
        service, track, _ = context
        anchor = note_anchor(service.library, service.key)
        dialog = LocationDialog(self.ui, anchor,
                                lambda location: save_anchor(service.library, track, service.key, location),
                                previous=last_anchor(service.library) if anchor is None else None)
        try:
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            dialog.deleteLater()
        if not accepted:
            return
        self.live_result = None
        self.refresh()

    def export_jpeg(self):
        context = self.live_context()
        if self.index != 3 or not context or self.ui.host.future is not None:
            return
        folder = QFileDialog.getExistingDirectory(self.ui, '选择成稿 JPG 保存位置')
        if not folder:
            return
        service, track, _ = context
        motion = self.live_motion.currentText()
        self.ui.host.busy(lambda: service.export_jpeg(track, motion, folder),
                          lambda path: self.message.setText(f'JPG 已导出到 {path}'),
                          lambda error: self.message.setText(f'JPG 导出失败：{error}'),
                          controls=self.ui.local_controls() + [self.jpg_export, self.primary])

    def show_live_progress(self):
        try:
            while True:
                number, total = self.live_updates.get_nowait()
                self.live_feedback.setText(f'正在生成并回读第 {number} / {total} 张…')
        except Empty:
            pass

    def advance_live(self):
        ui = self.ui
        if self.index != LIVE_STAGE or self.live_running or ui.host.future is not None:
            return
        context = self.live_context()
        if not context:
            return
        service, track, versions = context
        if note_anchor(service.library, service.key) is None:
            self.choose_live_location()
            return
        motion = self.live_motion.currentText()
        self.live_running = True
        self.live_preview.stop()
        self.live_result = None
        self.live_feedback.setText('正在核对当前图片和成品…')
        self.live_timer.start()

        def complete(result=None, error=None):
            self.live_timer.stop()
            self.show_live_progress()
            self.live_running = False
            if error is not None:
                feedback = f'生成失败：{error}'
                if service.existing_output().is_dir():
                    feedback += '\n成品目录保留上次成功版本。'
            else:
                _, reused, count = result
                feedback = f'{"已核对已有成品" if reused else "已生成并回读"} {count} 张安卓实况 · 每张 3 秒'
            self.live_result = (service.output, versions, motion, feedback)
            self.refresh()
            if error is not None:
                if self.index != LIVE_STAGE:
                    self.message.setText(feedback)
                return
            if self.index == LIVE_STAGE:
                current = self.live_context()
                if (current and current[0].output == service.output and current[1:] == (track, versions)
                        and self.live_motion.currentText() == motion):
                    self.switch(3)

        controls = ui.local_controls() + [self.primary, self.live_export, self.live_motion,
                                          self.live_open, self.live_preview, self.live_address]
        if not ui.host.busy(lambda: service.generate(track, motion, lambda *args: self.live_updates.put(args)),
                            complete, lambda exc: complete(error=exc), controls=controls):
            complete(error='请先完成当前操作，再重新生成。')

    def switch(self,index):
        if not self.ready:return super().switch(index)
        if index not in (0,1,2,3,LIVE_STAGE):return
        if index==1:index=0
        ui=self.ui
        if ui.host.future is not None or not ui.flush_copy():
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
            return
        try:
            if index in (2,3,LIVE_STAGE):
                if not ui.detail:raise ValueError('请先选择笔记。')
                d=ui.detail['draft']
                if index in (3,LIVE_STAGE):self.service.require_clean(d['track_id'],d['id'])
                else:self.service.require_reviewed(d['track_id'],d['id'])
                if index == 3 and not self.current_live_files(verify=True):
                    raise ValueError('请先生成当前图片的安卓 Live，成品须完整通过核对。')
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
            if self.index in (2,3,LIVE_STAGE) and not(state.get('copy') and state.get('images')):self.index=0
            if self.index in (3,LIVE_STAGE) and (not state.get('clean') or state.get('running')):self.index=2
            files = self.current_live_files() if detail else ()
            live_done = bool(files and state.get('copy') and state.get('images') and state.get('clean') and not state.get('running'))
            confirmed = bool(live_done and state.get('review') and MobileDistribution(ui.host.service).ready(
                d['track_id'], d['id'], self.live_motion.currentText()))
            state['mobile_confirmed'] = confirmed
            if self.index == 3 and not live_done:
                self.index = LIVE_STAGE
            with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
            ui.workspaces.setCurrentIndex(self.index);ui.editor_header.setVisible(self.index!=0)
            self.history_button.hide();ui.resample_button.setVisible(self.index==0)
            # Retain the existing random/manual text actions in a compact secondary menu.
            if ui.resample_button.parentWidget() is not self.panel:
                self.panel.layout().itemAt(0).layout().insertWidget(1,ui.resample_button)
            self.heading.setText({2:'去暗水印', LIVE_STAGE:'本地 Live', 3:'成稿预览'}.get(self.index,'图文制作'))
            combined=bool(state.get('copy') and state.get('images'))
            stages = [
                (0, '图文制作', combined),
                (2, '去暗水印', state.get('clean')),
                (LIVE_STAGE, '本地 Live', live_done),
                (3, '成稿预览', confirmed),
            ]
            for number, (index, caption, done) in enumerate(stages, 1):
                button = self.buttons[index]
                pending = '待生成' if index == LIVE_STAGE else '待确认'
                button.setText(f'{number}  {caption}\n' + ('已完成' if done else pending))
                button.setChecked(self.index == index)
                button.setEnabled(bool(detail) and (
                    live_done if index == 3 else combined and bool(state.get('clean')) if index == LIVE_STAGE else True
                ))
            self.progress_label.setText(f'笔记制作流程\n已完成 {sum(bool(stage[2]) for stage in stages)} / 4 步')
            busy=self.panel.current_busy
            self.primary.setText(('进入去暗水印' if combined else '进入去暗水印（需双审核）') if self.index==0 else ('进入本地 Live' if state.get('clean') else f'处理选中图片（{len(self.clean_cards.selected())} 张）') if self.index==2 else '进入成稿预览' if self.index==LIVE_STAGE else '确认成稿')
            enabled=bool(detail) and ui.host.future is None and not ui.processing.running and not ui.copy.fill_locked and not busy
            self.mobile_dispatch.setVisible(confirmed)
            self.mobile_dispatch.setEnabled(enabled)
            self.web_queue.setVisible(self.index == 3 and confirmed)
            self.web_queue.setEnabled(enabled and not state.get('queued'))
            self.primary.setVisible(not confirmed and (self.index != LIVE_STAGE or live_done))
            if self.index==0:enabled=enabled and combined
            elif self.index==2:enabled=enabled and (state.get('clean') or bool(self.clean_cards.selected()))
            elif self.index==LIVE_STAGE:enabled=enabled and live_done and not self.live_running
            else:enabled=enabled and live_done and not confirmed
            self.primary.setEnabled(bool(enabled))
            self.message.setText(('文案：'+('已审核' if state.get('copy') else '待审核')+'　图片：'+('全部已审核' if state.get('images') else '待审核')+'　两项完成后才能继续') if detail and self.index==0 else f"本地处理完成 {state.get('processed',0)} / {state.get('total',0)} 张" if self.index==2 else '成稿已确认，请选择分发或加入网页版发布清单。' if confirmed else '核对最终图片与文案后确认成稿。' if detail else '选择一篇笔记开始')
            ui.processing.setVisible(self.index==2);ui.single_processing.setVisible(self.index==2)
            if self.index==2:self.clean_cards.refresh()
            self.live_export.setVisible(self.index == LIVE_STAGE)
            if self.index==LIVE_STAGE:
                self.refresh_live_result(files)
                anchor = note_anchor(ui.host.service, d['id'])
                self.live_address.setText(f'<a href="edit">{escape(anchor["address"])}</a>' if anchor else '未设置')
                available = not self.live_running and ui.host.future is None and not busy
                self.live_address.setEnabled(available)
                self.live_export.setText(f"2. 生成安卓 Live（{state.get('total', 0)} 张）" if anchor else '1. 设置地址')
                self.live_export.setEnabled(available)
                if live_done:
                    self.message.setText('可选择图片播放实况，也可进入成稿预览。')
                elif anchor is None:
                    self.message.setText('请先为当前笔记设置地址，再生成安卓 Live。')
                else:
                    self.message.setText('地址已保存。生成完成后将进入成稿预览。')
            self.clean_hint.setText(f"已采用 {state.get('made',0)} / {state.get('total',0)} 张；本地处理与官方检测分别记录。原图和历史版本保留。")
            self.panel.refresh()
            if self.index==0 and self.panel.legacy_input_note:
                self.message.setText('暂未生成图片，需补充信息：'+self.panel.legacy_input_note+'（原失败记录保留）')
            elif self.index==0 and self.panel.batch and self.panel.batch['state']=='needs_input':
                self.message.setText('暂未生成图片，需补充信息：'+self.panel.batch['message'])
            if self.index==0 and self.panel.action_error:self.message.setText(self.panel.action_error)
            if confirmed:
                self.message.setText('成稿已确认，可以分发到手机。')
            self.preview_slots=self.panel.slots
            if detail:
                from .topics import parse_topics
                self.preview_topics.setText('  '.join('#'+t for t in parse_topics(ui.copy.values()['topics'])) or '暂无话题')
            if self.index==3:
                self.jpg_export.setEnabled(live_done and ui.host.future is None)
                self.review_preview.refresh(detail,ui.copy.values(),state,ui.active_slots())
            self.adapt();self.refresh_clean_sources()
        finally:self.refreshing=False

    def advance(self):
        if not self.ready:return super().advance()
        if self.index==0:self.switch(2)
        elif self.index==2:
            if not self.ui.detail or not self.ui.flush_copy():return
            if self.state.get('clean'):
                self.switch(LIVE_STAGE)
            else:self.process_current(dict(self.ui.detail['draft']))
        elif self.index==LIVE_STAGE:self.switch(3)
        else:super().advance()

    def finish(self, draft):
        from .review import Review
        ui = self.ui
        review = Review(ui.host.service)
        revision = ui.copy.current['revision']
        motion = self.live_motion.currentText()
        product = dict(ui.detail['product'])
        ui.host.busy(lambda: review.finish(draft['track_id'], draft['id'], draft['revision'], revision,
                                          product, live_motion=motion),
                     lambda _: ui.refresh_review_states(),
                     lambda exc: self.message.setText(f'成稿确认失败。{exc}'),
                     controls=ui.local_controls() + [self.primary])

    def distribute_mobile(self):
        from .mobile_distribution_ui import MobileDistributionDialog
        ui = self.ui
        if not ui.detail or ui.host.future is not None or not self.state.get('mobile_confirmed') or not ui.flush_copy():
            return
        draft = ui.detail['draft']
        context = (draft['track_id'], draft['id'], self.live_motion.currentText())
        service = MobileDistribution(ui.host.service)
        if not service.ready(*context):
            self.refresh()
            self.message.setText('当前成稿已变化，请重新确认后分发。')
            return
        dialog = MobileDistributionDialog(ui, service, ui.copy.values()['title'])
        if dialog.exec() != QDialog.Accepted:
            return
        accounts = dialog.selected()

        if dialog.pickup_requested:
            from .mobile_pickup_ui import MobilePickupDialog

            def show_pickup(pickup):
                window = None
                try:
                    window = MobilePickupDialog(ui, service, pickup)
                    window.start()
                    window.exec()
                    if window.delivery_confirmed:
                        ui.refresh_review_states()
                        self.message.setText('已记录扫码分发。')
                finally:
                    if window is None:
                        pickup.close()
                    else:
                        window.cleanup()
                        window.deleteLater()

            ui.host.busy(lambda: service.prepare_pickup(*context, accounts[0]), show_pickup,
                         lambda exc: self.message.setText(str(exc)),
                         controls=ui.local_controls() + [self.mobile_dispatch, self.web_queue])
            return

        def done(results):
            ui.refresh_review_states()
            labels = {'written': '已写入同步目录', 'existing': '已有相同版本', 'failed': '写入失败'}
            self.message.setText('；'.join(f'{item["name"]} · {item.get("error") or labels[item["state"]]}'
                                          for item in results))

        ui.host.busy(lambda: service.distribute(*context, accounts), done,
                     lambda exc: self.message.setText(str(exc)),
                     controls=ui.local_controls() + [self.mobile_dispatch, self.web_queue])

    def add_current_to_web(self):
        from .publication_plan import PublicationPlan
        ui = self.ui
        if self.index != 3 or not self.state.get('mobile_confirmed') or not ui.flush_copy():
            return
        draft = ui.detail['draft']
        plan = PublicationPlan(ui.host.service)
        ui.host.busy(lambda: plan.add(draft['track_id'], [draft['id']]),
                     lambda _: ui.refresh_review_states(),
                     lambda exc: self.message.setText(str(exc)),
                     controls=ui.local_controls() + [self.mobile_dispatch, self.web_queue])

    def adapt(self):
        if not self.ready:return super().adapt()
        narrow=self.ui.width()<1350
        if narrow!=self.narrow:
            self.narrow=narrow;self.ui.task_pane.setVisible(not narrow)
        self.panel.tasks_button.setVisible(narrow)
        self.ui.loading_cover.setGeometry(QRect(self.ui.workspaces.mapTo(self.ui,QPoint(0,0)),self.ui.workspaces.size()))
        self.progress_label.setVisible(self.ui.width()>=1050)
        self.review_preview.adapt(self.review_page.viewport().width())
