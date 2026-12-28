"""同步 SL/TP：進場後改過程式數值（例如每日獲利／虧損）才先改場內、再改場外；
其他情況照舊只改場外（使用者 2026-12-18）。全部離線，不碰任何平台。"""
import copy
import json
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import test_fill_workflow_guards as guards
from test_fill_workflow_guards import sample
from trading_helper import gui
from trading_helper.automation import PlatformAutomation, internal_targets_changed, is_entered_position
from trading_helper.models import SideValues
from trading_helper.windows import AutomationError

ENTERED = {"sl": "-6", "tp": "10", "entry": "4100.00"}   # sample(): 場內 SL -6 / TP 10


def changed(item, sl="-7", tp="10"):
    return replace(item, internal=SideValues(item.internal.lot, D(sl), D(tp)))


class ChangedTests(unittest.TestCase):
    def test_only_a_changed_program_value_counts(self):
        item = sample()
        self.assertFalse(internal_targets_changed(item, ENTERED))
        self.assertTrue(internal_targets_changed(changed(item), ENTERED))
        self.assertTrue(internal_targets_changed(changed(item, "-6", "12"), ENTERED))

    def test_an_unfinished_change_always_counts(self):
        self.assertTrue(internal_targets_changed(sample(), dict(ENTERED, pending=True)))

    def test_no_record_never_touches_internal(self):
        item = changed(sample())
        self.assertFalse(internal_targets_changed(item, {}))
        self.assertFalse(internal_targets_changed(item, dict(ENTERED, entry="")))

    def test_which_position_the_record_is_about(self):
        self.assertTrue(is_entered_position(position(), ENTERED))               # older record: no ticket
        self.assertTrue(is_entered_position(position(), dict(ENTERED, ticket="1")))
        self.assertFalse(is_entered_position(position(), dict(ENTERED, ticket="2")))
        self.assertFalse(is_entered_position(position(entry="4101"), ENTERED))
        self.assertFalse(is_entered_position(position(), {}))


class FakePort:
    """One pretend platform: what set_position_sl_tp writes is read back."""

    def __init__(self, positions, calls, fail=""):
        self.positions, self.calls, self.fail = positions, calls, fail

    def __call__(self, automation, log):
        return self

    def snapshot_positions(self, platform, role, **_kw):
        self.calls.append(("snapshot", platform, role))
        if isinstance(self.positions, Exception):
            raise self.positions
        return self.positions

    def remember_verified_position_role(self, platform, role, position):
        self.calls.append(("remember", role))

    def set_position_sl_tp(self, position, sl, tp):
        self.calls.append(("set", sl, tp))
        if self.fail == "before":
            raise AutomationError("stopped")
        position.sl, position.tp = sl, tp
        if self.fail == "after":
            raise AutomationError("stopped")

    def verify_position_sl_tp(self, position, sl, tp):
        self.calls.append(("verify", sl, tp))


def position(direction="BUY", volume="0.4", sl="4094", tp="4110", entry="4100", ticket="1",
             symbol="XAUUSD", account="A"):
    return NS(ticket=ticket, account_id=account, platform="cTrader", symbol=symbol,
              direction=direction, volume=D(volume), entry_price=D(entry),
              sl=None if sl is None else D(sl), tp=None if tp is None else D(tp))


