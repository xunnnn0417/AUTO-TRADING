"""Holes in the update LAB makes after a close that an independent review
found (2026-12-26; all of them older than that review's batch): two 方案
closing one after the other, 重新讀取 or the phone page while the balance is
being read, a rename while the update runs in the background, and the 方案 on
the screen updated in the background."""
import copy
import time
import unittest
from unittest.mock import MagicMock, patch

from trading_helper import gui

from test_after_close_update_20261226 import AfterCloseCase

OTHER = "另一個方案"


class ReloadWaitsForTheCloseTests(AfterCloseCase):
    """Slow sheet: 重新讀取 pressed while the balance after 止盈 is being
    read. The sheet was being read again just when that balance came:
    「請先讀取試算表」, nothing written - and the end of the sheet read was
    then told as 「餘額已更新 場內餘額 50,000.00」."""

    def pressed(self, how):
        with patch.object(self.w, "read_sheet") as read, patch.object(self.w, "_publish_balance_note") as note:
            how()
        return read, note

    def surfaces(self):
        return {"main": self.w.reload_sheet_button.click,
                "side": lambda: self.w.reload_sheet_pressed("side"),
                "phone": lambda: self.w.reload_sheet_pressed("phone")}

    def test_it_waits_on_every_surface(self):
        self.close_by_tp()
        self.assertTrue(self.w._close_followup_mine())
        for origin, how in self.surfaces().items():
            with self.subTest(origin=origin):
                read, note = self.pressed(how)
                read.assert_not_called()
                self.assertEqual(note.call_args.args[:2], (origin, self.w.CLOSE_FOLLOWUP_NOTE))

    def test_the_side_panel_and_the_phone_go_through_it(self):
        """(their 「更新」 with nothing typed is a 重新讀取)"""
        from trading_helper import remote_ui, side_panel
        import inspect
        self.assertIn('self.app.reload_sheet_pressed("side")', inspect.getsource(side_panel))
        self.assertIn('app.reload_sheet_pressed("phone")', inspect.getsource(remote_ui))

    def test_with_nothing_waited_for_it_reads_as_before(self):
        for origin, how in self.surfaces().items():
            with self.subTest(origin=origin):
                read, note = self.pressed(how)
                read.assert_called_once_with()
                note.assert_not_called()

    def test_the_close_of_another_profile_does_not_hold_this_one(self):
        self.close_by_tp()
        self.w._close_followup_owner = OTHER                  # (he switched: it is handed on at its next look)
        read, note = self.pressed(self.w.reload_sheet_button.click)
        read.assert_called_once_with()

    def test_over_after_a_minute_and_a_half_whatever_happens(self):
        self.close_by_tp()
        self.w._close_followup_until = time.monotonic() - 1
        read, _note = self.pressed(self.w.reload_sheet_button.click)
        read.assert_called_once_with()

    def test_the_phone_page_does_not_start_a_sync_of_its_own(self):
        self.close_by_tp()
        with patch.object(self.w, "_sheet_balance_sync") as manager:
            self.w.request_full_refresh("phone")
            manager.return_value.request.assert_not_called()
            self.w._close_followup_owner = None               # the update is over
            self.w.request_full_refresh("phone")
            manager.return_value.request.assert_called_once_with("phone")

    def test_a_write_that_did_not_happen_is_not_told_as_done(self):
        self.close_by_tp()
        seen = self.writes()
        self.w.instruction = None                             # the sheet is being read this moment
        self.balance_read("50180")
        self.assertEqual(seen, [])
        self.assertIsNone(self.w._after_close_notify_at)      # the next sheet read is not its read back
        card = self.w.after_close_card
        self.assertTrue(card["balance_recovery_pending"])
        self.assertFalse(card.get("balance"))
        self.assertEqual(self.pushes.call_args.args[0], "平倉後餘額尚未更新")

    def test_a_failed_write_is_told_by_what_the_sheet_holds_afterwards(self):
        """No permission: the next read said 「餘額已更新」 over the old balance.
        Written, only the answer was lost: the read that finds it tells so."""
        cells = {"A6": "-120.00", "C4": "多", "C6": "49,500.00", "D1": "標的", "D2": "黃金", "E4": "-5.8",
                 "E6": "-6.50", "E8": "0.40", "F6": "9.10", "G6": "-9.6", "G8": "0.30", "H6": "6.0"}
        self.w.store.data["sheet"].update(mode="service_account", data_layout="cells",
                                          spreadsheet_url="https://docs.google.com/spreadsheets/d/x/edit#gid=1")

        class Tab:
            title, id = "主要計算區", 1

            def __init__(self, reached):
                self.cells, self.reached = dict(cells), reached

            def get_all_values(self):
                rows = [[""] * 10 for _ in range(60)]
                for place, text in self.cells.items():
                    rows[int(place[1:]) - 1][ord(place[0]) - 65] = text
                return rows

            def batch_get(self, places):
                return [[[self.cells[place]]] if place in self.cells else [] for place in places]

            def batch_update(self, data, **_kw):
                if self.reached:
                    self.cells.update({row["range"]: row["values"][0][0] for row in data})
                raise RuntimeError("made-up")

        for reached, titles in ((False, []), (True, ["餘額已更新 · 交易資料待確認"])):
            tab, started = Tab(reached), []
            with self.subTest(reached=reached), \
                    patch.object(self.w.reader, "_open_gspread_worksheet", return_value=tab), \
                    patch.object(self.w, "_refresh_ruler"), patch.object(gui.QMessageBox, "warning"), \
                    patch.object(self.w, "_start", side_effect=lambda _name, task, **_kw: started.append(task)), \
                    patch.object(self.w, "_after_close_notice") as told:
                self.w._read_sheet_task()
                self.qtapp.processEvents()
                card = self.close_by_tp(ticket=f"made-up-{reached}")
                self.balance_read("50310.25")
                self.assertEqual(len(started), 1)
                with self.assertRaises(RuntimeError):
                    started[0]()
                self.qtapp.processEvents()
                told.reset_mock()
                self.w._read_sheet_task()
                self.qtapp.processEvents()
                self.assertEqual([call.args[0] for call in told.call_args_list], titles)
                self.assertEqual(bool(card.get("balance_verified")), reached)

    def test_a_write_that_started_is_still_told_by_its_read_back(self):
        self.close_by_tp()
        self.writes()
        self.balance_read("50180")
        self.assertIsNotNone(self.w._after_close_notify_at)


