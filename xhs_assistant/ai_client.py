"""Small OpenAI-compatible text adapter; one request per field, no automatic retries."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from .copywriting import LABELS

DEFAULT_CONFIG = {'base_url': 'https://api.siliconflow.cn/v1', 'model': 'deepseek-ai/DeepSeek-V3.2',
                  'api_key': '', 'json_mode': False, 'temperature': None, 'timeout': 90}


def endpoint(base):
    base = base.strip().rstrip('/')
    parsed = urlsplit(base)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError('API 地址需为 HTTP(S) 地址，不要在地址里填写密钥、查询参数或账号密码。')
    return base if base.lower().endswith('/chat/completions') else base+'/chat/completions'


def validate_config(config, require_key=True):
    endpoint(config['base_url'])
    if require_key and not config.get('api_key', '').strip(): raise ValueError('请先在 AI 设置中填写 API Key。')
    if not config.get('model', '').strip(): raise ValueError('请填写模型名称。')
    if not 10 <= config['timeout'] <= 300: raise ValueError('超时需在 10～300 秒之间。')
    if config['temperature'] is not None and not 0 <= config['temperature'] <= 2:
        raise ValueError('温度需在 0～2 之间，或关闭该参数。')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatClient:
    def __init__(self, config, opener=None):
        validate_config(config)
        self.config = dict(config)
        self.opener = opener or build_opener(NoRedirect())

    def rewrite(self, field, original, rule, product):
        label = LABELS[field]
        if field=='topics':
            from .content_policies import topic_rule
            rule=topic_rule(rule)
        context = {k: product.get(k, '') for k in ('name', 'features', 'specs')}
        user = (f'目标商品资料（空白表示未知）：{json.dumps(context, ensure_ascii=False)}\n'
                f'本次仅改写：{label}\n原{label}：{original}\n\n'
                f'只返回严格 JSON，不要 Markdown，仅包含本次字段：{{"{field}":"改写结果"}}。不要返回其他字段。')
        payload = {'model': self.config['model'], 'messages': [
            {'role': 'system', 'content': rule}, {'role': 'user', 'content': user}]}
        if self.config['json_mode']: payload['response_format'] = {'type': 'json_object'}
        if self.config['temperature'] is not None: payload['temperature'] = self.config['temperature']
        req = Request(endpoint(self.config['base_url']), data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Authorization': 'Bearer '+self.config['api_key'], 'Content-Type': 'application/json'}, method='POST')
        try:
            with self.opener.open(req, timeout=self.config['timeout']) as response:
                raw = response.read(4_000_001)
        except HTTPError as exc:
            exc.close()
            hints = {401: '请核对密钥', 403: '请核对模型权限', 429: '余额或请求限额不足，请检查服务商',
                     400: '服务商拒绝了请求，请在接口配置中核对完整模型名称，或重新导入可用配置'}
            raise ValueError(f'API 返回 HTTP {exc.code}：'+hints.get(exc.code, '请核对服务商地址与状态')+'。未自动重试。') from None
        except TimeoutError:
            raise ValueError(f'网络请求超时（{self.config["timeout"]} 秒）；服务商是否已受理无法确定；未自动重试。') from None
        except (URLError, OSError):
            raise ValueError('网络请求未完成，服务商是否已受理无法确定；未自动重试。') from None
        if len(raw) > 4_000_000: raise ValueError('返回内容过大，未采用。')
        try:
            root = json.loads(raw)
            choice = root['choices'][0]
            if choice.get('finish_reason') not in (None, 'stop'): raise ValueError()
            content = choice['message']['content']
            if not isinstance(content, str): raise ValueError()
            start, end = content.find('{'), content.rfind('}')
            if start < 0 or end < start: raise ValueError()
            result = json.loads(content[start:end+1])
            if not isinstance(result, dict) or set(result) != {field} or not isinstance(result[field], str) or not result[field].strip():
                raise ValueError()
            return result[field]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ValueError(f'{label}结果不完整、为空或字段格式不符，未采用。') from None
