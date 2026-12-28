"""Fullscreen transparent FPS overlay with independently editable HUD panels."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import sys
import tkinter as tk
from pathlib import Path
from logging import getLogger

logger = getLogger("pilot_app")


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

    def __init__(self, root, foreground_check=None):
        self.root = root
        self.foreground_check = foreground_check
        self.members = []
        self._squad_signature = None
        self.mode = "FPS"
        self._pulse_phase = 0
        self.edit_mode = False
        self._poll_id = None
        self._hotkey_user32 = None
        self._hotkey_down = False
        self._drag = {}
        self._resize = {}
        self.panel_visible = {"waypoint": True, "squad": True}
        self.squad_transparent = False
        self._layout_path = self._get_layout_path()
        self._saved_layout = self._load_layout()

        # One fullscreen, borderless overlay surface. It is colour-key
        # transparent outside edit mode and lightly tinted while editing.
        self.overlay_window = tk.Toplevel(root)
        self.overlay_window.withdraw()
        self.overlay_window.overrideredirect(True)
        self.overlay_window.geometry(
            f"{self.overlay_window.winfo_screenwidth()}x"
            f"{self.overlay_window.winfo_screenheight()}+0+0"
        )
        self.overlay_window.configure(bg=self.KEY_COLOR)
        self.overlay_window.attributes("-topmost", True)
        try:
            self.overlay_window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            logger.exception("Fullscreen overlay colour-key transparency unavailable")

        # The two content surfaces are independent borderless owned windows.
        # They remain separate so each can be positioned and scaled freely.
        self.waypoint_window = self._create_panel_window(
            "waypoint", self._saved_geometry("waypoint", "330x105+24+24")
        )
        self.squad_window = self._create_panel_window(
            "squad", self._saved_geometry("squad", "330x150+24+145")
        )

        self.waypoint_surface_window = self._create_surface_window(self.waypoint_window.winfo_geometry())
        self.squad_surface_window = self._create_surface_window(self.squad_window.winfo_geometry())
        self.waypoint_surface = self._make_translucent_surface(self.waypoint_surface_window)
        self.squad_surface = self._make_translucent_surface(self.squad_surface_window)
        self._surface_bitmaps = {}

        self.waypoint_panel = tk.Frame(
            self.waypoint_window, bg=self.KEY_COLOR,
            highlightthickness=0, bd=0
        )
        self.waypoint_panel.pack(fill="both", expand=True)
        self.waypoint_editbar = self._make_editbar(
            self.waypoint_panel, "waypoint", "WAYPOINT"
        )
        self.waypoint_heading = tk.Label(
            self.waypoint_panel, text="ACTIVE WAYPOINT", bg=self.KEY_COLOR,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        )
        self.waypoint_heading.pack(fill="x", padx=12, pady=(9, 1))
        self.waypoint_name = tk.Label(
            self.waypoint_panel, text="NO ACTIVE WAYPOINT", bg=self.KEY_COLOR,
            fg=self.TEXT, font=("Bahnschrift", 12, "bold"), anchor="w"
        )
        self.waypoint_name.pack(fill="x", padx=12, pady=(0, 7))
        self.nav_note = tk.Label(
            self.waypoint_panel, text="NAVIGATION DATA UNAVAILABLE",
            bg=self.KEY_COLOR, fg=self.MUTED, font=("Consolas", 7), anchor="w"
        )
        self.nav_note.pack(fill="x", padx=12, pady=(0, 8))
        self.waypoint_resize = self._make_resize_grip(
            self.waypoint_panel, "waypoint"
        )
        self.waypoint_editbar.pack_forget()
        self.waypoint_resize.place_forget()

        self.squad_panel = tk.Frame(
            self.squad_window, bg=self.KEY_COLOR,
            highlightthickness=1, highlightbackground=self.BORDER, bd=0
        )
        self.squad_panel.pack(fill="both", expand=True)
        self.squad_editbar = self._make_editbar(
            self.squad_panel, "squad", "SQUAD STATUS"
        )
        self.squad_title = tk.Label(
            self.squad_panel, text="SQUAD STATUS", bg=self.KEY_COLOR,
            fg=self.ACCENT, font=("Consolas", 8, "bold"), anchor="w"
        )
        self.squad_title.pack(fill="x", padx=12, pady=(8, 4))
        self.squad_frame = tk.Frame(self.squad_panel, bg=self.KEY_COLOR)
        self.squad_frame.pack(fill="both", expand=True, padx=10, pady=(0, 9))
        self.squad_resize = self._make_resize_grip(self.squad_panel, "squad")
        self.squad_editbar.pack_forget()
        self.squad_resize.place_forget()
        self._apply_squad_transparency()

        self._render_squad()
        self.overlay_window.deiconify()
        self.waypoint_window.deiconify()
        self.squad_window.deiconify()
        self._register_global_hotkey()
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
                for key in ("waypoint", "squad"):
                    value = visible.get(key)
                    if isinstance(value, bool):
                        self.panel_visible[key] = value
            transparent = data.get("squad_transparent")
            if isinstance(transparent, bool):
                self.squad_transparent = transparent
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
        import re
        if re.fullmatch(r"\d+x\d+[+-]\d+[+-]\d+", geometry):
            return geometry
        return default

    def _save_layout(self):
        try:
            panels = {
                "waypoint": {"geometry": self.waypoint_window.winfo_geometry()},
                "squad": {"geometry": self.squad_window.winfo_geometry()},
            }
            data = {
                "panels": panels,
                "visible": dict(self.panel_visible),
                "squad_transparent": self.squad_transparent,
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
        window.geometry(geometry)
        window.minsize(190, 75)
        window.configure(bg=self.PANEL)
        try:
            # Child surfaces use KEY_COLOR as their transparent canvas base;
            # the rounded stippled fills and foreground widgets remain visible.
            window.wm_attributes("-transparentcolor", self.KEY_COLOR)
        except tk.TclError:
            logger.exception("%s panel colour-key transparency unavailable", key)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        return window

    def _create_surface_window(self, geometry):
        window = tk.Toplevel(self.overlay_window)
        window.withdraw()
        window.overrideredirect(True)
        window.geometry(geometry)
        window.configure(bg=self.KEY_COLOR)
        window.attributes("-topmost", True)
        if os.name != "nt":
            try:
                window.attributes("-alpha", 0.40)
                window.wm_attributes("-transparentcolor", self.KEY_COLOR)
            except tk.TclError:
                logger.exception("Could not configure translucent HUD surface")
        return window

    def _set_layered_alpha_and_colorkey(self, window, opacity):
        """Paint a per-pixel-alpha rounded surface using UpdateLayeredWindow."""
        if os.name != "nt":
            return
        window.update_idletasks()
        hwnd = int(window.wm_frame(), 0)
        width = max(1, window.winfo_width())
        height = max(1, window.winfo_height())
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]
        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 1)]
        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
        class SIZE(ctypes.Structure):
            _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]
        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", wintypes.BYTE), ("BlendFlags", wintypes.BYTE),
                        ("SourceConstantAlpha", wintypes.BYTE), ("AlphaFormat", wintypes.BYTE)]
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        get_style = user32.GetWindowLongW
        get_style.argtypes = (wintypes.HWND, ctypes.c_int)
        get_style.restype = wintypes.LONG
        set_style = user32.SetWindowLongW
        set_style.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LONG)
        set_style.restype = wintypes.LONG
        set_style(hwnd, -20, get_style(hwnd, -20) | 0x00080000)
        info = BITMAPINFO()
        info.bmiHeader = BITMAPINFOHEADER(
            ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0,
            width * height * 4, 0, 0, 0, 0
        )
        user32.GetDC.argtypes = (wintypes.HWND,)
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
        user32.ReleaseDC.restype = ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateDIBSection.argtypes = (
            wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD
        )
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = (wintypes.HDC,)
        gdi32.DeleteDC.restype = wintypes.BOOL
        screen_dc = user32.GetDC(None)
        memory_dc = gdi32.CreateCompatibleDC(screen_dc)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            memory_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0
        )
        if not bitmap or not bits.value:
            gdi32.DeleteDC(memory_dc)
            user32.ReleaseDC(None, screen_dc)
            raise ctypes.WinError(ctypes.get_last_error())
        previous = gdi32.SelectObject(memory_dc, bitmap)
        pixels = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        alpha = round(255 * opacity)
        panel = tuple(round(channel * alpha / 255) for channel in (23, 23, 23))
        border_alpha = alpha
        border = tuple(round(channel * border_alpha / 255) for channel in (85, 85, 85))
        radius = min(10, width // 2, height // 2)
        border_width = 1.0
        for y in range(height):
            for x in range(width):
                nearest_x = min(max(x + 0.5, radius), width - radius)
                nearest_y = min(max(y + 0.5, radius), height - radius)
                distance = ((x + 0.5 - nearest_x) ** 2 + (y + 0.5 - nearest_y) ** 2) ** 0.5
                edge_distance = radius - distance
                if edge_distance < -0.5:
                    continue
                is_border = (x < 1 or y < 1 or x >= width - 1 or y >= height - 1
                             or edge_distance < border_width)
                color = border if is_border else panel
                a = border_alpha if is_border else alpha
                i = (y * width + x) * 4
                pixels[i] = color[2]
                pixels[i + 1] = color[1]
                pixels[i + 2] = color[0]
                pixels[i + 3] = a
        destination = POINT(window.winfo_rootx(), window.winfo_rooty())
        source = POINT(0, 0)
        size = SIZE(width, height)
        blend = BLENDFUNCTION(0, 0, 255, 1)
        update = user32.UpdateLayeredWindow
        update.argtypes = (wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT),
                           ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(POINT),
                           wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
        update.restype = wintypes.BOOL
        ok = update(hwnd, screen_dc, ctypes.byref(destination), ctypes.byref(size),
                    memory_dc, ctypes.byref(source), 0, ctypes.byref(blend), 0x00000002)
        gdi32.SelectObject(memory_dc, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(None, screen_dc)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        logger.debug("Painted per-pixel-alpha HUD surface hwnd=%s size=%sx%s", hwnd, width, height)

    def _make_translucent_surface(self, parent, radius=10):
        if os.name == "nt":
            return None
        import math
        canvas = tk.Canvas(parent, bg=self.KEY_COLOR, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        def redraw(_event=None):
            canvas.delete("surface")
            width = max(1, canvas.winfo_width())
            height = max(1, canvas.winfo_height())
            r = max(1, min(radius, width // 2, height // 2))
            points = []
            for cx, cy, angle0 in ((r,r,180),(width-r,r,270),(width-r,height-r,0),(r,height-r,90)):
                for step in range(13):
                    angle = math.radians(angle0 + step * 90 / 12)
                    points.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
            canvas.create_polygon(points, fill=self.PANEL, outline=self.BORDER, width=1, tags=("surface",))
        canvas.bind("<Configure>", redraw)
        redraw()
        return canvas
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
        if key == "squad":
            background = tk.Button(
                bar, text="BG: OFF", command=self._toggle_squad_transparency,
                bg="#353535", fg=self.TEXT, activebackground="#454545",
                activeforeground=self.TEXT, relief="flat", bd=0,
                font=("Consolas", 7, "bold"), padx=7, pady=1
            )
            background.pack(side="right", padx=(2, 2), pady=3)
            bar._background_button = background
        return bar

    def _make_resize_grip(self, parent, key):
        grip = tk.Label(
            parent, text="◢", bg=self.PANEL, fg=self.ACCENT,
            font=("Segoe UI Symbol", 12), cursor="size_nw_se"
        )
        grip.place(relx=1.0, rely=1.0, anchor="se", x=-3, y=-2)
        grip.bind("<ButtonPress-1>", lambda e, k=key: self._start_resize(e, k))
        grip.bind("<B1-Motion>", lambda e, k=key: self._resize_window(e, k))
        grip.bind("<ButtonRelease-1>", lambda e: self._stop_resize(e))
        return grip

    def _panel_window(self, key):
        return self.waypoint_window if key == "waypoint" else self.squad_window

    def _surface_window(self, key):
        return self.waypoint_surface_window if key == "waypoint" else self.squad_surface_window

    def _start_drag(self, event, key):
        window = self._panel_window(key)
        self._drag[key] = (event.x_root - window.winfo_x(),
                           event.y_root - window.winfo_y())

    def _drag_window(self, event, key):
        if key not in self._drag:
            return
        dx, dy = self._drag[key]
        window = self._panel_window(key)
        window.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")
        surface = self._surface_window(key)
        surface.geometry(window.winfo_geometry())
        if os.name == "nt" and surface.state() != "withdrawn":
            try:
                self._set_layered_alpha_and_colorkey(surface, 0.40)
            except Exception:
                logger.exception("Could not repaint %s surface while moving", key)

    def _stop_drag(self, _event):
        self._drag.clear()
        self._save_layout()

    def _start_resize(self, event, key):
        window = self._panel_window(key)
        self._resize[key] = (
            event.x_root, event.y_root, window.winfo_width(),
            window.winfo_height()
        )

    def _resize_window(self, event, key):
        if key not in self._resize:
            return
        sx, sy, sw, sh = self._resize[key]
        width = max(190, sw + event.x_root - sx)
        height = max(75, sh + event.y_root - sy)
        window = self._panel_window(key)
        window.geometry(f"{width}x{height}+{window.winfo_x()}+{window.winfo_y()}")
        surface = self._surface_window(key)
        surface.geometry(window.winfo_geometry())
        if os.name == "nt" and surface.state() != "withdrawn":
            try:
                self._set_layered_alpha_and_colorkey(surface, 0.40)
            except Exception:
                logger.exception("Could not repaint %s surface while moving", key)

    def _stop_resize(self, _event):
        self._resize.clear()
        self._save_layout()

    def _toggle_squad_transparency(self):
        self.squad_transparent = not self.squad_transparent
        self._apply_squad_transparency()
        self._save_layout()

    def _apply_squad_transparency(self):
        self.squad_panel.configure(bg=self.KEY_COLOR, highlightthickness=0)
        self.squad_title.configure(bg=self.KEY_COLOR)
        self.squad_frame.configure(bg=self.KEY_COLOR)
        if self.squad_transparent:
            self.squad_surface_window.withdraw()
        else:
            self.squad_surface_window.deiconify()
            self.squad_surface_window.update_idletasks()
            if os.name == "nt":
                try:
                    self._set_layered_alpha_and_colorkey(self.squad_surface_window, 0.40)
                except Exception:
                    logger.exception("Could not paint Squad Section surface")
            self.squad_surface_window.lower(self.squad_window)
        self.squad_editbar._background_button.configure(
            text="BG: OFF" if self.squad_transparent else "BG: ON"
        )
    def _toggle_panel(self, key):
        self.panel_visible[key] = not self.panel_visible[key]
        self._apply_panel_visibility(key)
        self._save_layout()

    def _apply_panel_visibility(self, key):
        window = self._panel_window(key)
        visible = self.panel_visible[key]
        surface = self._surface_window(key)
        if self.edit_mode or visible:
            window.deiconify()
            window.attributes("-alpha", 1.0 if visible else 0.70)
            if key == "waypoint" or not self.squad_transparent:
                surface.deiconify()
                surface.update_idletasks()
                if os.name == "nt":
                    try:
                        self._set_layered_alpha_and_colorkey(surface, 0.40)
                    except Exception:
                        logger.exception("Could not paint %s surface", key)
                surface.lower(window)
        else:
            window.withdraw()
            surface.withdraw()

        bar = self.waypoint_editbar if key == "waypoint" else self.squad_editbar
        bar._visibility_button.configure(text="HIDE" if visible else "SHOW")

    def _register_global_hotkey(self):
        if os.name == "nt":
            self._hotkey_user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._hotkey_user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
            self._hotkey_user32.GetAsyncKeyState.restype = ctypes.c_short
            logger.info("Global FPS HUD edit hotkey: Ctrl+Shift+F10")
        else:
            self.root.bind_all(
                "<Control-Shift-F10>",
                lambda _event: self.toggle_edit_mode()
            )

    def _poll_global_hotkey(self):
        if os.name != "nt" or self._hotkey_user32 is None:
            return
        pressed = all(
            self._hotkey_user32.GetAsyncKeyState(key) & 0x8000
            for key in (0x11, 0x10, 0x79)
        )
        if pressed and not self._hotkey_down:
            self.toggle_edit_mode()
        self._hotkey_down = bool(pressed)

    def toggle_edit_mode(self):
        self.edit_mode = not self.edit_mode
        self._apply_edit_mode()
        logger.info("FPS HUD edit mode %s",
                    "enabled" if self.edit_mode else "disabled")

    def _apply_edit_mode(self):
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

        for key in ("waypoint", "squad"):
            editbar = self.waypoint_editbar if key == "waypoint" else self.squad_editbar
            grip = self.waypoint_resize if key == "waypoint" else self.squad_resize
            if self.edit_mode:
                if not editbar.winfo_manager():
                    # Use stable content widgets as insertion anchors. The
                    # waypoint surface canvas changed the child index order;
                    # relying on child [1] attempted to pack the editbar
                    # before itself and aborted the rest of edit-mode setup.
                    anchor = self.waypoint_heading if key == "waypoint" else self.squad_title
                    editbar.pack(fill="x", before=anchor)
                grip.place(relx=1.0, rely=1.0, anchor="se", x=-3, y=-2)
            else:
                editbar.pack_forget()
                grip.place_forget()
            self._apply_panel_visibility(key)
            self._surface_window(key).attributes("-topmost", True)
            self._surface_window(key).lower(self._panel_window(key))
            self._panel_window(key).attributes("-topmost", True)
            self._panel_window(key).lift()

    def set_context(self, in_game: bool, seated: bool):
        # Seat state comes only from explicit enter/leave-seat telemetry events.
        new_mode = "PILOT" if in_game and seated else "FPS"
        if new_mode != self.mode:
            self.mode = new_mode
            title = "FLIGHT MEMBERS" if self.mode == "PILOT" else "SQUAD MEMBERS"
            self.squad_editbar.winfo_children()[0].configure(text=title)
            self.squad_title.configure(text=title)
            self._squad_signature = None
            self._render_squad()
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
            tk.Label(self.squad_frame, text=label, bg=(self.KEY_COLOR if self.squad_transparent else self.PANEL), fg=self.MUTED,
                     font=("Consolas", 8), anchor="w").pack(fill="x", padx=2, pady=2)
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
                                  font=("Bahnschrift", 9, "bold"), anchor="center")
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
    def _schedule_poll(self):
        if not self.overlay_window.winfo_exists():
            return
        try:
            self._poll_global_hotkey()
            self._pulse_phase = (self._pulse_phase + 1) % 8
            if self.mode == "FPS":
                for puck in self.squad_frame.winfo_children():
                    for child in puck.winfo_children():
                        if isinstance(child, tk.Canvas) and child.find_withtag("ekg"):
                            child.itemconfigure("ekg", width=4 if self._pulse_phase < 4 else 2)
            self.overlay_window.attributes("-topmost", True)
            for key in ("waypoint", "squad"):
                window = self._panel_window(key)
                if self.edit_mode or self.panel_visible[key]:
                    window.attributes("-topmost", True)
        except Exception:
            logger.exception("FPS HUD window poll failed")
        finally:
            if self.overlay_window.winfo_exists():
                self._poll_id = self.root.after(50, self._schedule_poll)

    def close(self):
        self._save_layout()
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        for window in (
            self.waypoint_surface_window, self.squad_surface_window,
            self.waypoint_window, self.squad_window, self.overlay_window
        ):
            if window.winfo_exists():
                window.destroy()
