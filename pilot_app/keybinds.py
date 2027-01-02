"""Local keyboard shortcuts and SDL joystick buttons for the Pilot App."""
import ctypes
import json
import logging
import os
import time
from tkinter import ttk

ACTIONS = {"atc": "Connect to ATC", "edit": "Edit Mode", "location": "Send Location"}
DEFAULTS = {"atc": "Ctrl+Shift+F9", "edit": "Ctrl+Shift+F10", "location": "Ctrl+Shift+F8"}
MODS = {"Ctrl": 17, "Shift": 16, "Alt": 18}
KEYS = {chr(k): k for k in (*range(48, 58), *range(65, 91))}
KEYS.update({f"F{i}": 111+i for i in range(1, 25)})
KEYS.update(Space=32, Home=36, End=35, Insert=45, Delete=46, Up=38,
            Down=40, Left=37, Right=39, PageUp=33, PageDown=34, Pause=19)
ALIASES = {"space": "Space", "Prior": "PageUp", "Next": "PageDown"}


def defaults():
    return {a: {"keyboard": chord, "hotas": None} for a, chord in DEFAULTS.items()}


def buttons(value):
    """Keep the v1 single-button shape, using a list of records for chords."""
    if not value:
        return []
    return value if isinstance(value[0], list) else [value]


def identities(value):
    return frozenset(tuple(b[:3]) for b in buttons(value))


def valid_binding(value):
    if not isinstance(value, list) or not value:
        return False
    for b in buttons(value):
        if not isinstance(b, list) or len(b) != 4:
            return False
        guid, slot, index, name = b
        if not (isinstance(guid, str) and isinstance(name, str)
                and type(slot) is int and slot >= 0 and type(index) is int and index >= 0):
            return False
    return len(identities(value)) == len(buttons(value))


def describe(value):
    return " + ".join(f"{name} #{slot+1} B{index+1}"
                      for guid, slot, index, name in buttons(value))


def load(path):
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        result = defaults()
        for action in ACTIONS:
            if action == "location" and action not in data:
                # Migrate two-action layouts without overwriting a custom F8 shortcut.
                used = {row["keyboard"] for key, row in result.items() if key != action}
                result[action]["keyboard"] = next(f"Ctrl+Shift+F{i}" for i in (8, 7, 6)
                                                   if f"Ctrl+Shift+F{i}" not in used)
                continue
            row = data[action]
            parts = row["keyboard"].split("+")
            ordered_modifiers = [m for m in MODS if m in parts[:-1]]
            if parts[-1] not in KEYS or parts[:-1] != ordered_modifiers:
                return defaults()
            button = row["hotas"]
            if button is not None and not valid_binding(button):
                return defaults()
            result[action] = dict(keyboard=row["keyboard"], hotas=button)
        for action, row in result.items():
            if any(conflict(result, action, k, v) for k, v in row.items()):
                return defaults()
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return defaults()


def conflict(rows, action, kind, value):
    for other, row in rows.items():
        existing = row[kind]
        if other != action and value and existing:
            if kind == "keyboard":
                if value == existing:
                    return other
                continue
            left, right = identities(value), identities(existing)
            if left <= right or right <= left:
                return other
    return None


def chord_for(event):
    key = ALIASES.get(event.keysym, event.keysym)
    if len(key) == 1:
        key = key.upper()
    if key not in KEYS:
        return None
    flags = (4, 1, 0x20000 if os.name == "nt" else 8)
    return "+".join([m for m, flag in zip(MODS, flags) if event.state & flag] + [key])


class Controllers:
    def __init__(self):
        self.devices = {}
        self.pg = None
        self.failed = False
        self.blocked = set()

    def poll(self):
        if self.failed:
            return []
        try:
            if self.pg is None:
                os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
                os.environ["SDL_VIDEODRIVER"] = "dummy"
                os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
                import pygame
                pygame.display.init()
                pygame.joystick.init()
                self.pg = pygame
            pg = self.pg
            changes = []
            for event in pg.event.get():
                if event.type == pg.JOYDEVICEADDED:
                    try:
                        stick = pg.joystick.Joystick(event.device_index)
                        ident = stick.get_instance_id()
                        guid = stick.get_guid()
                        used = {s for _, g, s in self.devices.values() if g == guid}
                        slot = next(i for i in range(len(used)+1) if i not in used)
                        self.devices[ident] = (stick, guid, slot)
                        # A switch already down at connection must be released first.
                        self.blocked.update((ident, i) for i in range(stick.get_numbuttons())
                                            if stick.get_button(i))
                    except pg.error:
                        continue
                elif event.type == pg.JOYDEVICEREMOVED:
                    if self.devices.pop(event.instance_id, None):
                        self.blocked = {b for b in self.blocked if b[0] != event.instance_id}
                        changes.append(None)
                elif event.type in (pg.JOYBUTTONDOWN, pg.JOYBUTTONUP) and event.instance_id in self.devices:
                    down = event.type == pg.JOYBUTTONDOWN
                    physical = (event.instance_id, event.button)
                    if physical in self.blocked:
                        if not down:
                            self.blocked.remove(physical)
                        continue
                    stick, guid, slot = self.devices[event.instance_id]
                    changes.append((down, [guid, slot, event.button, stick.get_name()]))
            return changes
        except Exception:
            logging.getLogger("pilot_app").exception("Controller input unavailable")
            self.failed = True
            return [None]

    def close(self):
        self.devices.clear()
        self.blocked.clear()
        if self.pg:
            self.pg.joystick.quit()
            self.pg.display.quit()
            self.pg = None


