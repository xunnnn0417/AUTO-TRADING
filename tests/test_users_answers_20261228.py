"""What the user decided on 2026-12-28: cTrader on both sides may enter, a
trade closed by hand on the platform ends its record, 「已有持倉」 is said
before anything is filled, one push for a close that left a side open, and
the phone shows 平台開啟中 together with the computer. Offline only."""
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtQml import QJSEngine

from trading_helper import close_history, gui, half_entry, remote_mobile, trade_notice
from trading_helper.auto_entry import (AutoEntryJournal, AutoEntryWorkflow, DemoAccount,
                                       DuplicateEntryDecisionRequired)
from trading_helper.entry_status_report import (ALREADY_HELD_TITLE, already_held_report,
                                                build_entry_status_report, entry_push)
from trading_helper.live_pnl import LivePnlMonitor
from trading_helper.windows import AutomationError

import test_auto_entry_state_machine as machine
from test_after_close_update_20261226 import AfterCloseCase
from test_wrong_use_20261225 import WindowCase

BOTH = ("internal", "external")


class TwoCTradersTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.port = machine.FakeBrokerPort()
        self.port.accounts["external"] = DemoAccount("cTrader", "222222", "broker-Demo", True, True)
        self.journal = AutoEntryJournal(Path(folder.name) / "journal.json")
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda _t: None)

    def go(self, internal="cTrader", external="cTrader", sync=True):
        return self.flow.run(machine.instruction(), internal, external, "A", "sheet",
                             sync_sl_tp=sync, draw_tv=False, fast_pair=True)

    def sent(self):
        return [event[1] for event in self.port.events if event[0] == "submit"]

    def test_both_sides_are_sent_once_and_outside_gets_its_sl_tp(self):
        inside, outside = self.go()
        self.assertEqual(self.sent(), ["internal", "external"])
        self.assertEqual((inside.platform, outside.platform), ("cTrader", "cTrader"))
        self.assertEqual((inside.account_id, outside.account_id), ("111111", "222222"))
        self.assertEqual([event[1] for event in self.port.events if event[0] == "modify"], ["T-external"])
        self.assertEqual(self.journal.status(self.flow.last_key), "complete")

    def test_the_same_account_on_both_sides_sends_nothing(self):
        self.port.accounts["external"] = replace(self.port.accounts["external"], account_id="111111")
        with self.assertRaises(AutomationError):
            self.go()
        self.assertEqual(self.sent(), [])

    def test_an_account_that_is_not_sure_sends_nothing(self):
        self.port.accounts["external"] = replace(self.port.accounts["external"], verified=False)
        with self.assertRaises(AutomationError):
            self.go()
        self.assertEqual(self.sent(), [])

    def test_two_mt5_are_still_refused(self):
        for role in BOTH:
            self.port.accounts[role] = replace(self.port.accounts[role], platform="MT5")
        with self.assertRaisesRegex(AutomationError, "兩邊都是 MT5"):
            self.go("MT5", "MT5")
        self.assertEqual(self.sent(), [])


