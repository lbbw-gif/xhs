"""QR display and ownership of the temporary Cloudflare process."""

from io import BytesIO
from math import ceil
from pathlib import Path
from time import monotonic

import qrcode
from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from .mobile_distribution import LIVE_FORMATS
from .mobile_pickup import PickupServer, TUNNEL_ADDRESS, tunnel_command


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
        self.process = None
        self.url = ''
        self.address = ''
        self.registered = False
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
        self.retry = QPushButton('重新生成二维码')
        self.retry.clicked.connect(self.start)
        row.addWidget(self.retry)
        self.copy = QPushButton('复制链接')
        self.copy.setEnabled(False)
        self.copy.clicked.connect(self.copy_link)
        row.addWidget(self.copy)
        self.confirm = QPushButton('确认分发')
        self.confirm.setEnabled(False)
        self.confirm.setToolTip('手机领取完成后，点击记为已分发')
        self.confirm.clicked.connect(self.confirm_delivery)
        row.addWidget(self.confirm)
        stop = QPushButton('停止分享并关闭')
        stop.clicked.connect(self.reject)
        row.addWidget(stop)
        self.timer = QTimer(self, interval=500)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.cleanup)
        QApplication.instance().aboutToQuit.connect(self.cleanup)

    def start(self):
        if self.pickup is None:
            return
        self.retry.setEnabled(False)
        self.stop_connection()
        self.address = ''
        self.registered = False
        self.status.setText('正在建立 Cloudflare 临时连接…')
        try:
            if not self.service.pickup_current(self.pickup):
                self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
                return
            self.origin = PickupServer(self.pickup, lambda: self.service.pickup_current(self.pickup))
            command, arguments = tunnel_command(Path(self.pickup.directory.name), self.origin.port)
        except (OSError, ValueError) as exc:
            self.fail(str(exc))
            return

        process = QProcess(self)
        process.setProcessChannelMode(QProcess.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        for key in environment.keys():
            if key.upper().startswith(('TUNNEL_', 'CLOUDFLARED_')):
                environment.remove(key)
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(self.pickup.directory.name)
        process.readyReadStandardOutput.connect(lambda: self.read_output(process))
        process.errorOccurred.connect(lambda _: self.process_failed(process))
        process.finished.connect(lambda *_: self.process_failed(process))
        self.process = process
        self.startup_deadline = monotonic() + 45
        self.timer.start()
        process.start(command, arguments)

    def read_output(self, process):
        if process is not self.process:
            return
        while process.canReadLine():
            line = bytes(process.readLine()).decode('utf-8', errors='replace')
            match = TUNNEL_ADDRESS.search(line)
            if match:
                self.address = match.group()
            if 'Registered tunnel connection' in line:
                self.registered = True
        if self.address and self.registered and not self.url:
            if not self.service.pickup_current(self.pickup):
                self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
                return
            self.url = self.address + self.origin.prefix
            try:
                self.qr.setPixmap(pickup_qr(self.url))
            except ValueError as exc:
                self.fail(str(exc))
                return
            self.copy.setEnabled(True)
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
            if monotonic() >= self.startup_deadline:
                self.fail('Cloudflare 连接超时，请检查电脑网络后重试。')
            return
        # The HTTP handler verifies file contents before serving each request.
        if not self.service.pickup_current(self.pickup, verify=False):
            self.fail('成稿或手机实况格式已变化，请关闭后重新生成二维码。', retry=False)
            return
        minutes, seconds = divmod(ceil(self.origin.remaining()), 60)
        progress = '已记录分发。' if self.delivery_confirmed else '手机领取完成后，请点击确认分发。'
        self.status.setText(f'{progress}\n链接剩余 {minutes:02d}:{seconds:02d}')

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
        self.confirm.setText('已确认分发')
        if self.origin is not None:
            self.tick()
        else:
            self.status.setText('已记录分发。可重新生成二维码。')

    def process_failed(self, process):
        if process is self.process:
            message = ('Cloudflare 连接已中断，可重新生成二维码。' if self.url else
                       'Cloudflare 隧道启动失败。请确认程序目录完整、电脑联网后重试。')
            self.fail(message)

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
        origin, self.origin = self.origin, None
        process, self.process = self.process, None
        if origin is not None:
            origin.revoke()
        if process is not None:
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(1500)
            process.deleteLater()
        if origin is not None:
            origin.close()

    def release_pickup(self):
        pickup, self.pickup = self.pickup, None
        if pickup is not None:
            pickup.close()

    def cleanup(self, *_):
        self.stop_connection()
        self.release_pickup()
