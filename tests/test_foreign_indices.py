"""Offline: GER40 (EUR) / JPN225 (JPY) filled with the sheet's dollar values.

運算區 B43 = 場內 Lark cTrader $ per point per lot, B51 = 場外 Bybit MT5 $
(both already converted). No window, platform, sheet or account is touched.
"""
import os
import unittest
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import mt5_native_readonly as mt5ro
from trading_helper import products, random_targets
from trading_helper.automation import PlatformAutomation, _mt5_symbol_candidates
from trading_helper.demo_broker_port import CTRADER_DESCRIPTIONS, DemoUiBrokerPort
from trading_helper.live_pnl import LivePnlMonitor
from trading_helper.single_live import display_contract
from trading_helper.windows import AutomationError

from test_index_products import read
from test_ctrader_conversion_check import ConversionFillTests, FakeCTrader

LABELS = {"A43": "目前每手每點$", "A51": "目前場外每手每點$(Bybit MT5)"}
GER40 = {**LABELS, "B43": "1.08199", "B51": "1.08199", "B46": "5.8"}
JPN225 = {**LABELS, "B43": "0.621589", "B51": "0.00621589", "B46": "21.15"}
JPN225_IC = {**JPN225, "B43": "0.00621589"}      # IC cTrader test platform: ¥1


class SheetValueTests(unittest.TestCase):
    def test_synced_sheet_gives_both_sides_in_dollars(self):
        for name, calc, inside, outside in (("GER40", GER40, "1.08199", "1.08199"),
                                            ("日經", JPN225, "0.621589", "0.00621589")):
            with self.subTest(name=name):
                item = read(name, calc)
                self.assertEqual(item.internal_usd_per_point, D(inside))
                self.assertEqual(item.external_usd_per_point, D(outside))
                self.assertEqual(products.index_currency_block(item), "")
                if name == "日經":       # paused by the user 2026-12-10
                    self.assertIn("暫停", products.index_entry_block(item, "測試"))
                    continue
                self.assertEqual(products.index_entry_block(item, "測試"), "")
                # Every 方案 since 2026-12-10 (before: 「測試」 only).
                self.assertEqual(products.index_entry_block(item, "Lark_50k_考試"), "")

    def test_unsynced_or_wrong_rows_still_stop(self):
        bad = {
            "沒有 B51（三份 LAB 表還沒同步）": {"A43": LABELS["A43"], "B43": "1.08199"},
            "B43 還是黃金那列": {**GER40, "B43": "100", "B51": "100"},
            "標題不對": {**GER40, "A51": "目前場外手數級距"},
            "兩邊匯率對不上": {**GER40, "B51": "1.2"},
            "空白": {**LABELS},
        }
        for why, calc in bad.items():
            with self.subTest(why=why):
                item = read("GER40", calc)
                self.assertIsNone(item.internal_usd_per_point)
                block = products.index_currency_block(item)
                self.assertIn("歐元", block)
                self.assertIn("B43", block)
                self.assertIn("歐元", products.index_entry_block(item, "測試"))
        # JPN225 rows swapped (¥100 vs ¥1 side) do not pass either.
        swapped = read("JPN225", {**JPN225, "B43": "0.00621589", "B51": "0.621589"})
        self.assertIn("日圓", products.index_currency_block(swapped))

    def test_ic_test_platform_nikkei_yen1_passes(self):
        # 「測試」方案's IC cTrader JP225: ¥1 per point per lot, whole lots.
        item = read("JPN225", JPN225_IC)
        self.assertEqual(item.internal_usd_per_point, D("0.00621589"))
        self.assertEqual(item.external_usd_per_point, D("0.00621589"))
        self.assertEqual(products.index_currency_block(item), "")
        # Not a rate for either contract (¥100 / ¥1): still stops.
        odd = read("JPN225", {**JPN225, "B43": "0.0621589"})
        self.assertIn("日圓", products.index_currency_block(odd))

    def test_gold_and_dollar_indices_unchanged(self):
        gold = read("黃金", GER40)
        self.assertEqual(read.extra_reads, 0)
        self.assertIsNone(gold.internal_usd_per_point)
        nas = read("NAS100", {**GER40, "B43": "1", "B51": "1"})
        # Since 2026-12-10 a dollar index keeps the sheet's own B43 / B51 too
        # (the lots were made with it); $1 here = the table, nothing changes.
        self.assertEqual(nas.internal_usd_per_point, D("1"))
        self.assertEqual(nas.external_usd_per_point, D("1"))
        self.assertEqual(random_targets.contract_size("NAS100"), D("1"))
        self.assertEqual(random_targets.contract_size("GOLD"), D("100"))
        self.assertEqual(display_contract("GOLD"), 100)
        self.assertEqual(display_contract("NAS100"), 1.0)

    def test_known_lark_names(self):
        self.assertEqual(CTRADER_DESCRIPTIONS["GER40"], "German DAX 40")
        self.assertEqual(CTRADER_DESCRIPTIONS["JPN225"], "Japan Nikkei 225")
        self.assertNotIn("SPX500", CTRADER_DESCRIPTIONS)


