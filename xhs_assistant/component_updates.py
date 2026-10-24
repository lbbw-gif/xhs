"""Pinned component identity and read-only upstream release/commit notifications."""
import json
import math
import re
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from .library import sha
from .storage import write_json
from .media_network import MediaServiceError, response_json

REPOSITORY = 'https://github.com/guillaumemeyer/watermarks-remover'
API = 'https://api.github.com/repos/guillaumemeyer/watermarks-remover'
BASELINE = '81d808d5d71bb22a02b1bdc3df293a2d93422778'
# Exact shipped v9 package, verified locally; renamed or replaced files are not assumed identical.
LEGACY = {'ImageMarkCleaner.exe':'9a2cbcf27b16e14b369458e233e59bd738039e2f4d7c35a9d481bf40faf10b07',
    '_internal/backend-manifest.json':'715e75f0f905f64665cddd380c68466e516cc2d84cc33e404413562d914aef38',
    '_internal/engine_scripts/ctrlregen_batch.py':'cc2adbe2b3c0bf8ad31829423d93733bb2fe2224b8d5efd565b8e731eed10dd2'}


def version(value):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', value or '')
    if not match:
        raise ValueError('版本号无法比较。')
    return tuple(map(int, match.groups()))


def identify(executable):
    path = Path(executable)
    if not executable or not path.is_file():
        return {'known':False, 'message':'未配置处理程序'}
    try:
        manifest = path.parent/'component-manifest.json'
        if manifest.is_file():
            value = json.loads(manifest.read_text(encoding='utf-8-sig'))
            if value['repository'] != REPOSITORY or not re.fullmatch('[0-9a-f]{40}',value['commit']):
                raise ValueError()
            version(value['upstream_version'])
            files = value['files']
            if not isinstance(files,dict) or path.name not in files or '_internal/engine_scripts/ctrlregen_batch.py' not in files:
                raise ValueError()
            for relative,digest in files.items():
                target = (path.parent/relative).resolve()
                if not target.is_relative_to(path.parent.resolve()) or not re.fullmatch('[0-9a-f]{64}',digest) or sha(target) != digest:
                    raise ValueError()
            return {'known':True,'upstream_version':value['upstream_version'], 'commit':value['commit'],
                    'tool_version':str(value.get('tool_version','未声明')),'message':'已核对组件清单与文件哈希'}
        if path.name == 'ImageMarkCleaner.exe' and all(sha(path.parent/name)==digest for name,digest in LEGACY.items()):
            return {'known':True,'upstream_version':'0.7.0','commit':BASELINE,'tool_version':'9.0',
                    'message':'已核对原 v9 组件文件哈希'}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {'known':False,'message':'版本未知：组件清单缺失或与实际文件不符'}


class GitHubSettings:
    """Optional credential, stored separately from public update caches and backups."""
    def __init__(self, root):
        self.path = Path(root)/'github-settings.json'

    def load(self):
        if not self.path.exists(): return ''
        from .ai_settings import crypt
        try:
            value = json.loads(self.path.read_text(encoding='utf-8-sig'))
            token = crypt(value['token_encrypted'], decrypt=True)
            return self.validate(token)
        except Exception:
            raise ValueError('GitHub Token 配置无法读取，请重新填写并保存；未改用匿名请求。') from None

    @staticmethod
    def validate(token):
        if not isinstance(token,str): raise ValueError('GitHub Token 格式无效。')
        token = token.strip()
        if token and (len(token)>512 or not re.fullmatch(r'[!-~]+',token)):
            raise ValueError('GitHub Token 不能包含空格、换行或中文，请粘贴完整令牌。')
        return token

    def save(self, token):
        from .ai_settings import crypt
        token = self.validate(token)
        write_json(self.path, {'token_encrypted':crypt(token)})


