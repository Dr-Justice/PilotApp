"""
RR Operations Pilot App v1.0
- Reads the local GameTelemetryService gRPC stream at 127.0.0.1:2942.
- Optionally automates /showlocation using Windows keyboard input, then reads
  the coordinates Star Citizen places on the clipboard.
- Posts a combined telemetry packet to the configured ATC endpoint.

No game memory reading, process injection, screen capture, or game-file modification.
"""
from __future__ import annotations

import ctypes
import base64
from ctypes import wintypes
import importlib
import json
import logging
import os
import queue
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from auto_update import check_for_updates
from overlay import FPSOverlay
from oidc_client import authenticate_desktop, revoke_desktop_session, DesktopOIDCError, account_designation

APP_VERSION = "1.0"
TELEMETRY_ENDPOINT = "https://raccoonops.org/telemetry"

# Vehicle hull/shield extraction is intentionally disabled on 4.10.3 LIVE.
# The packet and server already reserve these fields for 5.0 LIVE.
ENABLE_VEHICLE_HEALTH_EXTRACTION = True
GAME_PROCESS = "StarCitizen.exe"
GRPC_TARGET = "127.0.0.1:2942"
TELEMETRY_STREAM_TIMEOUT_SECONDS = 6.0
# In a PyInstaller onedir build, keep writable/runtime data beside the executable.
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
# PyInstaller --onedir stores bundled data under sys._MEIPASS (the _internal
# directory), not beside the EXE. Keep immutable schema/stubs there while
# APP_DIR remains the executable directory for writable application data.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PROTO_PATH = RESOURCE_DIR / "proto" / "sc_telemetry.proto"
GENERATED_DIR = RESOURCE_DIR / "generated"
if sys.platform.startswith("linux"):
    _user_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "rr-pilot-app"
    _user_state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "rr-pilot-app"
    _user_config.mkdir(parents=True, exist_ok=True)
    _user_state.mkdir(parents=True, exist_ok=True)
    USER_SETTINGS_PATH = _user_config / "pilot_settings.json"
    LOG_PATH = _user_state / "pilot_app.log"
elif os.name == "nt":
    _user_config = Path(os.environ.get("APPDATA", Path.home())) / "RR Pilot App"
    _user_config.mkdir(parents=True, exist_ok=True)
    USER_SETTINGS_PATH = _user_config / "pilot_settings.json"
    LOG_PATH = _user_config / "pilot_app.log"
    _legacy_settings = APP_DIR / "pilot_settings.json"
    if _legacy_settings.is_file() and not USER_SETTINGS_PATH.exists():
        try:
            import shutil
            shutil.copy2(_legacy_settings, USER_SETTINGS_PATH)
        except Exception:
            pass
else:
    USER_SETTINGS_PATH = APP_DIR / "pilot_settings.json"
    LOG_PATH = APP_DIR / "pilot_app.log"
ENABLE_FILE_LOGGING = True
logger = logging.getLogger("pilot_app")
if ENABLE_FILE_LOGGING:
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        encoding="utf-8",
    )
else:
    logger.disabled = True

COORD_RE = re.compile(
    r"Coordinates:\s*x:\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s+"
    r"y:\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s+"
    r"z:\s*(-?(?:\d+(?:\.\d*)?|\.\d+))",
    re.IGNORECASE,
)

def ensure_star_citizen_telemetry_enabled():
    """Enable the per-user Star Citizen gRPC environment setting if needed.

    Star Citizen reads this environment variable when its process starts, so
    changing the persistent user setting cannot enable telemetry in a game
    process that is already running. No administrator privileges are needed.
    """
    if os.name != "nt":
        if sys.platform.startswith("linux"):
            return {"changed": False, "ok": True,
                    "message": "Linux telemetry must be enabled in the game launch environment. For Steam/Proton, add GRPC_CLIENT_SERVER_ENABLED=true %command% to the game's launch options, then fully restart the game."}
        return {"changed": False, "ok": False,
                "message": "Automatic telemetry setup is not available on this operating system."}

    variable = "GRPC_CLIENT_SERVER_ENABLED"
    try:
        import winreg
        key_path = r"Environment"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                registry_value, _value_type = winreg.QueryValueEx(key, variable)
            except FileNotFoundError:
                registry_value = None

            enabled_values = {"1", "true", "yes", "on"}
            if str(registry_value).strip().lower() in enabled_values:
                return {"changed": False, "ok": True,
                        "message": "Star Citizen telemetry is enabled in your Windows user settings."}

            winreg.SetValueEx(key, variable, 0, winreg.REG_SZ, "true")

        # Keep this process environment consistent for any child process started
        # later by the companion. Star Citizen already running will not inherit it.
        os.environ[variable] = "true"

        # Notify Windows applications that the user's environment has changed.
        try:
            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x001A
            SMTO_ABORTIFHUNG = 0x0002
            result = ctypes.c_size_t()
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                SMTO_ABORTIFHUNG, 5000, ctypes.byref(result)
            )
        except Exception:
            # Registry change is persistent even if the notification fails.
            pass

        return {"changed": True, "ok": True,
                "message": "Telemetry was enabled for your Windows user. Fully exit and restart the RSI Launcher and Star Citizen before connecting."}
    except Exception as exc:
        return {"changed": False, "ok": False,
                "message": f"Could not enable Star Citizen telemetry automatically: {exc}. Run: setx {variable} true"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()

def safe_telemetry_float(value, limit=1.0e7):
    """Reject non-finite and implausibly large float sentinel values."""
    number = float(value)
    if not (-limit < number < limit):
        return None
    return number

def display_number(value, suffix="", decimals=1):
    if value is None:
        return "—"
    return f"{value:.{decimals}f}{suffix}"

def gauge_percent(gauge):
    """Convert a telemetry Gauge(current, max) to a safe percentage."""
    if gauge is None:
        return None
    current = safe_telemetry_float(gauge.current)
    maximum = safe_telemetry_float(gauge.max)
    if current is None or maximum is None or maximum <= 0:
        return None
    return max(0.0, min(100.0, current / maximum * 100.0))

def parse_showlocation(text):
    if not text:
        return None
    match = COORD_RE.search(text.replace(",", ""))
    if not match:
        return None
    x, y, z = (float(v) for v in match.groups())
    return {"x": x, "y": y, "z": z}

def compile_proto():
    """Generate stubs in development; validate precompiled stubs in packaged builds."""
    pb2 = GENERATED_DIR / "sc_telemetry_pb2.py"
    pb2_grpc = GENERATED_DIR / "sc_telemetry_pb2_grpc.py"
    if getattr(sys, "frozen", False):
        # grpcio-tools is a build-time dependency only. PyInstaller bundles the
        # generated Python stubs under _internal/generated; never compile at runtime.
        if pb2.is_file() and pb2_grpc.is_file():
            return
        raise RuntimeError(
            "The packaged telemetry stubs are missing. Rebuild the Pilot App "
            "using the platform build script; do not run the executable from the build folder."
        )
    GENERATED_DIR.mkdir(exist_ok=True)
    if pb2.exists() and pb2_grpc.exists() and pb2.stat().st_mtime >= PROTO_PATH.stat().st_mtime:
        return
    try:
        from grpc_tools import protoc
    except ImportError as exc:
        raise RuntimeError("grpcio-tools is missing from the build environment. Run install_requirements.bat before building.") from exc
    result = protoc.main([
        "grpc_tools.protoc",
        f"-I{PROTO_PATH.parent}",
        f"--python_out={GENERATED_DIR}",
        f"--grpc_python_out={GENERATED_DIR}",
        str(PROTO_PATH),
    ])
    if result != 0 or not pb2.exists() or not pb2_grpc.exists():
        raise RuntimeError(f"Could not compile telemetry schema (protoc exit code {result}).")

def import_stubs():
    compile_proto()
    if str(GENERATED_DIR) not in sys.path:
        sys.path.insert(0, str(GENERATED_DIR))
    pb2 = importlib.import_module("sc_telemetry_pb2")
    pb2_grpc = importlib.import_module("sc_telemetry_pb2_grpc")
    return pb2, pb2_grpc

# Windows foreground-window guard and SendInput helpers.
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]

class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]

class INPUT_UNION(ctypes.Union):
    # The union must include the largest native INPUT member, not only
    # KEYBDINPUT. Otherwise sizeof(INPUT) is too small on 64-bit Windows
    # and SendInput fails with ERROR_INVALID_PARAMETER (87).
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]

class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", INPUT_UNION)]

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_V = 0x56

def is_star_citizen_foreground():
    if sys.platform.startswith("linux"):
        try:
            from linux_platform import is_star_citizen_foreground as linux_focus_check
            return linux_focus_check()
        except Exception:
            return False
    if os.name != "nt":
        return False
    try:
        import psutil
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return False
        return psutil.Process(pid.value).name().lower() == GAME_PROCESS.lower()
    except Exception:
        return False

# Hardware scan codes for the keys used by /showlocation.
SC_RETURN = 0x1C
SC_LCONTROL = 0x1D
SC_V = 0x2F
SC_F12 = 0x58

def _input_key(vk=0, scan=0, flags=0):
    # When a scan code is supplied, use KEYEVENTF_SCANCODE and leave wVk zero.
    if scan:
        flags |= KEYEVENTF_SCANCODE
        vk = 0
    ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return INPUT(INPUT_KEYBOARD, INPUT_UNION(ki=ki))

def _send_key_batch(events):
    """Send a small keyboard batch and fail with the native Windows error."""
    array_type = INPUT * len(events)
    inputs = array_type(*events)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
    ctypes.set_last_error(0)
    sent = user32.SendInput(len(events), inputs, ctypes.sizeof(INPUT))
    if sent != len(events):
        error_code = ctypes.get_last_error()
        raise OSError(
            f"SendInput accepted {sent} of {len(events)} keyboard events "
            f"(Windows error {error_code})."
        )

def send_showlocation_command(chat_hidden=False):
    """
    Send /showlocation through Global Chat.
    If the chat display is hidden, F12 reveals it for the command and is
    sent again afterward to restore the hidden state.
    """
    if sys.platform.startswith("linux"):
        from linux_platform import send_showlocation_command as linux_send
        return linux_send(chat_hidden=chat_hidden)
    if os.name != "nt":
        raise RuntimeError("Automatic chat input is unavailable on this operating system.")
    if not is_star_citizen_foreground():
        raise RuntimeError("Star Citizen is not the foreground application.")

    f12_toggled_on = False
    try:
        if chat_hidden:
            if not is_star_citizen_foreground():
                raise RuntimeError("Star Citizen lost foreground focus before chat reveal.")
            _send_key_batch([
                _input_key(scan=SC_F12),
                _input_key(scan=SC_F12, flags=KEYEVENTF_KEYUP),
            ])
            f12_toggled_on = True
            time.sleep(0.050)

        # Revalidate before every separate input stage; never trust an earlier check.
        if not is_star_citizen_foreground():
            raise RuntimeError("Star Citizen lost foreground focus before opening chat.")
        _send_key_batch([
            _input_key(scan=SC_RETURN),
            _input_key(scan=SC_RETURN, flags=KEYEVENTF_KEYUP),
        ])
        time.sleep(0.050)

        if not is_star_citizen_foreground():
            raise RuntimeError("Star Citizen lost foreground focus before pasting the command.")
        _send_key_batch([
            _input_key(scan=SC_LCONTROL),
            _input_key(scan=SC_V),
            _input_key(scan=SC_V, flags=KEYEVENTF_KEYUP),
            _input_key(scan=SC_LCONTROL, flags=KEYEVENTF_KEYUP),
        ])
        time.sleep(0.050)

        if not is_star_citizen_foreground():
            raise RuntimeError("Star Citizen lost foreground focus before submitting the command.")
        _send_key_batch([
            _input_key(scan=SC_RETURN),
            _input_key(scan=SC_RETURN, flags=KEYEVENTF_KEYUP),
        ])
        time.sleep(0.050)
    finally:
        # Restore the user's hidden-chat state even if a later input stage fails.
        if f12_toggled_on and is_star_citizen_foreground():
            _send_key_batch([
                _input_key(scan=SC_F12),
                _input_key(scan=SC_F12, flags=KEYEVENTF_KEYUP),
            ])

def capture_showlocation(pyperclip, timeout=6.0, chat_hidden=False):
    """
    Preserve the user's clipboard, paste /showlocation into game chat,
    and capture the coordinate line written back by Star Citizen.
    """
    if not is_star_citizen_foreground():
        raise RuntimeError("Star Citizen is not the verified foreground application; clipboard and keyboard were left untouched.")
    old_clipboard = pyperclip.paste()
    try:
        # Recheck immediately before modifying the clipboard and injecting input.
        if not is_star_citizen_foreground():
            raise RuntimeError("Star Citizen focus changed; no command was sent.")
        pyperclip.copy("/showlocation")
        send_showlocation_command(chat_hidden=chat_hidden)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.10)
            if not is_star_citizen_foreground():
                raise RuntimeError("Star Citizen lost foreground focus while waiting for coordinates; acquisition aborted.")
            current = pyperclip.paste()
            position = parse_showlocation(current)
            if position:
                return position, current, current != "/showlocation"
        raise RuntimeError("No /showlocation coordinates appeared on the clipboard.")
    finally:
        # Restore the pilot's prior clipboard contents after consuming the game output.
        try:
            pyperclip.copy(old_clipboard or "")
        except Exception:
            pass

