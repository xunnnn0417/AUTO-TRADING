"""Offline: a platform whose money per point per lot differs from the
sheet's (2026-12-10: Lark cTrader SPX500 is $10, the sheet said $1 - the
panel showed 10x the planned loss). LAB checks it on the platform, remembers
it per 方案 / account, converts the lots (same money), and stops on anything
it cannot check the first time. No window, platform, sheet or account is
touched."""
import dataclasses
import os
import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper import mt5_native_readonly as mt5ro
from trading_helper.automation import ContractConverted, PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.products import (
    apply_sheet_product, clean_contract, learned_contract, lot_for_contract,
    usd_per_point, with_platform_contracts,
)
from trading_helper.single_live import display_contract
from trading_helper.windows import AutomationError, WindowInfo

from test_ctrader_conversion_check import FakeCTrader, KEYS, WIN
from test_index_products import read


def spx(lot="31.20", sl="-9.9"):
    item = read("NAS100")
    item = dataclasses.replace(item, symbol="SPX500")
    return dataclasses.replace(
        item, internal=dataclasses.replace(item.internal, lot=D(lot), sl_points=D(sl)))


class ContractMathTests(unittest.TestCase):
    def test_clean_powers_of_ten_only(self):
        self.assertEqual(clean_contract(D("9.9"), D("1")), D("10"))
        self.assertEqual(clean_contract(D("0.0062"), D("0.62")), D("0.0062"))
        self.assertIsNone(clean_contract(D("1.5"), D("1")))      # not 10x
        self.assertIsNone(clean_contract(D("5"), D("1")))        # mini contract
        self.assertIsNone(clean_contract(D("0"), D("1")))

    def test_lots_keep_the_sheet_money(self):
        self.assertEqual(lot_for_contract(D("31.20"), D("1"), D("10")), D("3.1"))
        self.assertEqual(lot_for_contract(D("0.37"), D("100"), D("1")), D("37"))
        self.assertEqual(lot_for_contract(D("6.5"), D("1"), D("10")), D("0.65"))
        self.assertEqual(lot_for_contract(D("31.20"), D("1"), D("1.5")), D("21"))
        # small amounts: the nearest 0.01 lots when within 10%
        self.assertEqual(lot_for_contract(D("0.37"), D("1"), D("10")), D("0.04"))
        self.assertIsNone(lot_for_contract(D("0.04"), D("1"), D("10")))   # 0.004 lots

    def test_account_line_with_a_bullet(self):
        # Lark 真金 cTrader 5.10.22, read 2026-12-10 15:40 (the USD account
        # was taken for a non-dollar one and the fill stopped).
        from trading_helper.automation import _account_money
        self.assertEqual(_account_money("$\u00a053\u00a0473.45 \u2022 1:30"),
                         (True, D("53473.45")))
        self.assertEqual(_account_money("$ 48 894.19 · 1:30"), (True, D("48894.19")))
        self.assertEqual(_account_money("€ 50 000.00 \u2022 1:30"), (False, D("50000.00")))

    def test_any_confirmed_contract_is_used(self):
        from trading_helper.products import platform_contract
        self.assertEqual(platform_contract(D("9.9"), D("1")), D("10"))     # clean
        self.assertEqual(platform_contract(D("1.5"), D("1")), D("1.5"))    # adapt
        self.assertIsNone(platform_contract(D("0"), D("1")))

    def test_remembered_contract_only_for_the_same_account(self):
        self.assertEqual(learned_contract("10@5011291", "5011291"), D("10"))
        self.assertIsNone(learned_contract("10@5011291", "999"))
        self.assertIsNone(learned_contract("", "5011291"))
        self.assertIsNone(learned_contract("abc@1", "1"))

    def test_instruction_lots_for_the_platform(self):
        item = spx()
        used = with_platform_contracts(item, {"internal": D("10")})
        self.assertEqual(used.internal.lot, D("3.1"))
        self.assertEqual(used.internal_sheet_lot, D("31.20"))
        self.assertEqual(used.internal_platform_usd, D("10"))
        self.assertEqual(usd_per_point(used, "internal"), D("10"))
        self.assertEqual(used.external, item.external)            # other side as is
        self.assertIs(with_platform_contracts(used, {"internal": D("10")}), used)
        self.assertIs(with_platform_contracts(item, {"internal": D("1")}), item)
        # Money at SL stays the sheet's (within the 2.5% lot rounding).
        sheet = abs(item.internal.sl_points) * item.internal.lot * 1
        platform = abs(used.internal.sl_points) * used.internal.lot * 10
        self.assertLess(abs(platform - sheet) / sheet, D("0.025"))
        self.assertEqual(display_contract("SPX500", used, "internal"), 10.0)

    def test_gold_is_untouched(self):
        gold = read("黃金")
        self.assertIs(with_platform_contracts(gold, {"internal": D("100")}), gold)
        self.assertEqual(display_contract("GOLD", gold, "internal"), 100)
        self.assertIsNone(usd_per_point(gold, "internal"))

    def test_sheet_dollar_rows_are_the_sheets_contract(self):
        calc = {"A43": "目前每手每點$", "B43": "10",
                "A51": "目前場外每手每點$(Bybit MT5)", "B51": "1"}
        mapped = apply_sheet_product({"symbol": "x", "internal_sl_points": "-9.9"},
                                     "SPX500", calc)
        self.assertEqual(mapped["internal_usd_per_point"], "10")
        self.assertEqual(mapped["external_usd_per_point"], "1")
        old = apply_sheet_product({"symbol": "x"}, "SPX500", {})
        self.assertNotIn("internal_usd_per_point", old)
        gold = {"symbol": "GOLD"}
        self.assertIs(apply_sheet_product(gold, "黃金", calc), gold)


