"""場內實際餘額: parsing, cTrader OCR guard rails, MT5 read-only account check."""
import copy
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from trading_helper import balance_reader as br
from trading_helper.windows import AutomationError, WindowInfo


class ParseTests(unittest.TestCase):
    def test_common_formats_and_ocr_misreads(self):
        for text, value in (("$ 5 002 318.58", "5002318.58"), ("5,002,318.58", "5002318.58"),
                            ("C5.002318.58", "5002318.58"), ("$0.00", "0.00"), ("12345", "12345")):
            self.assertEqual(br.parse_balance_text(text), Decimal(value), text)
        self.assertIsNone(br.parse_balance_text("N/A"))


def box(cx, cy, w=60, h=12):
    return [[cx - w, cy - h], [cx + w, cy - h], [cx + w, cy + h], [cx - w, cy + h]]


class CTraderTests(unittest.TestCase):
    window = WindowInfo(1, "cTrader", 0, 0, 800, 600)

    def test_header_value_is_used_without_any_screen_reading(self):
        with patch("trading_helper.windows._native_names_by_automation_id",
                   return_value=["$ 5 002 318.58 • 1:1000"]):
            value = br.read_ctrader_balance(self.window, capture=lambda h: self.fail("no capture"))
        self.assertEqual(value, Decimal("5002318.58"))

    def read_bottom(self, results):
        calls = iter(results)
        return br.read_ctrader_balance(self.window, header=lambda h: None,
                                       capture=lambda h: np.zeros((600, 800, 3), np.uint8),
                                       ocr=lambda image: next(calls))

    def test_bottom_balance_cell_found_without_calibration(self):
        strip = [(box(150, 20), "Balance", 1.0), (box(340, 20), "Equity", 1.0),
                 (box(160, 60), "$ 5 002 318.58", 0.93), (box(350, 60), "$ 5 002 400.00", 0.93)]
        self.assertEqual(self.read_bottom([strip, strip]), Decimal("5002318.58"))

    def test_refuses_when_unreadable_or_readings_disagree(self):
        other = [(box(150, 20), "Balance", 1.0), (box(160, 60), "5002313.58", 0.9)]
        strip = [(box(150, 20), "Balance", 1.0), (box(160, 60), "5002318.58", 0.9)]
        with self.assertRaises(AutomationError):
            self.read_bottom([strip, other])
        with self.assertRaises(AutomationError):
            self.read_bottom([[], []])


class Mt5Tests(unittest.TestCase):
    expected = SimpleNamespace(verified=True, account_id="123456", server="Demo-Server")

    def sdk(self, login="123456", server="Demo-Server"):
        return SimpleNamespace(initialize=lambda **k: True, shutdown=lambda: None,
                               account_info=lambda: SimpleNamespace(login=login, server=server, balance=10123.45))

    def test_reads_balance_of_the_bound_account(self):
        with patch.object(Path, "is_file", return_value=True):
            value = br.read_mt5_balance(self.expected, terminal_path=Path("terminal64.exe"), sdk=self.sdk())
        self.assertEqual(value, Decimal("10123.45"))

    def test_refuses_another_account(self):
        with patch.object(Path, "is_file", return_value=True), self.assertRaises(AutomationError):
            br.read_mt5_balance(self.expected, terminal_path=Path("terminal64.exe"), sdk=self.sdk(login="999999"))


if __name__ == "__main__":
    unittest.main()


import test_compact_followup_controls as fixtures  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from trading_helper import gui  # noqa: E402


def _setup_without_day_start_question(self):
    """These tests are about reading the balance; 今天的初始餘額 has its own tests."""
    fixtures.CompactFollowUpControlsTests.setUp(self)
    patcher = patch.object(type(self.w), "_maybe_record_day_start")
    patcher.start()
    self.addCleanup(patcher.stop)


class ApplyBalanceTests(unittest.TestCase):
    setUp = _setup_without_day_start_question
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def click(self, label):
        def exec_(box):
            box._clicked_button = next((b for b in box._buttons if b.text() == label), None)
            return 0
        return patch.object(gui.ThemedMessageBox, "exec", exec_)

    def test_button_exists_and_fills_straight_away_without_a_question(self):
        self.assertEqual(self.w.read_balance_button.objectName(), "readInternalBalance")
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("")
        with patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "5002318.58"})
        self.assertEqual(field.text(), "5002318.58")

    def test_error_is_shown_and_nothing_filled(self):
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("100")
        with patch.object(gui.ThemedMessageBox, "warning") as warning:
            self.w._apply_internal_balance_read({"platform": "MT5", "error": "讀不到"})
        warning.assert_called_once()
        self.assertEqual(field.text(), "100")

