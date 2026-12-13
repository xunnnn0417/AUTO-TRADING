"""Offline regressions for the approved sidebar close-selection behavior."""
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from PySide6.QtCore import Qt

from trading_helper import close_selection, gui
import test_compact_followup_controls as fixtures


class IncrementalReadTests(unittest.TestCase):
    def test_first_profile_is_published_before_next_profile_is_read(self):
        events=[]
        config={'ui':{'internal_platform':'cTrader','external_platform':'無'}}
        def factory(name,_config):
            def snapshot(*_):
                events.append(name)
                if name=='Slow':
                    self.assertEqual(events[:2],['Current',['Current']])
                return (NS(ticket=name,account_id=name,direction='BUY'),)
            return NS(snapshot_positions=snapshot)
        close_selection.collect_close_profiles([('Current',config),('Slow',config)],factory,
            progress=lambda data:events.append([r['name'] for r in data['rows']]))

    def test_cancel_stops_reading_next_side_and_profile(self):
        stop=threading.Event();calls=[]
        config={'ui':{'internal_platform':'cTrader','external_platform':'MT5'}}
        def snapshot(platform,role):
            calls.append((platform,role));stop.set()
            return (NS(ticket='one',account_id='one',direction='BUY'),)
        close_selection.collect_close_profiles([('A',config),('B',config)],
            lambda *_:NS(snapshot_positions=snapshot),cancelled=stop.is_set)
        self.assertEqual(calls,[('cTrader','internal')])


class SidebarCloseProgressTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp=fixtures.CompactFollowUpControlsTests.setUp
    def tearDown(self):
        box=getattr(self.w,'_close_selection_dialog',None)
        if box is not None:box.close()
        fixtures.CompactFollowUpControlsTests.tearDown(self)

    def open_box(self):
        with patch.object(self.w,'_start'):
            self.w.close_both_from_side_panel()
        self.qtapp.processEvents()
        return self.w._close_selection_dialog

    def payload(self,box,names,ready=False):
        return dict(box=box,day=self.w._trading_day_now(),ready=ready,unknown=[],
            rows=[dict(name=name,config={},enabled=True,unread=[],sides=[dict(role='internal',
                label='場內',platform='cTrader',directions=['SELL'],account_key=('cTrader',name,''))])
                for name in names])

    def test_same_button_closes_loading_dialog_and_ignores_late_result(self):
        box=self.open_box()
        self.w.close_both_from_side_panel()
        self.assertFalse(box.isVisible())
        close_selection.apply_selection(self.w,self.payload(box,['Late'],True))
        self.assertFalse(box.isVisible())
        self.assertTrue(box._close_cancel.is_set())

    def test_partial_results_keep_choices_and_widgets_when_more_arrive(self):
        box=self.open_box();current=self.w.profiles.active_name
        close_selection.apply_selection(self.w,self.payload(box,[current]))
        check=box._close_checks[current];check.setChecked(False)
        close_selection.apply_selection(self.w,self.payload(box,[current,'Other'],True))
        self.assertIs(box._close_checks[current],check)
        self.assertFalse(check.isChecked())
        self.assertFalse(box._close_checks['Other'].isChecked())
        box.select_all.click()
        self.assertTrue(all(c.isChecked() for c in box._close_checks.values()))

    def test_clicking_anywhere_in_the_row_box_ticks_it(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        box=self.open_box();current=self.w.profiles.active_name
        value=self.payload(box,[current,'Other'],True);value['rows'][1]['enabled']=False
        close_selection.apply_selection(self.w,value);self.qtapp.processEvents()
        frame=box._close_cells[current];check=box._close_checks[current]
        check.setChecked(False);spot=QPoint(frame.width()-20,frame.height()-8)
        QTest.mouseClick(frame,Qt.LeftButton,pos=spot);self.assertTrue(check.isChecked())
        self.assertTrue(box._close_touched);self.assertTrue(box.execute_button.isEnabled())
        QTest.mouseClick(frame,Qt.LeftButton,pos=spot);self.assertFalse(check.isChecked())
        other=box._close_cells['Other']
        QTest.mouseClick(other,Qt.LeftButton,pos=QPoint(other.width()-20,other.height()-8))
        self.assertFalse(box._close_checks['Other'].isChecked())

    def test_background_direction_update_keeps_check_identity_and_empty_removes_it(self):
        box=self.open_box();current=self.w.profiles.active_name
        close_selection.apply_selection(self.w,self.payload(box,[current],True))
        check=box._close_checks[current]
        value=self.payload(box,[current],True)
        value['rows'][0]['sides'][0]['directions']=['BUY']
        close_selection.apply_selection(self.w,value);self.qtapp.processEvents()
        self.assertIs(box._close_checks[current],check)
        self.assertTrue(check.isChecked());self.assertTrue(check.isVisible())
        close_selection.apply_selection(self.w,self.payload(box,[],True))
        self.assertEqual(box._close_checks,{})
        self.assertFalse(box.execute_button.isEnabled())

    def test_background_unknown_state_disables_previously_checked_profile(self):
        box=self.open_box();current=self.w.profiles.active_name
        close_selection.apply_selection(self.w,self.payload(box,[current],True))
        value=self.payload(box,[current],True)
        value['rows'][0].update(enabled=False,unread=['場外'])
        value['unknown']=[current]
        close_selection.apply_selection(self.w,value)
        self.assertFalse(box._close_checks[current].isChecked())
        self.assertFalse(box._close_checks[current].isEnabled())
        self.assertFalse(box.execute_button.isEnabled())

    def test_sidebar_dialog_matches_holdings_width_and_can_be_toggled(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
            panel=self.w.side_panel;panel.show()
            box=self.open_box()
            self.assertEqual(box.width(),panel.live_flyout.width())
            panel.sync_from_main()
            self.assertTrue(panel.close_both_button.isEnabled())
            self.assertEqual(box.windowModality(),gui.Qt.NonModal)

    def test_first_close_dialog_has_normal_width_before_holdings_was_ever_opened(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        panel=self.w.side_panel
        self.assertFalse(panel.live_flyout.isVisible())
        box=self.open_box()
        self.assertEqual(box.width(),panel.FLYOUT_WIDTH)
        current=self.w.profiles.active_name
        close_selection.apply_selection(self.w,self.payload(box,[current],True))
        self.assertEqual(box.width(),panel.FLYOUT_WIDTH)
        self.assertLess(box.height(),600)

    def test_first_close_dialog_keeps_standard_width_with_collapsed_sidebar(self):
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True,collapsed=True)
        panel=self.w.side_panel
        self.assertTrue(panel.collapsed)
        box=self.open_box()
        self.assertEqual(box.width(),panel.FLYOUT_WIDTH)
        box.reject()
        box=self.open_box()
        self.assertEqual(box.width(),panel.FLYOUT_WIDTH)

    def test_waiting_message_animates_without_changing_notice_source(self):
        box=self.open_box();source=box.property('noticeText')
        with patch('trading_helper.waiting_text.time.monotonic',return_value=0):
            box._primary_text._waiting_timer.timeout.emit();one=box._primary_text.text()
        with patch('trading_helper.waiting_text.time.monotonic',return_value=.5):
            box._primary_text._waiting_timer.timeout.emit();two=box._primary_text.text()
        self.assertNotEqual(one,two)
        self.assertEqual(box.property('noticeText'),source)

    def test_read_only_selection_does_not_lock_trading_or_reset_emergency(self):
        with patch('trading_helper.gui.threading.Thread') as thread,patch.object(self.w.emergency,'reset') as reset:
            task=lambda:None
            self.w._start('讀取平倉方案',task,read_only=True)
        self.assertIs(thread.call_args.kwargs['target'],task)
        reset.assert_not_called()
        self.assertEqual(self.w._active_tasks,0)

    def test_cached_cTrader_window_is_not_closed_when_native_account_changed(self):
        w=self.w
        w.store.data['platforms']['cTrader'].setdefault('account_number',{})['internal']='111111'
        w.signals.close_both_result.disconnect()
        results=[]
        with patch.object(gui,'_bound_broker_main',return_value=NS(handle=7)), \
             patch.object(w.windows,'read_ctrader_account',return_value='222222') as read, \
             patch('trading_helper.mouse_guard.PhysicalMouseGuard'),patch('pyautogui.click') as click:
            w._run_close_both_sides([('internal','場內','cTrader',{})],results)
        read.assert_called_once();click.assert_not_called()
        self.assertIn('帳戶已變更',results[0])

    def test_other_device_countdown_does_not_start_with_changed_account(self):
        w=self.w
        w.store.data['platforms']['cTrader'].setdefault('account_number',{})['internal']='111111'
        with patch.object(gui,'_bound_broker_main',return_value=NS(handle=7)), \
             patch.object(w.windows,'read_ctrader_account',return_value='222222'):
            with self.assertRaises(gui.AutomationError):
                w._close_countdown([('internal','場內','cTrader',{})],1,False)


class WaitingTextTests(unittest.TestCase):
    def test_one_two_three_dots_and_completed_text_unchanged(self):
        from trading_helper.waiting_text import waiting_text
        self.assertEqual([waiting_text('更新中…',now=t).rstrip('\u2008') for t in (0,.5,1,1.5)],
                         ['更新中.','更新中..','更新中...','更新中.'])
        self.assertEqual(waiting_text('更新完成。',now=0),'更新完成。')
        self.assertEqual(waiting_text('正在讀取……',now=0).rstrip('\u2008'),'正在讀取.')
        with patch('trading_helper.waiting_text.time.monotonic',side_effect=AssertionError('static display must not sample a workflow clock')):
            self.assertEqual(waiting_text('更新完成。'),'更新完成。')

    def test_finished_label_is_never_overwritten_by_old_wait_animation(self):
        from PySide6.QtWidgets import QApplication,QLabel
        from trading_helper.waiting_text import set_waiting_label
        app=QApplication.instance() or QApplication([])
        label=QLabel();set_waiting_label(label,'更新中…')
        label.setText('更新完成。');label._waiting_timer.timeout.emit()
        self.assertEqual(label.text(),'更新完成。')
        self.assertFalse(label._waiting_timer.isActive())
