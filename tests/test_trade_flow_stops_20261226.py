"""What a trader ran into around stops and repeat entries (third round of
simulated use, 2026-12-26). Offline only: made-up values, nothing real."""
from __future__ import annotations

import secrets
import time
import unittest
from decimal import Decimal
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QLabel, QPushButton, QVBoxLayout

import test_mobile_remote
import test_wrong_use_20261225 as wrong
from test_fill_workflow_guards import sample
from trading_helper import auto_entry, gui
from trading_helper.windows import EmergencyStopped


class _Adapter(unittest.TestCase):
    # Not imported by name: pytest would collect (and rerun) that whole class.
    _adapter = test_mobile_remote.MobileDesktopAdapterTests
    setUpClass = _adapter.__dict__["setUpClass"]
    setUp = _adapter.setUp
    tearDown = _adapter.tearDown
    command = _adapter.command

    def box(self, label="關閉", closes=True):
        """A window LAB left open (as its 「沒有進場」 receipt), with one key."""
        box = QDialog(self.w)
        box.setWindowTitle("沒有進場")
        box.setProperty("phoneDialog", True)
        layout = QVBoxLayout(box)
        layout.addWidget(QLabel("這次沒有送出任何訂單。"))
        key = QPushButton(label)
        layout.addWidget(key)
        self.pressed = []
        key.clicked.connect(lambda: self.pressed.append(label))
        if closes:
            key.clicked.connect(box.accept)
        box.show()
        self.w._auto_entry_receipt = box
        self.addCleanup(lambda: setattr(self.w, "_auto_entry_receipt", None))
        self.addCleanup(box.deleteLater)
        self.qtapp.processEvents()
        return box

    def operation(self, action="fill_both", **item):
        """An operation this phone started and LAB is in the middle of (the
        command itself is never run: nothing is filled or sent here)."""
        never_run = patch.object(self.controller, "_dispatch")
        never_run.start()
        self.addCleanup(never_run.stop)
        self.command("refresh_news")
        self.controller.active["action"] = action
        self.controller.active.update(item)

    def press(self, label="關閉", tick=True):
        """The phone presses a key of the window it is shown."""
        if tick:
            self.controller.tick()
        state = self.controller.snapshot()["dialog"]
        key = next((b for b in state["buttons"] if b["text"] == label), None)
        if key is None:
            return state
        request = dict(id=secrets.token_hex(12), action="dialog",
                       args={"dialog": state["id"], "button": key["id"]},
                       revision=self.controller.server.revision, lease=self.controller.server.lease)
        self.controller._command(self.device, request)
        return state

    def latest(self):
        latest = self.controller.store.latest(self.device)
        return latest["action"], latest["status"], latest["result"]["message"], latest["result"]["popup_required"]


