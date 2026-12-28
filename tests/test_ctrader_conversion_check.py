"""Offline: cTrader pip / money self-check after typing, and the read-only
MT5 symbol spec check. No window, platform, sheet or account is touched."""
import os
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper import mt5_native_readonly as mt5ro
from trading_helper.automation import (
    PlatformAutomation, _account_money, _mt5_symbol_candidates,
)
from trading_helper.config import set_ctrader_mode_for_profile
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.uia_inventory import ACCOUNT_DETAILS_ID
from trading_helper.windows import AutomationError, WindowController, WindowInfo

from test_index_products import read

KEYS = ("lot_input", "sl_input", "tp_input", "sl_checkbox", "tp_checkbox",
        "buy_button", "sell_button")
WIN = WindowInfo(1, "cTrader", 0, 0, 800, 600)


class FakeCTrader:
    """A cTrader order panel: typed pips -> price, % and money rows."""

    def __init__(self, pip, contract, *, rows=True, percent_ok=True,
                 truncate=False, balance=D("50000")):
        self.pip, self.contract, self.balance = D(pip), D(contract), balance
        self.rows, self.percent_ok, self.truncate = rows, percent_ok, truncate
        self.values, self.writes = {}, []
        self.price = D("50000")

    def find(self, pattern):
        return WIN

    def click(self, window, point):
        pass

    def click_and_type(self, window, point, value):
        key = point["id"]
        self.writes.append((key, value))
        if self.truncate and key in ("sl_input", "tp_input"):
            value = str(int(D(value)))      # the box drops every decimal
        self.values[key] = value

    def read_fill_snapshot(self, window, points, ctrader=False, _controls=None):
        sl = abs(D(self.values["sl_input"]))
        tp = abs(D(self.values["tp_input"]))
        lot = D(self.values["lot_input"])
        rows = None
        if self.rows:
            money = sl * self.pip * self.contract * lot
            percent = money / self.balance * 100 if self.percent_ok else D("0.5")
            rows = {
                "sl_price": f"{self.price - sl * self.pip:f}",
                "tp_price": f"{self.price + tp * self.pip:f}",
                "sl_percent": f"-{percent:.2f}", "sl_money": f"-{money:.2f}",
                "tp_percent": "0.01", "tp_money": "1",
            }
        return {"values": dict(self.values), "direction": "BUY",
                "checks": {"sl_checkbox": True, "tp_checkbox": True},
                "risk_rows": rows, "account_text": "$ 50 000.00 · 1:30"}


