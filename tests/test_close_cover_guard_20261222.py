"""平倉: something lying over the button is waited for, never clicked
(2026-12-22; 填單 already did, 平倉 pressed at once)."""
from __future__ import annotations

import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from trading_helper import bulk_close_calibration as bulk
from trading_helper import close_both, gui, windows
from trading_helper.windows import AutomationError, EmergencyStopped, WindowController, WindowInfo

MAIN = WindowInfo(500, "Lark - cTrader", 0, 0, 1920, 1040)
QUESTION, MENU, LINE = 600, 700, 900
BUTTON, YES, ITEM = (100, 100, 200, 120), (300, 300, 340, 320), (10, 10, 50, 30)


class Screen:
    """Who lies at the point, look by look; the real wait runs on it."""

    def __init__(self, test, *covers, stop=None):
        self.now, self.covers, self.open, self.told, self.lifted, self.parked = 0.0, list(covers), {500, 600, 700}, [], [], 0
        self.stop, self.committed, self.done, self.clock, self.slow_looks = stop, False, [], 0.0, 0
        user32 = SimpleNamespace(IsWindow=lambda handle: True, IsWindowVisible=lambda handle: handle in self.open)
        self.controller = WindowController(self)
        self.controller.focus = lambda window: MAIN
        self.controller._window_pid = lambda handle: 7
        self.controller._cover_name = lambda root: "LINE"
        self.controller._cover_at = lambda x, y, handle, own: self.look(x, y, handle)
        self.controller._park_mouse = lambda window: setattr(self, "parked", self.parked + 1)
        self.controller.list_windows = lambda: []        # no window of MT5 was left open
        self.clear = self.controller.close_click_guard(self.told.append)
        for item in (patch.object(windows, "user32", user32), patch.object(windows, "note_window_touch"),
                     patch.object(windows, "_is_topmost", return_value=True),
                     patch.object(windows, "hold_on_top", self.lift),
                     patch.object(windows, "window_at", lambda x, y: self.at),
                     patch.object(windows.time, "sleep", self.sleep),
                     patch.object(windows.time, "monotonic", lambda: self.now),
                     patch.object(windows.time, "perf_counter", lambda: self.clock)):
            item.start()
            test.addCleanup(item.stop)

    at = 0                      # a window of the platform itself lying there
    def lift(self, handle, again=False):
        self.lifted.append(handle)
        self.at = handle

    def look(self, x, y, handle):
        self.done.append(("look", handle))
        if self.slow_looks:
            self.slow_looks -= 1
            self.clock += 0.03
        return self.covers.pop(0) if self.covers else 0

    def sleep(self, seconds):
        self.now += seconds

    # the emergency stop
    def guard(self):
        if self.stop is not None and self.now >= self.stop and not self.committed:
            raise EmergencyStopped("stopped")

    def commit(self):
        self.guard()
        self.committed = True
        self.done.append(("commit", None))

    def click(self, x, y):
        self.done.append(("click", (x, y)))

    @property
    def clicks(self):
        return [what for kind, what in self.done if kind == "click"]


