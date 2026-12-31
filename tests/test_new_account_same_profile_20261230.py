"""同一個方案換了新帳號、新試算表（使用者 2026-12-30）。

舊帳號爆掉後，同一個方案換上新帳號和新試算表，重新讀餘額卻一直說
「今日獲利目標已達成」：今天的初始餘額還是舊帳號的，新試算表的「場內倉位」
也還沒改成新帳號的大小。Offline: fake sheet and balance only.
"""
import copy
import unittest
from decimal import Decimal
from unittest.mock import patch

from trading_helper import gui
from trading_helper.progress_ruler import account_size_note, is_size_note
from trading_helper.sheets import SheetReader
from test_daily_result_notices import LOSS, PROFIT
from test_models import valid_values
import test_balance_before_value_error_20261211 as sync_tests
import test_compact_followup_controls as fixtures

D = Decimal
DAY = "2026-12-29"
OLD, NEW = "11111", "22222"


class SizedSheet(sync_tests.Sheet):
    """A sheet that answers as the real one does (運算區 C20 / C21, 主要計算區
    A20) for its 場內倉位, 場內餘額 and 每日獲利/虧損."""

    def __init__(self, size, balance, pnl):
        super().__init__()
        self.size, self.other_note = D(size), ""
        self.cash = {"internal_balance": str(balance), "daily_pnl": str(pnl)}

    def verdict(self):
        size, balance, pnl = self.size, D(self.cash["internal_balance"]), D(self.cash["daily_pnl"])
        day_left = size * D("0.10") - pnl
        win = min(day_left, size * D("1.12") - balance + 25)
        if balance <= size * D("0.88") or pnl <= -size * D("0.05"):
            return LOSS, win
        return (PROFIT if win <= 25 else ""), win

    def read(self, config):
        note, _win = self.verdict()
        changed = {"internal_tp_points": "-694.34"} if note == PROFIT else {"external_lot": "0"} if note else {}
        return SheetReader._instruction_from_values(4, dict(valid_values(), **self.cash, **changed))

    def read_a1_values(self, config, cells):
        if config.get("worksheet") == "運算區":
            size, balance = self.size, D(self.cash["internal_balance"])
            tab = {"B2": size, "B3": balance, "B7": self.cash["daily_pnl"], "F7": size * D("0.88"),
                   "F6": size * D("0.05"), "B9": size * D("1.12"), "C20": self.verdict()[1]}
        else:
            tab = {"A20": self.verdict()[0], "B2": f"{self.size:,.0f}", "C6": self.cash["internal_balance"],
                   "A6": self.cash["daily_pnl"], "E12": self.other_note,
                   "E2": "-420", "F2": self.verdict()[1]}
        return {cell: str(tab.get(cell, "")) for cell in cells}


class NewAccountTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = sync_tests.BalanceBeforeValueErrorTests.prepare
    run_until_idle = sync_tests.BalanceBeforeValueErrorTests.run_until_idle

    @classmethod
    def setUpClass(cls):
        fixtures.CompactFollowUpControlsTests.setUpClass.__func__(cls)

    # ---- helpers
    def bind(self, number, platform="cTrader"):
        self.w._save_bound_account(platform, "internal", number)

    def ui(self):
        return self.w.store.data.setdefault("ui", {})

    def answer(self, fresh):
        """What the user answers to 「這個帳號今天交易過了嗎？」."""
        p = patch.object(type(self.w), "_ask_new_account_day_start", return_value=fresh)
        self.asked = p.start()
        self.addCleanup(p.stop)
        return self.asked

    def start(self, size="100000", balance="95683.83", pnl="-4462.85"):
        """The old account traded today: start 100,146.68, −4,462.85."""
        sheet = SizedSheet(size, balance, pnl)
        w = self.prepare(sheet, balance=balance)
        self.ui().pop("day_start_balance", None)
        self.bind(OLD)
        w._record_day_start(w.profiles.active_name, D("100146.68"))
        w._mark_day("pnl_changed_day")
        return w, sheet

    def synced(self, value, platform="cTrader"):
        """重新讀取 with this balance on the platform. (The question's own
        timer is left out: on a busy computer it came before settle().)"""
        with patch.object(self.w, "_offer_new_account_start"), \
             patch.object(self.w, "read_internal_balance", side_effect=lambda origin="main": (
                setattr(self.w, "_balance_read_origin", origin),
                self.w._apply_internal_balance_read(dict(platform=platform, value=value)))):
            self.w.read_sheet()
            self.run_until_idle()

    def closed(self, value, platform="cTrader"):
        """A close: LAB reads the balance and writes the result by itself."""
        self.w._balance_read_origin = "auto"
        self.w._apply_internal_balance_read(dict(platform=platform, value=value))
        self.run_until_idle()

    def settle(self):
        """The read is over: the question comes (without waiting for its timer)."""
        self.w._offer_new_account_start()
        self.run_until_idle()

    def other_profile(self, name, account, value):
        active = self.w.profiles.active_name
        self.w.profiles.create(name, self.w.store.data)
        self.w.profiles.data["active"] = active
        config = self.w.profiles.load_profile(name)
        config["ui"]["day_start_balance"] = {"day": self.w._trading_day_now(), "value": value,
                                             "at": "12/29 09:00", "account": account}
        config["ui"].pop("day_start_others", None)
        self.w.profiles.update_other_profile(name, config)

    # ---- 今天初始餘額: asked once when 場內 is another account
    def test_new_account_is_asked_once_and_starts_at_its_balance(self):
        w, sheet = self.start()
        self.bind(NEW)
        asked = self.answer(True)
        self.synced("100000")
        asked.assert_not_called()                            # never in the middle of the read
        self.assertFalse(w._sheet_balance_sync_manager.busy)
        self.assertEqual(sheet.cash, {"internal_balance": "100000.00", "daily_pnl": "-146.68"})
        self.settle()
        asked.assert_called_once_with(D("100000.00"), D("100146.68"))
        self.assertEqual(sheet.cash, {"internal_balance": "100000.00", "daily_pnl": "0.00"})
        self.assertEqual(w._day_start_record()[0], D("100000.00"))
        self.assertIsNotNone(w._require_instruction())
        self.closed("98500")
        self.synced("98500")
        self.settle()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "98500.00", "daily_pnl": "-1500.00"})

    def test_a_read_by_hand_is_asked_about_after_its_check(self):
        for origin in ("main", "side", "phone"):
            with self.subTest(origin=origin):
                w, sheet = self.start()
                self.bind(NEW)
                asked, before = self.answer(True), dict(sheet.cash)
                self.synced("95683.83")                      # (the sheet is on the screen)
                w._new_account_pending, w._new_account_asked = None, set()
                w._pnl_from_start_pending = True             # the flag
                w._balance_read_origin = origin
                w._apply_internal_balance_read(dict(platform="cTrader", value="100000"))
                self.settle()
                asked.assert_not_called()
                self.assertEqual(sheet.cash["internal_balance"], before["internal_balance"])
                w.parameter_inputs["internal_balance"].returnPressed.emit()
                self.run_until_idle()
                self.settle()
                self.assertEqual(asked.call_count, 1)
                self.assertEqual(sheet.cash, {"internal_balance": "100000.00", "daily_pnl": "0.00"})
                for field in ("day_start_others", "day_start_balance"):
                    self.ui().pop(field, None)

    def test_traded_already_or_closed_window_changes_nothing(self):
        """答「交易過了」或直接關掉：照舊先寫餘額、照舊擋單，只問一次，講清楚去哪裡改。"""
        w, sheet = self.start()
        self.bind(NEW)
        asked = self.answer(False)
        for value, pnl in (("94800", "-5346.68"), ("87900", "-12246.68")):
            self.synced(value)
            self.settle()
            self.assertEqual(sheet.cash, {"internal_balance": value + ".00", "daily_pnl": pnl})
            self.assertTrue(w._balance_warning_active())
            with self.assertRaises(gui.AutomationError):
                w._require_instruction()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(w._day_start_record()[0], D("100146.68"))
        self.assertIn("請到設定", w._day_start_tooltip())

    def test_flag_on_a_sheet_that_has_the_balance_already(self):
        """新表已經填好 100,000／0：先等打勾，答「還沒」後輸入格不能留著舊帳號算的盈虧。"""
        w, sheet = self.start(balance="100000", pnl="0")
        w._record_day_start(w.profiles.active_name, D("88400"))
        self.synced("100000")
        w._write_trade_parameter_values({"internal_balance": "100000", "daily_pnl": "0"}, "x")
        self.run_until_idle()
        self.bind(NEW)
        asked = self.answer(True)
        w._pnl_from_start_pending, w._balance_read_origin = True, "main"
        w._apply_internal_balance_read(dict(platform="cTrader", value="100000"))
        self.settle()
        asked.assert_not_called()
        self.assertEqual(w.parameter_inputs["daily_pnl"].text(), "11600.00")
        self.assertGreater(w._new_account_pending["until"], gui.time.monotonic() + 170)      # (waits for the check)
        with patch.object(w, "_after_close_notice") as notice:
            w.parameter_inputs["daily_pnl"].returnPressed.emit()
            self.run_until_idle()
            self.settle()
        self.assertEqual(notice.call_args_list, [])          # no 今日獲利目標已達成
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "100000", "daily_pnl": "0.00"})
        self.assertEqual([w.parameter_inputs[key].text() for key in ("internal_balance", "daily_pnl")], ["", ""])
        self.assertIsNotNone(w._require_instruction())

    def test_only_reading_again_is_enough_when_the_old_start_looks_like_the_goal(self):
        """快爆的舊帳號起點 88,400、新表 100,000／0：只按重新讀取就會問，不能一直擋著不說。"""
        for size in ("50000", "100000"):
            with self.subTest(size=size):
                w, sheet = self.start(size=size, balance="100000", pnl="0")
                w._new_account_asked, w._daily_end_shown = set(), set()
                w._record_day_start(w.profiles.active_name, D("88400"))
                self.bind(NEW)
                asked = self.answer(True)
                with patch.object(w, "_after_close_notice") as notice:
                    self.synced("100000")
                    self.settle()
                self.assertEqual(notice.call_args_list, [])
                self.assertEqual(asked.call_count, 1)
                self.assertEqual(D(sheet.cash["daily_pnl"]), D("0"))
                sheet.size = D("100000")
                self.synced("100000")
                self.assertFalse(w._balance_warning_active())
                self.assertIsNotNone(w._require_instruction())
                self.ui().pop("day_start_others", None)

    def test_left_over_notice_of_the_other_kind_is_not_told(self):
        w, _sheet = self.start()
        told = []
        with patch.object(w, "_balance_range_warning_detail", return_value=LOSS):
            w._tell_day_end_left({"tell": ("profit", lambda: told.append("profit"))})
            w._tell_day_end_left({})
            self.assertEqual(told, [])
            w._tell_day_end_left({"tell": ("loss", lambda: told.append("loss"))})
        self.assertEqual(told, ["loss"])

    def test_answer_after_a_close_does_not_wipe_it(self):
        """視窗開著時平倉虧滿：再答「還沒」就從平倉前的餘額算，不會蓋掉虧損。"""
        w, sheet = self.start()
        self.bind(NEW)

        def answered(value, _before):
            self.closed("94800")
            return True
        with patch.object(w, "_ask_new_account_day_start", side_effect=answered) as asked:
            self.synced("100050")
            self.settle()
            self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "94800.00", "daily_pnl": "-5250.00"})
        self.assertEqual(w._day_start_record()[0], D("100050.00"))
        self.assertEqual([w.parameter_inputs[key].text() for key in ("internal_balance", "daily_pnl")], ["", ""])
        with self.assertRaises(gui.AutomationError):
            w._require_instruction()
        self.synced("94800")
        self.assertEqual(sheet.cash["daily_pnl"], "-5250.00")

    def test_answer_while_something_runs_or_for_another_account(self):
        w, sheet = self.start()
        self.bind(NEW)

        def meanwhile(_value, _before):
            w._parameter_write_pending = True
            return True
        with patch.object(w, "_ask_new_account_day_start", side_effect=meanwhile):
            self.synced("100000")
            self.settle()
        self.assertTrue(w._day_start_of_other())             # waits for it
        w._parameter_write_pending = False
        w._set_new_account_start(w._new_account_key(), D("100000"))
        self.run_until_idle()
        self.assertEqual(sheet.cash["daily_pnl"], "0.00")
        self.bind("33333")
        with patch.object(w, "_ask_new_account_day_start",
                          side_effect=lambda *_a: (self.bind("44444"), True)[1]) as asked:
            self.synced("50000")
            self.settle()
            self.assertEqual(asked.call_count, 1)
        self.assertEqual(w._day_start_record()[0], D("100000.00"))      # not put on the wrong account
        self.assertTrue(w._day_start_of_other())

    def test_real_daily_end_is_told_after_the_answer(self):
        for late in (False, True):
            with self.subTest(late=late):
                w, _sheet = self.start()
                w._new_account_asked, w._daily_end_shown = set(), set()
                self.bind(NEW)
                self.answer(False)
                with patch.object(w, "_after_close_notice") as notice:
                    self.synced("94800")
                    if w._new_account_pending is not None:
                        self.assertEqual(notice.call_args_list, [])
                        if late:
                            w._new_account_pending["until"] = 0
                    self.settle()
                self.assertEqual([call.args[0] for call in notice.call_args_list], ["已達每日最大虧損限制"])
                self.ui().pop("day_start_others", None)

    def test_balance_read_before_a_close_is_not_filled_after_the_overnight_question(self):
        """休市後那個詢問開著時平倉：答完不能把平倉前的餘額填回輸入格。"""
        w, sheet = self.start()
        self.synced("95683.83")
        self.ui().pop("day_start_balance", None)
        self.ui().pop("pnl_changed_day", None)

        def answered(_how, value, last):
            self.closed("94800")
            return last
        with patch.object(w, "_ask_overnight_day_start", side_effect=answered) as asked:
            w._balance_read_origin = "main"
            w._apply_internal_balance_read(dict(platform="cTrader", value="95900"))
            self.run_until_idle()
            self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash["internal_balance"], "94800.00")
        self.assertEqual([w.parameter_inputs[key].text() for key in ("internal_balance", "daily_pnl")], ["", ""])
        self.assertIn("請重新讀取", w._balance_read_message)

    def test_question_waits_until_nothing_runs(self):
        w, _sheet = self.start()
        self.bind(NEW)
        asked = self.answer(True)
        self.synced("100000")
        w._active_tasks += 1
        try:
            w._offer_new_account_start()
        finally:
            w._active_tasks -= 1
        for name in ("_parameter_write_pending", "_trade_settings_busy", "_sheet_read_pending", "_balance_read_running",
                     "_fill_waiting_for_sheet", "_margin_wait_token", "_balance_reentry_pending"):
            before = getattr(w, name, False)
            setattr(w, name, True)
            w._offer_new_account_start()
            setattr(w, name, before)
        with patch.object(w, "_close_followup_live", return_value=True):
            w._offer_new_account_start()
        with patch.object(gui.QApplication, "activeModalWidget", return_value=w):
            w._offer_new_account_start()
        asked.assert_not_called()
        self.assertTrue(w._new_account_question_due())
        self.bind(OLD)                                       # bound back meanwhile
        w._offer_new_account_start()
        asked.assert_not_called()
        self.assertFalse(w._new_account_question_due())

    def test_false_daily_end_of_the_other_start_is_not_announced(self):
        """舊帳號 100,146.68、新帳號 50,000：不能先跳「已達每日最大虧損限制」再問。"""
        w, sheet = self.start(size="50000")
        self.bind(NEW)
        self.answer(True)
        with patch.object(w, "_after_close_notice") as notice:
            self.synced("50000")
            self.assertEqual(sheet.cash["daily_pnl"], "-50146.68")
            self.assertTrue(w._balance_warning_active())     # (blocked all the time)
            self.settle()
            self.assertEqual(notice.call_args_list, [])
            self.assertEqual(sheet.cash, {"internal_balance": "50000.00", "daily_pnl": "0.00"})
            self.assertIsNotNone(w._require_instruction())
            self.closed("47000")                             # a real one is told
            self.synced("47000")
        self.assertIn("已達每日最大虧損限制", str(notice.call_args_list))

    def test_typed_in_the_settings_counts_for_this_account(self):
        """交易過了 → 設定裡是空的（不拿前一個帳號的數字）→ 輸入後照它算，虧滿照擋。"""
        w, sheet = self.start()
        self.bind(NEW)
        asked = self.answer(False)
        self.synced("94900")
        self.settle()
        dialog = gui.RestCloseSettingsDialog(w)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.day_start_input.text(), "")
        self.assertIn("這個帳號", dialog.day_start_when.text())
        dialog.day_start_input.setText("100,146.68")         # the same number as the other account's
        with patch.object(gui, "flash_toast"):
            dialog._save_and_close()
        self.assertFalse(w._day_start_of_other())
        self.synced("94900")
        self.settle()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "94900.00", "daily_pnl": "-5246.68"})
        with self.assertRaises(gui.AutomationError):
            w._require_instruction()

    def test_first_close_at_the_daily_limit_is_never_wiped_without_a_yes(self):
        """新帳號還沒讀過餘額就虧滿：重讀會問；沒有明確說「還沒交易過」就不會歸零。"""
        for platform in ("cTrader", "MT5"):
            with self.subTest(platform=platform):
                w, sheet = self.start(balance="100000", pnl="0")
                w.internal_platform.setCurrentText(platform)
                self.bind(OLD, platform)
                w._record_day_start(w.profiles.active_name, D("100000"))
                self.bind(NEW, platform)
                self.answer(False)
                w._read_sheet_task()
                self.run_until_idle()
                self.closed("94900", platform)
                self.assertEqual(sheet.cash, {"internal_balance": "94900.00", "daily_pnl": "-5100.00"})
                self.synced("94900", platform)
                self.settle()
                self.assertEqual(self.asked.call_count, 1)
                self.assertEqual(sheet.cash, {"internal_balance": "94900.00", "daily_pnl": "-5100.00"})
                self.assertTrue(w._balance_warning_active())
                with self.assertRaises(gui.AutomationError):
                    w._require_instruction()
                self.ui().pop("day_start_others", None)

    def test_back_to_the_first_account_uses_its_own_start(self):
        """綁錯又改回來：用它自己今天記過的，不用再問。"""
        w, sheet = self.start()
        self.bind(NEW)
        asked = self.answer(True)
        self.synced("100000")
        self.settle()
        self.bind(OLD)
        self.synced("95683.83")
        self.settle()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "95683.83", "daily_pnl": "-4462.85"})
        self.bind(NEW)
        self.synced("99000")
        self.settle()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(sheet.cash, {"internal_balance": "99000.00", "daily_pnl": "-1000.00"})

    def test_start_of_the_same_account_in_another_profile_is_used(self):
        w, sheet = self.start()
        self.other_profile("第二個", "cTrader " + NEW, "100000.00")
        self.bind(NEW)
        asked = self.answer(True)
        self.synced("94900")
        self.settle()
        asked.assert_not_called()
        self.assertEqual(sheet.cash, {"internal_balance": "94900.00", "daily_pnl": "-5100.00"})
        with self.assertRaises(gui.AutomationError):
            w._require_instruction()

    def test_doubtful_records_are_not_used(self):
        """兩個方案記的不一樣、「測試」方案的、昨天的：都要問。"""
        w, _sheet = self.start()
        account = "cTrader " + NEW
        self.other_profile("測試2", account, "90000.00")
        self.assertIsNone(w._known_day_start(account))
        self.other_profile("第二個", account, "100000.00")
        self.assertEqual(w._known_day_start(account), D("100000.00"))
        self.other_profile("第三個", account, "104000.00")
        self.assertIsNone(w._known_day_start(account))
        with patch.object(type(w), "_trading_day_now", return_value="2027-01-05"):
            self.assertIsNone(w._known_day_start(account))
        self.ui()["day_start_balance"]["account"] = [1]
        self.assertFalse(w._day_start_of_other())
        for broken in ("x", [1, None, {"day": w._trading_day_now(), "account": [1], "value": "5"}, {"day": w._trading_day_now(), "account": account}], {"a": 1}):
            self.ui()["day_start_others"] = broken
            w._known_day_start(account)
            w._record_day_start(w.profiles.active_name, D("100146.68"))
            self.assertIsInstance(self.ui()["day_start_others"], list)

    def test_same_or_unknown_account_is_never_asked(self):
        w, sheet = self.start()
        asked = self.answer(True)
        w.store.data["sheet"]["spreadsheet_url"] = "https://docs.google.com/spreadsheets/d/new-one/edit#gid=1"
        self.synced("95683.83")                              # the same account on a new sheet
        self.assertEqual(sheet.cash["daily_pnl"], "-4462.85")
        record = self.ui()["day_start_balance"]
        for account, bound in (("", NEW), (None, NEW), ("cTrader " + OLD, "")):
            record["account"] = account                      # 舊版的紀錄／讀不到帳號
            self.bind(bound)
            self.assertFalse(w._day_start_of_other(), (account, bound))
        record.pop("account")
        self.bind(NEW)
        self.synced("95683.83")
        self.settle()
        asked.assert_not_called()
        for platform in ("其他裝置", "無"):
            record["account"] = "cTrader " + OLD
            index = w.internal_platform.findText(platform)
            if index >= 0:
                w.internal_platform.setCurrentIndex(index)
                self.assertFalse(w._day_start_of_other(), platform)

    def test_next_day_is_as_before(self):
        w, _sheet = self.start()
        self.synced("95683.83")
        self.bind(NEW)
        asked = self.answer(True)
        with patch.object(type(w), "_trading_day_now", return_value="2027-01-05"), \
             patch.object(type(w), "_ask_overnight_day_start", return_value=None) as overnight:
            self.assertFalse(w._day_start_of_other())
            w._balance_read_origin = "main"
            w._apply_internal_balance_read(dict(platform="cTrader", value="100000"))
        asked.assert_not_called()
        self.assertEqual(overnight.call_count, 1)

    def test_the_test_profile_is_as_before(self):
        w, _sheet = self.start()
        self.bind(NEW)
        self.assertTrue(w._day_start_of_other())
        with patch.object(type(w.profiles), "active_name", "測試"):
            self.assertFalse(w._day_start_of_other())

    def test_mt5_account_is_told_from_its_window_title(self):
        w, _sheet = self.start()
        w.internal_platform.setCurrentText("MT5")
        w.store.data["platforms"]["MT5"].setdefault("account_number", {})["internal"] = ""
        title = w.store.data["platforms"]["MT5"]["window_title"]
        title["internal"] = r"333333.*Example\-Demo"
        w._record_day_start(w.profiles.active_name, D("50000"))
        self.assertFalse(w._day_start_of_other())
        title["internal"] = r"444444.*Example\-Demo"
        self.assertTrue(w._day_start_of_other())

    def test_new_profile_with_the_same_account_keeps_todays_loss(self):
        w, _sheet = self.start()
        w.profiles.create("複製的", w.store.data)
        w.store.data = w.profiles.load_profile("複製的")
        self.assertFalse(w._day_start_of_other())
        self.assertEqual(w._day_start_record()[0], D("100146.68"))
        self.bind(NEW)
        self.assertTrue(w._day_start_of_other())

    def test_the_question_itself(self):
        """關掉視窗＝沒有改；預設在「平倉過了」；手機也看得到同一個視窗。"""
        w, _sheet = self.start()
        for pick, fresh in (("還沒", True), ("平倉過了", False), ("", False)):
            def run(box):
                self.assertTrue(box.property("phoneDialog"))
                self.assertIn("100,146.68", box._primary_text.text())
                buttons = box.findChildren(gui.QPushButton)
                self.assertIn("平倉過了", next(b for b in buttons if b.isDefault()).text())
                chosen = [b for b in buttons if pick and b.text().startswith(pick)]
                if chosen:
                    chosen[0].click()
                return 0
            with patch.object(gui.QMessageBox, "exec", run):
                self.assertIs(w._ask_new_account_day_start(D("100000"), D("100146.68")), fresh, pick)

    # ---- 場內倉位 of the sheet
    def test_size_note_only_when_the_sizes_cannot_match(self):
        for size, balance in (("50,000", "100,000"), ("50000", "95683.83"), ("100000", "50000"), ("25000", "10000")):
            self.assertTrue(is_size_note(account_size_note(size, balance)), (size, balance))
        # 真的虧到最大虧損、過關、或大小相近：一律照試算表原本的話。
        for size, balance in (("100000", "112025"), ("100000", "84500"), ("100000", "118000"), ("50000", "44000"),
                              ("50000", "60000"), ("200000", "150000"),
                              ("50000", "0"), ("", "100000"), ("50000", ""), ("#REF!", "100000"), (None, None)):
            self.assertEqual(account_size_note(size, balance), "", (size, balance))
        for size, balance, kind, pnl, told in (
                ("50000", "100000", "profit", "500", True), ("50000", "100000", "profit", "-146.68", True),
                ("50000", "100000", "profit", None, True), ("100000", "50000", "loss", "-100", True),
                ("50000", "73100", "loss", "-2600", False),        # 長大的帳號今天真的虧滿
                ("100000", "50000", "loss", "-2500", False),
                ("50000", "72000", "profit", "5000", False)):      # 今天真的達標
            self.assertEqual(bool(account_size_note(size, balance, kind=kind, pnl=pnl)), told, (size, balance, pnl))
        note = account_size_note("50,000", "100,000")
        self.assertIn("場內餘額 100,000.00", note)
        self.assertIn("場內倉位 50,000", note)
        self.assertFalse(gui.TradingHelperApp._daily_end_kind(note))
        self.assertFalse(gui.TradingHelperApp._pnl_warning(note))

    def sync(self, sheet, balance, account=NEW):
        w = self.prepare(sheet, balance=balance)
        w._record_day_start(w.profiles.active_name, D("100146.68"))      # bound to "offline-account"
        self.bind(account)
        self.answer(True)
        with patch.object(w, "_after_close_notice") as notice:
            w.read_sheet()
            self.run_until_idle()
            self.settle()
        self.assertEqual([call for call in notice.call_args_list if "今日獲利目標" in str(call)
                          or "每日最大虧損" in str(call)], [])
        self.assertEqual(self.asked.call_count, 1)
        return w

    def test_his_case_new_sheet_still_at_50000(self):
        """新表還在 50,000、新帳號 100,000：說清楚要改場內倉位，照樣不能進場。"""
        sheet = SizedSheet("50000", "95683.83", "-4462.85")
        w = self.sync(sheet, "100000")
        self.assertEqual(sheet.cash, {"internal_balance": "100000.00", "daily_pnl": "0.00"})
        self.assertEqual(len(self.shown), 1, self.shown)
        self.assertIn("對不上試算表的場內倉位 50,000", self.shown[0][1])
        self.assertTrue(w._balance_warning_active())
        self.assertTrue(w.balance_warning_badge.isVisibleTo(w))
        self.assertFalse(w.pnl_warning_badge.isVisibleTo(w))
        self.assertNotIn("請確認並修改場內餘額", w.balance_warning_badge.toolTip())
        with self.assertRaises(gui.AutomationError) as stopped:
            w._require_instruction()
        self.assertIn("場內倉位", str(stopped.exception))

        # 還沒改就再讀：不再跳視窗，只閃快訊；照樣擋。
        with patch.object(w, "_flash_with_phone") as flash:
            w.read_sheet()
            self.run_until_idle()
        self.assertEqual(len(self.shown), 1, self.shown)
        self.assertIn("場內倉位", str(flash.call_args_list))
        self.assertTrue(w._balance_warning_active())

        # 改成 100,000 再重新讀取：驚嘆號不見，可以進場。
        sheet.size = D("100000")
        self.shown.clear()
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.shown, [])
        self.assertFalse(w._balance_warning_active())
        self.assertIsNotNone(w._require_instruction())

    def test_other_notes_of_the_sheet_stay(self):
        sheet = SizedSheet("50000", "48000", "-900")
        sheet.other_note = "請確認進場點位。"
        w = self.sync(sheet, "100000")
        self.assertIn("對不上試算表的場內倉位 50,000", self.shown[0][1])
        self.assertIn("請確認進場點位", self.shown[0][1])
        self.assertTrue(w._balance_warning_active())

    def test_right_size_new_account_has_nothing_to_say(self):
        sheet = SizedSheet("100000", "88500", "-11600")
        w = self.sync(sheet, "100000")
        self.assertEqual(sheet.cash, {"internal_balance": "100000.00", "daily_pnl": "0.00"})
        self.assertEqual(self.shown, [])
        self.assertFalse(w._balance_warning_active())

    def test_real_daily_goal_is_still_announced_and_blocks(self):
        sheet = SizedSheet("100000", "100146.68", "0")
        w = self.prepare(sheet, balance="110146.68")
        w._record_day_start(w.profiles.active_name, D("100146.68"))
        with patch.object(w, "_after_close_notice") as notice:
            w.read_sheet()
            self.run_until_idle()
        self.assertEqual([call.args[0] for call in notice.call_args_list], ["今日獲利目標已達成"])
        self.assertTrue(w.pnl_warning_badge.isVisibleTo(w))
        with self.assertRaises(gui.AutomationError):
            w._require_instruction()

    def test_phone_and_side_panel_say_the_same(self):
        w = self.sync(SizedSheet("50000", "95683.83", "-4462.85"), "100000")
        title, text = w._trade_value_message(w._balance_range_warning_detail())
        self.assertEqual(title, "請確認試算表的場內倉位")
        self.assertNotIn("請調整並更新", text)
        from trading_helper.side_panel import SideQuickPanel
        panel = SideQuickPanel(w)
        self.addCleanup(panel.deleteLater)
        self.assertTrue(panel._update_warning_content("internal_balance"))
        self.assertIn("場內倉位", panel.warning_text.text())
        self.assertNotIn("請確認並修改數值", panel.warning_text.text())
        self.assertFalse(panel._update_warning_content("daily_pnl"))


if __name__ == "__main__":
    unittest.main()
