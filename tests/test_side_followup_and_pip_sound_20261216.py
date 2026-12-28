"""2026-12-16: (1) a run started again from a side-panel run's question
(重複進場, 再填入兩邊, 換算手數) is a side-panel run too, so its 快訊 is at
the bottom of the screen, not under the main window's 帳號進度; (2) the
phone PiP no longer keeps taking the sound from YouTube / music; (3) while
LAB operates the platforms, operation-busy.json says so (Jarvis card)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import inspect
import json
import tempfile
import time
import unittest
from pathlib import Path
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication, QMainWindow

from trading_helper import windows
from trading_helper.gui import TradingHelperApp, run_as_side, side_started
from trading_helper.remote_mobile import ASSETS, JS


class SideOriginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_lab_showing_the_main_window_again_minimised_calls_show_event(self):
        # Why the flag alone is not enough: hide() during the run, then
        # showMinimized() at its end, runs showEvent, which clears it.
        seen = []

        class Window(QMainWindow):
            def showEvent(self, event):
                seen.append(1)
                super().showEvent(event)

        window = Window()
        window.show()
        window.hide()
        seen.clear()
        window.showMinimized()
        self.assertEqual(seen, [1])
        window.close()

    def test_side_started_also_reads_the_side_panel_origin(self):
        self.assertTrue(side_started(SimpleNamespace(_side_fill_active=True)))
        self.assertTrue(side_started(SimpleNamespace(_side_fill_active=False, _side_last_origin=True)))
        self.assertFalse(side_started(SimpleNamespace(_side_fill_active=False, _side_last_origin=False)))
        self.assertFalse(side_started(MagicMock()))

    def test_run_as_side_marks_the_run_and_clears_when_nothing_started(self):
        app = SimpleNamespace(_side_fill_active=False, _active_tasks=0, _fill_waiting_for_sheet=None)
        during = []
        run_as_side(app, True, lambda: during.append(app._side_fill_active))
        self.assertEqual(during, [True])
        self.assertFalse(app._side_fill_active)          # nothing started: back off
        run_as_side(app, True, lambda: setattr(app, "_active_tasks", 1))
        self.assertTrue(app._side_fill_active)           # started: its own end clears it
        app._side_fill_active = False
        run_as_side(app, False, lambda: during.append(app._side_fill_active))
        self.assertEqual(during, [True, False])

    def duplicate(self, ui, proceed):
        data = {"key": "k", "entry": {"status": "complete", "time": "t", "details": "d"},
                "retryable": True,
                "request": {"profile_name": "A", "sheet_url": "s", "internal_platform": "cTrader",
                            "external_platform": "MT5", "item": ui.instruction,
                            "sync_sl_tp": True, "draw_tv": False, "draw_internal": False}}
        dialog = MagicMock()
        adjust, go = MagicMock(), MagicMock()     # keys: the program listens to their `clicked`
        dialog.addButton.side_effect = [adjust, go]
        dialog.clickedButton.return_value = go if proceed else adjust
        with patch("trading_helper.gui.QMessageBox") as box:
            box.return_value = dialog
            TradingHelperApp._show_duplicate_entry_decision(ui, data)
        return data

    def ui(self):
        ui = MagicMock()
        ui.profiles.active_name = "A"
        ui.store.data = {"sheet": {"spreadsheet_url": "s"}}
        ui.instruction = object()
        ui.internal_platform.currentText.return_value = "cTrader"
        ui.external_platform.currentText.return_value = "MT5"
        return ui

    def test_duplicate_question_after_a_side_run_keeps_the_main_window_away(self):
        ui = self.ui()
        ui._side_fill_active = False            # cleared when the run ended
        ui._side_last_origin = True             # but it was pressed in the panel
        self.duplicate(ui, proceed=False)
        ui.showNormal.assert_not_called()
        ui.activateWindow.assert_not_called()

    def test_duplicate_question_after_a_main_run_still_brings_the_main_window(self):
        ui = self.ui()
        ui._side_fill_active = False
        ui._side_last_origin = False
        self.duplicate(ui, proceed=False)
        ui.showNormal.assert_called_once()

    def test_the_balance_reentry_remembers_the_side_and_starts_as_side(self):
        ui = self.ui()
        ui._side_fill_active, ui._side_last_origin = False, True
        ui._balance_read_running = False
        ui._balance_reentry_pending = None
        ui._parameter_write_active = False
        ui._fill_waiting_for_sheet = None
        ui._manual_cash_today.return_value = False
        ui._phone_started_fill.return_value = False
        ui.auto_entry_on_fill_both.isChecked.return_value = True
        ui.parameter_inputs = {key: MagicMock() for key in ("expected_sl_combined", "internal_entry_price")}
        ui.emergency.event.is_set.return_value = False       # nobody pressed 停止
        TradingHelperApp._begin_balance_reentry(ui, {"request": {}}, ("k",))
        ui.read_internal_balance.assert_called_once_with("side")
        pending = ui._balance_reentry_pending
        self.assertIs(pending["side"], True)

        # The read, the sheet readback, then the run itself - as a side run.
        ui._side_fill_active = False
        ui.emergency.event.is_set.return_value = False
        ui._balance_reentry_context.return_value = pending["context"]
        ui.parameter_inputs = {}
        pending["input_texts"] = {}
        pending["data"] = {"request": dict(internal_platform="cTrader", external_platform="MT5",
                                           sync_sl_tp=True, draw_tv=False, draw_internal=False)}
        seen = []
        ui._active_tasks = 1
        ui._start.side_effect = lambda *_a, **_k: seen.append(ui._side_fill_active)
        TradingHelperApp._resume_balance_reentry(ui, pending)
        self.assertEqual(seen, [True])

    def test_contract_conversion_fills_again_the_side_way(self):
        seen = []
        owner = SimpleNamespace(
            profiles=SimpleNamespace(active_name="Alpha"),
            store=SimpleNamespace(data={"sheet": {"spreadsheet_url": "u"}}),
            instruction=SimpleNamespace(internal=SimpleNamespace(lot=Decimal("3.1"))),
            _refresh_random_tpsl=MagicMock(), _flash_with_phone=MagicMock(),
            signals=SimpleNamespace(error=SimpleNamespace(emit=MagicMock())),
            _side_fill_active=False, _side_last_origin=True,
            _active_tasks=1, _fill_waiting_for_sheet=None)
        owner._start_fill_worker = lambda *_a: seen.append(owner._side_fill_active)
        data = {"profile_name": "Alpha", "sheet_url": "u", "message": "換算。",
                "request": (("internal", "external"), {"internal": "cTrader"}),
                "role": "internal", "lot": Decimal("3.1")}
        with patch("trading_helper.gui.QTimer.singleShot", lambda _ms, _ctx, fn: fn()):
            TradingHelperApp._after_contract_converted(owner, data)
        self.assertEqual(seen, [True])

    def test_fill_again_reads_the_side_before_the_box_opens(self):
        source = inspect.getsource(TradingHelperApp._show_error)
        self.assertLess(source.index("side = side_started(self)"), source.index("box.exec()"))


class PipSoundTests(unittest.TestCase):
    """Runs the phone's own 「pause」 handler and tap check."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        script = ASSETS["/app.js"][1]
        handlers = script[script.index('v.addEventListener("waiting",'):script.index("try{if(navigator.mediaSession){")]
        tap = script[script.index("function pipTapped("):script.index('document.addEventListener("touchstart"')]
        result = self.engine.evaluate('''
            var now = 100000, notes = [], plays = 0, restored = 0;
            Date.now = () => now;
            var v = {muted: false, readyState: 4, on: {},
                     addEventListener(name, f) { this.on[name] = f; },
                     play() { plays++; return {catch(f) {}}; }};
            var pip = {video: v};
            function pipActive() { return true; }
            function pipNote(reason) { notes.push(reason); }
            function pipAutoMute() { return true; }
            function pipMeta() {}
            function pipResume() {}
            function pipRestoreSound() { restored++; }
            function setTimeout() {}
        ''' + handlers + tap)
        self.assertFalse(result.isError(), result.toString())

    def js(self, code):
        result = self.engine.evaluate(code)
        self.assertFalse(result.isError(), result.toString())
        return result

    def test_youtube_started_again_soon_after_gets_the_sound(self):
        # The 08:30 fight: play on with the sound, its own reload 「waiting」,
        # YouTube started again, paused, played on again, ... five times.
        self.js('v.on.waiting(); now += 3000; v.on.pause();')
        self.assertFalse(self.js('v.muted').toBool())
        self.js('v.on.waiting(); now += 3000; v.on.pause();')
        self.assertTrue(self.js('v.muted').toBool())
        self.assertTrue(self.js('pip.autoMuted').toBool())
        self.assertEqual(self.js('notes.join()').toString(), "waiting,paused_stall,waiting,paused")

    def test_a_stall_long_after_the_last_one_still_plays_on_with_the_sound(self):
        self.js('v.on.waiting(); now += 3000; v.on.pause();')
        self.js('now += 31000; v.on.waiting(); now += 1000; v.on.pause();')
        self.assertFalse(self.js('v.muted').toBool())
        self.assertEqual(self.js('notes.join()').toString(), "waiting,paused_stall,waiting,paused_stall")

    def test_paused_soon_after_the_sound_was_turned_on_gives_it_away(self):
        self.js('pip.soundAt = now; now += 5000; v.on.waiting(); now += 1000; v.on.pause();')
        self.assertTrue(self.js('v.muted').toBool())

    def test_only_a_tap_takes_the_sound_back(self):
        self.js('pipTapped([100, 200], {clientX: 104, clientY: 196});')
        self.assertEqual(self.js('restored').toInt(), 1)
        self.js('pipTapped([100, 200], {clientX: 100, clientY: 320});')   # a scroll
        self.js('pipTapped(null, {clientX: 100, clientY: 200});')
        self.assertEqual(self.js('restored').toInt(), 1)

    def test_coming_back_to_the_page_does_not_take_the_sound(self):
        self.assertNotIn('"visibilitychange",()=>{if(!document.hidden)pipRestoreSound();}', JS)
        self.assertNotIn('"touchstart",pipRestoreSound', JS)
        self.assertIn("if(!v.muted)pip.soundAt=Date.now();", JS)

    def test_stopped_for_another_app_stays_stopped_while_in_pip(self):
        # A page in PiP never reports hidden: 「yielded and hidden」 never held.
        self.assertNotIn("pip.yielded&&document.hidden", JS)


class OperationBusyFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "operation-busy.json"
        item = patch.object(windows, "_busy_file", lambda: self.file)
        item.start()
        self.addCleanup(item.stop)

    def test_there_while_operating_and_gone_after(self):
        with windows.operation_busy("填入兩邊與自動進場"):
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self.assertEqual(data["by"], "LAB")
            self.assertEqual(data["what"], "填入兩邊與自動進場")
            self.assertGreater(data["until"], time.time() + windows.BUSY_SECONDS - 2)
            self.assertLessEqual(data["until"], time.time() + windows.BUSY_SECONDS + 1)
        self.assertFalse(self.file.exists())

    def test_nested_or_overlapping_operations_keep_it_until_the_last_ends(self):
        outer = windows.operation_busy("兩邊平倉")
        outer.__enter__()
        with windows.operation_busy("同步 SL/TP"):
            pass
        self.assertTrue(self.file.exists())
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8"))["what"], "兩邊平倉")
        outer.__exit__(None, None, None)
        self.assertFalse(self.file.exists())

    def test_renewed_while_the_operation_goes_on(self):
        with patch.object(windows, "BUSY_RENEW", 0.05):
            with windows.operation_busy("x"):
                first = json.loads(self.file.read_text(encoding="utf-8"))["until"]
                time.sleep(0.3)
                later = json.loads(self.file.read_text(encoding="utf-8"))["until"]
        self.assertGreater(later, first)
        self.assertFalse(self.file.exists())

    def test_an_error_inside_still_removes_it(self):
        with self.assertRaises(RuntimeError):
            with windows.operation_busy("x"):
                raise RuntimeError("stopped")
        self.assertFalse(self.file.exists())

    def test_every_platform_operation_writes_it(self):
        source = inspect.getsource(TradingHelperApp._start)
        self.assertIn("operation_busy(name), platforms_on_top():", source)
        self.assertEqual(source.count("operation_busy(name)"), 2)


if __name__ == "__main__":
    unittest.main()