class CTraderContractTests(unittest.TestCase):
    def automation(self, fake, account="5011291"):
        points = {k: {"id": k, "x_px": 10 + i, "y_px": 10, "window_width": 800,
                      "window_height": 600} for i, k in enumerate(KEYS)}
        self.config = {
            "platforms": {"cTrader": {
                "window_title": {"internal": "cTrader", "external": "cTrader"},
                "account_number": {"internal": account},
                "points": points}},
            "sheet": {"spreadsheet_url": "https://docs.google.com/a"},
        }
        from trading_helper.config import set_ctrader_mode_for_profile
        set_ctrader_mode_for_profile(self.config, "Alpha", "gooey")
        self.logs = []
        automation = PlatformAutomation(self.config, fake, MagicMock(),
                                        self.logs.append, profile_name="Alpha")
        automation._window_for_point = lambda *a: WIN
        return automation

    def fill(self, automation, item):
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(DemoUiBrokerPort, "_verify_instrument"), \
             patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=[]), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"):
            os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
            automation.fill("cTrader", "internal", item)

    def contract(self, automation, symbol="SPX500"):
        return automation.learned_ctrader("contract", "cTrader", "internal", symbol)

    def test_lark_spx500_ten_times_converts_then_fills(self):
        fake = FakeCTrader("1", 10)                  # Lark SPX500: $10 a point
        automation = self.automation(fake)
        with self.assertRaises(ContractConverted) as caught:
            self.fill(automation, spx())
        self.assertEqual(caught.exception.lot, D("3.1"))
        self.assertIn("31.2 → 3.1", str(caught.exception))
        self.assertEqual(self.contract(automation), "10@5011291")
        self.assertNotIn(("cTrader", "internal"), automation._last_verified_fills)
        # The GUI rebuilds the lots from the remembered contract: now it passes.
        used = with_platform_contracts(spx(), {"internal": D("10")})
        fake.writes.clear()
        self.fill(automation, used)
        self.assertEqual([v for k, v in fake.writes if k == "lot_input"], ["3.1"])
        self.assertTrue(any("止損金額核對通過" in x for x in self.logs))

    def test_odd_contract_is_adapted_too(self):
        # 2026-12-10: not a power of ten either - adapt, do not stop.
        fake = FakeCTrader("1", D("1.5"))
        automation = self.automation(fake)
        with self.assertRaises(ContractConverted) as caught:
            self.fill(automation, spx())
        self.assertEqual(caught.exception.lot, D("21"))
        self.assertEqual(self.contract(automation), "1.5@5011291")

    def test_lots_too_small_still_stop(self):
        fake = FakeCTrader("1", 10)
        automation = self.automation(fake)
        with self.assertRaises(AutomationError) as caught:
            self.fill(automation, spx(lot="0.04"))
        self.assertNotIsInstance(caught.exception, ContractConverted)
        self.assertIn("小於 0.01 手", str(caught.exception))

    def test_first_time_unreadable_rows_stop_then_trusted_once_checked(self):
        fake = FakeCTrader("1", 1, percent_ok=False)
        automation = self.automation(fake)
        with self.assertRaisesRegex(AutomationError, "第一次一定要核對.*未送單"):
            self.fill(automation, read("NAS100"))
        fake.percent_ok = True
        self.fill(automation, read("NAS100"))        # checked: remembered
        self.assertEqual(self.contract(automation, "NAS100"), "1@5011291")
        fake.percent_ok = False
        self.fill(automation, read("NAS100"))
        self.assertTrue(any("之前核對過" in x for x in self.logs))

    def test_gold_first_time_needs_its_rows_then_as_before(self):
        gold = FakeCTrader("0.01", 100, rows=False)
        automation = self.automation(gold)
        with self.assertRaisesRegex(AutomationError, "黃金還沒核對過.*未送單"):
            self.fill(automation, read("黃金"))
        gold.rows = True
        self.fill(automation, read("黃金"))
        self.assertEqual(self.contract(automation, "GOLD"), "100@5011291")
        lots = {v for k, v in gold.writes if k == "lot_input"}
        self.assertEqual(len(lots), 1)                # gold lots never change
        gold.rows = False
        self.fill(automation, read("黃金"))           # checked before: as before
        self.assertTrue(any("之前核對過" in x for x in self.logs))

    def test_another_bound_account_checks_again(self):
        fake = FakeCTrader("1", 1, percent_ok=False)
        automation = self.automation(fake, account="111")
        automation.learn_ctrader("contract", "cTrader", "internal", "NAS100", "1@999")
        with self.assertRaisesRegex(AutomationError, "第一次一定要核對"):
            self.fill(automation, read("NAS100"))

    def test_non_dollar_account_stops(self):
        fake = FakeCTrader("1", 1)
        original = fake.read_fill_snapshot

        def euro(*args, **kwargs):
            batch = original(*args, **kwargs)
            batch["account_text"] = "€ 50 000.00 · 1:30"
            return batch
        fake.read_fill_snapshot = euro
        automation = self.automation(fake)
        with self.assertRaisesRegex(AutomationError, "帳戶不是美元"):
            self.fill(automation, read("NAS100"))


