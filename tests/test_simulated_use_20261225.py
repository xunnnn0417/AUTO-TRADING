"""Found by simulating a user (2026-12-25): things that held the window or
looked unfinished. Everything here is offline: made-up rows, no platform."""
import inspect
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QStyle, QStyleOptionButton

from trading_helper import gui, side_panel, ui_theme
from trading_helper.close_history import CloseHistory, history_widget

import test_compact_followup_controls as fixtures    # its window, not its tests: the class is not named here


def event_names(*functions) -> set[str]:
    return {name for function in functions for name in re.findall(r"QEvent\.([A-Za-z]+)", inspect.getsource(function))}


class ApplicationFilterTests(unittest.TestCase):
    """Both filters sit on the application: every event of the program comes
    through them. They leave at once for what they never act on - and must
    list every event they do act on, or that part would silently stop."""

    def test_main_window_lists_every_event_it_acts_on(self):
        named = event_names(gui.TradingHelperApp.eventFilter)
        listed = {kind.name for kind in gui.TradingHelperApp._FILTERED_EVENTS}
        self.assertEqual(named - listed, set())

    def test_side_panel_lists_every_event_it_acts_on(self):
        named = event_names(side_panel.SideQuickPanel.eventFilter, side_panel.SideQuickPanel._live_drag)
        listed = {kind.name for kind in side_panel.SideQuickPanel._FILTERED_EVENTS}
        self.assertEqual(named - listed, set())

    def test_other_events_leave_before_anything_is_looked_at(self):
        class Untouchable:
            """Any attribute read would be the filter going on."""
            _FILTERED_EVENTS = gui.TradingHelperApp._FILTERED_EVENTS

            def __getattr__(self, name):
                raise AssertionError(f"looked at {name}")

        for kind in (QEvent.Paint, QEvent.Timer, QEvent.MouseMove, QEvent.LayoutRequest, QEvent.ChildAdded):
            with self.subTest(kind=kind.name):
                self.assertFalse(gui.TradingHelperApp.eventFilter(Untouchable(), None, QEvent(kind)))
        Untouchable._FILTERED_EVENTS = side_panel.SideQuickPanel._FILTERED_EVENTS
        for kind in (QEvent.Paint, QEvent.Timer, QEvent.Show, QEvent.LayoutRequest):
            with self.subTest(side=kind.name):
                self.assertFalse(side_panel.SideQuickPanel.eventFilter(Untouchable(), None, QEvent(kind)))


class RecordListTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = CloseHistory(Path(folder.name) / "history.json")
        now = time.time()
        for index in range(30):
            at = now - 60 * (index * 7 + 3)
            self.store.upsert(dict(close_id=f"row-{index}", profile="考試", outcome="tp", side="external",
                                   entry_at=at - 900, closed_at=at, daily_pnl="+10.00"))
        self.view = history_widget(self.store)
        self.view.resize(900, 420)
        self.view.show()
        self.addCleanup(self.view.close)
        QApplication.processEvents()
        self.bar = self.view.scroll.verticalScrollBar()

    def cards(self):
        return [card for card, _row in self.view._cards.values()]

    def test_a_click_changes_that_row_only_and_the_list_stays(self):
        self.bar.setValue(self.bar.maximum() // 2)      # not the very end: closing a row again shortens the list
        QApplication.processEvents()
        before, at = self.cards(), self.bar.value()
        self.assertGreater(at, 0)
        key = list(self.view._cards)[-3]
        QTest.mouseClick(self.view._cards[key][0], Qt.LeftButton)
        QApplication.processEvents()
        after = self.cards()
        self.assertEqual(sum(old is new for old, new in zip(before, after)), len(before) - 1)
        self.assertEqual(self.bar.value(), at)
        self.assertTrue(self.view.toggled[key])
        # and back: again only that row
        QTest.mouseClick(self.view._cards[key][0], Qt.LeftButton)
        QApplication.processEvents()
        self.assertFalse(self.view.toggled[key])
        self.assertEqual(self.bar.value(), at)

    def test_a_changed_record_or_more_rows_keep_the_place(self):
        self.bar.setValue(self.bar.maximum())
        QApplication.processEvents()
        at = self.bar.value()
        self.view.refresh()                 # what a record written meanwhile does
        QApplication.processEvents()
        self.assertEqual(self.bar.value(), at)
        self.view.more()                    # 載入更多
        QApplication.processEvents()
        self.assertEqual(self.bar.value(), at)
        self.assertEqual(len(self.cards()), 30)

    def test_another_order_starts_from_the_top(self):
        self.bar.setValue(self.bar.maximum())
        QApplication.processEvents()
        self.view.toggle_sort()
        QApplication.processEvents()
        self.assertEqual(self.bar.value(), 0)

    def test_header_is_level_and_rows_never_scroll_sideways(self):
        self.assertEqual(self.view.sort_button.y(), self.view.filter.y())
        self.assertEqual(self.view.scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)


class LooksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.CompactFollowUpControlsTests.setUp(self)
        self.addCleanup(lambda: fixtures.CompactFollowUpControlsTests.tearDown(self))

    def test_status_line_is_one_line(self):
        self.w.log("目前方案尚未填入網址。\n請到「編輯」貼上網址。")
        shown = self.w.recent_status.text()
        self.assertNotIn("\n", shown)
        self.assertIn("目前方案尚未填入網址。 請到「編輯」貼上網址。", shown)
        self.assertIn("\n請到「編輯」貼上網址。", self.w.log_text.toPlainText())    # the record keeps it as written

    def test_check_boxes_of_the_main_screen_are_one_size(self):
        self.w.show()
        QApplication.processEvents()
        sizes = set()
        for box in self.w.findChildren(QCheckBox):
            if box.isVisible():
                option = QStyleOptionButton()
                box.initStyleOption(option)
                sizes.add(box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box).size().toTuple())
        self.assertEqual(sizes, {(16, 16)})

    def test_settings_defaults_use_lab_colours_whatever_windows_uses(self):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        scroll = dialog.findChild(gui.QScrollArea, "settingsDefaultsScroll")
        self.assertEqual(scroll.widget().objectName(), "settingsDefaultsBody")
        for name in ("QScrollArea#settingsDefaultsScroll", "QWidget#settingsDefaultsBody", "QRadioButton::indicator:checked"):
            self.assertIn(name, ui_theme.DIALOG_THEME)

    def test_no_english_close_button(self):
        seen = []

        def exec_(dialog):
            seen.extend(button.text() for box in dialog.findChildren(QDialogButtonBox) for button in box.buttons())
            return 0

        with patch.object(gui.ThemedDialog, "exec", exec_):
            self.w.open_help()
            self.w.daily_pnl_history_button.click()
        self.assertEqual(seen, ["關閉", "關閉"])


if __name__ == "__main__":
    unittest.main()
