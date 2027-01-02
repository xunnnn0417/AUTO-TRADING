"""小動畫 (2027-01-01): tabs, buttons, ticks, 「沒有完成」 windows, the balance.

The work is done at once and the last picture is the one without motion; what
moves is only paint on top, and with motion off nothing of it exists.
"""
import contextlib
import dataclasses
import os
import tempfile
import time
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shiboken6
from PySide6.QtCore import QAbstractAnimation, QEvent, QPoint, QPointF, QRect, Qt, QVariantAnimation
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QVBoxLayout, QWidget

from trading_helper import gui, motion, mouse_guard, windows
from trading_helper.models import SideValues, TradeInstruction
from trading_helper.progress_ruler import AccountRuler, calculate_ruler_from_sheet, render_mobile_ruler
from trading_helper.ui_theme import install_checkmark_only_indicator

SHEET = {"運算區": {"B2": "50000", "F7": "46500.00", "F6": "2500.00", "B9": "55000.00",
                  "C20": "484.00", "B3": "50000", "B7": "0"},
         "主要計算區": {"E2": "-390.00", "F2": "484.00"}}
app = QApplication.instance() or QApplication([])


def ruler_state(balance, pnl, **cells):
    sheet = {tab: dict(values) for tab, values in SHEET.items()}
    sheet["運算區"].update(cells)
    return calculate_ruler_from_sheet(sheet, balance=D(balance), daily_pnl=D(pnl))[0]


def runs(root):
    return [run for run in root.findChildren(QAbstractAnimation)
            if run.state() != QAbstractAnimation.State.Stopped]


def covers(root):
    return [cover for cover in root.findChildren(motion._Cover) if not cover.gone]


def picture(widget):
    return widget.grab().toImage()


