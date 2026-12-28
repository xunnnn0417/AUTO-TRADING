"""The update LAB makes by itself after a close (fourth round of simulated
use, a whole trading day, 2026-12-26): it belongs to the 方案 that closed, it
writes 場內餘額 and 每日盈虧 and nothing else, nothing typed or read by hand
meanwhile can leave the trade's result out, and one close is written and
told once. Offline only: made-up trades, no platform, no sheet."""
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from trading_helper import gui
from trading_helper.close_history import CloseHistory

import test_auto_entry_state_machine as machine
from test_wrong_use_20261225 import WindowCase

NOTE = gui.TradingHelperApp.CLOSE_FOLLOWUP_NOTE
CLOSED_LINE = "場內 cTrader：已平倉，並確認無剩餘持倉。"


class AfterCloseCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.sheet(50000, 0)
        for name in ("flash_toast",):
            quiet = patch.object(gui, name)
            quiet.start()
            self.addCleanup(quiet.stop)
        pushes = patch.object(self.w, "_push_trade_message")
        self.pushes = pushes.start()
        self.addCleanup(pushes.stop)

    def sheet(self, balance, pnl):
        """What the sheet holds, as last read."""
        self.w.instruction = replace(machine.instruction(), internal_balance=Decimal(str(balance)),
                                     daily_pnl=Decimal(str(pnl)))

    def close_by_tp(self, ticket="made-up-1"):
        """場外 hits its 止盈: the card, and the read after it is asked for
        (no real read is started)."""
        with patch.object(self.w, "read_internal_balance") as read, patch.object(gui.QTimer, "singleShot"), \
                patch.object(self.w, "can_update", return_value=True):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name, ticket=ticket,
                                        outcome="tp", side="external"))
        read.assert_called_once_with("auto")
        return self.w.after_close_card

    def balance_read(self, value, **more):
        """What the read after the close hands back."""
        self.w._balance_read_origin = "auto"
        self.w._balance_read_running = False
        self.w._apply_internal_balance_read(dict(platform="cTrader", value=str(value), **more))

    def writes(self):
        """Every update that is started from here on: (values, was it LAB's own)."""
        seen = []
        catch = patch.object(self.w, "_write_trade_parameter_values",
                             side_effect=lambda values, label, **_kw: seen.append(
                                 (dict(values), bool(getattr(self.w, "_auto_parameter_update", False)))))
        catch.start()
        self.addCleanup(catch.stop)
        return seen


