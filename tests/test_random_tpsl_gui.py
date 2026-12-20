"""隨機 TP/SL 點數 on the main window, its 設定 and the phone. Isolated data, offline."""
from decimal import Decimal as D
import unittest
from unittest.mock import patch

import test_mobile_remote as mobile
from test_fill_workflow_guards import sample
from trading_helper import gui, random_targets


class RandomTpSlTests(unittest.TestCase):
    setUpClass = classmethod(mobile.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = mobile.MobileDesktopAdapterTests.setUp
    tearDown = mobile.MobileDesktopAdapterTests.tearDown
    command = mobile.MobileDesktopAdapterTests.command

    def confirm(self, tp_up="10", tp_down="10", sl_down="3"):
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        for key, text in (("tp_up", tp_up), ("tp_down", tp_down), ("sl_down", sl_down)):
            dialog.random_inputs[key].setText(text)
        dialog._save_and_close()
        self.w._refresh_random_tpsl()
        return dialog

    def test_unconfirmed_range_blocks_fill_and_uses_the_sheet(self):
        self.w.random_tpsl_checkbox.setChecked(True)
        raw = self.w.sheet_instruction
        self.assertIs(self.w.instruction, raw)
        with patch.object(self.w, "_ask_random_tpsl_range") as ask, \
                patch.object(self.w, "_entry_sl_ready", return_value=True), \
                patch.object(self.w, "_start") as start:
            self.w._launch_fill(("internal", "external"))
        ask.assert_called_once()
        start.assert_not_called()
        self.assertTrue(self.w.rest_settings_dot.isVisibleTo(self.w))

    def test_saved_range_draws_once_and_keeps_the_outside_gap(self):
        self.w.random_tpsl_checkbox.setChecked(True)
        self.confirm()
        cfg = random_targets.config(self.w.store.data["ui"])
        self.assertEqual((cfg["confirmed"], cfg["tp_up"], cfg["tp_down"], cfg["sl_down"]), (True, "10", "10", "3"))
        raw, used = self.w.sheet_instruction, self.w.instruction
        self.assertEqual(raw, sample())                      # the sheet's own values are kept
        self.assertTrue(D("9") <= used.internal.tp_points <= D("11"))
        self.assertTrue(D("-6") <= used.internal.sl_points <= D("-5.82"))
        self.assertEqual(abs(used.external.sl_points) - used.internal.tp_points, D("-2"))
        self.assertEqual(abs(used.internal.sl_points) - used.external.tp_points, D("-3"))
        self.assertEqual(used.internal.lot, raw.internal.lot)
        # 填入／同步／恢復 read the same draw; a re-read of the same sheet keeps it.
        self.w.instruction = raw
        self.w._show_instruction(raw)
        self.assertEqual(self.w.instruction, used)
        self.assertEqual(self.w._random_preview(raw), used)
        # Never the sheet's own value; shown on two lines (used, then 原 struck through).
        self.assertNotEqual(used.internal.tp_points, raw.internal.tp_points)
        self.assertNotEqual(used.internal.sl_points, raw.internal.sl_points)
        self.assertIn("<s>原 10（$400）</s>", self.w.data_labels["internal_tp"].text())

    def test_toggle_close_and_sheet_change_draw_again(self):
        self.w.random_tpsl_checkbox.setChecked(True)
        self.confirm()
        first = dict(random_targets.config(self.w.store.data["ui"])["draw"])
        self.w.random_tpsl_checkbox.setChecked(False)
        self.assertEqual(self.w.instruction, self.w.sheet_instruction)
        self.assertNotIn("draw", random_targets.config(self.w.store.data["ui"]))
        self.w.random_tpsl_checkbox.setChecked(True)
        second = random_targets.config(self.w.store.data["ui"])["draw"]
        self.assertGreaterEqual(second["at"], first["at"])
        # 自動調 SL / a hand edit changes the sheet's points: a new draw.
        changed = sample().__class__(**{**sample().__dict__,
                                        "internal": sample().internal.__class__(D(".4"), D("-5"), D("10"))})
        self.w.instruction = changed
        self.w._show_instruction(changed)
        third = random_targets.config(self.w.store.data["ui"])["draw"]
        self.assertEqual(third["basis"], random_targets.basis(changed))
        self.assertTrue(D("-5") <= self.w.instruction.internal.sl_points <= D("-4.85"))

    def test_last_trade_side_at_the_line_is_not_drawn(self):
        self.w.random_tpsl_checkbox.setChecked(True)
        self.confirm()
        raw = self.w.sheet_instruction
        here = (self.w.profiles.active_name, self.w.store.data["sheet"].get("spreadsheet_url", ""))
        # 止損 −6 × 0.4 手 = $240 takes 50,000 to 最大虧損 49,760: 止損 is the sheet's.
        with patch.object(self.w, "log") as log:
            self.w._remember_random_limit_lines({"運算區": {"F7": "49,760.00", "B9": "56000"}}, *here)
        used = self.w.instruction
        self.assertEqual((used.internal.sl_points, used.external.tp_points),
                         (raw.internal.sl_points, raw.external.tp_points))
        self.assertNotEqual(used.internal.tp_points, raw.internal.tp_points)        # 止盈 still drawn
        self.assertEqual(self.w._random_preview(raw), used)
        self.assertNotIn("<s>", self.w.data_labels["internal_sl"].text())
        self.assertIn("<s>", self.w.data_labels["internal_tp"].text())
        self.assertTrue(any("最後一單" in str(c.args[0]) and "最大虧損" in str(c.args[0])
                            for c in log.call_args_list))
        # 止盈 $400 reaching 帳號獲利目標 50,400: 止盈 is the sheet's, 止損 drawn.
        self.w._remember_random_limit_lines({"運算區": {"F7": "40000", "B9": "50,400"}}, *here)
        used = self.w.instruction
        self.assertEqual((used.internal.tp_points, used.external.sl_points),
                         (raw.internal.tp_points, raw.external.sl_points))
        self.assertNotEqual(used.internal.sl_points, raw.internal.sl_points)
        # Another 方案's lines are never used.
        self.w._remember_random_limit_lines({"運算區": {"F7": "49760", "B9": "50400"}}, "別的方案", here[1])
        used = self.w.instruction
        self.assertNotEqual(used.internal.tp_points, raw.internal.tp_points)
        self.assertNotEqual(used.internal.sl_points, raw.internal.sl_points)

    def test_ruler_read_sets_the_lines_before_trading_may_go_on(self):
        import inspect
        source = inspect.getsource(gui.TradingHelperApp._show_ruler_sheet)
        self.assertLess(source.index("_remember_random_limit_lines"),
                        source.index("self._sheet_read_pending = False"))

    def test_wrong_percent_is_not_saved(self):
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.random_inputs["tp_up"].setText("80")
        with patch.object(dialog, "accept") as accept:
            dialog._save_and_close()
        accept.assert_not_called()
        self.assertFalse(dialog.random_error.isHidden())
        self.assertNotIn("confirmed", random_targets.config(self.w.store.data["ui"]))

    def test_phone_option_settings_and_save(self):
        self.controller.tick()
        state = self.controller.server.state
        self.assertIn("random_tpsl", state["options"])
        random = state["rest_settings"]["random"]
        self.assertFalse(random["confirmed"])
        self.assertEqual(random["suggested"], random_targets.SUGGESTED)
        self.assertEqual(random["basis"], dict(tp=10.0, sl=6.0, money=40.0))
        self.command("option", dict(key="random_tpsl", checked=True))
        self.qtapp.processEvents()
        self.assertTrue(self.w.random_tpsl_checkbox.isChecked())
        self.controller._finish()
        self.command("rest_settings", dict(editor=dict(
            op="random", tp_up="8", tp_down="", sl_down="2", revision=self.controller._rest_revision())))
        self.qtapp.processEvents()
        self.assertTrue(self.controller.active["rest_editor_result"]["applied"])
        cfg = random_targets.config(self.w.store.data["ui"])
        self.assertEqual((cfg["confirmed"], cfg["tp_up"], cfg["tp_down"], cfg["sl_down"]), (True, "8", "15", "2"))
        self.assertTrue(D("8.5") <= self.w.instruction.internal.tp_points <= D("10.8"))
        self.controller._finish()
        self.command("rest_settings", dict(editor=dict(
            op="random", tp_up="abc", tp_down="1", sl_down="1", revision=self.controller._rest_revision())))
        self.qtapp.processEvents()
        self.assertIn("0～50", self.controller.active["errors"][-1])
        self.assertEqual(random_targets.config(self.w.store.data["ui"])["tp_up"], "8")


if __name__ == "__main__":
    unittest.main()
