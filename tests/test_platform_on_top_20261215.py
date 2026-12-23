"""The platform stays above every other window while LAB operates it
(2026-12-15): the always-on-top Jarvis card covered the order box and LAB had
to stop without clicking. No real windows, keys or clicks here."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from trading_helper import windows
from trading_helper.windows import (
    HWND_NOTOPMOST, HWND_TOPMOST, SWP_ASYNCWINDOWPOS, SWP_KEEP_PLACE, WindowController, WindowInfo,
    hold_on_top, platforms_on_top, release_left_on_top,
)

CTRADER = WindowInfo(500, "Lark 真金 - cTrader 5.10.22", 0, 0, 1920, 1040)
MT5 = WindowInfo(600, "7000001 - Bybit-Live", 0, 0, 1920, 1040)
ON_TOP = lambda handle: call(handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE)
# Without waiting for that window's program: giving back, LAB's hint.
LET_GO = GIVE_BACK = lambda handle: call(handle, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE | SWP_ASYNCWINDOWPOS)
HINT_ON_TOP = lambda handle: call(handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_KEEP_PLACE | SWP_ASYNCWINDOWPOS)


def fake_windows():
    """user32 that remembers which windows are on top."""
    api = MagicMock()
    api.on_top = set()
    api.IsWindow.return_value = 1

    def place(handle, where, *_args):
        (api.on_top.add if where is HWND_TOPMOST else api.on_top.discard)(handle)
        return 1
    api.SetWindowPos.side_effect = place
    api.GetWindowLongW.side_effect = lambda handle, _index: (
        windows.WS_EX_TOPMOST if handle in api.on_top else 0)
    return api


def nothing_left(test, seconds=5):
    """The background thread is done giving back."""
    until = time.monotonic() + seconds
    while windows._GIVING_BACK["on"] and time.monotonic() < until:
        time.sleep(0.01)
    test.assertFalse(windows._GIVING_BACK["on"])


class PlatformOnTopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "platforms-on-top.json"
        self.api = fake_windows()
        for item in (patch.object(windows, "user32", self.api),
                     patch.object(windows, "KEEP_ABOVE_PLATFORM", []),
                     patch.object(windows, "_OURS", {}),
                     patch.object(windows, "_OPERATIONS", []),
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
            self.controller.focus(CTRADER)
            # Only the one being operated: two platforms on top at once could
            # still cover each other (2026-12-22: only 場內 went in).
            self.assertEqual(self.positions(), [
                ON_TOP(500), LET_GO(500), ON_TOP(600), LET_GO(600), ON_TOP(500)])
            self.assertEqual(json.loads(self.file.read_text()), [[500, 501], [600, 601]])
        self.assertEqual(self.positions()[5:], [GIVE_BACK(500), GIVE_BACK(600)])
        self.assertFalse(self.file.exists())

    def test_staying_on_the_same_window_asks_windows_only_once(self):
        with platforms_on_top():
            for _ in range(5):
                self.controller.focus(CTRADER)
            self.assertEqual(self.positions(), [ON_TOP(500)])

    def test_two_windows_of_one_platform_are_not_given_back_for_each_other(self):
        with patch.object(windows, "_window_pid_of", lambda handle: 9), platforms_on_top():
            self.controller.focus(MT5)
            self.controller.focus(WindowInfo(601, "訂單", 100, 100, 1142, 563))
            self.assertEqual(self.positions(), [ON_TOP(600), ON_TOP(601)])

    def test_a_busy_platform_is_not_waited_for(self):
        self.api.SendMessageTimeoutW.return_value = 0
        with platforms_on_top():
            self.controller.focus(CTRADER)
        self.assertEqual(self.positions(), [HINT_ON_TOP(500), LET_GO(500)])
        # Not known to be given back yet: still listed, until it answers.
        self.assertEqual(json.loads(self.file.read_text()), [[500, 501]])
        self.api.SendMessageTimeoutW.return_value = 1
        nothing_left(self)
        self.assertFalse(self.file.exists())

    def test_windows_leaves_it_on_top_although_it_said_yes(self):
        """Seen on real windows about once in some hundred times: it was then
        taken for the user's own choice and stayed on top for good."""
        really, refused = self.api.SetWindowPos.side_effect, [2]

        def place(handle, where, *_args):
            if where is HWND_NOTOPMOST and refused[0]:
                refused[0] -= 1
                return 1
            return really(handle, where)
        self.api.SetWindowPos.side_effect = place
        with platforms_on_top():
            self.controller.focus(CTRADER)
        nothing_left(self)
        self.assertEqual((self.api.on_top, refused, windows._OURS), (set(), [0], {}))
        self.assertFalse(self.file.exists())

    def test_giving_back_never_comes_over_the_platform_operated_now(self):
        windows._OURS[600] = 601                 # MT5, left by the operation before
        self.api.on_top.add(600)
        with platforms_on_top():
            self.controller.focus(CTRADER)
            before = len(self.positions())
            windows._let_go(again={600})
            self.assertEqual(self.positions()[before:], [LET_GO(600)])     # no TOPMOST in between
            windows._OURS[600] = 601
            self.api.SendMessageTimeoutW.return_value = 0                  # busy: nothing more is queued
            before = len(self.positions())
            self.assertEqual(windows._let_go(), set())
            self.assertEqual(self.positions()[before:], [])
            self.api.SendMessageTimeoutW.return_value = 1
        nothing_left(self)

    def test_windows_does_not_put_it_on_top_although_it_said_yes(self):
        really, refused = self.api.SetWindowPos.side_effect, [1]

        def place(handle, where, *_args):
            if refused[0]:
                refused[0] -= 1
                return 1
            return really(handle, where)
        self.api.SetWindowPos.side_effect = place
        with platforms_on_top():
            self.controller.focus(CTRADER)
            self.assertEqual(self.api.on_top, {500})
            self.assertEqual(self.positions(), [ON_TOP(500), ON_TOP(500)])

    def test_the_next_operation_knows_what_lab_left_on_top(self):
        self.api.on_top.add(500)
        windows._OURS[500] = 501
        with platforms_on_top():
            self.controller.focus(CTRADER)
            # In use: a give-back still running for the operation before keeps off.
            before = len(self.positions())
            windows._let_go(first=True)
            self.assertEqual(len(self.positions()), before)
        self.assertEqual(self.positions()[-1], GIVE_BACK(500))
        self.assertEqual(windows._OURS, {})

    def test_labs_own_hint_stays_above_the_platform(self):
        """「按 ESC 或右鍵取消」 and the countdowns must stay readable."""
        windows.KEEP_ABOVE_PLATFORM[:] = [77, 88]
        self.api.IsWindowVisible.side_effect = lambda handle: handle == 77   # 88: hidden
        with platforms_on_top():
            self.controller.focus(CTRADER)
        self.assertEqual(self.positions()[:2], [ON_TOP(500), HINT_ON_TOP(77)])
        self.assertEqual(self.positions()[2:], [GIVE_BACK(500)])   # LAB's own hint is not touched after

    def test_given_back_also_when_the_operation_fails_or_is_stopped(self):
        with self.assertRaises(windows.AutomationError):
            with platforms_on_top():
                self.controller.focus(CTRADER)
                raise windows.AutomationError("停止")
        self.assertEqual(self.positions()[-1], GIVE_BACK(500))
        self.assertFalse(self.file.exists())

    def test_a_window_already_on_top_by_itself_stays_that_way(self):
        self.api.on_top.add(500)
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
        self.api.on_top.update({500, 600})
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
        self.api = fake_windows()
        for item in (patch.object(windows, "user32", self.api),
                     patch.object(windows, "KEEP_ABOVE_PLATFORM", []),
                     patch.object(windows, "_OURS", {}),
                     patch.object(windows, "_OPERATIONS", []),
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

    def test_covered_again_and_again_is_put_on_top_at_every_look(self):
        answers = iter([900, 900, 900, 900, 900, 0])     # two looks per round
        self.controller._cover_at = lambda *args: next(answers)
        with platforms_on_top():
            self.controller._wait_point_clear(CTRADER, 1500, 500)
        self.assertEqual(self.api.SetWindowPos.call_args_list.count(ON_TOP(500)), 3)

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


class RealWindowsTests(unittest.TestCase):
    """The same calls on real Windows windows, far outside the screen. A mock
    accepted the plain -1 that Windows itself refused, so nothing was ever on
    top. Shown, and with a thread of their own that handles their messages,
    like the platforms: for a window never shown, or of the asking thread,
    Windows often does not follow (measured 2026-12-22; other programs' shown
    windows: always)."""

    def setUp(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = (
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
        ready, over, self.made = threading.Event(), threading.Event(), []

        def own_thread():
            message = wintypes.MSG()
            handles = [int(user32.CreateWindowExW(0x08000080, "Static", "test", 0x90000000, -9000, -9000, 50, 50,
                                                  None, None, None, None)) for _ in range(2)]
            self.made.extend(handles)
            ready.set()
            while not over.wait(0.002):
                while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    user32.DispatchMessageW(ctypes.byref(message))
            for handle in handles:
                user32.DestroyWindow(handle)
        thread = threading.Thread(target=own_thread, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(5))
        self.addCleanup(thread.join, 5)
        self.addCleanup(over.set)
        self.pids = {handle: number for number, handle in enumerate(self.made, 1)}
        for item in (patch.object(windows, "KEEP_ABOVE_PLATFORM", []),
                     patch.object(windows, "_OURS", {}),
                     patch.object(windows, "_OPERATIONS", []),
                     patch.object(windows, "_remember_on_top", lambda: None),
                     patch.object(windows, "_window_pid_of", lambda handle: self.pids[handle])):
            item.start()
            self.addCleanup(item.stop)

    def given_back(self, *handles):
        """Windows may take a moment (asked again in the background)."""
        until = time.monotonic() + 5
        while (windows._GIVING_BACK["on"] or any(map(windows._is_topmost, handles))) and time.monotonic() < until:
            time.sleep(0.005)
        return [windows._is_topmost(handle) for handle in handles] == [False] * len(handles)

    def test_really_on_top_then_really_given_back(self):
        ctrader = self.made[0]
        with platforms_on_top():
            hold_on_top(ctrader)
            self.assertTrue(windows._is_topmost(ctrader))
        self.assertTrue(self.given_back(ctrader))

    def test_switching_platform_leaves_only_the_new_one_on_top(self):
        ctrader, mt5 = self.made
        with platforms_on_top():
            hold_on_top(ctrader)
            hold_on_top(mt5)
            self.assertTrue(windows._is_topmost(mt5))
            hold_on_top(ctrader)
            self.assertTrue(windows._is_topmost(ctrader))
        self.assertTrue(self.given_back(ctrader, mt5))


class OperationsUseItTests(unittest.TestCase):
    def test_platform_operations_and_closing_both_run_on_top(self):
        source = Path(windows.__file__).with_name("gui.py").read_text(encoding="utf-8")
        start = source.index("def run_broker_task() -> None:")
        body = source[start:source.index("def run_task() -> None:", start)]
        # The platforms are given back first, then the Jarvis card may return.
        self.assertIn("with self.windows.broker_window_session(), operation_busy(name), platforms_on_top():", body)
        self.assertIn('elif name == "兩邊平倉":', body)
        self.assertIn("release_left_on_top()", source)
        self.assertIn("KEEP_ABOVE_PLATFORM[:] = [int(self.operation_hint.winId())]", source)


if __name__ == "__main__":
    unittest.main()
