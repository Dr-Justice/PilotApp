import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, "pilot_app")
from companion import Companion
from keybinds import Keybinds, defaults, load, KEYS
from overlay import FPSOverlay


class LocationTests(unittest.TestCase):
    def setUp(self):
        self.app = a = Companion.__new__(Companion)
        a.stop_event = threading.Event()
        a.lock = threading.Lock()
        a.location_lock = threading.Lock()
        a.flight_connected = a.pilot_is_seated = True
        a.atc_connected = False
        a.client_session_id = "session"
        a.position_fixes = 0
        a.location_status = a._ui = a.log = Mock()
        a.cfg = dict(chat_hidden=False, endpoint="test", token="", callsign="Test",
                     flight_password="", interval=30)
        for name in ("is_star_citizen_foreground", "capture_showlocation", "post_json"):
            mock = patch("companion." + name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.is_star_citizen_foreground.return_value = True
        self.capture_showlocation.return_value = (dict(x=1,y=2,z=3), "", True)
        modules = patch.dict(sys.modules, pyperclip=Mock())
        modules.start()
        self.addCleanup(modules.stop)

    def test_manual_chat_modes_without_atc(self):
        for hidden in (True, False):
            self.app.cfg["chat_hidden"] = hidden
            self.app._location_once("session")
            self.assertEqual(self.capture_showlocation.call_args.kwargs, {"chat_hidden": hidden})
            self.assertFalse(self.app.atc_connected)
            packet = self.post_json.call_args.args[2]
            self.assertTrue(packet["position_correction"])
            self.assertEqual(packet["position"], self.app.latest_position)
        self.assertEqual(self.capture_showlocation.call_count, 2)
        self.assertEqual(self.post_json.call_count, 2)

    def test_auto_uses_same_path(self):
        a = self.app
        a.atc_connected = True
        a.location_thread = threading.current_thread()
        a._location_once = Mock(side_effect=lambda session: a.stop_event.set())
        with patch("companion.time.monotonic", side_effect=[0,5,6]):
            a._location_loop()
        a._location_once.assert_called_once_with("session")

    def test_guard_and_busy(self):
        a = self.app
        with a.location_lock:
            a._location_once("session")
        a._location_once("old")
        a.pilot_is_seated = False
        a._location_once("session")
        a.pilot_is_seated = True
        self.is_star_citizen_foreground.return_value = False
        a._location_once("session")
        self.capture_showlocation.assert_not_called()

    def test_session_change_discards_result(self):
        def disconnect(*args, **kwargs):
            self.app.stop_event.set()
            return {}, "", False
        self.capture_showlocation.side_effect = disconnect
        self.app._location_once("session")
        self.post_json.assert_not_called()
        self.assertFalse(self.app.location_lock.locked())

    def test_old_settings_collision_and_input_dispatch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bindings.json"
            rows = defaults()
            rows.pop("location")
            rows["edit"]["keyboard"] = "Ctrl+Shift+F8"
            path.write_text(json.dumps(rows))
            self.assertEqual(load(path)["edit"], rows["edit"])
            with patch.dict("os.environ", {"DISPLAY": ""}):
                k = Keybinds(Mock(), path)
            self.assertEqual(k.rows["location"]["keyboard"], "Ctrl+Shift+F7")
            hud = FPSOverlay.__new__(FPSOverlay)
            hud.visible = True
            hud.keybinds = k
            hud.on_send_location = Mock()
            keys = set()
            k.read_key = lambda vk: 0x8000 if vk in keys else 0
            hud._poll_global_hotkey()
            keys.update([17,16,KEYS["F7"]])
            for _ in range(3):
                hud._poll_global_hotkey()
            hud.on_send_location.assert_not_called()
            keys.clear()
            hud._poll_global_hotkey()
            hud._poll_global_hotkey()
            hud.on_send_location.assert_called_once_with()
            k.controllers = Mock()
            button = ["stick", 0, 9, "Stick"]
            k.rows["location"]["hotas"] = button
            k.controllers.poll.return_value = [(True, button), (False, button)]
            hud._poll_global_hotkey()
            self.assertEqual(hud.on_send_location.call_count, 2)
