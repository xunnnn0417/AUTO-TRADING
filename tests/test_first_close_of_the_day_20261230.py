"""開平台途中剛好平倉、或今天第一件事就是平倉：餘額不能被舊的蓋回去，
昨天的每日盈虧不能算進今天（使用者 2026-12-30）。Offline: fake sheets and balances only."""
import copy
import threading
import time
import unittest
from contextlib import contextmanager
from decimal import Decimal as D
from unittest.mock import patch

import test_compact_followup_controls as fixtures
import test_open_later_confirms_balance_20261230 as opening
from trading_helper import close_followup, gui

Sheet = opening.Sheet


class ActiveTests(unittest.TestCase):
    """The 方案 on the screen."""
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = opening.OpenLaterTests.prepare
    run_until_idle = opening.OpenLaterTests.run_until_idle
    not_open_yet = opening.OpenLaterTests.not_open_yet
    balance = opening.OpenLaterTests.balance
    settle = opening.OpenLaterTests.settle

    def close(self, after):
        with patch.object(self.w, "_after_close_notice"), self.balance(after):
            self.w._after_close_update()
            self.settle()

    def cash(self, sheet):
        return D(sheet.cash["internal_balance"]), D(sheet.cash["daily_pnl"])

    def test_yesterdays_pnl_is_not_counted_today(self):
        for after, gain in (("50450", "450"), ("49550", "-450")):
            with self.subTest(after=after):
                sheet = Sheet(pnl="-120.50")
                w = self.not_open_yet(sheet)
                self.close(after)
                self.assertEqual(self.cash(sheet), (D(after), D(gain)))
                self.assertEqual(w._day_start_record()[0], D("50000.00"))

    def test_and_the_opening_that_ends_after_it_agrees(self):
        sheet = Sheet(pnl="-120.50")
        w = self.not_open_yet(sheet)
        stale = {"profile": w.profiles.active_name, "value": "50000", "kind": "active", "read_at": time.monotonic()}
        time.sleep(0.02)
        self.close("50450")
        with self.balance("50450"):
            w._platform_balances_done({"results": [stale], "unread": []})
            self.settle()
        self.assertEqual(self.cash(sheet), (D("50450"), D("450")))
        self.assertEqual(w._day_start_record()[0], D("50000.00"))
        self.assertIn("啟動準備完成", self.launch[-1])

    def test_what_today_already_made_is_kept(self):
        """Written by LAB today / typed by him today / a 初始餘額 of today."""
        for how in ("written", "typed", "start"):
            with self.subTest(how=how):
                sheet = Sheet(pnl="200")
                w = self.not_open_yet(sheet, start="49800" if how == "start" else None)
                if how == "written":
                    w._mark_day("pnl_changed_day")
                elif how == "typed":
                    w._mark_day(w.MANUAL_CASH_KEY)
                self.close("50450")
                self.assertEqual(self.cash(sheet), (D("50450"), D("650")))
                if how != "start":
                    self.assertIsNone(w._day_start_record())

    def test_a_start_that_cannot_be_kept_does_not_stop_the_update(self):
        sheet = Sheet(pnl="-120.50")
        w = self.not_open_yet(sheet)
        with patch.object(w, "_record_day_start", side_effect=OSError("made-up")):
            w._write_close_cash(D("50450.00"))
            self.settle()
        self.assertEqual(self.cash(sheet), (D("50450"), D("450")))

    def test_a_start_that_is_known_already_is_what_it_counts_from(self):
        """Read but the check not pressed yet: the sheet still has yesterday's."""
        sheet = Sheet(pnl="-120.50")
        w = self.not_open_yet(sheet, start="50000")
        self.close("50450")
        self.assertEqual(self.cash(sheet), (D("50450"), D("450")))
        self.assertEqual(D(w._day_start_record()[0]), D("50000"))

    def test_the_start_of_the_account_before_is_not_counted_from(self):
        """Bound to another account, its balance not read yet: 100,500 minus
        the other one's 20,000 was written as today's result."""
        for bound, gain in (("cTrader 222", "500"), ("cTrader 111", "80500")):
            with self.subTest(bound=bound):
                sheet = Sheet(balance="100000.00", pnl="0")
                w = self.not_open_yet(sheet, start="20000")
                w.store.data["ui"]["day_start_balance"]["account"] = "cTrader 111"
                w._note_cash_moved()
                with patch.object(w, "_internal_account", return_value=bound), patch.object(w, "_ask_new_account_later"):
                    w._write_close_cash(D("100500.00"))
                    self.settle()
                self.assertEqual(self.cash(sheet), (D("100500"), D(gain)))

    def test_a_result_already_typed_in_the_sheet_stays(self):
        sheet = Sheet(balance="50450.00", pnl="450")
        w = self.not_open_yet(sheet)
        with patch.object(w, "_update_cash_by_itself") as write:
            w._write_close_cash(D("50450.00"))
        self.assertEqual(write.call_args.args[0], {"internal_balance": D("50450.00"), "daily_pnl": D("450.00")})
        self.assertIsNone(w._day_start_record())


class Reader:
    """Every 方案's own sheet."""
    def __init__(self, **cash):
        self.cash, self.writes = cash, []

    def write_field_values(self, sheet, values, source_row=None):
        self.writes.append((sheet["who"], dict(values)))
        self.cash[sheet["who"]].update(values)
        return {key: key for key in values}

    def read_field_values(self, sheet, keys, source_row=None):
        return {key: self.cash[sheet["who"]][key] for key in keys}

    def read_a1_values(self, _sheet, cells):
        return {cell: "" for cell in cells}


