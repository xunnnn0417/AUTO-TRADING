"""讀試算表後先核對場內餘額與今日盈虧，數值還是不對才跳通知。

昨天達標／虧損上限會讓試算表算出「場外手數 0」；今天第一單要先寫入今天的
餘額與盈虧，不能先跳通知等人按確定。Offline: fake sheet and balance only.
"""
import threading
import time
import unittest
from decimal import Decimal
from unittest.mock import patch

from trading_helper import gui
from trading_helper.sheets import SheetReader
from test_models import valid_values
from test_progress_ruler import sheet_values
from test_daily_result_notices import LOSS
import test_compact_followup_controls as fixtures

ASK = "場外手數 必須大於零。"


class Sheet:
    """Wrong (yesterday's) until the 餘額／盈虧 of today were written."""
    def __init__(self, note="", fixed_by_write=True):
        self.note, self.fixed_by_write = note, fixed_by_write
        self.cash = {"internal_balance": "51443.42", "daily_pnl": "-2334.68"}
        self.wrong = True
        self.writes = []

    def read(self, config):
        return SheetReader._instruction_from_values(
            4, dict(valid_values(), **self.cash, external_lot="0" if self.wrong else "0.8"))

    def read_a1_values(self, config, cells):
        source = sheet_values().get(config.get("worksheet"), {})
        return {c: (self.note if self.wrong else "") if c == "A20" else source.get(c, "") for c in cells}

    def read_field_values(self, config, fields, source_row=None):
        return {field: self.cash[field] for field in fields}

    def write_field_values(self, config, values, source_row=None):
        self.writes.append(dict(values))
        self.cash.update(values)
        self.wrong = self.wrong and not self.fixed_by_write
        return {field: field for field in values}

    def spreadsheet_title(self, config):
        return "Offline"


class BalanceBeforeValueErrorTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        fixtures.CompactFollowUpControlsTests.setUpClass.__func__(cls)

    def prepare(self, sheet, balance="51443.42", error=""):
        w = self.w
        w.reader = sheet
        w._startup_platform_check_pending = False
        w.store.data["platforms"]["cTrader"].setdefault("account_number", {})["internal"] = "offline-account"
        w.store.data.setdefault("ui", {})["day_start_balance"] = dict(
            day=w._trading_day_now(), value="51443.42", at="09:00")
        self.shown, self.order = [], []

        def box(kind):
            def show(parent, title, text, *_a, **_k):
                self.shown.append((kind, text))
                self.order.append("dialog")
            return show

        def read_balance(origin="main"):
            self.order.append("balance")
            w._balance_read_origin = origin
            w._apply_internal_balance_read(
                dict(platform="cTrader", error=error) if error else dict(platform="cTrader", value=balance))

        for kind in ("critical", "warning", "information"):
            p = patch.object(gui.QMessageBox, kind, side_effect=box(kind)); p.start(); self.addCleanup(p.stop)
        for name, side in (("read_internal_balance", read_balance), ("_prepare_sl_after_sync", lambda *a, **k: None),
                           ("_record_daily_pnl_history", lambda *a: None)):
            p = patch.object(w, name, side_effect=side); p.start(); self.addCleanup(p.stop)
        self.manager = w._sheet_balance_sync()
        self.manager.timer.setInterval(15)
        self.addCleanup(self.manager.timer.stop)
        return w

    def run_until_idle(self, timeout=8):
        # Between two steps nothing is busy for an instant: only when it stays
        # so is it finished. (A real wait: one test replaces time.sleep, and
        # failed about 1 time in 15 for looking too early, 2026-12-28.)
        end, wait, idle = time.monotonic() + timeout, threading.Event().wait, 0
        while idle < 10 and time.monotonic() < end:
            self.qtapp.processEvents()
            idle = 0 if self.w._active_tasks or self.manager.busy or self.manager.held else idle + 1
            wait(0.01)
        self.assertFalse(self.manager.busy)

    def test_first_trade_of_the_day_is_fixed_by_the_balance_without_any_dialog(self):
        sheet = Sheet()
        w = self.prepare(sheet)
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.order, ["balance"])          # nothing to press first
        self.assertEqual(sheet.writes, [{"daily_pnl": "0.00"}])
        self.assertEqual(w.instruction.external.lot, Decimal("0.8"))
        self.assertFalse(w._balance_warning_active())

    def test_still_wrong_after_the_write_is_told_once_and_entry_stays_blocked(self):
        sheet = Sheet(fixed_by_write=False)
        w = self.prepare(sheet)
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.order, ["balance", "dialog"])
        self.assertEqual(self.shown, [("critical", ASK)])
        with self.assertRaises(gui.AutomationError):
            w._require_instruction()

    def test_nothing_to_write_tells_after_the_check(self):
        sheet = Sheet()
        sheet.cash["daily_pnl"] = "0.00"
        w = self.prepare(sheet)
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(sheet.writes, [])
        self.assertEqual(self.order, ["balance", "dialog"])
        self.assertEqual(self.shown, [("critical", ASK)])

    def test_unreadable_balance_still_tells_the_sheet_problem(self):
        w = self.prepare(Sheet(), error="離線")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.shown, [("critical", ASK)])

    def test_daily_limit_of_yesterday_is_not_announced_before_the_check(self):
        w = self.prepare(Sheet(note=LOSS))
        with patch.object(w, "_after_close_notice") as notice:
            w.read_sheet()
            self.run_until_idle()
        notice.assert_not_called()
        self.assertEqual(self.shown, [])
        self.assertIsNotNone(w._require_instruction())

    def test_daily_limit_really_reached_today_is_announced_after_the_check(self):
        sheet = Sheet(note=LOSS, fixed_by_write=False)
        sheet.cash["daily_pnl"] = "0.00"
        w = self.prepare(sheet)
        with patch.object(w, "_after_close_notice", side_effect=lambda *a: self.order.append("notice")) as notice:
            w.read_sheet()
            self.run_until_idle()
        self.assertEqual(self.order, ["balance", "notice"])
        self.assertEqual(notice.call_args.args[0], "已達每日最大虧損限制")

    def test_switching_profile_says_it_is_checking_instead_of_blocked(self):
        w = self.prepare(Sheet())
        w._profile_sheet_notice = w._trade_settings_context()
        notes = []
        with patch.object(w, "_publish_balance_note", side_effect=lambda _o, text, **_k: notes.append(text)):
            w.read_sheet()
            self.run_until_idle()
        self.assertTrue(any("正在核對場內餘額" in text for text in notes), notes)
        self.assertFalse(any("暫停進場" in text for text in notes), notes)
        self.assertEqual(self.shown, [])

    def test_stage_change_waits_for_the_check_too(self):
        from trading_helper.sheet_preferences import TradeSheetSettings
        w = self.prepare(Sheet())
        settings = TradeSheetSettings("第一階段", ("第一階段", "真金階段"), dict(C2=False, B6=False, E14=True))
        w._show_trade_sheet_settings((w._trade_settings_context(), settings, ""))
        with patch.object(gui, "write_trade_setting", return_value=settings), patch.object(gui.time, "sleep"):
            w._confirm_trade_setting("A4", "真金階段")
            self.run_until_idle()
        self.assertEqual(self.order, ["balance"])
        self.assertEqual(self.shown, [])
        self.assertFalse(w._trade_settings_busy)

    def test_no_balance_to_read_tells_at_once(self):
        w = self.prepare(Sheet())
        w.store.data["platforms"]["cTrader"]["account_number"]["internal"] = ""
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.shown, [("critical", ASK)])

    def test_a_message_of_another_profile_is_never_shown(self):
        self.prepare(Sheet())
        shown = []
        self.manager.hold("error", ("別的方案",), lambda: shown.append(1))
        self.manager.show_held()
        self.assertEqual(shown, [])
        self.assertFalse(self.manager.held)

    def test_pressing_update_by_hand_drops_the_waiting_message(self):
        w = self.prepare(Sheet())
        self.manager.begin_sheet(w._trade_settings_context())
        self.manager.timer.stop()
        self.manager.hold("error", w._trade_settings_context(), lambda: self.shown.append("old"))
        with patch.object(w, "_write_trade_parameter_values"):
            w.update_all_trade_parameters()
        self.qtapp.processEvents()
        self.assertNotIn("old", self.shown)


if __name__ == "__main__":
    unittest.main()