class ConversionFillTests(unittest.TestCase):
    def automation(self, fake, *, gooey=False):
        points = {k: {"id": k, "x_px": 10 + i, "y_px": 10, "window_width": 800,
                      "window_height": 600} for i, k in enumerate(KEYS)}
        self.config = {
            "platforms": {"cTrader": {
                "window_title": {"internal": "cTrader", "external": "cTrader"},
                "points": points}},
            "sheet": {"spreadsheet_url": "https://docs.google.com/a"},
        }
        if gooey:
            set_ctrader_mode_for_profile(self.config, "Alpha", "gooey")
        self.logs = []
        automation = PlatformAutomation(self.config, fake, MagicMock(),
                                        self.logs.append, profile_name="Alpha")
        automation._window_for_point = lambda *a: WIN
        return automation

    def fill(self, automation, product):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(DemoUiBrokerPort, "_verify_instrument"), \
             patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=[]), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"):
            os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
            automation.fill("cTrader", "internal", read(product))

    def writes(self, fake, key):
        return [value for k, value in fake.writes if k == key]

    def test_gold_right_pip_no_extra_write_and_money_checked(self):
        fake = FakeCTrader("0.01", 100)
        automation = self.automation(fake, gooey=True)
        self.fill(automation, "黃金")
        self.assertEqual(len(fake.writes), 3)
        self.assertEqual(self.writes(fake, "sl_input"), ["-6516"])
        self.assertTrue(any("止損金額核對通過" in x for x in self.logs))
        # Only the checked contract is remembered (2026-12-10), no pip.
        self.assertEqual(automation.learned_ctrader("pip", "cTrader", "internal", "GOLD"), "")
        self.assertEqual(
            automation.learned_ctrader("contract", "cTrader", "internal", "GOLD"), "100@")

    def test_wrong_pip_fixed_once_then_remembered(self):
        fake = FakeCTrader("0.01", 100)
        automation = self.automation(fake)          # original input way
        self.fill(automation, "黃金")
        self.assertEqual(self.writes(fake, "sl_input"), ["-65.16", "-6516"])
        self.assertEqual(self.writes(fake, "tp_input"), ["530.04", "53004"])
        self.assertTrue(any("自動改用 0.01 重填" in x for x in self.logs))
        self.assertEqual(
            automation.learned_ctrader("pip", "cTrader", "internal", "GOLD"),
            "0.01")
        verified = automation._last_verified_fills[("cTrader", "internal")]
        self.assertEqual(verified["values"]["sl_input"], D("-6516"))
        # Next fill types the remembered pip straight away.
        fake.writes.clear()
        self.fill(automation, "黃金")
        self.assertEqual(self.writes(fake, "sl_input"), ["-6516"])

    def test_index_on_another_brokers_pip(self):
        fake = FakeCTrader("0.1", 1)                # IC-like NAS100
        automation = self.automation(fake, gooey=True)
        self.fill(automation, "NAS100")
        self.assertEqual(self.writes(fake, "sl_input"), ["-65.2", "-652"])
        self.assertEqual(
            automation.learned_ctrader("pip", "cTrader", "internal", "NAS100"),
            "0.1")

    def test_money_mismatch_stops(self):
        # 10x the expected contract: never sent as is. Since 2026-12-10 a
        # clean power of ten is remembered and the lots remade (see
        # test_platform_contract); the fill itself still stops here.
        from trading_helper.automation import ContractConverted
        fake = FakeCTrader("1", 10)
        automation = self.automation(fake, gooey=True)
        with self.assertRaisesRegex(ContractConverted, "手數"):
            self.fill(automation, "NAS100")
        self.assertNotIn(("cTrader", "internal"), automation._last_verified_fills)

    def test_unclear_money_rows_block_the_first_time(self):
        # Before 2026-12-10 an unclear row was skipped; the first time on an
        # account it now has to be checked.
        fake = FakeCTrader("1", 10, percent_ok=False)
        automation = self.automation(fake, gooey=True)
        with self.assertRaisesRegex(AutomationError, "止損金額列無法確定.*第一次一定要核對"):
            self.fill(automation, "NAS100")

    def test_unreadable_rows(self):
        gold = FakeCTrader("0.01", 100, rows=False)
        automation = self.automation(gold, gooey=True)
        # Gold too: the first time on an account its rows must be read
        # (2026-12-10); once checked, unreadable rows go on as before.
        with self.assertRaisesRegex(AutomationError, "黃金還沒核對過"):
            self.fill(automation, "黃金")
        automation.learn_ctrader("contract", "cTrader", "internal", "GOLD", "100@")
        gold.writes.clear()
        self.fill(automation, "黃金")
        self.assertEqual(len(gold.writes), 3)
        self.assertTrue(any("讀不到止損下面的價格列" in x for x in self.logs))
        index = FakeCTrader("1", 1, rows=False)
        automation = self.automation(index, gooey=True)
        with self.assertRaisesRegex(AutomationError, "無法確認 那斯達克 100"):
            self.fill(automation, "NAS100")

    def test_unreadable_rows_with_huge_lots_name_the_platform_limit(self):
        # 2026-12-08: IC cTrader 日經 (¥1 a point) needed 335 lots; the
        # panel then showed no money row. Say so instead of 「換算」.
        import dataclasses
        index = FakeCTrader("1", 1, rows=False)
        automation = self.automation(index, gooey=True)
        item = read("NAS100")
        item = dataclasses.replace(
            item, internal=dataclasses.replace(item.internal, lot=D("335")))
        with patch.object(PlatformAutomation, "_verify_ctrader_account"),              patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"),              patch.object(DemoUiBrokerPort, "_verify_instrument"),              patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=[]),              patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"),              self.assertRaisesRegex(AutomationError, "335 手.*單筆上限"):
            os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
            automation.fill("cTrader", "internal", item)

    def test_dropped_decimals_switch_by_themselves(self):
        fake = FakeCTrader("0.01", 100, truncate=True)
        automation = self.automation(fake)
        self.fill(automation, "黃金")
        self.assertEqual(self.writes(fake, "sl_input")[-1], "-6516")
        self.assertTrue(any("不收這種小數" in x for x in self.logs))
        self.assertEqual(
            automation.learned_ctrader("pip", "cTrader", "internal", "GOLD"),
            "0.01")

    def test_test_symbol_override_keeps_old_behavior(self):
        fake = FakeCTrader("0.01", 100)
        automation = self.automation(fake)
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"), \
             patch.dict(os.environ, {"TRADING_HELPER_TEST_SYMBOL_OVERRIDE": "BTCUSD",
                                     "TRADING_HELPER_TEST_SKIP_SYMBOL_CHECK": "1"}):
            automation.fill("cTrader", "internal", read("黃金"))
        self.assertEqual(self.writes(fake, "sl_input"), ["-65.16"])

    def test_non_dollar_index_never_typed(self):
        fake = FakeCTrader("1", 1)
        automation = self.automation(fake, gooey=True)
        with self.assertRaisesRegex(AutomationError, "歐元"):
            self.fill(automation, "德指")
        self.assertEqual(fake.writes, [])

    def test_gui_callback_receives_learned_value_instead_of_config(self):
        fake = FakeCTrader("0.1", 1)
        automation = self.automation(fake, gooey=True)
        received = []
        automation.learned_callback = received.append
        self.fill(automation, "NAS100")
        self.assertEqual(received[0]["kind"], "pip")
        self.assertEqual(received[0]["value"], "0.1")
        self.assertEqual(received[0]["profile_name"], "Alpha")
        self.assertNotIn("ctrader_learned", self.config.get("ui", {}))


