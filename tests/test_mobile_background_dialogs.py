"""Every computer window that waits for an answer reaches the paired phone;
only plain messages can be answered there, never local settings."""
import secrets
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QVBoxLayout

from trading_helper import gui

import test_mobile_remote as fixtures


class MobileBackgroundDialogTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = fixtures.MobileDesktopAdapterTests.setUp
    tearDown = fixtures.MobileDesktopAdapterTests.tearDown
    command = fixtures.MobileDesktopAdapterTests.command

    def answer(self, descriptor, device=None):
        request = dict(id=secrets.token_hex(12), action="dialog", args={
            "dialog": descriptor["id"], "button": descriptor["buttons"][0]["id"], "checks": {}})
        self.controller._command(device or self.device, request)
        return request

    def test_background_balance_notice_is_shown_and_can_be_closed_on_phone(self):
        with patch.object(self.w, "_push_trade_message"):
            self.w._after_close_notice("目前持倉已結束 · 餘額已更新", "可以準備下一單。")
        box = self.w._after_close_notices[-1]
        self.qtapp.processEvents()
        descriptor = self.controller.snapshot()["dialog"]
        self.assertIsNotNone(descriptor)
        self.assertIn("可以準備下一單", descriptor["text"])
        self.answer(descriptor)
        self.qtapp.processEvents()
        self.assertFalse(box.isVisible())

    def test_same_close_shows_identical_notice_only_once(self):
        card = dict(profile="測試", close_id="c1")
        before = len(self.w.__dict__.get("_after_close_notices", []))
        with patch.object(self.w, "_push_trade_message") as push:
            self.w._after_close_notice("目前持倉已結束 · 餘額已更新", "場內餘額 1", result=card)
            self.w._after_close_notice("目前持倉已結束 · 餘額已更新", "場內餘額 1", result=card)
            self.w._after_close_notice("目前持倉已結束 · 餘額已更新", "場內餘額 2", result=card)
        notices = self.w._after_close_notices[before:]
        self.assertEqual(len(notices), 2)
        self.assertEqual(push.call_count, 2)
        for box in notices:
            box.close()

    def test_opening_balance_help_does_not_apply_changed_trading_inputs(self):
        with patch.object(self.w, '_start') as start:
            self.command('balance_help')
            self.w.parameter_inputs['daily_pnl'].setText('77')
            self.qtapp.processEvents()
        self.assertTrue(self.w._shared_setting('balance_intro_seen', False))
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '77')
        start.assert_not_called()

    def test_startup_platform_prompt_can_be_declined_on_phone_without_opening_platforms(self):
        def answer_prompt(box):
            box.open()
            self.qtapp.processEvents()
            descriptor = self.controller.snapshot()["dialog"]
            self.assertEqual(descriptor["title"], "開啟平台")
            self.assertFalse(descriptor["desktop_required"])
            self.assertEqual(len(descriptor["checks"]), 1)
            cancel = next(b for b in descriptor["buttons"] if b["text"] == "先不要")
            self.controller._command(self.device, dict(
                id=secrets.token_hex(12), action="dialog", args={
                    "dialog": descriptor["id"], "button": cancel["id"], "checks": {}}))
            self.qtapp.processEvents()
            self.assertFalse(box.isVisible())
            return 0

        with patch("trading_helper.gui.ThemedMessageBox.exec", answer_prompt), \
             patch.object(self.w, "open_platforms") as every, \
             patch.object(self.w, "_open_platform_names") as selected:
            self.w._ask_open_platforms_at_start(["測試 的 MT5", "測試 的 cTrader"])
        every.assert_not_called()
        selected.assert_not_called()

    def test_claimed_dialog_cannot_be_clicked_again_by_another_phone(self):
        dialog = QDialog(self.w)
        dialog.setProperty("phoneDialog", True)
        layout = QVBoxLayout(dialog)
        button = QPushButton("確認", dialog)
        layout.addWidget(button)
        clicks = []
        button.clicked.connect(lambda: clicks.append(1))
        dialog.open()
        self.qtapp.processEvents()
        descriptor = self.controller._dialog_snapshot()
        self.assertIsNotNone(descriptor)
        other, _ = self.controller.store.pair("另一手機")
        self.answer(descriptor)
        self.answer(descriptor, other)
        self.qtapp.processEvents()
        self.assertEqual(clicks, [1])
        dialog.reject()

    def test_local_settings_are_shown_but_stay_on_the_computer(self):
        dialog = QDialog(self.w)
        dialog.setWindowTitle("設定")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPushButton("改設定", dialog))
        dialog.open()
        self.qtapp.processEvents()
        # 2026-12-08: every window that waits on the computer reaches the
        # phone; a settings-like window only as 「要在電腦完成」.
        descriptor = self.controller._dialog_snapshot()
        self.assertEqual(descriptor["title"], "設定")
        self.assertTrue(descriptor["desktop_required"])
        self.assertEqual(descriptor["buttons"], [])
        dialog.setProperty("phoneDialog", True)
        dialog.setProperty("desktopOnly", True)
        descriptor = self.controller._dialog_snapshot()
        self.assertTrue(descriptor["desktop_required"])
        self.assertEqual(descriptor["buttons"], [])
        dialog.reject()

    def test_unmarked_computer_question_reaches_the_phone_and_can_be_answered(self):
        """A plain 是／否 question opened on the computer (no phone operation)
        used to stay hidden on the phone while blocking every phone action."""
        answers = []

        def answer_on_phone(box):
            box.open()
            self.qtapp.processEvents()
            descriptor = self.controller.snapshot()["dialog"]
            self.assertEqual(descriptor["title"], "電腦的問題")
            self.assertFalse(descriptor["desktop_required"])
            self.assertEqual([b["text"] for b in descriptor["buttons"]], ["繼續", "取消"])
            # A phone action is refused, naming the window to handle first.
            self.command("refresh_news")
            self.assertEqual(self.replies[-1]["type"], "rejected")
            self.assertIn("電腦的問題", self.replies[-1]["message"])
            yes = next(b for b in descriptor["buttons"] if b["text"] == "繼續")
            self.answer(dict(descriptor, buttons=[yes]))
            self.qtapp.processEvents()
            self.assertFalse(box.isVisible())
            return 0

        with patch("trading_helper.gui.ThemedMessageBox.exec", answer_on_phone):
            answers.append(gui.QMessageBox.question(
                self.w, "電腦的問題", "要繼續嗎？", gui.QMessageBox.Yes | gui.QMessageBox.No,
                yes_text="繼續", no_text="取消"))
        self.assertEqual(answers, [gui.QMessageBox.Yes])

    def test_desktop_only_question_is_shown_without_buttons(self):
        box = gui.ThemedMessageBox(self.w)
        box.setWindowTitle("選一個")
        box.setText("請選擇平台")
        box._auxiliary_layout.addWidget(QComboBox(box))
        box.addButton("確定", gui.QMessageBox.AcceptRole)
        box.open()
        self.qtapp.processEvents()
        descriptor = self.controller._dialog_snapshot()
        self.assertTrue(descriptor["desktop_required"])
        self.assertEqual(descriptor["buttons"], [])
        self.answer(dict(descriptor, buttons=[dict(id="x")]))
        self.assertEqual(self.replies[-1]["type"], "rejected")
        self.assertTrue(box.isVisible())
        box.reject()

    def test_one_side_entry_is_reported_as_done_not_needs_review(self):
        """其他裝置／無 on the other side: the phone record is the confirmed
        one-side fill, never 「尚未取得完整成交確認，請核對兩側」."""
        with patch.object(self.w, "fill_both"):
            self.command("fill_both")
            self.qtapp.processEvents()
        self.controller._single_report(dict(
            role="internal", platform="cTrader", entry="2650.10", sl="2640", tp="2660",
            other_device=True))
        self.controller.active["tasks"].append(dict(status="completed"))
        self.controller._finish()
        operation = self.controller.store.latest(self.device)
        self.assertEqual(operation["status"], "completed")
        self.assertEqual(operation["result"]["title"], "場內開倉已確認")
        self.assertIn("2650.10", operation["result"]["message"])
        self.assertNotIn("核對兩側", operation["result"]["message"])

    def test_notices_leave_the_screen_while_platforms_are_operated(self):
        """Always-on-top notices could cover the MT5 price the entry reads
        (2026-12-08). They move off screen during the operation - still open
        and still on the phone - and return afterwards; questions stay."""
        with patch.object(self.w, "_push_trade_message"):
            self.w._after_close_notice("場內尚未平倉 · 餘額未更新", "已確認場內持倉仍在。")
        box = self.w._after_close_notices[-1]
        box.move(120, 140)
        self.qtapp.processEvents()
        place = box.pos()
        area = QApplication.primaryScreen().virtualGeometry()
        self.w._hide_for_operation()
        self.assertTrue(box.isVisible())
        self.assertFalse(box.frameGeometry().intersects(area))
        self.assertIn("場內尚未平倉", self.controller._dialog_snapshot()["title"])
        # A notice that appears during the operation goes too.
        with patch.object(self.w, "_push_trade_message"):
            self.w._after_close_notice("保證金提醒", "保證金用量偏高。")
        later = self.w._after_close_notices[-1]
        later.move(200, 220)
        self.qtapp.processEvents()
        self.w._park_notices()
        self.assertFalse(later.frameGeometry().intersects(area))
        self.w._restore_after_operation()
        self.assertEqual(box.pos(), place)
        self.assertTrue(later.frameGeometry().intersects(area))
        self.assertFalse(self.w._park_timer.isActive())
        box.close()
        later.close()

    def test_open_phone_pip_holds_the_computer_stream(self):
        self.controller.server.pip_active = True
        self.controller._pip_tick()
        self.assertTrue(self.controller.pip_stream.hold)
        self.controller.server.pip_active = False
        self.controller._pip_tick()
        self.assertFalse(self.controller.pip_stream.hold)

    def test_stop_before_dispatch_prevents_the_queued_action(self):
        with patch.object(self.w, "fill_both") as fill:
            self.command("fill_both")
            self.command("stop")
            self.qtapp.processEvents()
            fill.assert_not_called()

    def test_stop_prevents_an_already_queued_dialog_acceptance(self):
        dialog = QDialog(self.w)
        dialog.setProperty("phoneDialog", True)
        layout = QVBoxLayout(dialog)
        button = QPushButton("繼續", dialog)
        layout.addWidget(button)
        clicks = []
        button.clicked.connect(lambda: clicks.append(1))
        dialog.open()
        self.qtapp.processEvents()
        self.answer(self.controller._dialog_snapshot())
        self.command("stop")
        self.qtapp.processEvents()
        self.assertEqual(clicks, [])
        self.assertFalse(dialog.isVisible())

    def test_shared_notice_cannot_take_ownership_of_unrelated_desktop_work(self):
        dialog = QDialog(self.w)
        dialog.setProperty("phoneDialog", True)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPushButton("確認", dialog))
        dialog.open()
        self.qtapp.processEvents()
        descriptor = self.controller._dialog_snapshot()
        self.w._active_tasks = 1
        try:
            self.answer(descriptor)
            self.assertIsNone(self.controller.active)
            self.assertEqual(self.replies[-1]["type"], "rejected")
        finally:
            self.w._active_tasks = 0
            dialog.reject()

    def test_stop_during_sheet_update_cancels_deferred_platform_fill(self):
        def queue_after_sheet():
            self.w._parameter_write_active = True
            self.w._fill_waiting_for_sheet = dict(sheet_ready=True, expected=self.w.instruction,
                fields=(), roles=("internal", "external"), platforms={"internal": "cTrader", "external": "MT5"})
        with patch.object(self.w, "fill_both", side_effect=queue_after_sheet):
            self.command("fill_both")
            self.qtapp.processEvents()
            self.command("stop")
            self.w._parameter_write_active = False
            with patch.object(self.w, "_start_fill_worker") as fill:
                self.w._resume_fill_after_sheet_update()
                fill.assert_not_called()

    def test_real_result_dismissal_is_allowed_during_background_work(self):
        with patch.object(self.w,'_push_trade_message'):
            self.w._after_close_notice('餘額已更新','資料已寫回並讀回確認。')
        box=self.w._after_close_notices[-1];self.qtapp.processEvents()
        descriptor=self.controller._dialog_snapshot();self.w._active_tasks=1
        try:
            self.answer(descriptor);self.qtapp.processEvents()
            self.assertFalse(box.isVisible())
            self.assertFalse(self.w.emergency.event.is_set())
        finally:self.w._active_tasks=0

    def test_read_only_price_result_is_phone_readable_and_dismissible(self):
        def answer_dialog(box):
            box.open();self.qtapp.processEvents()
            descriptor=self.controller._dialog_snapshot()
            self.assertFalse(descriptor['desktop_required'])
            self.assertIn('123.45',descriptor['text'])
            button=next(b for b in descriptor['buttons'] if b['text']=='關閉')
            self.command('dialog',dict(dialog=descriptor['id'],button=button['id'],checks={}))
            self.qtapp.processEvents();self.assertFalse(box.isVisible());return 0
        with patch('trading_helper.gui.ThemedDialog.exec',answer_dialog):
            self.w._show_external_price_result(dict(entry='123.45',sl='120',tp='130',expected_lot='1',detected_lot='2'))
