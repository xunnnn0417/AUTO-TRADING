"""Google 試算表 busy for a moment (2026-12-25: a 503 outlasted the three tries
of about one second and the box showed the library's English).

Offline: every Google answer here is made up, the clock is a stand-in."""
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests  # noqa: E402
from gspread.exceptions import APIError  # noqa: E402

from trading_helper import sheets  # noqa: E402
from trading_helper.entry_status_report import summarize_interruption_reason  # noqa: E402
from trading_helper.models import ValidationError  # noqa: E402
from trading_helper.sheets import (  # noqa: E402
    SHEET_BUSY_SECONDS, SheetReader, plain_sheet_error, sheet_busy_text,
)

BUSY_503 = "Google 試算表暫時沒有回應（503），自動重試後仍沒成功。請稍等幾秒，重新讀取試算表後再操作。"
OLD_WAITS = [0.35, 0.7]                         # between the three tries there have always been
LONG_WAITS = [0.35, 0.7, 1.05, 1.4, 1.75]       # six tries, 5.25 s: within SHEET_BUSY_SECONDS


def google_says(code, message="The service is currently unavailable."):
    """The library's own error for an answer of Google with this code."""
    body = {"error": {"code": code, "message": message, "status": "UNAVAILABLE"}}
    return APIError(SimpleNamespace(json=lambda: body, text=message, status_code=code))


def google_error_page(status):
    """Google's HTML error page: the library cannot read it and says code -1."""
    def no_json():
        raise ValueError("Expecting value")
    page = f"<!DOCTYPE html><title>Error {status} (Server Error)!!1</title>"
    return APIError(SimpleNamespace(json=no_json, text=page, status_code=status))


class Clock:
    """Stands in for `time` inside the sheet module: waiting costs nothing."""
    def __init__(self):
        self.now, self.waits = 100.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(round(seconds, 2))
        self.now += seconds

    def __getattr__(self, name):
        return getattr(time, name)


class Call:
    """A Google call that fails `fails` times (None: always), each taking `takes` s."""
    def __init__(self, clock, error, fails=None, takes=0.0, value="ok"):
        self.clock, self.error, self.fails, self.takes, self.value = clock, error, fails, takes, value
        self.tries = 0

    def __call__(self):
        self.tries += 1
        self.clock.now += self.takes
        if self.fails is None or self.tries <= self.fails:
            raise self.error() if callable(self.error) else self.error
        return self.value


