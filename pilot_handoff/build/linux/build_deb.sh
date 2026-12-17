#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-1.0}"
DIST="$ROOT/dist/linux"
PKG="$ROOT/.linux_build/deb-pkg"
BUNDLE="$DIST/rr-pilot-app"
if [[ ! -x "$BUNDLE/rr-pilot-app" ]]; then
  "$ROOT/build/linux/build_bundle.sh"
fi
rm -rf "$PKG"
mkdir -p "$PKG/opt/rr-pilot-app/app" "$PKG/usr/bin" \
  "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/256x256/apps" \
  "$PKG/usr/share/rr-pilot-app/gnome-extension" "$PKG/DEBIAN"
cp -a "$BUNDLE/." "$PKG/opt/rr-pilot-app/app/"
install -m 755 "$ROOT/build/linux/pilot-app" "$PKG/usr/bin/pilot-app"
install -m 755 "$ROOT/build/linux/rr-pilot-uninstall" "$PKG/usr/bin/rr-pilot-uninstall"
install -m 644 "$ROOT/build/linux/pilot-app.desktop" "$PKG/usr/share/applications/rr-pilot-app.desktop"
install -m 644 "$ROOT/pilot_app/assets/lungs_breathability.png" "$PKG/usr/share/icons/hicolor/256x256/apps/rr-pilot-app.png"
install -m 644 "$ROOT/linux/gnome-extension/metadata.json" "$ROOT/linux/gnome-extension/extension.js" "$PKG/usr/share/rr-pilot-app/gnome-extension/"
cat > "$PKG/usr/bin/rr-pilot-install-gnome-focus" <<'INSTALLER'
#!/bin/sh
set -eu
DEST="$HOME/.local/share/gnome-shell/extensions/rr-pilot-focus@rr-ops.com"
mkdir -p "$DEST"
install -m 644 /usr/share/rr-pilot-app/gnome-extension/metadata.json "$DEST/metadata.json"
install -m 644 /usr/share/rr-pilot-app/gnome-extension/extension.js "$DEST/extension.js"
command -v gnome-extensions >/dev/null 2>&1 || { echo 'Install GNOME Extensions support first.' >&2; exit 1; }
gnome-extensions enable rr-pilot-focus@rr-ops.com || { echo 'Log out and back in, then enable the extension again.' >&2; exit 1; }
echo 'GNOME focus adapter installed and enabled.'
INSTALLER
chmod 755 "$PKG/usr/bin/rr-pilot-install-gnome-focus"
cat > "$PKG/DEBIAN/control" <<CONTROL
Package: rr-pilot-app
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Maintainer: RR Operations
Depends: libc6 (>= 2.35), libtk8.6, libtcl8.6, libx11-6, libxext6, libxrender1, libxft2, libfontconfig1, libfreetype6, xdotool, xclip, wl-clipboard, libglib2.0-0
Description: RR Operations Star Citizen Pilot App
 Bundled Star Citizen telemetry companion with foreground-process verification.
CONTROL
cat > "$PKG/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database -q || true; fi
exit 0
POSTINST
cat > "$PKG/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
exit 0
PRERM
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm"
dpkg-deb --build --root-owner-group "$PKG" "$DIST/rr-pilot-app_${VERSION}_amd64.deb"
echo "Built $DIST/rr-pilot-app_${VERSION}_amd64.deb"
