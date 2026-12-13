"""A minimized cTrader opened only to be read goes under the other windows,
so it never looks like it jumped to the front. Offline fake user32 only."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from trading_helper import windows
from trading_helper.windows import WindowController


class ShowForReadingTests(unittest.TestCase):
    def test_restored_window_is_sent_under_the_others_without_activation(self):
        calls = []
        fake = Mock()
        fake.ShowWindow.side_effect = lambda h, cmd: calls.append(("show", h, cmd))
        fake.SetWindowPos.side_effect = lambda h, after, *rest: calls.append(("pos", h, after, rest[-1]))
        fake.IsIconic.return_value = False
        controller = WindowController.__new__(WindowController)
        with patch.object(windows, "user32", fake), patch.object(windows.time, "sleep"), \
             patch.object(WindowController, "_refresh", lambda self, h: NS(handle=h)):
            controller.show_for_reading(NS(handle=42))
        self.assertEqual(calls[0], ("show", 42, windows.SW_SHOWNOACTIVATE))
        self.assertEqual(calls[1][:3], ("pos", 42, 1))          # HWND_BOTTOM
        self.assertTrue(calls[1][3] & 0x0010)                    # SWP_NOACTIVATE


if __name__ == "__main__":
    unittest.main()