class SameBalanceNoteTests(unittest.TestCase):
    """Own class: not repeated by every ApplyBalanceTests subclass."""
    setUp = _setup_without_day_start_question
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_same_as_sheet_fills_nothing_and_shows_a_fading_note(self):
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("")
        with patch.object(self.w, "_sheet_internal_balance", return_value=Decimal("5002318.58")), \
             patch.object(gui, "flash_toast") as toast, \
             patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "5002318.58"})
        self.assertEqual(field.text(), "")                       # nothing filled
        self.assertEqual(self.w._balance_button_state, "idle")   # read key, no check
        toast.assert_called_once_with(self.w, gui.TradingHelperApp.BALANCE_SAME_NOTE, 2500)
        self.assertEqual(self.w.balance_same_note["id"], 1)      # the phone shows it too
        # A different number is filled as before.
        with patch.object(self.w, "_sheet_internal_balance", return_value=Decimal("5002318.58")):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "5002400.00"})
        self.assertEqual(field.text(), "5002400.00")

    def test_phone_read_with_same_balance_only_tells_the_phone(self):
        self.w._balance_read_origin = "phone"
        with patch.object(self.w, "_sheet_internal_balance", return_value=Decimal("10.00")), \
             patch.object(gui, "flash_toast") as toast:
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "10"})
        toast.assert_not_called()
        self.assertEqual(self.w.balance_same_note["text"], "場內餘額跟試算表一樣，沒有更新")


