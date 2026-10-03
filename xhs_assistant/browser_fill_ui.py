"""Background browser preparation alongside the existing task workspace."""
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue, Empty
from threading import Event

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel,
    QPushButton)

from .browser_fill import BrowserFill, BrowserSettings, FillError
from .development_safety import BLOCKED_REASON


class BrowserPanel(QWidget):
    def __init__(self, production):
        super().__init__(); self.production = production
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='browser-fill')
        self.future = None; self.stop = Event(); self.events = SimpleQueue(); self.callback = None
        box = QVBoxLayout(self); box.setContentsMargins(0,0,0,0); box.setSpacing(12)
        self.bound_account = None
        self.binding_context = None
        self.binding_epoch = 0
        # Explicit injection for offline tests only; no simulation controls in the GUI.
        self.local_scenario = None
        row = QHBoxLayout();row.setSpacing(12);box.addLayout(row)
        self.active_key = None; self.last_key = None; self.last_preview = ''; self.current_adapter = None
        self.active_publishing = False
        self.configure = QPushButton('窗口连接'); self.configure.clicked.connect(self.settings); row.addWidget(self.configure)
        self.start = QPushButton('发布当前笔记'); self.start.clicked.connect(self.publish); row.addWidget(self.start)
        self.resume = QPushButton('继续未提交笔记'); self.resume.clicked.connect(lambda: self.publish(resume=True)); row.addWidget(self.resume)
        self.resume.setToolTip('仅续接同窗口、同成稿在话题阶段停止的页面；核对后补齐并发布。')
        self.cancel = QPushButton('停止后续操作'); self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.request_stop); row.addWidget(self.cancel)
        self.history_button = QPushButton('查看日志'); self.history_button.clicked.connect(self.history); row.addWidget(self.history_button)
        self.status = QLabel(BLOCKED_REASON); self.status.setWordWrap(True)
        self.start.setToolTip('发布当前一篇：填写、核对、点击发布并记录结果。')
        self.start.setEnabled(False)
        self.status.setText('请先选择任务，并到窗口连接页连接赛道绑定窗口。')
        self.status.setTextFormat(Qt.PlainText); row.addStretch(); box.addWidget(self.status)
        self.timer = QTimer(self); self.timer.setInterval(100); self.timer.timeout.connect(self.poll)

    @property
    def running(self): return self.future is not None

    @property
    def library(self): return self.production.host.service

    def adapter(self):
        return self.current_adapter

    def launch(self, work, callback):
        if self.running: return False
        plan=getattr(self.production.host,'plan_workspace',None)
        if plan and plan.runner.running:
            self.status.setText('发布计划正在连接或执行，请先暂停计划。');return False
        self.stop.clear(); self.callback = callback
        self.configure.setEnabled(False); self.start.setEnabled(False); self.cancel.setEnabled(True)
        self.status.setText(self.window_label+' · 准备检查' if self.real_mode else '本地模拟 · 准备检查'); self.future = self.pool.submit(work); self.timer.start(); self.notify_workspace()
        return True

    def poll(self):
        try:
            while True: self.status.setText(self.events.get_nowait())
        except Empty: pass
        self.notify_workspace()
        if self.future is None or not self.future.done(): return
        future = self.future; callback = self.callback; self.future = None; self.callback = None
        self.timer.stop(); self.configure.setEnabled(True); self.cancel.setEnabled(False)
        self.start.setEnabled(not self.real_mode or bool(self.bound_account))
        try: callback(future.result())
        except FillError as exc:
            self.status.setText(str(exc))
        except Exception:
            self.status.setText('操作未完成，请查看记录并检查连接或任务素材；未自动重试。')
        finally:
            self.production.copy.lock_for_fill(None)
            publishing=self.active_publishing
            if publishing:
                self.active_publishing=False
            elif hasattr(self.current_adapter, 'preview'):
                self.last_preview = self.current_adapter.preview()
            elif self.active_key:
                self.last_preview = '【'+self.window_label+' · 未发布】\n' + self.status.text() + '\n请在浏览器核对已填写内容；详细过程见填写记录。'
            self.active_key = None
            self.notify_workspace()
            if publishing:
                p=self.production
                if hasattr(p.host,'publication_history'):p.host.publication_history.refresh()
                if p.host.future is None:
                    p.refresh_review_states()

    def request_stop(self):
        self.stop.set(); self.cancel.setEnabled(False)
        self.status.setText('正在停止后续操作；若已点击发布，将继续核实结果，不会重复提交。' if self.active_publishing else '正在停止填写，不继续下一步。')
        self.notify_workspace()

    @property
    def real_mode(self): return self.local_scenario is None

    def settings(self):
        self.production.host.navigate('窗口连接')

    @property
    def window_label(self):
        account=self.bound_account
        return f'{account["sequence"]} 号窗口' if account else '所选窗口'

    def selection_changed(self, *_):
        self.binding_epoch += 1
        if self.running:self.stop.set()
        self.bound_account=None
        self.start.setEnabled(False)
        self.status.setText('窗口选择已变化，请连接所选窗口后再发布。')
        self.notify_workspace()

    def sync_binding(self):
        host=self.production.host
        if not hasattr(host,'browser_choice'):return
        track=host.current_track()
        sequences=self.library.track_browser_sequences(track) if track else []
        context=(str(self.library.root),track,tuple(sequences))
        if context != self.binding_context:
            self.binding_epoch += 1
            if self.running:self.stop.set()
            self.binding_context=context
            self.bound_account=None
            choice=host.browser_choice
            choice.blockSignals(True);choice.clear()
            if len(sequences)!=1:choice.addItem('请选择本次发布窗口' if sequences else '请先在管理赛道绑定窗口',None)
            for sequence in sequences:choice.addItem(f'{sequence} 号窗口',sequence)
            choice.blockSignals(False)
            self.status.setText('赛道绑定已更新，请连接所选窗口。' if sequences else '请先在管理赛道绑定浏览器窗口。')
        if self.bound_account and (self.bound_account.get('sequence') not in sequences or self.bound_account.get('sequence') != host.browser_choice.currentData()):
            self.bound_account=None
        self.start.setText('发布当前笔记到'+self.window_label if self.bound_account else '发布当前笔记')

    def connect_selected(self):
        if getattr(self.production.host.runtime,'publication_simulation',False):
            self.status.setText('隔离计划验收入口禁用真实窗口连接。'); return
        if self.running: return
        from .integrations.track_browser import TrackBrowserAdapter
        self.sync_binding()
        host=self.production.host
        sequence=host.browser_choice.currentData()
        if sequence is None:
            self.status.setText('请先在管理赛道绑定窗口，再选择本次窗口。');return
        context=(self.binding_context,self.binding_epoch)
        self.local_scenario = None
        self.bound_account = None
        def finish(account):
            self.sync_binding()
            if context != (self.binding_context,self.binding_epoch) or sequence != host.browser_choice.currentData():
                self.status.setText('赛道或窗口已变化，请重新连接。');return
            if self.stop.is_set():
                self.status.setText('已停止窗口连接，本次未绑定。');return
            self.bound_account = account
            self.status.setText(f'已连接 {sequence} 号窗口')
        self.launch(lambda:TrackBrowserAdapter(sequence).bind(), finish)

    def notify_workspace(self):
        host = self.production.host
        if hasattr(host, 'publish_workspace'): host.publish_workspace.refresh()
        if hasattr(host, 'update_browser_footer'): host.update_browser_footer()
        if hasattr(host, 'refresh_account_panel'): host.refresh_account_panel()

    def publish(self, checked=False, *, resume=False):
        if self.running:return
        from .workbench_publication import WorkbenchPublication
        from .integrations.workbench_publisher import WorkbenchPublisher
        from .local_fill import LocalPublicationAdapter,SIMULATED_ACCOUNT
        self.sync_binding();p=self.production
        if self.real_mode and not self.bound_account:
            self.status.setText('请先到窗口连接页连接赛道所选窗口。');return
        if p.host.future is not None or not p.detail:
            self.status.setText('请先选择当前笔记，等待资料加载完成。');return
        if p.detail['draft']['track_id']!=p.host.current_track():
            self.status.setText('任务与当前赛道不一致，请重新选择。');return
        if not p.flush_copy():return
        key=p.detail['draft']['id'];track=p.detail['draft']['track_id'];library=self.library
        account=dict(self.bound_account) if self.real_mode else dict(SIMULATED_ACCOUNT)
        adapter=WorkbenchPublisher(account) if self.real_mode else LocalPublicationAdapter(self.stop,self.local_scenario)
        from .input_timing import load, sample
        try:adapter.input_cpm=sample(load(library))
        except ValueError as exc:self.status.setText(str(exc));return
        self.current_adapter=adapter;service=WorkbenchPublication(library)
        self.active_key=self.last_key=key;self.last_preview='';self.active_publishing=True
        def work():
            from .publication_history import PublicationHistory
            from .operation_log import OperationLog
            try:
                attempt=service.prepare_resume(track,key,account) if resume else service.prepare(track,key,account)
                message=service.run(attempt,adapter,self.stop,self.events.put)
                record=next((r for r in PublicationHistory(library).list(track,state='',include_simulated=True)
                             if r['record_id']==attempt['id']),None)
                return message,record
            except ValueError as exc:
                OperationLog(library.db).record('发布','未开始',str(exc),key,'错误').result()
                return str(exc),None
        def finish(result):
            message,record=result;self.status.setText(message)
            self.last_preview=message
            if record:
                self.last_preview+=('\n\n标题：'+record['title']+'\n笔记 ID：'+(record['note_id'] or '未取得')+
                    '\n商品 ID：'+record['product_id']+'\n账号：'+record['account_name']+'\n窗口：'+record['window'])
        p.copy.lock_for_fill(key)
        try:
            if not self.launch(work,finish):
                self.active_publishing=False;p.copy.lock_for_fill(None)
        except Exception:
            self.active_publishing=False;p.copy.lock_for_fill(None);raise

    def fill(self):
        if self.running: return
        from .local_fill import LocalFillAdapter, SIMULATED_ACCOUNT
        from .integrations.track_browser import TrackBrowserAdapter
        self.sync_binding()
        if self.real_mode and not self.bound_account:
            self.status.setText('请先到窗口连接页连接赛道所选窗口。');return
        self.current_adapter = TrackBrowserAdapter(self.bound_account['sequence']) if self.real_mode else LocalFillAdapter(self.stop, self.local_scenario)
        from .integrations.xhs_page import XhsAdapter
        if type(self.adapter()) is XhsAdapter:
            self.status.setText(BLOCKED_REASON)
            return
        p=self.production
        if p.host.future is not None or not p.detail:
            self.status.setText('请先在任务编排选择任务，等待资料加载完成。'); return
        if self.real_mode and p.detail['draft']['track_id'] != p.host.current_track():
            self.status.setText('任务与当前赛道不一致，请重新选择任务。');return
        if not p.flush_copy(): return
        key=p.detail['draft']['id'];track=p.detail['draft']['track_id'];library=self.library
        adapter = self.adapter()
        from .input_timing import load, sample
        try:adapter.input_cpm=sample(load(library))
        except ValueError as exc:self.status.setText(str(exc));return
        account = (dict(self.bound_account) if self.real_mode else
                   (dict(SIMULATED_ACCOUNT) if isinstance(adapter, LocalFillAdapter) else BrowserSettings(library.root).load()))
        service=BrowserFill(library)
        self.active_key = key; self.last_key = key; self.last_preview = ''
        def work():
            try:attempt=service.prepare(track,key,account)
            except ValueError as exc:
                from .operation_log import OperationLog
                OperationLog(library.db).record('浏览器填写','未开始',(f'【{account["sequence"]} 号窗口】' if self.real_mode else '【本地模拟】')+str(exc),key,'错误').result()
                return str(exc)
            return service.run(attempt,adapter,self.stop,self.events.put)
        p.copy.lock_for_fill(key)
        try:
            if not self.launch(work,lambda message:self.status.setText(message)):
                p.copy.lock_for_fill(None)
        except Exception:
            p.copy.lock_for_fill(None)
            raise

    def history(self):
        p=self.production
        key = self.active_key or self.last_key or (p.detail['draft']['id'] if p.detail else None)
        if not key:return
        log=p.host.operation_log
        p.host.navigate('执行日志')
        log.source.setCurrentText('全部操作')
        log.task.setText(key);log.changed()

    def shutdown(self):
        self.stop.set();self.pool.shutdown(wait=True);self.timer.stop()
