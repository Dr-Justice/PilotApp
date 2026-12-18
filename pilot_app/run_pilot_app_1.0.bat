@echo off
setlocal
cd /d "%~dp0"
title RR Pilot App - Source Test (1.0)

REM Run the Pilot App directly from Python source.
REM Place this file beside companion.py and requirements.txt.
REM No EXE build and no version changes are performed.

where py >nul 2>nul
if errorlevel 1 (
    echo Python Launcher was not found.
    echo Install 64-bit Python 3.12 and include the Python Launcher.
    pause
    exit /b 1
)

py -3.12 --version >nul 2>nul
if errorlevel 1 (
    echo Python 3.12 was not found. Install 64-bit Python 3.12, then retry.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating the Pilot App Python environment...
    py -3.12 -m venv .venv
    if errorlevel 1 goto :error
)

echo [2/3] Checking and installing required packages...
REM Run pip on every launch. Pip leaves already-satisfied packages alone,
REM but this also catches new dependencies added after the first setup.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error

REM Pillow is required by the high-resolution switch renderer.
".venv\Scripts\python.exe" -c "import PIL" >nul 2>nul
if errorlevel 1 (
    echo Pillow is still unavailable. Installing it explicitly...
    ".venv\Scripts\python.exe" -m pip install "Pillow>=10.0"
    if errorlevel 1 goto :error
)

echo [3/3] Starting RR Pilot App from Python source...
".venv\Scripts\python.exe" companion.py
if errorlevel 1 (
    echo.
    echo The Pilot App closed with an error.
    pause
)
exit /b 0

:error
echo.
echo Setup failed. Check the message above and try again.
pause
exit /b 1
