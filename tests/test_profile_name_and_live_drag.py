"""方案名稱 suggestions and free dragging of side 目前持倉. Offline only."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLineEdit

import test_compact_followup_controls as fixtures
from trading_helper import gui


class ProfileNameSuggestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_firm_then_size_then_kind(self):
        s = gui.profile_name_suggestions
        self.assertEqual(s("f"), ["f_5k", "f_10k", "f_25k", "f_50k", "f_100k", "f_200k"])
        self.assertEqual(s("ft")[0], "ft_5k")
        self.assertEqual(s("ftmo_5"), ["ftmo_5k", "ftmo_50k"])
        self.assertEqual(s("ftmo_50k"), ["ftmo_50k_考試", "ftmo_50k_真金"])
        self.assertEqual(s("ftmo_50k_真"), ["ftmo_50k_真金"])
        self.assertEqual(s("ftmo_50k_真金"), [])   # done: nothing more
        self.assertEqual(s(""), [])

    def test_picking_a_size_fills_the_box_and_offers_the_kind(self):
        entry = QLineEdit()
        completer = gui.attach_profile_name_suggestions(entry)
        entry.setText("ftmo")
        entry.textEdited.emit("ftmo")
        self.assertIn("ftmo_50k", completer.model().stringList())
        entry.setText("ftmo_50k")
        completer.activated.emit("ftmo_50k")
        self.qtapp.processEvents()
        self.assertEqual(completer.model().stringList(), ["ftmo_50k_考試", "ftmo_50k_真金"])
        entry.setText("ftmo_50k_考試")
        completer.activated.emit("ftmo_50k_考試")
        self.qtapp.processEvents()
        self.assertEqual(completer.model().stringList(), [])


class ManagementMenuTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_save_current_profile_is_hidden(self):
        labels = [a.text() for a in self.w.profile_manage_menu.actions()]
        self.assertNotIn("儲存目前方案", labels)


class LiveFlyoutDragTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def open_live(self):
        no_network = patch('trading_helper.calendar_events.EconomicCalendar.refresh')
        no_network.start()
        self.addCleanup(no_network.stop)
        self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        panel = self.w.side_panel
        panel.live_button.setChecked(True)
        self.qtapp.processEvents()
        return panel

    def drag(self, panel, delta):
        flyout = panel.live_flyout
        start = flyout.mapToGlobal(QPoint(40, 6))
        end = start + delta
        for kind, point in ((QEvent.MouseButtonPress, start), (QEvent.MouseMove, end),
                            (QEvent.MouseButtonRelease, end)):
            buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
            event = QMouseEvent(kind, QPointF(flyout.mapFromGlobal(point)), QPointF(point),
                                Qt.LeftButton, buttons, Qt.NoModifier)
            panel.eventFilter(flyout, event)

    def test_moves_freely_without_moving_the_side_panel(self):
        panel = self.open_live()
        panel_pos, start = panel.pos(), panel.live_flyout.pos()
        area = panel._screen.availableGeometry()
        delta = QPoint(-(start.x() - area.left()) // 2, 40)   # still on screen
        self.drag(panel, delta)
        self.assertEqual(panel.pos(), panel_pos)
        self.assertEqual(panel.live_flyout.pos(), start + delta)

    def test_refresh_while_dragging_does_not_pull_it_back(self):
        panel = self.open_live()
        flyout = panel.live_flyout
        start = flyout.mapToGlobal(QPoint(40, 6))
        end = start + QPoint(-30, 40)
        for kind, point in ((QEvent.MouseButtonPress, start), (QEvent.MouseMove, end)):
            panel.eventFilter(flyout, QMouseEvent(
                kind, QPointF(flyout.mapFromGlobal(point)), QPointF(point),
                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        moved = flyout.pos()
        panel.dock()                     # periodic redock / sync during the drag
        panel._position_live_flyout()
        self.assertEqual(flyout.pos(), moved)
        panel.eventFilter(flyout, QMouseEvent(
            QEvent.MouseButtonRelease, QPointF(flyout.mapFromGlobal(end)), QPointF(end),
            Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    def test_dropped_over_the_panel_snaps_back_next_to_it(self):
        panel = self.open_live()
        docked = panel.live_flyout.pos()
        self.drag(panel, QPoint(200, 0))
        self.assertEqual(panel.live_flyout.pos(), docked)
        self.assertFalse(panel.live_flyout.geometry().intersects(panel.frameGeometry()))

    def test_past_the_screen_edge_moves_back_in_just_enough(self):
        panel = self.open_live()
        area = panel._screen.availableGeometry()
        flyout = panel.live_flyout
        self.drag(panel, QPoint(area.left() - flyout.x() - 50, area.bottom() - flyout.y()))
        self.assertEqual(flyout.x(), area.left())
        self.assertEqual(flyout.geometry().bottom(), area.bottom())  # taskbar = limit

    def test_double_click_goes_back_to_the_default_spot(self):
        panel = self.open_live()
        docked = panel.live_flyout.pos()
        self.drag(panel, QPoint(-120, 60))
        flyout = panel.live_flyout
        point = flyout.mapToGlobal(QPoint(40, 6))
        panel.eventFilter(flyout, QMouseEvent(
            QEvent.MouseButtonDblClick, QPointF(QPoint(40, 6)), QPointF(point),
            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(flyout.pos(), docked)

    def test_dragging_from_the_profile_name_moves_it_too(self):
        panel = self.open_live()
        combo, flyout = panel.live_profile, panel.live_flyout
        start_pos = flyout.pos()
        local = QPoint(5, combo.height() // 2)
        start = combo.mapToGlobal(local)
        end = start + QPoint(-20, 30)
        for kind, point, buttons in ((QEvent.MouseButtonPress, start, Qt.LeftButton),
                                     (QEvent.MouseMove, end, Qt.LeftButton),
                                     (QEvent.MouseButtonRelease, end, Qt.NoButton)):
            QApplication.sendEvent(combo, QMouseEvent(
                kind, QPointF(combo.mapFromGlobal(point)), QPointF(point),
                Qt.LeftButton, buttons, Qt.NoModifier))
        self.assertEqual(flyout.pos(), start_pos + QPoint(-20, 30))

    def test_reopening_starts_docked_again(self):
        panel = self.open_live()
        docked = panel.live_flyout.pos()
        self.drag(panel, QPoint(-120, 60))
        panel.live_button.setChecked(False)
        panel.live_button.setChecked(True)
        self.qtapp.processEvents()
        self.assertEqual(panel.live_flyout.pos(), docked)


class RenameKeepsLivePositionTests(unittest.TestCase):
    def test_open_position_follows_the_new_name(self):
        import json, tempfile, os
        from trading_helper.live_pnl import LivePnlMonitor
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "targets.json")
            monitor = LivePnlMonitor(lambda: None, lambda _v: None, store_path=path)
            monitor._targets = {11: {"profile": "A", "mt5_role": "external", "mine": [1, 2], "other": [3, 4]}}
            monitor._ticket_profile = {11: "A"}
            monitor._open = {("t", "1", "s"): {11: "A"}}
            monitor._has_position = {"A": True}
            monitor.rename_profile("A", "A_50k_考試")
            self.assertEqual(monitor._ticket_profile[11], "A_50k_考試")
            self.assertEqual(monitor._open[("t", "1", "s")][11], "A_50k_考試")
            self.assertTrue(monitor._has_position["A_50k_考試"])
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["11"]["profile"], "A_50k_考試")


class OrphanedTicketTests(unittest.TestCase):
    def test_position_remembered_under_a_vanished_name_is_picked_up(self):
        from types import SimpleNamespace
        from trading_helper.auto_entry import DemoAccount
        from trading_helper.live_pnl import LivePnlMonitor
        monitor = LivePnlMonitor(lambda: None, lambda _v: None)
        monitor._targets = {7: {"profile": "舊名", "mt5_role": "external", "mine": [1, 2], "other": [3, 4]}}
        monitor._ticket_profile = {7: "舊名"}
        account = DemoAccount("MT5", "1", "S", None, True)
        mt = SimpleNamespace(
            initialize=lambda **k: True,
            account_info=lambda: SimpleNamespace(login=1, server="S"),
            positions_get=lambda: [SimpleNamespace(ticket=7)])
        entry = {"profile": "新名", "terminal": "t", "account": account, "hwnd": None}
        monitor._known = {"新名"}
        positions = monitor._read_account(mt, entry)
        self.assertEqual([int(p.ticket) for p in positions], [7])
        self.assertEqual(monitor._targets[7]["profile"], "新名")
        self.assertTrue(monitor._has_position["新名"])


if __name__ == "__main__":
    unittest.main()
