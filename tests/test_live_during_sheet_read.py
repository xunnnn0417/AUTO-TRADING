"""Sheet reads keep quotes alive; overlapping platform work still pauses them."""
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import gui


class LiveDuringSheetReadTests(unittest.TestCase):
    def setUp(self):
        data = {"sheet": {}, "platforms": {"MT5": {"window_title": {"external": "terminal"}}}}
        self.app = NS(
            _active_tasks=0, _live_pause_tasks=0, _update_in_progress=False,
            _update_lock=threading.Lock(), _fill_task_lock=threading.Lock(),
            _live_configs={"Exam": None}, _live_configs_active="Exam",
            _live_configs_at=time.monotonic(), _live_resolving=None,
            _live_resolved={("Exam", "external", "terminal", ""): ("T", None, 7)},
            profiles=NS(active_name="Exam", names=lambda: ["Exam"]), store=NS(data=data),
            instruction=None, windows=NS(), log=MagicMock(),
            internal_platform=NS(currentText=lambda: "cTrader"),
            external_platform=NS(currentText=lambda: "MT5"),
            _balance_warning_active=lambda: False,
            emergency=NS(event=threading.Event(), reset=MagicMock()),
            signals=NS(**{name: MagicMock() for name in (
                "status", "error", "remote_task_result", "platform_launch_queued")}),
        )
        self.app._emit_task_error = lambda exc, message: gui.TradingHelperApp._emit_task_error(self.app, exc, message)
        self.workers = []

    def start(self, name, *, pause_live=True, fail=False):
        def task():
            if fail:
                raise RuntimeError("isolated failure")
        def thread(*, target, daemon):
            self.workers.append(target)
            return NS(start=lambda: None)
        with patch.object(gui.threading, "Thread", side_effect=thread), patch.object(gui.platform_launch, "keep_foreground"):
            gui.TradingHelperApp._start(self.app, name, task, hide_during=False, pause_live=pause_live)

    def busy(self):
        with patch("trading_helper.live_pnl._window_alive", return_value=True):
            gui.TradingHelperApp._refresh_live_context(self.app)
        return self.app._live_ctx["busy"]

    def test_sheet_read_keeps_quote_context_running_until_finished(self):
        self.start("讀取中", pause_live=False)
        self.assertEqual(self.app._active_tasks, 1)
        self.assertFalse(self.busy())
        self.workers[0]()
        self.assertEqual(self.app._active_tasks, 0)
        self.assertEqual(self.app._live_pause_tasks, 0)

    def test_platform_work_still_pauses_quotes_even_when_sheet_read_finishes(self):
        self.start("讀取中", pause_live=False)
        self.start("同步到場外", pause_live=False)  # cannot override platform safety
        self.assertTrue(self.busy())
        self.workers[0]()
        self.assertTrue(self.busy())
        self.workers[1]()
        self.assertFalse(self.busy())

    def test_failure_releases_only_its_own_pause(self):
        self.start("離線工作", fail=True)
        self.start("讀取中", pause_live=False)
        self.assertTrue(self.busy())
        self.workers[0]()
        self.assertFalse(self.busy())
        self.assertEqual(self.app._active_tasks, 1)
        self.workers[1]()
        self.assertEqual(self.app._live_pause_tasks, 0)

    def test_updating_program_still_pauses_quotes(self):
        self.app._update_in_progress = True
        self.assertTrue(self.busy())

    def test_actual_sheet_read_entry_keeps_quotes_running(self):
        manager = NS(busy=False, begin_sheet=MagicMock(), drop_held=MagicMock())
        self.app._sheet_balance_sync = lambda: manager
        self.app._show_trade_sheet_settings = MagicMock()
        self.app._trade_settings_context = lambda: ()
        self.app._refresh_ruler = MagicMock()
        self.app._read_sheet_task = MagicMock()
        workers = []
        def thread(*, target, daemon):
            workers.append(target)
            return NS(start=lambda: None)
        self.app._start = lambda *a, **kw: gui.TradingHelperApp._start(self.app, *a, **kw)
        with patch.object(gui.threading, "Thread", side_effect=thread), patch.object(gui.platform_launch, "keep_foreground"):
            gui.TradingHelperApp.read_sheet(self.app)
        self.assertEqual(self.app._active_tasks, 1)
        self.assertFalse(self.busy())
        manager.begin_sheet.assert_called_once()
        workers[0]()

    def test_switch_to_single_profile_uses_its_quote_without_waiting_for_sheet(self):
        self.app.profiles.active_name = "Funded"
        self.app.single_live = NS(targets={"Funded": {"ticket": "one"}}, quote=lambda: {"bid": 20})
        self.app._after_close_cards = lambda: {}
        self.app._live_shown_name = lambda *a: gui.TradingHelperApp._live_shown_name(self.app, *a)
        raw = {"profile": "Exam", "choices": ["Exam"], "state": {"price": 10}}
        with patch("trading_helper.single_live.target_state", return_value={"price": 20}):
            shown = gui.TradingHelperApp._merge_single_live(self.app, raw)
        self.assertEqual(shown, {"profile": "Funded", "choices": ["Exam", "Funded"], "state": {"price": 20},
                                 "states": {"Exam": {"price": 10}}})
        self.assertEqual(raw["profile"], "Exam")  # cached MT5 state remains intact
        self.app._live_prefer = "Exam"
        with patch("trading_helper.single_live.target_state", return_value={"price": 21}):
            shown = gui.TradingHelperApp._merge_single_live(self.app, raw)
        self.assertEqual(shown["states"], {"Funded": {"price": 21}})   # the other one keeps moving too
        self.assertEqual(shown["profile"], "Exam")
        self.assertEqual(shown["state"]["price"], 10)

    def test_position_selector_republishes_cached_state_immediately(self):
        self.app._live_ctx = {"busy": False, "prefer": None}
        self.app._after_close_user_action = MagicMock()
        self.app._after_close_cards = lambda: {}
        self.app._start_after_close_countdown = MagicMock()
        self.app._on_live_raw = MagicMock()
        gui.TradingHelperApp.set_live_preference(self.app, "Funded")
        self.assertEqual(self.app._live_ctx["prefer"], "Funded")
        self.app._on_live_raw.assert_called_once_with(None, rerun=True)
