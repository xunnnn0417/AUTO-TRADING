"""Offline tests: NAS100 / US30 support, with gold kept exactly as before.

No window, platform, sheet or account is touched.
"""
import copy
import unittest
from decimal import Decimal as D
from unittest.mock import MagicMock, patch

from trading_helper import price_gap, products, random_targets
from trading_helper.auto_entry import AutoEntryWorkflow, DemoAccount, Position
from trading_helper.automation import PlatformAutomation
from trading_helper.config import DEFAULT_CONFIG
from trading_helper.demo_broker_port import CTRADER_DESCRIPTIONS, DemoUiBrokerPort
from trading_helper.sheets import SheetReader
from trading_helper.windows import AutomationError, WindowInfo


def grid(values):
    rows = [["" for _ in range(10)] for _ in range(12)]
    for ref, value in values.items():
        rows[int(ref[1:]) - 1][ord(ref[0]) - 65] = value
    return rows


BASE = {"C4": "多", "E8": "6.53", "E6": "-65.16", "F6": "530.04",
        "G8": "1.15", "G6": "-530.34", "H6": "65.46", "D6": "21000.5",
        "A6": "-12", "C6": "50,000", "E4": "-741.33"}


def read(product, calc=None, **cells):
    """calc: 運算區 B42:B50 (None = an old sheet without them)."""
    sheet = copy.deepcopy(DEFAULT_CONFIG["sheet"])
    reader = SheetReader()
    with patch.object(SheetReader, "read_a1_values", return_value=dict(calc or {})) as extra:
        item = reader._read_cells(grid({**BASE, "D2": product, **cells}), sheet)
    read.extra_reads = extra.call_count
    return item


class ProductTableTests(unittest.TestCase):
    def test_only_exact_index_names_switch_product(self):
        self.assertEqual(products.index_from_sheet("NAS100").code, "NAS100")
        self.assertEqual(products.index_from_sheet(" 那斯達克 ").code, "NAS100")
        self.assertEqual(products.index_from_sheet("us30").code, "US30")
        self.assertEqual(products.index_from_sheet("道瓊").code, "US30")
        for other in ("黃金", "", "白銀", "歐元", "加密貨幣", "NAS1000", "GOLD", None):
            self.assertIsNone(products.index_from_sheet(other), other)

    def test_more_indices_and_non_dollar_block(self):
        self.assertEqual(products.index_from_sheet("標普").code, "SPX500")
        self.assertEqual(products.index_from_sheet("德指").code, "GER40")
        self.assertEqual(products.index_from_sheet("日經").code, "JPN225")
        for code, expected in (("US500", "SPX500"), ("DE40.r", "GER40"),
                               ("JP225", "JPN225")):
            self.assertEqual(products.index_product(code).code, expected)
        self.assertEqual(products.index_currency_block("NAS100"), "")
        self.assertEqual(products.index_currency_block("GOLD"), "")
        self.assertIn("歐元", products.index_currency_block("GER40"))
        self.assertIn("日圓", products.index_currency_block("JPN225"))
        self.assertIn("歐元", products.index_entry_block("GER40", "測試"))
        # The table never claims a GooeyTrade name it has not seen (GER40 /
        # JPN225 were read in the Lark window on 2026-12-07).
        self.assertNotIn("SPX500", CTRADER_DESCRIPTIONS)
        self.assertEqual(CTRADER_DESCRIPTIONS["GER40"], "German DAX 40")

    def test_platform_codes_and_broker_suffixes(self):
        for code in ("NAS100", "USTEC", "US100", "NAS100.r", "USTEC+", "us100"):
            self.assertEqual(products.index_product(code).code, "NAS100", code)
        for code in ("US30", "DJ30", "WS30", "US30.a"):
            self.assertEqual(products.index_product(code).code, "US30", code)
        for code in ("GOLD", "XAUUSD", "XAUUSD.r", "US300", "NAS1000", "", None):
            self.assertIsNone(products.index_product(code), code)


