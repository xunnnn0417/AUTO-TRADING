"""場內 and 場外 on their way (2027-01-01): the two lines at the top of the screen,
the sounds, the small ball, the picture while LAB starts.

All of it only shows what the entry and the close report anyway. What matters
most: an entry or a close never waits for it and never fails because of it.
"""
import os
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from tests import test_close_together_20261222 as together
from tests import test_compact_followup_controls as ui
from trading_helper import fill_progress as steps
from trading_helper import gui, motion, position_status, sounds, start_picture
from trading_helper.pair_hint import OperationHint

app = QApplication.instance() or QApplication([])
BOTH = ("internal", "external")
IN_WORDS, OUT_WORDS = "MT5：已平倉，並確認無剩餘持倉。", "cTrader：已平倉，並確認無剩餘持倉。"


def pump(until, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(.003)
    return bool(until())


def fresh(case):
    """No operation before this one, and none after the test."""
    def clear():
        steps._PAIR[0] = None
    clear()
    case.addCleanup(clear)


class StepTests(unittest.TestCase):
    def setUp(self):
        fresh(self)

    def told(self, *names):
        for name in names:
            steps.notify(name)
        return steps.pair()

    def test_an_entry_from_the_first_form_to_the_last_sync(self):
        steps.begin("enter", BOTH, sync=True)
        seen = []
        for name in (None, "form_internal", "form_external", "committed", "entered_internal", "entered_external", "synced"):
            pair = self.told(*([name] if name else []))
            seen.append((pair["line"]["internal"], pair["line"]["external"], pair["lock"], pair["say"] + pair["stop"]))
        self.assertEqual(seen, [
            (.3, 0, False, "正在填場內｜按 ESC 或右鍵停止"), (.4, .3, False, "正在填場外｜按 ESC 或右鍵停止"),
            (.4, .4, False, "填好了，進場前再核對一次｜按 ESC 或右鍵停止"), (.4, .4, False, "正在進場｜完成前不能停止"),
            (1, .4, False, "場內進了，正在核對場外｜完成前不能停止"), (1, 1, False, "兩邊都進了，正在同步場外 SL／TP"),
            (1, 1, True, "兩邊都好了")])
        steps.finish()
        self.assertTrue(steps.pair()["good"])

    def test_one_side_only_is_told_as_it_is(self):
        for came, late, words in (("internal", "external", "場內進了，場外沒有確認到"),
                                  ("external", "internal", "場外進了，場內沒有確認到")):
            steps.begin("enter", BOTH, sync=True)
            self.told("form_internal", "form_external", "committed", "entered_" + came)
            steps.finish()
            pair = steps.pair()
            self.assertEqual((pair["late"], pair["say"], pair["good"], pair["lock"]), (late, words, False, False))

    def test_stopped_or_failed_with_nothing_in_leaves_no_picture(self):
        for done in ((), ("form_internal",), ("form_internal", "form_external"), ("form_internal", "form_external", "committed")):
            steps.begin("enter", BOTH)
            self.told(*done)
            steps.finish()
            self.assertIsNone(steps.pair(), done)

    def test_in_but_not_synced_is_not_called_done(self):
        steps.begin("enter", BOTH, sync=True)
        self.told("entered_internal", "entered_external")
        steps.finish()
        pair = steps.pair()
        self.assertEqual((pair["lock"], pair["say"]), (False, "兩邊都進了，場外 SL／TP 還沒同步好"))

    def test_filled_only_and_one_side_plans(self):
        steps.begin("enter", BOTH, entry=False, sync=True)
        self.assertEqual(self.told("form_internal", "form_external")["say"], "兩邊都填好了")
        steps.begin("enter", ("external",))
        pair = self.told("form_external", "committed", "entered_external")
        self.assertEqual((pair["roles"], pair["say"], pair["late"]), (["external"], "場外進了", ""))

    def test_the_end_goes_away_by_itself(self):
        for done, stays in ((("entered_internal", "entered_external"), steps.ENDED_SECONDS),
                            (("entered_internal",), steps.LATE_SECONDS)):
            steps.begin("enter", BOTH)
            self.told(*done)
            steps.finish()
            at = steps._PAIR[0]["at"]
            with patch.object(steps.time, "monotonic", lambda: at + stays - .05):
                self.assertIsNotNone(steps.pair())
            with patch.object(steps.time, "monotonic", lambda: at + stays + .05):
                self.assertIsNone(steps.pair())

    def test_cannot_be_stopped_is_said_only_once_an_order_went_out(self):
        steps.begin("enter", BOTH, sync=True, done=("entered_internal",))       # 補進: that side was there before
        self.assertIn(steps.STOPPABLE, steps.pair()["stop"])
        self.assertEqual(self.told("committed")["stop"], steps.NOT_STOPPABLE)
        steps.begin("close", BOTH)
        self.assertEqual(self.told("empty_internal")["stop"], steps.STOPPABLE)  # looked, nothing pressed
        self.assertEqual(self.told("committed")["stop"], steps.NOT_STOPPABLE)

    def test_any_order_of_steps_has_a_picture(self):
        import itertools
        names = ("committed", "form_internal", "entered_internal", "late_internal", "late_external",
                 "closed_external", "empty_internal", "synced")
        for kind in ("enter", "close"):
            for roles in (BOTH, ("internal",), ("external",)):
                for count in range(len(names) + 1):
                    for done in itertools.combinations(names, count):
                        for over in (False, True):
                            steps.begin(kind, roles, done=done)
                            if over:
                                steps.finish()
                            steps.pair()

    def test_the_end_of_the_one_before_is_put_away(self):
        steps.begin("enter", BOTH)
        steps.put_away()                                    # still going on: stays
        self.assertIsNotNone(steps.pair())
        self.told("entered_internal", "entered_external")
        steps.finish()
        self.assertIsNotNone(steps.pair())
        steps.put_away()
        self.assertIsNone(steps.pair())

    def test_a_listener_that_fails_is_nobody_elses_trouble(self):
        bad, good = Mock(side_effect=RuntimeError("gone")), Mock()
        for one in (bad, good):
            steps.add_listener(one)
            self.addCleanup(steps.remove_listener, one)
        steps.begin("enter", BOTH)
        steps.notify("entered_internal")
        self.assertEqual([call.args[0] for call in good.call_args_list], ["began", "entered_internal"])


class CloseTests(unittest.TestCase):
    """「兩邊平倉」 itself: the results are written into ClosedSides now."""

    def setUp(self):
        fresh(self)

    def test_it_is_the_same_as_a_plain_dict(self):
        labels = ["場內", "場外"]
        mine, plain = steps.ClosedSides(labels), {}
        for one in (mine, plain):
            one["場外"] = OUT_WORDS
            one["場內"] = "cTrader：無持倉，略過。"
            one["場外"] = "MT5：平倉未確認。"
            del one["場內"]
        self.assertEqual(mine, plain)
        self.assertEqual((list(mine.items()), len(mine), "場內" in mine), (list(plain.items()), 1, False))

    def test_the_lines_come_apart_as_the_sides_are_closed(self):
        world = together.World(self, internal=1, external=1)
        seen = []
        steps.begin("close", BOTH)

        def heard(step):
            pair = steps.pair()
            seen.append((step, pair["ok"]["internal"], pair["ok"]["external"], pair["say"]))
        steps.add_listener(heard)
        self.addCleanup(steps.remove_listener, heard)
        results = world.run(together.IN, together.OUT)
        self.assertEqual(world.open, {"internal": 0, "external": 0})
        self.assertEqual(len(results), 2)
        closed = [line for line in seen if line[0].startswith("closed_")]
        self.assertEqual(len(closed), 2)
        self.assertEqual(sum(closed[0][1:3]), 1)            # the other one is still open
        self.assertIn("平掉了，正在平", closed[0][3])
        self.assertEqual(closed[1][3], "兩邊都平倉了")

    def test_the_presses_are_the_same_with_and_without_it(self):
        def presses(kind):
            with patch.object(steps, "ClosedSides", kind):
                worlds = []
                for trouble in ({}, {("refused", "external"): 1}, {("refused", "internal"): 1}, {("button", "internal"): 1},
                                {("read", "external"): 1}, {("question", "internal"): 1}):
                    world = together.World(self, internal=1, external=1)
                    world.trouble.update(trouble)
                    results = world.run(together.IN, together.OUT)
                    worlds.append((world.pressed, world.closed, world.open, results, world.half, world.said))
                return worlds
        self.assertEqual(presses(steps.ClosedSides), presses(lambda labels: {}))

    def test_a_side_that_was_read_empty_by_mistake_is_taken_back(self):
        steps.begin("close", BOTH)
        done = steps.ClosedSides(["場內", "場外"])
        done["場內"] = IN_WORDS
        self.assertFalse(steps.pair()["ok"]["internal"])
        del done["場內"]
        self.assertTrue(steps.pair()["ok"]["internal"])

    def test_nothing_open_is_not_called_closed(self):
        steps.begin("close", BOTH)
        done = steps.ClosedSides(["場內", "場外"])
        for label in ("場內", "場外"):
            done[label] = "MT5：無持倉，略過。"
        steps.finish()
        self.assertIsNone(steps.pair())

    def test_several_方案_a_side_is_closed_when_it_is_in_all_of_them(self):
        steps.begin("close", BOTH)
        done = steps.ClosedSides(["甲｜場內", "甲｜場外", "乙｜場內", "乙｜場外"])
        done["甲｜場內"] = IN_WORDS
        self.assertTrue(steps.pair()["ok"]["internal"])
        done["乙｜場內"] = IN_WORDS
        self.assertFalse(steps.pair()["ok"]["internal"])


class StripTests(unittest.TestCase):
    def setUp(self):
        fresh(self)
        patcher = patch.object(motion, "system_allows", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        motion.allow(True)
        self.strip = OperationHint("操作進行中｜按 ESC 或右鍵停止")
        self.addCleanup(self.strip.deleteLater)
        self.strip.adjustSize()

    def at_rest(self):
        return pump(lambda: not self.strip._clock.isActive())

    def test_no_click_ever_stops_at_it(self):
        flags = self.strip.windowFlags()
        for flag in (Qt.WindowTransparentForInput, Qt.WindowDoesNotAcceptFocus, Qt.WindowStaysOnTopHint):
            self.assertTrue(flags & flag)

    def test_without_two_sides_it_is_the_plain_line_of_words(self):
        self.assertEqual(self.strip.height(), 32)
        before = self.strip.grab().toImage()
        steps.begin("enter", BOTH)
        self.strip.show_pair(steps.pair())
        self.strip.adjustSize()
        self.assertEqual(self.strip.height(), 46)
        self.strip.show_pair(None)
        self.assertEqual(self.strip.grab().toImage(), before)
        self.assertFalse(self.strip._clock.isActive())

    def test_it_stops_moving_and_ends_where_the_steps_are(self):
        self.strip.show()
        steps.begin("enter", BOTH)
        for name in ("form_internal", "form_external", "entered_internal", "entered_external"):
            steps.notify(name)
            self.strip.show_pair(steps.pair())
        self.assertTrue(self.strip._clock.isActive())
        self.assertTrue(self.at_rest())
        self.assertEqual([self.strip._lines[role].now() for role in BOTH], [1.0, 1.0])

    def test_動畫_off_everything_is_at_its_place_at_once(self):
        motion.allow(False)
        self.addCleanup(motion.allow, True)
        self.strip.show()
        steps.begin("close", BOTH)
        steps.notify("closed_external")
        steps.notify("late_internal")
        self.strip.show_pair(steps.pair())
        self.assertFalse(self.strip._moves())
        self.assertEqual([self.strip._lines[role].now() for role in BOTH], [steps.OPENED, 0.0])

    def test_hidden_it_costs_nothing(self):
        self.strip.show()
        steps.begin("enter", BOTH)
        self.strip.show_pair(steps.pair())
        self.strip.hide()
        self.assertFalse(self.strip._clock.isActive())

    def test_it_does_not_get_narrower_on_the_way(self):
        steps.begin("enter", BOTH)
        self.strip.show_pair(steps.pair())
        self.strip.setText("字" * 40)
        wide = self.strip.sizeHint().width()
        self.assertGreater(wide, 400)
        self.strip.setText("短")
        self.assertEqual(self.strip.sizeHint().width(), wide)

    def test_the_words_are_there_even_if_the_drawing_fails(self):
        steps.begin("enter", BOTH)
        self.strip.show_pair(steps.pair())
        self.strip.adjustSize()
        with patch.object(OperationHint, "_line", side_effect=ValueError("no")), \
                patch("trading_helper.pair_hint.crash_log.record") as record:
            self.assertFalse(self.strip.grab().isNull())
        record.assert_called()

    def test_late_is_orange_and_one_side_has_no_diamond(self):
        def has(color):
            image = self.strip.grab().toImage()
            return any(image.pixelColor(x, y).name() == color for y in range(image.height()) for x in range(image.width()))
        motion.allow(False)
        self.addCleanup(motion.allow, True)
        steps.begin("enter", BOTH)
        steps.notify("entered_internal")
        self.strip.show_pair(steps.pair())
        self.strip.adjustSize()
        self.assertFalse(has("#e4ac70"))
        steps.finish()
        self.strip.show_pair(steps.pair())
        self.assertTrue(has("#e4ac70"))
        steps.begin("enter", ("internal",))
        with patch.object(OperationHint, "_diamond") as diamond:
            self.strip.show_pair(steps.pair())
            self.strip.grab()
        diamond.assert_not_called()


class WindowTests(unittest.TestCase):
    """The same through the real 「填入兩邊」 / 「兩邊平倉」 thread of the window."""
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    tearDown = ui.CompactFollowUpControlsTests.tearDown

    def setUp(self):
        fresh(self)
        ui.CompactFollowUpControlsTests.setUp(self)
        self.heard = []
        for patcher in (patch.object(sounds, "play", lambda event, **_: self.heard.append(event)),
                        patch("trading_helper.mouse_guard.PhysicalMouseGuard", MagicMock()),
                        patch.object(self.w, "_emit_task_error"),
                        patch.object(self.w, "_balance_warning_active", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")

    def run_task(self, name, *told, kind="enter", roles=BOTH, fails=False, over_first=False, **options):
        w, words = self.w, []

        def task():
            steps.begin(kind, roles, **options)
            for step in told:
                steps.notify(step)
                words.append(steps.pair()["say"])
            if fails:
                raise gui.AutomationError("offline failure")
        before = set(threading.enumerate())
        w._start(name, task)
        workers = set(threading.enumerate()) - before
        if over_first:
            for worker in workers:
                worker.join(6)
        # Only a worker that has ended has told everything.
        self.assertTrue(pump(lambda: not any(worker.is_alive() for worker in workers), 6))
        self.assertTrue(pump(lambda: not w._active_tasks and w.operation_hint.isHidden(), 6))
        app.processEvents()
        return words

    def test_over_before_the_window_saw_it_begin_it_is_still_heard_and_shown(self):
        """(the window took this one away as the one before)"""
        self.run_task("填入兩邊", "entered_internal", "entered_external", over_first=True)
        self.assertEqual(self.heard, ["internal", "external"])
        self.assertEqual(self.w.operation_ending.text(), "兩邊都進了")
        self.assertTrue(self.w.operation_ending.isVisible())
        self.run_task("填入兩邊", "committed", "entered_external", fails=True, over_first=True)
        self.assertEqual(self.heard, ["internal", "external", "external", "fail"])
        self.assertEqual(self.w.operation_ending.text(), "場外進了，場內沒有確認到")

    def test_the_end_stays_a_moment_on_its_own_strip(self):
        self.run_task("填入兩邊", "form_internal", "form_external", "committed", "entered_internal", "entered_external")
        ending = self.w.operation_ending
        self.assertTrue(ending.isVisible())
        self.assertEqual(ending.text(), "兩邊都進了")
        self.assertTrue(self.w.operation_hint.isHidden())           # 「busy」 is asked of this one
        self.assertIsNone(self.w.operation_hint.pair)
        self.assertEqual(self.w.operation_hint.text(), self.w.OPERATION_HINT)
        self.assertEqual(self.heard, ["internal", "external"])
        self.assertTrue(pump(lambda: ending.isHidden(), 4))

    def test_the_next_operation_takes_it_away(self):
        self.run_task("填入兩邊", "entered_internal", "entered_external")
        self.assertTrue(self.w.operation_ending.isVisible())
        self.w._hide_for_operation()
        self.assertTrue(self.w.operation_ending.isHidden())
        self.w._restore_after_operation()
        self.assertTrue(self.w.operation_ending.isHidden() or steps.pair() is not None)

    def test_a_failure_right_after_a_success_never_shows_the_success_again(self):
        self.run_task("填入兩邊", "entered_internal", "entered_external")
        self.assertIsNotNone(steps.pair())

        def fails_before_it_begins():
            raise gui.AutomationError("offline failure")
        self.w._start("填入兩邊", fails_before_it_begins)
        self.assertTrue(pump(lambda: not self.w._active_tasks and self.w.operation_hint.isHidden(), 6))
        self.assertTrue(self.w.operation_ending.isHidden())
        self.assertIsNone(steps.pair())

    def test_a_failure_with_nothing_in_has_no_ending_and_no_tone(self):
        self.run_task("填入兩邊", "form_internal", "form_external", fails=True)
        self.assertTrue(self.w.operation_ending.isHidden())
        self.assertEqual(self.heard, [])
        self.assertIsNone(steps.pair())

    def test_only_one_side_in_stays_longer_and_sounds_different(self):
        self.run_task("填入兩邊", "committed", "entered_internal", fails=True)
        self.assertEqual(self.w.operation_ending.text(), "場內進了，場外沒有確認到")
        self.assertEqual(self.heard, ["internal", "fail"])

    def test_補進_sounds_only_for_the_side_that_was_missing(self):
        self.run_task("異常後補進", "entered_external", done=("entered_internal",))
        self.assertEqual(self.heard, ["external"])

    def test_the_next_entry_sounds_again(self):
        for times in (1, 2):
            self.run_task("填入兩邊", "entered_internal", "entered_external")
            # (over at once here: what it told last is still on its way)
            pump(lambda: len(self.heard) >= 2 * times, 2)
        self.assertEqual(self.heard, ["internal", "external"] * 2)

    def test_general_words_do_not_cover_the_step_but_a_countdown_does(self):
        w = self.w
        w._hide_for_operation()
        self.addCleanup(w._restore_after_operation)
        steps.begin("close", BOTH)
        steps.notify("committed")
        app.processEvents()
        for text in w.PLAIN_HINTS:
            w.set_operation_hint_text(text)
            self.assertEqual(w.operation_hint.text(), "正在平倉｜完成前不能停止")
        w.set_operation_hint_text("3 秒後平倉｜按 ESC 取消")
        self.assertEqual(w.operation_hint.text(), "3 秒後平倉｜按 ESC 取消")

    def test_an_error_here_never_reaches_the_entry(self):
        done = []
        with patch.object(OperationHint, "show_pair", side_effect=RuntimeError("no")), \
                patch.object(gui.crash_log, "record"):
            w = self.w
            w._start("填入兩邊", lambda: (steps.begin("enter", BOTH), steps.notify("entered_internal"), done.append(1)))
            self.assertTrue(pump(lambda: not w._active_tasks and w.operation_hint.isHidden(), 6))
        self.assertEqual(done, [1])
        self.assertFalse(self.w.isHidden())

    def test_填入兩邊_starts_the_lines_even_without_values(self):
        for instruction in (None, NS()):
            gui.begin_pair(NS(instruction=instruction), True, True)
            self.assertEqual(steps.pair()["lots"], {})
        item = NS(internal=NS(lot="0.4"), external=NS(lot="0.3"), internal_direction="BUY", external_direction="SELL")
        gui.begin_pair(NS(instruction=item), True, False, ("external",))      # 單邊: that side as well
        pair = steps.pair()
        self.assertEqual((pair["roles"], pair["lots"]["external"], pair["directions"]["external"]), (["external"], "0.3", "SELL"))
        gui.begin_pair(NS(), True, False)
        self.assertEqual(steps.pair()["roles"], list(BOTH))

    def test_止盈_and_止損_as_場內_sees_them(self):
        w, name = self.w, self.w.profiles.active_name
        for side, outcome, tone in (("internal", "tp", "tp"), ("internal", "sl", "sl"),
                                    ("external", "tp", "sl"), ("external", "sl", "tp")):
            self.heard.clear()
            with patch.object(w, "_flash_with_phone"), patch.object(w, "_send_held_close"):
                w._say_closed_now(dict(profile=name, side=side, outcome=outcome, close_id="1", observed_at=time.time()))
            self.assertEqual(self.heard, [tone])
        self.heard.clear()
        with patch.object(w, "_flash_with_phone"), patch.object(w, "_send_held_close"):
            w._say_closed_now(dict(profile=name, side="internal", outcome="closed", closed_by_hand=True,
                                   close_id="2", observed_at=time.time()))
        self.assertEqual(self.heard, [])

    def test_a_broken_volume_in_the_file_does_not_stop_the_window(self):
        w = self.w
        for volume, shown in ((10 ** 11, 100), (-3, 5), ("loud", sounds.FIRST_VOLUME), (None, sounds.FIRST_VOLUME), (30, 30)):
            with patch.object(w, "_shared_setting", return_value=dict(voice="玻璃", volume=volume)):
                box = w._build_sound_settings(w)
                self.addCleanup(lambda: box)
                self.assertEqual(w.sound_volume.value(), shown)

    def test_the_settings_are_kept_and_heard_at_once(self):
        w = self.w
        self.assertTrue(w.sound_buttons["木琴"].isChecked())
        self.assertFalse(w.sound_press.isChecked())
        with patch.object(w.profiles, "save"), patch.object(sounds, "configure") as configure:
            w.sound_buttons["玻璃"].click()
            self.assertEqual(w._shared_setting("sound"), dict(voice="玻璃", volume=45, press=False))
            configure.assert_called_with(voice="玻璃", volume=45, press=False)
            self.assertEqual(self.heard, ["done"])
            w.sound_buttons[sounds.OFF].click()
            self.assertFalse(w.sound_volume.isEnabled())


class SoundTests(unittest.TestCase):
    def setUp(self):
        self.out = []
        saved = dict(sounds._SET)
        for patcher in (patch.object(sounds, "_can_be_heard", return_value=True),
                        patch.object(sounds, "_file", lambda event, voice, volume: (event, voice, volume)),
                        patch.object(sounds, "_prepare"),
                        patch.object(sounds, "_out", lambda path: self.out.append((time.monotonic(), path)))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: (sounds._SET.update(saved), sounds._LAST.clear()))
        sounds._LAST.clear()

    def names(self, count):
        pump(lambda: len(self.out) >= count, 3)
        time.sleep(.05)
        return [path[0] for _at, path in self.out]

    def test_the_same_thing_is_heard_once_the_two_sides_one_after_the_other(self):
        sounds.configure("木琴", 45)
        for event in ("internal", "external", "fail", "fail"):
            sounds.play(event)
        self.assertEqual(self.names(3), ["internal", "external", "fail"])
        self.assertGreater(self.out[1][0] - self.out[0][0], .17)

    def test_off_no_volume_an_unknown_one_and_the_buttons_unless_chosen(self):
        sounds.configure(sounds.OFF, 45)
        sounds.play("internal")
        sounds.configure("木琴", 0)
        sounds.play("internal")
        sounds.configure("木琴", 45)
        for event in ("press", "closed", None):
            sounds.play(event)
        sounds.configure("木琴", 45, True)
        sounds.play("press")
        self.assertEqual(self.names(1), ["press"])

    def test_nobody_waits_for_it_and_too_late_is_dropped(self):
        sounds.configure("木琴", 45)
        go_on, heard = threading.Event(), sounds._out
        with patch.object(sounds, "_out", lambda path: (go_on.wait(10), heard(path))):
            sounds.play("tp")
            sounds.play("sl")
            self.assertEqual(self.out, [])          # back already, the first one is not over yet
            go_on.set()
            self.assertEqual(self.names(2), ["tp", "sl"])
        with sounds._LOCK:
            sounds._NOTES.put(("fail", "木琴", 45, time.monotonic() - 10))
        sounds.play("internal")
        self.assertEqual(self.names(3), ["tp", "sl", "internal"])

    def test_a_sound_that_fails_is_written_down_and_the_next_one_plays(self):
        sounds.configure("木琴", 45)
        with patch.object(sounds, "_out", side_effect=OSError("no device")), patch.object(sounds.crash_log, "record") as record:
            sounds.play("tp")
            self.assertTrue(pump(lambda: record.called))
        sounds.play("sl")
        self.assertEqual(self.names(1), ["sl"])

    def test_odd_saved_values(self):
        for voice, volume, wanted in (("鋼琴", "x", (sounds.OFF, 45)), (None, None, (sounds.OFF, 45)), ("玻璃", 500, ("玻璃", 100))):
            sounds.configure(voice, volume)
            self.assertEqual((sounds._SET["voice"], sounds._SET["volume"]), wanted)


class SoundFileTests(unittest.TestCase):
    def test_every_tone_starts_and_ends_quietly_and_is_never_too_loud(self):
        for voice in sounds.VOICES:
            for event in sounds.EVENTS:
                data = sounds.samples(event, voice, 100)
                self.assertLess(abs(data).max(), 1.0, (voice, event))
                self.assertLess(abs(data[0]).max(), .01)
                self.assertLess(abs(data[-1]).max(), .01)
                self.assertLess(len(data) / sounds.RATE, 1.1)

    def test_場內_from_the_left_場外_from_the_right(self):
        for event, loud in (("internal", 0), ("external", 1)):
            strong = abs(sounds.samples(event, "木琴", 45)).max(axis=0)
            self.assertGreater(strong[loud], 3 * strong[1 - loud])

    def test_the_files_are_made_once_and_old_ones_removed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, patch.object(sounds, "_folder", return_value=Path(folder) / "sounds"):
            sounds._prepare("木琴", 45)
            with patch.object(sounds, "samples") as again:
                sounds._prepare("木琴", 45)
                again.assert_not_called()
            sounds._prepare("玻璃", 30)
            files = sorted(path.name for path in (Path(folder) / "sounds").iterdir())
            self.assertEqual(files, sorted(f"1-30-{event}.wav" for event in sounds.EVENTS))

    def test_no_screen_no_sound(self):
        self.assertFalse(sounds._can_be_heard())


def record(at, sides=(), unread=(), unknown=()):
    rows = [dict(name="甲", sides=[dict(role=role) for role in sides], unread=list(unread))] if sides else []
    return ({}, at, dict(rows=rows, read=["甲"], unknown=list(unknown)))


class BallTests(unittest.TestCase):
    def setUp(self):
        self.ui = {"internal_platform": "cTrader", "external_platform": "MT5"}
        self.rows, self.records, self.now = [], {}, time.monotonic()
        plans = {"甲": self.ui, "乙": dict(self.ui)}
        self.app = NS(store=NS(data={"ui": self.ui}), close_history=NS(rows=lambda: self.rows),
                      profiles=NS(active_name="甲", names=lambda: list(plans), load_profile=lambda name: {"ui": plans[name]}),
                      _close_inventory=NS(cache=NS(records=self.records), tick=Mock()))
        patcher = patch.object(position_status, "_look_again")
        self.again = patcher.start()
        self.addCleanup(patcher.stop)

    def sides(self, name="甲"):
        return position_status.sides(self.app, name, self.rows)

    def row(self, **values):
        return dict(dict(id="1", profile="甲", recorded_at=time.time() - 60, entry_at=time.time() - 60, state="open"), **values)

    def test_both_none_and_not_known(self):
        self.assertIsNone(self.sides()["open"] if self.sides() else None)
        self.records["甲"] = record(self.now, BOTH)
        self.assertEqual(self.sides(), dict(open=BOTH, alone=False))
        self.records["甲"] = record(self.now)
        self.assertEqual(self.sides(), dict(open=(), alone=False))

    def test_one_side_is_orange_only_when_the_next_look_says_so_too(self):
        self.records["甲"] = record(self.now - 30, ("internal",))
        self.assertFalse((self.sides() or {}).get("alone"))
        self.again.assert_called_once()
        self.assertFalse((self.sides() or {}).get("alone"))         # the same look again
        self.records["甲"] = record(self.now - 5, ("internal",))
        self.assertEqual(self.sides(), dict(open=("internal",), alone=True))
        self.records["甲"] = record(self.now, BOTH)
        self.assertEqual(self.sides(), dict(open=BOTH, alone=False))
        self.records["甲"] = record(self.now, ("internal",))         # begins anew
        self.assertFalse((self.sides() or {}).get("alone"))

    def test_a_side_it_could_not_read_is_never_called_missing(self):
        for at in (30, 5):
            self.records["甲"] = record(self.now - at, ("internal",), unread=["場外"], unknown=["甲"])
            self.assertFalse((self.sides() or {}).get("alone"))

    def test_a_small_ctrader_that_was_never_read_is_not_called_open(self):
        for at in (30, 5):
            self.records["甲"] = record(self.now - at, BOTH)
            self.records["甲"][2]["rows"][0]["sides"] = [
                dict(role="internal", directions=[], check_on_close=True), dict(role="external", directions=["BUY"])]
            self.assertEqual(self.sides(), dict(open=("external",), alone=False, unread=("internal",)))
        self.records["甲"][2]["rows"][0]["sides"][0]["directions"] = ["SELL"]    # what LAB entered itself
        self.assertEqual(self.sides(), dict(open=BOTH, alone=False))

    def test_what_was_left_open_is_over_once_it_was_read_empty(self):
        self.rows[:] = [self.row(state="closed", outcome="closed", closed_at=time.time() - 900, left_open={"internal": "9"})]
        self.assertEqual(self.sides(), dict(open=("internal",), alone=True))
        self.records["甲"] = record(self.now - 400)                 # read empty; too long ago to count as 「now」
        with patch.object(position_status, "KNOWN_SECONDS", 1000):
            self.assertEqual(self.sides()["open"], ())
        self.assertFalse((self.sides() or {}).get("alone"))
        self.records.clear()
        self.assertFalse((self.sides() or {}).get("alone"))

    def test_one_side_is_asked_twice_again_after_the_list_was_thrown_away(self):
        self.records["甲"] = record(self.now - 60, ("internal",))
        self.sides()
        self.records.clear()                                        # the binding changed
        self.sides()
        self.records["甲"] = record(self.now, ("internal",))
        self.assertFalse((self.sides() or {}).get("alone"))

    def test_a_look_from_before_the_last_close_is_not_the_first_of_the_two(self):
        self.records["甲"] = record(self.now - 60, ("internal",))
        self.sides()
        self.rows[:] = [self.row(state="closed", outcome="closed", recorded_at=time.time() - 30, closed_at=time.time() - 30)]
        self.records["甲"] = record(self.now, ("internal",))
        self.assertFalse((self.sides() or {}).get("alone"))

    def test_a_方案_of_one_side_is_never_orange(self):
        self.ui["internal_platform"] = "其他裝置"
        for at in (30, 5):
            self.records["甲"] = record(self.now - at, ("external",))
            self.assertEqual(self.sides(), dict(open=("external",), alone=False))
        self.ui["external_platform"] = "無"
        self.assertIsNone(self.sides())

    def test_what_lab_did_itself_is_known_at_once(self):
        self.rows[:] = [self.row(half="external", entry_ticket="77")]
        self.assertEqual(self.sides(), dict(open=("internal",), alone=True))
        self.rows[:] = [self.row(state="closed", outcome="closed", closed_at=time.time() - 5, left_open={"external": "9"})]
        self.assertEqual(self.sides(), dict(open=("external",), alone=True))
        self.records["甲"] = record(time.monotonic())               # read after it: nothing open
        self.assertEqual(self.sides()["open"], ())

    def test_an_answer_from_before_the_entry_does_not_count(self):
        self.records["甲"] = record(self.now - 120)
        self.rows[:] = [self.row()]
        self.assertEqual(self.sides(), dict(open=BOTH, alone=False))

    def test_another_方案_with_one_side_comes_first(self):
        self.records["甲"] = record(self.now, BOTH)
        self.rows[:] = [self.row(profile="乙", half="internal", entry_ticket="5")]
        self.assertEqual(position_status.ball(self.app), dict(open=("external",), alone=True, name="乙"))
        self.rows.clear()
        self.assertEqual(position_status.ball(self.app), dict(open=BOTH, alone=False, name="甲"))


class BallPictureTests(unittest.TestCase):
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = ui.CompactFollowUpControlsTests.setUp
    tearDown = ui.CompactFollowUpControlsTests.tearDown

    def test_only_while_folded_and_an_error_leaves_the_plain_ball(self):
        from trading_helper.side_panel import SideQuickPanel
        panel = SideQuickPanel(self.w)
        self.addCleanup(panel.close)
        alone = dict(open=("internal",), alone=True, name="甲")
        with patch.object(position_status, "ball", return_value=alone) as ball:
            panel.set_collapsed(False)
            ball.reset_mock()
            panel.show_position_status()
            ball.assert_not_called()
            panel.set_collapsed(True)
            self.assertIn("甲：只有場內有持倉，場外沒有", panel.handle.toolTip())
            ball.return_value = dict(open=("external",), alone=False, unread=("internal",), name="甲")
            panel.show_position_status()
            self.assertIn("甲：場外有持倉，場內沒有讀到", panel.handle.toolTip())
            ball.return_value = alone
            panel.show_position_status()
            orange = panel.grab().toImage()
        with patch.object(position_status, "ball", side_effect=KeyError("x")):
            panel.show_position_status()
        self.assertEqual(panel.handle.toolTip(), "按一下展開，長按拖動")
        plain = panel.grab().toImage()
        self.assertNotEqual(orange, plain)
        with patch.object(position_status, "ball", return_value=dict(open=None, alone=False, name="甲")):
            panel.show_position_status()
        self.assertEqual(panel.grab().toImage(), plain)
        self.assertEqual(panel.size().toTuple(), (28, 28))


class FakeWindow:
    made, fail = [], False

    def __init__(self, place, wide, high):
        if FakeWindow.fail:
            raise OSError("no window")
        self.place, self.lights, self.closed, self.thread = place, [], False, threading.current_thread()
        FakeWindow.made.append(self)

    def show(self, image, light):
        self.lights.append(light)

    def answer(self):
        pass

    def close(self):
        self.closed = True


class StartPictureTests(unittest.TestCase):
    def setUp(self):
        FakeWindow.made, FakeWindow.fail = [], False
        patcher = patch.object(start_picture, "_Window", FakeWindow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_goes_by_itself_once_the_window_is_there(self):
        picture = start_picture.StartPicture((0, 0, 1920, 1080), 1.25)
        self.assertEqual(picture.place, ((1920 - 400) // 2, (1080 - 288) // 2))
        picture.start()
        for number in (1, 2):
            picture.say(number)
            time.sleep(.05)
        picture.done()
        self.assertTrue(picture._gone.wait(3))
        window = FakeWindow.made[0]
        self.assertTrue(window.closed)
        self.assertIsNot(window.thread, threading.main_thread())
        self.assertEqual(window.lights[0], 1.0)                 # clear from the first moment
        self.assertLess(window.lights[-1], 1)                   # fades (how far: as many pictures as fit in)
        self.assertEqual(window.lights, sorted(window.lights, reverse=True))

    def test_the_line_only_ever_goes_forward(self):
        picture = start_picture.StartPicture((0, 0, 1920, 1080), 1)
        last = -1
        for number in range(4):
            picture.say(number)
            for _ in range(3):
                self.assertGreaterEqual(picture.far(), last)
                last = picture.far()
                time.sleep(.02)

    def test_more_of_it_is_lit_and_it_splits(self):
        picture = start_picture.StartPicture((0, 0, 1920, 1080), 1)

        def count(far, color):
            image = picture.frame(far, 0)
            return sum(image.pixelColor(x, y).name() == color for y in range(10, 145) for x in range(320))
        self.assertEqual(count(0, start_picture.WIN), 0)
        self.assertLess(count(.3, start_picture.FIRST), count(.6, start_picture.FIRST))
        self.assertEqual(count(.6, start_picture.LOSS), 0)
        for color in (start_picture.WIN, start_picture.LOSS):
            self.assertLess(0, count(.8, color))
            self.assertLess(count(.8, color), count(1, color))

    def test_without_a_window_lab_just_starts(self):
        FakeWindow.fail = True
        with patch("trading_helper.crash_log.record") as record:
            picture = start_picture.StartPicture((0, 0, 1920, 1080), 1)
            picture.start()
            self.assertTrue(picture._gone.wait(3))
            picture.say(2)
            picture.done()
        record.assert_called()

    def test_not_offscreen_not_with_動畫_off_and_gone_when_something_is_asked(self):
        start_picture.begin()
        self.assertEqual(start_picture._NOW, [None])
        start_picture.step(1)
        start_picture.done()
        from PySide6.QtGui import QGuiApplication
        with patch.object(QGuiApplication, "platformName", return_value="windows"):
            with patch.object(start_picture, "_wanted", return_value=False):
                start_picture.begin()
            self.assertEqual(start_picture._NOW, [None])
            with patch.object(start_picture, "_wanted", return_value=True):
                start_picture.begin()
            picture = start_picture._NOW[0]
            self.assertIsNotNone(picture)
            app.processEvents()                 # as the first question or the window does
            self.assertEqual(start_picture._NOW, [None])
            self.assertTrue(picture._gone.wait(3))

    def test_it_reads_the_users_choice(self):
        import json
        import tempfile
        from trading_helper import config
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "PROFILES_PATH", Path(folder) / "p.json"):
            self.assertTrue(start_picture._wanted() in (True, False))
            config.PROFILES_PATH.write_text(json.dumps({"shared": {"motion": False}}), encoding="utf-8")
            self.assertFalse(start_picture._wanted())

    def test_main_shows_it_only_when_it_is_the_first_lab(self):
        text = (Path(gui.__file__).parents[1] / "main.py").read_text(encoding="utf-8")
        text = text[text.index("def main()"):]
        order = [text.index(part) for part in (
            "mutex, is_first = acquire_single_instance()", "sys.exit(0)", "start_picture.begin()",
            "from trading_helper.gui import TradingHelperApp", "app = TradingHelperApp()",
            "show_main_window(app)", "start_picture.done()")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