class AfterCloseTests(ApplyBalanceTests):
    def test_tp_sl_hit_reads_with_tilde_updates_then_tells_the_phone(self):
        field = self.w.parameter_inputs["internal_balance"]
        self.w.internal_platform.setCurrentText("cTrader")
        with patch.object(self.w, "read_internal_balance") as read, \
             patch.object(self.w, "can_update", return_value=True):
            self.w._live_pnl_closed({"ticket": 1})
        read.assert_called_once_with("auto")
        self.assertEqual(field.text(), "~")
        self.w._balance_read_origin = "auto"  # what read_internal_balance("auto") records
        from test_progress_ruler import instruction
        self.w.instruction = instruction()  # a sheet already read, as after a trade
        with patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")), \
             patch.object(self.w, "_write_trade_parameter_values") as write:
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "51234.5"})
        # The new balance, and 每日盈虧 follows by what the balance moved (as
        # 「~餘額」 does by hand: 54551 -> 51234.50). LAB writes the two itself;
        # they are no longer put in the box and sent with 「更新」.
        write.assert_called_once()
        self.assertEqual(write.call_args.args[0], {"internal_balance": "51234.50", "daily_pnl": "-3316.50"})
        self.assertEqual(field.text(), "")
        with patch.object(self.w, "_push_trade_message") as push:
            self.w._send_after_close_summary()
        title, body = push.call_args.args
        self.assertIn("餘額已更新", title)
        if "場外止盈" in body and "場外止損" in body:
            self.assertLess(body.index("場外止盈"), body.index("場外止損"))

    def test_unknown_opening_scheme_means_no_automatic_update(self):
        with patch.object(self.w, "read_internal_balance") as read,              patch.object(self.w, "_push_trade_message") as push:
            self.w._live_pnl_closed({"ticket": 1, "profile": "另一個方案"})
        read.assert_not_called()
        self.assertIn("沒有自動更新", push.call_args.args[1])

    def test_test_profile_never_reads_after_a_close(self):
        self.w.internal_platform.setCurrentText("cTrader")
        with patch.object(type(self.w.profiles), "active_name",
                          new_callable=lambda: property(lambda _s: gui.TEST_PROFILE_NAME)), \
             patch.object(self.w, "can_update", return_value=True), \
             patch.object(self.w, "read_internal_balance") as read, \
             patch.object(gui.QMessageBox, "question") as ask:
            self.w._after_close_update()
        ask.assert_not_called()                    # 測試: no question at all
        read.assert_not_called()
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "")

    def _background_run(self, platform_balances, *, other="無", internal="cTrader"):
        """Close in 「開單方案」 while another 方案 is open; returns the fake reader."""
        from types import SimpleNamespace
        from test_progress_ruler import instruction
        config = copy.deepcopy(self.w.store.data)
        config["ui"].update(internal_platform=internal, external_platform=other)
        reader = SimpleNamespace(
            read=lambda _sheet: instruction(),          # 場內餘額 54551, 每日 0
            write_field_values=Mock(return_value={"internal_balance": "C6", "daily_pnl": "C7"}),
            read_field_values=Mock(),
            read_a1_values=Mock(return_value={}))

        def written(_sheet, fields, source_row=None):
            values = reader.write_field_values.call_args.args[1]
            return {"C6": values["internal_balance"], "C7": values["daily_pnl"]}
        reader.read_field_values.side_effect = written
        balances = iter(platform_balances)

        class Now:  # run the worker right here, in order
            def __init__(self, target, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)
        with patch.object(self.w.profiles, "names", return_value=[self.w.profiles.active_name, "開單方案"]), \
             patch.object(self.w.profiles, "load_profile", return_value=config), \
             patch.object(self.w, "reader", reader), \
             patch.object(self.w, "_read_profile_balance", side_effect=lambda *_a: next(balances)), \
             patch.object(gui.threading, "Thread", Now), \
             patch.object(gui.time, "sleep"), \
             patch.object(self.w, "switch_profile", side_effect=AssertionError("switched")), \
             patch("trading_helper.demo_broker_port.DemoUiBrokerPort.snapshot_positions",
                   side_effect=RuntimeError("no platform in tests")), \
             patch.object(self.w, "_after_close_notice") as notice:
            self.w._live_pnl_closed({"ticket": 1, "outcome": "tp", "profile": "開單方案"})
        return reader, notice

    def test_other_scheme_is_updated_in_the_background_without_switching(self):
        reader, notice = self._background_run([Decimal("55000.00")], other="其他裝置")
        written = reader.write_field_values.call_args.args[1]
        self.assertEqual(written, {"internal_balance": "55000.00", "daily_pnl": "449.00"})
        title, body = notice.call_args.args
        self.assertIn("餘額已更新", title)
        self.assertIn("方案「開單方案」：場內餘額 55,000.00", body)
        self.assertIn("其他裝置那一邊（場外）", body)

    def test_background_same_balance_rereads_then_writes_nothing(self):
        reader, notice = self._background_run([Decimal("54551")] * 6)
        reader.write_field_values.assert_not_called()
        title, body = notice.call_args.args
        self.assertEqual(title, "場內平倉待確認 · 餘額未更新")
        self.assertIn("沒有寫回試算表", body)
        # Updated on a later read: written as usual.
        reader, notice = self._background_run([Decimal("54551"), Decimal("54000")])
        self.assertEqual(reader.write_field_values.call_args.args[1]["internal_balance"], "54000.00")

    def test_background_stops_when_the_readback_differs(self):
        from types import SimpleNamespace
        reader, notice = self._background_run([Decimal("55000")])
        self.assertIn("餘額已更新", notice.call_args.args[0])
        with patch.object(self.w, "_after_close_notice") as stop:
            self.w._after_close_background_done({"profile": "開單方案", "kind": "error", "error": "讀回不一樣"})
        self.assertIn("已停止", stop.call_args.args[1])

    def test_active_scheme_same_balance_rereads_then_stops_without_writing(self):
        field = self.w.parameter_inputs["internal_balance"]
        self.w._balance_read_origin = "auto"
        self.w._balance_before_close = Decimal("54551")
        self.w._same_balance_retries = 1
        field.setText("~")
        with patch.object(gui.QTimer, "singleShot") as later, \
             patch.object(self.w, "_after_close_same_balance") as same:
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "54551"})
            later.assert_called_once()                   # read again shortly
            same.assert_not_called()
            self.w._balance_read_origin = "auto"
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "54551"})
        same.assert_called_once()
        self.assertEqual(field.text(), "")               # nothing written

    def test_same_balance_on_one_side_looks_at_the_position_again(self):
        name = self.w.profiles.active_name
        with patch.object(self.w, "_single_side_profiles", return_value=[(name, "internal", "cTrader", {})]), \
             patch.object(self.w, "_single_live_check") as check, \
             patch.object(self.w, "_after_close_notice") as notice:
            self.w._after_close_same_balance(name, Decimal("54551"))
        check.assert_called_once_with(name, discover=True)
        notice.assert_not_called()
        self.assertIn("正在確認場內持倉", self.w.balance_same_note["text"])
        # No position: told to check the platform.
        with patch.object(self.w, "_after_close_notice") as notice:
            self.w._single_live_checked({"profile": name, "discover": True, "positions": [],
                                         "role": "internal", "platform": "cTrader"})
        self.assertIn("已確認沒有持倉", notice.call_args.args[1])

    def test_internal_on_other_device_asks_for_the_balance(self):
        self.w.internal_platform.setCurrentText(gui.SIDE_OTHER)
        with patch.object(self.w, "read_internal_balance") as read, \
             patch.object(self.w, "_after_close_notice") as notice:
            self.w._after_close_update()
        read.assert_not_called()
        self.assertIn("輸入場內餘額", notice.call_args.args[1])

    def test_after_close_card_goes_away(self):
        name = self.w.profiles.active_name
        AT = gui.AFTER_CLOSE_CARD_SECONDS * 1000

        def countdown(calls):
            return next((c.args[-1] for c in calls if c.args[0] == AT), None)

        def make_card():
            with patch.object(self.w, "read_internal_balance"),                  patch.object(self.w, "can_update", return_value=True),                  patch.object(gui.QTimer, "singleShot") as later:
                self.w._live_pnl_closed({"ticket": 1, "outcome": "tp", "profile": name})
            self.assertIsNotNone(self.w.shown_after_close_card({"profile": name, "state": None}))
            return countdown(later.call_args_list)
        self.assertEqual(gui.AFTER_CLOSE_CARD_SECONDS, 30)

        # No other position: the card stays until a hand update starts the count.
        self.w._on_live_raw({"profile": name, "choices": [], "state": None})
        self.assertIsNone(make_card())
        with patch.object(gui.QTimer, "singleShot") as later:
            self.w._after_close_user_action()      # e.g. 更新 / 切換方案 by hand
            self.w._after_close_user_action()      # counting once is enough
        self.assertIsNotNone(self.w.after_close_card)
        starts = [c for c in later.call_args_list if c.args[0] == AT]
        self.assertEqual(len(starts), 1)
        starts[0].args[-1]()                         # 30 s later
        self.assertIsNone(self.w.after_close_card)

        other = {"profile": "另一個方案", "choices": ["另一個方案"], "state": {"x": 1}}
        self.w._on_live_raw(other)                 # another 方案 already open
        expire = make_card()
        self.assertIsNotNone(expire)               # counts at once
        self.w._on_live_raw(other)
        self.assertEqual(self.w.live_pnl_payload["state"], {"x": 1})
        self.assertEqual(self.w.live_pnl_payload["profile"], "另一個方案")
        self.assertIn(name, self.w.live_pnl_payload["choices"])  # closed and live both selectable
        self.w._after_close_user_action()          # does not erase another view's result
        self.assertIsNotNone(self.w.after_close_card)
        expire()
        self.assertIsNone(self.w.after_close_card)
        make_card()()                              # or after 30 s
        self.assertIsNone(self.w.after_close_card)

        make_card()
        self.w._on_live_raw({"profile": "另一個方案", "choices": ["另一個方案", "第三"],
                             "state": {"x": 1}})     # a new position anywhere
        self.assertIsNotNone(self.w.after_close_card)  # a third profile does not clear it
        self.assertEqual(self.w._live_prefer, "第三")

        make_card()
        self.w._auto_profile_switch = True
        self.w.switch_profile(name)                # automatic switch back keeps it
        self.w._auto_profile_switch = False
        self.assertIsNotNone(self.w.after_close_card)
        self.w.set_live_preference("另一個方案")    # picked by hand
        self.assertIsNotNone(self.w.after_close_card)
        self.w.set_live_preference(name)
        self.assertIsNotNone(self.w.shown_after_close_card())

    def test_only_a_real_change_by_hand_counts_for_the_card(self):
        changed = []
        self.w.signals.parameters_changed.connect(lambda: changed.append(1))
        old = {"B5": "100"}

        def write(values, auto=False):
            reader = self.w.reader
            with patch.object(self.w, "_start", side_effect=lambda _l, fn, **k: fn()),                  patch.object(reader, "read_field_values",
                              side_effect=[dict(old), {"B5": values["daily_pnl"]}]),                  patch.object(reader, "write_field_values", return_value={"daily_pnl": "B5"}),                  patch.object(reader, "read_a1_values", return_value={}),                  patch.object(self.w, "_read_sheet_task"),                  patch.object(self.w, "_record_daily_pnl_history"):
                self.w._auto_parameter_update = auto
                try:
                    self.w._write_trade_parameter_values(values, "每日獲利/虧損")
                finally:
                    self.w._auto_parameter_update = False
        write({"daily_pnl": "100.00"})          # 更新 / Enter with nothing new
        self.assertEqual(changed, [])
        write({"daily_pnl": "120"}, auto=True)  # the automatic balance update
        self.assertEqual(changed, [])
        write({"daily_pnl": "120"})             # a real change by hand
        self.assertEqual(changed, [1])

    def test_queued_automatic_update_stays_automatic(self):
        seen = []
        with patch.object(self.w, "update_all_trade_parameters",
                          side_effect=lambda: seen.append(self.w._auto_parameter_update)):
            self.w._parameter_pending_auto = True       # queued while a write was running
            self.w._retry_parameter_write()
            self.w._retry_parameter_write()             # a later retry is by hand again
        self.assertEqual(seen, [True, False])
        self.assertFalse(self.w._auto_parameter_update)

    def test_same_balance_after_close_is_flagged(self):
        from types import SimpleNamespace
        state = SimpleNamespace(balance=50000.0, win_hint=None, loss_hint=None)
        self.w._balance_before_close = 50000.0
        with patch.object(self.w.account_ruler, "state", state), \
             patch.object(self.w.account_ruler, "_segment_text", return_value="場外止盈 · 2 單"), \
             patch.object(self.w, "_after_close_notice") as notice:
            self.w._send_after_close_summary()
        body = notice.call_args.args[1].splitlines()
        self.assertIn("（與進場前相同）", body[0])
        self.assertIn("沒有同時平倉", body[1])

    def test_failed_auto_read_notifies_without_a_popup(self):
        with patch.object(gui.ThemedMessageBox, "warning", side_effect=AssertionError("popup")), \
             patch.object(self.w, "_push_trade_message") as push:
            self.w._balance_read_origin = "auto"
            self.w._apply_internal_balance_read({"platform": "cTrader", "error": "讀不到"})
        self.assertIn("讀取餘額失敗", push.call_args.args[1])