def post_json_response(url, token, payload, timeout=4):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw.decode("utf-8")) if raw else {}

def post_json(url, token, payload, timeout=4):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        response.read()
        return response.status


class SciToggle(tk.Frame):
    """Metallic blue, raised toggle inspired by the supplied reference."""
    def __init__(self, parent, text, variable, colors, off_text, on_text, **kwargs):
        self.colors = colors
        self.variable = variable
        self.off_text = off_text
        self.on_text = on_text
        self._hover = False
        self._switch_image = None
        bg = colors.get("bg", "#070D12")
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0, **kwargs)
        self.title = tk.Label(self, text=text, bg=bg, fg=colors.get("text", "#DCEAF0"),
                              font=("Bahnschrift", 10), anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        self.value = tk.Label(self, bg=bg, fg=colors.get("accent_active", "#B2FFF1"),
                              font=("Bahnschrift", 9, "bold"), width=9, anchor="e")
        self.value.pack(side="right", padx=(10, 12))
        self.canvas = tk.Canvas(self, width=96, height=48, bg=bg,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack(side="right")
        for widget in (self, self.title, self.value, self.canvas):
            widget.bind("<Button-1>", self._toggle)
            widget.bind("<Enter>", self._hover_on)
            widget.bind("<Leave>", self._hover_off)
        self.variable.trace_add("write", self._draw)
        self._draw()

    def _toggle(self, _event=None):
        self.variable.set(not bool(self.variable.get()))

    def _hover_on(self, _event=None):
        self._hover = True
        self._draw()

    def _hover_off(self, _event=None):
        self._hover = False
        self._draw()

    @staticmethod
    def _mix(a, b, amount):
        a = tuple(int(a[i:i+2], 16) for i in (1, 3, 5))
        b = tuple(int(b[i:i+2], 16) for i in (1, 3, 5))
        return "#" + "".join(f"{round(a[i] + (b[i]-a[i])*amount):02X}" for i in range(3))

    def _draw(self, *_args):
        from PIL import Image, ImageDraw, ImageFilter, ImageTk

        c = self.colors
        active = bool(self.variable.get())
        self.value.configure(text=self.on_text if active else self.off_text)
        scale, width, height = 4, 96, 48
        im = Image.new("RGBA", (width*scale, height*scale), (0, 0, 0, 0))
        shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (5*scale, 8*scale, 94*scale, 43*scale),
            radius=18*scale, fill=(0, 0, 0, 150))
        im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(2.4*scale)))

        bezel = Image.new("RGBA", im.size, (0, 0, 0, 0))
        bd = ImageDraw.Draw(bezel)
        bx0, by0, bx1, by1 = 3*scale, 6*scale, 94*scale, 38*scale
        top = c.get("white", "#FFFFFF")
        bottom = c.get("border", "#505050")
        for y in range(by0, by1+1):
            t = (y-by0)/(by1-by0)
            bd.line((bx0, y, bx1, y), fill=self._mix(top, bottom, t), width=1)
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (bx0, by0, bx1, by1), radius=18*scale, fill=255)
        im.alpha_composite(Image.composite(bezel, Image.new("RGBA", im.size), mask))

        d = ImageDraw.Draw(im)
        d.rounded_rectangle((5*scale, 8*scale, 92*scale, 36*scale),
                            radius=14*scale, outline=c.get("white", "#FFFFFF"), width=scale)
        d.rounded_rectangle((8*scale, 10*scale, 89*scale, 34*scale),
                            radius=12*scale, fill=c.get("entry", "#101010"),
                            outline=c.get("border", "#505050"), width=scale)
        channel = Image.new("RGBA", im.size, (0, 0, 0, 0))
        cd = ImageDraw.Draw(channel)
        for y in range(11*scale, 34*scale):
            t = (y-11*scale)/(23*scale)
            cd.line((9*scale, y, 88*scale, y),
                    fill=self._mix(c.get("panel_alt", "#252525"), c.get("bg", "#000000"), t),
                    width=1)
        cm = Image.new("L", im.size, 0)
        ImageDraw.Draw(cm).rounded_rectangle(
            (9*scale, 11*scale, 88*scale, 33*scale), radius=11*scale, fill=255)
        im.alpha_composite(Image.composite(channel, Image.new("RGBA", im.size), cm))

        cx, cy, radius = (72 if active else 25)*scale, 22*scale, 19*scale
        knob_shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(knob_shadow).ellipse(
            (cx-radius, cy-radius+2*scale, cx+radius, cy+radius+2*scale),
            fill=(0, 0, 0, 190))
        im.alpha_composite(knob_shadow.filter(ImageFilter.GaussianBlur(1.8*scale)))
        d = ImageDraw.Draw(im)
        accent = c.get("accent", "#FFEB00") if active else c.get("muted", "#929292")
        accent_active = c.get("accent_active", accent)
        d.ellipse((cx-radius, cy-radius, cx+radius, cy+radius),
                  fill=c.get("panel_alt", "#252525"), outline=c.get("white", "#FFFFFF"), width=scale)
        d.ellipse((cx-radius+scale, cy-radius+scale, cx+radius-scale, cy+radius-scale),
                  fill=accent, outline=c.get("border", "#505050"), width=scale)
        face = Image.new("RGBA", im.size, (0, 0, 0, 0))
        fd = ImageDraw.Draw(face)
        fr = 14*scale
        for y in range(cy-fr, cy+fr+1):
            t = (y-(cy-fr))/(2*fr)
            fd.line((cx-fr, y, cx+fr, y),
                    fill=self._mix(accent_active, accent, t), width=1)
        fm = Image.new("L", im.size, 0)
        ImageDraw.Draw(fm).ellipse((cx-fr, cy-fr, cx+fr, cy+fr), fill=255)
        im.alpha_composite(Image.composite(face, Image.new("RGBA", im.size), fm))
        d = ImageDraw.Draw(im)
        d.ellipse((cx-fr, cy-fr, cx+fr, cy+fr),
                  outline=c.get("border", "#505050"), width=scale)
        d.arc((cx-fr+2*scale, cy-fr+2*scale, cx+fr-2*scale, cy+fr-2*scale),
              start=195, end=345, fill=c.get("white", "#FFFFFF"), width=scale)
        if self._hover:
            overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ImageDraw.Draw(overlay).rounded_rectangle(
                (5*scale, 8*scale, 92*scale, 36*scale),
                radius=14*scale, outline=(*tuple(int(c.get("accent", "#FFEB00")[i:i+2], 16) for i in (1, 3, 5)), 100),
                width=scale)
            im.alpha_composite(overlay)
        im = im.resize((width, height), Image.Resampling.LANCZOS)
        self._switch_image = ImageTk.PhotoImage(im)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._switch_image, anchor="nw")

class SciButton(tk.Canvas):
    """Custom clipped-corner avionics button with hover and pressed states."""
    def __init__(self, parent, text, command, colors, kind="normal", **kwargs):
        self.text = text
        self.command = command
        self.colors = colors
        self.kind = kind
        self._hover = False
        self._pressed = False
        width = max(150, int(len(text) * 8.2 + 48))
        super().__init__(parent, width=width, height=44,
                         bg=colors.get("bg", "#070D12"), highlightthickness=0,
                         bd=0, cursor="hand2", **kwargs)
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._down)
        self.bind("<ButtonRelease-1>", self._up)
        self._draw()

    def _enter(self, event=None):
        self._hover = True
        self._draw()

    def _leave(self, event=None):
        self._hover = False
        self._pressed = False
        self._draw()

    def _down(self, event=None):
        self._pressed = True
        self._draw()

    def _up(self, event=None):
        was_inside = event is not None and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if was_pressed and was_inside and callable(self.command):
            self.command()

    def _draw(self, event=None):
        c = self.colors
        w, h = max(self.winfo_width(), 80), max(self.winfo_height(), 36)
        self.delete("all")
        if self.kind == "danger":
            edge, fill = c.get("danger", "#F06B68"), c.get("button", "#252525")
        else:
            edge, fill = c.get("border", "#505050"), c.get("button", "#252525")
        if self._hover:
            fill = c.get("panel_alt", "#252525")
            if self.kind != "danger":
                edge = c.get("accent_active", c.get("accent", "#FFEB00"))
        if self._pressed:
            fill = c.get("surface", "#171717")
        cut = 10
        points = [cut, 1, w-18, 1, w-1, 12, w-1, h-cut, w-12, h-1, 1, h-1, 1, cut]
        self.create_polygon(points, fill=fill, outline=edge, width=2 if self._hover else 1)
        self.create_line(cut+3, 3, min(w-36, 42), 3, fill=edge, width=2)
        self.create_text(w/2, h/2+1, text=self.text, fill=c.get("white", "#FFFFFF"),
                         font=("Bahnschrift", 10), anchor="center")

