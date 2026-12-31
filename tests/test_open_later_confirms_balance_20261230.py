"""平台晚一點才開：讀到餘額就自己寫回並讀回確認，不用再按打勾（使用者 2026-12-30）。

18:56 the check could not read the balance (cTrader was not open), 18:57 it
was opened from LAB: today's 初始餘額 was recorded, but 每日獲利/虧損 waited
for the check beside 場內餘額. Offline: fake sheet and balance only.
"""
import time
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import test_balance_before_value_error_20261211 as sync_tests
import test_compact_followup_controls as fixtures
from trading_helper import gui

NOT_OPEN = "找不到已綁定的視窗"


class Sheet(sync_tests.Sheet):
    def __init__(self, balance="50000.00", pnl="-120.50"):
        super().__init__()
        self.wrong = False
        self.cash = {"internal_balance": balance, "daily_pnl": pnl}


class OpenLaterTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = sync_tests.BalanceBeforeValueErrorTests.prepare
    run_until_idle = sync_tests.BalanceBeforeValueErrorTests.run_until_idle

    def not_open_yet(self, sheet, start=None):
        """The sheet is read, the platform is not open: the check fails."""
        w = self.prepare(sheet, error=NOT_OPEN)
        self.manager = w._sheet_balance_sync()
        ui = w.store.data["ui"]
        ui.pop("pnl_changed_day", None)
        ui.pop(w.MANUAL_CASH_KEY, None)
        if start is None:
            ui.pop("day_start_balance", None)
        else:
            ui["day_start_balance"] = dict(day=w._trading_day_now(), value=start, at="09:00")
        w.read_sheet()
        self.run_until_idle()
        self.assertIn("場內餘額讀取失敗", w._balance_read_message)
        self.assertEqual(sheet.writes, [])
        self.notes, self.launch = [], []
        for name, seen in (("_publish_balance_note", lambda origin, text, **_k: self.notes.append((origin, text))),
                           ("_show_platform_launch_note", self.launch.append)):
            p = patch.object(w, name, side_effect=seen)
            p.start()
            self.addCleanup(p.stop)
        return w

    def balance(self, value):
        """What the platform shows when it is read from now on."""
        w = self.w

        def read(origin="main"):
            self.order.append("balance")
            w._balance_read_origin = origin
            w._apply_internal_balance_read(dict(platform="cTrader", **(
                dict(error=NOT_OPEN) if value in (None, NOT_OPEN) else dict(value=value))))
        return patch.object(w, "read_internal_balance", side_effect=read)

    def opened(self, value, pick=None, now=None, during=None):
        """LAB opened the platform and read this balance (or could not).
        during: what happens while the overnight question is open."""
        name = self.w.profiles.active_name
        result = [] if value is None else [{"profile": name, "value": value, "kind": "active",
                                            "read_at": time.monotonic()}]

        def ask(_app, _lines, _differ):
            if during is not None:
                during()
            return pick
        with patch.object(type(self.w), "_ask_overnight_batch", autospec=True, side_effect=ask) as asked, \
             self.balance(now or value):
            self.w._platform_balances_done({"results": result, "unread": [] if result else [name]})
            self.settle()
        return asked

    def settle(self):
        self.run_until_idle()
        end = time.monotonic() + 5
        while getattr(self.w, "_platform_preparation", None) is not None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        self.run_until_idle()

    def read_by_hand(self, value, origin="main"):
        """The key beside 場內餘額, on the computer or the phone."""
        with self.balance(value):
            self.w.balance_button_clicked(origin)
            self.settle()

    def assertWaitsForCheck(self):
        self.assertEqual(self.w._balance_button_state, "ready")

    def clear_check(self):
        self.w._set_balance_button_state("idle")
        self.w._set_day_start_button_state("idle")
        for entry in self.w.parameter_inputs.values():
            entry.clear()

    def assertConfirmed(self):
        """Nothing is left to press, on any screen."""
        from trading_helper.balance_audit import payload
        w = self.w
        self.assertEqual((w._balance_button_state, w._day_start_button_state), ("idle", "idle"))
        self.assertEqual([w.parameter_inputs[key].text() for key in ("internal_balance", "daily_pnl")], ["", ""])
        self.assertIn(payload(w)["state"], ("same", "updated"))
        for text in [text for _origin, text in self.notes] + self.launch:
            self.assertNotIn("打勾", text)

    # ---- opened from LAB
    def test_his_case_first_read_of_the_day(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet)
        asked = self.opened("50000")
        asked.assert_not_called()
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertEqual(w._day_start_record()[0], D("50000.00"))
        self.assertConfirmed()
        self.assertEqual(len(self.launch), 1)
        self.assertIn("啟動準備完成", self.launch[0])

    def test_nothing_to_write(self):
        sheet = Sheet(pnl="0")
        self.not_open_yet(sheet)
        self.opened("50000")
        self.assertEqual(sheet.writes, [])
        self.assertConfirmed()
        self.assertIn("啟動準備完成", self.launch[0])

    def test_overnight_answer_writes_both_at_once(self):
        for pick, pnl in (("last", "250.00"), ("value", "0.00")):
            with self.subTest(pick=pick):
                sheet = Sheet()
                w = self.not_open_yet(sheet)
                asked = self.opened("50250", pick)
                asked.assert_called_once()
                self.assertEqual(sheet.writes, [{"internal_balance": "50250.00", "daily_pnl": pnl}])
                self.assertConfirmed()
                self.assertIn("已更新並讀回確認", self.launch[0])
                self.assertIsNotNone(w._require_instruction())

    def test_closed_without_an_answer_is_the_balance_read(self):
        """(It stayed open until the next time: over a restart or into the
        next day the change was counted in the wrong day, 2026-12-31.)"""
        sheet = Sheet()
        w = self.not_open_yet(sheet)
        self.opened("50250", None)
        self.assertEqual(sheet.writes, [{"internal_balance": "50250.00", "daily_pnl": "0.00"}])
        self.assertEqual(D(w._day_start_record()[0]), D("50250"))
        self.assertConfirmed()

    def test_the_question_says_what_closing_it_does(self):
        seen = []

        def act():
            box = QApplication.activeModalWidget()
            if box is None:
                return gui.QTimer.singleShot(50, act)
            seen.append(" ".join(label.text() for label in box.findChildren(gui.QLabel)))
            if isinstance(how, str):
                next(one for one in box.findChildren(gui.QPushButton) if one.text().startswith(how)).click()
            else:
                how(box)
        for how, answer in ((lambda box: box.close(), "value"), (lambda box: box.reject(), "value"),
                            ("用試算表上次的餘額", "last"), ("用讀到的餘額", "value")):
            gui.QTimer.singleShot(50, act)
            self.assertEqual(self.w._ask_overnight_batch(["乙：19,700.00"], [("乙", D("19700"), D("20000"))]), answer)
        self.assertIn("直接關掉這個視窗＝用讀到的餘額", seen[0])

    def test_opened_again_later_the_same_day_counts_the_day(self):
        sheet = Sheet(pnl="0")
        self.not_open_yet(sheet, start="50000")
        self.opened("50180")
        self.assertEqual(sheet.writes, [{"internal_balance": "50180.00", "daily_pnl": "180.00"}])
        self.assertConfirmed()

    def test_what_is_being_typed_elsewhere_is_left_alone(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet)
        w.parameter_inputs["expected_sl_combined"].setText("-7")
        by_hand = []
        real = w._write_trade_parameter_values
        with patch.object(w, "_write_trade_parameter_values", side_effect=lambda *a, **k: (
                by_hand.append(not w._auto_parameter_update), real(*a, **k))):
            self.opened("50000")
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertEqual(w.parameter_inputs["expected_sl_combined"].text(), "-7")
        self.assertEqual(by_hand, [False])               # LAB's own update: not 手動模式
        self.assertFalse(w._manual_cash_today())

    def test_values_typed_by_hand_today_stay(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        w._mark_day(w.MANUAL_CASH_KEY)
        self.opened("50300")
        self.assertEqual(sheet.writes, [])
        self.assertTrue(w._manual_cash_today())

    def test_opened_during_the_check_says_ready_only_after_the_write(self):
        # (it said 尚待確認 while its balance was on the way to the sheet)
        sheet = Sheet()
        w = self.prepare(sheet)
        w.store.data["ui"].pop("day_start_balance", None)
        w.store.data["ui"].pop("pnl_changed_day", None)
        self.manager = w._sheet_balance_sync()
        self.notes, self.launch = [], []
        w._launching_platforms = True
        w.read_sheet()
        end = time.monotonic() + 5
        while self.manager.phase != "ready" and time.monotonic() < end:
            QApplication.processEvents()
        w._launching_platforms = False
        # An 預期止損 typed meanwhile is no reason to stop (it was: nothing
        # was written, and the notice still said 可以開始使用).
        w.parameter_inputs["expected_sl_combined"].setText("-7")
        with patch.object(w, "_show_platform_launch_note", side_effect=self.launch.append):
            self.opened("50250", "last")
        self.assertEqual(self.order, [])                 # not read a second time
        self.assertEqual(sheet.writes, [{"internal_balance": "50250.00", "daily_pnl": "250.00"}])
        self.assertIn("已更新並讀回確認", self.launch[0])
        self.assertEqual(w.parameter_inputs["expected_sl_combined"].text(), "-7")

    # ---- the balance the opening read is never written once it may be old
    def test_a_trade_closed_while_the_question_was_open(self):
        for pick, pnl in (("last", "700.00"), ("value", "450.00")):
            with self.subTest(pick=pick):
                sheet = Sheet(pnl="0")
                w = self.not_open_yet(sheet)

                def close():
                    w._after_close_update()
                    end = time.monotonic() + 5
                    while sheet.cash["internal_balance"] != "50700.00" and time.monotonic() < end:
                        QApplication.processEvents()
                        time.sleep(0.01)
                with patch.object(w, "_after_close_notice"):
                    self.opened("50250", pick, now="50700", during=close)
                self.assertEqual(sheet.cash, {"internal_balance": "50700.00", "daily_pnl": pnl})
                self.assertFalse([write for write in sheet.writes if write.get("internal_balance") == "50250.00"])
                self.assertIn("50,700.00（已更新並讀回確認）", self.launch[0])
                w._close_followup_owner = None

    def test_closed_between_the_read_and_the_result_counts_once(self):
        """Another 方案's login took longer: this one's balance was read, its
        trade closed and was written, only then the opening was done."""
        for before, after, pnl0, gain in (("50000", "50700", "0", "700"), ("50000", "49300", "0", "-700"),
                                          ("50250", "50700", "0", "700")):
            with self.subTest(before=before, after=after):
                sheet = Sheet(pnl=pnl0)
                w = self.not_open_yet(sheet)
                name = w.profiles.active_name
                stale = {"profile": name, "value": before, "kind": "active", "read_at": time.monotonic()}
                time.sleep(0.02)
                with patch.object(w, "_after_close_notice"), self.balance(after), \
                     patch.object(type(w), "_ask_overnight_batch", autospec=True, return_value="last") as asked:
                    w._after_close_update()
                    self.settle()
                    self.assertEqual(D(sheet.cash["daily_pnl"]), D(gain))
                    w._platform_balances_done({"results": [stale], "unread": []})
                    self.settle()
                asked.assert_not_called()
                self.assertEqual((D(sheet.cash["internal_balance"]), D(sheet.cash["daily_pnl"])), (D(after), D(gain)))
                self.assertEqual(w._day_start_record()[0], D("50000.00"))
                self.assertIn("啟動準備完成", self.launch[-1])
                self.clear_check()

    def test_a_sample_read_before_a_close_is_never_used(self):
        w = self.not_open_yet(Sheet(), start="50000")
        self.manager._start_marks()
        self.manager.context, self.manager.phase = w._trade_settings_context(), "queued"
        self.manager.started = time.monotonic()
        read_at = time.monotonic()
        time.sleep(0.02)
        w._note_cash_moved()
        self.manager.use_platform_sample("50000", read_at)
        self.assertIsNone(self.manager.sample)
        time.sleep(0.05)
        self.manager.use_platform_sample("50700", time.monotonic())
        self.assertEqual(self.manager.sample, "50700")
        w._note_cash_moved("別的方案")                  # another 方案's trade: no matter
        self.manager.use_platform_sample("50700", time.monotonic())
        self.assertEqual(self.manager.sample, "50700")
        self.manager.finish()

    def test_another_profiles_open_question_does_not_hold_this_one_back(self):
        sheet = Sheet(pnl="-300.00")
        w = self.not_open_yet(sheet)
        name = w.profiles.active_name
        results = [{"profile": name, "value": "50000", "kind": "active", "read_at": time.monotonic()},
                   {"profile": "乙", "value": "20300", "kind": "written", "last": "20000", "pnl": "0"}]
        with patch.object(w, "_day_start_offers", return_value=(
                [(name, D("50000"), D("50000"))], [("乙", D("20300"), D("20000"))])), \
             patch.object(type(w), "_ask_overnight_batch", autospec=True, return_value="last"), self.balance("50000"):
            w._platform_balances_done({"results": results, "unread": []})
            self.settle()
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertConfirmed()
        self.assertIn("尚待確認", self.launch[0])           # 乙 still is

    def test_read_by_hand_over_a_pnl_being_typed_waits_for_the_check(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        w.parameter_inputs["daily_pnl"].setText("-400")
        self.read_by_hand("50180")
        self.assertEqual(sheet.writes, [])
        self.assertWaitsForCheck()

    def test_read_by_hand_on_another_account_waits_for_the_check(self):
        sheet = Sheet(pnl="0")
        w = self.not_open_yet(sheet, start="50000")
        with patch.object(w, "_day_start_of_other", return_value=True), \
             patch.object(w, "_ask_new_account_later"), patch.object(w, "_use_known_day_start", return_value=False):
            self.read_by_hand("100000")
        self.assertEqual(sheet.writes, [])
        self.assertWaitsForCheck()

    def test_it_waits_for_the_update_after_a_close(self):
        sheet = Sheet(pnl="0")
        w = self.not_open_yet(sheet, start="50000")
        w._close_followup_owner, w._close_followup_until = object(), time.monotonic() + 60
        with self.balance("50180"):
            self.manager.platform_opened()
            self.manager.advance()
            self.assertEqual((self.order, self.manager.phase), (["balance"], "ready"))  # (the failed one)
            w._close_followup_owner = None
            self.run_until_idle()
        self.assertEqual(sheet.writes, [{"internal_balance": "50180.00", "daily_pnl": "180.00"}])

    def slow_reads(self, value, auto_ms, other_ms):
        """As the real one: the read takes a while (the close's own longer)."""
        w = self.w

        def read(origin="main"):
            self.order.append("balance:" + origin)
            w._balance_read_origin = origin
            w._balance_read_running = True
            QTimer.singleShot(auto_ms if origin == "auto" else other_ms, lambda: w._apply_internal_balance_read(
                dict(platform="cTrader", value=value)))
        return patch.object(w, "read_internal_balance", side_effect=read)

    def test_the_update_after_a_close_is_still_reading_when_the_opening_is_done(self):
        """LAB finds the position closed as soon as the platform is open: the
        「~」 in the box is LAB's own, not a draft of his."""
        for began in ("before", "after"):
            with self.subTest(close=began):
                sheet = Sheet(pnl="-120.50")
                w = self.not_open_yet(sheet, start="50000")
                del self.order[:]
                name = w.profiles.active_name
                payload = {"results": [{"profile": name, "value": "50700", "kind": "active",
                                        "read_at": time.monotonic()}], "unread": []}
                with patch.object(w, "_after_close_notice"), self.slow_reads("50700", 600, 30):
                    for step in ((w._after_close_update, lambda: w._platform_balances_done(payload)) if began == "before"
                                 else (lambda: w._platform_balances_done(payload), w._after_close_update)):
                        step()
                    self.assertEqual(w.parameter_inputs["internal_balance"].text(), "~")
                    self.settle()
                self.assertEqual(self.order, ["balance:auto", "balance:sync"])     # one after the other
                self.assertEqual(sheet.cash, {"internal_balance": "50700.00", "daily_pnl": "700.00"})
                self.assertEqual(w.parameter_inputs["internal_balance"].text(), "")
                self.assertIn("50,700.00（已更新並讀回確認）", self.launch[0])
                w._close_followup_owner = None

    def test_a_read_by_hand_still_running_when_the_opening_is_done(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        name = w.profiles.active_name
        with self.slow_reads("50300", 300, 300):
            w.balance_button_clicked("main")
            w._platform_balances_done({"results": [{"profile": name, "value": "50300", "kind": "active",
                                                    "read_at": time.monotonic()}], "unread": []})
            self.settle()
        self.assertEqual(sheet.writes, [{"internal_balance": "50300.00", "daily_pnl": "300.00"}])
        self.assertEqual((w._balance_button_state, w._day_start_button_state), ("idle", "idle"))
        self.assertIn("已更新並讀回確認", self.launch[0])

    # ---- the question left open / a slow login: the check is never dropped
    def test_opening_for_minutes_reads_all_again_afterwards(self):
        """只缺場外：詢問放了很久才回答，場內餘額還是要同步。"""
        def launching(on):
            self.w._launching_platforms = on

        def question(on):
            self.w._startup_open_box = object() if on else None
            blocked.start() if on else blocked.stop()
        for block in (launching, question):
            with self.subTest(block=block.__name__):
                sheet = Sheet()
                w = self.not_open_yet(sheet, start="50000")
                manager = self.manager
                blocked = patch.object(manager, "_modal_blocks", return_value=True)
                block(True)
                reads = w._sheet_generation
                manager.request("main")
                for _ in range(3):
                    manager.started -= 181
                    manager.advance()
                    self.assertEqual(manager.phase, "queued")
                self.assertEqual(sheet.writes, [])
                with self.balance("49500"):
                    block(False)
                    self.settle()
                self.assertGreater(w._sheet_generation, reads)       # the sheet too
                self.assertEqual(sheet.writes, [{"internal_balance": "49500.00", "daily_pnl": "-500.00"}])

    def test_another_dialog_for_minutes_ends_it_as_before(self):
        w = self.not_open_yet(Sheet(), start="50000")
        with patch.object(self.manager, "_modal_blocks", return_value=True):
            self.manager.request("main")
            self.manager.started -= 181
            self.manager.advance()
        self.assertFalse(self.manager.busy)
        self.assertIn("重新同步尚未完成", w._balance_read_message)

    def test_read_before_the_check_began_or_long_ago_is_read_again(self):
        for read_at in (-1, 1):
            with self.subTest(read_at=read_at):
                sheet = Sheet(pnl="0")
                w = self.not_open_yet(sheet, start="50000")
                self.manager.begin_sheet(w._trade_settings_context())
                self.manager.balance_context, self.manager.phase = w._balance_context(), "ready"
                began = self.manager.started
                if read_at > 0:
                    self.manager.started -= 40           # read during the check, 39 s ago
                    began -= 39
                self.manager.use_platform_sample("50180", began - (0.5 if read_at < 0 else 0))
                self.assertIsNone(self.manager.sample)
                with self.balance("49900"):
                    self.run_until_idle()
                self.assertEqual(sheet.writes, [{"internal_balance": "49900.00", "daily_pnl": "-100.00"}])

    def test_question_left_open_until_the_check_gave_up(self):
        sheet = Sheet()
        w = self.prepare(sheet)
        w.store.data["ui"].pop("day_start_balance", None)
        w.store.data["ui"].pop("pnl_changed_day", None)
        self.manager = w._sheet_balance_sync()
        self.launch = []
        w._launching_platforms = True
        w.read_sheet()
        end = time.monotonic() + 5
        while self.manager.phase != "ready" and time.monotonic() < end:
            QApplication.processEvents()
        w._launching_platforms = False

        def leave_open():
            self.manager.started -= 181
            self.manager.advance()
            self.assertFalse(self.manager.busy)
        with patch.object(w, "_show_platform_launch_note", side_effect=self.launch.append):
            self.opened("50250", "last", during=leave_open)
        self.assertEqual(sheet.writes, [{"internal_balance": "50250.00", "daily_pnl": "250.00"}])
        self.assertIn("已更新並讀回確認", self.launch[0])

    def test_the_sheet_was_not_read_either(self):
        for start, pnl in (("50000", "180.00"), (None, "180.00")):
            with self.subTest(start=start):
                sheet = Sheet(pnl="0")
                w = self.not_open_yet(sheet, start=start)
                w.instruction = None
                w._display_trade_values = None
                with patch.object(self.manager, "PREFETCH", False), \
                     patch.object(w, "_ask_overnight_day_start", return_value=D("50000")) as asked:
                    self.opened("50180")
                self.assertEqual(asked.call_count, 0 if start else 1)      # asked with the sheet's own balance
                self.assertIsNotNone(w.instruction)      # read first, then compared
                self.assertEqual(sheet.writes, [{"internal_balance": "50180.00", "daily_pnl": pnl}])
                self.assertIn("已更新並讀回確認", self.launch[0])

    def test_his_own_draft_is_not_replaced_and_it_does_not_say_ready(self):
        for key, text in (("daily_pnl", "-30"), ("internal_balance", "50123")):
            for later in (False, True):
                with self.subTest(key=key, later=later):
                    sheet = Sheet()
                    w = self.not_open_yet(sheet, start="50000")
                    entry = w.parameter_inputs[key]
                    if not later:
                        entry.setText(text)
                    else:                                # typed while it waits for its turn
                        real = self.manager.platform_opened
                        started = patch.object(self.manager, "platform_opened", side_effect=lambda *a: (
                            real(*a), entry.setText(text)))
                        started.start()
                    self.opened("50000")
                    if later:
                        started.stop()
                    self.assertEqual(sheet.writes, [])
                    self.assertEqual(entry.text(), text)
                    self.assertIn("尚待確認", self.launch[0])
                    self.assertNotIn("可以開始使用", self.launch[0])
                    self.clear_check()

    def test_a_write_just_over_waits_for_what_it_read_back(self):
        sheet = Sheet()
        self.not_open_yet(sheet, start="50000")
        m = self.manager
        m.phase, m.write_over, m.context = "write", False, self.w._trade_settings_context()
        with patch.object(m, "finish") as finish:
            m.advance()
            finish.assert_not_called()
            m.advance()                                  # nothing came: said so
        self.assertIn("尚未讀回確認", finish.call_args.args[0])
        m.finish()

    def test_not_written_is_never_called_ready(self):
        sheet = Sheet()                                  # balance the same, yesterday's 每日盈虧
        w = self.not_open_yet(sheet, start="50000")
        self.opened("50000", now=NOT_OPEN)               # the second look fails
        self.assertEqual(sheet.writes, [])
        self.assertIn("尚待確認", self.launch[0])
        self.assertIn("請按場內餘額旁的讀取鍵", self.launch[0])
        self.read_by_hand("50000")
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertEqual((w._balance_button_state, w._day_start_button_state), ("idle", "idle"))

    # ---- opened by hand (or LAB could not read it): the key beside 場內餘額
    def test_the_read_after_a_failed_check_finishes_it(self):
        for origin in ("main", "side", "phone"):
            with self.subTest(origin=origin):
                sheet = Sheet()
                w = self.not_open_yet(sheet)
                self.read_by_hand("50000", origin)
                self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
                self.assertConfirmed()
                self.assertEqual({where for where, _text in self.notes}, {origin})
                # The check is done: a later read is as it always was.
                self.read_by_hand("50400", origin)
                self.assertEqual(len(sheet.writes), 1)
                self.assertWaitsForCheck()
                self.clear_check()

    def test_after_lab_finished_it_a_read_by_hand_waits_for_the_check(self):
        sheet = Sheet()
        self.not_open_yet(sheet)
        self.opened("50000")
        self.assertEqual(len(sheet.writes), 1)
        self.read_by_hand("50400")
        self.assertEqual(len(sheet.writes), 1)
        self.assertWaitsForCheck()

    def test_values_typed_by_hand_meanwhile_are_never_replaced_without_the_check(self):
        """平台沒開、讀不到 → 自己輸入盈虧 → 之後才開平台、按旗子。"""
        for origin in ("main", "side", "phone"):
            with self.subTest(origin=origin):
                sheet = Sheet()
                w = self.not_open_yet(sheet, start="50000")
                w.parameter_inputs["daily_pnl"].setText("-400")
                w.update_all_trade_parameters()
                self.settle()
                self.assertEqual(sheet.writes, [{"daily_pnl": "-400"}])
                self.assertTrue(w._manual_cash_today())
                self.opened(None)                        # LAB could not read it either
                self.read_by_hand("50000", origin)
                self.assertEqual(len(sheet.writes), 1)
                self.assertWaitsForCheck()
                self.clear_check()

    def test_the_notice_says_his_own_values_were_left_alone(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        w.parameter_inputs["daily_pnl"].setText("-400")
        w.update_all_trade_parameters()
        self.settle()
        self.opened("50300")
        self.assertEqual(sheet.writes, [{"daily_pnl": "-400"}])
        self.assertIn("是你自己輸入的，沒有自動更改", self.launch[0])
        self.assertNotIn("請按場內餘額旁的讀取鍵", self.launch[0])

    def test_the_next_day_a_read_by_hand_waits_for_the_check(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        self.assertIsNotNone(self.manager.unfinished)
        with patch.object(type(w), "_trading_day_now", return_value="2099-01-01"):
            self.assertFalse(self.manager.take_late())

    def test_a_test_profile_is_never_written_by_itself(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        with patch("trading_helper.gui.is_test_profile", return_value=True):
            self.opened(None)
            self.assertIsNone(self.manager.unfinished)
            self.read_by_hand("50300")
        self.assertEqual(sheet.writes, [])
        self.assertWaitsForCheck()
        w._set_balance_button_state("idle")

    def test_opened_but_not_readable_then_read_by_hand(self):
        sheet = Sheet()
        self.not_open_yet(sheet)
        self.opened(None)
        self.assertIn("請自己按讀取", self.launch[0])
        self.read_by_hand(None)                          # still not: said why, still waiting
        self.assertEqual(sheet.writes, [])
        self.read_by_hand("50000")
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertConfirmed()

    def test_a_same_read_ends_it(self):
        sheet = Sheet(pnl="0")
        w = self.not_open_yet(sheet, start="50000")
        self.read_by_hand("50000")
        self.assertEqual(sheet.writes, [])
        self.read_by_hand("50400")
        self.assertEqual(sheet.writes, [])
        self.assertWaitsForCheck()

    def test_another_profile_or_a_new_reading_does_not_inherit_it(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        self.assertIsNotNone(self.manager.unfinished)
        w._sheet_generation += 1                         # what every switch / 重新讀取 does
        self.read_by_hand("50300")
        self.assertEqual(sheet.writes, [])
        self.assertWaitsForCheck()

    def test_entry_that_waits_for_the_balance_goes_its_own_way(self):
        sheet = Sheet()
        w = self.not_open_yet(sheet, start="50000")
        w._balance_reentry_pending = {"context": None}
        with patch.object(w, "_continue_balance_reentry") as on:
            w._pnl_from_start_pending = True
            w._balance_read_origin = "main"
            w._apply_internal_balance_read(dict(platform="cTrader", value="50300"))
        w._balance_reentry_pending = None
        on.assert_called_once()
        self.assertEqual(sheet.writes, [])


if __name__ == "__main__":
    unittest.main()
