"""側邊：第二個目前持倉視窗、方案清單的小視窗圖示、大小；快訊位置；卡住紀錄."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as fixtures
from trading_helper import crash_log, gui
from trading_helper.live_pnl import LivePnlMonitor, SideTargets, model

A, B, C = "方案A", "方案B", "方案C"


def state(pnl=-4.8):
    return model(mt5_role="external", mt5_pnl=pnl, mt5=SideTargets(tp=90, sl=-800),
                 other=SideTargets(tp=3000, sl=-300), price=3720, mt5_sl_price=3798, mt5_tp_price=3714,
                 entry_price=3722)


class TwoWindowsTests(unittest.TestCase):
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.CompactFollowUpControlsTests.setUp(self)
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        self.p = self.w.side_panel
        self.w.side_live_two.setChecked(False)        # each test opens what it needs
        self.cards = {}
        cards = patch.object(self.w, "_after_close_cards", side_effect=lambda: self.cards)
        cards.start()
        self.addCleanup(cards.stop)

    def live(self, shown=A, choices=(A, B), **states):
        """What the read loop reports."""
        self.w._live_prefer = shown
        raw = {"profile": shown, "choices": list(choices), "state": state(),
               "states": {name: state(1.0) for name in choices if name != shown}}
        raw["states"].update(states)
        self.w._on_live_raw(raw)
        self.qtapp.processEvents()

    def icon_event(self, kind, name, *, icon=True):
        combo = self.p.live_profile
        combo.showPopup()
        self.qtapp.processEvents()
        view = combo.view()
        rect = view.visualRect(combo.model().index(combo.findText(name), 0))
        point = QPointF(rect.right() - 12 if icon else rect.left() + 10, rect.center().y())
        event = QMouseEvent(kind, point, view.viewport().mapToGlobal(point), Qt.LeftButton,
                            Qt.LeftButton, Qt.NoModifier)
        return combo.eventFilter(view.viewport(), event)

    def test_icon_opens_and_closes_that_profiles_own_window(self):
        self.live()
        self.assertEqual(self.p.extra_live, {})
        self.assertTrue(self.icon_event(QEvent.MouseButtonPress, B))
        self.assertTrue(self.icon_event(QEvent.MouseButtonRelease, B))
        self.assertEqual(list(self.p.extra_live), [B])
        self.assertEqual(self.w.live_pnl_payload["profile"], A)     # never switched
        self.assertEqual(self.w._live_extra, [B])
        self.assertIn(B, self.p.live_profile.small_windows)
        self.icon_event(QEvent.MouseButtonRelease, B)
        self.assertEqual(self.p.extra_live, {})
        self.assertEqual(self.w._live_extra, [])

    def test_the_name_still_chooses_the_profile(self):
        self.live()
        self.assertFalse(self.icon_event(QEvent.MouseButtonPress, B, icon=False))
        self.assertEqual(self.p.extra_live, {})

    def test_window_shows_its_own_position_and_x_closes_it(self):
        self.live()
        self.p.open_extra_live(B)
        window = self.p.extra_live[B]
        self.assertTrue(window.isVisible())
        self.assertEqual(window.name.currentText(), B)
        self.live(**{B: state(62.4)})
        self.assertEqual(window.bar.state["external"]["pnl"], 62.4)
        self.assertEqual(self.p.live_bar.state["external"]["pnl"], -4.8)
        window.close_button.click()
        self.assertEqual(self.p.extra_live, {})
        self.live()                                   # stays closed
        self.assertEqual(self.p.extra_live, {})

    def test_second_position_opens_its_window_once_and_the_setting_stops_it(self):
        self.w.side_live_two.setChecked(True)
        self.live(choices=(A,))
        self.assertEqual(self.p.extra_live, {})
        self.live()
        # The newest position is the one 目前持倉 shows; the other gets its own.
        self.assertEqual(self.w.live_pnl_payload["profile"], B)
        self.assertEqual(list(self.p.extra_live), [A])
        self.p.close_extra_live(A)
        self.live()
        self.assertEqual(self.p.extra_live, {})       # × is respected
        self.w.side_live_two.setChecked(False)
        self.assertIs(self.w._shared_setting("side_live_two"), False)
        self.live(choices=(A,))
        self.live()
        self.assertEqual(self.p.extra_live, {})

    def test_unticking_closes_and_ticking_opens(self):
        self.live()
        self.p.live_button.setChecked(True)
        self.w.side_live_two.setChecked(True)
        self.assertEqual(list(self.p.extra_live), [B])
        self.w.side_live_two.setChecked(False)
        self.assertEqual(self.p.extra_live, {})
        self.w.side_live_two.setChecked(True)
        self.assertEqual(list(self.p.extra_live), [B])

    def test_switching_the_shown_profile_swaps_the_two(self):
        self.live()
        self.p.open_extra_live(B)
        window = self.p.extra_live[B]
        self.live(shown=B)
        self.assertEqual(list(self.p.extra_live), [A])
        self.assertIs(self.p.extra_live[A], window)
        self.assertEqual(window.name.currentText(), A)

    def one_side(self, name, entry=26445.0, symbol="NAS100"):
        """A one-side (cTrader) position of `name`; returns the quote to change."""
        quote = {"t": 0, "bid": entry + 5, "ask": entry + 5.4, "symbol": symbol}
        single = self.w.single_live
        single.targets[name] = {
            "profile": name, "role": "internal", "platform": "cTrader", "ticket": "T", "long": True,
            "entry": entry, "size": 4.5, "sl_price": entry - 70, "tp_price": entry + 600,
            "sl_line": entry - 72, "tp_line": entry + 602, "tp_money": 2685.6, "sl_money": -320.0,
            "armed": True, "offset": 0.0, "symbol": symbol, "gap_checked": True}
        self.addCleanup(single.targets.pop, name, None)
        for what in (patch.object(single, "quote", side_effect=lambda: dict(quote)),
                     patch.object(single, "follow"), patch.object(single, "save")):
            what.start()
            self.addCleanup(what.stop)
        return quote

    def test_one_side_position_keeps_moving_after_switching_to_a_profile_with_a_position(self):
        """2026-12-12: 真金 (cTrader only) just entered, then 考試 (also open)
        chosen: 真金's amount stood still."""
        active = self.w.profiles.active_name
        quote = self.one_side(B)
        raw = {"profile": active, "choices": [active], "state": state()}
        self.w._live_prefer = B
        self.w._on_live_raw(dict(raw))
        self.assertEqual(self.w.live_pnl_payload["profile"], B)
        self.assertEqual(self.w.live_pnl_payload["state"]["external"]["pnl"], 22.5)
        self.p.open_extra_live(active)
        self.w._live_prefer = None                          # as after a 方案 switch
        self.w._on_live_raw(dict(raw))
        self.assertEqual(self.w.live_pnl_payload["profile"], active)   # follows the 方案 chosen
        self.assertEqual(self.w.live_pnl_payload["state"]["external"]["pnl"], -4.8)
        window = self.p.extra_live[B]                        # the two traded places
        for move, pnl in ((15, 67.5), (-3, -13.5)):
            quote["bid"] = 26445.0 + move
            self.w._on_live_raw(None, rerun=True)
            self.assertEqual(window.bar.state["external"]["pnl"], pnl)
            self.assertEqual(self.p.live_bar.state["external"]["pnl"], -4.8)

    def test_whatever_is_shown_is_what_is_read(self):
        """The open 方案 has no position, 目前持倉 shows B (one side) while
        MT5 reads C: B still moves, and MT5 is asked for the one shown."""
        quote = self.one_side(B)
        raw = {"profile": C, "choices": [C], "state": state()}
        self.w._live_prefer = B
        self.w._on_live_raw(dict(raw))
        self.w._live_prefer = None
        self.w._live_ctx = {"prefer": None}
        for move, pnl in ((15, 67.5), (-3, -13.5)):
            quote["bid"] = 26445.0 + move
            self.w._on_live_raw(dict(raw))
            self.assertEqual(self.w.live_pnl_payload["profile"], B)
            self.assertEqual(self.w.live_pnl_payload["state"]["external"]["pnl"], pnl)
        self.assertEqual(self.w._live_ctx["prefer"], B)
        self.assertEqual(self.w._live_models[C]["external"]["pnl"], -4.8)

    def test_another_products_quote_never_prices_a_position(self):
        from trading_helper.single_live import hit
        quote = self.one_side(B)
        quote.update(symbol="GER40", bid=26445.0 + 650, ask=26445.0 + 651)
        target = self.w.single_live.targets[B]
        self.assertIsNone(hit(target, quote))
        self.w._on_live_raw({"profile": B, "choices": [], "state": None})
        self.assertTrue(self.w.live_pnl_payload["state"]["no_quote"])
        quote.update(symbol="USTEC")                        # the same index at another broker
        self.assertEqual(hit(target, quote), "tp")

    def reopened(self):
        """The helper just started: parked panel, nothing read yet."""
        self.w.side_live_two.setChecked(True)
        self.p.live_button.setChecked(False)
        self.p._auto_live_done, self.p._live_seen_profiles = False, None
        self.w._live_prev_choices = None
        self.p.set_collapsed(True)
        self.qtapp.processEvents()

    def assert_all_open(self, shown, *others):
        self.assertTrue(self.p.collapsed)                     # the panel itself stays parked
        self.assertTrue(self.p.live_flyout.isVisible())
        self.assertEqual(self.w.live_pnl_payload["profile"], shown)
        self.assertEqual(sorted(self.p.extra_live), sorted(others))
        for name in others:
            window = self.p.extra_live[name]
            self.assertTrue(window.isVisible())
            self.assertIsNotNone(window.bar.state)
            self.assertFalse(window.geometry().intersects(self.p.live_flyout.geometry()))

    def test_reopened_with_positions_open_every_one_shows(self):
        self.reopened()
        self.live()
        self.assert_all_open(A, B)
        self.p.live_button.setChecked(False)                  # folded by hand: stays folded
        self.p.close_extra_live(B)
        self.live()
        self.assertFalse(self.p.live_flyout.isVisible())
        self.assertEqual(self.p.extra_live, {})

    def test_reopened_the_second_one_is_found_later(self):
        """真金 (cTrader) is remembered; 考試 shows up with the first MT5 read."""
        self.reopened()
        self.one_side(B)
        self.w._on_live_raw(None, rerun=True)
        self.qtapp.processEvents()
        self.assert_all_open(B)
        self.w._on_live_raw({"profile": B, "choices": [], "state": None})
        self.w._on_live_raw({"profile": A, "choices": [A], "state": state()})
        self.qtapp.processEvents()
        self.assert_all_open(A, B)

    def test_reopened_and_busy_for_minutes_still_opens_all(self):
        """Nothing opens while a platform is operated; the 方案 shown changes
        meanwhile, and both still open afterwards."""
        self.reopened()
        self.w._active_tasks = 1
        self.live()
        self.assertFalse(self.p.live_flyout.isVisible())
        self.live(shown=B)
        self.w._active_tasks = 0
        self.live(shown=B)
        self.assert_all_open(B, A)

    def test_reopened_while_the_open_profile_shows_its_closed_card(self):
        self.reopened()
        self.cards[A] = {"profile": A, "ticket": "1", "outcome": "tp", "side": "external"}
        with patch.object(self.w, "_remove_after_close_card"), \
                patch.object(self.w, "_other_positions_open", return_value=False):
            self.live(shown=A, choices=(B,), **{B: state()})
        self.assertIsNone(self.w.live_pnl_payload["state"])
        self.assert_all_open(A, B)

    def test_position_gone_closes_its_window(self):
        self.live()
        self.p.open_extra_live(B)
        self.live(choices=(A,))
        self.assertEqual(self.p.extra_live, {})
        self.assertEqual(self.w._live_extra, [])

    def test_closed_card_is_shown_until_it_goes(self):
        self.live()
        self.p.open_extra_live(B)
        window = self.p.extra_live[B]
        self.cards = {B: dict(profile=B, ticket=1, outcome="tp", side="internal")}
        with patch.object(self.w, "_other_positions_open", return_value=False):
            self.live(choices=(A,))
            self.assertIsNone(window.bar.state)
            self.assertEqual(window.bar.closed["profile"], B)
            self.cards = {}
            self.live(choices=(A,))
        self.assertEqual(self.p.extra_live, {})

    def test_docked_windows_never_overlap_and_stay_left_of_the_panel(self):
        self.live(choices=(A, B, C))
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(B)
        for size in ("large", "small", "medium"):
            if size == "small":
                self.p.open_extra_live(C)          # three large ones never fit the 800 px test screen
            self.w.side_live_size_buttons[size].click()
            self.qtapp.processEvents()
            windows = [self.p.live_flyout, *self.p.extra_live.values()]
            for i, one in enumerate(windows):
                self.assertLess(one.geometry().right(), self.p.x())
                for other in windows[i + 1:]:
                    self.assertFalse(one.geometry().intersects(other.geometry()), size)
        rects = gui.beside_panel_obstacles(self.p)
        for window in self.p.extra_live.values():
            self.assertIn(window.frameGeometry(), rects)

    def test_dragged_window_stays_and_double_click_returns(self):
        self.live()
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(B)
        window = self.p.extra_live[B]
        home = window.pos()

        def mouse(kind, at):
            return QMouseEvent(kind, QPointF(5, 5), QPointF(at), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        start = home + QPoint(5, 5)
        window.mousePressEvent(mouse(QEvent.MouseButtonPress, start))
        window.mouseMoveEvent(mouse(QEvent.MouseMove, start - QPoint(200, -60)))
        window.mouseReleaseEvent(mouse(QEvent.MouseButtonRelease, start - QPoint(200, -60)))
        moved = window.pos()
        self.assertNotEqual(moved, home)
        self.p.layout_beside()
        self.live()
        self.assertEqual(window.pos(), moved)
        window.mouseDoubleClickEvent(mouse(QEvent.MouseButtonDblClick, start))
        self.assertEqual(window.pos(), home)

    def test_folded_main_window_leaves_the_other_one_following_the_panel(self):
        self.live()
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(B)
        self.p.live_button.setChecked(False)
        window = self.p.extra_live[B]
        self.assertTrue(window.isVisible())
        self.p._y += 40
        self.p.dock()
        self.assertEqual(window.y(), self.p.y())
        self.p.set_collapsed(True)
        self.qtapp.processEvents()
        self.assertTrue(window.isVisible())
        self.assertLess(window.geometry().right(), self.p.x())

    def twice_on_the_ball(self):
        """As Windows sends it: press, release, DOUBLE-CLICK, release."""
        self.p.set_collapsed(True)
        ball = self.p.handle
        at = QPointF(ball.rect().center())
        for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton),
                              (QEvent.MouseButtonDblClick, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            QApplication.sendEvent(ball, QMouseEvent(kind, at, QPointF(ball.mapToGlobal(at.toPoint())),
                                                     Qt.LeftButton, buttons, Qt.NoModifier))
        self.qtapp.processEvents()
        self.assertFalse(self.p._click_timer.isActive())
        self.assertTrue(self.p.collapsed)             # the panel itself stays parked

    def click_icon(self):
        self.p.live_button.click()
        self.qtapp.processEvents()

    def open_now(self):
        """The 方案 whose 目前持倉 is on the screen, 目前持倉 itself first."""
        main = [self.w.live_pnl_payload["profile"]] if self.p.live_flyout.isVisible() else []
        return main + [name for name, window in self.p.extra_live.items() if window.isVisible()]

    def test_twice_on_the_ball_puts_all_away_and_brings_the_same_back(self):
        self.live(choices=(A, B, C))
        for press in (self.twice_on_the_ball, self.click_icon):
            for others in ((B,), (), (C, B)):
                with self.subTest(press=press.__name__, others=others):
                    self.p.live_button.setChecked(True)
                    for name in others:
                        self.p.open_extra_live(name)
                    for _ in range(2):
                        press()
                        self.assertEqual((self.open_now(), self.p.extra_live, self.w._live_extra), ([], {}, []))
                        self.live(choices=(A, B, C))          # prices go on: nothing opens by itself
                        self.assertEqual(self.open_now(), [])
                        press()
                        self.assertEqual(self.open_now(), [A, *others])
                        self.assertEqual(self.w._live_extra, list(others))
                        self.assertTrue(self.p.live_button.isChecked())
                    for name in others:
                        self.p.close_extra_live(name)

    def test_twice_on_the_ball_with_only_the_other_window_open(self):
        self.live()
        self.p.open_extra_live(B)
        self.p.live_collapse.click()
        self.assertEqual(self.open_now(), [B])
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [])
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [B])
        self.assertFalse(self.p.live_button.isChecked())

    def test_brought_back_after_the_positions_changed(self):
        cases = (
            # (目前持倉 open, others, then shown, then choices, what comes back)
            (True, (B,), A, (A,), [A]),               # the other one is closed
            (True, (B,), B, (A, B), [B, A]),          # 目前持倉 shows the other one now
            (True, (), B, (A, B), [B]),               # one stays one
            (True, (B,), B, (B,), [B]),
            (False, (B,), A, (A,), [A]),              # never two clicks for nothing
            (False, (B,), B, (A, B), [B]),
            (True, (B,), C, (A, B, C), [C, B]),
        )
        for main, others, shown, choices, back in cases:
            with self.subTest(main=main, others=others, shown=shown, choices=choices):
                self.live(choices=(A, B, C))
                self.live(choices=(A, B, C))      # (a new position is shown first, then the chosen one)
                self.p.live_button.setChecked(main)
                for name in others:
                    self.p.open_extra_live(name)
                self.twice_on_the_ball()
                self.live(shown=shown, choices=choices)
                self.assertEqual(self.open_now(), [])
                self.twice_on_the_ball()
                self.assertEqual(self.open_now(), back)
                self.twice_on_the_ball()
                self.p.live_button.setChecked(True)
                self.p.live_button.setChecked(False)

    def test_what_was_closed_by_hand_since_does_not_come_back(self):
        self.live()
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(B)
        self.twice_on_the_ball()
        self.twice_on_the_ball()
        self.p.extra_live[B].close_button.click()
        self.p.live_collapse.click()
        self.assertEqual(self.open_now(), [])
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [A])

    def test_setting_changed_while_put_away(self):
        self.w.side_live_two.setChecked(True)
        self.live()
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(A if self.w.live_pnl_payload["profile"] == B else B)
        self.twice_on_the_ball()
        self.w.side_live_two.setChecked(False)
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [self.w.live_pnl_payload["profile"]])

    def test_new_position_while_put_away_opens_as_before(self):
        self.w.side_live_two.setChecked(True)
        self.live(choices=(A,))
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [])
        self.live()
        self.assertEqual(sorted(self.open_now()), [A, B])
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [])
        self.twice_on_the_ball()
        self.assertEqual(sorted(self.open_now()), [A, B])

    def test_put_away_stays_away_when_the_panel_hides_for_an_operation(self):
        self.live()
        self.p.live_button.setChecked(True)
        self.p.open_extra_live(B)
        self.twice_on_the_ball()
        self.p.hide()
        self.p.show()
        self.qtapp.processEvents()
        self.assertEqual(self.open_now(), [])
        self.twice_on_the_ball()
        self.assertEqual(self.open_now(), [A, B])

    def test_hidden_with_the_panel_and_back(self):
        self.live()
        self.p.open_extra_live(B)
        window = self.p.extra_live[B]
        self.p.hide()
        self.assertFalse(window.isVisible())
        self.p.show()
        self.assertTrue(window.isVisible())

    def test_size_is_kept_and_only_the_live_windows_change(self):
        width = self.p.width()
        self.assertEqual(self.p.live_parts.width(), 360)
        self.assertEqual(self.p._live_flyout_height(), self.p.LIVE_FLYOUT_HEIGHT)
        self.w.side_live_size_buttons["large"].click()
        self.assertEqual(self.w._shared_setting("side_live_size"), "large")
        self.assertEqual(self.p.live_flyout.width(), 450)
        self.assertEqual(self.p.live_bar.scale, 1.25)
        self.assertEqual(self.w.live_pnl_bar.scale, 1.0)     # main screen untouched
        self.assertEqual(self.p.width(), width)
        self.p.live_bar.grab()
        self.w.side_live_size_buttons["medium"].click()
        self.assertEqual(self.p.live_flyout.width(), 360)

    def test_icon_is_the_colour_of_the_names_open_or_not(self):
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem
        from trading_helper.compact_controls import LIST_TEXT
        self.live()
        combo = self.p.live_profile
        delegate = combo.view().itemDelegate()

        def brightest():
            option = QStyleOptionViewItem()
            option.rect = QRect(0, 0, 160, 24)
            image = QImage(160, 24, QImage.Format_RGB32)
            image.fill(QColor("#17151e"))
            painter = QPainter(image)
            delegate.paint(painter, option, combo.model().index(combo.findText(B), 0))
            painter.end()
            return max((image.pixelColor(x, y) for x in range(134, 158) for y in range(4, 20)),
                       key=QColor.lightness)
        for opened in ((), (B,)):
            combo.small_windows = frozenset(opened)
            self.assertEqual(brightest().name(), LIST_TEXT)

    def test_main_list_has_no_icon(self):
        self.assertFalse(self.w.live_pnl_profile.offers_small_window)
        self.assertTrue(self.p.live_profile.offers_small_window)


