@echo off
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -m xhs_assistant.publication_dev --data-dir "%~dp0artifacts\publication-plans-dev\gui-%RANDOM%-%RANDOM%" --gui
if errorlevel 1 pause
