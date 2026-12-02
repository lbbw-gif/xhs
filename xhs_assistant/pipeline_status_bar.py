"""Compact production status and non-modal queue controls."""
from collections import Counter

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFrame, QHeaderView, QHBoxLayout,
    QLabel, QPushButton, QStyle, QStyleOptionButton, QStylePainter, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget)

from .codex_queue import DISMISSIBLE as AI_DISMISSIBLE, PENDING as AI_PENDING
from .local_pipeline_queue import DISMISSIBLE as LOCAL_DISMISSIBLE, RUNNING as LOCAL_RUNNING
from .task_table import CAPSULES


STATES = {
    'queued': ('排队中', 'slate'), 'waiting': ('待继续', 'slate'), 'running': ('AI 生成中', 'teal'),
    'cleaning': ('去水印中', 'blue'), 'live_generating': ('Live 生成中', 'blue'), 'confirming': ('成稿确认', 'blue'),
    'succeeded': ('已完成', 'green'), 'failed': ('失败', 'danger'), 'needs_location': ('待选地址', 'danger'),
    'stale': ('图文已变化', 'slate'), 'skipped': ('已跳过', 'slate'), 'cancelled': ('已取消', 'slate'),
}
MODES = dict(bundle='图文连跑', redo='重做·插队', rewrite='重写·插队', copy='批量文案', image='批量生图')
PHASES = dict(cleaning='去暗水印', live_generating='本地 Live', confirming='成稿确认')


def completed(items):
    return sum(item['state'] == 'succeeded' for item in items)


def queue_counts(ai, local):
    return f'AI 队列 {completed(ai.items)}/{len(ai.items)} · 本地处理 {completed(local.items)}/{len(local.items)}'


def make_button(text, callback, layout, button_type=QPushButton):
    button = button_type(text)
    button.clicked.connect(callback)
    layout.addWidget(button)
    return button


class QueueChip(QPushButton):
    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(min(62, size.width()))
        return size

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        content = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self)
        option.text = self.fontMetrics().elidedText(option.text, Qt.ElideRight, content.width())
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, option)


