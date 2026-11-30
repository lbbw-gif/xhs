"""Serve one confirmed note through a loopback-only HTTP server."""

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
import socket
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import quote


PICKUP_SECONDS = 60 * 60
NATAPP_PICKUP_PORT = 18765


def receive_page(pickup, nonce, *, today_dispatch_count=0):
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
.recipient {{ border: 1px solid #b5cfc3; background: #e9f3ee; }}
.recipient dl {{ display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; margin: 0; }}
.recipient dd {{ margin: 0; font-weight: 700; overflow-wrap: anywhere; }}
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
<section class="recipient" aria-label="领取对象">
<dl>
<dt>目标手机</dt><dd>{escape(pickup.account_name)}</dd>
<dt>小红书账号</dt><dd>{escape(pickup.platform_label)}</dd>
<dt>今日分发</dt><dd>{today_dispatch_count:d} 篇</dd>
</dl>
</section>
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
    if (navigator.clipboard?.writeText) {{
      try {{
        await navigator.clipboard.writeText(field.value);
        status.textContent = '已复制';
        return;
      }} catch {{
        // Try selection-based copy if clipboard access was denied.
      }}
    }}
    // NATAPP's free HTTP address does not expose the Clipboard API.
    field.focus();
    field.select();
    field.setSelectionRange(0, field.value.length);
    let copied = false;
    try {{
      copied = document.execCommand('copy');
    }} catch {{
      // Leave the text selected for manual copy.
    }}
    if (copied) button.focus();
    status.textContent = copied ? '已复制' : '请长按选中文字并复制。';
  }});
}}
</script></body></html>'''.encode('utf-8')


class _PickupHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            # Windows SO_REUSEADDR can let two programs bind the same listening port.
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class PickupServer:
    def __init__(self, pickup, is_current, *, dispatch_counts=None, clock=monotonic, lifetime=PICKUP_SECONDS, port=0):
        self.clock = clock
        self.deadline = clock() + lifetime
        self.reason = ''
        self.stopped = Event()
        self.lock = Lock()
        self.prefix = '/note/' + token_urlsafe(24) + '/'
        self.probe_path = '/probe/' + token_urlsafe(24)
        self.probe_value = token_urlsafe(24).encode('ascii')
        nonce = token_urlsafe(18)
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
                if handler.path == self.probe_path:
                    if not self.remaining() or self.stopped.is_set():
                        handler.send_error(410)
                        return
                    handler.send_response(200)
                    handler.send_header('Cache-Control', 'no-store, no-transform')
                    handler.send_header('Content-Length', str(len(self.probe_value)))
                    handler.end_headers()
                    if send_body:
                        try:
                            handler.wfile.write(self.probe_value)
                        except OSError:
                            pass
                    return
                entry = routes.get(handler.path)
                if entry is None and handler.path != self.prefix:
                    handler.send_error(404)
                    return
                try:
                    if self.remaining() <= 0:
                        self.revoke('领取链接已过期。')
                    if not self.stopped.is_set() and not is_current():
                        self.revoke('成稿或目标手机设置已变化，请重新生成二维码。')
                    count = 0
                    if entry is None and dispatch_counts is not None and not self.stopped.is_set():
                        count = dispatch_counts().get(pickup.account_id, 0)
                    with self.lock:
                        if self.stopped.is_set():
                            handler.send_error(410)
                            return
                        data = (receive_page(pickup, nonce, today_dispatch_count=count)
                                if entry is None else entry[0].read_bytes())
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

        self.server = _PickupHTTPServer(('127.0.0.1', port), Handler)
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
