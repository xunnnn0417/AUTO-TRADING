"""A delayed balance must finish the same close lifecycle, offline only."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
import unittest

from trading_helper import gui
from trading_helper.live_pnl_view import closed_time_text
from test_auto_entry_state_machine import instruction
import test_compact_followup_controls as fixtures


class LateCloseFollowupTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def closed(self):
        self.w.instruction = replace(instruction(), internal_balance=Decimal('50000'), daily_pnl=Decimal('0'))
        self.w.store.data.setdefault('ui', {})['day_start_balance'] = dict(
            day=self.w._trading_day_now(), value='50000', at='09:00')
        with patch.object(self.w, '_after_close_update'), patch.object(gui.QTimer, 'singleShot'):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name,
                                        ticket='offline-close', outcome='tp', side='external'))
        return self.w.after_close_card

    def same(self):
        with patch.object(self.w, '_after_close_notice'), patch.object(self.w, '_single_side_profiles', return_value=[]):
            self.w._after_close_same_balance(self.w.profiles.active_name, '50000')

    def test_external_card_explains_internal_confirmation_is_pending(self):
        card = self.closed()
        self.assertIn('場內平倉尚待確認', closed_time_text(card))

    def test_later_manual_read_starts_original_update_without_an_extra_click(self):
        self.closed()
        self.same()
        self.w._pnl_from_start_pending = True
        self.w.parameter_inputs['expected_sl_combined'].setText('-7')     # being typed: not LAB's to write
        with patch.object(gui, 'flash_toast'), patch.object(self.w, '_write_trade_parameter_values') as write:
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200'))
        write.assert_called_once()
        self.assertEqual(write.call_args.args[0], dict(internal_balance='50200.00', daily_pnl='200.00'))
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].text(), '200.00')
        self.assertEqual(self.w.parameter_inputs['expected_sl_combined'].text(), '-7')
        self.assertIn('正在自動寫回', self.w._balance_read_message)
        self.assertNotIn('按打勾', self.w._balance_read_message)

    def test_repeated_unchanged_manual_read_does_not_write(self):
        self.closed()
        self.same()
        self.w._pnl_from_start_pending = True
        with patch.object(gui, 'flash_toast'), patch.object(self.w, 'update_all_trade_parameters') as update, \
                patch.object(self.w, '_write_trade_parameter_values') as write:
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50000'))
        update.assert_not_called()
        write.assert_not_called()

    def test_first_internal_confirmation_is_logged_once_and_never_replaced(self):
        card = self.closed()
        with patch.object(self.w, 'log') as log:
            self.w._apply_closed_internal_check(card, dict(confirmed_at=1796043940))
            self.w._apply_closed_internal_check(card, dict(confirmed_at=1796043970))
        self.assertEqual(card['internal_closed_confirmed_at'], 1796043940)
        self.assertEqual(sum('場內平倉確認' in str(c) for c in log.call_args_list), 1)

    def test_open_or_unreadable_internal_does_not_get_a_fake_time(self):
        for check in [dict(open=True), dict(error='持倉分頁未顯示')]:
            card = self.closed()
            self.w._apply_closed_internal_check(card, check)
            self.assertNotIn('internal_closed_confirmed_at', card)
            self.assertIn('場內平倉尚待確認', closed_time_text(card))

    def test_expired_card_stays_hidden_on_recovery_and_new_position_cancels_it(self):
        card = self.closed()
        self.same()
        self.w._remove_after_close_card(card, '倒數 30 秒到')
        self.assertIs(self.w._close_followup_card(), card)
        self.assertIsNone(self.w._closed_result_card(restore=True))
        self.assertIsNone(self.w.shown_after_close_card())
        self.w._remove_after_close_card(card, '偵測到新持倉')
        self.assertIsNone(self.w._close_followup_card())
        with patch.object(self.w, 'log') as log:
            self.w._apply_closed_internal_check(card, dict(confirmed_at=1796043940))
        log.assert_not_called()

    def test_rebound_account_or_changed_day_cannot_resume_old_close(self):
        self.closed()
        self.same()
        self.w.store.data['platforms']['cTrader'].setdefault('account_number', {})['internal'] = 'different'
        self.assertIsNone(self.w._close_followup_card())

    def test_new_trading_day_cannot_resume_old_close(self):
        self.closed()
        with patch.object(self.w, '_trading_day_now', return_value='different-day'):
            self.assertIsNone(self.w._close_followup_card())

    def test_failed_position_read_never_says_the_position_is_gone(self):
        self.closed()
        name = self.w.profiles.active_name
        self.w._single_recheck[name] = 'tp'
        with patch.object(self.w, '_after_close_notice') as notice:
            self.w._single_live_checked(dict(profile=name, role='internal', discover=True, error='unreadable'))
        self.assertIn('無法確認持倉', notice.call_args.args[1])
        self.assertNotIn('持倉已經不在', notice.call_args.args[1])

    def test_recovery_requires_both_balance_and_pnl_to_match_authoritative_readback(self):
        card = self.closed()
        self.same()
        self.w._pnl_from_start_pending = True
        with patch.object(gui, 'flash_toast'), patch.object(self.w, '_write_trade_parameter_values'):
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200'))
        self.w.instruction = replace(self.w.instruction, internal_balance=Decimal('50200'), daily_pnl=Decimal('0'))
        context = self.w._trade_settings_context()
        payload = ({}, '', context[0], context[1], (context, self.w.instruction), {})
        with patch.object(self.w, '_send_after_close_summary') as summary:
            self.w._show_ruler_sheet(payload)
        summary.assert_not_called()
        self.assertTrue(card['balance_recovery_pending'])

    def test_balance_updated_another_way_ends_the_waiting(self):
        # 等待餘額更新, then the user pressed the check / typed 更新 (no
        # automatic recovery started): the verified new balance ends it.
        card = self.closed()
        self.same()
        self.assertIsNone(card.get('expected_recovery_balance'))
        self.w.instruction = replace(self.w.instruction, internal_balance=Decimal('49655'), daily_pnl=Decimal('-345'))
        context = self.w._trade_settings_context()
        payload = ({}, '', context[0], context[1], (context, self.w.instruction), {})
        with patch.object(self.w, '_send_after_close_summary') as summary:
            self.w._show_ruler_sheet(payload)
        summary.assert_called_once()

    def test_unchanged_sheet_balance_keeps_waiting(self):
        card = self.closed()
        self.same()
        context = self.w._trade_settings_context()
        payload = ({}, '', context[0], context[1], (context, self.w.instruction), {})
        with patch.object(self.w, '_send_after_close_summary') as summary:
            self.w._show_ruler_sheet(payload)
        summary.assert_not_called()
        self.assertTrue(card['balance_recovery_pending'])

    def test_manual_read_finds_the_shown_card_when_settings_changed(self):
        card = self.closed()
        self.same()
        self.w._pnl_from_start_pending = True
        with (patch.object(self.w, '_close_followup_card', return_value=None),
              patch.object(self.w, '_closed_result_card', return_value=card),
              patch.object(gui, 'flash_toast'),
              patch.object(self.w, '_write_trade_parameter_values') as update):
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200'))
        update.assert_called_once()
        self.assertEqual(card['expected_recovery_balance'], '50200.00')

    def test_duplicate_close_does_not_erase_card_or_repeat_completed_update(self):
        card = self.closed()
        card.update(balance='50,200.00', tp='接近 9 單結束', sl='接近 1 單結束',
                    internal_closed_confirmed_at=1796043940)
        with patch.object(self.w, '_after_close_update') as update, patch.object(gui.QTimer, 'singleShot'):
            self.w._live_pnl_closed(dict(profile=card['profile'], ticket=card['ticket'],
                                        outcome='closed', side='external'))
        update.assert_not_called()
        self.assertEqual(self.w.after_close_card['outcome'], 'tp')
        self.assertEqual(self.w.after_close_card['balance'], '50,200.00')
        self.assertEqual(self.w.after_close_card['internal_closed_confirmed_at'], 1796043940)

    def test_visible_recovery_restarts_thirty_seconds_and_invalidates_old_countdown(self):
        card = self.closed()
        with patch.object(gui.QTimer, 'singleShot') as later:
            self.w._start_after_close_countdown(card)
        expired_callback = later.call_args.args[-1]
        card['balance_recovery_pending'] = True
        with patch.object(gui.QTimer, 'singleShot') as renewed:
            self.w._update_visible_closed_card(card, balance='50,200.00')
        self.assertEqual(renewed.call_args.args[0], 30000)
        expired_callback()
        self.assertIs(self.w.shown_after_close_card(), card)

    def test_actual_write_and_readback_finish_card_once_in_real_signal_order(self):
        from test_progress_ruler import sheet_values
        card = self.closed()
        self.same()
        self.w._remove_after_close_card(card, '倒數 30 秒到')
        self.w._pnl_from_start_pending = True
        self.w._apply_closed_internal_check(card, dict(confirmed_at=1796043940))
        data = {'internal_balance': '50000', 'daily_pnl': '0'}

        class Reader:
            def read_field_values(_self, config, fields, **_kwargs):
                return {k: data.get(k, '') for k in fields}

            def write_field_values(_self, config, values, **_kwargs):
                data.update(values)
                return {k: k for k in values}

            def read(_self, config):
                return replace(instruction(), internal_balance=Decimal(data['internal_balance']),
                               daily_pnl=Decimal(data['daily_pnl']))

            def read_a1_values(_self, config, cells):
                source = sheet_values().get(config.get('worksheet'), {})
                return {c: source.get(c, '') for c in cells}

        self.w.reader = Reader()
        with patch.object(gui, 'flash_toast'), \
             patch.object(self.w, '_start', side_effect=lambda _label, task, **_kw: task()), \
             patch.object(self.w, '_record_daily_pnl_history'), \
             patch.object(self.w, '_after_close_notice') as notice:
            self.w._apply_internal_balance_read(dict(platform='cTrader', value='50200'))
        self.assertEqual(Decimal(data['internal_balance']), Decimal('50200'))
        self.assertEqual(Decimal(data['daily_pnl']), Decimal('200'))
        self.assertIsNone(self.w.shown_after_close_card())
        self.assertEqual(card['balance'], '')
        self.assertEqual(card['internal_closed_confirmed_at'], 1796043940)
        self.assertFalse(card['balance_recovery_pending'])
        self.assertIn('已更新並讀回確認', self.w._balance_read_message)
        notice.assert_called_once()


class ReadOnlyInternalClosureTests(unittest.TestCase):
    def test_phone_payload_contains_only_display_values(self):
        from trading_helper.close_followup import public_closed_card
        card = dict(profile='offline', outcome='tp', balance='50,200.00',
                    followup_context=('private account bindings',), expected_recovery_balance='50200')
        shown = public_closed_card(card)
        self.assertEqual(shown, dict(profile='offline', outcome='tp', balance='50,200.00'))
        self.assertIsNot(shown, card)

    def test_both_platforms_require_verified_empty_positions_and_view_only(self):
        from trading_helper.close_followup import read_internal_closure
        from types import SimpleNamespace
        for platform in ('cTrader', 'MT5'):
            for positions, expected in [((), True), ((SimpleNamespace(ticket='T1'),), False), (None, False)]:
                with self.subTest(platform=platform, positions=positions), \
                     patch('trading_helper.demo_broker_port.DemoUiBrokerPort') as factory:
                    port = factory.return_value
                    port.snapshot_positions.return_value = positions
                    result = read_internal_closure({}, platform, object(), object())
                    self.assertTrue(port.view_only)
                    port.snapshot_positions.assert_called_once_with(platform, 'internal')
                    self.assertEqual('confirmed_at' in result, expected)

    def test_reader_failure_keeps_confirmation_unknown(self):
        from trading_helper.close_followup import read_internal_closure
        with patch('trading_helper.demo_broker_port.DemoUiBrokerPort') as factory:
            factory.return_value.snapshot_positions.side_effect = RuntimeError('not visible')
            result = read_internal_closure({}, 'cTrader', object(), object())
        self.assertNotIn('confirmed_at', result)
        self.assertIn('error', result)


class MobileClosedMarkupTests(unittest.TestCase):
    def test_closed_and_no_quote_markup_does_not_use_blocked_inline_styles(self):
        from trading_helper.remote_mobile import ASSETS
        script = ASSETS['/app.js'][1]
        closed = script[script.index('function renderClosed('):script.index('var pip=')]
        self.assertNotIn('style="', closed)


if __name__ == '__main__':
    unittest.main()
