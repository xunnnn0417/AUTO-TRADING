"""有持倉時 LAB 被關掉要自動開回來 (使用者 2026-12-22): the 04:27 stop meant
the 05:43 休市平倉 never ran. Files go to a temporary folder; nothing is started."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main
from trading_helper import lab_guard
from trading_helper.lab_guard import Guard, RunState, should_open

HELD = {"A": True, "B": False}


class ShouldOpenTests(unittest.TestCase):
    def state(self, how="running", held=None):
        return {"exit": how, "held": HELD if held is None else held}

    def test_killed_while_holding_opens_at_once(self):
        self.assertFalse(should_open(self.state(), 0, 1000))
        self.assertTrue(should_open(self.state(), lab_guard.KILLED_WAIT, 1000))

    def test_closed_by_the_user_stays_closed(self):
        self.assertFalse(should_open(self.state("user"), 1e6, 1e6))

    def test_nothing_held_or_nothing_known_stays_closed(self):
        for state in (self.state(held={}), self.state(held={"A": False}), {}, {"exit": "running"},
                      {"exit": "running", "held": ["A"]}, {"held": HELD}, {"exit": "running", "held": {"A": "yes"}}):
            self.assertFalse(should_open(state, 1e6, 1e6), state)

    def test_a_restart_or_update_gets_time_to_start_itself(self):
        for how, wait in (("outside", lab_guard.OUTSIDE_WAIT), ("update", lab_guard.UPDATE_WAIT)):
            self.assertFalse(should_open(self.state(how), wait - 1, 1e6))
            self.assertTrue(should_open(self.state(how), wait, 1e6))

    def test_not_again_while_the_last_start_is_still_loading_and_at_most_three(self):
        now = 1e6
        self.assertFalse(should_open(self.state(), 60, now, [now - 30]))
        self.assertTrue(should_open(self.state(), 200, now, [now - 100]))
        self.assertFalse(should_open(self.state(), 900, now, [now - 600, now - 400, now - 200]))
        self.assertTrue(should_open(self.state(), 4000, now, [now - 3600, now - 3400, now - 3200]))


class RunStateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "run-state.json"
        self.answers = {"A": True, "B": False}
        self.app = SimpleNamespace(profiles=SimpleNamespace(names=lambda: list(self.answers)),
                                   close_history=SimpleNamespace(rows=lambda: []))
        patcher = patch("trading_helper.position_status.holding",
                        side_effect=lambda app, name, rows: self.answers[name])
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_writes_who_holds_and_only_when_it_changes(self):
        state = RunState(self.app, self.path)
        self.assertEqual((self.saved()["exit"], self.saved()["held"]), ("running", {"A": True, "B": False}))
        with patch.object(lab_guard, "_write") as write:
            state.update()
            write.assert_not_called()
            self.answers["A"] = False
            state.update()
            write.assert_called_once()

    def test_unsure_keeps_the_last_sure_answer_also_after_a_restart(self):
        RunState(self.app, self.path)
        self.answers["A"] = None
        self.assertIs(RunState(self.app, self.path).held["A"], True)
        self.answers["A"] = False
        self.assertIs(RunState(self.app, self.path).held["A"], False)

    def test_deleted_profile_is_forgotten(self):
        state = RunState(self.app, self.path)
        del self.answers["A"]
        state.update()
        self.assertEqual(self.saved()["held"], {"B": False})

    def test_an_order_just_pressed_counts_as_held(self):
        # Reviewed 2026-12-22: during an entry nothing else knows the position yet.
        self.answers["A"] = False
        self.app.emergency = SimpleNamespace(committed=False)
        self.app.profiles.active_name = "A"
        with patch.object(lab_guard, "threading") as threads, \
                patch.object(lab_guard.time, "monotonic", side_effect=lambda: clock[0]):
            import threading
            threads.RLock = threading.RLock
            threads.Thread = lambda target, args, **_: SimpleNamespace(start=lambda: target(*args))
            clock = [1000.0]
            state = RunState(self.app, self.path)
            self.assertIs(self.saved()["held"]["A"], False)
            self.app._active_task_name = "兩邊平倉"
            state.order_pressed()                    # closing never adds a position
            self.assertIs(self.saved()["held"]["A"], False)
            self.app._active_task_name = "填入"
            state.order_pressed()
            self.assertIs(self.saved()["held"]["A"], True)
            self.app.emergency.committed = True
            clock[0] += 400                          # a long entry; the answer is from before it
            state.update()
            self.app.emergency.committed = False
            clock[0] += lab_guard.AFTER_ORDER_WAIT - 1
            state.update()
            self.assertIs(self.saved()["held"]["A"], True)
            clock[0] += 1
            state.update()
            self.assertIs(self.saved()["held"]["A"], False)
        from trading_helper.position_status import KNOWN_SECONDS
        self.assertGreater(lab_guard.AFTER_ORDER_WAIT, KNOWN_SECONDS + lab_guard.STATE_SECONDS)

    def test_a_file_in_use_while_closing_is_tried_again(self):
        state, real, tries = RunState(self.app, self.path), lab_guard._write, []

        def busy(path, value):
            tries.append(1)
            if len(tries) < 5:
                raise PermissionError
            real(path, value)
        self.app._user_closing = True
        with patch.object(lab_guard, "_write", side_effect=busy), patch.object(lab_guard, "SAVE_PAUSE", 0):
            state.finish()
        self.assertEqual(self.saved()["exit"], "user")

    def test_how_it_ended(self):
        for flags, how in (({"_user_closing": True}, "user"), ({"_allow_update_exit": True}, "update"),
                           ({"_user_closing": False, "_allow_update_exit": False}, "outside")):
            state = RunState(self.app, self.path)
            self.app.__dict__.update({"_user_closing": False, "_allow_update_exit": False}, **flags)
            state.finish()
            state.update()                       # a late timer must not say "running" again
            self.assertEqual((self.saved()["exit"], self.saved()["held"]["A"]), (how, True))

    def test_a_failing_read_or_disk_never_reaches_lab(self):
        state = RunState(self.app, self.path)
        self.app.profiles.names = lambda: 1 / 0
        state.update()
        self.assertIs(self.saved()["held"]["A"], True)
        with patch.object(lab_guard, "_write", side_effect=OSError), patch.object(lab_guard, "SAVE_PAUSE", 0):
            state.finish()


class GuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.now, self.alive, self.opened = 1000.0, True, []
        self.guard = Guard("root", self.folder, running=lambda: self.alive,
                           opener=self.opened.append, clock=lambda: self.now)

    def write(self, how="running", held=None):
        lab_guard._write(self.folder / "run-state.json", {"exit": how, "held": HELD if held is None else held})

    def look(self, seconds, step=5):
        for _ in range(int(seconds / step)):
            self.now += step
            self.guard.check()

    def test_killed_while_holding_is_opened_once_and_noted(self):
        self.write()
        self.look(60)
        self.alive = False
        self.look(60)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(json.loads((self.folder / "run-state-reopened.json").read_text(encoding="utf-8")),
                         {"gone": 1065.0, "held": ["A"]})
        self.alive = True
        self.look(600)
        self.assertEqual(len(self.opened), 1)

    def test_running_or_closed_by_the_user_is_left_alone(self):
        self.write()
        self.look(600)
        self.write("user")
        self.alive = False
        self.look(3600)
        self.assertEqual(self.opened, [])

    def test_a_lab_that_cannot_start_is_not_opened_for_ever(self):
        self.write()
        self.alive = False
        self.look(1500)
        self.assertEqual(len(self.opened), lab_guard.MAX_STARTS)

    def test_an_unreadable_file_opens_nothing(self):
        (self.folder / "run-state.json").write_text("{", encoding="utf-8")
        self.alive = False
        self.look(600)
        self.assertEqual(self.opened, [])

    def test_a_failing_start_does_not_end_the_guard(self):
        self.write()
        self.alive = False
        self.guard.opener = lambda _root: 1 / 0
        self.look(60)
        self.assertIn("重新開啟失敗", (self.folder / "diagnostics" / "lab-guard.log").read_text(encoding="utf-8"))


    def test_ends_only_when_nothing_is_left_to_guard(self):
        self.write()
        self.look(600)
        self.assertFalse(self.guard.done())          # LAB is running
        self.alive = False
        self.look(300)
        self.assertFalse(self.guard.done())          # held: it keeps trying
        for how, held in (("user", None), ("running", {"A": False}), ("outside", {})):
            self.write(how, held)
            self.assertTrue(self.guard.done(), (how, held))
        (self.folder / "run-state.json").write_text("{", encoding="utf-8")
        self.assertFalse(self.guard.done())          # unreadable is not an answer


class GuardKeeperTests(unittest.TestCase):
    def test_a_missing_guard_is_started_and_not_in_a_loop(self):
        now, alive, started = [100.0], [False], []
        keeper = lab_guard.GuardKeeper("folder", running=lambda: alive[0], clock=lambda: now[0],
                                       starter=lambda: started.append(now[0]))
        for _ in range(6):                           # 10 s apart: still starting
            keeper.tick()
            now[0] += 10
        self.assertEqual(started, [100.0])
        keeper.tick()
        self.assertEqual(len(started), 2)
        alive[0] = True
        now[0] += 600
        keeper.tick()
        self.assertEqual(len(started), 2)

    def test_started_with_the_data_folder_and_a_failure_is_only_noted(self):
        with tempfile.TemporaryDirectory() as name:
            with patch.object(lab_guard, "launch") as launch:
                lab_guard.start_guard(Path(name))
            self.assertIn(f'-m trading_helper.lab_guard "{name}"', launch.call_args.args[0])
            with patch.object(lab_guard, "launch", side_effect=OSError("x")):
                lab_guard.start_guard(Path(name))
            self.assertIn("守門沒有啟動", (Path(name) / "diagnostics" / "lab-guard.log").read_text(encoding="utf-8"))


class AnnounceTests(unittest.TestCase):
    def test_told_once_on_computer_and_phone_and_never_late(self):
        with tempfile.TemporaryDirectory() as name:
            folder, told = Path(name), []
            app = SimpleNamespace(_push_trade_message=lambda title, body: told.append(("push", title, body)),
                                  _flash_with_phone=lambda text, ms, **_: told.append(("flash", text)))
            lab_guard.announce(app, folder)
            self.assertEqual(told, [])
            import time
            lab_guard._write(folder / "run-state-reopened.json", {"gone": time.time() - 40, "held": ["A"]})
            lab_guard.announce(app, folder)
            lab_guard.announce(app, folder)
            self.assertEqual([kind for kind, *_ in told], ["push", "flash"])
            self.assertIn("A", told[0][2])
            lab_guard._write(folder / "run-state-reopened.json", {"gone": time.time() - 7200, "held": ["A"]})
            lab_guard.announce(app, folder)
            self.assertEqual(len(told), 2)


class WatchTests(unittest.TestCase):
    def test_keeps_working_when_the_caller_drops_what_it_returns(self):
        # Reviewed 2026-12-22: main.py keeps nothing, and Qt does not keep a
        # plain object alive - the file stayed as it was at the start.
        import gc
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication
        qt = QApplication.instance() or QApplication([])

        class Window(QObject):
            main_window_closed = Signal()

        answers = {"A": False}
        window = Window()
        window.profiles = SimpleNamespace(names=lambda: ["A"], active_name="A")
        window.close_history = SimpleNamespace(rows=lambda: [])
        window.emergency = SimpleNamespace(on_commit=[], committed=False)
        with tempfile.TemporaryDirectory() as name, \
                patch("trading_helper.position_status.holding", side_effect=lambda *_: answers["A"]), \
                patch.object(lab_guard, "mutex_held", return_value=False), \
                patch.object(lab_guard, "start_guard") as start_guard:
            saved = lambda: json.loads((Path(name) / "run-state.json").read_text(encoding="utf-8"))
            lab_guard.watch(window, Path(name))
            gc.collect()
            self.assertIs(saved()["held"]["A"], False)
            answers["A"] = True
            timer = window._lab_guard_state.timer
            timer.setInterval(0)
            import time
            end = time.monotonic() + 5
            while saved()["held"]["A"] is not True and time.monotonic() < end:
                qt.processEvents()
            self.assertIs(saved()["held"]["A"], True)
            timer.stop()
            self.assertEqual(len(window.emergency.on_commit), 1)
            window._user_closing = True
            window.main_window_closed.emit()
            self.assertEqual(saved()["exit"], "user")
            window._lab_guard_state.timer.deleteLater()
            start_guard.assert_called_once_with(Path(name))      # and not again while it starts


class WiringTests(unittest.TestCase):
    def test_guard_looks_for_the_mutex_lab_really_holds(self):
        self.assertEqual(lab_guard.LAB_MUTEX, main.MUTEX_NAME)

    def test_opens_main_with_labs_own_python(self):
        """Also in the downloaded package: it has no start_test_btc.vbs."""
        from trading_helper.self_update import managed
        root = Path(main.__file__).parent
        with patch.object(lab_guard, "launch") as launch:
            lab_guard.open_lab(root)
        command, folder = launch.call_args.args
        python, started = [part for part in command.split('"') if part.strip()]
        self.assertEqual((Path(started), folder), (root / "main.py", root))
        self.assertTrue(managed("main.py") and Path(started).is_file() and Path(python).is_file())
        self.assertEqual(Path(python).parent, Path(sys.executable).parent)


if __name__ == "__main__":
    unittest.main()
