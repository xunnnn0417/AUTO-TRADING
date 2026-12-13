"""Approved notice/position presentation; all data and actions are offline."""
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest
from PySide6.QtCore import Qt
from trading_helper import gui
from trading_helper.remote_ui import RemoteController
import test_compact_followup_controls as fixtures


class PresentationTests(unittest.TestCase):
    def test_single_internal_counts_use_existing_profit_and_loss_hints(self):
        from trading_helper.trade_notice import count_lines
        state=NS(win_hint='接近 1 單',loss_hint='接近 6 單')
        self.assertEqual(count_lines(state,'internal'), ('場內止盈 · 接近 1 單結束','場內止損 · 接近 6 單結束'))
        self.assertEqual(count_lines(state,'external'), ('場外止盈 · 接近 6 單結束','場外止損 · 接近 1 單結束'))

    def test_unknown_close_reason_is_not_guessed_from_balance(self):
        from trading_helper.trade_notice import result_presentation
        p=result_presentation(dict(side='internal',outcome='closed'))
        self.assertIn('原因待確認',p['label'])
        self.assertEqual(p['kind'],'neutral')

    def test_progress_merges_entry_only_when_both_sides_confirmed(self):
        steps=dict(entry=True,sync=True,done=frozenset({'form_internal','form_external','entered_internal'}),
                   directions={'internal':'SELL','external':'BUY'})
        controller=NS(active=dict(action='fill_both'),_fill_steps=steps)
        progress=RemoteController._fill_progress(controller)
        self.assertEqual(len(progress),4)
        self.assertEqual(progress[2]['label'],'場內／外進場')
        self.assertFalse(progress[2]['done'])
        self.assertEqual(progress[0]['direction'],'SELL')
        steps['done'] |= {'entered_external'}
        self.assertTrue(RemoteController._fill_progress(controller)[2]['done'])

    def test_single_platform_progress_does_not_wait_for_an_absent_side(self):
        from trading_helper.trade_notice import fill_progress
        for role in ('internal','external'):
            rows=fill_progress(dict(entry=True,sync=True,roles=(role,),
                done={'form_'+role,'entered_'+role},directions={role:'BUY'}))
            self.assertEqual(len(rows),2)
            self.assertTrue(all(row['done'] for row in rows))
            self.assertEqual(rows[0]['direction'],'BUY')


class VisibleCardTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp=fixtures.CompactFollowUpControlsTests.setUp
    tearDown=fixtures.CompactFollowUpControlsTests.tearDown

    def close_card(self):
        with patch.object(self.w,'_after_close_update'),patch.object(gui.QTimer,'singleShot'):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name,ticket='offline',side='internal',outcome='sl'))
        return self.w.after_close_card

    def test_expired_card_is_never_reinserted_by_later_balance_recovery(self):
        card=self.close_card()
        self.w._remove_after_close_card(card,'倒數 30 秒到')
        self.assertIsNone(self.w._closed_result_card(restore=True))
        self.assertIsNone(self.w.shown_after_close_card())

    def test_another_position_cannot_be_replaced_by_old_result(self):
        card=self.close_card()
        self.w.live_pnl_payload=dict(profile='Other',state={'price':1},choices=['Other',card['profile']])
        self.assertIsNone(self.w._closed_result_card(restore=True))
        self.assertEqual(self.w.live_pnl_payload['profile'],'Other')

    def test_same_balance_confirmed_closed_uses_waiting_message(self):
        self.close_card()
        with patch.object(self.w,'_single_side_profiles',return_value=[]),patch.object(self.w,'_after_close_notice') as notice:
            self.w._after_close_same_balance(self.w.profiles.active_name,'50000')
        self.assertEqual(notice.call_args.args[0],'場內已平倉 · 餘額尚未更新')

    def test_success_notice_carries_presentation_to_phone(self):
        with patch.object(self.w,'_push_trade_message'):
            self.w._after_close_notice('已更新','場內止盈 · 接近 1 單結束',passive=True,
                                       result=dict(side='internal',outcome='sl'))
        self.assertEqual(self.w._after_close_notices[-1].property('tradeNotice')['kind'],'sl')
        self.assertIn('場內止損',self.w._after_close_notices[-1].property('tradeNotice')['label'])

    def test_pip_footer_centers_on_its_original_vertical_position(self):
        from PySide6.QtGui import QImage, QPainter
        from trading_helper.live_pnl_view import LivePnlBar
        bar=LivePnlBar()
        bar.resize(332,150)
        card=dict(profile='offline',side='internal',outcome='sl',internal_closed_confirmed_at=1796043940)
        image=QImage(332,150,QImage.Format_ARGB32)
        painter=QPainter(image)
        with patch.object(bar,'_text') as text:
            bar._paint_closed(painter,card)
            previous=text.call_args
            bar.closed_time_align=Qt.AlignCenter
            bar._paint_closed(painter,card)
            centered=text.call_args
        painter.end()
        self.assertEqual(previous.args[1],centered.args[1])
        self.assertEqual(centered.kwargs['align'],Qt.AlignCenter)
        bar.deleteLater()