class ClosedByHandTests(AfterCloseCase):
    def setUp(self):
        super().setUp()
        self.name, self.count = self.w.profiles.active_name, 0

    def enter(self):
        self.count += 1
        self.w._record_trade_entry(dict(profile=self.name, internal_dir="BUY", external_dir="SELL",
                                        balance_before="50000", internal_targets={"ticket": f"inside-{self.count}"},
                                        tickets={"internal": "mt5-internal", "external": "mt5-external"}))
        return self.w.close_history.open_entry(self.name)

    def ended(self, **info):
        with patch.object(self.w, "_after_close_update") as update, patch.object(gui.QTimer, "singleShot"):
            self.w._live_pnl_closed(dict(dict(profile=self.name, ticket="mt5-external", outcome=None), **info))
        return update

    def test_mt5_says_who_closed_it(self):
        deals = []
        mt = SimpleNamespace(history_deals_get=lambda position: deals)
        for reasons, by_hand in (((0,), True), ((1,), True), ((2,), True), ((3,), True), ((0, 1), True),
                                 ((6,), False), ((0, 6), False), ((4,), False), ((), False), ((None,), False)):
            deals[:] = [SimpleNamespace(entry=0, reason=0)] + [
                SimpleNamespace(entry=1, **({} if reason is None else {"reason": reason})) for reason in reasons]
            with self.subTest(reasons=reasons):
                self.assertIs(LivePnlMonitor._closed_by_hand(mt, 7), by_hand)
        self.assertFalse(LivePnlMonitor._closed_by_hand(SimpleNamespace(), 7))        # unreadable: not said

    def test_the_row_ends_as_closed_by_hand(self):
        for side, word in (("external", "場外手動平倉"), ("internal", "場內手動平倉")):
            with self.subTest(side=side):
                row_id = self.enter()
                update = self.ended(by_hand=side, ticket="mt5-" + side)
                update.assert_called_once_with()
                row = self.w.close_history.row(row_id)
                self.assertEqual((row["state"], row["outcome"], row["close_reason"]), ("closed", "closed", "手動平倉"))
                self.assertIsNone(self.w.close_history.open_entry(self.name))
                self.assertEqual(trade_notice.result_presentation(self.w.after_close_card)["label"], word)

    def test_a_reason_nobody_knows_stays_as_it_was(self):
        row_id = self.enter()
        self.ended()
        self.assertEqual(self.w.close_history.row(row_id)["state"], "open")

    def test_the_helpers_own_close_is_not_told_twice(self):
        self.enter()
        self.w._close_both_at = gui.time.monotonic() - 3
        self.w._close_both_result_profiles = [self.name]
        self.w._close_both_closed_tickets = {(self.name, "mt5-external")}
        update = self.ended(by_hand="external")
        update.assert_not_called()

    def test_another_order_of_the_same_account_ends_nothing(self):
        """His own small order, or the trade before that MT5 tells late."""
        row_id = self.enter()
        for ticket, side in (("mt5-of-his-own", "external"), ("mt5-external", "internal"), ("", "external")):
            with self.subTest(ticket=ticket, side=side):
                self.ended(by_hand=side, ticket=ticket).assert_not_called()     # nothing to read
                row = self.w.close_history.row(row_id)
                self.assertEqual((row["state"], row.get("outcome")), ("open", None))
                self.assertEqual(self.w.close_history.open_entry(self.name), row_id)
                self.assertFalse(self.w.__dict__.get("_close_followups", {}).get(self.name))
        self.ended(by_hand="external")
        self.assertEqual(self.w.close_history.row(row_id)["state"], "closed")

    def test_a_row_from_before_this_version_ends_nothing_by_a_guess(self):
        self.count += 1
        self.w._record_trade_entry(dict(profile=self.name, internal_dir="BUY", external_dir="SELL",
                                        balance_before="50000", internal_targets={"ticket": "inside-old"}))
        self.ended(by_hand="external")
        self.assertTrue(self.w.close_history.open_entry(self.name))

    def test_a_side_added_later_is_known_too(self):
        half = dict(profile=self.name, internal_dir="BUY", external_dir="", balance_before="50000", half="external",
                    internal_targets={"ticket": "in-9"}, tickets={"internal": "in-9"})
        self.w._record_trade_entry(half)
        self.w._record_trade_entry(dict(half, half="", external_dir="SELL",
                                        tickets={"internal": "in-9", "external": "mt5-9"}))
        row_id = self.w.close_history.open_entry(self.name)
        self.assertEqual(self.w.close_history.row(row_id)["tickets"], {"internal": "in-9", "external": "mt5-9"})
        self.ended(by_hand="external", ticket="mt5-9")
        self.assertEqual(self.w.close_history.row(row_id)["state"], "closed")

    def test_a_half_entry_keeps_its_own_handling(self):
        source = Path(half_entry.__file__).read_text(encoding="utf-8")
        self.assertIn('app._live_pnl_closed(dict(info, by_hand=""))', source)
        row_id = self.enter()
        self.ended(by_hand="")
        self.assertEqual(self.w.close_history.row(row_id)["state"], "open")

    def test_the_page_and_the_phone_say_why_it_ended(self):
        self.assertIn("row.get('close_reason') or '已平倉'", Path(close_history.__file__).read_text(encoding="utf-8"))
        self.assertIn('trEsc(row.close_reason||"已平倉")', Path(remote_mobile.__file__).read_text(encoding="utf-8"))


