"""Phone, 2026-12-22: a tick on the phone is a tick on the computer (the last
button never opened there), and a result says what happened, once."""
from __future__ import annotations

import time
import unittest
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QPushButton

import test_mobile_remote
from test_fill_workflow_guards import sample
from trading_helper import gui, remote_control
from trading_helper.margin_check import LiveQuote
from trading_helper.remote_mobile import ASSETS

JS = ASSETS["/app.js"][1]


class _Adapter(unittest.TestCase):
    # Not imported by name: pytest would collect (and rerun) that whole class.
    _adapter = test_mobile_remote.MobileDesktopAdapterTests
    setUpClass = _adapter.__dict__["setUpClass"]
    setUp = _adapter.setUp
    tearDown = _adapter.tearDown
    command = _adapter.command


class PhoneTickTests(_Adapter):
    def question(self, steps):
        """The real 「發現上次進場紀錄」 window; steps run while it waits."""
        w, failed = self.w, []
        request = dict(profile_name=w.profiles.active_name,
                       sheet_url=str(w.store.data["sheet"].get("spreadsheet_url", "")).strip(),
                       item=w.instruction, internal_platform=w.internal_platform.currentText(),
                       external_platform=w.external_platform.currentText(),
                       sync_sl_tp=True, draw_tv=False, draw_internal=False, fast_pair=True)
        data = dict(key="k", request=request, retryable=False, manual_review_possible=True,
                    entry=dict(status="attention_required", time="2026-12-22 09:15:35", details="x"))

        def run():
            window = self.controller._current_dialog()
            try:
                steps(window)
            except BaseException as exc:
                failed.append(exc)
            finally:
                if window is not None and window.isVisible():
                    window.reject()
        QTimer.singleShot(0, run)
        with patch.object(w, "_start") as start, patch.object(w, "showNormal"), \
                patch.object(w, "raise_"), patch.object(w, "activateWindow"), patch.object(w, "_dock_top"):
            w._show_duplicate_entry_decision(data)
        if failed:
            raise failed[0]
        return start

    def parts(self):
        state = self.controller.snapshot()["dialog"]
        go = next(b for b in state["buttons"] if b["text"] == "核對持倉並繼續")
        return state, state["checks"][0], go

    def test_phone_tick_ticks_the_computer_and_opens_the_last_button_on_both(self):
        def steps(window):
            box, button = window.findChild(QCheckBox), next(
                b for b in window.findChildren(QPushButton) if b.text() == "核對持倉並繼續")
            state, check, go = self.parts()
            self.assertEqual((check["checked"], go["enabled"]), (False, False))
            for want in (True, False, True):
                self.command("dialog", {"dialog": state["id"], "checks": {check["id"]: want}})
                self.assertEqual(self.replies[-1]["type"], "ack")
                self.assertEqual((box.isChecked(), button.isEnabled()), (want, want))
                # What the phone is sent next: same window, box and button follow.
                after, now, go = self.parts()
                self.assertEqual((after["id"], now["checked"], go["enabled"]), (state["id"], want, want))
                self.assertEqual(self.controller.server.state["dialog"]["checks"][0]["checked"], want)
                self.assertIsNone(self.controller.active)          # a tick is not an operation
            self.command("dialog", {"dialog": state["id"], "button": go["id"], "checks": {check["id"]: True}})
            self.assertEqual(self.replies[-1]["type"], "ack")
            self.qtapp.processEvents()
        start = self.question(steps)
        start.assert_called_once()
        self.assertEqual(start.call_args.args[0], "重新確認進場")

    def test_a_tick_made_on_the_computer_reaches_the_phone(self):
        def steps(window):
            window.findChild(QCheckBox).setChecked(True)
            _state, check, go = self.parts()
            self.assertEqual((check["checked"], go["enabled"]), (True, True))
        self.question(steps).assert_not_called()

    def test_ticking_alone_never_goes_on(self):
        def steps(window):
            state, check, _go = self.parts()
            self.command("dialog", {"dialog": state["id"], "checks": {check["id"]: True}})
            self.qtapp.processEvents()
            self.assertTrue(window.isVisible())
        self.question(steps).assert_not_called()

    def test_wrong_ticks_are_refused_and_change_nothing(self):
        def steps(window):
            state, check, go = self.parts()
            for args in ({"dialog": "old", "checks": {check["id"]: True}},
                         {"dialog": state["id"], "checks": {}},
                         {"dialog": state["id"], "checks": {check["id"]: "true"}},
                         {"dialog": state["id"], "checks": {go["id"]: True}},
                         {"dialog": state["id"], "checks": {"999": True}},
                         {"dialog": state["id"], "checks": {check["id"]: True}, "inputs": {}}):
                with self.subTest(args=args):
                    self.command("dialog", args)
                    self.assertEqual(self.replies[-1]["type"], "rejected")
                    self.assertFalse(window.findChild(QCheckBox).isChecked())
            with patch.object(self.controller, "dialog_owner", "another phone"), \
                    patch.object(self.controller, "active", dict(action="fill_both", errors=[], tasks=[])):
                self.command("dialog", {"dialog": state["id"], "checks": {check["id"]: True}})
                self.assertEqual(self.replies[-1]["type"], "rejected")
            self.assertFalse(window.findChild(QCheckBox).isChecked())
        self.question(steps).assert_not_called()


