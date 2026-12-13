"""切方案／讀取試算表時先選方向：讀完才寫（相同就不寫），三處一致。

Isolated profiles and stubbed sheet writes only: nothing reaches a sheet or
a trading platform.
"""
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as fixtures
from test_fill_workflow_guards import sample
import test_mobile_remote as mobile   # module import: its own tests are not re-collected here
from trading_helper.operation_state import busy, only_reading, refresh


def set_direction(w, value):
    with QSignalBlocker(w.internal_direction_input):
        w.internal_direction_input.setCurrentIndex(0 if value == "BUY" else 1)


class ReadingMixin:
    def start_reading(self, phase="sheet"):
        """What read_sheet leaves running: one 「讀取中」 task + the sync."""
        manager = self.w._sheet_balance_sync()
        manager.timer.stop()
        manager.context = self.w._trade_settings_context()
        manager.phase = phase
        self.w._active_tasks = 1
        self.w._active_task_name = "讀取中"
        self.w.instruction = None
        self.addCleanup(self.stop_reading)
        # Runs first: a left-over pick must never reach the real (stub) writer.
        self.addCleanup(setattr, self.w, "_pending_direction", None)

    def stop_reading(self, instruction=None):
        self.w._active_tasks = 0
        manager = self.w._sheet_balance_sync()
        manager.phase = None
        manager.timer.stop()
        if instruction is not None:
            self.w.instruction = instruction


class PendingDirectionTests(ReadingMixin, unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_switching_profile_resets_the_box_without_writing_the_sheet(self):
        set_direction(self.w, "SELL")
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._apply_profile_ui()
        write.assert_not_called()              # used to write 「多」 into the new 方案
        self.assertEqual(self.w.internal_direction_input.currentData(), "BUY")

    def test_direction_picked_while_reading_is_written_once_after_the_read(self):
        self.start_reading()
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.internal_direction_input.setCurrentIndex(1)       # 賣出
            write.assert_not_called()          # never during the read
            self.assertEqual(self.w._pending_direction[1], "SELL")
            self.assertTrue(busy(self.w))      # 填入 etc. stay locked meanwhile
            self.w._active_tasks = 0
            self.assertFalse(busy(self.w, sync=False))   # but never 兩邊平倉
            self.w._active_tasks = 1
            self.assertTrue(only_reading(self.w))
            # The read shows the sheet's 「多」, but the pick stays on screen.
            self.w._show_instruction(sample())
            self.assertEqual(self.w.internal_direction_input.currentData(), "SELL")
            self.stop_reading(sample())
            self.w._refresh_operation_controls()
        write.assert_called_once_with({"direction": "空"}, "場內多空")
        self.assertIsNone(self.w._pending_direction)

    def test_same_direction_as_the_sheet_needs_no_write(self):
        self.start_reading()
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.internal_direction_input.setCurrentIndex(1)
            self.w.internal_direction_input.setCurrentIndex(0)       # changed back to 買入
            self.stop_reading(sample())                              # sheet: 多
            self.w._refresh_operation_controls()
        write.assert_not_called()
        self.assertIsNone(self.w._pending_direction)
        self.assertFalse(busy(self.w))

    def test_pending_direction_never_carries_over_to_another_profile(self):
        self.start_reading()
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.internal_direction_input.setCurrentIndex(1)
            self.w._pending_direction = (("另一個方案", "x"), "SELL")   # 方案 switched meanwhile
            self.stop_reading(sample())
            self.w._refresh_operation_controls()
        write.assert_not_called()
        self.assertIsNone(self.w._pending_direction)

    def test_only_the_direction_stays_open_while_reading(self):
        self.start_reading()
        refresh(self.w)
        self.assertTrue(self.w.internal_direction_input.isEnabled())
        self.assertFalse(self.w.action_buttons["填入兩邊"].isEnabled())
        self.assertFalse(self.w.stage_selector.isEnabled())
        # A real write (or a fill) locks the direction as before.
        self.w._parameter_write_active = True
        try:
            self.assertFalse(only_reading(self.w))
            refresh(self.w)
            self.assertFalse(self.w.internal_direction_input.isEnabled())
        finally:
            self.w._parameter_write_active = False

    def test_side_panel_direction_follows_the_same_rule(self):
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        panel = self.w.side_panel
        self.start_reading()
        refresh(self.w)
        panel.sync_from_main()
        self.assertTrue(panel.direction.isEnabled())
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            panel.direction.setCurrentIndex(1)
            write.assert_not_called()
        self.assertEqual(self.w._pending_direction[1], "SELL")

    def test_sync_writes_the_pending_direction_before_reading_the_balance(self):
        manager = self.w._sheet_balance_sync()
        self.start_reading(phase="sheet")
        self.w.internal_direction_input.setCurrentIndex(1)
        self.stop_reading(sample())
        manager.context = self.w._trade_settings_context()
        manager.phase = "ready"
        manager.started = time.monotonic()
        with patch.object(self.w, "_write_trade_parameter_values") as write, \
                patch.object(self.w, "read_internal_balance") as balance:
            manager.advance()
        # The 餘額 check still follows: a rejected value waits for it.
        write.assert_called_once_with({"direction": "空"}, "場內多空",
                                      recheck=self.w._trade_settings_context())
        balance.assert_not_called()            # the balance waits for the direction write
        self.assertEqual(manager.phase, "ready")
        manager.phase = None


class PendingDirectionPhoneTests(ReadingMixin, mobile.MobileDesktopAdapterTests):
    def test_phone_direction_is_accepted_while_reading_even_if_the_revision_moved(self):
        self.start_reading()
        refresh(self.w)
        self.controller.tick()
        self.assertTrue(self.controller.server.state["direction_enabled"])
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.command("direction", {"value": "SELL"}, revision=-1)
            write.assert_not_called()
        self.assertEqual(self.replies[-1].get("status"), "applied")
        self.assertEqual(self.w._pending_direction[1], "SELL")
        self.assertEqual(self.w.internal_direction_input.currentData(), "SELL")

    def test_phone_direction_still_refused_during_a_write(self):
        self.w._parameter_write_active = True
        try:
            self.controller.tick()
            self.assertFalse(self.controller.server.state["direction_enabled"])
            with patch.object(self.w, "_write_trade_parameter_values") as write:
                self.command("direction", {"value": "SELL"})
            write.assert_not_called()
            self.assertEqual(self.replies[-1]["type"], "rejected")
        finally:
            self.w._parameter_write_active = False


# MobileDesktopAdapterTests' own tests run in test_mobile_remote.py only.
for _name in [n for n in vars(mobile.MobileDesktopAdapterTests) if n.startswith("test_")]:
    setattr(PendingDirectionPhoneTests, _name, None)
del _name

if __name__ == "__main__":
    unittest.main()
