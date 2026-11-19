"""Standalone Windows trial for receiving a sample note over a Quick Tunnel."""

import base64
import io
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import ttk

import qrcode


COPY = '扫码领取测试\n\n这是一段用来测试手机跨网复制的示例文案。\n#扫码测试 #图片下载'
TUNNEL_URL = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com(?=\s|$)')
FOLDER = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
SAMPLE_FOLDER = 'qr_receive_samples'


def receive_page(count):
    images = ''.join(
        f'<figure><img src="image/{index}" alt="测试图 {index}">'
        f'<a href="download/{index}" download>下载原图 {index}</a></figure>'
        for index in range(1, count + 1)
    )
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>领取测试笔记</title>
<style>
:root {{ color: #172a23; background: #eff5f1; font: 16px/1.55 system-ui, sans-serif; }}
body {{ margin: 0 auto; padding: 24px 16px; max-width: 560px; }}
h1 {{ margin: 0 0 16px; font-size: 1.75rem; }}
section, figure {{ margin: 0; border-radius: 12px; background: white; padding: 12px; }}
section {{ margin-top: 12px; }}
textarea {{ width: 100%; min-height: 8rem; padding: 8px; box-sizing: border-box; font: inherit; }}
a, button {{ display: grid; place-items: center; width: 100%; min-height: 44px; border: 0;
 border-radius: 8px; background: #165843; color: white; font: inherit; text-decoration: none; }}
button {{ margin-top: 8px; }} p {{ margin: 12px 0; }}
.images {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }}
figure {{ padding: 6px; }}
figure a {{ font-size: .875rem; }}
@media (max-width: 340px) {{
 .images {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
}}
img {{ display: block; width: 100%; aspect-ratio: 3 / 4; object-fit: contain;
 margin-bottom: 8px; border-radius: 8px; }}
</style></head><body>
<h1>领取测试笔记</h1>
<button id="downloadAll" type="button">一键下载全部 · {count} 张原图</button>
<p id="downloadStatus" role="status">图片会逐张下载。浏览器若询问是否允许下载多个文件，请选允许。</p>
<div class="images">{images}</div>
<section>
<label for="copy">测试文案</label>
<textarea id="copy" readonly>{COPY}</textarea>
<button id="copyButton" type="button">一键复制文案</button>
<div id="status" role="status"></div>
</section>
<script>
const copy = document.querySelector('#copy');
const status = document.querySelector('#status');
const downloadAll = document.querySelector('#downloadAll');
const downloadStatus = document.querySelector('#downloadStatus');
downloadAll.addEventListener('click', async () => {{
  const links = [...document.querySelectorAll('.images a[download]')];
  downloadAll.disabled = true;
  downloadStatus.textContent = '正在逐张发起下载…';
  for (const link of links) {{
    link.click();
    await new Promise(resolve => setTimeout(resolve, 650));
  }}
  downloadStatus.textContent = '已发起下载。请在「下载」中确认文件，缺少的图片可单独补下。';
  downloadAll.disabled = false;
}});
document.querySelector('#copyButton').addEventListener('click', async () => {{
  try {{
    await navigator.clipboard.writeText(copy.value);
    status.textContent = '文案已复制';
  }} catch {{
    copy.focus();
    copy.select();
    status.textContent = '请长按文本并选择「复制」';
  }}
}});
</script>
</body></html>'''.encode('utf-8')


def make_server(token):
    prefix = f'/note/{token}/'
    samples = sorted(path for path in (FOLDER / SAMPLE_FOLDER).glob('*.jpg')
                     if re.fullmatch(r'[A-Za-z0-9_.-]+', path.name))
    if not samples:
        raise FileNotFoundError('程序目录缺少测试图片。')
    routes = {prefix: ('text/html; charset=utf-8', receive_page(len(samples)), None)}
    for index, path in enumerate(samples, start=1):
        data = path.read_bytes()
        routes[f'{prefix}image/{index}'] = ('image/jpeg', data, None)
        routes[f'{prefix}download/{index}'] = ('image/jpeg', data, path.name)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The link contains the access token.

        def do_GET(self):
            self.respond(send_body=True)

        def do_HEAD(self):
            self.respond(send_body=False)

        def respond(self, *, send_body):
            entry = routes.get(self.path)
            if entry is None:
                self.send_error(404)
                return
            content_type, data, filename = entry
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store, no-transform')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if filename:
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.end_headers()
            if send_body:
                self.wfile.write(data)

    return ThreadingHTTPServer(('127.0.0.1', 0), Handler), prefix


def read_tunnel_output(process, events):
    address = None
    with process.stdout as output:
        for line in output:
            match = TUNNEL_URL.search(line)
            if match:
                address = match.group()
            if address and 'Registered tunnel connection' in line:
                events.put(address)
                address = None


class Trial:
    def __init__(self, root):
        self.root = root
        self.server = None
        self.process = None
        self.url = ''
        self.qr = None
        root.title('扫码领取测试')
        root.state('zoomed')
        root.protocol('WM_DELETE_WINDOW', self.close)

        panel = ttk.Frame(root, padding=24)
        panel.place(relx=0.5, rely=0.46, anchor='center')
        ttk.Label(panel, text='扫码领取测试', font=('Microsoft YaHei UI', 21, 'bold')).pack()
        ttk.Label(panel, text='原图逐张下载测试').pack(pady=(8, 18))
        controls = ttk.Frame(panel)
        controls.pack()
        self.start_button = ttk.Button(controls, text='生成测试二维码', command=self.start)
        self.start_button.pack(side='left', padx=4, ipady=5)
        self.copy_button = ttk.Button(controls, text='复制领取链接', command=self.copy, state='disabled')
        self.copy_button.pack(side='left', padx=4, ipady=5)
        self.stop_button = ttk.Button(controls, text='停止分享', command=self.stop, state='disabled')
        self.stop_button.pack(side='left', padx=4, ipady=5)
        self.preview = ttk.Label(panel, anchor='center')
        self.preview.pack(pady=14)
        self.status = ttk.Label(panel, text='点击生成后，用手机流量扫码。', wraplength=440, justify='center')
        self.status.pack()
        self.start_button.focus_set()

    def start(self):
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            self.status.configure(text='离线模式不能启动公网隧道。')
            return
        try:
            self.server, self.prefix = make_server(secrets.token_urlsafe(24))
            server = self.server
            threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
            self.process = subprocess.Popen(
                [str(FOLDER / 'cloudflared.exe'), 'tunnel', '--config', str(FOLDER / 'qr_receive_tunnel.yml'),
                 '--no-autoupdate', '--url', f'http://127.0.0.1:{server.server_port}'],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                cwd=FOLDER,
            )
        except OSError as error:
            self.stop(f'启动失败。请确认程序目录完整。\n{error}')
            return
        self.events = queue.SimpleQueue()
        self.deadline = time.monotonic() + 45
        threading.Thread(target=read_tunnel_output, args=(self.process, self.events), daemon=True).start()
        self.start_button.state(['disabled'])
        self.stop_button.state(['!disabled'])
        self.status.configure(text='正在建立 Cloudflare 临时连接…')
        self.poll(self.process)

    def poll(self, process):
        if process is not self.process:
            return
        if process.poll() is not None:
            self.stop(f'Cloudflare 连接已退出（{process.returncode}），可重新生成。')
            return
        if not self.url:
            try:
                address = self.events.get_nowait()
            except queue.Empty:
                if time.monotonic() >= self.deadline:
                    self.stop('连接 Cloudflare 超时。请检查电脑网络后重试。')
                    return
            else:
                self.url = address + self.prefix
                with io.BytesIO() as output:
                    qrcode.make(self.url, box_size=6).save(output, format='PNG')
                    self.qr = tk.PhotoImage(data=base64.b64encode(output.getvalue()))
                self.preview.configure(image=self.qr)
                self.copy_button.state(['!disabled'])
                self.status.configure(text='请关闭手机 Wi-Fi，用流量扫码。测试期间请保持此窗口打开。')
        self.root.after(150, self.poll, process)

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.url)
        self.status.configure(text='链接已复制。测试期间请保持此窗口打开。')

    def stop(self, message='分享已停止，点击可重新生成二维码。'):
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.url = ''
        self.preview.configure(image='')
        self.qr = None
        self.start_button.state(['!disabled'])
        self.copy_button.state(['disabled'])
        self.stop_button.state(['disabled'])
        self.status.configure(text=message)

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    Trial(root)
    root.mainloop()