class UpdateInternalTests(unittest.TestCase):
    def run_update(self, positions, item=None, entered=ENTERED, account=""):
        self.calls, self.records = [], []
        bot = object.__new__(PlatformAutomation)
        bot.log = lambda _text: None
        bot.config = {"platforms": {"cTrader": {"account_number": {"internal": account}}}}
        with patch("trading_helper.demo_broker_port.DemoUiBrokerPort", FakePort(positions, self.calls)):
            return bot._update_internal_sl_tp(item or changed(sample()), "cTrader", entered,
                                              self.records.append)

    def test_sets_the_new_values_then_reads_them_back(self):
        self.assertTrue(self.run_update((position(),)))
        calls = self.calls
        self.assertEqual([c[0] for c in calls], ["snapshot", "remember", "set", "verify"])
        self.assertEqual(calls[2], ("set", D("4093"), D("4110")))   # BUY: 4100 − 7 / 4100 + 10
        self.assertEqual(calls[3], ("verify", D("4093"), D("4110")))
        self.assertEqual(self.records, [dict(ENTERED, pending=True),
                                        dict(sl="-7", tp="10", entry="4100", ticket="1")])

    def test_already_there_is_left_alone(self):
        self.assertTrue(self.run_update((position(sl="4093", tp="4110"),)))
        self.assertEqual([c[0] for c in self.calls], ["snapshot"])
        self.assertEqual(self.records, [dict(sl="-7", tp="10", entry="4100", ticket="1")])

    def test_stops_unless_it_is_surely_the_entered_position(self):
        for positions in (None, (position(), position()), (position(direction="SELL"),),
                          (position(volume="0.5"),), (position(symbol="NAS100"),)):
            with self.subTest(positions=positions):
                with self.assertRaises(AutomationError) as raised:
                    self.run_update(positions)
                self.assertIn("場內和場外都沒有改", str(raised.exception))
                self.assertEqual([c[0] for c in self.calls], ["snapshot"])
                self.assertEqual(self.records, [])
        with self.assertRaises(AutomationError):
            self.run_update((position(),), account="B")
        self.assertEqual([c[0] for c in self.calls], ["snapshot"])

    def test_another_or_no_position_is_never_changed(self):
        for positions in ((), (position(entry="4150"),), (position(ticket="9"),)):
            with self.subTest(positions=positions):
                self.assertFalse(self.run_update(positions, entered=dict(ENTERED, ticket="1")))
                self.assertEqual([c[0] for c in self.calls], ["snapshot"])
                self.assertEqual(self.records, [])


