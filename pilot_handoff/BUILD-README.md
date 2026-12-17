# RR Pilot App installer work package

Baseline: latest supplied Pilot App source archive. The current visual-polish working version remains `1.0`; no version increment is being made.

## Deliverables

- Linux package outputs are not rebuilt as part of this source-testing workflow.
- `build/windows/build_windows.ps1` — Windows PyInstaller build script.
- `build/windows/PilotApp.iss` — Inno Setup installer definition, including a Start Menu repair/reinstall entry and an uninstall prompt for optional settings removal.
- `build/linux/` — Debian package builder, GNOME focus-adapter installer, and optional-data-removal helper.
- `linux/gnome-extension/` — bundled GNOME Wayland focus adapter.
- `INSTALL-WINDOWS.md` and `INSTALL-LINUX.md` — platform instructions.

## Focus safety

- Windows: process PID/name check against `StarCitizen.exe`, rechecked before each input stage.
- X11: active window PID must resolve to `StarCitizen.exe`; injected events are directed to that verified game window, not globally broadcast.
- GNOME Wayland: GNOME Shell extension obtains the focused PID and performs keyboard injection only after rechecking that the active window still has that same PID inside Mutter's main loop.
- KDE Wayland and other unimplemented compositors: automatic `/showlocation` is disabled. There is no title-only or unverified fallback.
- The app also requires seated/vehicle telemetry before automatic `/showlocation`, preserving the existing safety rule.

## Validation performed here

- Python syntax compilation passed.
- Four Linux focus/backend unit tests passed.
- GNOME extension JavaScript syntax check passed.
- Debian package built and its control metadata and expected payload files were inspected.

## Build limitations

The Linux `.deb` was built here. This environment is Linux and does not contain Windows or Inno Setup, so the Windows `.exe` installer itself could not be compiled here. The Windows builder and Inno Setup definition are included; compile them on Windows with Python 3.12+ and Inno Setup 6 as described in `INSTALL-WINDOWS.md`.

The package has not yet been installed and exercised on a real Ubuntu desktop or with a running Star Citizen client. In particular, the GNOME extension and X11 input path require an on-desktop integration test before being treated as production-validated.
