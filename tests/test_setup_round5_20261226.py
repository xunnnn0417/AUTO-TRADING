"""Setting it up wrong, round 5 of the simulated-use runs (2026-12-26)."""
import unittest
from unittest.mock import patch

from trading_helper import gui, sheets
from trading_helper.models import InvalidInternalTakeProfit, ValidationError

import test_wrong_use_20261225 as wrong
from test_wrong_use_20261225 import WindowCase
from test_fill_workflow_guards import sample

MT5_TITLE = "424242 - Example-Demo: Demo Account - Hedge - [XAUUSD,M5]"
SAID = "分不出哪個視窗是哪一邊"


class TwoCTraderSidesTests(WindowCase):
    """場內 and 場外 both cTrader, the same cTrader clicked for both while its
    account could not be read: both bindings said ✓ and 填入兩邊 filled 場內
    and then 場外 in that one window."""

    choose, bind = wrong.BindingTests.choose, wrong.BindingTests.bind

    def setUp(self):
        super().setUp()
        self.choose("internal", "cTrader")
        self.choose("external", "cTrader")
        self.ctrader = self.w.store.data["platforms"]["cTrader"]
        self.ctrader["window_title"] = {"internal": "cTrader", "external": "cTrader"}
        self.ctrader["window_bound"] = {"internal": False, "external": False}
        self.ctrader["account_number"] = {"internal": "", "external": ""}
        self.ctrader.get("points", {}).pop("account_number", None)      # the account position: not calibrated yet

    def both_bound(self, internal="", external=""):
        self.ctrader["window_bound"] = {"internal": True, "external": True}
        self.ctrader["account_number"] = {"internal": internal, "external": external}

    def press_fill(self, roles=("internal", "external")):
        self.use(sample())
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_start") as task, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(roles)
        return warning, (question, start, task, write)

    def test_the_second_binding_says_so(self):
        first = self.bind("internal", "cTrader", "cTrader 5.12.11")
        self.assertIn("已更改完成", first)
        self.assertNotIn(SAID, first)                          # the other side is not bound yet
        second = self.bind("external", "cTrader", "cTrader 5.12.11")
        self.assertIn("已更改完成", second)                    # kept: he binds again after calibrating
        self.assertIn(SAID, second)
        self.assertIn("帳號數字位置", second)
        self.assertTrue(self.w._ctrader_sides_not_told_apart())

    def test_fill_both_is_refused_and_nothing_starts(self):
        for accounts in (("", ""), ("111111", ""), ("", "222222")):
            with self.subTest(accounts=accounts):
                self.both_bound(*accounts)
                disk = self.saved()
                warning, nothing = self.press_fill()
                self.assertEqual(warning.call_args.args[1], "填入前檢查")
                self.assertIn(SAID, warning.call_args.args[2])
                self.assertIn("校準 cTrader", warning.call_args.args[2])
                for mock in nothing:
                    mock.assert_not_called()
                self.assertFalse(self.w._fill_task_lock.locked())
                self.assertEqual(self.saved(), disk)

    def test_two_read_accounts_go_on_as_before(self):
        self.both_bound("111111", "222222")
        self.assertFalse(self.w._ctrader_sides_not_told_apart())
        warning, _ = self.press_fill()
        self.assertFalse([call for call in warning.call_args_list if SAID in str(call.args[2])])

    def test_one_side_alone_is_not_refused(self):
        self.both_bound()
        for roles in (("internal",), ("external",)):
            warning, _ = self.press_fill(roles)
            self.assertFalse([call for call in warning.call_args_list if SAID in str(call.args[2])])

    def test_other_set_ups_are_left_alone(self):
        self.both_bound()
        self.ctrader["window_title"]["external"] = "GooeyTrade"        # a broker's own cTrader: another window name
        self.assertFalse(self.w._ctrader_sides_not_told_apart())
        self.ctrader["window_title"]["external"] = "cTrader"
        self.ctrader["window_bound"]["external"] = False               # (「還沒綁定視窗」 is what is said then)
        self.assertFalse(self.w._ctrader_sides_not_told_apart())
        self.both_bound()
        for other in ("MT5", gui.SIDE_OTHER, gui.SIDE_NONE):           # cTrader + MT5 is the usual pair
            self.choose("external", other)
            self.assertFalse(self.w._ctrader_sides_not_told_apart())