class SyncTests(unittest.TestCase):
    """Several 同步 in a row on one pretend 場內 position. 場外 is replaced by
    a list of the prices it would get (a real one needs a real platform)."""

    def setUp(self):
        self.position = position()
        self.record, self.calls, self.outside, self.left = dict(ENTERED, ticket="1"), [], [], []
        self.fail = ""
        self.outside_error = None

    def sync(self, item, override=None):
        bot = object.__new__(PlatformAutomation)
        bot.log = lambda _text: None
        bot.emergency = NS(guard=lambda: None)
        bot.config = {"platforms": {"cTrader": {}}}

        def read(*_a):
            bot._internal_position_read = self.position
            return self.position.entry_price

        def external(instruction, _platform, entry):
            if self.outside_error:
                raise self.outside_error
            self.outside.append(instruction.estimated_prices(
                instruction.external_direction, instruction.external, entry))

        bot._read_internal_entry_price, bot._modify_external_sl_tp = read, external
        port = FakePort(getattr(self, "positions", (self.position,)), self.calls, self.fail)
        with patch("trading_helper.demo_broker_port.DemoUiBrokerPort", port):
            return bot.sync_external_sl_tp(
                item, internal_platform="cTrader", external_platform="MT5",
                entry_price_override=override, entered_internal=self.record,
                remember_internal=lambda value: setattr(self, "record", value),
                internal_left=self.left.append)

    def inside(self):
        return self.position.sl, self.position.tp

    def test_change_sync_change_back_sync(self):
        self.sync(changed(sample(), "-7", "12"))
        self.assertEqual(self.inside(), (D("4093"), D("4112")))
        self.sync(sample())                                         # back to −6 / 10
        self.assertEqual(self.inside(), (D("4094"), D("4110")))
        self.sync(changed(sample(), "-8", "9"))
        self.assertEqual(self.inside(), (D("4092"), D("4109")))
        self.assertEqual(len(self.outside), 3)

    def test_unchanged_is_external_only_as_before(self):
        self.sync(changed(sample()))
        del self.calls[:]
        self.sync(changed(sample()))
        self.sync(changed(sample()))
        self.assertEqual(self.calls, [])
        self.assertEqual(len(self.outside), 3)

    def test_moved_by_hand_on_the_platform_is_left_alone(self):
        self.position.sl = D("4097")
        self.sync(sample())
        self.assertEqual((self.position.sl, self.calls, self.left), (D("4097"), [], []))

    def test_stopped_half_way_is_looked_at_again(self):
        self.fail = "after"                       # the platform took it, then LAB stopped
        with self.assertRaises(AutomationError):
            self.sync(changed(sample()))
        self.assertEqual((self.position.sl, self.outside), (D("4093"), []))
        self.fail = ""
        self.sync(sample())                       # the old values again
        self.assertEqual(self.inside(), (D("4094"), D("4110")))
        self.assertNotIn("pending", self.record)

    def test_external_failure_says_internal_is_new_and_the_retry_does_external_only(self):
        self.outside_error = AutomationError("missing calibration")
        with self.assertRaises(AutomationError) as raised:
            self.sync(changed(sample()))
        self.assertIn("場內 SL/TP 已經是新的，場外還沒改好", str(raised.exception))
        self.assertIn("missing calibration", str(raised.exception))
        self.outside_error = None
        del self.calls[:]
        self.sync(changed(sample()))
        self.assertEqual((self.calls, len(self.outside)), ([], 1))
        self.outside_error = AutomationError("missing calibration")
        with self.assertRaises(AutomationError) as raised:          # 場內 not touched: plain text
            self.sync(changed(sample()))
        self.assertEqual(str(raised.exception), "missing calibration")

    def test_a_stale_typed_price_never_changes_another_position(self):
        self.position = position(entry="4150", sl="4144", tp="4160", ticket="2", symbol="NAS100")
        self.sync(changed(sample()), override=D("4100"))
        self.assertEqual(self.inside(), (D("4144"), D("4160")))
        self.assertEqual([c[0] for c in self.calls], ["snapshot"])

    def test_a_typed_price_uses_the_real_fill_for_internal(self):
        self.sync(changed(sample()), override=D("4100.5"))
        self.assertEqual(self.inside(), (D("4093"), D("4110")))

    def test_ordered_by_hand_is_known_from_the_first_sync(self):
        self.record = {}
        self.position.sl, self.position.tp = D("4094.05"), D("4110.05")     # small slip
        self.sync(sample())
        self.assertEqual(self.record, dict(sl="-6", tp="10", entry="4100", ticket="1"))
        self.assertEqual((self.calls, self.left), ([], []))
        self.sync(changed(sample()))
        self.assertEqual(self.inside(), (D("4093"), D("4110")))

    def test_ordered_by_hand_with_a_typed_price_is_known_or_told_too(self):
        typed = D("4100")
        self.record = {}
        self.sync(sample(), override=typed)
        self.assertEqual(self.record, dict(sl="-6", tp="10", entry="4100", ticket="1"))
        self.assertEqual(([c[0] for c in self.calls], self.left), (["snapshot"], []))
        self.sync(changed(sample()), override=typed)
        self.assertEqual(self.inside(), (D("4093"), D("4110")))
        del self.calls[:]
        self.sync(changed(sample()), override=typed)                # known and unchanged: no read
        self.assertEqual(self.calls, [])
        self.record = {}
        self.sync(changed(sample(), "-8", "9"), override=typed)     # not what 場內 has
        self.assertEqual((self.inside(), self.record), ((D("4093"), D("4110")), {}))
        self.assertIn("這次只改了場外", self.left[0])

    def test_typed_price_and_unreadable_internal_is_told_and_external_stays_done(self):
        for positions, text in ((None, "沒有讀到場內持倉"), ((), "沒有讀到場內持倉"),
                                (AutomationError("no window"), "沒有讀到場內持倉"),
                                ((position(), position(ticket="2")), "2 筆持倉")):
            with self.subTest(positions=positions):
                self.record, self.left, self.positions = {}, [], positions
                self.sync(sample(), override=D("4100"))
                self.assertIn(text, self.left[0])
                self.assertEqual(self.record, {})

    def test_ordered_by_hand_and_different_is_told_not_guessed(self):
        for sl in ("4090", None):
            with self.subTest(sl=sl):
                self.record, self.left = {}, []
                self.position.sl = None if sl is None else D(sl)
                self.sync(sample())
                self.assertEqual((self.record, self.calls), ({}, []))
                self.assertEqual(len(self.left), 1)
                self.assertIn("這次只改了場外", self.left[0])


