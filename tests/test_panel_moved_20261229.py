"""Offline: cTrader's order panel follows the chart the user clicks.

2026-12-29: another user's NAS100 entry stopped on every first press and went
through on the second. LAB still believed the panel showed the product of the
last check, typed into another product's panel, and only the check at Send
noticed. Worse, the money per lot of that other product was remembered and
the lots remade 100x. No window, platform or account is touched."""
import tempfile
import time
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, Position
from trading_helper.automation import ContractConverted, PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.uia_inventory import SYMBOL_DESCRIPTION_ID
from trading_helper.windows import AutomationError, EmergencyStopped, WindowController, WindowInfo

import test_ctrader_conversion_check as conversion
from test_ctrader_conversion_check import KEYS, FakeCTrader
from test_index_offset_20261210 import nas
from test_index_products import read

WIN = WindowInfo(1, "cTrader", 0, 0, 1920, 1020)
PANELS = {"GOLD": ("Gold vs US Dollar", "0.01", 100), "NAS100": ("US Nasdaq 100", "0.1", 1),
          "US30": ("US Dow Jones 30", "0.1", 1)}


class Panel(FakeCTrader, WindowController):
    """A cTrader window whose order panel shows one product at a time."""

    def __init__(self, product):
        FakeCTrader.__init__(self, "1", 1)
        self.picks, self.listed = [], True
        self.show(product)

    def show(self, product):
        self.product = product
        self.name, pip, contract = PANELS[product]
        self.pip, self.contract = D(pip), D(contract)

    def find_calibrated_main(self, *args, **kwargs):
        return WIN

    def ctrader_order_panel_to_top(self, *args):
        return False

    def bound_broker_identity(self, window):
        return None

    def ctrader_pick_symbol(self, window, codes, near=None, like=None):
        self.picks.append(self.product)
        for product in PANELS if self.listed else ():
            if product in codes or (product == "GOLD" and "XAUUSD" in codes):
                self.show(product)
                return product
        return ""

    def names(self):
        rect = NS(left=1560, right=1700, top=200, bottom=220)
        return [NS(element_info=NS(control_type="Text", automation_id=SYMBOL_DESCRIPTION_ID),
                   rectangle=lambda: rect, is_visible=lambda: True, window_text=lambda: self.name)]

    def read_fill_snapshot(self, *args, **kwargs):
        return dict(FakeCTrader.read_fill_snapshot(self, *args, **kwargs), panel_texts=self.names())


