# RR Pilot App — Linux installation

The release provides two x86_64 packages:

- Ubuntu/Debian: `rr-pilot-app_<version>_amd64.deb`
- Arch Linux: `rr-pilot-app-<version>-1-x86_64.pkg.tar.zst`

The packages include the frozen Pilot App and its Python runtime/libraries. They still require compatible system libraries and desktop integration tools. Ubuntu 22.04 or newer and current Arch-based x86_64 distributions are the intended targets.

## Ubuntu / Debian

```bash
sudo apt install ./rr-pilot-app_1.0_amd64.deb
```

Repair/reinstall without changing saved settings:

```bash
sudo apt install --reinstall ./rr-pilot-app_1.0_amd64.deb
```

Launch from the application menu or run `pilot-app`.

## Arch Linux

```bash
sudo pacman -U ./rr-pilot-app-1.0-1-x86_64.pkg.tar.zst
```

Launch from the application menu or run `pilot-app`.

## Remove

On Debian/Ubuntu:

```bash
rr-pilot-uninstall
```

On Arch, use:

```bash
sudo pacman -R rr-pilot-app
```

Settings are stored in `~/.config/rr-pilot-app/`; logs are stored in
`~/.local/state/rr-pilot-app/`. Package removal preserves these user files.

## Focus verification and automatic /showlocation

The app fails closed. It will not send keyboard input unless the foreground
window PID can be obtained and that PID's process executable is exactly
`StarCitizen.exe`. Window title matching is never used as a substitute.

### X11

The package depends on `xdotool`; clipboard support uses `xclip` and
`wl-clipboard` where appropriate.

### GNOME Wayland

Install and enable the bundled GNOME focus adapter once:

```bash
rr-pilot-install-gnome-focus
```

Then log out and back in if GNOME asks for it. The adapter returns the focused
window PID through session D-Bus. The app verifies that PID against the exact
`StarCitizen.exe` process. If valid focus information is unavailable, automatic
location is disabled rather than falling back to title matching or unverified
input.

### KDE Wayland and other compositors

Automatic `/showlocation` remains disabled where no verified compositor focus
adapter is implemented. Telemetry and other non-keyboard functionality remain
available.

## Star Citizen telemetry environment

For Steam/Proton, add this to the game's Steam launch options:

```text
GRPC_CLIENT_SERVER_ENABLED=true %command%
```

Fully exit and restart Star Citizen after changing the launch option.
