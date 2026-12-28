"""Conservative follow-up preferences, hover help, and hidden feature audit."""
import inspect
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton

from trading_helper import gui
from trading_helper.config import DEFAULT_CONFIG


class CompactFollowUpControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp=QApplication.instance() or QApplication([])

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        real_config=gui.ConfigStore
        real_profiles=gui.ProfileStore
        with patch.object(gui,"ConfigStore",side_effect=lambda:real_config(path=folder/"cfg.json")),\
             patch.object(gui,"ProfileStore",side_effect=lambda x:real_profiles(x,path=folder/"profiles.json")),\
             patch.object(gui.WindowController,"warm_ocr",return_value=None),\
             patch.object(gui.TradingHelperApp,"read_sheet",lambda _self:None):
            self.w=gui.TradingHelperApp()
            # No default platform any more; tests act as a user who picked both.
            self.w.internal_platform.setCurrentText("cTrader")
            self.w.external_platform.setCurrentText("MT5")
        self.w.show()
        self.qtapp.processEvents()

    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
        self.qtapp.processEvents()

    def test_sync_is_visible_but_disabled_until_auto_entry_while_quick_control_is_hidden(self):
        self.w.switch_workspace("交易")
        for name in (
            "auto_entry_on_fill_both",
            "auto_sync_sl_tp_after_entry",
            "auto_draw_tv_after_entry",
        ):
            checkbox=getattr(self.w,name)
            self.assertIsInstance(checkbox,QCheckBox)
            if name=="auto_draw_tv_after_entry" and not gui.TRADINGVIEW_ENABLED:
                self.assertFalse(checkbox.isVisible())  # TradingView hidden for now
                continue
            self.assertTrue(checkbox.isVisible())
            self.assertTrue(checkbox.toolTip())
            self.assertIn(checkbox,self.w._hover_help._details)
            self.assertTrue(self.w._hover_help.eventFilter(
                checkbox,QEvent(QEvent.ToolTip)
            ))
        sync=self.w.auto_sync_sl_tp_after_entry
        self.assertFalse(sync.isChecked())
        self.assertFalse(sync.isEnabled())
        self.assertIn(sync,self.w.centralWidget().findChildren(QCheckBox))
        self.assertFalse(self.w.auto_fast_pair.isVisible())
        self.assertEqual(self.w._hover_help._timer.interval(),2000)
        self.assertTrue(self.w.auto_entry_on_fill_both.isEnabled())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isEnabled())
        self.assertFalse(DEFAULT_CONFIG["ui"]["auto_entry_on_fill_both"])

    def test_retired_product_test_controls_and_launchers_are_removed(self):
        for name in ('test_controls', 'test_asset_checkboxes', 'test_scenario_checkboxes',
                     'test_delay_checkbox', '_selected_test_action', '_selected_test_symbol',
                     '_confirm_test_action', '_run_complete_test_scenario'):
            self.assertFalse(hasattr(self.w, name), name)
        self.assertTrue(DEFAULT_CONFIG["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertFalse(DEFAULT_CONFIG["ui"]["auto_draw_tv_after_entry"])

    def test_automation_checkboxes_use_transparent_checkmark_style(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QStyle, QStyleOption
        from trading_helper.ui_theme import CheckmarkOnlyIndicatorStyle

        boxes = (
            self.w.auto_entry_on_fill_both,
            self.w.auto_fast_pair,
            self.w.auto_sync_sl_tp_after_entry,
            self.w.auto_draw_tv_after_entry,
            self.w.tv_draw_internal, self.w.show_calibration_badges,
            self.w.side_panel_checkbox, self.w.always_on_top,
        )
        for checkbox in boxes:
            with self.subTest(checkbox=checkbox.objectName()):
                self.assertTrue(checkbox.property("checkmarkOnlyIndicator"))
                self.assertIsInstance(
                    checkbox._checkmark_only_indicator_style,
                    CheckmarkOnlyIndicatorStyle,
                )

        style = CheckmarkOnlyIndicatorStyle()
        for checked in (False, True):
            with self.subTest(checked=checked):
                image = QImage(18, 18, QImage.Format.Format_ARGB32)
                image.fill(Qt.GlobalColor.transparent)
                option = QStyleOption()
                option.rect = image.rect()
                option.state = QStyle.StateFlag.State_Enabled
                if checked:
                    option.state |= QStyle.StateFlag.State_On
                painter = QPainter(image)
                style.drawPrimitive(
                    QStyle.PrimitiveElement.PE_IndicatorCheckBox,
                    option, painter,
                )
                painter.end()
                # A point inside the indicator but away from the tick stays
                # transparent; the checked native white fill must not return.
                self.assertEqual(image.pixelColor(9, 5).alpha(), 0)
                if checked:
                    self.assertGreater(image.pixelColor(9, 9).alpha(), 0)
                    self.assertEqual(image.pixelColor(9, 9).name(), "#ffffff")
                else:
                    self.assertEqual(image.pixelColor(9, 9).alpha(), 0)

    def test_sync_is_visible_toggle_and_tv_requires_auto_entry_and_sync(self):
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertTrue(self.w.auto_draw_tv_after_entry.isEnabled())
        self.w.auto_sync_sl_tp_after_entry.setChecked(False)
        self.assertFalse(self.w.store.data["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertFalse(self.w.auto_draw_tv_after_entry.isEnabled())
        with patch("trading_helper.gui.QMessageBox.question") as dialog:
            self.w.auto_draw_tv_after_entry.setChecked(True)
            dialog.assert_not_called()
        self.assertFalse(self.w.auto_draw_tv_after_entry.isChecked())
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes) as dialog:
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
            self.assertEqual(dialog.call_args.args[1], "啟用自動同步？")
            self.assertIn("Live 會修改真實持倉", dialog.call_args.args[2])
            dialog.assert_called_once()
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes) as dialog:
            self.w.auto_draw_tv_after_entry.setChecked(True)
            self.assertTrue(self.w.auto_draw_tv_after_entry.isChecked())
            dialog.assert_called_once()
        self.assertTrue(self.w.store.data["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertTrue(self.w.store.data["ui"]["auto_draw_tv_after_entry"])
        self.assertTrue(self.w.profiles.load_profile()[
            "ui"]["auto_sync_sl_tp_after_entry"])
        self.assertTrue(self.w.profiles.load_profile()[
            "ui"]["auto_draw_tv_after_entry"])
        # Remember individually confirmed options, without another prompt
        # or firing any fill/order workflow on profile restore.
        with patch("trading_helper.gui.QMessageBox.question") as question:
            self.w._apply_profile_ui()
            question.assert_not_called()
        self.assertTrue(self.w.auto_entry_on_fill_both.isChecked())
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertTrue(self.w.auto_draw_tv_after_entry.isChecked())
        self.assertTrue(self.w.store.data["ui"]["auto_sync_sl_tp_after_entry"])
        self.w.auto_entry_on_fill_both.setChecked(False)
        self.assertFalse(self.w.auto_draw_tv_after_entry.isChecked())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isEnabled())
        self.assertFalse(self.w.store.data["ui"]["auto_draw_tv_after_entry"])

    def test_sync_checkbox_setting_reaches_fill_workflow(self):
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
        self.w.auto_sync_sl_tp_after_entry.setChecked(False)
        with patch.object(self.w, "_fill_both_task") as fill_task, \
             patch.object(
                 self.w, "_start",
                 side_effect=lambda _title, task, **_kwargs: task(),
             ):
            self.w._start_fill_worker(
                ("internal", "external"),
                {"internal":"cTrader", "external":"MT5"},
            )
        self.assertTrue(fill_task.call_args.args[2])
        self.assertFalse(fill_task.call_args.kwargs.get("sync_sl_tp", False))

    def test_disabling_auto_entry_clears_and_disables_sync_without_extra_prompt(self):
        with patch.object(gui.QMessageBox,'question',return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
        with patch.object(gui.QMessageBox,'question') as prompt:
            self.w.auto_entry_on_fill_both.setChecked(False)
            prompt.assert_not_called()
        sync=self.w.auto_sync_sl_tp_after_entry
        self.assertFalse(sync.isChecked())
        self.assertFalse(sync.isEnabled())
        self.assertFalse(self.w.profiles.load_profile()['ui']['auto_sync_sl_tp_after_entry'])
        with patch.object(gui.QMessageBox,'question') as prompt:
            sync.setChecked(True)
            prompt.assert_not_called()
        self.assertFalse(sync.isChecked())
        with patch.object(gui.QMessageBox,'question',return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
        self.assertTrue(sync.isEnabled())
        self.assertFalse(sync.isChecked())

    def test_new_scheme_starts_disabled_and_old_scheme_remembers(self):
        original=self.w.profiles.active_name
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
            self.w.auto_fast_pair.setChecked(True)
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
            self.w.auto_draw_tv_after_entry.setChecked(True)
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        with patch("trading_helper.gui.themed_input_text",
                   return_value=("新的空白方案",True)), \
             patch("trading_helper.gui.QMessageBox.question") as dialogs:
            self.w.create_profile()
            dialogs.assert_not_called()
        self.assertEqual(self.w.profiles.active_name,"新的空白方案")
        for key in ("auto_entry_on_fill_both",
                    "auto_draw_tv_after_entry"):
            self.assertFalse(getattr(self.w,key).isChecked(),key)
            self.assertFalse(self.w.profiles.load_profile()["ui"][key])
            self.assertTrue(self.w.profiles.load_profile(original)["ui"][key])
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isEnabled())
        self.assertFalse(self.w.profiles.load_profile()["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertTrue(self.w.profiles.load_profile(original)["ui"]["auto_sync_sl_tp_after_entry"])
        with patch("trading_helper.gui.QMessageBox.question") as dialogs, \
             patch.object(self.w, "read_sheet",return_value=None):
            self.w.switch_profile(original)
            dialogs.assert_not_called()
        for key in ("auto_entry_on_fill_both","auto_fast_pair",
                    "auto_draw_tv_after_entry"):
            self.assertTrue(getattr(self.w,key).isChecked(),key)
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        with patch.object(self.w,"read_sheet",return_value=None):
            self.w.switch_profile("新的空白方案")
        self.assertFalse(self.w.auto_entry_on_fill_both.isChecked())
        self.assertTrue(self.w.auto_fast_pair.isChecked())

    def test_bound_window_one_panel_no_double_questions(self):
        self.w._save_bound_window("MT5","external","old-bound-regex")
        with patch.object(gui.QMessageBox,"information") as info, \
             patch.object(gui.QMessageBox,"question") as ask:
            self.assertTrue(self.w.bind_role_window("external"))
            info.assert_not_called()
            ask.assert_not_called()
        box=self.w._window_binding_dialog
        self.assertEqual(box.objectName(),"singleWindowBindingDialog")
        self.assertIn("old-bound-regex",box.findChild(QLabel,"windowBindingCurrentLabel").text())
        self.assertEqual(box.findChild(QPushButton,"windowBindingChangeButton").text(),
                         "更改綁定")
        box.close()

    def test_binding_success_receipt_in_same_panel(self):
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","old-bound-regex")
        self.w.bind_role_window("external")
        box=self.w._window_binding_dialog
        self.w._on_window_binding_result({
            "role":"external","platform":"MT5","ok":True,
            "old":"old-bound-regex","new":"new-bound-regex",
            "title":"Demo Terminal - XAUUSD"})
        receipt=box.findChild(QLabel,"windowBindingResultLabel").text()
        for part in ("已更改完成","old-bound-regex","new-bound-regex","Demo Terminal"):
            self.assertIn(part,receipt)
        self.assertIn("\n",receipt)
        self.assertTrue(box.findChild(QPushButton,"windowBindingChangeButton").isEnabled())
        box.close()

    def test_binding_result_actions_match_for_both_internal_and_external(self):
        # One shared dialog implementation serves both roles. After a
        # successful capture, the actions become retry and confirm.
        for platform,role in (("cTrader","internal"),("MT5","external")):
            with self.subTest(platform=platform,role=role):
                if role=="internal":
                    self.w.internal_platform.setCurrentText(platform)
                else:
                    self.w.external_platform.setCurrentText(platform)
                self.w._save_bound_window(platform,role,"old-rule")
                self.w.bind_role_window(role)
                panel=self.w._window_binding_dialog
                self.w._on_window_binding_result({
                    "role":role,"platform":platform,"ok":True,
                    "old":"old-rule","new":"new-rule",
                    "title":f"{platform} Demo Terminal",
                })
                retry=panel.findChild(QPushButton,"windowBindingChangeButton")
                confirm=panel.findChild(QPushButton,"windowBindingConfirmButton")
                self.assertEqual(retry.text(),"重新綁定")
                self.assertEqual(confirm.text(),"確認")
                self.assertEqual(panel.property("boundPattern"),"new-rule")
                self.assertTrue(panel.isVisible())
                confirm.click()
                self.assertFalse(panel.isVisible())

    def test_failed_capture_offers_retry_and_confirm_without_overwriting(self):
        self.w._save_bound_window("MT5","external","old-rule")
        self.w.bind_role_window("external")
        panel=self.w._window_binding_dialog
        self.w._on_window_binding_result({
            "role":"external","platform":"MT5","ok":False,
            "old":"old-rule","message":"沒有找到視窗",
        })
        self.assertEqual(
            panel.findChild(QPushButton,"windowBindingChangeButton").text(),
            "重新綁定",
        )
        self.assertEqual(
            panel.findChild(QPushButton,"windowBindingConfirmButton").text(),
            "確認",
        )
        self.assertEqual(panel.property("boundPattern"),"old-rule")
        panel.findChild(QPushButton,"windowBindingConfirmButton").click()
        self.assertFalse(panel.isVisible())

    def test_binding_result_is_topmost_and_reopens_if_broker_hides_it(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","old-bound-regex")
        self.w.bind_role_window("external")
        box=self.w._window_binding_dialog
        self.assertFalse(bool(box.windowFlags() & Qt.WindowStaysOnTopHint))
        box.hide()
        self.w._on_window_binding_result({
            "role":"external","platform":"MT5","ok":True,
            "old":"old-bound-regex","new":"new-bound-regex",
            "title":"MT5 Demo Terminal"
        })
        self.qtapp.processEvents()
        self.assertTrue(bool(box.windowFlags() & Qt.WindowStaysOnTopHint))
        self.assertTrue(box.isVisible())
        self.assertIn("完成",box.windowTitle())
        self.assertIn("new-bound-regex",
                      box.findChild(QLabel,"windowBindingResultLabel").text())
        # A repeated capture disables topmost during the 3-second cursor
        # selection; its final receipt must become topmost again.
        with patch.object(self.w.windows,"foreground_top_level_window",
                          side_effect=RuntimeError("模擬擷取失敗")), \
             patch.object(gui.time,"sleep",return_value=None), \
             patch.object(self.w,"_start",side_effect=lambda name,task,**kw:task()), \
             patch.object(self.w,"_wait_for_clicked_window",
                          side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
            box.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
        self.assertTrue(bool(box.windowFlags() & Qt.WindowStaysOnTopHint))
        self.assertIn("未完成",box.windowTitle())
        self.assertIn("未更改",box.findChild(QLabel,"windowBindingResultLabel").text())
        box.close()

    def test_binding_waits_for_a_click_on_another_window(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from trading_helper import mouse_guard
        clicks = iter([False, True, True, False])       # press ... release
        target = SimpleNamespace(handle=901, title="cTrader")
        hints = []
        self.w.signals.operation_hint_text.connect(hints.append)
        with patch.object(gui, "_left_button_down", side_effect=lambda: next(clicks, False)),              patch.object(mouse_guard, "PhysicalMouseGuard", lambda *a, **k: nullcontext()),              patch.object(self.w.windows, "foreground_top_level_window", return_value=target),              patch("trading_helper.gui.process_id_for_window", return_value=123),              patch("trading_helper.gui.os.getpid", return_value=456),              patch.object(gui.time, "sleep", return_value=None):
            self.assertIs(self.w._wait_for_clicked_window("場內", "cTrader"), target)
        self.assertIn("按 ESC 或右鍵取消", hints[-1])

    def test_binding_hides_its_panel_and_cancel_keeps_the_old_binding(self):
        from PySide6.QtWidgets import QLabel
        from trading_helper.windows import EmergencyStopped
        self.w._save_bound_window("MT5","external","saved-rule")
        self.w.bind_role_window("external")
        box=self.w._window_binding_dialog
        seen={}

        def start(name, task, **kw):
            seen.update(kw, visible=box.isVisible())
            task()
        with patch.object(self.w,"_wait_for_clicked_window",side_effect=EmergencyStopped("ESC")),              patch.object(self.w,"_start",side_effect=start):
            box.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
        self.assertFalse(seen["visible"])                 # panel out of the way
        self.assertTrue(seen["hide_during"])              # main window too
        self.assertEqual(self.w.store.data["platforms"]["MT5"]["window_title"]["external"],
                         "saved-rule")
        self.assertIn("已取消，原綁定不變",
                      box.findChild(QLabel,"windowBindingResultLabel").text())
        box.close()

    def test_switching_profile_closes_the_binding_window(self):
        self.w.bind_role_window("external")
        box = self.w._window_binding_dialog
        self.assertTrue(box.isVisible())
        import copy
        profiles = self.w.profiles.data["profiles"]
        profiles["另一個方案"] = copy.deepcopy(profiles[self.w.profiles.active_name])
        with patch.object(self.w, "read_sheet"):
            self.w.switch_profile("另一個方案")
        self.assertFalse(box.isVisible())
        self.assertIsNone(self.w._window_binding_dialog)

    def test_simulated_window_capture_changes_binding_only(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","old-bound-regex")
        self.w.bind_role_window("external")
        box=self.w._window_binding_dialog
        with patch.object(self.w.windows,"foreground_top_level_window",
                          return_value=SimpleNamespace(title="7777 - ICMarkets-Demo: Demo Account")), \
             patch.object(gui.time,"sleep",return_value=None), \
             patch.object(self.w,"_start",side_effect=lambda name,task,**kw:task()), \
             patch.object(self.w,"_wait_for_clicked_window",
                          side_effect=lambda *a:self.w.windows.foreground_top_level_window()), \
             patch.object(gui.QMessageBox,"question") as ask:
            box.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
            ask.assert_not_called()
        self.assertIn(
            "ICMarkets",self.w.store.data["platforms"]["MT5"]["window_title"]["external"]
        )
        self.assertIn(
            "已更改完成",box.findChild(QLabel,"windowBindingResultLabel").text()
        )
        box.close()

    def test_foreground_binding_works_even_when_cursor_is_somewhere_else(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","old-title")
        self.w.bind_role_window("external")
        panel=self.w._window_binding_dialog
        with patch.object(
            self.w.windows,"foreground_top_level_window",
            return_value=SimpleNamespace(
                handle=901,title="424242 - Example-Demo: Demo Account"
            )
        ) as foreground, \
             patch.object(self.w.windows,"window_at_cursor",
                          side_effect=AssertionError("cursor must be ignored")) as cursor, \
             patch("trading_helper.gui.process_id_for_window",
                   side_effect=lambda handle:123 if handle==901 else 456), \
             patch.object(gui.time,"sleep",return_value=None), \
             patch.object(self.w,"_start",
                          side_effect=lambda name,task,**kw:task()), \
             patch.object(self.w,"_wait_for_clicked_window",
                          side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
            panel.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
            foreground.assert_called_once()
            cursor.assert_not_called()
        self.assertIn("Example",self.w.store.data[
            "platforms"]["MT5"]["window_title"]["external"])
        self.assertIn("已更改完成",panel.findChild(
            QLabel,"windowBindingResultLabel").text())
        panel.close()

    def test_binding_rejects_own_gui_even_when_it_is_foreground(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","saved-rule")
        self.w.bind_role_window("external")
        panel=self.w._window_binding_dialog
        with patch.object(
            self.w.windows,"foreground_top_level_window",
            return_value=SimpleNamespace(
                handle=901,title="對沖小幫手"
            )
        ), \
             patch("trading_helper.gui.process_id_for_window",return_value=123), \
             patch("trading_helper.gui.os.getpid",return_value=123), \
             patch.object(gui.time,"sleep",return_value=None), \
             patch.object(self.w,"_start",
                          side_effect=lambda name,task,**kw:task()), \
             patch.object(self.w,"_wait_for_clicked_window",
                          side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
            panel.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
        self.assertEqual(self.w.store.data[
            "platforms"]["MT5"]["window_title"]["external"],"saved-rule")
        self.assertIn("最前景仍是對沖小幫手",
                      panel.findChild(QLabel,"windowBindingResultLabel").text())
        panel.close()

    def test_failed_capture_keeps_existing_binding_and_shows_error_inline(self):
        from PySide6.QtWidgets import QLabel
        self.w._save_bound_window("MT5","external","old-bound-regex")
        self.w.bind_role_window("external")
        box=self.w._window_binding_dialog
        with patch.object(self.w.windows,"foreground_top_level_window",
                          side_effect=RuntimeError("無效視窗")), \
             patch.object(gui.time,"sleep",return_value=None), \
             patch.object(self.w,"_start",side_effect=lambda name,task,**kw:task()), \
             patch.object(self.w,"_wait_for_clicked_window",
                          side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
            box.findChild(QPushButton,"windowBindingChangeButton").click()
            self.qtapp.processEvents()
        self.assertEqual(
            self.w.store.data["platforms"]["MT5"]["window_title"]["external"],
            "old-bound-regex"
        )
        self.assertIn("未更改",box.findChild(QLabel,"windowBindingResultLabel").text())
        box.close()

    def test_ctrader_rebinding_reads_native_account_for_both_roles(self):
        for role in ('internal','external'):
            platform_box=self.w.internal_platform if role=='internal' else self.w.external_platform
            platform_box.setCurrentText('cTrader')
            self.w.bind_role_window(role)
            panel=self.w._window_binding_dialog
            with patch.object(self.w.windows,'foreground_top_level_window',
                              return_value=SimpleNamespace(handle=901,title='cTrader 5.10.22')), \
                 patch.object(self.w.windows,'read_ctrader_account',return_value='222222') as native, \
                 patch.object(gui,'process_id_for_window',return_value=123), \
                 patch.object(gui.time,'sleep',return_value=None), \
                 patch.object(self.w,'_start',side_effect=lambda name,task,**kw:task()), \
                 patch.object(self.w,'_wait_for_clicked_window',
                              side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
                panel.findChild(QPushButton,'windowBindingChangeButton').click()
                self.qtapp.processEvents()
            native.assert_called_once()
            self.assertEqual(self.w.store.data['platforms']['cTrader']['account_number'][role],'222222')
            self.assertIn('已更改完成',panel.findChild(QLabel,'windowBindingResultLabel').text())
            panel.close()

    def test_unreadable_new_ctrader_account_preserves_existing_binding(self):
        self.w.internal_platform.setCurrentText('cTrader')
        self.w._save_bound_window('cTrader','internal','old-cTrader-binding')
        self.w._save_bound_account('cTrader','internal','111111')
        self.w.store.data['platforms']['cTrader']['points'].pop('account_number',None)
        self.w.bind_role_window('internal')
        panel=self.w._window_binding_dialog
        with patch.object(self.w.windows,'foreground_top_level_window',
                          return_value=SimpleNamespace(handle=901,title='cTrader 5.10.22')), \
             patch.object(self.w.windows,'read_ctrader_account',side_effect=gui.AutomationError('unreadable')), \
             patch.object(gui,'process_id_for_window',return_value=123), \
             patch.object(gui.time,'sleep',return_value=None), \
             patch.object(self.w,'_start',side_effect=lambda name,task,**kw:task()), \
                 patch.object(self.w,'_wait_for_clicked_window',
                              side_effect=lambda *a:self.w.windows.foreground_top_level_window()):
            panel.findChild(QPushButton,'windowBindingChangeButton').click()
            self.qtapp.processEvents()
        profile=self.w.store.data['platforms']['cTrader']
        self.assertEqual(profile['window_title']['internal'],'old-cTrader-binding')
        self.assertEqual(profile['account_number']['internal'],'111111')
        self.assertIn('原綁定已保留',panel.findChild(QLabel,'windowBindingResultLabel').text())
        panel.close()

    def test_confirmed_fast_pair_preference_persists_without_repeat_prompt(self):
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            self.w.auto_entry_on_fill_both.setChecked(True)
            self.w.auto_fast_pair.setChecked(True)
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
        self.assertTrue(self.w.store.data["ui"]["auto_fast_pair"])
        self.assertTrue(self.w.profiles.load_profile()["ui"]["auto_fast_pair"])

        with patch("trading_helper.gui.QMessageBox.question") as prompt:
            self.w._apply_profile_ui()
            prompt.assert_not_called()
        self.assertTrue(self.w.auto_entry_on_fill_both.isChecked())
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isChecked())
        self.w.auto_fast_pair.setChecked(False)
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        self.w.save_ui_state()
        self.assertTrue(self.w.profiles.load_profile()["ui"]["auto_fast_pair"])

    def test_old_speed_off_value_cannot_disable_normal_dual_entry(self):
        self.w.store.data["ui"].update(auto_fast_pair=False,auto_entry_on_fill_both=True)
        with patch("trading_helper.gui.QMessageBox.question") as prompt:
            self.w._apply_profile_ui()
            prompt.assert_not_called()
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        self.assertFalse(self.w.auto_fast_pair.isEnabled())
        self.assertTrue(self.w.store.data["ui"]["auto_fast_pair"])

    def test_tradingview_main_badge_follows_saved_points_and_display_switch(self):
        from trading_helper.calibration_status import completion
        targets=gui.CALIBRATION_TARGETS
        def saved():
            return {"x":.4,"y":.5}
        platforms=self.w.store.data["platforms"]
        for plat in ("cTrader","MT5","TradingView"):
            platforms[plat]["points"]={k:saved() for k,_ in targets[plat]}
        platforms["TradingView"]["points"].pop(targets["TradingView"][0][0])
        self.w.switch_workspace("編輯")
        self.w.show_calibration_badges.setChecked(True)
        self.w._refresh_calibration_badges()
        self.qtapp.processEvents()
        dots=self.w._calibration_badge_labels
        tv=dots[self.w.action_buttons["校準 TradingView"]]
        edit=dots[self.w.page_nav["編輯"]]
        if not gui.TRADINGVIEW_ENABLED:
            self.assertTrue(self.w.action_buttons["校準 TradingView"].isHidden())
            return
        self.assertTrue(tv.isVisible())
        self.assertTrue(edit.isVisible())
        self.assertFalse(dots[self.w.action_buttons["校準 cTrader"]].isVisible())
        self.assertFalse(dots[self.w.action_buttons["校準 MT5"]].isVisible())
        self.assertEqual(
            completion(platforms["TradingView"]["points"],
                       [k for k,_ in targets["TradingView"]]),(7,8))
        self.w.show_calibration_badges.setChecked(False)
        self.qtapp.processEvents()
        self.assertFalse(tv.isVisible())
        self.assertFalse(edit.isVisible())

    def test_auto_entry_disarms_sync_and_tv_until_explicitly_enabled_again(self):
        first=self.w.auto_entry_on_fill_both
        third=self.w.auto_draw_tv_after_entry
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            first.setChecked(True)
            self.w.auto_fast_pair.setChecked(True)
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
            third.setChecked(True)
        self.assertTrue(first.isChecked())
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertTrue(third.isChecked())
        first.setChecked(False)
        self.assertFalse(first.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isEnabled())
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        self.assertFalse(third.isEnabled())
        self.assertFalse(any(self.w.store.data["ui"].get(k)
                             for k in (
                                 "auto_entry_on_fill_both",
                                 "auto_sync_sl_tp_after_entry",
                                 "auto_draw_tv_after_entry"
                             )))
        with patch("trading_helper.gui.QMessageBox.question") as prompt:
            third.setChecked(True)
            prompt.assert_not_called()
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(third.isChecked())
        with patch("trading_helper.gui.QMessageBox.question",
                   return_value=QMessageBox.Yes):
            first.setChecked(True)
            self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isEnabled())
            self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
            self.w.auto_sync_sl_tp_after_entry.setChecked(True)
            third.setChecked(True)
        self.assertTrue(first.isChecked())
        self.assertTrue(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertTrue(self.w.auto_fast_pair.isChecked())
        self.assertTrue(third.isChecked())
        self.assertTrue(third.isEnabled())

    def test_invalid_saved_options_are_normalized_on_profile_restore(self):
        ui=self.w.store.data["ui"]
        ui.update({
            "auto_entry_on_fill_both":False,
            "auto_sync_sl_tp_after_entry":True,
            "auto_draw_tv_after_entry":True,
        })
        with patch("trading_helper.gui.QMessageBox.question") as prompt:
            self.w._apply_profile_ui()
            prompt.assert_not_called()
        self.assertFalse(self.w.auto_entry_on_fill_both.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isEnabled())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isChecked())
        self.assertFalse(ui["auto_sync_sl_tp_after_entry"])
        self.assertFalse(ui["auto_draw_tv_after_entry"])
        ui.update({
            "auto_entry_on_fill_both":True,
            "auto_sync_sl_tp_after_entry":False,
            "auto_draw_tv_after_entry":True,
        })
        self.w._apply_profile_ui()
        self.assertTrue(self.w.auto_entry_on_fill_both.isChecked())
        self.assertFalse(self.w.auto_sync_sl_tp_after_entry.isChecked())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isEnabled())
        self.assertFalse(self.w.auto_draw_tv_after_entry.isChecked())
        self.assertFalse(ui["auto_draw_tv_after_entry"])

    def test_manual_buttons_remain_independent_of_auto_preferences(self):
        self.w.switch_workspace("交易")
        names={"manualSyncSlTp":"同步 SL/TP",
               "manualDrawTv":"手動繪製 TV"}
        for object_name,text in names.items():
            btn=self.w.findChild(QPushButton,object_name)
            self.assertIsNotNone(btn)
            self.assertEqual(btn.text(),text)
            if object_name=="manualDrawTv" and not gui.TRADINGVIEW_ENABLED:
                self.assertFalse(btn.isVisible())  # TradingView hidden for now
                continue
            self.assertTrue(btn.isVisible())
            self.assertTrue(btn.isEnabled())
            self.assertIn(btn,self.w._hover_help._details)
        self.assertIn("self.sync_external_sl_tp",
                      inspect.getsource(gui.TradingHelperApp._build))
        self.assertIn("self.draw_tradingview",
                      inspect.getsource(gui.TradingHelperApp._build))

    def test_future_options_never_trigger_trade_actions(self):
        fill_code=inspect.getsource(gui.TradingHelperApp.fill_both)
        task_code=inspect.getsource(gui.TradingHelperApp._fill_both_task)
        for keyword in ("auto_sync_sl_tp_after_entry","auto_draw_tv_after_entry"):
            self.assertNotIn(keyword,fill_code)
            self.assertNotIn(keyword,task_code)
        operations=SimpleNamespace(fill=MagicMock())
        pending=MagicMock()
        fake=SimpleNamespace(
            _entry_sl_ready=lambda:True,
            _require_instruction=lambda:"sample-no-broker",
            automation=operations,
            _auto_entry_after_fill_both_pending=pending,
        )
        gui.TradingHelperApp._fill_both_task(fake,"cTrader","MT5",False)
        self.assertEqual(operations.fill.call_count,2)
        pending.assert_not_called()

    def test_no_missing_manual_entry_price_or_history_access(self):
        self.w.switch_workspace("編輯")
        self.assertFalse(self.w.entry_price_input.isVisible())
        button=self.w.findChild(QPushButton,"applyManualEntryPrice")
        self.assertIsNotNone(button)
        self.assertFalse(button.isVisible())
        self.assertFalse(self.w.entry_price_value.isVisible())
        self.w.switch_workspace("紀錄")
        self.assertFalse(self.w.daily_pnl_history_button.isVisible())
        self.w.record_tabs.setCurrentIndex(1)
        self.assertTrue(self.w.log_text.isVisible())
        self.w.switch_workspace("交易")
        self.assertTrue(self.w.parameter_inputs["internal_entry_price"].isVisible())
        self.assertFalse(self.w.log_text.isVisible())
        self.assertTrue(self.w.recent_status.isVisible())

    def test_no_scroll_and_information_combined(self):
        self.assertEqual(len(self.w.data_labels),11)
        self.assertEqual(len(self.w.parameter_inputs),4)
        from PySide6.QtWidgets import QScrollArea, QGroupBox, QWidget
        self.assertFalse(self.w.trade_page.findChildren(QScrollArea))
        self.assertIsNotNone(self.w.trade_page.findChild(QGroupBox,"dataCard"))
        self.assertIsNotNone(self.w.trade_page.findChild(QWidget,"platformSelectorRow"))
        self.assertIsNotNone(self.w.trade_page.findChild(QWidget,"sheetDataValues"))
        self.assertFalse(self.w.trade_page.findChildren(QGroupBox,"platformCard"))
        self.assertTrue(self.w.profile_combo.isVisible())
        self.assertEqual(self.w.profile_combo.toolTip(),
                         self.w.profile_combo.currentText())
        group=self.w.trade_page.findChild(QGroupBox,"afterEntryCard")
        self.assertIsNotNone(group)
        self.assertTrue(group.isHidden())
        # The manual sync sits right of 「填入兩邊」, before 「兩邊平倉」.
        sync=self.w.findChild(QPushButton,"manualSyncSlTp")
        self.assertTrue(sync.isVisible())
        self.assertTrue(self.w.trade_page.findChild(QGroupBox,"actionsCard").isAncestorOf(sync))
        self.assertFalse(self.w.trade_page.findChild(gui.QWidget,"automationOptionRow").isAncestorOf(sync))
        self.assertIn("同步場外止盈止損",sync.toolTip())

if __name__=="__main__":
    unittest.main()