class AccountLineTests(unittest.TestCase):
    def test_account_money(self):
        self.assertEqual(_account_money("$ 48 894.19 · 1:30"), (True, D("48894.19")))
        self.assertEqual(_account_money("€ 10 000.00 · 1:30"), (False, D("10000.00")))
        self.assertEqual(_account_money("$ 1,234.50"), (True, D("1234.50")))
        self.assertIsNone(_account_money(""))
        self.assertIsNone(_account_money(None))


class FakeControl:
    def __init__(self, kind, rect, value="", *, automation_id="", name="",
                 selected=False, toggle=1):
        self.box = SimpleNamespace(left=rect[0], top=rect[1], right=rect[2],
                                   bottom=rect[3])
        self.element_info = SimpleNamespace(control_type=kind,
                                            automation_id=automation_id)
        self.value, self.name = value, name
        self.selected, self.toggle = selected, toggle

    def rectangle(self): return self.box
    def is_visible(self): return True
    def is_enabled(self): return True
    def get_value(self): return self.value
    def window_text(self): return self.name
    def is_selected(self): return self.selected
    def get_toggle_state(self): return self.toggle


def lark_panel():
    """Lark US30 order panel geometry as read from cTrader 5.10 (read-only)."""
    return [
        FakeControl("RadioButton", (1471, 281, 1663, 338)),
        FakeControl("RadioButton", (1675, 281, 1867, 338), selected=True),
        FakeControl("Edit", (1489, 416, 1577, 432), "1.00"),
        FakeControl("CheckBox", (1471, 460, 1581, 477), name="Stop loss"),
        FakeControl("CheckBox", (1736, 460, 1867, 477), name="Take profit 1"),
        FakeControl("Edit", (1471, 486, 1586, 510), "-773.0"),
        FakeControl("Edit", (1736, 486, 1851, 510), "15.0"),
        FakeControl("Edit", (1471, 516, 1586, 540), "50 022.3"),
        FakeControl("Edit", (1736, 516, 1851, 540), "50 810.3"),
        FakeControl("Edit", (1476, 545, 1514, 569), "-1.58"),
        FakeControl("Edit", (1741, 545, 1774, 569), "0.03"),
        FakeControl("Edit", (1484, 575, 1538, 599), "-773.00"),
        FakeControl("Edit", (1749, 575, 1770, 599), "15"),
        FakeControl("Edit", (1471, 665, 1867, 707), ""),      # comment box
        FakeControl("Text", (1500, 20, 1700, 40), automation_id=ACCOUNT_DETAILS_ID,
                    name="$ 48 894.19 · 1:30"),
    ]