class CloseBalanceWatchTests(ApplyBalanceTests):
    """場外止盈, 場內 closed by hand later: LAB notices the balance change
    by itself (read-only, every 10 s) and runs the normal update."""

    class Now:  # run the worker right here
        def __init__(self, target, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    def watch(self, name, card):
        later = []
        with patch.object(self.w, "_close_followup_card", side_effect=lambda *_a, **_k: card),              patch.object(gui.QTimer, "singleShot", side_effect=lambda *a: later.append(a[-1])):
            self.w._watch_close_balance(name, card, Decimal("54551"))
        return later

    def tick(self, name, card, step, *, value="54551", active=False, busy=False):
        later, config = [], copy.deepcopy(self.w.store.data)
        config["ui"]["internal_platform"] = "cTrader"
        reader = "_read_internal_balance_value" if active else "_read_profile_balance"
        with patch.object(self.w, "_close_followup_card", side_effect=lambda *_a, **_k: card),              patch.object(gui.QTimer, "singleShot", side_effect=lambda *a: later.append(a[-1])),              patch.object(self.w.profiles, "load_profile", return_value=config),              patch("trading_helper.operation_state.busy", return_value=busy),              patch.object(gui.threading, "Thread", self.Now),              patch.object(self.w, reader, return_value=Decimal(value)) as read,              patch.object(self.w, "_after_close_background") as background,              patch.object(self.w, "_after_close_update") as update:
            step()
        return later, read, background, update

    def test_takes_over_once_the_balance_changes(self):
        card = {"profile": "開單方案", "outcome": "tp", "balance_recovery_pending": True}
        later = self.watch("開單方案", card)
        self.assertEqual(len(later), 1)                       # looks again in 10 s
        # Still the same: nothing written, looks again later.
        later, read, background, update = self.tick("開單方案", card, later[0])
        read.assert_called_once()
        background.assert_not_called()
        self.assertEqual(len(later), 1)
        # Closed by hand: the normal background update, once.
        later, read, background, update = self.tick("開單方案", card, later[0], value="54000")
        background.assert_called_once_with("開單方案", "tp")
        update.assert_not_called()
        self.assertEqual(later, [])
        self.assertNotIn("開單方案", self.w._close_balance_watches)

    def test_open_scheme_uses_its_normal_update(self):
        name = self.w.profiles.active_name
        self.w.internal_platform.setCurrentText("cTrader")
        card = {"profile": name, "outcome": "tp", "balance_recovery_pending": True}
        later = self.watch(name, card)
        _later, _read, background, update = self.tick(name, card, later[0], value="54000", active=True)
        update.assert_called_once()
        background.assert_not_called()

    def test_waits_while_busy_and_stops_once_the_card_is_settled(self):
        card = {"profile": "開單方案", "outcome": "tp", "balance_recovery_pending": True}
        later = self.watch("開單方案", card)
        later, read, _b, _u = self.tick("開單方案", card, later[0], busy=True)
        read.assert_not_called()                              # nothing read meanwhile
        self.assertEqual(len(later), 1)
        card["balance_recovery_pending"] = False              # updated by hand
        later, read, background, _u = self.tick("開單方案", card, later[0], value="54000")
        read.assert_not_called()
        background.assert_not_called()
        self.assertEqual(later, [])
        self.assertNotIn("開單方案", self.w._close_balance_watches)

    def test_same_balance_after_a_close_starts_watching(self):
        name = "開單方案"
        card = {"profile": name, "outcome": "tp"}
        with patch.object(self.w, "_close_followup_card", side_effect=lambda *_a, **_k: card),              patch.object(self.w, "_single_side_profiles", return_value=[]),              patch.object(gui.QTimer, "singleShot"),              patch.object(self.w, "_after_close_notice"):
            self.w._after_close_same_balance(name, Decimal("54551"))
        self.assertIs(self.w._close_balance_watches[name]["card"], card)
        self.assertTrue(card["balance_recovery_pending"])


class BalanceFieldButtonsTests(ApplyBalanceTests):
    def test_prefix_buttons_always_put_tilde_then_minus_in_front(self):
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("100")
        self.assertNotIn("-", self.w.balance_prefix_buttons)    # 「−」 button removed
        field.setText("-100")                                    # typed minus still works
        self.w.balance_prefix_buttons["~"].click()
        self.assertEqual(field.text(), "~-100")
        self.assertTrue(self.w.balance_prefix_buttons["~"].isChecked())
        self.w.balance_prefix_buttons["~"].click()
        self.assertEqual(field.text(), "-100")
        self.assertFalse(self.w.balance_prefix_buttons["~"].isChecked())

    def test_read_keeps_chosen_prefix_and_session_skip_stops_asking(self):
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("")
        self.w.balance_prefix_buttons["~"].click()

        def exec_(box):
            box.findChild(gui.QCheckBox, "balanceAutofillSession").setChecked(True)
            box._clicked_button = next(b for b in box._buttons if b.text() == "填入")
            return 0
        with patch.object(gui.ThemedMessageBox, "exec", exec_):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "5002318.58"})
        self.assertEqual(field.text(), "~5002318.58")
        with patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked again")):
            self.w._apply_internal_balance_read({"platform": "cTrader", "value": "10.00"})
        self.assertEqual(field.text(), "~10.00")
        self.assertEqual(self.w.read_balance_button.text(), "")  # icon only


