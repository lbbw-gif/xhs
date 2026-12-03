"""Unified text workbench for manual copy editing, reference sampling and diff comparison."""
from .status_hint import StatusHint

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QPlainTextEdit, QComboBox, QCheckBox,
    QDialogButtonBox, QMessageBox, QSplitter, QWidget, QGridLayout)

from .copywriting import Copywriting, FIELDS, LABELS, valid_copy
from .library_ui import Gallery, button
from .production import Production
from .copy_diff import paint_pair, LEGEND


class CompareDialog(QDialog):
    def __init__(self, parent, original, current, result, accept_label=None, candidate_label='参考候选', hint=''):
        super().__init__(parent); self.setWindowTitle('文案对照'); self.resize(1120, 680)
        layout = QVBoxLayout(self); grid = QGridLayout(); layout.addLayout(grid, 1)
        self.columns = []
        for col, (title, values) in enumerate([('当前文案', current), (candidate_label, result)]):
            self.columns.append({})
            grid.addWidget(QLabel(title), 0, col)
            for row, field in enumerate(FIELDS, 1):
                editor = QPlainTextEdit(values.get(field, '')); editor.setReadOnly(True)
                editor.setPlaceholderText(LABELS[field]+'：本次不变' if col == 1 else LABELS[field])
                self.columns[col][field] = editor
                if field != 'body': editor.setMaximumHeight(110)
                grid.addWidget(editor, row, col)
        grid.setRowStretch(2, 1)
        for field in FIELDS:
            paint_pair(self.columns[0][field], self.columns[1][field], field in result)
        legend = QLabel(LEGEND); legend.setWordWrap(True); layout.addWidget(legend)
        if hint:
            message = QLabel(hint); message.setWordWrap(True); layout.addWidget(message)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel if accept_label else QDialogButtonBox.Close)
        if accept_label:
            box.button(QDialogButtonBox.Ok).setText(accept_label); box.button(QDialogButtonBox.Cancel).setText('取消')
            box.accepted.connect(self.accept)
        else: box.button(QDialogButtonBox.Close).setText('关闭')
        box.rejected.connect(self.reject); layout.addWidget(box)


