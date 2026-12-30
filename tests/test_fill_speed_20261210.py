"""2026-12-10 speed-ups and clearer stops, offline only (no real window,
platform, MT5 terminal or app data is touched)."""
from __future__ import annotations

import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper import mt5_native_readonly as native
from trading_helper.auto_entry import AutoEntryWorkflow, DemoAccount, Position
from trading_helper.automation import PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.windows import AutomationError, WindowInfo

MAIN = WindowInfo(7, "53099775 - ICMarketsSC-Demo: Demo Account - Hedge", 0, 0, 800, 600)
ORDER = WindowInfo(8, "Order: US30 - US Wall Street 30 Index", 0, 0, 400, 300)


class FakeSdk:
    def __init__(self, ticks, login="53099775", server="ICMarketsSC-Demo"):
        self.ticks, self.login, self.server = ticks, login, server
        self.calls = []

    def initialize(self, **kwargs):
        self.calls.append("initialize")
        return True

    def account_info(self):
        return SimpleNamespace(login=self.login, server=self.server)

    def symbol_info_tick(self, name):
        self.calls.append(("tick", name))
        return self.ticks.get(name)

    def shutdown(self):
        self.calls.append("shutdown")

    def __getattr__(self, name):          # never order_send / symbol_select
        raise AssertionError(f"MT5 {name} must not be called")


class Mt5QuoteReadTests(unittest.TestCase):
    def read(self, sdk, names=("US30",)):
        with patch.object(native.Path, "is_file", return_value=True):
            return native.read_mt5_quote("terminal64.exe", "53099775", "ICMarketsSC-Demo",
                                         names, sdk=sdk)

    def test_reads_bid_ask_of_the_first_known_name_read_only(self):
        sdk = FakeSdk({"US30": SimpleNamespace(bid=50440.6, ask=50441.3)})
        self.assertEqual(self.read(sdk, ("US30.cash", "US30")),
                         ("US30", D("50440.6"), D("50441.3")))
        self.assertEqual(sdk.calls[-1], "shutdown")

    def test_other_account_or_no_quote_stops(self):
        with self.assertRaisesRegex(AutomationError, "帳戶"):
            self.read(FakeSdk({"US30": SimpleNamespace(bid=1, ask=2)}, login="1"))
        with self.assertRaisesRegex(AutomationError, "報價"):
            self.read(FakeSdk({}))


class FillQuoteTests(unittest.TestCase):
    def automation(self):
        flow = PlatformAutomation.__new__(PlatformAutomation)
        flow.logs = []
        flow.log = flow.logs.append
        return flow

    def quote(self, flow, result, direction="BUY", role_text="場外"):
        with patch("trading_helper.mt5_native_readonly.read_mt5_quote", **result), \
                patch("trading_helper.mt5_native_readonly.terminal_path_for_window",
                      return_value="terminal64.exe"):
            instruction = SimpleNamespace(symbol="US30")
            return flow._mt5_api_quote(MAIN, ORDER, instruction, direction, role_text)

    def test_quote_from_the_read_only_link_replaces_ocr(self):
        flow = self.automation()
        price = self.quote(flow, dict(return_value=("US30", D("50440.6"), D("50441.3"))))
        expected = {"ask_price_right": D("50441.3"), "bid_price_left": D("50440.6")}[
            flow._mt5_price_point("場外", "BUY")]
        self.assertEqual(price, expected)
        self.assertIn("唯讀連線", flow.logs[-1])

    def test_unreadable_or_odd_quote_falls_back_to_ocr(self):
        for result in (dict(side_effect=AutomationError("MT5 唯讀終端無法連線")),
                       dict(return_value=("US30", D("50441.3"), D("50440.6"))),   # bid > ask
                       dict(return_value=("US30", D("40000"), D("50441.3")))):    # > 1 %
            flow = self.automation()
            self.assertIsNone(self.quote(flow, result), result)
            self.assertIn("改用畫面辨識", flow.logs[-1])