class PhoneStoppedBeforeTheOrderTests(_Adapter):
    """Stopped from the phone just before the first order: nothing was sent
    (right) and 「沒有進場」 was open on both. The phone pressed 「關閉」 and
    was left at 「正在處理確認…」 with no key; every command was answered
    「電腦正在操作或等待確認」 until somebody closed the box on the computer,
    and an entry made on the computer afterwards was reported to the phone as
    「已停止後續操作」."""

    def test_the_stopped_operation_ends_though_the_box_is_still_open(self):
        c = self.controller
        self.operation(stop_requested=True, report=dict(title="沒有進場", success=False,
                                                         message="這次沒有送出任何訂單。\n原因：已按下停止。"))
        box = self.box()
        c.last_work = time.monotonic() - 5
        with patch.object(c, "_working", return_value=False), patch.object(self.w, "_push_trade_message") as push:
            c.tick()
        self.assertIsNone(c.active)
        self.assertEqual(self.latest()[1:], ("needs_review", "已停止，沒有送單。", False))
        push.assert_not_called()
        self.assertTrue(box.isVisible())                       # left for whoever closes it

        # ... and the phone can close it, and start again
        self.press()
        self.assertEqual(self.replies[-1]["type"], "ack")
        self.qtapp.processEvents()
        self.assertEqual(self.pressed, ["關閉"])
        self.assertFalse(box.isVisible())
        with patch.object(c, "_working", return_value=False):
            c.last_busy = time.monotonic() - 5
            c.tick()
        self.assertIsNone(c.active)
        self.assertEqual(self.latest()[:2], ("dialog", "completed"))      # a box closed, nothing else

    def test_not_while_lab_is_still_working(self):
        c = self.controller
        self.operation(stop_requested=True)
        self.box()
        c.last_work = time.monotonic() - 5
        with patch.object(c, "_working", return_value=True):
            c.tick()
        self.assertIsNotNone(c.active)
        c.active = None

    def test_an_operation_that_was_not_stopped_still_waits_for_its_box(self):
        c = self.controller
        self.operation()
        self.box()
        c.last_work = time.monotonic() - 5
        with patch.object(c, "_working", return_value=False), patch.object(c, "_result_known", return_value=False):
            c.tick()
        self.assertIsNotNone(c.active)
        c.active = None

    def test_a_press_that_was_dropped_leaves_the_box_answerable(self):
        """Pressed in the moment before the stopped operation ended: the press
        is not made (as before), but the key comes back."""
        c = self.controller
        self.operation()
        box = self.box()
        state = c.snapshot()["dialog"]
        c.active["stop_requested"] = True
        self.press(tick=False)
        self.assertEqual(self.replies[-1]["type"], "ack")
        self.assertEqual(c.snapshot()["dialog"]["text"], "正在處理確認…")   # until the press is looked at
        self.qtapp.processEvents()
        self.assertEqual(self.pressed, [])                     # a stopped operation presses nothing
        self.assertTrue(box.isVisible())
        after = c.snapshot()["dialog"]
        self.assertEqual([b["text"] for b in after["buttons"]], ["關閉"])
        self.assertNotEqual(after["id"], "")
        self.assertEqual(after["title"], state["title"])
        c.active = None

    def test_a_key_that_did_not_close_the_box_can_be_pressed_again(self):
        """「請輸入有效數字」 closed on the computer: the phone's box was back,
        with 「正在處理確認…」 and no key."""
        c = self.controller
        self.operation()
        box = self.box("套用", closes=False)
        with patch.object(c, "_working", return_value=False):
            self.press("套用", tick=False)
            self.qtapp.processEvents()
            self.assertEqual(self.pressed, ["套用"])
            self.assertTrue(box.isVisible())
            self.assertEqual([b["text"] for b in c.snapshot()["dialog"]["buttons"]], ["套用"])
            self.press("套用", tick=False)
            self.qtapp.processEvents()
        self.assertEqual(self.pressed, ["套用", "套用"])
        c.active = None

    def test_a_double_tap_is_still_one_press(self):
        c = self.controller
        self.operation()
        self.box("套用", closes=False)
        with patch.object(c, "_working", return_value=False):
            state = self.press("套用", tick=False)
            key = state["buttons"][0]["id"]
            c._command(self.device, dict(id=secrets.token_hex(12), action="dialog",
                                         args={"dialog": state["id"], "button": key},
                                         revision=c.server.revision, lease=c.server.lease))
            self.assertEqual(self.replies[-1]["type"], "rejected")
            self.qtapp.processEvents()
        self.assertEqual(self.pressed, ["套用"])
        c.active = None

    def test_while_lab_works_on_the_answer_the_box_stays_taken(self):
        c = self.controller
        self.operation()
        self.box("套用", closes=False)
        with patch.object(c, "_working", return_value=True), patch.object(c, "_busy", return_value=False):
            self.press("套用", tick=False)
            self.qtapp.processEvents()
            self.assertEqual(self.pressed, ["套用"])
            self.assertEqual(c.snapshot()["dialog"]["text"], "正在處理確認…")
        c.active = None


class PhoneStopWordsTests(_Adapter):
    def finish(self, action="fill_both", **item):
        self.operation(action, **item)
        with patch.object(self.w, "_push_trade_message") as push:
            self.controller._finish()
        push.assert_not_called()
        return self.latest()[1:]

    def test_stopped_with_nothing_pressed_says_so_also_under_labs_own_receipt(self):
        receipt = dict(title="沒有進場", success=False, message="這次沒有送出任何訂單。\n原因：已按下停止。")
        self.assertEqual(self.finish(stop_requested=True, report=receipt),
                         ("needs_review", "已停止，沒有送單。", False))
        self.assertEqual(self.finish(stop_requested=True), ("needs_review", "已停止，沒有送單。", False))
        self.assertEqual(self.finish("close_both", stop_requested=True), ("needs_review", "已停止，沒有平倉。", False))

    def test_once_an_order_key_was_pressed_it_is_told_to_check(self):
        for report in (None, dict(title="進場結果待確認", success=False, message="請核對兩邊")):
            with self.subTest(report=report):
                status, message, popup = self.finish(stop_requested=True, order_pressed=True, report=report)
                self.assertEqual(status, "needs_review")
                self.assertIn("請核對目前已完成的結果", message)
                self.assertTrue(popup)


