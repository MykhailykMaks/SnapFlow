@echo off
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Run install.bat first.
    exit /b 1
)
start "" /D "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" -m snapflow
exit /b %errorlevel%
