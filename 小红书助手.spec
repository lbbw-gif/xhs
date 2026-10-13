# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

# Apply isolation inside the build interpreter as well: launcher environments can
# replace the PATH supplied by PowerShell before PyInstaller starts. Host image
# tools carry incompatible ICU/OpenSSL/UCRT DLLs that must not enter this app.
if os.name == 'nt':
    system_root = Path(os.environ['SystemRoot'])
    os.environ['PATH'] = os.pathsep.join(map(str, [
        system_root / 'System32', system_root,
        Path(sys.executable).parent, Path(sys._base_executable).parent,
    ]))

a = Analysis(['main_manual.py' if os.environ.get('XHS_MANUAL_NOTES') == '1' else 'main.py'], pathex=[], binaries=[], datas=collect_data_files('DrissionPage'), hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['pytest', 'tkinter', 'playwright', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets'])
pyz = PYZ(a.pure)
app_name = os.environ.get('XHS_PACKAGE_NAME', '小红书助手-VL验收版')
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=app_name,
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=os.environ.get("XHS_DEBUG_CONSOLE") == "1")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=app_name)
