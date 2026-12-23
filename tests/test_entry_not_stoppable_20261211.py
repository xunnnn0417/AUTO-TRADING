"""開始進場（按下第一個送單鍵）後不能停止，要做完；之前按停止仍然不送單。
Offline fakes only: no broker window, no real mouse or keyboard hook."""
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as ui
import test_ctrader_dynamic_submit_position as submit
import test_mobile_remote as mobile
from trading_helper import close_both, gui
from trading_helper.mouse_guard import (
    _VK_ESCAPE, _WM_BLOCK_ESCAPE, PhysicalMouseGuard, entry_committed, physical_escape_blocked,
)
from trading_helper.remote_mobile import ASSETS
from trading_helper.windows import EmergencyController, EmergencyStopped


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.called = []
        with patch.object(EmergencyController, "_poll_escape"):
            self.stop = EmergencyController(lambda: self.called.append("stop"))

    def test_stop_before_the_first_click_sends_nothing(self):
        self.stop.stop()
        with self.assertRaises(EmergencyStopped):
            self.stop.commit()
        self.assertFalse(self.stop.committed)

    def test_once_entering_a_stop_is_ignored_until_it_is_over(self):
        started = []
        self.stop.on_commit.append(lambda: started.append(1))
        self.stop.on_commit.append(lambda: 1 / 0)          # display only: never in the way
        self.stop.commit()
        self.stop.commit()                                 # the other side's click
        self.assertEqual(started, [1])
        self.stop.stop()
        self.stop.guard()                                  # nothing raised: goes on
        self.assertEqual(self.called, [])
        self.assertFalse(self.stop.event.is_set())
        self.stop.release()
        self.stop.stop()
        self.assertEqual(self.called, ["stop"])
        with self.assertRaises(EmergencyStopped):
            self.stop.guard()


class SubmitTests(unittest.TestCase):
    setUp = submit.DynamicCTraderPlaceOrderTests.setUp
    submit = submit.DynamicCTraderPlaceOrderTests.submit

    def emergency(self):
        with patch.object(EmergencyController, "_poll_escape"):
            self.automation.emergency = EmergencyController(lambda: None)
        return self.automation.emergency

    def test_the_first_click_is_where_stopping_ends(self):
        emergency, seen = self.emergency(), []
        self.automation.windows.click.side_effect = lambda *_: seen.append(emergency.committed)
        self.assertFalse(emergency.committed)
        self.submit()
        self.assertEqual(seen, [True])

    def test_a_stop_pressed_just_before_the_click_still_stops(self):
        emergency = self.emergency()
        self.port.verify_order_form.side_effect = lambda *a, **k: emergency.stop()
        with self.assertRaises(EmergencyStopped):
            self.submit()
        self.automation.windows.click.assert_not_called()
        self.assertFalse(emergency.committed)

    def test_the_check_before_a_countdown_does_not_count_as_entering(self):
        emergency = self.emergency()
        desktop = NS(window=lambda handle: NS(descendants=lambda control_type=None: list(self.buttons)))
        with patch("pywinauto.Desktop", return_value=desktop):
            self.port.submit_once("cTrader", "internal", "BUY", 1, None, dry_run=True)
        self.assertFalse(emergency.committed)
        self.automation.windows.click.assert_not_called()


class KeyAndMouseTests(unittest.TestCase):
    def test_only_the_users_own_escape_is_held_back_and_only_while_entering(self):
        self.assertTrue(physical_escape_blocked(_VK_ESCAPE, 0, True))
        self.assertFalse(physical_escape_blocked(_VK_ESCAPE, 0, False))
        self.assertFalse(physical_escape_blocked(_VK_ESCAPE, 0x10, True))   # the automation's own Esc
        self.assertFalse(physical_escape_blocked(0x41, 0, True))            # any other key

    def test_a_calibration_or_binding_stop_flag_never_counts_as_entering(self):
        self.assertFalse(entry_committed(gui._CalibrationAbort()))
        self.assertFalse(entry_committed(MagicMock()))

    def guard(self, emergency, **kw):
        guard = PhysicalMouseGuard(emergency, **kw)

        def fake_loop():
            guard._thread_id = 4242
            guard._ready.set()
            while guard._active.is_set():
                time.sleep(0.01)
        loop = patch.object(guard, "_hook_loop", side_effect=fake_loop)
        loop.start()
        self.addCleanup(loop.stop)
        return guard

    def test_escape_filter_is_added_only_at_the_first_order(self):
        with patch.object(EmergencyController, "_poll_escape"):
            emergency = EmergencyController(lambda: None)
        guard, sent = self.guard(emergency), []
        with patch.object(guard, "_post", side_effect=sent.append):
            with guard:
                self.assertEqual(sent, [])
                emergency.commit()
                self.assertEqual(sent, [_WM_BLOCK_ESCAPE])
        self.assertEqual(emergency.on_commit, [])

    def test_the_time_limit_still_stops_a_stuck_entry(self):
        with patch.object(EmergencyController, "_poll_escape"):
            emergency = EmergencyController(lambda: None)
        emergency.commit()
        guard = PhysicalMouseGuard(emergency)
        guard._active.set()
        guard._watchdog()
        self.assertTrue(emergency.event.is_set())