class AlreadyHeldTests(WindowCase):
    """「已有持倉，沒有送單」 before any form is touched."""

    def setUp(self):
        super().setUp()
        self.fill = MagicMock()
        self.hook = MagicMock(return_value=True)
        self.port = SimpleNamespace(snapshot_positions=MagicMock(return_value=()), ctrader_to_front=MagicMock())
        self.told = []
        self.w.signals.auto_entry_result.disconnect()
        self.w.signals.auto_entry_result.connect(self.told.append)
        for target, name, value in ((self.w.automation, "fill", self.fill),
                                    (self.w, "_auto_entry_after_fill_both_pending", self.hook),
                                    (self.w, "_require_instruction", machine.instruction),
                                    (self.w, "_entry_sl_ready", lambda: True),
                                    (gui, "DemoUiBrokerPort", lambda *_a, **_k: self.port)):
            made = patch.object(target, name, value)
            made.start()
            self.addCleanup(made.stop)

    def press(self, sees_held=True, preflight=None, **more):
        self.w._fill_sees_held = sees_held
        with patch.object(self.w, "_preflight_duplicate_entry", preflight or MagicMock(return_value=None)):
            return self.w._fill_both_task("cTrader", "MT5", True, fast_pair=True, **more)

    def held(self, *roles):
        self.port.snapshot_positions.side_effect = lambda _platform, role: ("one",) if role in roles else ()

    def test_nothing_is_filled_or_sent(self):
        for roles, words in ((BOTH, "場內（cTrader）、場外（MT5）"), (("external",), "場外（MT5）")):
            with self.subTest(roles=roles):
                self.told.clear()
                self.held(*roles)
                with self.assertRaises(AutomationError) as stopped:
                    self.press()
                self.fill.assert_not_called()
                self.hook.assert_not_called()
                self.assertTrue(stopped.exception._auto_entry_result_emitted)
                self.assertEqual([one["title"] for one in self.told], [ALREADY_HELD_TITLE])
                self.assertIn(words + "目前還有持倉", self.told[0]["message"])

    def test_a_flat_account_goes_on_as_ever(self):
        self.press()
        self.assertEqual([call.args[1] for call in self.fill.call_args_list], list(BOTH))
        self.hook.assert_called_once()
        self.assertEqual(self.told, [])

    def test_no_extra_look_when_nothing_is_held(self):
        self.press(sees_held=False)
        self.port.snapshot_positions.assert_not_called()
        self.assertEqual(self.fill.call_count, 2)

    def test_a_side_that_cannot_be_read_decides_nothing(self):
        self.port.snapshot_positions.side_effect = AutomationError("讀不到")
        self.press()
        self.assertEqual(self.fill.call_count, 2)

    def test_an_attempt_whose_end_is_unknown_keeps_its_question(self):
        self.held(*BOTH)
        for retryable in (False, True):
            with self.subTest(retryable=retryable):
                self.told.clear()
                asks = MagicMock(side_effect=DuplicateEntryDecisionRequired("k", {"status": "complete"}, retryable))
                with self.assertRaises(AutomationError) as stopped:
                    self.press(preflight=asks)
                self.assertEqual(isinstance(stopped.exception, DuplicateEntryDecisionRequired), not retryable)
                self.assertEqual(len(self.told), int(retryable))
                self.fill.assert_not_called()

    def test_what_was_read_before_the_press_never_ends_it(self):
        """The 方案 was bound to another account since, or the last attempt's
        end is unknown and must stay checkable: only the look at both accounts
        that follows the question may say 已有持倉."""
        name, now = self.w.profiles.active_name, gui.time.monotonic()
        self.w._live_ctx = {"profiles": [dict(profile=name, terminal="T1",
                                              account=SimpleNamespace(account_id="1", server="S"))]}
        self.w._live_pnl_monitor = SimpleNamespace(
            _has_position={name: True}, _read_at={("T1", "1", "s"): now}, _open={("T1", "1", "s"): {7: name}},
            stop=lambda: None)
        self.addCleanup(self.w.__dict__.pop, "_live_pnl_monitor", None)
        with patch.object(self.w.auto_entry_on_fill_both, "isChecked", return_value=True), \
                patch.object(self.w, "instruction", machine.instruction()), \
                patch.object(self.w, "_unbound_window_reason", return_value=""), \
                patch.object(self.w, "_same_account_both_sides", return_value=""), \
                patch.object(self.w, "_start_fill_worker"), \
                patch.object(gui.QMessageBox, "warning") as told, \
                patch.object(self.w, "_unconfirmed_fill_fields", side_effect=InterruptedError) as asks:
            with self.assertRaises(InterruptedError):       # it went on to the usual questions
                self.w._launch_fill(BOTH)
        asks.assert_called_once()
        told.assert_not_called()

    def test_the_words(self):
        report = already_held_report("cTrader", "cTrader")
        self.assertEqual(report["message"], "這次沒有送出任何訂單。\n請核對兩邊目前持倉；要再進一筆，請先把原本的平掉。")
        self.assertFalse(report["success"])

    def test_one_side_alone_is_told_to_be_checked(self):
        """The other one may be gone, or could not be read: never only 「平掉就好」."""
        for held in (("internal",), ("external",), ()):
            report = already_held_report("cTrader", "MT5", held)
            self.assertIn("請核對兩邊目前持倉", report["message"])
            self.assertIn("請核對兩邊目前持倉", report["push"]["body"])
        both = already_held_report("cTrader", "MT5", BOTH)
        self.assertNotIn("核對", both["message"] + both["push"]["body"])


