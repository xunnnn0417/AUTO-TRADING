"""Offline checks for passive receipts and a confirmed close without a quote hit."""
import base64
import re
import unittest
from unittest.mock import patch

from PySide6.QtGui import QImage
from trading_helper import gui
from trading_helper.remote_mobile import ASSETS
import test_mobile_remote as fixtures
import test_single_live as single_fixtures
import test_compact_followup_controls as gui_fixtures


class PassiveReceiptTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = fixtures.MobileDesktopAdapterTests.setUp
    tearDown = fixtures.MobileDesktopAdapterTests.tearDown

    def _hide_toast(self):
        toast = getattr(self.w, '_entry_success_toast', None)
        if toast is not None:
            toast.hide()

    def test_confirmed_success_is_a_toast_on_the_computer_and_the_phone(self):
        self.w._show_auto_entry_result(dict(success=True,title='進場完成',message='場內已確認進場，止盈止損已核對。'))
        self.assertIsNone(self.controller._dialog_snapshot())
        self.assertIsNone(self.controller._current_dialog())
        self.assertIn('進場完成',self.w.balance_same_note['text'])
        self.assertEqual(self.w.balance_same_note['duration'],3000)   # 只瞄一眼：3 秒
        # No box left on the computer that the phone never saw (2026-12-08).
        self.assertIsNone(self.w._auto_entry_receipt)
        self._hide_toast()

    def test_one_side_entry_with_none_is_the_same_quick_notice(self):
        self.w._show_auto_entry_result({
            "title": "場內開倉已確認", "success": True, "single_confirmed_role": None, "fit": True,
            "message": "場內（cTrader）：已確認進場\n場內成交價：4100.00\n場內止盈止損：已核對"})
        self.assertIsNone(self.w._auto_entry_receipt)
        self.assertIsNone(self.controller._current_dialog())
        self.assertIn('場內開倉已確認', self.w.balance_same_note['text'])
        self.assertEqual(self.w.balance_same_note['duration'], 3000)
        self._hide_toast()

    def test_a_test_scenario_result_is_a_box_on_both(self):
        self.w._show_auto_entry_result(dict(success=True, title='場外快平並補進測試完成',
                                            message='已核對', test_followup=False))
        snapshot = self.controller._dialog_snapshot()
        self.assertEqual(snapshot['title'], '場外快平並補進測試完成')
        self.assertFalse(snapshot['desktop_required'])
        self.assertIn('關閉', [button['text'] for button in snapshot['buttons']])
        self.w._auto_entry_receipt.close()

    def test_computer_quick_notices_reach_the_phone(self):
        self.w._show_platform_launch_note('平台正在開啟中')
        self.assertEqual(self.w.balance_same_note['text'], '平台正在開啟中')
        self.assertEqual(self.w.balance_same_note['duration'], 4000)
        with patch.object(self.w, '_day_start_record', return_value=None):
            self.w.fill_pnl_from_day_start('main')
        self.assertIn('今天還沒有初始餘額', self.w.balance_same_note['text'])

    def test_uncertain_result_keeps_its_confirmation(self):
        self.w._show_auto_entry_result(dict(success=False,title='結果待確認',message='請核對目前持倉。'))
        self.assertEqual(self.controller._dialog_snapshot()['title'],'結果待確認')
        self.w._auto_entry_receipt.close()

    def test_success_with_a_followup_action_is_not_silenced(self):
        self.w._show_auto_entry_result(dict(success=True,title='核對結果',message='待處理',reentry_request={'x':1}))
        self.assertIsNotNone(self.controller._dialog_snapshot())
        self.w._auto_entry_receipt.close()

    def test_even_an_incomplete_followup_request_keeps_its_visible_action(self):
        self.w._show_auto_entry_result(dict(success=True,title='核對結果',message='待處理',reentry_request={}))
        self.assertIsNotNone(self.controller._dialog_snapshot())
        self.w._auto_entry_receipt.close()

    def test_tp_sl_summary_and_warning_both_retain_phone_confirmation(self):
        with patch.object(self.w,'_push_trade_message'):
            self.w._after_close_notice('餘額已更新','讀回確認完成。',passive=True)
            self.assertEqual(self.controller._dialog_snapshot()['title'],'餘額已更新')
            self.w._after_close_notice('場內平倉尚待確認','請核對平台。')
            self.assertEqual(self.controller._dialog_snapshot()['title'],'場內平倉尚待確認')

    def test_stop_only_appears_for_executing_platform_work(self):
        for action in ('profile','stage','direction','update','read_balance','day_start_pnl',
                       'warning','view_sl_tp','refresh_news','balance_help','option','rule','rest_settings','live_profile'):
            with self.subTest(action=action):
                self.controller.active=dict(action=action)
                self.assertFalse(self.controller._can_stop_operation(True))
        for action in ('fill_both','fill_internal','fill_external','sync','close_both'):
            with self.subTest(action=action):
                self.controller.active=dict(action=action)
                self.assertFalse(self.controller._can_stop_operation(False))
                self.assertTrue(self.controller._can_stop_operation(True))
                self.controller.active['stop_requested']=True
                self.assertFalse(self.controller._can_stop_operation(True))
        self.controller.active=dict(action='dialog',dialog_started_tasks=True)
        self.assertTrue(self.controller._can_stop_operation(True))
        self.controller.active=None


