"""Serve one confirmed note through an explicitly started temporary tunnel."""

from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import quote
import os
import re
import sys


PICKUP_SECONDS = 60 * 60
TUNNEL_ADDRESS = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com(?=\s|$)')
CLOUDFLARED_SHA256 = '341deda3db5ec498a0482254d6c38c0b7cf01a30c37bb5dd95d2216d08955e35'


def tunnel_program():
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'cloudflare' / 'cloudflared.exe'
    return Path(__file__).resolve().parent.parent / 'build/qr-receive-cloudflare/cloudflared.exe'


def tunnel_command(directory, port):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('离线模式不能启动公网隧道。')
    program = tunnel_program()
    if not program.is_file():
        raise ValueError('程序目录缺少 Cloudflare 隧道组件，请使用完整的程序目录。')
    config = directory / 'cloudflared.yml'
    config.write_text('loglevel: info\n', encoding='utf-8')
    return str(program), ['tunnel', '--config', str(config), '--no-autoupdate',
                          '--url', f'http://127.0.0.1:{port}']


def verify_tunnel_program():
    with tunnel_program().open('rb') as source:
        from hashlib import file_digest
        return file_digest(source, sha256).hexdigest() == CLOUDFLARED_SHA256


def receive_page(pickup, nonce):
    copy = '\n\n'.join(part for part in (pickup.title, pickup.body) if part)
    product = ''
    if pickup.product_id:
        product = f'''<section>
<label for="product">商品 ID</label><input id="product" type="text" readonly value="{escape(pickup.product_id)}">
<button type="button" data-copy="product">复制商品 ID</button>
</section>'''
    images = ''.join(
        f'<figure><img src="preview/{index}" loading="lazy" alt="第 {index} 张成稿图片">'
        f'<a href="download/{index}" download>下载第 {index} 张</a></figure>'
        for index, _ in enumerate(pickup.files, 1)
    )
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>领取笔记</title>
<style nonce="{nonce}">
body {{ background: #f2f5f3; color: #172b24; font: 16px/1.55 system-ui, sans-serif;
  max-width: 580px; padding: 20px 16px 32px; margin: auto; }}
h1 {{ font-size: 1.4rem; overflow-wrap: anywhere; }}
section, figure {{ margin: 0 0 12px; padding: 12px; border-radius: 10px; background: white; }}
label, textarea, input {{ display: block; }}
textarea, input {{ box-sizing: border-box; width: 100%; padding: 8px; font: inherit;
  border: 1px solid #687b71; border-radius: 6px; }}
a, button {{ display: grid; place-items: center; box-sizing: border-box; width: 100%;
  min-height: 44px; margin-top: 8px; border: 0; border-radius: 8px;
  color: #fff; background: #155740; font: inherit; text-decoration: none; cursor: pointer; }}
button:disabled {{ background: #50625a; }}
.images {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }}
img {{ display: block; width: 100%; aspect-ratio: 3 / 4; object-fit: contain; }}
</style></head><body>
<h1>{escape(pickup.title) or '领取笔记'}</h1>
<button id="downloadAll" type="button">一键下载全部 · {len(pickup.files)} 张</button>
<p id="downloadStatus" role="status">浏览器若询问是否允许下载多个文件，请选择允许。</p>
<div class="images">{images}</div>
<section>
<label for="copy">标题、正文和话题</label><textarea id="copy" rows="9" readonly>{escape(copy)}</textarea>
<button type="button" data-copy="copy">复制文案</button>
</section>
{product}
<p id="copyStatus" role="status"></p>
<script nonce="{nonce}">
const downloadAll = document.querySelector('#downloadAll');
const downloadStatus = document.querySelector('#downloadStatus');
downloadAll.addEventListener('click', async () => {{
  downloadAll.disabled = true;
  downloadStatus.textContent = '正在逐张发起下载…';
  for (const link of document.querySelectorAll('.images a[download]')) {{
    link.click();
    await new Promise(resolve => setTimeout(resolve, 650));
  }}
  downloadStatus.textContent = '已发起下载，请在浏览器的下载列表中确认。缺少的图片可单独补下。';
  downloadAll.disabled = false;
}});
for (const button of document.querySelectorAll('[data-copy]')) {{
  button.addEventListener('click', async () => {{
    const field = document.getElementById(button.dataset.copy);
    const status = document.querySelector('#copyStatus');
    try {{
      await navigator.clipboard.writeText(field.value);
      status.textContent = '已复制';
    }} catch {{
      field.focus();
      field.select();
      status.textContent = '请长按选中文字并复制。';
    }}
  }});
}}
</script></body></html>'''.encode('utf-8')


class PickupServer:
    def __init__(self, pickup, is_current, *, clock=monotonic, lifetime=PICKUP_SECONDS):
        self.clock = clock
        self.deadline = clock() + lifetime
        self.reason = ''
        self.stopped = Event()
        self.lock = Lock()
        self.prefix = '/note/' + token_urlsafe(24) + '/'
        nonce = token_urlsafe(18)
        page = receive_page(pickup, nonce)
        routes = {}
        for index, path in enumerate(pickup.files, 1):
            routes[self.prefix + f'preview/{index}'] = (path, False)
            routes[self.prefix + f'download/{index}'] = (path, True)

        class Handler(BaseHTTPRequestHandler):
            def log_message(handler, *_):
                pass

            def do_HEAD(handler):
                handler.respond(False)

            def do_GET(handler):
                handler.respond(True)

            def respond(handler, send_body):
                entry = routes.get(handler.path)
                if entry is None and handler.path != self.prefix:
                    handler.send_error(404)
                    return
                try:
                    if self.remaining() <= 0:
                        self.revoke('领取链接已过期。')
                    if not self.stopped.is_set() and not is_current():
                        self.revoke('成稿或手机实况格式已变化，请重新生成二维码。')
                    with self.lock:
                        if self.stopped.is_set():
                            handler.send_error(410)
                            return
                        data = page if entry is None else entry[0].read_bytes()
                except Exception:
                    self.revoke('领取内容已无法校验，请重新生成二维码。')
                    handler.send_error(410)
                    return
                try:
                    handler.send_response(200)
                    handler.send_header('Cache-Control', 'no-store, no-transform')
                    handler.send_header('Referrer-Policy', 'no-referrer')
                    handler.send_header('X-Content-Type-Options', 'nosniff')
                    handler.send_header('Content-Type', 'text/html; charset=utf-8' if entry is None else 'image/jpeg')
                    handler.send_header('Content-Length', str(len(data)))
                    handler.send_header('Content-Security-Policy',
                                        f"default-src 'none'; img-src 'self'; script-src 'nonce-{nonce}'; "
                                        f"style-src 'nonce-{nonce}'; frame-ancestors 'none'; base-uri 'none'")
                    if entry and entry[1]:
                        filename = entry[0].name
                        handler.send_header('Content-Disposition',
                                            f'attachment; filename="{filename}"; filename*=UTF-8\'\'{quote(filename)}')
                    handler.end_headers()
                    if send_body:
                        for offset in range(0, len(data), 64 * 1024):
                            if self.stopped.is_set() or self.remaining() <= 0:
                                return
                            handler.wfile.write(data[offset:offset + 64 * 1024])
                except OSError:
                    pass  # The phone may cancel or retry a download.

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()

    @property
    def port(self):
        return self.server.server_port

    def remaining(self):
        return max(0, self.deadline - self.clock())

    def revoke(self, reason=''):
        with self.lock:
            if not self.stopped.is_set():
                self.reason = reason
                self.stopped.set()

    def close(self):
        self.revoke()
        self.server.shutdown()
        self.server.server_close()