class MoneyTests(unittest.TestCase):
    def test_no_dollar_amount_without_the_sheet_value(self):
        self.assertIsNone(random_targets.contract_size("GER40"))
        self.assertIsNone(random_targets.contract_size("JPN225"))
        self.assertIsNone(display_contract("JPN225"))
        self.assertEqual(random_targets.money(10, 1, "JPN225"), "")

    def test_each_side_uses_its_own_dollar_value(self):
        item = read("JPN225", JPN225)
        self.assertAlmostEqual(display_contract("JPN225", item, "internal"), 0.621589)
        self.assertAlmostEqual(display_contract("NIKKEI225", item, "external"), 0.00621589)
        text = random_targets.example(item, {"tp_down": D(10), "tp_up": D(10),
                                             "sl_down": D(10)}, "sl")
        # 65.2 points (index step 0.1) x 6.53 lots x $0.621589 ≈ $265
        self.assertIn("（$265）", text)


class Mt5SpecTests(unittest.TestCase):
    NIKKEI = {"name": "Nikkei225", "currency": "UST", "tick_size": D("0.01"),
              "tick_value": D("0.00006216508560132288"), "volume_min": D("1"),
              "volume_step": D("1"), "volume_max": D("20000")}
    GER = {"name": "GER40", "currency": "UST", "tick_size": D("0.01"),
           "tick_value": D("0.0108224"), "volume_min": D("0.1"),
           "volume_step": D("0.1"), "volume_max": D("1500")}

    def test_bybit_specs_pass_with_sheet_dollars(self):
        self.assertEqual(mt5ro.mt5_spec_problem(self.NIKKEI, contract=D("0.00621589"),
                                                lot=D("350")), "")
        self.assertEqual(mt5ro.mt5_spec_problem(self.GER, contract=D("1.08199"),
                                                lot=D("1.2")), "")

    def test_whole_lots_max_and_wrong_contract_stop(self):
        self.assertIn("1 的倍數", mt5ro.mt5_spec_problem(
            self.NIKKEI, contract=D("0.00621589"), lot=D("350.5")))
        self.assertIn("單筆最多 20000", mt5ro.mt5_spec_problem(
            self.NIKKEI, contract=D("0.00621589"), lot=D("20001")))
        self.assertIn("單筆最多 1500", mt5ro.mt5_spec_problem(
            self.GER, contract=D("1.08199"), lot=D("1500.1")))
        # ¥1 taken as $1 would be off by ~160x: stopped.
        self.assertIn("每點每手", mt5ro.mt5_spec_problem(
            self.NIKKEI, contract=D("1"), lot=D("350")))

    def test_old_cached_spec_without_max_still_works(self):
        spec = {k: v for k, v in self.GER.items() if k != "volume_max"}
        self.assertEqual(mt5ro.mt5_spec_problem(spec, contract=D("1.08199"), lot=D("2000")), "")

    def test_mixed_case_bybit_code_found_in_title(self):
        self.assertEqual(_mt5_symbol_candidates(
            "Order 12345678: Nikkei225, Nikkei Index Cash CFD (JPY)", "JPN225"), ["Nikkei225"])
        self.assertEqual(_mt5_symbol_candidates("GER40, GER40 Cash", "GER40"), ["GER40"])
        self.assertEqual(_mt5_symbol_candidates("Nikkei Index Cash", "JPN225"), [])
        # Gold: description words still skipped as before.
        self.assertEqual(_mt5_symbol_candidates("XAUUSD+, Gold", "GOLD"), ["XAUUSD+"])

    def test_fill_check_uses_the_sides_dollar_value(self):
        from trading_helper.windows import WindowInfo
        automation = PlatformAutomation({}, MagicMock(), MagicMock(), lambda *_: None)
        main = WindowInfo(5, "12345678 - Bybit-Live: Real", 0, 0, 800, 600)
        order = WindowInfo(6, "Order: Nikkei225", 0, 0, 400, 300)
        item = read("JPN225", JPN225, G8="350")
        with patch.object(mt5ro, "terminal_path_for_window", return_value="x"), \
             patch.object(mt5ro, "read_mt5_symbol_spec", return_value=self.NIKKEI) as reader:
            automation._check_mt5_symbol_spec("場外", main, order, item, item.external,
                                              role="external")
            self.assertEqual(reader.call_args.args[3], ["Nikkei225"])
            # ¥1 on MT5 vs the 場內 ¥100 value: a clean 100x - lots remade
            # (2026-12-10), never sent as they are.
            from trading_helper.automation import ContractConverted
            with self.assertRaisesRegex(ContractConverted, "1 手每點"):
                automation._check_mt5_symbol_spec("場內", main, order, item, item.external,
                                                  role="internal")


