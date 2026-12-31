"""切換方案後，那個方案的平台沒開 → 問要不要開（使用者 2026-12-30）。

Offline: no real process is read and no program is started.
"""
import copy
import inspect
import secrets
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

import test_compact_followup_controls as fixtures
import test_mobile_remote as mobile
import test_sheet_balance_sync as full_sync
from trading_helper import gui
from trading_helper import platform_launch as pl

ONE = {"exe": r"C:\ct\cTrader.exe", "tail": "", "kind": pl.OFFICIAL, "profile_hex": "A1"}
TWO = {"exe": r"C:\ct\cTrader.exe", "tail": "", "kind": pl.OFFICIAL, "profile_hex": "B2"}
MT5 = {"exe": r"C:\mt5\terminal64.exe", "tail": "", "kind": pl.MT5}
CTRADER_ONE, CTRADER_TWO, TERMINAL = pl.key(ONE), pl.key(TWO), pl.key(MT5)


class RunNow:
    """The background look-up, at once."""
    def __init__(self, target, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def two_schemes(test):
    """「甲」 on the screen, 「乙」 with its own cTrader and the same MT5."""
    w = test.w
    w._startup_platform_check_pending = False
    w._live_resolving = float("inf")            # 目前持倉 looks for no real MT5 window
    w._asks_platforms_on_switch = True
    names = w.profiles.data["profiles"]
    base = names[w.profiles.active_name]
    for name, ctrader in (("甲", ONE), ("乙", TWO)):
        scheme = names[name] = copy.deepcopy(base)
        scheme["ui"].update(internal_platform="cTrader", external_platform="MT5")
        scheme["platforms"]["cTrader"]["launch"] = {"internal": dict(ctrader)}
        scheme["platforms"]["MT5"]["launch"] = {"external": dict(MT5)}
    w._refresh_profile_combo(w.profiles.active_name)
    with patch.object(w, "read_sheet"), patch.object(w, "_check_platforms_after_switch"):
        w.switch_profile("甲")


class SwitchAsksTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def setUp(self):
        fixtures.CompactFollowUpControlsTests.setUp(self)
        two_schemes(self)
        self.asked = []

    def switch(self, running, answer="先不要", how=None, during=None):
        """Switch to 乙 with these programs running; returns the opening call."""
        def fake_exec(box):
            self.asked.append((box.windowTitle(), box._primary_text.text(), box._informative_text.text(),
                               [button.text() for button in box._buttons]))
            self.side_while_asked = self.w._side_action_active
            if during is not None:
                during()
            box._clicked_button = next((b for b in box._buttons if b.text() == answer), None)
            return 0
        with patch.object(pl, "running", side_effect=lambda: {key: [1] for key in running}), \
             patch.object(gui.threading, "Thread", RunNow), \
             patch.object(gui.ThemedMessageBox, "exec", fake_exec), \
             patch.object(self.w, "read_sheet"), \
             patch.object(pl, "start") as started, \
             patch.object(self.w, "_open_platform_names") as opening:
            (how or (lambda: self.w.profile_combo.setCurrentText("乙")))()
            QApplication.processEvents()
        started.assert_not_called()
        return opening

    def test_asks_with_what_is_not_open_and_opens_only_that(self):
        opening = self.switch({CTRADER_ONE, TERMINAL}, "開啟")
        self.assertEqual(self.w.profiles.active_name, "乙")       # asked after the switch is done
        self.assertEqual(self.asked, [
            ("開啟平台", "方案「乙」的平台還沒開，要現在開啟嗎？", "場內 cTrader", ["開啟", "先不要"])])
        opening.assert_called_once_with(["乙"], only={"乙 的 cTrader"})

    def test_both_closed_are_both_named(self):
        opening = self.switch(set(), "開啟")
        self.assertEqual(self.asked[0][2], "場內 cTrader、場外 MT5")
        opening.assert_called_once_with(["乙"], only={"乙 的 cTrader", "乙 的 MT5"})

    def test_everything_open_is_not_asked(self):
        self.switch({CTRADER_TWO, TERMINAL}).assert_not_called()
        self.assertEqual(self.asked, [])
        self.assertIsNone(self.w._switch_open_ask)

    def test_not_now_only_switches(self):
        for answer in ("先不要", "✕"):
            with self.subTest(answer=answer):
                self.switch(set(), answer).assert_not_called()
                self.assertEqual(self.w.profiles.active_name, "乙")
                self.assertIsNone(self.w._switch_open_ask)
                with patch.object(self.w, "read_sheet"), patch.object(self.w, "_check_platforms_after_switch"):
                    self.w.switch_profile("甲")

    def test_each_switch_asks_again(self):
        self.switch(set())
        with patch.object(self.w, "read_sheet"), patch.object(self.w, "_check_platforms_after_switch"):
            self.w.switch_profile("甲")
        self.switch(set())
        self.assertEqual(len(self.asked), 2)

    def test_only_a_switch_by_hand_that_happened_asks(self):
        # The same 方案 again, a switch LAB makes itself, one that failed.
        self.switch(set(), how=lambda: self.w.switch_profile("甲"))
        self.w._auto_profile_switch = True
        self.addCleanup(setattr, self.w, "_auto_profile_switch", False)
        self.switch(set(), how=lambda: self.w.switch_profile("乙"))
        self.w._auto_profile_switch = False
        with patch.object(self.w, "read_sheet"), patch.object(self.w, "_check_platforms_after_switch"):
            self.w.switch_profile("甲")
        with patch.object(self.w, "_apply_profile_ui", side_effect=[ValueError("壞掉"), None]), \
             patch.object(gui.QMessageBox, "critical"), patch.object(gui.crash_log, "record"):
            self.switch(set(), how=lambda: self.w.switch_profile("乙"))
        self.assertEqual(self.w.profiles.active_name, "甲")
        self.assertEqual(self.asked, [])

    def test_deleting_or_starting_does_not_ask_here(self):
        with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.Yes):
            self.switch(set(), how=self.w.delete_profile)
        self.w._startup_platform_check_pending = True          # the start-up question lists them all
        self.switch(set(), how=lambda: self.w.switch_profile("乙"))
        self.assertEqual(self.asked, [])

    def test_no_platform_to_open_is_not_asked(self):
        scheme = self.w.profiles.data["profiles"]["乙"]
        scheme["ui"].update(internal_platform="其他裝置", external_platform="MT5")
        scheme["platforms"]["MT5"]["launch"] = {}              # bound before LAB remembered it
        self.switch(set())
        self.assertEqual(self.asked, [])

    def test_what_is_running_cannot_be_read(self):
        with patch.object(pl, "running", side_effect=OSError("WMI")), \
             patch.object(gui.threading, "Thread", RunNow), patch.object(self.w, "read_sheet"), \
             patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")):
            self.w.switch_profile("乙")
            QApplication.processEvents()
        self.assertIsNone(self.w._switch_open_ask)

    def test_platforms_already_starting_are_not_asked(self):
        for name, value in (("_platform_keys_in_progress", {CTRADER_TWO, TERMINAL}),
                            ("_platform_launch_queue", ["乙"]), ("_platform_after_task", ["乙"])):
            with self.subTest(name=name):
                self.addCleanup(setattr, self.w, name, getattr(self.w, name, None))
                setattr(self.w, name, value)
                self.switch(set())
                setattr(self.w, name, type(value)())
                self.assertEqual(self.asked, [])
                self.assertIsNone(self.w._switch_open_ask)
                with patch.object(self.w, "read_sheet"), patch.object(self.w, "_check_platforms_after_switch"):
                    self.w.switch_profile("甲")

    def test_opening_another_profile_meanwhile_does_not_drop_the_question(self):
        ask = self.w._switch_open_ask = {"name": "乙", "at": time.monotonic(), "side": False, "closed": []}
        for name, left in (("甲", ask), ("乙", None)):
            with patch.object(gui.threading, "Thread"):
                self.w._open_platform_names([name])
            self.w._launching_platforms = False
            self.assertIs(self.w._switch_open_ask, left)

    def test_the_real_program_has_it_on(self):
        # Off without a screen (these tests); on beside the start-up question.
        self.assertFalse(gui.TradingHelperApp._asks_platforms_on_switch)
        source = inspect.getsource(gui.TradingHelperApp._start_live_pnl).partition("if offscreen:")[2]
        self.assertIn("self._check_platforms_at_start)", source)
        self.assertIn("self._asks_platforms_on_switch = True", source)

    def ask_late(self, change):
        """The look-up of a switch to 乙 comes back after `change`."""
        with patch.object(gui.threading, "Thread") as thread, patch.object(self.w, "read_sheet"):
            self.w.switch_profile("乙")
        change()
        with patch.object(pl, "running", return_value={}), \
             patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")):
            thread.call_args.kwargs["target"]()
            QApplication.processEvents()

    def test_another_switch_or_a_fill_meanwhile_is_not_interrupted(self):
        def back():
            with patch.object(self.w, "read_sheet"), patch.object(gui.threading, "Thread"):
                self.w.switch_profile("甲")
        self.ask_late(back)
        self.assertEqual(self.w._switch_open_ask["name"], "甲")  # its own look-up is still on the way
        self.addCleanup(setattr, self.w, "_active_tasks", 0)
        for name, value in (("_fill_waiting_for_sheet", {"kind": "both"}), ("_active_tasks", 1)):
            with self.subTest(name=name):
                before = getattr(self.w, name)
                back()
                self.w._active_task_name = "填入兩邊與自動進場"
                self.ask_late(lambda: setattr(self.w, name, value))
                setattr(self.w, name, before)
                self.assertIsNone(self.w._switch_open_ask)     # the balance does not wait for it

    def test_the_sheet_read_of_the_switch_is_no_reason_not_to_ask(self):
        def switch():
            self.w.switch_profile("乙")
            self.w._active_tasks, self.w._active_task_name = 1, "讀取中"
        self.addCleanup(setattr, self.w, "_active_tasks", 0)
        self.switch(set(), how=switch)
        self.assertEqual(len(self.asked), 1)

    def test_another_question_first(self):
        other = QDialog(self.w)
        other.setModal(True)
        timers = []
        with patch.object(gui.QTimer, "singleShot", side_effect=lambda ms, *rest: timers.append((ms, rest[-1]))):
            other.open()
            self.switch(set())
            self.assertEqual(self.asked, [])
            again = [call for ms, call in timers if ms == 300][-1]
            other.reject()
        with patch.object(gui.ThemedMessageBox, "exec", lambda box: self.asked.append(box._primary_text.text()) or 0):
            again()
        self.assertEqual(self.asked, ["方案「乙」的平台還沒開，要現在開啟嗎？"])
        other.deleteLater()

    def test_close_list_beside_the_side_panel_or_the_phones_turn_first(self):
        from types import SimpleNamespace
        waits = (("_close_selection_dialog", SimpleNamespace(isVisible=lambda: True)),
                 ("remote_controller", SimpleNamespace(active={"queued": 1.0})))
        for name, value in waits:
            with self.subTest(name=name):
                timers, before = [], getattr(self.w, name, None)
                setattr(self.w, name, value)
                try:
                    with patch.object(gui.QTimer, "singleShot",
                                      side_effect=lambda ms, *rest: timers.append((ms, rest[-1]))):
                        self.switch(set())
                    self.assertEqual(self.asked, [])
                finally:
                    setattr(self.w, name, before)
                with patch.object(gui.ThemedMessageBox, "exec", lambda box: self.asked.append(box.windowTitle()) or 0):
                    [call for ms, call in timers if ms == 300][-1]()
                self.assertEqual(self.asked, ["開啟平台"])
                self.asked.clear()
                with patch.object(self.w, "read_sheet"), patch.object(self.w, "_check_platforms_after_switch"):
                    self.w.switch_profile("甲")

    def test_answered_long_after_looks_again(self):
        ask = self.w._switch_open_ask = {"name": "甲", "at": time.monotonic() - 60, "side": True,
                                         "closed": self.w._launch_jobs(["甲"])[0]}
        other = QDialog(self.w)
        other.setModal(True)
        other.open()
        timers = []
        with patch.object(gui.QTimer, "singleShot", side_effect=lambda ms, *rest: timers.append(rest[-1])):
            self.w._ask_open_platforms_after_switch(ask)
        other.reject()
        with patch.object(self.w, "_check_platforms_after_switch") as look:
            timers[-1]()
        look.assert_called_once_with("甲", True)
        other.deleteLater()

    def test_side_panel_switch_asks_beside_it(self):
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        QApplication.processEvents()
        panel = self.w.side_panel
        panel.sync_from_main()
        panel.profile_selector.setEnabled(True)
        self.switch(set(), how=lambda: panel._profile_selected("乙"))
        self.assertEqual(len(self.asked), 1)
        self.assertTrue(self.side_while_asked)
        self.assertFalse(self.w._side_action_active)


