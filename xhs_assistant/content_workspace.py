"""Four production stages around the existing persistent business controllers."""
import json
from PySide6.QtCore import Qt, QSize, QSignalBlocker, QTimer
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSplitter, QScrollArea, QDialog, QComboBox, QPlainTextEdit, QSizePolicy)
from .content_progress import ContentProgress

STEPS = [('copy', '文案'), ('images', '图片制作'), ('clean', '去暗水印'), ('review', '成稿预览')]


def label(text=''):
    value = QLabel(text)
    value.setTextFormat(Qt.PlainText)
    value.setWordWrap(True)
    return value


def button(text, callback, layout, primary=False):
    value = QPushButton(text)
    if primary: value.setObjectName('flowPrimary')
    value.clicked.connect(callback)
    layout.addWidget(value)
    return value


class ContentWorkspace:
    def change_image(self,action):
        ui=self.ui;gallery=ui.skill_workspace.card_grid.gallery
        if not ui.flush_copy():return
        ui.gallery.setCurrentRow(gallery.currentRow())
        if action=='delete':
            slot=ui.selected_slot()
            if slot:ui.save_media(dict(ui.detail['draft']),'set_active',(slot['id'],False),
                lambda:ui.saved.success('图片已从本篇移除，可通过“图片管理 → 恢复移除图片”恢复。'))
        elif action=='cover':ui.move(first=True)
        else:ui.move(-1 if action=='previous' else 1)

    def __init__(self, ui, outer, editor, header):
        self.ui = ui
        self.index = 0
        self.state = {}
        self.refreshing = False
        ui.setObjectName('contentWorkspace')
        ui.setStyleSheet(STYLE)
        ui.resample_button.setStyleSheet('')
        ui.delete_checked_button.setText('删除勾选')
        ui.task_pane.setMinimumWidth(245)
        ui.task_pane.setMaximumWidth(300)
        ui.workspace.setSizes([260, 1100])
        self.steps = QFrame(); self.steps.setObjectName('flowCard')
        row = QHBoxLayout(self.steps); row.setContentsMargins(20, 12, 20, 12); row.setSpacing(12)
        self.progress_label = label('笔记制作流程\n选择一篇笔记开始')
        self.progress_label.setFixedWidth(180); row.addWidget(self.progress_label)
        self.buttons = []
        for i, (_, title) in enumerate(STEPS):
            b = QPushButton(f'{i+1}  {title}\n待完成')
            b.setCheckable(True); b.setMinimumHeight(62); b.setObjectName('flowStep')
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda checked=False, step=i: self.switch(step))
            row.addWidget(b, 1); self.buttons.append(b)
        outer.insertWidget(2, self.steps)
        self.heading = header.itemAt(0).widget()
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.heading.setMinimumWidth(100); header.setStretch(0,1)
        self.heading.setText('文案编辑')
        self.history_button = button('文案版本', self.copy_history, header)
        self.header_layout = header
        self.copy_toolbar_active = False
        # The existing copy editor remains a single instance with its save/AI guards.
        ui.workspaces.removeWidget(ui.skill_workspace)
        ui.image_scroll.setParent(None)
        ui.copy.setMinimumSize(390, 430)
        ui.copy.editors['title'].setMinimumHeight(48);ui.copy.editors['title'].setMaximumHeight(48)
        ui.copy.candidate_editors['title'].setMinimumHeight(48);ui.copy.candidate_editors['title'].setMaximumHeight(48)
        ui.upper.setMinimumHeight(470)
        ui.editor_scroll.setMinimumWidth(420)
        self.copy_preview = QScrollArea(); self.copy_preview.setObjectName('flowPreview')
        self.copy_preview.setWidgetResizable(True); self.copy_preview.setFrameShape(QFrame.NoFrame)
        preview_content = QWidget(); self.copy_preview.setWidget(preview_content)
        pv = QVBoxLayout(preview_content); pv.setContentsMargins(16, 16, 16, 16)
        pv.setAlignment(Qt.AlignTop)
        pv.addWidget(label('笔记预览'))
        from .production_ui import ImagePreview
        self.preview_image = ImagePreview(); self.preview_image.setFixedHeight(230)
        self.preview_image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        pv.addWidget(self.preview_image)
        from .library_ui import Gallery
        self.preview_counter = label('暂无图片'); pv.addWidget(self.preview_counter)
        self.preview_gallery = Gallery()
        self.preview_gallery.setIconSize(QSize(48, 60))
        self.preview_gallery.setGridSize(QSize(66, 82)); self.preview_gallery.setSpacing(3)
        self.preview_gallery.setFixedHeight(110); self.preview_gallery.setWrapping(False)
        self.preview_gallery.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_gallery.setAccessibleName('笔记图片，选择缩略图切换，双击放大')
        self.preview_gallery.currentRowChanged.connect(self.select_preview_image)
        self.preview_signature = None; self.preview_slots = []
        pv.addWidget(self.preview_gallery)
        self.preview_title = label(); self.preview_title.setObjectName('sectionHeading'); pv.addWidget(self.preview_title)
        self.preview_body = label(); pv.addWidget(self.preview_body)
        self.preview_topics = label(); self.preview_topics.setStyleSheet('color: #2578a0;'); pv.addWidget(self.preview_topics)
        for text in (self.preview_title, self.preview_body, self.preview_topics):
            text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.copy_preview.setMinimumWidth(210); self.copy_preview.setMaximumWidth(320)
        ui.upper.addWidget(self.copy_preview); ui.upper.setSizes([740, 280])
        # One visible comparison; the hidden legacy gallery owns persistent selection.
        self.images_page = QWidget(); iv = QVBoxLayout(self.images_page); iv.setContentsMargins(0, 0, 0, 0)
        ui.image_scroll.setParent(self.images_page); ui.image_scroll.hide()
        self.image_tools = QWidget(); tools = QHBoxLayout(self.image_tools); tools.setContentsMargins(8,0,8,0)
        tools.setSpacing(8)
        self.random_images = button('随机图片', lambda: ui.resample('images'), tools)
        self.random_images.setToolTip('仅当前笔记：随机取一整套参考图片，采用后同步文案步骤中的图片')
        for i,widget in enumerate((ui.image_file_tools,ui.image_order_tools)):
            if i:
                divider=QFrame();divider.setFrameShape(QFrame.VLine);tools.addWidget(divider)
            for caption in widget.findChildren(QLabel): caption.hide()
            widget.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Preferred)
            tools.addWidget(widget)
        tools.addStretch()
        hint=QLabel('右键图片可排序或删除 · 长按可拖动 · 第一张为封面')
        hint.setObjectName('muted');hint.setWordWrap(True);tools.addWidget(hint)
        iv.addWidget(self.image_tools)
        iv.addWidget(ui.skill_workspace,1); ui.skill_workspace.show()
        iv.addWidget(ui.saved)
        ui.workspaces.addWidget(self.images_page)
        self.clean_page = QWidget(); self.clean_layout = QVBoxLayout(self.clean_page)
        self.clean_layout.setContentsMargins(0, 0, 0, 0)
        self.clean_hint = label('调用本地 ImageMarkCleaner / CtrlRegen 处理当前成品；Skill 只负责清理明水印。')
        self.clean_layout.addWidget(self.clean_hint)
        ui.processing.media.actions.insertWidget(0,ui.processing.configure)
        self.clean_layout.addWidget(ui.processing.media)
        from .clean_cards_ui import CleanCards
        self.clean_cards = CleanCards(self);self.clean_layout.addWidget(self.clean_cards,1)
        self.clean_layout.addWidget(ui.processing)
        ui.workspaces.addWidget(self.clean_page)
        self.review_page = QScrollArea(); self.review_page.setWidgetResizable(True); self.review_page.setFrameShape(QFrame.NoFrame)
        from .content_review_ui import ReviewPreview
        self.review_preview = ReviewPreview(self)
        self.review_page.setWidget(self.review_preview)
        ui.workspaces.addWidget(self.review_page)
        self.footer = QFrame(); self.footer.setObjectName('flowCard'); ft = QHBoxLayout(self.footer); ft.setContentsMargins(18, 12, 18, 12)
        self.message = label('选择一篇笔记开始'); ft.addWidget(self.message, 1)
        ft.addWidget(ui.processing.stop_button)
        self.primary = button('确认文案并继续', self.advance, ft, True)
        self.clean_all = self.primary  # One persistent primary action per stage.
        editor.addWidget(self.footer)
        ui.workspace_switch.currentIndexChanged.connect(self.switch)
        ui.tasks.itemChanged.connect(self.schedule_refresh)
        self.refresh_timer = QTimer(ui); self.refresh_timer.setSingleShot(True); self.refresh_timer.timeout.connect(self.refresh)
        for control in ui.copy.editors.values(): control.textChanged.connect(self.copy_changed)
        ui.skill_workspace.adopt_button.hide()
        ui.skill_workspace.summary.setToolTip('Skill 替换耳饰并清理可见水印；采用不会启动去暗水印。')
        ui.single_processing.hide(); ui.processing.hide()
        self.refresh()

    @property
    def service(self): return ContentProgress(self.ui.host.service)

    def schedule_refresh(self, *_):
        self.refresh_timer.start(0)

    def copy_changed(self):
        if self.ui.copy.loading: return
        if self.index == 0:
            self.primary.setEnabled(self.ui.host.future is None and self.ui.copy.future is None and not self.ui.copy.fill_locked)
        self.schedule_refresh()

    def switch(self, index):
        ui = self.ui
        if index not in range(4): return
        if ui.host.future is not None or not ui.flush_copy():
            with QSignalBlocker(ui.workspace_switch): ui.workspace_switch.setCurrentIndex(self.index)
            for i,b in enumerate(self.buttons): b.setChecked(i==self.index)
            return
        if index == 3:
            try:
                if not ui.detail: raise ValueError('请先选择笔记并完成去暗水印。')
                d=ui.detail['draft'];self.service.require_clean(d['track_id'],d['id'])
            except ValueError as exc:
                with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(self.index)
                for i,b in enumerate(self.buttons):b.setChecked(i==self.index)
                self.message.setText(str(exc));return
        if index > 0 and ui.detail:
            d = ui.detail['draft']
            if not self.service.state(d['track_id'], d['id'])['copy_edited']:
                with QSignalBlocker(ui.workspace_switch): ui.workspace_switch.setCurrentIndex(self.index)
                for i,b in enumerate(self.buttons): b.setChecked(i==self.index)
                self.message.setText('请先手动编辑文案，或采用 AI 改写结果，再继续。'); return
        if index == 1 and self.index != 1: ui.skill_workspace.restore_confirmed()
        self.index = index
        with QSignalBlocker(ui.workspace_switch): ui.workspace_switch.setCurrentIndex(index)
        ui.image_scroll.hide()
        ui.image_file_tools.setVisible(index == 1)
        ui.image_order_tools.setVisible(index == 1)
        ui.single_processing.setVisible(index == 2)
        ui.processing.setVisible(index == 2)
        self.refresh()

    def refresh(self):
        if self.refreshing: return
        self.refreshing = True
        try:
            ui = self.ui
            detail = ui.detail
            copy_toolbar = self.index == 0
            if copy_toolbar != self.copy_toolbar_active:
                target = ui.copy.top_actions if copy_toolbar else self.header_layout
                target.addWidget(self.history_button)
                target.addWidget(ui.resample_button)
                self.copy_toolbar_active = copy_toolbar
            ui.editor_header.setVisible(not copy_toolbar)
            self.state = {}
            if detail:
                d = detail['draft']
                self.state = self.service.state(d['track_id'], d['id'])
                if ui.copy.dirty: self.state.update(copy=False, review=False)
            state = self.state
            if detail and self.index > 0 and not state.get('copy_edited'):
                self.index = 0
                with QSignalBlocker(ui.workspace_switch): ui.workspace_switch.setCurrentIndex(0)
            if self.index == 3 and (not state.get('clean') or state.get('running')):
                self.index=2
                with QSignalBlocker(ui.workspace_switch):ui.workspace_switch.setCurrentIndex(2)
                ui.image_scroll.hide();ui.processing.show()
            if self.index == 2: self.clean_cards.refresh()
            ui.workspaces.setCurrentIndex(self.index)
            self.primary.setVisible(True)
            self.history_button.setVisible(self.index == 0)
            ui.resample_button.setVisible(self.index == 0)
            self.random_images.setEnabled(bool(detail) and ui.host.future is None and not ui.processing.running and not ui.copy.fill_locked)
            counts = [int(bool(state.get(k))) for k, _ in STEPS]
            title = ui.copy.editors['title'].toPlainText() if detail else '请选择笔记'
            self.heading.setText(STEPS[self.index][1]+' / '+(title or '未填写标题'))
            self.heading.setToolTip(title)
            self.progress_label.setText(f'笔记制作流程\n已完成 {sum(counts)} / 4 步' if detail else '笔记制作流程\n选择一篇笔记开始')
            pending = ['待确认', '待制作', '处理中' if state.get('running') else '待处理', '待核对']
            for i, ((key, title), b) in enumerate(zip(STEPS, self.buttons)):
                completed = bool(state.get(key))
                hint = '已完成' if completed else pending[i]
                b.setText(f"{'' if completed else str(i+1)+'  '}{title}\n{hint}")
                from PySide6.QtCore import QByteArray, QSize
                from PySide6.QtGui import QIcon, QPixmap
                pix = QPixmap()
                if completed: pix.loadFromData(QByteArray(b'<svg xmlns="http://www.w3.org/2000/svg" width="26" height="26"><circle cx="13" cy="13" r="12" fill="#deeee4"/><path d="M7 13l4 4 8-9" fill="none" stroke="#246e60" stroke-width="2"/></svg>'), 'SVG')
                b.setIcon(QIcon(pix)); b.setIconSize(QSize(26,26))
                b.setChecked(self.index == i)
                b.setProperty('complete', completed); b.style().unpolish(b); b.style().polish(b)
                b.setEnabled(detail is not None)
                b.setAccessibleName(title+'，'+hint)
            ready = all(state.get(k) for k in ('copy_valid','images','clean'))
            action = ['确认文案并继续', '采用全部成品并继续', '整篇去除暗水印', '确认成稿并加入清单'][self.index]
            if self.index == 2:
                action = '检查整篇成稿' if state.get('clean') else f'处理选中图片（{len(self.clean_cards.selected())} 张）'
            if self.index == 3 and state.get('review'): action = '加入本次清单' if not state.get('queued') else '已确认并加入清单'
            self.primary.setText(action)
            enabled = bool(detail) and ui.host.future is None and not ui.copy.fill_locked
            if self.index in (1,2,3) and ui.processing.running: enabled = False
            if self.index == 0 and (ui.copy.future is not None or not (state.get('copy_edited') or ui.copy.dirty)): enabled = False
            if self.index == 3: enabled = enabled and ready and not (state.get('review') and state.get('queued'))
            image_error = ui.skill_workspace.adoption_plan()[1] if self.index == 1 else ''
            if image_error: enabled = False
            self.primary.setEnabled(enabled)
            if self.index == 2 and not state.get('clean'):
                self.primary.setEnabled(enabled and bool(self.clean_cards.selected()))
            self.clean_hint.setText(f"已采用成品 {state.get('made',0)} / {state.get('total',0)} 张 · 本地处理完成 {state.get('processed',0)} 张。处理成功与官方检测分别记录；单张重做保留制作原图。")
            messages = ['标题、正文、话题 · 自动保存，确认后进入图片制作',
                image_error or '默认采用各图当前展示的成品；只有不满意的图片才勾选“需要重做”',
                f"已处理 {state.get('processed',0)} / {state.get('total',0)} 张 · 原图和成品版本保留",
                '核对最终图片与文案后确认 · 加入清单不会立即发布']
            if self.index == 0 and not (state.get('copy_edited') or ui.copy.dirty):
                messages[0] = '请先手动编辑文案，或采用 AI 改写结果，再继续。'
            self.message.setText(messages[self.index] if detail else '选择商品并新建笔记，或选择左侧已有笔记。')
            from . import manual_notes
            if not detail and manual_notes.ENABLED:self.message.setText('点击“新建笔记”，填写文案并上传参考图；无需商品。')
            if detail:
                values = ui.copy.values()
                from .topics import parse_topics
                self.preview_title.setText(values['title']); self.preview_body.setText(values['body'])
                self.preview_topics.setText('  '.join('#'+topic for topic in parse_topics(values['topics'])) or '暂无话题')
                slots = ui.active_slots()
                self.refresh_preview_images(d['id'], slots)
                if self.index == 3:
                    self.review_preview.refresh(detail, values, state, slots)
            else:
                self.preview_title.clear(); self.preview_body.clear(); self.preview_topics.clear(); self.preview_image.display()
                self.refresh_preview_images(None, [])
                self.review_preview.refresh(None, {}, {}, [])
            self.adapt()
            self.refresh_clean_sources()
        finally:
            self.refreshing = False

    def refresh_preview_images(self, key, slots):
        signature = (key, tuple((s['id'], str(s['path'])) for s in slots))
        if signature == self.preview_signature: return
        previous = self.preview_gallery.currentRow()
        selected = self.preview_slots[previous]['id'] if 0 <= previous < len(self.preview_slots) else None
        if not self.preview_signature or self.preview_signature[0] != key: selected = None
        self.preview_signature = signature; self.preview_slots = slots
        with QSignalBlocker(self.preview_gallery):
            self.preview_gallery.set_images([s['path'] for s in slots])
            for i in range(len(slots)):
                self.preview_gallery.item(i).setText('封面' if i == 0 else str(i+1))
            row = next((i for i,s in enumerate(slots) if s['id'] == selected), 0) if slots else -1
            self.preview_gallery.setCurrentRow(row)
        self.select_preview_image(row)

    def select_preview_image(self, row):
        total = len(self.preview_slots)
        valid = 0 <= row < total
        self.preview_image.display(self.preview_slots[row]['path'] if valid else None)
        self.preview_counter.setText((('封面' if row == 0 else '图片')+f' · {row+1} / {total} · 双击缩略图放大') if valid else '暂无图片')

    def refresh_clean_sources(self):
        from PySide6.QtGui import QIcon, QPixmap
        ui = self.ui
        clean = self.index == 2
        for i, slot in enumerate(ui.active_slots()):
            item = ui.gallery.item(i)
            if item is None: continue
            path = str(slot['path']) if not clean or slot['adopted_version_id'] else ''
            if item.data(Qt.UserRole) != path:
                item.setIcon(QIcon(QPixmap(path).scaled(180,180,Qt.KeepAspectRatio,Qt.SmoothTransformation)) if path else QIcon())
                item.setData(Qt.UserRole,path)
            item.setText(f"{i+1} · "+(('已采用成品' if clean else '成品图') if slot['adopted_version_id'] else '待采用 AI 成品' if clean else '参考图'))
            item.setToolTip(path or '请先在图片制作中采用 AI 成品，不处理参考图')
        if clean: ui.processing.show_status()

    def adapt(self):
        ui = self.ui
        narrow = ui.editor_scroll.viewport().width() < 850
        self.copy_preview.setVisible(True)
        orientation = Qt.Vertical if narrow else Qt.Horizontal
        changed = ui.upper.orientation() != orientation
        ui.upper.setOrientation(orientation)
        self.copy_preview.setMaximumWidth(16777215 if narrow else 340)
        self.copy_preview.setMinimumHeight(360 if narrow else 0)
        ui.upper.setMinimumHeight(810 if narrow else 470)
        if changed: ui.upper.setSizes([440, 360] if narrow else [740, 320])
        ui.copy.setMinimumHeight(430)
        ui.image_scroll.setMinimumHeight(0)
        self.progress_label.setVisible(ui.width() >= 1050)
        self.review_preview.adapt(self.review_page.viewport().width())

    def advance(self):
        ui = self.ui
        if not ui.detail or ui.host.future is not None or not ui.flush_copy(): return
        if ui.copy.fill_locked or ui.processing.running: return
        d = dict(ui.detail['draft'])
        try:
            if self.index == 0:
                if ui.copy.future is not None: return
                self.service.confirm(d['track_id'], d['id'], 'copy', ui.copy.current['revision'])
                ui.refresh_review_states(); self.switch(1)
            elif self.index == 1:
                self.confirm_images(d)
            elif self.index == 2:
                state = self.service.state(d['track_id'], d['id'])
                if state['clean']: self.switch(3)
                else: self.process_current(d)
            else:
                state = self.service.state(d['track_id'], d['id'])
                if not all(state[k] for k in ('copy_valid','images','clean')): raise ValueError('请先完成文案、图片和去暗水印。')
                self.finish(d)
        except Exception as exc: self.message.setText(str(exc))

    def confirm_images(self, draft):
        ui = self.ui; panel = ui.skill_workspace
        panel.message.clear()
        batch = panel.batches.currentData()
        attempts = panel.snapshot.get('attempts', {}).get(batch, [])
        selected, error = panel.adoption_plan()
        if error:
            self.message.setText(error); return
        def finish():
            if not ui.detail or ui.detail['draft']['id'] != draft['id']: return
            current = ui.detail['draft']
            if not ui.active_slots() or any(not s['adopted_version_id'] for s in ui.active_slots()):
                remaining = [str(i+1) for i,s in enumerate(ui.active_slots()) if not s['adopted_version_id']]
                self.message.setText('选中成品已保存。图 '+ '、'.join(remaining)+' 尚未采用，请选择其成品后再继续。');return
            try:
                self.service.confirm(current['track_id'],current['id'],'image',current['revision'])
                ui.refresh_review_states()
                self.switch(2)
            except Exception as exc:self.message.setText('确认未完成：'+str(exc))
        current_versions = {s['id']:s['adopted_version_id'] for s in ui.active_slots()}
        already_current = all(any(a['slot_id']==slot and a['attempt']==attempt and a['adopted_version']
            and a['adopted_version']==current_versions.get(slot) for a in attempts) for slot,attempt in selected)
        if selected and not already_current: panel.adopt(on_done=finish, on_error=lambda e:self.message.setText('采用未完成：'+str(e)))
        else: finish()

    def process_current(self, draft):
        ui = self.ui; processing = ui.processing; service = processing.service
        settings = service.settings()
        def ready(result):
            processing.begin_queue(service, result['jobs'], settings, result['skipped'])
            self.refresh()
        selected = self.clean_cards.selected()
        ui.host.busy(lambda: service.submit_adopted(draft['track_id'], draft['id'], draft['revision'], selected, settings), ready,
            lambda exc: self.message.setText('处理未启动：'+str(exc)), controls=ui.local_controls()+[self.primary])

    def finish(self, draft):
        ui = self.ui
        from .review import Review
        from .publication_plan import PublicationPlan
        revision = ui.copy.current['revision']; product = dict(ui.detail['product'])
        continue_making = ui.task_filter.currentData() == '制作中'
        def work():
            Review(ui.host.service).finish(draft['track_id'], draft['id'], draft['revision'], revision, product)
            PublicationPlan(ui.host.service).add(draft['track_id'], [draft['id']])
        def ready(_):
            ui.refresh_review_states(follow_current=not continue_making)
            if continue_making:
                remaining=any(r['product_id']==draft['product_id'] and r.get('task_category')=='制作中' for r in ui.records)
                if not remaining:
                    # Follow the completed note without clearing its preview/editor.
                    ui.sync_task_categories()
                else:
                    ui.filter_product()
                if remaining and not ui.tasks.count():
                    with QSignalBlocker(ui.search), QSignalBlocker(ui.queue_only):
                        ui.search.clear();ui.queue_only.setChecked(False)
                    ui.filter_product()
            self.refresh(); self.message.setText('本篇成稿已确认并加入本次清单，尚未发布。')
        ui.host.busy(work, ready, lambda exc: self.message.setText('未完成确认：'+str(exc)), controls=ui.local_controls()+[ui.copy,self.primary])

    def copy_history(self):
        ui = self.ui
        if not ui.detail or not ui.flush_copy(): return
        key, track = ui.copy.key, ui.copy.track
        state = ui.copy.service.get(track, key)
        dialog = QDialog(ui); dialog.setWindowTitle('文案版本与恢复'); dialog.resize(680, 480)
        box = QVBoxLayout(dialog); versions = QComboBox(); box.addWidget(versions)
        for h in state['history']: versions.addItem(f"版本 {h['revision']} · {h['reason']} · {h['created'][:19]}", h)
        preview = QPlainTextEdit(); preview.setReadOnly(True); box.addWidget(preview, 1)
        def show():
            item = versions.currentData()
            if item:
                v=json.loads(item['snapshot']); preview.setPlainText(v['title']+'\n\n'+v['body']+'\n\n'+v['topics'])
        versions.currentIndexChanged.connect(show); show()
        message=label(); box.addWidget(message)
        def restore():
            if ui.host.future is not None or ui.copy.fill_locked or ui.copy.future is not None: return
            try:
                v=json.loads(versions.currentData()['snapshot'])
                ui.copy.service.save(track,key,state['current']['revision'],{f:v[f] for f in ('title','body','topics')})
                ui.copy.activate(track,key); ui.refresh_review_states(); self.refresh(); dialog.accept()
            except Exception as exc: message.setText(str(exc))
        actions=QHBoxLayout();box.addLayout(actions)
        button('恢复此版本',restore,actions,True);button('关闭',dialog.reject,actions)
        dialog.exec()


