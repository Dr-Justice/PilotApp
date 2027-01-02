"""Offline tests for Game.log tracking and the survival panel."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, "pilot_app")
from helmet import HelmetLog, HelmetState, active_game
from overlay import FPSOverlay


def attach(port, item=42, player="Pilot", cls="helmet"):
    return (f"<AttachmentReceived> Player[{player}] Attachment[item, {cls}, {item}] "
            f"Status[persistent] Port[{port}]\n").encode()


class HelmetTests(unittest.TestCase):
    def setUp(self):
        self.state = HelmetState()

    def test_identity_and_respawn(self):
        s = self.state
        s.feed(attach("Armor_Helmet"))
        self.assertIsNone(s.equipped)
        s.feed(b"Handle[PILOT]")
        s.feed(attach("Armor_Helmet", player="Other"))
        s.feed(attach("Armor_Torso"))
        self.assertIsNone(s.equipped)
        s.feed(attach("Armor_Helmet"))
        self.assertIs(s.equipped, True)
        s.feed(attach("Body_ItemPort"))
        s.feed(attach("helmethook_attach"))
        self.assertIsNone(s.equipped)
        s.feed(attach("Armor_Helmet"))
        s.feed(b' nickname="NextPilot"')
        self.assertIsNone(s.equipped)

    def test_locations_and_item_switch(self):
        s = self.state
        s.feed(b'nickname="pilot"')
        for port, value in [("Armor_Helmet", True), ("weapon_attach_hand_left", False),
                            ("helmethook_attach", False), ("Armor_Helmet", True),
                            ("new_unknown_port", None), ("Armor_Helmet", True)]:
            s.feed(attach(port))
            self.assertIs(s.equipped, value)
        s.feed(attach("Armor_Helmet", 43))
        s.feed(attach("weapon_attach_hand_right", 42))
        s.feed(b"<StoreItem> Request[1] store 'helmet' [42]")
        self.assertIs(s.equipped, True)
        s.feed(b"<StoreItem> Request[2] store 'helmet' [43]")
        self.assertIs(s.equipped, False)
        s.feed(attach("Armor_Helmet", cls="Default"))
        self.assertIsNone(s.equipped)

    def test_inventory_placeholder_preserves_confirmed_storage(self):
        s = self.state
        s.feed(b"Handle[Pilot]")
        placeholder = attach("Armor_Helmet", 640, cls="Default").replace(
            b"Attachment[item,", b"Attachment[Inventory_LocalAttach_Item,")
        s.feed(placeholder)
        self.assertIsNone(s.equipped)
        s.feed(attach("Armor_Helmet"))
        s.feed(b"<StoreItem> Request[9] store 'helmet' [42]")
        s.feed(placeholder)
        self.assertIs(s.equipped, False)
        s.feed(attach("Armor_Helmet"))
        self.assertIs(s.equipped, True)

    def test_log_replay_partial_append_and_replacement(self):
        reader = HelmetLog()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Game.log"
            path.write_bytes(b"Handle[Pilot]\n" + attach("Armor_Helmet"))
            self.assertIsNone(reader.read(path, path.stat().st_mtime + 60))
            self.assertIs(reader.read(path, 0), True)
            with path.open("ab") as out:
                out.write(attach("helmethook_attach").rstrip())
            self.assertIs(reader.read(path, 0), True)
            with path.open("ab") as out:
                out.write(b"\n")
            self.assertIs(reader.read(path, 0), False)
            path.write_bytes(b"Handle[Pilot]\n" + b"unrelated\n" * 100)
            self.assertIsNone(reader.read(path, 0))
            path.write_bytes(b"")
            self.assertIsNone(reader.read(path, 0))

    @patch("helmet.psutil.process_iter")
    def test_active_build(self, processes):
        game = Mock(info={"name": "StarCitizen.exe"})
        game.exe.return_value = "SC/PTU/Bin64/StarCitizen.exe"
        game.create_time.return_value = 100
        processes.return_value = [game]
        self.assertEqual(active_game(), (Path("SC/PTU/Game.log"), 100))
        processes.return_value = [game, game]
        self.assertIsNone(active_game())

    @patch("overlay.HelmetMonitor")
    def test_overlay_lifecycle(self, monitor):
        hud = FPSOverlay.__new__(FPSOverlay)
        hud.mode = "FPS"
        hud.helmet_label = Mock()
        hud._helmet_monitor = hud._helmet_display = None
        hud.set_context(True, False)
        hud.set_context(True, False)
        monitor.assert_called_once()
        for value, label in [(True, "EQUIPPED"), (False, "NOT EQUIPPED"),
                             (None, "UNAVAILABLE"), (True, "EQUIPPED")]:
            monitor.return_value.equipped = value
            hud._refresh_helmet()
            self.assertEqual(hud.helmet_label.configure.call_args.kwargs["text"],
                             "HELMET: " + label)
        hud.set_context(False, False)
        monitor.return_value.stop.set.assert_called_once()
        hud.helmet_label.configure.assert_called_with(text="HELMET: UNAVAILABLE", fg=hud.MUTED)
