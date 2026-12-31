"""側邊欄旁邊那一排（目前持倉、平倉、通知、重大事件）：太長時以側邊欄的底為主往上堆，
放得下就回到以頂為主；任何一個都不會被工作列擋住、也不會互相蓋住."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest

import test_side_two_positions_20261211 as two
from trading_helper import close_selection, gui

A, B, C = two.A, two.B, two.C
AREA = QRect(0, 0, 1707, 907)               # 1920 x 1080 at 90 %, taskbar at the bottom
GAP = 8


def position(name):
    def side(role, label, platform, direction):
        return dict(role=role, label=label, platform=platform, directions=[direction], account_key=1)
    return dict(name=name, sides=[side("internal", "場內", "cTrader", "SELL"), side("external", "場外", "MT5", "BUY")],
                config={"ui": {}}, enabled=True, unread=[])


class ColumnFitsTests(unittest.TestCase):
    setUpClass = two.TwoWindowsTests.__dict__["setUpClass"]
    live = two.TwoWindowsTests.live

    def setUp(self):
        two.TwoWindowsTests.setUp(self)
        self.real_screen = self.p._screen
        self.p._screen = SimpleNamespace(availableGeometry=lambda: QRect(AREA))
        valid = patch.object(type(self.p), "_valid_screen", lambda panel: panel._screen)
        valid.start()
        self.addCleanup(valid.stop)
        self.boxes = []
        self.w.side_live_size_buttons["small"].click()
        self.settle()

    def tearDown(self):
        for box in self.boxes:
            box.close()
        self.p._screen = self.real_screen
        two.TwoWindowsTests.tearDown(self)

    def settle(self, seconds=0.05):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.qtapp.processEvents()
            time.sleep(0.005)

    def show(self, *others, y=240, ball=False):
        """目前持倉 of 方案A plus `others`, the panel (or ball) at `y`."""
        self.p.set_collapsed(ball)
        self.live(choices=(A, B, C))
        self.p.live_button.setChecked(True)
        for name in others:
            self.p.open_extra_live(name)
        self.move(y)

    def move(self, y):
        self.p._y = y
        self.p.dock()
        self.settle()

    def close_list(self, *names):
        """「平倉」 pressed in the side panel; the positions arrive."""
        self.w._side_action_active = True
        with patch.object(self.w, "_start"), patch.object(self.w, "_close_inventory", None, create=True):
            close_selection.begin_selection(self.w)
        self.w._side_action_active = False
        box = self.w._close_selection_dialog
        self.boxes.append(box)
        self.arrive(box, *names)
        return box

    def arrive(self, box, *names, ready=True):
        close_selection.apply_selection(self.w, dict(rows=[position(n) for n in names], unknown=[],
                                                     read=list(names), ready=ready, box=box, day="x"))
        self.settle()

    def notice(self, text):
        box = gui.QMessageBox(None)
        box.setWindowTitle("測試通知")
        box.setText(text)
        box.addButton("知道了", gui.QMessageBox.AcceptRole)
        gui.place_beside_side_panel(box, self.p)
        box._side_panel, box._placed_beside = self.p, True
        box.show()
        self.boxes.append(box)
        self.settle()
        return box

    def column(self):
        """Everything in it that is open, 目前持倉 first."""
        found = [w for w in (self.p.live_flyout, *self.p.extra_live.values()) if w.isVisible()]
        found += [b for b in self.boxes if b.isVisible()]
        return found + ([self.p.event_flyout] if self.p.event_flyout.isVisible() else [])

    def assert_all_seen(self):
        rects = [w.frameGeometry() for w in (self.p, *self.column())]
        for rect in rects:
            self.assertTrue(AREA.contains(rect), rect)
        for i, one in enumerate(rects):
            for other in rects[i + 1:]:
                self.assertFalse(one.intersects(other), (one, other))

    def assert_one_column(self, *widgets):
        for above, below in zip(widgets, widgets[1:]):
            self.assertEqual(above.frameGeometry().bottom() + 1 + GAP, below.y())
        for widget in widgets:
            self.assertEqual(widget.frameGeometry().right() + 1 + GAP, self.p.x())

    def test_too_long_ends_at_the_panels_bottom_and_goes_back_up_when_closed(self):
        self.show(B)
        first, second = self.p.live_flyout, self.p.extra_live[B]
        self.assertEqual(first.y(), self.p.y())
        box = self.close_list(A, B)
        self.assert_all_seen()
        self.assert_one_column(first, second, box)
        self.assertEqual(box.frameGeometry().bottom(), self.p.frameGeometry().bottom())
        key = box.execute_button
        self.assertTrue(AREA.contains(QRect(key.mapToGlobal(key.rect().topLeft()), key.size())))
        box.reject()
        self.settle()
        self.assertEqual(first.y(), self.p.y())
        self.assert_one_column(first, second)

    def test_moving_the_panel_to_where_it_fits_starts_at_the_top_again(self):
        self.show(B)
        box = self.close_list(A, B)
        self.assertEqual(box.frameGeometry().bottom(), self.p.frameGeometry().bottom())
        self.assert_all_seen()
        self.move(GAP)
        self.assertEqual(self.p.live_flyout.y(), self.p.y())
        self.assert_one_column(self.p.live_flyout, self.p.extra_live[B], box)
        self.assert_all_seen()
        self.move(240)
        self.assertEqual(box.frameGeometry().bottom(), self.p.frameGeometry().bottom())

    def test_nothing_moves_while_it_still_fits_on_the_screen(self):
        self.show()
        box = self.close_list(A, B, C)
        long = self.p.live_flyout.height() + GAP + box.height()
        self.move(AREA.bottom() + 1 - GAP - long)           # it just fits
        self.assertGreater(box.frameGeometry().bottom(), self.p.frameGeometry().bottom())
        self.assertEqual(self.p.live_flyout.y(), self.p.y())
        self.assert_one_column(self.p.live_flyout, box)
        self.assert_all_seen()

    def test_positions_that_arrive_later_make_it_longer(self):
        self.show(B)
        box = self.close_list()
        self.arrive(box, A, ready=False)
        small = box.height()
        self.arrive(box, A, B)
        self.assertGreater(box.height(), small)
        self.assert_all_seen()
        self.assertEqual(box.frameGeometry().bottom(), self.p.frameGeometry().bottom())
        self.assertEqual(box.height(), box.layout().totalHeightForWidth(box.width()))
        with patch.object(self.p, "layout_beside", wraps=self.p.layout_beside) as again:
            place = box.frameGeometry()
            self.arrive(box, A, B)               # the same list read once more
            before = again.call_count
            self.settle(0.2)
            self.assertLessEqual(again.call_count, before + 3)      # settled, not laid out for ever
            self.assertEqual(box.frameGeometry(), place)

    def test_a_notice_whose_text_grows_is_stacked_again(self):
        self.show(B, y=1000)
        box = self.notice("一行")
        height = box.height()
        self.assert_all_seen()
        box.setText("第一行\n" + "很長的說明文字" * 60)
        box._fit_height()
        self.settle()
        self.assertGreater(box.height(), height)
        self.assert_all_seen()

    def test_ball_only_clears_the_edge(self):
        self.show(B, y=600, ball=True)
        first, second = self.p.live_flyout, self.p.extra_live[B]
        self.assertEqual(second.frameGeometry().bottom() + 1, AREA.bottom() + 1 - GAP)
        self.assert_one_column(first, second)
        box = self.close_list(A, B)
        self.assert_all_seen()
        self.assert_one_column(first, second, box)
        self.move(1000)
        self.assert_all_seen()
        box.reject()
        self.move(100)
        self.assertEqual(first.y(), self.p.y())

    def test_more_than_a_screen_goes_on_further_left(self):
        for y in (0, 185, 1000):
            with self.subTest(y=y):
                self.show(B, C, y=y)
                box = self.close_list(A, B, C)
                self.assert_all_seen()
                self.assertLess(box.frameGeometry().right(), self.p.live_flyout.x())
                box.reject()
                self.settle()
                self.assert_all_seen()

    def test_events_notices_and_positions_together(self):
        for others, y in (((), 0), ((B,), 185), ((B, C), 185), ((B, C), 1000)):
            with self.subTest(others=others, y=y):
                self.show(*others, y=y)
                box = self.notice("第一行\n第二行")
                self.p.events_button.setChecked(True)
                self.settle()
                self.assertTrue(self.p.event_flyout.isVisible())
                self.assertGreaterEqual(self.p.event_flyout.height(), self.p.EVENT_MIN_HEIGHT)
                self.assert_all_seen()
                box.close()
                self.settle()
                self.assertTrue(self.p.event_flyout.isVisible())
                self.assert_all_seen()
                self.p.events_button.setChecked(False)

    def test_double_click_on_a_notice_never_presses_close_now(self):
        """The notice under the 平倉 list is closed: the list moves down to
        where that notice's button was."""
        self.show(B)
        box = self.close_list(A)
        self.assertTrue(box.execute_button.isEnabled())         # the only one: ticked
        note = self.notice("第一行\n第二行\n第三行")
        self.assert_all_seen()
        with patch.object(close_selection, "execute_selection") as run:
            before = box.pos()
            QTest.mouseClick(next(b for b in note.findChildren(gui.QPushButton) if b.text() == "知道了"), Qt.LeftButton)
            for _ in range(3):
                self.qtapp.processEvents()
            self.assertFalse(note.isVisible())
            self.assertNotEqual(box.pos(), before)
            QTest.mouseClick(box.execute_button, Qt.LeftButton)
            QTest.mouseDClick(box.execute_button, Qt.LeftButton)
            run.assert_not_called()
            self.assertTrue(box.isVisible())
            self.settle(0.6)
            QTest.mouseClick(box.execute_button, Qt.LeftButton)     # a real press a moment later works
            run.assert_called_once()

    def press(self, widget):
        """As Windows does: to the window that is under the pointer."""
        window = widget.window().windowHandle()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         widget.mapToGlobal(widget.rect().center()) - window.position())
        self.settle()

    def key(self, box):
        return next(b for b in box.findChildren(gui.QPushButton) if b.text() == "知道了")

    def test_a_notice_that_just_came_is_closed_by_the_first_press(self):
        self.show(y=100)
        box = self.notice("一行")
        self.press(self.key(box))
        self.assertFalse(box.isVisible())

    def test_notices_with_only_one_button_close_one_after_another(self):
        self.show(y=100)
        for _ in range(3):
            self.notice("一行")
        for left in (2, 1, 0):                      # quickly, the next one moves up each time
            self.press(self.key(next(b for b in self.boxes if b.isVisible())))
            self.assertEqual(sum(b.isVisible() for b in self.boxes), left)

    def test_a_tick_while_the_list_grows_downwards_is_taken(self):
        self.show(y=GAP)
        box = self.close_list(A, B)
        self.arrive(box, A, B, C)
        self.press(box._close_cells[A])
        self.assertTrue(box._close_checks[A].isChecked())

    def test_a_press_meant_for_a_row_never_closes_now(self):
        """The position window above goes away by itself: the list moves up
        under the pointer (it was still in the list, only on another key)."""
        self.show(B, y=60)
        box = self.close_list(A, B)
        self.press(box._close_cells[A])
        self.settle(self.p.MOVED_CLICK_GUARD + 0.1)
        before = box.pos()
        self.p.extra_live[B].close()
        self.p.layout_beside()
        self.settle()
        self.assertNotEqual(box.pos(), before)
        self.assertTrue(box._close_checks[A].isChecked())
        with patch.object(close_selection, "execute_selection") as run:
            self.press(box.execute_button)
            run.assert_not_called()
            self.settle(self.p.MOVED_CLICK_GUARD)
            self.press(box.execute_button)
            run.assert_called_once()

    def test_two_moves_in_a_row_are_guarded_as_one(self):
        self.show(B)
        box = self.close_list(A)
        self.notice("第一行\n第二行\n第三行")
        self.settle(self.p.MOVED_CLICK_GUARD + 0.1)
        with patch.object(close_selection, "execute_selection") as run:
            self.press(self.key(self.boxes[-1]))
            self.move(self.p.y() - 4)               # and the panel itself moves a little
            self.press(box.execute_button)
            run.assert_not_called()
            self.settle(self.p.MOVED_CLICK_GUARD)
            self.press(box.execute_button)
            run.assert_called_once()

    def test_the_first_press_works_with_the_events_open(self):
        """Pressing 「立即平倉」 folded 重大事件, the list jumped: the press was lost."""
        self.show(B, y=60)
        box = self.close_list(A)
        self.p.events_button.setChecked(True)
        self.settle(self.p.MOVED_CLICK_GUARD + 0.1)
        self.assertTrue(self.p.event_flyout.isVisible())
        place = box.pos()
        with patch.object(close_selection, "execute_selection") as run:
            self.press(box.execute_button)
        run.assert_called_once()
        self.assertEqual(box.pos(), place)

    def test_without_a_position_the_others_follow_the_panel_too(self):
        self.show(y=306)
        self.p.live_button.setChecked(False)
        self.assertFalse(self.p.live_flyout.isVisible())
        box = self.close_list(A, B)
        self.move(GAP)
        self.assertEqual(box.y(), self.p.y())
        self.assert_one_column(box)
        self.p.set_collapsed(True)
        self.settle(0.6)
        self.assert_all_seen()
        self.p.set_collapsed(False)
        self.settle(0.6)
        self.assert_all_seen()
        self.assert_one_column(box)

    def test_a_narrow_screen_uses_the_room_of_every_column(self):
        self.p._screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1422, 765))
        self.show(B, y=60)
        box = self.close_list(A, B, C)
        note = self.notice("第一行\n第二行")
        rects = [w.frameGeometry() for w in (self.p, *self.column())]
        for i, one in enumerate(rects):
            self.assertTrue(QRect(0, 0, 1422, 765).contains(one), one)
            for other in rects[i + 1:]:
                self.assertFalse(one.intersects(other), (one, other))
        self.assertTrue(box.isVisible() and note.isVisible())

    def test_pressing_cancel_there_closes_nothing(self):
        self.show(B)
        box = self.close_list(A, B)
        cancel = next(b for b in box.findChildren(gui.QPushButton) if b.text() == "取消")
        self.assertTrue(AREA.contains(QRect(cancel.mapToGlobal(cancel.rect().topLeft()), cancel.size())))
        self.settle(self.p.MOVED_CLICK_GUARD)
        with patch.object(close_selection, "execute_selection") as run:
            QTest.mouseClick(cancel, Qt.LeftButton)
        run.assert_not_called()
        self.assertFalse(box.isVisible())


if __name__ == "__main__":
    unittest.main()
