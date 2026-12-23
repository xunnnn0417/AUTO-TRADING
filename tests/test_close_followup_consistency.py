"""Close notifications and balance ownership: fake windows/sheets only."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper import gui
import test_compact_followup_controls as fixtures


class CloseFollowupTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp=fixtures.CompactFollowUpControlsTests.setUp
    tearDown=fixtures.CompactFollowUpControlsTests.tearDown

    def test_desktop_phone_and_rest_all_push_exactly_one_result(self):
        for phone,rest in [(False,False),(True,False),(False,True)]:
            with self.subTest(phone=phone,rest=rest):
                self.w._close_both_phone=phone;self.w._close_both_rest=rest
                with patch.object(gui.QTimer,'singleShot') as later,patch.object(self.w,'_push_trade_message') as push, \
                     patch.object(self.w,'_publish_balance_note') as toast:
                    self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
                    push.assert_not_called()                # waits for the balance: one notice
                    self.w._send_close_push()
                    self.w._send_close_push()
                push.assert_called_once()
                self.assertIn('場內已平倉',push.call_args.args[1])
                self.assertTrue(any(c.args[-1]==self.w._balance_after_close_both for c in later.call_args_list))
                if rest:
                    box=self.w._close_result_batch['box']
                    self.assertTrue(box.isVisible())
                    self.assertIn('更新中',box._primary_text.text())
                    toast.assert_not_called()
                    box.close()
                else:
                    toast.assert_called_once()

    def test_empty_and_unknown_results_notify_without_claiming_a_close(self):
        for detail in ['無持倉，已略過。','沒有完成——無法確認持倉。']:
            with self.subTest(detail=detail),patch.object(gui.QMessageBox,'information'), \
                 patch.object(gui.QTimer,'singleShot') as later,patch.object(self.w,'_push_trade_message') as push:
                self.w._close_both_rest=True
                self.w._show_close_both_result('場內 cTrader：'+detail)
            push.assert_called_once()
            self.assertFalse(any(c.args[-1]==self.w._balance_after_close_both for c in later.call_args_list))
            self.w._close_result_batch['box'].close()

    def test_close_detected_inside_result_dialog_keeps_card_without_second_update(self):
        name=self.w.profiles.active_name
        self.w._close_both_target_tickets={(name,'T1')}
        def dialog(*_args):
            self.w._live_pnl_closed(dict(profile=name,ticket='T1',side='internal',outcome='closed'))
        with patch.object(gui.QTimer,'singleShot') as later, \
             patch.object(self.w,'_after_close_update') as update,patch.object(self.w,'_push_trade_message'):
            self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
            dialog()
        update.assert_not_called()
        self.assertTrue(any(c.args[-1]==self.w._balance_after_close_both for c in later.call_args_list))
        self.assertEqual(self.w.after_close_card['ticket'],'T1')

    def test_balance_followup_uses_closed_profiles_even_after_switch(self):
        name=self.w.profiles.active_name
        self.w._close_both_balance_profiles=['Other',name]
        with patch.object(self.w,'can_update',return_value=True), \
             patch.object(self.w,'_after_close_background') as background, \
             patch.object(self.w,'_after_close_update') as active:
            self.w._balance_after_close_both()
        background.assert_called_once_with('Other',None)
        active.assert_called_once()

    def test_exhausted_balance_wait_sends_a_notice_instead_of_only_a_log(self):
        self.w._close_both_balance_profiles=['Other']
        self.w._close_both_balance_tries=1
        with patch.object(self.w,'can_update',return_value=False), \
             patch.object(self.w,'_after_close_notice') as notice:
            self.w._balance_after_close_both()
        self.assertEqual(notice.call_args.args[0],'平倉後餘額尚未更新')
        self.assertIn('Other',notice.call_args.args[1])

    def test_close_plan_captures_only_matching_single_position_roles(self):
        name=self.w.profiles.active_name
        self.w.single_live=SimpleNamespace(targets={
            name:dict(ticket='T1',role='internal',platform='cTrader'),
            'Other':dict(ticket='T2',role='external',platform='cTrader')})
        plan=[('internal',name+'｜場內','cTrader',{}),
              ('internal','Other｜場內','cTrader',{})]
        with patch.object(self.w,'_run_close_both_sides'):
            self.w._run_close_both(plan)
        self.assertEqual(self.w._close_both_target_tickets,{(name,'T1')})
        self.assertEqual(self.w._close_both_target_roles,{(name,'T1'):'internal'})

    def test_inflight_read_is_deferred_until_close_operation_has_a_result(self):
        self.w._active_tasks=1;self.w._active_task_name='兩邊平倉'
        self.addCleanup(setattr,self.w,'_active_tasks',0)
        with patch.object(gui.QTimer,'singleShot') as later:
            self.w._single_live_checked(dict(profile=self.w.profiles.active_name,ticket='T1',positions=[]))
        later.assert_called_once()

    def test_successful_external_close_does_not_claim_failed_internal_ticket(self):
        name=self.w.profiles.active_name
        self.w._close_both_target_tickets={(name,'T1')}
        self.w._close_both_target_roles={(name,'T1'):'internal'}
        with patch.object(gui.QMessageBox,'information'),patch.object(gui.QTimer,'singleShot'), \
             patch.object(self.w,'_push_trade_message'):
            self.w._show_close_both_result('場內 cTrader：沒有完成——仍有持倉。\n場外 MT5：已平倉，並確認無剩餘持倉。')
        self.assertNotIn((name,'T1'),self.w._close_both_closed_tickets)
        with patch.object(self.w,'_after_close_update') as update:
            self.w._live_pnl_closed(dict(profile=name,ticket='T1',side='internal',outcome='tp'))
        update.assert_called_once()

    def test_hit_arriving_for_the_same_helper_closed_ticket_is_not_updated_twice(self):
        name=self.w.profiles.active_name
        self.w._close_both_at=time.monotonic()
        self.w._close_both_result_profiles=[name]
        self.w._close_both_closed_tickets={(name,'T1')}
        for outcome in ('tp','sl'):
            with self.subTest(outcome=outcome),patch.object(self.w,'_after_close_update') as update:
                self.w._live_pnl_closed(dict(profile=name,ticket='T1',side='internal',outcome=outcome))
            update.assert_not_called()
            self.assertEqual(self.w.after_close_card['outcome'],outcome)

    def test_background_success_and_attention_cases_share_one_notice_policy(self):
        name=self.w.profiles.active_name
        for confirmed,warning,other,state_ok,expected in [
                (True,'','',True,True),(False,'','',True,False),
                (True,'資料待確認','',True,False),(True,'','請確認其他裝置',True,False),
                (True,'','',False,False)]:
            with self.subTest(confirmed=confirmed,warning=warning,other=other,state_ok=state_ok):
                card=dict(profile=name,ticket='T1')
                if confirmed:card['internal_closed_confirmed_at']=time.time()
                self.w._closed_cards={name:card};self.w.after_close_card=card
                state=SimpleNamespace(win_hint=1,loss_hint=2) if state_ok else None
                with patch.object(self.w,'_mark_day'),patch.object(self.w,'_refresh_after_close_card'), \
                     patch.object(self.w.account_ruler,'_segment_text',return_value='剩餘單數 · 1 單'), \
                     patch.object(self.w,'_after_close_notice') as notice:
                    self.w._after_close_background_done(dict(profile=name,kind='done',value='50125',
                                                              state=state,warnings=warning,other_line=other))
                self.assertEqual(notice.call_args.kwargs.get('passive',False),expected)
