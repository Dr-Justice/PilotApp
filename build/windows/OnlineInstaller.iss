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
  LogPath: string;
begin
  { This bootstrapper hands control to the downloaded application installer.
    Returning False prevents the temporary bootstrapper from installing itself. }
  Result := False;
  ScriptPath := ExpandConstant('{tmp}\rr-pilot-online-install.ps1');
  LogPath := ExpandConstant('{tmp}\RR-Pilot-App-OnlineInstaller.log');
  ScriptText :=
    '$ErrorActionPreference = "Stop"' + #13#10 +
    '$ProgressPreference = "SilentlyContinue"' + #13#10 +
    '$log = Join-Path $env:TEMP "RR-Pilot-App-OnlineInstaller.log"' + #13#10 +
    '"[$(Get-Date -Format o)] Starting RR Pilot App online installer." | Out-File -FilePath $log -Encoding utf8' + #13#10 +
    'try {' + #13#10 +
    '  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12' + #13#10 +
    '  $base = "https://github.com/Dr-Justice/PilotApp/releases/latest/download"' + #13#10 +
    '  $installer = Join-Path $env:TEMP ("RR-Pilot-App-Setup-" + [guid]::NewGuid().ToString() + ".exe")' + #13#10 +
    '  $sums = Join-Path $env:TEMP ("RR-Pilot-App-SHA256-" + [guid]::NewGuid().ToString() + ".txt")' + #13#10 +
    '  "Downloading release checksums from $base/SHA256SUMS" | Out-File -FilePath $log -Append -Encoding utf8' + #13#10 +
    '  Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS" -OutFile $sums' + #13#10 +
    '  $checksumLine = Get-Content -LiteralPath $sums | Where-Object { $_ -match "^\s*[A-Fa-f0-9]{64}\s+\*?RR-Pilot-App-Setup\.exe\s*$" } | Select-Object -First 1' + #13#10 +
    '  if (-not $checksumLine) { throw "SHA256SUMS does not contain a valid RR-Pilot-App-Setup.exe entry." }' + #13#10 +
    '  $checksumMatch = [regex]::Match([string]$checksumLine, "^\s*([A-Fa-f0-9]{64})\s+\*?RR-Pilot-App-Setup\.exe\s*$")' + #13#10 +
    '  if (-not $checksumMatch.Success) { throw "Could not parse the Windows installer checksum." }' + #13#10 +
    '  $expected = $checksumMatch.Groups[1].Value.ToLowerInvariant()' + #13#10 +
    '  "Downloading the Windows application installer." | Out-File -FilePath $log -Append -Encoding utf8' + #13#10 +
    '  Invoke-WebRequest -UseBasicParsing -Uri "$base/RR-Pilot-App-Setup.exe" -OutFile $installer' + #13#10 +
    '  $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $installer).Hash.ToLowerInvariant()' + #13#10 +
    '  if ($actual -ne $expected) { throw "SHA-256 verification failed. Expected $expected but received $actual." }' + #13#10 +
    '  "Checksum verified. Starting downloaded installer: $installer" | Out-File -FilePath $log -Append -Encoding utf8' + #13#10 +
    '  $p = Start-Process -FilePath $installer -Wait -PassThru' + #13#10 +
    '  "Downloaded installer exited with code $($p.ExitCode)." | Out-File -FilePath $log -Append -Encoding utf8' + #13#10 +
    '  if ($p.ExitCode -ne 0) { throw "The application installer returned exit code $($p.ExitCode)." }' + #13#10 +
    '} catch {' + #13#10 +
    '  ("[$(Get-Date -Format o)] ERROR: " + $_.Exception.ToString()) | Out-File -FilePath $log -Append -Encoding utf8' + #13#10 +
    '  if ($_.InvocationInfo -and $_.InvocationInfo.PositionMessage) { $_.InvocationInfo.PositionMessage | Out-File -FilePath $log -Append -Encoding utf8 }' + #13#10 +
    '  exit 1' + #13#10 +
    '} finally {' + #13#10 +
    '  if ($sums) { Remove-Item -LiteralPath $sums -Force -ErrorAction SilentlyContinue }' + #13#10 +
    '  if ($installer) { Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue }' + #13#10 +
    '}' + #13#10 +
    'exit 0' + #13#10;

  if not SaveStringToFile(ScriptPath, ScriptText, False) then
  begin
    MsgBox('Could not prepare the online installer.', mbError, MB_OK);
    Exit;
  end;

  Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ScriptPath + '"';
  if not Exec('powershell.exe', Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    MsgBox('Could not start PowerShell. Diagnostic log: ' + LogPath, mbError, MB_OK);
    Exit;
  end;

  if ResultCode <> 0 then
    MsgBox('The online installer failed. The diagnostic log is here:' + #13#10 + LogPath + #13#10 + #13#10 +
      'Please send this log so the exact failure can be identified.', mbError, MB_OK);
end;