class PipelineStatusBar(QFrame):
    def __init__(self, flow, parent=None):
        super().__init__(parent)
        self.flow = flow
        self.setObjectName('pipelineStatusBar')
        self.setFixedHeight(42)
        self.setStyleSheet(STATUS_QSS)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 0, 6, 0)
        outer.setSpacing(6)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        outer.addLayout(chips)
        self.ai_chip = make_button('', lambda: self.show_details(0), chips, QueueChip)
        line = QFrame()
        line.setFrameShape(QFrame.VLine)
        line.setFixedSize(1, 16)
        line.setStyleSheet('background: #DCE5DF; border: 0;')
        chips.addWidget(line)
        self.local_chip = make_button('', lambda: self.show_details(1), chips, QueueChip)
        self.alert_chip = make_button('', self.show_alert, chips, QueueChip)
        for chip in (self.ai_chip, self.local_chip, self.alert_chip):
            chip.setObjectName('queueChip')
        outer.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(6)
        outer.addLayout(actions)
        self.retry_failed_btn = make_button('', lambda: self.retry_failed(), actions)
        self.retry_failed_btn.setObjectName('queueActionDanger')
        self.toggle_pause_btn = make_button('暂停', self.toggle_pause, actions)
        self.details_btn = make_button('队列详情', self.show_details, actions)
        self.toggle_pause_btn.setObjectName('queueAction')
        self.details_btn.setObjectName('queueAction')
        self.linger = QTimer(self, singleShot=True, interval=3500)
        self.linger.timeout.connect(self.refresh)
        self.was_active = False
        self.dialog = QueueDetailsDialog(self)
        self.refresh()

    @property
    def ai(self):
        return self.flow.panel.bulk

    @property
    def local(self):
        return self.flow.local_queue

    def report(self, work):
        try:
            work()
        except (ValueError, OSError) as exc:
            self.flow.message.setText(str(exc))
            self.dialog.feedback.setText(str(exc))

    def retry_failed(self, queue=None, item_ids=None):
        queues = (self.ai, self.local) if queue is None else (queue,)
        skipped = []
        count = 0
        for target in queues:
            try:
                count += target.retry_failed(item_ids, skipped=skipped)
            except (ValueError, OSError) as exc:
                skipped.append(str(exc))
        message = f'已重新入队 {count} 项'
        if skipped:
            reasons = Counter(skipped)
            summary = '，'.join(f'{reason}（{number} 项）' for reason, number in list(reasons.items())[:3])
            if len(reasons) > 3:
                summary += '，其余原因见队列详情'
            message += '。跳过 ' + summary
        self.flow.message.setText(message)
        self.dialog.feedback.setText(message)

    def pausable_queues(self):
        return [queue for queue in (self.ai, self.local) if queue.running or any(
            item['state'] in ('queued', 'waiting') for item in queue.items)]

    def toggle_pause(self):
        work = self.pausable_queues()
        resume = all(queue.paused for queue in work)
        for queue in work:
            self.report(queue.resume if resume else queue.pause)

    def show_alert(self):
        self.show_details(0 if any(item['state'] in AI_DISMISSIBLE for item in self.ai.items) else 1)

    def show_details(self, tab=None):
        if type(tab) is int:
            self.dialog.tabs.setCurrentIndex(tab)
        self.dialog.feedback.clear()
        self.dialog.refresh()
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog

    def set_chip(self, button, caption, tone):
        button.setText(caption)
        button.setToolTip(caption)
        if button.property('tone') != tone:
            button.setProperty('tone', tone)
            button.style().unpolish(button)
            button.style().polish(button)

    def refresh(self):
        ai, local = self.ai, self.local
        ai_state = [item for item in ai.items if item['state'] in AI_PENDING]
        local_state = next((item['state'] for item in local.items if item['state'] in LOCAL_RUNNING), '')
        ai_caption = f'● AI 队列 {completed(ai.items)}/{len(ai.items)}'
        prio = sum(item['priority'] == 0 for item in ai_state)
        if prio:
            ai_caption += f' · 插队 {prio}'
        if ai_state and ai.paused:
            ai_caption += ' · 已暂停'
        self.set_chip(self.ai_chip, ai_caption, 'teal' if ai.running else 'slate' if ai_state else 'idle')
        local_caption = f'● 本地处理 {completed(local.items)}/{len(local.items)}'
        if local_state:
            local_caption += ' · ' + STATES[local_state][0]
        elif local.pending and local.paused:
            local_caption += ' · 已暂停'
        self.set_chip(self.local_chip, local_caption, 'blue' if local_state else 'slate' if local.pending else 'idle')
        failed = sum(item['state'] == 'failed' for item in (*ai.items, *local.items))
        addresses = sum(item['state'] == 'needs_location' for item in local.items)
        stale = sum(item['state'] == 'stale' for item in (*ai.items, *local.items))
        alert = ' · '.join(f'{label} {count}' for label, count in
                           (('失败', failed), ('待选地址', addresses), ('待重新审核', stale)) if count)
        self.set_chip(self.alert_chip, alert, 'danger')
        self.alert_chip.setVisible(bool(alert))
        retryable = sum(queue.can_retry(item) for queue in (ai, local) for item in queue.items)
        self.retry_failed_btn.setText(f'重试失败 ({retryable})')
        self.retry_failed_btn.setVisible(bool(retryable))
        if failed:
            scope = f'失败共 {failed} 项，可直接重试 {retryable} 项。'
            if failed > retryable:
                scope += f'其余 {failed - retryable} 项需打开笔记处理，也可在队列详情移除。'
            self.alert_chip.setToolTip(f'{alert}\n{scope}')
            self.retry_failed_btn.setToolTip(scope)
        else:
            self.retry_failed_btn.setToolTip('')
        work = self.pausable_queues()
        self.toggle_pause_btn.setVisible(bool(work))
        self.toggle_pause_btn.setText('继续' if work and all(queue.paused for queue in work) else '暂停')
        active = bool(work or alert)
        if active:
            self.linger.stop()
        elif self.was_active:
            self.linger.start()
        self.was_active = active
        self.setVisible(active or self.linger.isActive())
        if self.dialog.isVisible():
            self.dialog.refresh()