class OnePushForOneSideTests(AfterCloseCase):
    HALF = "場外 MT5 還沒平（按了平倉但持倉還在），正在再試，請看一下平台。"
    LEFT = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已執行，結果待確認（仍有持倉）。"

    def enter(self):
        gui.time.sleep(0.04)        # the clock of Windows moves every 16 ms: closes before and after are told apart
        self.outside = f"mt5-{len(self.w.close_history.rows())}"
        inside = self.outside.replace("mt5", "in")
        self.w._record_trade_entry(dict(
            profile=self.w.profiles.active_name, internal_dir="BUY", external_dir="SELL", balance_before="50000",
            internal_targets={"ticket": inside}, tickets={"internal": inside, "external": self.outside}))
        gui.time.sleep(0.04)

    def waited_for(self, role="external"):
        return self.w.close_history.left_row(self.w.profiles.active_name, role, self.outside.replace("mt5", "in")
                                             if role == "internal" else self.outside)

    def restarted(self):
        """LAB was closed and opened again: only what is on disk is known."""
        for key in ("_close_followups", "_closed_cards", "_entered_at", "_close_result_batch", "_held_closes",
                    "_pending_close_pnl", "_close_balance_watches", "_close_both_closed_tickets", "_close_both_at",
                    "_close_both_result_profiles", "_close_press_at"):
            self.w.__dict__.pop(key, None)
        self.w.close_history = type(self.w.close_history)(self.w.close_history.path)

    def gone(self, ticket="", later=0.0, reads_balance=False, **info):
        """MT5 tells the end of a position, ``later`` seconds after the press."""
        self.pushes.reset_mock()
        if later:
            self.w._close_both_at -= later
            for card in self.w.__dict__.get("_close_followups", {}).values():
                card["observed_at"] -= later
        with patch.object(self.w, "_after_close_update") as update, patch.object(self.w, "_flash_with_phone"), \
                patch.object(gui.QTimer, "singleShot"):
            self.w._live_pnl_closed(dict(dict(profile=self.w.profiles.active_name, ticket=ticket or self.outside, outcome=None,
                                              by_hand="external"), **info))
        self.assertEqual(update.call_count, int(reads_balance))
        return [call.args for call in self.pushes.call_args_list]

    def result(self, text, half=HALF, rest=False):
        self.w._close_half_pushed, self.w._close_both_rest = set(), rest
        self.w._close_both_result_profiles = [self.w.profiles.active_name]
        self.w._close_both_at = gui.time.monotonic()
        with patch.object(self.w, "_flash_with_phone"), patch.object(self.w, "read_internal_balance"), \
                patch.object(gui.QTimer, "singleShot"):
            if half:
                self.w._show_close_half(half)
            self.w._show_close_both_result(text)
        for box in self.qtapp.topLevelWidgets():
            if isinstance(box, gui.QMessageBox):
                box.close()
        return [call.args for call in self.pushes.call_args_list]

    def test_the_side_that_is_open_is_told_once(self):
        told = self.result(self.LEFT)
        self.assertEqual([args[0] for args in told], ["還有一邊沒平掉"])

    def test_told_later_is_only_promised_where_it_can_be_known(self):
        self.assertNotIn("會再通知", self.result(self.LEFT)[0][1])        # no record of its position
        self.pushes.reset_mock()
        self.enter()
        self.assertTrue(self.result(self.LEFT)[0][1].endswith("\n平掉了會再通知。"))
        self.pushes.reset_mock()
        ctrader = self.HALF.replace("場外 MT5", "場外 cTrader")
        self.assertNotIn("會再通知", self.result(self.LEFT.replace("MT5", "cTrader"), half=ctrader)[0][1])

    def test_the_side_left_open_is_told_when_it_is_gone(self):
        for later in (0.0, 300.0):
            for info in ({}, {"outcome": "sl"}, {"by_hand": "", "outcome": None}):
                with self.subTest(later=later, info=info):
                    self.pushes.reset_mock()
                    self.enter()
                    self.result(self.LEFT)
                    rows = len(self.w.close_history.rows())
                    self.assertEqual(self.gone("mt5-other", 0.0), [])       # another order: nothing
                    told = self.gone(later=later, **info)
                    self.assertEqual([args[0] for args in told], ["場外也平掉了"])
                    self.assertIn("場外已平倉 · ", told[0][1])
                    self.assertEqual(len(self.w.close_history.rows()), rows)
                    self.assertIsNone(self.waited_for())      # once

    def test_its_money_joins_the_same_row(self):
        self.enter()
        row_id = self.w.close_history.open_entry(self.w.profiles.active_name)
        self.result(self.LEFT)
        self.gone(later=300, pnl={"internal": (1.0, True), "external": (-118.0, False)})
        row = self.w.close_history.row(row_id)
        self.assertIn("118", str(row.get("pnl_external")))
        self.assertNotIn("1.00", str(row.get("pnl_internal")))

    def test_a_press_that_closes_it_tells_that_itself(self):
        self.enter()
        self.result(self.LEFT)
        self.w._close_press_at = gui.time.monotonic()
        self.assertEqual(self.gone(), [])
        self.pushes.reset_mock()
        self.result("場內 cTrader：無持倉，跳過。\n場外 MT5：已平倉，並確認無剩餘持倉。", half="")
        self.assertIsNone(self.waited_for())
        self.assertEqual(self.gone(), [])
        self.assertEqual(len(self.w.close_history.rows()), 1)

    def test_a_press_stopped_by_esc_tells_it_when_it_is_over(self):
        self.enter()
        self.result(self.LEFT)
        self.w._close_press_at = gui.time.monotonic()
        self.assertEqual(self.gone(pnl={"external": (-118.0, False)}), [])
        with patch.object(self.w, "_flash_with_phone"):
            self.w._close_task_over(dict(name="兩邊平倉", status="stopped"))
            self.w._close_task_over(dict(name="兩邊平倉", status="stopped"))
        self.assertEqual([call.args[0] for call in self.pushes.call_args_list], ["場外也平掉了"])
        self.assertIn("118", self.w.close_history.rows()[0]["pnl_external"])

    def test_known_after_a_restart_a_new_name_and_the_next_day(self):
        for info in ({}, {"outcome": "sl"}):
            for what in ("restart", "rename", "day"):
                with self.subTest(what=what, info=info):
                    self.enter()
                    row_id = self.w.close_history.open_entry(self.w.profiles.active_name)
                    self.result(self.LEFT)
                    if what == "rename":
                        old, new = self.w.profiles.active_name, "另一個名字"
                        self.w.close_history.rename_profile(old, new)
                        told = self.gone(profile=new, pnl={"internal": (400.0, True), "external": (-118.0, False)}, **info)
                        self.w.close_history.rename_profile(new, old)
                    else:
                        self.restarted() if what == "restart" else self.w._close_followups.clear()
                        self.w._close_both_at = -1e9
                        told = self.gone(pnl={"internal": (400.0, True), "external": (-118.0, False)}, **info)
                    self.assertEqual([args[0] for args in told], ["場外也平掉了"])
                    row = self.w.close_history.rows()[0]
                    self.assertEqual(row["id"], row_id)             # no second row
                    self.assertIn("118", row["pnl_external"])
                    self.assertFalse(row.get("pnl_internal"))       # nothing invented

    def test_the_inner_side_left_open_gets_its_balance(self):
        left = "場內 MT5：已執行，結果待確認（仍有持倉）。\n場外 cTrader：已平倉，並確認無剩餘持倉。"
        for later in (0.0, 300.0):
            for info in ({"outcome": "tp"}, {"by_hand": "internal"}):
                with self.subTest(later=later, info=info):
                    self.enter()
                    inside = self.outside.replace("mt5", "in")
                    self.result(left, half="")
                    self.assertIsNotNone(self.waited_for("internal"))
                    rows = len(self.w.close_history.rows())
                    self.assertEqual(self.gone(inside, later, True, pnl={"internal": (160.0, False)}, **info), [])
                    self.assertEqual(len(self.w.close_history.rows()), rows)
                    self.assertEqual(self.w._held_closes[self.w.profiles.active_name][1], "場內也平掉了")   # told with the balance
                    self.assertIsNone(self.waited_for("internal"))
                    self.w._held_closes.clear()

    INNER_LEFT = "場內 MT5：已執行，結果待確認（仍有持倉）。\n場外 cTrader：已平倉，並確認無剩餘持倉。"

    def inner_left(self, balance, before="50000"):
        """場外 closed, 場內 still open - and a balance was written meanwhile."""
        self.enter()
        self.result(self.INNER_LEFT, half="")
        card = self.w._close_followup_card()
        card.update(balance=balance, tp="3", sl="4", balance_verified=True, balance_recovery_pending=False,
                    balance_before_retry=before)
        self.w._record_close_card(card, daily_pnl="-3.50")
        self.w._close_followup_owner = self.w._after_close_notify_at = None
        return card, self.outside.replace("mt5", "in")

    def test_a_balance_from_while_it_was_open_is_not_the_result(self):
        # An entry commission (or another order, a deposit) had moved it.
        for later in (0.0, 300.0):
            for pnl in ({"internal": (160.0, False)}, {"internal": (160.0, True)}, {}):
                with self.subTest(later=later, pnl=pnl):
                    card, inside = self.inner_left("49,996.50")
                    self.assertEqual(self.gone(inside, later, True, pnl=pnl, outcome="tp"), [])
                    self.assertTrue(card["balance_recovery_pending"])
                    self.assertFalse(card["balance_verified"])
                    self.assertNotIn("balance_before_retry", card)      # compared with the sheet of now
                    row = self.w.close_history.row(card["close_id"])
                    self.assertFalse(row.get("balance") or row.get("daily_pnl"))    # not shown as the result
                    self.w._held_closes.clear()

    def test_a_balance_that_has_the_money_is_not_read_again(self):
        card, inside = self.inner_left("50,156.50")
        told = self.gone(inside, pnl={"internal": (156.5, False)}, outcome="tp")
        self.assertEqual([args[0] for args in told], ["場內也平掉了"])
        self.assertEqual(self.w.close_history.row(card["close_id"])["balance"], "50,156.50")

    def test_a_read_under_way_is_waited_for_and_then_judged(self):
        for came, reads in (("50,156.50", 0), ("49,996.50", 1)):
            with self.subTest(came=came):
                card, inside = self.inner_left("")
                self.w._after_close_notify_at = gui.time.monotonic()         # being written just now
                info = dict(profile=self.w.profiles.active_name, ticket=inside, outcome="tp",
                            pnl={"internal": (156.5, False)})
                with patch.object(self.w, "_after_close_update") as update, \
                        patch.object(self.w, "_flash_with_phone"), patch.object(gui.QTimer, "singleShot") as later:
                    self.w._live_pnl_closed(info)
                    update.assert_not_called()
                    again = [c.args for c in later.call_args_list if c.args[0] == 500][-1][-1]
                    again()                                                 # still under way
                    update.assert_not_called()
                    card["balance"], self.w._after_close_notify_at = came, None
                    again()
                    self.assertEqual(update.call_count, reads)
                self.w._held_closes.clear()

    def test_a_press_that_closes_more_than_was_left_is_another_trade(self):
        # Trade 1: 場外 cTrader left open, then closed by hand. Trade 2 was
        # made by hand (no row): its close was written over trade 1.
        self.enter()
        self.result("場內 MT5：已平倉，並確認無剩餘持倉。\n場外 cTrader：已執行，結果待確認（仍有持倉）。", half="")
        first = self.w.close_history.rows()[0]
        self.assertEqual(set(first["left_open"]), {"external"})
        for card in self.w._close_followups.values():
            card["observed_at"] -= 18000
        name = self.w.profiles.active_name
        for made, inner in enumerate(("已執行，結果待確認（仍有持倉）。", "已平倉，並確認無剩餘持倉。"), 2):
            self.w._close_both_target_roles = {(name, "9100001"): "internal"}
            self.result(f"場內 MT5：{inner}\n場外 cTrader：已平倉，並確認無剩餘持倉。", half="")
            self.assertEqual(len(self.w.close_history.rows()), made)
            self.assertEqual(self.w.close_history.row(first["id"]), first)      # untouched
            self.w._close_followups.clear()

    def test_the_position_number_decides_whose_press_it_is(self):
        name = self.w.profiles.active_name
        outer, closed = {"internal": "empty", "external": "closed"}, {"internal": "closed", "external": "closed"}
        self.enter()
        self.result(self.LEFT)
        row, history = self.w.close_history.rows()[0], self.w.close_history
        find = lambda sides, **seen: (history.row_ended_by_press(name, sides, seen) or {}).get("id")
        self.assertEqual(find(outer, external=[self.outside]), row["id"])
        self.assertEqual(find(closed, internal=["555"], external=["556", self.outside]), row["id"])   # his own went along
        self.assertIsNone(find(outer, external=["777"]))
        self.assertIsNone(find(closed, external=["777"]))
        self.assertIsNone(find(closed))
        self.assertEqual(find(outer), row["id"])                            # nobody knows the number
        self.assertEqual(find(outer, internal=[self.outside.replace("mt5", "in")]), row["id"])   # its own, seen late
        self.assertIsNone(find(outer, internal=["9100001"]))                # a new trade's 場內 is open
        self.assertIsNone(find({"internal": "review", "external": "closed"}))
        history.upsert(dict(close_id="later", profile=name, outcome="closed"))
        self.assertIsNone(find(outer))
        self.assertEqual(find(outer, external=[self.outside]), row["id"])

    def test_the_next_trade_reads_the_balance_itself(self):
        left = "場內 MT5：已執行，結果待確認（仍有持倉）。\n場外 cTrader：已平倉，並確認無剩餘持倉。"
        self.enter()
        inside = self.outside.replace("mt5", "in")
        self.result(left, half="")
        self.enter()
        open_row = self.w.close_history.open_entry(self.w.profiles.active_name)
        self.assertEqual([args[0] for args in self.gone(inside)], ["場內也平掉了"])
        self.assertEqual(self.w.close_history.open_entry(self.w.profiles.active_name), open_row)

    def test_the_press_after_it_makes_no_second_row(self):
        for later in (0.0, 600.0):
            with self.subTest(later=later):
                self.enter()
                self.result(self.LEFT)
                rows = len(self.w.close_history.rows())
                for card in self.w._close_followups.values():
                    card["observed_at"] -= later
                self.result("場內 cTrader：無持倉，跳過。\n場外 MT5：已平倉，並確認無剩餘持倉。", half="")
                self.assertEqual(len(self.w.close_history.rows()), rows)
                self.gone(pnl={"external": (-118.0, False)})
                self.assertIn("118", self.w.close_history.rows()[0]["pnl_external"])

    def test_another_order_changes_nothing(self):
        self.enter()
        before = self.w.close_history.rows()
        for info in ({"outcome": "sl"}, {"outcome": "tp"}, {"by_hand": ""}, {}):
            self.assertEqual(self.gone("mt5-other", still_open=[self.outside], pnl={"external": (-3.0, False)}, **info), [])
        self.assertEqual(self.w.close_history.rows(), before)
        self.result(self.LEFT)
        self.assertEqual(self.gone("mt5-other", still_open=[self.outside], pnl={"external": (-3.0, False)}), [])
        self.assertFalse(self.w.close_history.rows()[0].get("pnl_external"))
        self.assertIsNotNone(self.waited_for())

    def test_a_later_row_is_not_taken_for_it(self):
        self.enter()
        self.result(self.LEFT)
        name = self.w.profiles.active_name
        self.assertIsNotNone(self.w.close_history.left_row(name, "external"))
        self.w.close_history.upsert(dict(close_id="later", profile=name, outcome="closed"))
        self.assertIsNone(self.w.close_history.left_row(name, "external"))

    def test_still_open_after_another_try_is_still_waited_for(self):
        self.enter()
        self.result(self.LEFT)
        self.result("場內 cTrader：無持倉，跳過。\n場外 MT5：已執行，結果待確認（仍有持倉）。", half="")
        self.assertEqual([args[0] for args in self.gone()], ["場外也平掉了"])

    def test_the_next_entry_ends_the_waiting(self):
        self.enter()
        self.result(self.LEFT)
        name = self.w.profiles.active_name
        self.assertIsNotNone(self.w.close_history.left_row(name, "external"))
        self.enter()
        self.assertIsNone(self.w.close_history.left_row(name, "external"))

    def test_before_the_market_rests_it_says_it_tries_again(self):
        self.enter()
        with patch.object(self.w, "_rest_close_outcome", return_value=("一分鐘後自動再試，試到 05:58。", False)):
            told = self.result(self.LEFT, rest=True)
        self.assertEqual(len(told), 1)
        self.assertTrue(told[0][1].endswith("\n會自動再試；平掉了會再通知。"))

    def test_without_that_notice_the_result_is_pushed(self):
        self.assertEqual(len(self.result(self.LEFT, half="")), 1)

    def test_a_notice_about_the_other_side_does_not_stand_for_it(self):
        told = self.result(self.LEFT, half=self.HALF.replace("場外 MT5", "場內 cTrader"))
        self.assertEqual(len(told), 2)

    def test_the_next_press_starts_afresh(self):
        self.result(self.LEFT)
        self.pushes.reset_mock()
        self.assertEqual(len(self.result(self.LEFT, half="")), 1)