class UnclassifiedCloseTests(single_fixtures.GuiSingleLiveTests):
    def test_helper_close_does_not_repeat_balance_update_but_keeps_card(self):
        import time
        name=self.w.profiles.active_name
        self.w._close_both_at=time.monotonic()
        self.w._close_both_result_profiles=[name]
        self.w._close_both_closed_tickets={(name,'T1')}
        with patch.object(self.w,'_after_close_update') as update:
            self.w._single_live_checked(dict(profile=name,ticket='T1',positions=[]))
        update.assert_not_called()
        self.assertEqual(self.w.after_close_card['ticket'],'T1')

    def test_another_profile_or_new_ticket_still_gets_its_balance_update(self):
        import time
        name=self.w.profiles.active_name
        for profiles,tickets in [(['Other'],{('Other','T1')}),([name],{(name,'OLDER')})]:
            with self.subTest(profiles=profiles,tickets=tickets):
                self.w._close_both_at=time.monotonic()
                self.w._close_both_result_profiles=profiles
                self.w._close_both_closed_tickets=tickets
                with patch.object(self.w,'_after_close_update') as update:
                    self.w._live_pnl_closed(dict(profile=name,ticket='T1',side='internal',outcome='closed'))
                update.assert_called_once()

    def test_confirmed_close_without_quote_hit_enters_shared_close_flow(self):
        name=self.w.profiles.active_name
        with patch.object(self.w,'_live_pnl_closed') as closed:
            self.w._single_live_checked(dict(profile=name,ticket='T1',positions=[]))
        self.assertEqual(closed.call_args.args[0]['side'],'internal')
        self.assertEqual(closed.call_args.args[0]['outcome'],'closed')
        self.assertNotIn(name,self.w.single_live.targets)

    def test_unknown_close_has_a_neutral_card_and_updates_balance(self):
        with patch.object(self.w,'_after_close_update') as update:
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name,ticket='T1',side='internal',outcome='closed'))
        self.assertEqual(self.w.after_close_card['outcome'],'closed')
        self.assertGreater(self.w.after_close_card['internal_closed_confirmed_at'],0)
        update.assert_called_once()

    def test_unknown_positions_are_not_treated_as_a_close(self):
        name=self.w.profiles.active_name
        with patch.object(self.w,'_live_pnl_closed') as closed:
            self.w._single_live_checked(dict(profile=name,ticket='T1',positions=None))
        closed.assert_not_called()
        self.assertIn(name,self.w.single_live.targets)

    def test_another_ticket_does_not_keep_the_closed_position_alive(self):
        from types import SimpleNamespace
        name=self.w.profiles.active_name
        with patch.object(self.w,'_live_pnl_closed') as closed:
            self.w._single_live_checked(dict(profile=name,ticket='T1',positions=[SimpleNamespace(ticket='NEW')]))
        self.assertEqual(closed.call_args.args[0]['ticket'],'T1')