class BalanceWaitsTests(unittest.TestCase):
    """The balance of the new 方案 is read after the answer, not against a
    platform that is not open."""
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = full_sync.FullSyncTests.prepare
    readback = full_sync.FullSyncTests.readback
    ready = full_sync.FullSyncTests.ready

    def test_the_balance_waits_for_the_look_up_but_never_for_long(self):
        for age, reads in ((0, 0), (11, 1)):
            with self.subTest(age=age):
                m = self.prepare()
                self.ready(m)
                self.w._switch_open_ask = {"name": self.w.profiles.active_name, "at": time.monotonic() - age}
                with patch.object(self.w, "read_internal_balance") as read:
                    m.advance()
                    self.assertEqual(read.call_count, reads)
                    self.w._switch_open_ask = None
                    if not reads:
                        m.advance()
                        self.assertEqual(read.call_count, 1)
                m.finish()

    def test_the_balance_waits_while_it_is_asked(self):
        m = self.prepare()
        self.ready(m)
        seen = []

        def fake_exec(box):
            with patch("trading_helper.sheet_balance_sync.QApplication.activeModalWidget", return_value=box), \
                 patch.object(self.w, "read_internal_balance") as read:
                m.advance()
                seen.append(read.call_count)
            return 0
        self.w._asks_platforms_on_switch = True
        ask = self.w._switch_open_ask = {
            "name": self.w.profiles.active_name, "at": time.monotonic(), "side": False,
            "closed": [(self.w.profiles.active_name, "internal", "cTrader", dict(ONE), "")]}
        with patch.object(gui.ThemedMessageBox, "exec", fake_exec):
            self.w._ask_open_platforms_after_switch(ask)
        self.assertEqual(seen, [0])
        with patch.object(self.w, "read_internal_balance") as read:
            m.advance()
        read.assert_called_once_with("sync")
        m.finish()

    def test_opening_after_the_sheet_read_still_comes_before_the_balance(self):
        m = self.prepare()
        self.ready(m)
        name = self.w.profiles.active_name
        self.w._active_tasks, self.w._active_task_name = 1, "讀取中"
        self.addCleanup(setattr, self.w, "_active_tasks", 0)
        ask = self.w._switch_open_ask = {
            "name": name, "at": time.monotonic(), "side": False,
            "closed": [(name, "internal", "cTrader", dict(ONE), "")]}

        def fake_exec(box):
            box._clicked_button = box._buttons[0]
            return 0
        with patch.object(gui.ThemedMessageBox, "exec", fake_exec):
            self.w._ask_open_platforms_after_switch(ask)
        self.assertEqual(self.w._platform_after_task, [name])  # opened when the read has ended
        self.w._active_tasks, self.w._platform_after_task = 0, None
        with patch.object(self.w, "read_internal_balance") as read:
            m.advance()
            read.assert_not_called()
            with patch.object(self.w, "_launch_jobs", return_value=(
                    [(name, "internal", "cTrader", dict(ONE), "")], [])), patch.object(gui.threading, "Thread"):
                self.w._open_platform_names([name])
            self.addCleanup(setattr, self.w, "_launching_platforms", False)
            self.assertIsNone(self.w._switch_open_ask)
            m.advance()                                         # opening now
            read.assert_not_called()
            self.w._launching_platforms = False
            m.advance()
            read.assert_called_once_with("sync")
        m.finish()


