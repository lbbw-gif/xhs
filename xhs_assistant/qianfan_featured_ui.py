"""Desktop entry and results for the featured-note task."""
from collections import Counter
from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import qianfan_edge, qianfan_featured_edge as bridge
from .qianfan_featured import FeaturedLedger

LABELS = {
    'added': '补选成功', 'empty': '无候选', 'selected': '已全选',
    'pending': '待复核', 'review': '待复核', 'partial': '部分处理',
}


class FeaturedNotesWidget(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.ledger = FeaturedLedger(host.service)
        self.job = None
        self.stop_deadline = None
        self.displayed = None
        self.timer = QTimer(self, interval=700)
        self.timer.timeout.connect(self.poll)

        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.start_btn = QPushButton('检查并补选')
        self.start_btn.clicked.connect(self.start)
        bar.addWidget(self.start_btn)
        self.stop_btn = QPushButton('停止')
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setEnabled(False)
        bar.addWidget(self.stop_btn)
        bar.addStretch()
        layout.addLayout(bar)
        self.status = QLabel('软件会在 Edge 打开独立工作页，逐件补选商品笔记和普通笔记并核实结果。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['商品', '原有精选', '本轮新增', '状态', '原因'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 260)
        self.table.itemDoubleClicked.connect(self.show_details)
        layout.addWidget(self.table, 1)

    @property
    def running(self):
        return self.job is not None

    def refresh(self):
        if self.running:
            self.poll()
            return
        root = qianfan_edge.mailbox()
        for row in self.ledger.unfinished():
            run_id = row['id']
            job = bridge.current(root)
            self._import(run_id)
            if self.ledger.run(run_id)['state'] != 'running':
                bridge.release(root, run_id)
                continue
            if job and job['id'] == run_id and bridge.active(root, job):
                self.job = job
                if bridge.path(root, run_id, 'stop').exists():
                    self.stop_deadline = monotonic() + 20
                self._sync_controls()
                self.timer.start()
            else:
                self.ledger.record(run_id, 'finish', {
                    'status': 'stopped', 'reason': '上次中断。待复核商品将在下次先核对线上状态。',
                })
                bridge.release(root, run_id)
        self.render(self.job['id'] if self.job else self.ledger.latest())

    def start(self):
        if self.running:
            return
        call = None
        try:
            self.refresh()
            if self.running:
                return
            call = self.ledger.start()
            self.job = bridge.enqueue(call, self.host.qianfan.settings())
        except (OSError, ValueError, RuntimeError) as error:
            if call:
                self.ledger.record(call['id'], 'finish', {'status': 'failed', 'reason': str(error)})
            self.status.setText(str(error))
            return
        self._sync_controls()
        self.status.setText('已发送任务，正在打开 Edge 工作页…')
        self.render(self.job['id'])
        self.timer.start()

    def _sync_controls(self):
        self.start_btn.setEnabled(not self.running)
        self.stop_btn.setEnabled(self.running and self.stop_deadline is None)

    def stop(self):
        if self.job:
            bridge.stop(qianfan_edge.mailbox(), self.job['id'])
            if self.stop_deadline is None:
                self.stop_deadline = monotonic() + 20
            self.stop_btn.setEnabled(False)
            self.status.setText('正在停止，已提交商品会先核对结果…')

    def _import(self, run_id):
        changed = False
        for phase, event, path in bridge.events(qianfan_edge.mailbox(), run_id):
            self.ledger.record(run_id, phase, event)
            path.unlink(missing_ok=True)
            changed = True
        return changed

    def poll(self):
        if not self.job:
            return
        run_id = self.job['id']
        root = qianfan_edge.mailbox()
        # Check terminal state before consuming finish.json, which is also the mailbox's terminal marker.
        was_active = bridge.active(root, self.job)
        changed = self._import(run_id)
        run = self.ledger.run(run_id)
        stop_elapsed = self.stop_deadline is not None and monotonic() >= self.stop_deadline
        if run['state'] == 'running' and (not was_active or stop_elapsed):
            self.ledger.record(run_id, 'finish', {
                'status': 'stopped' if self.stop_deadline is not None else 'failed',
                'reason': '已结束等待 Edge，保留已核对结果和待复核商品。',
            })
            run = self.ledger.run(run_id)
        if run['state'] != 'running':
            self.job = None
            self.stop_deadline = None
            self.timer.stop()
            bridge.release(root, run_id)
            self._sync_controls()
            self.status.setText(run['message'] or '本轮已结束。')
            self.render(run_id)
        else:
            if self.stop_btn.isEnabled():
                progress = bridge.read(bridge.path(root, run_id, 'progress.json')) or {}
                if progress.get('message'):
                    self.status.setText(progress['message'])
            if changed:
                self.render(run_id)

    def render(self, run_id):
        self.displayed = run_id
        rows = self.ledger.products(run_id) if run_id else []
        counts = Counter(row['status'] for row in rows)
        checked = len(rows) - counts['pending']
        successful = counts['added']
        added = sum(row['added_count'] for row in rows)
        self.summary.setText(
            f'检查 {checked} 件商品，{successful} 件补选成功，新增 {added} 篇，'
            f'{counts["empty"]} 件无候选，{counts["selected"]} 件已全选，'
            f'{counts["pending"] + counts["review"]} 件待复核，{counts["partial"]} 件部分处理。'
            if run_id else '尚无检查记录。'
        )
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            values = (
                row['title'] or row['product_id'], row['before_count'], row['added_count'],
                LABELS.get(row['status'], row['status']), row['reason'],
            )
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.table.setItem(index, col, item)

    def show_details(self, item):
        if not self.displayed:
            return
        row = self.ledger.products(self.displayed)[item.row()]
        QMessageBox.information(self, row['title'] or '商品精选笔记',
            f'商品 ID  {row["product_id"]}\n原有精选 {row["before_count"]} 篇'
            f'\n本轮新增 {row["added_count"]} 篇\n{LABELS.get(row["status"], row["status"])}'
            + ('\n' + row['reason'] if row['reason'] else ''))

    def reset_for_library(self):
        self.ledger = FeaturedLedger(self.host.service)
        self.status.setText('软件会在 Edge 打开独立工作页，逐件补选商品笔记和普通笔记并核实结果。')
        self.refresh()

    def shutdown(self):
        self.timer.stop()
        if self.job:
            self.stop()
            self._import(self.job['id'])