class CTraderTests(unittest.TestCase):
    def close(self, screen, states=None, question=True, **options):
        states = iter(states or [(BUTTON, "Close 1")] * 9)
        found = {"yes": YES, "cancel": None, "window": QUESTION} if question else None
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda window: next(states)), \
                patch.object(close_both, "find_ctrader_confirmation", return_value=found), \
                patch.object(close_both, "hold_on_top"):
            return close_both.close_ctrader(screen.controller, MAIN, {}, list, lambda handle: 7, screen, screen.click,
                                            clear=screen.clear, confirm_later=[], **options)

    def test_nothing_in_the_way_costs_nothing(self):
        screen = Screen(self)
        self.assertEqual(self.close(screen), close_both.CONFIRM_PENDING)
        self.assertEqual(screen.done, [("look", 500), ("commit", None), ("click", (150, 110)),
                                       ("look", 600), ("commit", None), ("click", (320, 310))])
        self.assertEqual((screen.told, screen.parked), ([], 0))

    def test_a_slow_look_is_old_news_and_is_repeated(self):
        screen = Screen(self)
        screen.slow_looks = 3
        self.close(screen)
        self.assertEqual(screen.done[:6], [("look", 500)] * 4 + [("commit", None), ("click", (150, 110))])

    def test_always_slow_still_closes(self):
        """A slow computer must never keep a position open."""
        screen = Screen(self)
        screen.slow_looks = 999
        self.close(screen)
        self.assertEqual(screen.clicks, [(150, 110), (320, 310)])

    def test_waits_until_it_is_gone_then_reads_again_and_clicks_once(self):
        screen, verify = Screen(self, *[LINE] * 6), Mock()
        self.close(screen, verify_account=verify)
        self.assertEqual(screen.clicks, [(150, 110), (320, 310)])
        self.assertEqual(screen.told, ["LINE", ""])
        self.assertEqual(verify.call_count, 4)      # before, focused, after the wait, before Yes

    def test_covered_all_the_time_nothing_is_clicked(self):
        screen = Screen(self, *[LINE] * 999)
        with self.assertRaises(AutomationError) as caught:
            self.close(screen)
        self.assertEqual((screen.clicks, screen.committed), ([], False))
        self.assertIn("被「LINE」擋住，等了 15 秒", str(caught.exception))
        self.assertAlmostEqual(screen.now, 15, delta=0.3)

    def test_again_and_again_covered_nothing_is_clicked(self):
        screen = Screen(self, *[LINE, 0] * 50)
        with self.assertRaises(AutomationError):
            self.close(screen)
        self.assertEqual((screen.clicks, screen.committed), ([], False))

    def test_closed_by_its_stop_loss_while_waiting_is_no_position(self):
        screen = Screen(self, LINE, LINE)
        text = self.close(screen, [(BUTTON, "Close 1")] * 2 + [(None, "Nothing to close")])
        self.assertIn("無持倉", text)
        self.assertEqual((screen.clicks, screen.committed), ([], False))

    def test_another_account_after_the_wait_is_not_closed(self):
        screen = Screen(self, LINE, LINE)
        with self.assertRaises(AutomationError):
            self.close(screen, verify_account=Mock(side_effect=[None, None, AutomationError("帳戶已變更")]))
        self.assertEqual((screen.clicks, screen.committed), ([], False))

    def test_a_stop_while_waiting_stops(self):
        screen = Screen(self, *[LINE] * 999, stop=2)
        with self.assertRaises(EmergencyStopped):
            self.close(screen)
        self.assertEqual((screen.clicks, screen.committed), ([], False))
        self.assertLess(screen.now, 2.3)

    def test_yes_covered_is_not_clicked_and_says_so(self):
        screen = Screen(self, 0, *[LINE] * 999)
        with self.assertRaises(AutomationError) as caught:
            self.close(screen)
        self.assertEqual(screen.clicks, [(150, 110)])
        self.assertIn("還沒按 Yes", str(caught.exception))

    def test_a_stop_while_yes_is_covered_stays_a_stop(self):
        """A countdown can be stopped until Yes: it must not turn into 沒有完成."""
        screen = Screen(self, 0, *[LINE] * 999, stop=3)
        with self.assertRaises(EmergencyStopped):
            self.close(screen, before_click=lambda: None)
        self.assertEqual((screen.clicks, screen.committed), ([(150, 110)], False))

    def test_question_closed_before_yes_is_not_clicked_through(self):
        screen = Screen(self)
        screen_open = screen.open
        with self.assertRaises(AutomationError) as caught:
            self.close(screen, before_click=lambda: screen_open.discard(QUESTION))
        self.assertEqual((screen.clicks, screen.committed), ([(150, 110)], False))
        self.assertIn("按下去之前就關掉了", str(caught.exception))

    def operating(self):
        token = windows._ON_TOP.set(windows._Held())
        self.addCleanup(windows._ON_TOP.reset, token)

    def test_only_the_question_is_lifted_not_the_window_below(self):
        screen = Screen(self, 0, LINE, LINE)
        self.operating()
        self.close(screen)
        self.assertEqual(screen.lifted, [QUESTION])
        self.assertEqual(screen.clicks, [(150, 110), (320, 310)])

    def test_another_cTrader_window_over_the_button_goes_below(self):
        screen = Screen(self)
        self.operating()
        screen.at = 501
        self.close(screen)
        self.assertEqual(screen.lifted, [500, QUESTION])
        self.assertEqual(screen.clicks, [(150, 110), (320, 310)])

    def test_button_in_a_window_of_its_own_is_still_closed(self):
        """A detached 持倉 panel stays above the main window: not refused."""
        screen = Screen(self)
        self.operating()
        with patch.object(windows, "window_at", return_value=501):
            self.close(screen)
        self.assertEqual(screen.clicks, [(150, 110), (320, 310)])

    def test_the_mouse_leaves_the_question_its_hint_closes(self):
        screen = Screen(self, 0, LINE)
        self.close(screen)
        self.assertEqual((screen.parked, screen.clicks), (1, [(150, 110), (320, 310)]))