class PanelMovedTests(unittest.TestCase):
    def start(self, product):
        self.panel, self.logs, self.reads = Panel(product), [], 0
        points = {key: {"id": key, "x_px": 10 + i, "y_px": 10, "window_width": 1920,
                        "window_height": 1020} for i, key in enumerate(KEYS)}
        config = {"platforms": {"cTrader": {"window_title": {"internal": "cTrader", "external": "cTrader"},
                                            "points": points}},
                  "sheet": {"spreadsheet_url": "https://docs.google.com/a"}}
        self.emergency = MagicMock()
        self.auto = PlatformAutomation(config, self.panel, self.emergency, self.logs.append,
                                       profile_name="Alpha")
        self.auto._window_for_point = lambda *args: WIN
        self.auto._ctrader_to_front_first = lambda platform, profile, role, window: window
        self.product = product
        self.fill()

    def fill(self):
        def fresh(port, window):
            self.reads += 1
            return self.panel.names()
        self.reads, self.panel.writes = 0, []
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
                patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
                patch.object(DemoUiBrokerPort, "_fresh_form_controls", fresh), \
                patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"):
            self.auto.fill("cTrader", "internal", read("黃金" if self.product == "GOLD" else self.product))

    def learned(self, kind):
        return self.auto.learned_ctrader(kind, "cTrader", "internal", self.product)

    def ready(self, stop):
        self.assertEqual(self.panel.product, self.product)
        self.assertEqual(self.panel.values["lot_input"], "6.53")
        self.assertEqual(self.panel.values["sl_input"], stop)
        self.assertIn(("cTrader", "internal"), self.auto._last_verified_fills)

    def test_index_is_typed_only_into_its_own_panel_on_the_first_press(self):
        for other in ("GOLD", "US30"):
            with self.subTest(other):
                self.start("NAS100")
                self.panel.show(other)
                self.fill()
                self.ready("-652")
                self.assertEqual(len(self.panel.writes), 3)      # nothing typed into the other one
                self.assertEqual(self.learned("contract"), "1@")

    def test_gold_goes_back_by_itself_and_learns_nothing_from_the_other_panel(self):
        self.start("GOLD")
        self.panel.show("NAS100")
        seen, original = [], self.auto.learn_ctrader
        self.auto.learn_ctrader = lambda kind, *args: (seen.append((kind, args[-1])), original(kind, *args))
        self.fill()
        self.ready("-6516")
        self.assertEqual(self.learned("contract"), "100@")
        self.assertNotIn(("contract", "1@"), seen)
        self.assertNotIn(("pip", "0.1"), seen)
        self.assertEqual(self.panel.picks, ["NAS100"])
        self.assertTrue(any("自動切回來重新填一次" in line for line in self.logs))

    def test_gold_on_its_own_panel_is_not_read_again(self):
        self.start("GOLD")
        for _ in range(3):
            self.fill()
            self.assertEqual((self.reads, len(self.panel.writes), self.panel.picks), (0, 3, []))
        self.ready("-6516")

    def test_a_field_refused_by_the_other_panel_also_goes_back(self):
        # e.g. the other product takes one decimal of lots only
        self.start("GOLD")
        self.panel.show("NAS100")
        original = PlatformAutomation._verify_filled_side

        def verify(auto, *args):
            if self.panel.product != "GOLD":
                raise AutomationError("手數讀回不符")
            return original(auto, *args)
        with patch.object(PlatformAutomation, "_verify_filled_side", verify):
            self.fill()
        self.ready("-6516")

    def test_a_real_problem_is_told_at_once(self):
        self.start("GOLD")
        with patch.object(PlatformAutomation, "_verify_filled_side",
                          side_effect=AutomationError("手數讀回不符")) as verify, \
                self.assertRaisesRegex(AutomationError, "手數讀回不符"):
            self.fill()
        self.assertEqual(verify.call_count, 1)
        self.assertNotIn(("cTrader", "internal"), self.auto._last_verified_fills)

    def test_product_not_found_stops_without_a_ready_form(self):
        self.start("GOLD")
        self.panel.show("NAS100")
        self.panel.listed = False
        clock = iter(range(1000))
        with patch("trading_helper.automation.time.monotonic", lambda: next(clock)), \
                self.assertRaisesRegex(AutomationError, "自動切換商品沒有成功"):
            self.fill()
        self.assertEqual(self.learned("contract"), "100@")
        self.assertNotIn(("cTrader", "internal"), self.auto._last_verified_fills)

    def test_emergency_stop_is_never_filled_again(self):
        self.start("GOLD")
        self.panel.show("NAS100")
        with patch.object(PlatformAutomation, "_verify_filled_side",
                          side_effect=EmergencyStopped("緊急停止目前生效中。")) as verify, \
                self.assertRaises(EmergencyStopped):
            self.fill()
        self.assertEqual((verify.call_count, self.panel.picks), (1, []))

    def test_lots_remade_for_a_platform_need_its_money_read(self):
        # A contract remembered wrongly by an older version: 653 lots of gold
        # whose panel shows no money row (over its limit) were let through.
        import dataclasses
        self.start("GOLD")
        self.auto.learn_ctrader("contract", "cTrader", "internal", "GOLD", "1@")
        gold = read("黃金")
        item = dataclasses.replace(gold, internal=dataclasses.replace(gold.internal, lot=D("653")),
                                   internal_platform_usd=D("1"), internal_sheet_lot=gold.internal.lot)
        self.panel.rows = None
        with patch("test_panel_moved_20261229.read", lambda product: item), \
                self.assertRaisesRegex(ContractConverted, "看不到止損金額") as stopped:
            self.fill()
        self.assertNotIn(("cTrader", "internal"), self.auto._last_verified_fills)
        # Not stuck there: the wrong value is forgotten, and the same press
        # goes on with the sheet's own lots, checked against the screen.
        self.assertEqual(stopped.exception.lot, gold.internal.lot)
        self.assertEqual(self.learned("contract"), "")
        self.panel.rows = True
        self.fill()
        self.assertEqual(self.learned("contract"), "100@")
        self.assertEqual(D(self.panel.values["lot_input"]), gold.internal.lot)
        # Still no money row with the sheet's lots: stops, nothing to refill.
        self.auto.learn_ctrader("contract", "cTrader", "internal", "GOLD", "")
        self.panel.rows = None
        with self.assertRaisesRegex(AutomationError, "第一次一定要核對") as stopped:
            self.fill()
        self.assertNotIsInstance(stopped.exception, ContractConverted)

    def test_a_platform_with_other_lots_is_still_converted(self):
        self.start("NAS100")
        self.panel.contract = D(10)              # its own panel, $10 a point
        with patch.dict(PANELS, {"NAS100": ("US Nasdaq 100", "0.1", 10)}), \
                self.assertRaises(ContractConverted):
            self.fill()
        self.assertEqual(self.learned("contract"), "10@")

    def test_the_real_read_back_carries_the_panel_name(self):
        name = conversion.FakeControl("Text", (1500, 200, 1700, 220), automation_id=SYMBOL_DESCRIPTION_ID,
                           name="US Nasdaq 100")
        snap = conversion.PanelRowsTests().snapshot(conversion.lark_panel() + [name])
        self.assertIn(name, snap["panel_texts"])
        self.assertEqual(snap["account_text"], "$ 48 894.19 · 1:30")


