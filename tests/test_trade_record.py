"""交易紀錄: a row at entry, the close result joins the same row."""
import tempfile
import time
import unittest
from pathlib import Path

from trading_helper.close_history import CloseHistory, is_open


class TradeRecordStoreTests(unittest.TestCase):
    def store(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return CloseHistory(Path(folder.name) / "history.json")

    def test_entry_row_then_close_joins_the_same_row(self):
        store = self.store()
        store.record_entry("測試", internal_dir="BUY", external_dir="SELL", balance_before="50,000.00")
        entry = store.open_entry("測試")
        self.assertIsNotNone(entry)
        self.assertTrue(is_open(store.rows()[0]))
        store.upsert(dict(close_id=entry, profile="測試", outcome="tp", side="external",
                          balance="50,150.00", daily_pnl="+150.00"))
        rows = store.rows()
        self.assertEqual(len(rows), 1)                      # merged, not a second row
        self.assertEqual(rows[0]["state"], "closed")
        self.assertEqual(rows[0]["internal_dir"], "BUY")
        self.assertEqual(rows[0]["balance_before"], "50,000.00")
        self.assertIsNone(store.open_entry("測試"))

    def test_a_new_entry_marks_an_unclosed_older_one(self):
        store = self.store()
        store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1")
        first = store.open_entry("A")
        store.record_entry("A", internal_dir="SELL", external_dir="BUY", balance_before="2")
        rows = {r["id"]: r for r in store.rows()}
        self.assertEqual(rows[first]["state"], "unknown")
        self.assertNotEqual(store.open_entry("A"), first)

    def test_only_the_last_90_days_are_kept(self):
        store = self.store()
        store.upsert(dict(close_id="old", profile="A", outcome="tp"))
        store._rows["old"]["recorded_at"] = time.time() - 91 * 86400
        store.upsert(dict(close_id="new", profile="A", outcome="sl"))
        self.assertEqual([r["id"] for r in store.rows()], ["new"])


class TradeRecordPageTests(unittest.TestCase):
    def test_open_rows_and_the_first_closed_one_are_expanded(self):
        from PySide6.QtWidgets import QApplication, QLabel
        from trading_helper.close_history import history_widget
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        now = time.time()
        for i, outcome in enumerate(("tp", "sl", "tp")):
            store.upsert(dict(close_id=f"c{i}", profile="A", outcome=outcome, side="external",
                              daily_pnl="+1.00", internal_closed_confirmed_at=now - 1000 * (i + 1)))
            store._rows[f"c{i}"]["recorded_at"] = now - 1000 * (i + 1)
        store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="50,000.00")
        view = history_widget(store)
        texts = [l.text() for l in view.findChildren(QLabel)]
        self.assertTrue(any("持倉中" in t for t in texts))
        # 持倉中 on top is open AND the first closed one under it; 2 folded
        self.assertEqual(sum("▸" in t for t in texts), 2)
        self.assertTrue(any("秒前" in t or "分" in t for t in texts))   # 「N 分 N 秒前」 kept


class EntryIdTests(unittest.TestCase):
    def test_two_entries_in_the_same_clock_tick_get_their_own_rows(self):
        from unittest.mock import patch
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        with patch("trading_helper.close_history.time.time_ns", return_value=1_800_000_000_000_000_000):
            store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1")
            store.record_entry("B", internal_dir="SELL", external_dir="BUY", balance_before="2")
        self.assertEqual(sorted(r["profile"] for r in store.rows()), ["A", "B"])
        self.assertNotEqual(store.open_entry("A"), store.open_entry("B"))


class CrossDayTests(unittest.TestCase):
    def test_closed_today_after_opening_yesterday_is_today(self):
        from types import SimpleNamespace
        from trading_helper.close_history import current_day_rows
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        yesterday = time.time() - 30 * 3600
        store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1", at=yesterday)
        entry = store.open_entry("A")
        store._rows[entry]["recorded_at"] = yesterday
        store.record_entry("B", internal_dir="BUY", external_dir="SELL", balance_before="2", at=yesterday)
        store._rows[store.open_entry("B")]["recorded_at"] = yesterday
        # only the 場外 closed (no 場內 confirmation time), today
        store.upsert(dict(close_id=entry, profile="A", outcome="tp", side="external"))
        from trading_helper.trading_day import trading_day_key
        from datetime import datetime, timedelta, timezone
        today, _, _ = trading_day_key(datetime.now(timezone(timedelta(hours=8))))
        app = SimpleNamespace(store=SimpleNamespace(data={"ui": {}}), _trading_day_now=lambda: today)
        names = {r["profile"]: r for r in current_day_rows(store, app)}
        self.assertIn("A", names)               # closed today: listed today
        self.assertIn("B", names)               # still 持倉中 from yesterday: listed
