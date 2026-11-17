# -*- mode: python ; coding: utf-8 -*-
"""Bundle the standalone trial with its own verified FFmpeg build."""

import os
from pathlib import Path
import sys


root = Path(SPECPATH).resolve().parent
system_root = Path(os.environ["SystemRoot"])
# Match the main app's isolated DLL collection. Developer tools on the host
# PATH can supply incompatible ICU, UCRT and OpenSSL DLLs.
os.environ["PATH"] = os.pathsep.join(map(str, (
    system_root / "System32", system_root,
    Path(sys.executable).parent, Path(sys._base_executable).parent,
)))
media_tools = root / "build" / "ffmpeg-9.0.2" / "media-tools"
exiftool = root / "build" / "exiftool-13.63" / "package" / "bin"
analysis = Analysis(
    [str(root / "scripts" / "local_live_trial.py")],
    pathex=[str(root)],
    datas=[(str(media_tools), "media-tools"), (str(exiftool), "exiftool"),
           (str(root / "scripts" / "xiaomi_17_pro_camera_presets.json"), "presets")],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True,
          name="LivePhoto试用", console=False)
coll = COLLECT(exe, analysis.binaries, analysis.datas, name="LivePhoto试用")