def in_task(work):
    """Run `work` the way LAB runs a sheet task: on a thread of its own."""
    box = {}

    def run():
        try:
            box["value"] = work()
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(20)
    return box.get("value"), box.get("error")


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        patcher = patch.object(sheets, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reader = SheetReader()
        self.told = []
        self.reader.on_busy = self.told.append

    def run_task(self, *steps):
        """One task: its Google calls one after another (a number: a pause)."""
        def work():
            results = []
            for step in steps:
                if isinstance(step, (int, float)):
                    self.clock.now += step
                    continue
                try:
                    results.append((self.reader._run_gspread(step), None))
                except Exception as exc:
                    results.append((None, exc))
            return results
        return in_task(work)[0]

    def run_call(self, call):
        return self.run_task(call)[0]

    def always(self, error=None):
        return Call(self.clock, error or (lambda: google_says(503)))

    def flaky(self, fails=5):
        return Call(self.clock, lambda: google_says(503), fails=fails)


class RetryTests(Base):
    def test_the_503_that_was_seen_is_now_waited_out(self):
        self.assertEqual(str(google_says(503)), "APIError: [503]: The service is currently unavailable.")
        call = self.flaky(4)
        value, error = self.run_call(call)
        self.assertEqual((value, error, call.tries), ("ok", None, 5))    # the old code gave up at 3
        self.assertEqual(self.clock.waits, [0.35, 0.7, 1.05, 1.4])
        self.assertEqual(self.told, ["Google 試算表暫時沒有回應，正在自動重試，請稍等幾秒。"])    # once

    def test_a_503_that_stays_is_given_up_within_the_seconds_and_said_plainly(self):
        call = self.always()
        value, error = self.run_call(call)
        self.assertIsInstance(error, APIError)                 # the same error as before, not another type
        self.assertEqual((call.tries, self.clock.waits), (6, LONG_WAITS))
        self.assertLessEqual(sum(self.clock.waits), SHEET_BUSY_SECONDS)
        text = plain_sheet_error(error)
        self.assertEqual(text, BUSY_503)
        self.assertEqual(summarize_interruption_reason(text), text)      # the box shows all of it
        self.assertNotIn("APIError", text)
        self.assertEqual(len(self.told), 1)

    def test_each_of_googles_busy_codes_counts(self):
        for code in (500, 502, 503, 504):
            with self.subTest(code=code):
                call = Call(self.clock, lambda code=code: google_says(code, "Internal error"), fails=5)
                self.assertEqual(self.run_call(call), ("ok", None))
                self.assertEqual(call.tries, 6)

    def test_googles_html_error_page_counts_by_its_status(self):
        self.assertEqual(google_error_page(502).code, -1)
        call = Call(self.clock, lambda: google_error_page(502), fails=4)
        self.assertEqual(self.run_call(call), ("ok", None))
        value, error = self.run_call(self.always(lambda: google_error_page(503)))
        self.assertEqual(plain_sheet_error(error), BUSY_503)

    def test_a_slow_failure_gets_no_more_tries_than_before(self):
        for takes in (5.0, 2.6, 30.0):
            with self.subTest(takes=takes):
                self.setUp()
                call = Call(self.clock, lambda: requests.exceptions.ReadTimeout("Read timed out."), takes=takes)
                value, error = self.run_call(call)
                self.assertEqual((call.tries, self.clock.waits), (3, OLD_WAITS))
                self.assertIn("連不上 Google 試算表", plain_sheet_error(error))
                self.assertEqual(self.told, [])

    def test_the_quota_answer_keeps_three_tries(self):
        call = self.always(lambda: google_says(429, "Quota exceeded for quota metric 'Read requests'"))
        value, error = self.run_call(call)
        self.assertEqual((call.tries, self.clock.waits, self.told), (3, OLD_WAITS, []))
        self.assertEqual(plain_sheet_error(error),
                         "Google 試算表說讀寫太頻繁（429），自動重試後仍沒成功。請等一分鐘，重新讀取試算表後再操作。")

    def test_a_dropped_connection_is_tried_longer_too(self):
        dropped = lambda: requests.exceptions.ConnectionError(     # noqa: E731
            "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))")
        call = Call(self.clock, dropped, fails=5)
        self.assertEqual(self.run_call(call), ("ok", None))
        self.assertEqual(call.tries, 6)
        self.assertEqual(self.told, ["連不上 Google 試算表，正在自動重試，請稍等幾秒。"])
        for builtin in (ConnectionResetError("Connection reset by peer"), TimeoutError("timed out")):
            with self.subTest(error=type(builtin).__name__):
                call = Call(self.clock, builtin, fails=4)
                self.assertEqual(self.run_call(call), ("ok", None))

    def test_digits_in_a_text_are_not_taken_for_busy(self):
        """A GID, a tab name or an address may hold "503": tried three times
        as before (the old looseness), never for seconds, never called busy."""
        for error in (ValidationError("網址中的工作表 GID 1250350312 不存在。"),
                      google_says(400, "Unable to parse range: 運算區!A500"),
                      requests.exceptions.ConnectionError("Failed to resolve host (object at 0x5031c0)"),
                      RuntimeError("temporarily unavailable")):
            with self.subTest(error=str(error)[:30]):
                self.setUp()
                call = Call(self.clock, error)
                value, got = self.run_call(call)
                self.assertIs(got, error)
                self.assertEqual((call.tries, self.clock.waits, self.told), (3, OLD_WAITS, []))
                self.assertEqual(sheet_busy_text(got), "")
                self.assertEqual(plain_sheet_error(got),       # not reached at all: said plainly since 2026-12-28
                                 sheets.no_network_text(error) or str(error))

    def test_other_errors_are_raised_at_once_as_before(self):
        for error in (google_says(404, "Requested entity was not found."),
                      google_says(403, "The caller does not have permission"),
                      requests.exceptions.ConnectionError("Failed to resolve 'sheets.example'"),   # offline: no waiting
                      ValidationError("試算表沒有可讀取的資料。"), KeyError("values")):
            with self.subTest(error=type(error).__name__ + str(error)[:20]):
                self.setUp()
                call = Call(self.clock, error)
                value, got = self.run_call(call)
                self.assertIs(got, error)
                self.assertEqual((call.tries, self.clock.waits, self.told), (1, [], []))
                self.assertEqual(plain_sheet_error(got),
                                 sheets.NO_EDIT_TEXT if "does not have permission" in str(error)
                                 else sheets.no_network_text(error) or str(error))

    def test_the_windows_own_thread_never_waits_longer_than_it_did(self):
        """A sheet call made on the window's thread freezes the window while it
        waits (the old 「套用進場價」 does): three tries there, as always."""
        self.assertIs(threading.current_thread(), threading.main_thread())
        call = self.always()
        with self.assertRaises(APIError) as caught:
            self.reader._run_gspread(call)
        self.assertEqual((call.tries, self.clock.waits, self.told), (3, OLD_WAITS, []))
        self.assertEqual(plain_sheet_error(caught.exception), BUSY_503)     # still said plainly
        task_call = self.always()                    # and it took nothing from a task's seconds
        self.run_call(task_call)
        self.assertEqual(task_call.tries, 6)


class OneSpellPerTaskTests(Base):
    """While a sheet task runs, 兩邊平倉 and 休市平倉 have to wait for it: a task
    waits the seconds once, whatever it does between its Google calls."""
    def test_calls_that_follow_each_other_share_the_seconds(self):
        first, second, third = self.always(), self.always(), self.always()
        self.run_task(first, second, third)         # like a read whose first failure is passed over
        self.assertEqual((first.tries, second.tries, third.tries), (6, 3, 3))
        self.assertEqual(self.clock.waits, LONG_WAITS + OLD_WAITS + OLD_WAITS)
        self.assertEqual(len(self.told), 1)

    def test_google_answering_now_and_then_does_not_start_the_seconds_anew(self):
        """Each call fails five times, then is answered (2026-12-25 review: a
        balance write of five calls then held 兩邊平倉 for 26 s)."""
        calls = [self.flaky(5) for _ in range(5)]
        results = self.run_task(*calls)
        self.assertEqual(results[0], ("ok", None))
        self.assertIsInstance(results[1][1], APIError)
        self.assertEqual([call.tries for call in calls], [6, 3, 3, 3, 3])
        # A real task stops at its first error: by then it has waited this long.
        self.assertEqual(sum(LONG_WAITS + OLD_WAITS), 6.3)
        self.assertEqual(self.clock.waits[:7], LONG_WAITS + OLD_WAITS)

    def test_an_answered_call_in_between_keeps_the_spell(self):
        first, fine, later = self.flaky(4), self.flaky(0), self.always()
        results = self.run_task(first, fine, later)
        self.assertEqual((results[0], results[1]), (("ok", None), ("ok", None)))
        self.assertEqual((first.tries, fine.tries), (5, 1))
        self.assertLess(later.tries, 6)             # only what is left of the six seconds
        self.assertLessEqual(self.clock.now - 100.0, SHEET_BUSY_SECONDS + 1.05 + 0.01)

    def test_a_step_on_the_platform_in_between_does_not_bring_the_seconds_back(self):
        """「準備下一筆 SL」 reads the sheet, reads the position on the platform
        (seconds), then writes (2026-12-25 review: it waited twice, 13 s)."""
        for step in (0.7, 2.5, 30.0):
            with self.subTest(step=step):
                self.setUp()
                read, write = self.flaky(5), self.always()
                results = self.run_task(read, step, write)
                self.assertEqual((results[0], read.tries, write.tries), (("ok", None), 6, 3))
                self.assertEqual(self.clock.waits, LONG_WAITS + OLD_WAITS)
                self.assertEqual(plain_sheet_error(results[1][1]), BUSY_503)   # the same words, whichever call gave up
                self.assertEqual(len(self.told), 1)

    def test_a_quota_answer_in_between_does_not_bring_the_seconds_back(self):
        quota = lambda: google_says(429, "Quota exceeded")      # noqa: E731
        calls = [self.always(), self.always(quota), self.always(quota), self.always()]
        self.run_task(*calls)
        self.assertEqual([call.tries for call in calls], [6, 3, 3, 3])

    def test_a_task_whose_first_busy_answer_comes_late_still_has_the_seconds(self):
        fine, write = self.flaky(0), self.always()
        self.run_task(fine, 2.5, write)             # the sheet read was answered, the write meets the 503
        self.assertEqual((fine.tries, write.tries), (1, 6))

    def test_the_record_is_told_once_for_a_task(self):
        first, second = self.flaky(3), self.flaky(3)             # both go past three tries
        results = self.run_task(first, second)
        self.assertEqual((results, first.tries, second.tries), ([("ok", None), ("ok", None)], 4, 4))
        self.assertEqual(len(self.told), 1)

    def test_the_next_task_has_its_own_seconds(self):
        """Every sheet task of LAB runs on a new thread."""
        self.run_call(self.always())
        again = self.always()
        self.run_call(again)
        self.assertEqual(again.tries, 6)
        self.assertEqual(len(self.told), 2)

    def test_another_reader_in_the_same_task_shares_the_seconds(self):
        other, mine, call = SheetReader(), self.always(), self.always()

        def work():
            try:
                self.reader._run_gspread(mine)
            except APIError:
                pass
            return other._run_gspread(call)

        value, error = in_task(work)
        self.assertIsInstance(error, APIError)
        self.assertEqual((mine.tries, call.tries), (6, 3))


class ShownTextTests(Base):
    def test_a_write_tried_again_writes_the_same_cells_once_more_nothing_else(self):
        sent = []

        def batch_update(data, value_input_option=None):
            sent.append((repr(data), value_input_option))
            if len(sent) < 5:
                raise google_says(503)

        worksheet = SimpleNamespace(batch_update=batch_update)
        value, error = in_task(lambda: self.reader._batch_update_values(worksheet, {"C5": "96460.83", "C6": "-741.09"}))
        self.assertIsNone(error)
        self.assertEqual(len(sent), 5)
        self.assertEqual(len(set(sent)), 1)                     # fixed cells, the same values: no second row
        self.assertIn("C5", sent[0][0])

    def test_a_write_given_up_on_is_said_plainly(self):
        tries = []

        def batch_update(data, value_input_option=None):
            tries.append(1)
            raise google_says(503)

        worksheet = SimpleNamespace(batch_update=batch_update)
        value, error = in_task(lambda: self.reader._batch_update_values(worksheet, {"C5": "1"}))
        self.assertIsInstance(error, APIError)
        self.assertEqual((len(tries), plain_sheet_error(error)), (6, BUSY_503))

    def test_opening_the_sheet_busy_is_said_plainly_through_its_own_error(self):
        """Opening wraps every error in its own 「Google 試算表 API 錯誤：…」."""
        config = {"spreadsheet_url": "https://docs.example/spreadsheets/d/made-up/edit#gid=7",
                  "service_account_file": "made-up.json", "worksheet": "計算區"}
        with patch("gspread.service_account", side_effect=lambda **_: (_ for _ in ()).throw(google_says(503))):
            value, error = in_task(lambda: self.reader._open_gspread_worksheet(config))
        self.assertIsInstance(error, ValidationError)
        self.assertIn("APIError: [503]", str(error))             # its own text is as before
        self.assertEqual(plain_sheet_error(error), BUSY_503)

    def test_an_error_raised_from_a_busy_one_keeps_its_own_words(self):
        """After a setting was written and read back, the re-read met a 503:
        the box must still say the setting IS written (2026-12-25 review)."""
        value, busy = self.run_call(self.always())
        self.assertEqual(plain_sheet_error(busy), BUSY_503)
        own = "設定已更新，交易數值尚未確認；請重新讀取試算表。"
        try:
            raise ValidationError(own) from busy
        except ValidationError as failure:
            self.assertEqual(sheet_busy_text(failure), "")
            self.assertEqual(plain_sheet_error(failure), own)

    def test_the_words_say_read_again_first_not_do_it_again(self):
        """A write may be in although its read-back met the 503: doing the same
        update again (a relative one) must not be what the words suggest."""
        for error in (google_says(503), google_says(429), ConnectionResetError("Connection reset")):
            value, got = self.run_call(self.always(error))
            text = plain_sheet_error(got)
            self.assertIn("重新讀取試算表後再操作", text)
            self.assertNotIn("再試一次", text)

    def test_an_error_that_takes_no_mark_is_still_the_error_raised(self):
        class Sealed(ConnectionError):
            __slots__ = ()

            def __setattr__(self, name, value):
                raise AttributeError(name)

        error = Sealed("Connection reset by peer")
        value, got = self.run_call(self.always(error))
        self.assertIs(got, error)
        self.assertEqual(plain_sheet_error(got), "Connection reset by peer")

    def test_the_places_that_show_a_sheet_error_use_the_plain_words(self):
        """Box and phone (one text for both), the notices after a close and
        after opening the platforms, the next-SL card, the 關單時間 note."""
        root = Path(__file__).resolve().parents[1] / "trading_helper"
        gui = (root / "gui.py").read_text(encoding="utf-8")
        # the box and the phone: plain_task_error = plain_sheet_error + the two window errors
        self.assertIn('    text = plain_sheet_error(exc)\n    for english, plain in (', gui)
        for line in ('+ plain_task_error(exc))', 'error=plain_sheet_error(exc)[:300]', 'error=plain_sheet_error(exc)[:200]',
                     '沒有寫回（{plain_sheet_error(exc)}）', '進度尺資料無法讀取：{plain_sheet_error(exc)[:180]}',
                     'reason=plain_task_error(exc)', 'self.reader.on_busy = self.signals.sheet_busy.emit'):
            self.assertIn(line, gui, line)
        self.assertIn("plain_sheet_error(exc)[:500]", (root / "close_lifecycle.py").read_text(encoding="utf-8"))
        self.assertIn("plain_sheet_error(exc)[:160]", (root / "close_time_note.py").read_text(encoding="utf-8"))


class FlashNoticeTests(unittest.TestCase):
    """While Google is tried on, the user is told at once - record, 快訊 and
    phone - so the wait is not taken for a hang (使用者 2026-12-25)."""
    TEXT = "Google 試算表暫時沒有回應，正在自動重試，請稍等幾秒。"

    @classmethod
    def setUpClass(cls):
        import test_compact_followup_controls as fixtures
        from trading_helper import gui
        cls.fixtures, cls.gui = fixtures, gui
        cls.qtapp = fixtures.QApplication.instance() or fixtures.QApplication([])

    def setUp(self):
        self.fixtures.CompactFollowUpControlsTests.setUp(self)
        self.addCleanup(lambda: self.fixtures.CompactFollowUpControlsTests.tearDown(self))
        self.clock = Clock()
        patcher = patch.object(sheets, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_task(self, *calls):
        def work():
            for call in calls:
                try:
                    self.w.reader._run_gspread(call)
                except Exception:
                    pass
        with patch.object(self.gui, "flash_toast") as toast:
            in_task(work)
            self.qtapp.processEvents()          # the task's thread told the window
        return toast

    def test_a_task_that_waits_for_google_tells_computer_and_phone_once(self):
        before = int((getattr(self.w, "balance_same_note", None) or {"id": 0})["id"])
        first, second = Call(self.clock, lambda: google_says(503), fails=3), Call(self.clock, lambda: google_says(503), fails=3)
        toast = self.run_task(first, second)
        toast.assert_called_once_with(self.w, self.TEXT, 5000, logged=True, floating=True)
        note = self.w.balance_same_note                       # the phone shows the same 快訊
        self.assertEqual((note["id"], note["text"], note["duration"]), (before + 1, self.TEXT, 5000))
        self.assertEqual(self.w.log_text.toPlainText().count(self.TEXT), 1)

    def test_a_dropped_connection_has_its_own_words(self):
        dropped = lambda: requests.exceptions.ConnectionError("('Connection aborted.', 'x')")     # noqa: E731
        toast = self.run_task(Call(self.clock, dropped, fails=4))
        toast.assert_called_once_with(self.w, "連不上 Google 試算表，正在自動重試，請稍等幾秒。", 5000,
                                      logged=True, floating=True)

    def test_nothing_is_flashed_when_nothing_is_tried_longer(self):
        """Answered within the three tries, the quota answer, a text that only
        holds the digits, another error: as before, no 快訊."""
        quota = lambda: google_says(429, "Quota exceeded")      # noqa: E731
        toast = self.run_task(Call(self.clock, lambda: google_says(503), fails=2), Call(self.clock, quota),
                              Call(self.clock, ValidationError("GID 1250350312 不存在")),
                              Call(self.clock, google_says(404, "Requested entity was not found.")))
        toast.assert_not_called()
        self.assertNotIn("自動重試", self.w.log_text.toPlainText())


if __name__ == "__main__":
    unittest.main()
