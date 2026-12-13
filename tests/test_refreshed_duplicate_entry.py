"""A refresh approves only the exact reviewed old record, never another attempt."""
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from test_auto_entry_state_machine import FakeBrokerPort, instruction
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, DuplicateEntryDecisionRequired
from trading_helper.windows import AutomationError


class RefreshedDuplicateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = AutoEntryJournal(Path(folder.name) / 'journal.json')
        self.port = FakeBrokerPort()
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda _: None)
        self.item = instruction()
        self.preflight(self.item)
        self.key = self.flow.last_key
        self.journal.record(self.key, 'complete', 'T1/T2')
        old = self.journal.entry(self.key)
        self.approval = (self.key, old['status'], old['time'], old['details'])

    def preflight(self, item, **options):
        return self.flow.preflight_duplicate_entry(item, 'cTrader', 'MT5', 'A', 'sheet', **options)

    def changed_item(self):
        return replace(self.item, internal=replace(self.item.internal, lot=self.item.internal.lot + Decimal('0.01')))

    def test_same_numbers_can_be_rechecked_after_explicit_refresh_approval(self):
        self.assertEqual(len(self.preflight(self.item, approved_refresh=self.approval)), 2)
        self.assertEqual(self.flow.last_key, self.key)
        self.assertEqual(self.journal.status(self.key), 'complete')

    def test_updated_numbers_preserve_the_original_journal(self):
        self.preflight(self.changed_item(), approved_refresh=self.approval)
        self.assertNotEqual(self.flow.last_key, self.key)
        self.assertEqual(self.journal.status(self.key), 'complete')

    def test_approval_does_not_cover_another_uncertain_entry(self):
        new = self.changed_item()
        self.preflight(new)
        self.journal.record(self.flow.last_key, 'sending_external', 'unknown')
        with self.assertRaises(DuplicateEntryDecisionRequired):
            self.preflight(new, approved_refresh=self.approval)

    def test_changed_original_record_invalidates_the_approval(self):
        self.journal.record(self.key, 'sending_internal', 'changed')
        with self.assertRaises(AutomationError):
            self.preflight(self.changed_item(), approved_refresh=self.approval)

    def test_refresh_does_not_bypass_current_position_check(self):
        accounts = self.preflight(self.item, approved_refresh=self.approval)
        self.port.open_positions['internal'] = (object(),)
        with self.assertRaises(AutomationError):
            self.flow.run(self.item, 'cTrader', 'MT5', 'A', 'sheet', sync_sl_tp=False,
                          draw_tv=False, duplicate_confirmation=self.approval,
                          prechecked_accounts=accounts)
        self.assertFalse(any(event[0] == 'submit' for event in self.port.events))
