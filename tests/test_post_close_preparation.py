from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import Mock
import unittest
from test_auto_entry_state_machine import instruction


class PostClosePreparationTests(unittest.TestCase):
    def setup_case(self,side='internal'):
        from trading_helper.post_close_sl import repeat_context
        self.item=replace(instruction(),original_sl_points=D('-7.50'),expected_sl_points=D('-8.00'))
        self.config=dict(sheet=dict(spreadsheet_url='offline'),ui=dict(
            internal_platform='cTrader',external_platform='無',
            last_auto_entry_sl_context=repeat_context('A','offline',self.item),last_auto_entry_sl_points='-8'))
        self.data=self.item
        self.reader=NS(read=lambda _cfg:self.data,write_field_values=self.write,
            read_field_values=lambda _cfg,keys,**kw:{k:str(getattr(self.data,k)) for k in keys})
        self.writes=[]
        return dict(profile='A',side=side,ticket='old',internal_closed_confirmed_at=123)

    def write(self,cfg,values,**kw):
        self.writes.append(values)
        self.data=replace(self.data,expected_sl_points=D(values['expected_sl_points']))
        return {k:k for k in values}

    def test_single_internal_is_prepared_and_second_attempt_does_not_write_again(self):
        from trading_helper.post_close_sl import prepare_next_sl
        card=self.setup_case()
        result=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:True)
        self.assertEqual(result['kind'],'updated')
        self.assertEqual(set(self.writes[0]),{'expected_sl_points'})
        self.assertGreater(abs(D(result['value'])-D('-8')),D('.15'))
        second=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:True)
        self.assertEqual(second['kind'],'unchanged')
        self.assertEqual(len(self.writes),1)

    def test_tighter_than_original_is_asked_about_not_failed(self):
        """「!」 (預期 SL 比原始 SL 小): the automatic rule has no value to
        offer (NAS100 -54.87 / -28.72, and gold alike), so 填入 asks. No
        platform is opened for it and nothing is written."""
        from trading_helper.post_close_sl import prepare_next_sl
        for original,previous,scale in (('-54.87','-28.72','8.19'),('-7.34','-5',None)):
            card=self.setup_case()
            self.data=replace(self.item,original_sl_points=D(original),expected_sl_points=D(previous),
                              point_multiplier=D(scale) if scale else None)
            self.config['ui']['last_auto_entry_sl_points']=previous
            read=Mock(return_value=())
            result=prepare_next_sl(self.reader,self.config,card,positions=read,valid=lambda:True)
            self.assertEqual(result,{'kind':'ask'})
            read.assert_not_called()
            # 場內 still to confirm: it is read first, as before.
            card.pop('internal_closed_confirmed_at')
            result=prepare_next_sl(self.reader,self.config,card,positions=read,valid=lambda:True)
            self.assertEqual(result['kind'],'ask');self.assertGreater(result['internal_confirmed_at'],0)
            held=lambda *a:(NS(ticket='x'),)
            self.assertEqual(prepare_next_sl(self.reader,self.config,card,positions=held,valid=lambda:True)['kind'],
                             'waiting')
            self.assertEqual(self.writes,[])
        # A little tighter only: the automatic rule still has values (as before).
        card=self.setup_case()
        self.data=replace(self.item,original_sl_points=D('-7.50'),expected_sl_points=D('-7.00'))
        self.config['ui']['last_auto_entry_sl_points']='-7'
        self.assertEqual(prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:True)['kind'],
                         'updated')

    def test_open_or_unreadable_positions_never_change_next_sl(self):
        from trading_helper.post_close_sl import prepare_next_sl
        for rows in (None,(NS(ticket='old'),)):
            card=self.setup_case()
            result=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:rows,valid=lambda:True)
            self.assertEqual(result['kind'],'waiting')
            self.assertEqual(self.writes,[])

    def test_stale_job_or_custom_sl_does_not_overwrite_sheet(self):
        from trading_helper.post_close_sl import prepare_next_sl
        card=self.setup_case()
        r=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:False)
        self.assertEqual(r['kind'],'cancelled')
        self.assertEqual(self.writes,[])
        self.data=replace(self.item,expected_sl_points=D('-12'))  # manual value remains legal
        r=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:True)
        self.assertEqual(r['kind'],'unchanged')
        self.assertEqual(self.writes,[])

    def test_unconfirmed_internal_for_dual_trade_cannot_prepare(self):
        from trading_helper.post_close_sl import prepare_next_sl
        for rows in (None,(NS(ticket='other'),)):
            card=self.setup_case('external');card.pop('internal_closed_confirmed_at')
            self.config['ui']['external_platform']='MT5'
            held=lambda p,role,rows=rows:rows if role=='internal' else ()
            result=prepare_next_sl(self.reader,self.config,card,positions=held,valid=lambda:True)
            self.assertEqual(result['kind'],'waiting')
            self.assertNotIn('internal_confirmed_at',result)
            self.assertEqual(self.writes,[])

    def test_empty_internal_read_confirms_closure_and_prepares(self):
        """Its own check was skipped (cTrader minimized): the job reads 場內 and
        an empty account confirms it, so 自動調 SL is not left waiting."""
        from trading_helper.post_close_sl import prepare_next_sl
        card=self.setup_case('external');card.pop('internal_closed_confirmed_at')
        self.config['ui']['external_platform']='MT5'
        read=[]
        result=prepare_next_sl(self.reader,self.config,card,
                               positions=lambda p,role:read.append(role) or (),valid=lambda:True)
        self.assertEqual(result['kind'],'updated')
        self.assertGreater(result['internal_confirmed_at'],0)
        self.assertEqual(read,['internal','external'])

    def test_failed_authoritative_readback_does_not_report_prepared(self):
        from trading_helper.post_close_sl import prepare_next_sl
        card=self.setup_case()
        self.reader.read_field_values=lambda *a,**kw:{'expected_sl_points':'wrong'}
        with self.assertRaisesRegex(ValueError,'讀回'):
            prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(),valid=lambda:True)

    def test_manual_close_requires_the_whole_bound_account_empty(self):
        from trading_helper.post_close_sl import prepare_next_sl
        card=self.setup_case();card['manual_operation']=True
        r=prepare_next_sl(self.reader,self.config,card,positions=lambda *a:(NS(ticket='another'),),valid=lambda:True)
        self.assertEqual(r['kind'],'waiting');self.assertEqual(self.writes,[])
