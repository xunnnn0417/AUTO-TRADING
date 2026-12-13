"""Full-refresh orchestration with fake Sheets/broker results only."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
import unittest

from trading_helper import gui
from test_auto_entry_state_machine import instruction
import test_compact_followup_controls as fixtures


class FullSyncTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def prepare(self):
        w = self.w
        w._startup_platform_check_pending = False
        w.instruction = replace(instruction(), internal_balance=Decimal('50000'), daily_pnl=Decimal('0'))
        w.store.data.setdefault('ui', {})['day_start_balance'] = dict(
            day=w._trading_day_now(), value='50000', at='09:00')
        w.store.data['platforms']['cTrader'].setdefault('account_number', {})['internal'] = 'offline-account'
        return w._sheet_balance_sync()

    def readback(self):
        c = self.w._trade_settings_context()
        self.w._show_ruler_sheet(({}, '', c[0], c[1], (c, self.w.instruction), {}))

    def ready(self, manager):
        manager.begin_sheet(self.w._trade_settings_context())
        self.readback()

    def test_a_finished_sync_records_its_steps_and_waits(self):
        # A slow 「核對餘額與每日盈虧」 leaves which step held it up.
        m = self.prepare()
        notes = []
        with patch('trading_helper.pip_diag.note', side_effect=lambda event, **f: notes.append((event, f))),              patch.object(m, 'operation_reason', return_value='task:讀取中'):
            m.request('phone')
            m.advance()
            m.advance()
            m.finish('done')
        event, fields = notes[-1]
        self.assertEqual(event, 'balance_sync')
        self.assertEqual(fields['source'], 'phone')
        self.assertEqual(fields['steps'][0][0], 'queued')
        self.assertEqual(fields['waits'], {'operation:task:讀取中': 0.5})   # which operation held it
        self.assertEqual(fields['result'], 'done')
        self.assertIsNone(m.marks)

    def test_refresh_reads_flag_once_then_writes_only_cash_and_verifies_readback(self):
        m = self.prepare()
        writes = []

        def write(values, _label):
            writes.append(values)
            self.w.instruction = replace(instruction(),
                internal_balance=Decimal(values['internal_balance']), daily_pnl=Decimal(values['daily_pnl']))
            self.readback()

        def sheet_read(**_kw):
            self.w.instruction = replace(instruction(), internal_balance=Decimal('50000'), daily_pnl=Decimal('0'))
            self.readback()

        with patch.object(self.w, '_read_sheet_task', side_effect=sheet_read) as sheet, \
             patch.object(self.w, '_start', side_effect=lambda _label, task, **_kw: task()), \
             patch.object(self.w, '_write_trade_parameter_values', side_effect=write), \
             patch.object(self.w, 'read_internal_balance', side_effect=lambda origin: (
                 setattr(self.w, '_balance_read_origin', origin),
                 self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200')))) as flag:
            self.w.request_full_refresh('phone')
            m.advance()
            m.advance()
            m.advance()
        sheet.assert_called_once()
        flag.assert_called_once_with('sync')
        self.assertEqual(writes, [dict(internal_balance='50200.00', daily_pnl='200.00')])
        self.assertFalse(m.busy)
        self.assertIn('讀回確認', self.w._balance_read_message)
        # Written automatically: the balance shows no 'press to write back' check.
        self.assertEqual(self.w._balance_button_state, 'idle')
        self.assertEqual(self.w._day_start_button_state, 'idle')

    def test_duplicate_requests_coalesce_and_wait_for_active_operation(self):
        m = self.prepare()
        self.w._active_tasks = 1
        self.w.request_full_refresh('phone')
        with patch.object(self.w, 'read_sheet') as read:
            self.w.request_full_refresh('phone')
            m.advance()
            read.assert_not_called()
            self.w._active_tasks = 0
            m.advance()
            read.assert_called_once()

    def test_startup_sample_is_reused_instead_of_reading_platform_twice(self):
        m = self.prepare()
        self.ready(m)
        m.use_platform_sample('50000')
        with patch.object(self.w, 'read_internal_balance') as flag, \
             patch.object(self.w, '_write_trade_parameter_values') as write:
            m.advance()
        flag.assert_not_called()
        write.assert_not_called()
        self.assertFalse(m.busy)
        self.assertIn('皆無變動', self.w._balance_read_message)

    def test_drafts_changed_during_read_do_not_get_overwritten(self):
        m = self.prepare()
        self.ready(m)
        self.w.parameter_inputs['daily_pnl'].setText('123')
        with patch.object(self.w, 'read_internal_balance') as flag:
            m.advance()
        flag.assert_not_called()
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '123')
        self.assertFalse(m.busy)

    def test_changed_context_or_failed_readback_never_runs_flag(self):
        for fail in (True, False):
            m = self.prepare()
            m.begin_sheet(self.w._trade_settings_context())
            if fail:
                m.sheet_read(m.context, failed=True)
            else:
                self.w._sheet_generation = getattr(self.w, '_sheet_generation', 0) + 1
            with patch.object(self.w, 'read_internal_balance') as flag:
                m.advance()
            flag.assert_not_called()
            self.assertFalse(m.busy)

    def test_manual_cash_readback_does_not_start_full_sync(self):
        self.prepare()
        self.readback()
        self.assertFalse(self.w._sheet_balance_sync_manager.busy)

    def test_manual_custom_update_cancels_a_pending_flag_read(self):
        m = self.prepare()
        self.ready(m)
        m.phase = 'balance'
        self.w.parameter_inputs['daily_pnl'].setText('123')
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            self.w.update_all_trade_parameters()
        self.assertFalse(m.busy)
        self.assertEqual(write.call_args.args[0]['daily_pnl'], '123')
        self.assertFalse(m.accept_balance())

    def test_automatic_write_does_not_include_existing_sl_or_entry_drafts(self):
        m = self.prepare()
        self.w.parameter_inputs['internal_entry_price'].setText('1234')
        self.ready(m)
        m.phase = 'balance'
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            m.balance_ready(Decimal('50200'), Decimal('200'), True)
        self.assertEqual(set(write.call_args.args[0]), {'internal_balance', 'daily_pnl'})
        self.assertEqual(self.w.parameter_inputs['internal_entry_price'].text(), '1234')

    def test_unverified_write_and_missing_baseline_do_not_report_success(self):
        m = self.prepare()
        self.ready(m)
        m.phase = 'write'
        m.expected = (Decimal('50200'), Decimal('200'))
        self.readback()
        self.assertFalse(m.busy)
        self.assertIn('尚未確認', self.w._balance_read_message)
        self.ready(m)
        m.phase = 'balance'
        with patch.object(self.w, '_day_start_record', return_value=None), \
             patch.object(self.w, '_write_trade_parameter_values') as write:
            m.balance_ready(Decimal('50200'), Decimal('200'), True)
        write.assert_not_called()
        self.assertFalse(m.busy)

    def test_same_sheet_readback_cannot_create_recursive_flag_read(self):
        m = self.prepare()
        self.ready(m)
        m.phase = 'write'
        m.expected = self.w._cash_reference_values()
        self.readback()
        self.readback()
        with patch.object(self.w, 'read_internal_balance') as flag:
            m.advance()
        flag.assert_not_called()
        self.assertFalse(m.busy)

    def test_close_during_full_sync_waits_then_runs_original_close_balance_flow(self):
        m = self.prepare()
        self.ready(m)
        m.phase = 'balance'
        self.w._balance_read_running = True
        with patch.object(self.w, '_after_close_update'), patch.object(gui.QTimer, 'singleShot'):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name,
                side='internal', outcome='sl', ticket='offline-queued-close'))
        card = self.w.after_close_card
        with patch.object(gui.QTimer, 'singleShot') as later, \
             patch.object(self.w, '_after_close_notice') as notice:
            self.w._after_close_update()
        self.assertFalse(m.busy)
        notice.assert_not_called()
        self.assertEqual(Decimal(card['balance_before_retry']), Decimal('50000'))
        pending = self.w._deferred_close_balance
        self.w._balance_read_running = False
        with patch.object(self.w, 'read_internal_balance') as flag:
            self.w._resume_deferred_close_balance(pending)
        flag.assert_called_once_with('auto')
        self.assertIsNone(self.w._deferred_close_balance)

    def test_stale_sync_result_after_manual_cancel_never_overwrites_draft(self):
        m = self.prepare()
        self.ready(m)
        m.phase = 'balance'
        m.balance_context = self.w._balance_context()
        m.finish()
        self.w.parameter_inputs['daily_pnl'].setText('123')
        self.w._balance_read_origin = 'sync'
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200'))
        write.assert_not_called()
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '123')

    def test_deferred_close_keeps_original_profile_when_user_switches(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        import time
        card = dict(profile='Original', outcome='sl')
        pending = (card, time.monotonic()+120, 'offline')
        fake = NS(_deferred_close_balance=pending, _close_followup_card=lambda name: card,
            profiles=NS(active_name='Other'), can_update=lambda: True,
            _after_close_background=Mock(), _after_close_update=Mock())
        gui.TradingHelperApp._resume_deferred_close_balance(fake, pending)
        fake._after_close_background.assert_called_once_with('Original', 'sl')
        fake._after_close_update.assert_not_called()

    def test_full_sync_late_close_recovery_writes_cash_only(self):
        m = self.prepare()
        with patch.object(self.w, '_after_close_update'), patch.object(gui.QTimer, 'singleShot'):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name,
                side='internal', outcome='sl', ticket='offline-cash-only'))
        card=self.w.after_close_card
        card.update(balance_recovery_pending=True,balance_before_retry='50000')
        self.w.parameter_inputs['internal_entry_price'].setText('1234')
        self.ready(m)
        m.phase='balance'
        m.balance_context=self.w._balance_context()
        self.w._balance_read_origin='sync'
        self.w._pnl_from_start_pending=True
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            self.w._apply_internal_balance_read(dict(platform='cTrader',value='50200'))
        self.assertEqual(set(write.call_args.args[0]),{'internal_balance','daily_pnl'})
        self.assertEqual(self.w.parameter_inputs['internal_entry_price'].text(),'1234')
        self.assertEqual(m.phase,'write')
