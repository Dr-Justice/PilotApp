# RR Pilot App — Ubuntu/Debian

## Install / repair / remove

Install:

```bash
sudo apt install ./rr-pilot-app_1.0.1_all.deb
```

Repair/reinstall without changing saved settings:

```bash
sudo apt install --reinstall ./rr-pilot-app_1.0.1_all.deb
```

Remove the application with an optional settings-removal prompt:

```bash
rr-pilot-uninstall
```

Or remove only the application while preserving settings:

```bash
sudo apt remove rr-pilot-app
```

Settings are stored in `~/.config/rr-pilot-app/`; logs are stored in
`~/.local/state/rr-pilot-app/`. The `rr-pilot-uninstall` helper offers to remove those folders; it defaults to preserving them.

## Focus verification and automatic /showlocation

The app fails closed. It will not send keyboard input unless the foreground
window PID can be obtained and that PID's process executable is exactly
`StarCitizen.exe`. Window title matching is never used as a substitute.

### X11

The package installs `xdotool`; clipboard support is provided by `xclip` and `wl-clipboard`. The active X11 window's PID is checked immediately before every
keyboard stage and while waiting for the coordinate response.

### GNOME Wayland

GNOME does not expose arbitrary active-window details to ordinary applications.
Install and enable the bundled GNOME focus adapter once:

```bash
rr-pilot-install-gnome-focus
```

Then log out and back in if GNOME asks for it. The adapter returns the focused
window PID through the session D-Bus; the app checks that PID against the exact
`StarCitizen.exe` process. The extension itself performs keyboard injection only after rechecking the
focused PID inside GNOME Shell, avoiding a separate global-input process.
`wl-clipboard` supplies clipboard access. If either integration is missing
or does not return valid information, automatic location is disabled. The app
does not fall back to window titles, guessed focus, or unverified input.

### KDE Wayland and other compositors

Automatic `/showlocation` is deliberately disabled because this build does not
yet ship a tested compositor focus adapter for those sessions. Telemetry and
other non-keyboard functionality remain available. No automatic input is sent.

## Star Citizen telemetry environment

For Steam/Proton, add this to the game's Steam launch options:

```text
GRPC_CLIENT_SERVER_ENABLED=true %command%
```

Fully exit and restart Star Citizen after changing the launch option.
