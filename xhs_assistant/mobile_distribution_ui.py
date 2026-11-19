"""Account settings and explicit selection for phone distribution."""

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from .mobile_distribution import LIVE_FORMATS, live_format
from .qianfan import BEIJING, collected_accounts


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
        hint = QLabel('为每部手机设置同步目录，并绑定这部手机登录的小红书账号。请在微力同步中配对对应目录。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.accounts = QListWidget()
        self.accounts.setAccessibleName('登录手机、小红书账号及同步目录')
        layout.addWidget(self.accounts, 1)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        button(tools, '添加手机', lambda: self.edit())
        button(tools, '修改所选手机', self.edit_selected)
        button(tools, '设置 Live 格式', self.set_live_format)
        button(tools, '绑定小红书账号', self.bind_qianfan)
        button(tools, '打开同步目录', self.open_folder)
        button(tools, '移除手机', self.remove)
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
        names = {account_id: name for name, ids in self.collected_accounts().items() for account_id in ids}
        for account in self.service.accounts():
            platform_id = account.get('platform_id')
            platform = account.get('platform_name') or names.get(platform_id) or platform_id
            item = QListWidgetItem(
                f"登录手机：{account['name']}\n小红书账号：{platform or '未绑定'}"
                f"\nLive 格式：{LIVE_FORMATS.get(live_format(account), '未识别')}\n同步目录：{account['folder']}")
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
        name, ok = QInputDialog.getText(self, '手机设置', '登录手机名称', text=account.get('name', ''))
        if not ok:
            return
        folder = None
        if account:
            folder = QFileDialog.getExistingDirectory(self, '选择此手机的同步文件夹', account['folder'])
            if not folder:
                return
        try:
            saved = self.service.save_account(name, folder, account.get('id'))
            self.refresh(saved['id'])
            self.feedback.setText('手机设置已保存。' if account else '已创建手机同步目录。')
        except (OSError, ValueError) as exc:
            self.feedback.setText(str(exc))

    def collected_accounts(self):
        return self.service.db.submit(collected_accounts).result()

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
        collected = self.collected_accounts()
        labels = ['解除绑定'] + sorted(name for name, ids in collected.items() if len(ids) <= 1)
        current = account.get('platform_name') or next(
            (name for name, ids in collected.items() if account.get('platform_id') in ids and len(ids) == 1), '')
        index = labels.index(current) if current in labels else 0
        label, ok = QInputDialog.getItem(self, '绑定小红书账号', '选择实际发布账号昵称', labels, index, editable=False)
        if ok:
            try:
                self.service.bind_qianfan(account['id'], nickname=label if label != labels[0] else '')
                self.refresh(account['id'])
                self.feedback.setText('账号绑定已保存，已核对可匹配的本地分发记录。')
            except ValueError as exc:
                self.feedback.setText(str(exc))

    def open_folder(self):
        account = self.selected()
        if account:
            QDesktopServices.openUrl(QUrl.fromLocalFile(account['folder']))

    def remove(self):
        account = self.selected()
        if account and QMessageBox.question(self, '移除手机', f'移除「{account["name"]}」的目录绑定？') == QMessageBox.Yes:
            self.service.remove_account(account['id'])
            self.refresh()
            self.feedback.setText('目录绑定已移除。已分发文件仍可在原目录查看。')


class MobileAccountsDialog(QDialog):
    def __init__(self, parent, service):
        super().__init__(parent)
        self.setWindowTitle('手机设置')
        self.resize(620, 380)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = MobileAccountsWidget(self, service)
        layout.addWidget(panel)
        button(panel.tools, '关闭', self.accept)


class MobileDistributionDialog(QDialog):
    def __init__(self, parent, service, title):
        super().__init__(parent)
        self.service = service
        self.pickup_requested = False
        self.setWindowTitle('分发到手机')
        self.resize(660, 415)
        layout = QVBoxLayout(self)
        caption = QLabel(title)
        caption.setTextFormat(Qt.PlainText)
        caption.setObjectName('sectionHeading')
        caption.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(QLabel('选择一部手机，按所选手机的实况格式扫码领取或写入同步目录。'))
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
        self.pickup = box.addButton('生成领取二维码', QDialogButtonBox.ActionRole)
        self.pickup.clicked.connect(self.request_pickup)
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
        self.pickup.setEnabled(self.confirm.isEnabled())

    def request_pickup(self):
        if len(self.selected()) == 1:
            self.pickup_requested = True
            self.accept()

    def manage(self):
        MobileAccountsDialog(self, self.service).exec()
        self.refresh()

    def refresh(self):
        chosen = self.selected()
        self.accounts.clear()
        history = self.service.latest_account_dispatches()
        publications = self.service.latest_account_publications()
        accounts = sorted(self.service.accounts(), key=lambda a: (
            history[a['id']].timestamp() if a['id'] in history else float('-inf')
        ), reverse=True)
        for account in accounts:
            time = history.get(account['id'])
            last = time.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M:%S') if time else '暂无记录'
            published = publications.get(account['id'])
            last_published = published.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M:%S') if published else '暂无采集记录'
            format_label = LIVE_FORMATS.get(live_format(account), '未识别')
            item = QListWidgetItem(
                f'{account["name"]} · {format_label}\n账号上次发布：{last_published} · 账号上次分发：{last}\n{account["folder"]}')
            item.setToolTip(item.text())
            item.setData(Qt.UserRole, account)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if account in chosen else Qt.Unchecked)
            self.accounts.addItem(item)
        self.hint.setText('发布时间来自千帆采集。手机端接收进度可在微力同步查看。' if self.accounts.count()
                          else '请先添加手机，软件会自动创建专属同步文件夹。')
        self.update_button()
