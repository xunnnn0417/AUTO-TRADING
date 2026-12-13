"""Approved desktop/phone parity. All fixtures use isolated local data."""
import json
import secrets
import unittest
from unittest.mock import patch
from copy import deepcopy

from PySide6.QtWidgets import QApplication

import test_mobile_remote as fixtures
from trading_helper import gui


class HistoryTransportTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.MobileTransportTests.setUpClass.__func__)
    setUp = fixtures.MobileTransportTests.setUp
    tearDown = fixtures.MobileTransportTests.tearDown
    http = fixtures.MobileTransportTests.http
    pair = fixtures.MobileTransportTests.pair
    def test_history_requires_pairing_and_valid_bounded_query(self):
        self.server.history_page = lambda query: {"rows": [], "total": 0}
        self.assertEqual(self.http(path='/api/history?tab=close')[0], 401)
        _, headers, _ = self.pair()
        headers = {'Cookie': headers['Set-Cookie'].split(';')[0]}
        status, response, raw = self.http(path='/api/history?tab=close&limit=25&offset=0', headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['rows'], [])
        self.assertEqual(response['Cache-Control'], 'no-store')
        for query in ('tab=close&limit=1000', 'tab=close&offset=-1', 'tab=close&tab=operation',
                      'tab=operation&profile=x', 'tab=close&unknown=1'):
            self.assertEqual(self.http(path='/api/history?'+query, headers=headers)[0], 400, query)


