"""Fullscreen transparent FPS overlay with independently editable HUD panels."""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import tkinter as tk
import time
from pathlib import Path
from helmet import HelmetMonitor
from logging import getLogger

logger = getLogger("pilot_app")

# The fixed edit-mode control occupies the bottom-right corner, including
# its margins. All movable panels must fit entirely above or left of it.
DISCONNECT_WIDTH = 220
DISCONNECT_HEIGHT = 40
DISCONNECT_MARGIN = 24
PANEL_MIN_WIDTH = 190
PANEL_MIN_HEIGHT = 75


def fit_panel_geometry(x, y, width, height, screen_width, screen_height, *, resize=False):
    """Constrain panel rectangles to the HUD without covering Disconnect."""
    right_limit = max(0, screen_width - DISCONNECT_WIDTH - DISCONNECT_MARGIN)
    bottom_limit = max(0, screen_height - DISCONNECT_HEIGHT - DISCONNECT_MARGIN)
    candidates = []
    for max_width, max_height in ((screen_width, bottom_limit),
                                  (right_limit, screen_height)):
        if max_width <= 0 or max_height <= 0:
            continue
        min_w = min(PANEL_MIN_WIDTH, max_width)
        min_h = min(PANEL_MIN_HEIGHT, max_height)
        w = max(min_w, min(width, max_width))
        h = max(min_h, min(height, max_height))
        if resize:
            # Keep the upper-left corner fixed when dragging the lower-right
            # grip, shrinking the proposed extent rather than moving the panel.
            if not (0 <= x <= max_width - min_w and 0 <= y <= max_height - min_h):
                continue
            w = min(w, max_width - x)
            h = min(h, max_height - y)
            px, py = x, y
        else:
            px = max(0, min(x, max_width - w))
            py = max(0, min(y, max_height - h))
        size_delta = (w - width) ** 2 + (h - height) ** 2
        position_delta = (px - x) ** 2 + (py - y) ** 2
        candidates.append((size_delta, position_delta, (px, py, w, h)))
    if candidates:
        return min(candidates)[2]
    if resize:
        return fit_panel_geometry(x, y, width, height, screen_width, screen_height)
    # Only possible when the display is smaller than the fixed control itself.
    # There is no useful panel area on such a display.
    return (0, 0, 1, 1)


def local_hud_sample(response):
    """Extract local HUD fields from the checked-in GameTelemetry schema.

    ActorState.uec_balance (int64) and ActorEnvironment.breathable_atmosphere
    (bool) are proto3 scalars without individual presence. Only read them if
    their enclosing message is present; zero and false are legitimate values.
    """
    if getattr(response, "game", None) is not None and response.HasField("game") and response.game.state in (1, 2):
        # GAME_STATE_FRONT_END and GAME_STATE_LOADING are not gameplay.
        # Older generated stubs do not expose the game field at all.
        return False, {}
    samples = {}
    if response.HasField("actor"):
        if response.actor.HasField("state"):
            samples["uec_balance"] = int(response.actor.state.uec_balance)
        if response.actor.HasField("environment"):
            samples["breathable"] = bool(response.actor.environment.breathable_atmosphere)
    return True, samples


class LocalHUDTelemetry:
    """UI-only last observation cache, independent of outbound telemetry."""
    def __init__(self, timeout):
        self.timeout = timeout
        self.samples = {}

    def update(self, in_game, samples, now=None):
        if not in_game:
            self.clear()
            return
        now = time.monotonic() if now is None else now
        for key, value in samples.items():
            self.samples[key] = (value, now)

    def current(self, now=None):
        now = time.monotonic() if now is None else now
        return {
            key: value for key, (value, timestamp) in self.samples.items()
            if now - timestamp < self.timeout
        }

    def clear(self):
        self.samples.clear()


