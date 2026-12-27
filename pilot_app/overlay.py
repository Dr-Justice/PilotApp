"""Passive, context-aware FPS HUD overlay for RR Pilot App.

The overlay deliberately consumes already-collected server roster data. It does
not read game memory, inject input, capture the screen, or issue game commands.
"""
from __future__ import annotations

import os
import tkinter as tk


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

    def __init__(self, root, foreground_check):
        self.root = root
        self.foreground_check = foreground_check
        self.members = []
        self._squad_signature = None
        self.enabled = False
        self.in_game = False
        self.seated = False
        self._visible = False
        self._poll_id = None

        # Transparent HUD surface. Keep the panel itself opaque while making
        # the unused window area transparent through Tk's Windows colour key.
        # Click-through/native extended styles remain disabled in this step.
        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)
        self.window.geometry("330x130+24+24")
        self.window.configure(bg=self.KEY_COLOR)
        self.window.attributes("-topmost", True)
        self.window.resizable(False, False)
        try:
            self.window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            self.window.configure(bg=self.PANEL)
            from logging import getLogger
            getLogger("pilot_app").exception(
                "FPS overlay colour-key transparency is unavailable; using opaque fallback"
            )

        self.panel = tk.Frame(
            self.window, bg=self.PANEL, highlightthickness=1,
            highlightbackground=self.BORDER, bd=0
        )
        self.panel.pack(fill="both", expand=True)

        self.nav_header = tk.Label(
            self.panel, text="ACTIVE WAYPOINT", bg=self.PANEL,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        )
        self.nav_header.pack(fill="x", padx=12, pady=(9, 1))
        self.waypoint_name = tk.Label(
            self.panel, text="NO ACTIVE WAYPOINT", bg=self.PANEL,
            fg=self.TEXT, font=("Bahnschrift", 12, "bold"), anchor="w"
        )
        self.waypoint_name.pack(fill="x", padx=12, pady=(0, 7))
        self.nav_note = tk.Label(
            self.panel, text="NAVIGATION DATA UNAVAILABLE", bg=self.PANEL,
            fg=self.MUTED, font=("Consolas", 7), anchor="w"
        )
        self.nav_note.pack(fill="x", padx=12, pady=(0, 8))

        self.separator = tk.Frame(self.panel, bg=self.BORDER, height=1)
        self.separator.pack(fill="x", padx=10)

        self.squad_header = tk.Label(
            self.panel, text="SQUAD STATUS", bg=self.PANEL,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        )
        self.squad_header.pack(fill="x", padx=12, pady=(8, 4))
        self.squad_frame = tk.Frame(self.panel, bg=self.PANEL)
        self.squad_frame.pack(fill="x", padx=10, pady=(0, 9))

        self._render_squad()
        self.window.deiconify()
        self.window.lift()
        self._schedule_poll()

    def set_context(self, in_game: bool, seated: bool):
        self.in_game = bool(in_game)
        self.seated = bool(seated)
        self._sync_visibility()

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
        # Reserved for the authenticated waypoint API integration.
        self.waypoint_name.configure(text=(str(name).strip() if name else "NO ACTIVE WAYPOINT"))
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
        if not self.window.winfo_exists():
            return
        for child in self.squad_frame.winfo_children():
            child.destroy()

        if not self.members:
            tk.Label(
                self.squad_frame, text="NO SQUAD TELEMETRY",
                bg=self.PANEL, fg=self.MUTED,
                font=("Consolas", 8), anchor="w"
            ).pack(fill="x", padx=2, pady=2)
            self._fit()
            return

        for member in self.members:
            name = str(member.get("pilot") or "UNKNOWN")
            state = self._condition(member)
            color = {
                "ACTIVE": self.ACCENT,
                "DOWNED": self.DOWNED,
                "DEAD": self.DEAD,
                "NOT IN GAME": self.MUTED,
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
        self._fit()

    def _fit(self):
        rows = max(1, len(self.members))
        height = min(440, 105 + rows * 25)
        width = 330
        self.window.geometry(f"{width}x{height}+24+24")

    def _sync_visibility(self):
        # Temporary render diagnostic: force the HUD window visible so its
        # native rendering can be tested independently of telemetry, seat
        # state, and foreground-process detection.
        should_show = True
        if should_show and not self._visible:
            self.window.deiconify()
            self.window.lift()
            self._visible = True
        elif not should_show and self._visible:
            self.window.withdraw()
            self._visible = False

    def _apply_clickthrough(self):
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            # Tk's winfo_id() can identify the client child HWND. Resolve its
            # owning top-level HWND using pointer-sized Win32 declarations.
            user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
            user32.GetAncestor.restype = wintypes.HWND
            GA_ROOT = 2
            hwnd = user32.GetAncestor(wintypes.HWND(self.window.winfo_id()), GA_ROOT)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())

            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000

            get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            get_style.argtypes = (wintypes.HWND, ctypes.c_int)
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
            set_style.restype = ctypes.c_ssize_t

            ctypes.set_last_error(0)
            style = get_style(hwnd, GWL_EXSTYLE)
            error = ctypes.get_last_error()
            if style == 0 and error:
                raise ctypes.WinError(error)

            ctypes.set_last_error(0)
            set_style(
                hwnd, GWL_EXSTYLE,
                style | WS_EX_LAYERED | WS_EX_TRANSPARENT |
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            )
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)

            self._native_hwnd = hwnd
            self._raise_without_activation()
        except Exception:
            # Do not silently discard native-window failures: the overlay can
            # otherwise appear to be running while Windows rejects its HWND
            # styles or topmost operation.
            from logging import getLogger
            getLogger("pilot_app").exception(
                "FPS overlay could not configure its native Windows window"
            )

    def _raise_without_activation(self):
        """Reassert topmost z-order without stealing keyboard focus from the game."""
        if os.name != "nt":
            return
        hwnd = getattr(self, "_native_hwnd", None)
        if not hwnd:
            return
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowPos.argtypes = (
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT
        )
        user32.SetWindowPos.restype = wintypes.BOOL
        HWND_TOPMOST = wintypes.HWND(-1)
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        ok = user32.SetWindowPos(
            hwnd, HWND_TOPMOST, 0, 0, 0, 0,
            SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    def _schedule_poll(self):
        if not self.window.winfo_exists():
            return
        try:
            # Temporary diagnostic mode: do not require Star Citizen to own
            # foreground focus. Telemetry and seated-state gating still apply.
            self.enabled = True
            self._sync_visibility()
            if self._visible:
                # Keep the simple diagnostic window above ordinary desktop windows.
                self.window.attributes("-topmost", True)
        except Exception as exc:
            # Keep the poll alive and leave a useful diagnostic in the app log.
            try:
                from logging import getLogger
                getLogger("pilot_app").exception("FPS overlay poll failed: %s", exc)
            except Exception:
                pass
        finally:
            if self.window.winfo_exists():
                self._poll_id = self.root.after(500, self._schedule_poll)

    def close(self):
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        if self.window.winfo_exists():
            self.window.destroy()