HINT = "（網址指到的是「備註」分頁，不是「主要計算區」；如果連錯分頁，請到「編輯 → 試算表設定」換網址，不要在這裡更新）"
DIRECTION = "方向必須是 BUY／SELL、多／空，或做多／做空。"


class WrongTabSaidAtOnceTests(WindowCase):
    """A link copied while another tab was open: the read said 「方向必須是
    BUY／SELL…」 and the sentence about the tab only came at 填入兩邊."""

    def read(self, error, hint=HINT, notes=None):
        def fail(config):
            raise error
        with patch.object(self.w.reader, "read", side_effect=fail, create=True), \
             patch.object(self.w.reader, "read_a1_values", create=True,
                          side_effect=lambda config, cells: {c: (notes or {}).get(c, "") for c in cells}), \
             patch.object(self.w.reader, "other_tab_hint", return_value=hint, create=True), \
             patch.object(self.w, "_read_ruler_sheet"):
            with self.assertRaises(ValidationError) as raised:
                self.w._read_sheet_task()
        self.qtapp.processEvents()
        return raised.exception

    def shown(self, text="方向必須是 BUY／SELL、多／空，或做多／做空。"):
        error = ValidationError(text)
        error.display_values = {"internal_balance": "備註"}
        return error

    def test_the_reads_own_message_names_the_tab(self):
        error = self.read(self.shown())
        self.assertEqual(str(error), DIRECTION.rstrip("。") + HINT)
        self.assertIn("網址指到的是「備註」分頁", gui.plain_task_error(error))

    def test_the_right_tab_is_told_as_before(self):
        self.assertEqual(str(self.read(self.shown(), hint="")), DIRECTION)

    def test_the_take_profit_message_keeps_its_exact_words(self):
        """「請調整交易數值」 is chosen by these very words."""
        error = self.read(InvalidInternalTakeProfit({"internal_balance": "50000"}))
        self.assertEqual(str(error), str(InvalidInternalTakeProfit()))

    def test_a_day_that_is_over_is_told_as_before(self):
        note = "今日已達到每日最大虧損，請停止交易"
        error = self.read(self.shown(), notes={"A20": note})
        self.assertEqual(str(error), "交易數值需調整：" + note)

    def test_an_error_with_nothing_to_show_is_told_as_before(self):
        self.assertEqual(str(self.read(ValidationError("試算表沒有可讀取的資料。"))), "試算表沒有可讀取的資料。")


