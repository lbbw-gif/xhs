"""Windows CurrentUser DPAPI encryption helper shared by local settings."""
import base64
import ctypes
from ctypes import wintypes
import os


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def crypt(value, decrypt=False):
    if not value: return ''
    if os.name != 'nt': raise ValueError('密钥加密仅支持当前 Windows 用户。')
    try:
        raw = base64.b64decode(value, validate=True) if decrypt else value.encode('utf-8')
        buffer = ctypes.create_string_buffer(raw)
        source = Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))); target = Blob()
        dll = ctypes.WinDLL('crypt32', use_last_error=True)
        method = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
        method.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        method.restype = wintypes.BOOL
        if not method(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
            raise ValueError()
        try:
            output = ctypes.string_at(target.data, target.size)
            return output.decode('utf-8') if decrypt else base64.b64encode(output).decode('ascii')
        finally:
            ctypes.memset(target.data, 0, target.size)
            free = ctypes.WinDLL('kernel32').LocalFree
            free.argtypes = [ctypes.c_void_p]; free.restype = ctypes.c_void_p
            free(target.data)
    except Exception:
        raise ValueError('无法读取或保存加密密钥，请在当前 Windows 用户下重新填写。') from None
