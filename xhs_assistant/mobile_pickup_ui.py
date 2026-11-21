"""Display a verified QR link and manage the NATAPP client for the current share."""

from io import BytesIO
import json
from math import ceil
import os
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit

import qrcode
from PySide6.QtCore import QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout,
)

from .mobile_distribution import LIVE_FORMATS
from .mobile_pickup import NATAPP_PICKUP_PORT, PickupServer


NATAPP_SETTINGS = 'mobile_pickup_natapp'
NATAPP_FREE_ADDRESS = re.compile(rb'https?://[A-Za-z0-9-]+\.natappfree\.cc(?![A-Za-z0-9.-])')


def natapp_origin(value):
    value = value.strip()
    if not re.fullmatch(r'https?://[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]+)?/?', value):
        raise ValueError('请填写 NATAPP 客户端 Forwarding 左边的公网地址，包含 http:// 或 https://。')
    parsed = urlsplit(value)
    if '.' not in parsed.hostname or parsed.port == 0:
        raise ValueError('请输入 NATAPP Web 隧道的有效公网地址。')
    return value.rstrip('/')


def pickup_qr(url):
    with BytesIO() as png:
        qrcode.make(url, box_size=5).save(png, format='PNG')
        pixmap = QPixmap()
        if not pixmap.loadFromData(png.getvalue()):
            raise ValueError('领取二维码生成失败。')
        return pixmap