class PanelRowsTests(unittest.TestCase):
    def snapshot(self, controls):
        window = WindowInfo(101, "cTrader", 0, 0, 1920, 1080)
        controller = WindowController(SimpleNamespace(guard=lambda: None))
        controller.focus = MagicMock(return_value=window)

        def point(x, y):
            return {"window_width": 1920, "window_height": 1080, "x_px": x, "y_px": y}
        points = {"lot_input": point(1530, 424), "sl_input": point(1520, 498),
                  "tp_input": point(1790, 498), "buy_button": point(1770, 310),
                  "sell_button": point(1560, 310), "sl_checkbox": point(1520, 468),
                  "tp_checkbox": point(1790, 468)}
        root = SimpleNamespace(descendants=lambda: controls)
        desktop = SimpleNamespace(window=lambda handle: root)
        with patch("pywinauto.Desktop", return_value=desktop), \
             patch("pyautogui.click", side_effect=AssertionError("clicked!")), \
             patch("pyautogui.hotkey", side_effect=AssertionError("typed!")):
            return controller.read_fill_snapshot(window, points, ctrader=True)

    def test_reads_price_percent_money_under_sl_and_tp(self):
        snap = self.snapshot(lark_panel())
        self.assertEqual(snap["risk_rows"], {
            "sl_price": "50 022.3", "sl_percent": "-1.58", "sl_money": "-773.00",
            "tp_price": "50 810.3", "tp_percent": "0.03", "tp_money": "15",
        })
        self.assertEqual(snap["account_text"], "$ 48 894.19 · 1:30")
        automation = PlatformAutomation({}, MagicMock(), MagicMock(), lambda *_: None)
        self.assertEqual(automation._ctrader_screen_pip(snap), D("1"))

    def test_other_layout_gives_no_rows(self):
        controls = [c for c in lark_panel() if c.value != "-1.58"]   # a row missing
        self.assertIsNone(self.snapshot(controls)["risk_rows"])
        controls = lark_panel() + [FakeControl("Edit", (1471, 600, 1586, 620), "9")]
        self.assertIsNone(self.snapshot(controls)["risk_rows"])

    def test_unclear_pip_stops(self):
        automation = PlatformAutomation({}, MagicMock(), MagicMock(), lambda *_: None)
        for gap_end in ("200", "150"):           # 0.5 / 0.25 per pip: no
            with self.assertRaisesRegex(AutomationError, "看不懂"):
                automation._ctrader_screen_pip(
                    {"values": {"sl_input": "-100", "tp_input": "100"},
                     "risk_rows": {"sl_price": "100", "tp_price": gap_end}})
        # 0.0105 per pip is within 20% of 0.01 (spread / rounding noise).
        self.assertEqual(automation._ctrader_screen_pip(
            {"values": {"sl_input": "-100", "tp_input": "100"},
             "risk_rows": {"sl_price": "100", "tp_price": "102.1"}}), D("0.01"))


class StrictSdk:
    """Only the read-only calls the spec check may use."""

    def __init__(self, login=53099775, server="ICMarketsSC-Demo", currency="USD",
                 info=None):
        self.calls = []
        self.account = SimpleNamespace(login=login, server=server, currency=currency)
        self.info = info

    def initialize(self, **kwargs):
        self.calls.append("initialize")
        return True

    def account_info(self):
        self.calls.append("account_info")
        return self.account

    def symbol_info(self, name):
        self.calls.append(("symbol_info", name))
        return self.info if self.info and name == self.info.name else None

    def shutdown(self):
        self.calls.append("shutdown")

    def __getattr__(self, name):
        raise AssertionError(f"{name} must never be called")


def nas_info(**changes):
    base = dict(name="USTEC", trade_tick_size=0.01, trade_tick_value=0.01,
                volume_min=0.1, volume_step=0.1)
    base.update(changes)
    return SimpleNamespace(**base)