class OnlyItsOwnTwoValuesTests(AfterCloseCase):
    """It put 「~餘額」 in the box and pressed 更新: whatever stood in the other
    boxes went to the sheet with it (每日盈虧 -99 instead of +180), and a
    half-typed number stopped it without a word."""

    def test_what_is_being_typed_elsewhere_stays_where_it_is(self):
        self.close_by_tp()
        drafts = {"daily_pnl": "-99", "expected_sl_combined": "-7", "internal_entry_price": "41"}
        for key, text in drafts.items():
            self.w.parameter_inputs[key].setText(text)
        seen = self.writes()
        with patch.object(gui.QMessageBox, "warning") as warning:
            self.balance_read("50180")
        self.assertEqual(seen, [({"internal_balance": "50180.00", "daily_pnl": "180.00"}, True)])
        warning.assert_not_called()
        for key in ("expected_sl_combined", "internal_entry_price"):
            self.assertEqual(self.w.parameter_inputs[key].text(), drafts[key])
        self.assertFalse(getattr(self.w, "_auto_parameter_update", False))

    def test_a_half_typed_number_does_not_stop_it(self):
        for half in ("-", "abc", "1e"):
            with self.subTest(half=half):
                self.sheet(50000, 0)
                self.close_by_tp(ticket=f"made-up-{half}")
                self.w.parameter_inputs["expected_sl_combined"].setText(half)
                seen = self.writes()
                with patch.object(gui.QMessageBox, "warning") as warning:
                    self.balance_read("50180")
                self.assertEqual(seen, [({"internal_balance": "50180.00", "daily_pnl": "180.00"}, True)])
                warning.assert_not_called()

    def test_a_direction_picked_but_not_updated_is_not_written_with_it(self):
        self.close_by_tp()
        combo = self.w.internal_direction_input
        combo.blockSignals(True)                                     # picked, its own update not started
        combo.setCurrentIndex(combo.findData("SELL"))
        combo.blockSignals(False)
        self.assertNotEqual(str(combo.currentData()), self.w.instruction.sheet_direction)
        seen = self.writes()
        self.balance_read("50180")
        self.assertEqual([sorted(values) for values, _auto in seen], [["daily_pnl", "internal_balance"]])

    def test_a_loss_is_added_to_what_the_day_already_made(self):
        self.sheet(50000, 120.5)
        self.close_by_tp()
        seen = self.writes()
        self.balance_read("49610")
        self.assertEqual(seen, [({"internal_balance": "49610.00", "daily_pnl": "-269.50"}, True)])

    def test_the_tilde_it_showed_is_taken_away_and_the_box_is_not_filled(self):
        self.close_by_tp()
        box = self.w.parameter_inputs["internal_balance"]
        self.assertEqual(box.text(), "~")
        self.writes()
        self.balance_read("50180")
        self.assertEqual(box.text(), "")

    def test_without_sheet_values_it_says_once_that_nothing_was_written(self):
        card = self.close_by_tp()
        self.w.instruction = None
        seen = self.writes()
        with patch.object(self.w, "_after_close_notice") as notice, \
                patch.object(gui.QMessageBox, "warning") as warning:
            self.balance_read("50180")
        self.assertEqual(seen, [])
        warning.assert_not_called()
        notice.assert_called_once()
        self.assertEqual(notice.call_args.args[0], "平倉後餘額尚未更新")
        self.assertIn("沒有自動寫回場內餘額與每日盈虧", notice.call_args.args[1])
        self.assertTrue(card["balance_recovery_pending"])
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "")
        self.assertFalse(self.w._close_followup_live())

    def test_while_another_update_is_being_written_it_goes_behind_it(self):
        self.close_by_tp()
        self.w._parameter_write_active = True
        self.addCleanup(lambda: setattr(self.w, "_parameter_write_active", False))
        seen = self.writes()
        self.balance_read("50180")
        self.assertEqual(seen, [])                                   # not a second write beside the first
        self.assertTrue(self.w._parameter_write_pending)             # queued, as LAB's own
        self.assertTrue(self.w._parameter_pending_auto)
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "50180.00")
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "180.00")
        self.w._parameter_write_pending = False

    def test_after_open_platform_only_the_balance_is_written(self):
        self.w.parameter_inputs["expected_sl_combined"].setText("-7")
        seen = self.writes()
        with patch.object(self.w, "_manual_cash_today", return_value=False):
            self.w._update_balance_after_open(Decimal("1000.50"))
        self.assertEqual(seen, [({"internal_balance": "1000.50"}, True)])
        self.assertEqual(self.w.parameter_inputs["expected_sl_combined"].text(), "-7")
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "")