class AdapterParityTests:
    setUpClass = classmethod(fixtures.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = fixtures.MobileDesktopAdapterTests.setUp
    tearDown = fixtures.MobileDesktopAdapterTests.tearDown
    command = fixtures.MobileDesktopAdapterTests.command

    def editor_args(self, **values):
        return dict(editor=dict(revision=self.controller._rest_revision(), **values))

    def answer_setting(self, caption):
        def answer(box):
            box.open()
            self.qtapp.processEvents()
            descriptor = self.controller._dialog_snapshot()
            self.assertFalse(descriptor['desktop_required'])
            chosen = next(b for b in descriptor['buttons'] if b['text'] == caption)
            self.controller._command(self.device, dict(id=secrets.token_hex(12), action='dialog', args={
                'dialog': descriptor['id'], 'button': chosen['id'], 'checks': {}}))
            self.qtapp.processEvents()
            return 0
        return answer

    def test_settings_enable_can_be_declined_and_accepted_on_phone(self):
        name = self.w.profiles.active_name
        with patch.object(gui.ThemedMessageBox, 'exec', self.answer_setting('先不要')):
            self.command('rest_settings', self.editor_args(op='profile', name=name, checked=True))
            self.qtapp.processEvents()
        self.assertFalse(self.w.rest_close_checkbox.isChecked())
        self.controller._finish()
        with patch.object(gui.ThemedMessageBox, 'exec', self.answer_setting('開啟休市平倉')):
            self.command('rest_settings', self.editor_args(op='profile', name=name, checked=True))
            self.qtapp.processEvents()
        self.assertTrue(self.w.rest_close_checkbox.isChecked())
        self.assertTrue(self.w.store.data['ui']['rest_close_enabled'])

    def test_settings_apply_changes_checked_profiles_only_and_replay_cannot_apply_again(self):
        active = self.w.profiles.active_name
        self.w.store.data['ui']['rest_close_enabled'] = True
        self.w.profiles.data['profiles']['未勾選'] = deepcopy(self.w.store.data)
        self.w.profiles.data['profiles']['未勾選']['ui'].update(rest_close_enabled=False, rest_close_minutes=45)
        self.w.profiles.save()
        with patch.object(gui.ThemedMessageBox, 'exec', self.answer_setting('套用')):
            request = self.command('rest_settings', self.editor_args(op='apply', time='20', profiles=[active]))
            self.qtapp.processEvents()
        self.assertEqual(self.w.store.data['ui']['rest_close_minutes'], 20)
        self.assertEqual(self.w.profiles.data['profiles']['未勾選']['ui']['rest_close_minutes'], 45)
        self.controller._finish()
        with patch.object(gui.RestCloseSettingsDialog, '_apply_minutes') as apply:
            self.controller._command(self.device, request)
            self.qtapp.processEvents()
        apply.assert_not_called()

    def test_settings_draft_discard_and_stale_bindings_do_not_write(self):
        self.w.store.data['ui']['rest_close_enabled'] = True
        args = self.editor_args(op='close_draft', time='30', profiles=[self.w.profiles.active_name])
        before = deepcopy(self.w.store.data)
        with patch.object(gui.ThemedMessageBox, 'exec', self.answer_setting('不套用')):
            self.command('rest_settings', args)
            self.qtapp.processEvents()
        self.assertEqual(self.w.store.data, before)
        self.assertTrue(self.controller.active['rest_editor_result']['closed'])
        self.controller._finish()
        self.w.store.data['platforms']['cTrader']['window_title']['internal'] = 'changed binding'
        with patch.object(gui.RestCloseSettingsDialog, '_apply_minutes') as apply:
            self.command('rest_settings', args)
            self.qtapp.processEvents()
        apply.assert_not_called()
        self.assertIn('已改變', self.controller.active['errors'][-1])

    def test_successful_dual_entry_toast_survives_minimize_without_restoring_main(self):
        self.w.showMinimized()
        self.qtapp.processEvents()
        report = dict(success=True, title='雙邊開倉及 SL／TP 同步完成', message='場內：已確認進場\n場外：已確認進場')
        with patch.object(self.w, '_remember_successful_expected_sl'), patch.object(self.w, '_publish_balance_note') as note:
            self.w._show_auto_entry_result(report)
        self.qtapp.processEvents()
        toast = self.w._entry_success_toast
        self.assertIsNone(self.w._auto_entry_receipt)
        self.assertTrue(toast.isWindow())
        self.assertTrue(toast.isVisible())
        self.assertTrue(self.w.isMinimized())
        self.assertIn('已確認進場', toast.text())
        note.assert_called_once()
        # 只瞄點差：電腦和手機都 3 秒就消失。
        self.assertEqual(note.call_args.kwargs['duration'], 3000)
        self.assertEqual(gui.ENTRY_DONE_TOAST_MS, 3000)
        toast.hide()

    def test_history_updates_same_receipt_and_only_exposes_public_fields(self):
        card = dict(close_id='receipt', profile='方案甲', side='internal', outcome='sl',
                    tp='接近 1 單結束', sl='接近 5 單結束', balance_status='pending')
        self.w.close_history.upsert(card)
        # 本交易日 by Taiwan time, as the cards are dated: on a UTC machine
        # (GitHub) the local clock gave another day between 23:00 and 07:00 UTC.
        from datetime import datetime, timedelta, timezone
        from trading_helper.trading_day import trading_day_key
        today = trading_day_key(datetime.now(timezone(timedelta(hours=8))))[0]
        day = patch.object(self.w, '_trading_day_now', return_value=today)
        day.start()
        self.addCleanup(day.stop)
        query = dict(tab='close', profile='', offset=0, limit=25)
        before = self.controller._history_page(query)
        self.assertEqual(before['total'], 1)
        self.w.close_history._rows['receipt']['secret'] = 'must not leave desktop'
        import time
        self.w.close_history.upsert(card, balance='50001', daily_pnl='1', internal_closed_confirmed_at=time.time())
        after = self.controller._history_page(query)
        self.assertEqual(after['total'], 1)
        self.assertEqual(after['rows'][0]['balance'], '50001')
        self.assertNotIn('secret', after['rows'][0])
        self.assertNotEqual(before['revision'], after['revision'])
        self.assertEqual(self.controller._history_page(dict(query, profile='其他'))['rows'], [])
        self.assertEqual(self.controller._history_page(dict(query, offset=1))['rows'], [])

    def test_operation_history_newest_first_and_does_not_run_sheet_or_broker(self):
        self.w.log_text.clear()
        self.w.log_text.appendPlainText('first')
        self.w.log_text.appendPlainText('second')
        with patch.object(self.w, '_start') as start:
            page = self.controller._history_page(dict(tab='operation', profile='', offset=0, limit=25))
        self.assertEqual([r['text'] for r in page['rows']], ['second', 'first'])
        start.assert_not_called()

    def test_copy_is_local_metadata_and_forged_remote_click_never_consumes_dialog(self):
        dialog = self.w._copy_rows_dialog('價格', '可複製', [('止損', '3650.00')])
        dialog.setModal(True)
        dialog.show()
        self.qtapp.processEvents()
        descriptor = self.controller.snapshot()['dialog']
        copy = next(b for b in descriptor['buttons'] if b['text'] == '3650.00')
        self.assertEqual(copy['copy_text'], '3650.00')
        with patch.object(QApplication, 'clipboard') as clipboard:
            self.controller._command(self.device, dict(id=secrets.token_hex(12), action='dialog', args={
                'dialog': descriptor['id'], 'button': copy['id'], 'checks': {}}))
            self.qtapp.processEvents()
        clipboard.assert_not_called()
        self.assertIsNone(self.controller.consumed_dialog)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(any(b['text'] == '關閉' for b in self.controller.snapshot()['dialog']['buttons']))
        dialog.close()


# Reuse setup helpers without collecting the fixtures' original tests twice.
class MobileParityTests(AdapterParityTests, unittest.TestCase):
    pass
