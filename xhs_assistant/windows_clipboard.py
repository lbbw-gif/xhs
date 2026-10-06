"""Write Unicode text to the Windows clipboard without reading old contents.

The application lock spans copy and browser paste when callers use ``lease``.
Other applications are not locked out: the clipboard sequence token detects
their intervening changes, without inspecting their clipboard data.
"""
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import math
import os
import threading
import time


_CLIPBOARD_LOCK = threading.RLock()
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


class ClipboardError(RuntimeError):
    """A clipboard operation failed; callers must not fall back to other input."""


@dataclass(frozen=True)
class ClipboardToken:
    sequence: int


class _NativeAPI:
    """Only bind APIs during construction; no clipboard or window operations."""

    def __init__(self):
        if os.name != 'nt':
            raise ClipboardError('当前系统不支持 Windows 剪贴板输入。')
        from ctypes import wintypes as wt

        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        bindings = (
            (self.user32, 'CreateWindowExW', wt.HWND,
             [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
              ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
              wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]),
            (self.user32, 'DestroyWindow', wt.BOOL, [wt.HWND]),
            (self.user32, 'OpenClipboard', wt.BOOL, [wt.HWND]),
            (self.user32, 'CloseClipboard', wt.BOOL, []),
            (self.user32, 'EmptyClipboard', wt.BOOL, []),
            (self.user32, 'SetClipboardData', wt.HANDLE, [wt.UINT, wt.HANDLE]),
            (self.user32, 'GetClipboardSequenceNumber', wt.DWORD, []),
            (self.kernel32, 'GetModuleHandleW', wt.HMODULE, [wt.LPCWSTR]),
            (self.kernel32, 'GlobalAlloc', wt.HGLOBAL, [wt.UINT, ctypes.c_size_t]),
            (self.kernel32, 'GlobalLock', ctypes.c_void_p, [wt.HGLOBAL]),
            (self.kernel32, 'GlobalUnlock', wt.BOOL, [wt.HGLOBAL]),
            (self.kernel32, 'GlobalFree', wt.HGLOBAL, [wt.HGLOBAL]),
        )
        for library, name, result, arguments in bindings:
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments

    def allocate(self, size):
        return self.kernel32.GlobalAlloc(_GMEM_MOVEABLE, size)

    def lock(self, handle):
        return self.kernel32.GlobalLock(handle)

    def copy(self, pointer, payload):
        ctypes.memmove(pointer, payload, len(payload))

    def unlock(self, handle):
        # A final successful unlock returns zero; only a last-error is failure.
        ctypes.set_last_error(0)
        result = self.kernel32.GlobalUnlock(handle)
        if not result and ctypes.get_last_error():
            raise ClipboardError('释放剪贴板内存锁失败。')

    def free(self, handle):
        return not self.kernel32.GlobalFree(handle)

    def create_owner(self):
        # A message-only STATIC window is never shown and needs no custom class
        # or callback. OpenClipboard(NULL) would leave EmptyClipboard ownerless.
        module = self.kernel32.GetModuleHandleW(None)
        if not module:
            raise ClipboardError('无法获取剪贴板窗口模块。')
        return self.user32.CreateWindowExW(
            0, 'STATIC', '', 0, 0, 0, 0, 0, -3, None, module, None)

    def destroy_owner(self, window):
        return bool(self.user32.DestroyWindow(window))

    def open(self, window):
        return bool(self.user32.OpenClipboard(window))

    def close(self):
        return bool(self.user32.CloseClipboard())

    def empty(self):
        return bool(self.user32.EmptyClipboard())

    def transfer(self, handle):
        return bool(self.user32.SetClipboardData(_CF_UNICODETEXT, handle))

    def sequence(self):
        return int(self.user32.GetClipboardSequenceNumber())


def dependency_ready() -> bool:
    """Check API availability only; never open or inspect the clipboard."""
    try:
        _NativeAPI()
    except (OSError, AttributeError, ClipboardError):
        return False
    return True


class WindowsClipboard:
    def __init__(self, api=None, *, busy_timeout=0.5, retry_interval=0.02):
        if not math.isfinite(busy_timeout) or busy_timeout < 0:
            raise ValueError('busy_timeout must be finite and non-negative')
        if not math.isfinite(retry_interval) or retry_interval <= 0:
            raise ValueError('retry_interval must be finite and positive')
        self._api = api
        self.busy_timeout = busy_timeout
        self.retry_interval = retry_interval

    def _get_api(self):
        if self._api is None:
            self._api = _NativeAPI()
        return self._api

    @contextmanager
    def lease(self):
        """Hold the shared, reentrant application lock through copy and paste."""
        with _CLIPBOARD_LOCK:
            yield self

    def matches(self, token: ClipboardToken) -> bool:
        if not isinstance(token, ClipboardToken) or token.sequence == 0:
            return False
        with self.lease():
            return self._get_api().sequence() == token.sequence

    def write(self, text: str) -> ClipboardToken:
        if not isinstance(text, str):
            raise TypeError('Clipboard text must be a string')
        if '\0' in text:
            raise ClipboardError('剪贴板文字不能包含空字符。')
        payload = text.encode('utf-16-le') + b'\0\0'
        with self.lease():
            api = self._get_api()
            handle = api.allocate(len(payload))
            if not handle:
                raise ClipboardError('无法分配剪贴板文字内存，原剪贴板未修改。')
            window, opened, transferred = None, False, False
            primary_error = None
            try:
                pointer = api.lock(handle)
                if not pointer:
                    raise ClipboardError('无法锁定剪贴板文字内存，原剪贴板未修改。')
                try:
                    api.copy(pointer, payload)
                finally:
                    api.unlock(handle)

                # Prepare all data before opening/emptying the user's clipboard.
                window = api.create_owner()
                if not window:
                    raise ClipboardError('无法创建剪贴板临时窗口。')
                deadline = time.monotonic() + self.busy_timeout
                while not api.open(window):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ClipboardError('剪贴板正被其他程序使用，已停止输入。')
                    time.sleep(min(self.retry_interval, remaining))
                opened = True
                if not api.empty():
                    raise ClipboardError('无法清空剪贴板，已停止输入。')
                if not api.transfer(handle):
                    raise ClipboardError('无法写入剪贴板，已停止输入。')
                # Windows now owns the allocation, including on later errors.
                transferred = True
                sequence = api.sequence()
                if sequence == 0:
                    raise ClipboardError('无法确认剪贴板序列，已停止输入。')
                return ClipboardToken(sequence)
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                cleanup_errors = []
                actions = []
                if opened:
                    actions.append(('关闭剪贴板', api.close, ()))
                if window:
                    actions.append(('销毁剪贴板临时窗口', api.destroy_owner, (window,)))
                if not transferred:
                    actions.append(('释放剪贴板内存', api.free, (handle,)))
                for label, action, arguments in actions:
                    try:
                        if not action(*arguments):
                            cleanup_errors.append(label + '失败')
                    except Exception as exc:
                        cleanup_errors.append(label + '失败：' + type(exc).__name__)
                if cleanup_errors:
                    message = '；'.join(cleanup_errors)
                    if primary_error is not None:
                        primary_error.add_note(message)
                    else:
                        raise ClipboardError(message)