class HandsOffWhileItReadsTests(AfterCloseCase):
    """Until the new balance shows on the platform LAB reads it again for
    about 15 s. A balance read or typed by hand in that time took the 「~」
    away: only the balance was written then, 每日盈虧 stayed without the
    trade."""

    def test_the_read_keys_wait_for_it_on_every_screen(self):
        self.close_by_tp()
        self.assertTrue(self.w._close_followup_live())
        for origin in ("main", "side", "phone"):
            with self.subTest(origin=origin), patch.object(self.w, "read_internal_balance") as read, \
                    patch.object(self.w, "_end_manual_cash") as end, \
                    patch.object(self.w, "update_all_trade_parameters") as update:
                self.w.balance_same_note = None
                self.w.balance_button_clicked(origin)
                for nothing in (read, end, update):
                    nothing.assert_not_called()
                self.assertEqual(self.w.balance_same_note["text"], NOTE)
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "~")

    def test_the_flag_waits_for_it_too(self):
        self.close_by_tp()
        with patch.object(self.w, "read_internal_balance") as read, patch.object(self.w, "_end_manual_cash") as end:
            self.w.fill_pnl_from_day_start("main")
            self.assertEqual(self.w.balance_same_note["text"], NOTE)
            with self.assertRaisesRegex(ValueError, "請等它完成"):
                self.w.fill_pnl_from_day_start("phone")             # the phone shows what is raised
        read.assert_not_called()
        end.assert_not_called()

    def test_a_balance_typed_meanwhile_is_not_written_and_the_result_is_still_added(self):
        self.close_by_tp()
        box = self.w.parameter_inputs["internal_balance"]
        box.setText("50180")
        seen = self.writes()
        self.w.balance_same_note = None
        self.w.update_all_trade_parameters()
        self.assertEqual(seen, [])
        self.assertEqual(box.text(), "50180")                        # what he typed is still there
        self.assertEqual(self.w.balance_same_note["text"], NOTE)
        self.balance_read("50180")
        self.assertEqual(seen, [({"internal_balance": "50180.00", "daily_pnl": "180.00"}, True)])

    def test_a_daily_result_typed_meanwhile_waits_as_well(self):
        self.close_by_tp()
        self.w.parameter_inputs["daily_pnl"].setText("380")
        seen = self.writes()
        self.w.update_all_trade_parameters()
        self.assertEqual(seen, [])
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "380")

    def test_the_other_boxes_are_updated_as_usual(self):
        self.close_by_tp()
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "~")     # LAB's own mark
        self.w.parameter_inputs["expected_sl_combined"].setText("-7")
        seen = self.writes()
        with patch.object(gui.QMessageBox, "warning") as warning:
            self.w.update_all_trade_parameters()
        warning.assert_not_called()                                  # it said 「場內餘額 必須是數字」
        self.assertEqual(seen, [({"expected_sl_points": "-7"}, False)])

    def test_a_tilde_alone_is_never_called_a_wrong_number(self):
        self.w.parameter_inputs["internal_balance"].setText("~")
        seen = self.writes()
        with patch.object(gui.QMessageBox, "warning") as warning:
            self.w.update_all_trade_parameters()
        warning.assert_not_called()
        self.assertEqual(seen, [])
        self.w.parameter_inputs["internal_balance"].setText("~abc")   # a wrong one still is
        with patch.object(gui.QMessageBox, "warning") as warning:
            self.w.update_all_trade_parameters()
        self.assertIn("必須是數字", warning.call_args.args[2])
        self.assertEqual(seen, [])

    def test_hands_are_free_again_whatever_way_it_ends(self):
        def read_goes(expected=True):
            with patch.object(self.w, "read_internal_balance") as read:
                self.w.balance_button_clicked("main")
            self.assertEqual(read.called, expected)

        def written():
            self.writes()
            self.balance_read("50180")

        def failed():
            with patch.object(self.w, "_after_close_notice"):
                self.w._balance_read_origin = "auto"
                self.w._apply_internal_balance_read(dict(platform="cTrader", error="讀不到"))

        def never_changed():
            self.w._same_balance_retries = 0
            with patch.object(self.w, "_after_close_same_balance"):
                self.balance_read("50000")

        def long_ago():
            self.w._close_followup_until = 0                         # whatever went wrong with that read

        for number, end in enumerate((written, failed, never_changed, long_ago)):
            with self.subTest(end=end.__name__):
                self.sheet(50000, 0)
                self.close_by_tp(ticket=f"made-up-{number}")
                read_goes(False)
                end()
                self.assertFalse(self.w._close_followup_live())
                self.w._set_balance_button_state("idle")
                read_goes(True)

    def test_a_typed_balance_is_written_as_before_when_nothing_closed(self):
        self.w.parameter_inputs["internal_balance"].setText("50180")
        seen = self.writes()
        self.w.update_all_trade_parameters()
        self.assertEqual(seen, [({"internal_balance": "50180"}, False)])


