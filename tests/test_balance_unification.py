"""Offline regression coverage for the single read/calculate/check control."""
import unittest
from dataclasses import replace
from decimal import Decimal as D
from unittest.mock import patch
from PySide6.QtCore import QSignalBlocker

import test_compact_followup_controls as fixtures
from test_auto_entry_state_machine import instruction
from trading_helper import gui


class BalanceUnificationTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def prepare(self, balance='50000', pnl='0', start='50000'):
        self.w.instruction = replace(instruction(), internal_balance=D(balance), daily_pnl=D(pnl))
        self.w.store.data.setdefault('ui', {})['day_start_balance'] = dict(
            day=self.w._trading_day_now(), value=start, at='09:00')

    def read(self, value):
        self.w._pnl_from_start_pending = True
        with patch.object(gui, 'flash_toast'):
            self.w._apply_internal_balance_read(dict(platform='cTrader', value=value))

    def test_same_results_notify_without_pending_updates(self):
        self.prepare()
        self.read('50000.00')
        self.assertEqual(self.w._balance_button_state, 'idle')
        self.assertEqual(self.w._day_start_button_state, 'idle')
        self.assertIn('皆無變動', self.w.balance_same_note['text'])
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '')

    def test_flag_baseline_replaces_manual_tilde_delta_without_a_question(self):
        self.prepare(balance='50100', pnl='80')
        self.w.parameter_inputs['internal_balance'].setText('~50123')
        self.w.parameter_inputs['daily_pnl'].setText('99')
        self.read('50200')
        candidate = self.w._instruction_with_parameter_overrides(self.w.instruction)
        self.assertEqual(candidate.internal_balance, D('50200'))
        self.assertEqual(candidate.daily_pnl, D('200'))
        self.assertEqual(self.w._balance_button_state, 'ready')
        self.assertFalse(self.w.day_start_button.isVisible())

    def test_same_balance_different_pnl_is_still_a_pending_update(self):
        self.prepare(balance='50200', pnl='0')
        self.read('50200')
        self.assertEqual(self.w.parameter_inputs['internal_balance'].text(), '')
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '200.00')
        self.assertEqual(self.w._balance_button_state, 'ready')
        self.assertNotIn('皆無變動', self.w.balance_same_note['text'])

    def test_completion_note_requires_the_written_values_to_match_the_read(self):
        self.prepare()
        self.read('50200')
        before = self.w.balance_same_note['id']
        with patch.object(gui, 'flash_toast'):
            self.w._after_parameters_written({'values': {'internal_balance':'50100','daily_pnl':'100'}})
            self.assertEqual(self.w.balance_same_note['id'], before)
            self.w._after_parameters_written({'values': {'internal_balance':'50200','daily_pnl':'200'}})
        self.assertIn('讀回確認', self.w.balance_same_note['text'])
        self.assertIsNone(self.w._balance_write_note_pending)

    def test_missing_daily_value_is_not_assumed_to_be_unchanged_zero(self):
        self.prepare()
        self.w.instruction = None
        with patch.object(self.w, '_sheet_internal_balance', return_value=D('50000')):
            self.read('50000')
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '0.00')
        self.assertEqual(self.w._balance_button_state, 'ready')
        self.assertNotIn('皆無變動', self.w.balance_same_note['text'])

    def test_stale_platform_result_cannot_start_reentry_or_change_fields(self):
        self.prepare()
        context = self.w._balance_context()
        self.w.internal_platform.setCurrentText('MT5')
        self.w._balance_reentry_pending = {'unexpected': True}
        with patch.object(gui, 'flash_toast'), patch.object(self.w, '_start_fill_worker') as fill:
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50500', context=context))
        self.assertIsNone(self.w._balance_reentry_pending)
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '')
        fill.assert_not_called()

    def test_stop_cancels_balance_to_entry_continuation(self):
        self.prepare()
        self.w._balance_reentry_pending = dict(context=self.w._balance_reentry_context())
        self.w.emergency.event.set()
        with patch.object(self.w, 'update_all_trade_parameters') as update:
            self.read('50100')
        update.assert_not_called()
        self.assertIsNone(self.w._balance_reentry_pending)

    def test_red_and_yellow_share_the_full_field_corner_and_priority(self):
        self.w._position_parameter_warnings()
        red, yellow = self.w.balance_warning_badge, self.w.balance_intro_badge
        self.assertEqual(red.pos(), yellow.pos())
        self.assertEqual(red.x(), self.w.balance_warning_container.width() - 14)
        self.assertEqual(red.size(), yellow.size())
        red.show()
        self.w._position_parameter_warnings()
        self.assertFalse(yellow.isVisible())

    def test_reentry_waits_for_sheet_readback_before_any_fill(self):
        self.prepare()
        with QSignalBlocker(self.w.auto_entry_on_fill_both):
            self.w.auto_entry_on_fill_both.setChecked(True)
        request = dict(internal_platform='cTrader', external_platform='MT5',
                       sync_sl_tp=True, draw_tv=False, draw_internal=False, fast_pair=True)
        approval = ('key', 'complete', '09:00', 'T1/T2')
        with patch.object(self.w, 'read_internal_balance') as read:
            self.w._begin_balance_reentry({'request': request}, approval)
        read.assert_called_once_with('main')
        def writing():
            self.w._parameter_write_active = True
        with patch.object(self.w, 'update_all_trade_parameters', side_effect=writing), \
             patch.object(self.w, '_start') as start:
            self.read('50200')
            start.assert_not_called()
            pending = self.w._fill_waiting_for_sheet
            self.assertFalse(pending['sheet_ready'])
            self.w._parameter_write_active = False
            self.w._resume_fill_after_sheet_update()
            start.assert_not_called()
            # A fresh sheet read may legitimately recalculate other trade values.
            self.w.instruction = replace(pending['expected'], expected_sl_points=D('-8.12'))
            pending['sheet_ready'] = True
            with patch.object(self.w, '_fill_both_task') as fill:
                self.w._resume_fill_after_sheet_update()
                start.assert_called_once()
                start.call_args.args[1]()
                self.assertEqual(fill.call_args.kwargs['refreshed_confirmation'], approval)

    def test_sidebar_shares_the_icon_corner_and_help_read_state(self):
        self.prepare()
        self.w._set_balance_button_state('idle')
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        panel = self.w.side_panel
        panel.sync_from_main()
        self.assertEqual(panel.read_balance_button.icon().cacheKey(), self.w.read_balance_button.icon().cacheKey())
        self.assertFalse(panel.day_start_button.isVisible())
        self.assertEqual(panel.balance_intro_badge.pos(), panel.warnings['internal_balance'].pos())
        self.w._show_balance_intro('side')
        popup = self.w._balance_intro_popup
        self.assertIs(popup.parentWidget(), panel)
        from PySide6.QtWidgets import QLabel
        link = popup.findChild(QLabel)
        with patch.object(self.w, 'open_help') as help_page:
            link.linkActivated.emit('balance_pnl')
            help_page.assert_called_once_with('balance_pnl')
        self.w._mark_balance_intro_read()
        self.assertFalse(panel.balance_intro_badge.isVisible())
        self.assertFalse(self.w.balance_intro_badge.isVisible())

    def test_refreshed_reentry_still_uses_the_broker_warning_gate(self):
        self.prepare()
        with QSignalBlocker(self.w.auto_entry_on_fill_both):
            self.w.auto_entry_on_fill_both.setChecked(True)
        pending = dict(context=self.w._balance_reentry_context(), approved=('k','complete','t','x'),
                       data={'request': dict(internal_platform='cTrader',external_platform='MT5',
                                             sync_sl_tp=True,draw_tv=False,draw_internal=False)})
        with patch.object(self.w, '_balance_warning_active', return_value=True), \
             patch.object(self.w, '_show_balance_warning') as warning, \
             patch('threading.Thread') as worker:
            self.w._resume_balance_reentry(pending)
        warning.assert_called_once()
        worker.assert_not_called()
