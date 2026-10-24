"""Official provenance checks: separate from processing and bound to immutable assets."""
import hashlib
import json
import math
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from .library import rows, now, encode, sha
from .storage import write_json
from .ai_settings import crypt
from .media_network import MediaServiceError, run_network, response_json

ENDPOINT = 'https://api.openai.com/v1/content_provenance_checks'
DEFAULTS = {'enabled': False, 'api_key': '', 'timeout': 90}
STATES = {'queued': '排队', 'running': '检测中', 'completed': '完成', 'failed': '失败',
          'interrupted': '中断', 'cancelled': '已停止'}
VALIDATION = {'trusted': '可信', 'valid': '有效', 'invalid': '无效', 'not_present': '未提供'}


class ProvenanceSettings:
    def __init__(self, root):
        self.path = Path(root)/'provenance-settings.json'

    def load(self, decrypt=True):
        value = dict(DEFAULTS)
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding='utf-8-sig'))
            value.update(enabled=raw.get('enabled', False), timeout=raw.get('timeout', 90))
            if type(value['enabled']) is not bool or type(value['timeout']) is not int or not 10 <= value['timeout'] <= 300:
                raise ValueError('检测配置无效，请在处理设置重新保存。')
            if decrypt:
                value['api_key'] = crypt(raw.get('key_encrypted', ''), decrypt=True)
            else:
                value['configured'] = bool(raw.get('key_encrypted'))
        return value

    def save(self, value):
        if type(value['enabled']) is not bool or type(value['timeout']) is not int or not 10 <= value['timeout'] <= 300:
            raise ValueError('单张检测总超时须为 10～300 秒。')
        key = value['api_key'].strip()
        if value['enabled'] and not key:
            raise ValueError('启用自动检测前请填写 OpenAI 官方 API Key。')
        write_json(self.path, {'enabled': value['enabled'], 'timeout': value['timeout'], 'key_encrypted': crypt(key)})


def parse_result(root):
    if not isinstance(root, dict) or root.get('object') != 'content_provenance_check':
        raise MediaServiceError('检测结果类型不符，未取得完整结果。', 'response')
    created = root.get('created_at')
    if type(created) not in (int, float) or not math.isfinite(created) or not 0 <= created <= 253402214400 or not isinstance(root.get('results'), list):
        raise MediaServiceError('检测结果缺少时间或结果列表。', 'response')
    results = {}
    for entry in root['results']:
        if not isinstance(entry, dict) or entry.get('type') not in ('c2pa', 'synthid'):
            raise MediaServiceError('检测结果含未知信号类型。', 'response')
        kind = entry['type']
        if kind in results or entry.get('outcome') not in ('detected', 'not_detected'):
            raise MediaServiceError('检测结果重复或状态不完整。', 'response')
        result = {'outcome': entry['outcome']}
        for field in ('model', 'generated_at') + (('issuer',) if kind == 'c2pa' else ()):
            value = entry.get(field)
            if value is not None and (not isinstance(value, str) or len(value) > 1000):
                raise MediaServiceError('检测结果字段格式异常。', 'response')
            result[field] = value
        if kind == 'c2pa':
            if entry.get('validation_state') not in VALIDATION:
                raise MediaServiceError('C2PA 凭证状态不完整。', 'response')
            result['validation_state'] = entry['validation_state']
            if result['outcome']=='detected' and result['validation_state'] not in ('trusted','valid'):
                raise MediaServiceError('C2PA 检出与凭证状态不一致，结果不完整。','response')
        results[kind] = result
    if set(results) != {'c2pa', 'synthid'}:
        raise MediaServiceError('图片检测缺少 C2PA 或 SynthID 结果；未补作未检出。', 'response')
    return {'created_at': root['created_at'], **results}


