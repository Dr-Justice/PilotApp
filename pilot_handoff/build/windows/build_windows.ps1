$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$App = Join-Path $Root 'pilot_app'
$Build = Join-Path $Root '.windows_build'
$Dist = Join-Path $Root 'dist\PilotApp'
$Python = Get-Command py -ErrorAction SilentlyContinue
if (-not $Python) { throw 'Python Launcher (py) is required. Install Python 3.12 or newer.' }
New-Item -ItemType Directory -Force -Path $Build | Out-Null
& py -3.12 -m venv (Join-Path $Build 'venv')
if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python 3.12 build environment.' }
$Vpy = Join-Path $Build 'venv\Scripts\python.exe'
& $Vpy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'Could not upgrade pip.' }
& $Vpy -m pip install -r (Join-Path $App 'requirements.txt') pyinstaller
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
Remove-Item -Recurse -Force $Dist -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $Dist | Out-Null
Push-Location $App
try {
  & $Vpy -m PyInstaller --noconfirm --clean --windowed --onedir --name PilotApp `
    --icon (Join-Path $App 'assets\pilot_app.ico') `
    --add-data 'proto;proto' --add-data 'generated;generated' --add-data 'assets;assets' `
    --hidden-import grpc --hidden-import grpc._cython --hidden-import google.protobuf `
    --hidden-import psutil --hidden-import pyperclip companion.py --distpath (Join-Path $Root 'dist') --workpath (Join-Path $Build 'pyinstaller')
  if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
} finally { Pop-Location }
if (-not (Test-Path (Join-Path $Dist 'PilotApp.exe'))) { throw 'PilotApp.exe was not created.' }
Write-Host "Windows application built: $Dist"
Write-Host 'Next: compile build\windows\PilotApp.iss with Inno Setup 6 to create the installer.'
