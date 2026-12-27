"""Minimal FPS HUD overlay for RR Pilot App.

The overlay consumes existing server roster data. It does not inject into the
game, read game memory, or synthesize keyboard/mouse input.
"""
from __future__ import annotations

import tkinter as tk


class FPSOverlay:
    def __init__(self, root, foreground_check, colors=None):
        self.root = root
        self.foreground_check = foreground_check
        self.colors = colors or {}
        self.members = []
        self.group_enabled = True
        self.fps_context = False
        self._last_foreground = None
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title("RR Operations — FPS HUD")
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        try:
            self.window.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        self.window.configure(bg="#071017")
        self.window.geometry("360x300+30+100")
        self._build()
        self.window.bind("<Escape>", lambda _e: self.hide())
        self.window.after(500, self._poll_visibility)

    def _build(self):
        outer = tk.Frame(self.window, bg="#071017", highlightthickness=1,
                         highlightbackground="#347783", padx=12, pady=10)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg="#071017")
        header.pack(fill="x")
        tk.Label(header, text="RR // MARINE HUD", bg="#071017", fg="#9BE8E0",
                 font=("Consolas", 10, "bold")).pack(side="left")
        tk.Label(header, text="FPS", bg="#071017", fg="#61D6C7",
                 font=("Consolas", 9, "bold")).pack(side="right")

        nav = tk.Frame(outer, bg="#0D202A", padx=9, pady=8,
                       highlightthickness=1, highlightbackground="#254B58")
        nav.pack(fill="x", pady=(9, 10))
        tk.Label(nav, text="ACTIVE WAYPOINT", bg="#0D202A", fg="#7E9CA6",
                 font=("Consolas", 8, "bold")).pack(anchor="w")
        self.waypoint_name = tk.Label(nav, text="NO ACTIVE WAYPOINT",
                                      bg="#0D202A", fg="#E6F4F5",
                                      font=("Bahnschrift", 11, "bold"))
        self.waypoint_name.pack(anchor="w", pady=(3, 0))
        tk.Label(nav, text="3D GUIDANCE UNAVAILABLE — POSITION / ORIENTATION DATA REQUIRED",
                 bg="#0D202A", fg="#D5A65A", font=("Consolas", 7),
                 wraplength=315, justify="left").pack(anchor="w", pady=(5, 0))

        squad_header = tk.Frame(outer, bg="#071017")
        squad_header.pack(fill="x")
        tk.Label(squad_header, text="SQUAD", bg="#071017", fg="#9BE8E0",
                 font=("Consolas", 9, "bold")).pack(side="left")
        self.count_label = tk.Label(squad_header, text="0 MEMBERS",
                                    bg="#071017", fg="#78939C",
                                    font=("Consolas", 8))
        self.count_label.pack(side="right")
        self.roster = tk.Frame(outer, bg="#071017")
        self.roster.pack(fill="both", expand=True, pady=(5, 0))

    def set_waypoint(self, name):
        self.waypoint_name.configure(text=(name or "NO ACTIVE WAYPOINT").upper())

    def update_roster(self, members, group_enabled=True):
        self.members = list(members or [])
        self.group_enabled = bool(group_enabled)
        for child in self.roster.winfo_children():
            child.destroy()
        if not self.group_enabled:
            rows = [("NOT ASSIGNED TO A SQUAD", "MUTED")]
        elif not self.members:
            rows = [("NO SQUAD MEMBERS REPORTING", "MUTED")]
        else:
            rows = []
            for member in self.members:
                state = str(member.get("life_state", member.get("condition", ""))).upper()
                telemetry = member.get("telemetry") or {}
                state = str(member.get("life_state", member.get("condition",
                             telemetry.get("life_state", telemetry.get("condition", "ACTIVE"))))).upper()
                if member.get("in_game") is False:
                    state, color = "NOT IN GAME", "#82969D"
                elif state in {"DEAD", "DIED"}:
                    state, color = "DEAD", "#AAB1B5"
                elif state in {"DOWNED", "INCAPACITATED", "UNCONSCIOUS"}:
                    state, color = "DOWNED", "#FF6573"
                else:
                    state, color = "ACTIVE", "#6FE0C8"
                rows.append((str(member.get("pilot", "UNKNOWN")), state, color))
        for item in rows:
            row = tk.Frame(self.roster, bg="#071017")
            row.pack(fill="x", pady=2)
            if len(item) == 2:
                name, state = item
                color = "#82969D"
            else:
                name, state, color = item
            tk.Label(row, text=name, bg="#071017", fg="#DDE9EC",
                     font=("Bahnschrift", 9), anchor="w").pack(side="left", fill="x", expand=True)
            tk.Label(row, text=state, bg="#071017", fg=color,
                     font=("Consolas", 8, "bold")).pack(side="right")
        count = len(self.members) if self.group_enabled else 0
        self.count_label.configure(text=f"{count} MEMBER" + ("" if count == 1 else "S"))

    def set_context(self, fps_context):
        self.fps_context = bool(fps_context)

    def _poll_visibility(self):
        try:
            foreground = bool(self.foreground_check())
            if self.fps_context and foreground:
                if not self.window.winfo_viewable():
                    self.window.deiconify()
                    self.window.lift()
            elif self.window.winfo_viewable():
                self.window.withdraw()
        except tk.TclError:
            return
        self.window.after(500, self._poll_visibility)

    def close(self):
        try:
            self.window.destroy()
        except tk.TclError:
            pass
