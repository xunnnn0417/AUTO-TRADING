"""A whole trading day by an impatient person, round 5 of the simulated-use
runs (2026-12-26): what the helper's own close stands for ends with the next
entry of that 方案."""
import time
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from trading_helper import close_selection, gui, half_entry
from trading_helper.close_lifecycle import entered_again_after

from test_after_close_update_20261226 import AfterCloseCase

BOTH_CLOSED = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已平倉。"


class TheNextTradeIsItsOwnTests(AfterCloseCase):
    """兩邊平倉, the next entry 45 s later, its 止損 40 s after that: the 止損
    was taken for the 兩邊平倉 of the trade before - nothing read, nothing
    written, no notice, no push; the sheet stayed 300 above the platform."""

    def setUp(self):
        super().setUp()
        self.name = self.w.profiles.active_name
        self.count = 0

    def enter(self, ago=0):
        """An entry was confirmed `ago` seconds ago: its row, and the 方案 is
        marked as entered."""
        self.count += 1
        self.w._record_trade_entry(dict(
            profile=self.name, internal_dir="BUY", external_dir="SELL", balance_before="50000",
            internal_targets={"ticket": f"inside-{self.count}"}))
        self.assertIn(self.name, self.w._entered_at)                  # the mark the program itself makes
        self.w._entered_at[self.name] = time.monotonic() - ago
        return self.w.close_history.open_entry(self.name)

    def lab_closes_both(self, ago=50, tickets=None):
        """兩邊平倉 closed both sides `ago` seconds ago."""
        earlier = self.w._close_followup_card(self.name)
        if earlier:
            earlier["observed_at"] = time.time() - 300                # the close before that: long over
        self.w._close_both_at = time.monotonic() - ago
        self.w._close_both_result_profiles = [self.name]
        self.w._close_both_closed_tickets = tickets
        self.w._register_manual_closes(BOTH_CLOSED)
        card = self.w._close_followup_card(self.name)
        card["observed_at"] = time.time() - ago
        return card

    def ended(self, **info):
        """MT5 tells a position of this 方案 ended; -> was the balance read asked for."""
        with patch.object(self.w, "_after_close_update") as update, patch.object(gui.QTimer, "singleShot"), \
                patch.object(self.w, "log") as log:
            self.w._live_pnl_closed(dict(profile=self.name, side="external", **info))
        return update, " ".join(str(call.args[0]) for call in log.call_args_list)

    def test_the_stop_of_the_next_trade_is_read_and_told(self):
        first = self.enter(ago=200)
        older = self.lab_closes_both()
        second = self.enter()
        self.assertNotEqual(first, second)
        update, said = self.ended(ticket="mt5-2", outcome="sl")
        update.assert_called_once_with()
        self.assertNotIn("不重複更新", said)
        card = self.w.after_close_card
        self.assertIsNot(card, older)
        self.assertEqual((card["ticket"], card["outcome"], card["close_id"]), ("mt5-2", "sl", second))
        self.assertNotIn("manual_operation", card)                    # nothing taken over from the close before
        self.assertEqual(self.w.close_history.row(second)["outcome"], "sl")
        before = self.w.close_history.row(first)
        self.assertEqual((before["outcome"], before["state"]), ("closed", "closed"))     # the trade before stays as it ended

    def test_its_take_profit_and_its_hand_close_as_well(self):
        for outcome in ("tp", "closed", None):
            with self.subTest(outcome=outcome):
                self.enter(ago=200)
                self.lab_closes_both()
                self.enter()
                update, said = self.ended(ticket="mt5-2", outcome=outcome)
                update.assert_called_once_with()
                self.assertNotIn("一鍵平倉", said)

    def test_the_record_of_the_close_before_ends_at_the_entry(self):
        """The live display can miss a quick re-entry: with that record still
        there a close by hand was taken for the close before - nothing
        written, or the row of the trade before changed."""
        self.enter(ago=200)
        self.lab_closes_both()
        self.w._close_followups["另一個方案"] = other = dict(profile="另一個方案")
        self.w._after_close_cards()["另一個方案"] = other
        self.assertIsNotNone(self.w._close_followup_card(self.name))
        self.assertIsNotNone(self.w._after_close_cards().get(self.name))
        self.enter()
        self.assertIsNone(self.w._close_followup_card(self.name))
        self.assertIsNone(self.w._closed_result_card())               # (the 「訂單已結束」 card was taken instead)
        self.assertIs(self.w._close_followups["另一個方案"], other)
        self.assertIs(self.w._after_close_cards()["另一個方案"], other)

    def test_the_row_before_keeps_its_money_when_the_next_is_closed_by_hand(self):
        first = self.enter(ago=200)
        self.lab_closes_both()
        before = dict(self.w.close_history.row(first))
        self.enter()
        update, _said = self.ended(ticket="mt5-2", outcome=None)
        update.assert_called_once_with()
        with patch.object(self.w, "_after_close_notice") as told:
            self.w._send_after_close_summary()
        self.assertIsNone(told.call_args.kwargs.get("result"))        # its own notice, not the close before's
        self.assertEqual(self.w.close_history.row(first), before)

    def test_the_same_fills_reported_again_end_nothing(self):
        self.enter(ago=200)
        card = self.lab_closes_both()
        self.count -= 1                                               # (人工核對: the same ticket once more)
        self.w._record_trade_entry(dict(profile=self.name, internal_dir="BUY", external_dir="SELL",
                                        balance_before="50000", internal_targets={"ticket": "inside-1"}))
        self.assertIs(self.w._close_followup_card(self.name), card)

    def test_until_then_what_ends_is_still_the_helpers_close(self):
        for outcome, line in (("closed", "不重複更新"), (None, "持倉是一鍵平倉關掉的")):
            with self.subTest(outcome=outcome):
                self.enter(ago=200)
                card = self.lab_closes_both(ago=3)
                update, said = self.ended(ticket="mt5-1", outcome=outcome)
                update.assert_not_called()
                self.assertIn(line, said)
                now = self.w._close_followup_card(self.name)          # still that close
                self.assertEqual((now["close_id"], now["manual_operation"]), (card["close_id"], True))

    def test_the_helpers_own_ticket_reported_late_is_still_its_own(self):
        self.enter(ago=200)
        self.lab_closes_both(tickets={(self.name, "mt5-1")})
        self.enter()
        for outcome, line in (("closed", "不重複更新"), (None, "持倉是一鍵平倉關掉的")):
            update, said = self.ended(ticket="mt5-1", outcome=outcome)
            update.assert_not_called()
            self.assertIn(line, said)

    def test_the_money_of_the_next_trade_is_not_put_on_the_card_before(self):
        self.enter(ago=200)
        older = self.lab_closes_both()
        own, next_one = {"external": (Decimal("-12.00"), False)}, {"external": (Decimal("-300.00"), False)}
        self.w._keep_close_pnl(self.name, dict(ticket="mt5-1", pnl=own))
        kept = dict(older)                                            # its own money: taken
        self.assertIn("12.00", kept["pnl_external"])
        self.assertNotIn(self.name, self.w.__dict__.get("_pending_close_pnl", {}))
        self.enter()
        self.w._keep_close_pnl(self.name, dict(ticket="mt5-2", pnl=next_one))
        self.assertEqual(dict(older), kept)
        self.assertEqual(self.w._pending_close_pnl[self.name][1:], ("mt5-2", next_one))

    def test_a_close_right_after_the_next_entry_gets_a_card_of_its_own(self):
        first = self.enter(ago=200)
        older = self.lab_closes_both(ago=20)                          # 20 s ago
        self.w._close_both_at = time.monotonic()
        self.w._register_manual_closes(BOTH_CLOSED)                   # pressed again: the same close
        self.assertIs(self.w._close_followup_card(self.name), older)
        second = self.enter()
        self.w._register_manual_closes(BOTH_CLOSED)
        newer = self.w._close_followup_card(self.name)
        self.assertIsNot(newer, older)
        self.assertEqual((older["close_id"], newer["close_id"]), (first, second))
        self.assertEqual(self.w.close_history.row(second)["state"], "closed")

    def test_no_entry_known_changes_nothing(self):
        card = dict(observed_at=time.time() - 50)
        self.assertFalse(entered_again_after(self.w, self.name, card))
        self.assertFalse(entered_again_after(MagicMock(), self.name, card))        # a stand-in of another test
        self.assertFalse(entered_again_after(object(), self.name, card))
        self.w.__dict__["_entered_at"] = {self.name: time.monotonic()}
        self.assertTrue(entered_again_after(self.w, self.name, card))
        self.assertFalse(entered_again_after(self.w, self.name, dict(observed_at=time.time() + 5)))
        self.assertFalse(entered_again_after(self.w, self.name, None))
        self.assertFalse(entered_again_after(self.w, "another", card))