class XKeyboard:
    """Sample X11 keys without grabbing them away from the game."""
    def __init__(self):
        from Xlib import XK, display
        self.display = display.Display()
        names = {v: [k.lower() if len(k) == 1 else k] for k,v in KEYS.items()}
        names.update({32: ["space"], 33: ["Prior"], 34: ["Next"],
                      17: ["Control_L", "Control_R"], 16: ["Shift_L", "Shift_R"],
                      18: ["Alt_L", "Alt_R"]})
        self.codes = {vk: [self.display.keysym_to_keycode(XK.string_to_keysym(k))
                           for k in keys] for vk, keys in names.items()}

    def refresh(self):
        self.bits = self.display.query_keymap()

    def __call__(self, vk):
        return 0x8000 if any(code and self.bits[code//8] & (1 << (code%8))
                             for code in self.codes[vk]) else 0


class Keybinds:
    def __init__(self, root, path):
        self.path = path
        self.rows = load(path)
        self.controllers = Controllers()
        self.capture = None
        self.down = set()
        self.held_buttons = {}
        self.recorded = None
        self.pending = set()
        self.location_pending = False
        self.active = False
        self.read_key = None
        if os.name == "nt":
            self.read_key = ctypes.WinDLL("user32").GetAsyncKeyState
            self.read_key.argtypes = [ctypes.c_int]
            self.read_key.restype = ctypes.c_short
        elif os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            try:
                self.read_key = XKeyboard()
            except Exception:
                logging.getLogger("pilot_app").exception("Using focused Tk shortcuts")
        root.bind_all("<KeyPress>", self.keypress, add="+")
        root.bind_all("<KeyRelease>", self.release, add="+")
        root.bind("<Destroy>", lambda e: self.controllers.close() if e.widget is root else None, add="+")

    def keypress(self, event):
        if self.capture:
            if event.keysym == "Escape":
                self.cancel()
            elif self.capture[1] == "keyboard":
                chord = chord_for(event)
                if chord:
                    self.assign(*self.capture, chord)
                elif not event.keysym.startswith(("Control", "Alt", "Shift")):
                    self.note.configure(text="Choose a letter, digit, function or navigation key.")
            return "break"
        if self.active and not self.read_key:
            chord = chord_for(event)
            if event.keycode not in self.down:
                self.down.add(event.keycode)
                self.pending.update(a for a in ACTIONS if self.rows[a]["keyboard"] == chord)

    def release(self, event):
        if not self.read_key:
            self.down.discard(event.keycode)

    def controller_events(self, changes, active):
        # Preserve event order, including quick taps between successive Tk polls.
        fired = set()
        bindings = {a: identities(row["hotas"]) for a, row in self.rows.items() if row["hotas"]}
        relevant = set().union(*bindings.values())
        for change in changes:
            capturing = self.capture and self.capture[1] == "hotas"
            if change is None:
                self.held_buttons.clear()
                if capturing:
                    self.cancel()
                    self.note.configure(text="Device disconnected. Binding unchanged.")
                continue
            down, button = change
            key = tuple(button[:3])
            if down == (key in self.held_buttons):
                continue
            if down:
                self.held_buttons[key] = button
            else:
                if capturing and self.recorded is None:
                    self.recorded = list(self.held_buttons.values())
                self.held_buttons.pop(key)
            if capturing:
                if down and self.recorded is not None:
                    self.cancel()
                    self.note.configure(text="Hold all buttons together before releasing. Try again.")
                elif not self.held_buttons:
                    value = self.recorded
                    self.assign(*self.capture, value[0] if len(value) == 1 else value)
                else:
                    self.note.configure(text=describe(self.recorded or list(self.held_buttons.values()))
                                        + " — release all to save. Esc cancels.")
            elif active and down:
                # Ignore unbound flight controls. Never fire a subset on release.
                held = relevant.intersection(self.held_buttons)
                for action, chord in bindings.items():
                    if key in chord and held == chord:
                        fired.add(action)
        return fired

    def poll(self, active):
        changes = self.controllers.poll() if self.capture or any(
            row["hotas"] for row in self.rows.values()) or self.controllers.pg else []
        fired, self.pending = self.pending, set()
        if self.capture:
            if time.monotonic() >= self.deadline:
                self.cancel()
            elif self.capture[1] == "hotas":
                if self.controllers.failed or not self.controllers.devices:
                    self.note.configure(text="Controller input unavailable." if self.controllers.failed
                                        else "No controller detected. Connect a device or press Esc.")
                elif not self.held_buttons:
                    self.note.configure(text="Hold the buttons together, then release all to save. Esc cancels.")
        triggered = self.controller_events(changes, active and self.active and not self.capture)
        if not active:
            self.active = False
            self.location_pending = False
            self.down.clear()
            return set()
        if isinstance(self.read_key, XKeyboard):
            try:
                self.read_key.refresh()
            except Exception:
                self.read_key = None
                self.down.clear()
        if self.read_key:
            modifiers = [m for m, vk in MODS.items() if self.read_key(vk) & 0x8000]
            held = set()
            for action, row in self.rows.items():
                *mods, key = row["keyboard"].split("+")
                if self.read_key(KEYS[key]) & 0x8000:
                    held.add(key)
                    if key not in self.down and mods == modifiers:
                        fired.add(action)
            self.down = held
            # Do not let shortcut modifiers change Enter or Ctrl+V in game chat.
            if self.active and "location" in fired and modifiers:
                self.location_pending = True
                fired.discard("location")
            if self.location_pending and not modifiers:
                self.location_pending = False
                fired.add("location")
        fired.update(triggered)
        if "location" in triggered:
            self.location_pending = False
        if not self.active:
            self.active = True
            return set()
        return fired

    def build(self, page, notebook):
        ttk.Style(page).configure("Binding.TButton", padding=(8, 5))
        self.buttons = {}
        self.capture = None
        ttk.Label(page, text="KEYBINDS", style="Section.TLabel").pack(anchor="w")
        ttk.Label(page, text="Select a shortcut or hold one or more controller buttons together, then release.",
                  style="Muted.TLabel", wraplength=510).pack(anchor="w", pady=(6, 12))
        for action, label in ACTIONS.items():
            box = ttk.Frame(page, padding=8, style="Bindings.TFrame")
            box.pack(fill="x", pady=6)
            ttk.Label(box, text=label, style="BindingTitle.TLabel").pack(anchor="w")
            for kind, title in (("keyboard", "Keyboard"), ("hotas", "Controller / HOTAS")):
                line = ttk.Frame(box, style="Bindings.TFrame")
                line.pack(fill="x", pady=(4, 0))
                ttk.Label(line, text=title, width=18, style="Binding.TLabel").pack(side="left")
                button = ttk.Button(line, style="Binding.TButton", command=lambda a=action,k=kind: self.start(a,k))
                button.configure(width=20)
                button.pack(side="left", expand=True, fill="x")
                if kind == "hotas":
                    button.bind("<Enter>", lambda e,a=action: self.show_binding(a))
                    button.bind("<FocusIn>", lambda e,a=action: self.show_binding(a))
                self.buttons[action,kind] = button
                ttk.Button(line, style="Binding.TButton", text="Reset" if kind == "keyboard" else "Clear", width=6,
                           command=lambda a=action,k=kind: self.assign(a,k,defaults()[a][k])
                           ).pack(side="right", padx=(6,0))
        self.note = ttk.Label(page, style="Muted.TLabel", wraplength=510)
        self.note.pack(anchor="w", pady=10)
        ttk.Button(page, text="Restore defaults", command=lambda: self.save(defaults())).pack(anchor="w")
        notebook.bind("<<NotebookTabChanged>>", lambda e: self.cancel())
        self.page = page
        self.cancel()

    def show_binding(self, action):
        if not self.capture:
            self.note.configure(text=describe(self.rows[action]["hotas"]) or "Unassigned")

    def start(self, action, kind):
        self.cancel()
        if kind == "hotas":
            self.controllers.poll()
            self.held_buttons.clear()
        self.capture = (action, kind)
        self.deadline = time.monotonic()+20
        self.page.focus_set()
        self.buttons[action,kind].configure(text="Listening…")
        self.note.configure(text="Press a shortcut or button. Esc cancels.")

    def cancel(self):
        self.capture = None
        self.recorded = None
        self.note.configure(text="Changes save automatically." if self.read_key else
                            "Keyboard shortcuts require Pilot App focus on this desktop.")
        for (a,k), button in self.buttons.items():
            value = self.rows[a][k]
            label = value if k == "keyboard" else "Unassigned"
            if k == "hotas" and value:
                label = describe(value)
                if len(label) > 29:
                    label = " + ".join(f"B{b[2]+1}" for b in buttons(value))
                    if len(label) > 29 or len(buttons(value)) == 1:
                        label = f"{len(buttons(value))} button(s) · Hover for details"
            button.configure(text=label)

    def assign(self, action, kind, value):
        other = conflict(self.rows, action, kind, value)
        if other:
            self.cancel()
            self.note.configure(text=f"Conflicts with {ACTIONS[other]}. Choose a distinct shortcut.")
            return
        self.save({**self.rows, action: {**self.rows[action], kind: value}})

    def save(self, rows):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(rows, indent=2), encoding="utf8")
            temp.replace(self.path)
        except OSError:
            self.cancel()
            self.note.configure(text="Could not save keybinds. Previous bindings retained.")
            return
        self.rows = rows
        self.cancel()
        self.note.configure(text="Keybinds saved.")
