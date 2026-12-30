"""其他裝置 / 無 platform choices: one-side countdown entry. Offline mocks only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from trading_helper import gui
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, DemoAccount
from trading_helper.windows import AutomationError
from test_auto_entry_state_machine import FakeBrokerPort, instruction
import test_compact_followup_controls as ui_fixture


class RunSingleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.journal = AutoEntryJournal(Path(self.temp.name) / "journal.json")
        self.port = FakeBrokerPort()
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda _m: None)
        self.item = instruction()

    def tearDown(self):
        self.temp.cleanup()

    def test_internal_only_sends_exactly_one_side_and_checks_protection(self):
        pos = self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.assertEqual(pos.ticket, "T-internal")
        roles = {event[1] for event in self.port.events if event[0] == "submit"}
        self.assertEqual(roles, {"internal"})
        self.assertIn(("protected", "T-internal"), self.port.events)
        self.assertEqual(self.journal.entry(self.flow.last_key)["status"], "complete")

    def test_external_only_never_touches_internal(self):
        self.flow.run_single(self.item, "external", "MT5", "P", "S")
        self.assertFalse([e for e in self.port.events if len(e) > 1 and e[1] == "internal"])

    def test_repeat_while_position_is_open_is_refused_before_any_click(self):
        position = self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.port.open_positions["internal"] = (position,)
        self.port.events.clear()
        with self.assertRaises(AutomationError):
            self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.assertNotIn(("submit", "internal"), self.port.events)

    def test_test_scheme_may_repeat_the_same_values(self):
        self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        prepared = self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S",
                                            allow_repeat=True)
        again = self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S",
                                         allow_repeat=True)
        self.assertNotEqual(prepared["key"], again["key"])        # own journal entry each time
        self.port.open_positions["internal"] = (object(),)
        with self.assertRaises(AutomationError):                  # an open position still stops
            self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S", allow_repeat=True)

    def test_existing_position_or_unverified_account_sends_nothing(self):
        self.port.open_positions["internal"] = (object(),)
        with self.assertRaises(AutomationError):
            self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.port.open_positions["internal"] = ()
        self.port.accounts["internal"] = DemoAccount("cTrader", "1", "", True, False)
        with self.assertRaises(AutomationError):
            self.flow.run_single(self.item, "internal", "cTrader", "P", "S")
        self.assertNotIn(("submit", "internal"), self.port.events)


class PlatformChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui_fixture.CompactFollowUpControlsTests.setUpClass.__func__(cls)
        cls.qtapp = QApplication.instance()
    setUp = ui_fixture.CompactFollowUpControlsTests.setUp
    tearDown = ui_fixture.CompactFollowUpControlsTests.tearDown

    def test_blank_platform_never_selects_the_separator(self):
        self.assertEqual(gui.platform_index(self.w.internal_platform, ""), -1)
        self.assertEqual(gui.platform_index(self.w.internal_platform, "其他裝置"), 3)

    def test_no_calibration_or_bind_dot_for_other_device_or_none(self):
        w = self.w
        w.show_calibration_badges.setChecked(True)
        w.store.data["platforms"].setdefault("MT5", {})["points"] = {}
        w.internal_platform.setCurrentText("cTrader")
        w.external_platform.setCurrentText("其他裝置")
        w._refresh_calibration_badges()
        dots = w._calibration_badge_labels

        def shown(name):
            button = w.action_buttons[name]
            return dots[button].isVisibleTo(button)
        self.assertFalse(shown("校準 MT5"))
        self.assertFalse(shown("綁定場外視窗"))
        w.external_platform.setCurrentText("MT5")
        w._refresh_calibration_badges()
        self.assertTrue(shown("校準 MT5"))

    def test_both_sides_without_a_platform_are_blocked(self):
        w = self.w
        w.instruction = instruction()
        with patch.object(gui.QMessageBox, "warning") as warning:
            w.internal_platform.setCurrentText("無")
            w.external_platform.setCurrentText("其他裝置")
        self.assertIn("至少要有一邊", warning.call_args.args[2])
        self.assertEqual(w.external_platform.currentText(), "MT5")   # put back
        self.assertEqual(w.internal_platform.currentText(), "無")

    def test_other_device_fills_only_the_real_side(self):
        w = self.w
        w.instruction = instruction()
        w.internal_platform.setCurrentText("cTrader")
        w.external_platform.setCurrentText("其他裝置")
        with patch.object(w, "_unconfirmed_fill_fields", return_value=[]), \
                patch.object(w, "_fill_calibration_missing", return_value=[]), \
                patch.object(w, "_maybe_adjust_repeated_expected_sl",
                             side_effect=lambda c, **k: (c, False)), \
                patch.object(w, "_start_fill_worker") as start:
            w.fill_both()
        roles, platforms = start.call_args.args
        self.assertEqual(roles, ("internal",))
        self.assertEqual(platforms["single_mode"], "other")

    def _flow_patches(self, run_single=None, prepare=None):
        from types import SimpleNamespace
        w = self.w
        w.instruction = instruction()
        form = patch.object(gui.DemoUiBrokerPort, "submit_once")
        self.form_check = form.start()
        self.addCleanup(form.stop)
        prepared = {"account": None, "key": "k", "before": (), "symbol": "XAUUSD"}
        pos = SimpleNamespace(entry_price=D("4100"), ticket="T1")
        return (
            patch.object(AutoEntryWorkflow, "prepare_single",
                         side_effect=prepare or (lambda *a, **k: prepared)),
            patch.object(AutoEntryWorkflow, "run_single",
                         side_effect=run_single or (lambda *a, **k: pos)),
            patch.object(w.automation, "fill"),
        )

    def test_only_the_test_scheme_allows_a_repeat(self):
        w = self.w
        prep, run, fill = self._flow_patches()
        with prep as prepare, run, fill:
            w._single_entry_task(dict(role="internal", platform="MT5", seconds=0))
        self.assertEqual(prepare.call_args.kwargs["allow_repeat"],
                         w.profiles.active_name == gui.TEST_PROFILE_NAME)

    def test_repeat_is_reported_before_the_form_is_filled(self):
        w = self.w

        def refuse(*a, **k):
            raise AutomationError("這筆單邊進場已有紀錄")

        prep, run, fill = self._flow_patches(prepare=refuse)
        with prep, run as run_single, fill as filled:
            with self.assertRaises(AutomationError):
                w._single_entry_task(dict(role="internal", platform="cTrader", seconds=5))
        filled.assert_not_called()
        run_single.assert_not_called()

    def test_filled_form_is_checked_before_the_countdown(self):
        w = self.w
        prep, run, fill = self._flow_patches()
        self.form_check.side_effect = AutomationError("手數讀回不符")
        with prep, run as run_single, fill:
            with self.assertRaises(AutomationError):
                w._single_entry_task(dict(role="internal", platform="cTrader", seconds=5))
        run_single.assert_not_called()
        self.assertTrue(self.form_check.call_args.kwargs.get("dry_run"))  # send key found, not clicked
        self.assertIsNone(getattr(w, "entry_countdown_deadline", None))   # never started counting

    def test_click_waits_for_zero_after_the_fresh_checks(self):
        import time
        from types import SimpleNamespace
        w = self.w
        seen = {}

        def run_single(*args, **kwargs):
            seen["started"] = time.monotonic()
            kwargs["before_click"]()           # fresh checks done, wait for zero
            seen["clicked"] = time.monotonic()
            return SimpleNamespace(entry_price=D("4100"), ticket="T1")

        prep, run, fill = self._flow_patches(run_single=run_single)
        with prep, run, fill, patch.object(type(w), "ENTRY_CLICK_LEAD", 0.3):
            begun = time.monotonic()
            w._single_entry_task(dict(role="internal", platform="cTrader", seconds=0.6))
        self.assertLess(seen["started"] - begun, 0.5)          # checks start early
        self.assertGreaterEqual(seen["clicked"] - begun, 0.58)  # click at zero
        self.assertIsNone(w.entry_countdown_deadline)

    def test_escape_during_countdown_sends_nothing(self):
        from trading_helper.windows import EmergencyStopped
        w = self.w
        prep, run, fill = self._flow_patches()
        w.emergency.event.set()
        try:
            with prep, run as run_single, fill:
                with self.assertRaises(EmergencyStopped):
                    w._single_entry_task(dict(role="internal", platform="cTrader", seconds=5))
        finally:
            w.emergency.reset()
        run_single.assert_not_called()

    def test_none_side_with_auto_entry_enters_without_countdown(self):
        w = self.w
        prep, run, fill = self._flow_patches()
        with prep, run as run_single, fill:
            w._single_entry_task(dict(role="external", platform="MT5", seconds=0))
        self.assertNotIn("before_click", run_single.call_args.kwargs)

    def test_default_countdown_is_fifteen_seconds(self):
        self.w.store.data["ui"].pop("entry_countdown_seconds", None)
        self.assertEqual(self.w.entry_countdown_seconds(), 15)

    def test_phone_started_countdown_waits_for_phone_pip(self):
        import threading
        from types import SimpleNamespace
        w = self.w
        server = SimpleNamespace(pip_active=False)
        w.remote_controller = SimpleNamespace(server=server, active=None)
        phases = []

        def run_single(*args, **kwargs):
            phases.append(server.pip_active)
            return SimpleNamespace(entry_price=D("4100"), ticket="T1")

        prep, run, fill = self._flow_patches(run_single=run_single)
        threading.Timer(0.4, lambda: setattr(server, "pip_active", True)).start()
        with prep, run, fill, patch.object(type(w), "ENTRY_CLICK_LEAD", 0.05):
            w._single_entry_task(dict(role="internal", platform="cTrader", seconds=0.1, phone=True))
        self.assertEqual(phases, [True])      # never before the phone PiP was up
        w.remote_controller = None

    def test_computer_started_countdown_is_not_drawn_on_the_phone_pip(self):
        from types import SimpleNamespace
        w = self.w
        drawn = []

        def run_single(*args, **kwargs):
            drawn.append(w.entry_countdown_phone)
            return SimpleNamespace(entry_price=D("4100"), ticket="T1")

        prep, run, fill = self._flow_patches(run_single=run_single)
        with prep, run, fill, patch.object(type(w), "ENTRY_CLICK_LEAD", 0.05):
            w._single_entry_task(dict(role="internal", platform="cTrader", seconds=0.1))
        self.assertEqual(drawn, [False])


    def test_none_on_the_other_side_shows_the_entry_result_notice(self):
        w = self.w
        w._single_entry_dialog = None
        for role, side, phone in (("internal", "場內", False), ("external", "場外", True)):
            with patch.object(w, "_push_trade_message") as push,                     patch.object(w, "_open_entry_price_prompt") as prompt,                     patch.object(w, "_show_auto_entry_result") as notice:
                w._show_single_entry_done(dict(role=role, platform="cTrader", entry="4100.00",
                                               entry_value=D("4100"), sl="1", tp="2",
                                               internal_direction="BUY", other_device=False,
                                               phone=phone))
            report = notice.call_args.args[0]
            self.assertEqual(report["title"], f"{side}開倉已確認")
            self.assertIn(f"{side}成交價：4100.00", report["message"])
            self.assertTrue(report["fit"])
            self.assertEqual(push.called, phone)          # phone push only when started there
            prompt.assert_not_called()                    # nothing to set up elsewhere
        self.assertIsNone(w._single_entry_dialog)

    def test_short_result_notice_has_no_empty_space_below(self):
        w = self.w
        # A confirmed entry is a 快訊 now; a result to check keeps its box.
        w._show_auto_entry_result({"title": "進場結果待確認", "success": False, "fit": True,
                                   "message": "場內（cTrader）：已確認進場\n場內成交價：4100.00\n場內止盈止損：已核對"})
        dialog = w._auto_entry_receipt
        self.assertLess(dialog.height(), 220)
        dialog.close()

    def test_ctrader_entry_records_the_mt5_gap(self):
        from trading_helper import price_gap
        w = self.w

        class Sampler:
            error = ""

            def __init__(self, *_a, **k):
                opened.append(k.get("terminal"))

            def around(self, when):
                return []

            def nearest(self, when, within=1.0):
                return {"t": when, "bid": 4099.9, "ask": 4100.3, "symbol": "XAUUSD", "server": "Demo"}

            def stop(self):
                self.stopped = True
        opened = []
        prep, run, fill = self._flow_patches()
        done = []
        w.signals.single_entry_done.connect(done.append)
        # The 方案's own 場外 MT5 is the one compared with (not any open MT5).
        w._other_side_mt5_terminal = lambda role: f"C:/{role}/terminal64.exe"
        with prep, run as run_single, fill, patch.object(price_gap, "PriceGapSampler", Sampler),                 patch.object(price_gap, "record") as saved:
            w._single_entry_task(dict(role="internal", platform="cTrader", seconds=0,
                                      other_device=False))
        self.assertIn("before_click", run_single.call_args.kwargs)   # click time is taken
        self.assertIn("MT5 比價", done[-1]["price_gap"])
        single = done[-1]["single_target"]                           # 目前持倉 for this one side
        self.assertEqual((single["role"], single["platform"]), ("internal", "cTrader"))
        saved.assert_called_once()
        # 比價 and the 目前持倉 bar both read that same MT5.
        self.assertEqual(set(opened), {"C:/internal/terminal64.exe"})
        self.assertEqual(single["mt5_terminal"], "C:/internal/terminal64.exe")
        entry = saved.call_args.args[1]
        self.assertEqual((entry["profile"], entry["product"]),
                         (w.profiles.active_name, str(w._require_instruction().symbol)))
        self.assertIn("multiplier", entry)

    def test_an_index_gap_is_kept_as_outside_minus_inside(self):
        # 場外 alone on cTrader is compared with 場內's MT5: the other way
        # round, and only when that MT5 is this 方案's own 場內.
        import dataclasses
        from types import SimpleNamespace as NS
        from trading_helper import price_gap
        from trading_helper.auto_entry import AutoEntryWorkflow
        from test_index_products import read
        w = self.w
        item = dataclasses.replace(read("NAS100"), sheet_direction="SELL")
        w.instruction = item
        quote = {"internal": dict(bid=26601.75, ask=26602.55), "external": dict(bid=26590.8, ask=26591.6)}
        for role, fill, terminal, kept in (
                ("internal", "26590.8", "x", D("10.95")), ("external", "26602.55", "x", D("10.95")),
                ("external", "26602.55", "", None)):
            sampler = NS(error="", stop=lambda: None, around=lambda when: [],
                         nearest=lambda when, role=role: dict(quote[role], symbol="NAS100", server="Live"))
            w.automation.__dict__.pop("index_offsets", None)
            with self.subTest(role=role, terminal=terminal), \
                    patch.object(gui.DemoUiBrokerPort, "submit_once"), \
                    patch.object(AutoEntryWorkflow, "prepare_single",
                                 return_value=dict(account=None, key="k", before=(), symbol="NAS100")), \
                    patch.object(AutoEntryWorkflow, "run_single",
                                 return_value=NS(entry_price=D(fill), ticket="T1")), \
                    patch.object(w.automation, "fill"), \
                    patch.object(w, "_require_instruction", return_value=item), \
                    patch.object(price_gap, "PriceGapSampler", return_value=sampler), \
                    patch.object(price_gap, "record"), \
                    patch.object(w, "_other_side_mt5_terminal", return_value=terminal), \
                    patch.object(w, "_show_single_entry_done"):
                w._single_entry_task(dict(role=role, platform="cTrader", seconds=0))
                saved = w.automation.__dict__.get("index_offsets", {}).get("NAS100")
                self.assertEqual(saved and (saved[0], saved[2]), kept and (kept, w.profiles.active_name))

    def test_gap_compares_with_the_other_sides_own_mt5(self):
        w = self.w
        found = []

        def bound(app, platform, role, *, display_only=False):
            found.append((platform, role, display_only))
            raise RuntimeError("not bound")
        with patch("trading_helper.gui._bound_broker_main", bound):
            self.assertEqual(w._other_side_mt5_terminal("internal"), "")   # any MT5, as before
            w._other_side_mt5_terminal("external")
        self.assertEqual(found, [("MT5", "external", True), ("MT5", "internal", True)])
        window = object()
        with patch("trading_helper.gui._bound_broker_main", lambda *a, **k: window),              patch("trading_helper.mt5_native_readonly.terminal_path_for_window",
                   lambda main: Path("C:/IC/terminal64.exe") if main is window else None):
            self.assertEqual(w._other_side_mt5_terminal("internal"), str(Path("C:/IC/terminal64.exe")))

    def test_none_side_entry_is_marked_not_other_device(self):
        w = self.w
        prep, run, fill = self._flow_patches()
        done = []
        w.signals.single_entry_done.connect(done.append)
        with prep, run, fill:
            w._single_entry_task(dict(role="external", platform="MT5", seconds=0,
                                      other_device=False))
        self.assertFalse(done[-1]["other_device"])


class PriceGapTests(unittest.TestCase):
    def test_gap_uses_the_same_side_of_the_quote(self):
        from trading_helper.price_gap import gap_line, gap_result
        row = {"t": 1.0, "bid": 4100.20, "ask": 4100.40, "symbol": "XAUUSD", "server": "Demo"}
        buy = gap_result("BUY", D("4100.00"), row)
        self.assertEqual(buy["gap"], D("0.4"))
        self.assertIn("Ask 4100.40，差 +0.40（MT5 較高）", gap_line(buy))
        sell = gap_result("SELL", D("4100.50"), row)
        self.assertIn("MT5 較低", gap_line(sell))
        self.assertIn("沒有讀到", gap_line(gap_result("BUY", D("1"), None)))
        moved = gap_result("BUY", D("4100.00"), row, [dict(row, ask=4100.35), row, dict(row, ask=4100.50)])
        self.assertIn("送單前後 1 秒 MT5 Ask 在 4100.35～4100.50", gap_line(moved))
        self.assertNotIn("送單前後", gap_line(buy))

    def test_nearest_quote_to_the_click(self):
        from trading_helper import price_gap
        sampler = price_gap._NoSampler() if hasattr(price_gap, "_NoSampler") else None
        real = price_gap.RealPriceGapSampler.__new__(price_gap.RealPriceGapSampler)
        real.rows = [{"t": 10.0}, {"t": 10.4}, {"t": 13.0}]
        self.assertEqual(real.nearest(10.3)["t"], 10.4)
        self.assertEqual([r["t"] for r in real.around(10.2)], [10.0, 10.4])
        self.assertIsNone(real.nearest(20.0))
        del sampler


class DialogPlacementTests(unittest.TestCase):
    def test_dialog_of_a_hidden_main_window_opens_mid_screen(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from trading_helper.window_chrome import ThemedDialog
        QApplication.instance() or QApplication([])
        owner = QWidget()                      # hidden, like the main window during a fill
        owner.setGeometry(100, 120, 600, 400)
        dialog = ThemedDialog(owner)
        QVBoxLayout(dialog)
        dialog.resize(200, 100)
        dialog.show()
        # Mid-PROGRAM (where the hidden main window sits), like other notices.
        self.assertLess(abs(dialog.frameGeometry().center().x() - owner.geometry().center().x()), 30)
        self.assertLess(abs(dialog.frameGeometry().center().y() - owner.geometry().center().y()), 30)
        self.assertEqual((dialog.width(), dialog.height()), (200, 100))   # moved, never resized
        dialog.close()
        moved = ThemedDialog(owner)
        QVBoxLayout(moved)
        moved.move(5, 7)                       # placed on purpose: kept
        moved.show()
        self.assertEqual((moved.x(), moved.y()), (5, 7))
        QApplication.processEvents()            # deferred taskbar fix-up runs while alive
        moved.close()
        self._keep = (owner, dialog, moved)


class FlashToastTests(unittest.TestCase):
    def test_pops_up_then_goes_away_by_itself(self):
        from PySide6.QtWidgets import QWidget
        QApplication.instance() or QApplication([])
        parent = QWidget()
        parent.resize(300, 200)
        parent.show()
        toast = gui.flash_toast(parent, "已複製 4041.70", ms=100)
        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.text(), "已複製 4041.70")
        # Hidden by itself (allow a busy event loop a little longer).
        import time
        deadline = time.monotonic() + 3
        while toast.isVisible() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertFalse(toast.isVisible())
        parent.close()


class CancelBeforeClickTests(RunSingleTests):
    def test_cancel_while_waiting_records_no_send_and_allows_retry(self):
        from trading_helper.windows import EmergencyStopped

        def stop():
            raise EmergencyStopped("ESC")

        with self.assertRaises(EmergencyStopped):
            self.flow.run_single(self.item, "internal", "cTrader", "P", "S", before_click=stop)
        self.assertNotIn(("submit", "internal"), self.port.events)
        self.assertEqual(self.journal.status(self.flow.last_key), "cancelled_before_click")
        self.flow.prepare_single(self.item, "internal", "cTrader", "P", "S")  # not a repeat


if __name__ == "__main__":
    unittest.main()