class ScreenTests(unittest.TestCase):
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = ui.CompactFollowUpControlsTests.setUp

    def tearDown(self):
        # A result window left open stops the next file's phone tests, which
        # run in the same program on GitHub (2026-12-23).
        for widget in QApplication.topLevelWidgets():
            if widget is not self.w and widget.isVisible() and hasattr(widget, "reject"):
                widget.reject()
        ui.CompactFollowUpControlsTests.tearDown(self)

    def test_the_hint_says_so_and_the_next_operation_starts_with_the_usual_one(self):
        w = self.w
        w._hide_for_operation()
        w.emergency.commit()
        QApplication.processEvents()
        self.assertIn("完成前不能停止", w.operation_hint.text())
        self.assertNotIn("右鍵停止", w.operation_hint.text())
        w.emergency.release()
        w._restore_after_operation()
        self.assertEqual(w.operation_hint.text(), w.OPERATION_HINT)

    def test_stopping_works_again_when_the_entry_ends_even_if_it_failed(self):
        w, done = self.w, threading.Event()
        w.internal_platform.setCurrentText("cTrader")
        w.external_platform.setCurrentText("MT5")
        seen = {}

        def task():
            w.emergency.commit()
            w.emergency.stop()
            seen["stopped"] = w.emergency.event.is_set()
            done.set()
            raise gui.AutomationError("offline failure")
        with patch("trading_helper.mouse_guard.PhysicalMouseGuard"), patch.object(w, "_emit_task_error"), \
                patch.object(w, "_balance_warning_active", return_value=False):
            w._start("填入場內", task, hide_during=False)
            self.assertTrue(done.wait(5))
            end = time.monotonic() + 5
            while w._active_tasks and time.monotonic() < end:
                time.sleep(0.01)
        self.assertEqual(seen, {"stopped": False})
        self.assertFalse(w.emergency.committed)
        w.emergency.stop()
        self.assertTrue(w.emergency.event.is_set())
        w.emergency.reset()

    def test_one_side_tells_the_phone_when_its_form_is_filled(self):
        import test_other_device_entry as other
        from trading_helper import fill_progress
        steps = []
        fill_progress.add_listener(steps.append)
        self.addCleanup(fill_progress.remove_listener, steps.append)
        prep, run, fill = other.PlatformChoiceTests._flow_patches(self)
        with prep, run, fill:
            self.w._single_entry_task(dict(role="internal", platform="MT5", seconds=0))
        self.assertIn("form_internal", steps)


class CloseTests(unittest.TestCase):
    """兩邊平倉: once the first side was pressed, the other is always closed too."""

    def setUp(self):
        with patch.object(EmergencyController, "_poll_escape"):
            self.stop = EmergencyController(lambda: None)
        self.clicks = []

    def click(self, x, y):
        self.clicks.append(((x, y), self.stop.committed))

    def ctrader(self, found=({"yes": (300, 300, 340, 320)},), **kw):
        states = iter([((100, 100, 200, 120), "Close 1")] * 2 + [(None, "Nothing to close")] * 9)
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)), \
                patch.object(close_both, "find_ctrader_confirmation", side_effect=list(found)), \
                patch.object(close_both.time, "sleep"):
            return close_both.close_ctrader(MagicMock(), "main", {}, list, lambda h: 1, self.stop, self.click, **kw)

    def mt5(self, keys=None, **kw):
        with patch.object(close_both, "open_mt5_context"), patch.object(close_both, "hover_mt5_bulk_actions"), \
                patch.object(close_both, "find_mt5_menu_item", return_value=(10, 10, 50, 30)), \
                patch.object(close_both, "last_mt5_match_enabled", return_value=True):
            return close_both.close_mt5(MagicMock(), "main", {"position_order_row": {"x": 1}}, lambda h: 1,
                                        self.stop, self.click, (keys if keys is not None else []).append, **kw)

    def test_after_the_first_press_a_stop_no_longer_leaves_the_other_side_open(self):
        self.ctrader()
        self.stop.stop()                                  # ESC / 右鍵 / 手機, between the two sides
        self.mt5()
        self.assertEqual([c for _, c in self.clicks], [True, True, True])   # 全部平倉, Yes, MT5

    def test_mt5_first_then_ctrader(self):
        self.mt5()
        self.stop.stop()
        self.ctrader()
        self.assertEqual(len(self.clicks), 3)

    def test_a_stop_before_the_first_press_closes_nothing(self):
        self.stop.stop()
        for side in (self.ctrader, self.mt5):
            with self.assertRaises(EmergencyStopped):
                side()
        self.assertEqual(self.clicks, [])

    def test_a_stop_at_the_last_moment_closes_the_mt5_menu_and_nothing_else(self):
        keys = []
        with patch.object(close_both, "last_mt5_match_enabled"), self.assertRaises(EmergencyStopped):
            self.mt5(keys, before_click=self.stop.stop)
        self.assertEqual(self.clicks, [])
        self.assertEqual(keys, ["esc"] * 3)

    def test_a_countdown_can_be_cancelled_until_zero(self):
        seen = []
        self.ctrader(before_click=lambda: seen.append(self.stop.committed))
        self.assertEqual(seen, [False])
        self.assertEqual([c for _, c in self.clicks], [False, True])