class ReadButtonFeedbackTests(ApplyBalanceTests):
    def test_spins_while_reading_then_shows_result_and_returns(self):
        button = self.w.read_balance_button
        self.w._set_balance_button_state("loading")
        self.assertFalse(button.isEnabled())
        self.assertTrue(self.w._balance_spin_timer.isActive())
        self.w._spin_balance_button()
        self.assertFalse(button.icon().isNull())
        self.w._set_balance_button_state("ready")
        self.assertTrue(button.isEnabled())
        self.assertFalse(self.w._balance_spin_timer.isActive())
        self.w._set_balance_button_state("idle")
        self.assertTrue(button.isEnabled())


class BalanceFieldLayoutTests(ApplyBalanceTests):
    def test_prefix_buttons_sit_left_of_box_and_box_lines_up_with_field_below(self):
        self.w.resize(1400, 850)
        self.w.show()
        self.qtapp.processEvents()
        balance = self.w.parameter_inputs["internal_balance"]
        below = self.w.parameter_inputs["expected_sl_combined"]
        root = self.w
        self.assertEqual(balance.mapTo(root, balance.rect().topLeft()).x(),
                         below.mapTo(root, below.rect().topLeft()).x())
        tilde = self.w.balance_prefix_buttons["~"]
        self.assertIsNot(tilde.parentWidget(), balance)  # outside the text box
        self.assertLess(tilde.mapTo(root, tilde.rect().topRight()).x(),
                        balance.mapTo(root, balance.rect().topLeft()).x())
        self.assertEqual(self.w.read_balance_button.parentWidget(), balance)  # read icon inside
        gap = balance.mapTo(root, balance.rect().topLeft()).x() - (tilde.mapTo(root, tilde.rect().topRight()).x() + 1)
        self.assertLessEqual(gap, 1)                     # keys touch the box
        self.assertEqual(tilde.width(), tilde.height())  # square keys
        reader = self.w.read_balance_button
        self.assertEqual(reader.geometry().right(), balance.width() - 3)  # at the right edge, inside the border
        self.assertGreaterEqual(reader.geometry().top(), 2)               # hover never covers the border


