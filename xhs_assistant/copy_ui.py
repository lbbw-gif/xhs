"""Unified text workbench; network requests never block editing or switch the current task."""
from .status_hint import StatusHint
import json
import time
from concurrent.futures import ThreadPoolExecutor, Future

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QPushButton, QLineEdit, QPlainTextEdit, QComboBox, QCheckBox, QTabWidget,
    QDialogButtonBox, QMessageBox, QFileDialog, QSplitter, QWidget, QGridLayout, QSpinBox)

from .ai_client import DEFAULT_CONFIG, validate_config
from .ai_worker import ProcessChatClient, describe_error
from .ai_settings import AISettings
from .copywriting import Copywriting, FIELDS, LABELS
from .library_ui import Gallery, button
from .production import Production
from .copy_diff import paint_pair, LEGEND


class CompareDialog(QDialog):
    def __init__(self, parent, original, current, result, accept_label=None, candidate_label='AI 候选', hint=''):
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


class SettingsDialog(QDialog):
    def __init__(self, parent, store, preferences):
        super().__init__(parent); self.setWindowTitle('改写要求与接口配置'); self.resize(750, 640)
        self.store = store; self.preferences = preferences; self.future = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ai-test')
        self.timer = QTimer(self); self.timer.setInterval(80); self.timer.timeout.connect(self.poll)
        warning = ''
        try: self.config = store.load()
        except Exception:
            warning = '原配置或密钥无法读取，请重新填写后保存。原文件在保存前保持不变。'
            try: self.config = store.load(decrypt_key=False)
            except Exception: self.config = dict(DEFAULT_CONFIG)
        layout = QVBoxLayout(self)
        connection_row = QHBoxLayout(); layout.addLayout(connection_row)
        self.connection_toggle = button('展开接口配置', self.toggle_connection, connection_row)
        self.connection_status = QLabel(); connection_row.addWidget(self.connection_status, 1)
        self.connection_panel = QWidget(); connection_layout = QVBoxLayout(self.connection_panel); connection_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.connection_panel); self.connection_panel.setVisible(False)
        form = QFormLayout(); connection_layout.addLayout(form)
        self.url = QLineEdit(); self.model = QLineEdit(); self.key = QLineEdit(); self.key.setEchoMode(QLineEdit.Password)
        form.addRow('API 地址', self.url); form.addRow('模型名称', self.model); form.addRow('API Key', self.key)
        self.timeout = QSpinBox(); self.timeout.setRange(10, 300); self.timeout.setSuffix(' 秒')
        self.timeout.setAccessibleName('单字段超时秒数')
        self.timeout.setToolTip('每个字段包含接口初始化的等待上限。标题、正文、话题依次请求；超时停止，不自动重试。')
        form.addRow('单字段超时', self.timeout)
        tabs = QTabWidget(); layout.addWidget(tabs, 1); self.prompts = {}
        for f in FIELDS:
            editor = QPlainTextEdit(preferences['prompts'][f]); tabs.addTab(editor, LABELS[f]+'改写要求'); self.prompts[f] = editor
        actions = QHBoxLayout(); connection_layout.addLayout(actions)
        button('从编排台辅助导入配置', self.import_config, actions)
        self.test_button = button('测试连接（会请求模型）', self.test, actions)
        hint = QLabel('密钥在本机加密保存，不包含在完整资料备份中。勾选字段依次请求；每项按设置限时，失败或超时停止后续字段，不自动重试。')
        hint.setWordWrap(True); layout.addWidget(hint)
        self.status = QLabel(warning); self.status.setWordWrap(True); layout.addWidget(self.status)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText('保存配置'); box.button(QDialogButtonBox.Cancel).setText('取消')
        box.accepted.connect(self.save); box.rejected.connect(self.reject); layout.addWidget(box)
        self.fill(self.config)
        for control in (self.url, self.model, self.key): control.textChanged.connect(self.update_connection_status)
        self.update_connection_status()
        if not self.config.get('api_key'): self.toggle_connection()

    def toggle_connection(self):
        expanded = self.connection_panel.isHidden()
        self.connection_panel.setVisible(expanded)
        self.connection_toggle.setText('收起接口配置' if expanded else '展开接口配置')

    def update_connection_status(self):
        ready = all(control.text().strip() for control in (self.url, self.model, self.key))
        self.connection_status.setText('接口信息已填写（不代表连接已验证）' if ready else '接口信息未填完整')

    def fill(self, config):
        self.config = dict(config)
        self.url.setText(config['base_url']); self.model.setText(config['model']); self.key.setText(config['api_key'])
        self.timeout.setValue(config['timeout'])

    def values(self):
        return {**self.config, 'base_url': self.url.text().strip(), 'model': self.model.text().strip(),
                'api_key': self.key.text().strip(), 'timeout': self.timeout.value()}

    def import_config(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择编排台辅助 / 助手数据 / settings.json', '', 'JSON (*.json)')
        if not path: return
        try:
            config, prompts = self.store.import_old(path); self.fill(config)
            for f, value in prompts.items(): self.prompts[f].setPlainText(value)
            self.status.setText('配置已填入，点击保存后生效。原编排台文件未修改。')
        except Exception as exc: self.status.setText('导入未完成：'+str(exc))

    def test(self):
        if self.future: return
        try:
            config = self.values(); validate_config(config)
        except ValueError as exc: self.status.setText(str(exc)); return
        client = ProcessChatClient(config)
        self.test_started = time.monotonic(); self.test_limit = config['timeout']
        self.status.setText('正在测试所填配置…'); self.test_button.setEnabled(False)
        self.future = self.pool.submit(client.rewrite, 'title', 'test', '连接测试，仅返回 JSON 对象，title 字段内容为 test。', {})
        self.timer.start()

    def poll(self):
        if self.future is None: return
        if not self.future.done():
            self.status.setText(f'正在测试连接 · 已等待 {int(time.monotonic()-self.test_started)} 秒 · 上限 {self.test_limit} 秒')
            return
        try: self.future.result(); self.status.setText('测试通过（仅代表刚才提交的配置可以返回有效文案）。')
        except Exception as exc: self.status.setText(str(exc))
        self.future = None; self.timer.stop(); self.test_button.setEnabled(True)

    def save(self):
        if self.future: self.status.setText('请等连接测试结束后保存。'); return
        try:
            self.store.save(self.values())
            self.preferences['prompts'] = {f: self.prompts[f].toPlainText() for f in FIELDS}
            self.accept()
        except Exception as exc: self.status.setText('保存失败：'+str(exc))

    def reject(self):
        if self.future: self.status.setText('请等待本次请求结束，避免重复发起。'); return
        super().reject()

    def done(self, result):
        self.timer.stop(); self.pool.shutdown(wait=True); super().done(result)


class CopyWorkbench(QDialog):
    def __init__(self, parent, library, track, keys, selected, embedded=False):
        super().__init__(parent); self.setWindowTitle('图文编排 · 文案二创'); self.resize(1180, 760); self.setMinimumSize(940, 650)
        self.owner = parent
        self.embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.Widget); self.setMinimumSize(0, 0)
        self.random_candidate = None
        self.candidate_job_id=None;self.candidate_loading=False;self.candidate_pending=False
        self.fill_locked_key = None; self.candidate_adoptable = False
        self.library = library; self.track = track; self.service = Copywriting(library); self.production = Production(library)
        self.store = AISettings(library.root); self.preferences = self.service.preferences(track)
        self.previous_reference = None
        self.key = None; self.current = None; self.state = None; self.dirty = False; self.loading = False
        self.future = None; self.running_key = None; self.job_id = None
        self.recovery_error = None; self.recovery_retry_at = None
        self.request_started = None; self.request_timeout = None; self.request_fields = []
        self.request_secret = ''
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='copy-ai')
        self.autosave = QTimer(self); self.autosave.setSingleShot(True); self.autosave.setInterval(500); self.autosave.timeout.connect(self.flush)
        self.poller = QTimer(self); self.poller.setInterval(80); self.poller.timeout.connect(self.poll)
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
        self.settings_button = button('改写设置', self.settings, top)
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
        ai_fields=QHBoxLayout();ai_fields.addWidget(QLabel('AI 改写范围'));tv.addLayout(ai_fields)
        for index, f in enumerate(FIELDS):
            from .topic_ui import TopicEditor
            check = QCheckBox(LABELS[f]);ai_fields.addWidget(check)
            check.setToolTip('仅控制当前笔记的 AI 改写，不影响重新取材或任务勾选范围'); check.setChecked(f in self.preferences['fields']); self.fields[f] = check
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
                candidate.textChanged.connect(self.candidate_changed)
                self.text_grid.setRowStretch(row, 1 if f == 'body' else 0)
            else:
                tv.addWidget(QLabel(LABELS[f])); tv.addWidget(editor, 1 if f == 'body' else 0)
        from .topic_ui import TopicRange
        topic_actions=QHBoxLayout();tv.addLayout(topic_actions)
        topic_label=QLabel('话题数量');topic_label.hide()
        self.topic_quantity=TopicRange();self.topic_quantity.setParent(self);self.topic_quantity.hide()
        self.random_topics_button=QPushButton(self);self.random_topics_button.hide()
        topic_actions.addStretch()
        from .title_policy import RULE
        self.title_count = self.current_heading if embedded else QLabel()
        self.title_count.setToolTip(RULE)
        if not embedded: tv.addWidget(self.title_count)
        self.editors['title'].textChanged.connect(self.update_title_count); self.update_title_count()
        candidate_row = QHBoxLayout(); tv.addLayout(candidate_row)
        self.jobs = QComboBox(); self.jobs.setPlaceholderText('暂无 AI 结果'); self.jobs.setMinimumWidth(0); candidate_row.addWidget(self.jobs, 1)
        if embedded:
            self.candidate_toggle = button('查看候选', self.toggle_candidate, candidate_row)
            self.jobs.currentIndexChanged.connect(self.show_job_candidate)
        else: button('当前 / AI 结果对照', self.compare, candidate_row)
        actions = QHBoxLayout(); tv.addLayout(actions)
        self.generate_button = button('AI 改写所选字段', self.generate, actions)
        self.adopt_button = button('采用所选结果', self.adopt_candidate if embedded else self.adopt, actions)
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
            for f,editor in self.candidate_editors.items():
                editor.setReadOnly(locked or not self.candidate_job_id or not self.candidate_adoptable or f not in self.diff_values)
        self.generate_button.setEnabled(not locked and self.future is None)
        self.adopt_button.setEnabled(not locked and (self.candidate_adoptable if self.embedded else True))
        self.update_title_count()

    def values(self): return {f: self.editors[f].toPlainText() for f in FIELDS}

    def update_title_count(self):
        from .title_policy import count_title, title_hint
        title=self.editors['title'].toPlainText()
        self.title_count.setText((('正在填写，本篇暂不可编辑；可切换其他任务 · ' if self.fill_locked else '可直接修改 · ') if self.embedded else '')+title_hint(title))
        self.title_count.setStyleSheet('color: #b42318;' if count_title(title)>20 else 'color: #526174;')

    def changed(self):
        if self.loading or not self.key: return
        if self.embedded: self.paint_candidate_diff()
        self.dirty = True; self.save_status.setText('有修改，正在等待自动保存…'); self.autosave.start()

    def flush(self):
        self.autosave.stop()
        flow=getattr(self.owner,'content_flow',None) if self.embedded else None
        if flow and hasattr(flow,'panel') and not flow.panel.flush():return False
        if not self.flush_candidate():return False
        if not self.key or not self.dirty: return True
        self.save_status.setText('正在保存…')
        self.save_button.hide()
        try:
            revision = self.service.save(self.track, self.key, self.current['revision'], self.values())
            self.current.update(self.values()); self.current['revision'] = revision; self.dirty = False
            self.save_status.setText('已保存')
            if self.embedded and hasattr(self.owner, 'update_task_title'): self.owner.update_task_title(self.key, self.current['title'])
            return True
        except Exception as exc:
            from .operation_log import OperationLog
            OperationLog(self.library.db).record('文案保存','保存失败',str(exc),self.key, '错误')
            self.save_status.setText('保存失败，编辑内容仍保留：'+str(exc)); self.save_button.show(); return False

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
        from .content_progress import ContentProgress
        completed = self.embedded and ContentProgress(self.library).state(self.track, key)['copy']
        self.refresh_jobs(auto_show=not completed)
        self.save_status.setText('已保存'); self.save_button.hide(); self.refresh_editability()

    def refresh_jobs(self, auto_show=True):
        old = self.jobs.currentData()
        blocker = QSignalBlocker(self.jobs); self.jobs.clear()
        self.state = self.service.get(self.track, self.key)
        labels = {'running': '正在请求', 'succeeded': '可对照采用', 'failed': '请求失败', 'interrupted': '上次中断'}
        for job in self.state['jobs']:
            self.jobs.addItem(labels[job['state']]+' · '+job['id'][:8], job['id'])
        self.jobs.setCurrentIndex(self.jobs.findData(old) if self.jobs.findData(old) >= 0 else (0 if self.jobs.count() else -1))
        del blocker
        if self.embedded and self.random_candidate is None:
            if auto_show: self.show_job_candidate()
            else: self.hide_candidate()

    def prefs(self):
        self.preferences['fields'] = [f for f in FIELDS if self.fields[f].isChecked()]
        self.service.save_preferences(self.track, self.preferences)

    def settings(self):
        if not self.flush(): return
        try:
            self.prefs(); dialog = SettingsDialog(self, self.store, self.preferences)
            if dialog.exec() == QDialog.Accepted: self.preferences = dialog.preferences; self.prefs()
        except Exception as exc: self.ai_status.setText('配置操作失败：'+str(exc))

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
                self.candidate_job_id=None
                self.show_candidate(display_values, '随机参考', True)
                self.ai_status.setText(hint); return
            dialog = CompareDialog(self, {}, self.values(), preview['values'], label, '随机参考', hint)
            if dialog.exec() == QDialog.Accepted:
                if self.key != key or not self.flush(): return
                self.service.adopt_reference(self.track, key, revision, preview); self.switch_task()
        except Exception as exc: self.ai_status.setText('参考文案未更换：'+str(exc))

    def generate(self):
        if self.fill_locked: return
        if self.future or not self.flush(): return
        try:
            self.prefs(); config = self.store.load()
            job, payload = self.service.start_job(self.track, self.key, self.preferences['fields'], self.preferences['prompts'], config)
            self.job_id = job; self.running_key = self.key
            self.recovery_error = None; self.recovery_retry_at = None
            self.request_started = time.monotonic(); self.request_timeout = config['timeout']
            self.request_fields = list(payload['fields'])
            self.request_secret = config.get('api_key', '')
            try:
                self.future = self.pool.submit(self.service.run_job, job, payload, config)
            except Exception as exc:
                self.future = Future(); self.future.set_exception(exc)
            self.generate_button.setEnabled(False); self.ai_status.setText('正在改写任务 '+self.key[:8]+'，可以继续编辑或切换任务。')
            self.poller.start(); self.refresh_jobs()
        except Exception as exc: self.ai_status.setText('未发起改写：'+str(exc))

    def poll(self):
        if self.future is None: return
        if self.recovery_retry_at is not None:
            if time.monotonic() < self.recovery_retry_at: return
            self.recovery_retry_at = None
            self.future = self.pool.submit(self.service.reconcile_job, self.job_id, self.recovery_error)
            return
        if not self.future.done():
            if not self.recovery_error:
                progress = self.service.job_progress.get(self.job_id)
                elapsed = int(time.monotonic() - self.request_started)
                detail = '正在准备接口'
                if progress:
                    detail = f'{LABELS[progress["field"]]} {progress["index"]}/{progress["total"]} · 当前字段 {int(time.monotonic()-progress["field_started"])} 秒'
                self.ai_status.setText(f'任务 {self.running_key[:8]} · {detail} · 已等待 {elapsed} 秒 · 每字段上限 {self.request_timeout} 秒')
            return
        try:
            result = self.future.result()
            row = result if self.recovery_error else self.library.query('SELECT * FROM copy_jobs WHERE id=?', (self.job_id,))[0]
            if row['state'] == 'running':
                raise RuntimeError('后台已结束但请求状态未收尾')
            if row['state']=='succeeded':
                self.ai_status.success('候选已生成，请查看后采用。')
            else:
                self.ai_status.setText('任务 '+self.running_key[:8]+'：'+row['error']+' 本次未改变草稿。')
            if self.running_key == self.key:
                self.refresh_jobs(); self.jobs.setCurrentIndex(self.jobs.findData(self.job_id))
        except Exception as exc:
            if self.recovery_error is None:
                self.recovery_error = describe_error(exc, '后台执行或状态保存失败', self.request_secret)
                self.future = self.pool.submit(self.service.reconcile_job, self.job_id, self.recovery_error)
                self.ai_status.setText('后台已停止，正在保存失败状态；当前草稿保留，不会重新请求 AI。')
            else:
                self.recovery_retry_at = time.monotonic()+2
                self.ai_status.setText('后台已停止，但请求状态尚未保存；正在等待存储恢复，暂不可重试。当前草稿保留，不会重新请求 AI。')
            return
        self.future = None; self.recovery_error = None; self.recovery_retry_at = None
        self.request_secret = ''
        self.poller.stop(); self.refresh_editability()
        flow = getattr(self.owner, 'content_flow', None)
        if flow is not None: flow.refresh()

    def selected_job(self): return next((j for j in self.state['jobs'] if j['id'] == self.jobs.currentData()), None) if self.state else None

    def compare(self):
        if not self.flush(): return
        job = self.selected_job(); candidate = json.loads(job['result']) if job else {}
        if job and job['state']=='succeeded':candidate=self.service.candidate_values(self.track,self.key,job['id'])
        source = {f: self.state['sources'][f][f] if self.state['sources'][f] else '' for f in FIELDS}
        dialog = CompareDialog(self, source, self.values(), candidate)
        if job:
            request = json.loads(job['input'])
            dialog.setWindowTitle('文案对照 · 输入版本 '+str(request['revision'])+(' · '+job['error'] if job['error'] else ''))
        dialog.exec()

    def adopt(self):
        if self.fill_locked: return
        if not self.flush(): return
        job = self.selected_job()
        if not job: self.ai_status.setText('请先生成并选择候选结果。'); return
        try:
            self.service.adopt_job(self.track, self.key, self.current['revision'], job['id'])
        except ValueError as exc:
            if '生成后草稿' not in str(exc): self.ai_status.setText(str(exc)); return
            answer = QMessageBox.question(self, '当前内容已变化', '这份结果基于旧内容生成。请先对照；仍要用它覆盖本次请求的字段吗？未请求字段保持不变。', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes: return
            try: self.service.adopt_job(self.track, self.key, self.current['revision'], job['id'], force=True)
            except Exception as err: self.ai_status.setText('采用失败：'+str(err)); return
        except Exception as exc: self.ai_status.setText('采用失败：'+str(exc)); return
        self.switch_task(); self.ai_status.success('已采用并保存')
        if self.embedded:
            self.owner.update_task_title(self.key, self.current['title'])
            self.hide_candidate()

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
        with QSignalBlocker(self.jobs): self.jobs.clear()
        self.save_status.setText('选择任务继续编辑，或点击“新建笔记”。')
        self.save_button.hide()
        if self.embedded: self.hide_candidate(); self.setEnabled(False)

    def toggle_candidate(self):
        if self.candidate_title.isHidden(): self.show_job_candidate()
        else: self.hide_candidate()

    def hide_candidate(self):
        if not self.embedded: return
        if not self.flush_candidate():return
        self.candidate_job_id=None
        self.diff_values = {}; self.diff_legend.hide()
        for f in FIELDS: paint_pair(self.editors[f], self.candidate_editors[f], False)
        self.random_candidate = None; self.candidate_title.hide()
        self.text_grid.setColumnStretch(2, 0)
        for editor in self.candidate_editors.values(): editor.hide()
        self.candidate_adoptable = False
        self.adopt_button.setEnabled(False)
        self.candidate_toggle.setText('查看候选')

    def show_candidate(self, values, title, adoptable):
        self.candidate_loading=True
        self.diff_values = dict(values); self.diff_legend.show()
        self.candidate_title.setText(title); self.candidate_title.show()
        self.text_grid.setColumnStretch(2, 1)
        self.candidate_toggle.setText('收起候选')
        for f, editor in self.candidate_editors.items():
            editor.setPlainText(values.get(f, '')); editor.setPlaceholderText(LABELS[f]+'：本次不变'); editor.show()
        self.paint_candidate_diff()
        self.adopt_button.setText('采用'+'、'.join(LABELS[f] for f in FIELDS if f in values))
        self.candidate_adoptable = adoptable
        self.adopt_button.setEnabled(adoptable and not self.fill_locked)
        self.candidate_loading=False
        self.refresh_editability()

    def candidate_changed(self):
        if self.candidate_loading or not self.candidate_job_id:return
        self.diff_values={f:self.candidate_editors[f].toPlainText() for f in self.diff_values}
        self.paint_candidate_diff();self.candidate_pending=True
        self.flush_candidate()

    def flush_candidate(self):
        if not self.candidate_pending:return True
        try:
            self.service.save_candidate(self.track,self.key,self.candidate_job_id,self.diff_values)
            self.candidate_pending=False
            if not self.dirty:self.save_button.hide()
            self.ai_status.setText('候选修改已保存，采用后才更新当前文案。')
            return True
        except Exception as exc:
            self.ai_status.setText('候选保存失败，修改仍保留：'+str(exc));self.save_button.show();return False

    def paint_candidate_diff(self):
        for f in FIELDS:
            paint_pair(self.editors[f], self.candidate_editors[f], f in self.diff_values)

    def show_job_candidate(self, *args):
        if not self.embedded: return
        if not self.flush_candidate():
            with QSignalBlocker(self.jobs):self.jobs.setCurrentIndex(self.jobs.findData(self.candidate_job_id))
            return
        self.random_candidate = None
        job = self.selected_job()
        if not job or job['state'] == 'running': self.hide_candidate(); return
        self.candidate_job_id=job['id'] if job['state']=='succeeded' else None
        values=self.service.candidate_values(self.track,self.key,job['id']) if self.candidate_job_id else json.loads(job['result'])
        self.show_candidate(values, 'AI 候选 · 可直接编辑，修改自动保存' if self.candidate_job_id else 'AI 未完成（不可采用）', job['state'] == 'succeeded')

    def adopt_candidate(self):
        if self.fill_locked: return
        if self.random_candidate is None: self.adopt(); return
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
        if self.future:
            self.ai_status.setText('草稿已保存，请等当前 AI 请求结束后关闭或切换资料目录。'); return False
        try:
            if self.track: self.prefs()
        except Exception as exc: self.save_status.setText('设置保存失败：'+str(exc)); return False
        return True

    def shutdown(self):
        self.autosave.stop(); self.poller.stop(); self.pool.shutdown(wait=True)

    def reject(self):
        if self.embedded:
            self.hide_candidate(); return
        if not self.flush(): return
        if self.future:
            self.ai_status.setText('草稿已保存，请等本次请求结束后关闭；不会自动重发。'); return
        try: self.prefs()
        except Exception as exc: self.save_status.setText('设置保存失败：'+str(exc)); return
        super().reject()

    def done(self, result):
        self.autosave.stop(); self.poller.stop(); self.pool.shutdown(wait=True); super().done(result)
