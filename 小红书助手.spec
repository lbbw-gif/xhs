# -*- mode: python ; coding: utf-8 -*-
import os
a = Analysis(['main.py'], pathex=[], binaries=[], datas=[('xhs_assistant/assets/pinyin', 'xhs_assistant/assets/pinyin')], hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['pytest', 'tkinter', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='小红书助手',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=os.environ.get("XHS_DEBUG_CONSOLE") == "1")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='小红书助手')
