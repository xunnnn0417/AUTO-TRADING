"""剛裝好的 MT5（「一鍵交易」沒開，2026-12-28）：下單後結果視窗會留著擋住主視窗，
「批量操作」選單也沒有。全部離線，不碰任何平台。"""
import unittest
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import bulk_close_calibration as bulk, windows as windows_mod
from trading_helper.auto_entry import DemoAccount, Position
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.windows import AutomationError, WindowController

MAIN, ORDER = NS(handle=11), NS(handle=22)


def pos(ticket="T1"):
    return Position(ticket, "111", "MT5", "XAUUSD", "BUY", D("0.1"), D("4100"), D("4090"), D("4120"))


class OrderWindowLeftOpenTests(unittest.TestCase):
    def setUp(self):
        self.said = []
        self.port = DemoUiBrokerPort(MagicMock(), self.said.append)
        self.port._account_binding[("MT5", "external")] = DemoAccount("MT5", "111", "S", True, True)
        self.close = self.port.automation.windows.close_left_dialog
        self.close.return_value = True

    def confirm(self, *, there=True, owned=True, sent=True):
        if sent:
            self.port._sent_order_windows["external"] = ORDER
        with patch.object(self.port, "_snapshot_positions_for_fill_confirmation", return_value=(pos(),)), \
                patch.object(self.port, "_bound", return_value=({}, MAIN)), \
                patch("win32gui.IsWindow", return_value=there), \
                patch.object(DemoUiBrokerPort, "_mt5_owned_order_dialog", return_value=owned):
            return self.port.confirm_new_position("MT5", "external", (), "BUY", D("0.1"), "111")

    def test_left_result_window_is_closed_once_the_fill_is_confirmed(self):
        self.assertEqual(self.confirm(), pos())
        self.close.assert_called_once_with(ORDER.handle)
        self.assertEqual(self.port._sent_order_windows, {})
        self.assertTrue(any("結果視窗已關閉" in line for line in self.said))

    def test_window_that_closed_itself_is_left_alone(self):
        self.assertEqual(self.confirm(there=False), pos())
        self.assertEqual(self.confirm(owned=False), pos())      # another window by now
        self.assertEqual(self.confirm(sent=False), pos())
        self.close.assert_not_called()
        self.assertEqual(self.said, [])

    def test_a_window_that_stays_never_undoes_the_fill(self):
        self.close.return_value = False
        self.assertEqual(self.confirm(), pos())
        self.assertIn("請手動關掉", self.said[-1])
        self.close.side_effect = OSError("x")
        self.assertEqual(self.confirm(), pos())
        self.assertIn("請手動關掉", self.said[-1])

    def test_not_confirmed_keeps_the_window_with_the_reason_on_it(self):
        self.port._sent_order_windows["external"] = ORDER
        with patch.object(self.port, "_snapshot_positions_for_fill_confirmation", return_value=()), \
                patch("trading_helper.demo_broker_port.time.monotonic", side_effect=[0, 0, 99, 99, 99]):
            with self.assertRaises(AutomationError):
                self.port.confirm_new_position("MT5", "external", (), "BUY", D("0.1"), "111")
        self.close.assert_not_called()

    def close_left(self, open_for):
        """The real close, with a window that is gone after `open_for` looks."""
        looks, user32 = iter([True] * open_for), MagicMock()
        user32.IsWindow.side_effect = lambda handle: next(looks, False)
        user32.IsWindowVisible.return_value = True
        clock = iter(range(0, 10_000))
        with patch.object(windows_mod, "user32", user32), \
                patch.object(windows_mod.time, "sleep"), \
                patch.object(windows_mod.time, "monotonic", lambda: next(clock) / 10):
            done = WindowController.close_left_dialog(MagicMock(), 22)
        return done, user32.PostMessageW.call_args_list

    def test_close_is_only_its_x_and_gives_up_in_time(self):
        self.assertEqual(self.close_left(0), (True, []))
        done, sent = self.close_left(2)
        self.assertTrue(done)
        self.assertEqual({call.args for call in sent}, {(22, 0x0010, 0, 0)})
        self.assertFalse(self.close_left(10_000)[0])


class NoBulkMenuTests(unittest.TestCase):
    def test_says_which_mt5_setting_to_turn_on(self):
        clicks = []
        with patch.object(bulk, "find_mt5_menu_item", return_value=None):
            with self.assertRaisesRegex(AutomationError, "一鍵交易"):
                bulk.hover_mt5_bulk_actions(MAIN, lambda handle: 1, lambda *at: clicks.append(at))
        self.assertEqual(clicks, [])


if __name__ == "__main__":
    unittest.main()