class SheetReadTests(unittest.TestCase):
    def test_another_product_by_name_is_refused_not_read_as_gold(self):
        """白銀 there was filled as a gold trade without a word (2026-12-28)."""
        from trading_helper.models import ValidationError
        for product in ("白銀", "US100", "BTCUSD"):
            with self.subTest(product), self.assertRaisesRegex(ValidationError, "不認得"):
                read(product)

    def test_gold_and_unknown_product_read_exactly_as_before(self):
        no_cell = read("")
        for product in ("黃金", "一筆備註", "GOLD"):
            self.assertEqual(read(product), no_cell, product)
        self.assertEqual(no_cell.symbol, "GOLD")
        self.assertEqual(no_cell.point_size, D("0.01"))
        self.assertEqual(no_cell.price_digits, 2)
        self.assertEqual(no_cell.original_sl_points, D("-741.33"))
        self.assertEqual(no_cell.internal.sl_points, D("-65.16"))

    def test_gold_never_reads_the_calc_tab(self):
        read("黃金")
        self.assertEqual(read.extra_reads, 0)

    def test_index_reads_actual_stop_b50_and_multiplier_b46(self):
        calc = {"B42": "2", "B43": "1", "B44": "0.1", "B45": "是", "B46": "8.19",
                "B50": "-65.07"}
        item = read("NAS100", calc=calc)
        self.assertEqual(read.extra_reads, 1)
        self.assertEqual(item.internal.sl_points, D("-65.1"))     # B50, not E6 -65.16
        self.assertEqual(item.expected_sl_points, D("-65.16"))    # E6 stays the 預期止損
        self.assertEqual(item.original_sl_points, D("-741.33"))   # E4 = 黃金原值 × 倍數
        self.assertEqual(item.point_multiplier, D("8.19"))
        self.assertEqual(item.internal.lot, D("6.53"))
        # Wrong sign in B50 stops the read instead of sending it.
        from trading_helper.models import ValidationError
        with self.assertRaisesRegex(ValidationError, "B50"):
            read("NAS100", calc={**calc, "B50": "65.07"})
        # Old sheet (no table): as before.
        old = read("NAS100", calc={})
        self.assertIsNone(old.point_multiplier)
        self.assertIsNone(old.original_sl_points)
        self.assertEqual(old.internal.sl_points, D("-65.2"))

    def test_index_uses_its_own_symbol_pip_decimals_and_ignores_e4(self):
        item = read("NAS100")
        self.assertEqual(item.symbol, "NAS100")
        self.assertEqual(item.point_size, D("1"))
        self.assertEqual(item.price_digits, 1)
        self.assertIsNone(item.original_sl_points)
        # Distances rounded to the 0.1 index price step (half up).
        self.assertEqual(item.internal.sl_points, D("-65.2"))
        self.assertEqual(item.internal.tp_points, D("530.0"))
        self.assertEqual(item.external.sl_points, D("-530.3"))
        self.assertEqual(item.external.tp_points, D("65.5"))
        # Lots and the rest are untouched.
        self.assertEqual(item.internal.lot, D("6.53"))
        self.assertEqual(item.external.lot, D("1.15"))
        self.assertEqual(item.expected_sl_points, D("-65.16"))
        self.assertEqual(read("道瓊").symbol, "US30")


class FillValueTests(unittest.TestCase):
    def values(self, item, platform, gooey, base=None):
        return PlatformAutomation._field_values(
            None, platform, item.internal_direction, item.internal, item, base,
            ctrader_uses_point_size=gooey,
        )

    def test_gooeytrade_index_pips_equal_points(self):
        item = read("NAS100")
        self.assertEqual(
            [v for _, _, v in self.values(item, "GooeyTrade", True)],
            ["6.53", "-65.2", "530"],
        )

    def test_gold_pips_stay_hundredths(self):
        item = read("黃金")
        self.assertEqual(
            [v for _, _, v in self.values(item, "cTrader", True)],
            ["6.53", "-6516", "53004"],
        )
        self.assertEqual(
            [v for _, _, v in self.values(item, "cTrader", False)],
            ["6.53", "-65.16", "530.04"],
        )

    def test_index_on_original_ctrader_input_way_types_points(self):
        # No longer refused here: the panel's own price rows confirm (and if
        # needed fix) the pip right after typing - see the conversion tests.
        self.assertEqual(
            [v for _, _, v in self.values(read("US30"), "cTrader", False)],
            ["6.53", "-65.2", "530"],
        )

    def test_learned_pip_wins_over_the_input_way(self):
        item = read("NAS100")
        values = PlatformAutomation._field_values(
            None, "cTrader", item.internal_direction, item.internal, item,
            ctrader_uses_point_size=True, ctrader_pip=D("0.1"),
        )
        self.assertEqual([v for _, _, v in values], ["6.53", "-652", "5300"])

    def test_mt5_index_prices_use_one_decimal(self):
        item = read("NAS100")
        self.assertEqual(
            [v for _, _, v in self.values(item, "MT5", False, D("21000.53"))],
            ["6.53", "20935.3", "21530.5"],
        )


