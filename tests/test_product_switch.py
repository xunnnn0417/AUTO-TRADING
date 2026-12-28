"""按「填入兩邊」 when a platform shows another product: LAB switches it.

MT5: bring the product's chart to the front (a window message), since a new
order opens on the chart in front. cTrader: the order panel's product search.
Offline: every platform touch is a fake.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper import automation as automation_module
from trading_helper.automation import (
    PlatformAutomation, product_name, switched_products_line,
)
from trading_helper.demo_broker_port import DemoUiBrokerPort, WrongProductError
from trading_helper.entry_status_report import summarize_interruption_reason
from trading_helper.windows import AutomationError, WindowController, WindowInfo

MAIN = WindowInfo(500, "Hedge - ICMarketsSC-Demo", 0, 0, 1920, 1040)


class MatcherTests(unittest.TestCase):
    def test_chart_names_of_each_broker(self):
        gold = DemoUiBrokerPort.mt5_symbol_matcher("XAUUSD")
        self.assertTrue(gold("XAUUSD"))
        self.assertTrue(gold("XAUUSD+"))          # Bybit
        self.assertFalse(gold("XAGUSD"))
        nikkei = DemoUiBrokerPort.mt5_symbol_matcher("JPN225")
        self.assertTrue(nikkei("JP225"))           # IC
        self.assertTrue(nikkei("JPN225"))
        self.assertFalse(nikkei("US30"))
        nasdaq = DemoUiBrokerPort.mt5_symbol_matcher("NAS100")
        self.assertTrue(nasdaq("USTEC"))
        self.assertFalse(nasdaq("NAS1000"))

    def test_order_title_check_is_unchanged(self):
        """The MT5 order window title check uses the same matcher."""
        gold = DemoUiBrokerPort.mt5_symbol_matcher("XAUUSD")
        self.assertTrue(gold("訂單: XAUUSD - Gold vs US Dollar"))
        self.assertFalse(gold("訂單: US30 - US Wall Street 30 Index"))


class CodesAndLineTests(unittest.TestCase):
    def port(self, learned=""):
        automation = SimpleNamespace(learned_ctrader=lambda kind, *_: learned if kind == "code" else "")
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.automation = automation
        return port

    def test_codes_try_the_learned_one_first(self):
        self.assertEqual(self.port("JPN225").ctrader_symbol_codes("cTrader", "internal", "JPN225"),
                         ["JPN225", "JP225", "NIKKEI225", "NI225", "NK225", "JAPAN225"])
        self.assertEqual(self.port("JP225").ctrader_symbol_codes("cTrader", "internal", "JPN225"),
                         ["JP225", "JPN225", "NIKKEI225", "NI225", "NK225", "JAPAN225"])
        self.assertEqual(self.port().ctrader_symbol_codes("cTrader", "internal", "XAUUSD"),
                         ["XAUUSD", "GOLD"])

    def test_result_line(self):
        platforms = {"internal": "cTrader", "external": "MT5"}
        self.assertEqual(switched_products_line({}, platforms), "")
        self.assertEqual(
            switched_products_line({("cTrader", "internal"): "JP225", ("MT5", "external"): "JP225"},
                                   platforms),
            "已自動切換商品：場內 cTrader、場外 MT5 都改成 JP225")
        self.assertEqual(
            switched_products_line({("MT5", "external"): "JP225"}, platforms),
            "已自動切換商品：場外 MT5 改成 JP225")
        self.assertEqual(
            switched_products_line({("cTrader", "internal"): "JPN225", ("MT5", "external"): "JP225"},
                                   platforms),
            "已自動切換商品：場內 cTrader 改成 JPN225、場外 MT5 改成 JP225")

    def test_product_names(self):
        self.assertEqual(product_name("JPN225"), "日經 225")
        self.assertEqual(product_name("XAUUSD"), "黃金")


class Mt5ChartTests(unittest.TestCase):
    def setUp(self):
        self.controller = WindowController(SimpleNamespace(guard=lambda: None))
        self.active = 11
        self.sent = []
        self.controller._mt5_mdi_client = lambda handle: 99

        def send(handle, message, wparam=0, lparam=0):
            self.sent.append(message)
            if message == 0x0222:
                self.active = wparam
            return self.active if message == 0x0229 else 0

        self.controller._send_message = send
        self.charts = [(11, "XAUUSD"), (12, "JP225"), (13, "US30")]
        self.controller.mt5_charts = lambda main: self.charts

    def show(self, symbol):
        return self.controller.mt5_show_chart(
            MAIN, DemoUiBrokerPort.mt5_symbol_matcher(symbol), "沒有圖表")

    def test_right_chart_in_front_changes_nothing(self):
        self.assertEqual(self.show("XAUUSD"), "")
        self.assertNotIn(0x0222, self.sent)        # gold as before: nothing switched

    def test_switches_to_the_products_chart(self):
        self.assertEqual(self.show("JPN225"), "JP225")
        self.assertEqual(self.active, 12)

    def test_no_chart_of_the_product_stops(self):
        with self.assertRaises(AutomationError) as caught:
            self.show("NAS100")
        self.assertEqual(str(caught.exception), "沒有圖表")
        self.assertNotIn(0x0222, self.sent)

    def test_unreadable_chart_area_is_left_as_before(self):
        self.charts = []
        self.assertEqual(self.show("NAS100"), "")
        self.controller._mt5_mdi_client = lambda handle: 0
        self.assertEqual(self.show("NAS100"), "")


class FakePort:
    instances = []

    def __init__(self, automation, log, *args, **kwargs):
        self.checks = 0
        FakePort.instances.append(self)

    def set_expected_symbol(self, symbol):
        self.symbol = symbol

    def switch_symbol(self):
        return self.symbol

    def _fresh_form_controls(self, window):
        return []

    def ctrader_symbol_codes(self, platform, role, symbol):
        return ["JPN225", "JP225"]

    def _verify_instrument(self, platform, role, window, _controls=None):
        self.checks += 1
        if self.checks <= FakePort.wrong_checks:
            raise WrongProductError("cTrader 目前開單商品「Gold vs US Dollar」不是 日經 225，禁止送單。")


class CtraderSwitchTests(unittest.TestCase):
    def setUp(self):
        FakePort.instances = []
        self.picked = []
        self.learned = []
        windows = SimpleNamespace(
            ctrader_pick_symbol=lambda window, codes, near=None, like=None: (
                self.picked.append(codes) or self.pick_result))
        self.automation = PlatformAutomation.__new__(PlatformAutomation)
        self.automation.windows = windows
        self.automation.log = lambda text: None
        self.automation.switched_products = {}
        self.automation.learn_ctrader = lambda *args: self.learned.append(args)
        self.patches = [patch("trading_helper.demo_broker_port.DemoUiBrokerPort", FakePort),
                        patch.object(automation_module.time, "sleep", lambda s: None)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def ready(self):
        return self.automation._ctrader_product_ready(
            "cTrader", "internal", MAIN, "JPN225", "場內")

    def test_right_product_is_only_checked(self):
        FakePort.wrong_checks = 0
        self.pick_result = "JPN225"
        self.assertEqual(self.ready(), "checked")
        self.assertEqual(self.picked, [])

    def test_wrong_product_is_switched_then_checked(self):
        FakePort.wrong_checks = 1
        self.pick_result = "JP225"
        self.assertEqual(self.ready(), "switched")
        self.assertEqual(self.picked, [["JPN225", "JP225"]])
        self.assertEqual(self.learned, [("code", "cTrader", "internal", "JPN225", "JP225")])
        self.assertEqual(self.automation.switched_products, {("cTrader", "internal"): "JP225"})

    def test_nothing_found_stops_with_what_to_do(self):
        FakePort.wrong_checks = 99
        self.pick_result = ""
        clock = iter(range(100))
        with patch.object(automation_module.time, "monotonic", lambda: next(clock)), \
                self.assertRaises(AutomationError) as caught:
            self.ready()
        self.assertTrue(str(caught.exception).startswith("場內 cTrader 自動切換商品沒有成功"))
        self.assertIn("手動選 日經 225", str(caught.exception))

    def test_still_wrong_name_after_the_pick_stops(self):
        FakePort.wrong_checks = 99
        self.pick_result = "JP225"
        clock = iter(range(100))
        with patch.object(automation_module.time, "monotonic", lambda: next(clock)):
            with self.assertRaises(AutomationError):
                self.ready()
        self.assertEqual(self.learned, [])           # a wrong pick is never remembered
        self.assertEqual(self.automation.switched_products, {})


class Mt5ReadyTests(unittest.TestCase):
    def test_wrong_order_window_closed_then_chart_switched(self):
        closed, logs = [], []
        windows = SimpleNamespace(
            close_dialog=closed.append,
            mt5_show_chart=lambda main, matches, missing: "JP225")
        automation = PlatformAutomation.__new__(PlatformAutomation)
        automation.windows = windows
        automation.log = logs.append
        automation.switched_products = {}
        port = SimpleNamespace(
            switch_symbol=lambda: "JPN225",
            wrong_mt5_order_dialogs=lambda platform, role: (MAIN, [WindowInfo(77, "訂單: XAUUSD", 0, 0, 1, 1)]),
            mt5_symbol_matcher=DemoUiBrokerPort.mt5_symbol_matcher)
        automation._mt5_product_ready(port, "MT5", "external", MAIN, "場外")
        self.assertEqual(closed, [77])
        self.assertEqual(automation.switched_products, {("MT5", "external"): "JP225"})

    def test_missing_chart_message(self):
        seen = {}

        def show(main, matches, missing):
            seen["missing"] = missing
            raise AutomationError(missing)

        automation = PlatformAutomation.__new__(PlatformAutomation)
        automation.windows = SimpleNamespace(close_dialog=lambda h: None, mt5_show_chart=show)
        automation.log = lambda text: None
        automation.switched_products = {}
        port = SimpleNamespace(switch_symbol=lambda: "JPN225",
                               wrong_mt5_order_dialogs=lambda platform, role: (MAIN, []),
                               mt5_symbol_matcher=DemoUiBrokerPort.mt5_symbol_matcher)
        with self.assertRaises(AutomationError):
            automation._mt5_product_ready(port, "MT5", "external", MAIN, "場外")
        self.assertEqual(seen["missing"],
                         "場外 MT5 沒有 日經 225 的圖表，也沒辦法自動開一個；"
                         "請先在 MT5 開一個 日經 225 圖表（任何週期都可以）。")
        self.assertIn("Ctrl+M", summarize_interruption_reason("場外 MT5 填入失敗：" + seen["missing"], next_step=True))


if __name__ == "__main__":
    unittest.main()


class ProductChangeNoteTests(unittest.TestCase):
    """LAB 換商品: read the MT5 chart list only, say when one is missing."""

    def note(self, charts, sides=None):
        from trading_helper.gui import TradingHelperApp as MainWindow
        windows = SimpleNamespace(
            find_broker_main_for_display=lambda pattern, platform, expected_account: MAIN,
            mt5_charts=lambda window: charts)
        fake = SimpleNamespace(windows=windows, store=SimpleNamespace(data={"platforms": {
            "MT5": {"window_title": {"internal": "a", "external": "b"}, "account_number": {}}}}))
        return MainWindow._mt5_chart_note(fake, "JPN225", "JPN225",
                                          sides or {"internal": "cTrader", "external": "MT5"})

    def test_missing_chart_is_said(self):
        self.assertEqual(self.note([(1, "XAUUSD+"), (2, "NAS100")]),
                         "場外 MT5 還沒有 JPN225 的圖表，進場前請先在 MT5 開一個（任何週期都可以）。"
                         "按 Ctrl+M 叫出商品清單，把它拖到圖表區放開就會打開")

    def test_chart_there_says_nothing(self):
        self.assertEqual(self.note([(1, "XAUUSD"), (2, "JP225")]), "")

    def test_no_mt5_side_or_unreadable_says_nothing(self):
        self.assertEqual(self.note([(1, "XAUUSD")], {"internal": "cTrader", "external": "無"}), "")
        self.assertEqual(self.note(None), "")


class GoldUnchangedTests(unittest.TestCase):
    def test_gold_seen_at_the_last_check_is_not_read_again(self):
        FakePort.instances = []
        FakePort.wrong_checks = 0
        automation = PlatformAutomation.__new__(PlatformAutomation)
        automation.windows = SimpleNamespace(ctrader_pick_symbol=lambda *a, **k: self.fail("switched"))
        automation.log = lambda text: None
        automation.switched_products = {}
        automation.product_seen = {("cTrader", "internal"): (MAIN.handle, "XAUUSD")}
        with patch("trading_helper.demo_broker_port.DemoUiBrokerPort", FakePort):
            self.assertEqual(automation._ctrader_product_ready(
                "cTrader", "internal", MAIN, "XAUUSD", "場內"), "unchanged")
            self.assertEqual(FakePort.instances[-1].checks, 0)
            # another window, or another product last time: checked as usual
            automation.product_seen = {("cTrader", "internal"): (MAIN.handle, "")}
            self.assertEqual(automation._ctrader_product_ready(
                "cTrader", "internal", MAIN, "XAUUSD", "場內"), "checked")