class Mt5ContractTests(unittest.TestCase):
    terminal = "C:/MT5/terminal64.exe"

    def check(self, item, side, *, spec=None, error=None, learned=""):
        logs = []
        profile = {"account_number": {"external": "7344549"}}
        automation = PlatformAutomation({"platforms": {"MT5": profile},
                                         "sheet": {"spreadsheet_url": "u"}},
                                        MagicMock(), MagicMock(), logs.append,
                                        profile_name="Alpha")
        if learned:
            automation.learn_ctrader("contract", "MT5", "external", item.symbol, learned)
        main = WindowInfo(5, "7344549 - Bybit-Live: Hedge", 0, 0, 800, 600)
        order = WindowInfo(6, "Order: SP500, S&P", 0, 0, 400, 300)
        reader = MagicMock(return_value=spec, side_effect=error)
        with patch.object(mt5ro, "terminal_path_for_window", return_value=self.terminal), \
             patch.object(mt5ro, "read_mt5_symbol_spec", reader):
            automation._check_mt5_symbol_spec(
                "場外", main, order, item, side, role="external",
                platform="MT5", profile=profile)
        return logs, automation

    @staticmethod
    def spec(per_point="1", step="0.1", currency="UST"):
        return {"name": "SP500", "currency": currency, "tick_size": D("0.01"),
                "tick_value": D(per_point) / 100, "volume_min": D("0.1"),
                "volume_step": D(step), "volume_max": D("1500")}

    def item(self, lot="5.60"):
        item = dataclasses.replace(read("NAS100"), symbol="SPX500")
        return dataclasses.replace(
            item, external=dataclasses.replace(item.external, lot=D(lot)))

    def test_same_contract_passes_and_is_remembered(self):
        item = self.item()
        _, automation = self.check(item, item.external, spec=self.spec())
        self.assertEqual(automation.learned_ctrader("contract", "MT5", "external", "SPX500"),
                         "1@7344549")

    def test_ten_times_contract_converts(self):
        item = self.item()
        with self.assertRaises(ContractConverted) as caught:
            self.check(item, item.external, spec=self.spec(per_point="10"))
        self.assertEqual(caught.exception.lot, D("0.56"))

    def test_unreadable_first_time_stops_then_trusted(self):
        item = self.item()
        with self.assertRaisesRegex(AutomationError, "第一次一定要核對.*未送單"):
            self.check(item, item.external, error=AutomationError("MT5 唯讀終端無法連線"))
        logs, _ = self.check(item, item.external, learned="1@7344549",
                             error=AutomationError("MT5 唯讀終端無法連線"))
        self.assertIn("之前核對過", logs[-1])

    def test_wrong_step_and_currency_stop(self):
        item = self.item("5.65")
        with self.assertRaisesRegex(AutomationError, "0.1 的倍數.*未送單"):
            self.check(item, item.external, spec=self.spec())
        item = self.item()
        with self.assertRaisesRegex(AutomationError, "帳戶幣別是 EUR"):
            self.check(item, item.external, spec=self.spec(currency="EUR"))