class PlatformReadyNoticeTests(unittest.TestCase):
    setUpClass=classmethod(gui_fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp=gui_fixtures.CompactFollowUpControlsTests.setUp
    tearDown=gui_fixtures.CompactFollowUpControlsTests.tearDown

    def batch(self):
        import time
        batch=dict(lines=['範例：50,000.00'],unread=[],errors=[],pending=set(),
                   profile=self.w.profiles.active_name,sheet=self.w.store.data['sheet'].get('spreadsheet_url',''),
                   recorded=[],started=time.monotonic())
        self.w._platform_preparation=batch
        return batch

    def test_background_write_must_finish_before_ready_notice(self):
        batch=self.batch();batch['pending'].add('Other')
        with patch.object(gui.QTimer,'singleShot') as later,patch.object(self.w,'_show_platform_launch_note') as show:
            self.w._finish_platform_preparation(batch)
        show.assert_not_called();later.assert_called_once()
        self.w._platform_pnl_readback_done((batch,'Other',False))
        with patch.object(self.w,'_show_platform_launch_note') as show:
            self.w._finish_platform_preparation(batch)
        self.assertIn('尚待確認',show.call_args.args[0])
        self.assertNotIn('可以開始使用',show.call_args.args[0])

    def test_unwritten_daily_pnl_is_described_as_a_draft(self):
        batch=self.batch();self.w._day_start_button_state='ready'
        with patch.object(self.w,'_show_platform_launch_note') as show:
            self.w._finish_platform_preparation(batch)
        self.assertIn('打勾寫回',show.call_args.args[0])
        self.assertNotIn('可以開始使用',show.call_args.args[0])

    def test_updated_balance_has_a_confirmed_detail_and_no_pending_claim(self):
        from decimal import Decimal
        batch=self.batch()
        batch['results']=[dict(profile=self.w.profiles.active_name,kind='active',value='50125',last='50000')]
        self.w._sheet_balance_sync().mark_fresh()       # the check of this opening ended well
        with patch.object(self.w,'_sheet_internal_balance',return_value=Decimal('50125')), \
             patch.object(self.w,'_balance_warning_active',return_value=False), \
             patch.object(self.w,'_show_platform_launch_note') as show:
            self.w._finish_platform_preparation(batch)
        self.assertIn('已更新並讀回確認',show.call_args.args[0])
        self.assertNotIn('更新結果待確認',show.call_args.args[0])

    def test_old_cached_balance_cannot_produce_a_ready_notice(self):
        from decimal import Decimal
        batch=self.batch()
        batch['results']=[dict(profile=self.w.profiles.active_name,kind='active',value='50125',last='50000')]
        with patch.object(self.w,'_sheet_internal_balance',return_value=Decimal('50000')), \
             patch.object(self.w,'_show_platform_launch_note') as show:
            self.w._finish_platform_preparation(batch)
        self.assertIn('尚待確認',show.call_args.args[0])
        self.assertNotIn('可以開始使用',show.call_args.args[0])


class ArtworkVariantsTests(unittest.TestCase):
    def test_expanded_artwork_is_large_and_fully_opaque(self):
        script=ASSETS['/app.js'][1]
        found=re.findall(r'src:"data:image/png;base64,([A-Za-z0-9+/=]+)",sizes:"(\d+)x\d+"',script)
        self.assertGreaterEqual(len(found),3)
        sizes=[]
        for encoded,size in found:
            image=QImage.fromData(base64.b64decode(encoded),'PNG')
            self.assertFalse(image.isNull())
            self.assertEqual(image.width(),int(size))
            self.assertEqual(image.pixelColor(0,0).alpha(),255)
            sizes.append(int(size))
        self.assertIn(1024,sizes)
