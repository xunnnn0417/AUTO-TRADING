import secrets
import unittest
from unittest.mock import patch
from trading_helper import gui
from trading_helper.close_selection import apply_selection
import test_mobile_remote as fixtures

class MobileCloseSelectionTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp=fixtures.MobileDesktopAdapterTests.setUp
    tearDown=fixtures.MobileDesktopAdapterTests.tearDown
    command=fixtures.MobileDesktopAdapterTests.command

    def prepare(self,active_held=True):
        w=self.w
        with patch.object(w,'_start'):
            w.close_both_sides()
        box=w._close_selection_dialog
        rows=[]
        for i,name in enumerate([w.profiles.active_name,'另一方案'] if active_held else ['另一方案']):
            rows.append(dict(name=name,config=w._profile_config(w.profiles.active_name),enabled=True,unread=[],sides=[dict(role='internal',label='場內',platform='cTrader',directions=['SELL'],account_key=('cTrader',str(i),'secret-server'))]))
        apply_selection(w,dict(box=box,day=w._trading_day_now(),rows=rows,unknown=[]))
        self.qtapp.processEvents();return box,self.controller._dialog_snapshot()

    def test_several_held_profiles_start_unticked_and_metadata_never_exposes_binding(self):
        box,d=self.prepare()
        self.assertEqual([c['checked'] for c in d['checks']],[False,False])   # 2+ held: none ticked
        self.assertEqual(len(d['buttons']),2)
        self.assertNotIn('secret-server',str(d));self.assertNotIn('account_key',str(d))
        self.assertEqual(d['close_selection']['rows'][0]['sides'][0]['directions'],['SELL'])

    def test_phone_can_choose_when_default_has_no_held_profile(self):
        box,d=self.prepare(False)
        execute=next(b for b in d['buttons'] if b['danger'])
        self.assertEqual([c['checked'] for c in d['checks']],[True])   # the only held 方案 is ticked
        self.assertTrue(execute['enabled'])
        chosen={c['id']:True for c in d['checks']}
        with patch('trading_helper.close_selection.execute_selection') as run:
            self.command('dialog',dict(dialog=d['id'],button=execute['id'],checks=chosen))
            self.qtapp.processEvents()
        run.assert_called_once_with(self.w,box)
        self.assertFalse(box.isVisible())

    def test_missing_or_empty_choices_do_not_execute(self):
        box,d=self.prepare();execute=next(b for b in d['buttons'] if b['danger'])
        with patch('trading_helper.close_selection.execute_selection') as run:
            self.command('dialog',dict(dialog=d['id'],button=execute['id'],checks={}))
            self.qtapp.processEvents()
        run.assert_not_called();self.assertTrue(box.isVisible())

    def test_delivered_styles_include_choice_list_rules(self):
        from trading_helper.remote_mobile import ASSETS
        self.assertIn('.close-plan-list{',ASSETS['/app.css'][1])