class TwoClosesInARowTests(AfterCloseCase):
    """A hits 止盈 (the platform does not show the new balance yet), he opens
    B, and B hits 止盈 before LAB looked at A again: B took A's place and
    A's sheet never got its result."""

    def setUp(self):
        super().setUp()
        names = patch.object(self.w.profiles, "names", return_value=[self.w.profiles.active_name, OTHER])
        names.start()
        self.addCleanup(names.stop)

    def test_the_first_one_goes_on_in_the_background(self):
        self.w._close_followup_owner = OTHER
        self.w._close_followup_until = time.monotonic() + 60
        self.w.__dict__.setdefault("_close_followups", {})[OTHER] = dict(profile=OTHER, outcome="sl")
        with patch.object(self.w, "_after_close_background") as background, \
                patch.object(self.w, "_close_followup_context", return_value=None):
            self.close_by_tp()
        background.assert_called_once_with(OTHER, "sl")
        self.assertEqual(self.w._close_followup_owner, self.w.profiles.active_name)

    def test_the_same_profile_again_is_not_handed_on(self):
        self.close_by_tp()
        with patch.object(self.w, "_after_close_background") as background:
            self.close_by_tp(ticket="made-up-2")
        background.assert_not_called()


class NothingFilledFromAStaleScreenTests(AfterCloseCase):
    """A's 止盈, to B and back: A's update finished in the background while A
    was on the screen. The screen kept the old balance and the old lots, and
    填入 typed them (the sheet had other lots); with 自動進場 an entry went
    out while that update was still running."""

    def setUp(self):
        super().setUp()
        self.name = self.w.profiles.active_name
        self.later = []
        timer = patch.object(gui.QTimer, "singleShot", side_effect=lambda *a: self.later.append(a))
        timer.start()
        self.addCleanup(timer.stop)
        self.addCleanup(self.w.__dict__.pop, "_close_bg_running", None)
        self.addCleanup(self.w.__dict__.pop, "_stale_after_background", None)

    def fill(self):
        """填入兩邊 -> (the box it was refused with, was anything started)"""
        with patch.object(gui.QMessageBox, "information") as box, patch.object(self.w, "_start") as start, \
                patch.object(self.w, "_entry_sl_ready", return_value=True), \
                patch.object(self.w, "_balance_warning_active", return_value=True), \
                patch.object(self.w, "_show_balance_warning") as further:
            self.w._launch_fill(("internal", "external"))
        return box, start, further

    def test_no_fill_while_the_update_runs_in_the_background(self):
        self.w._close_bg_running = {self.name: time.monotonic() + 60}
        box, start, further = self.fill()
        self.assertEqual(box.call_args.args[1:], ("正在讀取餘額", "請等餘額讀取與盈虧計算完成後再填入。"))
        start.assert_not_called()
        further.assert_not_called()                           # it stopped right there

    def test_another_profiles_update_does_not_hold_this_one(self):
        self.w._close_bg_running = {OTHER: time.monotonic() + 60}
        box, _start, further = self.fill()
        box.assert_not_called()
        further.assert_called_once()                          # went on to the next check

    def test_it_ends_by_itself_after_two_minutes(self):
        self.w._close_bg_running = {self.name: time.monotonic() - 1}
        self.assertFalse(self.w._close_background_pending())
        self.assertEqual(self.w.CLOSE_BACKGROUND_SECONDS, 120)

    def test_starting_it_marks_the_profile(self):
        config = copy.deepcopy(self.w.store.data)
        config["ui"]["internal_platform"] = "cTrader"
        with patch.object(self.w.profiles, "load_profile", return_value=config), \
                patch.object(gui.threading, "Thread") as thread, \
                patch("trading_helper.balance_audit.audit", return_value=(MagicMock(), None)):
            self.w._after_close_background(self.name, "tp")
        thread.return_value.start.assert_called_once()
        self.assertTrue(self.w._close_background_pending())
        left = self.w._close_bg_running[self.name] - time.monotonic()
        self.assertTrue(110 < left < 120.01, left)       # (a clock's sum is rounded)

    def done(self, **result):
        result = dict(dict(profile=self.name, kind="done", value="50180.00", pnl="180.00", state=None, warnings=""),
                      **result)
        with patch.object(self.w, "_after_close_notice") as notice, patch.object(self.w, "_mark_day"), \
                patch.object(self.w, "_record_close_card"):
            self.w._after_close_background_done(result)
        return notice

    def test_when_it_is_done_the_screen_is_read_again_before_anything_is_filled(self):
        self.w._close_bg_running = {self.name: time.monotonic() + 60}
        self.done()
        self.assertNotIn(self.name, self.w._close_bg_running)
        self.assertTrue(self.w._close_background_pending())           # the screen is still the old one
        box, start, _further = self.fill()
        self.assertEqual(box.call_args.args[1], "正在讀取餘額")
        start.assert_not_called()
        with patch.object(self.w, "read_sheet") as read:
            self.w._reload_after_background(self.name)
        read.assert_called_once_with()
        self.assertFalse(self.w._close_background_pending())

    def test_it_waits_for_what_is_running(self):
        self.w._stale_after_background = self.name
        for busy in ("_sheet_read_pending", "_parameter_write_pending", "_trade_settings_busy"):
            with self.subTest(busy=busy):
                self.later.clear()
                with patch.object(self.w, busy, True, create=True), patch.object(self.w, "read_sheet") as read:
                    self.w._reload_after_background(self.name)
                read.assert_not_called()
                self.assertEqual(self.later[-1][0], 500)              # looks again in half a second
                self.assertTrue(self.w._close_background_pending())

    def test_a_profile_that_is_not_on_the_screen_is_read_when_it_is_opened(self):
        self.w._stale_after_background = OTHER
        with patch.object(self.w, "read_sheet") as read:
            self.w._reload_after_background(OTHER)
        read.assert_not_called()
        self.assertIsNone(self.w._stale_after_background)

    def test_a_screen_with_nothing_read_has_nothing_stale(self):
        """(填入 asks for a read there anyway)"""
        self.w.instruction = None
        self.w._sheet_read_pending = False
        self.done()
        self.assertFalse(self.w._close_background_pending())
        self.assertEqual(self.later, [])

    def test_a_read_under_way_may_still_bring_the_old_numbers(self):
        self.w.instruction = None
        self.w._sheet_read_pending = True
        self.addCleanup(setattr, self.w, "_sheet_read_pending", False)
        self.done()
        self.assertTrue(self.w._close_background_pending())

    def test_an_update_that_failed_before_it_wrote_leaves_the_screen_alone(self):
        self.done(kind="error", error="made-up")
        self.assertFalse(self.w._close_background_pending())
        self.assertEqual(self.later, [])

    def test_failed_after_it_wrote_the_screen_is_old_as_well(self):
        """The sheet had the new balance, reading it back failed (503): 填入
        typed the old lots."""
        self.done(kind="error", error="made-up", sheet_touched=True)
        box, start, _further = self.fill()
        self.assertEqual(box.call_args.args[1], "正在讀取餘額")
        start.assert_not_called()
        with patch.object(self.w, "read_sheet") as read:
            self.w._reload_after_background(self.name)
        read.assert_called_once_with()

    def background(self, **reader):
        """The background update itself, up to the call that fails -> its result."""
        sent = []
        fake = MagicMock(**reader)
        with patch.object(self.w, "reader", fake), \
                patch.object(self.w, "_profile_sheet_cash", return_value=(4, 50000, 0)), \
                patch.object(self.w, "_read_profile_balance", return_value="50180"), \
                patch.object(self.w, "signals") as signals:
            signals.after_close_background.emit.side_effect = sent.append
            self.w._after_close_background_task(self.name, {"sheet": {}}, "cTrader", "")
        return sent[0], fake

    def test_the_update_says_that_it_reached_the_sheet(self):
        failed = RuntimeError("made-up")
        for where in ("write_field_values", "read_field_values"):       # (an error may also come after the write)
            with self.subTest(where=where):
                result, _fake = self.background(**{where + ".side_effect": failed})
                self.assertEqual((result["kind"], result.get("sheet_touched")), ("error", True))
        with patch.object(self.w, "_read_profile_balance", side_effect=failed):
            with patch.object(self.w, "_profile_sheet_cash", side_effect=failed), \
                    patch.object(self.w, "signals") as signals:
                self.w._after_close_background_task(self.name, {"sheet": {}}, "cTrader", "")
        result = signals.after_close_background.emit.call_args.args[0]
        self.assertEqual((result["kind"], result.get("sheet_touched")), ("error", None))

    def test_told_once_when_the_next_sl_makes_it_come_back(self):
        """(_queue_next_sl calls it a second time with the same result)"""
        result = dict(profile=self.name, kind="done", value="50180.00", pnl="180.00", state=None, warnings="")
        with patch.object(self.w, "_after_close_notice"), patch.object(self.w, "_mark_day"), \
                patch.object(self.w, "_record_close_card"):
            self.w._after_close_background_done(result)
            self.w._stale_after_background = None                     # (read again meanwhile)
            self.later.clear()
            self.w._after_close_background_done(result)
        self.assertEqual(self.later, [])
        self.assertFalse(self.w._close_background_pending())