class RepeatEntryCase(wrong.WindowCase):
    def setUp(self):
        super().setUp()
        self.use(sample())
        box = self.w.auto_entry_on_fill_both
        box.blockSignals(True)
        box.setChecked(True)
        box.blockSignals(False)
        w = self.w
        request = dict(profile_name=w.profiles.active_name,
                       sheet_url=str(w.store.data["sheet"].get("spreadsheet_url", "")).strip(),
                       item=w.instruction, internal_platform=w.internal_platform.currentText(),
                       external_platform=w.external_platform.currentText(),
                       sync_sl_tp=True, draw_tv=False, draw_internal=False, fast_pair=True)
        self.data = dict(key="k", request=request, retryable=True, manual_review_possible=True,
                         entry=dict(status="filled", time="2026-12-26 00:10:00", details="x"))
        self.approved = ("k", "filled", "2026-12-26 00:10:00", "x")

    def ask(self, press=None):
        """The real 「發現上次進場紀錄」 window: its first line, the rest, its keys."""
        seen, failed = {}, []

        def look():
            box = QApplication.activeModalWidget()
            try:
                keys = [b for b in box.findChildren(QPushButton) if b.text().strip()]
                words = [label.text() for label in box.findChildren(QLabel)
                         if label.text().strip() and label.objectName() not in ("dialogTitle", "messageIcon")]
                seen.update(text=words[0], more="\n".join(words[1:]), keys=[b.text() for b in keys])
                key = next((b for b in keys if b.text() == press), None)
                if key is not None:
                    key.click()
            except BaseException as exc:
                failed.append(exc)
            finally:
                if box is not None and box.isVisible():
                    box.reject()
        QTimer.singleShot(0, look)
        w = self.w
        with patch.object(w, "_begin_balance_reentry", return_value=True) as begin, patch.object(w, "showNormal"), \
                patch.object(w, "raise_"), patch.object(w, "activateWindow"), patch.object(w, "_dock_top"), \
                patch.object(w, "_start") as start:
            w._show_duplicate_entry_decision(self.data)
        if failed:
            raise failed[0]
        start.assert_not_called()
        return seen, begin

    def answer(self, press, *, stop_after=False):
        """The real question, answered with one of its keys (stop_after: a
        stop is taken right behind the key, before LAB goes on); what LAB did
        until it stands still."""
        w, failed = self.w, []

        def look():
            box = QApplication.activeModalWidget()
            try:
                next(b for b in box.findChildren(QPushButton) if b.text() == press).click()
                if stop_after:
                    w.emergency.stop()
            except BaseException as exc:
                failed.append(exc)
            finally:
                if box is not None and box.isVisible():
                    box.reject()
        QTimer.singleShot(0, look)
        with patch.object(w, "read_internal_balance") as read, patch.object(w, "_start") as start, \
                patch.object(gui.QMessageBox, "information") as told, patch.object(gui.QMessageBox, "warning") as warned, \
                patch.object(w, "_write_trade_parameter_values") as write, \
                patch.object(w, "_flash_with_phone") as flash, patch.object(w, "showNormal"), \
                patch.object(w, "raise_"), patch.object(w, "activateWindow"), patch.object(w, "_dock_top"):
            w._show_duplicate_entry_decision(self.data)
            for _ in range(20):
                self.qtapp.processEvents()
        if failed:
            raise failed[0]
        return dict(read=read, start=start, told=told, warned=warned, write=write, flash=flash)

    def go_on(self):
        """「繼續」 was pressed: what LAB did, until it stands still."""
        w = self.w
        with patch.object(w, "read_internal_balance") as read, patch.object(w, "_start") as start, \
                patch.object(gui.QMessageBox, "information") as told, patch.object(gui.QMessageBox, "warning") as warned, \
                patch.object(w, "_write_trade_parameter_values") as write, \
                patch.object(w, "_flash_with_phone") as flash:
            began = w._begin_balance_reentry(self.data, self.approved)
            for _ in range(20):
                self.qtapp.processEvents()
        return dict(began=began, read=read, start=start, told=told, warned=warned, write=write, flash=flash)


