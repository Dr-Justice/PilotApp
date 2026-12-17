"""Fail-closed Linux desktop focus and keyboard integration for Pilot App.

X11 uses the EWMH active-window PID. GNOME Wayland uses the Focused Window
D-Bus GNOME Shell extension. No generic Wayland fallback is attempted.
"""
from __future__ import annotations
import os
import ast
import json
import re
import subprocess
import time
import psutil

GAME_PROCESS_NAMES = {"starcitizen.exe"}
GNOME_BUS = "org.gnome.Shell"
GNOME_PATH = "/org/gnome/shell/extensions/FocusedWindow"
GNOME_METHOD = "org.gnome.shell.extensions.FocusedWindow.Get"


def _run(args, timeout=1.0):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True).stdout.strip()


def desktop_session():
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP", "") + ":" + os.environ.get("DESKTOP_SESSION", "")).lower()
    if session == "x11" or (not session and os.environ.get("DISPLAY")):
        return "x11"
    if session == "wayland" and ("gnome" in desktop or "ubuntu" in desktop):
        return "gnome-wayland"
    if session == "wayland" and "kde" in desktop:
        return "kde-wayland"
    if session == "wayland":
        return "wayland-unsupported"
    return "unknown"


def _focused_window_x11():
    # xdotool obtains the active X11 window; its PID is an X property supplied
    # by the owning client. Missing PID/property is a hard failure.
    wid = _run(["xdotool", "getactivewindow"])
    pid = _run(["xdotool", "getwindowpid", wid])
    return wid, int(pid)


def _focused_pid_x11():
    return _focused_window_x11()[1]


def _focused_pid_gnome_wayland():
    # Requires the GNOME Shell Focused Window D-Bus extension. Parse the PID
    # from its structured response; no title/class-only inference is accepted.
    raw = _run(["gdbus", "call", "--session", "--dest", GNOME_BUS,
                "--object-path", GNOME_PATH, "--method", GNOME_METHOD], timeout=1.5)
    try:
        returned = ast.literal_eval(raw)
        payload = json.loads(returned[0]) if isinstance(returned, tuple) else None
    except Exception as exc:
        raise RuntimeError("GNOME focus service returned malformed data.") from exc
    if not isinstance(payload, dict) or payload.get("focus") is not True:
        raise RuntimeError("GNOME reports no positively focused application window.")
    pid = payload.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        raise RuntimeError("GNOME focus service did not return a valid window PID.")
    return pid


def focused_process_pid():
    session = desktop_session()
    if session == "x11":
        return _focused_pid_x11()
    if session == "gnome-wayland":
        return _focused_pid_gnome_wayland()
    if session == "kde-wayland":
        raise RuntimeError("KDE Wayland focus verification is not installed; automatic location is disabled.")
    if session == "wayland-unsupported":
        raise RuntimeError("This Wayland compositor has no verified Pilot App focus adapter.")
    raise RuntimeError("Could not identify a supported Linux desktop session.")


def is_star_citizen_foreground():
    try:
        pid = focused_process_pid()
        proc = psutil.Process(pid)
        if not proc.is_running():
            return False
        return proc.name().casefold() in GAME_PROCESS_NAMES
    except Exception:
        return False


def require_star_citizen_foreground():
    try:
        pid = focused_process_pid()
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.name().casefold() not in GAME_PROCESS_NAMES:
            raise RuntimeError("Star Citizen is not the verified foreground process.")
        return pid
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Unable to verify Star Citizen focus; no keyboard input sent ({exc}).") from exc


def send_linux_key(key):
    session = desktop_session()
    if session == "x11":
        wid, pid = _focused_window_x11()
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.name().casefold() not in GAME_PROCESS_NAMES:
            raise RuntimeError("The active X11 window is not Star Citizen.")
        # --window binds synthetic events to the verified game window instead
        # of sending global keystrokes to whichever app happens to gain focus.
        _run(["xdotool", "key", "--window", wid, key], timeout=1.5)
        return
    if session == "gnome-wayland":
        expected_pid = require_star_citizen_foreground()
        raw = _run(["gdbus", "call", "--session", "--dest", GNOME_BUS,
                    "--object-path", GNOME_PATH,
                    "--method", "org.gnome.shell.extensions.FocusedWindow.SendKey",
                    f"uint32 {expected_pid}", key], timeout=1.5)
        if not re.search(r"\btrue\b", raw, re.I):
            raise RuntimeError("GNOME rejected the key event because focus changed or the key could not be sent.")
        return
    # KDE Wayland and unknown sessions deliberately fail closed.
    raise RuntimeError("No verified keyboard input adapter is available for this desktop.")


def send_showlocation_command(chat_hidden=False):
    require_star_citizen_foreground()
    f12_toggled = False
    try:
        if chat_hidden:
            require_star_citizen_foreground()
            send_linux_key("F12")
            f12_toggled = True
            time.sleep(0.05)
        require_star_citizen_foreground()
        send_linux_key("Return")
        time.sleep(0.05)
        require_star_citizen_foreground()
        send_linux_key("ctrl+v")
        time.sleep(0.05)
        require_star_citizen_foreground()
        send_linux_key("Return")
        time.sleep(0.05)
    finally:
        if f12_toggled:
            # Only restore chat state if Star Citizen is still positively focused.
            require_star_citizen_foreground()
            send_linux_key("F12")


def linux_setup_status():
    session = desktop_session()
    if session == "x11":
        missing = [x for x in ("xdotool",) if not __import__("shutil").which(x)]
        if missing:
            return False, "Install xdotool to enable verified X11 focus and keyboard support."
        return True, "X11 focus verification available."
    if session == "gnome-wayland":
        if not __import__("shutil").which("gdbus"):
            return False, "Install gdbus and enable the RR Pilot App GNOME focus extension."
        try:
            _focused_pid_gnome_wayland()
        except Exception:
            return False, "Enable the RR Pilot App GNOME focus extension."
        return True, "GNOME Wayland focus verification available."
    if session == "kde-wayland":
        return False, "KDE Wayland focus adapter is not yet available; automatic location remains disabled."
    return False, "Unsupported or unidentified Linux desktop; automatic location remains disabled."