class QueueDetailsDialog(QDialog):
    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        self.setWindowTitle('双队列详情')
        self.setMinimumWidth(760)
        self.resize(880, 460)
        self.setModal(False)
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        self.tables, self.actions = [], []
        for local in (False, True):
            tab = QWidget()
            layout = QVBoxLayout(tab)
            table = QTableWidget(0, 6)
            self.tables.append(table)
            layout.addWidget(table)
            table.setHorizontalHeaderLabels(['笔记标题', '当前阶段' if local else '类型',
                                             '地址' if local else '进度', '状态', '说明', '操作'])
            table.setShowGrid(False)
            table.setAlternatingRowColors(True)
            table.setStyleSheet('''
                QTableWidget { background: #FFFFFF; alternate-background-color: #FAFBFB; }
                QHeaderView::section { background: #FFFFFF; border: 0; border-bottom: 1px solid #DCE5DF; padding: 5px; }
                QWidget#queueCell, QWidget#queueActions { background: transparent; }
                QWidget#queueActions QPushButton { font-size: 12px; padding: 4px 6px; }
            ''')
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            table.setWordWrap(True)
            table.setTextElideMode(Qt.ElideNone)
            table.verticalHeader().hide()
            table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
            table.verticalHeader().setDefaultSectionSize(42)
            table.verticalHeader().setMinimumSectionSize(42)
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.Interactive)
            table.setColumnWidth(0, 160)
            for column, width in ((1, 86), (2, 80), (3, 84), (5, 180)):
                header.setSectionResizeMode(column, QHeaderView.Fixed)
                table.setColumnWidth(column, width)
            header.setSectionResizeMode(4, QHeaderView.Stretch)
            row_resize = QTimer(table, singleShot=True)
            row_resize.timeout.connect(table.resizeRowsToContents)
            header.sectionResized.connect(lambda *_args, timer=row_resize: timer.start(0))
            table.cellClicked.connect(lambda row, col, t=table: self.open_note(t, row, col))
            row = QHBoxLayout()
            layout.addLayout(row)
            pause = make_button('', lambda checked=False, value=local: self.toggle(value), row)
            retry = make_button('重试可续跑项', lambda checked=False, value=local: self.bar.retry_failed(
                self.queue(value)), row)
            clear = make_button('清理已完成' if local else '清理已完成/已取消',
                                lambda checked=False, value=local: self.queue(value).clear_completed(), row)
            row.addStretch()
            make_button('关闭', self.close, row)
            self.actions.append((pause, retry, clear))
            self.tabs.addTab(tab, '本地后处理' if local else 'AI 队列')
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        outer.addWidget(self.feedback)

    def queue(self, local):
        return self.bar.local if local else self.bar.ai

    def toggle(self, local):
        queue = self.queue(local)
        self.bar.report(queue.resume if queue.paused else queue.pause)

    def open_note(self, table, row, column):
        if column == 0:
            track, draft = table.item(row, 0).data(Qt.UserRole)
            self.bar.flow.select_pipeline_note(track, draft)

    def open_recovery_note(self, item):
        self.close()
        self.bar.flow.select_pipeline_note(item['blocker_track'], item['blocker_draft'])

    def refresh(self):
        for local, table in enumerate(self.tables):
            queue = self.queue(local)
            title = '本地后处理' if local else 'AI 队列'
            self.tabs.setTabText(local, f'{title}（完成 {completed(queue.items)} / 总 {len(queue.items)}）')
            pause, retry, clear = self.actions[local]
            pause.setText(('继续' if queue.paused else '暂停') + ('本地队列' if local else 'AI 队列'))
            states = {item['state'] for item in queue.items}
            pause.setEnabled(bool(states & (LOCAL_RUNNING | {'queued', 'waiting'} if local else AI_PENDING)))
            retry.setEnabled(any(queue.can_retry(item) for item in queue.items))
            clearable = {'succeeded', 'cancelled', 'skipped'} if local else {'succeeded', 'cancelled', 'stale', 'skipped'}
            clear.setEnabled(bool(states & clearable))
            table.setRowCount(len(queue.items))
            for row, item in enumerate(queue.items):
                self.render_row(table, row, item, queue, local)
            table.resizeRowsToContents()

    def render_row(self, table, row, item, queue, local):
        state = item['state']
        middle = (PHASES.get(item.get('stage'), '—'), item.get('address') or '—') if local else (
            MODES[item['mode']], f"{item['done']} / {len(item['rounds'])} 轮")
        for column, value in enumerate((item['title'], *middle)):
            cell = QTableWidgetItem(value)
            cell.setToolTip(value)
            if column == 0:
                cell.setData(Qt.UserRole, (item['track'], item['draft']))
            table.setItem(row, column, cell)
        caption, tone = STATES[state]
        if not local and state == 'queued' and item['priority'] == 0:
            caption, tone = '插队等待', 'coral'
        bg, fg, border = CAPSULES[tone]
        holder = QWidget()
        holder.setObjectName('queueCell')
        pill_row = QHBoxLayout(holder)
        pill_row.setContentsMargins(4, 0, 4, 0)
        pill = QLabel(caption, alignment=Qt.AlignCenter)
        pill.setFixedHeight(22)
        pill.setStyleSheet(f'background: {bg}; color: {fg}; border: 1px solid {border}; border-radius: 10px; font-size: 12px;')
        pill_row.addWidget(pill)
        table.setCellWidget(row, 3, holder)
        holder = QWidget()
        holder.setObjectName('queueActions')
        actions = QHBoxLayout(holder)
        actions.setContentsMargins(3, 0, 3, 0)
        error = item.get('error', '')
        explanation = QTableWidgetItem(error)
        explanation.setToolTip(error)
        table.setItem(row, 4, explanation)
        if queue.can_retry(item):
            make_button('重试', lambda: self.bar.retry_failed(queue, [item['id']]), actions)
        elif state in ('failed', 'stale'):
            make_button('打开笔记', lambda: self.bar.flow.select_pipeline_note(item['track'], item['draft']), actions)
        elif not local and state in ('queued', 'waiting'):
            if state == 'waiting' and item.get('blocker_draft') and item.get('blocker_track'):
                recovery = make_button('去处理', lambda: self.open_recovery_note(item), actions)
                recovery.setToolTip(error)
            make_button('取消', lambda: queue.cancel_item(item['id']), actions)
        elif local and state == 'needs_location':
            make_button('选地址并继续', lambda: self.bar.report(
                lambda: self.bar.flow.choose_pipeline_location(item['track'], item['draft'])), actions)
        if state in (LOCAL_DISMISSIBLE if local else AI_DISMISSIBLE):
            dismiss = make_button('取消排队' if state == 'needs_location' else '移除',
                                  lambda: self.bar.report(lambda: queue.dismiss_item(item['id'])), actions)
            dismiss.setToolTip('移除此队列记录，保留笔记和已保存的结果。')
        table.setCellWidget(row, 5, holder)