class RenamedWhileItRanTests(AfterCloseCase):
    """The 方案 renamed while its update was running in the background:
    KeyError - the sheet was written, nothing was told."""

    OLD = "舊名字"

    def done(self, **result):
        with patch.object(self.w, "_after_close_notice") as notice, patch.object(self.w, "_mark_day"), \
                patch.object(self.w, "_record_close_card"), patch.object(gui.QTimer, "singleShot"):
            self.w._after_close_background_done(dict(dict(profile=self.OLD, kind="error", error="made-up"), **result))
        self.addCleanup(self.w.__dict__.pop, "_stale_after_background", None)
        return notice.call_args.args[1]

    def test_the_result_is_told_under_the_name_of_now(self):
        name = self.w.profiles.active_name
        self.w._profile_renamed = {self.OLD: name}
        self.assertIn(f"方案「{name}」自動更新餘額沒有完成", self.done())

    def test_the_card_knows_the_name_as_well(self):
        name = self.w.profiles.active_name
        self.close_by_tp()
        card = self.w._close_followup_card(name)
        self.assertEqual(card["profile"], name)               # (a rename gives the card its new name)
        with patch.object(self.w, "_apply_closed_internal_check"), patch.object(self.w, "_refresh_after_close_card"):
            self.assertIn(f"方案「{name}」自動更新餘額沒有完成", self.done(close_card=card))

    def test_a_rename_is_remembered_and_the_marks_move_with_it(self):
        deadline = time.monotonic() + 60
        self.w._close_bg_running = {self.OLD: deadline}
        self.w._stale_after_background = self.OLD
        self.addCleanup(self.w.__dict__.pop, "_close_bg_running", None)
        self.w._follow_profile_rename(self.OLD, "新名字")
        self.assertEqual(self.w._profile_renamed[self.OLD], "新名字")
        self.assertEqual(self.w._close_bg_running, {"新名字": deadline})
        self.assertEqual(self.w._stale_after_background, "新名字")

    def test_the_phone_notice_that_waits_for_the_balance_follows_the_rename(self):
        """(it went out on its own under the old name: two notices for one close)"""
        self.w._held_closes = {self.OLD: ("made-up-1", "場外止盈 · 已平倉", f"{self.OLD} · 05:12:48\n餘額更新中")}
        self.addCleanup(self.w.__dict__.pop, "_held_closes", None)
        old_item = self.w._held_closes[self.OLD]
        with patch.object(gui.QTimer, "singleShot") as later, patch.object(self.w, "_push_trade_message") as push:
            self.w._follow_profile_rename(self.OLD, "新名字")
            self.assertEqual(self.w._held_closes,
                             {"新名字": ("made-up-1", "場外止盈 · 已平倉", "新名字 · 05:12:48\n餘額更新中")})
            self.assertEqual(later.call_args.args[0], self.w.CLOSE_PUSH_WAIT_MS)   # still sent if nothing joins it
            self.w._send_held_close(self.OLD, old_item)                           # the old timer: nothing
            push.assert_not_called()
            # the result of that close takes it along: one notice
            self.assertTrue(self.w._join_held_close(dict(profile="新名字", close_id="made-up-1")))
            push.assert_not_called()
        self.assertEqual(self.w._held_closes, {})

    def test_the_look_at_the_balance_every_10_s_goes_on_under_the_new_name(self):
        """「餘額尚未更新」, then renamed: the look at the balance ended without a
        word, the sheet stayed at the old balance."""
        self.addCleanup(self.w.__dict__.pop, "_close_balance_watches", None)
        card = dict(profile=self.OLD, ticket="mt5-1", balance_recovery_pending=True, followup_context="made-up")
        with patch.object(gui.QTimer, "singleShot") as later, patch.object(self.w, "log"), \
                patch.object(self.w, "_close_followup_context", return_value="made-up"):
            self.w._close_followups = {self.OLD: card}
            self.w._watch_close_balance(self.OLD, card, "50000.00")
            before = self.w._close_balance_watches[self.OLD]
            later.reset_mock()
            self.w._follow_profile_rename(self.OLD, "新名字")
            now = self.w._close_balance_watches["新名字"]
            self.assertEqual(list(self.w._close_balance_watches), ["新名字"])
            self.assertIs(now["card"], card)
            self.assertEqual(now["value"], before["value"])
            self.assertTrue(self.w._close_balance_watch_live("新名字", now))
            self.assertFalse(self.w._close_balance_watch_live(self.OLD, before))          # the old one looks no more
            self.assertIn(self.w.CLOSE_BALANCE_WATCH_GAP_MS, [c.args[0] for c in later.call_args_list])
            # nothing watched: a rename starts nothing
            self.w._close_balance_watches = {}
            self.w._follow_profile_rename("新名字", "又一個名字")
            self.assertEqual(self.w._close_balance_watches, {})

    def test_deleted_while_it_ran_is_said_and_nothing_breaks(self):
        """(the program always sends what it read the 方案 with: `audit_context`)"""
        with patch("trading_helper.balance_audit.audit", return_value=(MagicMock(), None)) as audit:
            told = self.done(audit_context=["made-up"])
            self.assertIn("找不到開單的方案「舊名字」（已刪除）。沒有自動更新餘額。", told)
            audit.return_value[0].fail.assert_called_once()
            told = self.done(kind="done", value="50180.00", pnl="180.00", audit_context=["made-up"])
        self.assertIn("它的試算表已寫回場內餘額 50180.00。", told)


