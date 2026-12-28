"""What a person who sets LAB up for the first time ran into (fourth round of
simulated use, 2026-12-26): a 方案 deleted or renamed while its trade is open,
a link to another tab of the book, the same tab in two 方案, a sheet shared as
檢視者. Offline only: made-up names and links, a made-up Google library."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import gui, position_status, sheets
from trading_helper.close_both import missing_calibration
from trading_helper.close_history import CloseHistory
from trading_helper.close_selection import nothing_to_read_word
from trading_helper.models import ValidationError

from test_wrong_use_20261225 import WindowCase


class RecordFollowsTheNameTests(unittest.TestCase):
    """交易紀錄 is kept by 方案 name. After a rename the open trade's row stayed
    under the old name for good and its close made a second row."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "close_history.json"
        self.history = CloseHistory(self.path)
        self.history.record_entry("甲", internal_dir="BUY", external_dir="SELL", balance_before="50000")
        self.history.record_entry("乙", internal_dir="SELL", external_dir="BUY", balance_before="100000")

    def test_the_open_row_goes_with_the_new_name(self):
        row = self.history.open_entry("甲")
        self.assertEqual(self.history.rename_profile("甲", "丙"), 1)
        self.assertIsNone(self.history.open_entry("甲"))
        self.assertEqual(self.history.open_entry("丙"), row)
        self.assertEqual(self.history.row(row)["internal_dir"], "BUY")        # nothing else of it changed
        again = CloseHistory(self.path)                                        # and it is on disk
        self.assertEqual(again.open_entry("丙"), row)
        self.assertEqual(again.row(again.open_entry("乙"))["profile"], "乙")   # the other 方案 is left alone

    def test_the_close_joins_the_renamed_row(self):
        row = self.history.open_entry("甲")
        self.history.rename_profile("甲", "丙")
        self.history.upsert(dict(close_id=self.history.open_entry("丙"), profile="丙", outcome="closed"))
        mine = [r for r in self.history.rows() if r["profile"] in ("甲", "丙")]
        self.assertEqual([(r["id"], r["profile"], r["state"], r["internal_dir"]) for r in mine],
                         [(row, "丙", "closed", "BUY")])

    def test_no_row_of_that_name_writes_nothing(self):
        before = self.path.read_bytes()
        for old, new in (("沒有", "丙"), ("甲", "甲"), ("", "丙"), ("甲", "")):
            with self.subTest(old=old, new=new):
                self.assertEqual(self.history.rename_profile(old, new), 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_deleted_profile_leaves_no_open_row(self):
        row = self.history.open_entry("甲")
        self.assertEqual(self.history.end_unrecorded("甲", "方案已刪除，平倉結果未記錄"), 1)
        self.assertIsNone(self.history.open_entry("甲"))
        self.assertEqual((self.history.row(row)["state"], self.history.row(row)["closure_note"]),
                         ("unknown", "方案已刪除，平倉結果未記錄"))
        self.assertIsNotNone(self.history.open_entry("乙"))
        self.assertEqual(self.history.end_unrecorded("甲", "x"), 0)           # once


class OpenTradeProfileTests(WindowCase):
    """「刪除方案」 asked the plain question also with a trade open: the
    position was then out of LAB's reach (休市平倉 included). 「重新命名」
    turned 「持倉中」 into 「持倉未確認／沒有平倉紀錄」."""

    def setUp(self):
        super().setUp()
        with patch.object(gui, "themed_input_text", return_value=("第二個方案", True)):
            self.w.create_profile()
        self.name = self.w.profiles.active_name
        self.assertEqual(self.name, "第二個方案")
        self.history = self.w.close_history

    def enter(self):
        self.history.record_entry(self.name, internal_dir="BUY", external_dir="SELL", balance_before="50000")
        return self.history.open_entry(self.name)

    def delete(self, answer):
        with patch.object(gui.QMessageBox, "question", return_value=answer) as question, \
                patch.object(self.w, "read_sheet"):
            self.w.delete_profile()
        return question

    def test_with_a_trade_open_it_says_what_is_lost_and_no_keeps_everything(self):
        row = self.enter()
        question = self.delete(gui.QMessageBox.No)
        text = question.call_args.args[2]
        self.assertIn(f"方案「{self.name}」還有持倉。", text)
        self.assertIn("LAB 不會再顯示、同步或平掉這筆持倉，休市平倉也不會處理它", text)
        self.assertEqual(question.call_args.kwargs["yes_text"], "仍要刪除")
        self.assertEqual(question.call_args.args[4], gui.QMessageBox.No)       # the safe key is the default one
        self.assertIn(self.name, self.w.profiles.names())
        self.assertEqual(self.history.open_entry(self.name), row)
        self.assertEqual(self.w.profiles.active_name, self.name)

    def test_deleted_anyway_its_row_is_ended_and_the_name_starts_clean(self):
        row = self.enter()
        self.delete(gui.QMessageBox.Yes)
        self.assertNotIn(self.name, self.w.profiles.names())
        self.assertIsNone(self.history.open_entry(self.name))
        self.assertEqual(self.history.row(row)["closure_note"], "方案已刪除，平倉結果未記錄")
        with patch.object(gui, "themed_input_text", return_value=(self.name, True)):
            self.w.create_profile()                                          # the same name again
        self.assertIsNot(position_status.holding(self.w, self.name, self.history.rows()), True)

    def test_without_a_trade_the_question_is_as_before(self):
        question = self.delete(gui.QMessageBox.No)
        self.assertEqual(question.call_args.args[2], f"刪除方案「{self.name}」及其設定？")
        self.assertEqual(question.call_args.kwargs["yes_text"], "刪除")
        self.assertIn(self.name, self.w.profiles.names())

    def test_a_trade_that_was_closed_is_no_reason_to_warn(self):
        row = self.enter()
        self.history.upsert(dict(close_id=row, profile=self.name, outcome="closed"))
        question = self.delete(gui.QMessageBox.No)
        self.assertEqual(question.call_args.kwargs["yes_text"], "刪除")

    def test_renamed_with_a_trade_open_it_is_still_held(self):
        row = self.enter()
        self.assertIs(position_status.status(self.w)["held"], True)
        with patch.object(gui, "themed_input_text", return_value=("真金一號", True)):
            self.w.rename_profile()
        self.assertEqual(self.w.profiles.active_name, "真金一號")
        self.assertEqual(self.history.open_entry("真金一號"), row)
        self.assertIsNone(self.history.open_entry(self.name))
        value = position_status.status(self.w)
        self.assertIs(value["held"], True)                                   # it was None: 「持倉未確認」
        self.assertTrue(value["entry_at"])


def book(*tabs):
    """A made-up Google library with one workbook."""
    made = []
    for number, title in tabs:
        tab = MagicMock()
        tab.id, tab.title = number, title
        made.append(tab)
    spreadsheet = MagicMock()
    spreadsheet.worksheets.return_value = made
    client = MagicMock()
    client.open_by_url.return_value = spreadsheet
    library = NS(service_account=MagicMock(return_value=client),
                 exceptions=NS(WorksheetNotFound=type("WorksheetNotFound", (Exception,), {})))
    return library, made


def link(gid, key="madeupbook"):
    return {"mode": "service_account", "service_account_file": "offline-test.json",
            "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{key}/edit#gid={gid}"}


class LinkToAnotherTabTests(unittest.TestCase):
    """The link was copied with the 「運算區」 tab open: its cells were shown
    as trade values, and 更新 / 多空 wrote the balance, 預期止損 and the
    direction into that tab."""

    def test_the_calculation_tab_is_never_read_or_written_as_the_profile_tab(self):
        library, tabs = book((0, "主要計算區"), (5, "運算區"))
        reader = sheets.SheetReader()
        with patch.dict(sys.modules, {"gspread": library}):
            with self.assertRaises(ValidationError) as refused:
                reader._open_gspread_worksheet(link(5))
            self.assertIn("網址指到的是「運算區」分頁", str(refused.exception))
            self.assertIn("LAB 不會讀也不會寫這一頁", str(refused.exception))
            for name, call in (("read", lambda: reader.read(link(5))),
                               ("read cells", lambda: reader.read_a1_values(link(5), ["C6"])),
                               ("write", lambda: reader.write_a1_values(link(5), {"C6": "50000", "C4": "空"}))):
                with self.subTest(step=name), self.assertRaises(ValidationError):
                    call()
        for tab in tabs:
            self.assertEqual(tab.mock_calls, [], tab.title)                  # nothing asked of any tab
        self.assertEqual(reader._worksheet_cache, {})                        # and it is not remembered as opened

    def test_lab_still_reads_that_tab_by_its_name(self):
        library, tabs = book((0, "主要計算區"), (5, "運算區"))
        reader = sheets.SheetReader()
        with patch.dict(sys.modules, {"gspread": library}):
            self.assertIs(reader._open_gspread_worksheet(link(0)), tabs[0])
            self.assertIs(reader._open_gspread_worksheet(
                {**link(0), "worksheet": "運算區", "_worksheet_name_override": True}), tabs[1])

    def test_a_tab_with_a_name_of_its_own_is_opened_as_before(self):
        library, tabs = book((0, "主要計算區"), (7, "帳號二"), (9, "交易紀錄"))
        reader = sheets.SheetReader()
        with patch.dict(sys.modules, {"gspread": library}):
            self.assertIs(reader._open_gspread_worksheet(link(7)), tabs[1])
            self.assertIs(reader._open_gspread_worksheet(link(9)), tabs[2])

    def test_the_hint_names_the_tab_when_the_book_has_the_usual_one(self):
        library, _tabs = book((0, "主要計算區"), (5, "運算區"), (9, "交易紀錄"))
        reader = sheets.SheetReader()
        self.assertEqual(reader.other_tab_hint(link(9)), "")                 # not known yet: nothing is asked of Google
        library.service_account.assert_not_called()
        with patch.dict(sys.modules, {"gspread": library}):
            reader._open_gspread_worksheet(link(9))
        self.assertIn("網址指到的是「交易紀錄」分頁，不是「主要計算區」", reader.other_tab_hint(link(9)))
        self.assertIn("不要在這裡更新", reader.other_tab_hint(link(9)))
        self.assertEqual(library.service_account.call_count, 1)             # the hint itself asked nothing

    def test_no_hint_for_the_usual_tab_or_a_book_without_one(self):
        library, _tabs = book((0, "主要計算區"), (5, "運算區"))
        reader = sheets.SheetReader()
        with patch.dict(sys.modules, {"gspread": library}):
            reader._open_gspread_worksheet(link(0))
        self.assertEqual(reader.other_tab_hint(link(0)), "")
        library, _tabs = book((3, "我的帳號"), (5, "運算區"))                # he named his tab himself
        reader = sheets.SheetReader()
        with patch.dict(sys.modules, {"gspread": library}):
            reader._open_gspread_worksheet(link(3, "otherbook"))
        self.assertEqual(reader.other_tab_hint(link(3, "otherbook")), "")
        self.assertEqual(reader.other_tab_hint({}), "")


def google_error(code, message):
    error = Exception(f"APIError: [{code}]: {message}")
    error.response = NS(status_code=code)
    return error


class ViewerOnlySheetTests(unittest.TestCase):
    """A sheet shared as 檢視者: reading works, every write was shown as
    「APIError: [403]: The caller does not have permission」."""

    def test_no_permission_is_said_in_plain_words(self):
        text = sheets.plain_sheet_error(google_error(403, "The caller does not have permission"))
        self.assertEqual(text, sheets.NO_EDIT_TEXT)
        self.assertIn("權限選「編輯者」", text)
        self.assertNotIn("APIError", text)
        bare = Exception("APIError: [403]: The caller does not have permission")      # no answer object on it
        self.assertEqual(sheets.plain_sheet_error(bare), sheets.NO_EDIT_TEXT)

    def test_too_many_requests_is_not_called_a_permission_matter(self):
        for message in ("Quota exceeded for quota metric 'Write requests'", "rateLimitExceeded", "RESOURCE_EXHAUSTED"):
            with self.subTest(message=message):
                error = google_error(403, message)
                self.assertEqual(sheets.no_edit_permission_text(error), "")
                self.assertEqual(sheets.plain_sheet_error(error), str(error))

    def test_other_errors_are_shown_as_before(self):
        for error in (google_error(400, "Unable to parse range"), ValueError("讀回值不一致"),
                      ValidationError("更新結果尚未確認，請重新讀取；本次未自動還原數值。")):
            with self.subTest(error=error):
                self.assertEqual(sheets.plain_sheet_error(error), str(error))
        busy = google_error(503, "The service is currently unavailable.")
        busy._sheet_busy = ("server", 503)
        self.assertIn("Google 試算表暫時沒有回應（503）", sheets.plain_sheet_error(busy))


class SameTabInTwoProfilesTests(WindowCase):
    """The second account's 方案 was given the first one's link without a
    word; its balance then overwrote the first one's."""

    LINK = "https://docs.google.com/spreadsheets/d/madeupbook/edit#gid=7"

    def setUp(self):
        super().setUp()
        self.first = self.w.profiles.active_name
        self.w.store.data["sheet"]["spreadsheet_url"] = self.LINK
        self.w.save_config()
        with patch.object(gui, "themed_input_text", return_value=("第二個帳號", True)):
            self.w.create_profile()
        self.assertEqual(self.w.store.data["sheet"].get("spreadsheet_url", ""), "")     # a new 方案 has no link

    def save(self, url, answer=None):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.sheet_fields["spreadsheet_url"].setText(url)
        with patch.object(gui.QMessageBox, "question", return_value=answer) as question, \
                patch.object(gui.QMessageBox, "warning") as warning, \
                patch.object(self.w, "_refresh_close_notes", create=True):
            dialog.save()
        warning.assert_not_called()
        return question

    def saved_link(self):
        return str(self.w.store.data["sheet"].get("spreadsheet_url", ""))

    def test_it_is_asked_and_no_saves_nothing(self):
        question = self.save(self.LINK, gui.QMessageBox.No)
        text = question.call_args.args[2]
        self.assertIn(f"方案「{self.first}」已經在用這份試算表的同一個分頁", text)
        self.assertIn("場內餘額和每日盈虧會互相覆蓋", text)
        self.assertEqual(self.saved_link(), "")
        self.assertEqual(self.saved()["sheet"].get("spreadsheet_url", ""), "")

    def test_yes_saves_it_and_it_is_not_asked_again(self):
        self.save(self.LINK, gui.QMessageBox.Yes).assert_called_once()
        self.assertEqual(self.saved_link(), self.LINK)
        self.save(self.LINK, gui.QMessageBox.No).assert_not_called()         # an unchanged link: other settings can be saved
        self.assertEqual(self.saved_link(), self.LINK)

    def test_the_same_tab_written_another_way_is_asked_too(self):
        other_form = "https://docs.google.com/spreadsheets/d/madeupbook/edit?usp=sharing&gid=7#gid=7"
        self.save(other_form, gui.QMessageBox.No).assert_called_once()
        self.assertEqual(self.saved_link(), "")

    def test_another_tab_or_another_book_is_not_asked(self):
        for url in ("https://docs.google.com/spreadsheets/d/madeupbook/edit#gid=8",
                    "https://docs.google.com/spreadsheets/d/anotherbook/edit#gid=7"):
            with self.subTest(url=url):
                self.save(url, gui.QMessageBox.No).assert_not_called()
                self.assertEqual(self.saved_link(), url)

    def test_the_test_profile_is_made_to_share_one(self):
        with patch.object(gui, "themed_input_text", return_value=("測試", True)), \
                patch.object(self.w, "_flash_with_phone"):
            self.w.create_profile()
        self.save(self.LINK, gui.QMessageBox.No).assert_not_called()
        self.assertEqual(self.saved_link(), self.LINK)


class UnconfirmedUpdateWordsTests(unittest.TestCase):
    """After an 更新 that did not get through, 填入 said 「更新結果尚未確認…
    數值已保留，請調整並更新後再操作」: there was nothing to adjust."""

    def test_it_says_to_read_again(self):
        title, text = gui.TradingHelperApp._trade_value_message("更新結果尚未確認，請重新讀取試算表。")
        self.assertEqual(title, "請重新讀取試算表")
        self.assertIn("請按「重新讀取」", text)
        self.assertNotIn("請調整", text)

    def test_a_value_to_adjust_is_said_as_before(self):
        title, text = gui.TradingHelperApp._trade_value_message("場內止損點數 必須是數字")
        self.assertEqual(title, "請調整交易數值")
        self.assertEqual(text, "場內止損點數 必須是數字。\n數值已保留，請調整並更新後再操作。")


class NoPlatformChosenTests(unittest.TestCase):
    """A 方案 with no platform chosen: the 兩邊平倉 list called it 「沒持倉」
    although nothing was read, and 休市平倉 said 「場內： 尚未支援自動平倉。」"""

    def word(self, internal, external):
        app = NS(profiles=NS(load_profile=lambda name: {"ui": {"internal_platform": internal,
                                                                "external_platform": external}}))
        return nothing_to_read_word(app, "甲")

    def test_the_list_says_why_nothing_was_read(self):
        self.assertEqual(self.word("", ""), "沒選平台")
        self.assertEqual(self.word("無", ""), "沒選平台")
        self.assertEqual(self.word("其他裝置", "無"), "平台在其他裝置")

    def test_a_profile_that_was_read_is_said_as_before(self):
        for chosen in (("cTrader", "MT5"), ("cTrader", "其他裝置"), ("無", "MT5")):
            with self.subTest(chosen=chosen):
                self.assertEqual(self.word(*chosen), "沒持倉")
        broken = NS(profiles=NS(load_profile=MagicMock(side_effect=KeyError("甲"))))
        self.assertEqual(nothing_to_read_word(broken, "甲"), "沒持倉")

    def test_the_close_check_names_the_missing_platform(self):
        self.assertEqual(missing_calibration("", {}), "還沒選擇平台。")
        self.assertEqual(missing_calibration("cTrader", {}), "cTrader 還沒校準「全部平倉按鈕」。")
        self.assertEqual(missing_calibration("MT4", {}), "MT4 尚未支援自動平倉。")
        self.assertEqual(missing_calibration("cTrader", {"bulk_close_button": [1, 2]}), "")


if __name__ == "__main__":
    unittest.main()