STATUS_QSS = '''
QFrame#pipelineStatusBar {
    background: #FFFFFF;
    border: 1px solid #DCE5DF;
    border-radius: 8px;
}
QFrame#pipelineStatusBar QPushButton#queueChip {
    border-radius: 11px;
    padding: 3px 6px;
    font-size: 12px;
    font-weight: 500;
    border: 1px solid transparent;
    background: transparent;
    color: #58677A;
}
QFrame#pipelineStatusBar QPushButton#queueChip[tone="teal"] {
    background: #E6F4F0; color: #1D5E52; border-color: #B7DDD2;
}
QFrame#pipelineStatusBar QPushButton#queueChip[tone="blue"] {
    background: #EAF1FD; color: #245DC1; border-color: #C5D6F6;
}
QFrame#pipelineStatusBar QPushButton#queueChip[tone="slate"] {
    background: #EEF2F6; color: #4A5A6D; border-color: #D4DCE5;
}
QFrame#pipelineStatusBar QPushButton#queueChip[tone="danger"] {
    background: #FCEBEC; color: #B42318; border-color: #F2B8B5; font-weight: 600;
}
QFrame#pipelineStatusBar QPushButton#queueChip:hover {
    border-color: #246E60;
}
QFrame#pipelineStatusBar QPushButton#queueAction {
    background: #FFFFFF;
    color: #34483E;
    border: 1px solid #DCE5DF;
    border-radius: 6px;
    padding: 4px 7px;
    font-size: 12px;
}
QFrame#pipelineStatusBar QPushButton#queueAction:hover {
    background: #EDF5F0;
    border-color: #9BBCAC;
}
QFrame#pipelineStatusBar QPushButton#queueActionDanger {
    background: #FCEBEC;
    color: #B42318;
    border: 1px solid #F2B8B5;
    border-radius: 6px;
    padding: 4px 7px;
    font-size: 12px;
    font-weight: 600;
}
QFrame#pipelineStatusBar QPushButton#queueActionDanger:hover {
    background: #F9D7DA;
}
'''
