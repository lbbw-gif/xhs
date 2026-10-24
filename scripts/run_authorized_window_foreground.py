"""One separately approved 3/4 foreground test; no page actions or publication."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.run_authorized_window_layout import BrowserOnlyCDP, WindowOnlyPage, local_debug_address
from xhs_assistant.caopanshou_core.bit_api import BitAPI
from xhs_assistant.caopanshou_core.foreground import ForegroundController, NativeWindows

SEQUENCES = (3, 4)


class ForegroundOnlyCDP(BrowserOnlyCDP):
    def call(self, method, params=None, *, session=None):
        # This entry cannot create/activate/read/close a page target, including
        # the layout test's owned local version target.
        if method == 'SystemInfo.getProcessInfo' and not params and session is None:
            self.serial += 1
            identifier = self.serial
            self.wire.send(json.dumps(dict(id=identifier, method=method, params={})))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                reply = json.loads(self.wire.recv())
                if reply.get('id') != identifier: continue
                if 'error' in reply: raise RuntimeError('无法核对浏览器进程')
                return reply.get('result', {})
            raise TimeoutError('核对浏览器进程超时')
        if method not in ('Target.getTargets', 'Browser.getWindowForTarget', 'Browser.setWindowBounds'):
            raise ValueError('前台显示验收拒绝页面指令')
        return super().call(method, params, session=session)

    def browser_pid(self):
        processes = self.call('SystemInfo.getProcessInfo').get('processInfo', [])
        ids = [p.get('id') for p in processes if p.get('type') == 'browser']
        if len(ids) != 1 or type(ids[0]) is not int or ids[0] <= 0:
            raise ValueError('无法唯一核对浏览器进程')
        return ids[0]


def run_acceptance(*, approved, sequences, api, connect, save, observe, desktop=None):
    if approved is not True or tuple(sequences) != SEQUENCES or any(type(s) is not int for s in sequences):
        raise ValueError('必须明确批准仅 3、4 号窗口的前台显示验收')
    profiles = {s: api.lookup(s) for s in SEQUENCES}
    if len(set(profiles.values())) != 2: raise ValueError('两窗环境重复')
    save('authorization.json', dict(sequences=list(SEQUENCES), profiles=profiles,
        purpose='native_foreground_only', page_content=False, screenshots=False, fill=False, publish=False))
    connections = {}; before = {}; results = {}; restored = {}; errors = {}; failure = None
    try:
        pids = set()
        for sequence in SEQUENCES:
            response = api.open(profiles[sequence], [])
            if response.get('success') is not True: raise RuntimeError('指定环境未能连接')
            cdp = connect(local_debug_address(response['data']['http']))
            connections[sequence] = cdp
            cdp.discover()
            pid = cdp.browser_pid()
            if pid in pids: raise ValueError('两窗进程重复，停止')
            pids.add(pid)
            def record(value, s=sequence):
                before[s] = value; save('before.json', before)
            before[sequence] = cdp.snapshot(recorder=record)
            save('before.json', before)
            # Restore snapshot normalization before the actual minimize test.
            if not cdp.restore()['verified']: raise RuntimeError('初始状态未能恢复')
            cdp.test_pid = pid
        desktop = desktop if desktop is not None else NativeWindows()
        controller = ForegroundController(desktop)
        for sequence, cdp in connections.items():
            if api.lookup(sequence) != profiles[sequence]: raise ValueError('窗口编号对应环境已变化')
            cdp.set_bounds({'windowState': 'minimized'})
            if cdp.wait_bounds(lambda b: b['windowState'] == 'minimized')['windowState'] != 'minimized':
                raise RuntimeError('未能最小化指定窗口')
            page = WindowOnlyPage(cdp)
            page.browser = SimpleNamespace(process_id=cdp.test_pid)
            controller(page)
            handles = desktop.windows(cdp.test_pid)
            active = [h for h in handles if desktop.visible(h) and desktop.foreground(h)]
            if len(active) != 1: raise RuntimeError('系统前台窗口回读不唯一')
            results[sequence] = dict(foreground_verified=True, bounds=deepcopy(cdp.info()['bounds']))
            save('foreground.json', results)
            print(json.dumps(dict(stage='foreground', sequence=sequence)), flush=True)
            observe()
    except BaseException as exc:
        failure = type(exc).__name__
    finally:
        for sequence, cdp in reversed(list(connections.items())):
            try:
                restored[sequence] = cdp.restore(); save('restored.json', restored)
            except Exception as exc: errors[sequence] = type(exc).__name__
            finally:
                try: cdp.wire.close()
                except Exception: errors[sequence] = 'connection_close_failed'
    passed = (not failure and not errors and len(results) == 2 and len(restored) == 2
              and all(r and r['verified'] and not r['local_cleanup_error'] for r in restored.values()))
    report = dict(passed=passed, error_type=failure, cleanup_errors=errors,
        sequences=list(SEQUENCES), foreground=results, restored=restored,
        page_content_read=False, screenshots=False, filled=False, published=False, tab_activation=False)
    save('result.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approved-foreground-3-4', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--observe-seconds', type=int, default=8)
    args = parser.parse_args()
    if not args.approved_foreground_3_4 or not 5 <= args.observe_seconds <= 15:
        parser.error('Requires this session foreground approval for windows 3/4; observation 5–15 seconds each')
    output = args.output.resolve(); output.mkdir(parents=True, exist_ok=False)
    import requests
    import websocket
    session = requests.Session(); session.trust_env = False
    allowed = set(); resolved = {}
    def save(name, value):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    def post(path, payload):
        if path == '/browser/list':
            if set(payload) != {'page', 'pageSize'}: raise ValueError('超范围查询')
        elif path == '/browser/open':
            if payload.get('id') not in allowed or set(payload) - {'id', 'queue', 'args'}:
                raise ValueError('禁止打开其他环境')
        else: raise ValueError('禁止其他比特操作')
        response = session.post('http://127.0.0.1:54345' + path, json=payload,
            timeout=(5, 30), allow_redirects=False)
        response.raise_for_status(); return response.json()
    api = BitAPI(post=post, sleep=time.sleep, randint=lambda a, b: a)
    original = api.lookup
    def lookup(sequence):
        if type(sequence) is not int or sequence not in SEQUENCES: raise ValueError('禁止其他窗口')
        profile = original(sequence)
        if sequence in resolved and resolved[sequence] != profile: raise ValueError('环境映射变化')
        resolved[sequence] = profile; allowed.add(profile); return profile
    api.lookup = lookup
    def connect(address):
        return ForegroundOnlyCDP(websocket.create_connection('ws://' + address + '/devtools/browser/'
            + browser_id(address), timeout=10, suppress_origin=True, http_no_proxy=['127.0.0.1']))
    def browser_id(address):
        response = session.get('http://' + address + '/json/version', timeout=(5, 10), allow_redirects=False)
        response.raise_for_status()
        from urllib.parse import urlsplit
        value = urlsplit(response.json()['webSocketDebuggerUrl'])
        if value.scheme != 'ws' or value.netloc != address or not value.path.startswith('/devtools/browser/'):
            raise ValueError('浏览器调试端点不匹配')
        token = value.path.removeprefix('/devtools/browser/')
        if not token or '/' in token or value.query or value.fragment: raise ValueError('调试端点格式错误')
        return token
    try:
        report = run_acceptance(approved=True, sequences=SEQUENCES, api=api, connect=connect,
            save=save, observe=lambda: time.sleep(args.observe_seconds))
    finally:
        session.close()
    print(json.dumps(report, ensure_ascii=True), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__': raise SystemExit(main())