class ItStaysWithTheProfileThatClosedTests(AfterCloseCase):
    """A 止盈, then another 方案 chosen while LAB still read the balance: the
    read went on for the 方案 now on the screen. Its balance was written to
    its own sheet again and told as the result of the close; the sheet of the
    方案 that closed was never updated."""

    def setUp(self):
        super().setUp()
        self.first = self.w.profiles.active_name
        with patch.object(gui, "themed_input_text", return_value=("第二個方案", True)), \
                patch.object(self.w, "read_sheet"):
            self.w.create_profile()
        self.second = self.w.profiles.active_name
        self.assertEqual(self.second, "第二個方案")
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")
        self.sheet(50000, 0)

    def switch(self, name):
        with patch.object(self.w, "read_sheet"), patch.object(gui.QTimer, "singleShot"), \
                patch.object(self.w, "_on_live_raw"), patch.object(self.w, "_refresh_live_context"):
            self.w.switch_profile(name)
        self.assertEqual(self.w.profiles.active_name, name)

    def test_switched_between_two_reads_it_goes_on_in_the_background(self):
        self.close_by_tp()
        self.w._close_balance_retry_pending = True                   # the next read is 3 s away
        self.switch(self.first)
        seen = self.writes()
        with patch.object(self.w, "read_internal_balance") as read, \
                patch.object(self.w, "_after_close_background") as background:
            self.w._retry_close_balance_read(self.w._close_followup_run)
        read.assert_not_called()                                     # not the balance of the 方案 on the screen
        background.assert_called_once()
        self.assertEqual(background.call_args.args[0], self.second)
        self.assertEqual(seen, [])
        self.assertFalse(self.w._close_balance_retry_pending)        # 填入 is not kept waiting
        self.assertFalse(self.w._close_followup_live())
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "")

    def test_a_read_that_comes_back_after_the_switch_is_not_used_here(self):
        self.close_by_tp()
        asked_for = self.w._balance_context()
        self.switch(self.first)
        self.sheet(49800, 0)                                         # the other 方案's sheet
        seen = self.writes()
        self.w.balance_same_note = None
        with patch.object(self.w, "_after_close_background") as background, \
                patch.object(self.w, "_send_after_close_summary") as told:
            self.balance_read("50180", context=asked_for)
        background.assert_called_once()
        self.assertEqual(background.call_args.args[0], self.second)
        self.assertEqual(seen, [])
        told.assert_not_called()
        self.assertIsNone(self.w.balance_same_note)                  # no 「方案或交易日已改變…請重新讀取」 either

    def test_switched_away_and_back_it_goes_on_here(self):
        self.close_by_tp()
        self.switch(self.first)
        self.switch(self.second)
        self.sheet(50000, 0)
        with patch.object(self.w, "read_internal_balance") as read, \
                patch.object(self.w, "_after_close_background") as background:
            self.w._retry_close_balance_read(self.w._close_followup_run)
        read.assert_called_once_with("auto")
        background.assert_not_called()
        seen = self.writes()
        self.balance_read("50180")
        self.assertEqual(seen, [({"internal_balance": "50180.00", "daily_pnl": "180.00"}, True)])

    def test_renamed_meanwhile_it_is_still_the_same_profile(self):
        self.close_by_tp()
        self.w._follow_profile_rename(self.second, "新的名字")
        self.assertEqual(self.w._close_followup_owner, "新的名字")

    def test_deleted_meanwhile_it_says_so_and_writes_nothing(self):
        self.close_by_tp()
        self.w._close_followup_owner = "已經不在的方案"
        seen = self.writes()
        with patch.object(self.w, "read_internal_balance") as read, \
                patch.object(self.w, "_after_close_background") as background, \
                patch.object(self.w, "_after_close_notice") as notice:
            self.w._retry_close_balance_read()
        for nothing in (read, background):
            nothing.assert_not_called()
        self.assertIn("找不到開單的方案「已經不在的方案」", notice.call_args.args[1])
        self.assertEqual(seen, [])