class NoRenameWhileTheCloseIsWorkedOnTests(AfterCloseCase):
    """Renamed while LAB prepared the next SL after a close: the job stayed
    under the old name, and every key - 兩邊平倉 too, on the phone as well -
    was grey until LAB was started again."""

    def setUp(self):
        super().setUp()
        self.name = self.w.profiles.active_name
        for key in ("_next_sl_jobs", "_close_bg_running", "_stale_after_background"):
            self.addCleanup(self.w.__dict__.pop, key, None)

    def rename(self, during=None):
        """方案 改名 -> (was the box opened, refused with, renamed?)"""
        def typed(*_a, **_k):
            if during:
                during()
            return "新名字", True
        with patch.object(gui, "themed_input_text", side_effect=typed) as box, \
                patch.object(gui.QMessageBox, "information") as said, \
                patch.object(self.w.profiles, "rename") as renamed, \
                patch.object(self.w, "_follow_profile_rename", side_effect=RuntimeError("made-up")), \
                patch.object(gui.QMessageBox, "warning"):
            self.w.rename_profile()
        return box.called, said.call_args.args[1:] if said.called else None, renamed.called

    def delete(self, during=None):
        def answer(*_a, **_k):
            if during:
                during()
            return gui.QMessageBox.Yes
        with patch.object(gui.QMessageBox, "question", side_effect=answer) as box, \
                patch.object(gui.QMessageBox, "information") as said, \
                patch.object(self.w.profiles, "delete", side_effect=RuntimeError("made-up")) as deleted, \
                patch.object(gui.QMessageBox, "warning"):
            self.w.delete_profile()
        return box.called, said.call_args.args[1:] if said.called else None, deleted.called

    def states(self):
        later = time.monotonic() + 60
        return {
            "next SL": (lambda: self.w.__dict__.update(_next_sl_jobs={self.name: {}}), "正在準備下一筆 SL"),
            "balance": (lambda: self.w.__dict__.update(_close_followup_owner=self.name, _close_followup_until=later),
                        "剛平倉，正在讀取餘額並寫回試算表"),
            "background": (lambda: self.w.__dict__.update(_close_bg_running={self.name: later}),
                           "剛平倉，正在讀取餘額並寫回試算表"),
        }

    def clear(self):
        self.w.__dict__.update(_next_sl_jobs={}, _close_followup_owner=None, _close_bg_running={})

    def test_refused_before_anything_is_asked(self):
        for what, (begin, words) in self.states().items():
            for action, title in ((self.rename, "重新命名方案"), (self.delete, "刪除方案")):
                with self.subTest(what=what, title=title):
                    self.clear()
                    begin()
                    asked, said, done = action()
                    self.assertFalse(asked or done)
                    self.assertEqual(said[0], title)
                    self.assertIn(f"方案「{self.name}」{words}。", said[1])

    def test_closed_while_the_box_was_open(self):
        for what, (begin, words) in self.states().items():
            for action in (self.rename, self.delete):
                with self.subTest(what=what, action=action.__name__):
                    self.clear()
                    asked, said, done = action(during=begin)
                    self.assertTrue(asked)
                    self.assertFalse(done)
                    self.assertIn(words, said[1])

    def test_as_before_when_nothing_of_this_one_is_running(self):
        for action in (self.rename, self.delete):
            with self.subTest(action=action.__name__):
                self.w.__dict__.update(_next_sl_jobs={OTHER: {}}, _close_followup_owner=None,
                                       _close_bg_running={OTHER: time.monotonic() + 60})
                asked, said, done = action()
                self.assertTrue(asked and done)
                self.assertIsNone(said)

    def test_a_finished_job_never_stays_on_the_list(self):
        """(kept under one name, its card meanwhile under another)"""
        job = dict(card=dict(profile="新名字", outcome="tp"), context=None, resume=MagicMock())
        self.w._next_sl_jobs = {"舊名字": job}
        self.assertTrue(self.w._next_sl_busy())
        with patch.object(self.w, "_record_close_card"):
            self.w._next_sl_done(dict(job=job, kind="cancelled"))
        self.assertFalse(self.w._next_sl_busy())
        job["resume"].assert_not_called()

    def test_a_newer_job_is_not_ended_by_the_older_one(self):
        old, new = (dict(card=dict(profile=self.name), context=None, resume=MagicMock()) for _ in range(2))
        self.w._next_sl_jobs = {self.name: new}
        self.w._next_sl_done(dict(job=old, kind="cancelled"))
        self.assertIs(self.w._next_sl_jobs[self.name], new)


if __name__ == "__main__":
    unittest.main()
