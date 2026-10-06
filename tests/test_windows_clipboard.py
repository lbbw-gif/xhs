"""Win32 failure/ownership checks using fake APIs; never touch the OS clipboard."""
from contextlib import ExitStack
from types import SimpleNamespace
import threading

import pytest

from xhs_assistant import windows_clipboard as module
from xhs_assistant.windows_clipboard import ClipboardError, WindowsClipboard


class FakeAPI:
    def __init__(self, *, failures=(), open_results=(True,)):
        self.failures = set(failures)
        self.open_results = iter(open_results)
        self.events = []
        self.current_sequence = 40
        self.memory = None
        self.payload = None
        self.transferred = False

    def allocate(self, size):
        self.events.append(('allocate', size))
        if 'allocate' in self.failures:
            return 0
        self.memory = 0x10000000001  # Exercise non-32-bit handle values.
        return self.memory

    def lock(self, handle):
        self.events.append(('lock', handle))
        return 0 if 'lock' in self.failures else 0x20000000002

    def copy(self, pointer, payload):
        self.events.append(('copy', pointer))
        if 'copy' in self.failures:
            raise ClipboardError('copy failed')
        self.payload = payload

    def unlock(self, handle):
        self.events.append(('unlock', handle))
        if 'unlock' in self.failures:
            raise ClipboardError('unlock failed')

    def free(self, handle):
        self.events.append(('free', handle))
        assert handle == self.memory and not self.transferred
        self.memory = None
        return True

    def create_owner(self):
        self.events.append(('create_owner',))
        return 0 if 'owner' in self.failures else 0x30000000003

    def destroy_owner(self, window):
        self.events.append(('destroy_owner', window))
        return 'destroy' not in self.failures

    def open(self, window):
        self.events.append(('open', window))
        return next(self.open_results, False)

    def close(self):
        self.events.append(('close',))
        return 'close' not in self.failures

    def empty(self):
        self.events.append(('empty',))
        assert self.payload is not None
        if 'empty' in self.failures:
            return False
        self.current_sequence += 1
        return True

    def transfer(self, handle):
        self.events.append(('transfer', handle))
        if 'transfer' in self.failures:
            return False
        self.transferred = True
        self.current_sequence += 1
        return True

    def sequence(self):
        self.events.append(('sequence',))
        return 0 if 'sequence' in self.failures else self.current_sequence


def event_names(api):
    return [event[0] for event in api.events]


def test_unicode_transfer_preserves_newlines_emoji_and_ownership():
    api = FakeAPI()
    clipboard = WindowsClipboard(api)
    token = clipboard.write('中文\n第二行😀')
    assert api.payload == '中文\n第二行😀'.encode('utf-16-le') + b'\0\0'
    assert event_names(api) == [
        'allocate', 'lock', 'copy', 'unlock', 'create_owner', 'open',
        'empty', 'transfer', 'sequence', 'close', 'destroy_owner']
    assert api.transferred and api.memory is not None
    api.events.clear()
    assert clipboard.matches(token)
    api.current_sequence += 1
    assert not clipboard.matches(token)
    assert event_names(api) == ['sequence', 'sequence']


@pytest.mark.parametrize('failure', ['allocate', 'lock', 'copy', 'unlock', 'owner'])
def test_preparation_failure_never_opens_or_empties_clipboard(failure):
    api = FakeAPI(failures={failure})
    with pytest.raises(ClipboardError):
        WindowsClipboard(api).write('新文字')
    names = event_names(api)
    assert 'open' not in names and 'empty' not in names
    assert api.memory is None
    assert ('free' in names) == (failure != 'allocate')
    assert ('unlock' in names) == (failure in {'copy', 'unlock', 'owner'})


def test_busy_clipboard_has_bounded_wait_and_keeps_existing_contents(monkeypatch):
    api = FakeAPI(open_results=())
    clock = SimpleNamespace(now=10.0, waits=[])

    def sleep(seconds):
        clock.waits.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(module.time, 'monotonic', lambda: clock.now)
    monkeypatch.setattr(module.time, 'sleep', sleep)
    with pytest.raises(ClipboardError, match='其他程序'):
        WindowsClipboard(api, busy_timeout=0.05, retry_interval=0.02).write('字')
    names = event_names(api)
    assert 'empty' not in names and 'close' not in names
    assert names.count('open') == 4
    assert sum(clock.waits) == pytest.approx(0.05)
    assert names[-2:] == ['destroy_owner', 'free']


