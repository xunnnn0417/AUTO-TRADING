"""Plain faults of the look (fourth round of simulated use, 2026-12-26):
the bottom line that stayed at 「讀取…中」, two 方案 names that looked the
same when cut, the phone's long name over its title, and words about a
part that is switched off. Offline only."""
import re
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QStyle, QStylePainter, QTextBrowser

from trading_helper import compact_controls, gui, remote_mobile
from trading_helper.compact_controls import HoverStageCombo, LiveProfileCombo

from test_wrong_use_20261225 import WindowCase

ALIKE = ("FTMO_100k_考試", "FTMO_100k_實戰")       # made-up names, the same until the end


class DrawnText(QPainter):
    """The painter of the small lists, noting the text it is given (the test
    machines draw every letter as the same box: pictures tell nothing)."""
    seen = []

    def drawText(self, *args):
        DrawnText.seen.append(args[-1])
        return super().drawText(*args)


class DrawnLabel(QStylePainter):
    """The same for the main window's lists."""
    seen = []

    def drawControl(self, element, option):
        if element == QStyle.CE_ComboBoxLabel:
            DrawnLabel.seen.append(option.currentText)
        return super().drawControl(element, option)


class BottomLineTests(WindowCase):
    """重新讀取 was over and the line at the bottom still said
    「讀取場內 cTrader 餘額中……」."""

    def end(self, *message):
        self.w.log("讀取場內 cTrader 餘額中……")
        with patch.object(self.w, "_publish_balance_note"):
            self.w._sheet_balance_sync().finish(*message)
        self.qtapp.processEvents()
        return self.w.recent_status.text()

    def test_it_says_how_the_reread_ended(self):
        line = self.end("已重新讀取並計算，餘額與每日盈虧皆無變動，不需更新。")
        self.assertIn("皆無變動，不需更新", line)
        self.assertNotIn("餘額中", line)

    def test_a_message_of_two_lines_is_one_line_there(self):
        line = self.end("試算表已讀取；\n場內餘額讀取失敗。")
        self.assertIn("試算表已讀取； 場內餘額讀取失敗。", line)

    def test_an_end_with_nothing_to_say_adds_no_line(self):
        with patch.object(self.w, "log") as log:
            self.w._sheet_balance_sync().finish()
        log.assert_not_called()


class NamesCutInTheMiddleTests(WindowCase):
    """「FTMO_100k_考試」 and 「FTMO_100k_實戰」 were both 「FTMO_1…」."""

    def drawn(self, combo, painter, where, name):
        """What the list really draws for each of its names."""
        out = []
        with patch.object(where, name, painter):
            for row in range(combo.count()):
                combo.setCurrentIndex(row)
                del painter.seen[:]
                combo.grab()
                out.append("".join(painter.seen))
        return out

    def test_the_side_panel_shows_two_such_names_differently(self):
        no_network = patch("trading_helper.calendar_events.EconomicCalendar.refresh")
        no_network.start()
        self.addCleanup(no_network.stop)
        self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        combo = self.w.side_panel.profile_selector
        combo.blockSignals(True)                 # only what it draws: no 方案 is switched
        self.addCleanup(combo.blockSignals, False)
        combo.clear()
        combo.addItems(ALIKE)
        for name in ALIKE:                       # they do not fit: this is about the cut
            self.assertGreater(combo.fontMetrics().horizontalAdvance(name), combo.width() - 23)
        first, second = self.drawn(combo, DrawnText, compact_controls, "QPainter")
        self.assertNotEqual(first, second)
        self.assertTrue(first.endswith("試") and second.endswith("戰"), (first, second))
        self.assertIn("…", first)
        # 階段 beside it is cut as before, at the end
        self.assertEqual(self.w.side_panel.stage_selector.cut_at, Qt.ElideRight)

    def test_the_main_list_shows_two_such_names_differently(self):
        combo = gui.DraggableProfileCombo()
        self.addCleanup(combo.deleteLater)
        combo.addItems(ALIKE)
        combo.resize(90, 30)                     # narrower than either name
        first, second = self.drawn(combo, DrawnLabel, gui, "QStylePainter")
        self.assertNotEqual(first, second)
        self.assertTrue(first.endswith("試") and second.endswith("戰"), (first, second))

    def test_any_other_list_of_the_main_window_is_cut_at_the_end_as_before(self):
        combo = gui.ChevronCombo()
        self.addCleanup(combo.deleteLater)
        combo.addItems(ALIKE)
        combo.resize(90, 30)
        first, second = self.drawn(combo, DrawnLabel, gui, "QStylePainter")
        self.assertEqual(first, second)
        self.assertTrue(first.endswith("…"), first)

    def test_the_position_list_cuts_the_same_way_and_other_lists_do_not_change(self):
        self.assertEqual(LiveProfileCombo.cut_at, Qt.ElideMiddle)
        self.assertEqual(self.w.profile_combo.cut_at, Qt.ElideMiddle)
        self.assertEqual(HoverStageCombo.cut_at, Qt.ElideRight)          # 階段 and the like
        self.assertEqual(gui.ChevronCombo.cut_at, Qt.ElideRight)

    def test_a_name_that_fits_is_shown_whole(self):
        combo = HoverStageCombo()
        self.addCleanup(combo.deleteLater)
        combo.cut_at = Qt.ElideMiddle
        self.assertEqual(combo.fontMetrics().elidedText("短名", combo.cut_at, combo.width() - 23), "短名")