class Mt5SpecTests(unittest.TestCase):
    def setUp(self):
        mt5ro._SPEC_CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.terminal = Path(self.tmp.name) / "terminal64.exe"
        self.terminal.write_bytes(b"")

    def tearDown(self):
        mt5ro._SPEC_CACHE.clear()
        self.tmp.cleanup()

    def test_reads_once_read_only_and_caches(self):
        sdk = StrictSdk(info=nas_info())
        spec = mt5ro.read_mt5_symbol_spec(self.terminal, "53099775",
                                          "ICMarketsSC-Demo", ["USTEC"], sdk=sdk)
        self.assertEqual(spec["tick_value"] / spec["tick_size"], D("1"))
        mt5ro.read_mt5_symbol_spec(self.terminal, "53099775",
                                   "ICMarketsSC-Demo", ["USTEC"], sdk=sdk)
        self.assertEqual(sdk.calls.count("initialize"), 1)
        self.assertEqual(sdk.calls[-1], "shutdown")

    def test_other_account_refused(self):
        sdk = StrictSdk(login=1, info=nas_info())
        with self.assertRaises(AutomationError):
            mt5ro.read_mt5_symbol_spec(self.terminal, "53099775",
                                       "ICMarketsSC-Demo", ["USTEC"], sdk=sdk)
        self.assertEqual(sdk.calls[-1], "shutdown")

    def test_problems(self):
        spec = {"name": "USTEC", "currency": "USD", "tick_size": D("0.01"),
                "tick_value": D("0.01"), "volume_min": D("0.1"),
                "volume_step": D("0.1")}
        self.assertEqual(mt5ro.mt5_spec_problem(spec, contract=D("1"), lot=D("6.1")), "")
        self.assertIn("0.1 的倍數",
                      mt5ro.mt5_spec_problem(spec, contract=D("1"), lot=D("6.15")))
        self.assertIn("每點每手是 $1",
                      mt5ro.mt5_spec_problem(spec, contract=D("10"), lot=D("6.1")))
        cents = dict(spec, currency="USC")
        self.assertEqual(mt5ro.mt5_spec_problem(cents, contract=D("10"), lot=D("6.1")), "")
        gold = dict(spec, name="XAUUSD+", tick_size=D("0.01"), tick_value=D("1"),
                    volume_min=D("0.01"), volume_step=D("0.01"))
        self.assertEqual(mt5ro.mt5_spec_problem(gold, contract=D("100"), lot=D("0.50")), "")

    def test_symbol_names_from_order_title(self):
        self.assertEqual(_mt5_symbol_candidates("Order: USTEC, US Tech 100", "NAS100"),
                         ["USTEC"])
        self.assertEqual(_mt5_symbol_candidates("XAUUSD+, Gold", "GOLD"), ["XAUUSD+"])
        self.assertEqual(_mt5_symbol_candidates("XAGUSD, Silver", "GOLD"), [])
        self.assertEqual(_mt5_symbol_candidates("NAS1000", "NAS100"), [])
        # #US30 is that product, not the US30 a broker lists beside it.
        self.assertEqual(_mt5_symbol_candidates("Order: #US30, Dow", "US30")[0], "#US30")
        self.assertEqual(_mt5_symbol_candidates("Order: NAS100.r, US Tech 100", "NAS100"), ["NAS100.r"])

    def check(self, *, problem_spec=None, error=None):
        logs = []
        automation = PlatformAutomation({}, MagicMock(), MagicMock(), logs.append)
        main = WindowInfo(5, "53099775 - ICMarketsSC-Demo: Demo", 0, 0, 800, 600)
        order = WindowInfo(6, "Order: USTEC", 0, 0, 400, 300)
        reader = MagicMock(return_value=problem_spec, side_effect=error)
        with patch.object(mt5ro, "terminal_path_for_window", return_value=self.terminal), \
             patch.object(mt5ro, "read_mt5_symbol_spec", reader):
            automation._check_mt5_symbol_spec(
                "場外", main, order, read("NAS100"), read("NAS100").external)
        return logs, reader

    def test_fill_check_stops_when_unreadable_and_on_mismatch(self):
        # Unreadable the first time on an account: stops (2026-12-10).
        with self.assertRaisesRegex(AutomationError, "第一次一定要核對.*未送單"):
            self.check(error=AutomationError("MT5 唯讀終端無法連線"))
        logs, reader = self.check(problem_spec={
            "name": "USTEC", "currency": "USD", "tick_size": D("0.01"),
            "tick_value": D("0.01"), "volume_min": D("0.1"), "volume_step": D("0.01")})
        self.assertEqual(reader.call_args.args[1:3], ("53099775", "ICMarketsSC-Demo"))
        bad = {"name": "USTEC", "currency": "USD", "tick_size": D("0.01"),
               "tick_value": D("0.01"), "volume_min": D("0.1"), "volume_step": D("0.1")}
        with self.assertRaisesRegex(AutomationError, "0.1 的倍數.*已停止，未送單"):
            self.check(problem_spec=bad)          # sheet lots 1.15 are not 0.1 steps


if __name__ == "__main__":
    unittest.main()
