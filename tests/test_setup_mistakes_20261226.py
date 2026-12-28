"""What a person who sets LAB up wrongly ran into (third round of simulated
use, 2026-12-26). Offline only: made-up accounts and windows, nothing real."""
import socket
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import automation as automation_mod
from trading_helper import demo_broker_port as port_mod
from trading_helper import gui, sheets
from trading_helper.auto_entry import AutoEntryWorkflow
from trading_helper.windows import AutomationError, WindowController

from test_wrong_use_20261225 import WindowCase
from test_fill_workflow_guards import sample


class NeverBoundTests(WindowCase):
    """The first 方案 of a new installation was never bound: its window rule
    is still the name every cTrader carries, so 填入 went on in whichever
    cTrader was open, with no account to compare. (A new 方案 was already
    refused; the red dot on 「綁定…視窗」 was shown in both cases.)"""

    def setUp(self):
        super().setUp()
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")
        self.qtapp.processEvents()
        self.platforms = self.w.store.data["platforms"]
        for name in ("cTrader", "MT5"):                       # as a first start leaves it
            default = gui.DEFAULT_CONFIG["platforms"][name]
            self.platforms[name]["window_title"] = dict(default["window_title"])
            self.platforms[name]["account_number"] = {"internal": "", "external": ""}
            self.platforms[name].pop("window_bound", None)
        self.use(sample())

    def press_fill(self, roles):
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_start") as task, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(roles)
        return warning, (question, start, task, write)

    def test_the_first_profile_is_told_to_bind_and_nothing_starts(self):
        self.assertTrue(self.platforms["cTrader"]["window_title"]["internal"])     # not empty: the default name
        for roles in (("internal",), ("external",), ("internal", "external")):
            with self.subTest(roles=roles):
                warning, nothing = self.press_fill(roles)
                self.assertEqual(warning.call_args.args[1], "請先綁定視窗")
                for role, line in (("internal", "場內 cTrader 還沒綁定視窗"), ("external", "場外 MT5 還沒綁定視窗")):
                    (self.assertIn if role in roles else self.assertNotIn)(line, warning.call_args.args[2])
                for mock in nothing:
                    mock.assert_not_called()
                self.assertFalse(self.w._fill_task_lock.locked())

    def test_it_is_the_rule_of_the_red_dot(self):
        cases = {
            "the default name only": (lambda: None, False),
            "an account from binding": (lambda: self.platforms["cTrader"]["account_number"].update(internal="424242"), True),
            "marked bound": (lambda: self.platforms["cTrader"].update(window_bound={"internal": True}), True),
            "a rule of its own": (lambda: self.platforms["cTrader"]["window_title"].update(internal="424242 - made up"), True),
            "a new profile with a typed rule, never bound": (lambda: (
                self.platforms["cTrader"]["window_title"].update(internal="424242 - made up"),
                self.platforms["cTrader"].update(window_bound={"internal": False, "external": False})), False),
        }
        for name, (prepare, bound) in cases.items():
            with self.subTest(case=name):
                self.setUp()
                prepare()
                self.assertEqual(self.w._window_role_is_bound("cTrader", "internal"), bound)
                self.assertEqual(self.w._unbound_window_reason(("internal",)) == "", bound)

    def test_a_bound_profile_is_filled_as_before(self):
        self.platforms["cTrader"]["account_number"]["internal"] = "424242"
        self.platforms["MT5"]["window_title"]["external"] = "515151 - made up"
        warning, _ = self.press_fill(("internal", "external"))
        self.assertNotIn("請先綁定視窗", [call.args[1] for call in warning.call_args_list])

    def test_a_side_with_no_window_on_this_computer_is_not_asked(self):
        for chosen in (gui.SIDE_OTHER, gui.SIDE_NONE):
            self.w.external_platform.setCurrentText(chosen)
            self.qtapp.processEvents()
            self.assertNotIn("場外", self.w._unbound_window_reason(("internal", "external")))

    def test_sync_is_told_the_same(self):
        with patch.object(gui.QMessageBox, "warning") as warning, patch("threading.Thread") as thread:
            self.w.sync_external_sl_tp()
        self.assertEqual(warning.call_args.args[1], "請先綁定視窗")
        self.assertIn("場外 MT5 還沒綁定視窗", warning.call_args.args[2])
        thread.assert_not_called()
        self.assertFalse(self.w._fill_task_lock.locked())

    def test_a_file_edited_by_hand_does_not_break_the_check(self):
        for broken in (None, "abc", [], {"window_bound": "yes"}, {"window_title": {"internal": "x"}, "account_number": 5}):
            with self.subTest(broken=broken):
                page = NS(store=NS(data={"platforms": {"cTrader": broken}}))
                gui.TradingHelperApp._window_role_is_bound(page, "cTrader", "internal")       # no error
                gui.TradingHelperApp._unbound_window_reason(page, ["internal"], {"internal": "cTrader"})


