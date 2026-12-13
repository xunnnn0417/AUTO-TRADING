"""Empty accounts skip actions; result groups retain unknown states. Offline."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from trading_helper import close_both, gui
from trading_helper.windows import AutomationError
import test_compact_followup_controls as fixtures


class EmptyClosePrecheckTests(unittest.TestCase):
    def test_ctrader_empty_is_read_before_focus_and_never_clicked(self):
        controller, click = Mock(), Mock()
        with patch.object(close_both, 'ctrader_close_all_state', return_value=(None,'Nothing to close')):
            text = close_both.close_ctrader(controller,'main',{},list,lambda h:1,
                                            SimpleNamespace(guard=lambda:None),click)
        controller.focus.assert_not_called()
        click.assert_not_called()
        self.assertIn('無持倉，已略過', text)

    def test_mt5_empty_is_read_before_focus_menu_or_click(self):
        controller, click, keys = Mock(), Mock(), Mock()
        with patch.object(close_both,'open_mt5_context') as menu:
            text = close_both.close_mt5(controller,'main',{},lambda h:1,
                SimpleNamespace(guard=lambda:None),click,keys,read_positions=lambda:())
        controller.focus.assert_not_called()
        menu.assert_not_called()
        click.assert_not_called()
        keys.assert_not_called()
        self.assertIn('無持倉，已略過',text)

    def test_mt5_unknown_is_not_reported_as_empty_or_clicked(self):
        controller, click = Mock(), Mock()
        with self.assertRaises(AutomationError):
            close_both.close_mt5(controller,'main',{},lambda h:1,
                SimpleNamespace(guard=lambda:None),click,Mock(),read_positions=lambda:None)
        controller.focus.assert_not_called()
        click.assert_not_called()

    def test_mt5_unknown_after_click_is_not_reported_as_confirmed_closed(self):
        import itertools
        reads = iter([('position',)] + [None]*100)
        click = Mock()
        with patch.object(close_both,'open_mt5_context'), \
             patch.object(close_both,'hover_mt5_bulk_actions'), \
             patch.object(close_both,'find_mt5_menu_item',return_value=(1,1,3,3)), \
             patch.object(close_both,'last_mt5_match_enabled',return_value=True), \
             patch.object(close_both.time,'sleep'), \
             patch.object(close_both.time,'monotonic',side_effect=itertools.count(0,.5)):
            result = close_both.close_mt5(Mock(),'main',{'position_order_row':{'x':1}},lambda h:1,
                SimpleNamespace(guard=lambda:None),click,Mock(),read_positions=lambda:next(reads))
        click.assert_called_once()
        self.assertIn('讀不到持倉清單',result)
        self.assertNotIn('已平倉',result)

    def test_ctrader_position_gone_after_focus_is_skipped_without_a_click(self):
        controller, click = Mock(), Mock()
        with patch.object(close_both,'ctrader_close_all_state',
                          side_effect=[((1,1,2,2),'Close 1'),(None,'Nothing to close')]):
            result = close_both.close_ctrader(controller,'main',{},list,lambda h:1,
                SimpleNamespace(guard=lambda:None),click)
        click.assert_not_called()
        self.assertIn('已略過',result)

    def test_grouping_uses_one_section_per_profile_and_keeps_partial_failure(self):
        text = ('Exam｜場內 cTrader：無持倉，已略過。\n'
                'Funded｜場內 cTrader：已平倉，畫面顯示沒有持倉。\n'
                'Exam｜場外 MT5：沒有完成——No visible window matched: secret-pattern\n'
                'Funded｜場外 MT5：無持倉，已略過。')
        result = close_both.format_close_results(text)
        self.assertEqual(result.count('\nExam\n'),1)
        self.assertEqual(result.count('\nFunded\n'),1)
        self.assertIn('1 個完成',result)
        self.assertIn('1 個需確認',result)
        self.assertLess(result.index('場外 MT5：'),result.index('\nFunded\n'))
        self.assertIn('未找到綁定視窗',result)
        self.assertNotIn('secret-pattern',result)

    def test_all_empty_is_not_a_successful_close(self):
        text = 'One｜場內 cTrader：無持倉，已略過。\nOne｜場外 MT5：無持倉，已略過。'
        result = close_both.format_close_results(text)
        self.assertIn('1 個無持倉',result)
        self.assertNotIn('已平倉',result)

    def test_multiline_error_stays_under_its_own_profile(self):
        result = close_both.format_close_results('Other｜場外 MT5：沒有完成——讀取失敗\n請重新確認視窗。','Active')
        self.assertIn('1 個方案',result)
        self.assertNotIn('\nActive\n',result)
        self.assertIn('讀取失敗 請重新確認視窗。',result)


class CloseResultIntegrationTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        fixtures.CompactFollowUpControlsTests.setUpClass.__func__(cls)

    def test_rest_result_title_and_empty_accounts_do_not_reload_balance(self):
        self.w._close_both_rest = True
        with patch.object(gui.QMessageBox,'information') as info, \
             patch.object(self.w,'_balance_after_close_both') as balance, \
             patch.object(gui.QTimer,'singleShot') as later:
            self.w._show_close_both_result('One｜場內 cTrader：無持倉，已略過。')
        info.assert_not_called()
        box=self.w._close_result_batch['box']
        self.assertEqual(box.windowTitle(),'休市前平倉結果')
        self.assertIn('未執行平倉',box._primary_text.text())
        balance.assert_not_called()
        self.assertFalse(any(c.args[-1]==self.w._balance_after_close_both for c in later.call_args_list))
        box.close()

    def test_background_mt5_uses_its_own_config_for_precheck_and_readback(self):
        other_config = {'platforms':{'MT5':{'account_number':{'external':'offline'}}}}
        context = SimpleNamespace(store=SimpleNamespace(data=other_config))
        observed=[]
        class Port:
            def __init__(self, automation, log):
                observed.append(automation.config)
            def snapshot_positions(self, platform, role, **kwargs):
                observed.append((platform,role,kwargs))
                return ()
        def close(*args,**kwargs):
            self.assertEqual(kwargs['read_positions'](),())
            return 'MT5：無持倉，已略過。'
        plan=[('external','Other｜場外','MT5',{},context)]
        with patch.object(gui,'_bound_broker_main',return_value='bound') as bound, \
             patch.object(gui,'DemoUiBrokerPort',Port), \
             patch('trading_helper.close_both.close_mt5',close), \
             patch.object(self.w,'signals',SimpleNamespace(close_both_result=Mock(),log=Mock())), \
             patch('trading_helper.mouse_guard.PhysicalMouseGuard'):
            self.w._run_close_both_sides(plan,[])
        self.assertIs(observed[0],other_config)
        self.assertTrue(bound.call_args.kwargs['display_only'])
        self.assertEqual(observed[1][2]['_window'],'bound')