class ManualBalanceRepeatEntryTests(RepeatEntryCase):
    """Today's 場內餘額 was typed by hand. 「重新讀取後繼續進場」 answered
    「沒有自動重讀餘額…請先自己更新餘額」 and stopped; updating changed
    nothing, so the same question and the same answer came back for ever."""

    def test_the_question_says_what_it_will_do(self):
        with patch.object(self.w, "_manual_cash_today", return_value=True):
            seen, begin = self.ask("用目前數值繼續進場")
        self.assertEqual(seen["keys"], ["取消進場", "用目前數值繼續進場"])
        self.assertIn("今天的場內餘額是你自己輸入的，所以不會重新讀取。", seen["more"])
        self.assertNotIn("重新讀取場內餘額", seen["more"])
        begin.assert_called_once()

    def test_the_usual_question_is_as_before(self):
        with patch.object(self.w, "_manual_cash_today", return_value=False):
            seen, begin = self.ask("重新讀取後繼續進場")
        self.assertEqual(seen["keys"], ["取消進場", "重新讀取後繼續進場"])
        self.assertEqual(seen["text"], "這個方案已有上次進場紀錄。")
        self.assertIn("要先重新讀取場內餘額、計算今日盈虧，再繼續進場嗎？", seen["more"])
        begin.assert_called_once()

    def test_closing_the_question_goes_nowhere(self):
        for manual in (True, False):
            with self.subTest(manual=manual), patch.object(self.w, "_manual_cash_today", return_value=manual):
                _seen, begin = self.ask(None)
                begin.assert_not_called()

    def test_it_goes_on_with_the_numbers_on_the_screen_and_reads_nothing(self):
        with patch.object(self.w, "_manual_cash_today", return_value=True):
            done = self.go_on()
        self.assertTrue(done["began"])
        done["read"].assert_not_called()
        done["told"].assert_not_called()
        done["warned"].assert_not_called()
        done["write"].assert_not_called()                       # nothing typed: nothing to write
        done["start"].assert_called_once()
        self.assertEqual(done["start"].call_args.args[0], "重新確認進場")
        self.assertIsNone(self.w._balance_reentry_pending)

    def test_the_entry_it_starts_is_the_checked_one(self):
        """It is the same guarded entry: the earlier record is compared again
        (approved_refresh), never a blind send."""
        w = self.w
        with patch.object(w, "_manual_cash_today", return_value=True):
            done = self.go_on()
        task = done["start"].call_args.args[1]
        with patch.object(w, "_fill_both_task") as fill:
            task()
        self.assertEqual(fill.call_args.kwargs["refreshed_confirmation"], self.approved)
        self.assertTrue(fill.call_args.args[2])                 # auto entry requested

    def test_with_the_usual_balance_it_reads_first_as_before(self):
        with patch.object(self.w, "_manual_cash_today", return_value=False):
            done = self.go_on()
        done["read"].assert_called_once()
        done["start"].assert_not_called()                       # goes on when the read is back
        self.w._balance_reentry_pending = None

    def test_not_while_something_else_is_being_read_or_written(self):
        w = self.w
        w._balance_read_running = True
        self.addCleanup(lambda: setattr(w, "_balance_read_running", False))
        with patch.object(w, "_manual_cash_today", return_value=True):
            done = self.go_on()
        done["told"].assert_called_once()
        self.assertEqual(done["told"].call_args.args[1], "正在讀取或更新")
        done["start"].assert_not_called()

    def test_auto_entry_switched_off_meanwhile_enters_nothing(self):
        box = self.w.auto_entry_on_fill_both
        box.blockSignals(True)
        box.setChecked(False)
        box.blockSignals(False)
        with patch.object(self.w, "_manual_cash_today", return_value=True):
            done = self.go_on()
        self.assertIsNone(done["began"])
        done["start"].assert_not_called()

    def test_something_changed_before_it_went_on_is_said_and_enters_nothing(self):
        w = self.w
        with patch.object(w, "_manual_cash_today", return_value=True), \
                patch.object(w, "_balance_reentry_context", side_effect=[("a",), ("b",), ("b",), ("b",)]):
            done = self.go_on()
        done["start"].assert_not_called()
        done["flash"].assert_called_once()
        self.assertIn("這次沒有繼續進場", done["flash"].call_args.args[0])


