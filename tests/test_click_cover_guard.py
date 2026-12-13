"""A notification / tooltip on top of the box LAB is about to click."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper import windows
from trading_helper.windows import AutomationError, WindowController, WindowInfo

PLATFORM = WindowInfo(500, "Lark 考試 - cTrader 5.10.22", 0, 0, 1920, 1040)


class FakeUser32:
    def __init__(self):
        self.real = {PLATFORM.handle}

    def IsWindow(self, handle):
        return handle in self.real


class CoverGuardTests(unittest.TestCase):
    def setUp(self):
        self.controller = WindowController(SimpleNamespace(guard=lambda: None))
        self.parked = []
        self.controller._park_mouse = lambda window: self.parked.append(window.handle)
        self.controller._cover_name = lambda root: "LINE"
        self.controller._window_pid = lambda handle: 7
        self.patches = [patch.object(windows, "user32", FakeUser32()),
                        patch.object(windows, "note_window_touch", lambda text: None),
                        patch.object(windows.time, "sleep", lambda seconds: None)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def test_nothing_on_top_clicks_at_once(self):
        self.controller._cover_at = lambda *args: 0
        self.controller._wait_point_clear(PLATFORM, 1500, 500)
        self.assertEqual(self.parked, [])

    def test_a_tooltip_closes_once_the_mouse_moves_off(self):
        answers = iter([900, 900, 0])
        self.controller._cover_at = lambda *args: next(answers)
        self.controller._wait_point_clear(PLATFORM, 1500, 500)
        self.assertEqual(self.parked, [PLATFORM.handle])   # moved off once, then clicked

    def test_still_covered_stops_without_clicking(self):
        self.controller._cover_at = lambda *args: 900
        clock = iter(range(0, 100))
        with patch.object(windows.time, "monotonic", lambda: next(clock)):
            with self.assertRaises(AutomationError) as caught:
                self.controller._wait_point_clear(PLATFORM, 1500, 500)
        self.assertIn("被「LINE」擋住", str(caught.exception))
        self.assertIn("這一下沒有點", str(caught.exception))

    def test_unknown_window_handle_is_not_checked(self):
        """Offline tests and fake windows: nothing real to look at."""
        self.controller._cover_at = lambda *args: self.fail("checked a fake window")
        self.controller._wait_point_clear(WindowInfo(1, "fake", 0, 0, 10, 10), 5, 5)


class CoverAtTests(unittest.TestCase):
    """Which top-level window a click would reach."""

    def setUp(self):
        self.controller = WindowController(SimpleNamespace(guard=lambda: None))
        self.pids = {500: 7, 600: 7, 900: 9}
        self.controller._window_pid = lambda handle: self.pids.get(handle, 0)

    def cover(self, root, tooltip=False):
        fake = SimpleNamespace(WindowFromPoint=lambda point: root + 1,
                               GetAncestor=lambda hit, flag: root)
        with patch.object(windows, "user32", fake), \
                patch.object(WindowController, "_is_tooltip", staticmethod(lambda *a: tooltip)):
            return self.controller._cover_at(10, 10, 500, 7)

    def test_the_platform_itself(self):
        self.assertEqual(self.cover(500), 0)

    def test_platform_order_window_or_dropdown_is_not_a_cover(self):
        self.assertEqual(self.cover(600), 0)

    def test_platform_tooltip_is_a_cover(self):
        self.assertEqual(self.cover(600, tooltip=True), 600)

    def test_another_program_is_a_cover(self):
        self.assertEqual(self.cover(900), 900)


if __name__ == "__main__":
    unittest.main()