class CloseScreenTests(unittest.TestCase):
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = ui.CompactFollowUpControlsTests.setUp
    tearDown = ui.CompactFollowUpControlsTests.tearDown

    def test_hint_and_release(self):
        w, seen = self.w, {}

        def task():
            w.emergency.commit()
            w.emergency.stop()
            seen["stopped"] = w.emergency.event.is_set()
        hints = []
        w.signals.operation_hint_text.connect(hints.append)
        w._start("兩邊平倉", task, hide_during=False)
        end = time.monotonic() + 5
        while w._active_tasks and time.monotonic() < end:
            time.sleep(0.01)
        QApplication.processEvents()
        self.assertEqual(seen, {"stopped": False})
        self.assertIn("正在平倉｜完成前不能停止", hints)
        self.assertFalse(w.emergency.committed)


class PhoneTests(unittest.TestCase):
    setUpClass = classmethod(mobile.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = mobile.MobileDesktopAdapterTests.setUp
    tearDown = mobile.MobileDesktopAdapterTests.tearDown

    def test_the_stop_button_goes_away_and_a_late_press_does_nothing(self):
        c, emergency = self.controller, self.w.emergency
        c.active = dict(action="fill_both", device="phone")
        c.dialog_owner = "phone"
        self.assertTrue(c._can_stop_operation(True))
        emergency.commit()
        try:
            self.assertFalse(c._can_stop_operation(True))
            with self.assertRaisesRegex(ValueError, "不能停止"):
                c._dialog_command("phone", "a" * 16, "stop", {})
            self.assertNotIn("stop_requested", c.active)
            self.assertFalse(emergency.event.is_set())
        finally:
            emergency.release()
            c.active = None

    def test_the_same_for_closing_both_sides(self):
        c, emergency = self.controller, self.w.emergency
        c.active = dict(action="close_both", device="phone")
        c.dialog_owner = "phone"
        self.assertTrue(c._can_stop_operation(True))
        emergency.commit()
        try:
            self.assertFalse(c._can_stop_operation(True))
            with patch.object(self.w, "_active_task_name", "兩邊平倉", create=True), \
                    self.assertRaisesRegex(ValueError, "已經開始平倉，不能停止"):
                c._dialog_command("phone", "a" * 16, "stop", {})
            self.assertFalse(emergency.event.is_set())
        finally:
            emergency.release()
            c.active = None

    def test_a_late_press_is_only_a_quick_note(self):
        page = "".join(v if isinstance(v, str) else v.decode("utf-8", "ignore")
                       for item in ASSETS.values() for v in (item if isinstance(item, tuple) else (item,))
                       if isinstance(v, (str, bytes)))
        self.assertIn('e.message.includes("不能停止")?pipToast(e.message)', page)


class PhoneProgressTests(unittest.TestCase):
    def rows(self, done=(), **kw):
        from trading_helper.trade_notice import fill_progress
        return [(r["label"], r["done"]) for r in fill_progress(dict(
            dict(done=frozenset(done), entry=True, sync=True, roles=("internal",)), **kw))]

    def test_one_side_entered_at_once_is_one_step(self):
        self.assertEqual(self.rows(together=True), [("場內填寫並進場", False)])
        self.assertEqual(self.rows(["form_internal"], together=True), [("場內填寫並進場", False)])
        self.assertEqual(self.rows(["entered_internal"], together=True), [("場內填寫並進場", True)])
        self.assertEqual(self.rows(together=True, roles=("external",)), [("場外填寫並進場", False)])
        self.assertEqual(self.rows(together=True, entry=False), [("場內填寫", False)])   # fill only

    def test_with_a_countdown_it_stays_two_steps(self):
        self.assertEqual(self.rows(["form_internal"]), [("場內填寫", True), ("場內進場", False)])

    def test_never_entered_but_not_filled(self):
        self.assertEqual(self.rows(["entered_internal"]), [("場內填寫", True), ("場內進場", True)])

    def test_both_sides_enter_as_one_step(self):
        self.assertEqual([label for label, _ in self.rows(roles=("internal", "external"))],
                         ["場內填寫", "場外填寫", "場內／外進場", "同步場外 SL／TP"])


if __name__ == "__main__":
    unittest.main()
