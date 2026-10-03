"""Background bridge for explicit plan connection and execution."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from queue import SimpleQueue, Empty
from threading import Event

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QPushButton, QMessageBox

from .publication_plans import PublicationPlans
from .publication_scheduler import PublicationScheduler


class PlanExecution(QObject):
    def __init__(self, page, row):
        super().__init__(page);self.page=page;self.future=None;self.scheduler=None
        self.accounts={};self.checked_context=None;self.events=SimpleQueue();self.mode=''
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='publication-plan')
        self.connect_button=QPushButton('连接参与窗口');row.addWidget(self.connect_button)
        self.pause_button=QPushButton('暂停计划');row.addWidget(self.pause_button)
        self.connect_button.clicked.connect(self.connect_windows);self.pause_button.clicked.connect(self.pause)
        page.start_button.setText('开始计划');page.start_button.setToolTip('按当前分配逐篇填写、核对并实际发布。')
        page.start_button.clicked.connect(self.start)
        self.timer=QTimer(self);self.timer.setInterval(250);self.timer.timeout.connect(self.poll)
        self.last_refresh=0

    @property
    def running(self):return self.future is not None

    def context(self):
        p=self.page
        return (*p.current_context(),p.plan['id'],p.plan['revision']) if p.plan else None

    def needed(self):return {i['sequence'] for i in self.page.items if i['state']=='queued'}

    def controls(self):
        p=self.page;available=bool(p.plan and p.plan['state'] in ('ready','paused') and not p.dirty and self.needed())
        valid=self.checked_context==self.context() and self.needed()<=set(self.accounts)
        self.connect_button.setEnabled(available and not self.running)
        p.start_button.setEnabled(available and valid and not self.running)
        p.start_button.setText('继续计划' if p.plan and p.plan['state']=='paused' else '开始计划')
        self.pause_button.setEnabled(self.running and self.mode=='execute' and self.scheduler is not None and not self.scheduler.wake.is_set())
        p.history.setEnabled(not self.running);p.refresh_button.setEnabled(not self.running)
        if self.running:p.cancel_button.setEnabled(self.mode=='execute' and self.scheduler is not None and not self.scheduler.end_requested)

    def reset(self):
        if not self.running:self.accounts={};self.checked_context=None

    def launch(self, mode, work):
        if self.running or self.page.host.future is not None or self.page.host.production.browser.running:
            self.page.status.setText('请等待当前操作结束。');return False
        self.mode=mode;self.future=self.pool.submit(work);self.timer.start();self.page.actions();return True

    def connect_windows(self):
        p=self.page
        if self.running or not p.plan or p.dirty or p.plan['state'] not in ('ready','paused'):return
        context=self.context();sequences=sorted(self.needed());simulation=bool(p.plan['simulation'])
        if simulation and not getattr(p.host.runtime,'publication_simulation',False):
            p.status.setText('模拟计划只允许在隔离验收入口执行。');return
        self.reset()
        def work():
            accounts={};messages=[]
            for seq in sequences:
                try:
                    if simulation:
                        from .local_fill import LocalPlanAdapter
                        account=LocalPlanAdapter(Event(),seq).expected_account
                    else:
                        from .integrations.track_browser import TrackBrowserAdapter
                        account=TrackBrowserAdapter(seq).bind()
                    accounts[seq]=account;messages.append(f'{seq} 号：已核对环境 {account["profile_id"]}')
                except Exception:messages.append(f'{seq} 号：连接失败，请检查比特窗口及绑定后重试。')
                self.events.put('\n'.join(messages))
            return context,accounts
        self.launch('connect',work)

    def start(self):
        p=self.page
        if self.running or not p.plan or p.dirty or self.context()!=self.checked_context or not self.needed()<=set(self.accounts):return
        if p.plan['state'] not in ('ready','paused'):return
        simulated=bool(p.plan['simulation'])
        if simulated and not getattr(p.host.runtime,'publication_simulation',False):return
        if QMessageBox.question(p,'开始发布计划',f"将按计划{'模拟' if simulated else '实际'}发布 {sum(i['state']=='queued' for i in p.items)} 篇，使用 {len(self.needed())} 个窗口。暂停或结束会等待当前篇完成。继续？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        lib=p.host.service;plan=deepcopy(p.plan);track=p.host.current_track()
        from .input_timing import load, sample
        try:input_range=load(lib)
        except ValueError as exc:p.status.setText(str(exc));return
        scenario=p.scenario.currentData() if simulated else None
        def factory(attempt):
            if simulated:
                from .local_fill import LocalPlanAdapter
                return LocalPlanAdapter(Event(),attempt['snapshot']['account']['sequence'],scenario)
            from .integrations.plan_publisher import PlanPublisher
            def persisted():
                records=lib.query('SELECT state FROM publication_records WHERE id=?',(attempt['id'],))
                return bool(records and records[0]['state']=='succeeded')
            def log(message):
                from .operation_log import OperationLog
                OperationLog(lib.db).record('发布计划','页面清理',message,attempt['snapshot']['draft_id'])
            adapter=PlanPublisher(attempt['snapshot']['account'],persisted,log)
            adapter.input_cpm=sample(input_range)
            return adapter
        scheduler=PublicationScheduler(lib,track,plan['id'],self.accounts,factory,progress=self.events.put)
        self.scheduler=scheduler
        def work():scheduler.start(plan['revision']);scheduler.run()
        if not self.launch('execute',work):self.scheduler=None

    def pause(self):
        if self.scheduler and self.running:
            self.scheduler.request_pause();self.page.status.setText('正在暂停：等待当前篇完成，不再领取下一篇。');self.controls()

    def end(self):
        if self.scheduler and self.running:
            self.scheduler.request_end();self.page.status.setText('正在结束：等待当前篇完成后取消剩余项。');self.controls()

    def poll(self):
        p=self.page
        try:
            while True:p.status.setText(self.events.get_nowait())
        except Empty:pass
        if not self.running:return
        self.last_refresh+=1
        if self.mode=='execute' and self.last_refresh%4==0:
            try:
                p.plan=PublicationPlans(p.host.service).get(p.host.current_track(),p.plan['id'])
                p.items=deepcopy(p.plan['items']);p.render_items();p.actions()
            except Exception:p.status.setText('执行状态读取失败，请暂停并查看日志。');self.pause()
        if not self.future.done():return
        future=self.future;self.future=None;self.timer.stop()
        final_message=None
        try:
            result=future.result()
            if self.mode=='connect':
                context,accounts=result
                if context==self.context():self.checked_context=context;self.accounts=accounts
            else:final_message='本批已停止执行，结果已保存。\n'+p.status.text()
        except Exception as exc:final_message='计划未继续：'+str(exc)
        if self.mode=='execute':
            self.reset();p.refresh(selected=p.plan['id'],status_message=final_message)
        if final_message:p.status.setText(final_message)
        self.scheduler=None;p.actions()

    def shutdown(self):
        if self.scheduler:self.scheduler.request_pause()
        self.pool.shutdown(wait=True);self.timer.stop()
