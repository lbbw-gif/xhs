@echo off
setlocal
set "DEMO_PYTHON=%~dp0..\..\.venv\Scripts\pythonw.exe"
if not exist "%DEMO_PYTHON%" (
  echo Python runtime missing. Please run from the original project directory.
  pause
  exit /b 1
)
start "" "%DEMO_PYTHON%" "%~dp0demo.py" --package "%~dp0..\..\artifacts\codex-control-demo-20261024-01"
