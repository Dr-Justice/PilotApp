#define MyAppName "RR Pilot App"
#ifndef MyAppVersion
  #define MyAppVersion "1.0"
#endif
#define MyAppPublisher "RR Operations"
#define MyAppExeName "PilotApp.exe"

[Setup]
AppId={{A4D46F83-8F38-4E93-AC0B-0D7A0E4B82A1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\RRPilotApp
DisableDirPage=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\..\dist\installer
OutputBaseFilename=RR-Pilot-App-Setup-{#MyAppVersion}
Compression=lzma2
SetupIconFile=..\..\pilot_app\assets\pilot_app.ico
UninstallDisplayIcon={app}\PilotApp.exe
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[InstallDelete]
; Remove the previous PyInstaller runtime tree before copying the new one.
; User settings and logs live outside {app} and are not touched.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\PilotApp\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autoprograms}\{#MyAppName}\Repair and Reinstall"; Filename: "{app}\RR-Pilot-App-Installer.exe"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
var DeleteUserSettings: Boolean;
function InitializeUninstall(): Boolean;
begin
  DeleteUserSettings := (MsgBox('Also delete saved Pilot App settings and diagnostic log? Choose No to preserve them for repair or reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
  Result := True;
end;
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    CopyFile(ExpandConstant('{srcexe}'),
      ExpandConstant('{app}\RR-Pilot-App-Installer.exe'), False);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteUserSettings then
    DelTree(ExpandConstant('{userappdata}\RR Pilot App'), True, True, True);
end;

