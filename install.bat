@echo off
setlocal
pushd "%~dp0" || exit /b 1

if exist ".venv\Scripts\python.exe" goto install
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv
    if errorlevel 1 goto failed
    goto install
)
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or newer is required. Install Python for Windows with Tcl/Tk.
    goto failed
)
python -m venv .venv
if errorlevel 1 goto failed

:install
".venv\Scripts\python.exe" -m pip install ".[gui]" %*
if errorlevel 1 goto failed
echo SnapFlow is installed. Start it with run.bat.
popd
exit /b 0

:failed
echo SnapFlow installation failed.
popd
exit /b 1