class SideAndPhoneBalanceTests(ApplyBalanceTests):
    def open_panel(self):
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        return self.w.side_panel

    def test_side_panel_keys_edit_the_shared_field_and_read_marks_origin(self):
        panel = self.open_panel()
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("200")
        panel.balance_prefix_buttons["~"].click()
        self.assertEqual(field.text(), "~200")
        panel.sync_from_main()
        self.assertTrue(panel.balance_prefix_buttons["~"].isChecked())
        self.assertIs(panel.read_balance_button.parentWidget(), panel.inputs["internal_balance"])
        with patch.object(self.w, "read_internal_balance") as read:
            panel.read_balance_button.click()
        read.assert_called_once_with("side")

    def test_phone_read_fills_directly_without_question(self):
        field = self.w.parameter_inputs["internal_balance"]
        field.setText("-")
        self.w._balance_read_origin = "phone"
        with patch.object(gui.ThemedMessageBox, "exec", side_effect=AssertionError("asked")):
            self.w._apply_internal_balance_read({"platform": "MT5", "value": "123.4"})
        self.assertEqual(field.text(), "-123.40")

    def test_phone_page_has_prefix_keys_and_read_action(self):
        from trading_helper import remote_mobile, remote_ui
        page = "".join(v for v in vars(remote_mobile).values() if isinstance(v, str))
        self.assertIn('data-prefix="~"', page)
        self.assertIn('data-action="read_balance"', page)
        self.assertIn("read_balance", remote_ui.ACTIONS)
        # 每日獲利／虧損 flag, like the main window; 方向｜預期 SL share a row.
        self.assertIn('data-action="day_start_pnl"', page)
        self.assertIn("day_start_pnl", remote_ui.ACTIONS)
        self.assertIn('fb.dataset.action=pr?"update":"day_start_pnl"', page)
        self.assertIn(".grid label.balance,.grid label.daily{grid-column:1/-1}", page)
        self.assertLess(page.index('<label class="expected">'), page.index('<label class="balance">'))