class StaleStopTests(RepeatEntryCase):
    """Esc (or a right click) heard while the question was open, with nothing
    running: 「繼續」 read the balance and then did not enter, with one line
    at the bottom of the window. The older stop is dropped when the key is
    pressed - not later: dropped after the window had closed, it also wiped a
    停止 pressed right behind 「繼續」, and the entry went on to the order key
    (found by the independent review, 2026-12-26)."""

    KEYS = ((True, "用目前數值繼續進場"), (False, "重新讀取後繼續進場"))

    def test_a_stop_from_before_the_answer_does_not_cancel_the_answer(self):
        w = self.w
        for typed, key in self.KEYS:
            with self.subTest(typed_today=typed):
                w.emergency.stop()
                self.addCleanup(w.emergency.reset)
                with patch.object(w, "_manual_cash_today", return_value=typed):
                    done = self.answer(key)
                self.assertFalse(w.emergency.event.is_set())
                (done["start"] if typed else done["read"]).assert_called_once()
                done["flash"].assert_not_called()
                w._cancel_balance_reentry()
                w._fill_waiting_for_sheet = None

    def test_a_stop_right_behind_the_answer_still_stops_it(self):
        w = self.w
        for typed, key in self.KEYS:
            with self.subTest(typed_today=typed):
                self.addCleanup(w.emergency.reset)
                with patch.object(w, "_manual_cash_today", return_value=typed):
                    done = self.answer(key, stop_after=True)
                self.assertTrue(w.emergency.event.is_set())                  # the stop was not wiped
                for nothing in ("start", "read", "write", "told", "warned"):
                    done[nothing].assert_not_called()
                self.assertIsNone(w._balance_reentry_pending)
                self.assertIsNone(w._fill_waiting_for_sheet)
                self.assertEqual(done["flash"].call_args.args[0], "已按停止，這次沒有繼續進場。")
                w.emergency.reset()

    def test_an_older_stop_and_a_new_one_behind_the_answer_stops_it_too(self):
        w = self.w
        w.emergency.stop()
        self.addCleanup(w.emergency.reset)
        with patch.object(w, "_manual_cash_today", return_value=True):
            done = self.answer("用目前數值繼續進場", stop_after=True)
        self.assertTrue(w.emergency.event.is_set())
        done["start"].assert_not_called()

    def test_cancel_leaves_an_older_stop_alone(self):
        w = self.w
        w.emergency.stop()
        self.addCleanup(w.emergency.reset)
        with patch.object(w, "_manual_cash_today", return_value=False):
            done = self.answer("取消進場")
        self.assertTrue(w.emergency.event.is_set())
        for nothing in ("start", "read", "write"):
            done[nothing].assert_not_called()

    def test_a_stop_while_something_runs_is_left_alone(self):
        w = self.w
        w.emergency.stop()
        w._active_tasks = 1
        self.addCleanup(w.emergency.reset)
        self.addCleanup(lambda: setattr(w, "_active_tasks", 0))
        with patch.object(w, "_manual_cash_today", return_value=True):
            done = self.answer("用目前數值繼續進場")
        self.assertTrue(w.emergency.event.is_set())
        done["start"].assert_not_called()
        self.assertEqual(done["flash"].call_args.args[0], "已按停止，這次沒有繼續進場。")

    def test_a_stop_during_the_sheet_update_is_said_too(self):
        w = self.w
        pending = dict(data=self.data, approved=self.approved, side=False,
                       context=w._balance_reentry_context(), input_texts={})
        for step in ("the fill resumes", "the entry resumes"):
            with self.subTest(step=step):
                w.emergency.event.set()
                self.addCleanup(w.emergency.reset)
                with patch.object(w, "_flash_with_phone") as flash, patch.object(w, "_start") as start:
                    if step == "the fill resumes":
                        w._fill_waiting_for_sheet = dict(sheet_ready=True, balance_reentry=pending)
                        w._resume_fill_after_sheet_update()
                    else:
                        w._resume_balance_reentry(pending)
                start.assert_not_called()
                self.assertIsNone(w._fill_waiting_for_sheet)
                self.assertEqual(flash.call_args.args[0], "已按停止，這次沒有繼續進場。")

    def test_an_ordinary_fill_stopped_while_waiting_ends_as_before(self):
        w = self.w
        w._fill_waiting_for_sheet = dict(sheet_ready=True, roles=("internal",), platforms={})
        w.emergency.event.set()
        self.addCleanup(w.emergency.reset)
        with patch.object(w, "_flash_with_phone") as flash, patch.object(w, "_start_fill_worker") as fill:
            w._resume_fill_after_sheet_update()
        fill.assert_not_called()
        flash.assert_not_called()
        self.assertIsNone(w._fill_waiting_for_sheet)

    def test_a_stop_after_the_answer_is_said_where_it_is_seen(self):
        w = self.w
        w._balance_reentry_pending = dict(data=self.data, approved=self.approved, side=False,
                                          context=w._balance_reentry_context(), input_texts={})
        w.emergency.event.set()
        self.addCleanup(w.emergency.reset)
        with patch.object(w, "_flash_with_phone") as flash, patch.object(w, "_start") as start, \
                patch.object(w, "_write_trade_parameter_values") as write:
            w._continue_balance_reentry()
            for _ in range(10):
                self.qtapp.processEvents()
        start.assert_not_called()
        write.assert_not_called()
        self.assertIsNone(w._fill_waiting_for_sheet)
        self.assertEqual(flash.call_args.args[0], "已按停止，這次沒有繼續進場。")