def github_error(response, authenticated=False):
    """Interpret public API limits without exposing server bodies or shared IPs."""
    status = response.status_code
    headers = response.headers
    primary = status in (403,429) and headers.get('X-RateLimit-Remaining') == '0'
    limited = status == 429 or primary
    if status == 403 and not limited:
        try:
            body = response_json(response)
            message = str(body.get('message','')).lower() if isinstance(body,dict) else ''
            limited = any(term in message for term in ('rate limit','abuse detection'))
        except MediaServiceError:
            pass
    if not limited:
        if status == 401:
            return MediaServiceError('GitHub HTTP 401：Token 无效或已过期，请在处理设置重新填写；未自动改用匿名请求。', 'permission')
        return MediaServiceError(f'GitHub HTTP {status}：接口请求被拒绝或服务暂不可用；网页可访问不代表 API 请求可用。未判定为无更新。', 'network')
    waits = [60]
    now = time.time()
    for name in ('Retry-After','X-RateLimit-Reset'):
        raw = headers.get(name)
        if raw is None: continue
        try:
            seconds = float(raw) - (now if name == 'X-RateLimit-Reset' else 0)
        except (TypeError,ValueError):
            try: seconds = parsedate_to_datetime(raw).timestamp()-now if name == 'Retry-After' else 0
            except (TypeError,ValueError,OverflowError): continue
        if math.isfinite(seconds): waits.append(max(0,math.ceil(seconds)))
    delay = max(waits)
    reason = ('认证 API 请求额度已用完' if authenticated else '匿名 API 请求额度已用完') if primary else 'API 请求触发限流'
    return MediaServiceError(f'GitHub HTTP {status}：{reason}。浏览器访问 GitHub 网页不使用同一 API 额度；本次未判定为无更新。', 'rate_limit', delay)


def fetch_updates(identity, cached=None, session=None, token='', include_source=True):
    import requests
    cached = cached or {}
    token = GitHubSettings.validate(token)
    if not identity.get('known'):
        raise MediaServiceError('当前工具版本未知，无法判断上游是否领先；请核对组件清单。', 'identity')
    owned = session is None
    session = session or requests.Session()
    entries = dict(cached.get('http',{}))
    def get(part, optional=False):
        old = entries.get(part,{})
        headers = {'Accept':'application/vnd.github+json','User-Agent':'XHS-Assistant-Component-Updates'}
        if token: headers['Authorization'] = 'Bearer '+token
        if old.get('etag'): headers['If-None-Match'] = old['etag']
        with session.get(API+part, headers=headers,timeout=10,allow_redirects=False,stream=True) as response:
            if response.status_code == 304 and 'value' in old:
                return old['value']
            if optional and response.status_code == 404:
                return None
            if response.status_code != 200:
                raise github_error(response,authenticated=bool(token))
            value = response_json(response)
            entries[part] = {'etag':response.headers.get('ETag',''), 'value':value}
            return value
    try:
        release = get('/releases/latest',optional=True)
        release_new = False
        tag = ''
        if release is not None:
            if not isinstance(release,dict) or release.get('draft') is not False or release.get('prerelease') is not False:
                raise MediaServiceError('上游正式发布信息异常，暂时无法检查。')
            tag = release.get('tag_name','')
            try: release_new = version(tag) > version(identity['upstream_version'])
            except (ValueError,TypeError): raise MediaServiceError('上游版本号无法比较，需核对。', 'identity') from None
        if not include_source:
            return {'checked':time.time(),'head':None,'release':tag,'source_new':False,
                    'source_checked':False,'release_new':release_new,'ahead':0,'http':entries}
        head = get('/commits/HEAD')
        latest = head.get('sha') if isinstance(head,dict) else None
        if not isinstance(latest,str) or not re.fullmatch('[0-9a-f]{40}',latest):
            raise MediaServiceError('上游提交返回异常，暂时无法检查。')
        source_new = False
        ahead = 0
        if latest != identity['commit']:
            comparison = get('/compare/'+identity['commit']+'...'+latest)
            status = comparison.get('status') if isinstance(comparison,dict) else None
            ahead = comparison.get('ahead_by') if isinstance(comparison,dict) else None
            if status not in ('ahead','identical','behind') or type(ahead) is not int or ahead < 0:
                raise MediaServiceError('上游与本地历史分叉或无法比较，需核对兼容性。', 'identity')
            source_new = status == 'ahead' and ahead > 0
        return {'checked':time.time(),'head':latest,'release':tag,'source_new':source_new,
                'source_checked':True,'release_new':release_new,'ahead':ahead,'http':entries}
    except requests.RequestException:
        raise MediaServiceError('网络请求未完成，暂时无法检查；未判定为无更新。', 'network') from None
    finally:
        if owned: session.close()


