from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox

from trading_helper.gui import TradingHelperApp
from test_auto_entry_state_machine import instruction


class RepeatedExpectedSlPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.item = replace(
            instruction(), original_sl_points=Decimal("-8.35"),
            expected_sl_points=Decimal("-8.59"), expected_sl_percent=None,
        )
        identity = TradingHelperApp._expected_sl_repeat_signature(
            "Alpha", "sheet", self.item
        )
        self.ui = SimpleNamespace(
            auto_entry_on_fill_both=QCheckBox(),
            profiles=SimpleNamespace(active_name="Alpha"),
            store=SimpleNamespace(data={
                "sheet": {"spreadsheet_url": "sheet"},
                "ui": {
                    "last_auto_entry_sl_context": identity,
                    "last_auto_entry_sl_points": "-8.59",
                },
            }),
            _expected_sl_repeat_signature=(
                TradingHelperApp._expected_sl_repeat_signature
            ),
        )
        self.ui.auto_entry_on_fill_both.setChecked(True)
        self.addCleanup(self.ui.auto_entry_on_fill_both.close)

    def test_same_unmodified_value_asks_and_returns_approved_adjustment(self):
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes) as prompt:
            adjusted, did_adjust = TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, self.item, roles=("internal", "external"),
                dirty=(),
            )
        self.assertTrue(did_adjust)
        self.assertEqual(adjusted.expected_sl_points, Decimal("-9.12"))
        self.assertIn("-9.59", prompt.call_args.args[2])
        self.assertIn("-8.35", prompt.call_args.args[2])
        self.assertIn("手數", prompt.call_args.args[2])

    def test_auto_adjust_option_is_already_prepared_before_entry(self):
        self.ui.auto_adjust_repeat_sl = QCheckBox()
        self.addCleanup(self.ui.auto_adjust_repeat_sl.close)
        self.ui.auto_adjust_repeat_sl.setChecked(True)
        self.ui.log = MagicMock()
        # Prepared after the close: no question.
        self.ui._close_followup_card = lambda: {"next_sl_status": "unchanged"}
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")),              patch("trading_helper.gui.QMessageBox.question") as prompt:
            adjusted, did_adjust = TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, self.item, roles=("internal", "external"), dirty=(),
            )
        prompt.assert_not_called()
        self.assertFalse(did_adjust)
        self.assertIs(adjusted,self.item)
        self.ui.log.assert_not_called()

    def test_auto_adjust_not_prepared_asks_as_before(self):
        # e.g. the helper was closed when the position closed: no new SL was
        # prepared, so the same SL must not repeat silently.
        self.ui.auto_adjust_repeat_sl = QCheckBox()
        self.addCleanup(self.ui.auto_adjust_repeat_sl.close)
        self.ui.auto_adjust_repeat_sl.setChecked(True)
        self.ui._close_followup_card = lambda: None
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question", return_value=QMessageBox.No) as prompt:
            TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, self.item, roles=("internal", "external"), dirty=())
        prompt.assert_called_once()

    def test_same_cell_percent_alias_does_not_suppress_repeat_prompt(self):
        item = replace(self.item, expected_sl_percent=Decimal("-8.59"))
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            adjusted, did_adjust = TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, item, roles=("internal", "external"),
                dirty=(),
            )
        self.assertTrue(did_adjust)
        self.assertEqual(adjusted.expected_sl_points, Decimal("-9.12"))

    def test_unrelated_pending_field_does_not_suppress_repeat_prompt(self):
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes) as prompt:
            adjusted, did_adjust = TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, self.item, roles=("internal", "external"),
                dirty=("daily_pnl",),
            )
        self.assertTrue(did_adjust)
        self.assertEqual(adjusted.expected_sl_points, Decimal("-9.12"))
        prompt.assert_called_once()

    def test_custom_input_does_not_prompt_but_single_side_uses_same_rule(self):
        with patch("trading_helper.gui.QMessageBox.question", return_value=QMessageBox.No) as prompt:
            same,changed=TradingHelperApp._maybe_adjust_repeated_expected_sl(self.ui,self.item,roles=("internal",),dirty=("expected_sl_combined",))
            self.assertIs(same,self.item);self.assertFalse(changed);prompt.assert_not_called()
            TradingHelperApp._maybe_adjust_repeated_expected_sl(self.ui,self.item,roles=("internal",),dirty=())
            prompt.assert_called_once()

    def test_fill_only_does_not_change_repeated_stop_when_auto_entry_is_off(self):
        self.ui.auto_entry_on_fill_both.setChecked(False)
        with patch("trading_helper.gui.choose_repeat_adjustment",
                   return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes) as prompt:
            adjusted, did_adjust = TradingHelperApp._maybe_adjust_repeated_expected_sl(
                self.ui, self.item, roles=("internal", "external"),
                dirty=(),
            )
        self.assertFalse(did_adjust)
        self.assertEqual(adjusted.expected_sl_points, self.item.expected_sl_points)
        prompt.assert_not_called()

    def test_only_successful_result_remembers_the_last_points(self):
        self.ui._profile_config=lambda name:self.ui.store.data
        self.ui.instruction = self.item
        self.ui.save_config = MagicMock()
        saved = TradingHelperApp._expected_sl_repeat_signature(
            "Alpha", "sheet", self.item
        )
        report = {"success": True, "_repeat_expected_sl": {
            "context": saved, "points": "-8.59",
        }}
        TradingHelperApp._remember_successful_expected_sl(self.ui, report)
        self.assertEqual(
            self.ui.store.data["ui"]["last_auto_entry_sl_points"], "-8.59"
        )
        self.ui.save_config.assert_called_once()

        self.ui.store.data["ui"].pop("last_auto_entry_sl_points")
        self.ui.save_config.reset_mock()
        report["success"] = False
        TradingHelperApp._remember_successful_expected_sl(self.ui, report)
        self.assertNotIn("last_auto_entry_sl_points", self.ui.store.data["ui"])
        self.ui.save_config.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class WidenedSlWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def _ui(self):
        from PySide6.QtWidgets import QLineEdit, QPushButton
        field, button = QLineEdit(), QPushButton()
        self.addCleanup(field.close)
        self.addCleanup(button.close)
        clicks = []
        button.clicked.connect(lambda: clicks.append(1))
        ui = SimpleNamespace(
            _expected_sl_warning_values=lambda: (Decimal("-6.70"), Decimal("-6")),
            expected_sl_warning_badge=MagicMock(), parameter_inputs={"expected_sl_combined": field},
            _fill_confirmed_text={"expected_sl_combined": "-6"}, parameter_update_button=button,
            log=lambda _t: None,
            _expected_sl_message=TradingHelperApp._expected_sl_message)
        return ui, field, clicks

    def test_accepting_the_suggestion_fills_it_and_presses_update(self):
        ui, field, clicks = self._ui()
        with patch("trading_helper.gui.choose_widened_sl", return_value=Decimal("-7.43")), \
             patch("trading_helper.gui.QMessageBox.question", return_value=QMessageBox.Yes) as prompt:
            TradingHelperApp._show_expected_sl_warning(ui)
        # Same short text as 填入兩邊: no random range in brackets.
        self.assertIn("建議改為 -7.43 點。", prompt.call_args.args[2])
        self.assertNotIn("隨機", prompt.call_args.args[2])
        self.assertEqual(prompt.call_args.kwargs["yes_text"], "改為 -7.43 並更新")
        self.assertEqual(field.text(), "-7.43")
        self.assertEqual(clicks, [1])

    def test_keeping_the_value_changes_nothing(self):
        ui, field, clicks = self._ui()
        with patch("trading_helper.gui.QMessageBox.question", return_value=QMessageBox.No):
            TradingHelperApp._show_expected_sl_warning(ui)
        self.assertEqual((field.text(), clicks), ("", []))

    def test_too_far_from_the_original_offers_a_new_draw(self):
        # 試算表改過：原始 −7.6，預期還是舊的 −11.15 → 重新隨機。
        ui, field, clicks = self._ui()
        ui._expected_sl_warning_values = lambda: (Decimal("-7.6"), Decimal("-11.15"))
        with patch("trading_helper.gui.choose_widened_sl", return_value=Decimal("-9.32")), \
             patch("trading_helper.gui.QMessageBox.question", return_value=QMessageBox.Yes) as prompt:
            TradingHelperApp._show_expected_sl_warning(ui)
        self.assertEqual(prompt.call_args.args[1], "確認預期止損")
        self.assertEqual(prompt.call_args.args[2],
                         "原始 SL：-7.6；預期 SL：-11.15。\n"
                         "預期比原始遠了 3.55 點，超過 2.5 點的範圍；可能是試算表改過，預期止損還沒跟著改。\n\n"
                         "建議重新隨機，改為 -9.32 點（-7.60～-10.10 之間）。")
        self.assertEqual(prompt.call_args.kwargs["yes_text"], "改為 -9.32 並更新")
        self.assertEqual((field.text(), clicks), ("-9.32", [1]))

    def test_too_far_rule_follows_the_index_point_multiplier(self):
        far = TradingHelperApp._expected_sl_too_far
        self.assertTrue(far(Decimal("-7.6"), Decimal("-10.11")))
        self.assertFalse(far(Decimal("-7.6"), Decimal("-10.10")))
        self.assertFalse(far(Decimal("-76"), Decimal("-100"), scale=Decimal("10")))   # 25 點 range
        self.assertTrue(far(Decimal("-76"), Decimal("-101.5"), scale=Decimal("10")))