class WordsThatSayWhatToDoTests(WindowCase):
    choose, bind = wrong.BindingTests.choose, wrong.BindingTests.bind

    PUBLISHED = "https://docs.google.com/spreadsheets/d/e/2PACX-madeup/pubhtml?gid=0&single=true"

    def test_a_published_link_is_not_saved(self):
        before, disk = self.w.store.data["sheet"].get("spreadsheet_url", ""), self.saved()
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.sheet_fields["spreadsheet_url"].setText(self.PUBLISHED)
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "save_config") as save:
            dialog.save()
        self.assertEqual(warning.call_args.args[1], "試算表網址")
        self.assertIn("發布到網路", warning.call_args.args[2])
        self.assertIn("沒有儲存", warning.call_args.args[2])
        save.assert_not_called()
        question.assert_not_called()
        self.assertEqual(dialog.result(), 0)                               # still open
        self.assertEqual(self.w.store.data["sheet"].get("spreadsheet_url", ""), before)
        self.assertEqual(self.saved(), disk)

    def test_one_that_was_already_there_does_not_block_the_other_settings(self):
        self.w.store.data["sheet"]["spreadsheet_url"] = self.PUBLISHED
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.No), \
             patch.object(gui.QMessageBox, "critical"), \
             patch.object(self.w, "save_config"), patch.object(self.w, "_refresh_close_notes", create=True):
            dialog.save()
        self.assertFalse([call for call in warning.call_args_list if "發布到網路" in str(call.args[2])])

    def test_no_key_file_says_where_to_choose_it(self):
        reader = sheets.SheetReader()
        with self.assertRaises(ValidationError) as raised:
            reader._open_gspread_worksheet({
                "spreadsheet_url": "https://docs.google.com/spreadsheets/d/madeupbook/edit#gid=7",
                "service_account_file": "  "})
        self.assertIn("還沒選金鑰檔", str(raised.exception))
        self.assertIn("選擇檔案", str(raised.exception))
        self.assertNotIn("JSON 檔案路徑", str(raised.exception))

    def test_no_platform_chosen_is_not_shown_as_empty_quotes(self):
        self.w.internal_platform.setCurrentIndex(-1)
        self.qtapp.processEvents()
        self.assertEqual(self.w.internal_platform.currentText(), "")
        with patch.object(gui.QMessageBox, "warning") as warning, patch.object(self.w, "_start") as task:
            self.w.read_internal_balance()
        self.assertIn("還沒選場內的交易平台", warning.call_args.args[2])
        self.assertNotIn("「」", warning.call_args.args[2])
        task.assert_not_called()
        self.choose("internal", gui.SIDE_OTHER)
        with patch.object(gui.QMessageBox, "warning") as warning:
            self.w.read_internal_balance()
        self.assertEqual(warning.call_args.args[2], "場內平台「其他裝置」還不支援自動讀取餘額。")     # as before

    def switch_notice(self, link):
        self.w.store.data["sheet"]["spreadsheet_url"] = link
        context = self.w._trade_settings_context()
        self.w._profile_sheet_notice = context
        with patch.object(self.w, "_publish_balance_note") as told:
            self.w._show_ruler_sheet((None, "試算表讀取失敗，請重新讀取。", self.w.profiles.active_name,
                                      link, (context, None), {"failed": True}))
        return told.call_args.args[1]

    def test_a_profile_with_no_link_is_not_told_to_read_again(self):
        name = self.w.profiles.active_name
        text = self.switch_notice("")
        self.assertEqual(text, f"{name}：還沒貼試算表網址，暫停進場。請到「編輯 → 試算表設定」貼上網址。")
        text = self.switch_notice("https://docs.google.com/spreadsheets/d/madeupbook/edit#gid=7")
        self.assertEqual(text, f"{name}：試算表讀取失敗，暫停進場，請重新讀取。")          # as before

    def test_an_open_binding_window_closes_when_its_platform_changes(self):
        self.choose("internal", "cTrader")
        self.choose("external", "MT5")
        self.w.bind_role_window("external")
        panel = self.w._window_binding_dialog
        self.addCleanup(panel.close)
        panel.show()
        self.choose("internal", "MT5")                       # the other side's box: not this window's matter
        self.assertIs(self.w._window_binding_dialog, panel)
        self.assertTrue(panel.isVisible())
        self.choose("external", "cTrader")
        self.assertIsNone(self.w._window_binding_dialog)
        self.assertFalse(panel.isVisible())

    def test_the_line_about_a_new_binding_is_readable(self):
        with patch.object(self.w, "log") as log:
            said = self.bind("external", "MT5", MT5_TITLE)
        self.assertIn("已更改完成", said)
        line = next(call.args[0] for call in log.call_args_list if "已更改場外 MT5 視窗" in call.args[0])
        self.assertIn("424242…Example-Demo: Demo Account", line)
        self.assertNotIn("\\", line)
        self.assertNotIn(".*", line)


if __name__ == "__main__":
    unittest.main()