class CheckBoxFormStopTests(RepeatEntryCase):
    """The other form of the question (上次結果不明: a box to tick and
    「核對持倉並繼續」) went straight to the entry, and starting the entry
    wiped a 停止 pressed right behind the key: the order key was reached, on
    the computer and from the phone (found by the independent review of the
    first mend, 2026-12-26)."""

    KEY = "核對持倉並繼續"

    def setUp(self):
        super().setUp()
        self.data["retryable"] = False          # 上次結果不明

    def tick_and_answer(self, *, stop_after=False):
        """The real question: the box is ticked, the key pressed (and a stop
        taken right behind it); what LAB did until it stands still."""
        w, failed = self.w, []

        def look():
            box = QApplication.activeModalWidget()
            try:
                for check in box.findChildren(QCheckBox):
                    check.setChecked(True)
                next(b for b in box.findChildren(QPushButton) if b.text() == self.KEY).click()
                if stop_after:
                    w.emergency.stop()
            except BaseException as exc:
                failed.append(exc)
            finally:
                if box is not None and box.isVisible():
                    box.reject()
        QTimer.singleShot(0, look)
        with patch.object(w, "_start") as start, patch.object(w, "read_internal_balance") as read, \
                patch.object(gui.QMessageBox, "warning") as warned, \
                patch.object(w, "_flash_with_phone") as flash, patch.object(w, "showNormal"), \
                patch.object(w, "raise_"), patch.object(w, "activateWindow"), patch.object(w, "_dock_top"):
            w._show_duplicate_entry_decision(self.data)
            for _ in range(20):
                self.qtapp.processEvents()
        if failed:
            raise failed[0]
        return dict(start=start, read=read, warned=warned, flash=flash)

    def test_ticked_and_answered_it_starts_the_checked_entry_once(self):
        done = self.tick_and_answer()
        done["start"].assert_called_once()
        self.assertEqual(done["start"].call_args.args[0], "重新確認進場")
        self.assertIs(done["start"].call_args.kwargs["stop_counts"], True)   # a stop from here on stands
        done["flash"].assert_not_called()
        done["warned"].assert_not_called()

    def test_a_stop_right_behind_the_key_stops_it(self):
        w = self.w
        self.addCleanup(w.emergency.reset)
        done = self.tick_and_answer(stop_after=True)
        done["start"].assert_not_called()                # nothing is started: no order key
        done["read"].assert_not_called()
        self.assertTrue(w.emergency.event.is_set())      # and the stop was not wiped
        self.assertEqual(done["flash"].call_args.args[0], "已按停止，這次沒有繼續進場。")

    def test_a_stop_from_before_the_answer_does_not_cancel_the_answer(self):
        w = self.w
        w.emergency.stop()
        self.addCleanup(w.emergency.reset)
        done = self.tick_and_answer()
        self.assertFalse(w.emergency.event.is_set())
        done["start"].assert_called_once()
        done["flash"].assert_not_called()

    def test_an_older_stop_and_a_new_one_behind_the_key_stops_it_too(self):
        w = self.w
        w.emergency.stop()
        self.addCleanup(w.emergency.reset)
        done = self.tick_and_answer(stop_after=True)
        self.assertTrue(w.emergency.event.is_set())
        done["start"].assert_not_called()

    def test_a_stop_while_something_runs_is_left_alone(self):
        w = self.w
        w.emergency.stop()
        w._active_tasks = 1
        self.addCleanup(w.emergency.reset)
        self.addCleanup(lambda: setattr(w, "_active_tasks", 0))
        done = self.tick_and_answer()
        self.assertTrue(w.emergency.event.is_set())
        done["start"].assert_not_called()


