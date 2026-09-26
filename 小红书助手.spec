# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path

# Apply isolation inside the build interpreter as well: launcher environments can
# replace the PATH supplied by PowerShell before PyInstaller starts. Host image
# tools carry incompatible ICU/OpenSSL/UCRT DLLs that must not enter this app.
if os.name == 'nt':
    system_root = Path(os.environ['SystemRoot'])
    os.environ['PATH'] = os.pathsep.join(map(str, [
        system_root / 'System32', system_root,
        Path(sys.executable).parent, Path(sys._base_executable).parent,
    ]))

a = Analysis(['main.py'], pathex=[], binaries=[], datas=[('xhs_assistant/assets/pinyin', 'xhs_assistant/assets/pinyin')], hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['pytest', 'tkinter', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='小红书助手',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=os.environ.get("XHS_DEBUG_CONSOLE") == "1")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='小红书助手')
