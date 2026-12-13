"""Isolated Qt UI: no real sheets, broker windows, or personal profiles."""
import unittest
from unittest.mock import MagicMock, patch

from trading_helper import gui
import test_compact_followup_controls as ui_fixture
from test_trade_sheet_settings import FakePreferencesReader
from trading_helper.sheet_preferences import read_trade_settings


class TradeSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui_fixture.CompactFollowUpControlsTests.setUpClass.__func__(cls)
    setUp=ui_fixture.CompactFollowUpControlsTests.setUp
    tearDown=ui_fixture.CompactFollowUpControlsTests.tearDown

    def load_settings(self,**values):
        w=self.w
        w.reader=FakePreferencesReader()
        w.reader.values.update(values)
        settings=read_trade_settings(w.reader,w.store.data['sheet'])
        with patch.object(gui.QMessageBox,'question') as confirm:
            w._show_trade_sheet_settings((w._trade_settings_context(),settings,''))
        confirm.assert_not_called()
        return settings

    def test_loaded_settings_match_sheet_and_never_write_on_load(self):
        self.load_settings()
        self.assertEqual(self.w.stage_selector.currentText(),'階段甲')
        self.assertEqual(self.w.stage_selector.count(),2)
        self.assertFalse(self.w.trade_rule_checkboxes['C2'].isChecked())
        self.assertTrue(self.w.trade_rule_checkboxes['E14'].isChecked())
        self.assertEqual(self.w.reader.writes,[])

    def test_only_stage_text_and_chevron_are_centered_as_a_group(self):
        from PySide6.QtCore import Qt
        self.load_settings()
        draws=[]
        lines=[]
        real_painter=gui.QStylePainter
        class RecordingPainter(real_painter):
            def drawText(self, rect, flags, text):
                draws.append((rect,flags,text))
                return super().drawText(rect,flags,text)
            def drawLine(self, *args):
                lines.append(args)
                return super().drawLine(*args)
        with patch.object(gui,'QStylePainter',RecordingPainter):
            self.w.stage_selector.grab()
        rect,flags,text=draws[-1]
        self.assertAlmostEqual((rect.left()+max(lines[-1][0],lines[-1][2]))/2,
                               self.w.stage_selector.width()/2,delta=0.5)
        self.assertAlmostEqual(min(lines[-2][0],lines[-2][2])-rect.right(),8,delta=1)
        self.assertEqual(rect.center().y(),self.w.stage_selector.height()/2)
        self.assertTrue(flags & Qt.AlignHCenter)
        self.assertTrue(flags & Qt.AlignVCenter)
        self.assertEqual(text,'階段甲')
        self.assertFalse(self.w.stage_selector.isEditable())
        self.assertFalse(self.w.internal_platform.property('centerCurrentText'))
        self.assertFalse(self.w.external_platform.property('centerCurrentText'))
        self.assertEqual(self.w.reader.writes,[])

    def test_each_rule_asks_before_writing_and_cancel_keeps_original(self):
        self.load_settings(E14='否')
        for cell,checkbox in self.w.trade_rule_checkboxes.items():
            with self.subTest(cell=cell),patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.No) as confirm,\
                 patch.object(self.w,'_start') as start:
                before=checkbox.isChecked();checkbox.click()
                confirm.assert_called_once()
                self.assertEqual(checkbox.isChecked(),before)
                self.assertEqual(confirm.call_args.kwargs['no_text'],'取消')
                start.assert_not_called()
        self.assertEqual(self.w.reader.writes,[])

    def test_confirmed_rule_writes_only_after_consent_and_refreshes(self):
        self.load_settings(E14='否')
        with patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.Yes),\
             patch.object(self.w,'_start') as start,\
             patch.object(self.w,'_read_sheet_task') as refresh:
            self.w.trade_rule_checkboxes['C2'].click()
            self.assertEqual(self.w.reader.writes,[])
            self.assertFalse(self.w.trade_rule_checkboxes['C2'].isChecked())
            self.assertTrue(self.w._trade_settings_busy)
            start.call_args.args[1]()
            self.qtapp.processEvents()
        self.assertEqual(self.w.reader.writes,[{'C2':'是'}])
        refresh.assert_called_once_with(retries=2, recheck=self.w._trade_settings_context())
        self.assertTrue(self.w.trade_rule_checkboxes['C2'].isChecked())
        self.assertFalse(self.w._trade_settings_busy)

    def test_back_and_forth_never_stays_on_with_a_higher_rule(self):
        # 固定場內止盈 on: turning 來回打 on asks to switch it off first.
        self.load_settings()
        with patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.No) as confirm,\
             patch.object(self.w,'_start') as start:
            self.w.trade_rule_checkboxes['C2'].click()
        self.assertEqual(confirm.call_args.kwargs['yes_text'],'關掉並開啟來回打')
        start.assert_not_called()
        self.assertFalse(self.w.trade_rule_checkboxes['C2'].isChecked())
        self.assertEqual(self.w.reader.writes,[])
        with patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.Yes),\
             patch.object(self.w,'_start') as start,patch.object(self.w,'_read_sheet_task'):
            self.w.trade_rule_checkboxes['C2'].click()
            start.call_args.args[1]();self.qtapp.processEvents()
        self.assertEqual(self.w.reader.writes,[{'E14':'否'},{'C2':'是'}])
        self.assertTrue(self.w.trade_rule_checkboxes['C2'].isChecked())
        self.assertFalse(self.w.trade_rule_checkboxes['E14'].isChecked())
        # 來回打 on, then 最小交易日目標 turned on: 來回打 is switched off too.
        self.load_settings(C2='是',E14='否')
        with patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.Yes) as confirm,\
             patch.object(self.w,'_start') as start,patch.object(self.w,'_read_sheet_task'):
            self.w.trade_rule_checkboxes['B6'].click()
            self.assertIn('同時關閉',confirm.call_args.args[2])
            start.call_args.args[1]();self.qtapp.processEvents()
        self.assertEqual(self.w.reader.writes,[{'B6':'是'},{'C2':'否'}])
        self.assertFalse(self.w.trade_rule_checkboxes['C2'].isChecked())
        self.assertTrue(self.w.trade_rule_checkboxes['B6'].isChecked())

    def test_stage_choice_updates_same_a4_without_confirmation(self):
        self.load_settings()
        with patch.object(gui.QMessageBox,'question') as confirm,\
             patch.object(self.w,'_start') as start,\
             patch.object(self.w,'_read_sheet_task'):
            self.w.stage_selector.setCurrentIndex(1)
            confirm.assert_not_called()
            self.assertFalse(self.w.stage_selector.isEnabled())
            self.assertEqual(self.w.reader.writes,[])
            start.call_args.args[1]()
            self.qtapp.processEvents()
        self.assertEqual(self.w.reader.writes,[{'A4':'真金階段'}])
        self.assertEqual(self.w.stage_selector.currentText(),'真金階段')
        self.assertTrue(self.w.stage_selector.isEnabled())

    def test_product_dropdown_writes_d2_without_confirmation_and_reads_again(self):
        w=self.w
        w.reader=FakePreferencesReader()
        w.reader.product_list=["黃金","NAS100","US30","白銀"]
        settings=read_trade_settings(w.reader,w.store.data['sheet'])
        w._show_trade_sheet_settings((w._trade_settings_context(),settings,''))
        self.assertFalse(w.product_selector.isHidden())
        self.assertTrue(w.data_labels['symbol'].isHidden())
        self.assertEqual([w.product_selector.itemText(i) for i in range(w.product_selector.count())],
                         ['GOLD','NAS100','US30'])          # gold shows as before; D2 keeps 黃金
        self.assertEqual(w.product_selector.currentText(),'GOLD')
        w.reader.values.update(E4='-68.42',E6='-8.27');w.reader.calc={'B42':'2','B46':'8.19'}
        notes=[];w.signals.product_sl_note.connect(notes.append)
        self.assertTrue(w.product_selector.property('centerCurrentText'))
        with patch.object(gui.QMessageBox,'question') as confirm,\
             patch.object(w,'_start') as start,\
             patch.object(w,'_read_sheet_task') as reread:
            w.product_selector.setCurrentIndex(1)
            confirm.assert_not_called()
            self.assertFalse(w.product_selector.isEnabled())
            self.assertEqual(w.reader.writes,[])
            start.call_args.args[1]()
            self.qtapp.processEvents()
        reread.assert_called_once()
        from decimal import Decimal as D
        self.assertEqual([list(x) for x in w.reader.writes],[['D2'],['E6']])
        self.assertEqual(w.reader.writes[0],{'D2':'NAS100'})
        drawn=D(w.reader.writes[1]['E6'])                      # NAS100's own range, never -8.27
        self.assertTrue(D('-88.89')<=drawn<=D('-68.42'))
        self.assertEqual(len(notes),1);self.assertIn(str(drawn),notes[0])
        self.assertEqual(w.product_selector.currentText(),'NAS100')
        self.assertTrue(w.product_selector.isEnabled())

    def test_sheet_without_a_product_dropdown_keeps_the_product_text(self):
        self.load_settings()
        self.assertTrue(self.w.product_selector.isHidden())
        self.assertFalse(self.w.data_labels['symbol'].isHidden())
        self.assertFalse(self.w.product_selector.isEnabled())

    def test_all_three_rules_require_confirmation_in_both_directions(self):
        self.load_settings(E14='否')
        for cell,checkbox in self.w.trade_rule_checkboxes.items():
            for _ in range(2):
                with self.subTest(cell=cell),patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.Yes) as confirm,\
                     patch.object(self.w,'_start') as start,patch.object(self.w,'_read_sheet_task'):
                    target=not checkbox.isChecked();checkbox.click()
                    confirm.assert_called_once()
                    self.assertIn('啟用' if target else '關閉',confirm.call_args.args[2])
                    start.call_args.args[1]();self.qtapp.processEvents()
                    self.assertEqual(self.w.reader.writes[-1],{cell:'是' if target else '否'})
                    self.assertEqual(checkbox.isChecked(),target)

    def test_failed_write_disables_controls_and_invalidates_old_instruction(self):
        from trading_helper.models import ValidationError
        self.load_settings(E14='否');self.w.reader.bad_readback=True
        self.w.instruction=object()
        with patch.object(gui.QMessageBox,'question',return_value=gui.QMessageBox.Yes),patch.object(self.w,'_start') as start:
            self.w.trade_rule_checkboxes['C2'].click()
            with self.assertRaisesRegex(ValidationError,'重新讀取'):
                start.call_args.args[1]()
            self.qtapp.processEvents()
        self.assertIsNone(self.w.instruction)
        self.assertFalse(self.w._trade_settings_busy)
        self.assertTrue(all(not c.isEnabled() for c in self.w.trade_rule_checkboxes.values()))
        self.assertEqual(self.w.reader.writes,[{'C2':'是'}])

    def test_stale_reply_and_failed_read_do_not_enable_controls(self):
        settings=self.load_settings()
        context=self.w._trade_settings_context()
        self.w._show_trade_sheet_settings((context,None,'讀取失敗'))
        self.assertFalse(self.w.stage_selector.isEnabled())
        self.assertTrue(all(not c.isEnabled() for c in self.w.trade_rule_checkboxes.values()))
        self.w._show_trade_sheet_settings((('other-profile',*context[1:]),settings,''))
        self.assertFalse(self.w.stage_selector.isEnabled())

    def test_new_profile_platforms_require_choice_and_preserve_old_scheme(self):
        w=self.w;old=w.profiles.active_name
        w.save_ui_state();old_platforms=(w.internal_platform.currentText(),w.external_platform.currentText())
        w.profiles.create('新方案',w.store.data)
        w.store.data=w.profiles.load_profile();w._apply_profile_ui()
        w.switch_workspace('交易');self.qtapp.processEvents()
        for combo in (w.internal_platform,w.external_platform):
            self.assertEqual(combo.currentIndex(),-1)
            self.assertEqual(combo.placeholderText(),'請選擇')
            self.assertTrue(w._platform_selection_dots[combo].isVisible())
        w.internal_platform.setCurrentText('MT5')
        self.assertFalse(w._platform_selection_dots[w.internal_platform].isVisible())
        self.assertTrue(w._platform_selection_dots[w.external_platform].isVisible())
        previous=w.profiles.load_profile(old)['ui']
        self.assertEqual((previous['internal_platform'],previous['external_platform']),old_platforms)

    def test_platform_not_selected_cannot_bind_or_start_broker_operation(self):
        self.w.internal_platform.setCurrentIndex(-1)
        with patch.object(gui.QMessageBox,'warning') as warning:
            self.assertFalse(self.w.bind_role_window('internal'))
            self.w._start('同步場外止盈止損',MagicMock())
        self.assertEqual(warning.call_count,2)
        self.assertEqual(self.w._active_tasks,0)

    def test_rules_have_their_own_row_below_and_no_text_is_cut(self):
        self.load_settings()
        for width,height in ((1438,825),(1150,630),(1020,580)):
            with self.subTest(width=width):
                self.w.resize(width,height);self.w.switch_workspace('交易');self.qtapp.processEvents()
                rules=self.w.findChild(gui.QWidget,'tradeRuleOptionRow')
                auto=self.w.auto_sync_sl_tp_after_entry
                boxes=list(self.w.trade_rule_checkboxes.values())+[self.w.random_tpsl_checkbox]
                previous=-1
                for checkbox in boxes:
                    self.assertIs(checkbox.parentWidget(),rules)
                    self.assertGreater(checkbox.x(),previous)
                    self.assertGreaterEqual(checkbox.width(),checkbox.sizeHint().width())   # whole text shows
                    self.assertLessEqual(checkbox.x()+checkbox.width(),rules.width())
                    previous=checkbox.x()
                self.assertGreater(rules.mapTo(self.w,rules.rect().topLeft()).y(),
                                   auto.mapTo(self.w,auto.rect().topLeft()).y())
                for option in (self.w.auto_entry_on_fill_both,auto,self.w.auto_adjust_repeat_sl,
                               self.w.rest_close_checkbox):
                    self.assertGreaterEqual(option.width(),option.sizeHint().width())
                sync=self.w._sync_sl_tp_button
                self.assertGreaterEqual(sync.width(),sync.sizeHint().width())

    def test_single_side_fill_only_requires_its_selected_platform(self):
        self.w.internal_platform.setCurrentText('cTrader')
        self.w.external_platform.setCurrentIndex(-1)
        with patch.object(gui.QMessageBox,'warning') as warning,patch.object(gui.threading,'Thread') as thread:
            self.w._start('填入場內',MagicMock())
        warning.assert_not_called()
        thread.return_value.start.assert_called_once()