class ReadLoopTests(unittest.TestCase):
    def monitor(self):
        monitor = object.__new__(LivePnlMonitor)
        monitor._connected = "T1"
        return monitor

    def test_same_terminal_every_read_other_terminal_once_a_second(self):
        monitor, reads = self.monitor(), []
        monitor._state = lambda mt, entry: reads.append(entry["profile"]) or entry["profile"]
        entries = [{"profile": A, "terminal": "T1"}, {"profile": B, "terminal": "T2"}]
        for now in (0.0, 0.1, 0.2, 1.1):
            got = monitor._extra_states(None, entries, [A, B], [A, B], now)
            self.assertEqual(got, {A: A, B: B})
        self.assertEqual(reads.count(A), 4)
        self.assertEqual(reads.count(B), 2)

    def test_a_failed_extra_read_never_stops_the_shown_one(self):
        monitor = self.monitor()

        def broken(mt, entry):
            raise RuntimeError("x")
        monitor._state = broken
        self.assertEqual(monitor._extra_states(None, [{"profile": A, "terminal": "T1"}], [A], [A], 0.0), {A: None})
        self.assertEqual(monitor._extra_states(None, [], [A], [A], 0.0), {})


class ToastTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_floating_notice_is_at_the_bottom_when_the_main_window_is_not_on_screen(self):
        area = self.w.screen().availableGeometry()
        with patch.object(gui, "_window_spot_visible", return_value=False):
            toast = gui.flash_toast(self.w, "成交", floating=True)
        self.assertEqual(toast.y(), area.bottom() - toast.height() - gui.SCREEN_TOAST_LIFT)
        with patch.object(gui, "_window_spot_visible", return_value=True):
            toast = gui.flash_toast(self.w, "成交", floating=True)
        self.assertLessEqual(abs(toast.y() - (self.w.y() + self.w.toast_top())), 1)

    def test_minimised_or_hidden_counts_as_not_on_screen(self):
        self.assertTrue(gui._window_spot_visible(self.w, 100))
        self.w.showMinimized()
        self.assertFalse(gui._window_spot_visible(self.w, 100))
        self.w.hide()
        self.assertFalse(gui._window_spot_visible(self.w, 100))

    def test_restored_window_is_painted_again(self):
        self.w.showMinimized()
        self.qtapp.processEvents()
        with patch.object(self.w, "_align_live_pnl") as align:
            self.w.showNormal()
            self.qtapp.processEvents()
            align.assert_called()


class StallWatchTests(unittest.TestCase):
    def test_one_entry_per_stall_with_where_it_was(self):
        now = [100.0]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gui-stall.log"
            watch = crash_log.StallWatch(path, threading.get_ident(), clock=lambda: now[0])
            for _ in range(8):
                now[0] += 0.5
                watch.check()
            self.assertEqual(path.read_text(encoding="utf-8").count("not answering"), 1)
            self.assertIn("test_one_entry_per_stall", path.read_text(encoding="utf-8"))
            watch.beat()
            watch.check()
            self.assertIn("answering again", path.read_text(encoding="utf-8"))

    def test_sleeping_computer_is_not_a_stall(self):
        now = [100.0]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gui-stall.log"
            watch = crash_log.StallWatch(path, threading.get_ident(), clock=lambda: now[0])
            now[0] += 3600
            watch.check()
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
