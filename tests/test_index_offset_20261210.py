"""Offline: two brokers quote an index differently (2026-12-10: Lark NAS100
26590.8 vs Bybit 26601.75 at the same second). The 場外 SL / TP and the
one-side 目前持倉 follow the gap measured at entry; gold is never moved.
Also: JPN225 paused, index-futures expiry reminder. Nothing real is touched."""
import dataclasses
import time
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from trading_helper.auto_entry import AutoEntryWorkflow
from trading_helper.products import index_entry_block, index_offset, index_paused, index_quote_offset
from trading_helper.single_live import hit, make_target, target_state

from test_index_products import read

TPE = timezone(timedelta(hours=8))


def nas(direction="SELL"):
    return dataclasses.replace(read("NAS100"), sheet_direction=direction)


class OffsetMathTests(unittest.TestCase):
    def test_gap_from_two_fills_of_the_same_moment(self):
        # 場內 SELL fills at Lark Bid 26590.8; 場外 BUY fills at Bybit Ask
        # 26602.55 (spread 0.8): Bybit Bid - Lark Bid = 10.95.
        self.assertEqual(index_offset(nas("SELL"), D("26590.8"), D("26602.55"), D("0.8")),
                         D("10.95"))
        # 場內 BUY at Lark Ask; 場外 SELL fills at Bybit Bid: + its spread.
        self.assertEqual(index_offset(nas("BUY"), D("26591.6"), D("26601.75"), D("0.8")),
                         D("10.95"))

    def test_gold_and_nonsense_give_none(self):
        self.assertIsNone(index_offset(read("黃金"), D("3790"), D("3790.3")))
        self.assertIsNone(index_offset(nas(), D("26590.8"), D("27000")))   # 1.5%: not a gap
        self.assertIsNone(index_offset(nas(), D("26590.8"), None))
        self.assertIsNone(index_quote_offset("GOLD", D("0.1"), D("3790")))
        self.assertEqual(index_quote_offset("NAS100", D("-31.1"), D("26590.8")), D("-31.1"))


class SyncBaseTests(unittest.TestCase):
    def flow(self, quotes=None):
        automation = SimpleNamespace()
        if quotes:
            automation.last_mt5_quotes = quotes
        flow = AutoEntryWorkflow.__new__(AutoEntryWorkflow)
        flow.port = SimpleNamespace(automation=automation)
        flow.logs = []
        flow.log = flow.logs.append
        return flow

    def test_gold_counts_from_the_internal_fill_as_always(self):
        flow = self.flow()
        self.assertEqual(flow._external_base(read("黃金"), D("3790.10"), D("3790.40")),
                         D("3790.10"))
        self.assertEqual(flow.logs, [])

    def test_index_moves_by_the_measured_gap_and_reuses_it(self):
        flow = self.flow({"external": (D("26601.75"), D("26602.55"), time.time())})
        base = flow._external_base(nas("SELL"), D("26590.8"), D("26602.55"))
        self.assertEqual(base, D("26601.75"))
        self.assertTrue(any("高 10.95" in x for x in flow.logs))
        # a re-entry (no 場外 fill of the same moment) reuses it within 1 h
        self.assertEqual(flow._external_base(nas("SELL"), D("26500"), None), D("26510.95"))

    def test_no_gap_known_counts_from_the_internal_fill(self):
        flow = self.flow()
        self.assertEqual(flow._external_base(nas(), D("26500"), None), D("26500"))
        self.assertTrue(any("量不到" in x for x in flow.logs))

    def test_old_gap_is_not_reused(self):
        flow = self.flow()
        flow.port.automation.index_offsets = {"NAS100": (D("11"), time.time() - 7200)}
        self.assertEqual(flow._external_base(nas(), D("26500"), None), D("26500"))


class SingleLiveOffsetTests(unittest.TestCase):
    def target(self, offset):
        # Lark SELL 26590.8, SL 74.4 above, TP 499 below; MT5 is IC (-31.1).
        return make_target(profile="p", role="internal", platform="cTrader", ticket=1,
                           direction="SELL", entry=D("26590.8"), sl_price=D("26665.2"),
                           tp_price=D("26091.8"), lot=D("4.5"), contract=1,
                           sl_points=D("-74.4"), tp_points=D("499"), extras=(0, 0),
                           offset=offset)

    def test_bar_follows_the_platform_price_not_the_other_broker(self):
        quote = {"bid": 26558.7, "ask": 26559.7}       # IC, at the fill
        self.assertAlmostEqual(target_state(self.target(D("-31.1")), quote)["external"]["pnl"], 0.0)
        # without the gap it showed +31.1 points x 4.5 lots at once
        self.assertAlmostEqual(target_state(self.target(None), quote)["external"]["pnl"], 139.95)

    def test_alerts_use_the_platform_price(self):
        target = self.target(D("-31.1"))
        # IC 26634.2 = Lark 26665.3: the 場內 SL line is reached
        self.assertEqual(hit(target, {"bid": 26633.2, "ask": 26634.2}), "sl")
        self.assertIsNone(hit(self.target(D("-31.1")), {"bid": 26602.0, "ask": 26603.0}))