STYLE = '''
QWidget#contentWorkspace { background:#f4f5f7; color:#253332; }
QWidget#contentWorkspace QFrame#workspaceCard, QWidget#contentWorkspace QFrame#flowCard,
QWidget#contentWorkspace QWidget#copyCard { background:white; border:1px solid #e1e7e3; border-radius:10px; }
QWidget#contentWorkspace QFrame#flowPreview { background:#f5f8f6; border:1px solid #e4eae6; border-radius:10px; }
QWidget#contentWorkspace QPushButton { border:1px solid #dce5df; border-radius:7px; padding:7px 11px; background:white; color:#34483e; }
QWidget#contentWorkspace QPushButton:hover { background:#edf5f0; border-color:#9bbcac; }
QWidget#contentWorkspace QPushButton:focus { border:2px solid #246e60; }
QWidget#contentWorkspace QPushButton#flowPrimary { background:#246e60; color:white; border-color:#246e60; font-weight:600; }
QWidget#contentWorkspace QPushButton#flowPrimary:hover:enabled { background:#1D5B4F; border-color:#246E60; }
QWidget#contentWorkspace QPushButton:disabled { background:#f2f4f2; color:#7a8780; }
QWidget#contentWorkspace QPushButton#flowPrimary:disabled { background:#f2f4f2; color:#7a8780; border-color:#dce5df; }
QWidget#contentWorkspace QPushButton#flowTextAction { background:transparent; border-color:transparent; }
QWidget#contentWorkspace QPushButton#flowTextAction:hover:enabled { text-decoration:underline; }
QWidget#contentWorkspace QPushButton#flowTextAction:focus { border:2px solid #246e60; }
QWidget#contentWorkspace QPushButton#flowStep { border-color:transparent; background:transparent; text-align:left; padding:9px 16px; }
QWidget#contentWorkspace QPushButton#flowStep[complete=true] { color:#246e60; }
QWidget#contentWorkspace QPushButton#flowStep:checked { background:#eaf3ee; border-color:#b9d5c6; color:#246e60; }
QWidget#contentWorkspace QPlainTextEdit, QWidget#contentWorkspace QLineEdit { border:1px solid #dce5df; padding:9px; background:white; border-radius:7px; }
QWidget#contentWorkspace QPlainTextEdit:focus, QWidget#contentWorkspace QLineEdit:focus { border:2px solid #246e60; }
'''
