#define OnlineName "RR Pilot App Online Installer"
#define OnlineVersion "1.0"

[Setup]
AppId={{E3B8F1D7-0D3B-4D42-A20B-5A4D93D36C91}
AppName={#OnlineName}
AppVersion={#OnlineVersion}
AppPublisher=RR Operations
DefaultDirName={tmp}\RRPilotOnlineInstaller
CreateAppDir=no
Uninstallable=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist\installer
OutputBaseFilename=RR-Pilot-App-Online-Installer
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\..\pilot_app\assets\pilot_app.ico

[Code]
function InitializeSetup(): Boolean;
var
  ScriptPath: string;
  ScriptText: string;
  ResultCode: Integer;
  Params: string;
begin
  Result := False;
  ScriptPath := ExpandConstant('{tmp}\rr-pilot-online-install.ps1');
  ScriptText :=
    '$ErrorActionPreference = "Stop"' + #13#10 +
    '$ProgressPreference = "SilentlyContinue"' + #13#10 +
    '$base = "https://github.com/Dr-Justice/PilotApp/releases/latest/download"' + #13#10 +
    '$installer = Join-Path $env:TEMP ("RR-Pilot-App-Setup-" + [guid]::NewGuid().ToString() + ".exe")' + #13#10 +
    '$sums = Join-Path $env:TEMP ("RR-Pilot-App-SHA256-" + [guid]::NewGuid().ToString() + ".txt")' + #13#10 +
    '$exitCode = 1' + #13#10 +
    'try {' + #13#10 +
    '  Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS" -OutFile $sums' + #13#10 +
    '  $line = Get-Content $sums | Where-Object { $_ -match "  RR-Pilot-App-Setup\.exe$" } | Select-Object -First 1' + #13#10 +
    '  if (-not $line) { throw "The latest release did not publish the Windows installer checksum." }' + #13#10 +
    '  $expected = ($line -split "\s+")[0].ToLowerInvariant()' + #13#10 +
    '  Invoke-WebRequest -UseBasicParsing -Uri "$base/RR-Pilot-App-Setup.exe" -OutFile $installer' + #13#10 +
    '  $actual = (Get-FileHash -Algorithm SHA256 -Path $installer).Hash.ToLowerInvariant()' + #13#10 +
    '  if ($actual -ne $expected) { throw "The downloaded installer failed its SHA-256 integrity check." }' + #13#10 +
    '  $p = Start-Process -FilePath $installer -Wait -PassThru' + #13#10 +
    '  $exitCode = $p.ExitCode' + #13#10 +
    '} catch {' + #13#10 +
    '  Write-Error $_' + #13#10 +
    '  $exitCode = 1' + #13#10 +
    '} finally {' + #13#10 +
    '  Remove-Item $sums -Force -ErrorAction SilentlyContinue' + #13#10 +
    '  Remove-Item $installer -Force -ErrorAction SilentlyContinue' + #13#10 +
    '}' + #13#10 +
    'exit $exitCode' + #13#10;
  if not SaveStringToFile(ScriptPath, ScriptText, False) then
  begin
    MsgBox('Could not prepare the online installer.', mbError, MB_OK);
    Exit;
  end;
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ScriptPath + '"';
  if not Exec('powershell.exe', Params, '', SW_SHOW, ewWaitUntilTerminated, ResultCode) then
  begin
    MsgBox('Could not start PowerShell to retrieve the latest Pilot App release.', mbError, MB_OK);
    Exit;
  end;
  if ResultCode <> 0 then
    MsgBox('The latest Pilot App installer could not be downloaded or completed. Please check your internet connection and try again.', mbError, MB_OK);
end;
