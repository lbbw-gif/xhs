"""Account settings and explicit selection for phone distribution."""

from PySide6.QtCore import QDateTime, QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)


from .mobile_distribution import LIVE_FORMATS, live_format


def button(layout, text, callback):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    layout.addWidget(widget)
    return widget


class MobileAccountsWidget(QWidget):
    def __init__(self, parent, service):
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        hint = QLabel('添加账号后，软件会在资料目录的「手机分发」下创建专属文件夹。请在微力同步中将该目录配对到对应手机。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.accounts = QListWidget()
        self.accounts.setAccessibleName('手机分发账号及目录')
        layout.addWidget(self.accounts, 1)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        button(tools, '添加账号', lambda: self.edit())
        button(tools, '修改所选账号', self.edit_selected)
        button(tools, '设置 Live 格式', self.set_live_format)
        button(tools, '绑定小红书账号', self.bind_qianfan)
        button(tools, '打开账号目录', self.open_folder)
        button(tools, '移除账号', self.remove)
        tools.addStretch()
        self.tools = tools
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        layout.addWidget(self.feedback)
        self.refresh()

    def refresh(self, selected_id=None):
        current = self.selected()
        if selected_id is None and current:
            selected_id = current['id']
        self.accounts.clear()
        for account in self.service.accounts():
            item = QListWidgetItem(f'{account["name"]}\n{account["folder"]}')
            if account.get('platform_id'):
                item.setText(item.text() + '\n小红书 ID ' + account['platform_id'])
            item.setText(item.text() + "\nLive 格式：" + LIVE_FORMATS.get(live_format(account), "未识别"))
            item.setToolTip(item.text())
            item.setData(Qt.UserRole, account)
            self.accounts.addItem(item)
            if account['id'] == selected_id:
                self.accounts.setCurrentItem(item)
        if self.accounts.count() and self.accounts.currentItem() is None:
            self.accounts.setCurrentRow(0)

    def selected(self):
        item = self.accounts.currentItem()
        return item.data(Qt.UserRole) if item else None

    def edit_selected(self):
        account = self.selected()
        if account:
            self.edit(account)

    def edit(self, account=None):
        account = account or {}
        name, ok = QInputDialog.getText(self, '手机分发账号', '账号名称', text=account.get('name', ''))
        if not ok:
            return
        folder = None
        if account:
            folder = QFileDialog.getExistingDirectory(self, '选择此账号的同步文件夹', account['folder'])
            if not folder:
                return
        try:
            saved = self.service.save_account(name, folder, account.get('id'))
            self.refresh(saved['id'])
            self.feedback.setText('账号目录已保存。' if account else '已创建账号目录。')
        except (OSError, ValueError) as exc:
            self.feedback.setText(str(exc))

    def set_live_format(self):
        account = self.selected()
        if not account:
            return
        profiles = list(LIVE_FORMATS)
        labels = list(LIVE_FORMATS.values())
        current = live_format(account)
        label, ok = QInputDialog.getItem(self, '设置 Live 格式', f"分发给「{account['name']}」时使用的格式",
                                         labels, profiles.index(current) if current in LIVE_FORMATS else 0,
                                         editable=False)
        if ok:
            try:
                self.service.set_live_format(account['id'], profiles[labels.index(label)])
                self.refresh(account['id'])
                self.feedback.setText('Live 格式已保存，下次分发时生效。')
            except (OSError, ValueError) as exc:
                self.feedback.setText(str(exc))

    def bind_qianfan(self):
        account = self.selected()
        if not account:
            return
        collected = self.service.library.query('''SELECT account_id, MAX(account_name) AS account_name
            FROM qianfan_notes GROUP BY account_id ORDER BY account_name''')
        labels = ['解除绑定'] + [f"{row['account_name']} · {row['account_id']}" for row in collected]
        label, ok = QInputDialog.getItem(self, '绑定小红书账号', '选择实际发布账号', labels, editable=False)
        if ok:
            index = labels.index(label)
            self.service.bind_qianfan(account['id'], collected[index-1]['account_id'] if index else '')
            self.refresh(account['id'])

    def open_folder(self):
        account = self.selected()
        if account:
            QDesktopServices.openUrl(QUrl.fromLocalFile(account['folder']))

    def remove(self):
        account = self.selected()
        if account and QMessageBox.question(self, '移除账号', f'移除「{account["name"]}」的目录绑定？') == QMessageBox.Yes:
            self.service.remove_account(account['id'])
            self.refresh()
            self.feedback.setText('目录绑定已移除。已分发文件仍可在原目录查看。')


class MobileAccountsDialog(QDialog):
    def __init__(self, parent, service):
        super().__init__(parent)
        self.setWindowTitle('手机分发账号')
        self.resize(620, 380)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = MobileAccountsWidget(self, service)
        layout.addWidget(panel)
        button(panel.tools, '关闭', self.accept)


class MobileDistributionDialog(QDialog):
    def __init__(self, parent, service, track, key, motion, title):
        super().__init__(parent)
        self.service = service
        self.context = (track, key, motion)
        self.setWindowTitle('分发到手机')
        self.resize(660, 415)
        layout = QVBoxLayout(self)
        caption = QLabel(title)
        caption.setTextFormat(Qt.PlainText)
        caption.setObjectName('sectionHeading')
        caption.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(QLabel('每次勾选一个账号目录，写入实况 JPG 和发布文案（含绑定商品 ID）。'))
        self.accounts = QListWidget()
        self.accounts.setAccessibleName('选择要分发的账号')
        self.accounts.itemChanged.connect(self.update_button)
        layout.addWidget(self.accounts, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        button(tools, '管理账号目录', self.manage)
        tools.addStretch()
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.confirm = box.addButton('确认分发', QDialogButtonBox.AcceptRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        tools.addWidget(box)
        self.refresh()

    def selected(self):
        return [item.data(Qt.UserRole) for i in range(self.accounts.count())
                if (item := self.accounts.item(i)).checkState() == Qt.Checked]

    def update_button(self, changed=None):
        if changed is not None and changed.checkState() == Qt.Checked:
            with QSignalBlocker(self.accounts):
                for i in range(self.accounts.count()):
                    item = self.accounts.item(i)
                    if item is not changed:
                        item.setCheckState(Qt.Unchecked)
        self.confirm.setEnabled(len(self.selected()) == 1)

    def manage(self):
        MobileAccountsDialog(self, self.service).exec()
        self.refresh()

    def refresh(self):
        chosen = self.selected()
        self.accounts.clear()
        records = self.service.account_status(*self.context)
        history = self.service.last_dispatch(*self.context)
        for account in self.service.accounts():
            prior = records.get(account['id'], {})
            status = '待分发'
            if prior.get('folder') == account['folder']:
                status = ('上次写入失败 · ' + prior.get('error', '') if prior['state'] == 'failed'
                          else '已写入同步目录')
            timestamp = history.get(account['id'], {}).get(account['folder'], '')
            time = QDateTime.fromString(timestamp, Qt.ISODateWithMs)
            last = time.toLocalTime().toString('yyyy-MM-dd HH:mm:ss') if time.isValid() else '暂无记录'
            format_label = LIVE_FORMATS.get(live_format(account), '未识别')
            item = QListWidgetItem(f'{account["name"]} · {format_label} · {status}\n上次分发：{last}\n{account["folder"]}')
            item.setToolTip(item.text())
            item.setData(Qt.UserRole, account)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if account in chosen else Qt.Unchecked)
            self.accounts.addItem(item)
        self.hint.setText('手机端接收进度可在微力同步查看。' if self.accounts.count()
                          else '请先添加账号，软件会自动创建专属同步文件夹。')
        self.update_button()
