"""Memory-only inventory evidence; all broker reads are fake."""
import unittest
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch


def config(account='one'):
    return dict(sheet={},ui=dict(internal_platform='cTrader',external_platform='無'),
                platforms={'cTrader':{'account_number':{'internal':account}}})


def held(name='A'):
    return dict(name=name,config=config(),enabled=True,unread=[],sides=[dict(role='internal',
        label='場內',platform='cTrader',directions=['BUY'],account_key=('cTrader','one','broker'))])


class CloseInventoryTests(unittest.TestCase):
    def test_observed_other_account_cannot_replace_saved_binding(self):
        from trading_helper.close_selection import collect_close_profiles
        cfg=config('111111')
        port=NS(snapshot_positions=lambda *_:(NS(ticket='t',account_id='222222',direction='BUY'),))
        value=collect_close_profiles([('A',cfg)],lambda *_:port)
        self.assertEqual(value['rows'],[]);self.assertEqual(value['unknown'],['A'])

    def test_warm_result_is_returned_without_a_broker_read(self):
        from trading_helper.close_inventory import InventoryCache
        cache=InventoryCache()
        cache.remember('A',config(),'day',dict(rows=[held()],unknown=[]),now=10)
        value=cache.snapshot([('A',config())],'day',now=11)
        self.assertTrue(value['ready']);self.assertEqual(value['rows'][0]['name'],'A')

    def test_expired_changed_binding_day_and_unseen_profile_are_not_reused(self):
        from trading_helper.close_inventory import InventoryCache
        cache=InventoryCache();cache.remember('A',config(),'day',dict(rows=[held()],unknown=[]),now=10)
        for configs,day,now in [([('A',config())],'day',100),([('A',config('two'))],'day',11),
                                ([('A',config())],'next-day',11),([('B',config())],'day',11)]:
            value=cache.snapshot(configs,day,now=now)
            self.assertFalse(value['ready']);self.assertEqual(value['rows'],[])

    def test_empty_or_unknown_fresh_read_replaces_previous_held_state(self):
        from trading_helper.close_inventory import InventoryCache
        cache=InventoryCache();cache.remember('A',config(),'day',dict(rows=[held()],unknown=[]),now=10)
        cache.remember('A',config(),'day',dict(rows=[],unknown=['A']),now=11)
        value=cache.snapshot([('A',config())],'day',now=12)
        self.assertEqual(value['rows'],[]);self.assertEqual(value['unknown'],['A'])
        cache.remember('A',config(),'day',dict(rows=[],unknown=[]),now=13)
        value=cache.snapshot([('A',config())],'day',now=14)
        self.assertTrue(value['ready']);self.assertEqual(value['unknown'],[])

    def test_invalidation_cancels_old_read_and_drops_its_result(self):
        from trading_helper.close_inventory import CloseInventory
        app=NS(_profile_config=lambda _:config(),_trading_day_now=lambda:'day')
        reader=CloseInventory(app);old=reader.generation
        reader.invalidate()
        reader.accept(dict(generation=old,name='A',config=config(),day='day',result=dict(rows=[held()],unknown=[])))
        self.assertEqual(reader.cache.snapshot([('A',config())],'day')['rows'],[])

    def test_busy_tick_never_starts_a_read(self):
        from trading_helper.close_inventory import CloseInventory
        app=NS(can_update=lambda:False)
        reader=CloseInventory(app)
        with patch('threading.Thread') as thread:reader.tick()
        thread.assert_not_called()

    def test_account_changed_during_read_rejects_old_evidence(self):
        from trading_helper.close_inventory import CloseInventory
        app=NS(_profile_config=lambda _:config('two'),_trading_day_now=lambda:'day')
        reader=CloseInventory(app)
        reader.accept(dict(generation=reader.generation,name='A',config=config(),day='day',result=dict(rows=[held()],unknown=[])))
        self.assertEqual(reader.cache.records,{})

    def test_cancelled_completion_does_not_delay_next_read(self):
        from trading_helper.close_inventory import CloseInventory
        reader=CloseInventory(NS());reader.running=True;reader.worker_generation=reader.generation
        old=reader.generation;reader.invalidate();reader.accept(dict(generation=old,done=True))
        self.assertFalse(reader.running);self.assertLess(reader.last_read,0)

    def test_background_worker_is_view_only_and_stops_before_next_role(self):
        from PySide6.QtWidgets import QApplication
        from trading_helper.close_inventory import CloseInventory
        appqt=QApplication.instance() or QApplication([])
        cfg=config();cfg['ui']['external_platform']='MT5'
        signals=NS(close_selection_read=NS(emit=Mock()))
        app=NS(can_update=lambda:True,profiles=NS(names=lambda:['A'],active_name='A'),
            _profile_config=lambda _:cfg,_trading_day_now=lambda:'day',windows=Mock(),emergency=Mock(),signals=signals)
        reader=CloseInventory(app);calls=[]
        port=NS()
        def snapshot(platform,role):
            self.assertTrue(port.view_only);calls.append(role);reader.invalidate()
            return (NS(ticket='t',account_id='one',direction='BUY'),)
        port.snapshot_positions=snapshot
        with patch('threading.Thread') as thread,patch('trading_helper.demo_broker_port.DemoUiBrokerPort',return_value=port):
            reader.tick(force=True);thread.call_args.kwargs['target']()
        self.assertEqual(calls,['internal'])
        self.assertEqual(signals.close_selection_read.emit.call_count,1)
        self.assertTrue(signals.close_selection_read.emit.call_args.args[0]['done'])

    def test_switching_active_profile_does_not_discard_unchanged_bindings(self):
        from PySide6.QtWidgets import QApplication
        from trading_helper.close_inventory import CloseInventory
        appqt=QApplication.instance() or QApplication([])
        app=NS(can_update=lambda:True,profiles=NS(names=lambda:['A','B'],active_name='A'),
            _profile_config=lambda _:config(),_trading_day_now=lambda:'day',windows=Mock(),emergency=Mock(),
            signals=NS(close_selection_read=NS(emit=Mock())))
        reader=CloseInventory(app)
        with patch('threading.Thread'):
            reader.tick(force=True)
            reader.accept(dict(generation=reader.generation,done=True))
            reader.cache.remember('A',config(),'day',dict(rows=[held()],unknown=[]))
            generation=reader.generation;app.profiles.active_name='B';reader.tick(force=True)
        self.assertEqual(reader.generation,generation)
        self.assertIn('A',reader.cache.records)


class WarmSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qtapp=QApplication.instance() or QApplication([])

    def test_opening_warm_selection_uses_cache_instead_of_starting_read(self):
        import test_compact_followup_controls as fixtures
        from trading_helper.close_inventory import CloseInventory
        from trading_helper.close_selection import begin_selection
        fixtures.CompactFollowUpControlsTests.setUp(self)
        try:
            w=self.w;name=w.profiles.active_name;cfg=w._profile_config(name)
            reader=w._close_inventory=CloseInventory(w)
            reader.tick=Mock()
            row=held(name);row['config']=cfg
            reader.cache.remember(name,cfg,w._trading_day_now(),dict(rows=[row],unknown=[]))
            with patch.object(w,'_start') as start:
                begin_selection(w)
            box=w._close_selection_dialog
            self.assertTrue(box._close_checks[name].isChecked())
            self.assertTrue(box.execute_button.isEnabled())
            start.assert_not_called();box.reject()
        finally:
            fixtures.CompactFollowUpControlsTests.tearDown(self);self.doCleanups()

    def test_warm_dialog_opens_while_next_background_read_is_blocked(self):
        import test_compact_followup_controls as fixtures
        from PySide6.QtTest import QTest
        from trading_helper.close_inventory import CloseInventory
        from trading_helper.close_selection import begin_selection
        fixtures.CompactFollowUpControlsTests.setUp(self)
        blocked=threading.Event();release=threading.Event();started=threading.Event()
        reader=self.w._close_inventory=CloseInventory(self.w)
        def factory(*_args,**_kwargs):
            port=NS()
            def snapshot(_platform,role):
                self.assertTrue(port.view_only)
                if blocked.is_set():
                    started.set();release.wait(3)
                return (NS(ticket=role,account_id='one',direction='BUY'),)
            port.snapshot_positions=snapshot
            return port
        def settle():
            for _ in range(300):
                if not reader.running:return
                QTest.qWait(10)
            self.fail('fake background read did not finish')
        try:
            with patch('trading_helper.demo_broker_port.DemoUiBrokerPort',side_effect=factory):
                reader.tick(force=True);settle()
                blocked.set();begin_selection(self.w)
                self.assertTrue(started.wait(1))
                box=self.w._close_selection_dialog
                self.assertTrue(reader.running)
                self.assertTrue(box.execute_button.isEnabled())
                self.assertTrue(box._close_checks[self.w.profiles.active_name].isChecked())
                release.set();settle();box.reject()
        finally:
            release.set();reader.stop()
            fixtures.CompactFollowUpControlsTests.tearDown(self);self.doCleanups()
