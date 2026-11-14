"""Native Messaging mailbox. Browser processes never open the business database."""
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from uuid import uuid4

from .qianfan import BEIJING
from .storage import write_json

HOST = 'com.xhs_assistant.qianfan'
URL = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods'


def mailbox():
    return Path(os.environ['LOCALAPPDATA']) / 'XhsAssistant' / 'Qianfan'


def register(extension):
    if not re.fullmatch('[a-p]{32}', extension):
        raise ValueError('请输入 Edge 扩展管理页显示的扩展 ID。')
    if not getattr(sys, 'frozen', False):
        raise ValueError('本机消息桥需要使用打包版助手注册。')
    import winreg
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / 'native-host.json'
    write_json(manifest, dict(name=HOST, description='千帆商品笔记本机消息桥',
                              path=sys.executable, type='stdio',
                              allowed_origins=[f'chrome-extension://{extension}/']))
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Edge\NativeMessagingHosts' + chr(92) + HOST) as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, str(manifest))


def host():
    import msvcrt
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.GetStdHandle.restype = ctypes.c_void_p
    source = kernel.GetStdHandle(-10)
    sink = kernel.GetStdHandle(-11)
    if not source or not sink:
        return 1
    stream = os.fdopen(msvcrt.open_osfhandle(source, os.O_BINARY | os.O_RDONLY), 'rb')
    output = os.fdopen(msvcrt.open_osfhandle(sink, os.O_BINARY | os.O_WRONLY), 'wb')
    header = stream.read(4)
    if len(header) != 4:
        return 1
    size = struct.unpack('<I', header)[0]
    if size > 1024 * 1024:
        return 1
    message = json.loads(stream.read(size))
    root = mailbox()
    response = {}
    job_file = root / 'job.json'
    if job_file.exists():
        job = json.loads(job_file.read_text(encoding='utf-8'))
        result_path = root / (job['id'] + '.json')
        if datetime.now(BEIJING) < datetime.fromisoformat(job['expires']) and not result_path.exists():
            if message.get('method') == 'next' and message.get('extension') == job['extension']:
                response = job
            elif message.get('method') == 'result' and message.get('id') == job['id']:
                write_json(result_path, message['result'])
                response = {'accepted': True}
    payload = json.dumps(response, ensure_ascii=False).encode()
    output.write(struct.pack('<I', len(payload)) + payload)
    output.flush()
    return 0


def due(c, moment):
    yesterday = moment.date() - timedelta(days=1)
    today = moment.date().isoformat()
    runs = c.execute('SELECT target,collected,state FROM qianfan_runs ORDER BY id DESC').fetchall()
    attempts = [(target, datetime.fromisoformat(stamp).astimezone(BEIJING), state)
                for target, stamp, state in runs]
    for cutoff in (time(17), time(14), time(12,15), time(0)):
        if moment.time() >= cutoff:
            last = [(stamp, state) for target, stamp, state in attempts if target == yesterday.isoformat()]
            if last and last[0][1] == 'complete' and last[0][0].date().isoformat() == today and last[0][0].time() >= time(12,15):
                break
            if not any(stamp.date() == moment.date() and stamp.time() >= cutoff for stamp, _ in last):
                return yesterday
            break
    return None


def enqueue(target, settings):
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    moment = datetime.now(BEIJING)
    current = root / 'job.json'
    if current.exists():
        existing = json.loads(current.read_text(encoding='utf-8'))
        if moment < datetime.fromisoformat(existing['expires']):
            raise ValueError('已有千帆采集正在进行。')
    job = dict(id=uuid4().hex, target=target.isoformat(), store=settings['store'],
               extension=settings['extension'], history=target < moment.date() - timedelta(days=1),
               expires=(moment + timedelta(minutes=3)).isoformat())
    write_json(current, job)
    try:
        subprocess.Popen([settings['edge'], '--profile-directory=' + settings['profile']], shell=False)
    except OSError:
        release(job)
        raise
    return job


def release(job):
    path = mailbox() / 'job.json'
    if path.exists() and json.loads(path.read_text(encoding='utf-8'))['id'] == job['id']:
        path.unlink()