class PhoneResultTests(_Adapter):
    box = None

    def finish(self, action="fill_both", **item):
        self.command("refresh_news")
        self.controller.dialog = self.box
        self.controller.active["action"] = action
        self.controller.active.update(item)
        box = self.w.auto_entry_on_fill_both
        old = box.isChecked()
        box.blockSignals(True)
        box.setChecked(True)
        try:
            with patch.object(self.w, "_push_trade_message") as push:
                self.controller._finish()
        finally:
            box.setChecked(old)
            box.blockSignals(False)
        latest = self.controller.store.latest(self.device)
        return latest["status"], latest["result"]["message"], latest["result"]["popup_required"], push

    def answered(self, *buttons, press=None):
        """The operation's question (real window, not shown), answered."""
        box = gui.QMessageBox(self.w)
        self.addCleanup(box.deleteLater)
        made = [box.addButton(text, role) for text, role in buttons]
        if press is not None:
            made[press].click()
        self.box = box

    ASK = (("取消進場", gui.QMessageBox.RejectRole), ("重新讀取後繼續進場", gui.QMessageBox.AcceptRole))

    def test_cancelling_the_question_is_a_line_not_a_stopped_operation(self):
        for press in (0, None):          # 取消, or closed with X / Esc
            self.answered(*self.ASK, press=press)
            status, message, popup, push = self.finish(tasks=[dict(status="waiting")], asked=True)
            self.assertEqual((status, message, popup), ("not_started", "本次沒有送單。", False))
            push.assert_not_called()
        self.answered(*self.ASK, press=0)
        self.assertEqual(self.finish("close_both", asked=True)[:3], ("not_started", "本次沒有平倉。", False))
        self.answered(*self.ASK, press=0)
        self.assertEqual(self.finish("update", asked=True)[:3], ("not_started", "本次沒有執行。", False))

    def test_a_notice_read_and_closed_is_a_line(self):
        self.answered(("確定", gui.QMessageBox.AcceptRole), press=0)     # e.g. 保證金超過上限
        _status, message, popup, push = self.finish(asked=True)
        self.assertEqual((message, popup), ("本次沒有送單。", False))
        push.assert_not_called()

    def test_told_to_go_on_but_lab_gave_up_is_reported(self):
        """重新讀取後繼續進場, then the 方案 or a value changed: the person may
        already be watching the chart and think the order is in."""
        self.answered(*self.ASK, press=1)
        status, message, popup, push = self.finish(tasks=[dict(status="waiting")], asked=True)
        self.assertEqual((status, popup), ("not_started", True))
        self.assertIn("沒有送單：LAB 沒有繼續", message)
        push.assert_called_once()
        self.assertEqual(push.call_args.args[0], "沒有進場")

    def test_filled_again_the_first_error_is_not_the_result_of_the_second_try(self):
        """再填入兩邊: the second try sent the orders and the push said so, but
        the phone still showed the first try's error as a failure."""
        c = self.controller
        for report, wanted in ((dict(title="進場結果", message="兩邊成交", success=True), ("completed", "兩邊成交")),
                               (None, ("needs_review", "流程已結束，但尚未取得完整成交確認，請核對兩側。"))):
            with self.subTest(report=report):
                self.command("refresh_news")
                c.active.update(action="fill_both", asked=True, errors=["場內止損讀回不同，已停止"])
                c._task_result(dict(name="填入兩邊", status="failed"))
                c._order_pressed()
                if report:
                    c._report(report)
                c._task_result(dict(name="填入兩邊", status="completed"))
                box = self.w.auto_entry_on_fill_both
                box.blockSignals(True)
                box.setChecked(True)
                with patch.object(self.w, "_push_trade_message"):
                    c._finish()
                box.setChecked(False)
                box.blockSignals(False)
                latest = c.store.latest(self.device)
                self.assertEqual((latest["status"], latest["result"]["message"]), wanted)

    def test_an_error_after_the_order_is_still_the_result(self):
        self.command("refresh_news")
        self.controller._order_pressed()
        self.controller.active["errors"].append("場外沒有成交")
        self.assertEqual(self.finish_now()[0], "failed")

    def finish_now(self):
        self.controller._finish()
        latest = self.controller.store.latest(self.device)
        return latest["status"], latest["result"]["message"]

    def test_not_over_while_lab_waits_to_go_on_by_itself(self):
        """Live price / the sheet's lines / the fresh balance: no task is
        running, but the order may still be sent."""
        for waiting in ("_margin_wait_token", "_balance_reentry_pending"):
            with self.subTest(waiting=waiting):
                self.command("refresh_news")
                self.controller.active.update(action="fill_both", asked=True)
                setattr(self.w, waiting, object())
                try:
                    self.controller.last_busy = time.monotonic() - 5
                    self.controller.tick()
                    self.assertIsNotNone(self.controller.active)
                finally:
                    setattr(self.w, waiting, None)
                self.controller.last_busy = time.monotonic() - 5
                with patch.object(self.w, "_push_trade_message"):
                    self.controller.tick()
                self.assertIsNone(self.controller.active)

    def test_the_whole_way_question_answered_then_waiting_for_the_price(self):
        """Real 填入兩邊 with the real 確認止損 question: the phone must not hear
        「沒有送單」 a moment before the order button is pressed."""
        seen, push = self.whole_way("維持原值並")
        self.assertEqual(seen, [("order", True), ("result", "兩邊成交", True)])

    def test_the_whole_way_question_cancelled_on_the_phone(self):
        seen, push = self.whole_way("取消")
        self.assertEqual(seen, [("result", "本次沒有送單。", False)])
        push.assert_not_called()

    def whole_way(self, answer_with):
        w, c, seen = self.w, self.controller, []

        class Sampler:
            at, error = time.monotonic() + 1.4, ""
            _process = SimpleNamespace(poll=lambda: None)

            @property
            def rows(self):
                return [dict(t=time.time(), bid="4100", ask="4100.2")] if time.monotonic() >= self.at else []

            def stop(self):
                pass
        item = replace(sample(), original_sl_points=Decimal("-8.5"), expected_sl_points=Decimal("-6"))
        w.instruction = item
        w._show_instruction(item)
        w.ruler_sheet_values = {"運算區": {"A31": "目前槓桿(1:N)", "B31": "10", "A32": "保證金上限", "B32": "50%",
                                         "A33": "提醒線", "B33": "40%", "B43": "100"},
                                "主要計算區": {"E8": "0.4", "C6": "50000"}}
        w._margin_quote = LiveQuote(lambda symbol: Sampler())
        box = w.auto_entry_on_fill_both
        box.blockSignals(True)
        box.setChecked(True)
        box.blockSignals(False)

        def order(*_args, **_options):          # nothing real: only the marker before the click
            w.emergency.commit()
            seen.append(("order", c.active is not None and c.active.get("order_pressed")))
            w.signals.auto_entry_result.emit(dict(title="進場結果", message="兩邊成交", success=False))

        def answer():
            state = c.snapshot()["dialog"]
            if state is None or not state["buttons"]:
                QTimer.singleShot(50, answer)
                return
            go = next(b for b in state["buttons"] if b["text"].startswith(answer_with))
            self.command("dialog", {"dialog": state["id"], "button": go["id"], "checks": {}})
        finished = c._finish

        def finish():
            finished()
            result = c.store.latest(self.device)["result"]
            seen.append(("result", result["message"], result["popup_required"]))
        with patch.object(w, "_fill_both_task", side_effect=order), patch.object(c, "_finish", finish), \
                patch.object(w, "_fill_calibration_missing", return_value=[]), \
                patch.object(w, "_push_trade_message") as push, patch.object(w, "_check_special_days"), patch.object(w, "_show_auto_entry_result"), \
                patch.object(w.windows, "broker_window_session"), \
                patch("trading_helper.mouse_guard.PhysicalMouseGuard"):
            QTimer.singleShot(200, answer)
            self.command("fill_both")
            until = time.monotonic() + 15
            while not any(entry[0] == "result" for entry in seen) and time.monotonic() < until:
                QTest.qWait(30)
        return seen, push

    def test_stopped_on_the_computer_before_any_order_says_nothing_was_sent(self):
        status, message, popup, push = self.finish(
            tasks=[dict(status="waiting"), dict(status="stopped")], asked=True)
        self.assertEqual((status, message, popup),
                         ("needs_review", "電腦按了停止（ESC 或右鍵），沒有送單。", True))
        push.assert_called_once_with("沒有進場", "電腦按了停止，沒有送單")

    def test_stopped_on_this_phone_before_any_order_is_a_line(self):
        self.assertEqual(self.finish(stop_requested=True, tasks=[dict(status="stopped")])[:3],
                         ("needs_review", "已停止，沒有送單。", False))

    def test_once_an_order_was_pressed_nobody_is_told_nothing_was_sent(self):
        for extra in (dict(tasks=[dict(status="stopped")]), dict(tasks=[dict(status="failed")]),
                      dict(tasks=[dict(status="stopped")], stop_requested=True)):
            with self.subTest(extra=extra):
                self.command("refresh_news")
                for pressed in self.w.emergency.on_commit:
                    if getattr(pressed, "__self__", None) is self.controller:
                        pressed()
                self.assertTrue(self.controller.active["order_pressed"])
                self.controller.active = None
                _status, message, popup, _push = self.finish(order_pressed=True, **extra)
                self.assertNotIn("沒有送單", message)
                self.assertIn("請核對", message)
                self.assertTrue(popup)

    def test_a_failure_or_a_stopped_sync_still_asks_to_check(self):
        for action, status in (("fill_both", "failed"), ("sync", "stopped")):
            message, popup = self.finish(action, tasks=[dict(status=status)])[1:3]
            self.assertEqual((message, popup), ("操作已停止，請核對目前結果；不會重送。", True))

    def test_filled_again_after_a_question_is_not_called_not_started(self):
        """換算手數: the first run only asks, the second one does the work."""
        self.command("refresh_news")
        self.controller.active.update(action="fill_internal", asked=True,
                                      tasks=[dict(status="waiting"), dict(status="completed")])
        self.controller._finish()
        latest = self.controller.store.latest(self.device)
        self.assertEqual((latest["status"], latest["result"]["message"]), ("completed", "填入已完成。"))

    def test_only_a_fresh_result_may_pop_up(self):
        self.finish(tasks=[dict(status="failed")])
        latest = self.controller.store.latest(self.device)
        self.assertTrue(latest["fresh"])
        self.assertNotIn("at", latest["result"])
        late = time.time() + remote_control.RESULT_FRESH_SECONDS + 1
        with patch.object(remote_control.time, "time", lambda: late):
            self.assertFalse(self.controller.store.latest(self.device)["fresh"])


class PhonePageTests(unittest.TestCase):
    def test_the_page_sends_the_tick_and_remembers_shown_results(self):
        self.assertIn('input.onchange=()=>tickDialog(d.id,check.id,input)', JS)
        self.assertIn('send("dialog",{dialog,checks:{[check]:want}})', JS)
        self.assertIn('operation.fresh!==false', JS)
        self.assertNotIn('sessionStorage.getItem("shownOperation")', JS)


if __name__ == "__main__":
    unittest.main()
