"""Something over the button (使用者 2026-12-22): the first order gives up
soon with nothing sent; from then on LAB waits longer, or one side stays
alone. cTrader's own notices count as in the way too."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import tests.test_ctrader_dynamic_submit_position as submit
from tests.test_close_cover_guard_20261222 import LINE, MAIN, Screen
from trading_helper import windows
from trading_helper.windows import AutomationError, WindowController


class WaitTests(unittest.TestCase):
    def blocked(self, committed=False, cover_seconds=None):
        """How long it waits for a cover that never leaves."""
        screen = Screen(self, *[LINE] * 5000)
        screen.committed = committed
        screen.controller.cover_seconds = cover_seconds
        screen.controller.cover_told = screen.told.append
        with self.assertRaisesRegex(AutomationError, "這一下沒有點"):
            screen.controller._wait_point_clear(MAIN, 5, 5)
        self.assertEqual(screen.told[0], "LINE")
        return screen.now

    def test_five_seconds_before_anything_was_sent(self):
        self.assertAlmostEqual(self.blocked(), 5, delta=0.5)

    def test_fifteen_once_an_order_was_sent(self):
        self.assertAlmostEqual(self.blocked(committed=True), 15, delta=0.5)

    def test_this_click_s_own_limit_comes_first(self):
        self.assertAlmostEqual(self.blocked(committed=True, cover_seconds=2.0), 2, delta=0.5)

    def test_it_goes_on_as_soon_as_the_way_is_free(self):
        screen = Screen(self, *[LINE] * 40)
        screen.committed = True
        screen.controller.cover_told = screen.told.append
        screen.controller._wait_point_clear(MAIN, 5, 5)
        self.assertLess(screen.now, 15)
        self.assertEqual(screen.told, ["LINE", ""])


class SubmitLimitTests(submit.DynamicCTraderPlaceOrderTests):
    """Which limit submit_once gives its one click."""

    def limit(self, committed, submit_deadline=None):
        seen, pages = [], self.automation.windows
        pages.COVER_WAIT_SECONDS, pages.cover_seconds = 5.0, None
        self.automation.emergency.committed = committed
        self.automation.emergency.commit = lambda: setattr(self.automation.emergency, "committed", True)
        pages.click.side_effect = lambda *_: seen.append(pages.cover_seconds)
        self.submit(submit_deadline=submit_deadline)
        self.assertIsNone(pages.cover_seconds)          # only for this one click
        self.assertEqual(len(seen), 1)
        return seen[0]

    def test_first_order(self):
        self.assertEqual(self.limit(False), 5.0)

    def test_second_order(self):
        self.assertIsNone(self.limit(True))             # -> the long wait

    def test_order_with_a_time_limit_stays_inside_it(self):
        with patch("trading_helper.demo_broker_port.time.monotonic", return_value=10.0):
            self.assertEqual(self.limit(True, submit_deadline=13.0), 3.0)
            self.buttons = [submit.FakeNativeButton()]
            self.assertAlmostEqual(self.limit(True, submit_deadline=10.2), 0.2)
            self.buttons = [submit.FakeNativeButton()]
            self.assertEqual(self.limit(True, submit_deadline=24.0), 5.0)

    def test_the_limit_is_taken_back_when_the_click_fails(self):
        pages = self.automation.windows
        pages.COVER_WAIT_SECONDS, pages.cover_seconds = 5.0, None
        pages.click.side_effect = AutomationError("被擋住")
        with self.assertRaises(AutomationError):
            self.submit()
        self.assertIsNone(pages.cover_seconds)


class PlatformNoticeTests(unittest.TestCase):
    def cover(self, class_name, pid=7):
        def name(handle, buffer, size):
            buffer.value = class_name
            return len(class_name)
        controller = WindowController(SimpleNamespace(guard=lambda: None))
        controller._window_pid = lambda handle: pid
        fake = SimpleNamespace(WindowFromPoint=lambda point: 601, GetAncestor=lambda hit, flag: 600,
                               GetClassNameW=name)
        with patch.object(windows, "user32", fake), \
                patch.object(WindowController, "_is_tooltip", staticmethod(lambda *a: False)):
            return controller._cover_at(1669, 588, 500, 7), controller._cover_name(600)

    def test_ctrader_s_own_notice_is_in_the_way(self):
        self.assertEqual(self.cover("HwndWrapper[DefaultDomain;Popup Notifications Thread;87dde3d4]"),
                         (600, "cTrader 通知"))

    def test_its_other_windows_are_not(self):
        with patch.object(WindowController, "_cover_name", Mock(return_value="")):
            self.assertEqual(self.cover("HwndWrapper[DefaultDomain;;75919e70]")[0], 0)


if __name__ == "__main__":
    unittest.main()
