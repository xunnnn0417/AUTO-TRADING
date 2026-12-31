"""手動模式: after the user types 場內餘額 / 每日獲利虧損 and presses 更新,
nothing automatic re-calculates or writes them until the flag is pressed."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
import unittest

from trading_helper import gui
from test_auto_entry_state_machine import instruction
import test_compact_followup_controls as fixtures


class ManualCashModeTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def prepare(self):
        w = self.w
        w._startup_platform_check_pending = False
        w.instruction = replace(instruction(), internal_balance=Decimal('50200'), daily_pnl=Decimal('150'))
        w.store.data.setdefault('ui', {})['day_start_balance'] = dict(
            day=w._trading_day_now(), value='50000', at='09:00')
        w.store.data['platforms']['cTrader'].setdefault('account_number', {})['internal'] = 'offline-account'
        return w

    def hand_update(self, values, from_flag=False):
        with patch.object(self.w, '_publish_balance_note') as note:
            self.w._after_parameters_written({'values': values, 'by_hand': True, 'from_flag': from_flag})
        return note

    def test_typed_pnl_starts_manual_mode_and_says_so(self):
        w = self.prepare()
        self.assertFalse(w._manual_cash_today())
        note = self.hand_update({'daily_pnl': '150'})
        self.assertTrue(w._manual_cash_today())
        self.assertIn('按場內餘額旁的旗子', note.call_args.args[1])

    def test_flag_values_written_do_not_start_manual_mode(self):
        w = self.prepare()
        w._pnl_ready_text = '200.00'
        self.assertTrue(w._cash_values_from_flag({'daily_pnl': '200.00'}))
        self.assertFalse(w._cash_values_from_flag({'daily_pnl': '150'}))      # changed by hand
        self.hand_update({'daily_pnl': '200.00'}, from_flag=True)
        self.assertFalse(w._manual_cash_today())

    def test_full_refresh_does_not_recalculate_in_manual_mode(self):
        w = self.prepare()
        self.hand_update({'daily_pnl': '150'})
        manager = w._sheet_balance_sync()

        def sheet_read(**_kw):
            c = w._trade_settings_context()
            w._show_ruler_sheet(({}, '', c[0], c[1], (c, w.instruction), {}))

        with patch.object(w, '_read_sheet_task', side_effect=sheet_read), \
             patch.object(w, '_start', side_effect=lambda _label, task, **_kw: task()), \
             patch.object(w, '_write_trade_parameter_values') as write, \
             patch.object(w, 'read_internal_balance') as flag:
            w.request_full_refresh('phone')
            for _ in range(4):
                manager.advance()
        flag.assert_not_called()
        write.assert_not_called()
        self.assertFalse(manager.busy)
        self.assertEqual(w._balance_read_message, w.MANUAL_CASH_NOTE)

    def test_after_close_still_updates_relative_to_the_typed_values(self):
        # The close update is 「~餘額」: new balance, 每日盈虧 = typed + change.
        w = self.prepare()
        w.internal_platform.setCurrentText('cTrader')
        self.hand_update({'internal_balance': '50200', 'daily_pnl': '150'})
        with patch.object(w, 'read_internal_balance') as read, \
             patch.object(w, 'can_update', return_value=True), \
             patch('trading_helper.gui.is_test_profile', return_value=False), \
             patch.object(w, '_after_close_notice'):
            w._after_close_update()
        read.assert_called_once_with('auto')
        self.assertTrue(w.parameter_inputs['internal_balance'].text().startswith('~'))
        self.assertTrue(w._manual_cash_today())
        value, pnl = w._resolve_internal_balance_delta_input('~49800')
        self.assertEqual((value, pnl), (Decimal('49800'), Decimal('-250')))

    def test_opening_platforms_does_not_write_the_balance(self):
        w = self.prepare()
        self.hand_update({'internal_balance': '50200'})
        manager = w._sheet_balance_sync()
        with patch.object(w, '_write_trade_parameter_values') as write, \
             patch.object(manager, 'operation_busy', return_value=False):
            manager.platform_opened()
            manager.advance()
        write.assert_not_called()
        self.assertFalse(manager.busy)

    def test_pressing_the_flag_ends_manual_mode(self):
        w = self.prepare()
        self.hand_update({'daily_pnl': '150'})
        with patch.object(w, 'read_internal_balance') as read:
            w.fill_pnl_from_day_start('main')
        read.assert_called_once()
        self.assertFalse(w._manual_cash_today())

    def test_new_trading_day_ends_manual_mode(self):
        w = self.prepare()
        self.hand_update({'daily_pnl': '150'})
        w.store.data['ui'][w.MANUAL_CASH_KEY] = '2000-01-01'      # yesterday's mark
        self.assertFalse(w._manual_cash_today())
