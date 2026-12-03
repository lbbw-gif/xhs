"""Native Messaging mailbox. Browser processes never open the business database."""
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from threading import Event, Thread
from time import time as epoch
from uuid import uuid4

from .qianfan import BEIJING
from .storage import write_json

HOST = 'com.xhs_assistant.qianfan'
URL = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods'
AD_URL = 'https://chengfeng.xiaohongshu.com/cf/ad/new-customer-trial/create?type=standard'
AD_MANAGE_URL = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard'
AD_EDIT_URL_TEMPLATE = 'https://chengfeng.xiaohongshu.com/cf/ad/create/{campaign_id}?from=manage'
R2_AD_URL = 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create?marketingDemand=1&from=manage'
R2_AD_MANAGE_URL = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=increment'
R2_AD_EDIT_URL_TEMPLATE = 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/{campaign_id}?from=manage'
AD_JOB_KINDS = ('ad_plan', 'ad_sync_plans', 'ad_append_notes')
PEER_JOB_KINDS = ('peer_collect',)
PEER_SOURCE_URLS = {
    'note_creation': 'https://ark.xiaohongshu.com/app-note/creation',
    'content_square': 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire',
}
RETRY_INTERVAL = timedelta(minutes=30)
# Old, still-connected Native Messaging hosts only read job.json.
JOB_FILE = 'bound-job.json'
AD_JOB_FILE = 'ad-job.json'
AD_RESULT_PREFIX = 'ad-result-'
AD_RESULT_GRACE = timedelta(minutes=2)
PEER_JOB_FILE = 'peer-job.json'
PEER_RESULT_PREFIX = 'peer-result-'
PEER_PROGRESS_PREFIX = 'peer-progress-'
PEER_RESULT_GRACE = timedelta(minutes=2)


def mailbox():
    return Path(os.environ['LOCALAPPDATA']) / 'XhsAssistant' / 'Qianfan'


def valid_binding(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value) is not None


def listener_active(root, extension, binding):
    for marker in root.glob(f'{extension}.{binding}.*.listener'):
        try:
            if epoch() - marker.stat().st_mtime < 4:
                return True
        except FileNotFoundError:
            continue
    return False