def check_file(path, digest, config, session=None):
    from PIL import Image
    import requests
    path = Path(path)
    if not path.is_file() or not 0 < path.stat().st_size <= 50*1024*1024:
        raise MediaServiceError('图片不存在或超过 50 MiB，未上传。')
    data = path.read_bytes()
    if not 0 < len(data) <= 50*1024*1024:
        raise MediaServiceError('图片超过 50 MiB，未上传。')
    if hashlib.sha256(data).hexdigest() != digest:
        raise MediaServiceError('送检图片已变化，未上传。')
    with Image.open(BytesIO(data)) as image:
        media = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}.get(image.format)
        image.verify()
    if not media:
        raise MediaServiceError('仅支持 PNG、JPEG、WebP，未转换或上传。')
    owned = session is None
    session = session or requests.Session()
    try:
        response = session.post(ENDPOINT, headers={'Authorization': 'Bearer '+config['api_key']},
            files={'file': ('image'+{'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[media], data, media)},
            timeout=config['timeout'], allow_redirects=False, stream=True)
        with response:
            status = response.status_code
            if status != 200:
                kind = 'permission' if status in (401,403,404) else 'rate_limit' if status == 429 else 'file'
                hints = {400:'图片不受支持或被服务拒绝', 401:'请核对官方 API Key', 403:'请核对组织权限',
                         404:'当前组织无此接口访问权限', 429:'请求限流，请稍后手动继续'}
                delay = 0
                if status == 429:
                    from email.utils import parsedate_to_datetime
                    import time
                    raw = response.headers.get('Retry-After', '')
                    try: delay = max(0, int(raw))
                    except ValueError:
                        try: delay = max(0, int(parsedate_to_datetime(raw).timestamp()-time.time()))
                        except (ValueError, TypeError, OverflowError, IndexError): delay = 60
                raise MediaServiceError(f'HTTP {status}：'+hints.get(status, '检测请求未完成')+'；未自动重试。', kind, delay)
            return parse_result(response_json(response))
    except requests.RequestException:
        raise MediaServiceError('网络请求未完成；服务方是否已受理无法确定，未自动重试。', 'network') from None
    finally:
        if owned: session.close()


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS provenance_checks (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
        version_id TEXT REFERENCES image_versions(id) ON DELETE CASCADE,
        asset_id TEXT NOT NULL REFERENCES assets(id), digest TEXT NOT NULL,
        processing_job TEXT REFERENCES image_jobs(id) ON DELETE SET NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','running','completed','failed','interrupted','cancelled')),
        result TEXT NOT NULL, message TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS provenance_version ON provenance_checks(draft_id,version_id,asset_id)')


class Provenance:
    def __init__(self, library):
        self.library = library
        self.db = library.db
        self.settings = ProvenanceSettings(library.root)

    def records(self, draft):
        return self.library.query('SELECT * FROM provenance_checks WHERE draft_id=? ORDER BY rowid DESC', (draft,))

    def enqueue(self, track, draft, asset, version=None, job=None, automatic=False, retry=False):
        settings = self.settings.load()
        if not settings['api_key'] or (automatic and not settings['enabled']):
            if automatic: return None
            raise ValueError('请先在处理设置中配置 OpenAI 官方检测密钥。')
        def save(c):
            if not c.execute('SELECT 1 FROM drafts WHERE id=? AND track_id=?', (draft,track)).fetchone():
                raise ValueError('笔记不属于当前赛道。')
            if version:
                if not c.execute('''SELECT 1 FROM image_versions v JOIN image_slots s ON s.id=v.slot_id
                    WHERE v.id=? AND v.asset_id=? AND s.draft_id=?''', (version,asset,draft)).fetchone():
                    raise ValueError('图片版本与笔记不匹配。')
            elif not c.execute('SELECT 1 FROM image_slots WHERE draft_id=? AND source_asset_id=?', (draft,asset)).fetchone():
                raise ValueError('参考图片不属于当前笔记。')
            if job and not c.execute("SELECT 1 FROM image_jobs WHERE id=? AND draft_id=? AND output_version=? AND state='succeeded'",(job,draft,version)).fetchone():
                raise ValueError('处理记录与检测版本不匹配。')
            old = rows(c, '''SELECT * FROM provenance_checks WHERE draft_id=? AND version_id IS ? AND asset_id=?
                          ORDER BY rowid DESC LIMIT 1''', (draft,version,asset))
            if old and (old[0]['state'] in ('queued','running','completed') or not retry):
                return old[0]['id']
            digest = rows(c, 'SELECT sha256 FROM assets WHERE id=?', (asset,))[0]['sha256']
            key = uuid4().hex
            c.execute('INSERT INTO provenance_checks VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (key,draft,version,asset,digest,job,'queued','{}','等待检测',now(),now()))
            return key
        with self.library.lock:
            return self.db.submit(save).result()

    def automatic(self, processing_job):
        found = self.library.query('''SELECT j.*,d.track_id,v.asset_id FROM image_jobs j JOIN drafts d ON d.id=j.draft_id
            JOIN image_versions v ON v.id=j.output_version WHERE j.id=? AND j.state='succeeded' ''', (processing_job,))
        if found:
            item = found[0]
            return self.enqueue(item['track_id'], item['draft_id'], item['asset_id'], item['output_version'], processing_job, automatic=True)

    def pending(self):
        return self.library.query("SELECT * FROM provenance_checks WHERE state='queued' ORDER BY rowid LIMIT 1")

    def run_one(self, key, cancel, runner=run_network):
        def claim(c):
            found = rows(c, "SELECT * FROM provenance_checks WHERE id=? AND state='queued'", (key,))
            if found:
                c.execute("UPDATE provenance_checks SET state='running',message='检测中',updated=? WHERE id=?", (now(),key))
            return found
        found = self.db.submit(claim).result()
        if not found: return None
        item = found[0]
        result = {}
        pause = None
        try:
            config = self.settings.load()
            if not config['api_key']: raise MediaServiceError('检测密钥未配置。', 'permission')
            path = self.library.paths([item['asset_id']])[0]
            if sha(path) != item['digest']: raise MediaServiceError('素材哈希不符，未上传。')
            result = runner('provenance', {'path':str(path),'digest':item['digest'],'config':config}, config['timeout'], cancel)
            # Revalidate even an injected transport; partial/unknown results are never green.
            result = parse_result({'object':'content_provenance_check','created_at':result.get('created_at'),
                'results':[dict(value,type=kind) for kind,value in result.items() if kind in ('c2pa','synthid')]})
            if sha(path) != item['digest']: raise MediaServiceError('检测期间素材变化，结果未采用。')
            state, message = 'completed', '检测完成；结果供人工核对。'
        except Exception as exc:
            state = 'cancelled' if getattr(exc,'kind','') == 'cancelled' else 'failed'
            # Transport errors contain curated text, never raw responses or credentials.
            message = str(exc) if isinstance(exc, MediaServiceError) else '检测未完成（'+type(exc).__name__+'）；未自动重试。'
            result = {}
            if getattr(exc,'kind','') in ('permission','rate_limit'):
                pause = {'kind':exc.kind, 'message':message, 'retry_after':exc.retry_after}
        self.db.submit(lambda c:c.execute('UPDATE provenance_checks SET state=?,result=?,message=?,updated=? WHERE id=?',
            (state,encode(result),message,now(),key))).result()
        return pause

    def stop_pending(self):
        self.db.submit(lambda c:c.execute("UPDATE provenance_checks SET state='cancelled',message='用户停止；未自动重试',updated=? WHERE state='queued'", (now(),))).result()


def summary(record):
    if not record:
        return 'C2PA：未检测 · SynthID：未检测'
    if record['state'] != 'completed':
        return 'C2PA：尚未取得结果 · SynthID：尚未取得结果\n检测：'+STATES[record['state']]+' · '+record['message']
    result = json.loads(record['result'])
    label = {'detected':'检出', 'not_detected':'未检出'}
    c2pa, synthid = result['c2pa'], result['synthid']
    return ('C2PA（OpenAI 信号）：'+label[c2pa['outcome']]+' · 凭证：'+VALIDATION[c2pa['validation_state']]
            +'\nSynthID：'+label[synthid['outcome']])


def matching(records, slot):
    version = slot.get('adopted_version_id')
    return next((r for r in records if r['version_id'] == version and
                 (version is not None or r['asset_id'] == slot.get('source_asset_id'))), None)


def details(record):
    text = summary(record)
    if record:
        from datetime import datetime
        text += '\n检测记录：'+record['updated']+'\n图片 SHA-256：'+record['digest']
        if record['state']=='completed':
            result=json.loads(record['result'])
            text += '\nC2PA 签发方：'+(result['c2pa']['issuer'] or '未提供')
            text += '\n官方检测时间：'+datetime.fromtimestamp(result['created_at']).astimezone().isoformat()
            for signal in ('c2pa','synthid'):
                text += '\n'+signal+' 模型：'+(result[signal]['model'] or '未提供')+' · 生成时间：'+(result[signal]['generated_at'] or '未提供')
    return text
