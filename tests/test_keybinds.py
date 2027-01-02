import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, "pilot_app")
from keybinds import Keybinds, Controllers, defaults, load, chord_for, KEYS, XKeyboard
from overlay import FPSOverlay


class InputTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "keybinds.json"
        with patch.dict("os.environ", {"DISPLAY": ""}):
            self.k = Keybinds(Mock(), self.path)
        self.keys = set()
        self.k.read_key = lambda vk: 0x8000 if vk in self.keys else 0
        self.k.note = Mock()
        self.k.page = Mock()
        self.k.buttons = {(a, k): Mock() for a in defaults() for k in defaults()[a]}
        self.k.controllers = Mock(pg=None, failed=False)
        self.k.controllers.poll.return_value = []
        self.stick = ["stick", 0, 42, "Flight Stick"]
        self.throttle = ["throttle", 0, 42, "Throttle"]

    def test_keyboard_defaults_and_repeat(self):
        self.k.poll(True)
        self.keys.update((17, 16, KEYS["F9"]))
        self.assertEqual(self.k.poll(True), {"atc"})
        self.assertFalse(self.k.poll(True))
        self.keys.remove(17)
        self.k.poll(True)
        self.keys.add(17)
        self.assertFalse(self.k.poll(True))
        self.keys.remove(KEYS["F9"])
        self.keys.add(KEYS["F10"])
        self.assertEqual(self.k.poll(True), {"edit"})

    def test_capture_save_and_reset(self):
        self.k.start("edit", "keyboard")
        self.k.keypress(SimpleNamespace(keysym="k", state=5))
        self.assertEqual(load(self.path)["edit"]["keyboard"], "Ctrl+Shift+K")
        self.k.start("atc", "hotas")
        self.k.controllers.poll.return_value = [(True, self.stick), (False, self.stick)]
        self.assertFalse(self.k.poll(False))
        self.assertEqual(load(self.path)["atc"]["hotas"], self.stick)
        self.k.save(defaults())
        self.assertEqual(load(self.path), defaults())

    def test_conflicts_and_independent_devices(self):
        self.k.assign("edit", "keyboard", "Ctrl+Shift+F9")
        self.assertEqual(self.k.rows, defaults())
        self.k.assign("edit", "hotas", self.stick)
        self.k.assign("atc", "hotas", self.stick)
        self.assertIsNone(self.k.rows["atc"]["hotas"])
        self.k.assign("atc", "hotas", self.throttle)
        self.assertEqual(load(self.path), self.k.rows)
        self.k.poll(True)
        self.k.controllers.poll.return_value = [(True, self.throttle), (False, self.throttle)]
        self.assertEqual(self.k.poll(True), {"atc"})
        self.k.controllers.poll.return_value = [(True, self.stick), (False, self.stick)]
        self.assertEqual(self.k.poll(True), {"edit"})

    def test_simultaneous_inputs_toggle_once(self):
        self.k.assign("edit", "hotas", self.stick)
        self.k.poll(True)
        self.keys.update((17, 16, KEYS["F10"]))
        self.k.controllers.poll.return_value = [(True, self.stick), (False, self.stick)]
        hud = FPSOverlay.__new__(FPSOverlay)
        hud.keybinds, hud.visible = self.k, True
        hud.toggle_edit_mode = Mock()
        hud._poll_global_hotkey()
        hud.toggle_edit_mode.assert_called_once_with()

    def test_cancel_corrupt_file_and_inactive(self):
        self.k.start("edit", "hotas")
        self.k.keypress(SimpleNamespace(keysym="Escape"))
        self.assertIsNone(self.k.capture)
        self.path.write_text("{")
        self.assertEqual(load(self.path), defaults())
        self.keys.update((17,16,KEYS["F10"]))
        self.assertFalse(self.k.poll(False))
        self.assertFalse(self.k.poll(True))
        self.assertFalse(self.k.poll(True))

    def test_unavailable_controller_does_not_disable_keyboard(self):
        self.k.controllers.failed = True
        self.k.poll(True)
        self.k.assign("edit", "keyboard", "F8")
        self.keys.add(KEYS["F8"])
        self.assertEqual(self.k.poll(True), {"edit"})

    def test_x11_bits_and_capture(self):
        keyboard = XKeyboard.__new__(XKeyboard)
        keyboard.bits = [0, 4]
        keyboard.codes = {17: [0,10], 18: [9]}
        self.assertTrue(keyboard(17))
        self.assertFalse(keyboard(18))
        self.assertEqual(chord_for(SimpleNamespace(keysym="Prior",state=4)), "Ctrl+PageUp")

    def test_device_reconnect(self):
        ctrl = Controllers()
        pg = ctrl.pg = Mock(JOYDEVICEADDED=1, JOYDEVICEREMOVED=2, JOYBUTTONDOWN=3)
        stick = pg.joystick.Joystick.return_value
        stick.get_numbuttons.return_value = 0
        stick.get_guid.return_value = "stick"
        stick.get_name.return_value = "Flight Stick"
        for ident in (12, 19):
            stick.get_instance_id.return_value = ident
            pg.event.get.return_value = [
                SimpleNamespace(type=1,device_index=0),
                SimpleNamespace(type=3,instance_id=ident,button=42),
                SimpleNamespace(type=2,instance_id=ident)]
            self.assertEqual(ctrl.poll(), [(True, self.stick), None])
            self.assertFalse(ctrl.devices)

    def events(self, *changes, active=True):
        self.k.controllers.poll.return_value = list(changes)
        return self.k.poll(active)

    def test_capture_waits_for_all_releases_and_round_trips(self):
        self.k.start("location", "hotas")
        self.events((True, self.stick), active=False)
        self.assertIsNone(self.k.rows["location"]["hotas"])
        self.events((True, self.throttle), (False, self.stick), active=False)
        self.assertTrue(self.k.capture)
        self.events((False, self.throttle), active=False)
        self.assertIsNone(self.k.capture)
        self.assertEqual(load(self.path)["location"]["hotas"], [self.stick, self.throttle])

    def test_three_buttons_in_any_order_and_held(self):
        third = ["stick", 0, 3, "Flight Stick"]
        self.k.assign("atc", "hotas", [self.stick, self.throttle, third])
        self.events()
        self.assertFalse(self.events((True, third), (True, self.throttle)))
        self.assertEqual(self.events((True, self.stick)), {"atc"})
        self.assertFalse(self.events((True, self.stick)))
        self.assertFalse(self.events())
        self.assertFalse(self.events((False, third)))
        self.assertEqual(self.events((True, third)), {"atc"})

    def test_subset_superset_and_reversed_duplicate_rejected(self):
        pair = [self.stick, self.throttle]
        self.k.assign("atc", "hotas", pair)
        for value in [pair[::-1], self.stick, pair + [["pad",0,1,"Pad"]]]:
            self.k.assign("edit", "hotas", value)
            self.assertIsNone(self.k.rows["edit"]["hotas"])
        self.assertEqual(load(self.path)["atc"]["hotas"], pair)

    def test_shared_modifier_no_cascade(self):
        alt = ["stick", 0, 5, "Flight Stick"]
        self.k.assign("atc", "hotas", [self.stick, self.throttle])
        self.k.assign("edit", "hotas", [self.stick, alt])
        self.events()
        self.assertEqual(self.events((True,self.stick),(True,self.throttle),(True,alt)), {"atc"})
        self.assertFalse(self.events((False,self.throttle)))
        self.assertEqual(self.events((False,alt),(True,alt)), {"edit"})

    def test_disconnect_clears_partial_chord_and_cancels_capture(self):
        self.k.assign("edit", "hotas", [self.stick, self.throttle])
        self.events()
        self.assertFalse(self.events((True,self.stick), None, (True,self.throttle)))
        self.assertEqual(self.events((True,self.stick)), {"edit"})
        self.k.start("location", "hotas")
        self.events((True,self.stick), None, active=False)
        self.assertIsNone(self.k.capture)
        self.assertIsNone(self.k.rows["location"]["hotas"])

    def test_old_two_action_layout_retains_custom_shortcut_and_single(self):
        import json
        rows = defaults()
        rows.pop("location")
        rows["atc"].update(hotas=self.stick, keyboard="Alt+P")
        self.path.write_text(json.dumps(rows))
        self.k.rows = load(self.path)
        self.k.assign("edit", "hotas", [self.throttle, ["pad", 0, 2, "Pad"]])
        self.assertEqual(load(self.path)["atc"], rows["atc"])
        self.events()
        self.assertEqual(self.events((True, self.stick)), {"atc"})
        self.assertFalse(self.events((True, self.stick)))
