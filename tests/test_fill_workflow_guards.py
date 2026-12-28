"""Offline preflight/confirmation tests. Absolutely no broker windows used."""
import os
import tempfile
import threading
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch, MagicMock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from trading_helper import gui
from trading_helper.models import SideValues, TradeInstruction
from trading_helper.automation import REQUIRED_POINTS


def sample():
    return TradeInstruction(
        source_row=2,status="",symbol="XAUUSD",sheet_direction="BUY",
        internal=SideValues(D(".4"),D("-6"),D("10")),
        external=SideValues(D(".3"),D("-8"),D("9")),
        estimated_price=D("4100"),point_size=D("0.01"),price_digits=2,
        internal_balance=D("50000"),daily_pnl=D("0"),
    )



def sl_box(choice, seen):
    """Answer the 「確認止損與保證金」 box: choice is a button-text prefix or None (✕)."""
    def run(box):
        texts = [b.text() for b in box._buttons]
        seen.append((box.windowTitle(), box._primary_text.text(), texts))
        hit = next((b for b in box._buttons if choice and b.text().startswith(choice)), None)
        box._clicked_button = hit
        return 0
    return run

class FillGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp=QApplication.instance() or QApplication([])
    def setUp(self):
        self.no_modal_warning = patch.object(
            gui.QMessageBox, "warning", return_value=QMessageBox.Ok
        )
        self.no_modal_warning.start()
        self.addCleanup(self.no_modal_warning.stop)
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root=Path(t.name)
        config, profiles = gui.ConfigStore, gui.ProfileStore
        with patch.object(gui,"ConfigStore",side_effect=lambda:config(path=root/"cfg.json")),\
             patch.object(gui,"ProfileStore",side_effect=lambda data:profiles(data,path=root/"profiles.json")),\
             patch.object(gui.WindowController,"warm_ocr",return_value=None),\
             patch.object(gui.TradingHelperApp,"read_sheet",lambda self:None):
            self.w=gui.TradingHelperApp()
            # No default platform any more; tests act as a user who picked both.
            self.w.internal_platform.setCurrentText("cTrader")
            self.w.external_platform.setCurrentText("MT5")
        self.w.instruction=sample()
        self.w._show_instruction(self.w.instruction)
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")
        self.w.show()
        self.qtapp.processEvents()
    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
    def test_main_title_has_no_test_badge(self):
        self.assertEqual(self.w.windowTitle(), "對沖小幫手")
        labels = self.w.findChildren(QLabel)
        self.assertFalse(any(label.objectName() == "versionPill" for label in labels))
        self.assertFalse(any(label.text() == "TEST" for label in labels))

    def calibrated(self):
        w=self.w
        for platform in ("cTrader","MT5"):
            points=w.store.data["platforms"][platform].setdefault("points",{})
            for key in REQUIRED_POINTS[platform]:
                points[key]={"x_px":40,"y_px":40,"window_width":700,"window_height":500}
        w.store.data["platforms"]["cTrader"]["points"]["buy_button"]={"x_px":40}
        w.store.data["platforms"]["cTrader"]["points"]["sell_button"]={"x_px":40}
        w.store.data["platforms"]["MT5"]["points"]["new_order_button"]={"x_px":40}
        # With 自動進場 on, what entering needs is asked for before a form is
        # filled (2026-12-25): a calibrated user has these as well.
        for platform,keys in (("cTrader",("order_submit_button",)),
                              ("MT5",("order_submit_buy","order_submit_sell"))):
            for key in keys+("position_order_row","position_sl_input",
                             "position_tp_input","position_modify_confirm"):
                w.store.data["platforms"][platform]["points"][key]={
                    "x_px":40,"y_px":40,"window_width":700,"window_height":500}
    def test_missing_required_points_stop_before_window_interaction(self):
        w=self.w
        with patch.object(gui.QMessageBox,"warning") as warning,\
             patch.object(w,"_start") as start:
            w.fill_role("internal")
        start.assert_not_called()
        self.assertIn("手數",warning.call_args.args[2])
        self.assertIn("買入",warning.call_args.args[2])
    def test_missing_on_either_side_stops_both_preflight(self):
        self.calibrated()
        del self.w.store.data["platforms"]["MT5"]["points"]["tp_input"]
        with patch.object(gui.QMessageBox,"warning") as warning,\
             patch.object(self.w,"_start") as start:
            self.w.fill_both()
        start.assert_not_called()
        self.assertIn("場外 MT5",warning.call_args.args[2])

    def test_btc_test_preflight_requires_both_mt5_quote_points(self):
        self.calibrated()
        with patch.dict(os.environ, {
            "TRADING_HELPER_TEST_SYMBOL_OVERRIDE":"BTCUSD",
            "TRADING_HELPER_TEST_SKIP_SYMBOL_CHECK":"1",
        }, clear=True):
            with patch.object(gui.QMessageBox,"warning") as warning,\
                 patch.object(self.w,"_start") as start:
                self.w.fill_role("external")
        start.assert_not_called()
        message=warning.call_args.args[2]
        self.assertIn("左側報價 Bid",message)
        self.assertIn("右側報價 Ask",message)
    def test_confirmed_enter_allows_fill_when_calibrated(self):
        self.calibrated()
        w=self.w
        w.parameter_inputs["internal_balance"].setText("50500")
        with patch.object(w,"update_all_trade_parameters"):
            w.parameter_inputs["internal_balance"].returnPressed.emit()
        with patch.object(w,"_start") as start,\
             patch.object(gui.QMessageBox,"question") as question:
            w.fill_both()
        question.assert_not_called()
        start.assert_called_once()
        self.assertEqual(start.call_args.args[0],"填入兩邊")
    def test_unconfirmed_draft_cancel_does_not_start(self):
        self.calibrated()
        w=self.w
        w.parameter_inputs["daily_pnl"].setText("123")
        with patch.object(gui.QMessageBox,"question",return_value=QMessageBox.No) as q,\
             patch.object(w,"_start") as start:
            w.fill_both()
        q.assert_called_once()
        start.assert_not_called()
        self.assertIsNone(w._fill_waiting_for_sheet)
    def test_confirm_yes_waits_for_validated_sheet_readback(self):
        self.calibrated()
        w=self.w
        w.parameter_inputs["internal_balance"].setText("50500")
        # Deliberately freeze the async write: the fill must NOT start yet.
        def fake_write():
            w._parameter_write_active=True
        with patch.object(gui.QMessageBox,"question",return_value=QMessageBox.Yes),\
             patch.object(w,"update_all_trade_parameters",side_effect=fake_write),\
             patch.object(w,"_start") as start:
            w.fill_both()
            self.assertFalse(start.called)
            self.assertIsNotNone(w._fill_waiting_for_sheet)
            # Reading stale source data is NOT enough to launch the fill.
            w._show_instruction(sample())
            w._parameter_write_active=False
            w._set_parameter_write_busy(False)
            self.qtapp.processEvents()
            self.assertFalse(start.called)
            self.assertIsNone(w._fill_waiting_for_sheet)
    def test_confirm_yes_resumes_only_after_matching_sheet_refresh(self):
        self.calibrated()
        w=self.w
        w.parameter_inputs["internal_balance"].setText("50500")
        def fake_write():
            w._parameter_write_active=True
        with patch.object(gui.QMessageBox,"question",return_value=QMessageBox.Yes),\
             patch.object(w,"update_all_trade_parameters",side_effect=fake_write),\
             patch.object(w,"_start") as start:
            w.fill_role("internal")
            self.assertFalse(start.called)
            w.instruction=gui.replace(sample(),internal_balance=D("50500"))
            w._show_instruction(w.instruction)
            self.assertFalse(start.called)
            w._parameter_write_active=False
            w._set_parameter_write_busy(False)
            self.qtapp.processEvents()
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0],"填入場內")
            self.assertIsNone(w._fill_waiting_for_sheet)
    def test_confirm_matching_existing_value_does_not_stall(self):
        self.calibrated()
        w=self.w
        w.parameter_inputs["internal_balance"].setText("50000")
        with patch.object(gui.QMessageBox,"question",return_value=QMessageBox.Yes),\
             patch.object(w,"update_all_trade_parameters"),\
             patch.object(w,"_start") as start:
            w.fill_role("internal")
            self.qtapp.processEvents()
            start.assert_called_once()
            self.assertIsNone(w._fill_waiting_for_sheet)

    def test_repeat_stop_prompt_happens_before_normal_fill_starts(self):
        self.calibrated()
        w=self.w
        w.instruction=gui.replace(
            sample(),original_sl_points=D("-8.35"),
            expected_sl_points=D("-8.59"),expected_sl_percent=None,
        )
        sheet_url=str(w.store.data["sheet"].get("spreadsheet_url",""))
        context=w._expected_sl_repeat_signature(
            w.profiles.active_name,sheet_url,w.instruction
        )
        ui=w.store.data.setdefault("ui",{})
        ui["last_auto_entry_sl_context"]=context
        ui["last_auto_entry_sl_points"]="-8.59"
        w.auto_entry_on_fill_both.blockSignals(True)
        w.auto_entry_on_fill_both.setChecked(True)
        w.auto_entry_on_fill_both.blockSignals(False)
        events=[]
        def ask(*_args,**_kwargs):
            events.append("repeat prompt")
            return QMessageBox.No
        def start(*_args,**_kwargs):
            events.append("fill worker")
        with patch.object(w,"_unconfirmed_fill_fields",return_value=[]),\
             patch.object(w,"_start_fill_worker",side_effect=start),\
             patch.object(gui.QMessageBox,"question",side_effect=ask):
            w.fill_both()
        self.assertEqual(events,["repeat prompt","fill worker"])

    def test_parallel_fill_task_is_interlocked(self):
        w=self.w
        started=threading.Event()
        release=threading.Event()
        attempts=[]
        def task():
            attempts.append("started")
            started.set()
            release.wait(timeout=2.0)
        try:
            w._start("填入場內",task,hide_during=False)
            self.assertTrue(started.wait(timeout=2.0))
            w._start("填入兩邊",task,hide_during=False)
            self.assertEqual(attempts,["started"])
        finally:
            release.set()
        self.assertFalse(w._fill_task_lock.acquire(timeout=0.02) is False)
        w._fill_task_lock.release()

    def test_broker_worker_opens_a_scoped_window_binding_session(self):
        w=self.w
        completed=threading.Event()
        observed=[]
        def task():
            observed.append(w.windows._broker_session.get())
            completed.set()
        with patch('trading_helper.mouse_guard.PhysicalMouseGuard'):
            w._start('填入場內',task,hide_during=False)
            self.assertTrue(completed.wait(timeout=2))
            self.assertTrue(w._fill_task_lock.acquire(timeout=2))
            w._fill_task_lock.release()
        self.assertEqual(len(observed),1)
        self.assertIsInstance(observed[0],dict)
        self.assertIsNone(w.windows._broker_session.get())

    def test_tighter_sl_confirmation_controls_both_platform_orders(self):
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-7.59'),
        )
        w._show_instruction(w.instruction)
        w.auto_entry_on_fill_both.blockSignals(True)
        w.auto_entry_on_fill_both.setChecked(True)
        w.auto_entry_on_fill_both.blockSignals(False)
        for internal, external in (('cTrader', 'MT5'), ('MT5', 'cTrader')):
            w.internal_platform.setCurrentText(internal)
            w.external_platform.setCurrentText(external)
            for choice in ('取消', None, '維持原值並進場'):
                seen = []
                with self.subTest(internal=internal, choice=choice), \
                     patch.object(gui.ThemedMessageBox, 'exec', sl_box(choice, seen)), \
                     patch.object(w, '_start_fill_worker') as start, \
                     patch.object(w, 'update_all_trade_parameters') as write:
                    w.fill_both()
                    self.assertEqual(len(seen), 1)
                    title, text, buttons = seen[0]
                    self.assertEqual(title, '確認止損與保證金')
                    self.assertIn('請先確認保證金比例相關規則', text)
                    self.assertTrue(buttons[0].startswith('改為 ') and buttons[0].endswith('並進場'))
                    self.assertEqual(buttons[1:], ['維持原值並進場', '取消'])
                    write.assert_not_called()
                    self.assertEqual(start.call_count, int(choice == '維持原值並進場'))

    def test_expected_sl_too_far_asks_to_draw_again(self):
        # 原始 −7.6, 預期 −11.15 (made from an older 原始): 3.55 點 > 2.5 → ask.
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-7.6'), expected_sl_points=D('-11.15'),
        )
        w._show_instruction(w.instruction)
        self.assertTrue(w.expected_sl_warning_badge.isVisibleTo(w))
        self.assertIn('可能是試算表改過', w.expected_sl_warning_badge.toolTip())
        w.auto_entry_on_fill_both.blockSignals(True)
        w.auto_entry_on_fill_both.setChecked(True)
        w.auto_entry_on_fill_both.blockSignals(False)
        w.internal_platform.setCurrentText('cTrader')
        w.external_platform.setCurrentText('MT5')
        for choice in ('取消', None, '維持原值並進場'):
            seen = []
            with self.subTest(choice=choice), \
                 patch.object(gui.ThemedMessageBox, 'exec', sl_box(choice, seen)), \
                 patch.object(w, '_start_fill_worker') as start, \
                 patch.object(w, 'update_all_trade_parameters') as write:
                w.fill_both()
                self.assertEqual(len(seen), 1)
                title, text, buttons = seen[0]
                self.assertEqual(title, '確認預期止損')
                self.assertIn('預期比原始遠了 3.55 點，超過 2.5 點的範圍', text)
                self.assertIn('（-7.60～-10.10 之間）', text)
                self.assertNotIn('保證金', text)
                proposed = D(buttons[0].removeprefix('改為 ').removesuffix(' 並進場'))
                self.assertTrue(D('-10.10') <= proposed <= D('-7.60'))
                self.assertEqual(buttons[1:], ['維持原值並進場', '取消'])
                write.assert_not_called()
                self.assertEqual(start.call_count, int(choice == '維持原值並進場'))
        # Inside the range (2.5 點 exactly) or 預期 closer than 2.5: no question.
        for expected in ('-10.10', '-8.72'):
            w.instruction = gui.replace(
                sample(), original_sl_points=D('-7.6'), expected_sl_points=D(expected),
            )
            w._expected_sl_warning_latch = None
            self.assertIsNone(w._current_expected_sl_warning_values())

    def test_tighter_sl_confirmation_also_asks_when_one_side_is_another_device(self):
        # Same rule whatever the other side is: 其他裝置 / 無 used to skip it.
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-7.59'),
        )
        w._show_instruction(w.instruction)
        w.auto_entry_on_fill_both.blockSignals(True)
        w.auto_entry_on_fill_both.setChecked(True)
        w.auto_entry_on_fill_both.blockSignals(False)
        w.internal_platform.setCurrentText('cTrader')
        for other in (gui.SIDE_OTHER, gui.SIDE_NONE):
            w.external_platform.setCurrentText(other)
            for choice in ('取消', None, '維持原值並進場'):
                seen = []
                with self.subTest(other=other, choice=choice),                      patch.object(gui.ThemedMessageBox, 'exec', sl_box(choice, seen)),                      patch.object(w, '_start_fill_worker') as start,                      patch.object(w, 'update_all_trade_parameters') as write:
                    w.fill_both()
                    self.assertEqual([s[0] for s in seen], ['確認止損與保證金'])
                    write.assert_not_called()
                    self.assertEqual(start.call_count, int(choice == '維持原值並進場'))
                    if start.called:
                        self.assertEqual(start.call_args.args[0], ('internal',))
        w.external_platform.setCurrentText('MT5')

    def test_side_panel_fill_asks_the_same_sl_confirmation_as_the_main_window(self):
        # 側邊快捷「填入兩邊」: same stop as the main window, two sides or one.
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-7.59'),
        )
        w._show_instruction(w.instruction)
        w.auto_entry_on_fill_both.blockSignals(True)
        w.auto_entry_on_fill_both.setChecked(True)
        w.auto_entry_on_fill_both.blockSignals(False)
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            w.toggle_side_panel(True)
        self.qtapp.processEvents()
        panel = w.side_panel
        self.addCleanup(lambda: w.toggle_side_panel(False))
        w.internal_platform.setCurrentText('cTrader')
        for external, roles in (('MT5', ('internal', 'external')),
                                (gui.SIDE_OTHER, ('internal',)), (gui.SIDE_NONE, ('internal',))):
            w.external_platform.setCurrentText(external)
            panel.sync_from_main()
            self.assertTrue(panel.fill_button.isEnabled())
            for choice in ('取消', None, '維持原值並進場'):
                seen = []
                with self.subTest(external=external, choice=choice), \
                     patch.object(gui.ThemedMessageBox, 'exec', sl_box(choice, seen)), \
                     patch.object(w, '_start_fill_worker') as start, \
                     patch.object(w, 'update_all_trade_parameters') as write:
                    panel.fill_button.click()
                    self.assertEqual([s[0] for s in seen], ['確認止損與保證金'])
                    write.assert_not_called()
                    self.assertEqual(start.call_count, int(choice == '維持原值並進場'))
                    if start.called:
                        self.assertEqual(start.call_args.args[0], roles)
                w._side_fill_active = False
        w.external_platform.setCurrentText('MT5')

    def test_tighter_sl_replacement_is_written_back_before_filling(self):
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-7.59'),
        )
        w._show_instruction(w.instruction)
        seen = []
        with patch.object(gui.ThemedMessageBox, 'exec', sl_box('改為 ', seen)), \
             patch.object(w, '_start_fill_worker') as start, \
             patch.object(w, 'update_all_trade_parameters') as write:
            w.fill_both()
        proposed = seen[0][2][0].split()[1]
        self.assertEqual(w.parameter_inputs['expected_sl_combined'].text(), proposed)
        self.assertNotEqual(proposed, '-7.59')
        # The new SL goes to the sheet first; the fill waits for it.
        self.assertIsNotNone(w._fill_waiting_for_sheet)
        self.assertIn('expected_sl_combined', w._fill_waiting_for_sheet['fields'])
        start.assert_not_called()
        w._fill_waiting_for_sheet = None    # no sheet here: drop the waiting fill

    def test_tighter_sl_cancel_prevents_pending_sheet_write(self):
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-8.59'),
        )
        w._show_instruction(w.instruction)
        w.parameter_inputs['expected_sl_combined'].setText('-7.59')
        seen = []
        with patch.object(gui.QMessageBox, 'question', return_value=QMessageBox.Yes) as ask, \
             patch.object(gui.ThemedMessageBox, 'exec', sl_box('取消', seen)), \
             patch.object(w, '_start_fill_worker') as start, \
             patch.object(w, 'update_all_trade_parameters') as write:
            w.fill_both()
        self.assertEqual(ask.call_count, 1)
        self.assertIn('保證金比例相關規則', seen[0][1])
        write.assert_not_called()
        start.assert_not_called()
        self.assertIsNone(w._fill_waiting_for_sheet)

    def test_equal_or_wider_sl_does_not_add_confirmation(self):
        self.calibrated()
        for points in ('-8.35', '-9.00'):
            with self.subTest(points=points):
                self.w.instruction = gui.replace(
                    sample(), original_sl_points=D('-8.35'), expected_sl_points=D(points),
                )
                self.w._show_instruction(self.w.instruction)
                with patch.object(gui.QMessageBox, 'question') as ask, \
                     patch.object(self.w, '_start_fill_worker') as start:
                    self.w.fill_both()
                ask.assert_not_called()
                start.assert_called_once()

    def test_tighter_sl_fill_only_prompt_does_not_claim_to_enter(self):
        self.calibrated()
        w = self.w
        w.instruction = gui.replace(
            sample(), original_sl_points=D('-8.35'), expected_sl_points=D('-7.59'),
        )
        w._show_instruction(w.instruction)
        w.auto_entry_on_fill_both.setChecked(False)
        seen = []
        with patch.object(gui.ThemedMessageBox, 'exec', sl_box('取消', seen)), \
             patch.object(w, '_start_fill_worker') as start:
            w.fill_both()
        self.assertEqual(len(seen), 1)
        self.assertIn('維持原值並填入', seen[0][2])
        self.assertFalse(any('進場' in b for b in seen[0][2]))
        start.assert_not_called()

    def test_fill_failure_offers_to_fill_both_again(self):
        w = self.w
        for choice, refills in (('再填入兩邊', 1), ('關閉', 0)):
            seen = []
            w._refill_offer = True
            with patch.object(gui.ThemedMessageBox, 'exec', sl_box(choice, seen)), \
                 patch.object(w, 'fill_both') as again:
                w._show_error('MT5 報價讀不到，已停止填寫。')
                QApplication.processEvents()
            self.assertEqual(seen[0][0], '填入沒有完成')
            self.assertIn('還沒有送出任何單', seen[0][1])
            self.assertEqual(again.call_count, refills)
            self.assertFalse(w._refill_offer)
        # Any other error (e.g. after sending started) keeps the plain box.
        with patch.object(gui.QMessageBox, 'critical') as plain:
            w._show_error('自動進場中斷')
        plain.assert_called_once()


if __name__=="__main__":
    unittest.main()
