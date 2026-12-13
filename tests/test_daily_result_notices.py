"""Original sheet-stop messages, fresh profile reads and entry guards; offline."""
import time
import unittest
from unittest.mock import patch

from trading_helper import gui
from trading_helper.models import ValidationError
from trading_helper.sheets import SheetReader
from test_models import valid_values
from test_progress_ruler import sheet_values
import test_compact_followup_controls as fixtures


PROFIT = '已達到獲利目標,如有開啟來回打請確認當天起始階段是否在前一天的每日最大虧損附近'
LOSS = '今日已達到每日最大虧損 請隔天再繼續'


class Reader:
    def __init__(self, note, invalid):
        self.note, self.invalid = note, invalid

    def read(self, config):
        values = valid_values()
        values.update(internal_balance='53000', daily_pnl='3000')
        values[self.invalid] = '0' if self.invalid == 'internal_tp_points' else '-0.25'
        return SheetReader._instruction_from_values(4, values)

    def read_a1_values(self, config, cells):
        source = sheet_values().get(config.get('worksheet'), {})
        return {c: self.note if c == 'A20' else source.get(c, '') for c in cells}


class DailyResultNoticeTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        fixtures.CompactFollowUpControlsTests.setUpClass.__func__(cls)

    def read_invalid(self, note=PROFIT, invalid='internal_tp_points'):
        self.w.reader = Reader(note, invalid)
        with self.assertRaises(ValidationError) as raised:
            self.w._read_sheet_task()
        self.qtapp.processEvents()
        return raised.exception

    def close_pending(self, confirmed=True):
        self.w._after_close_notify_at = time.monotonic()
        self.w._after_close_notify_context = self.w._trade_settings_context()
        card = dict(profile=self.w.profiles.active_name, ticket='offline', outcome='tp',
                    side='internal' if confirmed else 'external', balance='', tp='', sl='')
        if confirmed:
            card['internal_closed_confirmed_at'] = time.time()
        self.w._after_close_cards()[self.w.profiles.active_name] = card

    def test_profit_close_has_one_formal_notice_and_keeps_values_and_entry_blocked(self):
        self.close_pending()
        with patch.object(self.w, '_after_close_notice') as notice, \
             patch.object(gui.QMessageBox, 'warning') as warning:
            error = self.read_invalid()
            self.w._show_error('交易數值需調整：'+error.sheet_reason)
        notice.assert_called_once()
        title, body = notice.call_args.args
        self.assertEqual(title, '今日獲利目標已達成')
        self.assertIn('最後一筆持倉已結束', body)
        self.assertIn('場內餘額與每日獲利／虧損已更新', body)
        self.assertNotIn('下一單', body)
        warning.assert_not_called()
        self.assertEqual(self.w.parameter_inputs['internal_balance'].placeholderText(), '53000')
        self.assertEqual(self.w.parameter_inputs['daily_pnl'].placeholderText(), '3000')
        with self.assertRaises(gui.AutomationError):
            self.w._require_instruction()
        with patch.object(gui.QMessageBox, 'warning'), patch.object(self.w, '_start_fill_worker') as worker:
            self.w.fill_both()
            self.w.fill_role('internal')
            self.w.fill_role('external')
        worker.assert_not_called()

    def test_daily_loss_reason_survives_negative_lot_validation(self):
        self.close_pending()
        with patch.object(self.w, '_after_close_notice') as notice:
            error = self.read_invalid(LOSS, 'internal_lot')
        self.assertEqual(error.sheet_reason, LOSS)
        self.assertEqual(notice.call_args.args[0], '已達每日最大虧損限制')
        self.assertIn('下一交易日', notice.call_args.args[1])
        self.assertTrue(self.w._balance_warning_active())

    def test_uncertain_upper_limit_text_is_not_claimed_as_completed(self):
        text = '每日獲利/虧損數值設定有誤,或已達到今日獲利上限'
        self.assertEqual(self.w._daily_end_kind(text), '')
        with patch.object(self.w, '_after_close_notice') as notice:
            self.read_invalid(text)
        notice.assert_not_called()

    def test_switch_read_shows_latest_sheet_toast_without_close_or_balance_claims(self):
        self.w._profile_sheet_notice = self.w._trade_settings_context()
        with patch.object(self.w, '_publish_balance_note') as toast, \
             patch.object(self.w, '_after_close_notice') as popup:
            self.read_invalid()
        popup.assert_not_called()
        toast.assert_called_once()
        self.assertIn('試算表已重新讀取', toast.call_args.args[1])
        self.assertIn('今日獲利目標已達成', toast.call_args.args[1])
        self.assertNotIn('餘額已更新', toast.call_args.args[1])

    def test_stale_profile_read_cannot_apply_or_release_a_new_read(self):
        old = self.w._trade_settings_context()
        self.w._sheet_generation = getattr(self.w, '_sheet_generation', 0)+1
        self.w._sheet_read_pending = True
        self.w._profile_sheet_notice = self.w._trade_settings_context()
        with patch.object(self.w, '_publish_balance_note') as toast:
            self.w._show_ruler_sheet((sheet_values(), '', old[0], old[1],
                                     (old, None), {'reason': PROFIT}))
        toast.assert_not_called()
        self.assertTrue(self.w._sheet_read_pending)
        self.assertIsNone(self.w.ruler_sheet_values)

    def test_failed_switch_read_blocks_old_instruction_and_reports_failure(self):
        self.w.instruction = gui.TradeInstruction.from_mapping(4, valid_values())
        self.w.reader = Reader(PROFIT, 'internal_tp_points')
        self.w.reader.read = lambda config: (_ for _ in ()).throw(ValidationError('offline'))
        self.w._profile_sheet_notice = self.w._trade_settings_context()
        with patch.object(self.w, '_start') as start, \
             patch.object(self.w, '_publish_balance_note') as toast:
            self.w.read_sheet()
            with self.assertRaises(ValidationError):
                start.call_args.args[1]()
            self.qtapp.processEvents()
        self.assertIn('讀取失敗', toast.call_args.args[1])
        self.assertNotIn('已達成', toast.call_args.args[1])
        with self.assertRaises(gui.AutomationError):
            self.w._require_instruction()

    def test_external_close_alone_never_claims_last_internal_position_is_closed(self):
        self.close_pending(confirmed=False)
        with patch.object(self.w, '_after_close_notice') as notice:
            self.read_invalid()
        body = notice.call_args.args[1]
        self.assertIn('場內平倉尚待確認', body)
        self.assertNotIn('最後一筆持倉已結束', body)

    def test_background_profile_uses_the_same_end_message(self):
        with patch.object(self.w, '_after_close_notice') as notice, patch.object(self.w, '_mark_day'):
            self.w._after_close_background_done(dict(profile='Other', kind='done', value='53000',
                                                     warnings=PROFIT, state=None))
        self.assertEqual(notice.call_args.args[0], '今日獲利目標已達成')
        self.assertIn('Other', notice.call_args.args[1])

    def test_phone_does_not_add_a_second_error_popup_for_the_same_notice(self):
        from trading_helper.remote_ui import RemoteController
        from types import SimpleNamespace
        remote = SimpleNamespace(app=self.w, active={'errors': []})
        RemoteController._error(remote, '交易數值需調整：'+LOSS)
        self.assertTrue(remote.active.get('receipt_shown'))
        self.assertEqual(remote.active['sheet_notice']['title'], '已達每日最大虧損限制')

    def test_confirmed_sheet_write_is_not_rolled_back_when_the_day_ends(self):
        reader = Reader(LOSS, 'internal_lot')
        reader.cells = {'C6': '50000', 'A6': '0'}
        calls = []
        def read_fields(config, fields, **kwargs):
            calls.append('readback')
            return dict(reader.cells)
        def write_fields(config, values, **kwargs):
            calls.append('write')
            targets = {'internal_balance': 'C6', 'daily_pnl': 'A6'}
            reader.cells.update({targets[k]: v for k,v in values.items()})
            return {k: targets[k] for k in values}
        reader.read_field_values = read_fields
        reader.write_field_values = write_fields
        self.w.reader = reader
        self.close_pending()
        with patch.object(self.w, '_start') as start, \
             patch.object(self.w, '_record_daily_pnl_history'), \
             patch.object(self.w, '_after_close_notice') as notice:
            self.w._write_trade_parameter_values({'internal_balance':'53000','daily_pnl':'3000'},
                                                 '餘額與每日盈虧', busy=False)
            with self.assertRaises(ValidationError):
                start.call_args.args[1]()
        self.assertEqual(calls[:3], ['readback','write','readback'])
        self.assertEqual(reader.cells, {'C6':'53000','A6':'3000'})
        self.assertEqual(calls.count('write'), 1)
        notice.assert_called_once()
        self.assertEqual(notice.call_args.args[0], '已達每日最大虧損限制')

    def test_new_normal_sheet_result_releases_only_the_original_warning(self):
        with patch.object(self.w, '_after_close_notice'):
            self.read_invalid()
        self.w.reader.read = lambda config: gui.TradeInstruction.from_mapping(4, valid_values())
        self.w.reader.note = ''
        self.w.reader.spreadsheet_title = lambda config: 'Offline'
        with patch.object(self.w, '_after_close_notice') as notice:
            self.w._read_sheet_task()
        notice.assert_not_called()
        self.assertFalse(self.w._balance_warning_active())
        self.assertIsNotNone(self.w._require_instruction())
