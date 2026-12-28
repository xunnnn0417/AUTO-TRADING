"""設定 (beside 休市平倉): type today's 初始餘額 of the open 方案; Enter saves
only the record (the sheet is not written). Offline, temporary config only."""
from decimal import Decimal
from unittest.mock import patch
import unittest

from trading_helper import gui
import test_compact_followup_controls as fixtures


class DayStartEditorTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def dialog(self):
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_shows_the_record_and_saves_a_new_value(self):
        self.w._record_day_start(self.w.profiles.active_name, Decimal("49186.95"))
        dialog = self.dialog()
        self.assertEqual(dialog.day_start_input.text(), "49,186.95")
        dialog.day_start_input.setText("50,000")
        with patch.object(gui, "flash_toast"), \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.assertTrue(dialog._save_day_start())
        self.assertEqual(self.w._day_start_record()[0], Decimal("50000.00"))
        self.assertEqual(dialog.day_start_input.text(), "50,000.00")
        write.assert_not_called()

    def test_wrong_or_empty_input_keeps_the_record(self):
        self.w._record_day_start(self.w.profiles.active_name, Decimal("49186.95"))
        dialog = self.dialog()
        for text in ("abc", "-5", "0"):
            dialog.day_start_input.setText(text)
            self.assertFalse(dialog._save_day_start())
            self.assertFalse(dialog.day_start_error.isHidden())
        dialog.day_start_input.setText("")
        self.assertFalse(dialog._save_day_start())
        self.assertEqual(dialog.day_start_input.text(), "49,186.95")
        self.assertEqual(self.w._day_start_record()[0], Decimal("49186.95"))

    def test_only_enter_or_the_save_button_saves(self):
        """Esc and the X saved what had been typed: the field saved whenever
        it was left (2026-12-25)."""
        self.w._record_day_start(self.w.profiles.active_name, Decimal("49186.95"))
        dialog = self.dialog()
        dialog.day_start_input.setText("12,345")
        with patch.object(gui, "flash_toast") as toast:
            dialog.day_start_input.editingFinished.emit()         # left the field
            dialog.reject()                                       # Esc / X
            self.assertEqual(self.w._day_start_record()[0], Decimal("49186.95"))
            toast.assert_not_called()
            dialog.day_start_input.returnPressed.emit()           # Enter
            self.assertEqual(self.w._day_start_record()[0], Decimal("12345.00"))
            dialog.day_start_input.setText("23,456")
            dialog._save_and_close()                              # 「儲存」
            self.assertEqual(self.w._day_start_record()[0], Decimal("23456.00"))
        self.assertIn("按 Enter 或「儲存」才會存", dialog.day_start_note.text())

    def test_a_number_that_is_far_too_large_is_not_saved(self):
        self.w._record_day_start(self.w.profiles.active_name, Decimal("49186.95"))
        dialog = self.dialog()
        for text in ("99999999999999", "1000000000", "1e30"):
            dialog.day_start_input.setText(text)
            self.assertFalse(dialog._save_day_start())
            self.assertIn("數字太大", dialog.day_start_error.text())
        self.assertEqual(self.w._day_start_record()[0], Decimal("49186.95"))

    def test_no_record_yet_says_so(self):
        self.w.store.data.setdefault("ui", {}).pop("day_start_balance", None)
        dialog = self.dialog()
        self.assertEqual(dialog.day_start_input.text(), "")
        self.assertIn("還沒有記錄", dialog.day_start_when.text())


if __name__ == "__main__":
    unittest.main()
