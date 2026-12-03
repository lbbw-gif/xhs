"""BitBrowser profile management through the local API and extension UI."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

import requests
import websocket
from PySide6.QtCore import QLockFile

from .ai_settings import crypt
from .storage import write_json

SEAT_LIMIT = 3
EXTENSION = 'chrome-extension://blanibhcmnmcipcpplcdeeacadogommd/'
ACCOUNT = EXTENSION + 'options.html#/'
FEATURES = EXTENSION + 'options.html#/feature'
PLANS = EXTENSION + 'sidepanel.html#/general/data-center/task-alarm'
HISTORY = EXTENSION + 'sidepanel.html#/general/data-center/collect-history'
LOGIN = 'https://account.socialext.com/login'
_STATES = {'online', 'offline', 'pending'}

_ACCOUNT_STATE = """(() => {
    if (!location.href.startsWith(ACCOUNT) || document.querySelector('[aria-label="正在加载账户信息"]'))
        return null;
    const textOf = element => element.innerText.trim();
    if ([...document.querySelectorAll('button')].some(button => textOf(button) === '退出登录'))
        return 'online';
    return [...document.querySelectorAll('.font-semibold')].some(node => textOf(node) === '您尚未登录')
        ? 'offline' : null;
})()""".replace('ACCOUNT', json.dumps(ACCOUNT))

_FEATURE_CONTROLS = """function featureControls() {
    if (!location.href.startsWith(FEATURES) ||
        ![...document.querySelectorAll('.section-title')].some(node => node.innerText.trim() === '网页功能配置'))
        return {};
    const controls = Object.create(null);
    const duplicates = new Set();
    for (const button of document.querySelectorAll('button[role="switch"][aria-checked]')) {
        const info = [...button.parentElement.children].find(node => node.classList.contains('flex-1'));
        if (!info) continue;
        const key = info.lastElementChild?.innerText.trim();
        if (!key || !/^[a-zA-Z0-9_:-]{1,100}$/.test(key)) continue;
        if (key in controls) duplicates.add(key);
        controls[key] = button;
    }
    for (const key of duplicates) delete controls[key];
    return controls;
}""".replace('FEATURES', json.dumps(FEATURES))

# SocialExt 3.7 stores form defaults per platform and task kind.
_FEISHU_DEFAULTS = """function feishuDefaults() {
    const result = Object.create(null);
    for (const key of Object.keys(localStorage)) {
        if (!isFeishuKey(key)) continue;
        try {
            const defaults = cleanFeishuDefaults(JSON.parse(localStorage.getItem(key)));
            if (Object.keys(defaults).length) result[key] = defaults;
        } catch {}
    }
    return result;
}
function isFeishuKey(key) {
    return /^[a-zA-Z0-9_-]+:[a-zA-Z0-9_-]+:lastFeishuParam$/.test(key);
}
function cleanFeishuDefaults(value) {
    const result = {};
    if (!value || typeof value !== 'object') return result;
    for (const key of ['url', 'mergeKey', 'remark', 'uploadVideoQuality']) {
        if (typeof value[key] === 'string') result[key] = value[key];
    }
    if (['append', 'merge', 'overwrite'].includes(value.mode)) result.mode = value.mode;
    if (typeof value.shouldUploadMedia === 'boolean') result.shouldUploadMedia = value.shouldUploadMedia;
    if (Array.isArray(value.uploadMediaKeys) && value.uploadMediaKeys.every(key => typeof key === 'string'))
        result.uploadMediaKeys = value.uploadMediaKeys;
    return result;
}"""


class BitCollectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    sequence: int | None = None


def _loopback(value, schemes):
    try:
        url = urlsplit(value)
        if (url.scheme in schemes and url.hostname in {'127.0.0.1', 'localhost', '::1'}
                and url.port and not url.username and not url.password
                and not url.query and not url.fragment):
            return url
    except (AttributeError, TypeError, ValueError):
        pass
    raise BitCollectionError('比特浏览器返回的本地连接地址无效。')


class BitBrowser:
    def _post(self, path, body):
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
            raise BitCollectionError('当前为离线模式。')
        try:
            config = Path(os.environ['APPDATA']) / 'BitBrowser' / 'config.json'
            address = json.loads(config.read_text(encoding='utf-8-sig'))['localServerAddress']
        except (OSError, KeyError, ValueError, TypeError):
            raise BitCollectionError('请启动比特浏览器，并在比特浏览器内启用本地 API。') from None
        url = _loopback(address, {'http', 'https'})
        if url.path not in ('', '/'):
            raise BitCollectionError('比特本地 API 地址无效。')
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(address.rstrip('/') + path, json=body, timeout=(3, 30),
                                        allow_redirects=False)
                response.raise_for_status()
                result = response.json()
        except (requests.RequestException, ValueError):
            raise BitCollectionError('比特本地 API 无响应，请检查比特浏览器是否运行。') from None
        if not isinstance(result, dict) or result.get('success') is not True:
            raise BitCollectionError('比特浏览器拒绝了操作，请检查本地 API 和环境权限。')
        return result.get('data')

    def profiles(self):
        profiles = {}
        for page in range(100):
            data = self._post('/browser/list', {'page': page, 'pageSize': 100})
            rows = data.get('list') if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise BitCollectionError('无法读取比特环境列表。')
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id']:
                    name = row.get('name') or row.get('seq') or row['id'][:8]
                    raw_sequence = str(row.get('seq', ''))
                    sequence = int(raw_sequence) if re.fullmatch(r'[0-9]{1,12}', raw_sequence) else None
                    profiles[row['id']] = Profile(row['id'], str(name), sequence)
            total = data.get('totalNum')
            if len(rows) < 100 or (isinstance(total, int) and len(profiles) >= total):
                return sorted(profiles.values(), key=lambda profile: (profile.sequence is None, profile.sequence))
        raise BitCollectionError('比特环境列表过长，请检查本地 API 返回结果。')

    @contextmanager
    def browser(self, profile_id):
        data = self._post('/browser/open', {'id': profile_id})
        address = data.get('ws') if isinstance(data, dict) else None
        url = _loopback(address, {'ws', 'wss'})
        if not url.path.startswith('/devtools/browser/'):
            raise BitCollectionError('比特浏览器未提供可用的窗口调试连接。')
        try:
            socket = websocket.create_connection(address, timeout=4, suppress_origin=True)
            try:
                yield BrowserUI(socket)
            finally:
                socket.close()
        except (OSError, websocket.WebSocketException):
            raise BitCollectionError('无法连接该比特窗口。请确认窗口已启动，再重试。') from None


class BrowserUI:
    def __init__(self, socket):
        self.socket = socket
        self.message_id = 0

    def call(self, method, session_id=None, **params):
        self.message_id += 1
        message = {'id': self.message_id, 'method': method, 'params': params}
        if session_id:
            message['sessionId'] = session_id
        self.socket.send(json.dumps(message))
        deadline = monotonic() + 5
        while monotonic() < deadline:
            reply = json.loads(self.socket.recv())
            if reply.get('id') == message['id']:
                if 'error' in reply:
                    raise BitCollectionError('该窗口无法执行请求，请检查扩展和浏览器版本。')
                return reply.get('result', {})
        raise BitCollectionError('等候比特窗口响应超时。')

    def _tabs(self):
        return [tab for tab in self.call('Target.getTargets')['targetInfos'] if tab['type'] == 'page']

    def show(self, url):
        tab = next((tab for tab in self._tabs() if tab['url'] == url), None)
        if tab:
            self.call('Target.activateTarget', targetId=tab['targetId'])
            return tab['targetId']
        else:
            return self.call('Target.createTarget', url=url)['targetId']

    def login(self, email, password):
        target = self.show(LOGIN)
        session = self.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
        try:
            find_form = """function loginForm() {
                if (location.origin !== 'https://account.socialext.com' ||
                    location.pathname !== '/login' || window !== window.top) return null;
                for (const form of document.forms) {
                    const email = form.querySelector('input[type="email"], input[autocomplete="email"], input[placeholder="请输入您的邮箱"]');
                    const password = form.querySelector('input[type="password"]');
                    const button = [...form.querySelectorAll('button[type="submit"]')]
                        .find(node => node.innerText.trim().startsWith('登录'));
                    if (!email || !password || !button || email.disabled || password.disabled ||
                        !email.getClientRects().length || !password.getClientRects().length) continue;
                    const action = button.getAttribute('formaction') || form.getAttribute('action') || location.href;
                    if (new URL(action, location.href).origin === location.origin)
                        return {email, password, button};
                }
                return null;
            }"""
            try:
                self._wait(session, f'(() => {{ {find_form} return Boolean(loginForm()); }})()', timeout=10)
            except BitCollectionError:
                return False
            values = json.dumps([email, password])
            filled = self._eval(session, f"""(() => {{
                {find_form}
                const form = loginForm();
                if (!form) return false;
                const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                const [email, password] = {values};
                for (const [input, value] of [[form.email, email], [form.password, password]]) {{
                    setValue.call(input, value);
                    input.dispatchEvent(new Event('input', {{bubbles: true}}));
                    input.dispatchEvent(new Event('change', {{bubbles: true}}));
                }}
                return true;
            }})()""")
            return bool(filled and self._eval(session, f"""(() => {{
                {find_form}
                const form = loginForm();
                if (!form || !form.email.value || !form.password.value || form.button.disabled) return false;
                form.button.click();
                return true;
            }})()"""))
        finally:
            with suppress(BitCollectionError, OSError, websocket.WebSocketException):
                self.call('Target.detachFromTarget', sessionId=session)

    def login_page_open(self):
        return any(tab['url'] == LOGIN or tab['url'].startswith(LOGIN + '?') for tab in self._tabs())

    @contextmanager
    def page(self, url):
        target = self.call('Target.createTarget', url=url, background=True)['targetId']
        try:
            session_id = self.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
            yield session_id
        finally:
            with suppress(BitCollectionError, OSError, websocket.WebSocketException):
                self.call('Target.closeTarget', targetId=target)

    def _eval(self, session, script):
        result = self.call('Runtime.evaluate', session, expression=script, returnByValue=True)
        if 'exceptionDetails' in result:
            raise BitCollectionError('社媒助手页面未按预期加载，请检查扩展版本。')
        return result.get('result', {}).get('value')

    def _wait(self, session, script, *, timeout=5):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            value = self._eval(session, script)
            if value:
                return value
            sleep(.2)
        raise BitCollectionError('无法读取社媒助手页面，请确认此环境已启用社媒助手扩展。')

    def _account(self, session):
        self._wait(session, _ACCOUNT_STATE)
        # The options page can briefly render a stored state while refreshing.
        sleep(.65)
        return self._wait(session, _ACCOUNT_STATE)

    def status(self):
        with self.page(ACCOUNT) as session:
            return self._account(session)

    def logout(self):
        with self.page(ACCOUNT) as session:
            if self._account(session) == 'online':
                clicked = self._eval(session, """(() => {
                    const button = [...document.querySelectorAll('button')]
                        .find(button => button.innerText.trim() === '退出登录');
                    if (!button || button.disabled) return false;
                    button.click();
                    return true;
                })()""")
                if not clicked:
                    raise BitCollectionError('未找到可用的退出按钮，请在账户设置中手动退出。')
                self._wait(session, f"({_ACCOUNT_STATE}) === 'offline'")
        if self.status() != 'offline':
            raise BitCollectionError('尚未确认退出，请稍后重新检查。')

    def feature_settings(self, saved=None):
        with self.page(FEATURES) as session:
            read = """(() => {
                %s
                const entries = Object.entries(featureControls());
                return entries.length ? Object.fromEntries(entries.map(
                    ([key, button]) => [key, button.getAttribute('aria-checked') === 'true']
                )) : null;
            })()""" % _FEATURE_CONTROLS
            current = self._wait(session, read)
            if saved is None:
                return current
            for key, enabled in saved.items():
                if key not in current or current[key] == enabled:
                    continue
                script = f"""(() => {{
                    {_FEATURE_CONTROLS}
                    const button = featureControls()[{json.dumps(key)}];
                    if (!button || button.disabled) return false;
                    if ((button.getAttribute('aria-checked') === 'true') !== {json.dumps(enabled)})
                        button.click();
                    return true;
                }})()"""
                if self._eval(session, script):
                    with suppress(BitCollectionError):
                        self._wait(session, f"({read})?.[{json.dumps(key)}] === {json.dumps(enabled)}", timeout=2)
        with self.page(FEATURES) as session:
            actual = self._wait(session, read)
            return sum(actual.get(key) != enabled for key, enabled in saved.items())

    def feishu_defaults(self, saved=None):
        extension_id = json.dumps(urlsplit(EXTENSION).hostname)
        guard = f"if (location.protocol !== 'chrome-extension:' || location.host !== {extension_id}) return null;"
        read = f'(() => {{ {guard} {_FEISHU_DEFAULTS} return {{defaults: feishuDefaults()}}; }})()'
        with self.page(ACCOUNT) as session:
            if saved is None:
                return self._wait(session, read)['defaults']
            self._wait(session, read)
            values = json.dumps(saved)
            write = f"""(() => {{
                {guard}
                {_FEISHU_DEFAULTS}
                for (const [key, value] of Object.entries({values})) {{
                    if (!isFeishuKey(key)) continue;
                    let previous;
                    try {{ previous = JSON.parse(localStorage.getItem(key)); }} catch {{}}
                    const incoming = cleanFeishuDefaults(value);
                    if (Object.keys(incoming).length)
                        localStorage.setItem(key, JSON.stringify({{...previous, ...incoming}}));
                }}
                return true;
            }})()"""
            if not self._eval(session, write):
                raise BitCollectionError('无法写入飞书弹窗默认值。')
        with self.page(ACCOUNT) as session:
            actual = self._wait(session, read)['defaults']
        return sum(
            any(actual.get(key, {}).get(field) != value for field, value in defaults.items())
            for key, defaults in saved.items()
        )


class CollectionManager:
    def __init__(self, client=None, settings=None):
        self.client = client or BitBrowser()
        self.settings = settings or (
            Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'XhsAssistant' / 'bit_collection.json'
        )

    @staticmethod
    def _read_file(path):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise BitCollectionError('无法读取比特采集配置，已保留原文件。') from None
        if not isinstance(data, dict):
            raise BitCollectionError('比特采集配置格式错误，已保留原文件。')
        return data

    def _read(self):
        return {key: value for key, value in self._read_file(self.settings).items() if isinstance(value, dict)}

    def standard(self):
        data = self._read_file(self.settings.with_suffix('.standard.json'))
        return data if isinstance(data.get('features'), dict) and data.get('revision') else {}

    def _account_file(self):
        return self.settings.with_suffix('.account.json')

    def account_email(self):
        data = self._read_file(self._account_file())
        return data.get('email', '') if data.get('password_encrypted') else ''

    def set_account(self, email, password):
        with self._lock():
            if email is None:
                self._account_file().unlink(missing_ok=True)
                return
            email = email.strip()
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or not password:
                raise BitCollectionError('请输入完整的邮箱和密码。')
            try:
                encrypted = crypt(password)
            except ValueError as exc:
                raise BitCollectionError(str(exc)) from None
            write_json(self._account_file(), {'email': email, 'password_encrypted': encrypted})

    def _credentials(self):
        data = self._read_file(self._account_file())
        if data.get('email') and data.get('password_encrypted'):
            return data['email'], crypt(data['password_encrypted'], decrypt=True)
        return None

    def list(self):
        return self.client.profiles(), self._read()

    @contextmanager
    def _lock(self):
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self.settings) + '.lock')
        if not lock.tryLock(500):
            raise BitCollectionError('另一小红书助手窗口正在处理比特环境，请稍后再试。')
        try:
            yield
        finally:
            lock.unlock()

    def run(self, profile_id, action):
        with self._lock():
            if action == 'apply_standard':
                return self._apply_standard(profile_id)
            return self._run(profile_id, action)

    def _apply_standard(self, profile_id=None):
        standard = self.standard()
        if not standard:
            raise BitCollectionError('请先选择一个环境设为标准。')
        profiles, records = self.list()
        targets = [profile for profile in profiles
                   if profile.id != standard.get('source') and (profile_id is None or profile.id == profile_id)]
        applied = 0
        errors = []
        for profile in targets:
            record = records.setdefault(profile.id, {})
            record.pop('applied_standard', None)
            try:
                with self.client.browser(profile.id) as browser:
                    missing = browser.feature_settings(standard['features'])
                    missing_feishu = browser.feishu_defaults(standard['feishu']) if standard.get('feishu') else 0
                if missing or missing_feishu:
                    raise BitCollectionError(f'{missing} 项网页功能和 {missing_feishu} 组飞书默认值无法恢复')
            except BitCollectionError as exc:
                errors.append(f'{profile.name}（{exc}）')
            else:
                record['applied_standard'] = standard['revision']
                applied += 1
            write_json(self.settings, records)
        message = f'已应用标准配置 {applied}/{len(targets)} 个环境。'
        if errors:
            message += ' 请核对：' + '、'.join(errors)
        return records, message

    def _run(self, profile_id, action):
        profiles, records = self.list()
        profile = next((profile for profile in profiles if profile.id == profile_id), None)
        if profile is None:
            raise BitCollectionError('该比特环境已不存在，请刷新列表。')
        record = records.setdefault(profile_id, {})
        previous = record.get('status')

        def update(status):
            if status not in _STATES:
                raise BitCollectionError('未能确认社媒助手登录状态。')
            record['status'] = status
            write_json(self.settings, records)

        with self.client.browser(profile_id) as browser:
            if action == 'set_standard':
                features = browser.feature_settings()
                feishu = browser.feishu_defaults()
                standard = {'source': profile.id, 'name': profile.name, 'sequence': profile.sequence,
                            'revision': uuid4().hex, 'features': features, 'feishu': feishu}
                write_json(self.settings.with_suffix('.standard.json'), standard)
                return records, (f'已从「{profile.name}」保存 {len(features)} 项网页功能'
                                 f'和 {len(feishu)} 组飞书默认值作为标准。')
            status = browser.status()
            if status == 'offline' and previous == 'pending' and action != 'cancel':
                status = 'pending'
            if action == 'cancel' and status == 'offline' and browser.login_page_open():
                raise BitCollectionError('请先关闭该环境的官方登录页，再取消等待。')
            update(status)
            if action in ('check', 'cancel'):
                return records, {'online': '已登录。', 'offline': '未登录。', 'pending': '等待在官方页面完成登录。'}[status]
            if action == 'logout':
                if status == 'pending':
                    raise BitCollectionError('请先关闭该环境的官方登录页，再重新检查。')
                browser.logout()
                update('offline')
                return records, '已退出社媒助手，可以切换到其他环境。'
            if action == 'save':
                record['features'] = browser.feature_settings()
                write_json(self.settings, records)
                return records, f"已保存 {len(record['features'])} 个网页功能开关。"
            if action in ('plan', 'history') and status != 'online':
                raise BitCollectionError('请先登录社媒助手。')
            if action == 'history':
                browser.show(HISTORY)
                return records, '已打开该环境的采集历史。'
            if action == 'resume' and status != 'online':
                return records, ''
            if status != 'online':
                if status != 'pending':
                    # Unknown environments might still occupy a seat, even when closed.
                    occupied = sum(records.get(profile.id, {}).get('status') != 'offline'
                                   for profile in profiles if profile.id != profile_id)
                    if occupied >= SEAT_LIMIT:
                        raise BitCollectionError('目前没有可确认的空位。请先检查未知环境，或退出一个空闲环境。')
                    update('pending')
                try:
                    credentials = self._credentials()
                    if credentials and browser.login(*credentials):
                        return records, '已提交登录。若官网要求验证，请在该窗口完成。'
                except (ValueError, BitCollectionError):
                    browser.show(LOGIN)
                    return records, '自动登录未能完成，请在官方页面继续或检查软件中的账号设置。'
                browser.show(LOGIN)
                return records, '请在官方页面完成登录，随后会自动恢复此环境。'
            standard = self.standard()
            saved = standard.get('features') or record.get('features')
            restore_error = None
            missing = 0
            missing_feishu = 0
            if isinstance(saved, dict) and saved:
                try:
                    missing = browser.feature_settings(saved)
                except BitCollectionError as exc:
                    restore_error = str(exc)
            if standard.get('feishu'):
                try:
                    missing_feishu = browser.feishu_defaults(standard['feishu'])
                except BitCollectionError as exc:
                    restore_error = str(exc)
            browser.show(PLANS)
            if restore_error:
                return records, f'已打开采集计划。网页功能备份未能完整恢复：{restore_error}'
            if missing or missing_feishu:
                return records, (f'已打开采集计划。请核对 {missing} 项网页功能'
                                 f'和 {missing_feishu} 组飞书默认值。')
            if standard:
                record['applied_standard'] = standard['revision']
                write_json(self.settings, records)
            if saved:
                suffix = '和飞书默认值' if standard.get('feishu') else ''
                return records, f'已恢复网页功能{suffix}，并打开该环境的采集计划。'
            return records, '已打开该环境的采集计划。可选择一个环境保存为标准配置。'
