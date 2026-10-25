@echo off
setlocal
set "LAYOUT_PYTHON=%~dp0..\..\.venv\Scripts\pythonw.exe"
if not exist "%LAYOUT_PYTHON%" (
  echo Project Python runtime missing.
  pause
  exit /b 1
)
start "" "%LAYOUT_PYTHON%" "%~dp0layout.py"
