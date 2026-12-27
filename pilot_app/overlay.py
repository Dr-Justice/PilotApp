"""Movable, independently scalable FPS HUD panels for RR Pilot App."""
from __future__ import annotations

import ctypes
import os
import tkinter as tk
from logging import getLogger

logger = getLogger("pilot_app")


class FPSOverlay:
    KEY_COLOR = "#010203"
    PANEL = "#08131b"
    PANEL_ALT = "#0b1b25"
    BORDER = "#245064"
    TEXT = "#d9edf2"
    MUTED = "#78929d"
    ACCENT = "#70e0ce"
    DOWNED = "#ff5967"
    DEAD = "#aeb4b7"

    # Global Windows hotkey: Ctrl+Shift+F10.
    HOTKEY_ID = 0x5252
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    VK_F10 = 0x79
    WM_HOTKEY = 0x0312
    PM_REMOVE = 0x0001

    def __init__(self, root, foreground_check=None):
        self.root = root
        self.foreground_check = foreground_check
        self.members = []
        self._squad_signature = None
        self.edit_mode = False
        self._poll_id = None
        self._hotkey_registered = False
        self._hotkey_user32 = None
        self._windows = []
        self._geometries = {}

        self.waypoint_window = self._create_panel_window(
            "waypoint", "RR Waypoint HUD", "330x105+24+24"
        )
        self.squad_window = self._create_panel_window(
            "squad", "RR Squad HUD", "330x150+24+145"
        )

        self.waypoint_panel = tk.Frame(
            self.waypoint_window, bg=self.PANEL,
            highlightthickness=1, highlightbackground=self.BORDER, bd=0
        )
        self.waypoint_panel.pack(fill="both", expand=True)
        tk.Label(
            self.waypoint_panel, text="ACTIVE WAYPOINT", bg=self.PANEL,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        ).pack(fill="x", padx=12, pady=(9, 1))
        self.waypoint_name = tk.Label(
            self.waypoint_panel, text="NO ACTIVE WAYPOINT", bg=self.PANEL,
            fg=self.TEXT, font=("Bahnschrift", 12, "bold"), anchor="w"
        )
        self.waypoint_name.pack(fill="x", padx=12, pady=(0, 7))
        self.nav_note = tk.Label(
            self.waypoint_panel, text="NAVIGATION DATA UNAVAILABLE",
            bg=self.PANEL, fg=self.MUTED, font=("Consolas", 7), anchor="w"
        )
        self.nav_note.pack(fill="x", padx=12, pady=(0, 8))

        self.squad_panel = tk.Frame(
            self.squad_window, bg=self.PANEL,
            highlightthickness=1, highlightbackground=self.BORDER, bd=0
        )
        self.squad_panel.pack(fill="both", expand=True)
        tk.Label(
            self.squad_panel, text="SQUAD STATUS", bg=self.PANEL,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        ).pack(fill="x", padx=12, pady=(8, 4))
        self.squad_frame = tk.Frame(self.squad_panel, bg=self.PANEL)
        self.squad_frame.pack(fill="both", expand=True, padx=10, pady=(0, 9))

        self._render_squad()
        for window in self._windows:
            window.deiconify()
            window.lift()
        self._register_global_hotkey()
        self._schedule_poll()

    def _create_panel_window(self, key, title, geometry):
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.overrideredirect(True)
        window.title(title)
        window.geometry(geometry)
        window.minsize(190, 65)
        window.configure(bg=self.KEY_COLOR)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        try:
            window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            # Preserve legibility if colour-key transparency is unavailable.
            window.configure(bg=self.PANEL)
            logger.exception("Colour-key transparency unavailable for %s HUD", key)
        self._windows.append(window)
        self._geometries[key] = geometry
        return window

    def _register_global_hotkey(self):
        if os.name != "nt":
            # Fallback is application-local on non-Windows platforms.
            self.root.bind_all("<Control-Shift-F10>", lambda _event: self.toggle_edit_mode())
            logger.info("FPS HUD edit hotkey is application-local: Ctrl+Shift+F10")
            return
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterHotKey.argtypes = (
                ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint
            )
            user32.RegisterHotKey.restype = ctypes.c_int
            ok = user32.RegisterHotKey(
                None, self.HOTKEY_ID,
                self.MOD_CONTROL | self.MOD_SHIFT, self.VK_F10
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            self._hotkey_user32 = user32
            self._hotkey_registered = True
            logger.info("Registered global FPS HUD edit hotkey: Ctrl+Shift+F10")
        except Exception:
            logger.exception("Could not register global FPS HUD edit hotkey")

    def _poll_global_hotkey(self):
        if not self._hotkey_registered:
            return
        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint), ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]
        msg = MSG()
        self._hotkey_user32.PeekMessageW.argtypes = (
            ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_uint, ctypes.c_uint
        )
        self._hotkey_user32.PeekMessageW.restype = ctypes.c_int
        while self._hotkey_user32.PeekMessageW(
            ctypes.byref(msg), None, self.WM_HOTKEY, self.WM_HOTKEY, self.PM_REMOVE
        ):
            if msg.wParam == self.HOTKEY_ID:
                self.toggle_edit_mode()

    def toggle_edit_mode(self):
        self.edit_mode = not self.edit_mode
        for window in self._windows:
            key = "waypoint" if window is self.waypoint_window else "squad"
            if self.edit_mode:
                self._geometries[key] = window.geometry()
                window.overrideredirect(False)
                window.title(
                    "RR Waypoint HUD — EDIT MODE" if key == "waypoint"
                    else "RR Squad HUD — EDIT MODE"
                )
                window.resizable(True, True)
                window.minsize(190, 65)
                window.attributes("-topmost", True)
                window.lift()
            else:
                self._geometries[key] = window.geometry()
                window.overrideredirect(True)
                window.title("RR Waypoint HUD" if key == "waypoint" else "RR Squad HUD")
                window.resizable(False, False)
                window.geometry(self._geometries[key])
                window.attributes("-topmost", True)
                window.lift()
        logger.info("FPS HUD edit mode %s", "enabled" if self.edit_mode else "disabled")

    def set_context(self, in_game: bool, seated: bool):
        # Visibility is intentionally forced during this rendering milestone.
        return

    def set_squad(self, members):
        incoming = list(members or [])
        signature = tuple(
            (str(item.get("pilot") or "UNKNOWN"), self._condition(item))
            for item in incoming
        )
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

    @staticmethod
    def _condition(member):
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
        if state in {"DOWNED", "INCAPACITATED", "UNCONSCIOUS"}:
            return "DOWNED"
        return "ACTIVE"

    def _render_squad(self):
        if not self.squad_window.winfo_exists():
            return
        for child in self.squad_frame.winfo_children():
            child.destroy()
        if not self.members:
            tk.Label(
                self.squad_frame, text="NO SQUAD TELEMETRY",
                bg=self.PANEL, fg=self.MUTED,
                font=("Consolas", 8), anchor="w"
            ).pack(fill="x", padx=2, pady=2)
            return
        for member in self.members:
            name = str(member.get("pilot") or "UNKNOWN")
            state = self._condition(member)
            color = {
                "ACTIVE": self.ACCENT, "DOWNED": self.DOWNED,
                "DEAD": self.DEAD, "NOT IN GAME": self.MUTED,
            }[state]
            row = tk.Frame(self.squad_frame, bg=self.PANEL_ALT)
            row.pack(fill="x", pady=2)
            tk.Label(
                row, text=name, bg=self.PANEL_ALT, fg=self.TEXT,
                font=("Bahnschrift", 9, "bold"), anchor="w"
            ).pack(side="left", fill="x", expand=True, padx=(7, 4), pady=4)
            tk.Label(
                row, text=state, bg=self.PANEL_ALT, fg=color,
                font=("Consolas", 8, "bold"), anchor="e"
            ).pack(side="right", padx=(4, 7), pady=4)

    def _schedule_poll(self):
        if not self.waypoint_window.winfo_exists():
            return
        try:
            self._poll_global_hotkey()
            for window in self._windows:
                window.attributes("-topmost", True)
                if not self.edit_mode:
                    window.overrideredirect(True)
        except Exception:
            logger.exception("FPS HUD window poll failed")
        finally:
            if self.waypoint_window.winfo_exists():
                self._poll_id = self.root.after(50, self._schedule_poll)

    def close(self):
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        if self._hotkey_registered:
            try:
                self._hotkey_user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                logger.exception("Could not unregister FPS HUD edit hotkey")
            self._hotkey_registered = False
        for window in self._windows:
            if window.winfo_exists():
                window.destroy()