class MT5Tests(unittest.TestCase):
    def close(self, screen, menu=MENU, keys=None, **options):
        def header(_main, _pid, click_at):          # its submenu did not open by itself
            click_at(20, 20)
        with patch.object(close_both, "open_mt5_context"), \
                patch.object(close_both, "hover_mt5_bulk_actions", side_effect=header), \
                patch.object(close_both, "find_mt5_menu_item", return_value=ITEM), \
                patch.object(close_both, "last_mt5_match_enabled", return_value=True), \
                patch.object(bulk, "mt5_menu_at", side_effect=menu if callable(menu) else lambda *_a: menu):
            return close_both.close_mt5(screen.controller, MAIN, {"position_order_row": {"x": 1}}, lambda handle: 7,
                                        screen, screen.click, (keys if keys is not None else []).append,
                                        clear=screen.clear, **options)

    def test_nothing_in_the_way(self):
        screen = Screen(self)
        self.close(screen)
        self.assertEqual(screen.done, [("look", 700), ("click", (20, 20)), ("look", 700),
                                       ("commit", None), ("click", (30, 20))])

    def test_waits_and_leaves_the_mouse_alone(self):
        """Moving it could close the open submenu."""
        screen = Screen(self, 0, LINE, LINE, LINE)
        self.close(screen)
        self.assertEqual((screen.clicks, screen.parked), ([(20, 20), (30, 20)], 0))

    def test_covered_all_the_time_nothing_is_closed_and_the_menu_goes(self):
        screen, keys = Screen(self, 0, *[LINE] * 999), []
        with self.assertRaises(AutomationError):
            self.close(screen, keys=keys)
        self.assertEqual((screen.clicks, screen.committed, keys), ([(20, 20)], False, ["esc"] * 3))

    def test_menu_closed_during_the_countdown_is_not_clicked_through(self):
        screen, answers, keys = Screen(self), iter([MENU, 0]), []
        with self.assertRaises(AutomationError) as caught:
            self.close(screen, menu=lambda *_a: next(answers), keys=keys, before_click=lambda: None)
        self.assertEqual((screen.clicks, screen.committed), ([(20, 20)], False))
        self.assertIn("這一下沒有點", str(caught.exception))


class MenuAtTests(unittest.TestCase):
    def at(self, hit, menus=(700, 701)):
        with patch.object(bulk, "mt5_menu_handles", return_value=list(menus)), \
                patch.object(bulk, "window_at", return_value=hit):
            return bulk.mt5_menu_at(MAIN, lambda handle: 7, -30000, -30000)     # no real window there

    def test_the_menu_the_click_reaches(self):
        self.assertEqual(self.at(701), 701)

    def test_only_the_submenu_closed_is_closed(self):
        """The first menu is still open, MT5 itself lies at the point."""
        self.assertEqual(self.at(500, menus=[700]), 0)

    def test_no_menu_at_all(self):
        self.assertEqual(self.at(500, menus=[]), 0)


class GuardTests(unittest.TestCase):
    def test_one_side_waits_15_seconds_altogether(self):
        screen = Screen(self, *[LINE] * 100, 0, *[LINE] * 999)
        self.assertTrue(screen.clear(MAIN, 5, 5))
        with self.assertRaises(AutomationError):
            screen.clear(MAIN, 5, 5)
        self.assertAlmostEqual(screen.now, 15, delta=0.4)

    def test_every_side_of_a_plan_gets_its_guard_and_says_who_is_in_the_way(self):
        seen, said = {}, []
        app = SimpleNamespace(
            emergency=SimpleNamespace(guard=lambda: None, committed=False), windows=MagicMock(), OPERATION_HINT="hint",
            store=SimpleNamespace(data={}), log=lambda *_: None, _close_account_aliases={},
            signals=SimpleNamespace(close_both_result=Mock(), operation_hint_text=SimpleNamespace(emit=said.append)))

        app._close_one_side = lambda *a, **k: gui.TradingHelperApp._close_one_side(app, *a, **k)
        def side(name):
            def close(*_args, clear=None, **_options):
                seen[name] = clear
                return name + "：無持倉，已略過。"
            return close
        plan = [("internal", "A｜場內", "cTrader", {}), ("external", "B｜場外", "MT5", {})]
        with patch.object(close_both, "close_ctrader", side("cTrader")), patch.object(close_both, "close_mt5", side("MT5")), \
                patch.object(gui, "_bound_broker_main", return_value="main"), patch.object(gui, "DemoUiBrokerPort", Mock()), \
                patch("trading_helper.mouse_guard.PhysicalMouseGuard"):
            gui.TradingHelperApp._run_close_both_sides(app, plan, [])
        self.assertIs(seen["cTrader"], app.windows.close_click_guard.return_value)
        self.assertIs(seen["MT5"], app.windows.close_click_guard.return_value)
        told = [call.args[0] for call in app.windows.close_click_guard.call_args_list]
        told[0]("LINE")
        told[0]("")
        app.emergency.committed = True
        told[1]("LINE")
        told[1]("")
        self.assertEqual(said, ["A｜場內 cTrader 的平倉按鈕被「LINE」擋住，等它讓開｜按 ESC 或右鍵停止", "hint",
                                "B｜場外 MT5 的平倉按鈕被「LINE」擋住，等它讓開", "正在平倉｜完成前不能停止"])

    def test_the_runner_clicks_nowhere_else(self):
        source = inspect.getsource(gui.TradingHelperApp._close_one_side)
        self.assertEqual((source.count("pyautogui.click"), source.count("clear=clear")), (2, 2))
        self.assertNotIn("click", inspect.getsource(gui.TradingHelperApp._run_close_both_sides).replace("before_click", ""))


if __name__ == "__main__":
    unittest.main()
