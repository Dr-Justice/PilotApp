"""Headless tests for overlay layout, visibility, and local telemetry."""
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, "pilot_app")
from overlay import (
    DISCONNECT_HEIGHT, DISCONNECT_MARGIN, DISCONNECT_WIDTH,
    FPSOverlay, LocalHUDTelemetry, fit_panel_geometry, local_hud_sample,
)


class Message:
    """Small presence-aware stand-in for the checked-in protobuf messages."""
    def __init__(self, **fields):
        self.__dict__.update(fields)

    def HasField(self, name):
        return name in self.__dict__


class GeometryTests(unittest.TestCase):
    def assert_protected(self, rect, sw=1920, sh=1080):
        x, y, width, height = rect
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertGreaterEqual(width, 190)
        self.assertGreaterEqual(height, 75)
        self.assertLessEqual(x + width, sw)
        self.assertLessEqual(y + height, sh)
        self.assertTrue(
            x + width <= sw - DISCONNECT_WIDTH - DISCONNECT_MARGIN
            or y + height <= sh - DISCONNECT_HEIGHT - DISCONNECT_MARGIN,
            rect,
        )

    def test_unobstructed_layout_is_unchanged(self):
        self.assertEqual(fit_panel_geometry(24, 24, 330, 105, 1920, 1080),
                         (24, 24, 330, 105))

    def test_drag_into_corner_keeps_size_and_avoids_control(self):
        result = fit_panel_geometry(1660, 980, 330, 105, 1920, 1080)
        self.assertEqual(result[2:], (330, 105))
        self.assert_protected(result)

    def test_resize_into_corner_keeps_position_and_avoids_control(self):
        result = fit_panel_geometry(1300, 800, 800, 400, 1920, 1080, resize=True)
        self.assertEqual(result[:2], (1300, 800))
        self.assert_protected(result)

    def test_large_saved_layout_is_constrained(self):
        self.assert_protected(fit_panel_geometry(-400, 9999, 9999, 9999, 1920, 1080))

    def test_random_layouts_and_resizes(self):
        randomizer = random.Random(74)
        for sw, sh in ((1024, 768), (1920, 1080), (3440, 1440)):
            for _ in range(500):
                x, y, width, height = (
                    randomizer.randint(-100, sw + 100),
                    randomizer.randint(-100, sh + 100),
                    randomizer.randint(1, sw * 2),
                    randomizer.randint(1, sh * 2),
                )
                rect = fit_panel_geometry(x, y, width, height, sw, sh)
                self.assert_protected(rect, sw, sh)
                resized = fit_panel_geometry(*rect[:2], width, height, sw, sh, resize=True)
                self.assertEqual(resized[:2], rect[:2])
                self.assert_protected(resized, sw, sh)


class TelemetryTests(unittest.TestCase):
    def test_zero_balance_and_unbreathable_are_real_values(self):
        response = Message(actor=Message(
            state=Message(uec_balance=0),
            environment=Message(breathable_atmosphere=False),
        ))
        self.assertEqual(local_hud_sample(response),
                         (True, {"uec_balance": 0, "breathable": False}))

    def test_full_int64_balance_and_breathable_atmosphere(self):
        balance = 9_223_372_036_854_775_807
        response = Message(actor=Message(
            state=Message(uec_balance=balance),
            environment=Message(breathable_atmosphere=True),
        ))
        self.assertEqual(local_hud_sample(response),
                         (True, {"uec_balance": balance, "breathable": True}))

    def test_negative_balance_is_not_clamped(self):
        self.assertEqual(local_hud_sample(Message(actor=Message(
            state=Message(uec_balance=-123)))), (True, {"uec_balance": -123}))

    def test_absent_parent_is_not_default_zero_or_false(self):
        self.assertEqual(local_hud_sample(Message()), (True, {}))
        self.assertEqual(local_hud_sample(Message(actor=Message())), (True, {}))
        self.assertEqual(local_hud_sample(Message(actor=Message(
            state=Message(uec_balance=123)))), (True, {"uec_balance": 123}))

    def test_old_generated_stub_without_game_field(self):
        class OlderMessage(Message):
            def HasField(self, name):
                if name == "game":
                    raise ValueError("Unknown field game")
                return super().HasField(name)

        self.assertEqual(local_hud_sample(OlderMessage(
            actor=Message(state=Message(uec_balance=7)))),
            (True, {"uec_balance": 7}))

    def test_explicit_non_game_frame_ignores_actor_data(self):
        for state in (1, 2):
            response = Message(game=Message(state=state), actor=Message(
                state=Message(uec_balance=123)))
            self.assertEqual(local_hud_sample(response), (False, {}))

    def test_cache_coalesces_and_expires_each_field_independently(self):
        cache = LocalHUDTelemetry(timeout=6)
        cache.update(True, {"uec_balance": 123}, now=1)
        cache.update(True, {"breathable": False}, now=3)
        cache.update(True, {}, now=4)
        self.assertEqual(cache.current(now=5), {"uec_balance": 123, "breathable": False})
        self.assertEqual(cache.current(now=7), {"breathable": False})
        self.assertEqual(cache.current(now=9), {})

    def test_game_exit_clears_values(self):
        cache = LocalHUDTelemetry(timeout=6)
        cache.update(True, {"uec_balance": 123, "breathable": True}, now=1)
        cache.update(False, {}, now=2)
        self.assertEqual(cache.current(now=2), {})
        cache.update(True, {"uec_balance": 456}, now=3)
        cache.clear()
        self.assertEqual(cache.current(now=3), {})


