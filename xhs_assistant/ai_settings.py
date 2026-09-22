"""Local API settings. Keys use Windows CurrentUser DPAPI, compatible with the old assistant."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path

from .ai_client import DEFAULT_CONFIG, validate_config
from .storage import write_json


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


class AISettings:
    def __init__(self, root): self.path = Path(root)/'ai-settings.json'

    def load(self, decrypt_key=True):
        config = dict(DEFAULT_CONFIG)
        if self.path.exists():
            saved = json.loads(self.path.read_text(encoding='utf-8-sig'))
            config.update({k: saved[k] for k in DEFAULT_CONFIG if k != 'api_key' and k in saved})
            config['api_key'] = crypt(saved.get('key_encrypted', ''), decrypt=True) if decrypt_key else ''
        return config

    def save(self, config):
        validate_config(config, require_key=False)
        value = {k: config[k] for k in DEFAULT_CONFIG if k != 'api_key'}
        value['key_encrypted'] = crypt(config['api_key'])
        write_json(self.path, value)

    @staticmethod
    def import_old(path):
        old = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        config = dict(DEFAULT_CONFIG)
        config.update(json_mode=True, temperature=0.7, base_url=old['BaseUrl'], model=old['Model'],
                      api_key=crypt(old.get('ApiKeyEncrypted', ''), decrypt=True),
                      timeout=max(10, min(300, int(old.get('TimeoutSeconds', 90)))))
        validate_config(config)
        prompts = {f: old.get(k) for f, k in [('title', 'TitlePrompt'), ('body', 'BodyPrompt'), ('topics', 'TopicsPrompt')]}
        return config, {f: p for f, p in prompts.items() if isinstance(p, str)}
