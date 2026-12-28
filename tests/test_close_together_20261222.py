"""平倉: both sides of a 方案 or neither (使用者 2026-12-22). Two pretend
platforms; every click goes through the real closing code."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_compact_followup_controls as ui
from trading_helper import close_both, gui
from trading_helper.windows import AutomationError, EmergencyStopped

ALL, YES, MENU = (0, 0, 10, 10), (20, 20, 30, 30), (40, 40, 50, 50)


class World:
    """Accounts with positions; what the closing code sees and presses."""
    def __init__(self, case, **open_positions):
        self.open = dict(open_positions)        # window name -> positions
        self.trouble, self.closed, self.pressed, self.now = {}, [], [], 0.0
        self.menu = None
        self.front = None
        self.emergency = NS(guard=self.guard, committed=False, stopped=False, commit=lambda: None)
        self.said, self.half, self.results = [], [], []
        self.windows = Mock()
        self.windows.focus.side_effect = self.focus
        self.windows.calibrated_place.side_effect = lambda window, point: (window, 45, 45)
        self.windows.close_click_guard.side_effect = lambda told: self.clear
        self.app = NS(emergency=self.emergency, windows=self.windows, store=NS(data=self.data()),
                      log=lambda *_: None, OPERATION_HINT="", _close_account_aliases={},
                      signals=NS(close_both_result=NS(emit=self.results.append), close_half=NS(emit=self.half.append),
                                 operation_hint_text=NS(emit=self.said.append)))
        self.app._close_one_side = lambda *a, **k: gui.TradingHelperApp._close_one_side(self.app, *a, **k)
        for target, value in (
                ("ctrader_close_all_state", self.caption), ("find_ctrader_confirmation", self.question),
                ("open_mt5_context", self.open_menu), ("hover_mt5_bulk_actions", lambda *a: None),
                ("find_mt5_menu_item", lambda *a: self.need("menu", self.front) or MENU),
                ("last_mt5_match_enabled", lambda: self.open[self.front] > 0),
                ("select_ctrader_positions_tab", lambda window: False),
                ("verify_ctrader_account", lambda c, window, *a: self.need("account", window.name)),
                ("hold_on_top", lambda *a, **k: None)):
            self.patch(case, patch.object(close_both, target, value))
        self.patch(case, patch.object(close_both.time, "sleep", self.sleep))
        self.patch(case, patch.object(close_both.time, "monotonic", lambda: self.now))
        self.patch(case, patch.object(gui, "_bound_broker_main", self.bound))
        self.patch(case, patch.object(gui, "DemoUiBrokerPort", self.port))
        self.patch(case, patch("trading_helper.mouse_guard.PhysicalMouseGuard", lambda *_: nullcontext()))
        self.patch(case, patch("trading_helper.bulk_close_calibration.mt5_menu_at", lambda *a: 1))
        self.patch(case, patch("pyautogui.click", self.click))
        self.patch(case, patch("pyautogui.press", lambda *a: None))

    @staticmethod
    def patch(case, patcher):
        patcher.start()
        case.addCleanup(patcher.stop)

    @staticmethod
    def data(number=""):
        return {"platforms": {name: {"account_number": {"internal": number and number + "i", "external": number and number + "e"}}
                              for name in ("cTrader", "MT5")}}

    def guard(self):
        if self.emergency.stopped:
            raise EmergencyStopped("緊急停止目前生效中。")

    def sleep(self, seconds):
        self.now += seconds

    def need(self, what, name):
        """trouble[(what, window)]: how many more times this fails."""
        left = self.trouble.get((what, name), 0)
        if left:
            self.trouble[(what, name)] = left - 1
            raise AutomationError(f"{what} 壞了")

    def bound(self, app, platform, role, display_only=False):
        name = getattr(getattr(app, "profiles", None), "active_name", "") + role
        self.need("window", name)
        return NS(name=name, handle=1)

    def focus(self, window):
        self.need("focus", window.name)
        self.front = window.name
        return window

    def caption(self, window):
        self.now += 0.2
        if self.trouble.get(("button", window.name)):
            return None, ""
        count = self.open[window.name]
        return ALL, f"Close {count}" if count else "Nothing to close"

    def question(self, *_):
        return None if self.trouble.get(("question", self.front)) else {"yes": YES}

    def open_menu(self, *_):
        self.need("opens", self.front)

    def port(self, automation, log):
        def read(platform, role, _window=None, **_):
            self.need("read", _window.name)
            return ("p",) * self.open[_window.name]
        return NS(snapshot_positions=read)

    def clear(self, window, x, y, inside=None, menu=False):
        self.need("cover", window.name)
        return False

    def click(self, x, y):
        self.pressed.append(self.front)
        if (x, y) == (5, 5):
            if self.trouble.get(("question", self.front)) == "direct":
                self.open[self.front] = 0
            return
        self.closed.append((self.front, dict(self.open)))
        if not self.trouble.get(("refused", self.front)):
            self.open[self.front] = 0

    def run(self, *plan, before_click=None):
        results = []
        gui.TradingHelperApp._run_close_both_sides(self.app, list(plan), results, before_click)
        return results


IN, OUT = ("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {"position_order_row": {"x": 1}})


class TwoSidesTests(unittest.TestCase):
    def world(self, **positions):
        return World(self, **(positions or dict(internal=1, external=1)))

    def assert_nothing_closed(self, world, results, title="兩邊都沒有平倉"):
        self.assertEqual(world.closed, [])
        self.assertEqual(set(world.open.values()), {1})
        self.assertEqual([close_both.close_result_status(line) for line in results], ["review"] * len(results))
        self.assertEqual(close_both.close_result_title("\n".join(results), "兩邊平倉結果"), title)

    def test_the_second_side_is_pressed_only_after_the_first_is_really_closed(self):
        world = self.world()
        results = world.run(IN, OUT)
        self.assertEqual(world.closed, [("internal", dict(internal=1, external=1)), ("external", dict(internal=0, external=1))])
        self.assertEqual([close_both.close_result_status(line) for line in results], ["closed", "closed"])
        self.assertEqual(world.half, [])
        self.assertEqual(world.results, ["\n".join(results)])

    def test_whatever_is_wrong_with_either_side_neither_is_closed(self):
        for what, name in (("window", "internal"), ("window", "external"), ("focus", "internal"), ("focus", "external"),
                           ("account", "internal"), ("button", "internal"), ("read", "external"),
                           ("cover", "internal"), ("cover", "external")):
            with self.subTest(what=what, side=name):
                world = self.world()
                world.trouble[(what, name)] = 99
                results = world.run(IN, OUT)
                self.assertEqual(world.pressed, [])
                self.assert_nothing_closed(world, results)
                other = "場外" if name == "internal" else "場內"
                self.assertIn(f"沒有平倉，因為{'場內' if other == '場外' else '場外'}平不掉（要平就兩邊一起平）",
                              next(line for line in results if line.startswith(other)))

    def test_not_calibrated_or_not_supported_other_side(self):
        for entry in (("external", "場外", "MT5", {}), ("external", "場外", "TradingView", {})):
            world = self.world()
            self.assert_nothing_closed(world, world.run(IN, entry))
            self.assertEqual(world.pressed, [])

    def test_a_first_side_that_fails_at_its_last_step_leaves_the_other_alone(self):
        world = self.world()
        world.trouble[("question", "internal")] = True      # pressed, but it never asks; still open
        self.assert_nothing_closed(world, world.run(IN, OUT))
        self.assertEqual(world.pressed, ["internal"])
        world = self.world()
        world.trouble[("menu", "internal")] = 99
        mt5_in, ctrader_out = ("internal", "場內", "MT5", {"position_order_row": {"x": 1}}), ("external", "場外", "cTrader", {})
        self.assert_nothing_closed(world, world.run(mt5_in, ctrader_out))
        self.assertEqual(world.pressed, [])

    def test_a_first_side_refused_by_the_platform_leaves_the_other_alone(self):
        world = self.world()
        world.trouble[("refused", "internal")] = True
        results = world.run(IN, OUT)
        self.assertEqual([name for name, _ in world.closed], ["internal"])
        self.assertEqual(world.open, dict(internal=1, external=1))
        self.assertIn("還讀得到持倉", results[0])
        self.assertIn("場內按了平倉但還沒平掉", results[1])
        text = "\n".join(results)
        self.assertEqual(close_both.close_result_title(text, "兩邊平倉結果"), "兩邊平倉結果")
        self.assertEqual(close_both.compact_close_results(text, "A"),
                         "A｜平倉沒有完成：場內按了平倉但持倉還在，場外沒有動")

    def test_a_slow_first_side_is_waited_for(self):
        world = self.world()
        world.trouble[("refused", "internal")] = True
        real = world.sleep

        def sleep(seconds):
            real(seconds)
            if world.closed and world.now > 9:
                world.open["internal"] = 0
        with patch.object(close_both.time, "sleep", sleep):
            world.run(IN, OUT)
        self.assertEqual([name for name, _ in world.closed], ["internal", "external"])

    def test_a_ctrader_that_asks_nothing_still_counts_as_closed(self):
        world = self.world()
        world.trouble[("question", "internal")] = "direct"
        results = world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))
        self.assertIn("已平倉", results[0])

    def test_one_hiccup_in_the_check_is_looked_at_again(self):
        world = self.world()
        world.trouble[("focus", "external")] = 1
        world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))

    def test_the_other_side_has_no_position_any_more(self):
        for positions in (dict(internal=0, external=1), dict(internal=1, external=0)):
            world = self.world(**positions)
            results = world.run(IN, OUT)
            self.assertEqual(world.open, dict(internal=0, external=0))
            self.assertEqual(len(world.closed), 1)
            self.assertEqual(sorted(close_both.close_result_status(line) for line in results), ["closed", "empty"])

    def test_left_alone_after_the_first_closed_is_told_at_once_and_tried_again(self):
        world = self.world()
        world.trouble[("menu", "external")] = 2
        results = world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))
        self.assertEqual(world.half, ["場外 MT5 還沒平（menu 壞了），正在再試，請看一下平台。"])
        self.assertEqual([close_both.close_result_status(line) for line in results], ["closed", "closed"])

    def test_never_possible_ends_and_the_title_says_one_side(self):
        world = self.world()
        world.trouble[("menu", "external")] = 99
        text = "\n".join(world.run(IN, OUT))
        self.assertEqual(world.open, dict(internal=0, external=1))
        self.assertEqual(close_both.close_result_title(text, "兩邊平倉結果"), "只平到一邊")
        self.assertEqual(close_both.close_result_title(text, "休市前平倉結果"), "休市前平倉：只平到一邊")
        self.assertLess(world.now, 60)

    def test_closed_by_hand_while_it_is_tried_again(self):
        world = self.world()
        world.trouble[("menu", "external")] = 1
        real = world.sleep

        def sleep(seconds):
            real(seconds)
            if seconds == close_both.HALF_PAUSE:
                world.open["external"] = 0
        with patch.object(close_both.time, "sleep", sleep):
            results = world.run(IN, OUT)
        self.assertIn("場外 MT5：已平倉", results[1])
        self.assertEqual([name for name, _ in world.closed], ["internal"])

    def test_a_stop_during_the_check_presses_nothing(self):
        world = self.world()
        world.windows.calibrated_place.side_effect = lambda window, point: (setattr(world.emergency, "stopped", True), (window, 1, 1))[1]
        with self.assertRaises(EmergencyStopped) as stopped:
            world.run(IN, OUT)
        self.assertEqual(world.pressed, [])
        # (2026-12-26) told as 「已停止，沒有平倉。」 like a stopped countdown:
        # no result 「請核對平台」 for a close of which no key was pressed.
        self.assertEqual(world.results, [])
        self.assertIs(stopped.exception._nothing_closed, True)

    def test_one_side_only_is_closed_as_before(self):
        world = self.world(internal=1)
        with patch.object(close_both, "ready_ctrader") as check:
            world.run(IN, before_click=lambda: world.said.append("zero"))
        check.assert_not_called()
        self.assertEqual(world.open, dict(internal=0))
        self.assertIn("zero", world.said)


class StrayTests(unittest.TestCase):
    """What an independent check found (2026-12-22): each left one side open."""
    MT5_IN = ("internal", "場內", "MT5", {"position_order_row": {"x": 1}})
    CT_OUT = ("external", "場外", "cTrader", {})

    def later(self, world, seconds, side="internal", left=0):
        """side has `left` positions this long after the first press."""
        real, at = world.sleep, []

        def sleep(pause):
            real(pause)
            if world.pressed:
                at or at.append(world.now)
                if world.now - at[0] > seconds:
                    world.open[side] = left
        self.addCleanup(patch.stopall)
        patch.object(close_both.time, "sleep", sleep).start()

    def test_seen_open_and_then_unreadable_is_not_closed(self):
        world = World(self, internal=1, external=1)
        world.trouble[("refused", "internal")] = True
        real = world.caption

        def caption(window):
            rect, text = real(window)
            return (None, "") if window.name == "internal" and world.closed and world.now > 3 else (rect, text)
        with patch.object(close_both, "ctrader_close_all_state", caption):
            world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=1, external=1))
        self.assertEqual([name for name, _ in world.closed], ["internal"])

    def test_one_slow_failed_read_is_not_closed(self):
        world = World(self, internal=1, external=1)
        world.trouble[("refused", "internal")] = True
        real, reads = world.port, []

        def port(automation, log):
            inner = real(automation, log)

            def read(platform, role, _window=None, **more):
                if world.closed and _window.name == "internal":
                    reads.append(1)
                    if len(reads) == 1:
                        world.now += 5.5
                        raise AutomationError("MT5 唯讀終端無法連線")
                return inner.snapshot_positions(platform, role, _window=_window, **more)
            return NS(snapshot_positions=read)
        with patch.object(gui, "DemoUiBrokerPort", port):
            world.run(self.MT5_IN, self.CT_OUT)
        self.assertEqual(world.open, dict(internal=1, external=1))

    def test_first_side_closes_by_itself_while_its_menu_opens(self):
        world = World(self, internal=1, external=1)
        with patch.object(close_both, "open_mt5_context", lambda *_: world.open.update(internal=0)
                          if world.front == "internal" else None):
            results = world.run(self.MT5_IN, self.CT_OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))
        self.assertEqual([close_both.close_result_status(line) for line in results], ["closed", "closed"])

    def test_first_side_closes_late(self):
        for trouble in ("refused", "question"):
            world = World(self, internal=1, external=1)
            world.trouble[(trouble, "internal")] = True
            self.later(world, 17)
            world.run(IN, OUT)
            patch.stopall()
            self.assertEqual(world.open, dict(internal=0, external=0), trouble)
            self.assertEqual(world.half, ["場內 cTrader 按了平倉但還沒平掉，另一邊先不平，等它平掉才接著平；請看一下平台。"])

    def test_many_positions_closed_one_by_one(self):
        world = World(self, internal=20, external=20)
        begun = []

        def click(x, y):
            world.pressed.append(world.front)
            if (x, y) != (5, 5):
                world.closed.append((world.front, dict(world.open)))
                begun.append(world.now) if world.front == "internal" else world.open.update(external=0)

        def sleep(seconds):
            world.now += seconds
            if begun:
                world.open["internal"] = max(0, 20 - int((world.now - begun[0]) / 0.9))
        with patch("pyautogui.click", click), patch.object(close_both.time, "sleep", sleep):
            world.run(self.MT5_IN, self.CT_OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))
        self.assertEqual((len(world.closed), world.half), (2, []))

    def test_only_a_part_of_the_first_side_closed(self):
        for stays in (False, True):
            world = World(self, internal=2, external=2)
            real, tries = world.click, []

            def click(x, y):
                real(x, y)
                if (x, y) != (5, 5) and world.front == "internal":
                    tries.append(1)
                    world.open["internal"] = 1 if stays or len(tries) == 1 else 0
            with patch("pyautogui.click", click):
                text = "\n".join(world.run(IN, OUT))
            self.assertEqual(world.half, ["場內 cTrader 還沒平（只平掉一部分，還有持倉），正在再試，請看一下平台。"])
            self.assertEqual(world.open, dict(internal=1, external=2) if stays else dict(internal=0, external=0))
            if stays:
                self.assertEqual(close_both.close_result_title(text, "兩邊平倉結果"), "只平掉一部分")
                self.assertIn("場內只平掉一部分", close_both.compact_close_results(text, "A"))

    def test_the_other_side_gone_already_a_hiccup_is_tried_again(self):
        world = World(self, internal=0, external=1)
        world.trouble[("menu", "external")] = 1
        results = world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=0, external=0))
        self.assertEqual(len(world.half), 1)
        self.assertEqual([close_both.close_result_status(line) for line in results], ["empty", "closed"])

    def test_left_alone_and_then_closed_by_itself(self):
        """The first is refused; meanwhile the other one hits its 止損."""
        world = World(self, internal=1, external=1)
        world.trouble[("refused", "internal")] = True
        self.later(world, 20, "external")
        results = world.run(IN, OUT)
        self.assertGreater([name for name, _ in world.closed].count("internal"), 1)
        self.assertNotIn("external", world.pressed)
        self.assertEqual(close_both.close_result_status(results[1]), "empty")
        self.assertEqual(len(world.half), 2)

    def test_a_shared_account_that_refuses_holds_back_the_other_plan(self):
        for alias in (False, True):
            world = World(self, Ainternal=1, Binternal=1, shared=2)
            world.trouble[("menu", "shared")] = 99
            bound = world.bound
            plan = SeveralTests.plan(self, "A", "B", numbers=dict.fromkeys("AB", {("external", "MT5"): "777"}))
            if alias:
                del plan[3]
                world.app._close_account_aliases = {"A｜場外": ["B｜場外"]}
            with patch.object(gui, "_bound_broker_main", lambda app, platform, role, **k: (
                    NS(name="shared", handle=1) if role == "external" else bound(app, platform, role))):
                text = "\n".join(world.run(*plan))
            self.assertEqual(world.open, dict(Ainternal=0, Binternal=1, shared=2))
            self.assertNotIn("Binternal", world.pressed)
            self.assertIn("B｜兩邊都沒有平倉", close_both.compact_close_results(text))

    def shared_plans(self, **positions):
        world = World(self, **positions)
        bound = world.bound
        patcher = patch.object(gui, "_bound_broker_main", lambda app, platform, role, **k: (
            NS(name="shared", handle=1) if role == "external" else bound(app, platform, role)))
        patcher.start()
        self.addCleanup(patcher.stop)
        return world, SeveralTests.plan(self, "A", "B", numbers=dict.fromkeys("AB", {("external", "MT5"): "777"}))

    def test_a_plan_with_only_its_shared_side_left_is_told_and_tried_again(self):
        """A's 場內 hit its 止損; B's 場內 cannot be closed, so the shared 場外 stays."""
        world, plan = self.shared_plans(Ainternal=0, Binternal=1, shared=2)
        world.trouble[("cover", "Binternal")] = 3
        world.run(*plan)
        self.assertEqual(set(world.open.values()), {0})
        self.assertEqual(world.half, ["B｜場內 cTrader 還沒平（cover 壞了），正在再試，請看一下平台。"])
        world, plan = self.shared_plans(Ainternal=0, Binternal=1, shared=2)
        world.trouble[("cover", "Binternal")] = 99
        text = "\n".join(world.run(*plan))
        self.assertEqual((world.pressed, world.open), ([], dict(Ainternal=0, Binternal=1, shared=2)))
        self.assertEqual(len(world.half), 1)
        self.assertEqual(close_both.close_result_title(text, "兩邊平倉結果"), "還有一邊沒確認平掉")
        self.assertEqual(close_both.compact_close_results(text).splitlines(),
                         ["A｜場內無持倉，已略過；場外沒有平倉（B的場內平不掉）", "B｜兩邊都沒有平倉：場內cover 壞了"])

    def test_a_shared_account_listed_twice_does_not_hold_up_itself(self):
        """休市平倉 lists it once per 方案; its check fails at first."""
        world, plan = self.shared_plans(Ainternal=0, Binternal=1, shared=2)
        world.trouble[("cover", "shared")] = 4
        results = world.run(*plan)
        self.assertEqual(set(world.open.values()), {0})
        self.assertEqual([name for name, _ in world.closed].count("shared"), 1)
        self.assertEqual(len(world.half), 1)
        self.assertNotIn("review", [close_both.close_result_status(line) for line in results])
        world, plan = self.shared_plans(Ainternal=0, Binternal=1, shared=2)
        world.trouble[("cover", "shared")] = 99
        self.assertEqual(len(world.run(*plan)), 4)
        self.assertEqual(world.open, dict(Ainternal=0, Binternal=1, shared=2))
        self.assertEqual(len(world.half), 1)

    def test_not_readable_after_it_was_tried_again_waits_too(self):
        world = World(self, internal=2, external=2)
        real, caption, tries = world.click, world.caption, []

        def click(x, y):
            real(x, y)
            if (x, y) != (5, 5) and world.front == "internal":
                tries.append(world.now)
                world.open["internal"] = 1

        def seen(window):
            rect, text = caption(window)
            dark = window.name == "internal" and len(tries) > 1 and world.now < tries[1] + 25
            return (None, "") if dark else (rect, text)
        with patch("pyautogui.click", click), patch.object(close_both, "ctrader_close_all_state", seen):
            world.run(IN, OUT)
        self.assertEqual(world.open, dict(internal=1, external=2))
        self.assertNotIn("external", world.pressed)

    def test_pressed_and_not_readable_the_other_side_waits(self):
        """Nothing readable for 25 s after the press; then it is seen open."""
        for blind, left in ((25, dict(internal=1, external=1)), (999, dict(internal=1, external=0))):
            world = World(self, internal=1, external=1)
            world.trouble[("refused", "internal")] = True
            real = world.caption

            def caption(window):
                rect, text = real(window)
                unreadable = window.name == "internal" and world.closed and world.now < blind
                return (None, "") if unreadable else (rect, text)
            with patch.object(close_both, "ctrader_close_all_state", caption):
                results = world.run(IN, OUT)
            self.assertEqual(world.open, left)
            self.assertEqual(world.half, ["場內 cTrader 按了平倉但讀不到有沒有平掉，另一邊先等它的結果；請看一下平台。"])
            if blind == 999:        # pressed, never readable: the other one follows, and it says so
                self.assertIn("已按", results[0])
                self.assertGreater(world.now, 40)

    def test_an_empty_list_for_a_moment_is_not_no_position(self):
        world = World(self, internal=1, external=1)
        world.trouble[("refused", "external")] = True
        real, looks = world.caption, []

        def caption(window):
            rect, text = real(window)
            looks.append(1)
            return rect, "Nothing to close" if len(looks) == 1 else text
        with patch.object(close_both, "ctrader_close_all_state", caption):
            world.run(IN, OUT)
        self.assertEqual([name for name, _ in world.closed][:2], ["internal", "external"])

    def test_the_mouse_lock_is_taken_anew_before_its_limit(self):
        world = World(self, Ainternal=1, Aexternal=1, Binternal=1, Bexternal=1)
        locks, sleep = [], world.sleep
        shared = dict.fromkeys("AB", {("external", "MT5"): "777"})

        class Lock:
            def __init__(self, *_): pass
            def __enter__(self): locks.append([world.now, None])
            def __exit__(self, *_): locks[-1][1] = world.now
        real = world.click

        def click(x, y):
            real(x, y)
            if (x, y) != (5, 5):
                world.now += 70         # each side takes this long
        with patch("trading_helper.mouse_guard.PhysicalMouseGuard", Lock), patch("pyautogui.click", click), \
                patch.object(close_both.time, "sleep", sleep):
            world.run(*SeveralTests.plan(self, "A", "B", numbers=shared))
        self.assertEqual(set(world.open.values()), {0})
        self.assertLess(max(end - start for start, end in locks), 180)

    def test_looking_never_presses_or_brings_anything_up(self):
        world = World(self, internal=1, external=0)
        for entry, state in ((IN, "open"), (OUT, "closed")):
            self.assertEqual(gui.TradingHelperApp._close_one_side(world.app, entry, look=True), state)
        world.windows.focus.assert_not_called()
        self.assertEqual(world.pressed, [])


class SeveralTests(unittest.TestCase):
    def plan(self, *names, numbers=None):
        numbers, plan = numbers or {}, []
        for name in names:
            data = World.data(name)
            for (role, platform), number in numbers.get(name, {}).items():
                data["platforms"][platform]["account_number"][role] = number
            context = NS(store=NS(data=data), windows=None, profiles=NS(active_name=name))
            plan += [("internal", f"{name}｜場內", "cTrader", {}, context),
                     ("external", f"{name}｜場外", "MT5", {"position_order_row": {"x": 1}}, context)]
        return plan

    def test_one_plan_that_cannot_does_not_hold_up_the_others(self):
        world = World(self, Ainternal=1, Aexternal=1, Binternal=1, Bexternal=1)
        world.trouble[("cover", "Aexternal")] = 99
        results = world.run(*self.plan("A", "B"))
        self.assertEqual(world.open, dict(Ainternal=1, Aexternal=1, Binternal=0, Bexternal=0))
        self.assertEqual([line.split("｜")[0] for line in results], ["A", "A", "B", "B"])
        text = "\n".join(results)
        self.assertEqual(close_both.close_result_title(text, "兩邊平倉結果"), "兩邊平倉結果")
        self.assertEqual(close_both.compact_close_results(text).splitlines(),
                         ["A｜兩邊都沒有平倉：場外cover 壞了", "B｜場內已平倉；場外已平倉"])

    def test_plans_on_one_account_stand_together(self):
        """Closing the shared 場外 for B would leave A's 場內 alone."""
        shared = {("external", "MT5"): "777"}
        world = World(self, Ainternal=1, Aexternal=1, Binternal=1, Bexternal=1)
        world.trouble[("cover", "Ainternal")] = 99
        results = world.run(*self.plan("A", "B", numbers=dict(A=shared, B=shared)))
        self.assertEqual(world.pressed, [])
        self.assertEqual(set(world.open.values()), {1})
        text = "\n".join(results)
        self.assertIn("B｜場內 cTrader：沒有平倉，因為A的場內平不掉", text)
        self.assertEqual(close_both.compact_close_results(text).splitlines(),
                         ["A｜兩邊都沒有平倉：場內cover 壞了", "B｜兩邊都沒有平倉：A的場內平不掉"])
        self.assertEqual(close_both.format_close_results(text).count("\n\n"), 2)

    def test_the_chosen_plans_share_an_account(self):
        plan = self.plan("A", "B", "C")
        del plan[3]                                         # B｜場外 is A｜場外
        groups = close_both.close_groups(plan, None, {"A｜場外": ["B｜場外"]})
        self.assertEqual([[entry[1] for entry in group] for group in groups],
                         [["A｜場內", "A｜場外", "B｜場內"], ["C｜場內", "C｜場外"]])


