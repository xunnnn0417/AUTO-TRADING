"""A closed, confirmed single entry must not permanently block the next one."""
import tempfile
import unittest
from pathlib import Path

from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow
from trading_helper.windows import AutomationError
from test_auto_entry_state_machine import FakeBrokerPort, instruction


class SingleEntryHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.journal = AutoEntryJournal(Path(self.temp.name) / "journal.json")
        self.port = FakeBrokerPort()
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda _: None)
        self.item = instruction()

    def test_completed_closed_position_allows_a_stable_next_attempt_and_preserves_history(self):
        for role, platform in (("internal", "cTrader"), ("external", "MT5")):
            with self.subTest(role=role):
                self.flow.run_single(self.item, role, platform, "P", "S")
                original = self.flow.last_key
                first = self.flow.prepare_single(self.item, role, platform, "P", "S")
                second = self.flow.prepare_single(self.item, role, platform, "P", "S")
                self.assertNotEqual(first["key"], original)
                self.assertEqual(first["key"], second["key"])
                self.assertEqual(self.journal.status(original), "complete")

    def test_unknown_next_attempt_still_blocks_even_with_an_empty_account(self):
        self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        prepared = self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")
        self.journal.record(prepared["key"], "submit_uncertain", "no final result", entry_kind="single")
        self.port.events.clear()
        with self.assertRaises(AutomationError):
            self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")
        self.assertFalse(any(e[0] == "submit" for e in self.port.events))

    def test_open_position_and_unreadable_snapshot_still_block(self):
        position = self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.port.open_positions["internal"] = (position,)
        with self.assertRaises(AutomationError):
            self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")
        self.port.snapshot_positions = lambda *_: (_ for _ in ()).throw(AutomationError("unreadable"))
        with self.assertRaises(AutomationError):
            self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")

    def test_incomplete_legacy_receipt_cannot_authorize_a_new_attempt(self):
        initial = self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")
        self.journal.record(initial["key"], "complete", "missing verified ticket")
        with self.assertRaises(AutomationError):
            self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")
