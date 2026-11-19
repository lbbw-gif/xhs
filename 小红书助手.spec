# -*- mode: python ; coding: utf-8 -*-
import os
import sys
import ssl
from pathlib import Path
from hashlib import file_digest
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Apply isolation inside the build interpreter as well: launcher environments can
# replace the PATH supplied by PowerShell before PyInstaller starts. Host image
# tools carry incompatible ICU/OpenSSL/UCRT DLLs that must not enter this app.
if os.name == 'nt':
    system_root = Path(os.environ['SystemRoot'])
    os.environ['PATH'] = os.pathsep.join(map(str, [
        system_root / 'System32', system_root,
        Path(sys.executable).parent, Path(sys._base_executable).parent,
    ]))

# This bundled Python runtime's SSLContext loads this companion PEM during
# construction. Keep its trust policy intact in frozen applications as well.
ssl_companion = Path(ssl.__file__).parent / 'codex-rejected-cas.pem'
runtime_datas = [(str(ssl_companion), '.')] if ssl_companion.is_file() else []
root = Path(SPECPATH)
cloudflare = root / 'build/qr-receive-cloudflare'
with (cloudflare / 'cloudflared.exe').open('rb') as binary:
    if file_digest(binary, 'sha256').hexdigest() != '341deda3db5ec498a0482254d6c38c0b7cf01a30c37bb5dd95d2216d08955e35':
        raise ValueError('cloudflared.exe SHA-256 mismatch')
live_datas = [
    (str(root / 'build/ffmpeg-9.0.2/media-tools'), 'media-tools'),
    (str(root / 'build/exiftool-13.63/package/bin'), 'exiftool'),
    (str(root / 'scripts/xiaomi_17_pro_camera_presets.json'), 'presets'),
    (str(root / 'scripts/honor_rea_an00_camera_presets.json'), 'presets'),
    (str(cloudflare / 'cloudflared.exe'), 'cloudflare'),
    (str(cloudflare / 'LICENSE-cloudflared.txt'), 'cloudflare'),
]
a = Analysis(['main_manual.py' if os.environ.get('XHS_MANUAL_NOTES') == '1' else 'main.py'], pathex=[], binaries=[], datas=collect_data_files('DrissionPage') + runtime_datas + live_datas + [('edge-qianfan', 'edge-qianfan')], hiddenimports=collect_submodules('xhs_assistant.caopanshou_core'),
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['xhs_assistant.vl_core', 'xhs_assistant.vl_publication', 'xhs_assistant.vl_simulation', 'DrissionRecord', 'DrissionGet', 'pytest', 'tkinter', 'playwright', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets'])
pyz = PYZ(a.pure)
app_name = os.environ.get('XHS_PACKAGE_NAME', '小红书助手')
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=app_name,
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=os.environ.get("XHS_DEBUG_CONSOLE") == "1")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=app_name)