class AStopAfterTheAnswerIsNeverWipedTests(RepeatEntryCase):
    """Starting a task forgives an OLDER stop (「已解除緊急停止，開始執行新的
    操作。」). A task that is the continuation of an answer must not: a stop
    heard right after the continuation's own look was wiped, and both orders
    went out."""

    def started(self, name, *, stop_counts, stopped=True, **more):
        """The real start of a task; whether its work ran."""
        import contextlib
        import trading_helper.mouse_guard as mouse_guard
        w, ran = self.w, []
        if stopped:
            w.emergency.event.set()
        self.addCleanup(w.emergency.reset)
        with patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "operation_busy", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "platforms_on_top", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "flash_toast"), patch.object(w, "_flash_with_phone") as flash:
            w._start(name, lambda: ran.append(name), restore_after=False, stop_counts=stop_counts, **more)
            deadline = time.monotonic() + 5
            while w._active_tasks and time.monotonic() < deadline:
                self.qtapp.processEvents()
                time.sleep(0.01)
            self.qtapp.processEvents()
        return ran, flash

    def test_an_entry_that_continues_an_answer_does_not_start_on_a_stop(self):
        w = self.w
        ran, flash = self.started("重新確認進場", stop_counts=True)
        self.assertEqual(ran, [])
        self.assertTrue(w.emergency.event.is_set())
        self.assertEqual(w._active_tasks, 0)
        self.assertFalse(w._fill_task_lock.locked())
        self.assertEqual(flash.call_args.args[0], "已按停止，這次沒有繼續進場。")

    def test_without_a_stop_it_starts_as_ever(self):
        ran, flash = self.started("重新確認進場", stop_counts=True, stopped=False)
        self.assertEqual(ran, ["重新確認進場"])
        flash.assert_not_called()
        self.assertFalse(self.w._fill_task_lock.locked())

    def test_a_task_pressed_by_hand_forgives_an_older_stop_as_ever(self):
        w = self.w
        ran, flash = self.started("重新確認進場", stop_counts=False)
        self.assertEqual(ran, ["重新確認進場"])
        self.assertFalse(w.emergency.event.is_set())
        self.assertIn("已解除緊急停止，開始執行新的操作。", w.log_text.toPlainText())

    def test_the_sheet_write_of_the_continuation_leaves_the_stop_standing(self):
        w = self.w
        ran, _flash = self.started("寫回場內餘額、每日獲利/虧損", stop_counts=True, hide_during=False)
        self.assertEqual(ran, ["寫回場內餘額、每日獲利/虧損"])       # the true balance is still written
        self.assertTrue(w.emergency.event.is_set())                 # and the step after it sees the stop

    def test_the_write_knows_when_it_is_a_step_of_the_continuation(self):
        w = self.w
        for waiting, counts in ((dict(sheet_ready=False, balance_reentry={}), True),
                                (dict(sheet_ready=False, roles=("internal",), platforms={}), False),
                                (None, False)):
            with self.subTest(waiting=waiting):
                w._fill_waiting_for_sheet = waiting
                self.addCleanup(lambda: setattr(w, "_fill_waiting_for_sheet", None))
                with patch.object(w, "_start") as start:
                    w._write_trade_parameter_values({"internal_balance": "50000.00"}, "場內餘額", busy=False)
                self.assertIs(start.call_args.kwargs["stop_counts"], counts)
        w._fill_waiting_for_sheet = None

    def test_the_entry_resumed_after_the_balance_read_is_started_that_way(self):
        w = self.w
        pending = dict(data=self.data, approved=self.approved, side=False,
                       context=w._balance_reentry_context(), input_texts={})
        with patch.object(w, "_start") as start:
            w._resume_balance_reentry(pending)
        self.assertEqual(start.call_args.args[0], "重新確認進場")
        self.assertIs(start.call_args.kwargs["stop_counts"], True)


class NothingSentLastTimeTests(RepeatEntryCase):
    """Right after 「這次沒有送出任何訂單」 the next press was asked
    「這個方案已有上次進場紀錄」."""

    def test_the_question_says_the_last_try_sent_nothing(self):
        self.data["entry"]["status"] = "pre_submit_aborted"
        with patch.object(self.w, "_manual_cash_today", return_value=False):
            seen, _begin = self.ask(None)
        self.assertEqual(seen["text"], "上次進場在送單前就停了，沒有送出訂單。")
        self.assertEqual(seen["keys"], ["取消進場", "重新讀取後繼續進場"])

    def test_only_a_try_recorded_as_pressing_nothing_is_said_so(self):
        for status in ("filled", "attention_required", "sending_internal", "prepared"):
            with self.subTest(status=status):
                self.data["entry"]["status"] = status
                seen, _begin = self.ask(None)
                self.assertEqual(seen["text"], "這個方案已有上次進場紀錄。")

    def test_the_status_is_written_only_when_no_key_was_pressed(self):
        import inspect
        source = inspect.getsource(auto_entry.AutoEntryWorkflow)
        self.assertEqual(source.count('"pre_submit_aborted"'), 2)      # the list of statuses, and one record
        record = source.index('self.journal.record(key,"pre_submit_aborted"')
        guard = source.rindex('if status=="prepared" or pressed_nothing:', 0, record)
        self.assertLess(record - guard, 600)