class ScreenTests(unittest.TestCase):
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = ui.CompactFollowUpControlsTests.setUp
    tearDown = ui.CompactFollowUpControlsTests.tearDown

    def test_neither_closed_is_the_title_on_the_computer_and_the_phone(self):
        text = ("場內 cTrader：沒有平倉，因為場外平不掉（要平就兩邊一起平）。\n"
                "場外 MT5：沒有完成——交易平台要點的位置被「LINE」擋住，等了 15 秒還在；已停止，這一下沒有點。")
        for rest, title in ((False, "兩邊都沒有平倉"), (True, "休市前平倉：兩邊都沒有平倉")):
            self.w._close_both_rest = rest
            with patch.object(self.w, "_push_trade_message") as push, patch.object(self.w, "_balance_after_close_both") as balance:
                self.w._show_close_both_result(text)
            box = self.w._close_result_batch["box"]
            self.assertEqual(box.windowTitle(), title)
            self.assertIn("兩邊都沒有平倉：場外被「LINE」擋住", box._primary_text.text())
            self.assertEqual(push.call_args.args[0], title)
            balance.assert_not_called()
            box.close()

    def test_half_closed_reaches_the_phone_at_once(self):
        with patch.object(self.w, "_push_trade_message") as push, patch.object(self.w, "_flash_with_phone") as flash:
            self.w.signals.close_half.emit("場外 MT5 還沒平（被「LINE」擋住），正在再試，請看一下平台。")
        push.assert_called_once()
        self.assertEqual(push.call_args.args[0], "還有一邊沒平掉")
        flash.assert_called_once()

    def test_rest_close_goes_through_the_same_rule(self):
        started = []
        plan = [("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {})]
        with patch.object(self.w, "_close_both_sides_plan", return_value=(plan, [])), \
                patch.object(self.w, "_rest_close_schemes", return_value=[("X", {})]), \
                patch.object(self.w, "_start", side_effect=lambda name, task: started.append(task)), \
                patch.object(self.w, "_run_close_both_sides") as run:
            self.w.run_rest_close(["X"])
            started[0]()
        self.assertEqual([entry[1] for entry in run.call_args.args[0]], ["X｜場內", "X｜場外"])


if __name__ == "__main__":
    unittest.main()