class PhoneTests(unittest.TestCase):
    setUpClass = classmethod(mobile.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = mobile.MobileDesktopAdapterTests.setUp
    tearDown = mobile.MobileDesktopAdapterTests.tearDown

    def test_switched_on_the_phone_is_asked_and_answered_there(self):
        two_schemes(self)
        seen = []

        def fake_exec(box):
            box.open()
            QApplication.processEvents()
            shown = self.controller.snapshot()["dialog"]
            seen.append((shown["title"], shown["text"], [b["text"] for b in shown["buttons"]],
                         shown["desktop_required"]))
            key = next(b["id"] for b in shown["buttons"] if b["text"] == "開啟")
            self.controller._command(self.device, dict(id=secrets.token_hex(12), action="dialog", args={
                "dialog": shown["id"], "button": key, "checks": {}}))
            QApplication.processEvents()
            return 0
        with patch.object(pl, "running", return_value={TERMINAL: [1]}), \
             patch.object(gui.threading, "Thread", RunNow), patch.object(self.w, "read_sheet"), \
             patch.object(gui.ThemedMessageBox, "exec", fake_exec), \
             patch.object(self.w, "_open_platform_names") as opening:
            self.w.switch_profile("乙")                         # what the phone's choice calls
            QApplication.processEvents()
        self.assertEqual(len(seen), 1)
        title, text, buttons, desktop_only = seen[0]
        self.assertEqual((title, desktop_only), ("開啟平台", False))
        self.assertIn("方案「乙」的平台還沒開", text)
        self.assertIn("場內 cTrader", text)
        self.assertEqual(buttons, ["開啟", "先不要"])
        opening.assert_called_once_with(["乙"], only={"乙 的 cTrader"})


if __name__ == "__main__":
    unittest.main()
