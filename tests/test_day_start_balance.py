"""今天的初始餘額 → 每日獲利/虧損 (offline: no platform is read)."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class DayStartBalanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qtapp = QApplication.instance() or QApplication([])

    setUp = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.setUp
    tearDown = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.tearDown

    def _gui(self):
        from trading_helper import gui
        return gui

    def _read(self, value, origin="main", answer=None, day="2026-11-28"):
        gui = self._gui()
        box = gui.ThemedMessageBox
        self.w._balance_read_origin = origin
        with patch.object(box, "question",
                          return_value=box.Yes if answer is None else answer) as asked, \
             patch.object(type(self.w), "_trading_day_now", return_value=day), \
             patch.object(type(self.w), "_sheet_internal_balance", return_value=None):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": value})
        return asked

    def _record(self, value="10000", day="2026-11-28"):
        self.w.store.data.setdefault("ui", {})["day_start_balance"] = {
            "day": day, "value": value, "at": "11/28 07:05"}

    def _written(self, values, by_hand=True, previous=None, day="2026-11-28", choose=None):
        gui = self._gui()
        with patch.object(type(self.w), "_trading_day_now", return_value=day), \
             patch.object(type(self.w), "_ask_overnight_day_start", return_value=choose) as asked, \
             patch.object(gui, "flash_toast") as toast:
            self.w._after_parameters_written({"values": values, "by_hand": by_hand,
                                              "previous": previous or {}})
        return asked, toast

    def _start_value(self):
        return self.w.store.data.get("ui", {}).get("day_start_balance", {}).get("value")

    def test_first_read_same_as_sheet_records_without_asking_and_zeroes_pnl(self):
        gui = self._gui()
        self.w._balance_read_origin = "main"
        with patch.object(gui.ThemedMessageBox, "question") as asked, \
             patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "_sheet_internal_balance",
                          return_value=__import__("decimal").Decimal("10000")), \
             patch.object(gui, "flash_toast") as toast:
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "10000.00"})
        asked.assert_not_called()
        self.assertEqual(self._start_value(), "10000.00")
        self.assertTrue(any("今天初始餘額已設為 10,000.00" in c.args[1] for c in toast.call_args_list))
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "0.00")
        self.assertEqual(self.w._day_start_button_state, "ready")
        self.assertIn("按打勾", self.w.balance_same_note["text"])

    def test_first_read_different_asks_and_last_balance_fills_the_difference(self):
        self.w._balance_read_origin = "main"
        D = __import__("decimal").Decimal
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "_sheet_internal_balance", return_value=D("10000")), \
             patch.object(type(self.w), "_ask_overnight_day_start", return_value=D("10000.00")) as asked:
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "10250"})
        self.assertEqual(asked.call_args.args[1:], (D("10250.00"), D("10000.00")))
        self.assertEqual(self._start_value(), "10000.00")
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "250.00")

    def test_first_read_different_closed_without_choosing_asks_next_time(self):
        self.w._balance_read_origin = "main"
        D = __import__("decimal").Decimal
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "_sheet_internal_balance", return_value=D("10000")), \
             patch.object(type(self.w), "_ask_overnight_day_start", return_value=None):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "10250"})
        self.assertIsNone(self._start_value())

    def test_typed_balance_is_compared_with_the_sheet_before_the_update(self):
        asked, toast = self._written({"internal_balance": "10000"},
                                     previous={"internal_balance": "10,000.00"})
        asked.assert_not_called()
        self.assertEqual(self._start_value(), "10000.00")
        self.w.store.data["ui"].pop("day_start_balance")
        asked, _ = self._written({"internal_balance": "9900"}, previous={"internal_balance": "10000"},
                                 choose=__import__("decimal").Decimal("9900.00"))
        asked.assert_called_once()
        self.assertEqual(self._start_value(), "9900.00")
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "0.00")

    def test_balance_and_pnl_typed_together_record_balance_minus_pnl(self):
        asked, toast = self._written({"internal_balance": "9876.54", "daily_pnl": "-123.46"})
        asked.assert_not_called()
        self.assertEqual(self._start_value(), "10000.00")
        self.assertIn("10,000.00", toast.call_args.args[1])

    def test_pnl_alone_or_auto_updates_never_record(self):
        self._written({"daily_pnl": "50"})
        self._written({"internal_balance": "10000"}, by_hand=False)
        self.assertIsNone(self._start_value())

    def test_read_after_pnl_changed_today_records_converted(self):
        self._written({"daily_pnl": "200"}, by_hand=False)        # e.g. after TP/SL
        self.w.instruction = type("I", (), {"daily_pnl": __import__("decimal").Decimal("200"),
                                            "internal_balance": None})()
        self.addCleanup(setattr, self.w, "instruction", None)
        self._read("10200")
        self.assertEqual(self._start_value(), "10000.00")

    def test_saving_another_profile_keeps_the_open_one_active(self):
        import tempfile
        from pathlib import Path as P
        from trading_helper.config import ProfileStore
        folder = tempfile.mkdtemp()
        store = ProfileStore({"ui": {}}, path=P(folder) / "profiles.json")
        first = store.active_name
        store.create("乙", store.load_profile())
        store.data["active"] = first
        store.update_other_profile("乙", {"ui": {"day_start_balance": {"day": "d", "value": "1"}}})
        self.assertEqual(store.active_name, first)              # still the open 方案
        self.assertEqual(store.load_profile("乙")["ui"]["day_start_balance"]["value"], "1")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(self.w.profiles, "load_profile", return_value={"ui": {}}), \
             patch.object(self.w.profiles, "update_other_profile") as other, \
             patch.object(self.w.profiles, "save_profile") as switch:
            self.w._record_day_start("別的方案", "10")
            self.w._mark_day("pnl_changed_day", "別的方案")
        self.assertEqual(other.call_count, 2)
        switch.assert_not_called()

    def test_auto_and_phone_reads_never_ask(self):
        self.assertFalse(self._read("10234.56", origin="phone").called)
        self.w._balance_before_close = None
        entry = self.w.parameter_inputs["internal_balance"]
        entry.blockSignals(True)          # no 「更新」 from the auto fill
        self.addCleanup(entry.blockSignals, False)
        self.assertFalse(self._read("10234.56", origin="auto").called)

    def test_flag_reads_again_and_fills_the_difference(self):
        self._record("10000")
        self.w.internal_platform.setCurrentText("cTrader")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "read_internal_balance") as read:
            self.w.fill_pnl_from_day_start()
        read.assert_called_once_with("main")
        self._read("9876.54")
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "-123.46")
        # the next ordinary read does not touch 每日獲利/虧損
        self.w.parameter_inputs["daily_pnl"].setText("5")
        self._read("9000")
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "5")

    def test_check_after_filling_runs_update_like_the_read_key(self):
        self._record("10000")
        self.w.internal_platform.setCurrentText("其他裝置")
        self.w.parameter_inputs["internal_balance"].setText("10100")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"):
            self.w.fill_pnl_from_day_start()
            self.assertEqual(self.w._day_start_button_state, "ready")
            self.assertEqual(self.w._day_start_tooltip(), "按一下更新寫回試算表")
            entry = self.w.parameter_inputs["daily_pnl"]
            with patch.object(type(self.w), "read_internal_balance") as read,                  patch.object(type(self.w), "_press_pnl_update") as update:
                self.w.fill_pnl_from_day_start()      # the check = 「更新」
            read.assert_not_called()
            update.assert_called_once()
            self.assertEqual(self.w._day_start_button_state, "idle")
            # editing the number brings the flag back
            self.w.fill_pnl_from_day_start()
            entry.setText("99")
            self.assertEqual(self.w._day_start_button_state, "idle")

    def test_failed_read_drops_the_pending_fill(self):
        self._record("10000")
        self.w._pnl_from_start_pending = True
        self.w._balance_read_origin = "main"
        with patch.object(self._gui().ThemedMessageBox, "warning"):
            self.w._apply_internal_balance_read({"platform": "cTrader", "error": "x"})
        self.assertFalse(self.w._pnl_from_start_pending)

    def test_without_a_record_it_only_says_so(self):
        gui = self._gui()
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "read_internal_balance") as read, \
             patch.object(gui, "flash_toast") as toast:
            self.w.fill_pnl_from_day_start()
        read.assert_not_called()
        self.assertIn("今天還沒有初始餘額", toast.call_args.args[1])
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"):
            self.assertIn("今天還沒有初始餘額", self.w._day_start_tooltip())
            self._record("10234.56")
            self.assertIn("10,234.56（11/28 07:05 記錄）", self.w._day_start_tooltip())

    def test_unreadable_platform_uses_the_balance_box(self):
        self._record("10000")
        self.w.internal_platform.setCurrentText("其他裝置")
        self.w.parameter_inputs["internal_balance"].setText("~10,250.5")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"), \
             patch.object(type(self.w), "read_internal_balance") as read:
            self.w.fill_pnl_from_day_start()
        read.assert_not_called()
        self.assertEqual(self.w.parameter_inputs["daily_pnl"].text(), "250.50")

    def test_side_and_phone_flags_use_the_same_fill(self):
        self._record("10000")
        self.w.internal_platform.setCurrentText("cTrader")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"),              patch.object(type(self.w), "read_internal_balance") as read:
            self.w.fill_pnl_from_day_start("phone")
        read.assert_called_once_with("phone")
        # Phone without today's 初始餘額: the phone is told (no desktop toast).
        self.w.store.data["ui"].pop("day_start_balance")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"),              self.assertRaisesRegex(ValueError, "今天還沒有初始餘額"):
            self.w.fill_pnl_from_day_start("phone")
        # 側邊快捷 has the same flag and shows the same check.
        self.w.toggle_side_panel(True)
        self.addCleanup(self.w.toggle_side_panel, False)
        side = self.w.side_panel.day_start_button
        self._record("10000")
        self.w.internal_platform.setCurrentText("其他裝置")
        self.w.parameter_inputs["internal_balance"].setText("10100")
        with patch.object(type(self.w), "_trading_day_now", return_value="2026-11-28"):
            side.click()
            self.assertEqual(self.w._day_start_button_state, "ready")
            self.assertEqual(side.toolTip(), "按一下更新寫回試算表")
            self.w._set_day_start_button_state("idle")
            self.assertNotEqual(side.toolTip(), "按一下更新寫回試算表")


if __name__ == "__main__":
    unittest.main()
