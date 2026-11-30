"""Display a verified QR link and manage the tunnel client (ME Frp / NATAPP) for the current share."""

from io import BytesIO
import json
from math import ceil
import os
from pathlib import Path
import re
from time import monotonic
import tomllib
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
MEFRP_READY_ADDRESS = re.compile(
    r'启动\s*\[([^\]]+)\]\s*隧道\s*\[([^\]]+)\]\s*成功,\s*您可以使用\s*\[([^\]]+)\]\s*访问您的服务'
)
ANSI_ESCAPE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
FRP_READY = re.compile(r'(?:\[([^\]\r\n]+)\][ \t]+)?start proxy(?:[ \t]+\[([^\]\r\n]+)\])?[ \t]+success\b', re.I)


def natapp_origin(value):
    value = value.strip()
    if not re.fullmatch(r'https?://[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]+)?/?', value):
        raise ValueError('请填写隧道公网地址，包含 http:// 或 https://（如 http://地址:端口）。')
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('公网端口须在 1 到 65535 之间。') from exc
    if '.' not in parsed.hostname or port == 0:
        raise ValueError('请输入隧道的有效公网地址。')
    return value.rstrip('/')


def _find_mefrp_config(folder):
    preferred = folder / 'frpc.toml'
    if preferred.is_file():
        return preferred
    tomls = sorted(p for p in folder.glob('*.toml') if p.is_file())
    if len(tomls) == 1:
        return tomls[0]
    if len(tomls) > 1:
        raise ValueError('客户端目录存在多个 .toml 配置文件，请只保留当前使用的一个，或将其命名为 frpc.toml。')
    legacy_ini = folder / 'frpc.ini'
    if legacy_ini.is_file():
        return legacy_ini
    raise ValueError('请将 ME Frp / FRP 配置文件（如 mefrpc_config_*.toml 或 frpc.toml）放到客户端同一目录。')


def _inspect_frp_toml(config, port):
    try:
        data = tomllib.loads(config.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f'无法读取 FRP 配置文件 {config.name}：{exc}') from exc
    proxies = data.get('proxies')
    proxies = [proxy for proxy in proxies if isinstance(proxy, dict)] if isinstance(proxies, list) else []
    if not proxies:
        return '', ()
    proxy = next((item for item in proxies if item.get('localPort') == port), None)
    if proxy is None:
        if len(proxies) > 1:
            raise ValueError(f'配置文件中未找到本地端口为 {port} 的代理项。')
        proxy = proxies[0]
    local_ip = proxy.get('localIP')
    if local_ip is not None and str(local_ip).strip().lower() not in ('127.0.0.1', 'localhost'):
        raise ValueError(f'配置文件中的本地地址为 {local_ip}，请改为 127.0.0.1。')
    cfg_local_port = proxy.get('localPort')
    if isinstance(cfg_local_port, int) and not isinstance(cfg_local_port, bool) and cfg_local_port != port:
        raise ValueError(f'配置文件中的本地端口为 {cfg_local_port}，与当前本地端口 {port} 不一致，请先改成一致。')
    server_addr = str(data.get('serverAddr', '')).strip()
    remote_port = proxy.get('remotePort')
    proxy_type = str(proxy.get('type', 'tcp')).strip().lower()
    proxy_name = str(proxy.get('name', '')).strip()
    user = data.get('user')
    proxy_names = (proxy_name,) if proxy_name else ()
    if proxy_name and isinstance(user, str) and user:
        proxy_names += (f'{user}.{proxy_name}',)
    if proxy_type == 'tcp' and remote_port is not None:
        if type(remote_port) is not int or not 1 <= remote_port <= 65535:
            raise ValueError('配置文件中的远程端口须在 1 到 65535 之间。')
        if server_addr:
            return natapp_origin(f'http://{server_addr}:{remote_port}'), proxy_names
    return '', proxy_names


