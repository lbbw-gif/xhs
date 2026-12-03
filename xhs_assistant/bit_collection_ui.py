"""Batch collection page for switching between BitBrowser environments."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .bit_collection import BitCollectionError, CollectionManager, SEAT_LIMIT

_STATE_LABELS = {
    'online': '已登录',
    'offline': '未登录',
    'pending': '等待网页登录',
}


class BitCollectionPage(QWidget):
    finished = Signal(object)

    def __init__(self, parent, manager=None):
        super().__init__(parent)
        self.manager = manager or CollectionManager()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bit-collection')
        self.profiles = []
        self.records = {}
        self.standard = {}
        self.busy = False
        self.closed = False
        self.watching = {}
        self.timer = QTimer(self)
        self.timer.setInterval(3500)
        self.timer.timeout.connect(self._poll_login)
        self.finished.connect(self._finished)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)
        intro = QLabel('使用同一个社媒助手账号，每次最多三个环境在线。切换前，先退出一个已完成采集的环境。')
        intro.setWordWrap(True)
        layout.addWidget(intro)

        top = QHBoxLayout()
        self.refresh_button = self._button(top, '刷新环境', lambda: self._submit('list'))
        self.check_all_button = self._button(top, '检查所有环境', self._check_all)
        self.account_button = self._button(top, '配置社媒账号', self._edit_account)
        top.addStretch()
        self.count = QLabel()
        top.addWidget(self.count)
        layout.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['比特序号', '比特环境', '上次检查', '标准配置'])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setAccessibleName('比特浏览器环境')
        self.table.itemSelectionChanged.connect(self._update_actions)
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.login_button = self._button(actions, '登录并恢复', lambda: self._selected_action('login'))
        self.login_button.setObjectName('primary')
        self.history_button = self._button(actions, '采集历史', lambda: self._selected_action('history'))
        actions.addStretch()
        layout.addLayout(actions)

        template = QHBoxLayout()
        self.save_button = self._button(template, '设为标准配置', lambda: self._selected_action('set_standard'))
        self.apply_selected_button = self._button(template, '应用到所选环境', self._apply_selected)
        self.apply_button = self._button(template, '应用到其他环境', self._apply_standard)
        self.standard_label = QLabel('尚未设置标准配置')
        self.standard_label.setTextFormat(Qt.PlainText)
        self.standard_label.setWordWrap(True)
        template.addWidget(self.standard_label, 1)
        layout.addLayout(template)

        maintenance = QHBoxLayout()
        self.check_button = self._button(maintenance, '检查所选环境', lambda: self._selected_action('check'))
        self.logout_button = self._button(maintenance, '退出社媒助手', self._logout)
        self.cancel_button = self._button(maintenance, '取消登录等待', lambda: self._selected_action('cancel'))
        maintenance.addStretch()
        layout.addLayout(maintenance)

        self.feedback = QLabel('刷新环境后，选择一个比特环境。')
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True)
        self.feedback.setMinimumHeight(32)
        layout.addWidget(self.feedback)
        help_text = QLabel('采集参数会保留在各环境的「采集计划」里。设置好常用条件后，可从采集历史创建计划。')
        help_text.setObjectName('muted')
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self._update_actions()

    def _button(self, layout, text, action):
        button = QPushButton(text)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def _selected(self):
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.UserRole) if item and item.isSelected() else None

    def _update_actions(self):
        selected = self._selected()
        status = self.records.get(selected, {}).get('status')
        ready = bool(selected) and not self.busy
        self.refresh_button.setEnabled(not self.busy)
        self.check_all_button.setEnabled(bool(self.profiles) and not self.busy)
        self.account_button.setEnabled(not self.busy)
        self.login_button.setEnabled(ready)
        self.login_button.setText('恢复配置并打开计划' if status == 'online' else '登录并恢复')
        self.save_button.setEnabled(ready and status != 'pending')
        self.apply_selected_button.setEnabled(ready and bool(self.standard) and selected != self.standard.get('source'))
        self.apply_button.setEnabled(
            not self.busy and bool(self.standard)
            and any(profile.id != self.standard.get('source') for profile in self.profiles)
        )
        self.history_button.setEnabled(ready and status == 'online')
        self.check_button.setEnabled(ready)
        self.logout_button.setEnabled(ready and status == 'online')
        self.cancel_button.setVisible(status == 'pending')
        self.cancel_button.setEnabled(ready)

    def _render(self, preferred=None):
        selected = self._selected() or preferred
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.profiles))
        for index, profile in enumerate(self.profiles):
            record = self.records.get(profile.id, {})
            sequence = QTableWidgetItem(str(profile.sequence) if profile.sequence is not None else '—')
            sequence.setTextAlignment(Qt.AlignCenter)
            sequence.setData(Qt.UserRole, profile.id)
            name = QTableWidgetItem(profile.name)
            configuration = '未设置'
            if self.standard:
                configuration = '待应用'
                if profile.id == self.standard.get('source'):
                    configuration = '标准来源'
                elif record.get('applied_standard') == self.standard['revision']:
                    configuration = '已应用'
            elif record.get('features'):
                configuration = f"原备份 {len(record['features'])} 项"
            fields = (sequence, name, QTableWidgetItem(_STATE_LABELS.get(record.get('status'), '待检查')),
                      QTableWidgetItem(configuration))
            for column, item in enumerate(fields):
                self.table.setItem(index, column, item)
            if profile.id == selected:
                self.table.selectRow(index)
        used = sum(self.records.get(profile.id, {}).get('status') in ('online', 'pending')
                   for profile in self.profiles)
        unknown = sum(not self.records.get(profile.id, {}).get('status') for profile in self.profiles)
        self.count.setText(f'已记录在线或待登录 {used}/{SEAT_LIMIT} · 待检查 {unknown}')
        if self.standard:
            steps = len(self.standard['features'])
            name = self.standard.get('name', '')
            sequence = self.standard.get('sequence')
            source = f'{sequence} · {name}' if sequence is not None else name
            message = f'标准来源 {source} · {steps} 项网页功能'
            if 'feishu' in self.standard:
                message += f" · {len(self.standard['feishu'])} 组飞书默认值"
            else:
                message += ' · 重新设为标准可补存飞书默认值'
            self.standard_label.setText(message)
        else:
            self.standard_label.setText('尚未设置标准配置')
        self._update_actions()

    def refresh(self):
        if self.isVisible() and not self.profiles:
            self._submit('list')

    def shutdown(self):
        self.closed = True
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def _selected_action(self, action):
        profile_id = self._selected()
        if profile_id:
            self._submit(action, profile_id)

    def _check_all(self):
        if QMessageBox.question(self, '检查所有环境', '将逐个打开比特窗口读取社媒助手登录状态。现在检查吗？') == QMessageBox.Yes:
            self._submit('check_all')

    def _apply_standard(self):
        target_count = sum(profile.id != self.standard.get('source') for profile in self.profiles)
        prompt = f'将逐个打开其他 {target_count} 个环境，并应用标准网页功能和已保存的飞书默认值。现在应用吗？'
        if QMessageBox.question(self, '应用标准配置', prompt) == QMessageBox.Yes:
            self._submit('apply_standard')

    def _apply_selected(self):
        self._selected_action('apply_standard')

    def _edit_account(self):
        try:
            saved_email = self.manager.account_email()
        except BitCollectionError as exc:
            self.feedback.setText(str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('配置社媒助手账号')
        dialog.setMinimumWidth(380)
        layout = QFormLayout(dialog)
        email = QLineEdit(saved_email)
        email.setMaxLength(255)
        password = QLineEdit()
        password.setEchoMode(QLineEdit.Password)
        password.setMaxLength(1024)
        layout.addRow('邮箱', email)
        layout.addRow('密码', password)
        hint = QLabel('用此账号登录官方网页。密码使用当前 Windows 用户加密保存。')
        hint.setWordWrap(True)
        layout.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        remove = buttons.addButton('清除已保存账号', QDialogButtonBox.DestructiveRole)
        remove.setVisible(bool(saved_email))
        layout.addRow(buttons)

        def save_account():
            try:
                self.manager.set_account(email.text(), password.text())
            except (BitCollectionError, OSError) as exc:
                hint.setText(str(exc) if isinstance(exc, BitCollectionError) else '账号设置写入失败。')
                return
            self.feedback.setText('已保存社媒助手账号。下次点击「登录并恢复」会自动提交。')
            dialog.accept()

        buttons.accepted.connect(save_account)
        buttons.rejected.connect(dialog.reject)
        remove.clicked.connect(lambda: dialog.done(2))
        try:
            if dialog.exec() == 2:
                self.manager.set_account(None, '')
                self.feedback.setText('已清除保存的账号。')
        except (BitCollectionError, OSError) as exc:
            self.feedback.setText(str(exc) if isinstance(exc, BitCollectionError) else '账号设置写入失败。')
        finally:
            password.clear()

    def _logout(self):
        if QMessageBox.question(self, '退出社媒助手', '请确认此环境已经完成采集。现在退出社媒助手并释放名额吗？') == QMessageBox.Yes:
            self._selected_action('logout')

    def _poll_login(self):
        if self.busy or not self.watching:
            return
        profile_id = next(iter(self.watching))
        attempts = self.watching.pop(profile_id)
        if attempts >= 36:
            if not self.watching:
                self.timer.stop()
            self.feedback.setText('登录等待已暂停。完成验证后，点击「登录并恢复」继续。')
            return
        self.watching[profile_id] = attempts + 1
        self._submit('resume', profile_id)

    def _submit(self, action, profile_id=None):
        if self.busy or self.closed:
            return
        self.busy = True
        self._update_actions()
        if action == 'apply_standard':
            self.feedback.setText('正在应用并核对网页功能和飞书默认值…')
        elif action != 'resume':
            self.feedback.setText('正在连接比特浏览器，请稍候…')
        self.executor.submit(self._work, action, profile_id)

    def _work(self, action, profile_id):
        try:
            profiles, records = self.manager.list() if action in ('list', 'check_all') else (None, None)
            message = '请选择需要操作的环境。'
            if action == 'check_all':
                failures = []
                for profile in profiles:
                    if self.closed:
                        return
                    try:
                        records, _ = self.manager.run(profile.id, 'check')
                    except BitCollectionError:
                        failures.append(profile.name)
                message = '登录状态已更新。'
                if failures:
                    message = f'有 {len(failures)} 个环境未能检查，请逐个检查并查看原因。'
            elif action != 'list':
                records, message = self.manager.run(profile_id, action)
            result = (action, profile_id, profiles, records, self.manager.standard(), message, False)
        except (BitCollectionError, OSError) as exc:
            message = str(exc) if isinstance(exc, BitCollectionError) else '本地采集配置读写失败。'
            try:
                records = self.manager._read()
            except BitCollectionError:
                records = None
            result = (action, profile_id, None, records, None, message, True)
        except Exception:
            result = (action, profile_id, None, None, None, '操作失败，请刷新环境后重试。', True)
        if not self.closed:
            self.finished.emit(result)

    def _finished(self, result):
        action, profile_id, profiles, records, standard, message, failed = result
        self.busy = False
        if profiles is not None:
            self.profiles = profiles
        if records is not None:
            self.records = records
        if standard is not None:
            self.standard = standard
        if action != 'resume' or message:
            self._render(profile_id)
            self.feedback.setText(message)
        else:
            self._update_actions()
        status = self.records.get(profile_id, {}).get('status')
        if action == 'login' and status == 'pending' and not failed:
            self.watching[profile_id] = 0
            self.timer.start()
        elif profile_id in self.watching and (status != 'pending' or (failed and action == 'resume')):
            self.watching.pop(profile_id)
            if not self.watching:
                self.timer.stop()