class HalfEntryCloseCarriesOnlyWhatIsStillClosingTests(unittest.TestCase):
    """LAB closes the one side of another 方案's half entry: the 方案 closed a
    moment ago keeps its own close - unless it was entered again since."""

    def closed(self, entered):
        app = MagicMock()
        app._close_both_at = time.monotonic() - 30
        app._close_both_result_profiles = ["甲"]
        app._close_both_closed_tickets = set()
        app._close_both_balance_profiles = ["甲"]
        app._close_both_target_roles = {}
        if entered is not None:
            app.__dict__["_entered_at"] = {"甲": entered}
        with patch.object(half_entry, "_open_row", return_value={"id": "row"}):
            half_entry.closed(app, dict(profile="乙", role="external", ticket="9",
                                        platforms={"internal": "cTrader", "external": "MT5"}))
        return app._close_both_result_profiles

    def test_a_profile_entered_again_is_not_carried_along(self):
        self.assertEqual(self.closed(None), ["甲", "乙"])                              # as before
        self.assertEqual(self.closed(time.monotonic() - 100), ["甲", "乙"])            # entered before its close
        self.assertEqual(self.closed(time.monotonic() - 5), ["乙"])                    # entered since


class StoppedBeforeAnyCloseKeyTests(AfterCloseCase):
    """Esc at the position check of a 兩邊平倉: nothing was pressed, yet it
    was told as 「結果待確認（請核對平台）」 with a push, while the phone said
    「已停止，沒有平倉。」."""

    PLAN = [("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {})]

    def stopped(self, done=None, committed=False, rest=False, countdown=None):
        def together(group, results, **_):
            results.update(done or {})
            raise gui.EmergencyStopped("stopped")
        self.w._close_both_rest = rest
        self.w.emergency.committed = committed
        self.addCleanup(setattr, self.w.emergency, "committed", False)
        self.addCleanup(setattr, self.w, "_close_both_rest", False)
        results = []
        with patch("trading_helper.close_both.close_together", side_effect=together), \
             patch("trading_helper.close_both.close_groups", return_value=[self.PLAN]), \
             patch("trading_helper.close_both.close_sides", return_value={}), \
             patch.object(self.w, "signals", MagicMock()) as signals:
            with self.assertRaises(gui.EmergencyStopped) as raised:
                self.w._run_close_both_sides(self.PLAN, results, before_click=countdown)
        return raised.exception, signals.close_both_result.emit, results

    def test_nothing_pressed_is_told_as_stopped_and_nothing_closed(self):
        for done in ({}, {"場內": "cTrader：無持倉。"}):
            with self.subTest(done=done):
                error, result, lines = self.stopped(done)
                self.assertIs(getattr(error, "_nothing_closed", False), True)
                result.assert_not_called()
                self.assertEqual(lines, [])

    def test_after_a_close_key_the_result_is_shown_as_before(self):
        # (with a countdown cTrader's first key is pressed before it is committed)
        for case in (dict(committed=True), dict(done={"場內": "cTrader：已平倉，並確認無剩餘持倉。"}),
                     dict(countdown=lambda: None)):
            with self.subTest(case=case):
                error, result, lines = self.stopped(**case)
                self.assertFalse(getattr(error, "_nothing_closed", False))
                result.assert_called_once()
                self.assertIn("場外：已緊急停止，沒有繼續。", lines)

    def test_the_rest_close_keeps_its_result(self):
        """It is that result which says the close will not come back by itself."""
        error, result, lines = self.stopped(rest=True)
        self.assertFalse(getattr(error, "_nothing_closed", False))
        result.assert_called_once()
        self.assertEqual(lines, ["場內：已緊急停止，沒有繼續。", "場外：已緊急停止，沒有繼續。"])


class AStopThatIsOverTests(AfterCloseCase):
    """兩邊平倉 stopped with Esc, then pressed again: every read of the list
    failed on the old stop - 「持倉未確認」, the key grey."""

    def open_list(self):
        with patch.object(gui, "QMessageBox", side_effect=RuntimeError("far enough")), \
                patch.object(self.w, "log") as log:
            with self.assertRaises(RuntimeError):
                close_selection.begin_selection(self.w)
        return [str(call.args[0]) for call in log.call_args_list]

    def setUp(self):
        super().setUp()
        self.addCleanup(self.w.emergency.reset)
        self.addCleanup(setattr, self.w, "_active_tasks", 0)

    def test_it_ends_when_the_list_is_opened(self):
        self.w.emergency.event.set()
        self.assertEqual(self.open_list(), ["已解除緊急停止，重新讀取持倉。"])
        self.assertFalse(self.w.emergency.event.is_set())

    def test_not_while_something_is_running(self):
        self.w.emergency.event.set()
        self.w._active_tasks = 1
        self.assertEqual(self.open_list(), [])
        self.assertTrue(self.w.emergency.event.is_set())

    def test_no_stop_nothing_said(self):
        self.assertEqual(self.open_list(), [])


class ClosedByHandNoteTests(AfterCloseCase):
    """Closed by hand on the platform, the balance not changed yet: the
    notice promised 「讀到更新後的數值時，會自動寫回」 - which only a close
    LAB has a record of can do."""

    def said(self):
        with patch.object(self.w, "_after_close_notice") as notice:
            self.w._show_same_balance_notice(self.w.profiles.active_name, "50000")
        return notice.call_args.args[1]

    def test_without_a_record_nothing_is_promised(self):
        self.assertIsNone(self.w._close_followup_card(self.w.profiles.active_name))
        text = self.said()
        self.assertIn("平倉後按「讀取餘額」，再按打勾寫回試算表", text)
        self.assertNotIn("會自動寫回", text)

    def test_with_a_record_it_is_said_as_before(self):
        self.close_by_tp()
        self.assertIn("會自動寫回並讀回確認", self.said())


if __name__ == "__main__":
    unittest.main()