def pending(root, extension, binding):
    if not valid_binding(binding):
        return {}
    try:
        job = json.loads((root / JOB_FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if (job['extension'] == extension and job.get('binding') == binding
            and datetime.now(BEIJING) < datetime.fromisoformat(job['expires'])
            and not (root / (job['id'] + '.json')).exists()):
        return job
    return {}


def ad_result_path(root, job_id):
    return root / f'{AD_RESULT_PREFIX}{job_id}.json'


def _read_ad_job(root):
    try:
        job = json.loads((root / AD_JOB_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(job, dict):
        return None
    for key in ('id', 'extension', 'expires'):
        if not isinstance(job.get(key), str) or not job.get(key):
            return None
    return job


def pending_ad(root, extension, binding, *, grace=timedelta(0)):
    if not valid_binding(binding):
        return {}
    job = _read_ad_job(root)
    if not job:
        return {}
    try:
        expires = datetime.fromisoformat(job['expires'])
    except (ValueError, TypeError):
        return {}
    if (job['extension'] == extension and job.get('binding') == binding
            and datetime.now(BEIJING) < expires + grace
            and not ad_result_path(root, job['id']).exists()):
        return job
    return {}


def peer_result_path(root, job_id):
    return root / f'{PEER_RESULT_PREFIX}{job_id}.json'


def peer_progress_path(root, job_id):
    return root / f'{PEER_PROGRESS_PREFIX}{job_id}.json'


def peer_stop_path(root, job_id):
    return root / f'peer-stop-{job_id}'


def _read_peer_job(root):
    try:
        job = json.loads((root / PEER_JOB_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(job, dict):
        return None
    for key in ('id', 'extension', 'expires', 'source'):
        if not isinstance(job.get(key), str) or not job.get(key):
            return None
    return job


def peer_job_expiration(root, job):
    try:
        expires = datetime.fromisoformat(job['expires'])
    except (ValueError, TypeError):
        return None
    idle_timeout = job.get('idle_timeout_seconds')
    if job.get('source') == 'content_square' and job.get('max_items') == 0 and idle_timeout:
        try:
            last_progress = datetime.fromtimestamp(peer_progress_path(root, job['id']).stat().st_mtime, BEIJING)
        except OSError:
            return expires
        return max(expires, last_progress + timedelta(seconds=idle_timeout))
    return expires


def pending_peer(root, extension, binding, *, grace=timedelta(0)):
    if not valid_binding(binding):
        return {}
    job = _read_peer_job(root)
    if not job or job['extension'] != extension or job.get('binding') != binding:
        return {}
    expires = peer_job_expiration(root, job)
    if (expires is not None
            and datetime.now(BEIJING) < expires + grace
            and not peer_result_path(root, job['id']).exists()):
        return job
    return {}


def request(root, extension, binding, message):
    method = message.get('method')
    from . import qianfan_featured_edge as featured
    if method in featured.METHODS:
        return featured.request(root, extension, binding, message)
    if method in ('push_store', 'push_product', 'push_status'):
        return product_request(root, extension, binding, message)
    if method in ('peer_next', 'peer_progress', 'peer_result'):
        grace = PEER_RESULT_GRACE if method == 'peer_result' else timedelta(0)
        peer_job = pending_peer(root, extension, binding, grace=grace)
        if not peer_job:
            if method == 'peer_progress':
                return {'cancelled': True}
            return {}
        if method == 'peer_next':
            return {key: value for key, value in peer_job.items() if key not in ('binding', 'extension')}
        if method == 'peer_progress':
            if message.get('id') != peer_job['id']:
                return {'cancelled': True}
            progress = message.get('progress')
            if isinstance(progress, dict):
                write_json(peer_progress_path(root, peer_job['id']), progress)
            return {'accepted': True, 'cancelled': peer_stop_path(root, peer_job['id']).exists()}
        if method == 'peer_result' and message.get('id') == peer_job['id']:
            result = message.get('result')
            if not isinstance(result, dict):
                return {}
            write_json(peer_result_path(root, peer_job['id']), result)
            return {'accepted': True}
        return {}
    if method in ('ad_next', 'ad_result'):
        grace = AD_RESULT_GRACE if method == 'ad_result' else timedelta(0)
        ad_job = pending_ad(root, extension, binding, grace=grace)
        if not ad_job:
            if method == 'ad_result' and valid_binding(binding):
                existing_job = _read_ad_job(root)
                if (existing_job and existing_job['id'] == message.get('id')
                        and existing_job['extension'] == extension
                        and existing_job.get('binding') == binding
                        and ad_result_path(root, existing_job['id']).exists()):
                    try:
                        expires = datetime.fromisoformat(existing_job['expires'])
                    except (ValueError, TypeError):
                        expires = None
                    if expires and datetime.now(BEIJING) < expires + grace:
                        return {'accepted': True}
            return {}
        if method == 'ad_next':
            # A reconnected extension may ask for the same job before its receipt arrives.
            # Claim submitting jobs across native host processes before sending them to Edge.
            if ad_job.get('submit'):
                claim = root / ('ad-dispatched-' + ad_job['id'])
                try:
                    claim.touch(exist_ok=False)
                except FileExistsError:
                    return {}
                if pending_ad(root, extension, binding).get('id') != ad_job['id']:
                    claim.unlink(missing_ok=True)
                    return {}
            return {key: value for key, value in ad_job.items() if key not in ('binding', 'extension')}
        if method == 'ad_result' and message.get('id') == ad_job['id']:
            result = message.get('result')
            if not isinstance(result, dict):
                return {}
            write_json(ad_result_path(root, ad_job['id']), result)
            return {'accepted': True}
        return {}
    job = pending(root, extension, binding)
    if not job:
        return {}
    if method == 'next':
        return {key: value for key, value in job.items() if key not in ('binding', 'extension')}
    if method == 'result' and message.get('id') == job['id']:
        write_json(root / (job['id'] + '.json'), message['result'])
        return {'accepted': True}
    return {}


def product_inbox(root, extension, binding):
    if not valid_binding(binding) or not re.fullmatch('[a-p]{32}', extension or ''):
        raise ValueError('请先绑定千帆 Edge 扩展。')
    identity = sha256(f'{extension}.{binding}'.encode('ascii')).hexdigest()[:32]
    return root / 'product-push' / identity


def source_python_executable():
    current = Path(sys.executable)
    if current.name.lower() == 'pythonw.exe':
        sibling = current.with_name('python.exe')
        if sibling.is_file():
            return str(sibling)
    return str(current)


def source_bridge_command(root=None):
    return (root or mailbox()) / 'native-host.cmd'


def bridge_program(root=None):
    if getattr(sys, 'frozen', False):
        return sys.executable
    return str(source_bridge_command(root))


def _source_bridge_enabled():
    return (
        not getattr(sys, 'frozen', False)
        and os.environ.get('XHS_ENABLE_SOURCE_BRIDGE') == '1'
        and os.environ.get('XHS_OFFLINE_SERVICES') != '1'
        and 'pytest' not in sys.modules
    )


def _source_bridge_cmd_content():
    main_script = Path(__file__).resolve().parents[1] / 'main.py'
    return f'@echo off\r\nchcp 65001 >nul 2>nul\r\n"{source_python_executable()}" "{main_script}" %*\r\n'


def _write_source_bridge_cmd(root):
    cmd_path = source_bridge_command(root)
    cmd_path.write_bytes(_source_bridge_cmd_content().encode('utf-8'))
    return str(cmd_path)


def owns_product_bridge(root, extension):
    manifest = root / 'native-host.json'
    if not getattr(sys, 'frozen', False):
        if not manifest.is_file():
            return True
        try:
            registered = json.loads(manifest.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return False
        return (registered.get('path') == bridge_program(root)
                and registered.get('allowed_origins') == [f'chrome-extension://{extension}/'])
    try:
        registered = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (registered.get('path') == sys.executable
            and registered.get('allowed_origins') == [f'chrome-extension://{extension}/'])


def product_request(root, extension, binding, message):
    from .qianfan_products import validate

    method = message['method']
    key = message.get('id', '')
    if method != 'push_store' and not valid_binding(key):
        return {'state': 'failed', 'error': '推送编号无效。'}
    inbox = product_inbox(root, extension, binding)
    receipt = inbox / f'{key}.result'
    queued = inbox / f'{key}.request'

    def read_receipt():
        try:
            return json.loads(receipt.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None

    try:
        if not owns_product_bridge(root, extension):
            return {'state': 'unavailable', 'error': '请在当前助手里重新确认千帆扩展绑定。'}
        result = read_receipt()
        if result is not None:
            return result
        if queued.is_file():
            return {'state': 'queued'}
        # The desktop writes the receipt before removing the request.
        result = read_receipt()
        if result is not None:
            return result
        if method == 'push_status':
            return {'state': 'unknown', 'error': '暂未查到推送结果，再次推送可继续确认。'}
        ready = inbox / 'ready.json'
        if not ready.is_file() or epoch() - ready.stat().st_mtime > 20:
            return {'state': 'unavailable', 'error': '请打开新版小红书助手并确认千帆扩展已绑定。'}
        target = json.loads(ready.read_text(encoding='utf-8'))
        if getattr(sys, 'frozen', False):
            if target.get('program') != sys.executable:
                return {'state': 'unavailable', 'error': '正在切换推送接收程序，请稍后再推送。'}
        elif (root / 'native-host.json').is_file() and target.get('program') and target.get('program') != bridge_program(root):
            return {'state': 'unavailable', 'error': '正在切换推送接收程序，请稍后再推送。'}
        if method == 'push_store':
            return {'state': 'ready', 'store': target['store']}
        if message.get('store') != target['store']:
            return {'state': 'failed', 'error': '当前千帆店铺与助手绑定的店铺不一致。'}
        product_id, name, images = validate(message.get('product'))
        write_json(queued, {'target': target['target'], 'product': {'id': product_id, 'name': name, 'images': images}})
        return {'state': 'queued'}
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        return {'state': 'unknown', 'error': str(exc)}
    except ValueError as exc:
        return {'state': 'failed', 'error': str(exc)}


def send(output, response):
    payload = json.dumps(response, ensure_ascii=False).encode()
    output.write(struct.pack('<I', len(payload)) + payload)
    output.flush()


def subscribe(root, extension, binding, source_fd, output):
    from . import qianfan_featured_edge as featured

    stopped = Event()

    def wait_for_disconnect():
        try:
            os.read(source_fd, 1)
        except OSError:
            pass
        finally:
            stopped.set()

    Thread(target=wait_for_disconnect, daemon=True).start()
    marker = root / f'{extension}.{binding}.{uuid4().hex}.listener'
    last_job = None
    last_ad_job = None
    last_peer_job = None
    last_featured_job = None
    try:
        while not stopped.is_set():
            marker.touch()
            job = pending(root, extension, binding)
            if job and job['id'] != last_job:
                send(output, {'id': job['id']})
                last_job = job['id']
            ad_job = pending_ad(root, extension, binding)
            if ad_job and ad_job['id'] != last_ad_job:
                send(output, {'id': ad_job['id'], 'kind': ad_job.get('kind', 'ad_plan')})
                last_ad_job = ad_job['id']
            peer_job = pending_peer(root, extension, binding)
            if peer_job and peer_job['id'] != last_peer_job:
                send(output, {'id': peer_job['id'], 'kind': 'peer_collect', 'source': peer_job.get('source', '')})
                last_peer_job = peer_job['id']
            featured_job = featured.pending(root, extension, binding)
            if featured_job and featured_job['id'] != last_featured_job:
                send(output, {'id': featured_job['id'], 'kind': featured.KIND})
                last_featured_job = featured_job['id']
            stopped.wait(0.5)
    finally:
        marker.unlink(missing_ok=True)


def register(extension):
    if not re.fullmatch('[a-p]{32}', extension):
        raise ValueError('请输入 Edge 扩展管理页显示的扩展 ID。')
    import winreg
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    host_path = sys.executable if getattr(sys, 'frozen', False) else _write_source_bridge_cmd(root)
    manifest = root / 'native-host.json'
    write_json(manifest, dict(name=HOST, description='千帆商品笔记本机消息桥',
                              path=host_path, type='stdio',
                              allowed_origins=[f'chrome-extension://{extension}/']))
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Edge\NativeMessagingHosts' + chr(92) + HOST) as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, str(manifest))


def ensure_registered(extension):
    root = mailbox()
    expected_path = bridge_program(root)
    try:
        registered = json.loads((root / 'native-host.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        registered = {}
    cmd_ok = True
    if not getattr(sys, 'frozen', False):
        cmd_path = source_bridge_command(root)
        try:
            cmd_ok = cmd_path.is_file() and cmd_path.read_bytes() == _source_bridge_cmd_content().encode('utf-8')
        except OSError:
            cmd_ok = False
    if (
        not cmd_ok
        or registered.get('path') != expected_path
        or registered.get('allowed_origins') != [f'chrome-extension://{extension}/']
    ):
        register(extension)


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
    # Chromium allows up to 64 MiB from the extension to the host.
    if size > 64 * 1024 * 1024:
        return 1
    message = json.loads(stream.read(size))
    root = mailbox()
    extension = message.get('extension')
    binding = message.get('binding')
    if (not isinstance(extension, str) or not re.fullmatch('[a-p]{32}', extension)
            or sys.argv[1:2] != [f'chrome-extension://{extension}/'] or not valid_binding(binding)):
        send(output, {})
        return 0
    if message.get('method') == 'subscribe':
        subscribe(root, extension, binding, stream.fileno(), output)
        return 0
    send(output, request(root, extension, binding, message))
    return 0


def due(c, moment, retry_after=None):
    """Use the current app session's cooldown and the ledger's completed runs."""
    moment = moment.astimezone(BEIJING)
    refresh = datetime.combine(moment.date(), time(12), tzinfo=BEIJING)
    if moment < refresh or (retry_after is not None and moment < retry_after):
        return None

    yesterday = moment.date() - timedelta(days=1)
    completed = c.execute("SELECT collected FROM qianfan_runs WHERE target=? AND state='complete'", (yesterday.isoformat(),))
    if any(datetime.fromisoformat(stamp) >= refresh for stamp, in completed):
        return None
    return yesterday


def enqueue(target, settings):
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    extension = settings['extension']
    binding = settings.get('binding')
    if not valid_binding(binding):
        raise ValueError('请在指定 Edge 用户目录的千帆扩展选项中复制绑定码，并重新配置采集。')
    if not re.fullmatch('[a-p]{32}', extension):
        raise ValueError('请输入 Edge 扩展管理页显示的扩展 ID。')
    moment = datetime.now(BEIJING)
    current = root / JOB_FILE
    if current.exists():
        existing = json.loads(current.read_text(encoding='utf-8'))
        if moment < datetime.fromisoformat(existing['expires']):
            raise ValueError('已有千帆采集正在进行。')
    if getattr(sys, 'frozen', False) or _source_bridge_enabled():
        ensure_registered(extension)
    job = dict(id=uuid4().hex, target=target.isoformat(), store=settings['store'],
               extension=extension, binding=binding, history=target < moment.date() - timedelta(days=1),
               includeNormal=True,
               expires=(moment + timedelta(minutes=3)).isoformat())
    write_json(current, job)
    try:
        if not listener_active(root, extension, binding):
            subprocess.Popen([settings['edge'], '--profile-directory=' + settings['profile']], shell=False)
    except OSError:
        release(job)
        raise
    return job


def release(job):
    path = mailbox() / JOB_FILE
    if path.exists() and json.loads(path.read_text(encoding='utf-8'))['id'] == job['id']:
        path.unlink()


def _enqueue_ad_mailbox_job(kind, body, settings, *, timeout_seconds):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('离线模式禁止连接真实 Edge 执行乘风推广任务。')
    if kind not in AD_JOB_KINDS:
        raise ValueError(f'不支持的推广任务类型：{kind}')
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    extension = settings.get('extension', '')
    binding = settings.get('binding')
    if not valid_binding(binding):
        raise ValueError('请在「商品笔记 → 配置 Edge」中先配置 Edge 扩展绑定码。')
    if not re.fullmatch('[a-p]{32}', extension):
        raise ValueError('请输入 Edge 扩展管理页显示的扩展 ID。')
    moment = datetime.now(BEIJING)
    current = root / AD_JOB_FILE
    existing = _read_ad_job(root)
    if existing:
        try:
            existing_expires = datetime.fromisoformat(existing['expires'])
        except (ValueError, TypeError):
            existing_expires = None
        if existing_expires and moment < existing_expires and not ad_result_path(root, existing['id']).exists():
            raise ValueError('已有推广任务正在 Edge 中执行，请等待当前任务完成。')
    if getattr(sys, 'frozen', False) or _source_bridge_enabled():
        ensure_registered(extension)
    job = dict(
        id=uuid4().hex,
        kind=kind,
        **body,
        extension=extension,
        binding=binding,
        expires=(moment + timedelta(seconds=timeout_seconds)).isoformat(),
    )
    write_json(current, job)
    try:
        if not listener_active(root, extension, binding):
            edge_exe = str(settings.get('edge') or '').strip()
            profile = str(settings.get('profile') or '').strip()
            if not edge_exe or not profile:
                raise ValueError('请在「商品笔记 → 配置 Edge」中先配置 Edge 路径与配置文件。')
            subprocess.Popen([edge_exe, '--profile-directory=' + profile], shell=False)
    except (OSError, ValueError):
        release_ad_plan(job)
        raise
    return job


def enqueue_ad_plan(payload, settings):
    items = payload.get('items') or []
    total_notes = sum(len(item.get('note_ids') or []) for item in items if isinstance(item, dict))
    timeout_seconds = min(1800, max(600, 360 + total_notes * 6))
    return _enqueue_ad_mailbox_job(
        'ad_plan',
        {
            'plan_id': payload['plan_id'],
            'plan_name': payload['plan_name'],
            'bid': payload.get('bid', ''),
            'config': payload['config'],
            'items': items,
            'submit': bool(payload.get('submit')),
        },
        settings,
        timeout_seconds=timeout_seconds,
    )


def enqueue_ad_sync(settings, *, scope='standard'):
    if scope not in ('standard', 'r2'):
        raise ValueError(f'不支持的同步范围：{scope}')
    return _enqueue_ad_mailbox_job(
        'ad_sync_plans',
        {'scope': scope},
        settings,
        timeout_seconds=180,
    )


def enqueue_ad_append(payload, settings):
    remote_plan_id = str(payload.get('remote_plan_id') or '').strip()
    if not remote_plan_id:
        raise ValueError('缺少目标线上计划 ID。')
    if not re.fullmatch(r'\d{1,32}', remote_plan_id):
        raise ValueError('目标线上计划 ID 无效。')
    delivery_mode = str(payload.get('delivery_mode') or '托管plus').strip()
    is_r2 = delivery_mode == '全域推广'
    items = payload.get('items') or []
    total_notes = sum(len(item.get('note_ids') or []) for item in items if isinstance(item, dict))
    timeout_seconds = min(1800, max(600, 360 + total_notes * 6))
    raw_url = str(payload.get('edit_url') or '').strip()
    if is_r2:
        if raw_url and re.fullmatch(
            rf'https://chengfeng\.xiaohongshu\.com/cf/ad/r2/create/{re.escape(remote_plan_id)}(?:$|[/?#]).*',
            raw_url,
        ):
            edit_url = raw_url
        else:
            edit_url = R2_AD_EDIT_URL_TEMPLATE.format(campaign_id=remote_plan_id)
    elif raw_url and re.fullmatch(
        rf'https://chengfeng\.xiaohongshu\.com/cf/ad/create/{re.escape(remote_plan_id)}(?:$|[/?#]).*',
        raw_url,
    ):
        edit_url = raw_url
    else:
        edit_url = AD_EDIT_URL_TEMPLATE.format(campaign_id=remote_plan_id)
    return _enqueue_ad_mailbox_job(
        'ad_append_notes',
        {
            'plan_id': payload['plan_id'],
            'remote_plan_id': remote_plan_id,
            'plan_name': str(payload.get('plan_name') or '').strip(),
            'delivery_mode': delivery_mode,
            'edit_url': edit_url,
            'items': items,
            'pin_comment_component': bool(payload.get('pin_comment_component')),
            'submit': bool(payload.get('submit')),
        },
        settings,
        timeout_seconds=timeout_seconds,
    )


def release_ad_plan(job):
    root = mailbox()
    existing = _read_ad_job(root)
    if existing and existing.get('id') == job.get('id'):
        try:
            (root / AD_JOB_FILE).unlink(missing_ok=True)
            (root / ('ad-dispatched-' + existing['id'])).unlink(missing_ok=True)
        except OSError:
            pass


def enqueue_peer_collect(source_key, settings, *, timeout_seconds=300, max_items=None):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
        raise ValueError('离线模式禁止连接真实 Edge 执行批量采集任务。')
    if source_key not in PEER_SOURCE_URLS:
        raise ValueError(f'暂不支持自动采集该入口：{source_key}')
    if source_key == 'content_square':
        max_items = 0 if max_items is None else max_items
        if type(max_items) is not int or max_items < 0:
            raise ValueError('内容广场采集上限应为非负整数。')
        if max_items:
            timeout_seconds = max(timeout_seconds, 300, min(900, 180 + max_items))
    root = mailbox()
    root.mkdir(parents=True, exist_ok=True)
    extension = str(settings.get('extension') or '').strip()
    binding = settings.get('binding')
    if not valid_binding(binding):
        raise ValueError('请先在「笔记运营 → 商品笔记 → 配置 Edge」或此处配置 Edge 扩展绑定码。')
    if not re.fullmatch('[a-p]{32}', extension):
        raise ValueError('请输入 Edge 扩展管理页显示的扩展 ID。')
    moment = datetime.now(BEIJING)
    current = root / PEER_JOB_FILE
    existing = _read_peer_job(root)
    if existing:
        existing_expires = peer_job_expiration(root, existing)
        if existing_expires and moment < existing_expires and not peer_result_path(root, existing['id']).exists():
            raise ValueError('已有批量采集任务正在 Edge 中执行，请等待当前任务完成或点击停止。')
    if getattr(sys, 'frozen', False) or _source_bridge_enabled():
        ensure_registered(extension)
    job = dict(
        id=uuid4().hex,
        kind='peer_collect',
        source=source_key,
        url_prefix=PEER_SOURCE_URLS[source_key],
        extension=extension,
        binding=binding,
        expires=(moment + timedelta(seconds=timeout_seconds)).isoformat(),
    )
    if source_key == 'content_square':
        job['max_items'] = max_items
        if not max_items:
            job['idle_timeout_seconds'] = timeout_seconds
    write_json(current, job)
    try:
        if not listener_active(root, extension, binding):
            edge_exe = str(settings.get('edge') or '').strip()
            profile = str(settings.get('profile') or '').strip()
            if not edge_exe or not profile:
                raise ValueError('请先配置 Edge 路径与个人配置目录。')
            subprocess.Popen([edge_exe, '--profile-directory=' + profile], shell=False)
    except (OSError, ValueError):
        release_peer_collect(job)
        raise
    return job


def read_peer_progress(job_id):
    path = peer_progress_path(mailbox(), job_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def read_peer_result(job_id):
    path = peer_result_path(mailbox(), job_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def release_peer_collect(job):
    root = mailbox()
    existing = _read_peer_job(root)
    if existing and existing.get('id') == job.get('id'):
        try:
            (root / PEER_JOB_FILE).unlink(missing_ok=True)
        except OSError:
            pass
    job_id = job.get('id') if isinstance(job, dict) else None
    if job_id:
        try:
            peer_progress_path(root, job_id).unlink(missing_ok=True)
            peer_stop_path(root, job_id).unlink(missing_ok=True)
        except OSError:
            pass