class PausedAndReminderTests(unittest.TestCase):
    def test_nikkei_paused_others_open(self):
        self.assertTrue(index_paused("JPN225"))
        self.assertTrue(index_paused("日經"))
        self.assertFalse(index_paused("NAS100"))
        self.assertFalse(index_paused("GOLD"))
        self.assertIn("暫停", index_entry_block("JPN225", "Lark_50k_真金"))
        self.assertEqual(index_entry_block("NAS100", "Lark_50k_真金"), "")
        self.assertEqual(index_entry_block("GOLD", "Lark_50k_真金"), "")

    def test_nikkei_not_in_the_product_list(self):
        from trading_helper.sheet_preferences import _product_options
        cell = {"formattedValue": "黃金", "dataValidation": {"condition": {
            "type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in
                                              ("黃金", "NAS100", "JPN225", "SPX500")]}}}
        self.assertEqual(_product_options(cell), ("黃金", ("黃金", "NAS100", "SPX500")))

    def test_expiry_shown_the_week_before(self):
        from trading_helper.calendar_events import index_expiry_events
        days = [e.when.astimezone(TPE) for e in
                index_expiry_events(datetime(2026, 12, 10, tzinfo=timezone.utc))]
        self.assertIn(datetime(2026, 12, 18, 22, 30, tzinfo=TPE), days)
        self.assertIn(datetime(2027, 3, 19, 21, 30, tzinfo=TPE), days)   # US summer time



class MarginWithConvertedLotsTests(unittest.TestCase):
    def test_same_usage_whatever_the_contract(self):
        # Lark SPX500 is $10 a point: 31.2 sheet lots become 3.1 platform lots;
        # the margin use must stay the same (the 槓桿 rows are the sheet's).
        from trading_helper.margin_check import check_margin
        calc = {"A31": "目前槓桿", "B31": "1:20", "B32": "80%", "B33": "60%"}
        sheet = check_margin(calc, label="SPX500", per_point=D("1"), lot=D("31.2"),
                             price=D("6800"), balance=D("50000"))
        platform = check_margin(calc, label="SPX500", per_point=D("10"), lot=D("3.1"),
                                price=D("6800"), balance=D("50000"))
        self.assertAlmostEqual(float(platform.usage), float(sheet.usage), delta=float(sheet.usage) * 0.01)


class SingleLiveRestartTests(unittest.TestCase):
    """A restart must not price an index position from gold (found 15:45)."""

    def target(self):
        return make_target(profile="Lark_50k_真金", role="internal", platform="cTrader",
                           ticket="c1", direction="SELL", entry=26650.0, sl_price=26706.5,
                           tp_price=26215.1, lot=5.3, contract=1, sl_points=-56.5,
                           tp_points=434.9, extras=(0, 0))

    def test_a_far_away_quote_is_never_used(self):
        gold = {"bid": 3775.4, "ask": 3775.6}
        self.assertTrue(target_state(self.target(), gold)["no_quote"])
        self.assertIsNone(hit(self.target(), gold))          # no false 止盈 alert

    def test_symbol_is_kept_and_followed(self):
        import json
        import tempfile
        from pathlib import Path
        from trading_helper.single_live import SingleLive, product_key
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "single-live.json"
            live = SingleLive(path, sampler_factory=lambda *a, **k: None)
            live.add(self.target(), "NAS100")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))
                             ["Lark_50k_真金"]["symbol"], "NAS100")
            again = SingleLive(path, sampler_factory=lambda *a, **k: None)
            self.assertEqual(again._symbol, "NAS100")
            again.follow("GOLD")
            self.assertEqual(product_key(again._symbol), "GOLD")
        self.assertEqual(product_key("NAS100 Cash"), "NAS100")
        self.assertEqual(product_key("USTEC"), "NAS100")
        self.assertEqual(product_key("XAUUSD+"), "GOLD")


if __name__ == "__main__":
    unittest.main()