class _Win:
    def __init__(self, title):
        self.title, self.handle = title, 1


class _Text:
    def __init__(self, text, top=200):
        self.element_info = MagicMock(
            control_type="Text",
            automation_id="A_SymbolQuickInfoTemplates__TextBlock_Description_AId",
        )
        self._text, self._top = text, top

    def is_visible(self):
        return True

    def window_text(self):
        return self._text

    def rectangle(self):
        return MagicMock(left=1500, top=self._top)


class InstrumentCheckTests(unittest.TestCase):
    def port(self, symbol):
        port = DemoUiBrokerPort(None, lambda *_: None)
        port.set_expected_symbol(symbol)
        return port

    def check_ctrader(self, symbol, text):
        self.port(symbol)._verify_instrument(
            "cTrader", "internal", _Win("cTrader"), _controls=[_Text(text)])

    def test_ctrader_index_names_known_or_plainly_named(self):
        self.check_ctrader("NAS100", "US Nasdaq 100")
        self.check_ctrader("US30", "US Dow Jones 30")
        # Another broker's own full name is confirmed by its keywords.
        self.check_ctrader("NAS100", "USA NASDAQ 100 Index")
        self.check_ctrader("US30", "USA Dow Jones IA Index")
        self.check_ctrader("SPX500", "US SPX 500")
        for wrong in ("Gold vs US Dollar", "US Dow Jones 30", "US Tech 100 Mini",
                      "Nasdaq Dow Jones basket", ""):
            with self.assertRaises(AutomationError, msg=wrong):
                self.check_ctrader("NAS100", wrong)
        with self.assertRaises(AutomationError):
            self.check_ctrader("US30", "USA NASDAQ 100 Index")

    def test_scrolled_order_panel_is_named_not_called_a_wrong_product(self):
        # The test cTrader's panel scrolled 120 px: the right name sat at
        # top 86, outside the checked band, and LAB said "not 日經 225".
        for symbol, name in (("JPN225", "Japan Nikkei 225 Index"),
                             ("NAS100", "US Nasdaq 100"),
                             ("GOLD", "Gold vs US Dollar")):
            with self.assertRaises(AutomationError, msg=symbol) as caught:
                self.port(symbol)._verify_instrument(
                    "cTrader", "internal", _Win("cTrader"),
                    _controls=[_Text(name, top=86)])
            self.assertIn("捲", str(caught.exception))
            self.assertNotIn("不是", str(caught.exception))
        # A real other product still says so.
        with self.assertRaisesRegex(AutomationError, "不是"):
            self.check_ctrader("JPN225", "US Nasdaq 100")

    def test_first_confirmed_name_is_remembered_per_scheme(self):
        config = {"sheet": {"spreadsheet_url": "https://docs.google.com/a"}}
        automation = PlatformAutomation(config, MagicMock(), MagicMock(),
                                        lambda *_: None, profile_name="Alpha")
        logs = []
        port = DemoUiBrokerPort(automation, logs.append)
        port.set_expected_symbol("NAS100")
        port._verify_instrument("cTrader", "internal", _Win("cTrader"),
                                _controls=[_Text("USA NASDAQ 100 Index")])
        self.assertIn("第一次出現", logs[-1])
        self.assertEqual(
            automation.learned_ctrader("name", "cTrader", "internal", "NAS100"),
            "USA NASDAQ 100 Index")
        learned = config["ui"]["ctrader_learned"]
        self.assertEqual(len(learned), 1)
        # A name no keyword knows passes only once this scheme stored it.
        automation.learn_ctrader("name", "cTrader", "internal", "NAS100", "IDX-A")
        port._verify_instrument("cTrader", "internal", _Win("cTrader"),
                                _controls=[_Text("IDX-A")])
        with self.assertRaises(AutomationError):
            port._verify_instrument("cTrader", "external", _Win("cTrader"),
                                    _controls=[_Text("IDX-A")])
        automation.profile_name = "Beta"
        with self.assertRaises(AutomationError):
            port._verify_instrument("cTrader", "internal", _Win("cTrader"),
                                    _controls=[_Text("IDX-A")])

    def test_gold_name_check_unchanged(self):
        self.check_ctrader("GOLD", "Gold vs US Dollar")
        for wrong in ("Gold vs US Dollar Mini", "Silver vs US Dollar"):
            with self.assertRaises(AutomationError, msg=wrong):
                self.check_ctrader("GOLD", wrong)
        self.assertEqual(CTRADER_DESCRIPTIONS["GOLD"], "Gold vs US Dollar")

    def test_mt5_title_accepts_index_codes_only(self):
        for title in ("Order: NAS100", "Order: USTEC+", "訂單: US100.r"):
            self.port("NAS100")._verify_instrument("MT5", "external", _Win(title))
        for title in ("Order: XAUUSD", "Order: US30", "Order: NAS1000"):
            with self.assertRaises(AutomationError, msg=title):
                self.port("NAS100")._verify_instrument("MT5", "external", _Win(title))
        self.port("GOLD")._verify_instrument("MT5", "external", _Win("Order: XAUUSD+"))
        with self.assertRaises(AutomationError):
            self.port("GOLD")._verify_instrument("MT5", "external", _Win("Order: NAS100"))

    def test_filled_position_matches_across_broker_codes(self):
        account = DemoAccount("MT5", "1", "S", None, True)

        def check(actual, expected):
            AutoEntryWorkflow._validate_position(
                Position("9", "1", "MT5", actual, "BUY", D("1.15"), D("21000")),
                "MT5", "BUY", D("1.15"), account, expected)

        check("USTEC", "NAS100")
        check("NAS100.r", "NAS100")
        check("XAUUSD.r", "GOLD")
        for actual, expected in (("US30", "NAS100"), ("NAS100", "GOLD"),
                                 ("XAUUSD", "US30")):
            with self.assertRaises(AutomationError, msg=(actual, expected)):
                check(actual, expected)