class MobilePickupDialog(QDialog):
    def __init__(self, parent, service, pickup):
        super().__init__(parent)
        self.service = service
        self.pickup = pickup
        self.origin = None
        self.probe = None
        self.tunnel = None
        self.url = ''
        self.delivery_confirmed = False
        self.setWindowTitle('扫码领取')
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        note = QLabel(pickup.title)
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        note.setObjectName('sectionHeading')
        layout.addWidget(note)
        target = QLabel(f'{pickup.account_name} · {LIVE_FORMATS[pickup.profile]} · {len(pickup.files)} 张')
        target.setTextFormat(Qt.PlainText)
        target.setWordWrap(True)
        layout.addWidget(target)
        try:
            settings = json.loads(service.db.get(NATAPP_SETTINGS, '{}'))
            address = str(settings.get('address', ''))
            client = str(settings.get('client', ''))
            port = int(settings.get('port', NATAPP_PICKUP_PORT))
        except (AttributeError, TypeError, ValueError):
            address, client, port = '', '', NATAPP_PICKUP_PORT
        config = QFormLayout()
        layout.addLayout(config)
        client_row = QHBoxLayout()
        self.client = QLineEdit(client)
        self.client.setPlaceholderText('首次选择已配置的 natapp.exe')
        self.client.setAccessibleName('NATAPP 客户端')
        client_row.addWidget(self.client, 1)
        self.browse_client = QPushButton('选择…')
        self.browse_client.clicked.connect(self.select_client)
        client_row.addWidget(self.browse_client)
        config.addRow('NATAPP 客户端', client_row)
        self.address = QLineEdit(address)
        self.address.setPlaceholderText('免费隧道自动获取')
        self.address.setAccessibleName('NATAPP 公网地址')
        self.address.returnPressed.connect(self.start)
        config.addRow('NATAPP 公网地址', self.address)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(port)
        self.port.setAccessibleName('NATAPP 本地端口')
        config.addRow('本地端口', self.port)
        self.network = QNetworkAccessManager(self)
        self.network.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.qr = QLabel(alignment=Qt.AlignCenter)
        self.qr.setMinimumHeight(275)
        self.qr.setAccessibleName('手机领取二维码')
        layout.addWidget(self.qr)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.retry = QPushButton('生成二维码')
        self.retry.clicked.connect(self.start)
        row.addWidget(self.retry)
        self.copy = QPushButton('复制链接')
        self.copy.setEnabled(False)
        self.copy.clicked.connect(self.copy_link)
        row.addWidget(self.copy)
        self.confirm = QPushButton('确认分发')
        self.confirm.setEnabled(False)
        self.confirm.setToolTip('记录分发后停止分享并关闭窗口')
        self.confirm.clicked.connect(self.confirm_delivery)
        row.addWidget(self.confirm)
        self.timer = QTimer(self, interval=500)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.cleanup)
        QApplication.instance().aboutToQuit.connect(self.cleanup)

    def select_client(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择 NATAPP 客户端', self.client.text(), '程序 (*.exe)')
        if path:
            self.client.setText(path)
            self.start()

    def set_config_enabled(self, enabled):
        for control in (self.client, self.browse_client, self.address, self.port):
            control.setEnabled(enabled)

    def start(self):
        if self.pickup is None:
            return
        self.retry.setEnabled(False)
        self.stop_connection()
        self.status.setText('正在核对 NATAPP Web 隧道…')
        try:
            if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
                raise ValueError('离线模式不能启动公网领取。')
            client_path = self.client.text().strip()
            optional_address = self.address.text().strip()
            address = natapp_origin(optional_address) if optional_address else ''
            if client_path:
                client = Path(client_path).resolve()
                if client.name.lower() != 'natapp.exe' or not client.is_file():
                    raise ValueError('请先选择本机的 natapp.exe。')
                config = client.with_name('config.ini')
                if not config.is_file():
                    raise ValueError('请将已配置隧道令牌的 config.ini 放到 natapp.exe 同一目录。')
                self.client.setText(str(client))
            elif not address:
                raise ValueError('点击「选择…」绑定已配置的 natapp.exe，以后会自动启动。')
            if not self.service.pickup_current(self.pickup):
                self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
                return
        except (OSError, ValueError) as exc:
            self.fail(str(exc))
            return
        port = self.port.value()
        try:
            self.origin = PickupServer(self.pickup, lambda: self.service.pickup_current(self.pickup), port=port)
        except OSError as exc:
            self.fail(f'无法监听本地端口 {port}。请关掉旧的领取页或测试程序，并核对 NATAPP 的本地端口。\n{exc}')
            return
        self.set_config_enabled(False)
        self.timer.start()
        if not client_path:
            self.check_tunnel(address, port)
            return
        self.status.setText('正在后台启动 NATAPP…')
        self.tunnel_address = ''
        self.tunnel_output = b''
        self.fallback_address = address
        self.tunnel_started = monotonic()
        process = QProcess(self)
        process.setWorkingDirectory(str(client.parent))
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(lambda: self.read_tunnel_address(process))
        process.errorOccurred.connect(lambda _: self.tunnel_failed(process))
        process.finished.connect(lambda *_: self.tunnel_failed(process))
        self.tunnel = process
        process.start(str(client), [f'-config={config}', '-log=stdout', '-loglevel=INFO'])

    def read_tunnel_address(self, process):
        if process is not self.tunnel:
            return
        self.tunnel_output = (self.tunnel_output + bytes(process.readAllStandardOutput()))[-8192:]
        addresses = NATAPP_FREE_ADDRESS.findall(self.tunnel_output)
        if addresses:
            self.tunnel_address = addresses[-1].decode('ascii')

    def tunnel_failed(self, process):
        if process is self.tunnel:
            self.fail('NATAPP 已退出。请核对同目录的 config.ini、隧道有效期，以及是否已有同一隧道在运行。')

    def check_tunnel(self, address, port):
        request = QNetworkRequest(QUrl(address + self.origin.probe_path))
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        request.setTransferTimeout(10000)
        reply = self.network.get(request)
        self.probe = reply
        reply.finished.connect(lambda: self.checked_tunnel(reply, address, port))

    def checked_tunnel(self, reply, address, port):
        if reply is not self.probe:
            return
        self.probe = None
        valid = (reply.error() == QNetworkReply.NoError
                 and reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200
                 and bytes(reply.readAll()) == self.origin.probe_value)
        reply.deleteLater()
        if not valid:
            if self.tunnel is not None:
                return
            self.fail(f'公网地址未连到本次领取页。请确认 NATAPP 显示 Online，填写 Forwarding 左侧最新地址，'
                      f'并确认右侧转发到 127.0.0.1:{port}。')
            return
        if not self.service.pickup_current(self.pickup):
            self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
            return
        self.url = address + self.origin.prefix
        try:
            self.qr.setPixmap(pickup_qr(self.url))
        except ValueError as exc:
            self.fail(str(exc))
            return
        try:
            self.service.db.set(NATAPP_SETTINGS, json.dumps(
                dict(address=address, port=port, client=self.client.text().strip())))
        except Exception as exc:
            self.fail(f'保存 NATAPP 设置失败：{exc}')
            return
        self.address.setText(address)
        self.set_config_enabled(True)
        self.copy.setEnabled(True)
        self.retry.setText('重新生成二维码')
        self.retry.setEnabled(True)
        self.confirm.setEnabled(not self.delivery_confirmed)
        self.tick()

    def tick(self):
        if self.origin is None:
            return
        if not self.origin.remaining():
            self.fail('领取链接已过期，可重新生成二维码。')
            return
        if self.origin.stopped.is_set():
            self.fail(self.origin.reason or '领取链接已停止。', retry=False)
            return
        if not self.url:
            if self.tunnel is not None:
                elapsed = monotonic() - self.tunnel_started
                if elapsed >= 25:
                    self.fail('NATAPP 暂未连通。请核对隧道状态、本地端口和 config.ini；'
                              '自定义域名可填写公网地址后再试。')
                    return
                address = self.tunnel_address or (self.fallback_address if elapsed >= 4 else '')
                if address and self.probe is None:
                    self.check_tunnel(address, self.port.value())
            return
        # The HTTP handler verifies file contents before serving each request.
        if not self.service.pickup_current(self.pickup, verify=False):
            self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
            return
        minutes, seconds = divmod(ceil(self.origin.remaining()), 60)
        self.status.setText(f'手机领取完成后，点击确认分发即可关闭领取页。\n链接剩余 {minutes:02d}:{seconds:02d}')

    def copy_link(self):
        if self.url:
            QApplication.clipboard().setText(self.url)

    def confirm_delivery(self):
        if not self.confirm.isEnabled() or self.delivery_confirmed:
            return
        try:
            self.service.confirm_pickup(self.pickup)
        except ValueError as exc:
            self.fail(str(exc), retry=False)
            return
        except Exception as exc:
            QMessageBox.warning(self, '分发记录保存失败', str(exc))
            return
        self.delivery_confirmed = True
        self.confirm.setEnabled(False)
        self.accept()

    def fail(self, message, *, retry=True):
        self.stop_connection()
        if not retry:
            self.confirm.setEnabled(False)
            self.release_pickup()
        self.status.setText(message)
        self.retry.setEnabled(retry)

    def stop_connection(self):
        self.timer.stop()
        self.url = ''
        self.qr.clear()
        self.copy.setEnabled(False)
        self.set_config_enabled(True)
        origin, self.origin = self.origin, None
        reply, self.probe = self.probe, None
        if reply is not None:
            reply.abort()
            reply.deleteLater()
        if origin is not None:
            origin.close()
        process, self.tunnel = self.tunnel, None
        if process is not None:
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(1500)
            process.deleteLater()

    def release_pickup(self):
        pickup, self.pickup = self.pickup, None
        if pickup is not None:
            pickup.close()

    def cleanup(self, *_):
        self.stop_connection()
        self.release_pickup()