class OneCloseIsWrittenAndToldOnceTests(AfterCloseCase):
    """場外 closed by 止盈, 場內 still open, 兩邊平倉 pressed: two reads were
    going on. The sheet was written twice, the result told twice, and both
    still ended with 「場內平倉尚待確認 · 仍有持倉」."""

    def test_a_newer_read_takes_over_from_the_one_before(self):
        self.close_by_tp()
        with patch.object(gui.QTimer, "singleShot") as later:
            self.balance_read("50000")                               # not changed yet: again in 3 s
        older = later.call_args.args[-1]
        with patch.object(self.w, "read_internal_balance") as read, \
                patch.object(self.w, "can_update", return_value=True):
            self.w._after_close_update("一鍵平倉完成")                # 兩邊平倉 asks for its own
            read.assert_called_once_with("auto")
            self.assertFalse(self.w._close_balance_retry_pending)
            older()                                                  # the 3 s of the one before are over
            read.assert_called_once_with("auto")                     # no second read beside it

    def test_the_next_read_waits_for_one_that_is_running(self):
        self.close_by_tp()
        self.w._balance_read_running = True                          # 「重新讀取」 reads the balance this moment
        with patch.object(self.w, "read_internal_balance") as read, patch.object(gui.QTimer, "singleShot") as later:
            self.w._retry_close_balance_read()
            read.assert_not_called()
            self.assertTrue(self.w._close_balance_retry_pending)     # 填入 still waits
            self.w._balance_read_running = False
            later.call_args.args[-1]()
            read.assert_called_once_with("auto")
        self.assertFalse(self.w._close_balance_retry_pending)

    def test_a_balance_already_written_and_told_is_left_alone(self):
        card = self.close_by_tp()
        card.update(balance_verified=True, balance_recovery_pending=False)   # the first read wrote and told it
        self.sheet(49610, -390)
        seen = self.writes()
        with patch.object(self.w, "_send_after_close_summary") as told, \
                patch.object(self.w, "_after_close_notice") as notice:
            self.balance_read("49610")
        self.assertEqual(seen, [])
        for nothing in (told, notice):
            nothing.assert_not_called()
        self.pushes.assert_not_called()
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "")
        self.assertFalse(self.w._close_followup_live())

    def test_one_that_was_not_told_yet_is_written(self):
        card = self.close_by_tp()
        card.update(balance_verified=False, balance_recovery_pending=True)
        self.sheet(49610, -390)                                      # typed by hand meanwhile, say
        seen = self.writes()
        self.balance_read("49610")
        self.assertEqual(seen, [({"internal_balance": "49610.00", "daily_pnl": "-390.00"}, True)])

    def test_closed_by_this_press_the_older_still_open_goes(self):
        card = self.close_by_tp()
        self.w._apply_closed_internal_check(card, dict(open=True))   # 場內 was looked at: still open
        self.assertEqual(card["closure_note"], "場內平倉尚待確認 · 仍有持倉")
        row = self.w.close_history.row(card["close_id"])
        self.assertEqual(row["closure_note"], "場內平倉尚待確認 · 仍有持倉")
        self.w._register_manual_closes(CLOSED_LINE)
        self.assertIs(self.w._close_followup_card(), card)           # the same close, not a second one
        self.assertNotIn("closure_note", card)
        self.assertEqual(card["internal_close_state"], "closed")
        self.assertTrue(card["internal_closed_confirmed_at"])
        self.assertNotIn("closure_note", self.w.close_history.row(card["close_id"]))

    def test_nothing_found_there_counts_the_same(self):
        card = self.close_by_tp()
        self.w._apply_closed_internal_check(card, dict(open=True))
        self.w._register_manual_closes("場內 cTrader：沒有持倉。\n場外 MT5：已平倉。")
        self.assertNotIn("closure_note", card)
        self.assertEqual(card["internal_close_state"], "closed")

    def test_only_the_other_side_closed_keeps_what_is_still_to_check(self):
        card = self.close_by_tp()
        self.w._apply_closed_internal_check(card, dict(open=True))
        self.w._register_manual_closes("場外 MT5：已平倉。")
        self.assertEqual(card["closure_note"], "場內平倉尚待確認 · 仍有持倉")
        self.assertEqual(card["internal_close_state"], "open")
        self.assertNotIn("internal_closed_confirmed_at", card)

    def test_the_close_event_of_the_inside_takes_the_older_note_away(self):
        card = self.close_by_tp()
        self.w._apply_closed_internal_check(card, dict(open=True))
        with patch.object(self.w, "_after_close_update"), patch.object(gui.QTimer, "singleShot"):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name, ticket="made-up-1",
                                        outcome="closed", side="internal"))
        now = self.w.after_close_card
        self.assertTrue(now["internal_closed_confirmed_at"])
        self.assertNotIn("closure_note", now)
        self.assertEqual(now["internal_close_state"], "closed")
        self.assertEqual(now["outcome"], "tp")                       # still the 止盈 it was


class RecordDropsTheNoteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.history = CloseHistory(Path(folder.name) / "close_history.json")

    def row(self, **card):
        self.history.upsert(dict(close_id="made-up", profile="甲", **card))
        return self.history.row("made-up")

    def test_confirmed_without_a_note_drops_the_one_that_was_kept(self):
        self.assertEqual(self.row(outcome="tp", closure_note="場內平倉尚待確認 · 仍有持倉")["closure_note"],
                         "場內平倉尚待確認 · 仍有持倉")
        self.assertNotIn("closure_note", self.row(outcome="tp", internal_closed_confirmed_at=1798224308))

    def test_not_confirmed_or_another_note_keeps_it(self):
        self.row(outcome="tp", closure_note="場內平倉尚待確認")
        self.assertEqual(self.row(balance="49,610.00")["closure_note"], "場內平倉尚待確認")      # a part of the card
        self.history.upsert(dict(close_id="other", profile="乙", state="unknown",
                                 closure_note="方案已刪除，平倉結果未記錄"))
        self.history.upsert(dict(close_id="other", profile="乙", internal_closed_confirmed_at=1798224308))
        self.assertEqual(self.history.row("other")["closure_note"], "方案已刪除，平倉結果未記錄")

    def test_a_note_given_with_the_confirmation_is_the_one_kept(self):
        self.row(outcome="tp", closure_note="場內平倉尚待確認")
        row = self.row(internal_closed_confirmed_at=1798224308, closure_note="場內平倉尚待確認 · 請確認平台持倉分頁")
        self.assertEqual(row["closure_note"], "場內平倉尚待確認 · 請確認平台持倉分頁")


if __name__ == "__main__":
    unittest.main()
