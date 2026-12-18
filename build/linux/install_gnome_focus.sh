#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST="$HOME/.local/share/gnome-shell/extensions/rr-pilot-focus@rr-ops.com"
mkdir -p "$DEST"
install -m 644 "$ROOT/linux/gnome-extension/metadata.json" "$DEST/metadata.json"
install -m 644 "$ROOT/linux/gnome-extension/extension.js" "$DEST/extension.js"
if ! command -v gnome-extensions >/dev/null 2>&1; then
  echo 'GNOME Extensions CLI not found. Install gnome-shell-extension-prefs or gnome-extensions-app.' >&2
  exit 1
fi
gnome-extensions enable rr-pilot-focus@rr-ops.com || {
  echo 'The extension was copied but GNOME did not enable it. Log out/in, then run:'
  echo 'gnome-extensions enable rr-pilot-focus@rr-ops.com'
  exit 1
}
echo 'RR Pilot App GNOME focus extension installed and enabled.'
