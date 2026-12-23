"""2026-12-21 「側邊欄上下拖動有延遲」: a slide along the edge docked twice
per mouse move (the move itself, then the move event's scheduled dock), each
laying out the 目前持倉 column again. One dock per move; one settle after."""
import unittest

from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import test_side_panel as base


def _send(widget, kind, point):
    buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point),
                                               button, buttons, Qt.NoModifier))


class SlideDockTests(unittest.TestCase):
    setUp = base.SidePanelTests.setUp
    tearDown = base.SidePanelTests.tearDown
    open_panel = base.SidePanelTests.open_panel

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def _count_docks(self, panel):
        calls = []
        original = panel.dock
        panel.dock = lambda *a: (calls.append(1), original(*a))[1]
        return calls

    def test_collapse_button_slide_docks_once_per_move_then_settles(self):
        panel = self.open_panel()
        button = panel.collapse_button
        start_y = panel.y()
        calls = self._count_docks(panel)
        settles = []
        original_start = panel._dock_timer.start
        panel._dock_timer.start = lambda *a: (settles.append(1), original_start(*a))[1]
        origin = button.mapToGlobal(button.rect().center())
        _send(button, QEvent.MouseButtonPress, origin)
        for step in range(1, 9):
            _send(button, QEvent.MouseMove, origin + QPoint(0, step * 10))
            # Only what the move itself did, not other timers of the window.
            self.assertEqual(len(calls), step)
            self.assertEqual(settles, [])            # was one extra dock per move
        _send(button, QEvent.MouseButtonRelease, origin + QPoint(0, 80))
        self.assertEqual(len(settles), 1)            # one settle after the drop
        self.qtapp.processEvents()
        self.assertFalse(panel.collapsed)
        self.assertEqual(panel.y(), start_y + 80)
        self.assertEqual(self.w.store.data['ui']['side_panel_y'], panel.y())
        self.assertEqual(panel.frameGeometry().right(), panel.screen().availableGeometry().right())

    def test_short_click_on_collapse_button_still_folds(self):
        panel = self.open_panel()
        QTest.mouseClick(panel.collapse_button, Qt.LeftButton)
        self.assertTrue(panel.collapsed)

    def test_window_moved_by_windows_outside_a_drag_still_redocks(self):
        panel = self.open_panel()
        self.assertFalse(panel._sliding())
        panel._dock_timer.stop()
        panel.move(panel.x() - 40, panel.y())
        self.assertTrue(panel._dock_timer.isActive())

    def test_column_lists_each_notice_once_per_layout(self):
        panel = self.open_panel()
        calls = []
        original = panel.beside_notices
        panel.beside_notices = lambda *a: (calls.append(1), original(*a))[1]
        panel.layout_beside()
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