class EntryGateTests(unittest.TestCase):
    def test_dollar_indices_sent_in_every_profile(self):
        # Opened to every 方案 on 2026-12-10 (before: 「測試」 only).
        for profile in ("測試", "測試2", "Lark_50k_考試", "Lark_50k_真金", ""):
            for symbol in ("NAS100", "US30", "SPX500", "GOLD"):
                self.assertEqual(products.index_entry_block(symbol, profile), "",
                                 (symbol, profile))

    def test_single_entry_without_exchange_rate_stops_before_any_platform_read(self):
        port = MagicMock()
        flow = AutoEntryWorkflow(port, MagicMock(), lambda: None, lambda *_: None)
        # (JPN225 is paused since 2026-12-10: GER40 shows the same stop.)
        with self.assertRaisesRegex(AutomationError, "歐元"):
            flow.prepare_single(read("GER40"), "internal", "cTrader",
                                "Lark_50k_考試", "https://sheet")
        port.inspect_account.assert_not_called()
        port.set_expected_symbol.assert_not_called()

    def test_dual_entry_without_exchange_rate_stops_before_any_platform_read(self):
        port = MagicMock()
        flow = AutoEntryWorkflow(port, MagicMock(), lambda: None, lambda *_: None)
        with self.assertRaisesRegex(AutomationError, "歐元"):
            flow.preflight_duplicate_entry(read("GER40"), "cTrader", "MT5",
                                           "Lark_50k_考試", "https://sheet")
        port.inspect_account.assert_not_called()


