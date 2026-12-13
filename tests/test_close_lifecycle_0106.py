"""Production Qt entrypoints with fake ports/sheets only."""
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import unittest
from trading_helper import gui
from test_auto_entry_state_machine import instruction
import test_compact_followup_controls as fixtures

class CloseLifecycleTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp=fixtures.CompactFollowUpControlsTests.setUp
    tearDown=fixtures.CompactFollowUpControlsTests.tearDown

    def card(self):
        w=self.w;name=w.profiles.active_name
        w.instruction=replace(instruction(),original_sl_points=D('-7.5'),expected_sl_points=D('-8'))
        w.auto_adjust_repeat_sl.blockSignals(True);w.auto_adjust_repeat_sl.setChecked(True);w.auto_adjust_repeat_sl.blockSignals(False)
        card=dict(profile=name,ticket='old',outcome='sl',side='internal',balance_verified=True,
                  internal_closed_confirmed_at=123,close_id='receipt',followup_context=w._close_followup_context(name))
        w._close_followups={name:card};return card

    def test_failed_prepare_resumes_receipt_once_without_an_automatic_retry_loop(self):
        card=self.card();w=self.w
        with patch.object(gui.QTimer,'singleShot'),patch('trading_helper.gui.is_test_profile',return_value=False):
            resumed=Mock(side_effect=lambda:w._queue_next_sl(card,Mock()))
            self.assertTrue(w._queue_next_sl(card,resumed));job=w._next_sl_jobs[card['profile']]
            self.assertFalse(w._entry_sl_ready())
            w._next_sl_done(dict(job=job,kind='error',error='offline read failure'))
        resumed.assert_called_once();self.assertFalse(w._next_sl_busy());self.assertFalse(w._entry_sl_ready())
        self.assertEqual(w.close_history.rows()[0]['next_sl_status'],'error')

    def test_fill_prepares_a_pending_sl_then_continues_by_itself(self):
        card=self.card();card['next_sl_status']='error';w=self.w;roles=('internal','external')
        with patch.object(gui.QTimer,'singleShot') as timer,patch('trading_helper.gui.is_test_profile',return_value=False), \
             patch.object(gui,'flash_toast') as toast,patch.object(gui.QMessageBox,'information') as box:
            w._launch_fill(roles)
            job=w._next_sl_jobs[card['profile']]
            w._launch_fill(roles)                       # pressed again: still the one job
            self.assertIs(w._next_sl_jobs[card['profile']],job)
            box.assert_not_called();self.assertEqual(toast.call_count,2)
            w._next_sl_done(dict(job=job,kind='updated',value='-9'))
            then=timer.call_args.args[2]
            with patch.object(w,'_launch_fill') as fill:
                then()
        fill.assert_called_once_with(roles,sl_retried=True)
        self.assertTrue(w._entry_sl_ready())

    def test_fill_still_blocked_says_why_and_does_not_loop(self):
        card=self.card();card['next_sl_status']='waiting';card.pop('internal_closed_confirmed_at');w=self.w
        with patch.object(gui.QTimer,'singleShot') as timer,patch('trading_helper.gui.is_test_profile',return_value=False), \
             patch.object(gui,'flash_toast'),patch.object(gui.QMessageBox,'information') as box:
            w._launch_fill(('internal','external'))
            job=w._next_sl_jobs[card['profile']]
            w._next_sl_done(dict(job=job,kind='waiting',reason='場內平倉尚待確認 · 仍有持倉'))
            timer.call_args.args[2]()
        box.assert_called_once()
        self.assertIn('仍有持倉',box.call_args.args[2])
        self.assertFalse(w._next_sl_busy())

    def test_job_that_read_an_empty_internal_account_confirms_the_close(self):
        card=self.card();card.pop('internal_closed_confirmed_at');card['closure_note']='場內平倉尚待確認 · 請確認平台持倉分頁'
        w=self.w;resumed=Mock()
        with patch.object(gui.QTimer,'singleShot'),patch('trading_helper.gui.is_test_profile',return_value=False):
            w._queue_next_sl(card,resumed);job=w._next_sl_jobs[card['profile']]
            w._next_sl_done(dict(job=job,kind='updated',value='-9',internal_confirmed_at=456.0))
        self.assertEqual(card['internal_closed_confirmed_at'],456.0)
        self.assertNotIn('closure_note',card)
        resumed.assert_called_once();self.assertFalse(w._next_sl_busy())

    def test_changed_binding_invalidates_queued_job_without_resuming(self):
        card=self.card();w=self.w;resumed=Mock()
        with patch.object(gui.QTimer,'singleShot'),patch('trading_helper.gui.is_test_profile',return_value=False):
            w._queue_next_sl(card,resumed);job=w._next_sl_jobs[card['profile']]
            w.store.data['platforms']['cTrader'].setdefault('account_number',{})['internal']='different'
            w._next_sl_done(dict(job=job,kind='updated',value='-9'))
        resumed.assert_not_called();self.assertFalse(w._next_sl_busy())

    def test_manual_close_creates_one_receipt_with_internal_confirmation(self):
        w=self.w;name=w.profiles.active_name
        text=name+'｜場內 cTrader：已平倉，畫面顯示沒有持倉。'
        w._register_manual_closes(text)
        card=w._close_followup_card();self.assertTrue(card['manual_operation'])
        self.assertGreater(card['internal_closed_confirmed_at'],0)
        w._register_manual_closes(text)
        self.assertEqual(len(w.close_history.rows()),1)
        self.assertEqual(w.close_history.rows()[0]['close_reason'],'手動平倉')

    def test_external_close_does_not_claim_internal_closed_on_a_failed_result(self):
        w=self.w;name=w.profiles.active_name
        w._register_manual_closes(name+'｜場外 MT5：已平倉，並確認無剩餘持倉。\n'+name+'｜場內 cTrader：沒有完成——讀取失敗')
        card=w._close_followup_card();self.assertNotIn('internal_closed_confirmed_at',card)
        self.assertIn('場內平倉尚待確認',card['closure_note'])

    def test_records_has_exactly_close_and_operation_tabs(self):
        self.assertEqual([self.w.record_tabs.tabText(i) for i in range(self.w.record_tabs.count())],['交易紀錄','操作紀錄'])

    def test_single_entry_guard_stops_before_any_platform_or_form_access(self):
        with patch.object(self.w,'_entry_sl_ready',return_value=False),patch.object(self.w.automation,'fill') as fill:
            with self.assertRaisesRegex(gui.AutomationError,'SL 尚未準備'):
                self.w._single_entry_task(dict(role='internal',platform='cTrader'))
        fill.assert_not_called()

    def test_unconfirmed_custom_write_does_not_clear_preparation_failure(self):
        card=self.card();card['next_sl_status']='error';w=self.w
        w.parameter_inputs['expected_sl_combined'].setText('-12')
        with patch.object(w,'_write_trade_parameter_values'):
            w.update_all_trade_parameters()
        self.assertEqual(card['next_sl_status'],'error')
        with patch.object(w,'_day_start_record',return_value={}):
            w._after_parameters_written(dict(values={'expected_sl_points':'-12'},by_hand=True))
        self.assertEqual(card['next_sl_status'],'unchanged')

    def test_manual_paired_close_and_later_monitor_event_share_one_history_receipt(self):
        w=self.w;name=w.profiles.active_name
        w._close_both_at=__import__('time').monotonic();w._close_both_result_profiles=[name];w._close_both_closed_tickets=set()
        w._register_manual_closes(name+'｜場外 MT5：已平倉，並確認無剩餘持倉。')
        original=w._close_followup_card()['close_id']
        with patch.object(w,'_after_close_update') as update,patch.object(gui.QTimer,'singleShot'):
            w._live_pnl_closed(dict(profile=name,ticket='real-monitor-ticket',side='external',outcome='closed'))
        update.assert_not_called()
        self.assertEqual(w._close_followup_card()['close_id'],original)
        self.assertEqual(len(w.close_history.rows()),1)

    def test_missed_close_preparation_never_creates_a_fake_receipt_or_card(self):
        w=self.w;card=self.card();w._close_followups.clear()
        from trading_helper.post_close_sl import repeat_context
        from trading_helper.post_close_sl import preparation_scope
        w.store.data['ui'].update(last_auto_entry_sl_context=repeat_context(w.profiles.active_name,w.store.data['sheet'].get('spreadsheet_url',''),w.instruction),last_auto_entry_sl_points='-8')
        w.store.data['ui']['last_auto_entry_sl_scope']=preparation_scope(w.store.data)
        with patch.object(gui.QTimer,'singleShot'),patch('trading_helper.gui.is_test_profile',return_value=False):
            w._prepare_sl_after_sync()
        self.assertTrue(w._next_sl_busy());self.assertIsNone(w._close_followup_card())
        self.assertEqual(w.close_history.rows(),[])
        self.assertFalse(w._after_close_cards())

    def test_queued_worker_writes_only_next_sl_and_refreshes_authoritative_ui(self):
        from trading_helper.post_close_sl import repeat_context
        w=self.w;card=self.card();current=[w.instruction];writes=[]
        w.store.data['ui'].update(last_auto_entry_sl_context=repeat_context(card['profile'],w.store.data['sheet'].get('spreadsheet_url',''),current[0]),last_auto_entry_sl_points='-8')
        def write(cfg,values,**kw):
            writes.append(values);current[0]=replace(current[0],expected_sl_points=D(values['expected_sl_points']));return {'expected_sl_points':'SL'}
        w.reader=NS(read=lambda cfg:current[0],write_field_values=write,read_field_values=lambda *a,**kw:{'SL':str(current[0].expected_sl_points)})
        resume=Mock()
        with patch.object(gui.QTimer,'singleShot'),patch('trading_helper.gui.is_test_profile',return_value=False):
            w._queue_next_sl(card,resume)
        job=w._next_sl_jobs[card['profile']]
        with patch.object(w,'_start',side_effect=lambda label,task,**kw:task()),patch('trading_helper.demo_broker_port.DemoUiBrokerPort.snapshot_positions',return_value=()),patch.object(w,'_read_sheet_task',side_effect=lambda **kw:setattr(w,'instruction',current[0])) as refresh:
            w._advance_next_sl(job)
        self.assertEqual(len(writes),1);self.assertEqual(set(writes[0]),{'expected_sl_points'})
        self.assertEqual(card['next_sl_status'],'updated');refresh.assert_called_once();resume.assert_called_once()
        self.assertEqual(w.instruction.expected_sl_points,D(card['next_sl_value']));self.assertTrue(w._entry_sl_ready())
        self.assertEqual(len(w.close_history.rows()),1)

    def test_countdown_uses_selected_profiles_bound_context(self):
        context=NS(store=NS(data={}),profiles=NS(active_name='Other'))
        plan=[('internal','Other｜場內','cTrader',{},context)]
        with patch.object(gui,'_bound_broker_main',return_value='main') as bound,patch('trading_helper.close_both.ctrader_position_text',return_value='Close 1'):
            gate=self.w._close_countdown(plan,.01,False);gate()
        self.assertIs(bound.call_args.args[0],context)

    def test_cancelled_countdown_does_not_own_a_later_natural_close(self):
        w=self.w;w._close_both_result_profiles=[w.profiles.active_name]
        with patch.object(w,'_close_countdown',side_effect=gui.EmergencyStopped()),patch.object(w,'_run_close_both_sides') as close:
            with self.assertRaises(gui.EmergencyStopped):w._run_close_both([('internal','場內','cTrader',{})],countdown=5)
        close.assert_not_called();self.assertEqual(w._close_both_result_profiles,[])
        self.assertEqual(w._close_both_closed_tickets,set());self.assertLess(w._close_both_at,0)
