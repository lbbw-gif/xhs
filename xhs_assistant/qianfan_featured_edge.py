"""Native mailbox for the featured-note task. The browser never opens the business database."""
from datetime import datetime, timedelta
import json
import os
import re
import subprocess
import sys

from . import qianfan_edge as edge
from .qianfan import BEIJING
from .storage import write_json

JOB_FILE = 'featured-job.json'
KIND = 'featured_notes'
ID = re.compile(r'[a-f0-9]{32}')
PRODUCT_ID = re.compile(r'[a-f0-9]{24}')
IDLE_SECONDS = 120
METHODS = frozenset(('featured_next', 'featured_heartbeat', 'featured_intent', 'featured_outcome', 'featured_finish'))


def read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def path(root, run_id, suffix):
    return root / f'featured-{run_id}-{suffix}'


def current(root):
    job = read(root / JOB_FILE)
    if job and ID.fullmatch(str(job.get('id', ''))):
        return job
    return None


def active(root, job):
    if not job or path(root, job['id'], 'finish.json').exists():
        return False
    try:
        deadline = datetime.fromisoformat(job['expires'])
        heartbeat = path(root, job['id'], 'progress.json')
        if heartbeat.exists():
            touched = datetime.fromtimestamp(heartbeat.stat().st_mtime, BEIJING)
            deadline = max(deadline, touched + timedelta(seconds=IDLE_SECONDS))
        return datetime.now(BEIJING) < deadline
    except (OSError, TypeError, ValueError, OverflowError):
        return False


def pending(root, extension, binding):
    job = current(root)
    if not job or job.get('extension') != extension or job.get('binding') != binding or not edge.valid_binding(binding):
        return None
    return job if active(root, job) else None


def enqueue(ledger_input, settings):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('离线模式禁止连接真实 Edge 检查精选笔记。')
    extension = str(settings.get('extension') or '')
    binding = settings.get('binding')
    if not re.fullmatch('[a-p]{32}', extension) or not edge.valid_binding(binding):
        raise ValueError('请先在「商品笔记 → 配置 Edge」中配置扩展 ID 和绑定码。')
    root = edge.mailbox()
    root.mkdir(parents=True, exist_ok=True)
    if active(root, current(root)):
        raise ValueError('已有精选笔记任务，请等待它结束。')
    if getattr(sys, 'frozen', False) or edge._source_bridge_enabled():
        edge.ensure_registered(extension)
    job = {
        **ledger_input, 'kind': KIND, 'extension': extension, 'binding': binding,
        'expires': (datetime.now(BEIJING) + timedelta(seconds=IDLE_SECONDS)).isoformat(),
    }
    write_json(root / JOB_FILE, job)
    try:
        if not edge.listener_active(root, extension, binding):
            executable, profile = settings.get('edge'), settings.get('profile')
            if not executable or not profile:
                raise ValueError('请先在「商品笔记 → 配置 Edge」中配置 Edge 路径和个人配置目录。')
            subprocess.Popen([executable, '--profile-directory=' + profile], shell=False)
    except (OSError, ValueError):
        release(root, job['id'])
        raise
    return job


def stop(root, run_id):
    path(root, run_id, 'stop').touch()


def release(root, run_id):
    job = current(root)
    if job and job['id'] == run_id:
        (root / JOB_FILE).unlink(missing_ok=True)
    for suffix in ('claim', 'stop', 'progress.json'):
        path(root, run_id, suffix).unlink(missing_ok=True)
    for marker in root.glob(f'featured-{run_id}-*-submitted'):
        marker.unlink(missing_ok=True)


def events(root, run_id):
    for phase in ('intent', 'outcome'):
        for file in sorted(root.glob(f'featured-{run_id}-*-{phase}.json')):
            value = read(file)
            if value is not None:
                yield phase, value, file
    file = path(root, run_id, 'finish.json')
    value = read(file)
    if value is not None:
        yield 'finish', value, file


def request(root, extension, binding, message):
    job = pending(root, extension, binding)
    method = message.get('method')
    if job is None:
        return {'accepted': False, 'cancelled': True} if method != 'featured_next' else {}
    run_id = job['id']
    stopped = path(root, run_id, 'stop').exists()
    if method == 'featured_next':
        if stopped:
            write_json(path(root, run_id, 'finish.json'), {'status': 'stopped', 'reason': '已停止。'})
            return {}
        try:
            with path(root, run_id, 'claim').open('x', encoding='utf-8'):
                pass
        except FileExistsError:
            return {}
        return {key: value for key, value in job.items() if key not in ('extension', 'binding', 'expires')}
    if message.get('id') != run_id:
        return {'accepted': False, 'cancelled': True}
    value = message.get('event')
    if not isinstance(value, dict):
        return {'accepted': False, 'cancelled': stopped}
    if method == 'featured_heartbeat':
        write_json(path(root, run_id, 'progress.json'), value)
    elif method == 'featured_finish':
        if value.get('status') not in ('done', 'stopped', 'failed'):
            return {'accepted': False}
        write_json(path(root, run_id, 'finish.json'), value)
    else:
        product = value.get('product_id', '')
        if not isinstance(product, str) or not PRODUCT_ID.fullmatch(product):
            return {'accepted': False, 'cancelled': stopped}
        if method == 'featured_intent' and stopped:
            return {'accepted': False, 'cancelled': True}
        phase = 'intent' if method == 'featured_intent' else 'outcome'
        file = path(root, run_id, f'{product}-{phase}.json')
        # A repeated write intent must never authorize a second submit.
        if phase == 'intent':
            marker = path(root, run_id, f'{product}-submitted')
            try:
                with marker.open('x', encoding='utf-8'):
                    pass
            except FileExistsError:
                return {'accepted': False, 'cancelled': stopped}
        if phase == 'outcome' and value.get('status') not in ('added', 'empty', 'selected', 'review', 'partial'):
            return {'accepted': False, 'cancelled': stopped}
        write_json(file, value)
        write_json(path(root, run_id, 'progress.json'), {'message': '正在检查商品精选笔记…'})
    return {'accepted': True, 'cancelled': stopped}