class FillInstrumentCheckTests(unittest.TestCase):
    """An index is checked against the open order's full name BEFORE any
    stop / target is typed; gold keeps its check at Send only."""

    class Stop(Exception):
        pass

    def automation(self):
        keys = ("lot_input", "sl_input", "tp_input", "sl_checkbox",
                "tp_checkbox", "buy_button", "sell_button")
        points = {k: {"id": k, "x_px": 10, "y_px": 10, "window_width": 800,
                      "window_height": 600} for k in keys}
        config = {"platforms": {"GooeyTrade": {
            "window_title": {"internal": "GooeyTrade", "external": "GooeyTrade"},
            "points": points}}}
        windows = MagicMock()
        windows.find.return_value = WindowInfo(1, "GooeyTrade cTrader", 0, 0, 800, 600)
        automation = PlatformAutomation(config, windows, MagicMock(), lambda *_: None)
        automation._window_for_point = lambda *a: WindowInfo(1, "GooeyTrade cTrader", 0, 0, 800, 600)
        return automation, windows

    def run_fill(self, product, verify):
        automation, windows = self.automation()
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(DemoUiBrokerPort, "_verify_instrument", verify), \
             patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=["c"]), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields",
                          side_effect=self.Stop):
            with self.assertRaises((self.Stop, AutomationError)) as caught:
                automation.fill("GooeyTrade", "internal", read(product))
        windows.click_and_type.assert_not_called()
        return caught.exception

    def test_index_wrong_product_stops_before_typing(self):
        verify = MagicMock(side_effect=AutomationError("cTrader 目前開單商品不是唯一的 US Nasdaq 100"))
        error = self.run_fill("NAS100", verify)
        self.assertIsInstance(error, AutomationError)
        verify.assert_called_once()

    def test_index_right_product_continues(self):
        verify = MagicMock()
        self.assertIsInstance(self.run_fill("NAS100", verify), self.Stop)
        verify.assert_called_once()
        self.assertEqual(verify.call_args.kwargs["_controls"], ["c"])

    def test_gold_fill_does_not_add_the_check(self):
        verify = MagicMock(side_effect=AssertionError("gold must not check here"))
        self.assertIsInstance(self.run_fill("黃金", verify), self.Stop)
        verify.assert_not_called()

    def test_panel_goes_back_to_top_before_the_direction_click(self):
        for product in ("黃金", "NAS100"):
            automation, windows = self.automation()
            logs = []
            automation.log = logs.append
            windows.ctrader_order_panel_to_top.return_value = True
            with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
                 patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
                 patch.object(DemoUiBrokerPort, "_verify_instrument"), \
                 patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=["c"]), \
                 patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields",
                              side_effect=self.Stop), \
                 self.assertRaises(self.Stop):
                automation.fill("GooeyTrade", "internal", read(product))
            names = [c[0] for c in windows.method_calls]
            self.assertLess(names.index("ctrader_order_panel_to_top"),
                            names.index("click"), product)
            point = windows.ctrader_order_panel_to_top.call_args.args[1]
            self.assertEqual(point, windows.click.call_args.args[1])
            self.assertTrue(any("捲回最上面" in line for line in logs), product)

    def test_panel_that_will_not_go_back_stops_before_any_click(self):
        automation, windows = self.automation()
        windows.ctrader_order_panel_to_top.side_effect = AutomationError("捲不回")
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             self.assertRaisesRegex(AutomationError, "捲不回"):
            automation.fill("GooeyTrade", "internal", read("NAS100"))
        windows.click.assert_not_called()
        windows.click_and_type.assert_not_called()