def answering(*numbers):
    """Stand-ins for what the platform itself answers (its account text)."""
    nodes = [NS(window_text=lambda n=n: n, is_visible=lambda: True,
                element_info=NS(automation_id="CTraderAccountNumberTextBlock_AId")) for n in numbers]
    return (patch.object(automation_mod, "fresh_controls", lambda *a, **k: nodes),
            patch("pywinauto.Desktop", lambda **k: NS(window=lambda **kw: object())))


class AccountCheckTests(unittest.TestCase):
    """Bound to an account, but 「帳號數字位置」 not calibrated: the fill did
    not check the account at all (the binding itself had read it without
    that point). And after 「帳號不符」, switching back was not seen for a
    minute."""

    def setUp(self):
        from trading_helper import windows as win_mod
        for seen in (port_mod._RECENT_CTRADER, win_mod._DISPLAY_ACCOUNT_CACHE):
            seen.clear()
            self.addCleanup(seen.clear)
        self.calls = []
        auto = automation_mod.PlatformAutomation.__new__(automation_mod.PlatformAutomation)
        auto.windows = WindowController.__new__(WindowController)
        auto.windows.focus = lambda w: self.calls.append(("focus", w.handle)) or w
        auto.windows.read_account_number = lambda *a, **k: self.calls.append("point read") or "111111"
        auto.emergency = NS(guard=lambda: None)
        auto.log = lambda text: self.calls.append(text)
        self.auto = auto
        self.window = NS(handle=41, title="made up - cTrader")
        self.profile = {"account_number": {"internal": "111111"}, "points": {}}      # no 帳號數字位置

    def check(self, *shown):
        first, second = answering(*shown)
        with first, second:
            self.auto._verify_ctrader_account("cTrader", self.profile, "internal", self.window)

    def test_without_the_point_another_account_is_refused(self):
        with self.assertRaises(AutomationError) as raised:
            self.check("222222")
        said = str(raised.exception)
        self.assertIn("場內 cTrader 帳號不符：目前偵測到 222222，綁定帳號是 111111。", said)
        self.assertIn("請在 cTrader 換回 111111", said)
        self.assertIn("到「編輯」重新綁定場內視窗", said)
        self.assertNotIn("point read", self.calls)
        self.assertEqual(port_mod.recent_ctrader(41, "account"), "222222")

    def test_without_the_point_the_bound_account_passes(self):
        self.check("111111")
        self.assertIn("已確認場內 cTrader 帳號：111111", self.calls)

    def test_nothing_to_read_it_with_goes_on_as_before(self):
        self.check()                                   # the platform gives no answer, no point
        self.assertEqual(self.calls, [])
        self.assertIsNone(port_mod.recent_ctrader(41, "account"))

    def test_with_the_point_it_is_read_there_when_the_platform_does_not_answer(self):
        self.profile["points"]["account_number"] = {"x": 1}
        self.check()
        self.assertEqual(self.calls, ["point read", "已確認場內 cTrader 帳號：111111"])

    def test_two_account_texts_stop_it(self):
        with self.assertRaises(AutomationError) as raised:
            self.check("111111", "222222")
        self.assertIn("帳號欄位不唯一", str(raised.exception))

    def test_no_bound_account_is_not_checked(self):
        self.profile["account_number"]["internal"] = ""
        self.check("222222")
        self.assertEqual(self.calls, [])

    def front_first(self, *shown):
        first, second = answering(*shown)
        with first, second:
            return self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)

    def test_switched_back_is_seen_at_once(self):
        port_mod.remember_ctrader(41, account="222222")          # refused a moment ago
        self.front_first("111111")                               # the person switched it back
        self.assertEqual(self.calls, [("focus", 41)])
        self.assertEqual(port_mod.recent_ctrader(41, "account"), "111111")

    def test_still_another_account_is_refused_with_what_it_shows_now(self):
        port_mod.remember_ctrader(41, account="222222")
        with self.assertRaises(AutomationError) as raised:
            self.front_first("333333")
        self.assertIn("目前偵測到 333333，綁定帳號是 111111", str(raised.exception))
        self.assertEqual(self.calls, [])                         # not brought to the front

    def test_nothing_to_read_it_with_keeps_the_refusal(self):
        port_mod.remember_ctrader(41, account="222222")
        with self.assertRaises(AutomationError) as raised:
            self.front_first()
        self.assertIn("目前偵測到 222222", str(raised.exception))
        self.assertEqual(self.calls, [])