class AppWiringTests(unittest.TestCase):
    """The real window, saved 方案 in a temporary folder, no platform."""
    setUpClass = classmethod(guards.FillGuardTests.setUpClass.__func__)
    setUp = guards.FillGuardTests.setUp
    tearDown = guards.FillGuardTests.tearDown

    def saved(self, name=None):
        data = json.loads(Path(self.w.profiles.path).read_text(encoding="utf-8"))["profiles"]
        return data[name or self.w.profiles.active_name]["ui"].get(gui.ENTERED_INTERNAL_KEY)

    def test_entry_is_remembered_on_disk_for_its_own_profile(self):
        name = self.w.profiles.active_name
        self.w._record_trade_entry(dict(profile=name, internal_dir="BUY", external_dir="SELL",
                                        internal_targets=ENTERED))
        self.assertEqual(self.w._entered_internal_targets(), ENTERED)
        self.assertEqual(self.saved(), ENTERED)
        self.w.profiles.rename(name, "新名字")
        self.assertEqual(self.w._entered_internal_targets(), ENTERED)

    def test_another_profile_is_not_mixed_up(self):
        name = self.w.profiles.active_name
        self.w.profiles.data["profiles"]["別的方案"] = copy.deepcopy(self.w.profiles.data["profiles"][name])
        self.w._remember_internal_targets("別的方案", ENTERED)
        self.assertEqual(self.w._entered_internal_targets(), {})
        self.assertEqual((self.saved("別的方案"), self.saved()), (ENTERED, None))
        self.assertEqual(self.w.profiles.active_name, name)

    def test_the_record_kept_by_name_before_is_still_read(self):
        ui = self.w.store.data["ui"]
        ui[gui.ENTERED_INTERNAL_KEY] = {self.w.profiles.active_name: dict(ENTERED), "B": {"entry": "1"}}
        self.assertEqual(self.w._entered_internal_targets(), ENTERED)
        self.w.store.data["ui"][gui.ENTERED_INTERNAL_KEY] = {"B": {"entry": "1"}}
        self.assertEqual(self.w._entered_internal_targets(), {})

    def test_both_sync_buttons_hand_over_the_record_and_save_what_comes_back(self):
        new = dict(sl="-7", tp="10", entry="4100", ticket="1")
        self.w.instruction = sample()
        self.w._remember_internal_targets(self.w.profiles.active_name, ENTERED)
        for press in (self.w.sync_external_sl_tp,
                      lambda: self.w.sync_external_sl_tp_with_entry_price(D("4100"))):
            self.w._remember_internal_targets(self.w.profiles.active_name, ENTERED)
            started, ran = [], []
            with patch.object(self.w, "_start", lambda _name, task, **_k: started.append(task)), \
                    patch.object(self.w.internal_platform, "currentText", return_value="cTrader"), \
                    patch.object(self.w.external_platform, "currentText", return_value="MT5"), \
                    patch.object(self.w.automation, "sync_external_sl_tp",
                                 lambda *_a, **k: ran.append(k)):
                press()
                started[0]()
            self.assertEqual(ran[0]["entered_internal"], ENTERED)
            ran[0]["remember_internal"](new)
            self.qtapp.processEvents()
            self.assertEqual((self.w._entered_internal_targets(), self.saved()), (new, new))

    def test_the_same_fills_reported_twice_are_one_row(self):
        entry = dict(profile=self.w.profiles.active_name, internal_dir="BUY", external_dir="SELL",
                     spread="1", balance_before="1", internal_targets=dict(ENTERED, ticket="T1"))
        with patch.object(self.w.close_history, "record_entry") as history:
            self.w._record_trade_entry(entry)
            self.w._record_trade_entry(entry)
            self.assertEqual(history.call_count, 1)
            self.w._record_trade_entry(dict(entry, internal_targets=dict(ENTERED, ticket="T2")))
            self.assertEqual(history.call_count, 2)

    def receipt(self, *, ok, legs):
        """What the window does after an entry whose follow-up failed or not."""
        fills = {role: dict(price=price, direction=way) for role, price, way in
                 (("internal", "4100", "BUY"), ("external", "4100.1", "SELL")) if role in legs}
        entry = dict(confirmed_legs={role: "T" + role for role in legs}, leg_fills=fills,
                     internal_protected=True, sl_tp_synchronized=ok)
        flow = MagicMock(last_key="k", journal_current_attempt=True, last_account_ids={})
        flow.run.side_effect = None if ok else AutomationError("sync failed")
        flow.run.return_value = (NS(ticket="1"), NS(ticket="2"))
        journal = MagicMock()
        journal.entry.return_value = entry
        with patch.object(gui, "AutoEntryJournal", return_value=journal), \
                patch.object(gui, "AutoEntryWorkflow", return_value=flow), \
                patch.object(gui, "DemoUiBrokerPort"), \
                patch.object(gui.QTimer, "singleShot") as later, \
                patch.object(self.w.close_history, "record_entry") as history:
            try:
                self.w._auto_entry_after_fill_both_pending("cTrader", "MT5", sample(), sync_sl_tp=True)
            except AutomationError:
                pass
            # The receipt is shown 450 ms later: do it now.
            [call.args[-1] for call in later.call_args_list if call.args[0] == 450][0]()
            notice = self.w._auto_entry_receipt
            if notice is not None:
                notice.close()
        return history.call_count

    def test_a_filled_internal_is_remembered_even_when_the_rest_failed(self):
        want = dict(sl="-6", tp="10", entry="4100", ticket="Tinternal")
        for ok, legs, rows in ((True, ("internal", "external"), 1),
                               (False, ("internal", "external"), 1), (False, ("internal",), 1)):     # one side: a row since 12-22
            with self.subTest(ok=ok, legs=legs):
                self.w.store.data["ui"].pop(gui.ENTERED_INTERNAL_KEY, None)
                self.w.__dict__.pop("_entry_row_for", None)
                self.assertEqual(self.receipt(ok=ok, legs=legs), rows)
                self.assertEqual(self.w._entered_internal_targets(), want)
        self.w.store.data["ui"].pop(gui.ENTERED_INTERNAL_KEY, None)
        self.receipt(ok=False, legs=("external",))
        self.assertEqual(self.w._entered_internal_targets(), {})

    def test_the_side_added_afterwards_and_a_one_side_entry_are_remembered(self):
        name = self.w.profiles.active_name
        new = dict(sl="-6", tp="10", entry="4100", ticket="1")
        flow = MagicMock()
        flow.run_single_leg_test.return_value = (position(), position(direction="SELL", entry="4101", ticket="2"))
        reports = []
        with patch.object(gui, "AutoEntryJournal"), patch.object(gui, "DemoUiBrokerPort"), \
                patch.object(gui, "AutoEntryWorkflow", return_value=flow), \
                patch.object(self.w, "_queue_auto_entry_result"), patch.object(gui.QTimer, "singleShot"):
            self.w.signals.auto_entry_result.connect(reports.append)
            self.w._execute_user_approved_incident_action("reenter", dict(
                item=sample(), internal_platform="cTrader", external_platform="MT5", profile_name=name,
                sheet_url="", confirmed_role="internal", confirmed_ticket="1", account_ids={}))
        self.assertEqual(reports[0]["_trade_entry"]["internal_targets"], new)
        self.assertEqual(reports[0]["_trade_entry"]["spread"], "-1")
        with patch.object(self.w, "_show_single_entry_done_notice"):
            self.w._show_single_entry_done(dict(role="internal", internal_targets=new, entry="4100.00"))
        self.assertEqual(self.w._entered_internal_targets(), new)


if __name__ == "__main__":
    unittest.main()
