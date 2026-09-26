"""Background browser preparation alongside the existing task workspace."""
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue, Empty
from threading import Event

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QDialog,
    QLineEdit, QComboBox, QFormLayout, QPushButton, QPlainTextEdit)

from .browser_fill import BrowserFill, BrowserSettings, FillError
from .integrations.bitbrowser import BitBrowser


class BrowserPanel(QWidget):
    def __init__(self, production):
        super().__init__(); self.production = production
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='browser-fill')
        self.future = None; self.stop = Event(); self.events = SimpleQueue(); self.callback = None
        row = QHBoxLayout(self); row.setContentsMargins(0,0,0,0)
        self.configure = QPushButton('发布账号'); self.configure.clicked.connect(self.settings); row.addWidget(self.configure)
        self.start = QPushButton('填写当前任务'); self.start.clicked.connect(self.fill); row.addWidget(self.start)
        self.cancel = QPushButton('停止填写'); self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.request_stop); row.addWidget(self.cancel)
        self.history_button = QPushButton('查看日志'); self.history_button.clicked.connect(self.history); row.addWidget(self.history_button)
        self.status = QLabel('单篇填写到提交前；不会发布'); self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText); row.addWidget(self.status,1)
        self.timer = QTimer(self); self.timer.setInterval(100); self.timer.timeout.connect(self.poll)

    @property
    def running(self): return self.future is not None

    @property
    def library(self): return self.production.host.service

    def adapter(self):
        from .integrations.xhs_page import XhsAdapter
        return XhsAdapter()

    def launch(self, work, callback):
        if self.running: return False
        self.stop.clear(); self.callback = callback
        self.configure.setEnabled(False); self.start.setEnabled(False); self.cancel.setEnabled(True)
        self.status.setText('正在连接浏览器…'); self.future = self.pool.submit(work); self.timer.start()
        return True

    def poll(self):
        try:
            while True: self.status.setText(self.events.get_nowait())
        except Empty: pass
        if self.future is None or not self.future.done(): return
        future = self.future; callback = self.callback; self.future = None; self.callback = None
        self.timer.stop(); self.configure.setEnabled(True); self.start.setEnabled(True); self.cancel.setEnabled(False)
        try: callback(future.result())
        except FillError as exc:
            self.status.setText(str(exc))
        except Exception:
            self.status.setText('连接或读取未完成，请检查比特浏览器本地 API、所选窗口及登录状态。')
        finally:
            self.production.copy.lock_for_fill(None)

    def request_stop(self):
        self.stop.set(); self.status.setText('正在停止；当前浏览器操作返回后停止，不继续下一步。')

    def settings(self):
        if self.running: return
        store = BrowserSettings(self.library.root); value = store.load()
        dialog = QDialog(self); dialog.setWindowTitle('单账号连接'); dialog.resize(580,300)
        layout = QVBoxLayout(dialog); form = QFormLayout(); layout.addLayout(form)
        base = QLineEdit(value['base_url']); profiles = QComboBox(); profiles.setMinimumWidth(220)
        form.addRow('本地 API',base); form.addRow('比特窗口',profiles)
        info = QLabel('读取环境后选择一个窗口，连接并核对实际账号。'); info.setWordWrap(True); info.setTextFormat(Qt.PlainText); layout.addWidget(info)
        buttons = QHBoxLayout(); layout.addLayout(buttons)
        load = QPushButton('读取环境'); connect = QPushButton('连接并读取账号'); save = QPushButton('确认此账号并保存')
        for b in (load,connect,save): buttons.addWidget(b)
        save.setEnabled(False); bound = {}
        def invalidate(*_): bound.clear(); save.setEnabled(False)
        base.textChanged.connect(invalidate); profiles.currentIndexChanged.connect(invalidate)
        def load_profiles():
            api = base.text().strip()
            def finish(items):
                if base.text().strip()!=api: return
                profiles.clear()
                for item in items: profiles.addItem(f"{item['seq']} 号窗口",item)
                for i in range(profiles.count()):
                    if profiles.itemData(i)['id']==value['profile_id']:profiles.setCurrentIndex(i);break
                info.setText('请选择目标窗口，再连接读取账号。')
            self.launch(lambda: BitBrowser(api).profiles(),finish)
        def inspect():
            selected=profiles.currentData()
            if not selected:info.setText('请先读取并选择环境。');return
            api=base.text().strip(); profile=dict(selected)
            def finish(account):
                if base.text().strip()!=api or profiles.currentData()!=profile:return
                bound.update(base_url=api,profile_id=profile['id'],sequence=profile['seq'],**account)
                info.setText(f"当前账号：{account['account_name']}\n账号标识：{account['account_id']}\n确认无误后保存。")
                save.setEnabled(True); self.status.setText('账号已读取，等待保存。')
            self.launch(lambda:self.adapter().account(api,profile['id']),finish)
        def commit():
            try:store.save(bound)
            except ValueError as exc:info.setText(str(exc));return
            self.status.setText(f"已绑定 {bound['sequence']} 号窗口 · {bound['account_name']}");dialog.accept()
        load.clicked.connect(load_profiles); connect.clicked.connect(inspect); save.clicked.connect(commit)
        # A callback must not access deleted controls after the user closes this dialog.
        dialog.finished.connect(lambda _: setattr(self,'callback',lambda result: None) if self.running else None)
        dialog.exec()

    def fill(self):
        p=self.production
        if self.running or p.host.future is not None or not p.detail or not p.flush_copy():return
        key=p.detail['draft']['id'];track=p.detail['draft']['track_id'];library=self.library
        account=BrowserSettings(library.root).load();service=BrowserFill(library)
        def work():
            try:attempt=service.prepare(track,key,account)
            except ValueError as exc:
                from .operation_log import OperationLog
                OperationLog(library.db).record('浏览器填写','未开始',str(exc),key,'错误').result()
                return str(exc)
            return service.run(attempt,self.adapter(),self.stop,self.events.put)
        p.copy.lock_for_fill(key)
        try:
            if not self.launch(work,lambda message:self.status.setText(message)):
                p.copy.lock_for_fill(None)
        except Exception:
            p.copy.lock_for_fill(None)
            raise

    def history(self):
        p=self.production
        if not p.detail:return
        log=p.host.operation_log
        p.host.tabs.setCurrentWidget(log)
        log.source.setCurrentText('浏览器填写')
        log.task.setText(p.detail['draft']['id']);log.changed()

    def shutdown(self):
        self.stop.set();self.pool.shutdown(wait=True);self.timer.stop()
