"""An entry that stops with one side filled (使用者 2026-12-22): LAB looks
whether the first order was filled, offers 平掉／補進, and 交易紀錄 keeps one
row through adding or closing. Offline: pretend platforms, no real click."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QPushButton

import test_auto_entry_state_machine as flow_tests
import test_close_together_20261222 as together
from trading_helper import gui, half_entry
from trading_helper.auto_entry import AutomationError, DuplicateEntryDecisionRequired, Position, RecoveryRequired
from trading_helper.close_inventory import CloseInventory
from trading_helper.close_selection import QuickPort, collect_close_profiles
from trading_helper.position_status import status

COVERED = "交易平台要點的位置被「cTrader」擋住，等了 15 秒還在；已停止，這一下沒有點。"


class BlockedPort(flow_tests.FakeBrokerPort):
    """The second order's button is covered: that click never happens."""
    second_look = ()

    def submit_once(self, platform, role, *args, **kwargs):
        self.events.append(("submit", role))
        if self.fail_submit == role:
            raise gui.AutomationError(COVERED)
        if self.second_look:
            self.open_positions[role] = self.second_look


class FirstOrderAloneTests(unittest.TestCase):
    def setUp(self):
        flow_tests.AutoEntryWorkflowTests.setUp(self)
        self.port = self.flow.port = BlockedPort()
        self.port.fail_submit = "external"

    tearDown = flow_tests.AutoEntryWorkflowTests.tearDown

    def enter(self):
        with self.assertRaises(RecoveryRequired) as caught:
            self.flow.run(self.item, "cTrader", "MT5", "A", "https://docs.google.com/a",
                          sync_sl_tp=True, draw_tv=True, fast_pair=True)
        self.assertIn(COVERED, str(caught.exception))       # the reason is never replaced
        self.assertEqual([e for e in self.port.events if e[0] == "submit"],
                         [("submit", "internal"), ("submit", "external")])      # nothing sent again
        self.assertFalse([e for e in self.port.events if e[0] in ("modify", "tv", "protected")])
        return self.journal.entry(self.flow.last_key)

    def test_the_filled_first_order_is_read_and_written_down(self):
        before = time.time()
        entry = self.enter()
        self.assertEqual(entry["confirmed_legs"], {"internal": "T-internal"})
        self.assertEqual((entry["status"], entry["details"]), ("attention_required", COVERED))
        self.assertNotIn("confirmed_both", entry)
        self.assertTrue(before <= self.flow.first_sent_at <= time.time())
        self.assertEqual([e for e in self.port.events if e[0] == "confirm"], [("confirm", "internal")])

    def test_shown_a_moment_later_is_found_too(self):
        self.port.fail_confirm = "internal"
        self.port.second_look = (Position(
            ticket="late", account_id="111111", platform="cTrader", symbol="XAUUSD", direction="BUY",
            volume=self.item.internal.lot, entry_price=flow_tests.D("4101")),)
        self.assertEqual(self.enter()["confirmed_legs"], {"internal": "late"})

    def test_not_readable_is_not_called_filled(self):
        self.port.fail_confirm = "internal"
        self.assertNotIn("confirmed_legs", self.enter())

    def test_entering_again_after_it_was_closed_still_works(self):
        first = self.enter()
        self.port.fail_submit = None
        confirm = self.port.confirm_new_position
        self.port.confirm_new_position = lambda *a: replace(confirm(*a), ticket="new-" + a[1])
        again = dict(sync_sl_tp=True, draw_tv=False, fast_pair=True)
        args = (self.item, "cTrader", "MT5", "A", "https://docs.google.com/a")
        with self.assertRaises(DuplicateEntryDecisionRequired) as asked:
            self.flow.run(*args, **again)
        self.assertFalse(asked.exception.retryable)         # still needs the user's own check
        self.assertEqual(asked.exception.entry, first)
        self.flow.run(*args, **again, manual_reconciliation_confirmed=True, duplicate_confirmation=(
            asked.exception.key, first["status"], first["time"], first["details"]))
        entry = self.journal.entry(asked.exception.key)
        self.assertEqual(entry["confirmed_legs"], {"internal": "new-internal", "external": "new-external"})
        self.assertEqual(entry["status"], "complete")

    def test_first_order_not_sent_reads_nothing(self):
        self.port.fail_submit = "internal"
        with self.assertRaises(RecoveryRequired):
            self.flow.run(self.item, "cTrader", "MT5", "A", "https://docs.google.com/a",
                          sync_sl_tp=True, draw_tv=False, fast_pair=True)
        self.assertFalse([e for e in self.port.events if e[0] == "confirm"])
        self.assertEqual([e for e in self.port.events if e[0] == "submit"], [("submit", "internal")])