class Companion:
    def __init__(self, root):
        self.root = root
        self.root.title("RR Pilot App")
        # Settings uses a compact footprint; the operations screen restores
        # the larger minimum dimensions needed for its additional controls.
        self.root.geometry("600x600")
        self.root.minsize(600, 600)
        self.running = False
        self.grpc_thread = None
        self.location_thread = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()

        # Telemetry authentication state.
        self.telemetry_passphrase = ""
        self.telemetry_prompt_lock = threading.Lock()
        self.telemetry_auth_pending = False

        self.latest = {}
        self.latest_position = None
        self.position_time = None
        # Only these six gauge values persist when a telemetry frame omits them.
        self.persistent_gauge_values = {
            "HEALTH": None,
            "OXYGEN": None,
            "HUNGER": None,
            "THIRST": None,
            "hull_health": None,
            "shield_health": None,
        }
        self.pilot_is_seated = False
        self.last_command_time = None
        self.telemetry_frames = 0
        self.last_telemetry_monotonic = None
        self.game_not_in_game_reported = False
        self.telemetry_state_lock = threading.RLock()
        self.position_fixes = 0
        self.last_post_monotonic = 0.0
        self.packet_sequence = 0
        self.client_session_id = uuid.uuid4().hex
        self.pending_life_events = []
        self.last_event_signature = None
        self.last_grpc_event_frame_signature = None
        self.last_grpc_actor_signature = None
        self._telemetry_ui_lock = threading.Lock()
        self._telemetry_ui_pending = False
        self._telemetry_ui_state = None
        self._outbound_queue = queue.Queue(maxsize=1)
        self._outbound_thread = None
        self._outbound_stop = threading.Event()

        self.callsign = tk.StringVar()
        self.flight_password = tk.StringVar()
        self.access_token = ""
        self.authenticated_subject = ""
        self.authenticated_role = ""
        self.authenticated_is_owner = False
        self.auth_button = None
        self.auth_in_progress = False
        self.auth_status = tk.StringVar(value="NOT SIGNED IN // FLEETTRACKER REQUIRED")
        self.interval = tk.StringVar(value="5")
        self.auto_location = tk.BooleanVar(value=True)
        saved_settings = self._load_user_settings()
        self.telemetry_passphrase = str(
            saved_settings.get("telemetry_passphrase", "") or ""
        )
        self.chat_hidden = tk.BooleanVar(value=bool(saved_settings.get("chat_hidden", False)))
        self.my_ship_has_atc = tk.BooleanVar(value=bool(saved_settings.get("my_ship_has_atc", False)))
        self.my_ship_has_atc.trace_add("write", self._on_my_ship_has_atc_changed)
        self.chat_hidden.trace_add("write", self._save_user_settings)
        self.status = tk.StringVar(value="Stopped")
        self.grpc_status = tk.StringVar(value="Not connected")
        self.location_status = tk.StringVar(value="No position fix yet")
        self.ship_status = tk.StringVar(value="Ship: —")
        self.instruments_status = tk.StringVar(value="Speed — | Altitude — | Vertical —")
        self.sent_status = tk.StringVar(value="0 telemetry packets sent")
        self.telemetry_setup = ensure_star_citizen_telemetry_enabled()
        self.flight_connected = False
        self.atc_connected = False
        self.flight_members = []
        self._flight_member_visual_signature = None
        self.flight_group_enabled = True
        self.flight_poll_thread = None
        self.start_button = None
        self.stop_button = None
        self._configure_theme()

        # Restore the standard Windows title bar, border, and system controls.
        # The window can grow freely; only the usability minimum is enforced.
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.fps_overlay = FPSOverlay(self.root, is_star_citizen_foreground)

    @staticmethod
    def _load_user_settings():
        try:
            with USER_SETTINGS_PATH.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _on_my_ship_has_atc_changed(self, *_args):
        """Persist the Pilot/Carrier selection and update live packet configuration."""
        enabled = bool(self.my_ship_has_atc.get())
        # The role switch remains interactive after Connect. Keep the immutable
        # connection snapshot in sync so subsequent telemetry packets carry
        # the new preference without requiring a reconnect.
        cfg = getattr(self, "cfg", None)
        if isinstance(cfg, dict):
            cfg["my_ship_has_atc"] = enabled
        self._save_user_settings()

    def _save_user_settings(self, *_args):
        try:
            USER_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = USER_SETTINGS_PATH.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump({
                    "my_ship_has_atc": bool(self.my_ship_has_atc.get()),
                    "chat_hidden": bool(self.chat_hidden.get()),
                    "telemetry_passphrase": self.telemetry_passphrase,
                }, handle, indent=2)
            temporary.replace(USER_SETTINGS_PATH)
        except OSError as exc:
            if hasattr(self, "log"):
                self.log(f"Could not save Pilot App preferences: {exc}")

    def _configure_theme(self):
        # Raccoon Raccoons organization palette: black, charcoal, silver,
        # and yellow reserved for highlights and active-state indicators.
        self.colors = {
            "bg": "#000000", "surface": "#171717", "panel": "#171717",
            "panel_alt": "#252525", "border": "#505050", "text": "#EBEBEB",
            "muted": "#929292", "accent": "#FFEB00", "accent_active": "#FFEB00",
            "amber": "#BDBDBD", "danger": "#F06B68", "button": "#252525",
            "entry": "#101010", "white": "#FFFFFF", "cyan": "#BDBDBD",
        }
        self.root.configure(bg=self.colors["bg"])
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        c = self.colors
        style.configure("TFrame", background=c["bg"])
        # Interior groups are deliberately frameless; the angular panel shell
        # supplies the sci-fi geometry without stacking rectangular boxes.
        style.configure("Card.TFrame", background=c["bg"], relief="flat", borderwidth=0)
        style.configure("Inset.TFrame", background=c["bg"], relief="flat", borderwidth=0)
        style.configure("Tile.TFrame", background=c["bg"], relief="flat", borderwidth=0)
        style.configure("TLabel", background=c["bg"], foreground=c["text"],
                        font=("Bahnschrift", 11))
        style.configure("Muted.TLabel", background=c["bg"], foreground=c["muted"],
                        font=("Bahnschrift", 10))
        style.configure("Card.TLabel", background=c["bg"], foreground=c["text"],
                        font=("Bahnschrift", 11))
        style.configure("Muted.Card.TLabel", background=c["bg"], foreground=c["muted"],
                        font=("Bahnschrift", 10))
        style.configure("Header.TLabel", background=c["bg"], foreground=c["accent"],
                        font=("Bahnschrift", 19))
        style.configure("Section.TLabel", background=c["bg"], foreground=c["accent"],
                        font=("Bahnschrift", 13))
        style.configure("Tile.Label", background=c["bg"], foreground=c["muted"],
                        font=("Consolas", 9, "bold"))
        style.configure("Tile.Value.TLabel", background=c["bg"], foreground=c["white"],
                        font=("Consolas", 20, "bold"))
        style.configure("Eyebrow.TLabel", background=c["bg"], foreground=c["amber"],
                        font=("Consolas", 9, "bold"))
        style.configure("Metric.TLabel", background=c["bg"], foreground=c["white"],
                        font=("Consolas", 21, "bold"))
        style.configure("TEntry", fieldbackground=c["entry"], foreground=c["text"],
                        insertcolor=c["accent"], bordercolor=c["border"], padding=11, font=("Bahnschrift", 12),
                        relief="flat", borderwidth=0)
        style.configure("TButton", background=c["button"], foreground=c["text"],
                        bordercolor=c["border"], padding=(18, 11),
                        font=("Bahnschrift", 10), relief="flat", borderwidth=0)
        style.map("TButton", background=[("active", c["panel_alt"]), ("disabled", c["surface"])],
                  foreground=[("disabled", "#667984")])
        # Primary actions remain neutral; organizational yellow is reserved
        # for highlights and active-state indicators rather than button fills.
        style.configure("Accent.TButton", background=c["button"], foreground=c["text"],
                        bordercolor=c["border"], relief="flat", borderwidth=0)
        style.map("Accent.TButton", background=[("active", c["panel_alt"])])
        style.configure("Danger.TButton", background="#642F36", foreground=c["white"],
                        bordercolor=c["danger"], relief="flat", borderwidth=0)
        style.map("Danger.TButton", background=[("active", "#873B43")])
        style.configure("TCheckbutton", background=c["panel"], foreground=c["text"],
                        font=("Bahnschrift", 10))
        style.map("TCheckbutton", foreground=[("active", c["accent"])])

    def _clear_screen(self):
        # Remove screen-specific global wheel bindings before destroying the
        # previous canvas, preventing stale callbacks after reconnecting.
        self.root.unbind_all("<MouseWheel>")
        # The FPS overlay is a separate Toplevel owned by the root. Preserve
        # it while replacing the legacy settings/operations screen; otherwise
        # the first screen transition destroys the overlay and its child HUDs.
        overlay_window = getattr(getattr(self, "fps_overlay", None),
                                 "overlay_window", None)
        persistent = [overlay_window] if overlay_window is not None else []
        for child in self.root.winfo_children():
            if child not in persistent:
                child.destroy()

    def _build(self):
        self._show_settings()

    def _header(self, parent, subtitle, operations=False):
        header = ttk.Frame(parent)
        header.pack(fill="x", pady=(0, 20))
        # A thin HUD rail and segmented signal marks replace the old boxed header.
        rail = tk.Canvas(header, height=4, bg=self.colors["bg"], highlightthickness=0)
        rail.pack(fill="x", pady=(0, 10 if operations else 12))
        rail.bind("<Configure>", lambda e, w=rail: (w.delete("all"),
            w.create_rectangle(0, 1, e.width * .72, 3, fill=self.colors["accent"], outline=""),
            w.create_rectangle(e.width * .74, 1, e.width * .82, 3, fill=self.colors["cyan"], outline=""),
            w.create_rectangle(e.width * .84, 1, e.width * .90, 3, fill=self.colors["border"], outline="")))
        left = ttk.Frame(header)
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="PILOT OPERATIONS", style="Header.TLabel").pack(anchor="w")
        if not operations:
            ttk.Label(left, text=subtitle, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        right = ttk.Frame(header)
        right.pack(side="right", anchor="ne", padx=(12, 0))
        if operations:
            ttk.Label(right, text=f"Client v{APP_VERSION}", style="Muted.TLabel").pack(anchor="e")
        else:
            ttk.Label(right, text="◈  STAR CITIZEN  /  FLIGHT SYSTEMS", style="Eyebrow.TLabel").pack(anchor="e")
            ttk.Label(right, text=f"CLIENT  v{APP_VERSION}   •   LINK READY", style="Muted.TLabel").pack(anchor="e", pady=(5, 0))

    def _card(self, parent, title, subtitle=None, compact=False):
        # Chamfered, HUD-style panel shell. Content sits inside a frameless
        # surface; angled corners and luminous rails are drawn independently.
        shell = tk.Frame(parent, bg=self.colors["bg"], highlightthickness=0, bd=0)
        shell.pack(fill="x", pady=(0, 14))
        canvas = tk.Canvas(shell, height=92, bg=self.colors["bg"], highlightthickness=0, bd=0)
        canvas.place(x=0, y=0, relwidth=1, relheight=1)
        content = ttk.Frame(shell, style="Card.TFrame", padding=10 if compact else 18)
        content.pack(fill="x", padx=3, pady=3)
        def draw(event=None):
            w = max(shell.winfo_width(), 80)
            h = max(shell.winfo_height(), 50)
            cut = 13
            canvas.configure(width=w, height=h)
            canvas.delete("all")
            # Complete chamfered perimeter: the former broken brackets could
            # read as missing edges at some window sizes / DPI settings.
            rail = self.colors["border"]
            points = [cut, 1, w-22, 1, w-2, 21, w-2, h-22,
                      w-22, h-2, 21, h-2, 1, h-22, 1, cut, cut, 1]
            canvas.create_line(*points, fill=rail, width=1, joinstyle="round")
            # Accent segments preserve the operations-console visual language.
            canvas.create_line(cut, 1, min(w-70, 220), 1,
                               fill=self.colors["accent"], width=2)
            canvas.create_line(w-62, 1, w-22, 1,
                               fill=self.colors["cyan"], width=2)
            canvas.create_line(1, h-36, 1, h-22,
                               fill=self.colors["accent"], width=2)
        shell.bind("<Configure>", draw)
        # Content is raised above the decorative canvas.
        content.lift()
        heading = ttk.Frame(content, style="Card.TFrame")
        heading.pack(fill="x", pady=(0, 2 if subtitle else (5 if compact else 10)))
        ttk.Label(heading, text=f"◈  {title}", style="Section.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(content, text=subtitle, style="Card.TLabel", wraplength=500).pack(anchor="w", pady=(5, 12))
        return content

    def _show_settings(self):
        self.root.minsize(600, 600)
        self.root.geometry("600x600")
        self._clear_screen()
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)
        self._header(outer, "INITIALIZE LINK  /  CONNECTION CONFIGURATION")
        card = self._card(outer, "PILOT CONFIGURATION",
                          "Enter your flight credentials and choose your connection preferences.")
        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x", pady=(4, 8))
        self._entry(form, "Callsign", self.callsign, 0)
        self._entry(form, "Flight Password", self.flight_password, 1, show="•")
        ttk.Separator(card, orient="horizontal" ).pack(fill="x", pady=(10, 8))
        auth_row = ttk.Frame(card, style="Card.TFrame")
        auth_row.pack(fill="x", pady=(0, 8))
        self.auth_button = SciButton(
            auth_row, text="SIGN IN WITH FLEETTRACKER",
            command=self.sign_in, colors=self.colors, kind="accent"
        )
        self.auth_button.pack(side="left")
        ttk.Label(auth_row, textvariable=self.auth_status, style="Muted.TLabel").pack(
            side="left", padx=(12, 0), fill="x", expand=True
        )
        SciToggle(card, text="Game chat", variable=self.chat_hidden, colors=self.colors,
                  off_text="OPEN", on_text="CLOSED").pack(fill="x", pady=5)
        SciToggle(card, text="Connection role", variable=self.my_ship_has_atc, colors=self.colors,
                  off_text="PILOT", on_text="CARRIER").pack(fill="x", pady=5)
        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(12, 0))
        SciButton(buttons, text="TEST CONNECTION", command=self.test_server,
                  colors=self.colors).pack(side="left")
        SciButton(buttons, text="INITIALIZE FLIGHT LINK", command=self.connect_to_flight,
                  colors=self.colors, kind="accent").pack(side="right")
        setup_message = self.telemetry_setup.get("message", "")
        if self.telemetry_setup.get("changed"):
            setup_message = "TELEMETRY SETTING ENABLED  /  RESTART RSI LAUNCHER + STAR CITIZEN BEFORE CONNECTING"
        elif not self.telemetry_setup.get("ok", False):
            setup_message = "TELEMETRY SETUP WARNING  /  " + setup_message
        self.settings_status = tk.StringVar(value=setup_message or "LINK STANDBY")
        ttk.Label(outer, textvariable=self.settings_status, style="Muted.TLabel", wraplength=500).pack(anchor="w", pady=(12, 0))

    def sign_in(self):
        if self.access_token or self.auth_in_progress:
            return
        self.auth_in_progress = True
        if self.auth_button:
            self.auth_button.text = "WAITING FOR FLEETTRACKER"
            self.auth_button._draw()
        self.auth_status.set("OPENING SECURE SIGN-IN // WAITING FOR BROWSER")
        def worker():
            try:
                result = authenticate_desktop()
                token = result["access_token"]
                def success():
                    self.access_token = token
                    self.authenticated_subject = str(result.get("subject") or "")
                    self.authenticated_role = str(result.get("role") or "Member")
                    self.authenticated_is_owner = bool(result.get("is_owner", False))
                    designation = account_designation(self.authenticated_role, self.authenticated_is_owner)
                    self.auth_status.set("AUTHENTICATED // " + designation.upper())
                    self.auth_in_progress = False
                    if self.auth_button:
                        self.auth_button.text = "FLEETTRACKER AUTHENTICATED"
                        self.auth_button._draw()
                    self.log("FleetTracker authentication succeeded; server-issued Pilot App session established.")
                self.root.after(0, success)
            except Exception as exc:
                message = str(exc)
                def failed():
                    self.auth_status.set("SIGN-IN FAILED // RETRY")
                    self.auth_in_progress = False
                    if self.auth_button:
                        self.auth_button.text = "SIGN IN WITH FLEETTRACKER"
                        self.auth_button._draw()
                    messagebox.showerror("FleetTracker sign-in failed", message, parent=self.root)
                self.root.after(0, failed)
        threading.Thread(target=worker, daemon=True, name="FleetTrackerOIDC").start()

    def _show_operations(self):
        # Keep the operations page fully visible at its minimum size.
        # The complete status and flight-network layout in the reference
        # screenshot needs approximately 1,100 px of window height.
        self.root.minsize(600, 600)
        self.root.geometry("600x800")
        self._clear_screen()
        # The operational screen can grow taller than the window when the
        # Aircraft card switches to player survival status. Keep every control,
        # including DISCONNECT FROM ALL, reachable in a vertically scrollable
        # viewport rather than allowing the bottom controls to be clipped.
        viewport = ttk.Frame(self.root)
        viewport.pack(fill="both", expand=True)
        canvas = tk.Canvas(viewport, bg=self.colors["bg"], highlightthickness=0, borderwidth=0)
        self.operations_canvas = canvas
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        outer = ttk.Frame(canvas, padding=28)
        window_id = canvas.create_window((0, 0), window=outer, anchor="nw")

        def update_scroll_region(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def fit_content_width(event):
            canvas.itemconfigure(window_id, width=event.width)

        outer.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", fit_content_width)

        # Windows mouse-wheel scrolling; the visible scrollbar remains usable
        # on all platforms even where wheel events differ.
        def on_mousewheel(event):
            if getattr(event, "delta", 0):
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind_all("<MouseWheel>", on_mousewheel)
        self._header(outer, "FLIGHT NETWORK ACTIVE  /  LIVE SYSTEMS MONITOR", operations=True)

        aircraft = self._card(outer, "01  /  PLATFORM & CREW STATUS", compact=True)
        self.own_ship_label = ttk.Label(aircraft, text="SHIP  /  —", style="Card.TLabel")
        # Show the ship identity only while the pilot is seated in a vehicle.
        # The Aircraft card switches between vehicle systems while seated and
        # player survival/environment status while on foot or in EVA.
        self.seated_aircraft_frame = ttk.Frame(aircraft, style="Card.TFrame")
        self.seated_aircraft_frame.pack(fill="x")
        metrics = ttk.Frame(self.seated_aircraft_frame, style="Card.TFrame")
        metrics.pack(fill="x")
        self.shield_value = tk.StringVar(value="UNAVAILABLE")
        self.hull_value = tk.StringVar(value="UNAVAILABLE")
        self.shield_bar = self._make_health_bar(metrics, "SHIELD INTEGRITY", "#00d2ff")
        self.hull_bar = self._make_health_bar(metrics, "HULL INTEGRITY", "#39ff75", hull=True)
        self.shield_bar["frame"].grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.hull_bar["frame"].grid(row=0, column=1, sticky="nsew")
        metrics.columnconfigure(0, weight=1)
        metrics.columnconfigure(1, weight=1)
        self.own_instruments_label = ttk.Label(self.seated_aircraft_frame, text="SPEED —   ALTITUDE —   VERTICAL —", style="Card.TLabel")
        self.own_instruments_label.pack(anchor="w", pady=(12, 0))

        self.player_status_frame = ttk.Frame(aircraft, style="Card.TFrame")
        self.player_state_label = ttk.Label(self.player_status_frame, text="PLAYER STATUS  /  WAITING FOR TELEMETRY", style="Section.TLabel")
        self.player_state_label.pack(anchor="w", pady=(2, 5))
        vitals_grid = ttk.Frame(self.player_status_frame, style="Card.TFrame")
        vitals_grid.pack(fill="x")
        self.vital_values = {
            "HEALTH": tk.StringVar(value="—"),
            "OXYGEN": tk.StringVar(value="—"),
            "HUNGER": tk.StringVar(value="—"),
            "THIRST": tk.StringVar(value="—"),
        }
        for index, (name, variable) in enumerate(self.vital_values.items()):
            tile = ttk.Frame(vitals_grid, style="Tile.TFrame", padding=10)
            tile.grid(row=index // 2, column=index % 2, sticky="nsew", padx=(0 if index % 2 == 0 else 8, 0), pady=(0, 6))
            ttk.Label(tile, text=f"▸  {name}", style="Tile.Label").pack(anchor="w")
            ttk.Label(tile, textvariable=variable, style="Tile.Value.TLabel").pack(anchor="w", pady=(4, 0))
        vitals_grid.columnconfigure(0, weight=1)
        vitals_grid.columnconfigure(1, weight=1)
        # Breathability is a compact third readout tile, aligned with the
        # health/oxygen/hunger/thirst tiles rather than spanning the card.
        self.atmosphere_indicator = ttk.Frame(vitals_grid, style="Tile.TFrame", padding=10)
        self.atmosphere_indicator.grid(row=2, column=0, sticky="nsew", padx=(0, 8), pady=(0, 6))
        ttk.Label(self.atmosphere_indicator, text="▸  BREATHABILITY", style="Tile.Label").pack(anchor="w")
        self.lungs_image = tk.PhotoImage(file=str(RESOURCE_DIR / "assets" / "lungs_breathability.png")).subsample(10, 10)
        self.lungs_image_label = tk.Label(self.atmosphere_indicator, image=self.lungs_image,
                                          bg=self.colors["bg"], bd=0, highlightthickness=0)
        self.lungs_image_label.pack(side="left", padx=(0, 8), pady=(4, 0))
        self.atmosphere_value = tk.StringVar(value="UNKNOWN")
        self.atmosphere_label = tk.Label(self.atmosphere_indicator, textvariable=self.atmosphere_value,
                                         bg=self.colors["surface"], fg="#aebbc0",
                                         font=("Bahnschrift", 11, "bold"))
        self.atmosphere_label.pack(side="left", pady=(4, 0))
        self.atc_status_var = tk.StringVar(value="ATC BROADCAST  /  DISCONNECTED")
        self.atc_status_var_label = ttk.Label(aircraft, textvariable=self.atc_status_var, style="Card.TLabel")
        self.atc_status_var_label.pack(anchor="w", pady=(2, 4))
        self.atc_button = ttk.Button(aircraft, text="CONNECT TO ATC", style="Accent.TButton",
                                     command=self.toggle_atc)
        self.atc_button.pack(anchor="w")

        flight = self._card(outer, "02  /  FLIGHT NETWORK")
        self.members_frame = ttk.Frame(flight, style="Card.TFrame")
        self.members_frame.pack(fill="both", expand=True)
        # A newly constructed operations screen needs its own first roster render.
        self._flight_member_visual_signature = None
        self.flight_group_enabled = True
        self._render_members([])
        ttk.Button(flight, text="DISCONNECT FROM ALL", style="Danger.TButton",
                   command=self.disconnect_all).pack(anchor="e", pady=(16, 0))
        self._update_own_status()
        self.flight_poll_thread = threading.Thread(target=self._flight_poll_loop, daemon=True)
        self.flight_poll_thread.start()

    def _make_health_bar(self, parent, label, base_color, hull=False):
        frame = tk.Frame(parent, bg=self.colors["bg"], padx=10, pady=9)
        tk.Label(frame, text=label, bg=self.colors["bg"], fg=self.colors["muted"],
                 font=("Consolas", 9, "bold")).pack(anchor="w")
        value = tk.StringVar(value="UNAVAILABLE")
        value_label = tk.Label(frame, textvariable=value, bg=self.colors["bg"],
                               fg=self.colors["muted"], font=("Consolas", 11, "bold"))
        value_label.pack(anchor="w", pady=(3, 5))
        bar = tk.Canvas(frame, height=12, bg=self.colors["bg"], highlightthickness=0, bd=0)
        bar.pack(fill="x")
        def draw(percent=None, color=base_color):
            bar.delete("all")
            width = max(1, bar.winfo_width())
            bar.create_rectangle(0, 3, width, 10, fill="#1b2a32", outline="")
            if percent is not None:
                fill_width = max(0, min(width, width * percent / 100.0))
                # Layered translucent-looking rails create a restrained glow.
                bar.create_rectangle(0, 1, fill_width, 12, fill=color, outline="")
                bar.create_rectangle(0, 4, fill_width, 9, fill=color, outline="")
        bar.bind("<Configure>", lambda _e: draw(getattr(bar, "_percent", None), getattr(bar, "_color", base_color)))
        return {"frame": frame, "value": value, "label": value_label, "canvas": bar,
                "hull": hull, "base_color": base_color, "draw": draw}

    def _set_health_bar(self, widget, value):
        canvas = widget["canvas"]
        if value is None:
            widget["value"].set("UNAVAILABLE")
            widget["label"].configure(fg=self.colors["muted"])
            canvas._percent = None
            canvas._color = widget["base_color"]
            widget["draw"](None, widget["base_color"])
            return
        try:
            percent = max(0.0, min(100.0, float(value)))
        except (TypeError, ValueError):
            return self._set_health_bar(widget, None)
        color = widget["base_color"]
        if widget["hull"]:
            if percent <= 15.0:
                color = "#ff3038"
            elif percent <= 30.0:
                color = "#ff9d24"
        widget["value"].set(f"{percent:.1f}%")
        widget["label"].configure(fg=color)
        canvas._percent = percent
        canvas._color = color
        widget["draw"](percent, color)

    def _member_condition(self, member):
        if member.get("in_game") is False:
            return "NOT_IN_GAME"
        telemetry = member.get("telemetry") or {}
        raw = member.get("life_state", member.get("condition", telemetry.get("life_state", telemetry.get("condition"))))
        if raw is None:
            return "ACTIVE"
        state = str(raw).strip().upper()
        if state in {"DEAD", "DIED"}:
            return "DEAD"
        if state in {"DOWNED", "INCAPACITATED", "UNCONSCIOUS"}:
            return "DOWNED"
        return "ACTIVE"

    def _draw_member_token(self, canvas, condition):
        canvas.delete("all")
        dim = condition in {"DOWNED", "DEAD"}
        outline = "#8d4149" if condition == "DOWNED" else ("#555b60" if dim else "#397d83")
        fill = "#281b20" if condition == "DOWNED" else ("#202326" if dim else "#10232d")
        cx = 35
        # Center the personnel silhouette within the 70px token canvas.
        points = [cx, 4, 62, 18, 62, 52, cx, 66, 8, 52, 8, 18]
        canvas.create_polygon(points, fill=fill, outline=outline, width=2)
        body = "#9aa6aa" if dim else "#a8d5d1"
        canvas.create_oval(cx-9, 16, cx+9, 34, fill=body, outline="")
        canvas.create_polygon([cx-17, 56, cx-13, 41, cx, 35, cx+13, 41, cx+17, 56],
                              fill=body, outline="")
        if condition == "DOWNED":
            # Cover the complete token, including the silhouette and its left edge.
            canvas.create_rectangle(0, 0, 70, 70, fill="#571d27", stipple="gray50", outline="")
            canvas.create_text(cx, 35, text="♥", fill="#ff5967", font=("Segoe UI Symbol", 30, "bold"))
        elif condition == "DEAD":
            # The status treatment must cover the entire token, not just its right half.
            canvas.create_rectangle(0, 0, 70, 70, fill="#151719", stipple="gray50", outline="")
            canvas.create_text(cx, 35, text="☠", fill="#c0c4c6", font=("Segoe UI Symbol", 29, "bold"))

    def _render_members(self, members):
        # The roster endpoint is polled every three seconds. Do not destroy and
        # recreate every token on every poll: that caused visible flicker and
        # layout/scroll-region churn that could coincide with /showlocation.
        def visual_signature(items):
            result = []
            for member in (items or []):
                telemetry = member.get("telemetry") or {}
                result.append((
                    str(member.get("pilot", "UNKNOWN")),
                    bool(member.get("in_game", True)),
                    self._member_condition(member),
                    telemetry.get("shield_health"),
                    telemetry.get("hull_health"),
                    (telemetry.get("pilot_state") or {}).get("locomotion", telemetry.get("locomotion")),
                    tuple(sorted((telemetry.get("actor_vitals") or telemetry.get("vitals") or {}).items())),
                ))
            return tuple(result)

        if hasattr(self, "fps_overlay"):
            self.fps_overlay.set_squad(members)
        signature = (self.flight_group_enabled, visual_signature(members))
        if signature == self._flight_member_visual_signature:
            return
        self._flight_member_visual_signature = signature

        # Preserve the user's scroll position if a visible roster change really
        # requires rebuilding the token grid.
        canvas = getattr(self, "operations_canvas", None)
        yview = canvas.yview() if canvas is not None and canvas.winfo_exists() else None

        for child in self.members_frame.winfo_children():
            child.destroy()
        if not self.flight_group_enabled:
            ttk.Label(self.members_frame, text="You are Unassigned. Your Flight roster will appear when Ops assigns you to a Group.",
                      style="Card.TLabel").pack(anchor="w", pady=6)
            return
        if not members:
            ttk.Label(self.members_frame, text="No other pilots currently reporting to this Flight.",
                      style="Card.TLabel").pack(anchor="w", pady=6)
            return
        for index, member in enumerate(members):
            condition = self._member_condition(member)
            telemetry = member.get("telemetry") or {}
            pilot_state = telemetry.get("pilot_state") or {}
            locomotion = pilot_state.get("locomotion", telemetry.get("locomotion"))
            # Star Citizen locomotion enum: 1=ON_FOOT, 2=EVA, 3=SEATED.
            # Unknown state remains in the seated-style view rather than guessing FPS.
            is_fps = locomotion in (1, 2, "1", "2", "ON_FOOT", "EVA")
            vitals = telemetry.get("actor_vitals") or telemetry.get("vitals") or {}
            # Fixed square tiles prevent the grid from stretching tokens into
            # wide cards as the operations viewport changes width.
            card = tk.Frame(
                self.members_frame, bg=self.colors["surface"], width=174, height=174,
                padx=7, pady=6, highlightthickness=1,
                highlightbackground=("#71343d" if condition == "DOWNED" else
                                     ("#45494c" if condition == "DEAD" else self.colors["border"]))
            )
            card.grid(row=index // 3, column=index % 3, sticky="n", padx=5, pady=5)
            # Children are packed inside the card, so disable PACK propagation.
            # grid_propagate(False) does not constrain packed child geometry.
            card.pack_propagate(False)
            token = tk.Canvas(card, width=70, height=70, bg=self.colors["surface"], highlightthickness=0)
            token.pack(pady=(0, 1))
            self._draw_member_token(token, condition)
            name = str(member.get("pilot", "UNKNOWN"))
            tk.Label(card, text=name, bg=self.colors["surface"],
                     fg=("#b9a1a4" if condition != "ACTIVE" else self.colors["text"]),
                     font=("Bahnschrift", 9, "bold"), wraplength=150).pack(pady=(1, 2))
            if condition == "DOWNED":
                status_text, status_color = "♥  DOWNED", "#ff5967"
            elif condition == "DEAD":
                status_text, status_color = "☠  KIA", "#aeb4b7"
            elif condition == "NOT_IN_GAME":
                status_text, status_color = "○  PILOT NOT IN GAME", "#91a0a5"
            else:
                status_text, status_color = "●  ACTIVE", "#70e0ce"
            tk.Label(card, text=status_text, bg=self.colors["surface"], fg=status_color,
                     font=("Consolas", 7, "bold")).pack(pady=(0, 2))
            if condition == "NOT_IN_GAME":
                pass
            elif is_fps:
                self._draw_compact_member_bar(card, "HLTH", vitals.get("HEALTH", vitals.get("health")), "#39ff75")
                self._draw_compact_member_bar(card, "FOOD", vitals.get("HUNGER", vitals.get("hunger")), "#ffb347")
                self._draw_compact_member_bar(card, "DRINK", vitals.get("THIRST", vitals.get("thirst")), "#00d2ff")
            else:
                self._draw_compact_member_bar(card, "SHD", (telemetry.get("shield_health")*100), "#00d2ff")
                self._draw_compact_member_bar(card, "HULL", (telemetry.get("hull_health")*100),
                                              self._hull_color(telemetry.get("hull_health")*100))
        for col in range(3):
            self.members_frame.columnconfigure(col, weight=0, minsize=184)

        if yview and canvas is not None and canvas.winfo_exists():
            canvas.after_idle(lambda view=yview, target=canvas:
                              target.yview_moveto(view[0]) if target.winfo_exists() else None)

    def _hull_color(self, value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return "#39ff75"
        return "#ff3038" if value <= 15 else ("#ff9d24" if value <= 30 else "#39ff75")

    def _draw_compact_member_bar(self, parent, label, value, color):
        row = tk.Frame(parent, bg=self.colors["surface"])
        row.pack(fill="x", pady=0)
        tk.Label(row, text=label, bg=self.colors["surface"], fg=self.colors["muted"],
                 font=("Consolas", 7, "bold"), width=4, anchor="w").pack(side="left")
        bar = tk.Canvas(row, height=6, bg="#1b2a32", highlightthickness=0, bd=0)
        bar.pack(side="left", fill="x", expand=True, padx=(3, 0))
        try:
            pct = max(0.0, min(100.0, float(value))) if value is not None else None
        except (TypeError, ValueError):
            pct = None
        # Health uses explicit personnel warning thresholds; food/drink retain
        # their own fixed category colors.
        if label == "HLTH" and pct is not None:
            color = "#ff3038" if pct <= 10.0 else ("#ff9d24" if pct <= 30.0 else "#39ff75")
        def draw(_event=None):
            bar.delete("all")
            width = max(1, bar.winfo_width())
            if pct is not None:
                bar.create_rectangle(0, 0, width * pct / 100.0, 6, fill=color, outline="")
            else:
                bar.create_text(width/2, 3, text="N/A", fill=self.colors["muted"], font=("Consolas", 6))
        bar.bind("<Configure>", draw)
        bar.after_idle(draw)

    def _update_own_status(self):
        if hasattr(self, "own_ship_label"):
            self.own_ship_label.configure(text=f"SHIP  /  {self.ship_status.get().replace('Ship: ', '')}")
            self.own_instruments_label.configure(text=self.instruments_status.get().upper())

    def _apply_active_waypoint_response(self, response):
        """Apply account-scoped waypoint state returned by the server heartbeat.

        A missing key means this server version has not implemented waypoint
        delivery yet, so preserve the current display. An explicit null means
        the account has cleared its active waypoint.
        """
        if not isinstance(response, dict) or "active_waypoint" not in response:
            return

        waypoint = response.get("active_waypoint")
        if isinstance(waypoint, dict) and isinstance(waypoint.get("waypoint"), dict):
            waypoint = waypoint["waypoint"]

        if waypoint is None:
            name = None
            detail = None
        elif isinstance(waypoint, dict):
            name = str(waypoint.get("name") or "").strip() or None
            detail_value = waypoint.get("detail") or waypoint.get("description")
            if not detail_value:
                coordinates = waypoint.get("coordinates")
                if not isinstance(coordinates, dict):
                    coordinates = {
                        key: waypoint.get(key) for key in ("x", "y", "z")
                    }
                if all(coordinates.get(key) is not None for key in ("x", "y", "z")):
                    detail_value = (
                        f"X {coordinates['x']}  Y {coordinates['y']}  "
                        f"Z {coordinates['z']}"
                    )
            detail = str(detail_value).strip() if detail_value else None
        else:
            self.log("Ignoring malformed active waypoint in server heartbeat.")
            return

        try:
            self.root.after(0, self.fps_overlay.set_waypoint, name, detail)
        except (RuntimeError, tk.TclError):
            # The UI may already be shutting down while the network worker exits.
            pass

    def _flight_poll_loop(self):
        base_url = self.cfg["endpoint"].rsplit("/", 1)[0]
        heartbeat_url = base_url + "/api/heartbeat"
        roster_url = base_url + "/api/flight"
        session_id = self.client_session_id
        while self.flight_connected and self.client_session_id == session_id and not self.stop_event.is_set():
            try:
                # Refresh only this registered session; a delayed heartbeat
                # can never recreate a client after Disconnect From All.
                heartbeat = post_json_response(heartbeat_url, self.cfg["token"], {
                    "pilot": self.cfg["callsign"],
                    "client_session_id": session_id,
                    "observed_at": utc_now()
                }, timeout=5)
                if not heartbeat.get("connected"):
                    break
                self._apply_active_waypoint_response(heartbeat)
                response = post_json_response(roster_url, self.cfg["token"], {"pilot": self.cfg["callsign"], "client_session_id": session_id}, timeout=5)
                self.flight_group_enabled = bool(response.get("sharing_enabled"))
                self.root.after(0, self._render_members, response.get("members", []))
            except Exception as exc:
                self.log(f"Flight connection/roster refresh failed: {exc}")
            self.stop_event.wait(3)

    def connect_to_flight(self):
        if not self.access_token:
            messagebox.showwarning("Authentication required", "Sign in with FleetTracker before initializing the flight link.")
            return
        if not self.callsign.get().strip():
            messagebox.showwarning("Callsign required", "Enter your callsign.")
            return
        try:
            interval = int(self.interval.get())
            if interval < 5 or interval > 600:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid interval", "Use 5–600 seconds.")
            return
        try:
            import grpc, psutil, pyperclip
            compile_proto()
            self.client_session_id = uuid.uuid4().hex
            self.cfg = {
                "callsign": self.callsign.get().strip(),
                "flight_password": self.flight_password.get().strip(),
                "endpoint": TELEMETRY_ENDPOINT,
                "token": self.access_token,
                "interval": interval,
                "auto_location": True,
                "chat_hidden": self.chat_hidden.get(),
                "my_ship_has_atc": self.my_ship_has_atc.get(),
            }
            # Register the pilot immediately on Connect to Flight. The server
            # can display the connected client before game telemetry exists.
            api = self.cfg["endpoint"].rsplit("/", 1)[0] + "/api/connect"
            post_json_response(api, self.cfg["token"], {
                "pilot": self.cfg["callsign"],
                "client_session_id": self.client_session_id,
                "flight_password": self.cfg["flight_password"],
                "observed_at": utc_now(),
                "source": "pilot_app_connect"
            }, timeout=5)
        except HTTPError as exc:
            try:
                error_body = exc.read().decode("utf-8", errors="replace")
                error_data = json.loads(error_body) if error_body else {}
            except (ValueError, OSError):
                error_data = {}
            if exc.code == 409:
                detail = str(error_data.get("error") or "This FleetTracker account already has an active Pilot App connection.")
                messagebox.showerror(
                    "Pilot App Already Connected",
                    detail + "\n\nDisconnect the other Pilot App instance before connecting here. "
                    "The existing connection has not been replaced."
                )
            elif exc.code in (401, 403):
                messagebox.showerror(
                    "FleetTracker Session Rejected",
                    "The server did not accept this FleetTracker session. Sign out and sign in again, then retry."
                )
            else:
                messagebox.showerror("Connection failed", f"Server rejected the connection (HTTP {exc.code}).\n\n{error_data.get('error', str(exc))}")
            return
        except Exception as exc:
            messagebox.showerror("Connection failed", f"Could not connect to the server or initialize telemetry dependencies.\n\n{exc}")
            return
        self.running = True
        self.flight_connected = True
        self.flight_connected_monotonic = time.monotonic()
        with self.telemetry_state_lock:
            self.last_telemetry_monotonic = None
            self.game_not_in_game_reported = False
        self.atc_connected = False
        self.stop_event.clear()
        self.start_button = None
        self.stop_button = None
        self._show_operations()
        self._clear_local_game_telemetry()
        self.flight_poll_thread = threading.Thread(target=self._flight_poll_loop, daemon=True)
        self.flight_poll_thread.start()
        self._outbound_stop.clear()
        self.last_post_monotonic = 0.0
        self._outbound_queue = queue.Queue(maxsize=1)
        self._outbound_thread = threading.Thread(target=self._outbound_loop, daemon=True)
        self._outbound_thread.start()
        self.grpc_thread = threading.Thread(target=self._grpc_loop, daemon=True)
        self.grpc_thread.start()
        self.telemetry_watchdog_thread = threading.Thread(target=self._telemetry_watchdog_loop, daemon=True)
        self.telemetry_watchdog_thread.start()

    def toggle_atc(self):
        if not self.flight_connected:
            return
        if self.atc_connected:
            self.atc_connected = False
            self.atc_status_var.set("ATC BROADCAST  /  DISCONNECTED")
            self.atc_button.configure(text="CONNECT TO ATC")
            return
        self.atc_connected = True
        self.atc_status_var.set("ATC BROADCAST  /  ACTIVE")
        self.atc_button.configure(text="DISCONNECT FROM ATC")
        if self.cfg["auto_location"]:
            self.location_thread = threading.Thread(target=self._location_loop, daemon=True)
            self.location_thread.start()
        else:
            self.location_status.set("Automatic coordinate corrections disabled")
        self.log("ATC broadcast enabled.")

    def disconnect_all(self, close_after=False):
        # Purge this exact app session from every server view before stopping
        # local threads. The session ID prevents an old client from removing
        # a newer connection that happens to use the same callsign.
        if self.flight_connected and getattr(self, "cfg", None):
            try:
                api = self.cfg["endpoint"].rsplit("/", 1)[0] + "/api/disconnect"
                result = post_json_response(api, self.cfg["token"], {
                    "pilot": self.cfg["callsign"],
                    "client_session_id": self.client_session_id
                }, timeout=5)
                self.log(f"Server disconnect acknowledged: purged={result.get('purged')}")
            except Exception as exc:
                self.log(f"Server disconnect notification failed: {exc}")
                messagebox.showwarning(
                    "Server disconnect not confirmed",
                    "The Pilot App could not confirm disconnection with the server. "
                    "The server will remove this connection after its heartbeat timeout.\n\n"
                    f"{exc}"
                )
        self.atc_connected = False
        self.flight_connected = False
        self.running = False
        self.stop_event.set()
        self.stop()
        self.flight_connected = False
        self.atc_connected = False
        self._render_members([])
        if hasattr(self, "shield_bar"):
            self._set_health_bar(self.shield_bar, None)
            self._set_health_bar(self.hull_bar, None)

        if close_after:
            if self.access_token:
                try:
                    revoke_desktop_session(self.access_token)
                except Exception as exc:
                    self.log(f"Could not revoke FleetTracker session during shutdown: {exc}")
                self.access_token = ""
            self.root.destroy()
            return
        self._show_settings()

    def _entry(self, parent, label, variable, row, show=None):
        """Render a rounded, custom-drawn avionics input instead of a native ttk box."""
        c = self.colors
        ttk.Label(parent, text=label, style="Card.TLabel").grid(
            row=row, column=0, sticky="w", pady=(0, 5)
        )

        # Ultra-compact capsule, aligned closely with its label.
        shell = tk.Frame(parent, bg=c["bg"], height=24, bd=0, highlightthickness=0)
        shell.grid(row=row, column=1, sticky="ew", padx=(4, 0), pady=(0, 5))
        shell.grid_propagate(False)

        # The rounded capsule is drawn on a canvas; the native Entry itself is
        # borderless and transparent-looking, so Windows never draws its stock
        # rectangular control chrome over the custom surface.
        shape = tk.Canvas(shell, bg=c["bg"], height=24, bd=0,
                          highlightthickness=0, relief="flat")
        shape.place(x=0, y=0, relwidth=1, relheight=1)

        def rounded_points(w, h, r=13):
            r = min(r, max(5, h // 2 - 1), max(5, w // 2 - 1))
            return [r, 1, w-r, 1, w-r//2, 2, w-2, r,
                    w-2, h-r, w-r//2, h-2, w-r, h-1,
                    r, h-1, r//2, h-2, 2, h-r, 2, r, r//2, 2]

        focused = {"value": False}
        def draw_field(event=None):
            w = max(shell.winfo_width(), 80)
            h = max(shell.winfo_height(), 22)
            shape.delete("all")
            pts = rounded_points(w, h, 9)
            outline = c["accent_active"] if focused["value"] else c["border"]
            # Soft outer halo and inset capsule create a custom avionics control.
            if focused["value"]:
                shape.create_polygon(rounded_points(w-2, h-2, 9), smooth=True,
                                     splinesteps=18, fill=c["bg"], outline="#286D70", width=2)
            shape.create_polygon(pts, smooth=True, splinesteps=18,
                                 fill=c["entry"], outline=outline, width=1.7 if focused["value"] else 1.2)
            # The polygon outline is the single, continuous border.
            # Do not draw a separate upper rail; it creates a doubled edge.
            # No side markers: keep the capsule clean and compact.

        shape.bind("<Configure>", draw_field)
        field = tk.Entry(shell, textvariable=variable, show=show or "",
                         bg=c["entry"], fg=c["text"], insertbackground=c["accent_active"],
                         selectbackground="#245B64", selectforeground=c["white"],
                         relief="flat", bd=0, highlightthickness=0,
                         font=("Bahnschrift", 12), disabledbackground=c["entry"],
                         disabledforeground=c["muted"])
        field.place(x=12, y=3, relwidth=1, width=-24, height=18)

        def focus_on(_event=None):
            focused["value"] = True
            draw_field()
        def focus_off(_event=None):
            focused["value"] = False
            draw_field()
        field.bind("<FocusIn>", focus_on, add="+")
        field.bind("<FocusOut>", focus_off, add="+")
        parent.columnconfigure(1, weight=1)

    def _ui(self, var, value):
        self.root.after(0, var.set, value)

    def _queue_telemetry_ui_update(self, state):
        """Coalesce high-rate telemetry into one latest-state UI refresh."""
        with self._telemetry_ui_lock:
            self._telemetry_ui_state = state
            if self._telemetry_ui_pending:
                return
            self._telemetry_ui_pending = True
        try:
            self.root.after(75, self._flush_telemetry_ui_update)
        except tk.TclError:
            with self._telemetry_ui_lock:
                self._telemetry_ui_pending = False

    def _flush_telemetry_ui_update(self):
        with self._telemetry_ui_lock:
            state = self._telemetry_ui_state
            self._telemetry_ui_pending = False
        if not state:
            return

        # The FPS HUD is an independent interface. Its game-presence and seat
        # state must be updated from local telemetry even when the legacy Pilot
        # Operations screen is not connected to a Flight or being refreshed.
        locomotion, vitals, breathable, ship, instruments, hull, shield = state
        if hasattr(self, "fps_overlay"):
            # Seat state is event-driven; locomotion can remain stale after exit.
            with self.lock:
                seated = bool(self.pilot_is_seated)
            self.fps_overlay.set_context(in_game=True, seated=seated)

        # Everything below this point belongs to the legacy Pilot Operations UI.
        if not self.flight_connected:
            return

        self._render_player_status(locomotion, vitals, breathable)
        self.ship_status.set(f"Ship: {ship or '—'}")
        if instruments:
            self.instruments_status.set(
                "Speed {speed} | Alt {altitude} | Radar alt {radar_altitude} | Vertical {vertical_speed}".format(
                    speed=display_number(instruments.get("speed")),
                    altitude=display_number(instruments.get("altitude"), " m"),
                    radar_altitude=display_number(instruments.get("radar_altitude"), " m"),
                    vertical_speed=display_number(instruments.get("vertical_speed"), " m/s"),
                )
            )
        else:
            self.instruments_status.set("Speed — | Altitude — | Vertical —")
        if hasattr(self, "shield_bar"):
            self._set_health_bar(self.shield_bar, shield)
            self._set_health_bar(self.hull_bar, hull)
        self._update_own_status()

    def log(self, message):
        # Diagnostics are written to pilot_app.log beside the executable.
        # Keep the redesigned UI free of the legacy scrolling log panel.
        logger.info("%s", message)

    def start(self):
        if sys.platform.startswith("linux") and self.auto_location.get():
            try:
                from linux_platform import linux_setup_status
                ok, detail = linux_setup_status()
                if not ok:
                    messagebox.showerror("Linux focus/input setup required", detail)
                    return
            except Exception as exc:
                messagebox.showerror("Linux setup problem", str(exc))
                return
        if not self.callsign.get().strip():
            messagebox.showwarning("Calls sign required", "Enter your org callsign.")
            return
        try:
            # Read the Tk input before creating the immutable worker configuration.
            interval = int(self.interval.get())
            if interval < 5 or interval > 600:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid interval", "Use 5–600 seconds.")
            return
        try:
            import pyperclip  # noqa: F401
            import grpc  # noqa: F401
            import psutil  # noqa: F401
            compile_proto()
        except Exception as exc:
            messagebox.showerror("Setup problem", str(exc))
            return

        # Tk variables are read only on the UI thread; workers use this immutable snapshot.
        self.cfg = {
            "callsign": self.callsign.get().strip(),
            "flight_password": self.flight_password.get().strip(),
            "endpoint": TELEMETRY_ENDPOINT,
            "token": self.access_token,
            "interval": interval,
            "auto_location": True,
            "chat_hidden": self.chat_hidden.get(),
            "my_ship_has_atc": self.my_ship_has_atc.get(),
        }
        self.running = True
        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status.set("Starting gRPC telemetry connection…")
        self.grpc_thread = threading.Thread(target=self._grpc_loop, daemon=True)
        self.grpc_thread.start()
        if self.auto_location.get():
            self.location_thread = threading.Thread(target=self._location_loop, daemon=True)
            self.location_thread.start()
        else:
            self.location_status.set("Automatic coordinate corrections disabled")
        self.log("Companion started.")

    def stop(self):
        self.running = False
        self.stop_event.set()
        if self.start_button is not None and self.start_button.winfo_exists():
            self.start_button.configure(state="normal")
        if self.stop_button is not None and self.stop_button.winfo_exists():
            self.stop_button.configure(state="disabled")
        self.status.set("Stopped")
        self.log("Companion stopped.")

    def _clear_local_game_telemetry(self):
        """Clear cached game values locally without disconnecting the Flight link."""
        if hasattr(self, "fps_overlay"):
            self.fps_overlay.set_context(in_game=False, seated=False)
        self.ship_status.set("Ship: —")
        self.instruments_status.set("Speed — | Altitude — | Vertical —")
        if hasattr(self, "vital_values"):
            for variable in self.vital_values.values():
                variable.set("—")
        if hasattr(self, "player_state_label"):
            self.player_state_label.configure(text="PLAYER STATUS  /  PILOT NOT IN GAME")
        if hasattr(self, "shield_bar"):
            self.root.after(0, self._set_health_bar, self.shield_bar, None)
            self.root.after(0, self._set_health_bar, self.hull_bar, None)
        if hasattr(self, "player_status_frame") and hasattr(self, "seated_aircraft_frame"):
            if self.seated_aircraft_frame.winfo_manager():
                self.seated_aircraft_frame.pack_forget()
            if not self.player_status_frame.winfo_manager():
                self.player_status_frame.pack(fill="x")
        if hasattr(self, "own_ship_label"):
            self.root.after(0, self.own_ship_label.pack_forget)
        if hasattr(self, "own_instruments_label"):
            self.root.after(0, self.own_instruments_label.configure, {"text": "PILOT NOT IN GAME"})
        if hasattr(self, "atmosphere_value"):
            self.atmosphere_value.set("UNKNOWN")
            self.atmosphere_label.configure(fg="#aebbc0")
        self._ui(self.grpc_status, "Connected to Pilot App • waiting for Star Citizen telemetry")
        self._ui(self.sent_status, "Pilot connected • not in game")

    def _mark_game_not_in_game(self, reason):
        """Transition once when the local Star Citizen telemetry stream goes quiet."""
        with self.telemetry_state_lock:
            if self.game_not_in_game_reported or not self.flight_connected:
                return
            self.game_not_in_game_reported = True
        self.log(f"GAME TELEMETRY STOPPED: {reason}; marking pilot not in game.")
        self.root.after(0, self._clear_local_game_telemetry)
        try:
            api = self.cfg["endpoint"].rsplit("/", 1)[0] + "/api/game-status"
            result = post_json_response(api, self.cfg["token"], {
                "pilot": self.cfg["callsign"],
                "client_session_id": self.client_session_id,
                "in_game": False,
                "packet_seq": self.packet_sequence,
                "reason": reason,
                "observed_at": utc_now(),
            }, timeout=5)
            self.log(f"SERVER GAME STATUS ACKNOWLEDGED: in_game={result.get('in_game')} cleared={result.get('cleared')}")
        except Exception as exc:
            self.log(f"SERVER GAME STATUS UPDATE FAILED: {type(exc).__name__}: {exc}")

    def _telemetry_watchdog_loop(self):
        """Detect stopped telemetry without treating authentication as game exit."""
        while self.flight_connected and not self.stop_event.is_set():
            with self.telemetry_state_lock:
                last_frame = self.last_telemetry_monotonic
                auth_pending = self.telemetry_auth_pending

            if not auth_pending:
                reference = (
                    last_frame
                    if last_frame is not None
                    else getattr(
                        self,
                        "flight_connected_monotonic",
                        time.monotonic()
                    )
                )

                if time.monotonic() - reference >= TELEMETRY_STREAM_TIMEOUT_SECONDS:
                    self._mark_game_not_in_game(
                        "no telemetry frames received within timeout"
                    )

            self.stop_event.wait(1.0)


    def _request_telemetry_passphrase(self):
        """Ask for the telemetry passphrase on the Tk main thread."""
        if not self.telemetry_prompt_lock.acquire(blocking=False):
            return None

        result = {"passphrase": None}
        completed = threading.Event()

        def show_prompt():
            try:
                if self.stop_event.is_set():
                    return

                result["passphrase"] = simpledialog.askstring(
                    "Star Citizen Telemetry Authentication",
                    "Star Citizen rejected the telemetry connection because "
                    "the telemetry passphrase is missing or incorrect.\n\n"
                    "Enter your current Telemetry Passphrase:",
                    parent=self.root,
                    show="*",
                )
            finally:
                completed.set()
                self.telemetry_prompt_lock.release()

        try:
            self.root.after(0, show_prompt)

            while not completed.wait(0.2):
                if self.stop_event.is_set():
                    return None

            value = result["passphrase"]
            return value.strip() if value else None

        except Exception:
            if self.telemetry_prompt_lock.locked():
                self.telemetry_prompt_lock.release()
            raise


    def _grpc_loop(self):
        import grpc
        pb2, pb2_grpc = import_stubs()

        received = 0
        extracted = 0
        queued = 0
        throttled = 0
        failed = 0
        last_report = time.monotonic()
        last_field_names = ()

        while not self.stop_event.is_set():
            channel = None

            try:
                self._ui(self.grpc_status, f"Connecting to {GRPC_TARGET}…")
                channel = grpc.insecure_channel(GRPC_TARGET)
                grpc.channel_ready_future(channel).result(timeout=5)

                stub = pb2_grpc.GameTelemetryServiceStub(channel)
                request = pb2.TelemetryStreamRequest()

                passphrase = self.telemetry_passphrase.strip()
                metadata = (
                    (("authorization", f"Bearer {passphrase}"),)
                    if passphrase else None
                )

                self._ui(
                    self.grpc_status,
                    "Connected • receiving GameTelemetryService stream"
                )
                self.log(
                    "Connected to local gRPC telemetry."
                    + (" Authenticating with stored passphrase." if passphrase else
                       " Attempting authentication without passphrase.")
                )

                try:
                    stream = stub.TelemetryStream(request, metadata=metadata)

                    for response in stream:
                        if self.stop_event.is_set():
                            break

                        received += 1
                        last_field_names = tuple(
                            field.name for field, value in response.ListFields()
                        )

                        with self.telemetry_state_lock:
                            self.last_telemetry_monotonic = time.monotonic()
                            self.telemetry_auth_pending = False
                            resumed = self.game_not_in_game_reported
                            self.game_not_in_game_reported = False

                        if resumed:
                            self.log(
                                "GAME TELEMETRY RESUMED: "
                                "Star Citizen frames are arriving again."
                            )
                            self._ui(
                                self.grpc_status,
                                "Connected • receiving GameTelemetryService stream"
                            )

                        self._log_grpc_event_frame(response)
                        packet = self._extract_packet(response)

                        if packet is None:
                            failed += 1
                        else:
                            extracted += 1
                            self.telemetry_frames += 1

                            result = self._send_packet(packet)

                            if result == "queued":
                                queued += 1
                            elif result == "throttled":
                                throttled += 1
                            else:
                                failed += 1

                        now = time.monotonic()
                        if now - last_report >= 5.0:
                            self.log(
                                "TELEMETRY DIAGNOSTIC: "
                                f"received={received} "
                                f"extracted={extracted} "
                                f"queued_for_post={queued} "
                                f"throttled={throttled} "
                                f"failed={failed} "
                                f"last_response_bytes={response.ByteSize()} "
                                f"last_populated_fields={last_field_names}"
                            )
                            last_report = now

                    if not self.stop_event.is_set():
                        raise RuntimeError("Telemetry stream ended.")

                except grpc.RpcError as exc:
                    if exc.code() != grpc.StatusCode.UNAUTHENTICATED:
                        raise

                    self.log(
                        "TELEMETRY AUTHENTICATION REFUSED: "
                        f"{exc.details()}"
                    )

                    with self.telemetry_state_lock:
                        self.telemetry_auth_pending = True

                    self._ui(
                        self.grpc_status,
                        "Telemetry authentication required"
                    )

                    passphrase = self._request_telemetry_passphrase()

                    if not passphrase:
                        self.log(
                            "Telemetry authentication cancelled; "
                            "waiting for the pilot to reconnect."
                        )
                        with self.telemetry_state_lock:
                            self.telemetry_auth_pending = False
                        return

                    self.telemetry_passphrase = passphrase
                    self._save_user_settings()

                    self.log(
                        "Telemetry passphrase entered; retrying authentication."
                    )

                    # Keep auth_pending true until the first valid response.
                    # This prevents the watchdog from clearing the pilot while
                    # the newly entered passphrase is being checked.
                    continue

            except Exception as exc:
                self._ui(self.grpc_status, f"gRPC unavailable: {exc}")
                self.log(
                    f"gRPC connection issue: {type(exc).__name__}: {exc}"
                )
                self.stop_event.wait(5)

            finally:
                if channel:
                    channel.close()


    def _render_player_status(self, locomotion, vitals, breathable):
        """Switch Aircraft card between seated vehicle and unseated player views."""
        seated = locomotion == 3
        if seated:
            if not self.own_ship_label.winfo_manager():
                self.own_ship_label.pack(anchor="w", pady=(12, 10))
            if self.player_status_frame.winfo_manager():
                self.player_status_frame.pack_forget()
            if not self.seated_aircraft_frame.winfo_manager():
                self.seated_aircraft_frame.pack(fill="x", before=self.atc_status_var_label if hasattr(self, "atc_status_var_label") else None)
            return

        if self.own_ship_label.winfo_manager():
            self.own_ship_label.pack_forget()
        if self.seated_aircraft_frame.winfo_manager():
            self.seated_aircraft_frame.pack_forget()
        if not self.player_status_frame.winfo_manager():
            self.player_status_frame.pack(fill="x", before=self.atc_status_var_label if hasattr(self, "atc_status_var_label") else None)
        state_names = {1: "ON FOOT", 2: "EVA"}
        state_name = state_names.get(locomotion, "STATE UNKNOWN")
        self.player_state_label.configure(text=f"PLAYER STATUS  /  {state_name}")
        for label, variable in self.vital_values.items():
            value = vitals.get(label)
            variable.set(f"{value:.1f}%" if value is not None else "—")
        if breathable is True:
            self.atmosphere_value.set("SAFE")
            self.atmosphere_label.configure(fg="#39d878")
        elif breathable is False:
            self.atmosphere_value.set("UNSAFE")
            self.atmosphere_label.configure(fg="#ff454d")
        else:
            self.atmosphere_value.set("UNKNOWN")
            self.atmosphere_label.configure(fg="#aebbc0")

    def _log_grpc_event_frame(self, response):
        """Capture raw event messages and correlated actor telemetry for respawn diagnosis.

        Non-empty event frames are logged in full. Actor snapshots are logged
        whenever they change, and on every response containing game events.
        Empty/absent event-frame status is logged only when it changes so the
        normal high-rate telemetry stream does not flood the diagnostic log.
        This function is diagnostic only; it does not alter event handling.
        """
        try:
            has_events = response.HasField("events")
            raw_events = []
            if has_events:
                for index, game_event in enumerate(response.events.events):
                    raw_value = int(game_event.type)
                    try:
                        enum_name = game_event.DESCRIPTOR.fields_by_name["type"].enum_type.values_by_number[raw_value].name
                    except Exception:
                        enum_name = "<UNKNOWN_ENUM>"
                    # Include the complete protobuf message so any populated
                    # event payload fields are visible, not just the enum.
                    try:
                        from google.protobuf import text_format
                        event_payload = text_format.MessageToString(game_event, as_one_line=True)
                    except Exception:
                        event_payload = repr(game_event)
                    raw_events.append({"index": index, "enum": raw_value,
                                       "name": enum_name, "message": event_payload})

            signature = (has_events, tuple((item["enum"], item["name"]) for item in raw_events))
            if raw_events:
                self.log(
                    "GRPC EVENT FRAME RECEIVED: "
                    f"events_field_present={has_events} count={len(raw_events)} raw_events={raw_events}"
                )
            elif signature != self.last_grpc_event_frame_signature:
                if not has_events:
                    self.log("GRPC EVENT FRAME DIAGNOSTIC: events field absent from telemetry response")
                else:
                    self.log("GRPC EVENT FRAME DIAGNOSTIC: events field present but contains zero events")
            self.last_grpc_event_frame_signature = signature

            # Actor snapshots can change on every high-rate frame. Formatting
            # the full actor protobuf every time was expensive, so retain the
            # diagnostic but emit it only for event frames or at a 5-second
            # interval. Event-frame correlation remains immediate.
            actor_present = response.HasField("actor")
            now = time.monotonic()
            last_actor_log = getattr(self, "last_grpc_actor_log_monotonic", 0.0)
            if raw_events or now - last_actor_log >= 5.0:
                if actor_present:
                    actor = response.actor
                    try:
                        from google.protobuf import text_format
                        actor_payload = text_format.MessageToString(actor, as_one_line=True)
                    except Exception:
                        actor_payload = repr(actor)
                else:
                    actor_payload = "<ABSENT>"
                self.log(
                    "GRPC ACTOR SNAPSHOT: "
                    f"actor_field_present={actor_present} actor_message={actor_payload}"
                )
                self.last_grpc_actor_log_monotonic = now

            # Explicitly document the current filter decision for every raw
            # event. This makes unknown/non-life events distinguishable from
            # events that were never present in the stream.
            life_state_event_names = {
                "GAME_EVENT_TYPE_ACTOR_DOWNED", "GAME_EVENT_TYPE_ACTOR_DEAD",
                "GAME_EVENT_TYPE_ACTOR_SPAWN", "GAME_EVENT_TYPE_ACTOR_RESPAWN",
                "ACTOR_DOWNED", "ACTOR_DEAD", "ACTOR_SPAWN", "ACTOR_RESPAWN",
            }
            seat_event_names = {
                "GAME_EVENT_TYPE_ACTOR_ENTER_SEAT", "GAME_EVENT_TYPE_ACTOR_LEAVE_SEAT",
                "ACTOR_ENTER_SEAT", "ACTOR_LEAVE_SEAT",
            }
            for item in raw_events:
                disposition = ("ELIGIBLE_FOR_LIFE_STATE_QUEUE" if item["name"] in life_state_event_names
                               else "SEAT_TRANSITION_HANDLED_BY_TELEMETRY_PARSER" if item["name"] in seat_event_names
                               else "NOT_QUEUED_NON_LIFE_OR_UNRECOGNIZED")
                self.log(
                    "GRPC EVENT FILTER DECISION: "
                    f"index={item['index']} enum={item['enum']} name={item['name']} disposition={disposition}"
                )
        except Exception as exc:
            self.log(f"GRPC EVENT FRAME DIAGNOSTIC FAILED: {type(exc).__name__}: {exc}")

    def _extract_packet(self, response):
        self.packet_sequence += 1
        packet = {
            "schema_version": 3,
            "packet_seq": self.packet_sequence,
            "client_session_id": self.client_session_id,
            "client_version": APP_VERSION,
            "pilot": self.cfg["callsign"],
            "flight_password": self.cfg["flight_password"],
            "observed_at": utc_now(),
            "source": "star_citizen_local_grpc",
            "grpc_endpoint": GRPC_TARGET,
        }
        # Preserve the exact current protobuf frame as compact bytes. Expensive
        # JSON conversion and base64 encoding happen only in the sender worker.
        try:
            packet["_game_telemetry_wire"] = response.SerializeToString()
            packet["_game_telemetry_type"] = type(response)
        except Exception as exc:
            self.log(f"FULL TELEMETRY SERIALIZATION FAILED: {type(exc).__name__}: {exc}")
            return None

        # All non-gauge fields below are rebuilt from this response only.
        vehicle_name = ""
        manufacturer = ""
        class_name = ""
        instruments = {}
        is_landed = None
        vehicle_type = None
        actor_crew_role = None
        actor_vitals = {
            "HEALTH": None, "HEALTH_CURRENT": None, "HEALTH_MAXIMUM": None,
            "OXYGEN": None, "HUNGER": None, "THIRST": None,
        }
        breathable = None
        environment = {
            "breathable_atmosphere": None,
            "external_temperature": None,
            "ambient_radiation_rate": None,
        }
        vehicle_health = {
            "hull_health": None,
            "shield_health": None,
            "extraction_status": "disabled_until_5_0_live",
        }

        # Seat events are considered only when present in this exact frame.
        seat_left_event = False
        seat_entered_event = False
        if response.HasField("events"):
            for game_event in response.events.events:
                try:
                    event_name = game_event.DESCRIPTOR.fields_by_name["type"].enum_type.values_by_number[int(game_event.type)].name
                except Exception:
                    event_name = str(getattr(game_event, "type", ""))
                if event_name in ("GAME_EVENT_TYPE_ACTOR_LEAVE_SEAT", "ACTOR_LEAVE_SEAT"):
                    seat_left_event = True
                elif event_name in ("GAME_EVENT_TYPE_ACTOR_ENTER_SEAT", "ACTOR_ENTER_SEAT"):
                    seat_entered_event = True

        # Read actor fields from this frame only. Locomotion is deliberately
        # ignored; seat identity, not the locomotion enum, determines mode.
        if response.HasField("actor"):
            actor = response.actor
            if actor.HasField("state"):
                actor_state = actor.state
                actor_crew_role = int(actor_state.crew_role)
            if actor.HasField("vitals"):
                vitals = actor.vitals
                for label, field_name in (
                    ("HEALTH", "health"), ("OXYGEN", "oxygen"),
                    ("HUNGER", "hunger"), ("THIRST", "thirst"),
                ):
                    if vitals.HasField(field_name):
                        gauge = getattr(vitals, field_name)
                        actor_vitals[label] = gauge_percent(gauge)
                        if label == "HEALTH":
                            actor_vitals["HEALTH_CURRENT"] = safe_telemetry_float(gauge.current)
                            actor_vitals["HEALTH_MAXIMUM"] = safe_telemetry_float(gauge.max)
            if actor.HasField("environment"):
                breathable = bool(actor.environment.breathable_atmosphere)
                environment = {
                    "breathable_atmosphere": breathable,
                    "external_temperature": safe_telemetry_float(actor.environment.external_temperature),
                    "ambient_radiation_rate": safe_telemetry_float(actor.environment.ambient_radiation_rate),
                }

        # Only the six requested gauges survive an omitted/empty telemetry
        # field. A valid current-frame value replaces its cached value.
        with self.lock:
            gauge_cache = getattr(self, "persistent_gauge_values", {
                "HEALTH": None, "OXYGEN": None, "HUNGER": None, "THIRST": None,
                "hull_health": None, "shield_health": None,
            })
            for key in ("HEALTH", "OXYGEN", "HUNGER", "THIRST"):
                if actor_vitals[key] is not None:
                    gauge_cache[key] = actor_vitals[key]

        # Vehicle data is also current-frame only. Do not retain ship identity,
        # instruments, or seat state from an earlier response.
        if response.HasField("vehicle") and response.vehicle.HasField("state"):
            state = response.vehicle.state
            vehicle_name = str(state.name or "").strip()
            manufacturer = str(state.manufacturer or "").strip()
            class_name = str(state.class_name or "").strip()
            vehicle_type = int(state.type)
            if ENABLE_VEHICLE_HEALTH_EXTRACTION:
                descriptor_fields = state.DESCRIPTOR.fields_by_name
                if "health" in descriptor_fields:
                    value = safe_telemetry_float(state.health)
                    if value is not None:
                        gauge_cache["hull_health"] = value * 100
                if "shields" in descriptor_fields and state.HasField("shields"):
                    shield_fields = state.shields.DESCRIPTOR.fields_by_name
                    if "level" in shield_fields:
                        value = safe_telemetry_float(state.shields.level)
                        if value is not None:
                            gauge_cache["shield_health"] = value * 100
                vehicle_health["extraction_status"] = "enabled"
            if state.HasField("flight"):
                flight = state.flight
                if flight.HasField("state"):
                    is_landed = bool(flight.state.is_landed)
                if flight.HasField("instruments"):
                    ins = flight.instruments
                    instruments = {
                        "speed": safe_telemetry_float(ins.speed),
                        "hydrogen_fuel": (
                            safe_telemetry_float(ins.hydrogen_fuel) * 100.0
                            if safe_telemetry_float(ins.hydrogen_fuel) is not None else None
                        ),
                        "quantum_fuel": (
                            safe_telemetry_float(ins.quantum_fuel) * 100.0
                            if safe_telemetry_float(ins.quantum_fuel) is not None else None
                        ),
                        "altitude": safe_telemetry_float(ins.altitude),
                        "radar_altitude": safe_telemetry_float(ins.radar_altitude),
                        "vertical_speed": safe_telemetry_float(ins.vertical_speed_indicator),
                    }

        # Commit the six permitted persistent gauge values, then use them for
        # this packet and the UI. No other telemetry state is cached.
        with self.lock:
            self.persistent_gauge_values = gauge_cache
        for key in ("HEALTH", "OXYGEN", "HUNGER", "THIRST"):
            actor_vitals[key] = gauge_cache[key]
        vehicle_health["hull_health"] = gauge_cache["hull_health"]
        vehicle_health["shield_health"] = gauge_cache["shield_health"]

        # Seat state is event-driven. Do not infer a transition from crew_role,
        # seat_name, locomotion, or other fallback telemetry: those fields can
        # remain stale after ACTOR_LEAVE_SEAT. Keep the last confirmed state
        # until an explicit enter/leave event changes it.
        with self.lock:
            if seat_left_event:
                self.pilot_is_seated = False
            elif seat_entered_event:
                self.pilot_is_seated = True
            pilot_is_seated = self.pilot_is_seated

        actor_locomotion = 3 if pilot_is_seated else 1
        if not pilot_is_seated:
            actor_crew_role = None
        # UI rendering is coalesced below; intermediate frames are obsolete.

        # Vehicle/instrument details are exposed only when the current frame
        # identifies a pilot/gunner seat. Old vehicle fields are never reused.
        if not pilot_is_seated:
            vehicle_name = ""
            manufacturer = ""
            class_name = ""
            vehicle_type = None
            instruments = {}
            is_landed = None

        ship = vehicle_name or None
        packet["ship"] = ({
            "name": ship,
            "vehicle_state_name": vehicle_name or None,
            "class_name": class_name or None,
            "manufacturer": manufacturer or None,
            "is_landed": is_landed,
        } if ship else None)
        packet["instruments"] = instruments
        packet["actor_vitals"] = dict(actor_vitals)
        packet["environment"] = dict(environment)
        packet["vehicle_health"] = vehicle_health

        packet["atc_reference_requested"] = bool(
            pilot_is_seated and self.cfg.get("my_ship_has_atc", False) and self.atc_connected
        )
        packet["pilot_state"] = {
            "locomotion": actor_locomotion,
            "crew_role": actor_crew_role,
            "vehicle_type": vehicle_type,
        }
        packet["flight_telemetry"] = {
            "hull_health": vehicle_health["hull_health"],
            "shield_health": vehicle_health["shield_health"],
            "pilot_state": {
                "locomotion": actor_locomotion,
                "crew_role": actor_crew_role,
                "vehicle_type": vehicle_type,
            },
            "actor_vitals": dict(actor_vitals),
            "environment": dict(environment),
        }

        # Life-state events remain reliable-delivery state, not telemetry
        # snapshots; their ACK lifecycle is intentionally independent.
        life_state_event_names = {
            "GAME_EVENT_TYPE_ACTOR_DOWNED", "GAME_EVENT_TYPE_ACTOR_DEAD",
            "GAME_EVENT_TYPE_ACTOR_SPAWN", "GAME_EVENT_TYPE_ACTOR_RESPAWN",
            "ACTOR_DOWNED", "ACTOR_DEAD", "ACTOR_SPAWN", "ACTOR_RESPAWN",
        }
        current_events = []
        if response.HasField("events"):
            for game_event in response.events.events:
                try:
                    event_type = game_event.DESCRIPTOR.fields_by_name["type"].enum_type.values_by_number[int(game_event.type)].name
                except Exception:
                    event_type = str(getattr(game_event, "type", ""))
                if event_type in life_state_event_names:
                    current_events.append(event_type)
                    self.log(f"LIFE EVENT RECEIVED from game: {event_type} (enum={int(game_event.type)})")
        event_signature = tuple(current_events)
        event_logs = []
        with self.lock:
            if event_signature and event_signature != self.last_event_signature:
                for event_type in event_signature:
                    superseded = list(self.pending_life_events)
                    self.pending_life_events.clear()
                    normalized = event_type.replace("GAME_EVENT_TYPE_", "")
                    for event in superseded:
                        event_logs.append(
                            f"PENDING LIFE EVENT SUPERSEDED by {normalized}: "
                            f"{event.get('type')} id={event.get('event_id')}"
                        )
                    event_record = {
                        "event_id": uuid.uuid4().hex,
                        "type": event_type,
                        "observed_at": utc_now(),
                    }
                    self.pending_life_events.append(event_record)
                    event_logs.append(
                        f"LIFE EVENT QUEUED: {event_type} id={event_record['event_id']}"
                    )
            elif event_signature:
                event_logs.append(
                    f"LIFE EVENT NOT REQUEUED (same consecutive event signature): {', '.join(event_signature)}"
                )
            self.last_event_signature = event_signature or None
            packet["life_events"] = list(self.pending_life_events)
            pending_summary = [
                f"{e.get('type')}:{e.get('event_id')}" for e in self.pending_life_events
            ]
        for event_log in event_logs:
            self.log(event_log)
        if current_events or pending_summary:
            self.log(
                "LIFE EVENT PACKET PREPARED: "
                f"seq={packet.get('packet_seq')} observed={current_events or 'none'} "
                f"pending={pending_summary}"
            )

        with self.lock:
            if self.latest_position:
                packet["position"] = dict(self.latest_position)
                packet["position_observed_at"] = self.position_time
                packet["position_source"] = "showlocation_clipboard"
            else:
                packet["position"] = None
                packet["position_source"] = None

        self._queue_telemetry_ui_update((
            actor_locomotion, dict(actor_vitals), breathable, vehicle_name,
            dict(instruments), vehicle_health["hull_health"],
            vehicle_health["shield_health"],
        ))
        return packet


    def _send_packet(self, packet):
        """Queue the newest snapshot without blocking the gRPC reader."""
        if packet is None:
            return "failed"
        try:
            self._outbound_queue.put_nowait(packet)
        except queue.Full:
            # Snapshot replacement is safe because pending life events remain
            # queued locally until the server acknowledges their event IDs.
            try:
                self._outbound_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._outbound_queue.put_nowait(packet)
            except queue.Full:
                return "throttled"
        return "queued"

    def _outbound_loop(self):
        """Perform HTTP work away from the high-rate gRPC receive thread."""
        while not self._outbound_stop.is_set() and not self.stop_event.is_set():
            try:
                packet = self._outbound_queue.get(timeout=0.25)
            except queue.Empty:
                continue

            wait_for_slot = 0.20 - (time.monotonic() - self.last_post_monotonic)
            if wait_for_slot > 0 and self._outbound_stop.wait(wait_for_slot):
                break

            try:
                wire = packet.pop("_game_telemetry_wire", b"")
                if wire:
                    from google.protobuf.json_format import MessageToDict
                    message_type = packet.pop("_game_telemetry_type")
                    response = message_type.FromString(wire)
                    packet["game_telemetry"] = MessageToDict(
                        response, preserving_proto_field_name=True,
                        use_integers_for_enums=True
                    )
                    packet["game_telemetry_wire_base64"] = base64.b64encode(wire).decode("ascii")

                self._post_packet(packet)
                self.last_post_monotonic = time.monotonic()
            except Exception as exc:
                self.log(f"TELEMETRY OUTBOUND WORKER ERROR: {type(exc).__name__}: {exc}")
                self._ui(self.sent_status, f"Telemetry POST failed: {exc}")

    def _post_packet(self, packet):
        outbound_events = list(packet.get("life_events") or [])
        try:
            response = post_json_response(
                self.cfg["endpoint"], self.cfg["token"], packet
            )
            if outbound_events:
                self.log(
                    "LIFE EVENT TRANSMITTED (HTTP POST succeeded): "
                    f"seq={packet.get('packet_seq')} events="
                    f"{[(e.get('type'), e.get('event_id')) for e in outbound_events]}"
                )

            accepted = set(response.get("accepted_event_ids", []))
            if outbound_events:
                self.log(
                    "LIFE EVENT SERVER RESPONSE: "
                    f"seq={packet.get('packet_seq')} accepted_ids={sorted(accepted)} "
                    f"response_pilot={response.get('pilot')} accepted={response.get('accepted')}"
                )

            for event in outbound_events:
                if event.get("event_id") in accepted:
                    self.log(
                        f"LIFE EVENT ACKNOWLEDGED by server: "
                        f"{event.get('type')} id={event.get('event_id')}"
                    )
                else:
                    self.log(
                        f"LIFE EVENT NOT ACKNOWLEDGED: "
                        f"{event.get('type')} id={event.get('event_id')} response={response}"
                    )

            if accepted:
                with self.lock:
                    self.pending_life_events = [
                        e for e in self.pending_life_events
                        if e.get("event_id") not in accepted
                    ]

            self._ui(
                self.sent_status,
                f"{self.telemetry_frames} telemetry frames read • packets sent"
            )
        except Exception as exc:
            if outbound_events:
                self.log(
                    "LIFE EVENT TRANSMISSION FAILED: "
                    f"seq={packet.get('packet_seq')} error={type(exc).__name__}: {exc}"
                )
            self._ui(self.sent_status, f"Telemetry POST failed: {exc}")
            self.log(
                "TELEMETRY POST FAILURE: "
                f"seq={packet.get('packet_seq')} error={type(exc).__name__}: {exc}"
            )


    def _location_loop(self):
        import pyperclip
        interval = self.cfg["interval"]
        next_fix = time.monotonic() + 4
        while not self.stop_event.is_set() and self.atc_connected:
            if time.monotonic() < next_fix:
                self.stop_event.wait(0.25)
                continue
            if not is_star_citizen_foreground():
                self._ui(self.location_status, "Waiting for Star Citizen to be the foreground window…")
                self.stop_event.wait(1)
                continue

            # Never send chat keystrokes unless the current telemetry frame
            # identifies a pilot/gunner seat. Locomotion is not consulted.
            with self.lock:
                pilot_is_seated = self.pilot_is_seated
            if not pilot_is_seated:
                state_label = "not in a recognized pilot/gunner seat"
                self._ui(
                    self.location_status,
                    f"Coordinate command paused — pilot is {state_label}; no keys sent."
                )
                self.stop_event.wait(1)
                continue
            try:
                self._ui(self.location_status, "Requesting /showlocation…")
                position, raw, changed = capture_showlocation(pyperclip, chat_hidden=self.cfg["chat_hidden"])
                observed = utc_now()
                with self.lock:
                    self.latest_position = position
                    self.position_time = observed
                    self.last_command_time = time.monotonic()
                self.position_fixes += 1
                suffix = "clipboard updated" if changed else "coordinate text unchanged"
                self._ui(
                    self.location_status,
                    f"Position fix #{self.position_fixes}: "
                    f"X {position['x']:.3f} | Y {position['y']:.3f} | Z {position['z']:.3f} m "
                    f"({suffix})"
                )
                self.log("Absolute position fix received.")
                # Send a position-only correction immediately as well as including it
                # in subsequent gRPC telemetry packets.
                correction = {
                    "schema_version": 2,
                    "client_version": APP_VERSION,
                    "pilot": self.cfg["callsign"],
                    "client_session_id": self.client_session_id,
                    "flight_password": self.cfg["flight_password"],
                    "observed_at": observed,
                    "source": "star_citizen_showlocation_clipboard",
                    "position": position,
                    "position_source": "showlocation_clipboard",
                    "position_correction": True,
                }
                try:
                    post_json(self.cfg["endpoint"], self.cfg["token"], correction)
                except Exception as exc:
                    self.log(f"Position correction POST failed: {exc}")
            except Exception as exc:
                self._ui(self.location_status, f"Position update failed: {exc}")
                self.log(f"/showlocation update failed: {exc}")
            next_fix = time.monotonic() + interval

    def test_server(self):
        if not self.access_token:
            messagebox.showwarning("Authentication required", "Sign in with FleetTracker before testing the server.")
            return
        try:
            ping_url = TELEMETRY_ENDPOINT.rsplit("/", 1)[0] + "/api/auth/desktop/ping"
            response = post_json_response(ping_url, self.access_token, {}, timeout=8)
            if response.get("authenticated") is True:
                messagebox.showinfo("Server test", "FleetTracker authentication and RR Operations server connection succeeded.")
            else:
                raise RuntimeError("RR Operations did not confirm the authenticated session.")
        except Exception as exc:
            messagebox.showerror("Server test failed", str(exc))

    def close(self):
        """Run the full Disconnect From All workflow before closing the window."""
        if self.flight_connected and getattr(self, "cfg", None):
            # disconnect_all performs the synchronous server purge request
            # (with the same timeout and warning as the button), then stops
            # local workers and destroys the window after the request returns.
            self.disconnect_all(close_after=True)
            return
        self.stop()
        if self.access_token:
            try:
                revoke_desktop_session(self.access_token)
            except Exception as exc:
                self.log(f"Could not revoke FleetTracker session during shutdown: {exc}")
            self.access_token = ""
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    if os.name == "nt":
        root.iconbitmap(str(RESOURCE_DIR / "assets" / "pilot_app.ico"))
    else:
        try:
            root.iconphoto(True, tk.PhotoImage(file=str(RESOURCE_DIR / "assets" / "lungs_breathability.png")))
        except Exception:
            pass
    app = Companion(root)
    # Check for a newer stable GitHub release after the main window is ready.
    # Network failures never prevent the Pilot App from launching.
    root.after(
        1500,
        lambda: check_for_updates(
            root,
            APP_VERSION,
            APP_DIR,
            frozen=getattr(sys, "frozen", False),
            close_callback=app.close,
        ),
    )
    root.mainloop()