class ProfileSetupWindowTests(WindowCase):
    """綁定視窗 stayed open over 「建立方案」 and 「刪除方案」 and silently
    became the other 方案's; 「測試」 follows the test rules without a word."""

    def open_panels(self):
        binding, calibration = MagicMock(), MagicMock()
        self.w._window_binding_dialog, self.w._calibration_window = binding, calibration
        return binding, calibration

    def test_a_new_profile_closes_them(self):
        binding, calibration = self.open_panels()
        with patch.object(gui, "themed_input_text", return_value=("第二個方案", True)):
            self.w.create_profile()
        binding.close.assert_called_once()
        calibration.reject.assert_called_once()
        self.assertIsNone(self.w._window_binding_dialog)
        self.assertIsNone(self.w._calibration_window)

    def test_a_cancelled_name_leaves_them(self):
        binding, _ = self.open_panels()
        with patch.object(gui, "themed_input_text", return_value=("", False)):
            self.w.create_profile()
        binding.close.assert_not_called()
        self.w._window_binding_dialog = self.w._calibration_window = None

    def test_a_deleted_profile_closes_them(self):
        with patch.object(gui, "themed_input_text", return_value=("第二個方案", True)):
            self.w.create_profile()
        binding, _ = self.open_panels()
        with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.Yes), \
             patch.object(self.w, "read_sheet"):
            self.w.delete_profile()
        binding.close.assert_called_once()
        self.assertNotIn("第二個方案", self.w.profiles.names())

    def test_a_test_name_says_what_it_means(self):
        with patch.object(self.w, "_flash_with_phone") as told:
            with patch.object(gui, "themed_input_text", return_value=("一般方案", True)):
                self.w.create_profile()
            told.assert_not_called()
            with patch.object(gui, "themed_input_text", return_value=("測試", True)):
                self.w.create_profile()
            self.assertIn("「測試」是測試用方案", told.call_args.args[0])
            self.assertIn("不寫回試算表", told.call_args.args[0])
            told.reset_mock()
            with patch.object(gui, "themed_input_text", return_value=("測試2", True)):
                self.w.rename_profile()
            self.assertIn("「測試2」是測試用方案", told.call_args.args[0])
            told.reset_mock()
            with patch.object(gui, "themed_input_text", return_value=("測試用的方案", True)):     # an ordinary name
                self.w.rename_profile()
            told.assert_not_called()

    def test_an_ampersand_in_a_name_is_shown(self):
        with patch.object(gui, "themed_input_text", return_value=("A&B 50k", True)):
            self.w.create_profile()
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("A&&B 50k", dialog.profile_checks["A&B 50k"].text())      # 「&&」 is drawn as 「&」


class PublishedLinkTests(WindowCase):
    def test_a_published_link_is_not_shown_as_a_good_one(self):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        field = dialog.sheet_fields["spreadsheet_url"]
        field.setText("https://docs.google.com/spreadsheets/d/e/2PACX-madeup/pubhtml?gid=0&single=true")
        dialog._update_gid_preview()
        self.assertIn("發布到網路", dialog.gid_preview.text())
        self.assertNotIn("網址指定工作表", dialog.gid_preview.text())
        field.setText("https://docs.google.com/spreadsheets/d/madeupkey/edit#gid=7")
        dialog._update_gid_preview()
        self.assertEqual(dialog.gid_preview.text(), "網址指定工作表（GID 7）")


class SmallThingsTests(unittest.TestCase):
    def test_the_timing_mark_is_on_the_re_entry(self):
        self.assertTrue(hasattr(AutoEntryWorkflow.run_single_leg_test, "__wrapped__"))
        self.assertFalse(hasattr(AutoEntryWorkflow._send_key_presses, "__wrapped__"))

    def test_a_name_that_cannot_be_looked_up_is_a_network_matter(self):
        for error in (socket.gaierror(11001, "getaddrinfo failed"), __import__("ssl").SSLError("handshake")):
            self.assertIn("連不上 Google", sheets.open_failure_text(error))

    def test_a_chinese_full_stop_is_a_decimal_point(self):
        self.assertEqual(gui.halfwidth_number_text("１２。５"), "12.5")
        self.assertEqual(gui.halfwidth_number_text("12﹒5"), "12.5")

    def test_both_direction_keys_of_ctrader_are_named_alike(self):
        names = dict(gui.CALIBRATION_TARGETS["cTrader"])
        self.assertEqual(names["buy_button"].replace("買入", ""), names["sell_button"].replace("賣出", ""))