class TwoCTradersAreToldTests(unittest.TestCase):
    """Only MT5 tells LAB that a trade has ended."""

    def words(self, internal, external):
        entry = dict(confirmed_legs={"internal": "a", "external": "b"}, internal_protected=True, sl_tp_synchronized=True)
        report = build_entry_status_report(entry, success=True, sync_requested=True, tv_requested=False,
                                           internal_platform=internal, external_platform=external)
        return report["message"], entry_push(entry, report, sync_requested=True)["body"]

    def test_said_at_the_entry_on_both(self):
        box, phone = self.words("cTrader", "cTrader")
        self.assertIn("LAB 不會自己知道，請自己讀一次場內餘額", box)
        self.assertIn("平倉後請自己讀一次場內餘額", phone)
        for pair in (("cTrader", "MT5"), ("MT5", "cTrader")):
            for text in self.words(*pair):
                self.assertNotIn("讀一次場內餘額", text)


class OpeningNoticeTests(WindowCase):
    def test_the_phone_gets_the_words_of_the_computer(self):
        shown = []
        self.w._phone_controller = None
        with patch.object(gui, "flash_toast", lambda _p, text, _ms=0, **_k: shown.append(text)):
            self.assertEqual(self.w.platform_launch_text(), "")
            self.w._show_platform_launch_progress({"done": 1, "total": 5, "lines": []})
            self.assertTrue(self.w.platform_launch_text().startswith("平台開啟中（1/5）"))
            self.w._show_platform_launch_progress(None)
            self.assertEqual(self.w.platform_launch_text(), "")
        self.assertTrue(shown)

    def test_a_long_notice_stays_longer_everywhere(self):
        self.assertEqual(gui.toast_ms("短的", 3000), 3000)
        self.assertGreater(gui.toast_ms("字" * 80, 3000), 6000)
        self.assertEqual(gui.toast_ms("字" * 900, 3000), 20000)

    def test_every_quick_notice_of_the_computer_is_on_the_phone(self):
        """A new flash_toast( must come with its phone copy (使用者: 要顯示就一起顯示)."""
        lines = Path(gui.__file__).read_text(encoding="utf-8").splitlines()
        alone, inside = [], ""
        for number, line in enumerate(lines):
            inside = line.split("def ", 1)[1].split("(")[0] if line.startswith("    def ") else inside
            shows = r"(?<!def )\b_show_close_result_toast\(" + ("" if inside == "_show_close_result_toast" else r"|(?<!def )\bflash_toast\(")
            if re.search(shows, line) and "已複製" not in line:
                near = "\n".join(lines[max(0, number - 14):number + 15])
                if not re.search(r"_publish_balance_note|platform_launch_text|_flash_with_phone|phone_ms", near):
                    alone.append(f"{number + 1}: {line.strip()}")
        self.assertEqual(alone, [])

    def test_the_page_shows_it_as_long_as_the_state_has_it(self):
        script = remote_mobile.ASSETS["/app.js"][1]
        script = script.decode("utf-8") if isinstance(script, bytes) else script
        start = script.index("openingToast=\"\"", script.index("function platformOpening(") - 400)
        part = script[start:script.index("function pipRestoreSound(")]
        engine = QJSEngine()
        made = engine.evaluate("""
            var state = null, pip = {}, shown = [], timers = [], made = null;
            var classes = {list: {}, toggle(n, on) {this.list[n] = !!on;}, add(n) {this.list[n] = true;},
                           remove(n) {this.list[n] = false;}, contains(n) {return !!this.list[n];}};
            var element = {classList: classes, setAttribute() {}, textContent: ""};
            function $(id) {return made;}
            var document = {createElement() {return element;}, body: {appendChild(e) {made = e;}},
                            querySelector() {return made;}, querySelectorAll() {return [];}};
            function setInterval(f, ms) {timers.push(f); return 1;}
            function setTimeout(f, ms) {timers.push(f); return timers.length;}
            function clearTimeout() {}
            function renderTradeNotice() {}
            function connected() {return true;}
        """ + "var " + part)
        self.assertFalse(made.isError(), made.toString())

        def page(call):
            answer = engine.evaluate(call)
            self.assertFalse(answer.isError(), answer.toString())
            return (engine.evaluate("made ? made.textContent : ''").toString(),
                    engine.evaluate("made ? classes.contains('show') : false").toBool())
        for nothing in ("undefined", "null", '""'):
            self.assertEqual(page(f"platformOpening({nothing})"), ("", False))
        self.assertEqual(page('platformOpening("平台開啟中（1/5）...")'), ("平台開啟中（1/5）...", True))
        self.assertEqual(page('platformOpening("平台開啟中（2/5）...；場內：開好了")'),
                         ("平台開啟中（2/5）...\n場內：開好了", True))
        self.assertEqual(page('platformOpening("")')[1], False)
        self.assertEqual(page('pipToast("全部開好了", 4000)'), ("全部開好了", True))
        self.assertEqual(page('platformOpening("")'), ("全部開好了", True))     # an ordinary 快訊 is left alone


if __name__ == "__main__":
    unittest.main()
