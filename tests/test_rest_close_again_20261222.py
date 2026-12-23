"""休市平倉 not closed the first time is tried again every minute (使用者 2026-12-22)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import tests.test_close_together_20261222 as together
from trading_helper import gui
from trading_helper.close_inventory import CloseInventory
from trading_helper.rest_close_retry import RestCloseRetry

TAIPEI = timezone(timedelta(hours=8))
REST = datetime(2026, 11, 25, 6, 0, tzinfo=TAIPEI)      # Wed, winter rest
DUE = REST - timedelta(minutes=10)
S = timedelta(seconds=1)
M = timedelta(minutes=1)


class RetryRowsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "again.json"

    def test_every_minute_and_never_in_the_last_two(self):
        retry = RestCloseRetry()
        retry.begin("A", REST, DUE, "k")
        self.assertEqual(retry.due(DUE + 59 * S), [])
        self.assertEqual(retry.due(DUE + 60 * S), ["A"])
        self.assertEqual(retry.due(REST - 2 * M), ["A"])
        self.assertEqual(retry.due(REST - 2 * M + S), [])
        self.assertEqual(retry.over(REST - 2 * M), [])
        self.assertEqual(retry.over(REST - 2 * M + S), ["A"])
        self.assertTrue(retry.time_left("A", REST - 3 * M))
        self.assertFalse(retry.time_left("A", REST - 3 * M + S))

    def test_goes_on_after_lab_was_opened_again(self):
        RestCloseRetry(self.path).begin("A", REST, DUE, "k")
        again = RestCloseRetry(self.path, now=DUE + 3 * M)
        self.assertEqual(list(again.rows), ["A"])
        self.assertEqual(again.due(DUE + 4 * M), ["A"])
        self.assertEqual(RestCloseRetry(self.path, now=REST + S).rows, {})     # that rest is over

    def test_cancelled_is_remembered_until_that_rest(self):
        retry = RestCloseRetry(self.path)
        retry.begin("A", REST, DUE, "k")
        retry.drop(["A"], cancelled=True)
        again = RestCloseRetry(self.path, now=DUE + 20 * S)
        self.assertEqual((again.rows, list(again.cancelled)), ({}, ["k"]))
        self.assertEqual(RestCloseRetry(self.path, now=REST + S).cancelled, {})

    def test_all_that_are_left_go_together(self):
        """方案 that share an account are only held back by each other when
        they are in the same run."""
        retry = RestCloseRetry()
        retry.begin("A", REST, DUE)
        retry.begin("B", REST, DUE + 20 * S)
        self.assertEqual(retry.due(DUE + 59 * S), [])
        self.assertEqual(retry.due(DUE + 60 * S), ["A", "B"])
        # They end together, whoever is dropped first.
        self.assertEqual(retry.over(REST - 2 * M + S), ["A", "B"])
        retry.drop(["A"])
        self.assertEqual(retry.until("B"), REST - 2 * M)

    def test_a_damaged_file_is_ignored(self):
        for text in ("", "[]", "{\"rows\": {\"A\": 1}}", "{\"rows\": {\"A\": {\"start\": \"x\"}}}"):
            self.path.write_text(text, encoding="utf-8")
            retry = RestCloseRetry(self.path)
            self.assertEqual((retry.rows, retry.cancelled), ({}, {}))
            retry.begin("A", REST, DUE)
            self.assertIn("A", json.loads(self.path.read_text(encoding="utf-8"))["rows"])


class AgainTests(unittest.TestCase):
    setUpClass = classmethod(together.ScreenTests.setUpClass.__func__)

    def setUp(self):
        together.ScreenTests.setUp(self)
        w = self.w
        item = patch.object(CloseInventory, "tick")         # never reads a platform
        item.start()
        self.addCleanup(item.stop)
        self.name = w.profiles.active_name
        w._close_inventory = CloseInventory(w)              # never started: no reading
        w._rest_close_done.clear()
        w._rest_close_retry = RestCloseRetry()
        w.store.data["ui"].update(rest_close_enabled=True, rest_close_minutes=10)
        self.hold()
        for item in (patch.object(w, "_push_trade_message"), patch.object(w, "_flash_with_phone"),
                     patch.object(w, "_balance_after_close_both"), patch.object(w, "_register_manual_closes"),
                     patch.object(w, "can_update", return_value=True),
                     patch.object(w, "_close_both_sides_plan", side_effect=lambda **_: (self.plan, self.issues))):
            item.start()
            self.addCleanup(item.stop)
        self.plan = [("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {"position_order_row": 1})]
        self.issues = []        # what 兩邊平倉 lists; only MT5's keeps it from closing
        self.push, self.flash = w._push_trade_message, w._flash_with_phone

    def tearDown(self):
        for box in list(self.w.__dict__.get("_after_close_notices", [])):
            box.done(0)
        self.w.store.data["ui"]["rest_close_enabled"] = False
        del self.w._close_inventory
        together.ScreenTests.tearDown(self)

    def remember(self, **result):
        self.w._close_inventory.cache.remember(
            self.name, self.w._profile_config(self.name), self.w._trading_day_now(), result)

    def hold(self):
        self.remember(rows=[dict(name=self.name, sides=[])], unknown=[])

    def check(self, at):
        """One look at that time -> the countdown it starts, if any."""
        with patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(at)
        self.assertLessEqual(countdown.call_count, 1)
        return countdown.call_args.kwargs if countdown.called else None

    def result(self, at, internal, external):
        """The run at ``at`` ended with these two lines."""
        self.w._close_both_rest = True
        outcome = self.w._rest_close_outcome
        with patch.object(self.w, "_rest_close_outcome", side_effect=lambda text: outcome(text, at)):
            self.w._show_close_both_result(f"{self.name}｜場內 cTrader：{internal}\n{self.name}｜場外 MT5：{external}")

    NEITHER = ("沒有平倉，因為場外平不掉（要平就兩邊一起平）。",
               "沒有完成——交易平台要點的位置被「LINE」擋住，等了 15 秒還在；已停止，這一下沒有點。")

    def start(self):
        self.assertEqual(self.check(DUE + 5 * S), dict(schemes=[self.name]))

    def rows(self):
        return list(self.w._rest_close_retry.rows)

    def test_not_closed_is_tried_again_after_a_minute(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        title, body = self.push.call_args.args
        self.assertEqual(title, "休市前平倉：兩邊都沒有平倉")
        self.assertIn("一分鐘後自動再試，試到 05:58", body)
        self.assertEqual(self.push.call_args.kwargs, dict(ttl=3600))
        self.assertIsNone(self.check(DUE + 95 * S))
        self.assertEqual(self.check(DUE + 101 * S), dict(schemes=[self.name], again=True))

    def test_closed_or_nothing_held_ends_it(self):
        for lines in (("已平倉", "已平倉"), ("無持倉，已略過。", "已平倉"), ("無持倉，已略過。", "無持倉，已略過。")):
            self.w._rest_close_done.clear()
            self.start()
            self.result(DUE + 40 * S, *lines)
            self.assertEqual(self.rows(), [])
            self.w._send_close_push()                       # (else with the balance, one notice)
            self.assertNotIn("再試", self.push.call_args.args[1])
            self.assertIsNone(self.check(DUE + 3 * M))

    def test_one_side_still_open_is_tried_again(self):
        self.start()
        self.result(DUE + 40 * S, "已平倉", "MT5：已按平倉，但還讀到 1 筆持倉，請到 MT5 核對。")
        self.assertEqual(self.rows(), [self.name])
        self.assertIn("一分鐘後自動再試", self.push.call_args.args[1])

    def test_the_same_result_again_is_not_pushed_again(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        first = self.w._close_result_batch["box"]
        self.push.reset_mock()
        self.result(DUE + 2 * M, *self.NEITHER)
        self.push.assert_not_called()
        self.assertIn("還是一樣", self.flash.call_args.args[0])
        self.assertIs(self.w._close_result_batch["box"], first)
        # Other words: said, and the old box makes room for it.
        self.result(DUE + 3 * M, "已平倉", "已平倉")
        self.w._send_close_push()
        self.push.assert_called_once()
        self.assertEqual(len(self.w._after_close_notices), 1)
        self.assertIsNot(self.w._close_result_batch["box"], first)

    def test_no_new_try_in_the_last_two_minutes(self):
        self.start()
        self.result(REST - 2 * M - 30 * S, *self.NEITHER)
        self.assertIn("快休市了，不會再試；請現在到平台自己平倉", self.push.call_args.args[1])
        self.assertEqual(self.rows(), [])
        self.assertIsNone(self.check(REST - 90 * S))

    def test_still_held_when_the_time_is_up_is_said_once(self):
        self.start()                                        # an error: no result at all came
        self.assertIsNone(self.check(REST - 2 * M + 5 * S))
        self.push.assert_called_once()
        self.assertEqual(self.push.call_args.args[0], "快休市了，還沒確認平掉")
        self.assertIsNone(self.check(REST - 100 * S))
        self.push.assert_called_once()

    def test_closed_by_hand_in_between_needs_no_countdown(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        self.remember(rows=[], unknown=[])
        self.assertIsNone(self.check(DUE + 2 * M))
        self.assertEqual(self.rows(), [self.name])          # a list may be empty for a moment
        self.assertIsNone(self.check(DUE + 3 * M))
        self.assertEqual(self.rows(), [])
        self.assertIn("已經沒有持倉，不用再試了", self.flash.call_args.args[0])

    def test_empty_for_a_moment_does_not_end_it(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        self.remember(rows=[], unknown=[])
        self.assertIsNone(self.check(DUE + 2 * M))
        self.hold()
        self.assertEqual(self.check(DUE + 3 * M), dict(schemes=[self.name], again=True))

    def test_switched_off_or_moved_later_ends_the_tries(self):
        for change in (dict(rest_close_enabled=False), dict(rest_close_minutes=5)):
            self.w.store.data["ui"].update(rest_close_enabled=True, rest_close_minutes=10)
            self.w._rest_close_done.clear()
            self.hold()
            self.start()
            self.w.store.data["ui"].update(change)
            self.hold()
            self.assertIsNone(self.check(DUE + 2 * M))
            self.assertEqual(self.rows(), [])
        self.assertEqual(self.check(REST - 5 * M + 5 * S), dict(schemes=[self.name]))      # the new time

    def test_busy_waits_and_goes_on_by_itself(self):
        self.start()
        self.w.can_update.return_value = False
        now = datetime.now(timezone.utc)
        self.w._rest_close_retry.rows[self.name].update(start=now + 8 * M, next=now)
        with patch.object(gui.QMessageBox, "warning") as warning, patch.object(self.w, "_start") as run:
            self.w.run_rest_close([self.name])
        warning.assert_not_called()
        run.assert_not_called()
        self.assertIn("一分鐘後自動再試", self.flash.call_args.args[0])
        with patch.object(gui, "rest_starts_for", return_value=[now + 8 * M]):
            self.assertIsNone(self.check(now + 2 * M))
        self.assertEqual(self.rows(), [self.name])

    def test_not_calibrated_is_not_repeated_every_minute(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        ready, self.plan = self.plan, [self.plan[0], ("external", "場外", "MT5", {})]
        self.push.reset_mock()
        self.assertIsNone(self.check(DUE + 2 * M))
        self.push.assert_not_called()
        self.plan = ready
        self.assertIsNotNone(self.check(DUE + 3 * M + 5 * S))      # calibrated meanwhile

    def test_platform_opened_meanwhile_is_closed(self):
        shut = dict(rows=[], unknown=[self.name], unread_sides={self.name: ["場內"]}, not_open={self.name: ["場內"]})
        self.remember(**shut)
        real = datetime.now(timezone.utc)
        self.assertIsNone(self.check(DUE + 5 * S))
        self.assertIn("平台沒開", self.flash.call_args.args[0])
        row = self.w._rest_close_retry.rows[self.name]
        self.assertFalse(row["held"])
        self.assertGreater(row["next"], real)
        row["next"] = DUE + M
        self.flash.reset_mock()
        self.assertIsNone(self.check(DUE + 65 * S))
        self.flash.assert_not_called()                      # looked again, quietly
        self.hold()
        self.assertEqual(self.check(DUE + 130 * S), dict(schemes=[self.name], again=True))

    def test_ctrader_closes_without_its_calibration_so_it_is_tried(self):
        self.issues = ["場內：cTrader 還沒校準「全部平倉按鈕」。"]
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        self.assertIsNotNone(self.check(DUE + 101 * S))

    def test_one_not_calibrated_still_goes_along_with_the_others(self):
        """It may share an account with them: alone, they would close that
        account and leave its other side open (the closing rule needs both)."""
        config = self.w.store.data
        bad = [self.plan[0], ("external", "場外", "MT5", {})]
        plans = {id(config): self.plan}
        other = dict(config)
        plans[id(other)] = bad
        self.w._close_both_sides_plan.side_effect = lambda config=None, **_: (plans[id(config)], [])
        with patch.object(self.w, "_rest_close_schemes", return_value=[(self.name, config), ("B", other)]), \
                patch.object(self.w, "_rest_close_states", side_effect=lambda names: dict.fromkeys(names, "held")):
            self.assertEqual(self.check(DUE + 5 * S), dict(schemes=[self.name, "B"]))
            self.assertEqual(self.check(DUE + 2 * M), dict(schemes=[self.name, "B"], again=True))
            self.w._rest_close_retry.drop([self.name])
            self.assertIsNone(self.check(DUE + 4 * M))      # only the one nobody can close: quiet

    def not_open(self, side="場外"):
        self.remember(rows=[], unknown=[self.name], unread_sides={self.name: [side]}, not_open={self.name: [side]})

    def test_platform_that_went_away_meanwhile_is_said_at_the_end(self):
        self.start()
        self.result(DUE + 40 * S, "已平倉", "MT5：已按平倉，但讀不到持倉清單，請到 MT5 核對。")
        self.not_open()
        self.push.reset_mock()
        self.assertIsNone(self.check(DUE + 2 * M))
        self.push.assert_not_called()
        self.assertIsNone(self.check(REST - 110 * S))
        self.push.assert_called_once()
        self.assertEqual(self.push.call_args.args[0], "快休市了，還沒確認平掉")

    def test_opened_later_and_never_closed_is_said_at_the_end(self):
        self.not_open()
        self.assertIsNone(self.check(DUE + 5 * S))
        self.w._rest_close_retry.rows[self.name]["next"] = DUE + M
        self.hold()
        self.assertIsNotNone(self.check(DUE + 65 * S))      # then no result comes (busy, an error)
        self.w._close_inventory.cache.records.clear()
        self.assertIsNone(self.check(REST - 110 * S))
        self.push.assert_called_once()

    def test_not_open_and_not_read_since_starts_nothing(self):
        self.not_open()
        self.assertIsNone(self.check(DUE + 5 * S))
        self.w._rest_close_retry.rows[self.name]["next"] = DUE + M
        self.w._close_inventory.cache.records.clear()
        with patch.object(self.w._close_inventory, "tick") as tick:
            self.assertIsNone(self.check(DUE + 65 * S))
            tick.assert_called_once_with(force=True)        # read now, looked at again in 15 s
        self.hold()
        self.assertIsNotNone(self.check(DUE + 80 * S))

    def test_opened_but_unreadable_is_tried_and_said(self):
        self.not_open()
        self.assertIsNone(self.check(DUE + 5 * S))
        self.w._rest_close_retry.rows[self.name]["next"] = DUE + M
        self.remember(rows=[], unknown=[self.name], unread_sides={self.name: ["場外"]}, not_open={})
        self.assertIsNotNone(self.check(DUE + 65 * S))
        self.assertIsNone(self.check(REST - 110 * S))
        self.push.assert_called_once()

    def test_at_the_end_not_read_lately_is_read_first(self):
        self.not_open()
        self.assertIsNone(self.check(DUE + 5 * S))
        records = self.w._close_inventory.cache.records
        for last, said in ((self.hold, 1), (self.not_open, 0), (lambda: None, 1)):
            self.push.reset_mock()
            self.w._rest_close_retry.begin(self.name, REST, DUE)
            self.w._rest_close_retry.postpone(self.name, DUE, held=False)
            records.clear()
            with patch.object(self.w._close_inventory, "tick") as tick:
                self.assertIsNone(self.check(REST - 110 * S))
                tick.assert_called_once_with(force=True)
                self.push.assert_not_called()
                last()                                      # what that read says (or nothing at all)
                self.assertIsNone(self.check(REST - 40 * S))
            self.assertEqual(self.push.call_count, said)
            self.assertEqual(self.rows(), [])

    def test_a_later_closing_time_in_the_sheet_ends_the_tries(self):
        self.start()
        self.result(DUE + 40 * S, *self.NEITHER)
        with patch.object(gui, "rest_starts_for", return_value=[REST + 75 * M]):
            self.assertIsNone(self.check(DUE + 2 * M))
            self.assertEqual(self.rows(), [])
        self.w._rest_close_done.clear()
        self.start()
        with patch.object(gui, "rest_starts_for", return_value=[REST - 3 * M]):      # earlier: until then
            self.assertIsNone(self.check(REST - 4 * M))
        self.assertEqual(self.rows(), [])

    def test_never_opened_platform_says_nothing_at_the_end(self):
        self.remember(rows=[], unknown=[self.name], unread_sides={self.name: ["場內"]}, not_open={self.name: ["場內"]})
        self.assertIsNone(self.check(DUE + 5 * S))
        self.assertIsNone(self.check(REST - 100 * S))
        self.push.assert_not_called()

    def countdown(self, press, **kwargs):
        """The real countdown box; ``press``: its button is pressed."""
        seen = []

        def shown(box):
            seen.append((box._primary_text.text() if hasattr(box, "_primary_text") else box.text(),
                         [b.text() for b in box._buttons]))
            box._clicked_button = box._buttons[0] if press else None
            return 0
        with patch.object(gui.QMessageBox, "exec", shown), patch.object(self.w, "run_rest_close") as run:
            self.w._start_rest_close_countdown(seconds=0 if not press else 10, schemes=[self.name], **kwargs)
        return seen[0], run

    def test_cancelling_a_retry_ends_them_and_is_remembered(self):
        self.start()
        (text, buttons), run = self.countdown(True, again=True)
        self.assertIn("休市平倉再試一次", text)
        self.assertEqual(buttons, ["不要再試（10）"])
        run.assert_not_called()
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.w._rest_close_retry.cancelled), 1)
        self.assertIsNone(self.check(DUE + 2 * M))

    def test_cancelling_the_first_run_has_no_retry(self):
        self.start()
        (text, buttons), run = self.countdown(True)
        self.assertEqual((text, buttons), ("休市平倉 10 秒後執行", ["取消這次（10）"]))
        run.assert_not_called()
        self.assertIsNone(self.check(DUE + 2 * M))

    def test_stopped_by_the_user_before_anything_was_pressed(self):
        """With the words the run itself reports (no platform in them)."""
        self.start()
        said, plan = [], [("internal", f"{self.name}｜場內", "cTrader", {}, None),
                          ("external", f"{self.name}｜場外", "MT5", {}, None)]
        with patch.object(self.w, "_close_one_side", side_effect=gui.EmergencyStopped("停止")), \
                patch.object(self.w, "signals") as signals, self.assertRaises(gui.EmergencyStopped):
            signals.close_both_result.emit = said.append
            self.w._run_close_both(plan, rest=True)
        outcome = self.w._rest_close_outcome
        with patch.object(self.w, "_rest_close_outcome", side_effect=lambda text: outcome(text, DUE + 30 * S)):
            self.w._show_close_both_result(said[0])
        self.assertEqual(self.rows(), [])
        self.assertIn("這次休市不會再自動平倉", self.push.call_args.args[1])

    def test_a_stop_after_a_press_does_not_end_it(self):
        self.start()
        self.result(DUE + 30 * S, "已平倉", "已緊急停止，沒有繼續。")
        self.assertEqual(self.rows(), [self.name])

    def test_one_side_open_is_pushed_once_per_rest(self):
        self.start()
        self.w._close_both_rest = True
        for _ in range(3):
            self.w._show_close_half("X｜場外 MT5 還沒平，正在再試。")
        self.push.assert_called_once()
        self.w._rest_close_done.clear()                     # the next day
        self.start()
        self.w._close_both_rest = True
        self.w._show_close_half("X｜場外 MT5 還沒平，正在再試。")
        self.assertEqual(self.push.call_count, 2)

    def test_a_manual_close_has_no_retry_words(self):
        self.w._close_both_rest = False
        self.w._show_close_both_result(f"{self.name}｜場內 cTrader：{self.NEITHER[0]}\n{self.name}｜場外 MT5：{self.NEITHER[1]}")
        self.assertNotIn("再試", self.push.call_args.args[1])

    # ---- ten minutes before ----
    def looks(self, count=3, start=DUE - 9 * M):
        for i in range(count):
            self.assertIsNone(self.check(start + i * 15 * S))

    def test_what_is_in_the_way_is_said_before_the_time(self):
        self.plan[1] = ("external", "場外", "MT5", {})
        self.looks(2)
        self.push.assert_not_called()                       # one bad look is nothing
        self.looks(6)
        self.push.assert_called_once()
        title, body = self.push.call_args.args
        self.assertEqual(title, "休市平倉可能會平不掉")
        self.assertIn("05:50 要休市平倉", body)
        self.assertIn("還沒校準", body)

    def test_a_platform_closed_later_is_noticed_too(self):
        self.looks(3)
        self.push.assert_not_called()
        self.remember(rows=[dict(name=self.name, sides=[])], unknown=[self.name],
                      unread_sides={self.name: ["場外"]}, not_open={self.name: ["場外"]})
        self.looks(3, DUE - 5 * M)
        self.push.assert_called_once()
        self.assertIn("場外：平台沒有開", self.push.call_args.args[1])

    def test_locked_screen_is_said_only_with_a_position(self):
        with patch.object(self.w.windows, "_interactive_desktop", return_value=False):
            self.remember(rows=[], unknown=[])
            self.looks(4)
            self.push.assert_not_called()
            self.hold()
            self.looks(4)
        self.push.assert_called_once()
        self.assertIn("鎖定畫面", self.push.call_args.args[1])

    def test_nothing_is_said_when_all_is_well_or_not_read(self):
        self.looks(4)
        self.issues = ["場內：cTrader 還沒校準「全部平倉按鈕」。"]       # closes without it
        self.looks(4)
        self.w._close_inventory.cache.records.clear()
        self.plan[1] = ("external", "場外", "MT5", {})
        self.looks(4)
        self.push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