class FPSOverlay:
    KEY_COLOR = "#010203"
    EDIT_TINT = "#777777"
    PANEL = "#171717"
    PANEL_ALT = "#242424"
    BORDER = "#555555"
    TEXT = "#EBEBEB"
    MUTED = "#929292"
    ACCENT = "#FFEB00"
    DOWNED = "#ff5967"
    DEAD = "#aeb4b7"

    def __init__(self, root, foreground_check=None, on_disconnect_all=None, on_toggle_atc=None):
        self.root = root
        self.on_disconnect_all = on_disconnect_all
        self.on_toggle_atc = on_toggle_atc
        self.atc_active = False
        self.visible = False
        self.foreground_check = foreground_check
        self.members = []
        self._squad_signature = None
        self.mode = "FPS"
        self._pulse_phase = 0
        self.edit_mode = False
        self._poll_id = None
        self._hotkey_user32 = None
        self._hotkey_down = False
        self._atc_hotkey_down = False
        self._drag = {}
        self._resize = {}
        self.panel_visible = {
            "waypoint": True, "squad": True, "survival": True, "uec": True
        }
        self._windows = {}
        self._panel_geometries = {}
        self._editbars = {}
        self._grips = {}
        self._anchors = {}
        self._layout_path = self._get_layout_path()
        self._saved_layout = self._load_layout()

        # One fullscreen, borderless overlay surface. It is colour-key
        # transparent outside edit mode and lightly tinted while editing.
        self.overlay_window = tk.Toplevel(root)
        self.overlay_window.withdraw()
        self.overlay_window.overrideredirect(True)
        self._screen_size = (
            self.overlay_window.winfo_screenwidth(),
            self.overlay_window.winfo_screenheight(),
        )
        self.overlay_window.geometry(f"{self._screen_size[0]}x{self._screen_size[1]}+0+0")
        self.overlay_window.configure(bg=self.KEY_COLOR)
        self.overlay_window.attributes("-topmost", True)
        try:
            self.overlay_window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            logger.exception("Fullscreen overlay colour-key transparency unavailable")

        self.atc_indicator = tk.Label(
            self.overlay_window, text="ATC OFF", bg=self.KEY_COLOR, fg=self.MUTED,
            font=("Consolas", 10, "bold"), anchor="e"
        )
        self.atc_indicator.place(relx=1.0, x=-24, y=24, anchor="ne")

        # The content panels are independent borderless owned windows.
        # Their colour-key backgrounds keep all panel space transparent.
        self.waypoint_window = self._create_panel_window(
            "waypoint", self._saved_geometry("waypoint", "330x105+24+24")
        )
        self.squad_window = self._create_panel_window(
            "squad", self._saved_geometry("squad", "330x150+24+145")
        )

        self.waypoint_panel = tk.Frame(
            self.waypoint_window, bg=self.KEY_COLOR,
            highlightthickness=0, bd=0
        )
        self.waypoint_panel.pack(fill="both", expand=True)
        self.waypoint_editbar = self._make_editbar(
            self.waypoint_panel, "waypoint", "WAYPOINT"
        )
        self.waypoint_name = tk.Label(
            self.waypoint_panel, text="NO ACTIVE WAYPOINT", bg=self.KEY_COLOR,
            fg=self.TEXT, font=("Bahnschrift", 20, "bold"), anchor="w"
        )
        self.waypoint_name.pack(fill="x", padx=12, pady=(0, 7))
        self.nav_note = tk.Label(
            self.waypoint_panel, text="NAVIGATION DATA UNAVAILABLE",
            bg=self.KEY_COLOR, fg=self.TEXT, font=("Consolas", 12), anchor="w"
        )
        self.nav_note.pack(fill="x", padx=12, pady=(0, 8))
        self.waypoint_resize = self._make_resize_grip(
            self.waypoint_panel, "waypoint"
        )
        self._register_panel("waypoint", self.waypoint_editbar, self.waypoint_resize, self.waypoint_name)

        self.squad_panel = tk.Frame(
            self.squad_window, bg=self.KEY_COLOR,
            highlightthickness=0, bd=0
        )
        self.squad_panel.pack(fill="both", expand=True)
        self.squad_editbar = self._make_editbar(
            self.squad_panel, "squad", "SQUAD STATUS"
        )
        self.squad_frame = tk.Frame(self.squad_panel, bg=self.KEY_COLOR)
        self.squad_frame.pack(fill="both", expand=True, padx=10, pady=(0, 9))
        self.squad_resize = self._make_resize_grip(self.squad_panel, "squad")
        self._register_panel("squad", self.squad_editbar, self.squad_resize, self.squad_frame)

        self.survival_window = self._create_panel_window(
            "survival", self._saved_geometry("survival", "330x105+24+311")
        )
        self.survival_panel = tk.Frame(self.survival_window, bg=self.KEY_COLOR, bd=0)
        self.survival_panel.pack(fill="both", expand=True)
        survival_bar = self._make_editbar(self.survival_panel, "survival", "SURVIVAL STATUS")
        self.atmosphere_label = tk.Label(
            self.survival_panel, text="ATMOSPHERE: UNKNOWN",
            bg=self.KEY_COLOR, fg=self.MUTED, font=("Bahnschrift", 14, "bold"), anchor="w"
        )
        self.atmosphere_label.pack(fill="x", padx=12, pady=(2, 4))
        self._helmet_monitor = None
        self._helmet_display = None
        self.helmet_label = tk.Label(
            self.survival_panel, text="HELMET: UNAVAILABLE",
            bg=self.KEY_COLOR, fg=self.MUTED, font=("Consolas", 12), anchor="w"
        )
        self.helmet_label.pack(fill="x", padx=12, pady=(0, 4))
        survival_grip = self._make_resize_grip(self.survival_panel, "survival")
        self._register_panel("survival", survival_bar, survival_grip, self.atmosphere_label)

        self.uec_window = self._create_panel_window(
            "uec", self._saved_geometry("uec", "330x105+24+432")
        )
        self.uec_panel = tk.Frame(self.uec_window, bg=self.KEY_COLOR, bd=0)
        self.uec_panel.pack(fill="both", expand=True)
        uec_bar = self._make_editbar(self.uec_panel, "uec", "UEC BALANCE")
        self.uec_label = tk.Label(
            self.uec_panel, text="UEC  —", bg=self.KEY_COLOR, fg=self.MUTED,
            font=("Bahnschrift", 20, "bold"), anchor="w"
        )
        self.uec_label.pack(fill="x", padx=12, pady=(2, 4))
        uec_grip = self._make_resize_grip(self.uec_panel, "uec")
        self._register_panel("uec", uec_bar, uec_grip, self.uec_label)

        # Unlike the HUD panels, this control is not movable, resizable,
        # hideable, or persisted in the layout. It is available in edit mode.
        self.disconnect_window = tk.Toplevel(self.overlay_window)
        self.disconnect_window.withdraw()
        self.disconnect_window.overrideredirect(True)
        self.disconnect_window.resizable(False, False)
        self.disconnect_window.configure(bg=self.KEY_COLOR)
        self.disconnect_window.attributes("-topmost", True)
        self.disconnect_button = tk.Button(
            self.disconnect_window, text="DISCONNECT FROM ALL",
            command=self._request_disconnect_all, bg="#642F36", fg="#FFFFFF",
            activebackground="#873B43", activeforeground="#FFFFFF",
            relief="flat", bd=0, font=("Consolas", 11, "bold")
        )
        self.disconnect_button.pack(fill="both", expand=True)
        self._position_disconnect_control()

        self._render_squad()
        self._register_global_hotkey()
        self.hide()
        self._apply_edit_mode()
        self._schedule_poll()

    @staticmethod
    def _get_layout_path():
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", str(Path.home())))
            return base / "RR Pilot App" / "overlay_layout.json"
        if sys.platform.startswith("linux"):
            base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
            return base / "rr-pilot-app" / "overlay_layout.json"
        return Path.home() / ".rr-pilot-app" / "overlay_layout.json"

    def _load_layout(self):
        try:
            with self._layout_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                return {}
            visible = data.get("visible", {})
            if isinstance(visible, dict):
                for key in self.panel_visible:
                    value = visible.get(key)
                    if isinstance(value, bool):
                        self.panel_visible[key] = value
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError):
            logger.exception("Could not load FPS HUD layout from %s", self._layout_path)
            return {}

    def _saved_geometry(self, key, default):
        panels = self._saved_layout.get("panels", {})
        panel = panels.get(key, {}) if isinstance(panels, dict) else {}
        geometry = panel.get("geometry") if isinstance(panel, dict) else None
        if not isinstance(geometry, str):
            return default
        # Accept only Tk geometry strings containing dimensions and position.
        if re.fullmatch(r"\d+x\d+[+-]\d+[+-]\d+", geometry):
            return geometry
        return default

    def _save_layout(self):
        try:
            panels = {
                key: {"geometry": self._geometry_string(rect)}
                for key, rect in self._panel_geometries.items()
            }
            data = {
                "panels": panels,
                "visible": dict(self.panel_visible),
            }
            self._layout_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._layout_path.with_suffix(".json.tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
            temporary.replace(self._layout_path)
        except (OSError, tk.TclError):
            logger.exception("Could not save FPS HUD layout to %s", self._layout_path)

    def _create_panel_window(self, key, geometry):
        window = tk.Toplevel(self.overlay_window)
        window.withdraw()
        window.overrideredirect(True)
        window.minsize(PANEL_MIN_WIDTH, PANEL_MIN_HEIGHT)
        window.configure(bg=self.KEY_COLOR)
        try:
            # KEY_COLOR is transparent; only foreground widgets are visible.
            window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            logger.exception("%s panel colour-key transparency unavailable", key)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        self._windows[key] = window
        width, height, sx, sy = re.fullmatch(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geometry).groups()
        width, height = int(width), int(height)
        x = int(sx) if sx.startswith("+") else self._screen_size[0] - width + int(sx)
        y = int(sy) if sy.startswith("+") else self._screen_size[1] - height + int(sy)
        self._set_panel_geometry(key, x, y, width, height)
        return window

    @staticmethod
    def _geometry_string(rect):
        x, y, width, height = rect
        return f"{width}x{height}+{x}+{y}"

    def _set_panel_geometry(self, key, x, y, width, height, *, resize=False):
        rect = fit_panel_geometry(x, y, width, height, *self._screen_size, resize=resize)
        self._panel_geometries[key] = rect
        self._windows[key].geometry(self._geometry_string(rect))

    def _register_panel(self, key, editbar, grip, anchor):
        self._editbars[key] = editbar
        self._grips[key] = grip
        self._anchors[key] = anchor
        editbar.pack_forget()
        grip.place_forget()

    def _position_disconnect_control(self):
        width, height = self._screen_size
        x = max(0, width - DISCONNECT_WIDTH - DISCONNECT_MARGIN)
        y = max(0, height - DISCONNECT_HEIGHT - DISCONNECT_MARGIN)
        self.disconnect_window.geometry(f"{DISCONNECT_WIDTH}x{DISCONNECT_HEIGHT}+{x}+{y}")

    def _sync_screen_geometry(self):
        size = (self.overlay_window.winfo_screenwidth(), self.overlay_window.winfo_screenheight())
        if size != self._screen_size:
            self._screen_size = size
            self.overlay_window.geometry(f"{size[0]}x{size[1]}+0+0")
            self._position_disconnect_control()
            for key, rect in list(self._panel_geometries.items()):
                self._set_panel_geometry(key, *rect)

    def _make_editbar(self, parent, key, label):
        bar = tk.Frame(parent, bg="#252525", height=25)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        title = tk.Label(
            bar, text=label, bg="#252525", fg=self.TEXT,
            font=("Consolas", 8, "bold"), anchor="w"
        )
        title.pack(side="left", fill="both", expand=True, padx=(8, 4))
        title.bind("<ButtonPress-1>", lambda e, k=key: self._start_drag(e, k))
        title.bind("<B1-Motion>", lambda e, k=key: self._drag_window(e, k))
        title.bind("<ButtonRelease-1>", lambda e: self._stop_drag(e))
        toggle = tk.Button(
            bar, text="HIDE", command=lambda k=key: self._toggle_panel(k),
            bg="#353535", fg=self.TEXT, activebackground="#454545",
            activeforeground=self.TEXT, relief="flat", bd=0,
            font=("Consolas", 7, "bold"), padx=7, pady=1
        )
        toggle.pack(side="right", padx=(2, 6), pady=3)
        bar._visibility_button = toggle
        return bar

    def _make_resize_grip(self, parent, key):
        grip = tk.Label(
            parent, text="◢", bg=self.KEY_COLOR, fg=self.ACCENT,
            font=("Segoe UI Symbol", 12), cursor="size_nw_se"
        )
        grip.place(relx=1.0, rely=1.0, anchor="se", x=-3, y=-2)
        grip.bind("<ButtonPress-1>", lambda e, k=key: self._start_resize(e, k))
        grip.bind("<B1-Motion>", lambda e, k=key: self._resize_window(e, k))
        grip.bind("<ButtonRelease-1>", lambda e: self._stop_resize(e))
        return grip

    def _panel_window(self, key):
        return self._windows[key]

    def _start_drag(self, event, key):
        if not self.edit_mode:
            return
        x, y, _, _ = self._panel_geometries[key]
        self._drag[key] = (event.x_root - x, event.y_root - y)

    def _drag_window(self, event, key):
        if key not in self._drag:
            return
        dx, dy = self._drag[key]
        _, _, width, height = self._panel_geometries[key]
        self._set_panel_geometry(key, event.x_root - dx, event.y_root - dy, width, height)

    def _stop_drag(self, _event):
        self._drag.clear()
        self._save_layout()

    def _start_resize(self, event, key):
        if not self.edit_mode:
            return
        x, y, width, height = self._panel_geometries[key]
        self._resize[key] = (event.x_root, event.y_root, x, y, width, height)

    def _resize_window(self, event, key):
        if key not in self._resize:
            return
        sx, sy, x, y, sw, sh = self._resize[key]
        width = max(PANEL_MIN_WIDTH, sw + event.x_root - sx)
        height = max(PANEL_MIN_HEIGHT, sh + event.y_root - sy)
        self._set_panel_geometry(key, x, y, width, height, resize=True)

    def _stop_resize(self, _event):
        self._resize.clear()
        self._save_layout()

    def _toggle_panel(self, key):
        self.panel_visible[key] = not self.panel_visible[key]
        self._apply_panel_visibility(key)
        self._save_layout()

    def _apply_panel_visibility(self, key):
        window = self._panel_window(key)
        visible = self.panel_visible[key]
        if self.visible and (key != "survival" or self.mode == "FPS") and (self.edit_mode or visible):
            window.deiconify()
            window.attributes("-alpha", 1.0 if visible else 0.70)
        else:
            window.withdraw()

        bar = self._editbars[key]
        bar._visibility_button.configure(text="HIDE" if visible else "SHOW")

    def _register_global_hotkey(self):
        if os.name == "nt":
            self._hotkey_user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._hotkey_user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
            self._hotkey_user32.GetAsyncKeyState.restype = ctypes.c_short
            logger.info("Global FPS HUD edit hotkey: Ctrl+Shift+F10")
            logger.info("Global Connect to ATC hotkey: Ctrl+Shift+F9")
        else:
            self.root.bind_all("<Control-Shift-F10>", lambda _event: self.toggle_edit_mode())
            self.root.bind_all("<Control-Shift-F9>", lambda _event: self._request_toggle_atc())

    def _request_disconnect_all(self):
        if callable(self.on_disconnect_all):
            self.on_disconnect_all()

    def _request_toggle_atc(self):
        if callable(self.on_toggle_atc):
            self.on_toggle_atc()

    def set_atc_active(self, active):
        self.atc_active = bool(active)
        self.atc_indicator.configure(
            text="ATC ACTIVE" if self.atc_active else "ATC OFF",
            fg=self.ACCENT if self.atc_active else self.MUTED
        )

    def show(self):
        self.visible = True
        self.overlay_window.deiconify()
        self._sync_screen_geometry()
        self._apply_edit_mode()

    def hide(self):
        self._stop_helmet()
        self.visible = False
        self.edit_mode = False
        self._drag.clear()
        self._resize.clear()
        for window in self._windows.values():
            window.withdraw()
        self.disconnect_window.withdraw()
        self.overlay_window.withdraw()

    def _poll_global_hotkey(self):
        if os.name != "nt" or self._hotkey_user32 is None:
            return
        ctrl = bool(self._hotkey_user32.GetAsyncKeyState(0x11) & 0x8000)
        shift = bool(self._hotkey_user32.GetAsyncKeyState(0x10) & 0x8000)
        edit_pressed = ctrl and shift and bool(self._hotkey_user32.GetAsyncKeyState(0x79) & 0x8000)
        atc_pressed = ctrl and shift and bool(self._hotkey_user32.GetAsyncKeyState(0x78) & 0x8000)
        if edit_pressed and not self._hotkey_down:
            self.toggle_edit_mode()
        if atc_pressed and not self._atc_hotkey_down:
            self._request_toggle_atc()
        self._hotkey_down = edit_pressed
        self._atc_hotkey_down = atc_pressed

    def toggle_edit_mode(self):
        if not self.visible:
            return
        self.edit_mode = not self.edit_mode
        self._apply_edit_mode()
        logger.info("FPS HUD edit mode %s",
                    "enabled" if self.edit_mode else "disabled")

    def _apply_edit_mode(self):
        if not self.visible:
            return
        if self.edit_mode:
            # In edit mode the fullscreen surface is a subtle translucent tint.
            try:
                self.overlay_window.wm_attributes("-transparentcolor", "")
                self.overlay_window.attributes("-alpha", 0.18)
            except tk.TclError:
                logger.exception("Could not apply edit-mode overlay tint")
            self.overlay_window.configure(bg=self.EDIT_TINT)
            self.overlay_window.deiconify()
            self.overlay_window.lift()
            self.overlay_window.focus_force()
        else:
            self.overlay_window.attributes("-alpha", 1.0)
            self.overlay_window.configure(bg=self.KEY_COLOR)
            try:
                self.overlay_window.wm_attributes(
                    "-transparentcolor", self.KEY_COLOR
                )
            except tk.TclError:
                logger.exception("Could not restore transparent overlay surface")

        for key in self.panel_visible:
            editbar = self._editbars[key]
            grip = self._grips[key]
            if self.edit_mode:
                if not editbar.winfo_manager():
                    editbar.pack(fill="x", before=self._anchors[key])
                grip.place(relx=1.0, rely=1.0, anchor="se", x=-3, y=-2)
            else:
                editbar.pack_forget()
                grip.place_forget()
            self._apply_panel_visibility(key)
            self._panel_window(key).attributes("-topmost", True)
            if self._panel_window(key).state() != "withdrawn":
                self._panel_window(key).lift()

        if self.edit_mode:
            self._position_disconnect_control()
            self.disconnect_window.deiconify()
            self.disconnect_window.lift()
        else:
            self._drag.clear()
            self._resize.clear()
            self.disconnect_window.withdraw()

    def set_context(self, in_game: bool, seated: bool):
        if not in_game:
            self._stop_helmet()
        elif self._helmet_monitor is None:
            self._helmet_monitor = HelmetMonitor()
        # Seat state comes only from explicit enter/leave-seat telemetry events.
        new_mode = "PILOT" if in_game and seated else "FPS"
        if new_mode != self.mode:
            self.mode = new_mode
            title = "FLIGHT MEMBERS" if self.mode == "PILOT" else "SQUAD MEMBERS"
            self.squad_editbar.winfo_children()[0].configure(text=title)
            self._squad_signature = None
            self._render_squad()
            self._apply_panel_visibility("survival")
            if self.edit_mode:
                self.disconnect_window.lift()

    def set_local_status(self, breathable=None, uec_balance=None):
        if breathable is True:
            self.atmosphere_label.configure(text="ATMOSPHERE: BREATHABLE", fg="#39d878")
        elif breathable is False:
            self.atmosphere_label.configure(text="ATMOSPHERE: UNBREATHABLE", fg=self.DOWNED)
        else:
            self.atmosphere_label.configure(text="ATMOSPHERE: UNKNOWN", fg=self.MUTED)
        self.uec_label.configure(
            text=f"UEC  {uec_balance:,}" if uec_balance is not None else "UEC  —",
            fg=self.TEXT if uec_balance is not None else self.MUTED,
        )

    def set_squad(self, members):
        incoming = list(members or [])
        signature = tuple((str(item.get("pilot") or "UNKNOWN"),
                           self._condition(item), self._member_metrics(item))
                          for item in incoming)
        if signature == self._squad_signature:
            return
        self.members = incoming
        self._squad_signature = signature
        self._render_squad()
    def set_waypoint(self, name=None, detail=None):
        self.waypoint_name.configure(
            text=(str(name).strip() if name else "NO ACTIVE WAYPOINT")
        )
        self.nav_note.configure(
            text=(str(detail).strip() if detail else "NAVIGATION DATA UNAVAILABLE")
        )

    def _condition(self, member):
        if member.get("in_game") is False:
            return "NOT IN GAME"
        telemetry = member.get("telemetry") or {}
        raw = member.get(
            "life_state",
            member.get("condition", telemetry.get("life_state", telemetry.get("condition")))
        )
        state = str(raw or "ACTIVE").strip().upper()
        if state in {"DEAD", "DIED"}:
            return "DEAD"
        if state in {"DOWNED", "INCAPACITATED", "UNCONSCIOUS"} and self.mode != "PILOT":
            return "DOWNED"
        return "ACTIVE"

    @staticmethod
    def _number(value):
        try:
            number = float(value)
            if number != number:
                return None
            return max(0.0, min(100.0, number))
        except (TypeError, ValueError):
            return None

    def _member_metrics(self, member):
        telemetry = member.get("telemetry") or {}
        vitals = telemetry.get("actor_vitals") or telemetry.get("vitals") or {}
        if self.mode == "PILOT":
            return (self._number(telemetry.get("hull_health")),
                    self._number(telemetry.get("shield_health")))
        return (self._number(vitals.get("HEALTH", vitals.get("health", telemetry.get("health")))),)

    def _render_squad(self):
        if not self.squad_window.winfo_exists():
            return
        for child in self.squad_frame.winfo_children():
            child.destroy()
        if not self.members:
            label = "NO FLIGHT TELEMETRY" if self.mode == "PILOT" else "NO SQUAD TELEMETRY"
            tk.Label(self.squad_frame, text=label, bg=self.KEY_COLOR, fg=self.MUTED,
                     font=("Consolas", 12, "bold"), anchor="w").pack(fill="x", padx=2, pady=2)
            return
        for index, member in enumerate(self.members):
            name = str(member.get("pilot") or "UNKNOWN")
            state = self._condition(member)
            metrics = self._member_metrics(member)
            puck = tk.Frame(self.squad_frame, bg=self.KEY_COLOR, bd=0, highlightthickness=0)
            puck.grid(row=index // 3, column=index % 3, sticky="n", padx=7, pady=7)
            puck.configure(width=150, height=48)
            puck.grid_propagate(False)
            # Member pucks are transparent HUD content, not cards: only
            # opaque foreground text, bars, and state indicators are drawn.
            name_color = self.DOWNED if state == "DOWNED" else (self.MUTED if state in {"DEAD", "NOT IN GAME"} else self.TEXT)
            name_label = tk.Label(puck, text=name, bg=self.KEY_COLOR, fg=name_color,
                                  font=("Bahnschrift", 10, "bold"), anchor="center")
            name_label.place(x=0, y=0, width=150, height=23)
            bar_y = 29
            if self.mode == "PILOT":
                hull, shield = metrics
                self._draw_health_bar(puck, 0, bar_y, hull, "#b8b8b8", state)
                self._draw_health_bar(puck, 0, bar_y + 9, shield, "#d0b600", state)
            else:
                health = metrics[0]
                self._draw_health_bar(puck, 0, bar_y + 4, health, self.ACCENT, state)
                if state == "DOWNED":
                    self._draw_ekg(puck, state)
                elif state == "DEAD":
                    tk.Label(puck, text="☠", bg=self.KEY_COLOR, fg="#c0c4c6",
                             font=("Segoe UI Symbol", 13, "bold")).place(x=125, y=0, width=25, height=23)
                elif state == "NOT IN GAME":
                    tk.Label(puck, text="OFFLINE", bg=self.KEY_COLOR, fg=self.MUTED,
                             font=("Consolas", 7, "bold")).place(x=100, y=0, width=50, height=23)
            if self.mode == "PILOT" and state == "DEAD":
                tk.Label(puck, text="☠", bg=self.KEY_COLOR, fg="#c0c4c6",
                         font=("Segoe UI Symbol", 13, "bold")).place(x=125, y=0, width=25, height=23)

    def _draw_health_bar(self, parent, x, y, value, color, state):
        width, height = 150, 6
        canvas = tk.Canvas(parent, width=width, height=height, bg=self.KEY_COLOR,
                           highlightthickness=0, bd=0)
        canvas.place(x=x, y=y, width=width, height=height)
        if state == "DEAD":
            return
        canvas.create_rectangle(0, 1, width, height - 1, fill="#3a3a3a", outline="")
        if value is not None and state != "NOT IN GAME":
            canvas.create_rectangle(0, 1, max(0, width * value / 100.0), height - 1,
                                    fill=(self.DOWNED if state == "DOWNED" else color), outline="")

    def _draw_ekg(self, parent, state):
        canvas = tk.Canvas(parent, width=150, height=17, bg=self.KEY_COLOR,
                           highlightthickness=0, bd=0)
        canvas.place(x=0, y=27, width=150, height=17)
        canvas.create_line(0,9,30,9,38,2,45,15,54,5,62,9,150,9,
                           fill=self.DOWNED, width=2, tags=("ekg",), smooth=True)
    def _stop_helmet(self):
        if self._helmet_monitor is not None:
            self._helmet_monitor.stop.set()
            self._helmet_monitor = None
            self._refresh_helmet()

    def _refresh_helmet(self):
        equipped = self._helmet_monitor.equipped if self._helmet_monitor else None
        if equipped is self._helmet_display:
            return
        if equipped is None:
            status, color = "UNAVAILABLE", self.MUTED
        elif equipped:
            status, color = "EQUIPPED", "#39d878"
        else:
            status, color = "NOT EQUIPPED", self.DOWNED
        self.helmet_label.configure(text=f"HELMET: {status}", fg=color)
        self._helmet_display = equipped
        logger.info("Survival overlay helmet status: %s", status)

    def _schedule_poll(self):
        if not self.overlay_window.winfo_exists():
            return
        try:
            self._refresh_helmet()
            self._poll_global_hotkey()
            self._sync_screen_geometry()
            self._pulse_phase = (self._pulse_phase + 1) % 8
            if self.mode == "FPS":
                for puck in self.squad_frame.winfo_children():
                    for child in puck.winfo_children():
                        if isinstance(child, tk.Canvas) and child.find_withtag("ekg"):
                            child.itemconfigure("ekg", width=4 if self._pulse_phase < 4 else 2)
            self.overlay_window.attributes("-topmost", True)
            for key in self.panel_visible:
                window = self._panel_window(key)
                if self.visible and window.state() != "withdrawn":
                    window.attributes("-topmost", True)
            if self.visible and self.edit_mode:
                self.disconnect_window.attributes("-topmost", True)
                self.disconnect_window.lift()
        except Exception:
            logger.exception("FPS HUD window poll failed")
        finally:
            if self.overlay_window.winfo_exists():
                self._poll_id = self.root.after(50, self._schedule_poll)

    def close(self):
        self._stop_helmet()
        self._save_layout()
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        for window in (*self._windows.values(), self.disconnect_window, self.overlay_window):
            if window.winfo_exists():
                window.destroy()
