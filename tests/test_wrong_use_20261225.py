"""Found by simulating a user who does things the wrong way (2026-12-25):
turning the wheel over a list, clicking the wrong window when binding or
calibrating, closing a question with the X, typing something that is not a
number. A refusal here must leave everything as it was: nothing written,
nothing saved, nothing started. Everything is offline, with made-up windows."""
import contextlib
import inspect
import json
import tempfile
import threading
import time
import unittest
import unittest.mock
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QModelIndex, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QPushButton, QStatusBar

from trading_helper import close_selection, entry_status_report, gui, remote_mobile, sheets, ui_theme
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, Position, RecoveryRequired
from trading_helper.config import ProfileStore
from trading_helper.windows import AutomationError, EmergencyStopped

import test_auto_entry_state_machine as machine      # its made-up platform and trade
import test_compact_followup_controls as fixtures    # its window, not its tests: the class is not named here
from test_fill_workflow_guards import sample


def turn_wheel(widget, notches=-1):
    at = QPointF(widget.width() / 2, widget.height() / 2)
    event = QWheelEvent(at, QPointF(widget.mapToGlobal(QPoint(int(at.x()), int(at.y())))), QPoint(0, 0),
                        QPoint(0, 120 * notches), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


class WindowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.CompactFollowUpControlsTests.setUp(self)
        self.addCleanup(lambda: fixtures.CompactFollowUpControlsTests.tearDown(self))

    def saved(self):
        """What is on disk for the open 方案."""
        return json.loads(self.w.profiles.path.read_text("utf-8"))["profiles"][self.w.profiles.active_name]

    def use(self, item):
        self.w.instruction = item
        self.w._show_instruction(item)


class WheelTests(WindowCase):
    """A wheel turned with the pointer resting on a closed list changed it:
    階段 and 商品 were written to the sheet, the platforms were saved."""

    def lists(self, root):
        return [box for box in root.findChildren(QComboBox) if box.count() > 1]

    def test_the_wheel_changes_no_list_of_the_main_window(self):
        self.use(sample())
        boxes = self.lists(self.w)
        self.assertGreaterEqual(len(boxes), 3)       # 階段, and the platform of each side
        before = [box.currentIndex() for box in boxes]
        disk = self.saved()
        with patch.object(self.w, "_write_trade_parameter_values") as write, \
             patch.object(self.w, "switch_profile") as switch:
            for box in boxes:
                for notches in (-1, 1, -3):
                    turn_wheel(box, notches)
            self.qtapp.processEvents()
        self.assertEqual([box.currentIndex() for box in boxes], before)
        write.assert_not_called()
        switch.assert_not_called()
        self.assertEqual(self.saved(), disk)

    def test_the_wheel_changes_no_list_of_the_settings_windows(self):
        for dialog in (gui.SettingsDialog(self.w), gui.RestCloseSettingsDialog(self.w)):
            self.addCleanup(dialog.deleteLater)
            for box in self.lists(dialog):
                with self.subTest(dialog=type(dialog).__name__, box=box.objectName()):
                    before = box.currentIndex()
                    turn_wheel(box, -1)
                    turn_wheel(box, 1)
                    self.assertEqual(box.currentIndex(), before)

    def test_the_wheel_changes_no_list_of_the_side_panel(self):
        no_network = patch("trading_helper.calendar_events.EconomicCalendar.refresh")
        no_network.start()
        self.addCleanup(no_network.stop)
        self.use(sample())
        self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        panel = self.w.side_panel
        panel.sync_from_main()
        boxes = self.lists(panel)
        self.assertTrue(boxes)
        for box in boxes:
            with self.subTest(box=box.objectName()):
                before = box.currentIndex()
                turn_wheel(box, -1)
                self.assertEqual(box.currentIndex(), before)


class SheetSettingTests(WindowCase):
    """The link was changed and saved: the page went on showing - and 填入
    would have used - the numbers of the sheet that was set before."""

    def open_with(self, change):
        class Dialog:
            def __init__(self, app):
                self.app = app

            def exec(self):
                change(self.app.store.data["sheet"])
                return QDialog.Accepted

        with patch.object(gui, "SettingsDialog", Dialog), patch.object(self.w, "read_sheet") as read:
            self.w.open_settings()
        return read

    def test_another_sheet_drops_what_was_loaded_and_reads_again(self):
        for field, value in (("spreadsheet_url", "https://docs.google.com/spreadsheets/d/other/edit#gid=1"),
                             ("service_account_file", "other-key.json"),
                             ("worksheet", "another tab")):
            with self.subTest(field=field):
                self.use(sample())
                self.w.sheet_instruction = sample()
                self.w._fill_waiting_for_sheet = {"sheet_ready": False}
                self.assertNotEqual({label.text() for label in self.w.data_labels.values()}, {"-"})
                read = self.open_with(lambda sheet: sheet.__setitem__(field, value))
                self.assertIsNone(self.w.instruction)
                self.assertIsNone(self.w._fill_waiting_for_sheet)
                # ... and off the screen: the new sheet may not be readable at all.
                self.assertIsNone(self.w.sheet_instruction)
                self.assertEqual({label.text() for label in self.w.data_labels.values()}, {"-"})
                self.assertEqual({entry.text() for entry in self.w.parameter_inputs.values()}, {""})
                read.assert_called_once()
                with self.assertRaises(gui.AutomationError):
                    self.w._require_instruction()

    def test_the_same_sheet_keeps_what_was_loaded(self):
        item = sample()
        self.w.instruction = item
        self.use(item)
        shown = {key: label.text() for key, label in self.w.data_labels.items()}
        read = self.open_with(lambda sheet: None)
        self.assertIs(self.w.instruction, item)
        self.assertEqual({key: label.text() for key, label in self.w.data_labels.items()}, shown)
        read.assert_not_called()

    def test_a_window_title_that_cannot_be_read_as_a_rule_is_not_saved(self):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        (platform, role), entry = next(iter(dialog.title_fields.items()))
        before = json.dumps(self.w.store.data["platforms"], sort_keys=True, default=str)
        entry.setText("([")
        with patch.object(gui.QMessageBox, "warning") as warning, patch.object(self.w, "save_config") as save:
            dialog.save()
        self.assertIn("寫法有誤，沒有儲存", warning.call_args.args[2])
        save.assert_not_called()
        self.assertEqual(json.dumps(self.w.store.data["platforms"], sort_keys=True, default=str), before)

    def test_a_changed_link_that_is_no_sheet_link_is_not_saved(self):
        for typed in ("abc", "https://example.com/sheet", "docs.google.com/document/d/x"):
            with self.subTest(typed=typed):
                dialog = gui.SettingsDialog(self.w)
                self.addCleanup(dialog.deleteLater)
                before = json.dumps(self.w.store.data["sheet"], sort_keys=True)
                dialog.sheet_fields["spreadsheet_url"].setText(typed)
                with patch.object(gui.QMessageBox, "warning") as warning, \
                     patch.object(self.w, "save_config") as save:
                    dialog.save()
                self.assertIn("不是 Google 試算表的網址", warning.call_args.args[2])
                save.assert_not_called()
                self.assertEqual(json.dumps(self.w.store.data["sheet"], sort_keys=True), before)
                self.assertNotEqual(dialog.result(), QDialog.Accepted)

    def test_a_changed_key_file_that_is_no_key_is_not_saved(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        wrong = Path(folder.name) / "notes.json"
        wrong.write_text("this is not a key", encoding="utf-8")
        for typed, said in ((str(Path(folder.name) / "missing.json"), "找不到這個金鑰檔"),
                            (str(wrong), "不是 Google 服務帳號的金鑰")):
            with self.subTest(said=said):
                dialog = gui.SettingsDialog(self.w)
                self.addCleanup(dialog.deleteLater)
                before = json.dumps(self.w.store.data["sheet"], sort_keys=True)
                dialog.sheet_fields["service_account_file"].setText(typed)
                with patch.object(gui.QMessageBox, "warning") as warning, \
                     patch.object(self.w, "save_config") as save:
                    dialog.save()
                self.assertIn(said, warning.call_args.args[2])
                save.assert_not_called()
                self.assertEqual(json.dumps(self.w.store.data["sheet"], sort_keys=True), before)

    def test_a_real_link_is_saved_as_before(self):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.sheet_fields["spreadsheet_url"].setText("https://docs.google.com/spreadsheets/d/made-up_1/edit?gid=77")
        with patch.object(gui.QMessageBox, "warning") as warning:
            dialog.save()
        warning.assert_not_called()
        self.assertEqual(self.w.store.data["sheet"]["gid"], "77")

    def test_plain_words_when_the_sheet_cannot_be_opened(self):
        class NoValidUrlKeyFound(Exception):
            pass

        class APIError(Exception):
            def __init__(self, status):
                self.response = SimpleNamespace(status_code=status)

        for error, said in ((FileNotFoundError(2, "No such file or directory"), "找不到 Google 金鑰檔"),
                            (json.JSONDecodeError("Expecting value", "", 0), "金鑰檔的內容不對"),
                            (ValueError("Service account info was not in the expected format"), "金鑰檔的內容不對"),
                            (NoValidUrlKeyFound(), "試算表網址不對"),
                            (APIError(404), "找不到這份試算表"),
                            (APIError(403), "沒有權限開這份試算表")):
            with self.subTest(said=said):
                text = sheets.open_failure_text(error)
                self.assertIn(said, text)
                self.assertIn("試算表設定", text)
                self.assertNotRegex(text, r"Errno|Expecting|expected format")
        self.assertEqual(sheets.open_failure_text(RuntimeError("something else")), "")

    def test_a_locked_key_file_and_a_quota_answer_are_not_called_a_sharing_problem(self):
        """Both were told 「把試算表分享給服務帳號」 (found by the independent check)."""
        locked = sheets.open_failure_text(PermissionError(13, "Permission denied", "made-up-key.json"))
        self.assertIn("金鑰檔打不開", locked)
        self.assertNotIn("分享", locked)
        # gspread's own answer to Google's 403 is a bare PermissionError: it
        # names no file, and was told as a key file that cannot be opened.
        not_shared = sheets.open_failure_text(PermissionError())
        self.assertIn("分享給金鑰檔裡的服務帳號", not_shared)
        self.assertNotIn("金鑰檔打不開", not_shared)
        for error in (ConnectionResetError(10054, "reset"), TimeoutError()):
            text = sheets.open_failure_text(error)
            self.assertIn("連不上 Google", text)
            self.assertNotIn("金鑰檔", text)
        self.assertEqual(sheets.open_failure_text(OSError(22, "Invalid argument")), "")     # shown as it stands

        class APIError(Exception):
            def __init__(self, status, text):
                super().__init__(text)
                self.response = SimpleNamespace(status_code=status)

        for error in (APIError(403, "Quota exceeded for quota metric 'Read requests'"),
                      APIError(429, "RESOURCE_EXHAUSTED"), APIError(403, "rateLimitExceeded")):
            text = sheets.open_failure_text(error)
            self.assertIn("等一分鐘", text)
            self.assertNotIn("分享", text)
        self.assertIn("分享給金鑰檔裡的服務帳號", sheets.open_failure_text(APIError(403, "The caller does not have permission")))


class BindingTests(WindowCase):
    """Any window was taken as the platform's window."""

    def choose(self, role, platform):
        (self.w.internal_platform if role == "internal" else self.w.external_platform).setCurrentText(platform)
        self.qtapp.processEvents()

    def bind(self, role, platform, title, account=None, program=""):
        self.choose(role, platform)
        self.w.bind_role_window(role)
        panel = self.w._window_binding_dialog
        self.addCleanup(panel.close)
        target = SimpleNamespace(handle=901, title=title)
        read = (patch.object(self.w.windows, "read_ctrader_account", return_value=account) if account
                else patch.object(self.w.windows, "read_ctrader_account", side_effect=gui.AutomationError("unreadable")))
        with patch.object(self.w.windows, "foreground_top_level_window", return_value=target), read, \
             patch.object(gui, "process_id_for_window", return_value=123), \
             patch.object(gui.platform_launch, "launch_info_for_pid", return_value=None), \
             patch.object(gui.platform_launch, "program_name", return_value=program), \
             patch.object(gui.time, "sleep", return_value=None), \
             patch.object(self.w, "_start", side_effect=lambda name, task, **kw: task()), \
             patch.object(self.w, "_wait_for_clicked_window", side_effect=lambda *a: target):
            panel.findChild(QPushButton, "windowBindingChangeButton").click()
            self.qtapp.processEvents()
        return panel.findChild(QLabel, "windowBindingResultLabel").text()

    def state(self, platform):
        data = self.w.store.data["platforms"][platform]
        return json.dumps({key: data.get(key) for key in ("window_title", "window_bound", "account_number", "launch")},
                          sort_keys=True, default=str)

    def test_a_window_that_is_not_the_platforms_main_window_is_refused(self):
        for platform, title in (("MT5", "未命名 - 記事本"), ("MT5", "小算盤"), ("MT5", "cTrader 5.12.11"),
                                ("MT5", "Order"), ("cTrader", "Modify position - cTrader"),
                                ("cTrader", "New Order - cTrader")):
            with self.subTest(platform=platform, title=title):
                self.choose("external", platform)
                before, disk = self.state(platform), self.saved()
                said = self.bind("external", platform, title)
                self.assertIn(f"不是 {platform} 的主視窗", said)
                self.assertIn("未更改原本的綁定", said)
                self.assertEqual(self.state(platform), before)
                self.assertEqual(self.saved(), disk)

    def test_another_program_titled_like_an_mt5_account_is_refused(self):
        """「2026 - 行事曆 - Google Chrome」 was bound as the MT5 of account 2026."""
        for program in ("chrome.exe", "explorer.exe", "ctrader.exe"):
            with self.subTest(program=program):
                self.choose("external", "MT5")
                before, disk = self.state("MT5"), self.saved()
                said = self.bind("external", "MT5", "2026 - 行事曆 - Google Chrome", program=program)
                self.assertIn(f"點到的不是 MT5，是別的程式（{program}", said)
                self.assertIn("未更改原本的綁定", said)
                self.assertEqual(self.state("MT5"), before)
                self.assertEqual(self.saved(), disk)

    def test_mt5_itself_and_a_program_that_cannot_be_told_are_taken(self):
        title = "424242 - Example-Demo: Demo Account - Hedge - [XAUUSD,M5]"
        for program in ("terminal64.exe", "terminal.exe", ""):       # "" = the query failed: not a reason to refuse
            with self.subTest(program=program):
                self.assertIn("已更改完成", self.bind("external", "MT5", title, program=program))
        # cTrader is told by its title as before, whatever the program is called.
        said = self.bind("internal", "cTrader", "cTrader 5.12.11", account="111111", program="some-broker.exe")
        self.assertIn("已更改完成", said)

    def test_the_platforms_main_window_is_taken(self):
        said = self.bind("external", "MT5", "424242 - Example-Demo: Demo Account - Hedge - [XAUUSD,M5]")
        self.assertIn("已更改完成", said)
        self.assertNotIn("\\", said)                       # the rule is shown the way a person reads it
        self.assertNotIn(".*", said)
        self.assertEqual(gui.readable_title_rule(r"424242.*Example\-Demo:\ Demo\ Account"),
                         "424242…Example-Demo: Demo Account")
        self.assertEqual(gui.readable_title_rule("cTrader"), "cTrader")
        # 「\s」 and 「\d」 mean something: they were shown as 「s」 and 「d」
        self.assertEqual(gui.readable_title_rule(r"^\s*424242\s*[-–].*Example\-Demo"), r"^\s*424242\s*[-–]…Example-Demo")
        self.assertTrue(self.w.store.data["platforms"]["MT5"]["window_bound"]["external"])
        said = self.bind("internal", "cTrader", "cTrader 5.12.11", account="111111")
        self.assertIn("已更改完成", said)
        self.assertEqual(self.w.store.data["platforms"]["cTrader"]["account_number"]["internal"], "111111")

    def test_the_same_account_on_both_sides_is_said_and_fill_both_is_refused(self):
        self.assertNotIn("同一個", self.bind("internal", "cTrader", "cTrader 5.12.11", account="111111"))
        said = self.bind("external", "cTrader", "cTrader 5.12.11", account="111111")
        self.assertIn("已更改完成", said)                  # not refused: two sides bound the wrong way round stay fixable
        self.assertIn("這個帳號跟場內綁的是同一個", said)
        self.assertEqual(self.w._same_account_both_sides(), "111111")
        self.use(sample())
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_start") as task, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(("internal", "external"))
        self.assertIn("場內和場外綁到同一個帳號（111111）", warning.call_args.args[2])
        for nothing in (question, start, task, write):
            nothing.assert_not_called()
        # Put right one side at a time: the other account on 場外, and it is two accounts again.
        self.assertNotIn("同一個", self.bind("external", "cTrader", "cTrader 5.12.11", account="222222"))
        self.assertEqual(self.w._same_account_both_sides(), "")

    def test_two_accounts_and_unknown_accounts_are_not_called_the_same(self):
        platforms = self.w.store.data["platforms"]
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("cTrader")
        for one, two in (("111111", "222222"), ("", ""), ("111111", "")):
            platforms["cTrader"]["account_number"] = {"internal": one, "external": two}
            self.assertEqual(self.w._same_account_both_sides(), "")
        self.w.internal_platform.setCurrentText("MT5")
        self.w.external_platform.setCurrentText("MT5")
        same = {"internal": r"424242.*Example\-Demo", "external": r"424242.*Example\-Demo"}
        platforms["MT5"]["window_title"] = dict(same)
        platforms["MT5"]["window_bound"] = {"internal": False, "external": False}
        self.assertEqual(self.w._same_account_both_sides(), "")       # a title nobody bound is no account
        platforms["MT5"]["window_bound"] = {"internal": True, "external": True}
        self.assertEqual(self.w._same_account_both_sides(), "424242")
        platforms["MT5"]["window_title"]["external"] = r"515151.*Example\-Demo"
        self.assertEqual(self.w._same_account_both_sides(), "")
        self.w.internal_platform.setCurrentText("cTrader")
        platforms["cTrader"]["account_number"] = {"internal": "424242", "external": "424242"}
        self.assertEqual(self.w._same_account_both_sides(), "")       # two different platforms


class CalibrationTests(WindowCase):
    def test_only_the_platforms_own_programs_count(self):
        windows = [SimpleNamespace(handle=1, title="cTrader 5.12.11"),
                   SimpleNamespace(handle=2, title="Example Broker - cTrader 5.12.11"),
                   SimpleNamespace(handle=3, title="Modify position - cTrader"),
                   SimpleNamespace(handle=4, title="424242 - Example-Demo: Demo Account - Hedge"),
                   SimpleNamespace(handle=5, title="未命名 - 記事本"),
                   SimpleNamespace(handle=6, title="GooeyTrade 5.4")]
        app = SimpleNamespace(windows=SimpleNamespace(list_windows=lambda: windows))
        with patch.object(gui, "process_id_for_window", side_effect=lambda handle: handle * 100):
            self.assertEqual(gui._platform_process_ids(app, "cTrader"), {100, 200, 600})
            self.assertEqual(gui._platform_process_ids(app, "MT5"), {400})
        app.windows.list_windows = lambda: windows[4:5]
        with patch.object(gui, "process_id_for_window", return_value=500):
            self.assertEqual(gui._platform_process_ids(app, "cTrader"), set())    # not open: nothing is refused for it

    def test_a_capture_refuses_other_programs_and_leaves_the_binding_alone(self):
        source = inspect.getsource(gui.CalibrationDialog.capture)
        self.assertIn("problem = capture_over_wrong_program(self.app, self.platform, active)", source)
        self.assertIn("raise AutomationError(problem)", source)
        # It used to fill in an empty binding, for both sides at once, with whatever window was under the pointer.
        self.assertNotIn('profile["window_title"]["internal"] = re.escape', source)
        self.assertNotIn('profile["window_title"]["external"] = re.escape', source)


class CaptureProgramTests(unittest.TestCase):
    """Which window under the pointer a calibration point is taken from."""
    WINDOWS = [SimpleNamespace(handle=1, title="Example Broker - cTrader 5.12.11"),
               SimpleNamespace(handle=2, title="424242 - Example-Demo: Demo Account - Hedge"),
               SimpleNamespace(handle=3, title="未命名 - 記事本"),
               SimpleNamespace(handle=4, title="Modify position - cTrader"),
               SimpleNamespace(handle=5, title="MetaTrader 5"),
               SimpleNamespace(handle=6, title="2026 - 檔案總管")]

    def refusal(self, platform, handle, own=999, windows=None):
        windows = self.WINDOWS if windows is None else windows
        app = SimpleNamespace(windows=SimpleNamespace(list_windows=lambda: windows))
        active = next(window for window in self.WINDOWS if window.handle == handle)
        with patch.object(gui, "process_id_for_window", side_effect=lambda h: h * 100), \
                patch.object(gui.os, "getpid", return_value=own):
            return gui.capture_over_wrong_program(app, platform, active)

    def test_the_platforms_own_windows_are_taken(self):
        self.assertEqual(self.refusal("cTrader", 1), "")
        self.assertEqual(self.refusal("cTrader", 4), "")           # its order window
        self.assertEqual(self.refusal("MT5", 2), "")

    def test_other_programs_and_this_program_are_not(self):
        self.assertIn("游標不在 cTrader 的視窗上（游標下是「未命名 - 記事本」）", self.refusal("cTrader", 3))
        self.assertIn("游標不在 cTrader 的視窗上", self.refusal("cTrader", 2))     # the other platform
        self.assertIn("游標不在 MT5 的視窗上", self.refusal("MT5", 1))
        self.assertIn("游標停在對沖小幫手上", self.refusal("cTrader", 1, own=100))

    def test_an_mt5_that_is_not_logged_in_is_still_mt5(self):
        """Its title has no account number; a folder named like one must not
        make LAB refuse the real MT5 (found by the independent check)."""
        only = [window for window in self.WINDOWS if window.handle in (5, 6)]
        self.assertEqual(self.refusal("MT5", 5, windows=only), "")
        self.assertEqual(self.refusal("BYBIT MT5", 5, windows=only), "")

    def test_nothing_is_saved_over_another_program_while_the_platform_is_not_open(self):
        """The point was saved over a notepad - and copied to every 方案."""
        only_notepad = self.WINDOWS[2:3]
        self.assertIn("找不到開著的 cTrader（游標下是「未命名 - 記事本」），沒有儲存", self.refusal("cTrader", 3, windows=only_notepad))
        self.assertIn("找不到開著的 MT5", self.refusal("MT5", 3, windows=only_notepad))
        self.assertIn("請先打開 BYBIT MT5", self.refusal("BYBIT MT5", 3, windows=only_notepad))

    def test_nothing_is_refused_while_the_platform_cannot_be_told(self):
        self.assertEqual(self.refusal("cTrader", 3, windows=[]), "")            # no window list at all
        app = SimpleNamespace(windows=SimpleNamespace(
            list_windows=lambda: (_ for _ in ()).throw(RuntimeError("no list"))))
        with patch.object(gui, "process_id_for_window", return_value=300), \
                patch.object(gui.os, "getpid", return_value=999):
            with self.assertRaises(RuntimeError):                               # as before: the capture itself says so
                gui.capture_over_wrong_program(app, "cTrader", self.WINDOWS[2])
        self.assertTrue(gui._platform_may_be_open(app, "cTrader"))
        # An MT5 that is not logged in is open: its own small windows are still taken.
        not_logged_in = [self.WINDOWS[4], SimpleNamespace(handle=7, title="Order")]
        app = SimpleNamespace(windows=SimpleNamespace(list_windows=lambda: not_logged_in))
        with patch.object(gui, "process_id_for_window", side_effect=lambda h: h * 100), \
                patch.object(gui.os, "getpid", return_value=999):
            self.assertEqual(gui.capture_over_wrong_program(app, "MT5", not_logged_in[1]), "")


class QuestionTests(WindowCase):
    """「預期 SL 與上次相同」 closed with the X went on as 「維持原值」: both
    orders were sent."""

    def test_a_question_with_a_cancel_button_answers_cancel_when_closed(self):
        seen = {}

        def closed(box):
            seen["texts"] = [button.text() for button in box._buttons]
            seen["refusing"] = [button.text() for button in box._reject_buttons]
            return 0

        with patch.object(gui.ThemedMessageBox, "exec", closed):
            answer = gui.QMessageBox.question(self.w, "t", "x", gui.QMessageBox.Yes | gui.QMessageBox.No,
                                              gui.QMessageBox.No, yes_text="調整並繼續", no_text="維持原值",
                                              cancel_text="取消")
        self.assertEqual(answer, gui.QMessageBox.Cancel)
        self.assertEqual(seen["texts"], ["調整並繼續", "維持原值", "取消"])
        self.assertEqual(seen["refusing"], ["取消"])                 # 「維持原值」 goes on: it is not a 「no」
        with patch.object(gui.ThemedMessageBox, "exec", lambda box: 0):
            self.assertEqual(gui.QMessageBox.question(self.w, "t", "x", gui.QMessageBox.Yes | gui.QMessageBox.No),
                             gui.QMessageBox.No)                    # without one: as before

        def keep(box):
            box._clicked_button = next(button for button in box._buttons if button.text() == "維持原值")
            return 0

        with patch.object(gui.ThemedMessageBox, "exec", keep):
            self.assertEqual(gui.QMessageBox.question(self.w, "t", "x", gui.QMessageBox.Yes | gui.QMessageBox.No,
                                                      yes_text="調整並繼續", no_text="維持原值", cancel_text="取消"),
                             gui.QMessageBox.No)

    def test_closing_the_repeated_stop_question_starts_nothing(self):
        item = replace(sample(), original_sl_points=Decimal("-12"), expected_sl_points=Decimal("-8.92"))
        self.use(item)
        for answer, starts in ((None, False), (item, True)):
            with self.subTest(answer="closed" if answer is None else "keep"):
                with patch.object(self.w, "_maybe_adjust_repeated_expected_sl", return_value=(answer, False)), \
                     patch.object(self.w, "_current_expected_sl_warning_values", return_value=None), \
                     patch.object(self.w, "_expected_sl_warning_values", return_value=None), \
                     patch.object(self.w, "_fill_calibration_missing", return_value=[]), \
                     patch.object(gui.ThemedMessageBox, "exec", lambda box: 0), \
                     patch.object(self.w, "_start_fill_worker") as start, \
                     patch.object(self.w, "_start") as task, \
                     patch.object(self.w, "_write_trade_parameter_values") as write:
                    self.w._launch_fill(("internal", "external"))
                self.assertEqual(start.called, starts)
                task.assert_not_called()
                write.assert_not_called()

    def test_the_question_itself_tells_cancel_from_keep(self):
        from test_repeated_expected_sl_prompt import RepeatedExpectedSlPromptTests as Prompt  # noqa: F401 (its setUp)
        case = Prompt("test_same_unmodified_value_asks_and_returns_approved_adjustment")
        case.setUp()
        self.addCleanup(case.doCleanups)
        with patch("trading_helper.gui.choose_repeat_adjustment", return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question", return_value=gui.QMessageBox.Cancel) as prompt:
            result = gui.TradingHelperApp._maybe_adjust_repeated_expected_sl(
                case.ui, case.item, roles=("internal", "external"), dirty=())
        self.assertEqual(result, (None, False))
        self.assertEqual(prompt.call_args.kwargs["cancel_text"], "取消")
        with patch("trading_helper.gui.choose_repeat_adjustment", return_value=Decimal("-9.12")), \
             patch("trading_helper.gui.QMessageBox.question", return_value=gui.QMessageBox.No):
            kept, changed = gui.TradingHelperApp._maybe_adjust_repeated_expected_sl(
                case.ui, case.item, roles=("internal", "external"), dirty=())
        self.assertIs(kept, case.item)
        self.assertFalse(changed)


class TypedNumberTests(WindowCase):
    """「nan」, 「inf」 and 「1e9」 are numbers to Decimal: they were written to
    the sheet as they stood."""

    def test_what_is_a_usable_number(self):
        refused = (("internal_balance", "nan"), ("internal_balance", "inf"), ("internal_balance", "-inf"),
                   ("internal_balance", "1e9"), ("internal_balance", "99999999999999999999999"),
                   ("internal_balance", "0"), ("internal_balance", "-0"), ("internal_balance", "-50000"),
                   ("daily_pnl", "nan"), ("daily_pnl", "-1e12"), ("expected_sl_points", "Infinity"),
                   ("internal_entry_price", "nan"), ("internal_entry_price", "0"), ("internal_entry_price", "-4100"))
        for key, text in refused:
            with self.subTest(key=key, text=text):
                self.assertTrue(gui.typed_number_problem(key, Decimal(text)))
        for key, text in (("internal_balance", "50000"), ("internal_balance", "1234567.89"), ("daily_pnl", "-50000"),
                          ("daily_pnl", "0"), ("expected_sl_points", "-6.81"), ("internal_entry_price", "4100.5"),
                          ("internal_entry_price", "104250.75")):
            with self.subTest(key=key, text=text):
                self.assertEqual(gui.typed_number_problem(key, Decimal(text)), "")
        self.assertEqual(gui.typed_number_problem("daily_pnl", None), "")

    def test_nothing_is_written_for_a_refused_number(self):
        self.use(sample())
        labels = {"internal_balance": "場內餘額", "daily_pnl": "每日獲利/虧損",
                  "expected_sl_combined": "預期止損點/%數", "internal_entry_price": "場內進場點位"}
        for key, typed in (("internal_balance", "nan"), ("internal_balance", "inf"), ("internal_balance", "1e9"),
                           ("internal_balance", "0"), ("internal_balance", "-50000"), ("internal_balance", "~nan"),
                           ("daily_pnl", "nan"), ("daily_pnl", "=+inf"), ("expected_sl_combined", "nan"),
                           ("expected_sl_combined", "-6 / inf"), ("internal_entry_price", "nan"),
                           ("internal_entry_price", "1e30")):
            with self.subTest(key=key, typed=typed):
                for entry in self.w.parameter_inputs.values():
                    entry.clear()
                self.w.parameter_inputs[key].setText(typed)
                with patch.object(gui.QMessageBox, "warning") as warning, \
                     patch.object(self.w, "_write_trade_parameter_values") as write:
                    self.w.update_all_trade_parameters()
                write.assert_not_called()
                warning.assert_called_once()
                self.assertIn(labels[key].split("/")[0][:4], warning.call_args.args[2])
                self.assertNotIn("decimal", warning.call_args.args[2])
                with self.assertRaises(gui.AutomationError):    # a fill does not take it either
                    self.w._instruction_with_parameter_overrides(self.w.instruction)

    def test_a_good_number_is_written_as_before(self):
        self.use(sample())
        for entry in self.w.parameter_inputs.values():
            entry.clear()
        self.w.parameter_inputs["daily_pnl"].setText("1,234.5")
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.update_all_trade_parameters()
        warning.assert_not_called()
        self.assertEqual(write.call_args.args[0]["daily_pnl"], "1234.5")

    def test_the_entry_price_boxes_refuse_what_is_not_a_number(self):
        self.w.entry_price_input.setText("nan")
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(self.w, "_write_internal_entry_price") as write:
            self.w.update_manual_entry_price()
        warning.assert_called_once()
        write.assert_not_called()

    def test_enter_in_a_number_box_updates_once(self):
        self.use(sample())
        self.w.switch_workspace("交易")
        entry = self.w.parameter_inputs["internal_balance"]
        entry.setFocus()
        entry.setText("abc")
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            QTest.keyClick(entry, Qt.Key_Return)
            self.qtapp.processEvents()
        self.assertEqual(warning.call_count, 1)        # it was two: the key went on to the window's own Enter
        write.assert_not_called()
        entry.setText("50123")
        with patch.object(self.w, "_write_trade_parameter_values") as write, \
             patch.object(self.w, "_notify_no_parameter_changes") as nothing_new:
            QTest.keyClick(entry, Qt.Key_Return)
            self.qtapp.processEvents()
        self.assertEqual(write.call_count, 1)
        nothing_new.assert_not_called()

    def test_no_status_bar_is_made_for_nothing_new(self):
        self.w._notify_no_parameter_changes()
        self.assertIsNone(self.w.findChild(QStatusBar))


class OneOperationTests(WindowCase):
    """Two 同步 started in the same instant both ran, and so did a 同步 with a
    fill: each clicking in the other's windows."""

    def test_a_sync_does_not_start_while_another_platform_operation_runs(self):
        self.assertTrue(self.w._fill_task_lock.acquire(blocking=False))     # as a running fill or sync holds it
        self.addCleanup(lambda: self.w._fill_task_lock.locked() and self.w._fill_task_lock.release())
        ran = []
        active = self.w._active_tasks
        for name in ("同步場外止盈止損", "同步到場外", "繪製 TradingView", "填入兩邊"):
            with self.subTest(name=name), patch.object(threading, "Thread") as thread:
                self.w._start(name, lambda: ran.append(name), restore_after=False)
                thread.assert_not_called()
        self.assertEqual(ran, [])
        self.assertEqual(self.w._active_tasks, active)
        self.assertTrue(self.w._fill_task_lock.locked())
        self.assertIn("平台操作還在進行", self.w.log_text.toPlainText())

    def test_a_sync_holds_the_lock_while_it_runs_and_gives_it_back(self):
        import trading_helper.mouse_guard as mouse_guard
        held = []
        with patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "operation_busy", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "platforms_on_top", lambda *a, **k: contextlib.nullcontext()):
            self.w._start("同步場外止盈止損", lambda: held.append(self.w._fill_task_lock.locked()),
                          restore_after=False)
            deadline = time.monotonic() + 5
            while (not held or self.w._active_tasks) and time.monotonic() < deadline:
                self.qtapp.processEvents()
                time.sleep(0.01)
        self.assertEqual(held, [True])
        self.assertFalse(self.w._fill_task_lock.locked())
        self.assertEqual(self.w._active_tasks, 0)

    def test_a_sync_without_sheet_values_says_so_before_the_window_is_put_away(self):
        self.w.instruction = None
        for press in (self.w.sync_external_sl_tp, lambda: self.w.sync_external_sl_tp_with_entry_price(Decimal("4100"))):
            with patch.object(gui.QMessageBox, "warning") as warning, patch.object(self.w, "_start") as start:
                press()
            self.assertIn("請先讀取 Google 試算表", warning.call_args.args[2])
            start.assert_not_called()
        self.use(sample())
        with patch.object(gui.QMessageBox, "warning") as warning, patch.object(self.w, "_start") as start:
            self.w.sync_external_sl_tp()
        warning.assert_not_called()
        self.assertEqual(start.call_args.args[0], "同步場外止盈止損")

    def test_a_fill_waits_while_the_balance_is_read_again_after_a_close(self):
        self.use(sample())
        self.w.parameter_inputs["internal_balance"].setText("~")     # what LAB itself puts there meanwhile
        self.w._close_balance_retry_pending = True
        with patch.object(gui.QMessageBox, "information") as told, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(("internal", "external"))
        self.assertEqual(told.call_args.args[1], "正在讀取餘額")
        for nothing in (question, start, write):      # it asked to write 「~」 back, then said it is no number
            nothing.assert_not_called()
        with patch.object(self.w, "read_internal_balance") as read:
            self.w._retry_close_balance_read()
        read.assert_called_once_with("auto")
        self.assertFalse(self.w._close_balance_retry_pending)


class AutoEntryCalibrationTests(WindowCase):
    """自動進場 on and the send key never calibrated: both forms were filled
    first, then it stopped as 「進場結果待確認」 naming order_submit_button."""

    ROLES = ("internal", "external")
    CHOSEN = {"internal": "cTrader", "external": "MT5"}

    def setUp(self):
        super().setUp()
        point = dict(x_px=10, y_px=10, window_width=800, window_height=600)
        self.platforms = self.w.store.data["platforms"]
        for name in ("cTrader", "MT5"):
            self.platforms[name]["points"] = {key: dict(point) for key, _ in gui.CALIBRATION_TARGETS[name]}
        self.item = sample()
        self.tick(self.w.auto_entry_on_fill_both, True)
        self.tick(self.w.auto_sync_sl_tp_after_entry, True)

    def tick(self, box, on):
        box.blockSignals(True)       # the tick alone: not the 「啟用？」 question
        box.setChecked(on)
        box.blockSignals(False)

    def missing(self, roles=ROLES, chosen=None):
        return self.w._calibration_missing_before_fill(roles, chosen or self.CHOSEN, self.item)

    def test_the_page_and_the_check_before_send_use_one_list(self):
        from trading_helper import demo_broker_port as port
        self.assertEqual(port.auto_entry_points_needed("cTrader", "BUY", False),
                         ["lot_input", "sl_input", "tp_input", "order_submit_button"])
        self.assertEqual(port.auto_entry_points_needed("MT5", "BUY", False)[-1], "order_submit_buy")
        self.assertEqual(port.auto_entry_points_needed("BYBIT MT5", "SELL", True),
                         ["lot_input", "sl_input", "tp_input", "order_submit_sell", "position_order_row",
                          "position_sl_input", "position_tp_input", "position_modify_confirm"])
        check = inspect.getsource(port.DemoUiBrokerPort.validate_auto_entry_capabilities)
        self.assertIn("auto_entry_points_needed(platform,direction,needs_modify)", check)
        self.assertIn("calibration_point_usable(point)", check)
        good = dict(x_px=0, y_px=3.5, window_width=800, window_height=600)
        self.assertTrue(port.calibration_point_usable(good))
        for bad in (None, {}, "x", dict(good, window_width=0), dict(good, x_px=-1), dict(good, y_px="3"),
                    {key: value for key, value in good.items() if key != "window_height"}):
            self.assertFalse(port.calibration_point_usable(bad))

    def test_everything_calibrated_is_not_stopped(self):
        self.assertEqual(self.missing(), [])

    def test_what_entering_needs_is_named_in_plain_words(self):
        del self.platforms["cTrader"]["points"]["order_submit_button"]
        self.platforms["MT5"]["points"]["position_modify_confirm"] = {"x_px": 5}     # saved, but not whole
        self.assertEqual(self.missing(), ["場內 cTrader：確認進場送單鍵（自動進場要用）",
                                          "場外 MT5：套用持倉 SL／TP（自動進場要用）"])
        self.tick(self.w.auto_sync_sl_tp_after_entry, False)       # no 同步: 場外 is not modified
        self.assertEqual(self.missing(), ["場內 cTrader：確認進場送單鍵（自動進場要用）"])
        self.tick(self.w.auto_entry_on_fill_both, False)           # only filling: as before
        self.assertEqual(self.missing(), [])

    def test_one_side_alone(self):
        del self.platforms["cTrader"]["points"]["order_submit_button"]
        del self.platforms["cTrader"]["points"]["position_modify_confirm"]
        for mode in ("none", "other"):
            self.assertEqual(self.missing(("internal",), {"internal": "cTrader", "single_mode": mode}),
                             ["場內 cTrader：確認進場送單鍵（自動進場要用）"])
        self.assertEqual(self.missing(("internal",), {"internal": "cTrader"}), [])     # 「填入場內」 only fills

    def test_nothing_is_filled_or_written_when_it_is_missing(self):
        del self.platforms["cTrader"]["points"]["order_submit_button"]
        self.use(self.item)
        with patch.object(self.w, "_maybe_adjust_repeated_expected_sl", return_value=(self.item, False)), \
             patch.object(self.w, "_current_expected_sl_warning_values", return_value=None), \
             patch.object(self.w, "_expected_sl_warning_values", return_value=None), \
             patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_start") as task, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(self.ROLES)
        self.assertEqual(warning.call_args.args[1], "請先校準必要按鈕")
        self.assertIn("場內 cTrader：確認進場送單鍵（自動進場要用）", warning.call_args.args[2])
        self.assertNotIn("order_submit_button", warning.call_args.args[2])
        for nothing in (start, task, write):
            nothing.assert_not_called()


class StoppedBeforeSendTests(unittest.TestCase):
    """Esc after the checks, before the first send key: the result said
    「進場結果待確認…可能有單邊持倉」, and the next try asked for both
    brokers' histories - though no send key had been clicked."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = AutoEntryJournal(Path(folder.name) / "journal.json")
        self.port = machine.FakeBrokerPort()
        self.stop_once_prepared = False
        self.flow = AutoEntryWorkflow(self.port, self.journal, self.guard, lambda text: None)

    def guard(self):
        key = getattr(self.flow, "last_key", None)
        if self.stop_once_prepared and key and self.journal.status(key) == "prepared":
            raise EmergencyStopped("緊急停止目前生效中。")

    def enter(self, **options):
        return self.flow.run(machine.instruction(), "cTrader", "MT5", "A", "https://docs.google.com/a",
                             sync_sl_tp=True, draw_tv=False, **options)

    def sends(self):
        return [event for event in self.port.events if event[0] == "submit"]

    def test_a_stop_before_the_first_send_is_recorded_and_said_as_nothing_sent(self):
        for options in ({}, {"fast_pair": True}):
            with self.subTest(**options):
                self.port.events.clear()
                self.stop_once_prepared = True
                with self.assertRaises(EmergencyStopped):      # the stop itself, not 「可能有單邊持倉」
                    self.enter(**options)
                self.assertEqual(self.sends(), [])
                self.assertTrue(self.flow.sent_nothing)
                entry = self.journal.entry(self.flow.last_key)
                self.assertEqual(entry["status"], "pre_submit_aborted")
                self.assertTrue(AutoEntryWorkflow.retryable_duplicate(entry))     # no brokers' histories asked for
                self.journal.path.unlink()                    # the next case starts clean

    def test_after_a_send_it_is_still_the_uncertain_case(self):
        for options in ({}, {"fast_pair": True}):
            with self.subTest(**options):
                self.port.events.clear()
                self.port.fail_submit = "internal"
                with self.assertRaises(RecoveryRequired) as raised:
                    self.enter(**options)
                self.assertIn("可能有單邊持倉", str(raised.exception))
                self.assertEqual(self.sends(), [("submit", "internal")])
                self.assertFalse(self.flow.sent_nothing)
                entry = self.journal.entry(self.flow.last_key)
                self.assertEqual(entry["status"], "attention_required")
                self.assertFalse(AutoEntryWorkflow.retryable_duplicate(entry))
                self.journal.path.unlink()

    def counting(self, **settings):
        """A port that says, as the real one does, how often it was about to
        press a send key - counted before the press."""
        class Counting(machine.FakeBrokerPort):
            click_attempts = 0
            stop_in_own_check = None             # the side whose own last check is interrupted

            def submit_once(self, platform, role, direction, lot, key, submit_deadline=None, before_click=None):
                if self.stop_in_own_check == role:
                    raise EmergencyStopped("緊急停止目前生效中。")
                self.click_attempts += 1
                self.events.append(("submit", role))
                if self.fail_submit == role:
                    raise AutomationError("broker timeout after possible fill")

        self.port = Counting()
        for name, value in settings.items():
            setattr(self.port, name, value)
        self.flow = AutoEntryWorkflow(self.port, self.journal, self.guard, lambda text: None)

    def test_a_stop_in_the_ports_own_last_check_of_the_first_order_has_sent_nothing(self):
        """「進場結果待確認…可能有單邊持倉」 and the next 填入 blocked by
        「發現上次進場紀錄」, though no key had been pressed (2026-12-25)."""
        for options in ({}, {"fast_pair": True}):
            with self.subTest(**options):
                self.counting(stop_in_own_check="internal")
                with self.assertRaises(EmergencyStopped):
                    self.enter(**options)
                self.assertEqual(self.sends(), [])
                self.assertEqual(self.port.click_attempts, 0)
                self.assertTrue(self.flow.sent_nothing)
                entry = self.journal.entry(self.flow.last_key)
                self.assertEqual(entry["status"], "pre_submit_aborted")
                self.assertTrue(AutoEntryWorkflow.retryable_duplicate(entry))
                self.journal.path.unlink()

    def test_after_any_press_it_stays_the_uncertain_case(self):
        cases = (dict(fail_submit="internal"),                 # pressed, then the platform did not answer
                 dict(stop_in_own_check="external"))           # 場內 was pressed; 場外's own check stopped
        for settings in cases:
            for options in ({}, {"fast_pair": True}):
                with self.subTest(**settings, **options):
                    self.counting(**settings)
                    with self.assertRaises(RecoveryRequired):
                        self.enter(**options)
                    self.assertEqual(self.sends(), [("submit", "internal")])
                    self.assertFalse(self.flow.sent_nothing)
                    entry = self.journal.entry(self.flow.last_key)
                    self.assertNotEqual(entry["status"], "pre_submit_aborted")
                    self.assertFalse(AutoEntryWorkflow.retryable_duplicate(entry))
                    self.journal.path.unlink()

    def test_a_port_that_does_not_say_is_never_taken_for_no_press(self):
        """No count, a count that is no number: as before, the uncertain case."""
        for count in ("absent", None, True, "0"):
            with self.subTest(count=count):
                self.counting(stop_in_own_check="internal")
                if count == "absent":
                    type(self.port).click_attempts = property(lambda port: (_ for _ in ()).throw(AttributeError()))
                else:
                    self.port.click_attempts = count
                with self.assertRaises(RecoveryRequired):
                    self.enter()
                self.assertFalse(self.flow.sent_nothing)
                self.assertEqual(self.journal.entry(self.flow.last_key)["status"], "attention_required")
                self.journal.path.unlink()

    def test_a_position_in_an_account_is_never_called_no_press(self):
        self.counting(stop_in_own_check="internal")
        real_snapshot = self.port.snapshot_positions
        self.flow.account_had_positions = False

        def note_then_flag(platform, role):
            result = real_snapshot(platform, role)
            return result

        self.port.snapshot_positions = note_then_flag
        original = self.port.submit_once

        def flagged(*args, **kwargs):
            self.flow.account_had_positions = True        # as run() sets it when an account held one
            return original(*args, **kwargs)

        self.port.submit_once = flagged
        with self.assertRaises(RecoveryRequired):
            self.enter()
        self.assertFalse(self.flow.sent_nothing)
        self.assertEqual(self.journal.entry(self.flow.last_key)["status"], "attention_required")

    def test_a_check_that_fails_before_the_entry_is_prepared_has_sent_nothing_either(self):
        self.port.bad_form = True
        with self.assertRaises(AutomationError):
            self.enter()
        self.assertEqual(self.sends(), [])
        self.assertFalse(self.flow.journal_current_attempt)     # what the page reads for this case

    def report(self, entry=None, reason="緊急停止目前生效中。", **options):
        return entry_status_report.build_entry_status_report(
            entry, success=False, sync_requested=True, tv_requested=False, reason=reason,
            internal_platform="cTrader", external_platform="MT5", **options)

    def test_the_receipt_and_the_phone_say_nothing_was_sent(self):
        report = self.report(nothing_sent=True)
        self.assertEqual(report["title"], "沒有進場")
        self.assertEqual(report["message"], "這次沒有送出任何訂單。\n原因：已按下停止。")
        self.assertNotIn("兩邊都沒有", report["message"])       # says nothing about what is open
        self.assertIsNone(report["single_confirmed_role"])
        self.assertEqual(entry_status_report.entry_push(None, report, sync_requested=True),
                         dict(title="沒有進場", body="已按下停止，沒有送出訂單"))
        other = self.report(reason="場內 cTrader：已有持倉。", nothing_sent=True)
        self.assertIn("原因：場內 cTrader：已有持倉。", other["message"])
        self.assertNotIn("核對兩邊", other["message"])
        self.assertEqual(entry_status_report.entry_push(None, other, sync_requested=True)["body"],
                         "這次沒有送出任何訂單 · 原因請看 LAB")

    def test_it_is_only_said_when_no_side_is_known_to_be_in(self):
        plain = self.report()
        self.assertEqual(plain["title"], "進場結果待確認")           # not known: as before
        self.assertIn("請核對兩邊目前持倉", plain["message"])
        self.assertNotIn("nothing_sent", plain)
        one_side = self.report({"confirmed_legs": {"internal": "T-1"}}, nothing_sent=True)
        self.assertNotEqual(one_side["title"], "沒有進場")           # a side that is in is never talked away
        self.assertEqual(one_side["single_confirmed_role"], "internal")
        self.assertNotEqual(entry_status_report.entry_push({"confirmed_legs": {"internal": "T-1"}},
                                                           dict(one_side, nothing_sent=True),
                                                           sync_requested=True)["title"], "沒有進場")

    def test_the_page_passes_on_only_what_the_entry_itself_knows(self):
        source = inspect.getsource(gui.TradingHelperApp._auto_entry_after_fill_both_pending)
        self.assertIn('not getattr(flow, "journal_current_attempt", False)', source)
        self.assertIn('getattr(flow, "sent_nothing", False)', source)
        self.assertIn("not success and not test_scenario", source)
        self.assertIn("nothing_sent=nothing_sent", source)


class OpenPositionNotTalkedAwayTests(unittest.TestCase):
    """「沒有進場」 is said of an attempt that sent nothing - but never while a
    position may be open: an account read with a position in it, or an
    earlier attempt whose end is unknown, keeps 「請核對兩邊目前持倉」
    (found by the independent check, 2026-12-25)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.port = machine.FakeBrokerPort()
        self.result = unittest.mock.MagicMock()
        self.page = SimpleNamespace(
            emergency=SimpleNamespace(guard=lambda: None),
            profiles=SimpleNamespace(active_name="A"),
            store=SimpleNamespace(data={"sheet": {"spreadsheet_url": "made-up-sheet"}}),
            log=unittest.mock.MagicMock(), automation=unittest.mock.MagicMock(),
            signals=SimpleNamespace(auto_entry_result=self.result))

    def stop_at_the_first_read(self):
        """Esc while the first account is being read: what is open is not known."""
        def stopped(*args, **options):
            raise EmergencyStopped("緊急停止目前生效中。")
        self.port.snapshot_positions = stopped

    def enter(self, **options):
        with patch("trading_helper.gui.DemoUiBrokerPort", return_value=self.port), \
                patch("trading_helper.gui.APP_DIR", self.folder):
            return gui.TradingHelperApp._auto_entry_after_fill_both_pending(
                self.page, "cTrader", "MT5", machine.instruction(),
                sync_sl_tp=True, draw_tv=False, fast_pair=True, **options)

    def receipt(self):
        return self.result.emit.call_args.args[0]

    def sends(self):
        return [event for event in self.port.events if event[0] == "submit"]

    def held(self, role):
        item = machine.instruction()
        account = self.port.accounts[role]
        direction, lot = ((item.internal_direction, item.internal.lot) if role == "internal"
                          else (item.external_direction, item.external.lot))
        return (Position(ticket="OLD-" + role, account_id=account.account_id,
                         platform="cTrader" if role == "internal" else "MT5", symbol="XAUUSD",
                         direction=direction, volume=lot, entry_price=Decimal("4101.45")),)

    def unsettled_first_attempt(self):
        """Both send keys clicked, 場外 could not be confirmed."""
        self.port.fail_confirm = "external"
        with self.assertRaises(RecoveryRequired):
            self.enter()
        self.assertEqual(len(self.sends()), 2)
        self.assertNotEqual(self.receipt()["title"], "沒有進場")
        journal = AutoEntryJournal(self.folder / "demo_auto_entry_journal.json")
        key = AutoEntryWorkflow.fingerprint(
            "A", "made-up-sheet", (self.port.accounts["internal"], self.port.accounts["external"]),
            machine.instruction())
        entry = journal.entry(key)
        self.assertEqual(entry["status"], "attention_required")
        self.port.fail_confirm = None
        self.port.events.clear()
        self.result.reset_mock()
        return dict(duplicate_confirmation=(key, entry["status"], entry["time"], entry["details"]),
                    manual_reconciliation_confirmed=True)

    def assert_still_told_to_check(self):
        receipt = self.receipt()
        self.assertEqual(self.sends(), [])                      # this press sent nothing ...
        self.assertNotEqual(receipt["title"], "沒有進場")        # ... and still does not say 「沒有進場」
        self.assertNotIn("nothing_sent", receipt)
        self.assertIn("請核對兩邊目前持倉", receipt["message"])
        push = entry_status_report.entry_push(None, receipt, sync_requested=True)
        self.assertNotEqual(push["title"], "沒有進場")
        self.assertIn("核對兩邊", push["body"])

    def test_a_plain_press_with_a_position_in_one_account(self):
        self.port.open_positions["external"] = self.held("external")
        with self.assertRaises(AutomationError):
            self.enter()
        self.assert_still_told_to_check()

    def test_after_an_unsettled_attempt_with_one_side_still_open(self):
        again = self.unsettled_first_attempt()
        self.port.open_positions["internal"] = self.held("internal")
        with self.assertRaises(RecoveryRequired):
            self.enter(**again)
        self.assert_still_told_to_check()

    def test_after_an_unsettled_attempt_with_both_sides_open_and_one_unprotected(self):
        again = self.unsettled_first_attempt()
        self.port.open_positions["internal"] = self.held("internal")
        self.port.open_positions["external"] = self.held("external")      # no SL / TP on it
        with self.assertRaises(RecoveryRequired):
            self.enter(**again)
        self.assert_still_told_to_check()

    def test_after_an_unsettled_attempt_stopped_before_the_accounts_are_read(self):
        again = self.unsettled_first_attempt()
        self.stop_at_the_first_read()
        with self.assertRaises(EmergencyStopped):
            self.enter(**again)
        self.assert_still_told_to_check()

    def test_no_earlier_attempt_and_nothing_read_is_still_said_as_nothing_sent(self):
        self.stop_at_the_first_read()
        with self.assertRaises(EmergencyStopped):
            self.enter()
        receipt = self.receipt()
        self.assertEqual(self.sends(), [])
        self.assertEqual(receipt["title"], "沒有進場")
        self.assertEqual(receipt["message"], "這次沒有送出任何訂單。\n原因：已按下停止。")


class StopNoticeTests(WindowCase):
    """A fill stopped by Esc was silent: the window just came back."""

    def run_task(self, name, error):
        import trading_helper.mouse_guard as mouse_guard
        said = []
        self.w.signals.stopped_note.connect(said.append)
        self.addCleanup(lambda: self.w.signals.stopped_note.disconnect(said.append))

        def task():
            raise error

        with patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "operation_busy", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "platforms_on_top", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "flash_toast"):
            self.w._start(name, task, restore_after=False)
            deadline = time.monotonic() + 5
            while self.w._active_tasks and time.monotonic() < deadline:
                self.qtapp.processEvents()
                time.sleep(0.01)
            self.qtapp.processEvents()
        return said

    def test_a_stopped_fill_says_that_nothing_was_sent(self):
        for name in ("填入兩邊", "填入場內", "填入場外"):
            with self.subTest(name=name):
                self.assertEqual(self.run_task(name, EmergencyStopped("緊急停止目前生效中。")),
                                 ["已停止，沒有送出訂單。"])

    def test_not_when_the_entry_gave_its_own_result_or_for_other_operations(self):
        told = EmergencyStopped("緊急停止目前生效中。")
        told._auto_entry_result_emitted = True
        self.assertEqual(self.run_task("填入兩邊", told), [])
        for name in ("同步場外止盈止損", "倒數進場（場內）"):
            with self.subTest(name=name):
                self.assertEqual(self.run_task(name, EmergencyStopped("緊急停止目前生效中。")), [])

    def test_a_stopped_one_side_entry_says_it_only_when_no_send_key_was_pressed(self):
        """Esc during the countdown was silent too; it sends by itself, so
        only its own count of presses lets it be said."""
        stopped = lambda: EmergencyStopped("緊急停止目前生效中。")
        for presses, told in ((0, ["已停止，沒有送出訂單。"]), (1, []), (None, []), (False, []), ("0", [])):
            for name in ("倒數進場（場內）", "倒數進場（場外）"):
                with self.subTest(presses=presses, name=name):
                    self.w._single_entry_port = SimpleNamespace(click_attempts=presses)
                    self.assertEqual(self.run_task(name, stopped()), told)
        self.w._single_entry_port = SimpleNamespace(click_attempts=0)
        self.assertEqual(self.run_task("同步場外止盈止損", stopped()), [])     # no other operation


class SameNumberAgainTests(WindowCase):
    """50000 written to one account, then typed for the next one whose sheet
    says 49800: nothing was written, the box was emptied and only the bottom
    line said 「交易參數沒有新的修改」. The same after the sheet was changed
    somewhere else and read again."""

    def setUp(self):
        super().setUp()
        self.use(sample())
        self.written = []
        patcher = patch.object(self.w, "_write_trade_parameter_values",
                               side_effect=lambda values, label, **options: self.written.append(dict(values)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def finished(self, **values):
        """As a finished update leaves it: these numbers, for the sheet as read now."""
        self.w._parameter_write_last_signature = self.w._parameter_write_signature(values)
        self.w._parameter_write_last_context = self.w._trade_settings_context()

    def type_balance(self, text="50000"):
        self.w.parameter_inputs["internal_balance"].setText(text)
        self.w.update_all_trade_parameters()
        self.qtapp.processEvents()

    def test_the_same_number_for_the_same_sheet_is_not_written_twice(self):
        self.finished(internal_balance="50000")
        self.type_balance()
        self.assertEqual(self.written, [])

    def test_after_a_re_read_it_is_written(self):
        self.finished(internal_balance="50000")
        self.w._sheet_generation = getattr(self.w, "_sheet_generation", 0) + 1     # 重新讀取 / another 方案 read
        self.type_balance()
        self.assertEqual(self.written, [{"internal_balance": "50000"}])

    def test_for_another_profile_it_is_written(self):
        self.finished(internal_balance="50000")
        with patch.object(type(self.w.profiles), "active_name", "第二個帳號"):
            self.type_balance()
        self.assertEqual(self.written, [{"internal_balance": "50000"}])

    def test_numbers_remembered_without_their_sheet_never_stop_a_write(self):
        self.w._parameter_write_last_signature = self.w._parameter_write_signature({"internal_balance": "50000"})
        self.w._parameter_write_last_context = None
        self.type_balance()
        self.assertEqual(self.written, [{"internal_balance": "50000"}])

    def test_an_automatic_update_is_always_written(self):
        """After a close its 快訊 waits for the result: skipped, it stayed at 「更新中…」."""
        self.finished(internal_balance="50000")
        self.w._auto_parameter_update = True
        self.addCleanup(setattr, self.w, "_auto_parameter_update", False)
        self.type_balance()
        self.assertEqual(self.written, [{"internal_balance": "50000"}])

    def test_the_entry_price_follows_the_same_rule(self):
        value = {"internal_entry_price": "4100.5"}
        self.finished(**value)
        self.w._queue_internal_entry_price_write(Decimal("4100.5"))
        self.assertEqual(self.written, [])
        self.w._sheet_generation = getattr(self.w, "_sheet_generation", 0) + 1
        self.w._queue_internal_entry_price_write(Decimal("4100.5"))
        self.assertEqual(self.written, [value])

    def test_a_finished_update_remembers_which_sheet_it_was_for(self):
        source = inspect.getsource(gui.TradingHelperApp._write_trade_parameter_values)
        self.assertIn("written_for = self._trade_settings_context()", source)
        self.assertLess(source.index("written_for = self._trade_settings_context()"), source.index("def task()"))
        self.assertIn("self._parameter_write_last_context = written_for", source)


class RestClosedLaterTests(WindowCase):
    """兩邊平倉 got only 場內 (its balance was written and read back); the
    other side was closed by a later press. The 場內 balance was read again,
    was of course the same, and that was told as 「餘額尚未更新，請重新讀取」
    and then read every 10 s for 30 minutes - while the old 「只平到一邊」
    box stayed on top."""

    HALF = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已按平倉，但還讀到 1 筆持倉，請到 MT5 核對。"
    REST = "場外 MT5：已平倉，並確認無剩餘持倉。"
    BOTH = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已平倉，並確認無剩餘持倉。"

    def setUp(self):
        super().setUp()
        self.name, self.later = self.w.profiles.active_name, []
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")
        for item in (patch.object(self.w, "_push_trade_message"), patch.object(self.w, "_balance_after_close_both"),
                     patch.object(self.w, "_publish_balance_note"), patch.object(self.w, "_show_close_result_toast"),
                     patch.object(self.w, "_watch_close_balance"), patch.object(self.w, "_show_same_balance_notice"),
                     patch.object(gui.QTimer, "singleShot", lambda *a: self.later.append(a))):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.close_boxes)

    def close_boxes(self):
        for box in list(self.w.__dict__.get("_after_close_notices", [])):
            box.done(0)

    def card(self):
        return self.w._close_followups[self.name]

    def half_then_written(self):
        self.w._show_close_both_result(self.HALF)
        self.card().update(balance_verified=True, balance_recovery_pending=False)      # written and read back

    def test_the_same_balance_is_then_the_right_one(self):
        self.half_then_written()
        self.w._show_close_both_result(self.REST)
        self.assertIn("internal_settled_before", self.card())
        self.w._push_trade_message.reset_mock()
        self.w._after_close_same_balance(self.name, Decimal("50120"))
        self.w._watch_close_balance.assert_not_called()              # no 30 minutes of reading
        self.w._show_same_balance_notice.assert_not_called()         # no 「餘額尚未更新」
        card = self.card()
        self.assertTrue(card["balance_verified"])
        self.assertFalse(card["balance_recovery_pending"])
        self.assertNotIn("closure_note", card)
        self.assertEqual(self.w._close_result_batch["updates"][self.name], "餘額與每日盈虧已更新、讀回確認")
        told = self.w._push_trade_message.call_args.args[1]
        self.assertIn("沒有新的變動", told)
        self.assertNotIn("尚未更新", told)
        self.assertNotIn("internal_settled_before", self.card())      # said once, for this close only

    def test_the_old_box_goes_once_what_it_asked_to_check_is_closed(self):
        self.half_then_written()
        box = self.w._close_result_batch["box"]
        self.assertTrue(box.isVisible())
        self.w._show_close_both_result(self.REST)
        self.assertFalse(box.isVisible())

    def test_the_old_box_stays_while_that_side_is_still_open(self):
        self.half_then_written()
        box = self.w._close_result_batch["box"]
        self.w._show_close_both_result(self.HALF)                    # pressed again, still open
        self.assertTrue(box.isVisible())

    def check_still_told(self):
        self.w._after_close_same_balance(self.name, Decimal("50120"))
        self.assertTrue(self.w._watch_close_balance.called or self.w._show_same_balance_notice.called)
        self.assertTrue(self.card()["balance_recovery_pending"])

    def test_the_other_side_closed_alone_with_nothing_before_is_still_checked(self):
        self.w._show_close_both_result(self.REST)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_an_earlier_close_whose_balance_was_not_confirmed_is_still_checked(self):
        self.w._show_close_both_result(self.HALF)                    # its balance never came
        self.w._show_close_both_result(self.REST)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_a_press_that_closed_the_inside_too_is_still_checked(self):
        self.half_then_written()
        self.w._show_close_both_result(self.BOTH)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_not_while_the_inside_is_not_known_to_be_closed(self):
        self.half_then_written()
        self.card()["observed_at"] -= 100                            # another trade's close: a new card
        self.card().update(ticket="earlier", left_open={})           # (a record from before 「left_open」)
        self.w._record_close_card(self.card())
        self.w._show_close_both_result(self.REST)
        self.assertIn("internal_settled_before", self.card())
        self.assertNotIn("internal_closed_confirmed_at", self.card())
        self.check_still_told()

    # The note used to be kept apart from the record: it stayed when the
    # balance check of that press ended another way, and the NEXT trade's
    # close (TP on the other side, 場內 balance not yet moved) was told as
    # 「餘額先前已更新」 with no 30-minute watch (independent review, 12-26).

    def test_the_note_is_not_used_by_a_later_close(self):
        self.half_then_written()
        self.w._show_close_both_result(self.REST)                    # ...and its check ended by a write
        self.card()["internal_settled_before"] -= gui.TradingHelperApp.CLOSE_SETTLED_NOTE_SECONDS + 1
        self.check_still_told()
        self.assertNotIn("internal_settled_before", self.card())

    def test_the_note_goes_with_the_record(self):
        self.half_then_written()
        self.w._show_close_both_result(self.REST)
        self.assertFalse(hasattr(self.w, "_close_internal_settled"))   # nothing kept apart
        self.w._close_followups.pop(self.name)                         # as a new position does
        self.w._show_close_both_result(self.REST)                      # the next trade: nothing before it
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_a_press_that_does_not_qualify_takes_the_note_off_a_reused_record(self):
        self.half_then_written()
        self.w._show_close_both_result(self.REST)
        self.assertIn("internal_settled_before", self.card())
        self.w._show_close_both_result(self.REST)                    # again at once: the record is reused, unconfirmed
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_an_older_trades_record_does_not_count(self):
        """LAB recorded a newer entry than that record: it is the trade before."""
        self.half_then_written()
        newer = {"id": "row-2", "entry_at": self.card()["observed_at"] + 60}
        self.w.close_history = SimpleNamespace(open_entry=lambda name: "row-2", row=lambda rid: dict(newer), left_row=lambda *a: None, row_ended_by_press=lambda *a: None,
                                               upsert=lambda *a, **k: None)
        self.addCleanup(self.w.__dict__.pop, "close_history", None)
        with patch.object(self.w, "_record_close_card"):
            self.w._show_close_both_result(self.REST)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_a_complete_close_before_is_the_trade_before(self):
        """Both sides closed and written; later 場外 alone is closed while
        場內 is not in the result: a new trade whose 場內 went another way."""
        self.w._show_close_both_result(self.BOTH)
        self.card().update(balance_verified=True, balance_recovery_pending=False)
        self.card()["observed_at"] -= 100                            # not the same moment
        self.w._show_close_both_result(self.REST)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_a_record_made_by_tp_or_sl_does_not_count(self):
        self.half_then_written()
        self.card().pop("manual_operation")                          # as the record of a TP／SL close
        self.w._show_close_both_result(self.REST)
        self.assertNotIn("internal_settled_before", self.card())
        self.check_still_told()

    def test_the_same_trades_open_row_still_counts(self):
        self.half_then_written()
        same = {"id": "row-1", "entry_at": self.card()["observed_at"] - 600}
        self.w.close_history = SimpleNamespace(open_entry=lambda name: "row-1", row=lambda rid: dict(same), left_row=lambda *a: None, row_ended_by_press=lambda *a: None,
                                               upsert=lambda *a, **k: None)
        self.addCleanup(self.w.__dict__.pop, "close_history", None)
        with patch.object(self.w, "_record_close_card"):
            self.w._show_close_both_result(self.REST)
        self.assertIn("internal_settled_before", self.card())


class OneSideStoppedBeforeSendTests(unittest.TestCase):
    """One side only (the other 無): Esc in the platform's own last check
    left 「sending_…」 behind, and the next try was refused as 「上次單邊進場
    的結果尚未完整確認」 though no send key had been pressed."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = AutoEntryJournal(Path(folder.name) / "journal.json")

        class Counting(machine.FakeBrokerPort):
            click_attempts = 0
            stop_in_own_check = False

            def submit_once(self, platform, role, direction, lot, key, submit_deadline=None, before_click=None):
                if before_click is not None:
                    before_click()
                if self.stop_in_own_check:
                    raise EmergencyStopped("緊急停止目前生效中。")
                self.click_attempts += 1
                self.events.append(("submit", role))
                if self.fail_submit == role:
                    raise AutomationError("broker timeout after possible fill")

        self.port = Counting()
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda text: None)

    def enter(self, **options):
        return self.flow.run_single(machine.instruction(), "internal", "cTrader", "A", "https://docs.google.com/a",
                                    **options)

    def sends(self):
        return [event for event in self.port.events if event[0] == "submit"]

    def test_a_stop_in_the_ports_own_check_sends_nothing_and_the_next_try_goes_on(self):
        for options in ({}, {"before_click": lambda: None}):
            with self.subTest(countdown=bool(options)):
                self.port.events.clear()
                self.port.stop_in_own_check = True
                with self.assertRaises(EmergencyStopped):
                    self.enter(**options)
                self.assertEqual(self.sends(), [])
                self.assertEqual(self.journal.status(self.flow.last_key), "cancelled_before_click")
                self.port.stop_in_own_check = False
                self.assertEqual(self.enter(**options).ticket, "T-internal")      # not refused as a repeat
                self.assertEqual(self.sends(), [("submit", "internal")])           # and sent once
                self.journal.path.unlink()

    def test_after_a_press_the_next_try_is_still_refused(self):
        self.port.fail_submit = "internal"
        with self.assertRaises(AutomationError):
            self.enter()
        self.assertEqual(self.sends(), [("submit", "internal")])
        self.assertEqual(self.journal.status(self.flow.last_key), "sending_internal")
        self.port.fail_submit = None
        with self.assertRaises(AutomationError) as raised:
            self.enter()
        self.assertIn("上次單邊進場的結果尚未完整確認", str(raised.exception))
        self.assertEqual(self.sends(), [("submit", "internal")])                   # no second press

    def test_a_port_that_does_not_say_stays_the_uncertain_case(self):
        self.port.stop_in_own_check = True
        self.port.click_attempts = None
        with self.assertRaises(EmergencyStopped):
            self.enter()
        self.assertEqual(self.journal.status(self.flow.last_key), "sending_internal")
        with self.assertRaises(AutomationError) as raised:
            self.enter()
        self.assertIn("上次單邊進場的結果尚未完整確認", str(raised.exception))
        self.assertEqual(self.sends(), [])


class OtherSideTests(WindowCase):
    """A side set to 其他裝置／無 on purpose was called 「還沒校準：場外 無：未設定
    平台」 and 「請先選擇場內及場外交易平台」."""

    WORDS = ((gui.SIDE_NONE, "場外選的是「無」，沒有場外可以{}。"),
             (gui.SIDE_OTHER, "場外選的是「其他裝置」，這台電腦不會{}場外；請在那台裝置上操作。"))

    def test_fill_on_that_side_is_told_in_the_sides_own_words(self):
        self.use(sample())
        for chosen, said in self.WORDS:
            with self.subTest(chosen=chosen):
                self.w.external_platform.setCurrentText(chosen)
                with patch.object(gui.QMessageBox, "warning") as warning, \
                     patch.object(self.w, "_start_fill_worker") as start, \
                     patch.object(self.w, "_start") as task, \
                     patch.object(self.w, "_write_trade_parameter_values") as write:
                    self.w._launch_fill(("external",))
                self.assertEqual(warning.call_args.args[1:3], ("請選擇平台", said.format("填入")))
                for nothing in (start, task, write):
                    nothing.assert_not_called()

    def test_sync_with_no_platform_on_that_side(self):
        self.use(sample())
        for chosen, said in self.WORDS:
            with self.subTest(chosen=chosen):
                self.w.external_platform.setCurrentText(chosen)
                with patch.object(gui.QMessageBox, "warning") as warning, patch.object(threading, "Thread") as thread:
                    self.w.sync_external_sl_tp()
                self.assertEqual(warning.call_args.args[1:3], ("請選擇平台", said.format("同步")))
                thread.assert_not_called()
                self.assertFalse(self.w._fill_task_lock.locked())

    def test_a_side_nobody_chose_yet_is_asked_for(self):
        self.w.external_platform.setCurrentText("")
        self.assertEqual(self.w._no_platform_reason(("external",), "填入"), "請先選擇場外的交易平台。")
        self.w.internal_platform.setCurrentText(gui.SIDE_OTHER)
        self.assertEqual(self.w._no_platform_reason(("internal", "external"), "同步"),
                         "場內選的是「其他裝置」，這台電腦不會同步場內；請在那台裝置上操作。\n請先選擇場外的交易平台。")


class UnboundWindowTests(WindowCase):
    """A new 方案 with no window bound: 填入兩邊 answered 「Window title pattern
    is empty.」 after it had started."""

    def sides(self, internal="cTrader", external="MT5", unbound=("internal", "external")):
        self.w.internal_platform.setCurrentText(internal)
        self.w.external_platform.setCurrentText(external)
        self.qtapp.processEvents()
        for role, platform in (("internal", internal), ("external", external)):
            if platform in gui.PLATFORMS:
                self.w.store.data["platforms"][platform]["window_title"][role] = (
                    "" if role in unbound else "424242 - made up")
        self.use(sample())

    def press_fill(self, roles):
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(gui.QMessageBox, "question") as question, \
             patch.object(self.w, "_start_fill_worker") as start, \
             patch.object(self.w, "_start") as task, \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._launch_fill(roles)
        return warning, (question, start, task, write)

    def test_fill_says_which_side_to_bind_and_starts_nothing(self):
        self.sides()
        warning, nothing = self.press_fill(("internal", "external"))
        self.assertEqual(warning.call_args.args[1], "請先綁定視窗")
        self.assertEqual(warning.call_args.args[2],
                         "場內 cTrader 還沒綁定視窗。請到「編輯」按「綁定場內視窗」，再點一下要用的 cTrader。\n"
                         "場外 MT5 還沒綁定視窗。請到「編輯」按「綁定場外視窗」，再點一下要用的 MT5。")
        for mock in nothing:
            mock.assert_not_called()
        self.assertFalse(self.w._fill_task_lock.locked())

    def test_only_the_side_that_is_pressed_is_asked_for(self):
        self.sides(unbound=("external",))
        warning, nothing = self.press_fill(("external",))
        self.assertEqual(warning.call_args.args[1], "請先綁定視窗")
        self.assertNotIn("場內", warning.call_args.args[2])
        for mock in nothing:
            mock.assert_not_called()
        warning, _ = self.press_fill(("internal",))              # 場內 is bound: not stopped for this
        self.assertNotIn("請先綁定視窗", [call.args[1] for call in warning.call_args_list])

    def test_a_side_on_another_device_or_none_needs_no_window(self):
        for chosen in (gui.SIDE_OTHER, gui.SIDE_NONE):
            with self.subTest(chosen=chosen):
                self.sides(external=chosen, unbound=())
                self.assertEqual(self.w._unbound_window_reason(("internal", "external")), "")
                warning, _ = self.press_fill(("internal", "external"))
                self.assertNotIn("請先綁定視窗", [call.args[1] for call in warning.call_args_list])

    def test_sync_says_it_too_and_takes_no_lock(self):
        self.sides(unbound=("external",))
        for press in (self.w.sync_external_sl_tp, lambda: self.w.sync_external_sl_tp_with_entry_price(Decimal("4100"))):
            with patch.object(gui.QMessageBox, "warning") as warning, patch.object(threading, "Thread") as thread:
                press()
            self.assertEqual(warning.call_args.args[1], "請先綁定視窗")
            self.assertIn("場外 MT5 還沒綁定視窗", warning.call_args.args[2])
            thread.assert_not_called()
            self.assertFalse(self.w._fill_task_lock.locked())
        # 場內 without a window does not stop a 同步 here: 場外 is the side it always works on.
        self.sides(unbound=("internal",))
        import trading_helper.mouse_guard as mouse_guard
        ran = []
        with patch.object(gui.QMessageBox, "warning") as warning, \
             patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "operation_busy", lambda *a, **k: contextlib.nullcontext()), \
             patch.object(gui, "platforms_on_top", lambda *a, **k: contextlib.nullcontext()):
            for name in ("同步場外止盈止損", "同步到場外"):
                self.w._start(name, lambda name=name: ran.append(name), restore_after=False)
                deadline = time.monotonic() + 5
                while (name not in ran or self.w._active_tasks) and time.monotonic() < deadline:
                    self.qtapp.processEvents()
                    time.sleep(0.01)
        self.assertNotIn("請先綁定視窗", [call.args[1] for call in warning.call_args_list])
        self.assertEqual(ran, ["同步場外止盈止損", "同步到場外"])
        self.assertFalse(self.w._fill_task_lock.locked())


class SheetLinkTests(unittest.TestCase):
    """A link copied with 「共用 → 複製連結」 has no tab in it; a tab may be
    deleted later. Both were answered with 「Google 試算表 API 錯誤：Sheet1」."""
    TABS = [SimpleNamespace(id=11, title="計算區"), SimpleNamespace(id=22, title="備註")]

    def open(self, url, **more):
        book = SimpleNamespace(worksheets=lambda: list(self.TABS))
        client = SimpleNamespace(open_by_url=lambda _url: book)
        reader = sheets.SheetReader()
        box = {}

        def work():
            try:
                box["tab"] = reader._open_gspread_worksheet(
                    {"spreadsheet_url": url, "service_account_file": "made-up.json", **more})
            except Exception as exc:
                box["error"] = exc

        with patch("gspread.service_account", return_value=client), patch.object(sheets.time, "sleep"):
            worker = threading.Thread(target=work)
            worker.start()
            worker.join(20)
        return box

    def test_the_tab_in_the_link_is_the_one_that_is_read(self):
        got = self.open("https://docs.google.com/spreadsheets/d/made-up/edit#gid=22")
        self.assertEqual(got["tab"].title, "備註")

    def test_a_link_without_a_tab_reads_no_tab_and_says_how_to_get_one(self):
        """No tab is picked for the user: the first tab may be another account's."""
        got = self.open("https://docs.google.com/spreadsheets/d/made-up/edit?usp=sharing")
        self.assertNotIn("tab", got)
        said = str(got["error"])
        self.assertIsInstance(got["error"], sheets.ValidationError)
        self.assertIn("網址裡沒有指定分頁", said)
        self.assertIn("從瀏覽器網址列複製網址", said)
        self.assertNotIn("API 錯誤", said)
        # A book that does have a tab of that name keeps working as before.
        got = self.open("https://docs.google.com/spreadsheets/d/made-up/edit", worksheet="計算區")
        self.assertEqual(got["tab"].id, 11)

    def test_a_tab_that_is_gone_says_what_to_do(self):
        got = self.open("https://docs.google.com/spreadsheets/d/made-up/edit#gid=987654")
        said = str(got["error"])
        self.assertIn("GID 987654 不存在", said)
        self.assertIn("重新複製網址", said)
        self.assertNotIn("API 錯誤", said)
        got = self.open("https://docs.google.com/spreadsheets/d/made-up/edit#gid=11",
                        worksheet="交易紀錄", _worksheet_name_override=True)
        self.assertIn("試算表裡找不到分頁「交易紀錄」", str(got["error"]))
        self.assertNotIn("API 錯誤", str(got["error"]))


class CloseMenuTests(WindowCase):
    """「…無法復原」 in red over a menu with nothing in it."""

    def open_box(self):
        with patch.object(self.w, "_start"):
            self.w.close_both_from_side_panel()
        self.qtapp.processEvents()
        box = self.w._close_selection_dialog
        self.addCleanup(box.close)
        return box

    def payload(self, box, names, ready=True, enabled=True):
        return dict(box=box, day=self.w._trading_day_now(), ready=ready, unknown=[], rows=[
            dict(name=name, config={}, enabled=enabled, unread=[], sides=[dict(
                role="internal", label="場內", platform="cTrader", directions=["SELL"],
                account_key=("cTrader", name, ""))]) for name in names])

    def test_the_warning_is_only_there_when_something_can_be_closed(self):
        box = self.open_box()
        self.assertFalse(box.selection_warning.isHidden())         # still reading: not known yet
        close_selection.apply_selection(self.w, self.payload(box, []))
        self.assertTrue(box.selection_warning.isHidden())
        self.assertFalse(box.execute_button.isEnabled())
        close_selection.apply_selection(self.w, self.payload(box, [self.w.profiles.active_name]))
        self.assertFalse(box.selection_warning.isHidden())
        self.assertIn("無法復原", box.selection_warning.text())

    def test_the_phone_does_the_same(self):
        page = inspect.getsource(remote_mobile)
        self.assertIn('if(!data.ready||data.rows.some(r=>(checks.get(r.check)||{}).enabled))'
                      'host.append(node("p","會關閉所選方案綁定帳戶的全部持倉', page)
        self.assertEqual(page.count("會關閉所選方案綁定帳戶的全部持倉"), 1)


class SmallThingsTests(WindowCase):
    """What the second round's careless trader ran into, each a small thing."""

    def test_full_width_digits_and_signs_are_read_as_plain_ones(self):
        for typed, plain in (("１２．５", "12.5"), ("－５０", "-50"), ("～１００", "~100"), ("５％", "5%"),
                             ("５０，１００", "50,100"), ("50.5", "50.5"), ("", "")):
            self.assertEqual(gui.halfwidth_number_text(typed), plain)

    def test_what_is_typed_in_a_number_box_is_shown_plain(self):
        for key, box in self.w.parameter_inputs.items():
            with self.subTest(key=key):
                box.setText("１２．５")
                box.setCursorPosition(2)
                box.textEdited.emit(box.text())            # as typing does
                self.assertEqual(box.text(), "12.5")
                self.assertEqual(box.cursorPosition(), 2)
                box.clear()

    def test_a_full_width_number_set_from_elsewhere_is_written_plain(self):
        self.use(sample())
        self.w.parameter_inputs["internal_balance"].setText("５０１００．５")       # e.g. from the phone
        with patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.update_all_trade_parameters()
        self.assertEqual(write.call_args.args[0], {"internal_balance": "50100.5"})

    def test_tab_goes_from_number_box_to_number_box(self):
        self.assertEqual(self.w.read_balance_button.focusPolicy(), Qt.NoFocus)
        for button in self.w.balance_prefix_buttons.values():
            self.assertEqual(button.focusPolicy(), Qt.NoFocus)

    def test_one_enter_asked_twice_says_nothing_about_no_change(self):
        """The box's own Enter started the update; the window's Enter then
        wrote 「沒有新的修改，略過更新」 into the record before 「已寫回」."""
        self.use(sample())
        self.w.parameter_inputs["internal_balance"].setText("50100")
        self.w._parameter_write_active = True
        self.addCleanup(setattr, self.w, "_parameter_write_active", False)
        self.w._parameter_write_active_signature = self.w._parameter_write_signature({"internal_balance": "50100"})
        logged = []
        with patch.object(self.w, "log", logged.append), \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w.update_all_trade_parameters()
        write.assert_not_called()
        self.assertEqual(logged, [])
        self.assertFalse(self.w._parameter_write_pending)

    def test_a_profile_file_with_no_window_table_asks_for_binding_instead_of_failing(self):
        """A file edited by hand (the new check failed on it in the click)."""
        for broken in (None, "abc", [], {}):
            with self.subTest(broken=broken):
                page = SimpleNamespace(store=SimpleNamespace(data={"platforms": {"cTrader": {"window_title": broken}}}))
                said = gui.TradingHelperApp._unbound_window_reason(page, ["internal"], {"internal": "cTrader"})
                self.assertIn("場內 cTrader 還沒綁定視窗", said)
        for platforms in ({}, {"cTrader": None}):
            page = SimpleNamespace(store=SimpleNamespace(data={"platforms": platforms}))
            self.assertIn("還沒綁定視窗",
                          gui.TradingHelperApp._unbound_window_reason(page, ["external"], {"external": "cTrader"}))

    def test_enter_on_the_focused_button_of_the_gear_dialog_presses_it(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        save = dialog.findChild(QPushButton, "restSettingsSave")
        pressed = []
        save.clicked.disconnect()
        save.clicked.connect(lambda: pressed.append("save"))
        with patch.object(dialog, "focusWidget", return_value=save):
            dialog.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        self.assertEqual(pressed, ["save"])
        with patch.object(dialog, "focusWidget", return_value=dialog.day_start_input):      # a number box: not a button
            dialog.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        self.assertEqual(pressed, ["save"])


class AfterBothSidesAreInTests(unittest.TestCase):
    """Both sides confirmed, then the 場外 SL／TP step failed: the box said
    「雙邊開倉已確認」 and the line under it 「可能有單邊持倉」."""

    def test_a_later_step_that_fails_is_not_said_as_one_side_alone(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        port = machine.FakeBrokerPort()
        port.fail_amend = True
        flow = AutoEntryWorkflow(port, AutoEntryJournal(Path(folder.name) / "journal.json"),
                                 lambda: None, lambda text: None)
        with self.assertRaises(RecoveryRequired) as raised:
            flow.run(machine.instruction(), "cTrader", "MT5", "A", "https://docs.google.com/a",
                     sync_sl_tp=True, draw_tv=False)
        said = str(raised.exception)
        self.assertIn("兩邊都已成交", said)
        self.assertNotIn("單邊持倉", said)
        self.assertIn("不會重複送單或自行平倉", said)
        self.assertEqual([event for event in port.events if event[0] == "submit"],
                         [("submit", "internal"), ("submit", "external")])


class PlainWordsTests(unittest.TestCase):
    def test_a_window_error_with_its_side_in_front_is_not_left_in_english(self):
        said = gui.plain_task_error(AutomationError("場外 MT5：No visible window matched: abc"))
        self.assertEqual(said, "場外 MT5：找不到綁定的平台視窗，請先打開平台；視窗、帳號或平台的語言換過，就到「編輯」重新綁定。")

    def test_the_two_window_errors_are_not_shown_in_english(self):
        said = gui.plain_task_error(AutomationError("No visible window matched: ^\\s*424242\\s*[-–]"))
        self.assertIn("找不到綁定的平台視窗", said)
        self.assertIn("重新綁定", said)
        self.assertNotRegex(said, r"[A-Za-z]{4,}|424242")
        said = gui.plain_task_error(AutomationError("Invalid window title pattern: unterminated character set"))
        self.assertEqual(said, "綁定的視窗名稱規則有誤，請到「編輯」重新綁定視窗。")
        said = gui.plain_task_error(AutomationError("Window title pattern is empty."))
        self.assertEqual(said, "還沒綁定平台視窗，請到「編輯」按「綁定場內視窗」或「綁定場外視窗」。")

    def test_what_to_do_is_on_the_first_line(self):
        """A receipt keeps only the first line: 「…（平台可能還沒開…）。詳細原因見
        操作記錄。」 was all that was left of it."""
        said = gui.plain_task_error(AutomationError("No visible window matched: ^\\s*424242\\s*[-–]"))
        self.assertNotIn("\n", said)
        self.assertEqual(entry_status_report.summarize_interruption_reason(said), said)
        self.assertIn("請先打開平台", said)

    def test_other_errors_are_shown_as_they_are(self):
        self.assertEqual(gui.plain_task_error(AutomationError("場外改單視窗沒有打開")), "場外改單視窗沒有打開")
        busy = RuntimeError("APIError: [503]: The service is currently unavailable.")
        self.assertEqual(gui.plain_task_error(busy), sheets.plain_sheet_error(busy))


class ProfileOrderTests(unittest.TestCase):
    """Dragging a 方案 in the list: the current one's row is taken away for a
    moment, and LAB switched to the next 方案 by itself."""

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self.box = gui.DraggableProfileCombo()
        self.addCleanup(self.box.deleteLater)
        self.box.set_names(["甲", "乙", "丙", "丁"])
        self.box.setCurrentText("甲")
        self.orders, self.currents = [], []
        self.box.orderChanged.connect(self.orders.append)
        self.box.currentTextChanged.connect(self.currents.append)

    def drag(self, row, to):
        """The way Qt's own list does an internal move."""
        model = self.box._model
        model.dropMimeData(model.mimeData([model.index(row, 0)]), Qt.MoveAction, to, 0, QModelIndex())
        model.removeRow(row if to > row else row + 1)

    def names(self):
        return [self.box.itemText(index) for index in range(self.box.count())]

    def test_dragging_the_current_one_keeps_it_current_and_tells_the_new_order(self):
        self.drag(0, 3)
        self.assertEqual(self.names(), ["乙", "丙", "甲", "丁"])
        self.assertEqual(self.box.currentText(), "甲")
        self.assertEqual(self.currents, [])
        self.assertEqual(self.orders[-1], ["乙", "丙", "甲", "丁"])       # downwards was never told
        self.drag(3, 0)
        self.assertEqual(self.orders[-1], ["丁", "乙", "丙", "甲"])
        self.assertEqual(self.box.currentText(), "甲")
        self.assertEqual(self.currents, [])
        self.assertTrue(all(len(set(order)) == len(order) for order in self.orders))   # never the half-way list
        self.assertFalse(self.box.signalsBlocked())

    def test_the_store_does_not_take_a_list_with_a_name_twice(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = ProfileStore({"ui": {}}, path=Path(folder.name) / "profiles.json")
        store.data["profiles"] = {name: {} for name in ("甲", "乙", "丙")}
        store.reorder(["甲", "乙", "甲", "丙"])
        self.assertEqual(list(store.data["profiles"]), ["甲", "乙", "丙"])
        store.reorder(["丙", "甲", "乙"])
        self.assertEqual(list(store.data["profiles"]), ["丙", "甲", "乙"])


class LooksTests(WindowCase):
    def test_enter_presses_no_button_in_the_gear_window(self):
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        buttons = dialog.findChildren(QPushButton)
        self.assertIn("restCloseApply", [button.objectName() for button in buttons])
        self.assertEqual([button.objectName() for button in buttons if button.autoDefault() or button.isDefault()], [])

    def test_a_long_profile_name_ends_with_an_ellipsis_and_the_box_grows(self):
        """「這是一個非常」: cut in the middle, in a box that kept the width it had at start-up."""
        combo = self.w.profile_combo
        self.assertEqual(combo.sizeAdjustPolicy(), QComboBox.AdjustToContents)
        self.w._profile_switching = True                       # show a name, switch nothing
        self.addCleanup(setattr, self.w, "_profile_switching", False)
        long = "這是一個非常非常長的方案名稱用來測試ABCDEFG1234567890"
        for name, cut in (("短", False), (long, True)):
            with self.subTest(name=name):
                combo.set_names([name, "另一個"])
                combo.setCurrentText(name)
                combo.resize(combo.maximumWidth(), 32)
                self.assertEqual(combo._text_too_long(), cut)
                self.assertFalse(combo.grab().isNull())        # both ways of painting run
        option_room = combo.width() - 34
        shown = combo.fontMetrics().elidedText(long, Qt.ElideRight, option_room)
        self.assertTrue(shown.endswith("…"))
        self.assertLessEqual(combo.fontMetrics().horizontalAdvance(shown), option_room)

    def test_the_positions_card_names_a_new_profile_at_once(self):
        with patch.object(gui, "themed_input_text", return_value=("剛建立的方案", True)):
            self.w.create_profile()
        self.assertEqual(self.w.profiles.active_name, "剛建立的方案")
        self.assertEqual(self.w.live_pnl_profile.currentText(), "剛建立的方案")

    def test_a_locked_button_looks_locked(self):
        for selector in ("QGroupBox#actionsCard QPushButton:disabled", "QPushButton#reloadSheetButton:disabled"):
            self.assertIn(selector, ui_theme.MAIN_THEME)
        self.w.switch_workspace("交易")
        self.qtapp.processEvents()
        for text in ("填入場內", "填入場外"):
            with self.subTest(text=text):
                button = self.w.action_buttons[text]
                ready = button.grab().toImage()
                button.setEnabled(False)
                self.qtapp.processEvents()
                self.assertNotEqual(button.grab().toImage(), ready)
                button.setEnabled(True)


if __name__ == "__main__":
    unittest.main()
