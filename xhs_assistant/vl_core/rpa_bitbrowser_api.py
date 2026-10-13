"""Reconstructed from VL.6.5.6, original lines 21-570. Not functionally tested.

See evidence/disassembly/util_common.function_rpa.rpa_bitbrowser_api.dis.txt.
The first-page-only list and nested limiter acquisition are original behavior.
Importing this module makes no requests; calling API functions does.
"""
from functools import wraps
import threading
import time
import requests

API_RETRY_DELAYS = (0.0, 0.8, 1.6)


def _short_error(e):
    return str(e).replace('\n', ' ').strip()


def _safe_api_error(error):
    text = _short_error(error)
    if text.startswith('HTTP '):
        return text.split(':', 1)[0]
    if isinstance(error, requests.Timeout):
        return '接口请求超时'
    if isinstance(error, requests.ConnectionError):
        return '无法连接本地浏览器服务'
    return '本地浏览器接口调用异常'


def _response_error(sys_logger, action, response):
    status_code = getattr(response, 'status_code', '未知')
    if sys_logger:
        sys_logger.debug('[RPA-API-DEBUG] %s原始响应（HTTP %s）：%s',
                         action, status_code, getattr(response, 'text', ''))
    return f'HTTP {status_code}'


def _log_retry(sys_logger, action, attempt, max_attempts, error):
    if sys_logger:
        sys_logger.debug('[RPA-API-DEBUG] %s失败，准备重试 %s/%s，原始错误：%s',
                         action, attempt + 1, max_attempts, _short_error(error))
        sys_logger.warning(f'⚠️ {action}失败，准备重试 {attempt + 1}/{max_attempts}：{_safe_api_error(error)}')


class RateLimiter:
    def __init__(self, max_requests=5, time_window=1.0, sys_logger=None):
        self.max_requests = max_requests
        self.time_window = time_window
        self.tokens = max_requests
        self.last_reset = time.time()
        self.lock = threading.Lock()
        self.request_count = 0
        self.sys_logger = sys_logger

    def _log(self, message):
        if self.sys_logger:
            self.sys_logger.debug(message)

    def _check_and_reset(self):
        now = time.time()
        elapsed = now - self.last_reset
        if elapsed >= self.time_window:
            old_tokens = self.tokens
            self.tokens = self.max_requests
            self.last_reset = now
            self._log(f'[{int(now)}] 🔄 令牌重置: {old_tokens} → {self.max_requests} (新一秒开始)')
            return True
        return False

    def acquire(self, timeout=None):
        self.request_count += 1
        request_id = self.request_count
        start_time = time.time()
        wait_start = time.time()
        while True:
            with self.lock:
                self._check_and_reset()
                if self.tokens >= 1:
                    self.tokens -= 1
                    current_second = int(time.time())
                    wait_time = time.time() - wait_start
                    if wait_time > 0.01:
                        self._log(f'[{current_second}] ✅ 请求#{request_id} 获取令牌成功 (等待{wait_time:.3f}秒) | 剩余令牌: {self.tokens}')
                    else:
                        self._log(f'[{current_second}] ✅ 请求#{request_id} 获取令牌成功 | 剩余令牌: {self.tokens}')
                    return True
            if timeout is not None and time.time() - start_time >= timeout:
                self._log(f'[{int(time.time())}] ❌ 请求#{request_id} 获取令牌超时')
                return False
            time.sleep(0.01)

    def release(self):
        # The original only logs completion; it does not return a token.
        with self.lock:
            self._log(f'[{int(time.time())}] ⬅️  请求完成，当前剩余令牌: {self.tokens}')


_rate_limiter = None


def set_rate_limiter(rate_limiter):
    global _rate_limiter
    _rate_limiter = rate_limiter