class CountdownCloseStoppedTests(wrong.WindowCase):
    """倒數平倉 stopped with Esc on the computer or the side panel said
    nothing (the phone was told 「已停止，沒有平倉。」)."""

    def run_task(self, name, error, task=None):
        import contextlib
        import trading_helper.mouse_guard as mouse_guard
        said = []
        self.w.signals.stopped_note.connect(said.append)
        self.addCleanup(lambda: self.w.signals.stopped_note.disconnect(said.append))

        def fail():
            raise error

        with patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "operation_busy", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "platforms_on_top", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "flash_toast"):
            self.w._start(name, task or fail, restore_after=False)
            deadline = time.monotonic() + 5
            while self.w._active_tasks and time.monotonic() < deadline:
                self.qtapp.processEvents()
                time.sleep(0.01)
            self.qtapp.processEvents()
        return said

    def test_stopped_in_the_countdown_is_said_and_no_side_is_touched(self):
        w = self.w
        plan = [("internal", "示範方案｜場內", "cTrader")]
        with patch.object(w, "_close_countdown", side_effect=EmergencyStopped("緊急停止目前生效中。")), \
                patch.object(w, "_run_close_both_sides") as sides:
            said = self.run_task("兩邊平倉", None, task=lambda: w._run_close_both(plan, countdown=3))
        sides.assert_not_called()
        self.assertEqual(said, ["已停止，沒有平倉。"])

    def test_a_stop_later_in_the_close_is_not_said_as_nothing_closed(self):
        w = self.w
        plan = [("internal", "示範方案｜場內", "cTrader")]
        with patch.object(w, "_close_countdown", return_value=lambda: None), \
                patch.object(w, "_run_close_both_sides", side_effect=EmergencyStopped("緊急停止目前生效中。")):
            said = self.run_task("兩邊平倉", None, task=lambda: w._run_close_both(plan, countdown=3))
        self.assertEqual(said, [])
        self.assertEqual(self.run_task("兩邊平倉", EmergencyStopped("緊急停止目前生效中。")), [])

    def test_the_mark_means_nothing_for_other_operations(self):
        stopped = EmergencyStopped("緊急停止目前生效中。")
        stopped._nothing_closed = True
        self.assertEqual(self.run_task("同步場外止盈止損", stopped), [])


class BalanceReadLineTests(wrong.WindowCase):
    """The line at the bottom stayed at 「讀取場內 cTrader 餘額中……」 after
    the read was over."""

    def read(self, value, sheet):
        w = self.w
        lines = []
        with patch.object(w, "log", side_effect=lines.append), patch.object(w, "_publish_balance_note"), \
                patch.object(w, "_sheet_internal_balance", return_value=Decimal(sheet)), \
                patch.object(w, "_day_start_record", return_value=None), \
                patch.object(w, "_maybe_record_day_start"), patch("trading_helper.balance_audit.sample"), \
                patch.object(w, "_continue_balance_reentry"):
            w._apply_internal_balance_read_now(dict(value=value), "main")
        return lines

    def test_a_read_that_changed_nothing_says_so_at_the_bottom(self):
        self.assertIn(self.w.BALANCE_SAME_NOTE, self.read("50000.00", "50000"))

    def test_a_new_balance_is_one_line_not_two(self):
        lines = self.read("50080.50", "50000")
        self.assertEqual(len([line for line in lines if "50080.5" in line or "50,080.5" in line]), 1)


class SideWordsTests(unittest.TestCase):
    """internal / external are the program's own names: they stood in boxes
    and on the record page."""

    def test_the_two_sides_are_named_as_on_the_screen(self):
        self.assertEqual((auto_entry.side_word("internal"), auto_entry.side_word("external")), ("場內", "場外"))
        self.assertEqual(auto_entry.side_word("其他"), "其他")

    def test_no_message_of_the_entry_carries_the_program_word(self):
        import inspect
        import re
        source = inspect.getsource(auto_entry)
        left = [line.strip() for line in source.splitlines()
                if re.search(r'f"\{(role|other|side|missing_role)\}[ :：]', line)]
        # The two timing lines are read by a person looking for slow steps
        # only, and one of them by a test.
        self.assertEqual([line for line in left if "計時" not in line and "耗時" not in line and "補讀：" not in line], [])


if __name__ == "__main__":
    unittest.main()
