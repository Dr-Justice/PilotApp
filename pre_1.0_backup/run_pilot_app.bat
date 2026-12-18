@echo off
setlocal
cd /d "%~dp0"
title Star Citizen Pilot App v0.4.82

where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher was not found.
  echo Install 64-bit Python 3.12 from https://www.python.org/downloads/windows/
  echo Make sure the Python Launcher is selected during installation.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating the Pilot App Python environment...
  py -3.12 -m venv .venv
  if errorlevel 1 goto :error
)

if not exist ".venv\pilot_requirements_installed" (
  echo [2/3] Installing required packages. This is normally a one-time step...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  if errorlevel 1 goto :error
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :error
  type nul > ".venv\pilot_requirements_installed"
)

echo [3/3] Starting Star Citizen Pilot App...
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
