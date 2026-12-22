@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B main.py --open-browser
) else (
  py -3.11 -B main.py --open-browser
)
if errorlevel 1 pause
