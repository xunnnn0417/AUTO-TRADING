from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


class CloseSelectionTests(unittest.TestCase):
    def test_empty_profiles_are_omitted_and_unknown_is_not_empty(self):
        from trading_helper.close_selection import collect_close_profiles
        configs=[(name,dict(ui=dict(internal_platform='cTrader',external_platform='無'))) for name in ('Held','Empty','Unknown')]
        def factory(name,config):
            rows=(NS(ticket='T',direction='SELL',account_id='1'),) if name=='Held' else () if name=='Empty' else None
            return NS(snapshot_positions=lambda *a:rows)
        result=collect_close_profiles(configs,factory)
        self.assertEqual([r['name'] for r in result['rows']],['Held'])
        self.assertEqual(result['rows'][0]['sides'][0]['directions'],['SELL'])
        self.assertEqual(result['unknown'],['Unknown'])

    def test_mixed_direction_is_preserved_and_shared_accounts_have_same_key(self):
        from trading_helper.close_selection import collect_close_profiles
        launch={'internal':{'profile_hex':'AA'}}
        config=dict(ui=dict(internal_platform='cTrader',external_platform='無'),platforms={'cTrader':{'launch':launch}})
        other=dict(config,platforms={'cTrader':{'launch':{'internal':{'profile_hex':'BB'}}}})
        def factory(*a):
            return NS(snapshot_positions=lambda *a:(NS(ticket='1',direction='BUY',account_id='same'),NS(ticket='2',direction='SELL',account_id='same')),
                _account_binding={('cTrader','internal'):NS(account_id='same',server='broker')})
        result=collect_close_profiles([('A',config),('B',config),('C',other)],factory)
        a,b,c=result['rows']
        self.assertEqual(a['sides'][0]['directions'],['BUY','SELL'])
        # same cTrader profile = same account; another cTrader profile with the
        # same number (another broker) is NOT the same account
        self.assertEqual(a['sides'][0]['account_key'],b['sides'][0]['account_key'])
        self.assertNotEqual(a['sides'][0]['account_key'],c['sides'][0]['account_key'])

    def test_partially_unknown_profile_is_not_executable(self):
        from trading_helper.close_selection import collect_close_profiles
        config=dict(ui=dict(internal_platform='cTrader',external_platform='MT5'))
        port=NS(snapshot_positions=lambda p,r:(NS(ticket='T',direction='BUY',account_id='1'),) if r=='internal' else None)
        result=collect_close_profiles([('A',config)],lambda *a:port)
        self.assertFalse(result['rows'][0]['enabled'])

    def test_minimized_ctrader_does_not_block_a_held_profile(self):
        """cTrader minimized: its list cannot be read, but the 方案 stays
        selectable (closing opens the window and re-reads before pressing)."""
        from trading_helper.close_selection import collect_close_profiles
        from trading_helper.windows import AutomationError
        config=dict(ui=dict(internal_platform='cTrader',external_platform='MT5'),
                    platforms={'cTrader':{'account_number':{'internal':'2066082'}},'MT5':{'account_number':{'external':'9'}}})
        def snapshot(platform,role):
            if role=='internal':raise AutomationError('cTrader 縮小中，略過這次讀取。')
            return (NS(ticket='T',direction='SELL',account_id='9'),)
        port=NS(snapshot_positions=snapshot,recorded_direction=lambda role:'BUY')
        row=collect_close_profiles([('A',config)],lambda *a:port)['rows'][0]
        self.assertTrue(row['enabled'])
        self.assertEqual([(s['role'],s['directions'],s.get('check_on_close',False)) for s in row['sides']],
                         [('internal',['BUY'],True),('external',['SELL'],False)])
        # no record and nothing else held: still unknown, never listed as held
        lone=dict(config,ui=dict(internal_platform='cTrader',external_platform='無'))
        result=collect_close_profiles([('B',lone)],lambda *a:NS(snapshot_positions=snapshot,recorded_direction=lambda role:None))
        self.assertEqual((result['rows'],result['unknown']),([],['B']))
        # any other read failure still blocks
        broken=NS(snapshot_positions=lambda p,r:(_ for _ in ()).throw(AutomationError('cTrader 持倉分頁未確認')) if r=='internal'
                  else (NS(ticket='T',direction='SELL',account_id='9'),))
        self.assertFalse(collect_close_profiles([('C',config)],lambda *a:broken)['rows'][0]['enabled'])

    def test_shared_selected_account_executes_once_with_receipts_for_both_profiles(self):
        import copy
        from trading_helper.close_selection import execute_selection
        from trading_helper.close_followup import binding_context
        config=dict(sheet={},ui=dict(internal_platform='cTrader',external_platform='無'),platforms={'cTrader':{'account_number':{}}})
        rows=[dict(name=name,config=copy.deepcopy(config),enabled=True,sides=[dict(role='internal',account_key=('cTrader','same','broker'))]) for name in ('A','B')]
        box=NS(_close_rows=rows,_close_checks={n:NS(isChecked=lambda:True) for n in ('A','B')},_close_day='day',_close_from_side=False,_close_phone=False)
        app=NS(can_update=lambda:True,_profile_config=lambda n:copy.deepcopy(config),_trading_day_now=lambda:'day',windows=Mock(),emergency=Mock(),_close_both_sides_plan=Mock(return_value=([('internal','場內','cTrader',{})],[])),_start=Mock())
        execute_selection(app,box)
        self.assertEqual(app._close_account_aliases,{'A｜場內':['B｜場內']})
        self.assertEqual(app._close_both_result_profiles,['A','B'])
        run=Mock();app._run_close_both=run;app._start.call_args.args[1]()
        plan=run.call_args.args[0]
        self.assertEqual(len(plan),1)
        self.assertEqual(plan[0][4].profiles.active_name,'A')
        self.assertEqual(plan[0][4].store.data['platforms']['cTrader']['account_number']['internal'],'same')
        self.assertEqual(config['platforms']['cTrader']['account_number'],{})

    def test_binding_changed_after_selection_prevents_execution(self):
        from trading_helper.close_selection import execute_selection
        from unittest.mock import patch
        original=dict(ui={'internal_platform':'cTrader'},platforms={},sheet={})
        app=NS(can_update=lambda:True,_profile_config=lambda n:dict(original,sheet={'spreadsheet_url':'changed'}),_trading_day_now=lambda:'day',_start=Mock())
        box=NS(_close_rows=[dict(name='A',config=original,enabled=True,sides=[])],_close_checks={'A':NS(isChecked=lambda:True)},_close_day='day')
        with patch('trading_helper.gui.QMessageBox.warning') as notice:
            execute_selection(app,box)
        notice.assert_called_once();app._start.assert_not_called()