class KeptGapTests(unittest.TestCase):
    """The two brokers' gap stays with the position it was measured for."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "journal.json"
        self.journal = AutoEntryJournal(self.path)
        self.logs = []

    def enter(self, key="k", price="26590.8", outside="26602.55"):
        self.journal.record(key, "sending_internal")
        flow = self.flow({"external": (D("26601.75"), D("26602.55"), time.time())})
        return flow._external_base(nas("SELL"), D(price), D(outside), key=key)

    def flow(self, quotes=None):
        flow = AutoEntryWorkflow.__new__(AutoEntryWorkflow)
        automation = NS(last_mt5_quotes=quotes) if quotes else NS()
        automation.profile_name = "Alpha"
        flow.port, flow.journal, flow.log = NS(automation=automation), self.journal, self.logs.append
        return flow

    def hand(self):
        auto = PlatformAutomation({}, MagicMock(), MagicMock(), self.logs.append, profile_name="Alpha")
        auto.kept_index_offset = AutoEntryJournal(self.path).kept_index_offset
        return auto

    def test_sync_by_hand_hours_later_or_after_a_restart(self):
        self.assertEqual(self.enter(), D("26601.75"))
        auto = self.hand()                       # LAB just started: nothing in memory
        self.assertEqual(auto._index_base(nas("SELL"), D("26590.80")), D("26601.75"))
        self.assertFalse(auto.index_gap_unknown)

    def test_its_own_gap_wins_over_a_later_one_in_memory(self):
        self.enter()
        auto = self.hand()
        auto.index_offsets = {"NAS100": (D("-31"), time.time(), "Alpha")}
        self.assertEqual(auto._index_base(nas("SELL"), D("26590.8")), D("26601.75"))
        self.assertEqual(auto._index_base(nas("SELL"), D("26700")), D("26669"))
        self.assertFalse(auto.index_gap_unknown)
        auto.profile_name = "Other"              # other brokers: not theirs
        self.assertEqual(auto._index_base(nas("SELL"), D("26700")), D("26700"))
        self.assertTrue(auto.index_gap_unknown)

    def test_another_position_does_not_get_it_and_is_told(self):
        self.enter()
        auto = self.hand()
        self.assertEqual(auto._index_base(nas("SELL"), D("26700")), D("26700"))
        self.assertTrue(auto.index_gap_unknown)

    def test_side_entered_again_uses_it_too(self):
        self.enter()
        self.assertEqual(self.flow()._external_base(nas("SELL"), D("26590.8")), D("26601.75"))
        # 場內 entered again at a new price while the same 場外 stays open:
        self.assertEqual(self.flow()._external_base(
            nas("SELL"), D("26620"), external_entry=D("26602.55")), D("26630.95"))
        flow = self.flow()
        self.assertEqual(flow._external_base(
            nas("SELL"), D("26620"), external_entry=D("26599")), D("26620"))
        self.assertTrue(flow.port.automation.index_gap_unknown)

    def test_another_profile_with_the_same_price_keeps_its_own(self):
        self.enter()
        auto = self.hand()
        auto.profile_name = "Other"
        self.assertEqual(auto._index_base(nas("SELL"), D("26590.8")), D("26590.8"))
        self.assertTrue(auto.index_gap_unknown)

    def test_gold_reads_and_keeps_nothing(self):
        self.journal.record("k", "sending_internal")
        before = self.path.read_bytes()
        self.assertEqual(self.flow()._external_base(read("黃金"), D("3790.1"), D("3790.4"), key="k"),
                         D("3790.1"))
        self.assertEqual(self.path.read_bytes(), before)
        auto = self.hand()
        auto.kept_index_offset = MagicMock(side_effect=AssertionError("gold"))
        self.assertEqual(auto._index_base(read("黃金"), D("3790.1")), D("3790.1"))
        self.assertFalse(auto.index_gap_unknown)

    def test_positions_taken_over_after_a_restart_keep_it(self):
        self.enter()                             # 場外 SL / TP then failed; LAB restarted
        self.journal.prepare_confirmed_retry("k", self.journal.entry("k"), manually_reconciled=True)
        self.assertNotIn("index_gap", self.journal.entry("k"))
        self.assertEqual(self.flow()._external_base(
            nas("SELL"), D("26590.8"), key="k", external_entry=D("26602.55")), D("26601.75"))
        self.assertEqual(self.journal.entry("k")["index_gap"]["offset"], "10.95")
        self.assertEqual(self.hand()._index_base(nas("SELL"), D("26590.8")), D("26601.75"))

    def test_side_entered_again_is_found_by_hand_later(self):
        self.enter()
        self.flow()._external_base(nas("SELL"), D("26620"), key="k", external_entry=D("26602.55"))
        self.assertEqual(self.hand()._index_base(nas("SELL"), D("26620")), D("26630.95"))

    def test_a_record_that_cannot_be_written_does_not_stop_the_sync(self):
        self.journal.record("k", "sending_internal")
        flow = self.flow({"external": (D("26601.75"), D("26602.55"), time.time())})
        with patch.object(self.journal, "_write", side_effect=PermissionError("locked")):
            self.assertEqual(flow._external_base(nas("SELL"), D("26590.8"), D("26602.55"), key="k"),
                             D("26601.75"))

    def test_unreadable_record_is_no_gap(self):
        self.path.write_text("{", encoding="utf-8")
        self.assertIsNone(self.journal.kept_index_offset("NAS100", D("26590.8")))
        self.path.write_text('{"a": 1, "b": {"index_gap": {"symbol": "NAS100"}}}', encoding="utf-8")
        self.assertIsNone(self.journal.kept_index_offset("NAS100", D("26590.8")))

    def test_the_entry_record_keeps_working(self):
        self.enter()
        self.journal.record_verified_leg("k", "internal", Position(
            "t1", "a", "cTrader", "NAS100", "SELL", D("6.5"), D("26590.8")))
        entry = self.journal.entry("k")
        self.assertEqual(entry["index_gap"]["offset"], "10.95")
        self.assertEqual(entry["confirmed_legs"], {"internal": "t1"})


if __name__ == "__main__":
    unittest.main()
