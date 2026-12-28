"""交易紀錄 keeps 進場點差 (the same number as the entry receipt) next to 進場前餘額."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from trading_helper.close_history import CloseHistory
from trading_helper.entry_status_report import entry_spread, entry_spread_line


def fills(internal, external, direction="BUY"):
    return {"leg_fills": {"internal": {"price": internal, "direction": direction},
                          "external": {"price": external}}}


class SpreadNumberTests(unittest.TestCase):
    def test_number_matches_the_receipt_line(self):
        self.assertEqual(entry_spread(fills("2650.57", "2650.30")), "0.27")
        self.assertEqual(entry_spread(fills("2650.30", "2650.57", "SELL")), "0.27")
        self.assertEqual(entry_spread(fills("2650.30", "2650.57")), "-0.27")
        self.assertEqual(entry_spread(fills("2650.30", "2650.30")), "0")
        self.assertEqual(entry_spread({}), "")
        self.assertIn("0.27，可能會有些許磨損", entry_spread_line(fills("2650.57", "2650.30")))
        self.assertIn("-0.27，本次進場點差為負", entry_spread_line(fills("2650.30", "2650.57")))
        self.assertEqual(entry_spread_line(fills("1", "1")), "場內外點差：0，沒有點差磨損")


class StoreAndPageTests(unittest.TestCase):
    def store(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return CloseHistory(Path(folder.name) / "history.json")

    def labels(self, store):
        from PySide6.QtWidgets import QApplication, QLabel
        from trading_helper.close_history import history_widget
        QApplication.instance() or QApplication([])
        page = history_widget(store)        # kept: its labels go with it
        return [label.text() for label in page.findChildren(QLabel)]

    def test_entry_with_spread_is_shown_after_the_balance(self):
        store = self.store()
        store.record_entry("A", internal_dir="BUY", external_dir="SELL",
                           balance_before="50,301.95", spread="0.27")
        self.assertEqual(store.rows()[0]["entry_spread"], "0.27")
        line = next(t for t in self.labels(store) if "進場前餘額" in t)
        self.assertLess(line.index("進場前餘額"), line.index("進場點差"))
        self.assertIn("0.27", line)

    def test_no_spread_no_text(self):
        store = self.store()
        store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1")
        self.assertFalse(any("進場點差" in t for t in self.labels(store)))

    def test_spread_stays_after_the_close_joins_the_row(self):
        store = self.store()
        store.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1", spread="-0.12")
        entry = store.open_entry("A")
        store.upsert(dict(close_id=entry, profile="A", outcome="tp", side="external"))
        self.assertEqual(store.rows()[0]["entry_spread"], "-0.12")


class AppWiringTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.history = CloseHistory(Path(folder.name) / "history.json")
        self.app = NS(close_history=self.history, log=lambda _text: None,
                      _remember_internal_targets=lambda *_a: None,
                      _close_before_is_over=lambda _name: False)

    def test_two_sided_entry_records_its_spread(self):
        from trading_helper.gui import TradingHelperApp as MainWindow
        MainWindow._record_trade_entry(self.app, dict(profile="A", internal_dir="BUY", external_dir="SELL",
                                                       balance_before="1", spread="0.31"))
        self.assertEqual(self.history.rows()[0]["entry_spread"], "0.31")

    def test_other_device_spread_joins_the_open_row(self):
        from trading_helper.gui import TradingHelperApp as MainWindow
        self.history.record_entry("A", internal_dir="其他裝置", external_dir="SELL", balance_before="1")
        time.sleep(0.001)
        MainWindow._note_entry_spread(self.app, "A", "場內外點差：-0.05，本次進場點差為負，可能不會有磨損")
        self.assertEqual(self.history.rows()[0]["entry_spread"], "-0.05")
        MainWindow._note_entry_spread(self.app, "B", "場內外點差：1，可能會有些許磨損")   # no open row
        self.assertEqual(len(self.history.rows()), 1)


class MobilePageTests(unittest.TestCase):
    def test_phone_record_shows_the_spread(self):
        from trading_helper import remote_mobile
        source = Path(remote_mobile.__file__).read_text(encoding="utf-8")
        self.assertIn("row.entry_spread", source)
        self.assertIn("進場點差", source)


if __name__ == "__main__":
    unittest.main()