class CalmSpinnerAndComboTests(ApplyBalanceTests):
    def test_spinner_turns_in_small_even_steps(self):
        self.w._set_balance_button_state("loading")
        self.assertEqual(self.w._balance_spin_timer.interval(), 20)
        self.w._spin_balance_button()
        self.assertEqual(len(self.w._balance_spin_frames), 72)  # 5 degrees per frame
        self.w._set_balance_button_state("idle")

    def test_combo_is_not_highlighted_just_because_it_has_focus(self):
        from PySide6.QtGui import QCursor
        from trading_helper.compact_controls import HoverStageCombo
        combo = HoverStageCombo()
        combo.addItems(["方案1", "方案2"])
        combo.show()
        self.addCleanup(combo.close)
        combo.setFocus()
        with patch.object(QCursor, "pos", return_value=combo.mapToGlobal(combo.rect().bottomRight()) + gui.QPoint(50, 50)):
            image = combo.grab().toImage()
        self.assertNotEqual(image.pixelColor(2, combo.height() // 2).name(), "#262030")


class CheckThenUpdateTests(ApplyBalanceTests):
    def fill(self, value="777.00"):
        self.w._balance_autofill_session = True
        self.w._apply_internal_balance_read({"platform": "cTrader", "value": value})

    def test_fill_does_not_update_by_itself_and_check_stays(self):
        with patch.object(self.w, "update_all_trade_parameters") as update:
            self.fill()
        update.assert_not_called()
        self.assertEqual(self.w._balance_button_state, "ready")

    def test_prefix_keys_keep_the_check_but_editing_digits_drops_it(self):
        self.fill()
        self.w.balance_prefix_buttons["~"].click()
        self.assertEqual(self.w.parameter_inputs["internal_balance"].text(), "~777.00")
        self.assertEqual(self.w._balance_button_state, "ready")
        self.w.parameter_inputs["internal_balance"].setText("~778.00")
        self.assertEqual(self.w._balance_button_state, "idle")

    def test_pressing_the_check_runs_update_then_shows_read_icon(self):
        self.fill()
        emitted = []
        self.w.parameter_inputs["internal_balance"].returnPressed.connect(lambda: emitted.append(1))
        # The real 「更新」 worker is not part of this check (no sheet here).
        with patch.object(self.w, "read_internal_balance") as read, patch.object(self.w, "_start"):
            self.w.read_balance_button.click()
        read.assert_not_called()
        self.assertEqual(emitted, [1])
        self.assertEqual(self.w._balance_button_state, "idle")
        self.assertFalse(self.w.read_balance_button.isEnabled())
        # The stubbed worker never finishes; explicitly deliver its completion.
        self.w._parameter_write_active = False
        self.w._set_parameter_write_busy(False)
        with patch.object(self.w, "read_internal_balance") as read:
            self.w.read_balance_button.click()
        read.assert_called_once_with("main")


class PhoneBalanceStateTests(unittest.TestCase):
    def test_phone_page_reenables_prefix_keys_and_swaps_read_for_check(self):
        from trading_helper import remote_mobile
        js = remote_mobile.ASSETS["/app.js"][1]
        js = js if isinstance(js, str) else js.decode()
        self.assertIn('b.disabled=prefixInput(b).disabled', js)
        self.assertIn('rb.dataset.action=ready?"update":"read_balance"', js)

    def test_phone_read_is_reported_as_completed_without_popup(self):
        import inspect
        from trading_helper import remote_ui
        source = inspect.getsource(remote_ui.RemoteController._finish)
        self.assertIn('"read_balance"', source)
        self.assertIn("balance_ready", inspect.getsource(remote_ui.RemoteController.snapshot))


class PhoneOptionsTests(unittest.TestCase):
    def test_phone_lists_rest_close_with_settings_and_groups_them(self):
        import inspect
        from trading_helper import remote_mobile, remote_ui
        source = inspect.getsource(remote_ui.RemoteController._options)
        self.assertNotIn('"auto_tv"', source)  # TradingView hidden for now
        self.assertIn('"rest_close"', source)
        js = remote_mobile.ASSETS["/app.js"][1]
        js = js if isinstance(js, str) else js.decode()
        self.assertIn('rest_close:"休市平倉"', js)
        self.assertIn("option-group", js)
        self.assertIn("openRestSettings", js)
        self.assertNotIn('data-action="fill_internal"', remote_mobile.ASSETS["/"][1] if isinstance(remote_mobile.ASSETS["/"][1], str) else remote_mobile.ASSETS["/"][1].decode())



class TradingViewHiddenAndPhoneRestTests(ApplyBalanceTests):
    def test_tradingview_controls_hidden_and_never_drawn(self):
        self.assertFalse(gui.TRADINGVIEW_ENABLED)
        self.assertTrue(self.w.auto_draw_tv_after_entry.isHidden())
        self.assertTrue(self.w.action_buttons["校準 TradingView"].isHidden())

    def test_phone_rest_settings_validate_and_save(self):
        from trading_helper.remote_ui import RemoteController
        good = {"reminder": {"enabled": True, "minutes": [60, 30]},
                "close": {"minutes": 45, "internal": True, "external": False}}
        reminder, close = RemoteController._clean_rest_settings(good)
        self.assertEqual(close["minutes"], 45)
        with self.assertRaises(ValueError):
            RemoteController._clean_rest_settings(dict(good, close={"minutes": 999, "internal": True, "external": False}))
        fake = type("C", (), {"app": self.w, "_clean_rest_settings": staticmethod(RemoteController._clean_rest_settings)})()
        with patch.object(self.w, "save_config"):
            RemoteController._apply_rest_settings(fake, good)
        ui = self.w.store.data["ui"]
        self.assertEqual(ui["rest_close_minutes"], 45)
        self.assertEqual(ui["rest_close_all"], {"internal": True, "external": False})
        self.assertTrue(ui["rest_reminder"]["enabled"])
        # 消息 page saves the reminder alone; the gear saves 休市平倉 alone.
        with patch.object(self.w, "save_config"):
            RemoteController._apply_rest_settings(fake, {"reminder": {"enabled": False, "minutes": [45, 15], "custom": True}})
        self.assertEqual(ui["rest_reminder"], {"enabled": False, "minutes": [45, 15], "custom": True})
        self.assertEqual(ui["rest_close_minutes"], 45)
        with self.assertRaises(ValueError):
            RemoteController._clean_rest_settings({})
        with self.assertRaises(ValueError):
            RemoteController._clean_rest_settings({"reminder": {"enabled": True, "minutes": [30], "x": 1}})

    def test_switching_scheme_shows_that_schemes_rest_close_setting(self):
        self.w.rest_close_checkbox.blockSignals(True)
        self.w.rest_close_checkbox.setChecked(True)
        self.w.rest_close_checkbox.blockSignals(False)
        self.w.store.data["ui"]["rest_close_enabled"] = False
        self.w._apply_profile_ui()
        self.assertFalse(self.w.rest_close_checkbox.isChecked())