class OverlayStateTests(unittest.TestCase):
    def setUp(self):
        self.hud = FPSOverlay.__new__(FPSOverlay)
        self.hud.panel_visible = dict.fromkeys(("waypoint", "squad", "survival", "uec"), True)
        self.hud._windows = {key: Mock() for key in self.hud.panel_visible}
        self.hud._editbars = {key: Mock() for key in self.hud.panel_visible}
        self.hud.visible = True
        self.hud.edit_mode = False
        self.hud.mode = "FPS"

    def test_survival_only_in_fps_even_when_editing(self):
        self.hud._apply_panel_visibility("survival")
        self.hud._windows["survival"].deiconify.assert_called_once()
        self.hud.mode = "PILOT"
        self.hud.edit_mode = True
        self.hud._apply_panel_visibility("survival")
        self.hud._windows["survival"].withdraw.assert_called_once()

    def test_uec_in_both_modes_and_can_be_hidden(self):
        for mode in ("FPS", "PILOT"):
            self.hud.mode = mode
            self.hud._apply_panel_visibility("uec")
        self.assertEqual(self.hud._windows["uec"].deiconify.call_count, 2)
        self.hud.panel_visible["uec"] = False
        self.hud._apply_panel_visibility("uec")
        self.hud._windows["uec"].withdraw.assert_called_once()
        self.hud.edit_mode = True
        self.hud._apply_panel_visibility("uec")
        self.hud._windows["uec"].attributes.assert_called_with("-alpha", 0.70)

    def test_new_labels_distinguish_unknown_from_zero_and_false(self):
        self.hud.atmosphere_label = Mock()
        self.hud.uec_label = Mock()
        self.hud.set_local_status(False, 0)
        self.hud.atmosphere_label.configure.assert_called_with(
            text="ATMOSPHERE: UNBREATHABLE", fg=self.hud.DOWNED)
        self.hud.uec_label.configure.assert_called_with(text="UEC  0", fg=self.hud.TEXT)
        self.hud.set_local_status()
        self.hud.uec_label.configure.assert_called_with(text="UEC  —", fg=self.hud.MUTED)

    def test_fixed_disconnect_control_is_edit_mode_only_and_independent(self):
        self.hud.overlay_window = Mock()
        self.hud.disconnect_window = Mock()
        self.hud._screen_size = (1920, 1080)
        self.hud._grips = {key: Mock() for key in self.hud.panel_visible}
        self.hud._anchors = {key: Mock() for key in self.hud.panel_visible}
        self.hud._drag = {}
        self.hud._resize = {}
        self.hud.panel_visible["squad"] = False
        self.hud.edit_mode = True
        self.hud._apply_edit_mode()
        self.hud.disconnect_window.geometry.assert_called_once_with("220x40+1676+1016")
        self.hud.disconnect_window.deiconify.assert_called_once()
        self.hud.disconnect_window.lift.assert_called_once()
        self.hud.edit_mode = False
        self.hud._apply_edit_mode()
        self.hud.disconnect_window.withdraw.assert_called_once()
        self.hud.on_disconnect_all = Mock()
        self.hud._request_disconnect_all()
        self.hud.on_disconnect_all.assert_called_once_with()

    def test_save_includes_new_panels_not_fixed_control(self):
        self.hud._panel_geometries = {key: (24, 24, 330, 105) for key in self.hud.panel_visible}
        with tempfile.TemporaryDirectory() as folder:
            self.hud._layout_path = Path(folder) / "layout.json"
            self.hud._save_layout()
            saved = json.loads(self.hud._layout_path.read_text())
            self.assertEqual(set(saved["panels"]), set(self.hud.panel_visible))
            self.assertNotIn("disconnect", saved["visible"])
            self.assertEqual(saved["panels"]["uec"]["geometry"], "330x105+24+24")


if __name__ == "__main__":
    unittest.main()
