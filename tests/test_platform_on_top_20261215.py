"""The platform stays above every other window while LAB operates it
(2026-12-15): the always-on-top Jarvis card covered the order box and LAB had
to stop without clicking. No real windows, keys or clicks here."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from trading_helper import windows
from trading_helper.windows import (
    HWND_NOTOPMOST, HWND_TOPMOST, SWP_KEEP_PLACE, WindowController, WindowInfo,
    platforms_on_top, release_left_on_top,
)

CTRADER = WindowInfo(500, "Lark 真金 - cTrader 5.10.22", 0, 0, 1920, 1040)
MT5 = WindowInfo(600, "7000001 - Bybit-Live", 0, 0, 1920, 1040)
ON_TOP = lambda handle: call(handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE)
GIVE_BACK = lambda handle: call(handle, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE)


class PlatformOnTopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "platforms-on-top.json"
        self.api = MagicMock()
        self.api.GetWindowLongW.return_value = 0          # not on top by itself
        self.api.IsWindow.return_value = 1
        for item in (patch.object(windows, "user32", self.api),
                     patch.object(windows, "KEEP_ABOVE_PLATFORM", []),
                     patch.object(windows, "_on_top_file", lambda: self.file),
                     patch.object(windows, "_window_pid_of", lambda handle: handle + 1)):
            item.start()
            self.addCleanup(item.stop)
        self.controller = WindowController(SimpleNamespace(guard=lambda: None))
        self.controller._focus_now = MagicMock(side_effect=lambda window: window)

    def positions(self):
        return self.api.SetWindowPos.call_args_list

    def test_outside_an_operation_the_platform_is_only_brought_forward(self):
        self.controller.focus(CTRADER)
        self.api.SetWindowPos.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_during_an_operation_each_platform_is_on_top_then_given_back(self):
        with platforms_on_top():
            self.controller.focus(CTRADER)
            self.controller.focus(MT5)
            self.controller.focus(CTRADER)      # on top again at each focus
            self.assertEqual(self.positions(), [ON_TOP(500), ON_TOP(600), ON_TOP(500)])
            self.assertEqual(json.loads(self.file.read_text()), [[500, 501], [600, 601]])
        self.assertEqual(self.positions()[3:], [GIVE_BACK(500), GIVE_BACK(600)])
        self.assertFalse(self.file.exists())

    def test_labs_own_hint_stays_above_the_platform(self):
        """「按 ESC 或右鍵取消」 and the countdowns must stay readable."""
        windows.KEEP_ABOVE_PLATFORM[:] = [77, 88]
        self.api.IsWindowVisible.side_effect = lambda handle: handle == 77   # 88: hidden
        with platforms_on_top():
            self.controller.focus(CTRADER)
        self.assertEqual(self.positions()[:2], [ON_TOP(500), ON_TOP(77)])
        self.assertEqual(self.positions()[2:], [GIVE_BACK(500)])   # LAB's own hint is not touched after

    def test_given_back_also_when_the_operation_fails_or_is_stopped(self):
        with self.assertRaises(windows.AutomationError):
            with platforms_on_top():
                self.controller.focus(CTRADER)
                raise windows.AutomationError("停止")
        self.assertEqual(self.positions()[-1], GIVE_BACK(500))
        self.assertFalse(self.file.exists())

    def test_a_window_already_on_top_by_itself_stays_that_way(self):
        self.api.GetWindowLongW.return_value = windows.WS_EX_TOPMOST
        with platforms_on_top():
            self.controller.focus(CTRADER)
            self.assertFalse(self.file.exists())
        self.assertEqual(self.positions(), [ON_TOP(500)])

    def test_an_operation_inside_an_operation_gives_back_only_at_the_end(self):
        with platforms_on_top():
            with platforms_on_top():
                self.controller.focus(CTRADER)
            self.assertEqual(self.positions(), [ON_TOP(500)])
        self.assertEqual(self.positions(), [ON_TOP(500), GIVE_BACK(500)])

    def test_after_lab_closed_mid_operation_the_next_start_gives_it_back(self):
        self.file.write_text(json.dumps([[500, 501], [600, 999], [700, 701]]))
        self.api.GetWindowLongW.side_effect = lambda handle, index: (
            0 if handle == 700 else windows.WS_EX_TOPMOST)
        release_left_on_top()
        # 600 is now another program's window; 700 is not on top any more.
        self.assertEqual(self.positions(), [GIVE_BACK(500)])
        self.assertFalse(self.file.exists())

    def test_nothing_left_nothing_done_at_start(self):
        release_left_on_top()
        self.api.SetWindowPos.assert_not_called()


class CoverAfterOnTopTests(unittest.TestCase):
    """The click guard: something always-on-top that came up after the
    platform was put on top is answered by putting it on top once more."""

    def setUp(self):
        self.api = MagicMock()
        self.api.IsWindow.return_value = 1
        self.api.GetWindowLongW.return_value = 0
        for item in (patch.object(windows, "user32", self.api),
                     patch.object(windows, "KEEP_ABOVE_PLATFORM", []),
                     patch.object(windows, "_on_top_file", lambda: Path(tempfile.gettempdir()) / "no-such-dir" / "x.json"),
                     patch.object(windows, "note_window_touch", lambda text: None),
                     patch.object(windows.time, "sleep", lambda seconds: None)):
            item.start()
            self.addCleanup(item.stop)
        self.controller = WindowController(SimpleNamespace(guard=lambda: None))
        self.controller._window_pid = lambda handle: 7
        self.parked = []
        self.controller._park_mouse = lambda window: self.parked.append(window.handle)
        self.controller._cover_name = lambda root: "Jarvis"

    def test_covered_during_an_operation_goes_on_top_again_and_clicks(self):
        answers = iter([900, 0])
        self.controller._cover_at = lambda *args: next(answers)
        with platforms_on_top():
            self.controller._wait_point_clear(CTRADER, 1500, 500)
        self.assertIn(ON_TOP(500), self.api.SetWindowPos.call_args_list)
        self.assertEqual(self.parked, [])

    def test_still_covered_after_that_stops_without_clicking(self):
        self.controller._cover_at = lambda *args: 900
        clock = iter(range(0, 100))
        with patch.object(windows.time, "monotonic", lambda: next(clock)), platforms_on_top():
            with self.assertRaises(windows.AutomationError) as caught:
                self.controller._wait_point_clear(CTRADER, 1500, 500)
        self.assertIn("被「Jarvis」擋住", str(caught.exception))
        self.assertEqual(self.parked, [CTRADER.handle])

    def test_outside_an_operation_nothing_is_put_on_top(self):
        answers = iter([900, 0])
        self.controller._cover_at = lambda *args: next(answers)
        self.controller._wait_point_clear(CTRADER, 1500, 500)
        self.api.SetWindowPos.assert_not_called()


class OperationsUseItTests(unittest.TestCase):
    def test_platform_operations_and_closing_both_run_on_top(self):
        source = Path(windows.__file__).with_name("gui.py").read_text(encoding="utf-8")
        start = source.index("def run_broker_task() -> None:")
        body = source[start:source.index("def run_task() -> None:", start)]
        self.assertIn("with self.windows.broker_window_session(), platforms_on_top(), operation_busy(name):", body)
        self.assertIn('elif name == "兩邊平倉":', body)
        self.assertIn("release_left_on_top()", source)
        self.assertIn("KEEP_ABOVE_PLATFORM[:] = [int(self.operation_hint.winId())]", source)


if __name__ == "__main__":
    unittest.main()