class CopyWorkbench(QDialog):
    def __init__(self, parent, library, track, keys, selected, embedded=False):
        super().__init__(parent); self.setWindowTitle('图文编排 · 文案编辑'); self.resize(1180, 760); self.setMinimumSize(940, 650)
        self.owner = parent
        self.embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.Widget); self.setMinimumSize(0, 0)
        self.random_candidate = None
        self.fill_locked_key = None; self.candidate_adoptable = False
        self.library = library; self.track = track; self.service = Copywriting(library); self.production = Production(library)
        self.preferences = self.service.preferences(track)
        self.previous_reference = None
        self.key = None; self.current = None; self.state = None; self.dirty = False; self.loading = False
        self.future = None
        self.autosave = QTimer(self); self.autosave.setSingleShot(True); self.autosave.setInterval(500); self.autosave.timeout.connect(self.flush)
        layout = QVBoxLayout(self); layout.setSpacing(4)
        if embedded: layout.setContentsMargins(0, 0, 0, 0)
        self.setStyleSheet('QPushButton { padding: 5px 8px; }')
        if embedded:
            layout.setContentsMargins(16,16,16,16);layout.setSpacing(10)
        top = QHBoxLayout(); layout.addLayout(top)
        self.top_actions = top
        if embedded:
            heading=QLabel('文案');heading.setObjectName('sectionHeading');top.addWidget(heading)
        task_label = QLabel('当前任务'); top.addWidget(task_label); self.tasks = QComboBox(); top.addWidget(self.tasks, 1)
        if embedded: task_label.hide(); self.tasks.hide()
        for key in keys: self.tasks.addItem(key[:8], key)
        split = QSplitter(); layout.addWidget(split, 1)
        media = QWidget(); mv = QVBoxLayout(media); mv.setContentsMargins(0, 0, 6, 0); split.addWidget(media)
        self.product_info = QLabel(); self.product_info.setWordWrap(True); self.product_info.setTextFormat(Qt.PlainText); mv.addWidget(self.product_info)
        mv.addWidget(QLabel('商品图片')); self.product_gallery = Gallery(); self.product_gallery.setMinimumHeight(80); self.product_gallery.setMaximumHeight(145); mv.addWidget(self.product_gallery)
        mv.addWidget(QLabel('当前任务图片（双击放大）')); self.gallery = Gallery(); self.gallery.setMinimumHeight(80); mv.addWidget(self.gallery, 1)
        text = QWidget(); tv = QVBoxLayout(text); tv.setContentsMargins(6, 0, 0, 0); tv.setSpacing(4); split.addWidget(text); split.setSizes([360, 790])
        if embedded: media.hide(); tv.setContentsMargins(0, 0, 0, 0)
        source_row = top if embedded else QHBoxLayout()
        if not embedded: tv.addLayout(source_row)
        self.random_button = QPushButton(self); self.random_button.hide()
        button('查看原文', self.view_sources, source_row)
        if embedded:source_row.addStretch()
        self.sources = QLabel(); self.sources.setWordWrap(True); tv.addWidget(self.sources)
        self.diff_values = {}
        self.diff_legend = QLabel(LEGEND); self.diff_legend.setWordWrap(True)
        self.diff_legend.hide(); tv.addWidget(self.diff_legend)
        self.editors = {}; self.fields = {}; self.candidate_editors = {}
        if embedded:
            self.sources.hide()
            self.text_grid = QGridLayout(); self.text_grid.setContentsMargins(0, 0, 0, 0); self.text_grid.setSpacing(3)
            tv.addLayout(self.text_grid, 1)
            self.current_heading = QLabel('当前文案 · 可直接修改'); self.current_heading.setWordWrap(True); self.text_grid.addWidget(self.current_heading, 0, 1)
            self.candidate_title = QLabel('待采用文案'); self.candidate_title.setWordWrap(True); self.text_grid.addWidget(self.candidate_title, 0, 2)
        scope_row=QHBoxLayout();scope_row.addWidget(QLabel('文案字段范围'));tv.addLayout(scope_row)
        for index, f in enumerate(FIELDS):
            from .topic_ui import TopicEditor
            check = QCheckBox(LABELS[f]);scope_row.addWidget(check)
            check.setChecked(f in self.preferences['fields']); self.fields[f] = check
            editor = TopicEditor(allow_add=not embedded) if f == 'topics' else QPlainTextEdit(); editor.setTabChangesFocus(True); editor.setPlaceholderText('可直接编辑'+LABELS[f]); editor.setMinimumHeight(32 if embedded else 45)
            if f == 'title': editor.setMaximumHeight(32 if embedded else 75)
            if f == 'topics' and embedded:editor.setPlaceholderText('暂无话题，可通过“重新随机”获取')
            self.editors[f] = editor; editor.textChanged.connect(self.changed)
            if embedded:
                row = 1 + index
                self.text_grid.addWidget(QLabel(LABELS[f]), row, 0, Qt.AlignTop)
                self.text_grid.addWidget(editor, row, 1)
                candidate = TopicEditor() if f == 'topics' else QPlainTextEdit(); candidate.setTabChangesFocus(True); candidate.setReadOnly(True); candidate.setMinimumHeight(32)
                if f == 'title': candidate.setMaximumHeight(32)
                self.candidate_editors[f] = candidate; self.text_grid.addWidget(candidate, row, 2)
                self.text_grid.setRowStretch(row, 1 if f == 'body' else 0)
            else:
                tv.addWidget(QLabel(LABELS[f])); tv.addWidget(editor, 1 if f == 'body' else 0)
        scope_row.addStretch()
        from .topic_ui import TopicRange
        self.topic_quantity=TopicRange();self.topic_quantity.setParent(self);self.topic_quantity.hide()
        self.random_topics_button=QPushButton(self);self.random_topics_button.hide()
        from .title_policy import RULE
        self.title_count = self.current_heading if embedded else QLabel()
        self.title_count.setToolTip(RULE)
        if not embedded: tv.addWidget(self.title_count)
        self.editors['title'].textChanged.connect(self.update_title_count); self.update_title_count()
        actions = QHBoxLayout(); tv.addLayout(actions)
        self.adopt_button = button('采用随机参考', self.adopt_candidate, actions)
        if not embedded: self.adopt_button.hide()
        self.save_button = button('重试保存', self.flush, actions)
        self.save_button.hide()
        actions.addStretch()
        self.save_status = QLabel(); self.save_status.setWordWrap(True); layout.addWidget(self.save_status)
        self.ai_status = StatusHint(); self.ai_status.setWordWrap(True); layout.addWidget(self.ai_status)
        if not embedded:
            bottom = QHBoxLayout(); layout.addLayout(bottom); bottom.addStretch(); button('保存并关闭', self.reject, bottom)
        else:
            self.text_grid.setColumnStretch(1, 1); self.text_grid.setColumnStretch(2, 1)
            self.hide_candidate()
        self.tasks.currentIndexChanged.connect(self.switch_task)
        self.tasks.setCurrentIndex(self.tasks.findData(selected))
        if self.key is None: self.switch_task()
        if embedded and self.key is None: self.setEnabled(False)

    @property
    def fill_locked(self):
        return self.key is not None and self.key == self.fill_locked_key

    def lock_for_fill(self, key):
        self.fill_locked_key = key
        self.refresh_editability()

    def refresh_editability(self):
        locked = self.fill_locked
        for editor in self.editors.values(): editor.setReadOnly(locked)
        self.random_button.setEnabled(not locked)
        self.random_topics_button.setEnabled(not locked)
        self.topic_quantity.setEnabled(not locked)
        self.save_button.setEnabled(not locked)
        if self.embedded:
            for editor in self.candidate_editors.values():
                editor.setReadOnly(True)
        self.adopt_button.setEnabled(not locked and self.candidate_adoptable)
        self.update_title_count()

    def values(self): return {f: self.editors[f].toPlainText() for f in FIELDS}

    def update_title_count(self):
        from .title_policy import count_title, title_hint
        title=self.editors['title'].toPlainText()
        self.title_count.setText((('正在处理，本篇暂不可编辑；可切换其他任务 · ' if self.fill_locked else '可直接修改 · ') if self.embedded else '')+title_hint(title))
        self.title_count.setStyleSheet('color: #b42318;' if count_title(title)>20 else 'color: #526174;')

    def changed(self):
        if self.loading or not self.key: return
        if self.embedded: self.paint_candidate_diff()
        self.dirty = True; self.save_status.setText('有修改，正在等待自动保存…'); self.autosave.start()

    def flush(self):
        self.autosave.stop()
        flow=getattr(self.owner,'content_flow',None) if self.embedded else None
        if flow and hasattr(flow,'panel') and not flow.panel.flush():return False
        if not self.key or not self.dirty: return True
        self.save_status.setText('正在保存…')
        self.save_button.hide()
        try:
            values = self.values()
            revision = self.service.save(self.track, self.key, self.current['revision'], values, confirm_manual=True)
            self.current.update(values); self.current['revision'] = revision; self.dirty = False
            confirmed = valid_copy(values)
            self.save_status.setText('已保存并确认文案' if confirmed else '已保存 · 请补齐正文和有效标题')
            if flow and hasattr(flow, 'panel') and confirmed:
                flow.panel.show_current_copy()
                flow.schedule_refresh()
            if self.embedded and hasattr(self.owner, 'update_task_title'): self.owner.update_task_title(self.key, self.current['title'])
            return True
        except Exception as exc:
            from .operation_log import OperationLog
            OperationLog(self.library.db).record('文案保存','保存失败',str(exc),self.key, '错误')
            self.save_status.setText('保存失败，编辑内容仍保留：'+str(exc)); self.save_button.show(); return False

    def display_confirmed_candidate(self, current):
        self.current.update(current)
        if not self.dirty:
            self.loading = True
            try:
                for field, editor in self.editors.items():
                    editor.setPlainText(current[field])
            finally:
                self.loading = False
            self.update_title_count()
            self.save_status.setText('已保存并确认文案')
        if self.embedded and hasattr(self.owner, 'update_task_title'):
            self.owner.update_task_title(self.key, current['title'])

    def switch_task(self, *args, loaded=None):
        key = self.tasks.currentData()
        if not key: return
        if not self.flush():
            with QSignalBlocker(self.tasks): self.tasks.setCurrentIndex(self.tasks.findData(self.key))
            return
        try:
            state, detail = loaded if loaded is not None else (self.service.get(self.track, key), self.production.detail(self.track, key))
        except Exception as exc:
            self.save_status.setText('读取失败：'+str(exc))
            with QSignalBlocker(self.tasks): self.tasks.setCurrentIndex(self.tasks.findData(self.key))
            return
        if key != self.key:
            self.previous_reference = None; self.random_candidate = None
            if self.embedded: self.hide_candidate()
        self.key = key; self.state = state; self.current = state['current']; self.loading = True
        for f in FIELDS: self.editors[f].setPlainText(self.current[f])
        from .topics import Topics
        topic_service=Topics(self.library)
        self.topic_quantity.setValue(topic_service.quantity_range(self.track))
        self.editors['topics'].set_suggestions([t['name'] for t in topic_service.list(self.track) if t['enabled']])
        self.loading = False; self.dirty = False
        p = detail['product']; features = p['features'] or '未填写'
        self.product_info.setText(p['name']+'\n商品 ID：'+p['external_id']+'\n特征：'+features[:80]+('…' if len(features)>80 else ''))
        self.product_info.setToolTip('完整特征：'+features+'\n规格：'+(p['specs'] or '未填写'))
        from . import manual_notes
        if manual_notes.ENABLED:
            self.product_info.setText('手动笔记 · 不挂商品\n标题、正文和话题均可直接编辑。')
            self.product_info.setToolTip('参考图片可在图片制作中交给 Codex 修改或生成。')
        self.product_gallery.set_images(detail.get('product_preview_paths', detail['product_paths']))
        active = [s for s in detail['slots'] if s['active']]; self.gallery.set_images([s['path'] for s in active])
        for i, slot in enumerate(active): self.gallery.item(i).setText(str(i+1)+' · '+('成品图' if slot['adopted_version_id'] else '参考图'))
        self.sources.setText('来源：'+'；'.join(LABELS[f]+' '+(state['sources'][f]['title'] or '无标题')[:18] if state['sources'][f] else LABELS[f]+' 未指定' for f in FIELDS))
        self.sources.setToolTip('\n'.join(LABELS[f]+'：'+(state['sources'][f]['title']+' · '+state['sources'][f]['id'] if state['sources'][f] else '未知') for f in FIELDS))
        self.save_status.setText('已保存'); self.save_button.hide(); self.refresh_editability()

    def prefs(self):
        self.preferences['fields'] = [f for f in FIELDS if self.fields[f].isChecked()]
        self.service.save_preferences(self.track, self.preferences)

    def view_sources(self):
        if not self.flush(): return
        source = {f: self.state['sources'][f][f] if self.state['sources'][f] else '' for f in FIELDS}
        CompareDialog(self, {}, self.values(), source, candidate_label='参考原文').exec()

    def random_reference(self, fields=None):
        if self.fill_locked: return
        if not self.flush(): return
        try:
            self.prefs()
            key, revision = self.key, self.current['revision']
            from .topics import Topics, clean_body
            Topics.bounds(self.topic_quantity.value())
            preview = self.service.independent_preview(self.track, fields or self.preferences['fields'], self.previous_reference,
                self.topic_quantity.value(),self.editors['topics'].toPlainText())
            self.previous_reference = preview['sources']
            if 'topics' in preview['values'] and 'body' not in preview['values'] and clean_body(self.current['body']) != self.current['body']:
                answer=QMessageBox.question(self,'正文中含旧话题','采用新话题时，同时移除正文中的 #名称[话题]# 标记？正文其他文字保留。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
                if answer != QMessageBox.Yes: return
                preview['clean_body']=True
            label = '采用'+ '、'.join(LABELS[f] for f in preview['values'])
            hint = '各项独立取材，话题逐项抽取；采用前不会改动草稿。'
            if preview.get('only_one') and any(f!='topics' for f in preview['values']):hint+=' 当前只有一篇可用参考笔记。'
            if isinstance(preview['sources'].get('topics'),dict):
                sample=preview['sources']['topics'];hint+=f" 话题池 {sample['available']} 个，本次抽取 {len(sample['items'])} 个。"
            if self.embedded:
                self.random_candidate = (key, revision, preview)
                display_values={**preview['values']}
                if preview.get('clean_body'):display_values['body']=clean_body(self.current['body'])
                self.show_candidate(display_values, '随机参考', True)
                self.ai_status.setText(hint); return
            dialog = CompareDialog(self, {}, self.values(), preview['values'], label, '随机参考', hint)
            if dialog.exec() == QDialog.Accepted:
                if self.key != key or not self.flush(): return
                self.service.adopt_reference(self.track, key, revision, preview); self.switch_task()
        except Exception as exc: self.ai_status.setText('参考文案未更换：'+str(exc))

    def activate(self, track, key, loaded=None):
        if not self.flush(): return False
        if self.track != track:
            if self.track: self.prefs()
            self.track = track; self.preferences = self.service.preferences(track)
            for f in FIELDS: self.fields[f].setChecked(f in self.preferences['fields'])
        with QSignalBlocker(self.tasks):
            self.tasks.clear(); self.tasks.addItem(key[:8], key)
        self.switch_task(loaded=loaded); self.setEnabled(self.key == key)
        return self.key == key

    def clear_view(self):
        self.autosave.stop(); self.key = None; self.current = None; self.state = None
        self.random_candidate = None; self.previous_reference = None; self.loading = True
        for editor in self.editors.values(): editor.clear()
        self.loading = False; self.dirty = False
        with QSignalBlocker(self.tasks): self.tasks.clear()
        self.save_status.setText('选择任务继续编辑，或点击“新建笔记”。')
        self.save_button.hide()
        if self.embedded: self.hide_candidate(); self.setEnabled(False)

    def hide_candidate(self):
        if not self.embedded: return
        self.diff_values = {}; self.diff_legend.hide()
        for f in FIELDS: paint_pair(self.editors[f], self.candidate_editors[f], False)
        self.random_candidate = None; self.candidate_title.hide()
        self.text_grid.setColumnStretch(2, 0)
        for editor in self.candidate_editors.values(): editor.hide()
        self.candidate_adoptable = False
        self.adopt_button.setEnabled(False)

    def show_candidate(self, values, title, adoptable):
        self.diff_values = dict(values); self.diff_legend.show()
        self.candidate_title.setText(title); self.candidate_title.show()
        self.text_grid.setColumnStretch(2, 1)
        for f, editor in self.candidate_editors.items():
            editor.setPlainText(values.get(f, '')); editor.setPlaceholderText(LABELS[f]+'：本次不变'); editor.show()
        self.paint_candidate_diff()
        self.adopt_button.setText('采用'+'、'.join(LABELS[f] for f in FIELDS if f in values))
        self.candidate_adoptable = adoptable
        self.adopt_button.setEnabled(adoptable and not self.fill_locked)
        self.refresh_editability()

    def paint_candidate_diff(self):
        for f in FIELDS:
            paint_pair(self.editors[f], self.candidate_editors[f], f in self.diff_values)

    def adopt_candidate(self):
        if self.fill_locked or self.random_candidate is None: return
        if not self.flush(): return
        key, revision, preview = self.random_candidate
        if key != self.key: return
        try:
            self.service.adopt_reference(self.track, key, revision, preview)
            self.random_candidate = None; self.switch_task()
            self.owner.update_task_title(key, self.current['title'])
            self.hide_candidate(); self.ai_status.success('已采用并保存')
        except Exception as exc: self.ai_status.setText('未覆盖当前文案：'+str(exc))

    def can_leave(self):
        if not self.flush(): return False
        try:
            if self.track: self.prefs()
        except Exception as exc: self.save_status.setText('设置保存失败：'+str(exc)); return False
        return True

    def shutdown(self):
        self.autosave.stop()

    def reject(self):
        if self.embedded:
            self.hide_candidate(); return
        if not self.flush(): return
        try: self.prefs()
        except Exception as exc: self.save_status.setText('设置保存失败：'+str(exc)); return
        super().reject()

    def done(self, result):
        self.autosave.stop(); super().done(result)