class GuiRelaunchTests(unittest.TestCase):
    def owner(self):
        from trading_helper.gui import TradingHelperApp
        owner = SimpleNamespace(
            profiles=SimpleNamespace(active_name="Alpha"),
            store=SimpleNamespace(data={"sheet": {"spreadsheet_url": "u"}}),
            instruction=SimpleNamespace(internal=SimpleNamespace(lot=D("3.1")),
                                        external=SimpleNamespace(lot=D("0.56"))),
            _refresh_random_tpsl=MagicMock(),
            _flash_with_phone=MagicMock(), _start_fill_worker=MagicMock(),
            signals=SimpleNamespace(error=SimpleNamespace(emit=MagicMock())),
        )

        def handle(data):
            with patch("trading_helper.gui.QTimer.singleShot",
                       lambda _ms, _ctx, fn: fn()):
                TradingHelperApp._after_contract_converted(owner, data)
        owner.handle = handle
        return owner

    @staticmethod
    def data(platforms, role="internal", lot="3.1", profile="Alpha"):
        # Each run of the same click builds a new (roles, platforms) tuple
        # around the SAME platforms dict.
        return {"profile_name": profile, "sheet_url": "u", "message": "換算。",
                "request": (("internal", "external"), platforms),
                "role": role, "lot": D(lot)}

    def test_fills_again_once_per_side_then_stops(self):
        owner = self.owner()
        platforms = {"internal": "cTrader", "external": "MT5"}
        owner.handle(self.data(platforms))
        owner.handle(self.data(platforms, "external", "0.56"))   # the other side
        self.assertEqual(owner._start_fill_worker.call_count, 2)
        owner.handle(self.data(platforms))                        # same side again
        self.assertEqual(owner._start_fill_worker.call_count, 2)
        self.assertIn("沒有送單", owner.signals.error.emit.call_args.args[0])
        # A new click (new platforms dict) may convert again.
        owner.handle(self.data(dict(platforms)))
        self.assertEqual(owner._start_fill_worker.call_count, 3)

    def test_not_converted_or_other_profile_never_fills_again(self):
        owner = self.owner()
        owner.handle(self.data({}, lot="9.9"))                    # lots not remade
        owner._start_fill_worker.assert_not_called()
        owner.handle(self.data({}, profile="Beta"))
        owner._start_fill_worker.assert_not_called()
        self.assertEqual(owner.signals.error.emit.call_count, 2)


if __name__ == "__main__":
    unittest.main()
