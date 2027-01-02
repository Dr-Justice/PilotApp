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
            if button is not None:
                if not isinstance(button, list):
                    return defaults()
                guid, slot, index, name = button
                if not (isinstance(guid, str) and isinstance(name, str)
                        and type(slot) is int and slot >= 0 and type(index) is int and index >= 0):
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
            if (value == existing if kind == "keyboard" else value[:3] == existing[:3]):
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
            pressed = []
            for event in pg.event.get():
                if event.type == pg.JOYDEVICEADDED:
                    try:
                        stick = pg.joystick.Joystick(event.device_index)
                        ident = stick.get_instance_id()
                        guid = stick.get_guid()
                        used = {s for _, g, s in self.devices.values() if g == guid}
                        slot = next(i for i in range(len(used)+1) if i not in used)
                        self.devices[ident] = (stick, guid, slot)
                    except pg.error:
                        continue
                elif event.type == pg.JOYDEVICEREMOVED:
                    self.devices.pop(event.instance_id, None)
                elif event.type == pg.JOYBUTTONDOWN and event.instance_id in self.devices:
                    stick, guid, slot = self.devices[event.instance_id]
                    pressed.append([guid, slot, event.button, stick.get_name()])
            return pressed
        except Exception:
            logging.getLogger("pilot_app").exception("Controller input unavailable")
            self.failed = True
            return []

    def close(self):
        self.devices.clear()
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

    def poll(self, active):
        presses = self.controllers.poll() if self.capture or any(
            row["hotas"] for row in self.rows.values()) or self.controllers.pg else []
        fired, self.pending = self.pending, set()
        if self.capture:
            if time.monotonic() >= self.deadline:
                self.cancel()
            elif self.capture[1] == "hotas":
                if presses:
                    self.assign(*self.capture, presses[0])
                elif self.controllers.failed or not self.controllers.devices:
                    self.note.configure(text="Controller input unavailable." if self.controllers.failed
                                        else "No controller detected. Connect a device or press Esc.")
                else:
                    self.note.configure(text="Press a stick or throttle button. Esc cancels.")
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
        for action, row in self.rows.items():
            if row["hotas"] and any(p[:3] == row["hotas"][:3] for p in presses):
                fired.add(action)
                if action == "location":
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
        ttk.Label(page, text="Select a binding, then press the new shortcut or HOTAS button.",
                  style="Muted.TLabel", wraplength=510).pack(anchor="w", pady=(6, 12))
        for action, label in ACTIONS.items():
            box = ttk.Frame(page, padding=8, style="Bindings.TFrame")
            box.pack(fill="x", pady=6)
            ttk.Label(box, text=label, style="BindingTitle.TLabel").pack(anchor="w")
            for kind, title in (("keyboard", "Keyboard"), ("hotas", "HOTAS")):
                line = ttk.Frame(box, style="Bindings.TFrame")
                line.pack(fill="x", pady=(4, 0))
                ttk.Label(line, text=title, width=11, style="Binding.TLabel").pack(side="left")
                button = ttk.Button(line, style="Binding.TButton", command=lambda a=action,k=kind: self.start(a,k))
                button.pack(side="left", expand=True, fill="x")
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

    def start(self, action, kind):
        self.cancel()
        if kind == "hotas":
            self.controllers.poll()
        self.capture = (action, kind)
        self.deadline = time.monotonic()+20
        self.page.focus_set()
        self.buttons[action,kind].configure(text="Listening…")
        self.note.configure(text="Press a shortcut or button. Esc cancels.")

    def cancel(self):
        self.capture = None
        self.note.configure(text="Changes save automatically." if self.read_key else
                            "Keyboard shortcuts require Pilot App focus on this desktop.")
        for (a,k), button in self.buttons.items():
            value = self.rows[a][k]
            label = value if k == "keyboard" else "Unassigned"
            if k == "hotas" and value:
                _, slot, index, name = value
                label = f"{name[:20]} #{slot+1} · Button {index+1}"
            button.configure(text=label)

    def assign(self, action, kind, value):
        other = conflict(self.rows, action, kind, value)
        if other:
            self.cancel()
            self.note.configure(text=f"Already assigned to {ACTIONS[other]}. Choose another input.")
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
