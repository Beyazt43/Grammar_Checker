@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\pythonw.exe" goto setup
"%~dp0.venv\Scripts\python.exe" -c "from PySide6 import QtWidgets" >nul 2>&1
if errorlevel 1 goto setup
start "" "%~dp0.venv\Scripts\pythonw.exe" -m grammar_checker.launcher %*
exit /b 0

:setup
echo Grammar Checker needs the project virtual environment and desktop requirements.
echo See README.md for the setup commands.
pause
exit /b 1