class OrderPanelScrollTests(unittest.TestCase):
    """windows.ctrader_order_panel_to_top: one hit-test, back to the top."""

    def run_scroll(self, percents, *, pid=7, scrollable=True):
        from types import SimpleNamespace as NS

        from trading_helper.windows import WindowController
        ctrl = WindowController(NS(guard=lambda: None))
        window = WindowInfo(5, "測試 - cTrader", -9, -9, 1929, 1029)
        ctrl.focus = lambda w: w
        ctrl._window_pid = lambda handle: 7
        values = list(percents)
        scroll = MagicMock(CurrentVerticallyScrollable=scrollable)
        type(scroll).CurrentVerticalScrollPercent = property(
            lambda _: values[0] if len(values) == 1 else values.pop(0))
        button = MagicMock()
        button.element_info.process_id, button.element_info.handle = pid, None
        del button.iface_scroll
        button.parent.return_value = viewer = MagicMock()
        viewer.element_info.handle = None
        viewer.iface_scroll = scroll
        with patch("pywinauto.uia_element_info.UIAElementInfo.from_point") as hit, \
             patch("pywinauto.controls.uiawrapper.UIAWrapper", return_value=button), \
             patch("trading_helper.windows.time.sleep"):
            result = ctrl.ctrader_order_panel_to_top(window, {
                "x_px": 1576, "y_px": 205,
                "window_width": 1938, "window_height": 1038})
        hit.assert_called_once_with(1567, 196)
        return result, scroll

    def test_scrolled_panel_goes_back_to_the_top(self):
        result, scroll = self.run_scroll([6.14, 6.14, 0.0])
        self.assertTrue(result)
        scroll.SetScrollPercent.assert_called_once_with(-1, 0)

    def test_panel_at_the_top_is_left_alone(self):
        result, scroll = self.run_scroll([0.0])
        self.assertFalse(result)
        scroll.SetScrollPercent.assert_not_called()

    def test_other_program_under_the_point_keeps_the_old_behavior(self):
        result, scroll = self.run_scroll([6.14], pid=99)
        self.assertFalse(result)
        scroll.SetScrollPercent.assert_not_called()

    def test_panel_that_stays_scrolled_stops(self):
        with patch("trading_helper.windows.time.monotonic",
                   side_effect=[0.0] + [5.0] * 10), \
             self.assertRaisesRegex(AutomationError, "捲回最上面再試"):
            self.run_scroll([6.14])


class DisplayTests(unittest.TestCase):
    def test_money_per_point(self):
        self.assertEqual(random_targets.contract_size("GOLD"), D("100"))
        self.assertEqual(random_targets.contract_size("XAUUSD"), D("100"))
        self.assertEqual(random_targets.contract_size("NAS100"), D("1"))
        self.assertEqual(random_targets.contract_size("US30"), D("1"))
        self.assertIsNone(random_targets.contract_size("EURUSD"))
        self.assertEqual(random_targets.money(D("65"), D("6.53"), "NAS100"), "$424")
        self.assertEqual(random_targets.money(D("7.41"), D("0.39"), "GOLD"), "$289")

    def test_one_side_live_money_uses_product_contract(self):
        from trading_helper.single_live import display_contract, target_from_position
        self.assertEqual(display_contract("GOLD"), 100)
        self.assertEqual(display_contract(""), 100)
        self.assertEqual(display_contract("NAS100"), 1.0)
        pos = Position("9", "1", "GooeyTrade", "NAS100", "BUY", D("2"), D("21000"),
                       D("20935"), D("21530"))
        target = target_from_position(profile="測試", role="internal", platform="GooeyTrade",
                                      position=pos, contract=display_contract(pos.symbol))
        self.assertEqual(target["sl_money"], -130.0)
        self.assertEqual(target["tp_money"], 1060.0)

    def test_random_targets_keep_index_step(self):
        drawn = random_targets.apply(read("NAS100"), {"tp": "1.07", "sl": "0.93"})
        self.assertEqual(drawn.internal.tp_points, D("567.1"))
        self.assertEqual(drawn.internal.sl_points, D("-60.6"))

    def test_price_gap_sampler_codes(self):
        self.assertEqual(price_gap._sampled_symbol("GOLD"), "GOLD")
        self.assertEqual(price_gap._sampled_symbol("XAUUSD"), "XAUUSD")
        self.assertEqual(price_gap._sampled_symbol("NAS100").split("|")[:4], ["NAS100", "USTEC", "US100", "NDX100"])
        line = next(x for x in price_gap.SAMPLER.splitlines() if x.startswith("keys ="))
        for base, keys in (("GOLD", ("XAUUSD", "GOLD")), ("XAUUSD", ("XAUUSD", "GOLD")),
                           ("NAS100|USTEC|US100", ("NAS100", "USTEC", "US100")),
                           ("EURUSD", ("EURUSD",))):
            scope = {"base": base}
            exec(line, {}, scope)
            self.assertEqual(scope["keys"], keys)


if __name__ == "__main__":
    unittest.main()
