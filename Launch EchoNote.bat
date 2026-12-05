@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
start "" /B "%~dp0.venv\Scripts\pythonw.exe" "%~dp0desktop.py"
