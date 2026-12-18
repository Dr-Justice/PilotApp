# RR Pilot App — Windows installer build

The Windows installer project is built from the included PowerShell builder and Inno Setup 6 definition.

## Build

1. Install Python 3.12 (64-bit) and Inno Setup 6.
2. Open PowerShell in the extracted project folder.
3. Run:

```powershell
.\build\windows\build_windows.ps1
```

4. Compile `build\windows\PilotApp.iss` with Inno Setup Compiler (`ISCC.exe`).
5. The installer is written to `dist\installer\`.

## Repair / reinstall

The installer creates a Start Menu entry named **Repair / Reinstall**. It re-runs the installer over the existing application files. Saved settings are stored separately under `%APPDATA%\RR Pilot App` and are not overwritten.

## Uninstall

Use Windows Settings → Apps → Installed apps → RR Pilot App, or the Start Menu uninstaller. The uninstaller asks whether to also delete saved settings and the diagnostic log. The default choice preserves them.

## Focus safety

Windows continues to identify the foreground window PID and require the process name to match `StarCitizen.exe`. Focus is checked again before each keyboard-input stage and while waiting for the `/showlocation` clipboard result.
