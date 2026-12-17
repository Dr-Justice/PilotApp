#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP="$ROOT/pilot_app"
DIST="$ROOT/dist/linux"
PKG="$ROOT/.linux_build/pkg"
VERSION="1.0"
rm -rf "$DIST" "$PKG"
mkdir -p "$DIST" "$PKG/opt/rr-pilot-app" "$PKG/usr/bin" "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/256x256/apps" "$PKG/usr/share/rr-pilot-app/gnome-extension" "$PKG/DEBIAN"
# Installable source package: use Debian/Ubuntu's maintained Python runtime and
# distro-built wheels rather than attempting a network-dependent PyInstaller build.
install -m 644 "$APP/companion.py" "$APP/linux_platform.py" "$APP/requirements.txt" "$PKG/opt/rr-pilot-app/"
cp -a "$APP/generated" "$APP/proto" "$APP/assets" "$PKG/opt/rr-pilot-app/"
find "$PKG/opt/rr-pilot-app" -type d -name __pycache__ -prune -exec rm -rf {} +
install -m 755 "$ROOT/build/linux/pilot-app" "$PKG/usr/bin/pilot-app"
install -m 755 "$ROOT/build/linux/rr-pilot-uninstall" "$PKG/usr/bin/rr-pilot-uninstall"
install -m 644 "$ROOT/build/linux/pilot-app.desktop" "$PKG/usr/share/applications/rr-pilot-app.desktop"
install -m 644 "$APP/assets/lungs_breathability.png" "$PKG/usr/share/icons/hicolor/256x256/apps/rr-pilot-app.png"
install -m 644 "$ROOT/linux/gnome-extension/metadata.json" "$ROOT/linux/gnome-extension/extension.js" "$PKG/usr/share/rr-pilot-app/gnome-extension/"
cat > "$PKG/usr/bin/rr-pilot-install-gnome-focus" <<'EOF'
#!/bin/sh
set -eu
DEST="$HOME/.local/share/gnome-shell/extensions/rr-pilot-focus@rr-ops.com"
mkdir -p "$DEST"
install -m 644 /usr/share/rr-pilot-app/gnome-extension/metadata.json "$DEST/metadata.json"
install -m 644 /usr/share/rr-pilot-app/gnome-extension/extension.js "$DEST/extension.js"
if ! command -v gnome-extensions >/dev/null 2>&1; then
  echo 'gnome-extensions command not found; install GNOME Extensions support.' >&2
  exit 1
fi
gnome-extensions enable rr-pilot-focus@rr-ops.com || {
  echo 'Log out and back in, then run: gnome-extensions enable rr-pilot-focus@rr-ops.com' >&2
  exit 1
}
echo 'GNOME focus adapter installed and enabled.'
EOF
chmod 755 "$PKG/usr/bin/rr-pilot-install-gnome-focus"
cat > "$PKG/DEBIAN/control" <<EOF
Package: rr-pilot-app
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Maintainer: RR Operations
Depends: python3 (>= 3.10), python3-tk, python3-grpcio, python3-protobuf, python3-psutil, python3-pyperclip, xdotool, xclip, wl-clipboard, libglib2.0-bin
Description: RR Operations Star Citizen Pilot App
 Star Citizen telemetry companion with fail-closed foreground-process
 verification before automated /showlocation keyboard input.
EOF
cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database -q || true; fi
exit 0
EOF
cat > "$PKG/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
# User settings and logs are stored under XDG user directories and are preserved.
exit 0
EOF
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm"
chmod 755 "$PKG/DEBIAN"; chmod g-s "$PKG/DEBIAN"
dpkg-deb --build --root-owner-group "$PKG" "$DIST/rr-pilot-app_${VERSION}_all.deb"
echo "Built $DIST/rr-pilot-app_${VERSION}_all.deb"