class PhoneLongNameTests(unittest.TestCase):
    """A long 方案 name was drawn over the 「目前持倉」 title on the phone."""

    def rule(self, selector):
        found = re.search(re.escape(selector) + r"\{([^}]*)\}", remote_mobile.CSS)
        self.assertIsNotNone(found, selector)
        return found.group(1)

    def test_the_name_has_an_end_and_leaves_the_title_its_room(self):
        self.assertIn("max-width:calc(100% - 88px)", self.rule(".lp-right"))
        name = self.rule("#lpName")
        for part in ("overflow:hidden", "text-overflow:ellipsis", "white-space:nowrap", "min-width:0"):
            self.assertIn(part, name)
        self.assertIn("min-width:0", self.rule(".lp-pick"))


class SwitchedOffPartTests(WindowCase):
    """TradingView is switched off: Help sent to a 「校準 TradingView」 key
    that is not there, 顯示設定 had a tick for it."""

    def help_text(self):
        with patch.object(gui.ThemedDialog, "exec", return_value=0), \
                patch.object(gui.ThemedDialog, "show"):
            before = set(self.w.findChildren(QTextBrowser))
            self.w.open_help()
        new = [box for box in self.w.findChildren(QTextBrowser) if box not in before]
        self.assertEqual(len(new), 1)
        self.addCleanup(new[0].window().deleteLater)
        return new[0].toPlainText()

    def test_help_does_not_speak_of_it(self):
        self.assertFalse(gui.TRADINGVIEW_ENABLED)
        text = self.help_text()
        self.assertNotIn("TradingView", text)
        self.assertNotIn("TV", text)
        self.assertIn("校準 cTrader、校準 MT5。", text)          # and no gap where a line ended
        self.assertIn("可作為手動價格。", text)

    def test_help_keeps_it_when_it_is_switched_on(self):
        with patch.object(gui, "TRADINGVIEW_ENABLED", True):
            text = self.help_text()
        self.assertIn("校準 TradingView", text)

    def test_the_display_menu_has_no_tick_for_it(self):
        self.assertTrue(self.w.tv_draw_internal.isHidden())
        self.assertNotIn("TradingView", self.w.display_settings_button.toolTip())
        self.assertFalse(self.w.show_calibration_badges.isHidden())      # the other ticks stay


if __name__ == "__main__":
    unittest.main()
