#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP="$ROOT/pilot_app"
BUILD="$ROOT/.linux_build"
DIST="$ROOT/dist/linux"
PYTHON="${PYTHON:-python3}"
rm -rf "$BUILD/venv" "$BUILD/pyinstaller" "$DIST/rr-pilot-app"
mkdir -p "$BUILD" "$DIST"
"$PYTHON" -m venv "$BUILD/venv"
VENV_PY="$BUILD/venv/bin/python"
"$VENV_PY" -m pip install --upgrade pip wheel
"$VENV_PY" -m pip install -r "$APP/requirements-runtime.txt" pyinstaller
# Tkinter is supplied by the Linux build image; PyInstaller collects Tcl/Tk.
(
  cd "$APP"
  "$VENV_PY" -m PyInstaller --noconfirm --clean --onedir --windowed \
    --name rr-pilot-app \
    --add-data 'proto:proto' --add-data 'generated:generated' --add-data 'assets:assets' \
    --collect-all grpc --collect-all google.protobuf --collect-all PIL \
    --collect-all psutil --collect-all pyperclip \
    --hidden-import sc_telemetry_pb2 --hidden-import sc_telemetry_pb2_grpc \
    --hidden-import grpc._cython.cygrpc \
    --distpath "$DIST" --workpath "$BUILD/pyinstaller" companion.py
)
APP_OUT="$DIST/rr-pilot-app"
test -x "$APP_OUT/rr-pilot-app"
test -d "$APP_OUT/_internal"
# Fail early if generated schema files or runtime resources were omitted.
test -f "$APP_OUT/_internal/generated/sc_telemetry_pb2.py"
test -f "$APP_OUT/_internal/proto/sc_telemetry.proto"
test -f "$APP_OUT/_internal/assets/lungs_breathability.png"
echo "Linux onedir bundle ready: $APP_OUT"