def _resolve_tunnel_client(client, port):
    """Validate the client and identify the pickup proxy from its configuration."""
    name = client.name.lower()
    if name == 'natapp.exe':
        config = client.with_name('config.ini')
        if not config.is_file():
            raise ValueError('请将已配置隧道令牌的 config.ini 放到 natapp.exe 同一目录。')
        return 'natapp', [f'-config={config}', '-log=stdout', '-loglevel=INFO'], '', ()
    if name in ('mefrpc.exe', 'frpc.exe'):
        config = _find_mefrp_config(client.parent)
        origin, proxy_names = _inspect_frp_toml(config, port) if config.suffix.lower() == '.toml' else ('', ())
        args = ['-c', str(config), '-n', '--disable-log-color'] if name == 'mefrpc.exe' else ['-c', str(config)]
        return ('mefrp' if name == 'mefrpc.exe' else 'frp'), args, origin, proxy_names
    raise ValueError('请先选择本机的 mefrpc.exe、frpc.exe 或 natapp.exe。')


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
        self.tunnel_kind = ''
        self.tunnel_ready = False
        self.probe_transport_failures = 0
        self.probe_unverified = False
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
        self.client.setPlaceholderText('选择已配置的 mefrpc.exe / frpc.exe / natapp.exe')
        self.client.setAccessibleName('穿透客户端')
        client_row.addWidget(self.client, 1)
        self.browse_client = QPushButton('选择…')
        self.browse_client.clicked.connect(self.select_client)
        client_row.addWidget(self.browse_client)
        config.addRow('穿透客户端', client_row)
        self.address = QLineEdit(address)
        self.address.setPlaceholderText('自动获取，或填 http://地址:端口')
        self.address.setAccessibleName('公网地址')
        self.address.returnPressed.connect(self.start)
        config.addRow('公网地址', self.address)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(port)
        self.port.setAccessibleName('本地端口')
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
        path, _ = QFileDialog.getOpenFileName(self, '选择穿透客户端', self.client.text(), '程序 (*.exe)')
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
        self.status.setText('正在核对穿透隧道…')
        port = self.port.value()
        try:
            if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
                raise ValueError('离线模式不能启动公网领取。')
            client_path = self.client.text().strip()
            optional_address = self.address.text().strip()
            tunnel_kind, launch_args, config_origin, proxy_names = '', [], '', ()
            if client_path:
                client = Path(client_path).resolve()
                if not client.is_file():
                    raise ValueError('请先选择本机的 mefrpc.exe、frpc.exe 或 natapp.exe。')
                tunnel_kind, launch_args, config_origin, proxy_names = _resolve_tunnel_client(client, port)
                self.client.setText(str(client))
            elif not optional_address:
                raise ValueError('点击「选择…」绑定已配置的 mefrpc.exe 或 natapp.exe，以后会自动启动。')
            if tunnel_kind in ('mefrp', 'frp') and '.natappfree.cc' in optional_address.lower():
                optional_address = ''
            address = config_origin or (natapp_origin(optional_address) if optional_address else '')
            if not self.service.pickup_current(self.pickup):
                self.fail('成稿或目标手机设置已变化，请关闭后重新选择手机。', retry=False)
                return
        except (OSError, ValueError) as exc:
            self.fail(str(exc))
            return
        try:
            self.origin = PickupServer(
                self.pickup, lambda: self.service.pickup_current(self.pickup),
                dispatch_counts=self.service.today_account_dispatch_counts, port=port,
            )
        except OSError as exc:
            self.fail(f'无法监听本地端口 {port}。请关掉旧的领取页或测试程序，并核对穿透配置的本地端口。\n{exc}')
            return
        self.set_config_enabled(False)
        self.timer.start()
        if not client_path:
            self.check_tunnel(address, port)
            return
        self.tunnel_kind = tunnel_kind
        self.proxy_names = proxy_names
        client_label = {'natapp': 'NATAPP', 'mefrp': 'ME Frp', 'frp': 'FRP'}[tunnel_kind]
        self.status.setText(f'正在后台启动 {client_label} 隧道…')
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
        process.start(str(client), launch_args)

    def read_tunnel_address(self, process):
        if process is not self.tunnel:
            return
        self.tunnel_output = (self.tunnel_output + bytes(process.readAllStandardOutput()))[-8192:]
        if self.tunnel_kind == 'natapp':
            addresses = NATAPP_FREE_ADDRESS.findall(self.tunnel_output)
            if addresses:
                self.tunnel_address = addresses[-1].decode('ascii')
            return
        text = ANSI_ESCAPE.sub('', self.tunnel_output.decode('utf-8', errors='replace'))

        def matches_proxy(name):
            return not self.proxy_names or name.strip() in self.proxy_names

        matches = [match for match in MEFRP_READY_ADDRESS.findall(text)
                   if matches_proxy(match[1])]
        if matches:
            proto, _, raw_addr = matches[-1]
            raw_addr = raw_addr.strip()
            scheme = 'https://' if proto.strip().lower() == 'https' else 'http://'
            candidate = raw_addr if re.match(r'^https?://', raw_addr, re.I) else scheme + raw_addr
            try:
                address = natapp_origin(candidate)
            except ValueError:
                address = self.fallback_address
            if address and address != (self.tunnel_address or self.fallback_address):
                self.probe_transport_failures = 0
            self.tunnel_address = address
            self.tunnel_ready = bool(address)
        elif self.tunnel_kind == 'frp' and self.fallback_address:
            self.tunnel_ready |= any(
                not (suffix or prefix) or matches_proxy(suffix or prefix)
                for prefix, suffix in FRP_READY.findall(text)
            )

    def tunnel_failed(self, process):
        if process is self.tunnel:
            if self.tunnel_kind in ('mefrp', 'frp'):
                name = 'ME Frp' if self.tunnel_kind == 'mefrp' else 'FRP'
                self.fail(f'{name} 客户端已退出。请核对同目录配置文件、节点状态，以及是否已有同一隧道在运行。')
            else:
                self.fail('NATAPP 已退出。请核对同目录的 config.ini、隧道有效期，以及是否已有同一隧道在运行。')

    def check_tunnel(self, address, port):
        request = QNetworkRequest(QUrl(address + self.origin.probe_path))
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        request.setTransferTimeout(10000)
        reply = self.network.get(request)
        self.probe = reply
        reply.finished.connect(lambda: self.checked_tunnel(reply, address, port))

    def _activate_pickup(self, address, port, *, unverified=False):
        if not self.service.pickup_current(self.pickup):
            self.fail('成稿或目标手机设置已变化，请关闭后重新选择手机。', retry=False)
            return
        self.probe_unverified = unverified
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
            self.fail(f'保存隧道设置失败：{exc}')
            return
        self.address.setText(address)
        self.set_config_enabled(True)
        self.copy.setEnabled(True)
        self.retry.setText('重新生成二维码')
        self.retry.setEnabled(True)
        self.confirm.setEnabled(not self.delivery_confirmed)
        self.tick()

    def checked_tunnel(self, reply, address, port):
        if reply is not self.probe:
            return
        self.probe = None
        err = reply.error()
        http_status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        body = bytes(reply.readAll())
        valid = (err == QNetworkReply.NoError and http_status == 200 and body == self.origin.probe_value)
        reply.deleteLater()
        expected_address = (self.tunnel_address or self.fallback_address) if self.tunnel is not None else address
        if address != expected_address:
            return
        if http_status is not None:
            self.probe_transport_failures = 0
        if not valid:
            if self.tunnel is not None:
                if (self.tunnel_kind in ('mefrp', 'frp') and self.tunnel_ready
                        and http_status is None and err != QNetworkReply.NoError
                        and self.tunnel.state() != QProcess.NotRunning):
                    self.probe_transport_failures += 1
                    if self.probe_transport_failures >= 2:
                        self._activate_pickup(expected_address, port, unverified=True)
                return
            self.fail(f'公网地址未连到本次领取页。请确认穿透客户端已在线，填写正确的公网地址（如 http://地址:端口），'
                      f'并确认转发到 127.0.0.1:{port}。')
            return
        self._activate_pickup(address, port, unverified=False)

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
                    self.fail('隧道暂未连通。请核对隧道状态、本地端口和同目录配置文件；'
                              '自定义域名可填写公网地址后再试。')
                    return
                fallback_delay = 4 if self.tunnel_kind == 'natapp' else 2
                address = self.tunnel_address or (self.fallback_address if elapsed >= fallback_delay else '')
                if address and self.probe is None:
                    self.check_tunnel(address, self.port.value())
            return
        # The HTTP handler verifies file contents before serving each request.
        if not self.service.pickup_current(self.pickup, verify=False):
            self.fail('成稿或目标手机设置已变化，请关闭后重新选择手机。', retry=False)
            return
        minutes, seconds = divmod(ceil(self.origin.remaining()), 60)
        if self.probe_unverified:
            self.status.setText(
                f'隧道已启动（本机网络拦截了高位端口自检，请用手机流量扫码验证；如需本机直连，请在软路由/代理将节点 IP 设为直连）。\n'
                f'手机领取完成后，点击确认分发即可关闭领取页。链接剩余 {minutes:02d}:{seconds:02d}'
            )
            return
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
        self.tunnel_kind = ''
        self.tunnel_ready = False
        self.probe_transport_failures = 0
        self.probe_unverified = False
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