class EmptyCtraderNoTabFlipTests(unittest.TestCase):
    def test_nothing_to_close_reads_as_empty_without_touching_tabs(self):
        port = DemoUiBrokerPort(SimpleNamespace(), lambda _text: None)
        port.view_only = port.restore_minimized = True
        port._bound = MagicMock(return_value=({}, SimpleNamespace(handle=5, title="cTrader")))
        with patch("pywinauto.Desktop") as desktop, \
                patch.object(DemoUiBrokerPort, "_ctrader_nothing_to_close", return_value=True), \
                patch.object(DemoUiBrokerPort, "find_ctrader_tabs") as tabs:
            desktop.return_value.window.return_value.descendants.return_value = []
            self.assertEqual(port._ctrader_positions("cTrader", "internal", None), ())
        tabs.assert_not_called()


class FilledPositionMessageTests(unittest.TestCase):
    def test_says_which_part_differs(self):
        account = DemoAccount("cTrader", "10000003", "", None, True)
        position = Position("t1", "10000003", "cTrader", "DE40", "SELL", D("1.5"), D("25881.5"))
        with self.assertRaises(AutomationError) as caught:
            AutoEntryWorkflow._validate_position(position, "cTrader", "SELL", D("1.4"),
                                                 account, "GER40")
        text = str(caught.exception)
        self.assertIn("手數 1.5（應為 1.4）", text)
        self.assertNotIn("商品", text.split("（", 1)[1])   # DE40 is GER40


class IndexProductSeenTests(unittest.TestCase):
    def test_index_seen_at_the_last_check_is_read_again(self):
        # 2026-12-29: not reading it was why another user's NAS100 stopped on
        # every first press - his panel had gone back to gold in between.
        from tests.test_product_switch import FakePort, MAIN as PANEL
        FakePort.instances, FakePort.wrong_checks = [], 0
        flow = PlatformAutomation.__new__(PlatformAutomation)
        flow.windows = SimpleNamespace(ctrader_pick_symbol=lambda *a, **k: self.fail("switched"))
        flow.log = lambda text: None
        flow.switched_products = {}
        flow.product_seen = {("cTrader", "internal"): (PANEL.handle, "US30")}
        with patch("trading_helper.demo_broker_port.DemoUiBrokerPort", FakePort):
            self.assertEqual(flow._ctrader_product_ready(
                "cTrader", "internal", PANEL, "US30", "場內"), "checked")
            self.assertEqual(FakePort.instances[-1].checks, 1)
            flow.product_seen = {("cTrader", "internal"): (PANEL.handle, "GER40")}
            self.assertEqual(flow._ctrader_product_ready(
                "cTrader", "internal", PANEL, "US30", "場內"), "checked")


if __name__ == "__main__":
    unittest.main()


class PnlCheckTests(unittest.TestCase):
    """The real IC Demo closes of 2026-12-10 (MT5 history, read-only)."""

    @staticmethod
    def deal(entry, kind, volume, price, profit=0.0, symbol="DE40"):
        return SimpleNamespace(entry=entry, type=kind, volume=volume, price=price,
                               profit=profit, symbol=symbol)

    def test_ger40_and_us30_match_lab_money_per_point(self):
        from trading_helper.trade_pnl import pnl_check
        ger = pnl_check([self.deal(0, 0, 1.4, 25881.7), self.deal(1, 1, 1.4, 25873.9, -11.82)],
                        0.0108306 / 0.01)
        self.assertTrue(ger["ok"])
        self.assertEqual(ger["direction"], "BUY")
        self.assertEqual(ger["points"], "-7.8")
        us30 = pnl_check([self.deal(0, 1, 1.3, 50336.1, symbol="US30"),
                          self.deal(1, 0, 1.3, 50349.3, -17.16, symbol="US30")], 1.0)
        self.assertTrue(us30["ok"])
        self.assertEqual(us30["per_point_lot"], "1.000000")

    def test_wrong_money_per_point_is_flagged(self):
        from trading_helper.trade_pnl import pnl_check
        wrong = pnl_check([self.deal(0, 0, 1.4, 25881.7), self.deal(1, 1, 1.4, 25873.9, -11.82)], 1)
        self.assertFalse(wrong["ok"])            # GER40 counted as $1 a point: off by the EUR rate

    def test_incomplete_history_gives_nothing(self):
        from trading_helper.trade_pnl import pnl_check
        self.assertIsNone(pnl_check([self.deal(0, 0, 1.4, 25881.7)], 1))
