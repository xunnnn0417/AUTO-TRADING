"""Journal classification must not erase a legitimate one-side position."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper import gui
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow
from test_auto_entry_state_machine import FakeBrokerPort, instruction


class SingleLiveClassificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.journal = AutoEntryJournal(self.folder / "demo_auto_entry_journal.json")
        self.patch_dir = patch.object(gui, "APP_DIR", self.folder)
        self.patch_dir.start()
        self.addCleanup(self.patch_dir.stop)

    def tickets(self, entry):
        self.journal._write({"attempt": entry})
        return gui.TradingHelperApp._hedge_tickets(SimpleNamespace())

    def test_completed_single_from_an_older_version_is_not_a_pair(self):
        self.assertEqual(self.tickets({
            "status": "complete", "details": "S1",
            "confirmed_legs": {"internal": "S1"},
        }), set())

    def test_single_entry_is_marked_before_submission_and_keeps_the_mark(self):
        port = FakeBrokerPort()
        flow = AutoEntryWorkflow(port, self.journal, lambda: None, lambda _m: None)
        submit = port.submit_once

        def submit_with_marker(*args, **kwargs):
            self.assertEqual(self.journal.entry(flow.last_key)["entry_kind"], "single")
            return submit(*args, **kwargs)

        with patch.object(port, "submit_once", side_effect=submit_with_marker):
            flow.run_single(instruction(), "internal", "cTrader", "Funded", "S")
        entry = self.journal.entry(flow.last_key)
        self.assertEqual(entry["entry_kind"], "single")
        self.assertEqual(gui.TradingHelperApp._hedge_tickets(SimpleNamespace()), set())

    def test_an_incomplete_single_with_an_explicit_mark_is_not_a_pair(self):
        self.assertEqual(self.tickets({
            "entry_kind": "single", "status": "confirmed_internal",
            "confirmed_legs": {"internal": "S1"},
        }), set())

    def test_partial_or_uncertain_pair_keeps_its_confirmed_leg(self):
        for status in ("confirmed_internal", "attention_required", "filled_internal"):
            with self.subTest(status=status):
                self.assertEqual(self.tickets({
                    "status": status, "details": "S1",
                    "confirmed_legs": {"internal": "S1"},
                }), {"S1"})

    def test_completed_pair_keeps_both_legs(self):
        self.assertEqual(self.tickets({
            "status": "complete", "details": "P1/P2",
            "confirmed_legs": {"internal": "P1", "external": "P2"},
        }), {"P1", "P2"})

    def test_two_confirmed_legs_override_a_conflicting_single_mark(self):
        self.assertEqual(self.tickets({
            "entry_kind": "single", "status": "complete", "details": "P1/P2",
            "confirmed_legs": {"internal": "P1", "external": "P2"},
        }), {"P1", "P2"})

    def test_unknown_or_conflicting_records_are_not_reclassified_as_single(self):
        for extra in ({"entry_kind": "pair"}, {"confirmed_both": "P1/P2"},
                      {"rescued_role": "external"}, {"sl_tp_synchronized": True}):
            with self.subTest(extra=extra):
                self.assertEqual(self.tickets(dict({
                    "status": "complete", "details": "P1",
                    "confirmed_legs": {"internal": "P1"},
                }, **extra)), {"P1"})

    def test_background_cleanup_keeps_both_profiles_in_the_choices(self):
        self.journal._write({"single": {
            "status": "complete", "details": "S1",
            "confirmed_legs": {"internal": "S1"},
        }})
        single = SimpleNamespace(targets={"Funded": {
            "ticket": "S1", "role": "internal", "platform": "cTrader",
        }}, quote=lambda: None)
        single.remove = lambda name: single.targets.pop(name, None)
        holder = SimpleNamespace(
            single_live=single, _single_checking=False, _active_tasks=0,
            _single_discover_at=time.monotonic(), _single_side_profiles=lambda: [],
            profiles=SimpleNamespace(active_name="Exam", load_profile=lambda _name: {}),
            store=SimpleNamespace(data={}), _live_prefer=None, log=lambda _message: None,
            _after_close_cards=lambda: {},
        )
        holder._live_shown_name = lambda *a: gui.TradingHelperApp._live_shown_name(holder, *a)
        holder._hedge_tickets = lambda: gui.TradingHelperApp._hedge_tickets(holder)
        raw = {"profile": "Exam", "choices": ["Exam"], "state": {"x": 0.5}}
        with patch.object(gui.threading, "Thread"):
            for _ in range(3):
                holder._single_checking = False
                gui.TradingHelperApp._single_live_check(holder)
                payload = gui.TradingHelperApp._merge_single_live(holder, raw)
                self.assertEqual(payload["choices"], ["Exam", "Funded"])
                self.assertIn("Funded", single.targets)