class ComponentUpdates:
    def __init__(self, root):
        self.path = Path(root)/'component-updates.json'

    def load(self):
        try:
            value=json.loads(self.path.read_text(encoding='utf-8-sig'))
            return value if isinstance(value,dict) else {}
        except (OSError,ValueError): return {}

    def due(self):
        attempted=self.load().get('attempted',0)
        return not self.cooldown() and (not isinstance(attempted,(int,float)) or time.time()-attempted >= 86400)

    def cooldown(self):
        value = self.load().get('rate_limit',{})
        until = value.get('until',0) if isinstance(value,dict) else 0
        return max(0,math.ceil(until-time.time())) if isinstance(until,(int,float)) and math.isfinite(until) else 0

    def failure(self, error):
        if error.get('kind') != 'rate_limit': return
        value = self.load()
        value['rate_limit'] = {'message':error['message'], 'until':time.time()+error['retry_after']}
        write_json(self.path,value)

    def credential_changed(self, token):
        # A newly configured credential uses an account quota, not the old IP quota.
        # Keep secondary and authenticated limits intact, including when clearing a token.
        value = self.load()
        if token and '匿名 API 请求额度已用完' in value.get('rate_limit',{}).get('message',''):
            value.pop('rate_limit',None)
            write_json(self.path,value)

    def cooldown_text(self):
        value = self.load().get('rate_limit',{})
        if not isinstance(value,dict) or not value: return ''
        try: when = datetime.fromtimestamp(value['until']).strftime('%m-%d %H:%M:%S')
        except (KeyError,ValueError,OverflowError,OSError,TypeError): return ''
        suffix = f'可手动重试时间（本机时间）：{when}；等待期间不重复请求。' if self.cooldown() else '等待已结束，可点击「立即检查」手动重试。'
        return value['message']+'\n'+suffix

    def mark_attempt(self):
        value = self.load()
        value['attempted'] = time.time()
        write_json(self.path,value)

    def accept(self, identity, result):
        value = self.load()
        seen = value.get('seen',[])
        targets = []
        if result['release_new']: targets.append('release:'+result['release'])
        notify = any(t not in seen for t in targets)
        value.update(identity=identity,result=result,seen=list(dict.fromkeys(seen+targets))[-200:])
        value.pop('rate_limit',None)
        write_json(self.path,value)
        return notify

    def cached(self):
        return self.load().get('result',{})


def update_text(identity, result=None):
    if not identity.get('known'): return identity['message']
    text = f"工具 {identity['tool_version']} · 上游 {identity['upstream_version']} · 提交 {identity['commit'][:12]}"
    if result:
        from datetime import datetime
        text += '\n最后成功检查：'+datetime.fromtimestamp(result['checked']).strftime('%Y-%m-%d %H:%M')
        if result['release_new']: text += '\n上游正式新版：'+result['release']+'（需适配后替换工具）'
        elif result.get('release'): text += '\n未发现正式新版；最新正式发布：'+result['release']+'。'
        else: text += '\n未找到上游正式发布；未判定有新版。'
        if result['source_new']: text += f"\n源码参考：比集成基线多 {result['ahead']} 次提交（不作为升级提醒）。"
    return text
