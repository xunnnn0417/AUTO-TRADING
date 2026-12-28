"""Side panel integration with isolated profiles and stubbed I/O only."""
import unittest
from dataclasses import replace
from decimal import Decimal
from datetime import datetime, timedelta
from unittest.mock import patch

from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as fixtures
from test_fill_workflow_guards import sample
from trading_helper import gui
from trading_helper.side_panel import SideQuickPanel
from trading_helper.calendar_events import CalendarEvent, UTC, SOURCE_URLS


class SidePanelTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def open_panel(self):
        no_network = patch('trading_helper.calendar_events.EconomicCalendar.refresh')
        no_network.start()
        self.addCleanup(no_network.stop)
        self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        return self.w.side_panel


    def test_hovering_a_profile_shows_its_full_name(self):
        from PySide6.QtCore import Qt
        panel = self.open_panel()
        panel.sync_from_main()
        combo = panel.profile_selector
        self.assertTrue(panel.testAttribute(Qt.WA_AlwaysShowToolTips))   # even when not focused
        from trading_helper.compact_controls import HoverStageCombo
        probe = HoverStageCombo()                     # same control, without switching 方案
        probe.addItems(["Lark_50k_exam_phase_two_long_name", "ab"])
        self.assertTrue(probe.name_is_cut())          # cut off: hovering shows it in full
        probe.setCurrentIndex(1)
        self.assertFalse(probe.name_is_cut())         # fits: nothing pops up
        live = panel.live_profile
        live.show_payload({"profile": "Lark_50k_考試", "choices": []}, "Lark_50k_考試")
        panel.live_flyout.resize(380, 160)
        panel.live_flyout.layout().activate()
        self.assertGreater(live.width(), 74)          # uses the header's room
        for index in range(combo.count()):
            self.assertEqual(combo.itemData(index, Qt.ToolTipRole), combo.itemText(index))

    def test_late_window_move_is_redocked_after_geometry_events_settle(self):
        panel = self.open_panel()
        area = panel._screen.availableGeometry()
        for collapsed in (False, True, False):
            panel.set_collapsed(collapsed)
            # Reproduce the screenshot: an expanded panel retains the parked
            # handle's x-coordinate after a late native geometry update.
            panel.move(area.right()-27, panel.y())
            self.qtapp.processEvents()
            self.qtapp.processEvents()
            self.assertLessEqual(panel.frameGeometry().right(), area.right())
            self.assertGreaterEqual(panel.frameGeometry().left(), area.left())

    def test_live_pnl_button_opens_a_panel_on_the_left_until_closed(self):
        panel = self.open_panel()
        self.assertTrue(panel.live_button.isVisible())
        panel.live_button.setChecked(True)
        self.qtapp.processEvents()
        self.assertTrue(panel.live_flyout.isVisible())
        self.assertLess(panel.live_flyout.x(), panel.x())
        self.assertIsNone(panel.live_bar.state)  # says 「目前沒有持倉」
        # Clicking elsewhere does not close it; its collapse tab does.
        panel.update_button.setFocus()
        self.qtapp.processEvents()
        self.assertTrue(panel.live_flyout.isVisible())
        panel.live_collapse.click()
        self.qtapp.processEvents()
        self.assertFalse(panel.live_flyout.isVisible())
        self.assertFalse(panel.live_button.isChecked())

    def test_live_panel_stays_alone_beside_the_ball_when_collapsed(self):
        panel = self.open_panel()
        panel.live_button.setChecked(True)
        panel.events_button.setChecked(True)
        panel.set_collapsed(True)
        self.qtapp.processEvents()
        self.assertTrue(panel.live_flyout.isVisible())      # only 目前持倉 stays
        self.assertFalse(panel.event_flyout.isVisible())
        self.assertLess(panel.live_flyout.x(), panel.x())   # left of the ball
        # The ball cannot be picked up while 目前持倉 is open beside it.
        panel._handle_pointer = panel.handle.mapToGlobal(panel.handle.rect().center())
        panel._begin_handle_drag()
        self.assertFalse(panel._handle_dragging)
        panel._handle_pointer = None
        panel.hide()                                         # hidden for an operation
        self.assertFalse(panel.live_flyout.isVisible())
        panel.show()
        self.qtapp.processEvents()
        self.assertTrue(panel.live_flyout.isVisible())

    def test_open_position_at_start_up_opens_live_pnl_once(self):
        panel = self.open_panel()
        panel.live_button.setChecked(False)
        panel._auto_live_done = False
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": None})
        self.assertFalse(panel.live_button.isChecked())          # no position: stays closed
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": {"external": {"sl": -5, "tp": 2, "pnl": -1}, "internal": {"sl": -5, "tp": 8, "pnl": 1}, "sl_price": 1.0, "tp_price": 2.0, "entry_price": 1.5, "price": 1.6, "zero": 0.5, "x": 0.6}})
        self.assertTrue(panel.live_button.isChecked())
        panel.live_button.setChecked(False)                      # user closes it
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": {"external": {"sl": -5, "tp": 2, "pnl": -1}, "internal": {"sl": -5, "tp": 8, "pnl": 1}, "sl_price": 1.0, "tp_price": 2.0, "entry_price": 1.5, "price": 1.6, "zero": 0.5, "x": 0.6}})
        self.assertFalse(panel.live_button.isChecked())          # only once

    def test_new_position_later_opens_live_pnl_only(self):
        panel = self.open_panel()
        panel._auto_live_done = True                             # start-up window is over
        panel.live_button.setChecked(False)
        state = {"external": {"sl": -5, "tp": 2, "pnl": -1}, "internal": {"sl": -5, "tp": 8, "pnl": 1},
                 "sl_price": 1.0, "tp_price": 2.0, "entry_price": 1.5, "price": 1.6, "zero": 0.5, "x": 0.6}
        collapsed = panel.collapsed
        panel._show_live({"profile": "方案B", "choices": [], "state": None})
        self.assertFalse(panel.live_button.isChecked())
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertTrue(panel.live_button.isChecked())           # new position: 目前持倉 shows
        self.assertEqual(panel.collapsed, collapsed)             # the panel itself is unchanged
        panel.live_button.setChecked(False)
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertFalse(panel.live_button.isChecked())          # closed by hand: stays closed
        # A closed card of another 方案 shown and gone again is not a new position.
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": None})
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertFalse(panel.live_button.isChecked())
        panel._show_live({"profile": "方案B", "choices": [], "state": None})
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertTrue(panel.live_button.isChecked())           # the next new position

    def test_next_position_after_a_closed_card_opens_live_pnl_again(self):
        # 真金: closed by SL (the 「已結束」 card is listed like a choice), the
        # user folds 目前持倉, then enters again on the same 方案.
        panel = self.open_panel()
        panel._auto_live_done = True
        name = self.w.profiles.active_name
        state = dict(external=dict(sl=-35, tp=50, pnl=12), internal=dict(sl=-22, tp=30, pnl=-4),
                     x=.6, zero=.4, sl_price=5, tp_price=25, entry_price=10, price=10)
        self.w._on_live_raw({"profile": name, "choices": [], "state": None})
        self.w._on_live_raw({"profile": name, "choices": [name], "state": state})
        self.assertTrue(panel.live_button.isChecked())           # first position
        with patch.object(self.w, "_after_close_update"), \
             patch.object(self.w, "_after_close_background"), \
             patch.object(gui.QTimer, "singleShot"):
            self.w._live_pnl_closed({"profile": name, "ticket": 1, "outcome": "sl"})
        self.w._on_live_raw({"profile": name, "choices": [], "state": None})
        self.assertIn(name, self.w.live_pnl_payload["choices"])  # the card
        panel.live_button.setChecked(False)                      # folded by hand
        self.w._on_live_raw({"profile": name, "choices": [name], "state": state})
        self.assertIsNone(self.w.shown_after_close_card())
        self.assertTrue(panel.live_button.isChecked())           # opens again by itself

    def test_new_position_waits_while_the_panel_is_hidden_or_switched_off(self):
        panel = self.open_panel()
        panel._auto_live_done = True
        panel.live_button.setChecked(False)
        state = {"external": {"sl": -5, "tp": 2, "pnl": -1}, "internal": {"sl": -5, "tp": 8, "pnl": 1},
                 "sl_price": 1.0, "tp_price": 2.0, "entry_price": 1.5, "price": 1.6, "zero": 0.5, "x": 0.6}
        panel._show_live({"profile": "方案B", "choices": [], "state": None})
        panel.hide()                                             # hidden while a platform is operated
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertFalse(panel.live_button.isChecked())
        panel.show()
        panel._open_live_when_free()
        self.assertTrue(panel.live_button.isChecked())           # opens once the panel is back
        panel.live_button.setChecked(False)
        self.w.side_panel_checkbox.setChecked(False)
        panel._show_live({"profile": "方案B", "choices": [], "state": None})
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": state})
        self.assertFalse(panel.live_button.isChecked())          # 側邊快捷 off: never on its own

    def test_live_profile_name_is_plain_with_one_and_a_dropdown_with_two(self):
        panel = self.open_panel()
        panel._open_live_when_free = lambda: None                # only the name is tested here
        combo = panel.live_profile
        panel._show_live({"profile": "方案B", "choices": ["方案B"], "state": None})
        self.assertEqual(combo.currentText(), "方案B")
        self.assertTrue(combo.locked)                     # no arrow, no hover, no click
        QTest.mouseClick(combo, Qt.LeftButton)
        self.assertFalse(combo.view().isVisible())
        panel._show_live({"profile": "方案B", "choices": ["方案A", "方案B"], "state": None})
        self.assertFalse(combo.locked)
        with patch.object(self.w, "set_live_preference") as prefer:
            combo.textActivated.emit("方案A")
        prefer.assert_called_once_with("方案A")

    def test_profit_target_note_puts_the_mark_on_daily_pnl(self):
        panel = self.open_panel()
        note = '已達到獲利目標,如有開啟來回打請確認當天起始階段是否在前一天的每日最大虧損附近'
        with patch.object(self.w, '_balance_warning_active', return_value=True), \
             patch.object(self.w, '_balance_range_warning_detail', return_value=note):
            panel.sync_from_main()
            self.assertFalse(panel.warnings['daily_pnl'].isHidden())
            self.assertTrue(panel.warnings['internal_balance'].isHidden())
            self.assertTrue(panel._update_warning_content('daily_pnl'))
            self.assertIn('每日獲利', panel.warning_title.text())

    def test_double_click_on_the_ball_opens_only_the_live_panel(self):
        from PySide6.QtTest import QTest
        panel = self.open_panel()
        panel.set_collapsed(True)
        self.qtapp.processEvents()
        # As Windows sends it: press, release, DOUBLE-CLICK, release.
        QTest.mouseClick(panel.handle, Qt.LeftButton)
        centre = QPointF(panel.handle.rect().center())
        glob = QPointF(panel.handle.mapToGlobal(panel.handle.rect().center()))
        for kind, buttons in ((QEvent.MouseButtonDblClick, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            QApplication.sendEvent(panel.handle, QMouseEvent(kind, centre, glob, Qt.LeftButton, buttons, Qt.NoModifier))
        self.qtapp.processEvents()
        self.assertTrue(panel.collapsed)                 # panel stays parked
        self.assertTrue(panel.live_flyout.isVisible())   # 目前持倉 alone
        QTest.qWait(panel._click_timer.interval() + 50)
        self.assertTrue(panel.collapsed)
        # A single click still opens the side panel (after the short wait).
        QTest.mouseClick(panel.handle, Qt.LeftButton)
        QTest.qWait(panel._click_timer.interval() + 50)
        self.assertFalse(panel.collapsed)

    def test_live_and_events_stack_in_one_column_beside_the_panel(self):
        panel = self.open_panel()
        panel.live_button.setChecked(True)
        panel._expand_events(True)
        self.qtapp.processEvents()
        live, events = panel.live_flyout.geometry(), panel.event_flyout.geometry()
        self.assertEqual(live.right(), events.right())       # same column
        self.assertLessEqual(live.bottom(), events.top())    # stacked, no overlap
        self.assertEqual(live.width(), events.width())       # same width
        # Notifications go left of both panels, never on top of them.
        self.assertLessEqual(panel.popup_left_edge(), min(live.left(), events.left()))
        panel.live_button.setChecked(False)
        self.qtapp.processEvents()
        self.assertGreater(panel.event_flyout.height(), events.height())  # full height again

    def test_periodic_sync_repairs_native_drift_even_without_qt_move_events(self):
        panel = self.open_panel()
        with patch('trading_helper.side_panel.ensure_native_sidebar') as repair:
            panel.sync_from_main()
            repair.assert_called_once()
            self.assertIs(repair.call_args.args[0], panel)
            panel._handle_dragging = True
            repair.reset_mock()
            panel.sync_from_main()
            repair.assert_not_called()
            panel._handle_dragging = False

    def test_exact_native_place_is_never_fought_over(self):
        """90 % x 125 %: Qt's rounded place and the exact pixel are 1 px apart;
        moving between the two made the whole side trembled for ever."""
        from PySide6.QtCore import QEvent, QObject
        panel = self.open_panel()
        area = panel._screen.availableGeometry()
        exact = area.right() - panel.width()         # 1 px left of Qt's place

        class Moves(QObject):
            count = 0

            def eventFilter(self, _watched, event):
                self.count += event.type() == QEvent.Move
                return False
        moves = Moves()
        panel.installEventFilter(moves)
        with patch('trading_helper.side_panel.ensure_native_sidebar',
                   side_effect=lambda w, *_: w.x() == exact or w.move(exact, w.y())):
            panel.move(exact - 40, panel.y())
            QTest.qWait(60)
            self.assertEqual(panel.x(), exact)
            moves.count = 0
            for _ in range(5):
                panel.sync_from_main()
                QTest.qWait(30)
        self.assertEqual(moves.count, 0)
        self.assertEqual(panel.x(), exact)

    def test_shared_drafts_placeholders_and_enter_use_existing_update_flow(self):
        panel = self.open_panel()
        self.w.instruction = sample()
        self.w._show_instruction(self.w.instruction)
        panel.sync_from_main()
        self.assertEqual(panel.inputs['internal_balance'].placeholderText(), '50000')
        QTest.keyClicks(panel.inputs['daily_pnl'], '=+10')
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '=+10')
        self.w.parameter_inputs['daily_pnl'].setText('123')
        panel.sync_from_main()
        self.assertEqual(panel.inputs['daily_pnl'].text(), '123')
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            QTest.keyClick(panel.inputs['daily_pnl'], Qt.Key_Return)
        write.assert_called_once()

    def test_direction_and_fill_delegate_without_second_trade_path(self):
        panel = self.open_panel()
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            panel.direction.setCurrentIndex(1)
        self.assertEqual(self.w.internal_direction_input.currentData(), 'SELL')
        write.assert_called_once()
        with patch.object(self.w, '_launch_fill') as launch:
            panel.fill_button.click()
        launch.assert_called_once_with(('internal', 'external'))

    def test_sidebar_stage_mirrors_options_and_uses_main_setting_flow(self):
        from trading_helper.sheet_preferences import TradeSheetSettings
        panel = self.open_panel()
        settings = TradeSheetSettings('第一階段', ('第一階段','真金階段'),
                                     dict(C2=False,B6=False,E14=True))
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(),settings,''))
        with patch.object(self.w, '_confirm_trade_setting') as change:
            panel.sync_from_main()
            change.assert_not_called()
            self.assertEqual(panel.stage_selector.currentText(),'第一階段')
            panel.stage_selector.setCurrentText('真金階段')
            change.assert_called_once_with('A4','真金階段')
        self.w._trade_settings_busy = True
        panel.sync_from_main()
        self.assertFalse(panel.stage_selector.isEnabled())
        self.w._trade_settings_busy = False

    def test_sidebar_product_mirrors_main_and_uses_main_setting_flow(self):
        from trading_helper.sheet_preferences import TradeSheetSettings, PRODUCT_SETTING
        panel = self.open_panel()
        settings = TradeSheetSettings('第一階段', ('第一階段',), dict(C2=False, B6=False, E14=True),
                                      '黃金', ('黃金', 'NAS100'))
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(), settings, ''))
        with patch.object(self.w, '_confirm_trade_setting') as change:
            panel.sync_from_main()
            change.assert_not_called()
            self.assertEqual([panel.product.itemText(i) for i in range(panel.product.count())],
                             ['GOLD', 'NAS100'])     # same labels as the main window
            self.assertEqual(panel.product.currentText(), 'GOLD')
            self.assertTrue(panel.product.isEnabled())
            panel.product.setCurrentIndex(1)
            change.assert_called_once_with(PRODUCT_SETTING, 'NAS100')   # D2 keeps its own text
        self.w._trade_settings_busy = True
        panel.sync_from_main()
        self.assertFalse(panel.product.isEnabled())
        self.w._trade_settings_busy = False
        # No D2 list (old sheet / CSV): shown, never switchable.
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(), None, ''))
        self.w.data_labels['symbol'].setText('XAUUSD')
        panel.sync_from_main()
        self.assertEqual(panel.product.currentText(), 'XAUUSD')
        self.assertFalse(panel.product.isEnabled())

    def test_close_and_home_sit_beside_expected_sl_and_fill_has_its_own_row(self):
        panel = self.open_panel()
        panel.sync_from_main()
        panel._fit_contents()
        self.qtapp.processEvents()
        def box(widget):
            top_left = widget.mapTo(panel, widget.rect().topLeft())
            return top_left.x(), top_left.y(), widget.width(), widget.height()
        sl = box(panel.inputs['expected_sl_combined'])
        close, home, fill = box(panel.close_both_button), box(panel.home_button), box(panel.fill_button)
        daily = box(panel.inputs['daily_pnl'])
        self.assertEqual(sl[2], daily[2])                        # 預期 SL keeps the half width
        self.assertEqual((close[3], home[3]), (36, 36))
        self.assertLess(abs((close[1] + 18) - (sl[1] + sl[3] / 2)), 2)   # same row as 預期 SL
        self.assertEqual(close[0], daily[0])                     # right half, edge to edge
        self.assertEqual(home[0] + home[2], daily[0] + daily[2])
        self.assertEqual((panel.close_both_button.text(), panel.home_button.text()), ('平倉', '主頁'))
        self.assertGreater(fill[1], sl[1] + sl[3])               # 填入兩邊 below, on its own
        self.assertEqual(fill[2], daily[0] + daily[2] - sl[0])
        with patch.object(panel, 'open_main') as open_main:
            panel.home_button.clicked.disconnect()
            panel.home_button.clicked.connect(open_main)
            panel.home_button.click()
        open_main.assert_called_once()

    def test_stage_popup_keyboard_selection_keeps_the_shared_stage_action(self):
        from trading_helper.sheet_preferences import TradeSheetSettings
        panel = self.open_panel()
        settings = TradeSheetSettings('第一階段', ('第一階段', '真金階段'), dict(C2=False, B6=False, E14=True))
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(), settings, ''))
        panel.sync_from_main()
        combo = panel.stage_selector
        with patch.object(self.w, '_confirm_trade_setting') as change:
            combo.showPopup()
            self.qtapp.processEvents()
            self.assertTrue(combo.view().isVisible())
            QTest.keyClick(combo.view(), Qt.Key_Down)
            QTest.keyClick(combo.view(), Qt.Key_Return)
            self.qtapp.processEvents()
            self.assertFalse(combo.view().isVisible())
            self.assertEqual(combo.currentText(), '真金階段')
            change.assert_called_once_with('A4', '真金階段')

    def test_sidebar_has_only_one_seconds_countdown_without_more_source_requests(self):
        panel = self.open_panel()
        now = datetime.now(UTC)
        panel.calendar.events = [CalendarEvent(now+timedelta(seconds=42),'USD','CPI')]
        with patch('trading_helper.side_panel.datetime') as clock, \
                patch.object(panel.calendar,'refresh') as refresh:
            clock.now.return_value = now
            panel.update_event_summary()
            self.assertIn('42 秒',panel.events_button.text())
            clock.now.return_value = now+timedelta(seconds=1)
            panel.update_event_summary()
            self.assertIn('41 秒',panel.events_button.text())
            refresh.assert_not_called()
        self.assertEqual(panel.summary_timer.interval(),1000)
        self.assertTrue(panel.event_view.countdown_label.isHidden())
        self.assertFalse(panel.event_view.countdown_timer.isActive())

    def test_profile_values_ruler_and_enabled_state_are_mirrored(self):
        panel = self.open_panel()
        self.w.instruction = sample()
        self.w._show_instruction(self.w.instruction)
        panel.sync_from_main()
        self.assertEqual(panel.lots['internal'].text(), '0.40')
        self.assertEqual(panel.ruler.state, self.w.account_ruler.state)
        self.w.instruction = None
        self.w.data_labels['internal_lot'].setText('—')
        self.w._refresh_ruler()
        self.w._active_tasks = 1
        panel.sync_from_main()
        self.assertEqual(panel.lots['internal'].text(), '—')
        self.assertIsNone(panel.ruler.state)
        self.assertFalse(panel.fill_button.isEnabled())
        self.assertTrue(all(not entry.isEnabled() for entry in panel.inputs.values()))
        self.w._active_tasks = 0

    def test_collapse_dock_operation_visibility_and_shutdown(self):
        panel = self.open_panel()
        width = panel.width()
        panel.set_collapsed(True)
        self.assertLess(panel.width(), width)
        panel.set_collapsed(False)
        self.assertEqual(panel.width(), width)
        self.w._hide_for_operation()
        self.assertFalse(panel.isVisible())
        self.w._restore_after_operation()
        self.assertTrue(panel.isVisible())
        self.w.close()
        self.assertFalse(panel.isVisible())
        self.assertFalse(panel.sync_timer.isActive())

    def test_side_fill_collapses_stays_collapsed_and_does_not_restore_main(self):
        panel = self.open_panel()
        def pending_fill(roles):
            self.assertEqual(roles, ('internal', 'external'))
            self.w._active_tasks = 1
            self.w._hide_for_operation()
        with patch.object(self.w, '_launch_fill', side_effect=pending_fill):
            panel.fill_button.click()
        self.assertTrue(panel.collapsed)
        self.w._active_tasks = 0
        self.w._restore_after_operation()
        # Not brought back to the front: only minimised, keeping its taskbar button.
        self.assertTrue(self.w.isMinimized())
        self.assertTrue(panel.isVisible())
        self.assertTrue(panel.collapsed)
        # Opening the main UI explicitly restores its original behavior.
        panel.open_main()
        self.assertTrue(panel.collapsed)
        self.assertFalse(self.w._side_fill_active)
        panel.set_collapsed(False)
        with patch.object(self.w, '_launch_fill'):
            self.w.fill_both()
        self.w._hide_for_operation()
        self.w._restore_after_operation()
        self.assertTrue(self.w.isVisible())
        self.assertFalse(panel.collapsed)

    def test_default_on_preference_toggle_and_startup_off_has_no_panel(self):
        self.assertTrue(self.w.side_panel_checkbox.isChecked())
        panel = self.open_panel()
        self.w.toggle_side_panel(False)
        self.assertFalse(panel.isVisible())
        self.assertFalse(panel.event_timer.isActive())
        self.assertFalse(self.w.store.data['ui']['side_panel_enabled'])
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.initialize_side_panel()
        self.assertFalse(panel.isVisible())

    def test_update_uses_existing_write_or_read_and_event_content_is_plain(self):
        panel = self.open_panel()
        with patch.object(self.w, 'read_sheet') as read, \
             patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            panel.update_button.click()
        read.assert_called_once()
        self.w.parameter_inputs['internal_balance'].setText('51000')
        with patch.object(self.w, '_write_trade_parameter_values') as write, \
             patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            panel.update_button.click()
        write.assert_called_once()
        panel.calendar.events = [CalendarEvent(datetime.now(UTC) + timedelta(hours=1), 'EUR', '<b>Rate</b>')]
        panel.calendar.fetched_at = datetime.now(UTC)
        panel.calendar.source_times = dict.fromkeys(SOURCE_URLS, datetime.now(UTC))
        panel.update_events()
        self.assertIn('1 小時', panel.events_button.text())
        self.assertFalse(panel.event_rows.openExternalLinks())
        self.assertIn('<b>Rate</b>', panel.event_rows.text())
        self.assertIn('&lt;b&gt;Rate&lt;/b&gt;', panel.event_rows.toHtml())
        panel.calendar.error = '暫時無法更新'
        panel.update_events()
        self.assertIn('待更新', panel.event_status.text())
        self.assertNotIn('jin10', panel.event_rows.text().lower())

    def test_placeholder_and_corner_warnings_share_main_conditions_and_actions(self):
        panel = self.open_panel()
        self.w.instruction = replace(sample(), original_sl_points=Decimal('-12'),
                                     expected_sl_points=Decimal('-8.92'))
        self.w._show_instruction(self.w.instruction)
        panel.sync_from_main()
        self.assertEqual(panel.inputs['expected_sl_combined'].placeholderText(), '-8.92')
        self.assertFalse(panel.warnings['expected_sl_combined'].isHidden())
        with patch.object(self.w, '_show_expected_sl_warning') as explain:
            QTest.mouseClick(panel.warnings['expected_sl_combined'], Qt.LeftButton)
        explain.assert_called_once()                 # the main screen's own question
        self.assertFalse(panel.warning_flyout.isVisible())
        self.assertFalse(self.w._side_action_active)
        self.w._balance_warning_context = self.w._trade_settings_context()
        panel.sync_from_main()
        self.assertFalse(panel.warnings['internal_balance'].isHidden())
        self.w._balance_warning_context = None
        panel.inputs['expected_sl_combined'].setText('-13.5')
        self.w.parameter_inputs['expected_sl_combined'].setText('-13.5')
        panel.sync_from_main()
        self.assertTrue(panel.warnings['internal_balance'].isHidden())
        self.assertFalse(panel.warnings['expected_sl_combined'].isHidden())
        # Wider but inside 原始 −2.5 點: no warning (−15 would be 「太遠」).
        self.w.reader.read = lambda _: replace(self.w.instruction, expected_sl_points=Decimal('-13.5'))
        self.w.reader.read_a1_values = lambda config, cells: {cell: '' for cell in cells}
        self.w._read_sheet_task()
        self.qtapp.processEvents()
        panel.sync_from_main()
        self.assertTrue(panel.warnings['expected_sl_combined'].isHidden())

    def test_sl_warning_can_be_changed_from_the_side_panel(self):
        from trading_helper import gui
        panel = self.open_panel()
        self.w.instruction = replace(sample(), original_sl_points=Decimal('-12'),
                                     expected_sl_points=Decimal('-8.92'))
        self.w._show_instruction(self.w.instruction)
        panel.sync_from_main()
        seen = {}

        def answer(*_args, **kw):
            seen.update(kw, beside=gui.side_origin_panel(self.w))
            return gui.QMessageBox.Yes
        with patch.object(gui.QMessageBox, 'question', side_effect=answer), \
                patch.object(self.w, '_write_trade_parameter_values') as write:
            QTest.mouseClick(panel.warnings['expected_sl_combined'], Qt.LeftButton)
        self.assertRegex(seen['yes_text'], r'^改為 -1[234]\.\d\d 並更新$')
        self.assertIs(seen['beside'], panel)
        write.assert_called_once()
        value = Decimal(write.call_args.args[0]['expected_sl_points'])
        self.assertTrue(Decimal('-14.5') <= value <= Decimal('-12'))

    def warning_panel(self):
        panel = self.open_panel()
        self.w.instruction = replace(sample(), original_sl_points=Decimal('-12'),
                                     expected_sl_points=Decimal('-8.92'))
        self.w._show_instruction(self.w.instruction)
        self.w._balance_warning_context = self.w._trade_settings_context()
        panel.sync_from_main()
        return panel

    def test_side_warning_is_nonmodal_toggles_switches_and_keeps_main_hidden(self):
        panel = self.warning_panel()
        self.w.hide()
        panel.events_button.setChecked(True)
        QTest.mouseClick(panel.warnings['internal_balance'], Qt.LeftButton)
        self.qtapp.processEvents()
        self.assertTrue(panel.warning_flyout.isVisible())
        self.assertFalse(panel.collapsed)
        self.assertFalse(panel.event_flyout.isVisible())
        self.assertFalse(self.w.isVisible())
        self.assertIsNone(QApplication.activeModalWidget())
        self.assertEqual(panel.warning_text.textFormat(), Qt.PlainText)
        self.assertLessEqual(panel.warning_flyout.frameGeometry().right(), panel.x())
        self.assertEqual(panel.warning_title.text(), '場內餘額提醒')
        QTest.mouseClick(panel.warnings['internal_balance'], Qt.LeftButton)
        self.assertFalse(panel.warning_flyout.isVisible())
        panel._show_warning('internal_balance')
        QTest.keyClick(panel.warning_flyout, Qt.Key_Escape)
        self.assertFalse(panel.warning_flyout.isVisible())
        self.assertFalse(panel.collapsed)

    def test_warning_outside_click_passes_through_and_lifecycle_dismisses(self):
        panel = self.warning_panel()
        panel._show_warning('internal_balance')
        QTest.mouseClick(panel.inputs['daily_pnl'], Qt.LeftButton)
        QTest.keyClicks(panel.inputs['daily_pnl'], '123')
        self.assertFalse(panel.warning_flyout.isVisible())
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '123')
        panel._show_warning('internal_balance')
        self.w._active_tasks = 1
        panel.sync_from_main()
        self.assertFalse(panel.warning_flyout.isVisible())
        self.w._active_tasks = 0
        panel.sync_from_main()
        panel._show_warning('internal_balance')
        panel.set_collapsed(True)
        self.assertFalse(panel.warning_flyout.isVisible())
        panel.set_collapsed(False)
        panel._show_warning('internal_balance')
        self.w.toggle_side_panel(False)
        self.assertFalse(panel.warning_flyout.isVisible())

    def test_warning_clamps_to_screen_and_disappears_when_context_or_warning_changes(self):
        panel = self.warning_panel()
        area = panel.screen().availableGeometry()
        for y in (area.top(), area.bottom()):
            panel._y = y
            panel.dock()
            panel._show_warning('internal_balance')
            self.assertTrue(area.contains(panel.warning_flyout.frameGeometry()))
            panel._hide_warning()
        panel._show_warning('internal_balance')
        with patch.object(self.w, '_trade_settings_context', return_value=('different',)):
            panel.sync_from_main()
        self.assertFalse(panel.warning_flyout.isVisible())
        panel._show_warning('internal_balance')
        self.w._balance_warning_context = None
        self.w.reader.read = lambda _: replace(self.w.instruction, expected_sl_points=Decimal('-15'))
        self.w.reader.read_a1_values = lambda config, cells: {cell: '' for cell in cells}
        self.w._read_sheet_task()
        self.qtapp.processEvents()
        panel.sync_from_main()
        self.assertFalse(panel.warning_flyout.isVisible())

    def test_source_status_is_one_line_and_details_are_available_on_demand(self):
        panel = self.open_panel()
        self.assertNotIn('\n', panel.event_status.text())
        self.assertIn('來源', panel.event_status.text())
        self.assertIn('Forex Factory', panel.event_status.toolTip())
        self.assertLess(panel.event_status.sizeHint().height(), 35)

    def test_far_away_schedule_is_distinct_from_recent_chinese_news(self):
        from trading_helper.calendar_events import Announcement, SOURCE_URLS
        panel = self.open_panel()
        now = datetime.now(UTC)
        panel.calendar.source_times = dict.fromkeys(SOURCE_URLS, now)
        panel.calendar.events = [CalendarEvent(now + timedelta(days=10), 'USD', 'GDP')]
        panel.calendar.news = [Announcement(now-timedelta(hours=1), '香港電台財經', '金價受美元走強影響')]
        # 固定沒有假日／季度到期列：真實日期靠近聖誕節、期貨到期時，結果才不會變。
        for name in ('holiday_events', 'index_expiry_events'):
            rows = patch(f'trading_helper.calendar_events.{name}', return_value=[])
            rows.start()
            self.addCleanup(rows.stop)
        panel.update_events()
        self.assertNotIn('10 天', panel.events_button.text())
        self.assertIn('下一場', panel.events_button.text())
        self.assertNotIn('金價受美元走強影響', panel.news_rows.text())
        self.assertIn('GDP', panel.event_rows.text())

    def test_event_sources_start_collapsed_each_time_and_only_two_tabs_remain(self):
        panel = self.open_panel()
        self.assertEqual([panel.event_tabs.tabText(i) for i in range(panel.event_tabs.count())], ['即將發生', '已公布／新聞'])
        panel.events_button.setChecked(True)
        self.assertFalse(panel.event_status.isChecked())
        panel.event_status.setChecked(True)
        self.assertTrue(panel.source_details.isVisible())
        panel.events_button.setChecked(False)
        panel.events_button.setChecked(True)
        self.assertFalse(panel.event_status.isChecked())
        self.assertFalse(panel.source_details.isVisible())
        self.assertIn('今日事件範圍', panel.events_button.toolTip())
        self.assertNotIn('提醒交易日', panel.events_button.toolTip())

    def test_news_outside_click_dismisses_only_news_and_preserves_click(self):
        panel = self.open_panel()
        panel.events_button.setChecked(True)
        self.assertTrue(panel.event_flyout.isVisible())
        QTest.mouseClick(panel.event_tabs.tabBar(), Qt.LeftButton)
        self.assertTrue(panel.event_flyout.isVisible())
        QTest.mouseClick(panel.inputs['daily_pnl'], Qt.LeftButton)
        self.assertTrue(panel.event_flyout.isVisible())
        QTest.mouseClick(self.w.parameter_inputs['daily_pnl'], Qt.LeftButton)
        self.assertFalse(panel.event_flyout.isVisible())
        self.assertFalse(panel.events_button.isChecked())
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.collapsed)
        QTest.keyClicks(self.w.parameter_inputs['daily_pnl'], '123')
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '123')

    def test_native_window_presses_on_news_controls_do_not_dismiss_flyout(self):
        panel = self.open_panel()
        panel.events_button.setChecked(True)
        self.qtapp.processEvents()
        for widget in (panel.event_view.refresh_button, panel.event_status, panel.news_rows.viewport()):
            global_point = QPointF(widget.mapToGlobal(widget.rect().center()))
            event = QMouseEvent(QEvent.MouseButtonPress, QPointF(widget.rect().center()),
                                global_point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            panel.eventFilter(panel.event_flyout.windowHandle(), event)
            self.assertTrue(panel.event_flyout.isVisible())
        with patch.object(panel.calendar, 'refresh') as refresh:
            QTest.mouseClick(panel.event_view.refresh_button, Qt.LeftButton)
            refresh.assert_called_once_with(force=True)
        QTest.mouseClick(panel.event_status, Qt.LeftButton)
        self.assertTrue(panel.source_details.isVisible())
        self.assertTrue(panel.event_flyout.isVisible())

    def test_news_switching_to_another_app_dismisses_without_hiding_sidebar(self):
        panel = self.open_panel()
        panel.events_button.setChecked(True)
        QApplication.sendEvent(self.qtapp, QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(panel.event_flyout.isVisible())
        self.assertFalse(panel.events_button.isChecked())
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.collapsed)
        panel.events_button.setChecked(True)
        self.assertTrue(panel.event_flyout.isVisible())
        self.assertFalse(panel.event_status.isChecked())

    def test_single_line_event_summary_keeps_full_title_in_tooltip(self):
        panel = self.open_panel()
        now = datetime.now(UTC)
        title = '美國消費者物價指數公布與政策影響' * 8
        panel.calendar.events = [CalendarEvent(now+timedelta(minutes=1), 'USD', title)]
        panel.update_events()
        self.assertNotIn('\n', panel.events_button.text())
        self.assertIn(title, panel.events_button.toolTip())
        self.assertLess(panel.events_button.height(), 35)
        self.assertIn('消息可能延遲或漏報', panel.source_details.text())
        self.assertNotIn('GDP/PCE', panel.source_details.text())
        self.assertLess(len(panel.source_details.text().splitlines()), 9)

    def test_side_balance_draft_shares_range_badge_and_fill_guard(self):
        from test_progress_ruler import sheet_values
        panel = self.open_panel()
        self.w.instruction = sample()
        self.w._show_instruction(self.w.instruction)
        self.w.ruler_sheet_values = sheet_values()
        QTest.keyClicks(panel.inputs['internal_balance'], '56000')
        panel.sync_from_main()
        self.assertFalse(panel.warnings['internal_balance'].isVisible())
        self.w.instruction = replace(self.w.instruction, internal_balance=Decimal('56000'))
        self.w._show_instruction(self.w.instruction)
        panel.sync_from_main()
        self.assertTrue(panel.warnings['internal_balance'].isVisible())
        self.assertTrue(self.w.balance_warning_badge.isVisible())
        self.assertIn('高於帳號獲利目標', panel.warnings['internal_balance'].toolTip())
        with patch.object(gui.QMessageBox, 'warning') as warning, \
             patch.object(self.w, '_start_fill_worker') as worker:
            panel.fill_button.click()
        warning.assert_called_once()
        worker.assert_not_called()
        panel.set_collapsed(False)
        panel.inputs['internal_balance'].selectAll()
        QTest.keyClicks(panel.inputs['internal_balance'], '50000')
        panel.sync_from_main()
        self.assertTrue(panel.warnings['internal_balance'].isVisible())
        self.assertTrue(self.w.balance_warning_badge.isVisible())

    def test_side_fill_cancel_keeps_shared_sl_confirmation_and_no_io(self):
        panel = self.open_panel()
        item = replace(sample(), original_sl_points=Decimal('-12'),
                       expected_sl_points=Decimal('-8.92'))
        self.w.instruction = item
        self.w._show_instruction(item)
        titles = []
        with patch.object(self.w, '_maybe_adjust_repeated_expected_sl', return_value=(item, False)), \
             patch.object(gui.ThemedMessageBox, 'exec',
                          lambda box: titles.append(box.windowTitle()) or 0), \
             patch.object(self.w, '_start_fill_worker') as start, \
             patch.object(self.w, '_write_trade_parameter_values') as write:
            panel.fill_button.click()
        self.assertIn('確認止損與保證金', titles)
        start.assert_not_called()
        write.assert_not_called()
        self.assertTrue(panel.collapsed)

    def test_event_expand_collapse_restores_height_and_control_positions(self):
        panel = self.open_panel()
        original = panel.height()
        button_y, ruler_y = panel.fill_button.y(), panel.ruler.y()
        for _ in range(3):
            panel.events_button.click()
            self.qtapp.processEvents()
            self.assertEqual(panel.height(), original)
            self.assertTrue(panel.event_flyout.isVisible())
            self.assertLessEqual(panel.event_flyout.frameGeometry().right(), panel.frameGeometry().left())
            panel.events_button.click()
            self.qtapp.processEvents()
            self.assertEqual(panel.height(), original)
            self.assertFalse(panel.event_flyout.isVisible())
            self.assertEqual((panel.fill_button.y(), panel.ruler.y()), (button_y, ruler_y))
        panel.events_button.click()
        panel.event_flyout.close()
        self.assertFalse(panel.events_button.isChecked())
        panel.events_button.click()
        self.assertTrue(panel.event_flyout.isVisible())
        self.w._hide_for_operation()
        self.assertFalse(panel.event_flyout.isVisible())
        self.assertFalse(panel.events_button.isChecked())
        self.w._restore_after_operation()

    def test_flush_edge_and_bottom_clamp_collapse_at_current_panel_top(self):
        panel = self.open_panel()
        panel.set_collapsed(True)
        area = panel.screen().availableGeometry()
        panel._y = area.bottom() - panel.height() + 1
        panel.dock()
        anchor = panel.y()
        self.assertEqual(panel.frameGeometry().right(), area.right())
        panel.set_collapsed(False)
        self.qtapp.processEvents()
        self.assertEqual(panel.frameGeometry().bottom(), area.bottom())
        opened_top = panel.y()
        panel.events_button.click()
        self.qtapp.processEvents()
        self.assertEqual(panel.frameGeometry().bottom(), area.bottom())
        panel.events_button.click()
        panel.set_collapsed(True)
        self.qtapp.processEvents()
        self.assertNotEqual(panel.y(), anchor)
        self.assertEqual(panel.y(), opened_top)
        self.assertEqual(panel.frameGeometry().right(), area.right())

    def test_handle_long_press_floats_as_ball_and_release_snaps_without_opening(self):
        panel = self.open_panel()
        panel.set_collapsed(True)
        QTest.mousePress(panel.handle, Qt.LeftButton)
        for _ in range(50):
            if panel._handle_dragging:
                break
            QTest.qWait(20)
        self.assertTrue(panel._handle_dragging)
        self.assertEqual(panel.width(), panel.height())
        self.assertFalse(panel.mask().isEmpty())
        area = panel.screen().availableGeometry()
        destination = QPoint(area.left() + 100, area.top() + 400)
        local = panel.handle.mapFromGlobal(destination)
        event = QMouseEvent(QEvent.MouseMove, QPointF(local), QPointF(destination),
                            Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(panel.handle, event)
        self.assertLess(panel.x(), area.right() - 100)
        release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(panel.handle.mapFromGlobal(destination)),
                              QPointF(destination), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(panel.handle, release)
        self.qtapp.processEvents()
        self.assertTrue(panel.collapsed)
        self.assertTrue(panel.mask().isEmpty())
        self.assertEqual(panel.frameGeometry().right(), area.right())
        self.assertEqual(panel.y(), destination.y() - panel.height() // 2)
        self.assertEqual(self.w.store.data['ui']['side_panel_y'], panel.y())
        QTest.mouseClick(panel.handle, Qt.LeftButton)
        QTest.qWait(panel._click_timer.interval() + 50)  # single click: opens after the double-click wait
        self.assertFalse(panel.collapsed)

    def test_collapse_button_drags_only_vertically_and_short_click_collapses(self):
        panel = self.open_panel()
        button = panel.collapse_button
        old = panel.pos()
        QTest.mousePress(button, Qt.LeftButton)
        destination = button.mapToGlobal(button.rect().center()) + QPoint(-70, 60)
        event = QMouseEvent(QEvent.MouseMove, QPointF(button.mapFromGlobal(destination)), QPointF(destination),
                            Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(button, event)
        release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(button.mapFromGlobal(destination)),
                              QPointF(destination), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(button, release)
        self.assertFalse(panel.collapsed)
        self.assertEqual(panel.x(), old.x())
        self.assertEqual(panel.y(), old.y() + 60)
        self.assertTrue(panel.mask().isEmpty())
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertTrue(panel.collapsed)

    def test_progress_heading_is_closer_to_chart_than_action_and_main_is_unchanged(self):
        panel = self.open_panel()
        self.assertTrue(panel.ruler.compact)
        self.assertFalse(self.w.account_ruler.compact)
        heading = panel.progress_label
        above = heading.y() - panel.fill_button.geometry().bottom()
        below = panel.ruler.y() + 14 - heading.geometry().bottom()
        self.assertLess(below, above)
        self.assertGreaterEqual(below, 0)
        width, starts = panel.ruler._label_positions([(30,()), (90,()), (180,()), (280,())],
                                                    panel.ruler.width(), min_width=66)
        self.assertGreaterEqual(starts[0], 0)
        self.assertLessEqual(starts[-1]+width, panel.ruler.width())

    def test_disabling_while_holding_cancels_drag_and_can_be_reopened(self):
        panel = self.open_panel()
        panel.set_collapsed(True)
        QTest.mousePress(panel.handle, Qt.LeftButton)
        QTest.qWait(240)
        self.w.toggle_side_panel(False)
        self.assertFalse(panel._hold_timer.isActive())
        self.assertIsNone(panel._handle_press)
        self.assertFalse(panel._handle_dragging)
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        self.assertTrue(panel.mask().isEmpty())
        QTest.mouseClick(panel.handle, Qt.LeftButton)
        QTest.qWait(panel._click_timer.interval() + 50)  # single click: opens after the double-click wait
        self.assertFalse(panel.collapsed)


class SideProfileSelectorTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_profile_selector_comes_before_stage_and_switches_main(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        panel = self.w.side_panel
        panel.sync_from_main()
        row = panel.stage_selector.parentWidget().layout()
        self.assertLess(row.indexOf(panel.profile_selector), row.indexOf(panel.stage_selector))
        names = [panel.profile_selector.itemText(i) for i in range(panel.profile_selector.count())]
        self.assertEqual(names, [self.w.profile_combo.itemText(i) for i in range(self.w.profile_combo.count())])
        with patch.object(self.w.profile_combo, 'setCurrentText') as switch:
            panel.profile_selector.setEnabled(True)
            panel._profile_selected('另一方案')
        switch.assert_called_once_with('另一方案')


class SidePanelStartupTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_launch_parks_the_side_panel_collapsed(self):
        self.w.side_panel_checkbox.blockSignals(True)
        self.w.side_panel_checkbox.setChecked(True)
        self.w.side_panel_checkbox.blockSignals(False)
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.initialize_side_panel()
        self.qtapp.processEvents()
        self.assertTrue(self.w.side_panel.isVisible())
        self.assertTrue(self.w.side_panel.collapsed)


class SideOriginDialogTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_side_action_dialog_belongs_to_side_panel_and_stays_on_top(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        panel = self.w.side_panel
        self.w._side_action_active = True
        try:
            box = gui.ThemedMessageBox(self.w)
        finally:
            self.w._side_action_active = False
        self.addCleanup(box.close)
        self.assertIs(box.parentWidget(), panel)
        self.assertTrue(box.windowFlags() & gui.Qt.WindowStaysOnTopHint)
        self.assertTrue(box.isWindow())
        plain = gui.ThemedMessageBox(self.w)
        self.addCleanup(plain.close)
        self.assertIs(plain.parentWidget(), self.w)


class SideOriginNoticeTests(unittest.TestCase):
    """Anything asked for from 側邊快捷 answers beside the side panel."""
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    open_panel = SidePanelTests.open_panel

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def shown_boxes(self):
        seen = []

        def fake_exec(box):
            seen.append(box)
            box.show()
            self.qtapp.processEvents()
            return 0
        patcher = patch.object(gui.ThemedMessageBox, 'exec', fake_exec)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def test_close_both_result_from_side_is_at_the_screen_bottom_middle(self):
        # Side panel too narrow: its 快訊 show at the bottom middle of the screen.
        gui._SCREEN_TOASTS.clear()        # (one another test's window left there would push this one up)
        panel = self.open_panel()
        seen = self.shown_boxes()
        self.w._close_both_from_side = True
        self.w._show_close_both_result("場內 cTrader：沒有持倉")
        self.assertEqual(len(seen), 0)
        toast = panel._screen_toast
        self.assertTrue(toast.isVisible() and toast.isWindow())
        area = gui.QApplication.primaryScreen().availableGeometry()
        frame = toast.frameGeometry()
        self.assertLessEqual(abs(frame.center().x() - area.center().x()), 1)
        self.assertLessEqual(abs(frame.bottom() - (area.bottom() - gui.SCREEN_TOAST_LIFT)), 1)
        self.assertFalse(getattr(toast, "_beside_side_panel", False))

    def test_toast_shown_on_the_side_panel_goes_to_the_screen_too(self):
        panel = self.open_panel()
        toast = gui.flash_toast(panel, "兩邊平倉完成；場內 cTrader、場外 MT5 都已確認沒有持倉")
        self.assertIs(toast, panel._screen_toast)
        self.assertTrue(toast.isWindow())
        self.assertIsNone(getattr(panel, "_flash_toast", None))   # never inside the panel

    def test_close_both_result_from_main_is_not_moved(self):
        self.open_panel()
        seen = self.shown_boxes()
        self.w._close_both_from_side = False
        self.w._side_last_origin = False          # pressed in the main window
        active = patch.object(gui.QApplication, 'activeWindow', return_value=self.w)
        active.start()
        self.addCleanup(active.stop)
        self.w._show_close_both_result("場內 cTrader：沒有持倉")
        self.assertEqual(len(seen),0)
        self.assertTrue(self.w._entry_success_toast.isVisible())

    def test_result_that_comes_later_follows_the_side_panel(self):
        panel = self.open_panel()
        seen = self.shown_boxes()
        panel.hide()                              # hidden while platforms are operated
        self.w._side_last_origin = True           # 「更新」 pressed in the panel
        gui.QMessageBox.information(self.w, "更新", "已更新")
        self.assertIs(seen[-1]._side_panel, panel)
        self.assertTrue(panel.isVisible())        # brought back with its notice
        self.w._side_last_origin = False          # main window used again
        gui.QMessageBox.information(self.w, "更新", "已更新")
        self.assertIsNone(seen[-1]._side_panel)

    def test_popups_beside_the_panel_never_overlap(self):
        panel = self.open_panel()
        panel.set_collapsed(False)
        self.qtapp.processEvents()
        boxes = []
        for title in ("兩邊平倉結果", "目前持倉已結束", "操作未完成"):
            box = gui.QMessageBox(None)
            box.setWindowTitle(title)
            box.setText("第一行\n第二行\n第三行")
            box.addButton("確認", gui.QMessageBox.AcceptRole)
            gui.place_beside_side_panel(box, panel)
            box.show()
            self.qtapp.processEvents()
            self.addCleanup(box.close)
            boxes.append(box)
        rects = [b.frameGeometry() for b in boxes] + [panel.frameGeometry()]
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                self.assertFalse(a.intersects(b), (a, b))

    def test_dragged_away_live_panel_does_not_push_notices_away(self):
        panel = self.open_panel()
        panel.set_collapsed(False)
        self.qtapp.processEvents()
        flyout = panel.live_flyout
        flyout.resize(300, 200)
        flyout.move(10, 10)                       # dragged to the far left
        flyout.show()
        self.addCleanup(flyout.hide)
        size = gui.QSize(420, 150)
        pos = gui.beside_panel_position(size, panel)
        self.assertEqual(pos.x(), panel.frameGeometry().left() - gui.BESIDE_GAP - 420)
        self.assertFalse(gui.QRect(pos, size).intersects(flyout.frameGeometry()))


class BallSpotCollapseTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    open_panel = SidePanelTests.open_panel

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def test_click_where_the_ball_was_folds_the_panel(self):
        panel = self.open_panel()
        panel.set_collapsed(False)
        self.qtapp.processEvents()
        QTest.mouseClick(panel, Qt.LeftButton, pos=QPoint(panel.width() - 6, 6))
        self.assertTrue(panel.collapsed)
        panel.set_collapsed(False)
        QTest.mouseClick(panel, Qt.LeftButton, pos=QPoint(panel.width() // 2, panel.height() - 4))
        self.assertFalse(panel.collapsed)               # elsewhere: stays open
