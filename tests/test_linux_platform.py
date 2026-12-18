import sys
import unittest
from unittest.mock import patch, Mock
sys.path.insert(0, 'pilot_app')
import linux_platform as lp

class FakeProcess:
    def __init__(self, name='StarCitizen.exe'):
        self._name = name
    def is_running(self):
        return True
    def name(self):
        return self._name

class LinuxFocusTests(unittest.TestCase):
    def test_gnome_focus_requires_positive_focus_and_pid(self):
        with patch.object(lp, '_run', return_value="('{\"pid\": 2468, \"focus\": true}',)"):
            self.assertEqual(lp._focused_pid_gnome_wayland(), 2468)
        with patch.object(lp, '_run', return_value="('{}',)"):
            with self.assertRaises(RuntimeError):
                lp._focused_pid_gnome_wayland()

    def test_x11_input_is_bound_to_verified_window(self):
        with patch.object(lp, 'desktop_session', return_value='x11'), \
             patch.object(lp, '_focused_window_x11', return_value=('0x123', 2468)), \
             patch.object(lp.psutil, 'Process', return_value=FakeProcess()), \
             patch.object(lp, '_run') as run:
            lp.send_linux_key('Return')
            run.assert_called_once_with(['xdotool', 'key', '--window', '0x123', 'Return'], timeout=1.5)

    def test_x11_rejects_non_game_window_before_input(self):
        with patch.object(lp, 'desktop_session', return_value='x11'), \
             patch.object(lp, '_focused_window_x11', return_value=('0x123', 2468)), \
             patch.object(lp.psutil, 'Process', return_value=FakeProcess('firefox')), \
             patch.object(lp, '_run') as run:
            with self.assertRaises(RuntimeError):
                lp.send_linux_key('Return')
            run.assert_not_called()

    def test_wayland_unknown_compositor_fails_closed(self):
        with patch.object(lp, 'desktop_session', return_value='wayland-unsupported'):
            self.assertFalse(lp.is_star_citizen_foreground())
            with self.assertRaises(RuntimeError):
                lp.send_linux_key('Return')

if __name__ == '__main__':
    unittest.main()