class CTraderMoneyTests(unittest.TestCase):
    automation = ConversionFillTests.automation
    writes = ConversionFillTests.writes

    def fill(self, automation, product, calc):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(DemoUiBrokerPort, "_verify_instrument"), \
             patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=[]), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"):
            os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
            automation.fill("cTrader", "internal", read(product, calc))

    def test_lark_panel_dollars_match_b43(self):
        # Lark shows dollars: ¥100 x JPYUSD per point per lot.
        fake = FakeCTrader("1", D("0.6216"))
        automation = self.automation(fake, gooey=True)
        self.fill(automation, "JPN225", JPN225)
        self.assertTrue(any("止損金額核對通過" in x for x in self.logs))

    def test_ic_panel_dollars_match_the_yen1_sheet(self):
        fake = FakeCTrader("1", D("0.0062"))
        automation = self.automation(fake, gooey=True)
        self.fill(automation, "JPN225", JPN225_IC)
        self.assertTrue(any("止損金額核對通過" in x for x in self.logs))

    def test_lark_sized_sheet_on_a_yen1_panel_stops(self):
        # Panel ¥1, sheet says ¥100: a clean 100x. Not sent; since 2026-12-10
        # the contract is remembered and the lots remade (x100).
        from trading_helper.automation import ContractConverted
        fake = FakeCTrader("1", D("0.0062"))
        automation = self.automation(fake, gooey=True)
        with self.assertRaises(ContractConverted) as caught:
            self.fill(automation, "JPN225", JPN225)
        item = read("JPN225", JPN225)
        self.assertGreater(caught.exception.lot, item.internal.lot * 90)

    def test_panel_in_yen_terms_stops(self):
        fake = FakeCTrader("1", 100)        # wrong: ¥100 shown as $100
        automation = self.automation(fake, gooey=True)
        from trading_helper.automation import ContractConverted
        with self.assertRaisesRegex(AutomationError, "日圓金額、不是美元") as caught:
            self.fill(automation, "JPN225", JPN225)
        self.assertNotIsInstance(caught.exception, ContractConverted)

    def test_unsynced_sheet_stops_before_typing(self):
        fake = FakeCTrader("1", D("1.08"))
        automation = self.automation(fake, gooey=True)
        with self.assertRaisesRegex(AutomationError, "歐元報價"):
            self.fill(automation, "GER40", {"B46": "5.8"})
        self.assertEqual(fake.writes, [])


class LiveBarTests(unittest.TestCase):
    def monitor(self):
        monitor = LivePnlMonitor.__new__(LivePnlMonitor)
        monitor._targets = {}
        monitor._save_targets = lambda: None
        return monitor

    def position(self):
        return NS(ticket=7, symbol="Nikkei225", type=0, volume=350.0, price_open=60000.0,
                  price_current=60010.0, sl=0.0, tp=0.0, profit=21.76, time_msc=1)

    def test_bybit_nikkei_bar_in_dollars(self):
        item = read("JPN225", JPN225, G8="350")
        monitor = self.monitor()
        monitor._read_account = lambda mt, entry: [self.position()]
        mt = NS(symbol_info=lambda _s: NS(trade_contract_size=1.0, trade_tick_size=0.01,
                                          trade_tick_value=0.0000621651))
        with patch("trading_helper.live_pnl.model", return_value={"ok": 1}) as model:
            monitor._state(mt, {"profile": "測試", "mt5_role": "external",
                                "instruction": item})
        saved = monitor._targets[7]
        # 場外 TP 65.5 pts x 350 lots x $0.00621651 ≈ $142.5, not ¥22,925.
        self.assertAlmostEqual(saved["mine"][0], 65.5 * 350 * 0.00621651, places=2)
        # 場內 SL 65.2 pts x 6.53 lots x $0.621589 ≈ $264.6.
        self.assertAlmostEqual(saved["other"][1], -65.2 * 6.53 * 0.621589, places=2)
        self.assertAlmostEqual(model.call_args.kwargs["mt5"].tp, saved["mine"][0], places=6)

    def test_without_the_sheet_value_no_bar(self):
        monitor = self.monitor()
        monitor._read_account = lambda mt, entry: [self.position()]
        mt = NS(symbol_info=lambda _s: NS(trade_contract_size=1.0, trade_tick_size=0.01,
                                          trade_tick_value=0.0000621651))
        state = monitor._state(mt, {"profile": "測試", "mt5_role": "external",
                                    "instruction": read("JPN225", {})})
        self.assertIsNone(state)
        self.assertEqual(monitor._targets, {})


if __name__ == "__main__":
    unittest.main()