class OtherProfileTests(unittest.TestCase):
    """乙 is opened together with 丙, which takes long to log in."""
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def setUp(self):
        fixtures.CompactFollowUpControlsTests.setUp(self)
        w = self.w
        w._startup_platform_check_pending = False
        names = w.profiles.data["profiles"]
        for name in ("乙", "丙"):
            names[name] = copy.deepcopy(names[w.profiles.active_name])
            names[name]["ui"].update(internal_platform="cTrader", external_platform="MT5")
            for key in ("day_start_balance", "pnl_changed_day", w.MANUAL_CASH_KEY):
                names[name]["ui"].pop(key, None)
            names[name]["sheet"]["who"] = name
        self.reader = Reader(乙={"internal_balance": "20000.00", "daily_pnl": "-75.00"},
                             丙={"internal_balance": "9000.00", "daily_pnl": "0"})
        self.now = {"乙": "20000", "丙": "9000"}
        self.results = []
        for target, name, value in (
                (w, "reader", self.reader), (w, "_read_profile_balance", self.read),
                (w, "_profile_sheet_cash", self.sheet_cash), (w, "_after_close_notice", lambda *_a, **_k: None),
                (w, "_show_platform_launch_note", lambda *_a, **_k: None), (time, "sleep", lambda _s: None),
                (type(w), "PLATFORM_BALANCE_WAIT", 20),
                # (the platform shows no 場內 position any more)
                (close_followup, "read_internal_closure", lambda *_a: {"confirmed_at": 1.0})):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.slow, self.during = 2, lambda: None

    def sheet_cash(self, sheet):
        cash = self.reader.cash[sheet["who"]]
        return 4, D(cash["internal_balance"]), D(cash["daily_pnl"])

    def read(self, name, _config, _platform):
        if name == "丙" and self.slow:
            self.slow -= 1
            if not self.slow:
                self.during()               # 乙 was read already
            raise RuntimeError("還在登入")
        return self.now[name]

    def close_in_background(self, value, written=True):
        self.now["乙"] = value
        with patch.object(gui.threading, "Thread") as thread:
            self.w._after_close_background("乙", None)
        self.update = thread.call_args.kwargs
        if written:
            self.finish_close()

    def finish_close(self, kind="done"):
        sent = []
        with patch.object(self.w, "signals") as signals, \
                patch.object(gui, "calculate_ruler_from_sheet", return_value=(None, "")):
            signals.after_close_background.emit.side_effect = sent.append
            self.update["target"](*self.update["args"])
        self.assertEqual(sent[0]["kind"], kind, sent[0])
        self.w._after_close_background_done(sent[0])
        threading.Event().wait(0.04)        # (the clock ticks every 15 ms; sleep is replaced here)

    def open_both(self):
        with patch.object(self.w, "signals") as signals:
            self.w._read_opened_balances({"乙": "cTrader", "丙": "MT5"}, 0)
        payload = signals.platform_balances_read.emit.call_args.args[0]
        self.results = {item["profile"]: item for item in payload["results"]}
        return payload

    @staticmethod
    def now_threads():
        """What a thread is started for runs at once."""
        started = []

        class Now:
            def __init__(self, target, args=(), daemon=None):
                started.append((target, args))

            def start(self):
                started[-1][0](*started[-1][1])
        return patch.object(gui.threading, "Thread", Now)

    def done(self, payload, pick="last", during=None):
        def ask(*_a):
            if during:
                during()
            return pick
        with patch.object(self.w, "_ask_overnight_batch", side_effect=ask), self.now_threads():
            self.w._platform_balances_done(payload)
        self.w._platform_preparation = None

    def assertCash(self, balance, pnl, start):
        cash = self.reader.cash["乙"]
        self.assertEqual((D(cash["internal_balance"]), D(cash["daily_pnl"])), (D(balance), D(pnl)))
        self.assertEqual(D(self.w._day_start_record_of("乙")["value"]), D(start))

    def test_closed_and_written_while_another_logs_in(self):
        self.during = lambda: self.close_in_background("20300")
        payload = self.open_both()
        self.assertEqual((self.results["乙"]["value"], self.results["乙"]["kind"]), ("20300.00", "same"))
        self.done(payload)
        self.assertCash("20300", "300", "20000")

    def test_closed_but_not_written_yet_is_left_to_that_update(self):
        self.during = lambda: self.close_in_background("20300", written=False)
        payload = self.open_both()
        self.assertEqual(self.results["乙"]["kind"], "closing")
        self.assertEqual([who for who, _values in self.reader.writes], [])
        self.assertIn("剛平倉", "".join(self.w._platform_balance_lines(payload["results"], [])))
        self.done(payload)
        self.assertIsNone(self.w._day_start_record_of("乙"))
        self.finish_close()
        self.assertCash("20300", "300", "20000")

    def test_closed_while_the_question_is_open(self):
        self.now["乙"] = "20100"                    # an overnight difference: asked
        payload = self.open_both()
        self.done(payload, during=lambda: self.close_in_background("20400"))
        self.assertCash("20400", "400", "20000")

    def test_nothing_closed_is_as_before(self):
        self.now["乙"] = "20100"
        payload = self.open_both()
        self.assertEqual((self.results["乙"]["kind"], self.reader.writes), ("ask", []))
        self.assertIn("選好今天的初始餘額後，才會更新試算表", "".join(self.w._platform_balance_lines(payload["results"], [])))
        self.done(payload)
        self.assertCash("20100", "100", "20000")
        self.assertEqual([values for who, values in self.reader.writes if who == "乙"],
                         [{"internal_balance": "20100.00", "daily_pnl": "100.00"}])        # both at once

    def test_read_again_when_another_took_long(self):
        """Closed on the platform, LAB has not noticed yet."""
        def later():
            self.now["乙"] = "20300"
            self.w.PLATFORM_BALANCE_KEEPS = -1
        self.during = later
        self.open_both()
        self.assertEqual(self.results["乙"]["value"], "20300.00")

    def record(self, value):
        self.w._record_day_start("乙", D(value))

    def closed_unnoticed(self):
        """乙 closed on the platform while 丙 was logging in; LAB notices it
        only after the opening is over."""
        def later():
            self.now["乙"] = "20300"
            self.w.PLATFORM_BALANCE_KEEPS = -1
        self.during = later
        return self.open_both()

    def test_a_close_that_is_noticed_later_is_not_lost(self):
        """(the balance was written alone: that update found 「same as
        before」 and the trade never got into 每日盈虧)"""
        for how, pnl, want, start in (("start", "0", "300", "20000"), ("changed", "120", "420", "19880")):
            with self.subTest(how=how):
                self.slow, self.now["乙"] = 2, "20000"
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl=pnl)
                for key in ("day_start_balance", "pnl_changed_day"):
                    self.w.profiles.data["profiles"]["乙"]["ui"].pop(key, None)
                if how == "start":
                    self.record("20000")
                else:
                    self.w._mark_day("pnl_changed_day", "乙")
                    self.w._cash_moved_at.clear()       # (long ago, not in the same tick)
                self.done(self.closed_unnoticed())
                self.assertCash("20300", want, start)
                self.close_in_background("20300")
                self.assertCash("20300", want, start)

    def test_noticed_after_the_overnight_question_was_answered(self):
        self.done(self.closed_unnoticed(), pick="last")
        self.assertCash("20300", "300", "20000")
        self.close_in_background("20300")               # (finish_close: told as done, not 「same as before」)
        self.assertCash("20300", "300", "20000")

    def test_values_typed_today_are_left_to_the_update_after_the_close(self):
        self.reader.cash["乙"]["daily_pnl"] = "-50"
        self.w._mark_day(self.w.MANUAL_CASH_KEY, "乙")
        payload = self.closed_unnoticed()
        self.assertEqual((self.results["乙"]["kind"], self.reader.writes), ("manual", []))
        self.assertIn("你自己輸入的", "".join(self.w._platform_balance_lines(payload["results"], [])))
        self.done(payload)
        self.assertIsNone(self.w._day_start_record_of("乙"))
        self.close_in_background("20300")
        self.assertEqual(D(self.reader.cash["乙"]["daily_pnl"]), D("250"))

    def test_the_answer_arrives_while_the_close_is_being_written(self):
        """It counted from the sheet's last one; the answer says 20,100."""
        self.now["乙"] = "20100"
        payload = self.open_both()

        def during():
            self.close_in_background("20400", written=False)
            sent = []
            with patch.object(self.w, "signals") as signals, \
                    patch.object(gui, "calculate_ruler_from_sheet", return_value=(None, "")):
                signals.after_close_background.emit.side_effect = sent.append
                self.update["target"](*self.update["args"])
            self.sent = sent[0]
            self.assertEqual(D(self.reader.cash["乙"]["daily_pnl"]), D("400"))      # from 20,000 as well
        self.done(payload, pick="value", during=during)
        self.assertCash("20400", "300", "20100")
        with patch.object(gui.threading, "Thread") as thread:
            self.w._after_close_background_done(self.sent)
            thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
        self.assertCash("20400", "300", "20100")

    def test_a_failed_write_does_not_bring_yesterday_back(self):
        """The first close of the day is not written (503), then a second one."""
        write = self.reader.write_field_values
        with patch.object(self.reader, "write_field_values", side_effect=RuntimeError("503")):
            self.now["乙"] = "20200"
            with patch.object(gui.threading, "Thread") as thread:
                self.w._after_close_background("乙", None)
            sent = []
            with patch.object(self.w, "signals") as signals:
                signals.after_close_background.emit.side_effect = sent.append
                thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
            self.assertEqual(sent[0]["kind"], "error")
            self.w._after_close_background_done(sent[0])
        self.assertIsNotNone(write)
        self.close_in_background("20500")
        self.assertCash("20500", "500", "20000")

    def test_background_close_keeps_what_today_already_made(self):
        self.w._mark_day("pnl_changed_day", "乙")
        self.close_in_background("20300")
        self.assertEqual(D(self.reader.cash["乙"]["daily_pnl"]), D("225"))
        self.assertIsNone(self.w._day_start_record_of("乙"))

    # ---- one at a time: 開啟平台 / closes of the same 方案 ----------------
    def open_only(self):
        """「開啟平台」 of 乙 alone -> what it tells the window."""
        with patch.object(self.w, "signals") as signals:
            self.w._read_opened_balances({"乙": "cTrader"}, 0)
        return signals.platform_balances_read.emit.call_args.args[0]

    def close_task(self, card=None):
        """What the update after a close of 乙 runs in its thread -> what it tells."""
        sent = []
        with patch.object(gui.threading, "Thread") as thread:
            self.w._after_close_background("乙", None)
        args = list(thread.call_args.kwargs["args"])
        args[4] = card

        def run():
            self.w._after_close_background_task(*args)
        self.sent = sent
        return run

    def told(self):
        signals = patch.object(self.w, "signals").start()
        self.addCleanup(patch.stopall)
        signals.after_close_background.emit.side_effect = lambda result: self.sent.append(result)
        ruler = patch.object(gui, "calculate_ruler_from_sheet", return_value=(None, "")).start()
        return signals, ruler

    def test_a_close_noticed_after_the_opening_does_not_bring_yesterday_back(self):
        for yesterday in ("300", "-75", "0"):
            with self.subTest(yesterday=yesterday):
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl=yesterday)
                ui = self.w.profiles.data["profiles"]["乙"]["ui"]
                for key in ("day_start_balance", "pnl_changed_day"):
                    ui.pop(key, None)
                self.w.__dict__.pop("_cash_written", None)
                self.w.__dict__.pop("_cash_moved_at", None)
                self.record("20000")
                self.now["乙"] = "19670"
                self.done(self.open_only())
                self.assertCash("19670", "-330", "20000")
                self.close_in_background("19670")
                self.assertCash("19670", "-330", "20000")
                self.close_in_background("19870")
                self.assertCash("19870", "-130", "20000")

    def test_a_failed_opening_does_not_make_the_new_balance_the_start(self):
        self.now["乙"] = "19670"
        payload = self.open_only()
        with patch.object(self.reader, "write_field_values", side_effect=RuntimeError("503")):
            self.done(payload)
        self.assertEqual(self.reader.cash["乙"], {"internal_balance": "20000.00", "daily_pnl": "-75.00"})
        self.assertEqual(D(self.w._day_start_record_of("乙")["value"]), D("20000"))
        # The close had been in it already: nothing new to be seen, the
        # balance that could not be written is written now.
        self.close_in_background("19670", written=False)
        with self.now_threads():
            self.finish_close("same")
        self.assertCash("19670", "-330", "20000")

    def test_written_but_not_read_back(self):
        """Google's 503 on the reading back: the write is in the sheet."""
        broken = patch.object(self.reader, "read_field_values", side_effect=RuntimeError("503"))
        # by the opening, before the close was noticed
        self.now["乙"] = "19670"
        payload = self.open_only()
        with broken:
            self.done(payload)
        self.close_in_background("19670")
        self.assertCash("19670", "-330", "20000")
        # by the update after a close: the start it counted from is kept
        self.w.profiles.data["profiles"]["乙"]["ui"].pop("day_start_balance")
        self.w.profiles.data["profiles"]["乙"]["ui"].pop("pnl_changed_day")
        self.w.__dict__.pop("_cash_written")
        self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl="300")
        run = self.close_task()
        with patch.object(self.w, "signals") as signals, broken:
            signals.after_close_background.emit.side_effect = self.sent.append
            run()
        self.assertEqual(self.sent[0]["kind"], "error")
        self.w._after_close_background_done(self.sent[0])
        self.assertCash("19670", "-330", "20000")

    def test_background_close_of_another_account(self):
        self.record("20000")
        ui = self.w.profiles.data["profiles"]["乙"]["ui"]
        ui["day_start_balance"]["account"] = "cTrader 111"
        self.w.profiles.data["profiles"]["乙"]["platforms"]["cTrader"]["account_number"] = {"internal": "222"}
        self.reader.cash["乙"].update(internal_balance="50000.00", daily_pnl="0")
        self.close_in_background("50300")
        self.assertCash("50300", "300", "20000")        # (his 初始餘額 is asked for at the next read)
        self.w.__dict__.pop("_cash_moved_at", None)
        self.w.__dict__.pop("_cash_written", None)
        ui = self.w.profiles.data["profiles"]["乙"]["ui"]
        ui.pop("pnl_changed_day", None)
        self.now["乙"] = "50400"
        self.reader.writes.clear()
        self.open_only()
        self.assertEqual(self.reader.writes, [("乙", {"internal_balance": "50400.00"})])
        # A close noticed after that: 50,400 minus what the sheet had before
        # (it may be the other account's) is not its result.
        run = self.close_task()
        self.told()
        run()
        self.assertEqual(self.sent[0]["kind"], "same")
        self.assertEqual(self.reader.cash["乙"], {"internal_balance": "50400.00", "daily_pnl": "300.00"})

    def overlap(self, opened, closed, first):
        """The first write hangs (Google's 503, tried again) and a trade
        closes meanwhile: LAB notices it at once."""
        entered, go, write = threading.Event(), threading.Event(), self.reader.write_field_values

        def slow(sheet, values, source_row=None):
            if not entered.is_set():
                entered.set()
                self.assertTrue(go.wait(10))
            return write(sheet, values, source_row)
        self.now["乙"] = opened
        self.told()
        with patch.object(self.reader, "write_field_values", side_effect=slow):
            one = threading.Thread(target=first, daemon=True)
            one.start()
            self.assertTrue(entered.wait(10))
            self.now["乙"] = closed
            with patch.object(gui.threading, "Thread") as thread:
                self.w._after_close_background("乙", None)
            self.sent = []
            two = threading.Thread(target=thread.call_args.kwargs["target"],
                                   args=thread.call_args.kwargs["args"], daemon=True)
            two.start()
            two.join(0.3)
            self.assertEqual(self.reader.writes, [])        # it waits for its turn
            go.set()
            one.join(10)
            two.join(10)
        self.assertEqual(self.sent[0]["kind"], "done", self.sent[0])

    def test_an_old_balance_that_arrives_late_does_not_stay(self):
        self.record("20000")
        self.reader.cash["乙"]["daily_pnl"] = "0"
        self.overlap("20250", "19700", lambda: self.w._read_opened_balances({"乙": "cTrader"}, 0))
        self.assertCash("19700", "-300", "20000")
        self.assertEqual([values["internal_balance"] for _who, values in self.reader.writes], ["20250.00", "19700.00"])

    def test_nor_does_an_old_daily_pnl(self):
        self.record("20000")
        self.overlap("20000", "19670", lambda: self.w._write_profile_pnl("乙", "0.00", None, "20000"))
        self.assertCash("19670", "-330", "20000")

    def test_two_closes_at_the_same_time(self):
        """The second one is done while the first still reads the platform."""
        for seen, start in (("19670", None), ("19670", "20000"), ("20900", None)):
            with self.subTest(seen=seen, start=start):
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl="300")
                self.w.__dict__.pop("_cash_written", None)
                if start:
                    self.record(start)
                self.now["乙"] = "19670"
                first = self.close_task()
                second = self.close_task()
                self.told()
                read, calls = self.w._read_profile_balance, []

                def slow(*args):
                    calls.append(1)
                    if len(calls) == 1:
                        second()
                        return seen         # (20,900: what it showed before the second read it)
                    return read(*args)
                with patch.object(self.w, "_read_profile_balance", side_effect=slow):
                    first()
                cash = self.reader.cash["乙"]
                self.assertEqual((cash["internal_balance"], cash["daily_pnl"]), ("19670.00", "-330.00"))
                self.assertEqual([one["kind"] for one in self.sent], ["done", "done"])

    def test_the_second_result_comes_a_moment_later(self):
        """Another close is written just after this one looked, and its own
        result is not in the balance yet: it looks again."""
        self.now["乙"] = "19670"
        first, second = self.close_task(), self.close_task()
        self.told()
        read, write, looked, seen = self.w._read_profile_balance, self.reader.write_field_values, threading.Event(), []

        def reading(*args):
            if threading.current_thread().name == "second":
                seen.append(1)
                if len(seen) == 4:
                    self.now["乙"] = "19870"
                threading.Timer(0.1, looked.set).start()
            return read(*args)

        def writing(*args, **kwargs):
            if not seen:
                threading.Event().wait(0.04)
                other.start()
                self.assertTrue(looked.wait(10))
            return write(*args, **kwargs)
        other = threading.Thread(target=second, name="second", daemon=True)
        with patch.object(self.w, "_read_profile_balance", side_effect=reading), \
                patch.object(self.reader, "write_field_values", side_effect=writing):
            first()
            other.join(10)
        self.assertEqual([one["kind"] for one in self.sent], ["done", "done"])
        cash = self.reader.cash["乙"]
        self.assertEqual((cash["internal_balance"], cash["daily_pnl"]), ("19870.00", "-130.00"))

    def test_not_closed_yet_is_not_called_done(self):
        """「開啟平台」 wrote the balance, then only 場外 closed: 場內's result
        is still to come (it is looked at again until the balance moves)."""
        self.record("20000")
        self.now["乙"] = "20100"
        self.done(self.open_only())
        for check, kind in (({"open": True}, "same"), ({"error": "?"}, "same"), ({"confirmed_at": 1.0}, "done")):
            with self.subTest(check=check):
                self.w.__dict__["_cash_written"]["乙"].update(closed=False, at=time.monotonic())
                run = self.close_task(card={"profile": "乙"})
                self.told()
                with patch("trading_helper.close_followup.read_internal_closure", return_value=check):
                    run()
                self.assertEqual((self.sent[-1]["kind"], self.sent[-1]["close_check"]), (kind, check))
                self.assertCash("20100", "100", "20000")

    def lost_overnight(self, value="19700"):
        """-300 overnight, 今天的初始餘額 not chosen yet (the question is
        open): nothing is written."""
        self.now["乙"] = value
        writes = list(self.reader.writes)
        self.open_only()
        self.assertIsNone(self.w._day_start_record_of("乙"))
        self.assertEqual(self.reader.writes, writes)

    def test_it_is_asked_again_with_the_same_last_balance(self):
        for value, pnl in (("19700", "-300"), ("19600", "-400"), ("20000", "0")):
            with self.subTest(then=value):
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl="55")
                self.w.profiles.data["profiles"]["乙"]["ui"].pop("day_start_balance", None)
                self.w.__dict__.pop("_cash_written", None)
                self.lost_overnight()
                self.now["乙"] = value              # (moved again before 「開啟平台」 the second time)
                self.done(self.open_only())
                self.assertCash(value, pnl, "20000")

    def test_a_close_brings_it_back_to_what_the_sheet_shows(self):
        self.lost_overnight()
        self.close_in_background("20000")
        self.assertCash("20000", "0", "20000")
        self.close_in_background("20100")
        self.assertCash("20100", "100", "20000")

    def test_closed_on_the_next_day(self):
        """Yesterday's -300 is not today's."""
        self.lost_overnight()
        with patch.object(self.w, "_trading_day_now", return_value="2099-01-01"):
            self.close_in_background("19800")
            self.assertCash("19800", "100", "19700")

    def other_account(self):
        config = self.w.profiles.data["profiles"]["乙"]
        config["ui"]["day_start_balance"] = {"day": "2020-01-01", "value": "20000", "account": "cTrader 111"}
        config["platforms"]["cTrader"]["account_number"] = {"internal": "222"}

    def test_the_account_was_changed_since_yesterday(self):
        """The sheet still shows 20,000 of the account before (80,500 was
        written as the day's result)."""
        for asked in ("closed", "not yet"):
            with self.subTest(asked=asked):
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl="55")
                for key in ("_cash_written", "_cash_moved_at", "_close_bg_running"):
                    self.w.__dict__.pop(key, None)
                self.w.profiles.data["profiles"]["乙"]["ui"].pop("pnl_changed_day", None)
                self.other_account()
                self.now["乙"] = "100000"
                payload = self.open_only()
                if asked == "closed":
                    self.done(payload, pick="value")
                self.close_in_background("100500")
                self.assertCash("100500", "500", "100000")

    def test_and_nobody_has_read_the_new_one_yet(self):
        """Not known what it was before the trade: told, nothing written."""
        for seen in (None, "100500"):
            with self.subTest(seen=seen):
                self.other_account()
                for key in ("_unsettled_cash", "_close_bg_running"):
                    self.w.__dict__.pop(key, None)
                self.now["乙"] = "100500"
                if seen:                            # (read after the close, noticed later)
                    self.open_only()
                run = self.close_task()
                self.told()
                run()
                self.assertEqual(self.sent[0]["kind"], "same" if seen else "error", self.sent[0])
                if not seen:
                    self.assertIn("換了帳號", self.sent[0]["error"])
                self.assertEqual(self.reader.writes, [])

    def test_the_screen_is_told_too_when_the_account_was_changed(self):
        w = self.w
        w.store.data["ui"]["day_start_balance"] = {"day": "2020-01-01", "value": "20000", "account": "cTrader 111"}
        with patch.object(w, "_internal_account", return_value="cTrader 222"), \
                patch.object(w, "_cash_reference_values", return_value=(D("20000"), D("55"))), \
                patch.object(w, "_resolve_internal_balance_delta_input", return_value=(D("100500"), D("80555"))), \
                patch.object(w, "_close_cash_not_written") as told, patch.object(w, "_update_cash_by_itself") as write:
            w._write_close_cash(D("100500"))
        self.assertIn("換了帳號", told.call_args.args[0])
        write.assert_not_called()

    def test_nor_when_a_trade_closes_then(self):
        self.lost_overnight()
        self.close_in_background("19800")
        self.assertCash("19800", "-200", "20000")

    def new_day(self, pnl):
        """Nothing of today yet; the sheet shows an earlier day's 每日盈虧."""
        self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl=pnl)
        for key in ("day_start_balance", "pnl_changed_day"):
            self.w.profiles.data["profiles"]["乙"]["ui"].pop(key, None)
        for key in ("_cash_written", "_unsettled_cash", "_cash_moved_at"):
            self.w.__dict__.pop(key, None)

    def follow(self, values, checks, card=None):
        """The update after a close of 乙: what the platform shows at each
        look, what the check of 場內 says -> what it tells the window."""
        shown, seen = list(values), []

        def reading(*_args):
            seen.append(shown.pop(0) if len(shown) > 1 else shown[0])
            return seen[-1]
        run = self.close_task(card=card or {"profile": "乙"})
        answers = list(checks)
        with patch.object(self.w, "signals") as signals, \
                patch.object(gui, "calculate_ruler_from_sheet", return_value=(None, "")), \
                patch.object(self.w, "_read_profile_balance", side_effect=reading), \
                patch("trading_helper.close_followup.read_internal_closure",
                      side_effect=lambda *_a: answers.pop(0) if len(answers) > 1 else answers[0]):
            run()
        self.w.__dict__.get("_close_bg_running", {}).pop("乙", None)
        return signals.after_close_background.emit.call_args.args[0], len(seen)

    def test_the_balance_of_before_the_close_is_not_its_result(self):
        """Not chosen yet, so the sheet still shows 20,000 while 場內 showed
        19,700 before the trade: 19,700 is 「not moved yet」 (it was written as
        the result and nobody looked again)."""
        self.lost_overnight()
        writes = list(self.reader.writes)
        for check in ({"open": True}, {"error": "?"}):
            with self.subTest(check=check):
                told, looks = self.follow(["19700"], [check])
                self.assertEqual((told["kind"], told["value"], told["balance_before_retry"]), ("same", "19700.00", "19700.00"))
                self.assertEqual(looks, self.w.SAME_BALANCE_RETRIES + 1)
                self.assertEqual(self.reader.writes, writes)
        told, looks = self.follow(["19700", "19700", "19800"], [{"confirmed_at": 1.0}])
        self.assertEqual((told["kind"], looks), ("done", 3))
        self.w._after_close_background_done(told)
        self.assertCash("19800", "-200", "20000")

    def test_closed_for_sure_but_the_balance_does_not_move(self):
        """「開啟平台」 wrote 19,700 a moment ago: the trade is in it, or the
        platform is slow (25 s once). Told as the result and looked at on:
        its +100 came later and nobody saw it."""
        w = self.w
        for pick, pnl, start in (("last", -300, "20000"), ("value", 0, "19700")):
            with self.subTest(pick=pick):
                self.new_day("55")
                self.now["乙"] = "19700"
                self.done(self.open_only(), pick=pick)
                card = {"profile": "乙", "followup_context": w._close_followup_context("乙")}
                w._close_followups = {"乙": card}
                with patch.object(gui.QTimer, "singleShot"):
                    w._after_close_background_done(self.follow(["19700"], [{"confirmed_at": 1.0}], card)[0])
                self.assertCash("19700", pnl, start)
                watch = w._close_balance_watches["乙"]
                self.assertTrue(card["balance_verified"])
                self.assertTrue(w._close_balance_watch_live("乙", watch))
                with patch.object(gui.QTimer, "singleShot"), patch.object(w, "_after_close_background") as again:
                    w._close_balance_watch_read({"profile": "乙", "watch": watch, "value": "19700"})
                    again.assert_not_called()
                    w._close_balance_watch_read({"profile": "乙", "watch": watch, "value": "19800"})
                    again.assert_called_once()
                with patch.object(gui.QTimer, "singleShot"):
                    w._after_close_background_done(self.follow(["19800"], [{"confirmed_at": 1.0}], card)[0])
                self.assertCash("19800", pnl + 100, start)
                self.assertFalse(card["balance_may_move"])          # (over)
                self.assertNotIn("乙", w._close_balance_watches)

    def test_chosen_while_the_update_after_a_close_looks_on(self):
        """The balance was left to that update; it found nothing new: the one
        「開啟平台」 read is written with the choice, not forgotten."""
        self.now["乙"] = "19700"
        payload = self.open_only()
        self.w.__dict__["_close_bg_running"] = {"乙": time.monotonic() + 60}
        self.done(payload)
        self.assertEqual(self.reader.cash["乙"]["internal_balance"], "20000.00")
        told = self.follow(["19700"], [{"open": True}])[0]
        self.assertEqual(told["kind"], "same")
        with self.now_threads():
            self.w._after_close_background_done(told)
        self.assertCash("19700", "-300", "20000")

    def test_closing_the_question_is_the_balance_read(self):
        """Over a restart and into the next day: the sheet is up to date, so
        nothing has to be remembered."""
        self.new_day("55")
        self.now["乙"] = "19700"
        self.done(self.open_only(), pick=None)
        self.assertCash("19700", "0", "19700")
        for key in ("_cash_written", "_unsettled_cash", "_cash_moved_at"):
            self.w.__dict__.pop(key, None)
        self.assertEqual(self.follow(["19700"], [{"open": True}])[0]["kind"], "same")
        with patch.object(self.w, "_trading_day_now", return_value="2099-01-01"):
            self.close_in_background("19800")
            self.assertCash("19800", "100", "19700")

    def test_closed_while_the_question_is_still_open(self):
        """場外 first, 場內 still open: nothing is taken for the result while
        he chooses, and the choice is written."""
        for pick, pnl, start in (("last", "-300", "20000"), ("value", "0", "19700")):
            with self.subTest(pick=pick):
                self.new_day("55")
                self.now["乙"] = "19700"
                kinds = []

                def meanwhile():
                    kinds.append(self.follow(["19700"], [{"open": True}])[0]["kind"])
                self.done(self.open_only(), pick=pick, during=meanwhile)
                self.assertEqual(kinds, ["same"])
                self.assertCash("19700", pnl, start)
                self.close_in_background("19800")
                self.assertCash("19800", str(int(pnl) + 100), start)

    def test_written_means_nothing_waits_any_more(self):
        """Back to the 20,000 of before by a later trade: 19,700 is a result
        again, not 「what it showed before」."""
        for pick, results in (("last", ("0", "-300")), ("value", ("300", "0"))):
            with self.subTest(pick=pick):
                self.new_day("0")
                self.now["乙"] = "19700"
                self.done(self.open_only(), pick=pick)
                self.assertNotIn("乙", self.w.__dict__["_unsettled_cash"])
                self.close_in_background("20000")
                self.assertEqual(D(self.reader.cash["乙"]["daily_pnl"]), D(results[0]))
                self.close_in_background("19700")
                self.assertEqual(D(self.reader.cash["乙"]["daily_pnl"]), D(results[1]))

    def test_the_answer_that_could_not_be_written(self):
        """Google's 503 after choosing: a later close still knows that 場內
        showed 19,700, and counts from the chosen one."""
        for pick, pnl, start in (("last", "-200", "20000"), ("value", "100", "19700")):
            with self.subTest(pick=pick):
                self.new_day("55")
                self.now["乙"] = "19700"
                with patch.object(self.reader, "write_field_values", side_effect=RuntimeError("503")):
                    self.done(self.open_only(), pick=pick)
                self.assertEqual(self.reader.cash["乙"]["internal_balance"], "20000.00")
                self.assertEqual(self.follow(["19700"], [{"open": True}])[0]["kind"], "same")
                self.close_in_background("19800")
                self.assertCash("19800", pnl, start)

    def test_the_screen_compares_with_what_it_saw_too(self):
        w = self.w
        self.lost_overnight()
        with self.on_screen("20000.00"):
            self.assertEqual(w._last_seen_balance("乙", D("20000.00"), w.store.data), D("19700.00"))
            self.assertEqual(w._last_seen_balance("乙", D("19900.00"), w.store.data), D("19900.00"))
            self.assertIsNone(w._last_seen_balance("乙", None, w.store.data))

    def test_asked_once_when_it_is_switched_to_meanwhile(self):
        """Its own check on the screen asks: not the one of 「開啟平台」 too."""
        self.now["乙"] = "19700"
        payload = self.open_only()
        with self.on_screen("20000.00"):
            self.assertEqual(self.w._day_start_offers(payload["results"]), ([], []))

    def test_nor_when_it_is_switched_to(self):
        self.lost_overnight()
        with self.on_screen("20000.00") as ask:
            self.w._maybe_record_day_start(D("19700.00"), fill_pnl=False, notify=False)
        self.assertEqual(ask.call_args.args, ("讀到", D("19700.00"), D("20000.00")))

    @contextmanager
    def on_screen(self, shown):
        w = self.w
        with patch.object(type(w.profiles), "active_name", "乙", create=True), \
                patch.object(w, "store", type("Store", (), {"data": w.profiles.data["profiles"]["乙"], "save": lambda _s: None})()), \
                patch.object(w, "_sheet_internal_balance", return_value=D(shown)), \
                patch.object(w, "_ask_overnight_day_start", return_value=None) as ask:
            yield ask

    def test_switched_to_just_after_its_close_was_written(self):
        """The window has not heard of that update yet: its -410 became 0."""
        self.now["乙"] = "19590"
        run = self.close_task()
        self.told()
        run()
        self.assertIsNone(self.w._day_start_record_of("乙"))
        with self.on_screen("19590.00") as ask, patch.object(self.w, "_record_day_start") as record:
            self.w._maybe_record_day_start(D("19590.00"), fill_pnl=False, notify=False)
        ask.assert_not_called()
        self.assertEqual(record.call_args.args, ("乙", D("20000.00")))

    def test_two_openings_before_it_is_settled(self):
        self.lost_overnight("19700")
        self.lost_overnight("19650")
        self.close_in_background("19800")
        self.assertCash("19800", "-200", "20000")

    def test_closed_before_the_question_is_asked(self):
        """乙 waits for the question, 丙 is still written: the change
        overnight belongs to today."""
        self.now["乙"] = "20300"
        payload = self.open_only()
        self.close_in_background("20450")
        self.assertCash("20450", "450", "20000")
        self.done(payload)
        self.assertCash("20450", "450", "20000")

    def test_switched_away_while_it_was_opening(self):
        """The one that was on the screen is not written and not known: its
        初始餘額 is not guessed (-2,000 overnight became +2,000)."""
        w = self.w
        w.profiles.data["profiles"]["丙"]["ui"].pop("day_start_balance", None)
        item = {"profile": "丙", "value": "8000", "read_at": time.monotonic(), "kind": "active"}
        self.assertEqual(w._day_start_offers([item]), ([], []))
        self.done({"results": [item], "unread": []})
        self.assertIsNone(w._day_start_record_of("丙"))
        self.assertEqual(self.reader.writes, [])

    def test_the_second_look_fails(self):
        """Another write was tried meanwhile and the platform cannot be read
        again: the balance read just before is used, unless a newer one is
        written already."""
        for newer in (False, True):
            with self.subTest(newer=newer):
                self.reader.cash["乙"].update(internal_balance="20000.00", daily_pnl="0")
                self.w.profiles.data["profiles"]["乙"]["ui"].pop("day_start_balance", None)
                self.w.__dict__.pop("_cash_written", None)
                run, seen = self.close_task(), []
                self.told()

                def reading(*_args):
                    seen.append(1)
                    if len(seen) > 1:
                        raise RuntimeError("平台關了")
                    self.w._cash_turns["乙"] = self.w._cash_turn("乙") + 1
                    if newer:
                        self.w._keep_cash_written(
                            "乙", self.w.profiles.data["profiles"]["乙"]["sheet"], value=D("20600.00"), pnl=D("600"),
                            closed=True, before=(D("20000"), D("0")), read_at=time.monotonic() + 1)
                    return "20500"
                with patch.object(self.w, "_read_profile_balance", side_effect=reading):
                    run()
                self.assertEqual(self.sent[0]["kind"], "error" if newer else "done", self.sent[0])
                self.assertEqual(self.reader.cash["乙"]["internal_balance"], "20000.00" if newer else "20500.00")

    def test_a_write_that_never_ends_is_not_waited_for_again(self):
        self.record("20000")
        writing = self.w._cash_writing("乙")
        writing.__enter__()
        self.addCleanup(writing.__exit__, None, None, None)
        self.now["乙"] = "20300"
        with patch.object(type(self.w), "CASH_WRITING_WAIT", 0.05), patch.object(self.w, "log") as log:
            for value in ("20300", "20400"):
                self.now["乙"] = value
                self.assertEqual(self.open_only()["results"][0]["kind"], "written")
        self.assertEqual(sum("還沒有結束" in call.args[0] for call in log.call_args_list), 1)
        self.assertEqual(self.reader.cash["乙"]["internal_balance"], "20400.00")

    def test_those_that_waited_for_it_still_take_turns(self):
        """Two waited behind a write that hangs; it ends later after all."""
        hanging = self.w._cash_writing("乙")
        hanging.__enter__()
        inside, most, pause = [], [], threading.Event()

        def one():
            with self.w._cash_writing("乙"):
                inside.append(1)
                most.append(len(inside))
                pause.wait(0.1)
                inside.pop()
        with patch.object(type(self.w), "CASH_WRITING_WAIT", 0.3), patch.object(self.w, "log"):
            threads = [threading.Thread(target=one, daemon=True) for _ in range(4)]
            for thread in threads[:3]:
                thread.start()
            pause.wait(0.35)
            hanging.__exit__(None, None, None)
            threads[3].start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(most, [1, 1, 1, 1])

    def test_closed_while_it_was_looked_at_again(self):
        """場內 was still open at the first look and closed before the second:
        the card does not say 「仍有持倉」."""
        self.record("20000")
        self.now["乙"] = "20300"
        w, run, checks, seen = self.w, self.close_task(card={"profile": "乙"}), [], []
        self.told()

        def reading(*_args):
            if not seen:                    # 「開啟平台」 finishes its write just now
                seen.append(1)
                self.reader.cash["乙"].update(internal_balance="20300.00", daily_pnl="300.00")
                w._cash_turns["乙"] = w._cash_turn("乙") + 1
                w._keep_cash_written("乙", w.profiles.data["profiles"]["乙"]["sheet"], value=D("20300.00"),
                                     pnl=D("300"), closed=False, before=(D("20000"), D("0")), read_at=time.monotonic())
            return self.now["乙"]

        def check(*_a):
            checks.append(1)
            if len(checks) == 1:
                self.now["乙"] = "20800"
                return {"open": True}
            return {"confirmed_at": 1.0}
        with patch("trading_helper.close_followup.read_internal_closure", side_effect=check), \
                patch.object(w, "_read_profile_balance", side_effect=reading):
            run()
        self.assertEqual((self.sent[-1]["kind"], self.sent[-1]["close_check"]), ("done", {"confirmed_at": 1.0}))
        self.assertCash("20800", "800", "20000")


if __name__ == "__main__":
    unittest.main()