def pump(until, seconds=3.0):
    """Let the real clock run until until() is true; False = it never was."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(.003)
    return False


def drop_deleted():
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


class MotionCase(unittest.TestCase):
    """Nobody watches offscreen: say that somebody does."""

    def setUp(self):
        for item in (patch.object(motion, "system_allows", return_value=True),
                     patch.dict(windows._BUSY, count=0)):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(motion.allow, True)
        motion.allow(True)

    def at(self, root, ms):
        """Hold everything that runs under root at ms."""
        for run in runs(root):
            if run.state() == QAbstractAnimation.State.Running:
                run.pause()
            run.setCurrentTime(min(ms, run.duration() - 1))

    def to_end(self, root):
        for run in runs(root):
            if run.state() == QAbstractAnimation.State.Paused:
                run.resume()
        self.assertTrue(pump(lambda: not runs(root) and not covers(root)), "still running")
        drop_deleted()

    def show(self, widget):
        """(given back at the end of the test)"""
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.show()
        app.processEvents()
        return widget


class MainWindowCase(MotionCase):
    def setUp(self):
        super().setUp()
        network = patch("trading_helper.calendar_events.EconomicCalendar.refresh")
        network.start()
        self.addCleanup(network.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        config, profiles = gui.ConfigStore, gui.ProfileStore
        with patch.object(gui, "ConfigStore", side_effect=lambda: config(path=folder / "config.json")), \
             patch.object(gui, "ProfileStore", side_effect=lambda x: profiles(x, path=folder / "profiles.json")), \
             patch.object(gui.WindowController, "warm_ocr", return_value=None), \
             patch.object(gui.TradingHelperApp, "read_sheet", lambda _: None):
            self.w = gui.TradingHelperApp()
            self.w.internal_platform.setCurrentText("cTrader")
            self.w.external_platform.setCurrentText("MT5")
        self.w._set_shared_setting("balance_intro_seen", True)
        self.show(self.w)
        started = time.monotonic()  # it sizes itself after 80 ms, reads its sheet after 350 ms
        pump(lambda: time.monotonic() - started > .45)
        self.assertEqual((runs(self.w), covers(self.w)), ([], []))      # opening it plays nothing

    def button(self):
        """「填入兩邊」 with what it does replaced by a list of its clicks."""
        button, clicks = self.w.action_buttons["填入兩邊"], []
        button.clicked.disconnect()
        button.clicked.connect(lambda: clicks.append(time.monotonic()))
        button.setEnabled(True)
        app.processEvents()
        return button, clicks

    def feed(self, balance, pnl):
        self.w.instruction = TradeInstruction(
            source_row=2, status="", symbol="XAUUSD", sheet_direction="BUY",
            internal=SideValues(D(".4"), D("-6"), D("10")), external=SideValues(D(".3"), D("-8"), D("9")),
            estimated_price=D("4100"), point_size=D("0.01"), price_digits=2,
            internal_balance=D(balance), daily_pnl=D(pnl),
            original_sl_points=D("-6"), expected_sl_points=D("-6"))
        self.w._refresh_ruler()


class TabTests(MainWindowCase):
    def test_the_new_page_works_at_once_and_the_picture_goes_by_itself(self):
        w = self.w
        before = {b: b.geometry() for b in w.page_nav.values()}
        size = w.size()
        QTest.mouseClick(w.page_nav["編輯"], Qt.LeftButton)
        self.assertEqual(w.main_pages.currentIndex(), 1)
        self.assertTrue(w.edit_page.isVisible())
        self.assertFalse(w.trade_page.isVisible())
        self.assertEqual({type(c) for c in covers(w)}, {motion._OldPage, motion._TabLine})
        self.at(w, 0)
        # The old picture is on top, the mouse goes to what is under it.
        target = next(b for b in w.edit_page.findChildren(gui.QPushButton) if b.text() == "試算表設定")
        target.clicked.disconnect()
        clicks = []
        target.clicked.connect(lambda: clicks.append(1))
        point = target.mapTo(w, target.rect().center())
        self.assertIs(w.childAt(point), target)
        QTest.mouseClick(w.windowHandle(), Qt.LeftButton, Qt.NoModifier, point)
        self.assertEqual(clicks, [1])
        for cover in covers(w):
            self.assertTrue(cover.testAttribute(Qt.WA_TransparentForMouseEvents))
            self.assertEqual(cover.focusPolicy(), Qt.NoFocus)
        self.to_end(w)
        self.assertEqual(before, {b: b.geometry() for b in w.page_nav.values()})
        self.assertEqual(size, w.size())

    def test_the_last_picture_is_the_one_without_motion(self):
        def shown(name, other):
            """(with, without) motion"""
            self.w.switch_workspace(other)
            self.to_end(self.w)
            self.w.switch_workspace(name)
            self.assertTrue(covers(self.w))
            self.to_end(self.w)
            moved = picture(self.w)
            motion.allow(False)
            self.w.switch_workspace(other)
            self.w.switch_workspace(name)
            for _ in range(5):
                app.processEvents()
            self.assertEqual((runs(self.w), covers(self.w)), ([], []))
            motion.allow(True)
            return moved, picture(self.w)

        for name, other in (("編輯", "交易"), ("紀錄", "消息"), ("消息", "編輯"), ("交易", "紀錄")):
            with self.subTest(page=name):
                # (once more when 「持倉未確認」 came in between the two)
                pictures = next((p for p in (shown(name, other) for _ in range(3)) if p[0] == p[1]), None)
                self.assertIsNotNone(pictures)

    def test_the_line_goes_from_the_old_tab_to_the_new_one(self):
        w = self.w
        w.switch_workspace("消息")
        line = next(c for c in covers(w) if isinstance(c, motion._TabLine))
        seen = []
        for ms in range(0, 180, 20):
            self.at(w, ms)
            seen.append(line.left())
        self.assertEqual(seen[0], w.page_nav["交易"].x())
        self.assertEqual(seen, sorted(seen))
        self.at(w, 0)
        color = lambda name: picture(w).pixelColor(w.page_nav[name].geometry().center().x(),
                                                   w.page_nav[name].geometry().bottom()).name()
        self.assertEqual((color("交易"), color("消息")), ("#9e87ff", "#0a0a0d"))
        # Another tab on the way: one picture, one line, going on from where it is.
        self.at(w, 60)
        middle = line.left()
        w.switch_workspace("紀錄")
        self.assertEqual(sorted(type(c).__name__ for c in covers(w)), ["_OldPage", "_TabLine"])
        line = next(c for c in covers(w) if isinstance(c, motion._TabLine))
        self.assertAlmostEqual(line.begin, middle, delta=1)
        self.to_end(w)

    def test_the_same_tab_and_a_window_nobody_sees_play_nothing(self):
        w = self.w
        QTest.mouseClick(w.page_nav["交易"], Qt.LeftButton)
        self.assertEqual(covers(w), [])
        w.showMinimized()
        w.switch_workspace("紀錄")
        self.assertEqual((w.main_pages.currentIndex(), covers(w)), (2, []))
        w.hide()
        w.switch_workspace("編輯")
        self.assertEqual((w.main_pages.currentIndex(), covers(w), runs(w)), (1, [], []))

    def test_hidden_on_the_way_nothing_is_left(self):
        self.w.switch_workspace("紀錄")
        self.w.hide()
        drop_deleted()
        self.assertEqual((covers(self.w), runs(self.w)), ([], []))


class ButtonTests(MainWindowCase):
    def around(self, button):
        """(not the whole window: 「持倉未確認」 may come in meanwhile)"""
        place = QRect(button.mapTo(self.w, QPoint(0, 0)), button.size())
        return self.w.grab(place.adjusted(-40, -40, 40, 40)).toImage()

    def test_the_click_comes_with_the_release_not_after_the_motion(self):
        button, clicks = self.button()
        rest, place = self.around(button), button.geometry()
        QTest.mousePress(button, Qt.LeftButton)
        self.assertTrue(button.isDown())
        self.assertEqual(clicks, [])
        self.at(self.w, 79)
        self.assertAlmostEqual(button.graphicsEffect().size, .97, places=3)
        self.assertNotEqual(rest, self.around(button))
        QTest.mouseRelease(button, Qt.LeftButton)
        self.assertEqual(len(clicks), 1)            # nothing was waited for
        self.assertTrue(runs(self.w))
        self.assertEqual(button.geometry(), place)
        self.to_end(self.w)
        self.assertEqual(len(clicks), 1)
        self.assertIsNone(button.graphicsEffect())
        self.assertEqual(rest, self.around(button))

    def test_the_window_hidden_by_the_click_comes_back_clean(self):
        button, _clicks = self.button()
        rest = self.around(button)
        button.clicked.connect(self.w._hide_for_operation)
        self.addCleanup(self.w.operation_hint.hide)
        for wait in (0, 79):                        # a quick click and a slow one
            QTest.mousePress(button, Qt.LeftButton)
            if wait:
                self.assertTrue(pump(lambda: not runs(self.w)))
            QTest.mouseRelease(button, Qt.LeftButton)
            self.assertFalse(self.w.isVisible())
            self.assertIsNone(button.graphicsEffect())
            self.assertEqual((covers(self.w), runs(self.w)), ([], []))
            self.w._restore_after_operation()
            app.processEvents()
            drop_deleted()
            self.assertEqual((covers(self.w), runs(self.w)), ([], []))
            self.assertEqual(rest, self.around(button))

    def test_dragged_off_it_comes_up_without_a_ring(self):
        button, clicks = self.button()
        QTest.mousePress(button, Qt.LeftButton)
        self.assertTrue(pump(lambda: not runs(self.w)))
        self.assertIsNotNone(button.graphicsEffect())       # held down
        button.setDown(False)                               # (what dragging off does)
        rings = []
        self.assertTrue(pump(lambda: rings.extend(covers(self.w)) or button.graphicsEffect() is None))
        self.assertEqual((clicks, rings), ([], []))
        QTest.mouseRelease(button, Qt.LeftButton, Qt.NoModifier, QPoint(-30, -30))
        self.assertEqual((clicks, covers(self.w)), ([], []))

    def test_tabs_window_buttons_and_small_icons_stay_still(self):
        for button in (self.w.page_nav["交易"], self.w.chrome_maximize, self.w.read_balance_button):
            motion_free = patch.object(button.__class__, "mousePressEvent", lambda *_: None)
            with motion_free:
                QTest.mousePress(button, Qt.LeftButton)
                self.assertIsNone(button.graphicsEffect(), button.objectName())
                QTest.mouseRelease(button, Qt.LeftButton, Qt.NoModifier, QPoint(-30, -30))

    def test_a_button_that_opens_a_menu_does_not_stay_down(self):
        button = self.w.display_settings_button
        with patch.object(button.__class__, "mousePressEvent", lambda *_: None):    # its menu keeps the mouse
            QTest.mousePress(button, Qt.LeftButton)
        self.assertIsNotNone(button.graphicsEffect())
        self.to_end(self.w)
        self.assertIsNone(button.graphicsEffect())


class TickTests(MotionCase):
    def setUp(self):
        super().setUp()
        holder = QWidget()
        holder.setStyleSheet("QWidget {background:#08080b;color:#eee;} QCheckBox::indicator {width:16px;height:16px;}")
        self.box = QCheckBox("自動進場", holder)
        QVBoxLayout(holder).addWidget(self.box)
        install_checkmark_only_indicator(self.box)
        self.holder = self.show(holder)

    def click(self):
        QTest.mouseClick(self.box, Qt.LeftButton, Qt.NoModifier, QPoint(8, self.box.height() // 2))

    def lit(self):
        image = picture(self.box)
        return sum(image.pixelColor(x, y).lightness() for x in range(1, 17) for y in range(image.height()))

    def test_ticked_at_once_drawn_stroke_by_stroke(self):
        states = []
        self.box.toggled.connect(states.append)
        off = picture(self.holder)
        self.click()
        self.assertEqual((states, self.box.isChecked()), ([True], True))
        app.processEvents()
        self.assertEqual(len(runs(self.box)), 1)
        seen = []
        for ms in range(0, 150, 15):
            self.at(self.box, ms)
            seen.append(self.lit())
        self.assertEqual(seen, sorted(seen))
        self.assertLess(seen[0], seen[-1])
        self.to_end(self.box)
        on = picture(self.holder)
        motion.allow(False)
        self.box.setChecked(False)
        self.assertEqual(off, picture(self.holder))
        self.box.setChecked(True)
        self.assertEqual(on, picture(self.holder))
        motion.allow(True)
        self.click()
        self.assertEqual(states[-1], False)
        app.processEvents()
        self.at(self.box, 45)
        self.assertNotIn(picture(self.holder), (on, off))       # fading
        self.to_end(self.box)
        self.assertEqual(off, picture(self.holder))

    def test_only_the_users_own_click_plays(self):
        for value in (True, False):
            self.box.setChecked(value)
            app.processEvents()
            self.assertEqual(runs(self.box), [])
        # Pressed, dragged off, let go: a later change by the program is not it.
        QTest.mousePress(self.box, Qt.LeftButton, Qt.NoModifier, QPoint(8, self.box.height() // 2))
        away = QPointF(-50, -50)
        app.sendEvent(self.box, QMouseEvent(QEvent.MouseMove, away, self.box.mapToGlobal(away), Qt.NoButton,
                                            Qt.LeftButton, Qt.NoModifier))
        QTest.mouseRelease(self.box, Qt.LeftButton, Qt.NoModifier, away.toPoint())
        self.assertFalse(self.box.isChecked())
        self.box.setChecked(True)
        app.processEvents()
        self.assertEqual(runs(self.box), [])

    def test_a_tick_taken_back_at_once_leaves_nothing(self):
        def refuse(_value):
            self.box.blockSignals(True)
            self.box.setChecked(False)
            self.box.blockSignals(False)
        off = picture(self.holder)
        self.box.toggled.connect(refuse)
        self.click()
        app.processEvents()
        self.assertEqual((runs(self.box), self.box.isChecked()), ([], False))
        self.assertEqual(off, picture(self.holder))

    def test_deleted_on_the_way(self):
        self.click()
        app.processEvents()
        self.assertTrue(runs(self.box))
        self.box.deleteLater()
        drop_deleted()
        time.sleep(.17)
        app.processEvents()


class NoticeTests(MotionCase):
    def notice(self, icon=None):
        box = gui.QMessageBox()
        box.not_done = icon is None
        box.setWindowTitle("填入沒有完成")
        box.setIcon(gui.QMessageBox.Critical if icon is None else icon)
        box.setText("還沒有送出任何單。要再填入兩邊一次嗎？")
        self.again = box.addButton("再填入兩邊", gui.QMessageBox.AcceptRole)
        box.addButton("關閉", gui.QMessageBox.RejectRole)
        box.setWindowModality(Qt.NonModal)
        self.addCleanup(lambda: shiboken6.isValid(box) and box.deleteLater())
        return box

    def test_its_button_works_from_the_first_moment(self):
        box = self.notice()
        box.show()
        self.assertGreater(box.windowOpacity(), .2)         # readable, and it takes the mouse
        self.assertLess(box.windowOpacity(), 1)
        self.assertTrue(self.again.isEnabled())
        QTest.mouseClick(self.again, Qt.LeftButton)
        self.assertIs(box.clickedButton(), self.again)
        self.assertFalse(box.isVisible())
        self.assertEqual((box.windowOpacity(), runs(box)), (1.0, []))
        time.sleep(.13)
        app.processEvents()                                 # the ring that was still to come
        self.assertEqual(covers(box), [])

    def test_nothing_in_it_moves(self):
        box = self.notice()
        box.show()
        app.processEvents()
        places = lambda: [(c.objectName(), c.geometry()) for c in box.findChildren(QWidget)
                          if not isinstance(c, motion._Cover)]
        first, corner = places(), box.pos()
        self.assertTrue(pump(lambda: covers(box)))          # the ring
        self.assertEqual((places(), box.pos()), (first, corner))
        self.to_end(box)
        self.assertEqual((places(), box.pos(), box.windowOpacity()), (first, corner, 1.0))
        shown = picture(box)
        motion.allow(False)
        plain = self.notice()
        plain.show()
        for _ in range(4):
            app.processEvents()
        self.assertEqual((plain.windowOpacity(), runs(plain)), (1.0, []))
        self.assertEqual(shown, picture(plain))
        plain.close()
        box.close()

    def test_hidden_and_shown_again_it_does_not_play_again(self):
        box = self.notice()
        box.show()
        self.assertTrue(runs(box))
        box.hide()                                          # what NoticeOrder does
        self.assertEqual((runs(box), box.windowOpacity()), ([], 1.0))
        box.show()
        app.processEvents()
        self.assertEqual((runs(box), box.windowOpacity()), ([], 1.0))
        time.sleep(.15)
        app.processEvents()
        self.assertEqual((runs(box), covers(box)), ([], []))
        box.close()

    def test_a_question_and_an_operation_are_quiet(self):
        box = self.notice(gui.QMessageBox.Question)
        box.show()
        self.assertEqual((runs(box), box.windowOpacity()), ([], 1.0))
        box.close()
        with patch.dict(windows._BUSY, count=1):
            box = self.notice()
            box.show()
            self.assertEqual((runs(box), box.windowOpacity()), ([], 1.0))
            box.close()

    def test_deleted_on_the_way(self):
        box = self.notice()
        box.show()
        self.assertTrue(pump(lambda: covers(box)))
        box.deleteLater()
        drop_deleted()
        time.sleep(.2)
        app.processEvents()


class RulerTests(MotionCase):
    SCOPE = ("甲", "https://sheet/1", "", "")

    def setUp(self):
        super().setUp()
        self.ruler = AccountRuler()
        self.ruler.resize(481, 168)
        self.show(self.ruler)
        self.ruler.scope = self.SCOPE

    def plain(self, state):
        """The same state on a ruler that never moved."""
        other = AccountRuler()
        other.resize(481, 168)
        self.show(other)
        other.set_state(state)
        return picture(other), other._hit_regions, other._segment_regions

    def test_the_first_values_are_simply_there(self):
        self.ruler.set_state(ruler_state("50000", "0"))
        self.assertEqual(runs(self.ruler), [])
        self.ruler.set_state(None, "讀取失敗")
        self.ruler.set_state(ruler_state("50484", "484"))
        self.assertEqual(runs(self.ruler), [])

    def test_only_the_drawing_is_on_its_way(self):
        old, new = ruler_state("50000", "0"), ruler_state("49610", "-390")
        self.ruler.set_state(old)
        before = picture(self.ruler)
        self.ruler.set_state(new)
        self.assertIs(self.ruler.state, new)
        self.assertIn("49,610.00", self.ruler.toolTip())
        expected, places, segments = self.plain(new)
        seen = []
        for ms in range(0, 420, 30):
            self.at(self.ruler, ms)
            seen.append(self.ruler._shown())
            shown = picture(self.ruler)
            self.assertEqual((self.ruler._hit_regions, self.ruler._segment_regions), (places, segments))
            if not ms:
                self.assertEqual(seen[0], (D("50000"), D("0")))
            else:
                self.assertNotIn(shown, (before, expected))
        for index in (0, 1):
            values = [value[index] for value in seen]
            self.assertEqual(values, sorted(values, reverse=True))
        self.to_end(self.ruler)
        self.assertEqual(self.ruler._shown(), (D("49610"), D("-390")))
        self.assertEqual(expected, picture(self.ruler))

    def test_what_does_not_play(self):
        first, new = ruler_state("50000", "0"), ruler_state("50484", "484")
        for why, scope, state in (
                ("another 方案", ("乙", *self.SCOPE[1:]), new),
                ("another sheet", ("甲", "https://sheet/2", "", ""), new),
                ("unknown", None, new),
                ("the same balance, another limit", self.SCOPE, ruler_state("50000", "0", F6="2000")),
                ("the same balance, a new day", self.SCOPE, ruler_state("50000", "100")),
                ("another limit too (a new stage)", self.SCOPE, ruler_state("50484", "484", F7="47000"))):
            with self.subTest(why):
                self.ruler.scope = self.SCOPE
                self.ruler.set_state(None)
                self.ruler.set_state(first)
                self.ruler.scope = scope
                self.ruler.set_state(state)
                self.assertEqual(runs(self.ruler), [])
                self.assertEqual(self.plain(state)[0], picture(self.ruler))

    def test_there_and_back_to_a_方案_does_not_play(self):
        self.ruler.set_state(ruler_state("50000", "0"))
        self.ruler.scope = ("乙", "x", "", "")
        self.ruler.reading = True
        self.ruler.set_state(None)
        self.ruler.scope = self.SCOPE
        self.ruler.set_state(None)
        self.ruler.reading = False
        self.ruler.set_state(ruler_state("50484", "484"))
        self.assertEqual(runs(self.ruler), [])

    def test_empty_while_it_is_read_again_then_from_the_old_balance(self):
        self.ruler.set_state(ruler_state("50000", "0"))
        self.ruler.reading = True
        self.ruler.set_state(None, "正在讀取")
        self.ruler.set_state(None, "正在讀取兩個試算表分頁")
        self.ruler.reading = False
        self.ruler.set_state(ruler_state("50484", "484"))
        self.assertEqual(len(runs(self.ruler)), 1)
        self.assertEqual(self.ruler._shown()[0], D("50000"))

    def test_the_limits_read_a_moment_later_do_not_cut_it_short(self):
        self.ruler.set_state(ruler_state("50000", "0"))
        self.ruler.set_state(ruler_state("50484", "484"))
        self.at(self.ruler, 100)
        later = ruler_state("50484", "484", F6="2400")
        self.ruler.set_state(later)
        self.assertEqual(len(runs(self.ruler)), 1)
        self.assertLess(self.ruler._shown()[0], D("50484"))
        self.to_end(self.ruler)
        self.assertEqual(self.plain(later)[0], picture(self.ruler))
        # A second balance on the way: on from the number that is shown.
        self.ruler.set_state(ruler_state("50000", "0", F6="2400"))
        self.at(self.ruler, 100)
        shown = self.ruler._shown()
        self.ruler.set_state(ruler_state("50100", "100", F6="2400"))
        self.assertEqual(self.ruler._shown(), shown)
        self.assertEqual(len(runs(self.ruler)), 1)

    def test_the_phone_gets_the_last_picture(self):
        new = ruler_state("50484", "484")
        still = render_mobile_ruler(new)
        self.ruler.set_state(ruler_state("50000", "0"))
        self.ruler.set_state(new)
        self.at(self.ruler, 50)
        self.assertEqual(still, render_mobile_ruler(self.ruler.state))

    def test_hidden_or_deleted_on_the_way(self):
        self.ruler.set_state(ruler_state("50000", "0"))
        self.ruler.set_state(ruler_state("50484", "484"))
        self.ruler.hide()
        self.assertTrue(pump(lambda: not runs(self.ruler)))
        self.assertEqual(self.ruler._shown()[0], D("50484"))
        self.ruler.set_state(ruler_state("50000", "0"))
        self.assertEqual(runs(self.ruler), [])              # nobody sees it
        other = AccountRuler()
        other.scope = self.SCOPE
        other.show()
        other.set_state(ruler_state("50000", "0"))
        other.set_state(ruler_state("50484", "484"))
        self.assertTrue(runs(other))
        other.deleteLater()
        drop_deleted()
        time.sleep(.05)
        app.processEvents()


class WholeWindowTests(MainWindowCase):
    def test_the_balance_after_重新讀取_and_after_a_change_of_方案(self):
        w = self.w
        w.ruler_sheet_values = SHEET
        self.feed("50000", "0")
        self.assertEqual(runs(w), [])
        w._sheet_read_pending = True                        # 重新讀取
        w.instruction = w.ruler_sheet_values = None
        w._refresh_ruler()
        self.assertIsNone(w.account_ruler.state)
        self.feed("50484", "484")
        self.assertIsNone(w.account_ruler.state)
        w._sheet_read_pending = False
        w.ruler_sheet_values = SHEET
        w._refresh_ruler()
        self.assertEqual(w.account_ruler.state.balance, D("50484"))
        self.assertEqual(w.account_ruler._shown()[0], D("50000"))
        self.assertEqual(len(runs(w.account_ruler)), 1)
        self.to_end(w)
        w.store.data["sheet"]["spreadsheet_url"] = "https://another/sheet"
        self.feed("50000", "0")
        self.assertEqual(runs(w), [])

    def test_動畫_off_is_kept_and_then_nothing_exists(self):
        w = self.w
        box = w.motion_checkbox
        self.assertTrue(box.isChecked())
        box.setChecked(False)
        self.assertIs(w._shared_setting("motion"), False)
        w.ruler_sheet_values = SHEET
        self.feed("50000", "0")
        button, clicks = self.button()
        QTest.mousePress(button, Qt.LeftButton)
        self.assertIsNone(button.graphicsEffect())
        QTest.mouseRelease(button, Qt.LeftButton)
        w.switch_workspace("紀錄")
        w.switch_workspace("交易")
        self.feed("50484", "484")
        notice = gui.QMessageBox(w)
        notice.not_done = True
        notice.setIcon(gui.QMessageBox.Critical)
        notice.show()
        self.assertEqual((len(clicks), notice.windowOpacity()), (1, 1.0))
        ours = [run for run in w.findChildren(QVariantAnimation) if type(run) is QVariantAnimation]
        self.assertEqual((ours, runs(w), covers(w)), ([], [], []))
        notice.close()
        box.setChecked(True)
        self.assertTrue(motion.enabled())

    def test_never_while_a_platform_is_operated(self):
        w = self.w
        w.ruler_sheet_values = SHEET
        self.feed("50000", "0")
        button, _clicks = self.button()
        with windows.operation_busy("測試"):
            QTest.mouseClick(button, Qt.LeftButton)
            w.switch_workspace("紀錄")
            w.switch_workspace("交易")
            self.feed("50484", "484")
            self.assertEqual((runs(w), covers(w), button.graphicsEffect()), ([], [], None))
        self.assertFalse(windows.operating())

    def test_the_window_deleted_with_everything_on_its_way(self):
        w = self.w
        w.ruler_sheet_values = SHEET
        self.feed("50000", "0")
        button, _clicks = self.button()
        w.switch_workspace("紀錄")
        w.switch_workspace("交易")
        QTest.mouseClick(button, Qt.LeftButton)
        self.feed("50484", "484")
        self.assertGreaterEqual(len(runs(w)), 3)
        w.close()
        self.assertEqual(covers(w), [])


class RealFailureTests(MainWindowCase):
    """The way it really comes: the task fails in its thread, its window opens
    while the main window is still on its way back (2027-01-01: the first
    version played on windows made by hand only)."""

    def fail(self, name, *, refill=False, restore_after=False):
        """(opacity at first, rings seen, title, opacity at last)"""
        w, seen = self.w, []
        w.windows = MagicMock()
        w._refill_offer = refill
        play = motion.show_notice

        def shown(box, icon):
            play(box, icon)
            seen.append([box, box.windowOpacity(), 0, box.windowTitle()])

        def task():
            raise windows.AutomationError("場外 MT5 沒有填完。")

        def watch():
            if seen and seen[0][0].isVisible():
                seen[0][2] = max(seen[0][2], len(covers(seen[0][0])))

        def close():
            box = QApplication.activeModalWidget()
            if box is not None:
                seen and seen[0].append(box.windowOpacity())
                box.done(0)

        nothing = lambda *_a, **_k: contextlib.nullcontext()
        timer = gui.QTimer()
        timer.timeout.connect(watch)
        timer.start(5)
        with patch.object(motion, "show_notice", shown), \
             patch.object(mouse_guard, "PhysicalMouseGuard", nothing), \
             patch.object(gui, "platforms_on_top", nothing), \
             patch.object(gui.platform_launch, "keep_foreground"), \
             patch.object(w, "_balance_warning_active", return_value=False), \
             patch.object(w, "_no_platform_reason", return_value=""), \
             patch.object(gui.TradingHelperApp, "_unbound_window_reason", return_value=""):
            w._start(name, task, restore_after=restore_after)
            gui.QTimer.singleShot(900, close)
            self.assertTrue(pump(lambda: seen and len(seen[0]) == 5, 4))
        timer.stop()
        self.assertEqual(len(seen), 1)
        return seen[0][1:]

    def test_its_window_fades_in_with_one_ring(self):
        for name, options, title in (
                ("填入兩邊", dict(refill=True), "填入沒有完成"),
                ("填入場外", {}, "操作未完成"),
                ("同步場外止盈止損", dict(restore_after=True), "操作未完成"),
                ("兩邊平倉", dict(restore_after=True), "操作未完成")):
            with self.subTest(name):
                first, rings, shown, last = self.fail(name, **options)
                self.assertLess(first, .5)
                self.assertEqual((rings, shown, last), (1, title, 1.0))

    def test_the_result_of_an_entry_that_is_not_complete(self):
        for success in (False, True):
            self.w._show_auto_entry_result({
                "title": "只確認到一邊進場", "message": "場內：已確認進場\n場外：沒有進場", "success": success,
                "single_confirmed_role": "internal"})
            box = self.w._auto_entry_receipt
            self.assertEqual((box.windowOpacity() < 1, len(runs(box))), (not success, int(not success)))
            self.to_end(box)
            self.assertEqual((box.windowOpacity(), box.isVisible()), (1.0, True))
            box.close()

    def test_a_hint_and_the_list_of_兩邊平倉_do_not(self):
        seen = []

        def close():
            box = QApplication.activeModalWidget()
            seen.append((box.windowOpacity(), runs(box), covers(box)))
            box.done(0)
        gui.QTimer.singleShot(60, close)
        gui.QMessageBox.warning(self.w, "請選擇平台", "請先選擇場內及場外交易平台。")
        box = gui.QMessageBox(self.w)               # as close_selection makes its list
        box.setIcon(gui.QMessageBox.Critical)
        box.setWindowModality(Qt.NonModal)
        box.show()
        seen.append((box.windowOpacity(), runs(box), covers(box)))
        box.close()
        self.assertEqual(seen, [(1.0, [], [])] * 2)


class BrokenMotionTests(MainWindowCase):
    """A movement that fails is only not there: what it was to show is done."""

    def setUp(self):
        super().setUp()
        self.broken = patch.object(motion, "start", side_effect=RuntimeError("broken"))

    def test_the_tab_is_changed(self):
        with patch.object(motion, "can_play", side_effect=RuntimeError("broken")):
            self.w.switch_workspace("紀錄")
        self.assertEqual(self.w.main_pages.currentIndex(), 2)
        self.assertEqual([name for name, tab in self.w.page_nav.items() if tab.isChecked()], ["紀錄"])
        self.assertEqual(covers(self.w), [])

    def test_the_balance_is_the_new_one(self):
        self.w.ruler_sheet_values = SHEET
        self.feed("50000", "0")
        with self.broken:
            self.feed("50484", "484")
        ruler = self.w.account_ruler
        self.assertEqual((ruler.state.balance, ruler._shown()), (D("50484"), (D("50484"), D("484"))))

    def test_the_notice_is_not_left_half_clear(self):
        box = gui.QMessageBox(self.w)
        box.not_done = True
        box.setIcon(gui.QMessageBox.Critical)
        box.setWindowModality(Qt.NonModal)
        self.addCleanup(box.deleteLater)
        with self.broken:
            box.show()
        self.assertEqual((box.isVisible(), box.windowOpacity()), (True, 1.0))
        time.sleep(.15)
        app.processEvents()
        self.assertEqual((covers(box), box.windowOpacity()), ([], 1.0))
        box.close()

    def test_the_button_is_clicked_once(self):
        button, clicks = self.button()
        with self.broken:
            QTest.mouseClick(button, Qt.LeftButton)
        app.processEvents()
        self.assertEqual((len(clicks), button.graphicsEffect()), (1, None))
        self.assertEqual(picture(button).size(), button.size() * button.devicePixelRatio())
        QTest.mouseClick(button, Qt.LeftButton)             # and works again the next time
        self.to_end(self.w)
        self.assertEqual((len(clicks), button.graphicsEffect()), (2, None))


class SettingTests(MotionCase):
    def test_the_windows_setting_and_no_screen(self):
        patch.stopall()
        self.assertFalse(motion.system_allows())            # offscreen
        with patch.object(motion.QGuiApplication, "platformName", return_value="windows"):
            for value in (0, 1):
                def answer(_action, _size, out, _flags, value=value):
                    out._obj.value = value
                    return 1
                with patch.object(motion.ctypes, "WinDLL") as dll:
                    dll.return_value.SystemParametersInfoW.side_effect = answer
                    self.assertEqual(motion.system_allows(), bool(value))
                    self.assertEqual(dll.return_value.SystemParametersInfoW.call_args[0][0], 0x1042)

    def test_the_curves(self):
        for curve in (motion.OUT, motion.PRESS, motion.TICK, motion.BALANCE):
            values = [curve.valueForProgress(i / 50) for i in range(51)]
            self.assertEqual(values, sorted(values))
            self.assertAlmostEqual(values[-1], 1.0)
        self.assertAlmostEqual(motion.BALANCE.valueForProgress(.3), 1 - .7 ** 3)


if __name__ == "__main__":
    unittest.main()
