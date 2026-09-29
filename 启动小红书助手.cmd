@echo off
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" "main.py" --data-dir "%~dp0artifacts\gui-development\data"