def rate_limited(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        global _rate_limiter
        if _rate_limiter is None:
            _rate_limiter = RateLimiter(max_requests=5, time_window=1.0)
        if not _rate_limiter.acquire(timeout=30):
            raise RuntimeError('获取API请求令牌超时，请检查请求频率')
        try:
            return func(*args, **kwargs)
        except Exception as e:
            if '请求频繁' in str(e) or 'rate limit' in str(e).lower():
                time.sleep(0.2)
                return func(*args, **kwargs)
            raise
    return wrapper


@rate_limited
def check_bitbrowser_port(port):
    try:
        resp = requests.post(f'http://127.0.0.1:{port}/health', json={}, timeout=3)
        if resp.status_code == 200 and resp.json().get('success'):
            return True
        return False
    except:  # Original catches all exceptions in the health check.
        return False


@rate_limited
def get_concise_browser_list(sys_logger, port: int):
    max_attempts = len(API_RETRY_DELAYS)
    for attempt, delay in enumerate(API_RETRY_DELAYS, start=1):
        if delay:
            time.sleep(delay)
        try:
            resp = requests.post(f'http://127.0.0.1:{port}/browser/list/concise',
                                 json={'page': 0, 'pageSize': 100}, timeout=8)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('success'):
                    return data['data']['list']
            error = _response_error(sys_logger, '获取浏览器列表', resp)
        except Exception as e:
            error = e
        if attempt < max_attempts:
            _log_retry(sys_logger, '获取浏览器列表', attempt, max_attempts, error)
        else:
            sys_logger.error(f'[RPA-BROWSER-LIST] 获取浏览器列表失败：{_safe_api_error(error)}')
            sys_logger.debug(f'[RPA-BROWSER-LIST-DEBUG] 原始错误：{_short_error(error)}')
    return None


@rate_limited
def find_window_by_seq(sys_logger, target_seq: int, main_port: int):
    browsers = get_concise_browser_list(sys_logger, main_port)
    if browsers:
        for b in browsers:
            if b.get('seq') == target_seq:
                return {'port': main_port, 'id': b['id'], 'name': b.get('name', '未命名'),
                        'status': b.get('status', 0)}
    sys_logger.error(f'❌ 窗口序号={target_seq} 未找到该窗口')
    return None


@rate_limited
def open_browser_and_get_ws(sys_logger, main_port: int, bid: str, browser_args=None):
    payload = {'id': bid, 'queue': True}
    if browser_args:
        payload['args'] = list(browser_args)
        sys_logger.debug(f"本次脚本启动临时追加浏览器参数: {payload['args']}")
    max_attempts = len(API_RETRY_DELAYS)
    for attempt, delay in enumerate(API_RETRY_DELAYS, start=1):
        if delay:
            time.sleep(delay)
        try:
            open_resp = requests.post(f'http://127.0.0.1:{main_port}/browser/open',
                                      json=payload, timeout=20)
            data = open_resp.json()
            if open_resp.ok and data.get('success') and data.get('data', {}).get('ws'):
                return data['data']['ws']
            error = _response_error(sys_logger, '打开浏览器', open_resp)
        except Exception as e:
            error = e
        if attempt < max_attempts:
            _log_retry(sys_logger, '打开浏览器', attempt, max_attempts, error)
        else:
            if sys_logger:
                sys_logger.debug(f'[RPA-BROWSER-OPEN-DEBUG] 原始错误：{_short_error(error)}')
            raise RuntimeError(f'打开浏览器失败：{_safe_api_error(error)}')


@rate_limited
def close_bitbrowser_window(sys_logger, browser_api_port: int, bitbrowser_id: str):
    resp = requests.post(f'http://127.0.0.1:{browser_api_port}/browser/close',
                         json={'id': bitbrowser_id}, timeout=10)
    if not (resp.ok and resp.json().get('success')):
        detail = _response_error(sys_logger, '关闭窗口', resp)
        sys_logger.error(f'[RPA-BROWSER-CLOSE] 关闭窗口失败：{detail}')
        return False
    return True


@rate_limited
def get_debug_ports(browser_api_port=54345, sys_logger=None) -> dict:
    max_attempts = len(API_RETRY_DELAYS)
    for attempt, delay in enumerate(API_RETRY_DELAYS, start=1):
        if delay:
            time.sleep(delay)
        try:
            resp = requests.post(f'http://127.0.0.1:{browser_api_port}/browser/ports', timeout=8)
            if resp.ok and resp.json().get('success'):
                return resp.json()['data'] or {}
            error = _response_error(sys_logger, '获取调试端口', resp)
        except Exception as e:
            error = e
        if attempt < max_attempts:
            _log_retry(sys_logger, '获取调试端口', attempt, max_attempts, error)
        elif sys_logger:
            sys_logger.error(f'[RPA-DEBUG-PORT] 获取调试端口失败：{_safe_api_error(error)}')
            sys_logger.debug(f'[RPA-DEBUG-PORT-DEBUG] 原始错误：{_short_error(error)}')
    return {}


@rate_limited
def arrange_bitbrowser_windows(sys_logger, browser_api_port: int, payload: dict):
    sys_logger.debug(f'正在排列窗口，端口={browser_api_port}...,{payload}')
    resp = requests.post(f'http://127.0.0.1:{browser_api_port}/windowbounds', json=payload, timeout=10)
    if not (resp.ok and resp.json().get('success')):
        detail = _response_error(sys_logger, '窗口排列', resp)
        if sys_logger:
            sys_logger.error(f'[RPA-WINDOW-ARRANGE] 窗口排列失败：{detail}')
        raise RuntimeError(f'窗口排列失败：{detail}')
    return True


@rate_limited
def get_ws_from_debug_port(sys_logger, debug_port: int) -> str | None:
    try:
        resp = requests.get(f'http://127.0.0.1:{debug_port}/json/version', timeout=5)
        if resp.ok:
            data = resp.json()
            return data.get('webSocketDebuggerUrl')
    except Exception as e:
        sys_logger.debug(f'从端口 {debug_port} 获取浏览器连接信息原始异常: {e}')
        sys_logger.error('❌ 获取浏览器窗口连接信息失败')
        return None


def launch_or_reuse_window(sys_logger, target_seq: int, main_port: int,
                           browser_args=None, window_info=None):
    info = window_info or find_window_by_seq(sys_logger, target_seq, main_port)
    if not info:
        raise RuntimeError(f'窗口序号={target_seq} 未找到该窗口，请检查比特浏览器窗口序号配置')
    bid = info['id']
    status = info['status']
    sys_logger.debug(f'窗口序号={target_seq} 状态: status={status}')
    if status == 0:
        sys_logger.debug(f'窗口序号={target_seq} 窗口未启动，正在启动...')
        ws_url = open_browser_and_get_ws(sys_logger, main_port, bid, browser_args=browser_args)
    else:
        if browser_args:
            sys_logger.debug(f'窗口序号={target_seq} 已在运行，浏览器启动参数仅对新启动窗口生效')
        sys_logger.debug(f'窗口序号={target_seq} 窗口已启动，尝试获取 WebSocket...')
        debug_ports = get_debug_ports(main_port, sys_logger)
        ws_url = None
        if bid in debug_ports:
            sys_logger.debug(f'窗口序号={target_seq} 尝试从调试端口获取 WebSocket...')
            debug_port = debug_ports[bid]
            ws_url = get_ws_from_debug_port(sys_logger, int(debug_port))
            sys_logger.debug(f'📡 尝试从调试端口获取 WebSocket: {debug_port}...,{ws_url}')
        if not ws_url:
            sys_logger.debug(f'窗口序号={target_seq} WebSocket已失效，重新调用 /browser/open 获取 WebSocket...')
            ws_url = open_browser_and_get_ws(sys_logger, main_port, bid, browser_args=browser_args)
    return ws_url


def init():
    pass  # Original function is also a no-op, line 570.