def test_busy_clipboard_can_open_on_next_attempt(monkeypatch):
    api = FakeAPI(open_results=(False, True))
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    WindowsClipboard(api).write('字')
    assert event_names(api).count('open') == 2
    assert api.transferred


@pytest.mark.parametrize('failure', ['empty', 'transfer'])
def test_failed_transfer_closes_and_frees_application_owned_memory(failure):
    api = FakeAPI(failures={failure})
    with pytest.raises(ClipboardError):
        WindowsClipboard(api).write('字')
    assert event_names(api)[-3:] == ['close', 'destroy_owner', 'free']
    assert api.memory is None and not api.transferred


@pytest.mark.parametrize('failure', ['sequence', 'close', 'destroy'])
def test_after_transfer_failure_never_frees_windows_owned_memory(failure):
    api = FakeAPI(failures={failure})
    with pytest.raises(ClipboardError):
        WindowsClipboard(api).write('字')
    assert api.transferred and 'free' not in event_names(api)
    assert event_names(api)[-2:] == ['close', 'destroy_owner']


def test_cleanup_continues_and_preserves_original_failure():
    api = FakeAPI(failures={'transfer', 'close', 'destroy'})
    with pytest.raises(ClipboardError, match='无法写入') as result:
        WindowsClipboard(api).write('字')
    assert event_names(api)[-3:] == ['close', 'destroy_owner', 'free']
    assert '关闭剪贴板失败' in result.value.__notes__[0]


def test_cleanup_failure_is_not_hidden_by_callers_caught_exception():
    api = FakeAPI(failures={'close'})
    try:
        raise ValueError('unrelated earlier operation')
    except ValueError:
        with pytest.raises(ClipboardError, match='关闭剪贴板失败'):
            WindowsClipboard(api).write('字')


def test_invalid_text_is_rejected_before_any_api_call():
    api = FakeAPI()
    with pytest.raises(ClipboardError, match='空字符'):
        WindowsClipboard(api).write('前\0后')
    assert not api.events


def test_dependency_probe_only_constructs_bindings(monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(module, '_NativeAPI', lambda: api)
    assert module.dependency_ready()
    assert not api.events


def test_unavailable_dependency_probe_returns_false(monkeypatch):
    def unavailable():
        raise OSError('DLL unavailable')
    monkeypatch.setattr(module, '_NativeAPI', unavailable)
    assert not module.dependency_ready()


def test_native_bindings_use_pointer_width_and_probe_does_not_call_functions(monkeypatch):
    from ctypes import wintypes as wt
    libraries = {}

    class BoundFunction:
        def __call__(self, *args):
            raise AssertionError('Binding must not call Windows functions')

    class FakeLibrary:
        def __getattr__(self, name):
            function = BoundFunction()
            setattr(self, name, function)
            return function

    def load(name, **kwargs):
        assert kwargs == {'use_last_error': True}
        libraries[name] = FakeLibrary()
        return libraries[name]

    monkeypatch.setattr(module.os, 'name', 'nt')
    monkeypatch.setattr(module.ctypes, 'WinDLL', load, raising=False)
    assert module.dependency_ready()
    user, kernel = libraries['user32'], libraries['kernel32']
    assert user.CreateWindowExW.restype == wt.HWND
    assert user.SetClipboardData.argtypes == [wt.UINT, wt.HANDLE]
    assert user.SetClipboardData.restype == wt.HANDLE
    assert user.GetClipboardSequenceNumber.restype == wt.DWORD
    assert kernel.GlobalAlloc.argtypes == [wt.UINT, module.ctypes.c_size_t]
    assert kernel.GlobalAlloc.restype == wt.HGLOBAL
    assert kernel.GlobalLock.restype == module.ctypes.c_void_p
    assert kernel.GlobalFree.argtypes == [wt.HGLOBAL]


def test_lease_is_reentrant_and_shared_across_instances():
    first, second = WindowsClipboard(FakeAPI()), WindowsClipboard(FakeAPI())
    attempted, acquired = threading.Event(), threading.Event()

    def worker():
        attempted.set()
        with second.lease():
            acquired.set()

    thread = threading.Thread(target=worker)
    with ExitStack() as stack:
        stack.enter_context(first.lease())
        stack.enter_context(first.lease())
        assert first.matches(first.write('字'))
        thread.start()
        assert attempted.wait(1)
        assert not acquired.wait(0.02)
    thread.join(timeout=1)
    assert acquired.is_set() and not thread.is_alive()
