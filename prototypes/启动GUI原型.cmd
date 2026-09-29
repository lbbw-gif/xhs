@echo off
setlocal
set "PROTOTYPE_PYTHON=%~dp0..\.venv\Scripts\pythonw.exe"
if not exist "%PROTOTYPE_PYTHON%" (
  echo Python environment not found. Run from the project checkout with .venv installed.
  pause
  exit /b 1
)
start "" "%PROTOTYPE_PYTHON%" "%~dp0gui_redesign.py"
