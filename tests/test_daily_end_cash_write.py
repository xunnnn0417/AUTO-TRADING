"""2026-12-10: a 方案 that reached 獲利目標 / 每日最大虧損 the day before
still gets its 場內餘額 and 每日獲利/虧損 written after 開啟平台 / a close
in the background (offline: fake sheet, nothing real is read or written)."""
from __future__ import annotations

import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper.gui import TradingHelperApp
from trading_helper.models import ValidationError
from trading_helper.sheets import SheetReader


def verdict_error(row=7, balance="53,778.10", pnl="2,612.00"):
    """What SheetReader.read raises when the sheet's verdict blanks the trade
    values (已達到獲利目標 / 今日已達到每日最大虧損)."""
    try:
        SheetReader._instruction_from_values(row, {
            "symbol": "XAUUSD", "direction": "BUY", "internal_lot": "",
            "internal_balance": balance, "daily_pnl": pnl})
    except ValidationError as exc:
        return exc
    raise AssertionError("expected the sheet values to be refused")


class FakeReader:
    def __init__(self, error):
        self.error, self.reads, self.writes = error, 0, []

    def read(self, sheet):
        self.reads += 1
        raise self.error

    def write_field_values(self, sheet, values, source_row=None):
        self.writes.append((dict(values), source_row))
        self.stored = dict(values)
        return {field: field for field in values}

    def read_field_values(self, sheet, fields, source_row=None):
        return {field: self.stored[field] for field in fields}


def app(reader):
    fake = SimpleNamespace(reader=reader, log=lambda *_: None,
                           _profile_config=lambda name: {"sheet": {}},
                           _close_in_background=lambda name: False, _cash_moved_since=lambda *_: False,
                           profiles=SimpleNamespace(load_profile=lambda name: {"sheet": {}}, names=lambda: []),
                           signals=SimpleNamespace(
                               platform_launch_note=SimpleNamespace(emit=lambda *_: None),
                               platform_pnl_readback=SimpleNamespace(emit=lambda *_: None)))
    for name in ("_profile_sheet_cash", "_cash_writing", "_cash_turn", "_write_cash", "_keep_cash_written", "_own_cash",
                 "_keep_unsettled", "_settled"):
        setattr(fake, name, getattr(TradingHelperApp, name).__get__(fake))
    fake.CASH_WRITING_WAIT = 1
    fake._cash_locks_change = TradingHelperApp._cash_locks_change
    fake._trading_day_now = lambda: "2026-12-30"
    return fake


class DailyEndCashWriteTests(unittest.TestCase):
    def test_refused_values_keep_their_row(self):
        exc = verdict_error(row=7)
        self.assertEqual(exc.source_row, 7)
        self.assertEqual(exc.display_values["internal_balance"], "53,778.10")

    def test_balance_is_written_although_the_target_was_reached(self):
        reader = FakeReader(verdict_error())
        with patch("trading_helper.gui.time.sleep"):
            written, pnl, old = TradingHelperApp._write_profile_balance(
                app(reader), "Lark_50k_真金", D("53900.00"))
        self.assertTrue(written)
        self.assertEqual((pnl, old), (D("2612.00"), D("53778.10")))
        self.assertEqual(reader.writes, [({"internal_balance": "53900.00"}, 7)])
        self.assertEqual(reader.reads, 3)        # retried first: formulas may lag

    def test_daily_pnl_is_written_although_the_loss_limit_was_reached(self):
        reader = FakeReader(verdict_error(pnl="-2,500.00"))
        with patch("trading_helper.gui.time.sleep"):
            TradingHelperApp._write_profile_pnl(app(reader), "Lark_50k_考試", "0.00")
        self.assertEqual(reader.writes, [({"daily_pnl": "0.00"}, 7)])

    def test_a_sheet_that_cannot_be_read_still_stops(self):
        reader = FakeReader(ValidationError("讀取試算表失敗。"))
        with patch("trading_helper.gui.time.sleep"), self.assertRaises(ValidationError):
            TradingHelperApp._write_profile_balance(app(reader), "乙", D("100"))
        self.assertEqual(reader.writes, [])


if __name__ == "__main__":
    unittest.main()
