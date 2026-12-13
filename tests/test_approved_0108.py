"""Approved balance evidence, close delivery, readiness and day boundaries."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QPushButton
from trading_helper import gui,balance_audit
from trading_helper.close_both import compact_close_results
from trading_helper.close_history import current_day_rows
from trading_helper.operation_state import busy
import test_mobile_remote as fixtures


class ApprovedTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp=fixtures.MobileDesktopAdapterTests.setUp
    tearDown=fixtures.MobileDesktopAdapterTests.tearDown

    def test_success_evidence_survives_sheet_generation_but_not_profile_or_custom_values(self):
        self.w.instruction=fixtures.sample()
        balance,pnl=self.w._cash_reference_values()
        balance_audit.sample(self.w,balance,pnl,True)
        self.w._sheet_generation=getattr(self.w,'_sheet_generation',0)+1
        self.assertTrue(balance_audit.verify(self.w))
        self.assertEqual(self.controller.snapshot()['balance_audit']['state'],'updated')
        self.w.parameter_inputs['daily_pnl'].setText('123')
        self.assertEqual(self.controller.snapshot()['balance_audit']['state'],'draft')
        self.w.parameter_inputs['daily_pnl'].clear()
        with patch.object(self.w,'_balance_context',return_value=('another',)):
            self.assertEqual(balance_audit.payload(self.w)['state'],'unknown')

    def test_every_busy_flag_disables_main_side_and_phone_and_restores_existing_rules(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        button=self.w.parameter_update_button
        for flag in ('_active_tasks','_parameter_write_active','_parameter_write_pending',
                     '_trade_settings_busy','_update_in_progress','_fill_waiting_for_sheet','_balance_read_running'):
            old=getattr(self.w,flag,None)
            with self.subTest(flag=flag):
                setattr(self.w,flag,True)
                self.w._refresh_operation_controls()
                self.w.side_panel.sync_from_main()
                self.assertTrue(busy(self.w))
                self.assertFalse(button.isEnabled())
                self.assertFalse(self.w.side_panel.update_button.isEnabled())
                self.assertFalse(self.controller.snapshot()['actions']['update'])
                setattr(self.w,flag,old)
                self.w._refresh_operation_controls()
                self.assertTrue(button.isEnabled())
                self.assertTrue(self.w.read_balance_button.isEnabled())

    def test_async_notice_yields_to_modal_and_returns_with_phone_confirmation(self):
        with patch.object(self.w,'_push_trade_message'):
            self.w._after_close_notice('止盈結果','餘額已更新。',passive=True)
        notice=self.w._after_close_notices[-1]
        modal=gui.QMessageBox(self.w)
        modal.setWindowTitle('選擇');modal.setText('需要選擇')
        modal.addButton('取消',gui.QMessageBox.RejectRole)
        modal.open();self.qtapp.processEvents()
        QApplication.instance()._notice_order.refresh()
        self.assertFalse(notice.isVisible())
        modal.close();self.qtapp.processEvents()
        QApplication.instance()._notice_order.refresh()
        self.assertTrue(notice.isVisible())
        state=self.controller._dialog_snapshot()
        self.assertEqual(state['title'],'止盈結果')
        self.assertTrue(any(b['text']=='確認' for b in state['buttons']))
        notice.close()

    def test_inline_read_button_recovers_after_loading_finishes_while_parent_locked(self):
        self.w._balance_read_running=True
        self.w._set_balance_button_state('loading')
        self.w._refresh_operation_controls()
        self.w._balance_read_running=False
        self.w._set_balance_button_state('idle')
        self.w._refresh_operation_controls()
        self.assertTrue(self.w.parameter_inputs['internal_balance'].isEnabled())
        self.assertTrue(self.w.read_balance_button.isEnabled())

    def test_rest_result_starts_balance_without_ack_and_updates_same_phone_notice(self):
        self.w._close_both_rest=True
        with patch.object(gui.QTimer,'singleShot') as later,patch.object(self.w,'_push_trade_message'):
            self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
        batch=self.w._close_result_batch;box=batch['box']
        self.assertEqual(box.windowModality(),Qt.NonModal)
        self.assertTrue(any(c.args[-1]==self.w._balance_after_close_both for c in later.call_args_list))
        self.assertEqual(self.controller._dialog_snapshot()['title'],'休市前平倉結果')
        card=self.w._close_followup_card()
        card.update(balance='50001',balance_verified=True,balance_recovery_pending=False)
        with patch.object(self.w,'_push_trade_message'):
            self.w._after_close_notice('餘額已更新','已讀回確認',result=card)
        self.assertIs(batch['box'],box)
        self.assertIn('讀回確認',box._primary_text.text())
        self.assertEqual(len(self.w._after_close_notices),1)
        box.close()

    def test_manual_close_reaching_daily_limit_still_requires_acknowledgement(self):
        with patch.object(gui.QTimer,'singleShot'),patch.object(self.w,'_push_trade_message'):
            self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
            card=self.w._close_followup_card()
            card.update(balance_verified=True,balance_recovery_pending=False)
            title,body=self.w._daily_end_copy(self.w.profiles.active_name,'profit')
            self.w._after_close_notice(title,body,result=card)
        box=self.w._close_result_batch['box']
        self.assertIn('今日不再進場',box._primary_text.text())
        self.assertTrue(any(b['text']=='確認' for b in self.controller._dialog_snapshot()['buttons']))
        box.close()

    def test_reused_manual_receipt_cannot_claim_previous_balance_as_new_success(self):
        with patch.object(gui.QTimer,'singleShot'),patch.object(self.w,'_push_trade_message'):
            self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
            card=self.w._close_followup_card()
            card.update(balance='50001',balance_verified=True,balance_recovery_pending=False)
            self.w._show_close_both_result('場內 cTrader：已平倉，並確認無剩餘持倉。')
        self.assertIs(self.w._close_followup_card(),card)
        self.assertFalse(card['balance_verified'])
        self.assertTrue(card['balance_recovery_pending'])


class DayAndSummaryTests(unittest.TestCase):
    def test_day_uses_first_confirmed_close_not_late_balance_update(self):
        tz=timezone(timedelta(hours=8))
        now=datetime(2026,12,2,12,tzinfo=tz)
        rows=[dict(id='old',recorded_at=now.timestamp(),internal_closed_confirmed_at=(now-timedelta(days=1)).timestamp()),
              dict(id='overnight',recorded_at=(now-timedelta(days=1)).timestamp(),internal_closed_confirmed_at=now.timestamp()),
              dict(id='pending-today',recorded_at=now.timestamp())]
        app=SimpleNamespace(store=SimpleNamespace(data={}),_trading_day_now=lambda:'2026-12-02')
        self.assertEqual([r['id'] for r in current_day_rows(SimpleNamespace(rows=lambda:rows),app)],['overnight','pending-today'])

    def test_summary_never_calls_executed_unknown_unexecuted(self):
        text='甲｜場內 cTrader：已平倉，並確認無剩餘持倉。\n甲｜場外 MT5：已按平倉，但讀不到持倉清單。\n乙｜場內 MT5：沒有完成——No visible window matched: X'
        result=compact_close_results(text)
        self.assertEqual(result.count('甲｜'),1)
        self.assertIn('場外已執行，結果待確認',result)
        self.assertIn('場內未執行（找不到綁定視窗）',result)

    def test_bad_legacy_confirmation_does_not_break_other_history_rows(self):
        at=datetime(2026,12,2,12,tzinfo=timezone(timedelta(hours=8))).timestamp()
        rows=[dict(id='legacy',recorded_at=at,internal_closed_confirmed_at='unknown'),
              dict(id='bad-date',recorded_at=1e100)]
        app=SimpleNamespace(store=SimpleNamespace(data={}),_trading_day_now=lambda:'2026-12-02')
        self.assertEqual([r['id'] for r in current_day_rows(SimpleNamespace(rows=lambda:rows),app)],['legacy'])