class RowTests(unittest.TestCase):
    """The real window: one row from the first fill to the close."""
    setUpClass = classmethod(together.ScreenTests.setUpClass.__func__)

    def setUp(self):
        together.ScreenTests.setUp(self)
        w = self.w
        self.name, self.item = w.profiles.active_name, flow_tests.instruction()
        w._close_inventory = CloseInventory(w)
        for item in (patch.object(CloseInventory, "tick"), patch.object(w, "_balance_after_close_both"),
                     patch.object(half_entry, "QTimer", NS(singleShot=lambda _ms, _app, call: call()))):
            item.start()
            self.addCleanup(item.stop)
        self.tick, self.balance = CloseInventory.tick, w._balance_after_close_both
        self.config = {"ui": {"internal_platform": "cTrader", "external_platform": "MT5"}}
        w.close_history._rows.clear()

    def tearDown(self):
        del self.w._close_inventory
        together.ScreenTests.tearDown(self)

    def record(self, *roles, at=None):
        self.w._record_trade_entry(gui._trade_entry(
            self.name, self.item, "0.2", dict(ticket="I1", entry="4100") if "internal" in roles else None,
            tickets={role: role[0].upper() + "1" for role in roles}, half=len(roles) == 1, at=at))

    def rows(self):
        return self.w.close_history.rows()

    def test_the_phone_waits_for_the_balance_only_when_that_notice_comes(self):
        info = dict(profile=self.name, role="internal", ticket="I1", platforms=dict(internal="cTrader", external="MT5"))
        self.assertFalse(half_entry.balance_follows(self.w, info))      # no row: closed() reads nothing
        half_entry.closed(self.w, info)
        self.balance.assert_not_called()
        self.record("internal")
        with patch.object(gui, "is_test_profile", return_value=True):
            self.assertFalse(half_entry.balance_follows(self.w, info))  # 方案「測試」 reads no balance
        self.assertTrue(half_entry.balance_follows(self.w, info))
        half_entry.closed(self.w, info)
        self.balance.assert_called_once()
        self.assertFalse(half_entry.balance_follows(self.w, info))      # told already

    def listed(self, *sides, unknown=()):
        """The background list was read: (role, direction) held."""
        rows = [dict(name=self.name, sides=[dict(role=r, directions=[d] if d else []) for r, d in sides])] if sides else []
        half_entry.seen_by_list(self.w, self.name, self.config,
                                dict(rows=rows, read=[self.name], unknown=list(unknown)))

    def test_stopped_half_way_has_a_row_with_the_first_orders_time(self):
        sent = time.time() - 16
        self.record("internal", at=sent)
        row, = self.rows()
        self.assertEqual((row["state"], row["entry_at"], row["internal_dir"], row["external_dir"], row["entry_spread"]),
                         ("open", sent, "BUY", "", ""))
        value = status(self.w)
        self.assertEqual((value["word"], round(value["entry_at"])), ("持倉中", round(sent)))
        self.record("internal", at=sent)                    # the same half told again
        self.assertEqual(len(self.rows()), 1)

    def test_only_a_read_direction_is_used_for_closing(self):
        self.record("internal")
        port = QuickPort(self.w, self.name, self.config, MagicMock())
        self.assertEqual((port.recorded_direction("internal"), port.recorded_direction("external")), ("BUY", None))

    def test_added_with_labs_button_is_the_same_row(self):
        self.record("internal", at=100.0)
        for _ in range(2):                                  # told twice: still one row
            self.record("internal", "external")
        row, = self.rows()
        self.assertEqual((row["entry_at"], row["external_dir"], row["entry_spread"], row["half"], row["state"]),
                         (100.0, "SELL", "0.2", "", "open"))

    def test_the_missing_inside_added_is_the_same_row_too(self):
        self.record("external")
        self.assertEqual(self.rows()[0]["internal_dir"], "")
        for _ in range(2):
            self.record("internal", "external")
        row, = self.rows()
        self.assertEqual((row["internal_dir"], row["external_dir"], row["half"]), ("BUY", "SELL", ""))

    def test_another_trade_gets_its_own_row(self):
        self.record("internal")
        self.w._record_trade_entry(gui._trade_entry(self.name, self.item, "0.1", dict(ticket="I2", entry="1"),
                                                    tickets=dict(internal="I2", external="E2")))
        self.assertEqual(sorted(r["state"] for r in self.rows()), ["open", "unknown"])

    def test_added_by_hand_joins_at_the_next_list(self):
        self.record("internal", at=100.0)
        self.listed(("internal", "BUY"))                    # still one side
        self.assertEqual(self.rows()[0]["half"], "external")
        self.listed(("internal", "BUY"), ("external", ""))  # held but its direction was not read
        self.assertEqual(self.rows()[0]["half"], "external")
        self.listed(("internal", "BUY"), ("external", "SELL"))
        row, = self.rows()
        self.assertEqual((row["half"], row["external_dir"], row["entry_at"], row["state"]), ("", "SELL", 100.0, "open"))
        self.balance.assert_not_called()

    def test_closed_by_hand_needs_two_empty_looks(self):
        self.record("internal")
        self.listed()
        self.assertEqual(self.rows()[0]["state"], "open")
        self.tick.assert_called_once_with(force=True)
        with self.later():
            self.listed(unknown=[self.name])                # could not read: starts over
            self.listed()
            self.listed()                                   # too soon after the first
            self.assertEqual(self.rows()[0]["state"], "open")
            self.balance.assert_not_called()
        with self.later(120):
            self.listed()
        row, = self.rows()
        self.assertEqual((row["state"], row["side"], row["close_reason"]), ("closed", "internal", ""))
        self.assertTrue(row["internal_closed_confirmed_at"])
        self.balance.assert_called_once()
        with self.later(180):
            self.listed()
        self.balance.assert_called_once()

    def later(self, seconds=60):
        now = time.monotonic()
        return patch.object(half_entry, "time", NS(monotonic=lambda: now + seconds, time=time.time))

    def test_an_empty_mt5_list_needs_longer_when_mt5_said_nothing(self):
        self.record("external")                             # 場外 is MT5: it tells its own closes
        for seconds, state in ((0, "open"), (30, "open"), (60, "closed")):
            with self.later(seconds):
                self.listed()
            self.assertEqual(self.rows()[0]["state"], state)
        self.balance.assert_called_once()

    def test_other_accounts_bound_meanwhile_prove_nothing(self):
        self.record("internal")
        self.config["platforms"] = {"cTrader": {"account_number": {"internal": "999"}}}
        for seconds in (0, 60, 120):
            with self.later(seconds):
                self.listed()
        self.assertEqual(self.rows()[0]["state"], "open")

    def test_another_profiles_close_keeps_its_own_balance_read(self):
        w = self.w
        self.record("internal")
        w._close_both_at, w._close_both_balance_profiles, w._close_both_result_profiles = time.monotonic(), ["B"], ["B"]
        w._close_both_closed_tickets, w._close_both_target_roles = {("B", "77")}, {
            ("B", "77"): "external", (self.name, "older"): "internal"}
        self.close_with_the_button()
        self.assertEqual(self.rows()[0]["ticket"], "I1")
        self.assertEqual(w._close_both_balance_profiles, ["B", self.name])
        self.assertEqual(w._close_both_closed_tickets, {("B", "77"), (self.name, "I1")})
        self.balance.assert_not_called()                    # B's read is on the way and takes both

    def mt5_event(self, role, ticket, **values):
        """As the real monitor sends it: a close by hand has no outcome."""
        event = dict(profile=self.name, ticket=ticket, outcome=None, internal_closed_confirmed_at=time.time(),
                     pnl={role: (-50.0, False)})
        self.waits = []
        with patch.object(self.w, "_after_close_update") as update, \
                patch.object(half_entry, "QTimer", NS(singleShot=lambda ms, _app, call: self.waits.append((ms, call)))), \
                patch.object(self.w, "_push_trade_message") as push:
            self.w._live_pnl_closed(dict(event, **values))
        return update, push

    def wait_on(self, times=20):
        """The seconds after MT5 told it go by."""
        with patch.object(self.w, "_after_close_update") as update, \
                patch.object(half_entry, "QTimer", NS(singleShot=lambda ms, _app, call: self.waits.append((ms, call)))):
            while self.waits and times:
                self.waits.pop(0)[1]()
                times -= 1
        self.assertEqual(self.waits, [])
        return update

    def test_closed_by_hand_in_mt5_is_one_close_and_one_read(self):
        self.record("external")
        update, _push = self.mt5_event("external", "E1")
        update.assert_not_called()
        self.tick.assert_called_once_with(force=True)       # MT5 says it: are BOTH sides empty?
        self.listed()
        self.assertEqual(self.rows()[0]["state"], "open")
        with self.later(16):
            self.listed()
        self.wait_on().assert_not_called()
        self.balance.assert_called_once()                   # the usual read after a close
        row, = self.rows()
        self.assertEqual((row["state"], row["side"], row["pnl_external"]), ("closed", "external", "-$50.00"))
        self.mt5_event("external", "E1")                    # told again
        self.close_with_the_button("external", "E1")        # the window was still open
        self.balance.assert_called_once()
        self.assertEqual(len(self.rows()), 1)

    def test_mt5_tells_while_lab_is_closing_waits_for_labs_result(self):
        self.record("external")
        with patch.object(self.w, "can_update", return_value=False):
            update, _push = self.mt5_event("external", "E1")
        update.assert_not_called()
        self.tick.assert_not_called()
        self.assertEqual(self.rows()[0]["state"], "open")
        self.close_with_the_button("external", "E1")
        self.wait_on().assert_not_called()                  # LAB's result ended the row
        self.balance.assert_called_once()
        self.assertEqual(self.rows()[0]["close_reason"], "手動平倉")

    def test_a_slow_list_is_asked_again_until_both_looks_are_done(self):
        self.record("external")
        self.mt5_event("external", "E1")
        self.listed()                                       # the first empty look
        before = self.tick.call_count
        with patch.object(half_entry, "QTimer", NS(singleShot=lambda ms, _app, call: self.waits.append((ms, call)))):
            self.waits.pop(0)[1]()
        self.assertEqual(self.tick.call_count, before + 1)

    def test_mt5_closed_but_the_other_side_was_never_seen_empty(self):
        self.record("external")
        self.mt5_event("external", "E1")
        self.listed(unknown=[self.name])                    # 場內 cTrader could not be read
        update = self.wait_on()
        update.assert_called_once()                         # as for any trade: the balance is read,
        row, = self.rows()                                  # nobody says 場內 is empty
        self.assertEqual((row["state"], row.get("internal_closed_confirmed_at")), ("open", None))
        for seconds in (60, 120, 240):                      # and it is not read a second time
            with self.later(seconds):
                self.listed()
        self.balance.assert_not_called()

    def test_an_unreadable_side_is_not_an_empty_one(self):
        """The real list: MT5 empty, 場內 cTrader minimized."""
        self.record("external")
        config = dict(ui=self.config["ui"], platforms={"MT5": {"account_number": {"external": "2"}},
                                                       "cTrader": {"account_number": {"internal": "1"}}})
        self.w.close_history.upsert(dict(close_id=self.rows()[0]["id"], entry_account=half_entry.account(config, "external")))
        port = MagicMock()

        def positions(platform, _role):
            if platform == "MT5":
                return ()
            raise AutomationError("cTrader 視窗縮小中")
        port.snapshot_positions.side_effect = positions
        with patch.object(QuickPort, "_mt5", lambda *_a: None), patch.object(QuickPort, "_ctrader", lambda *_a: None):
            for seconds in (0, 60, 120):
                with self.later(seconds):
                    half_entry.seen_by_list(self.w, self.name, config, collect_close_profiles(
                        [(self.name, config)], lambda name, value: QuickPort(self.w, name, value, port)))
        self.assertEqual(self.rows()[0]["state"], "open")

    def test_waiting_for_a_busy_lab_is_one_timer_and_ends_with_the_trade(self):
        self.record("external")
        with patch.object(self.w, "can_update", return_value=False):
            self.mt5_event("external", "E1")
            with patch.object(half_entry, "QTimer", NS(singleShot=lambda ms, _app, call: self.waits.append((ms, call)))):
                for _ in range(30):
                    self.waits.pop(0)[1]()
                    self.assertEqual(len(self.waits), 1)
            self.w._record_trade_entry(gui._trade_entry(self.name, self.item, "0.1", dict(ticket="I2", entry="1"),
                                                        tickets=dict(internal="I2", external="E2")))
        self.wait_on(1).assert_not_called()
        self.assertEqual(sorted(r["state"] for r in self.rows()), ["open", "unknown"])

    def test_the_missing_side_found_while_waiting_goes_the_usual_way(self):
        self.record("external")
        self.mt5_event("external", "E1")
        self.listed(("internal", "BUY"))
        self.wait_on().assert_called_once()
        self.assertEqual((self.rows()[0]["state"], self.rows()[0]["half"]), ("open", ""))

    def test_the_next_trades_close_by_hand_is_not_taken_for_labs(self):
        self.record("external")
        self.mt5_event("external", "E1")
        self.listed()
        with self.later(16):
            self.listed()
        self.wait_on()
        self.w._record_trade_entry(gui._trade_entry(self.name, self.item, "0.1", dict(ticket="I2", entry="1"),
                                                    tickets=dict(internal="I2", external="E2")))
        self.w._close_followups.clear()
        self.w._after_close_cards().clear()
        update, _push = self.mt5_event("external", "E2")
        update.assert_called_once()

    def test_an_sl_told_after_labs_own_result_invents_no_money(self):
        self.record("internal")
        self.close_with_the_button()
        self.mt5_event("internal", "I1", outcome="tp", pnl={"internal": (-1240.0, False), "external": (1260.0, True)})
        row, = self.rows()
        self.assertEqual((row["side"], row["pnl_internal"], row.get("pnl_external")), ("internal", "-$1,240.00", None))

    def test_the_side_never_entered_gets_no_money(self):
        for role, ticket, outcome, own in (("internal", "I1", "tp", "sl"), ("external", "E1", "tp", "tp")):
            with self.subTest(role):
                other = "external" if role == "internal" else "internal"
                self.record(role)
                self.w._after_close_cards().clear()
                _update, push = self.mt5_event(role, ticket, outcome=outcome,
                                               pnl={role: (-1240.0, False), other: (1260.0, True)})
                row = next(r for r in self.rows() if r["ticket"] == ticket)
                self.assertEqual((row["side"], row["outcome"], row.get("pnl_" + other)), (role, own, None))
                self.assertEqual(row["pnl_" + role], "-$1,240.00")
                self.assertNotIn("1,260", str(push.call_args_list))

    def test_added_and_taken_away_by_hand_then_the_button(self):
        self.record("internal", at=100.0)
        self.listed(("internal", "BUY"), ("external", "SELL"))
        self.close_with_the_button()
        self.assertEqual(self.rows()[0]["state"], "closed")
        self.balance.assert_called_once()

    def test_checked_again_after_it_was_added_by_hand_is_one_row(self):
        self.record("external", at=100.0)
        self.listed(("internal", "BUY"), ("external", "SELL"))
        self.record("internal", "external")
        row, = self.rows()
        self.assertEqual((row["entry_at"], row["state"]), (100.0, "open"))

    def test_a_complete_entry_is_never_closed_by_the_list(self):
        self.record("internal", "external")
        for _ in range(3):
            self.listed()
        self.assertEqual(self.rows()[0]["state"], "open")
        self.balance.assert_not_called()

    def test_a_side_lab_cannot_read_proves_nothing(self):
        self.record("internal")
        self.config["ui"]["external_platform"] = "其他裝置"
        for _ in range(3):
            self.listed()
        self.assertEqual(self.rows()[0]["state"], "open")

    def test_the_background_list_reaches_the_row(self):
        self.record("internal")
        inventory, day = self.w._close_inventory, self.w._trading_day_now()
        config = self.w._profile_config(self.name)
        inventory.accept(dict(name=self.name, config=config, day=day, generation=0, result=dict(
            rows=[dict(name=self.name, sides=[dict(role="internal", directions=["BUY"]),
                                              dict(role="external", directions=["SELL"])])],
            read=[self.name], unknown=[])))
        platforms = {config["ui"].get(role + "_platform") for role in ("internal", "external")}
        self.assertEqual(self.rows()[0]["half"], "" if platforms <= {"cTrader", "MT5"} else "external")

    def close_with_the_button(self, role="internal", ticket="I1"):
        flow, sent = MagicMock(), []
        flow.run_single_leg_close_test.return_value = NS(ticket=ticket)
        with patch.object(gui, "AutoEntryJournal"), patch.object(gui, "DemoUiBrokerPort"), \
                patch.object(gui, "AutoEntryWorkflow", return_value=flow), \
                patch.object(self.w, "_queue_auto_entry_result", sent.append):
            self.w.signals.auto_entry_result.disconnect()
            self.w.signals.auto_entry_result.connect(sent.append)
            self.w._execute_user_approved_incident_action("close", dict(
                item=self.item, internal_platform="cTrader", external_platform="MT5", profile_name=self.name,
                sheet_url="", confirmed_role=role, confirmed_ticket=ticket, account_ids={}))
        self.w._show_auto_entry_result(sent[0])
        return sent[0]

    def test_closed_with_labs_button_ends_the_row_and_reads_the_balance(self):
        self.record("internal", at=100.0)
        self.close_with_the_button()
        row, = self.rows()
        self.assertEqual((row["state"], row["entry_at"], row["side"], row["ticket"], row["close_reason"], row["outcome"]),
                         ("closed", 100.0, "internal", "I1", "手動平倉", "closed"))
        self.balance.assert_called_once()

    def test_mt5_telling_the_same_close_is_not_a_second_one(self):
        self.record("external")
        self.close_with_the_button("external", "E1")
        with patch.object(self.w, "_after_close_update") as again, patch.object(self.w, "_say_closed_now"):
            self.w._live_pnl_closed(dict(profile=self.name, ticket="E1", outcome="closed", side="external"))
        self.assertEqual(len(self.rows()), 1)
        again.assert_not_called()

    def test_mt5_telling_it_first_is_not_closed_again(self):
        self.record("external")
        with patch.object(self.w, "_after_close_update") as update, patch.object(self.w, "_say_closed_now"):
            self.w._live_pnl_closed(dict(profile=self.name, ticket="E1", outcome="closed", side="external"))
        update.assert_called_once()
        self.close_with_the_button("external", "E1")
        self.assertEqual(len(self.rows()), 1)
        self.balance.assert_not_called()

    def test_a_close_without_a_half_row_only_tells_as_before(self):
        self.close_with_the_button()
        self.assertEqual(self.rows(), [])
        self.balance.assert_not_called()

    def test_the_window_offers_both_and_the_phone_shows_them(self):
        port = BlockedPort()
        port.fail_submit = "external"
        sent = []
        with patch.object(gui, "DemoUiBrokerPort", return_value=port), \
                patch.object(gui, "APP_DIR", self.w.store.path.parent / "half"):
            self.w.signals.auto_entry_result.disconnect()
            self.w.signals.auto_entry_result.connect(sent.append)
            with self.assertRaises(RecoveryRequired):
                self.w._auto_entry_after_fill_both_pending("cTrader", "MT5", self.item, sync_sl_tp=True)
        report, = sent
        self.w._show_auto_entry_result(report)
        box = self.w._auto_entry_receipt
        self.addCleanup(box.close)
        self.assertEqual(box.findChild(QPushButton, "autoEntryIncidentCloseButton").text(), "平掉場內")
        self.assertEqual(box.findChild(QPushButton, "autoEntryIncidentReentryButton").text(), "補進場外")
        self.assertEqual(report["push"]["title"], "場外尚未確認進場")
        self.assertIs(box.property("phoneDialog"), True)
        row, = self.rows()
        self.assertEqual((row["half"], row["entry_ticket"], row["internal_dir"]), ("external", "T-internal", "BUY"))
        self.assertEqual([e for e in port.events if e[0] == "submit"], [("submit", "internal"), ("submit", "external")])


if __name__ == "__main__":
    unittest.main()
