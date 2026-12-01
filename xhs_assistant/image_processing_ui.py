"""Compact processing controls embedded below the existing image editor."""
from .status_hint import StatusHint
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QComboBox, QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QFileDialog,
    QDialogButtonBox, QMessageBox, QProgressBar)
from .image_processing import ImageProcessing

LABELS = {'cancelled': '已停止', 'queued': '等待', 'running': '处理中', 'succeeded': '已完成', 'failed': '失败', 'interrupted': '已中断'}


class ProcessingPanel(QWidget):
    def __init__(self, production):
        super().__init__(production)
        self.ui = production; self.future = None; self.dirty = Event(); self.records = []
        from .integrations.engine_session import EngineSession
        self.engine = EngineSession()
        self.local_queue = None
        self.stop_button = QPushButton('停止后续'); self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_queue)
        self.queue_ids = []; self.skipped = 0
        self.progress = StatusHint(); self.progress.setWordWrap(True)
        self.progress_bar = QProgressBar(); self.progress_bar.setMaximumHeight(16); self.progress_bar.hide()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ctrlregen')
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(3)
        row = QHBoxLayout(); layout.addLayout(row)
        self.start = QPushButton('处理勾选任务'); self.start.clicked.connect(self.submit_checked)
        self.retry = QPushButton('处理当前图片'); self.retry.setToolTip('只处理当前选中的一张图，可调整参数；始终从制作原图开始'); self.retry.clicked.connect(lambda: self.settings_dialog(redo=True))
        self.configure = QPushButton('处理设置'); self.configure.clicked.connect(self.settings_dialog)
        self.jobs = QComboBox(); self.jobs.currentIndexChanged.connect(self.show_status)
        history = self.ui.version_dialog.layout()
        history.insertWidget(1, QLabel('当前图片的处理记录（选择后可按住大图对比）'))
        history.insertWidget(2, self.jobs)
        use_ready = QPushButton('使用本篇已有处理结果'); history.insertWidget(3, use_ready)
        use_ready.clicked.connect(self.use_ready)
        self.adopt_button = QPushButton('将此结果设为当前图片'); layout.addWidget(self.adopt_button)
        self.adopt_button.clicked.connect(self.adopt); self.adopt_button.hide()
        self.message = QLabel('处理成功后直接更新当前图，原图保留。'); self.message.setWordWrap(True); layout.addWidget(self.message)
        self.message.setMaximumHeight(40)
        for button in self.findChildren(QPushButton): button.setMinimumHeight(28)
        self.jobs.setMinimumHeight(25)
        from .media_services_ui import MediaServices
        self.media = MediaServices(production)
        check_before = QPushButton('检测处理前图片'); history.insertWidget(4,check_before)
        check_before.clicked.connect(self.check_before)
        check_version = QPushButton('检测所选图片版本');history.insertWidget(5,check_version)
        check_version.clicked.connect(self.check_version)
        self.setMinimumHeight(44)
        self.timer = QTimer(self); self.timer.setInterval(400); self.timer.timeout.connect(self.poll)

    @property
    def service(self): return ImageProcessing(self.ui.host.service, runner=self.engine)

    @property
    def running(self): return self.future is not None

    @property
    def engine_busy(self):
        return self.running or bool(self.local_queue and self.local_queue.running)

    def selected(self):
        key = self.jobs.currentData()
        slot = self.ui.selected_slot()
        return next((r for r in self.records if r['id'] == key and slot and r['slot_id'] == slot['id']), None)

    def refresh(self):
        self.records = []
        if self.ui.detail:
            d = self.ui.detail['draft']; self.records = self.service.jobs(d['track_id'], d['id'])
        self.sync_selection()
        self.update_checked(); self.update_task_states(); self.retry.setEnabled(not self.running and bool(self.ui.selected_slot()))
        self.configure.setEnabled(not self.running)

    def stop_queue(self):
        if not self.running: return
        self.engine.request_stop(); self.stop_button.setEnabled(False)
        self.stop_button.setText('正在停止（等当前图完成）')
        self.ui.host.update_processing_footer()

    def release_engine(self):
        self.engine.close(); self.queue_ids = []; self.skipped = 0
        self.progress.clear()
        self.progress_bar.hide()

    def update_checked(self):
        if not hasattr(self.ui, 'tasks'): return
        checked = self.ui.checked_tasks(); count = sum(r['image_count'] for r in checked)
        self.stop_button.setVisible(self.running)
        self.start.setText(f'处理勾选任务（{len(checked)} 篇 / {count} 张）')
        self.start.setEnabled(bool(checked) and count > 0 and not self.engine_busy)
        self.ui.host.update_processing_footer()

    def update_progress(self):
        if not self.queue_ids or not hasattr(self.ui, 'tasks'): return
        states = self.service.queue_status(self.queue_ids)
        done = sum(r['state'] not in ('queued', 'running') for r in states)
        failed = sum(r['state'] in ('failed', 'interrupted') for r in states)
        cancelled = sum(r['state'] == 'cancelled' for r in states)
        if self.running:
            active = next((r for r in states if r['state']=='running'), None)
            text = f'处理中 · {done}/{len(self.queue_ids)} 张'
            if active:text += f" · 任务 {active['draft_id'][:8]} · {active['message']}"
            if self.engine.stop.is_set():text = '正在停止后续 · '+text
            self.progress.setText(text)
            self.progress_bar.show()
            self.progress_bar.setRange(0, 0 if done==0 and len(states)==1 else len(self.queue_ids))
            self.progress_bar.setValue(done)
            self.progress_bar.setFormat('已结束 %v / %m 张')
        else:
            self.progress_bar.hide()
            if failed or cancelled:
                self.progress.setText(f'处理已停止或未完成 · 失败 {failed} 张 · 停止 {cancelled} 张；详情见操作日志。')
            else:self.progress.clear()
        self.update_task_states()
        self.ui.host.update_processing_footer()
        if hasattr(self.ui, "content_flow"): self.ui.content_flow.schedule_refresh()

    def update_task_states(self):
        if not hasattr(self.ui, 'tasks'): return
        ids = [self.ui.tasks.item(i).data(Qt.UserRole)['id'] for i in range(self.ui.tasks.count())]
        states = self.service.task_states(ids)
        with QSignalBlocker(self.ui.tasks):
            for i in range(self.ui.tasks.count()):
                record = self.ui.tasks.item(i).data(Qt.UserRole)
                jobs = [r for r in states if r['draft_id'] == record['id']]
                counts = {state:sum(j['state']==state for j in jobs) for state in LABELS}
                success = counts['succeeded']; total = record['image_count']
                if counts['running']: status = '处理中'
                elif counts['queued']: status = '等待处理'
                elif counts['failed'] or counts['interrupted']: status = '有失败，请检查'
                elif counts['cancelled']: status = '已停止'
                elif success == total and total: status = '处理完成'
                elif success: status = '部分完成'
                else: status = '未处理'
                if jobs: status += f'（成功 {success}/{total}）'
                cell = self.ui.tasks.item(i,6); cell.setText(status); cell.setToolTip(status)

    def begin_queue(self, service, jobs, settings, skipped=0):
        self.queue_ids = [j['id'] for j in jobs]; self.skipped = skipped
        if not jobs:
            self.progress_bar.hide()
            self.progress.success(f'已有处理结果，跳过 {skipped} 张')
            self.refresh(); return
        self.engine.prepare(); self.stop_button.setEnabled(True); self.stop_button.setText('停止后续')
        self.future = self.pool.submit(service.run, jobs, settings, self.dirty.set)
        self.timer.start(); self.refresh(); self.update_progress()
        current = self.ui.selected_slot()
        submitted = next((j for j in jobs if current and j['slot_id'] == current['id']), None)
        if submitted: self.jobs.setCurrentIndex(self.jobs.findData(submitted['id']))

    def submit_checked(self):
        if self.engine_busy or self.ui.host.future is not None: return
        if not self.ui.flush_copy(): return
        ids = [r['id'] for r in self.ui.checked_tasks()]
        if not ids: return
        track = self.ui.host.current_track(); product = self.ui.products.currentData()
        service = self.service; settings = service.settings()
        def ready(result):
            self.begin_queue(service, result['jobs'], settings, result['skipped'])
        self.ui.host.busy(lambda: service.submit_checked(track, product, ids, settings), ready,
                          lambda exc: self.progress.setText('无法提交：'+str(exc)),
                          controls=self.ui.local_controls()+[self.start, self.ui.check_all, self.ui.uncheck_all])

    def sync_selection(self):
        """Only the selected image's history may drive preview or adoption."""
        selected = self.jobs.currentData(); slot = self.ui.selected_slot()
        with QSignalBlocker(self.jobs):
            self.jobs.clear()
            slots = {s['id']: i+1 for i,s in enumerate(self.ui.active_slots())}
            for job in self.records:
                if not slot or job['slot_id'] != slot['id']: continue
                self.jobs.addItem(f"图 {slots.get(job['slot_id'], '已移除')} · {LABELS[job['state']]} · {job['created'][11:19]}", job['id'])
            index = self.jobs.findData(selected)
            self.jobs.setCurrentIndex(index if index >= 0 else (0 if self.jobs.count() else -1))
        self.jobs.setPlaceholderText('当前图片暂无处理记录')
        self.show_status()
        clean = getattr(getattr(self.ui, 'content_flow', None), 'index', None) == 2
        self.retry.setEnabled(not self.engine_busy and bool(slot) and (not clean or bool(slot['adopted_version_id'])))

    def show_status(self):
        job = self.selected(); slot = self.ui.selected_slot()
        self.adopt_button.hide()
        if not slot:
            self.ui.large_preview.display(); self.message.setText('请选择图片。'); return
        if getattr(getattr(self.ui, 'content_flow', None), 'index', None) == 2 and not slot['adopted_version_id']:
            self.ui.large_preview.display(); self.ui.large_preview.setText('尚未采用 AI 成品\n请返回“图片制作”，选择成品并点击“采用选中成品”')
            self.message.setText('此图仍为参考图，不会用于去除暗水印。');self.retry.setEnabled(False);return
        current = next((r for r in self.records if r['slot_id'] == slot['id'] and r['output_version'] == slot['adopted_version_id'] and r['state'] == 'succeeded'), None)
        if current:
            try:
                original = self.service.library.paths([current['input_asset']])[0]
                self.ui.large_preview.set_comparison(original, slot['path'])
            except Exception:
                self.ui.large_preview.display(slot['path'])
        else:
            self.ui.large_preview.display(slot['path'])
        message = '当前用图 · '+('处理结果，按住看原图；不满意可调参重做。' if current else '尚未使用处理结果。')
        if job and job['state'] == 'succeeded' and job['output_version'] != slot['adopted_version_id']:
            compatible = slot['adopted_version_id'] == job['input_version'] and (job['input_version'] is not None or slot['source_asset_id'] == job['input_asset'])
            self.adopt_button.hide()
            message += ' 本次结果未应用，当前图片保留；请重新处理当前图。'
        elif job and job['state'] in ('failed', 'interrupted', 'cancelled'):
            message += ' 本次'+LABELS[job['state']]+'，当前用图保留。'
        self.message.setText(message); self.message.setToolTip(message)

    def use_ready(self):
        if not self.ui.detail or self.ui.host.future is not None: return
        d = dict(self.ui.detail['draft']); service = self.service
        def work():
            service.use_ready(d['track_id'], d['id'], d['revision'])
            return self.ui.service.detail(d['track_id'], d['id'])
        self.ui.host.busy(work, self.ui.update_media_record,
                          lambda exc: self.message.setText(str(exc)), controls=self.ui.local_controls())

    def settings_dialog(self, redo=False):
        if self.running or (redo and (self.engine_busy or not self.ui.selected_slot())): return
        value = self.service.settings()
        if redo and self.selected():
            import json
            previous = json.loads(self.selected()['parameters'])
            value.update({k:previous[k] for k in ('intensity','steps','seed') if k in previous})
        dialog = QDialog(self); dialog.setWindowTitle('处理当前图片 · 从制作原图开始' if redo else 'CtrlRegen 处理设置'); dialog.resize(650, 260)
        layout = QVBoxLayout(dialog); form = QFormLayout(); layout.addLayout(form)
        row = QHBoxLayout(); executable = QLineEdit(value['executable']); row.addWidget(executable)
        browse = QPushButton('选择程序'); row.addWidget(browse)
        def choose():
            path,_ = QFileDialog.getOpenFileName(dialog, '选择 ImageMarkCleaner.exe', executable.text(), '程序 (*.exe)')
            if path: executable.setText(path)
        browse.clicked.connect(choose)
        if not redo: form.addRow('处理程序', row)
        else: executable.hide(); browse.hide()
        intensity = QDoubleSpinBox(); intensity.setRange(.01,1); intensity.setSingleStep(.01); intensity.setValue(value['intensity'])
        steps = QSpinBox(); steps.setRange(1,200); steps.setValue(value['steps'])
        seed = QLineEdit('' if value['seed'] is None else str(value['seed'])); seed.setPlaceholderText('留空为随机')
        form.addRow('处理强度', intensity); form.addRow('步数', steps); form.addRow('随机种子', seed)
        hint = QLabel('强度越大，图片细节变化可能越明显。原图始终保留。'); hint.setWordWrap(True); layout.addWidget(hint)
        media_fields = None
        if not redo:
            dialog.resize(700,650)
            self.media.select_component(executable.text().strip())
            media_fields = self.media.settings_fields(layout)
            media_fields[3].clicked.connect(lambda:self.media.check_updates(manual=True,executable=executable.text().strip()))
            executable.editingFinished.connect(lambda:self.media.select_component(executable.text().strip()))
            dialog.finished.connect(lambda _:self.media.select_component(self.service.settings()['executable']))
        error = QLabel(); error.setWordWrap(True); layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel); layout.addWidget(buttons)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        if redo: buttons.button(QDialogButtonBox.Save).setText('开始处理')
        buttons.rejected.connect(dialog.reject)
        def save():
            try:
                from .image_processing import validate_settings
                settings = validate_settings({'executable': executable.text().strip(), 'intensity': intensity.value(),
                    'steps': steps.value(), 'seed': int(seed.text()) if seed.text().strip() else None})
                if not redo:
                    enabled,key,limit,_,save_github = media_fields
                    if not save_github(): return
                    self.media.checks.settings.save({'enabled':enabled.isChecked(),'api_key':key.text(),'timeout':limit.value()})
                    self.service.save_settings(settings)
                dialog.accept()
                if redo: self.submit(True, settings=settings)
            except Exception as exc: error.setText(str(exc))
        buttons.accepted.connect(save); dialog.exec()

    def submit(self, single, settings=None):
        if self.engine_busy or not self.ui.detail or self.ui.host.future is not None: return
        if not self.ui.flush_copy(): return
        slot = self.ui.selected_slot(); slots = [slot] if single and slot else ([] if single else self.ui.active_slots())
        if not slots: self.message.setText('请先选择需要处理的图片'); return
        if getattr(getattr(self.ui, 'content_flow', None), 'index', None) == 2 and any(not s['adopted_version_id'] for s in slots):
            self.message.setText('请先采用 AI 成品，不处理未替换的参考图。');return
        service = self.service; settings = settings or service.settings(); draft = dict(self.ui.detail['draft'])
        ids = [s['id'] for s in slots]
        def ready(jobs):
            self.begin_queue(service, jobs, settings)
        def failed(exc): self.message.setText(str(exc))
        clean_stage = getattr(getattr(self.ui, 'content_flow', None), 'index', None) == 2
        def work():
            if clean_stage:
                return service.submit_adopted(draft['track_id'], draft['id'], draft['revision'], ids, settings, reuse=False)['jobs']
            return service.submit(draft['track_id'], draft['id'], draft['revision'], ids, settings)
        self.ui.host.busy(work, ready, failed, controls=self.ui.local_controls())

    def poll(self):
        self.update_progress()
        if self.ui.host.future is not None: return
        done = self.future is not None and self.future.done()
        if done:
            future = self.future; self.future = None; self.timer.stop()
            try: future.result()
            except Exception as exc: self.message.setText('处理未完成：'+str(exc))
        if done or self.dirty.is_set():
            self.dirty.clear()
            if self.ui.detail:
                d = self.ui.detail['draft']; self.ui.update_media_record(self.ui.service.detail(d['track_id'], d['id']))
            self.refresh(); self.update_progress()

    def preview(self, after):
        job = self.selected()
        if not job:
            self.message.setText('当前图片暂无处理记录，请先处理当前图。'); return
        try:
            asset = job['input_asset']
            if after:
                found = self.service.library.query('SELECT asset_id FROM image_versions WHERE id=?', (job['output_version'],))
                if not found: raise ValueError('这张图还没有成功的处理结果')
                asset = found[0]['asset_id']
            self.ui.large_preview.display(self.service.library.paths([asset])[0])
            self.message.setText(('处理后' if after else '处理前')+' · '+job['message'])
        except Exception as exc: self.message.setText(str(exc))

    def adopt(self):
        job = self.selected()
        if not job or not self.ui.detail or self.ui.host.future is not None: return
        service = self.service; d = dict(self.ui.detail['draft'])
        def work():
            service.adopt(d['track_id'], d['id'], d['revision'], job['id'])
            return self.ui.service.detail(d['track_id'], d['id'])
        self.ui.host.busy(work, self.ui.update_media_record, lambda exc: self.message.setText(str(exc)), controls=self.ui.local_controls())

    def shutdown(self):
        self.media.shutdown()
        self.timer.stop(); self.pool.shutdown(wait=True); self.engine.close()

    def check_before(self):
        slot = self.ui.selected_slot()
        if not slot: return
        try:
            asset,version = self.service.original_input(slot)
            self.media.detect(asset=asset,version=version)
        except Exception as exc:
            self.media.status.setText(str(exc))

    def check_version(self):
        key = self.ui.versions.currentData()
        if not key: return
        found = self.media.checks.library.query('SELECT asset_id FROM image_versions WHERE id=?',(key,))
        if found: self.media.detect(asset=found[0]['asset_id'],version=key)
