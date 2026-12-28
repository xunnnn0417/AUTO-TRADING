"""指錯地方、貼錯表（2026-12-28）：平倉按鈕指到清單外、網頁版和 MT4、藏起來的欄位、
掛單畫面、貼到別的分頁。一律不按、不存、不寫，並且說怎麼做。離線，不碰任何平台。"""
import os
import unittest
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests

from trading_helper import bulk_close_calibration as bulk
from trading_helper import calibration_scan, gui, platform_launch
from trading_helper.auto_entry import Position
from trading_helper.calibration_scan import Candidate, ScanReport, inspect_all_targets
from trading_helper.demo_broker_port import DemoAccount, DemoUiBrokerPort
from trading_helper.models import ValidationError, _decimal
from trading_helper.position_calibration import scan_position_grid, select_modify_dialog
from trading_helper.sheets import SheetReader, no_network_text, open_failure_text, plain_sheet_error
from trading_helper.windows import AutomationError, WindowInfo

from test_position_calibration_live_structure import Node
from test_wrong_use_20261225 import WindowCase

LIST = (30, 800, 1930, 970)       # a position list on the screen


class CloseButtonPlaceTests(unittest.TestCase):
    POSITION = Position("123456", "11111111", "cTrader", "XAUUSD", "BUY", Decimal("0.1"), Decimal("4000"))

    def test_only_the_right_side_of_the_list(self):
        for rect, place, fine in (
                (LIST, (1905, 830), True), (LIST, (1950, 830), True),          # the last column, a little past it
                (LIST, (960, 300), False), (LIST, (400, 70), False),           # the chart's Buy, 「新訂單」
                (LIST, (100, 830), False), (LIST, (1905, 990), False),
                ((), (1905, 830), False),                                      # MT5 on another tab
                (None, (960, 300), True)):                                     # cannot be told: as before
            for platform in ("cTrader", "MT5"):
                with self.subTest(rect=rect, place=place, platform=platform), \
                        patch.object(bulk, "position_list_rect", return_value=rect):
                    self.assertEqual(bulk.close_button_problem(1, platform, *place) == "", fine)

    def close(self, place):
        automation = MagicMock()
        automation.windows.screen_point.return_value = place
        port = DemoUiBrokerPort(automation, lambda _text: None)
        account = DemoAccount("cTrader", "11111111", "", None, True)
        port.inspect_account = lambda platform, role: port._bind_verified_account(platform, role, account)
        port.snapshot_positions = Mock(side_effect=[(self.POSITION,), ()])
        port._bound = Mock(return_value=({"points": {"position_close_button": {"x_px": 1, "y_px": 1}}},
                                         NS(handle=5, title="cTrader")))
        with patch.object(bulk, "position_list_rect", return_value=LIST):
            try:
                port.close_position_once(self.POSITION, "internal")
                return automation.windows, ""
            except AutomationError as exc:
                return automation.windows, str(exc)

    def test_a_place_outside_the_list_is_never_pressed(self):
        windows, said = self.close((960, 300))
        windows.click.assert_not_called()
        for words in ("沒有按平倉", "自己到 cTrader 平倉", "重新校準"):
            self.assertIn(words, said)

    def test_the_right_place_is_pressed_once(self):
        windows, said = self.close((1905, 830))
        self.assertEqual(said, "")
        windows.click.assert_called_once()


class CaptureTests(WindowCase):
    def capture(self, title, *, program="", at=(960, 300), key="position_close_button", platform="MT5"):
        active = WindowInfo(9, title, 0, 0, 1938, 1038)
        dialog = gui.CalibrationDialog(self.w, platform)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog._hover_outline.close)
        for index, keys in enumerate(dialog._stage_keys):
            if key in keys:
                dialog._calibration_tabs.setCurrentIndex(index)
        dialog.radios[key].setChecked(True)
        self.w._hide_for_operation = self.w._restore_after_operation = Mock()
        before = dict(self.w.store.data["platforms"][platform].get("points", {}))
        with patch.object(gui.threading, "Thread") as thread:
            dialog.capture()
        ended = []
        dialog.capture_finished.connect(ended.append)
        with patch.object(self.w.windows, "window_at_cursor", return_value=active), \
                patch.object(self.w.windows, "cursor_position", return_value=at), \
                patch.object(self.w.windows, "relative_point", return_value={"x": .5, "y": .5, "x_px": 9, "y_px": 9}), \
                patch.object(gui, "process_id_for_window", return_value=77), \
                patch.object(platform_launch, "program_name", return_value=program), \
                patch.object(platform_launch, "opened_as_admin", return_value=False), \
                patch.object(bulk, "position_list_rect", return_value=LIST), \
                patch.object(gui, "hover_snapshot", side_effect=OSError), \
                patch("trading_helper.mouse_guard.PhysicalMouseGuard"), \
                patch.object(type(dialog._calibration_abort.event), "wait", return_value=False), \
                patch.object(gui.QMessageBox, "warning"):
            thread.call_args.kwargs["target"]()
        after = self.w.store.data["platforms"][platform].get("points", {})
        return str((ended or [{}])[0].get("error", "")), key in after and after.get(key) != before.get(key)

    def test_a_close_button_on_the_chart_is_not_saved(self):
        said, saved = self.capture("12345 - Demo: XAUUSD")
        self.assertFalse(saved)
        self.assertIn("不在持倉清單的右邊", said)
        self.assertIn("沒有儲存", said)
        self.assertEqual(self.capture("12345 - Demo: XAUUSD", at=(1905, 830)), ("", True))

    def test_the_web_version_mt4_and_a_folder_are_not_saved(self):
        for title, program, words in (("MetaTrader 5 Web - Google Chrome", "chrome.exe", "網頁版"),
                                      ("12345 - Demo - MetaTrader 4", "terminal.exe", "MT4"),
                                      ("MetaTrader 5 - 檔案總管", "explorer.exe", "別的程式")):
            with self.subTest(title):
                said, saved = self.capture(title, program=program, at=(1905, 830))
                self.assertFalse(saved)
                self.assertIn(words, said)


class BindingTests(WindowCase):
    def bind(self, title, program):
        self.w.external_platform.setCurrentText("MT5")
        before = dict(self.w.store.data["platforms"]["MT5"]["window_title"])
        told = []
        self.w.signals.window_binding_result.connect(told.append)
        with patch.object(self.w, "_wait_for_clicked_window", return_value=WindowInfo(77, title, 0, 0, 900, 800)), \
                patch.object(gui, "process_id_for_window", return_value=4321), \
                patch.object(platform_launch, "program_name", return_value=program), \
                patch.object(platform_launch, "opened_as_admin", return_value=False), \
                patch.object(self.w, "_start", side_effect=lambda _name, task, **_k: task()):
            self.w.bind_role_window("external")
            self.addCleanup(self.w._window_binding_dialog.close)
            self.w._window_binding_dialog.findChild(gui.QPushButton, "windowBindingChangeButton").click()
        return told[0], self.w.store.data["platforms"]["MT5"]["window_title"] == before

    def test_only_the_desktop_program_is_bound(self):
        for title, program, words in (("12345 - Demo: XAUUSD - Chrome", "chrome.exe", "下載電腦版的 MT5"),
                                      ("12345 - Demo - MetaTrader 4", "terminal.exe", "只能用 MT5")):
            with self.subTest(title):
                told, kept = self.bind(title, program)
                self.assertFalse(told["ok"])
                self.assertIn(words, told["message"])
                self.assertIn("原綁定不變", told["message"])
                self.assertTrue(kept)

    def test_never_bound_says_what_to_do(self):
        with patch.object(self.w, "_launch_jobs", return_value=([], ["預設方案 場內"])), \
                patch.object(self.w, "_show_platform_launch_note") as note:
            self.w._open_platform_names(["預設方案"])
        self.assertIn("自己打開平台、登入帳號", note.call_args.args[0])


class ListColumnTests(unittest.TestCase):
    KEYS = tuple((key, key) for key in ("positions_entry_price", "position_order_lot", "position_order_row"))

    def scan(self, columns, rows=2):
        view = Node("SysListView32", "10328", rect=(27, 816, 1920, 963))
        view.item_count = lambda: rows
        view.columns = lambda: columns
        view.get_item = lambda i, j: Node("ListItem", name="", rect=(j * 180, 25 + i * 25, (j + 1) * 180, 50 + i * 25))
        root = Node("Window")
        root.children = [view]
        with patch("pywinauto.Desktop") as desktop:
            desktop.return_value.window.return_value = root
            return scan_position_grid(99, "MT5", self.KEYS)

    def left(self, report, key):
        return (report.candidates[key].rect[0] - 27) // 180

    def test_a_hidden_column_does_not_move_the_boxes(self):
        whole = self.scan([{"subitem": number} for number in (0, 1, 3, 4, 5, 6, 7, 8, 9, 12)])
        self.assertEqual([self.left(whole, key) for key, _ in self.KEYS], [5, 4, 6])
        no_time = self.scan([{"subitem": number} for number in (0, 1, 4, 5, 6, 7, 8, 9, 12)])
        self.assertEqual([self.left(no_time, key) for key, _ in self.KEYS], [4, 3, 5])

    def test_a_field_that_is_hidden_says_how_to_show_it(self):
        report = self.scan([{"subitem": number} for number in (0, 1, 3, 4, 5, 6, 8, 9, 12)])     # no 止損
        self.assertNotIn("position_order_row", report.candidates)
        self.assertIn("欄位（Columns）", report.reasons["position_order_row"])

    def test_two_modify_windows_are_counted(self):
        main = NS(handle=2, title="cTrader 5.10.20")
        opened = [NS(handle=n, title="Modify order or position - cTrader") for n in (3, 4)]
        count = []
        self.assertIsNone(select_modify_dialog(main, [main, *opened], "cTrader", lambda _h: 9, count=count))
        self.assertEqual(count, [2])


class PendingOrderWindowTests(unittest.TestCase):
    """The 「掛單」 page of MT5's order window has other places for the boxes."""
    FIELDS = ("lot_input", "sl_input", "tp_input")

    def scan(self, keys_seen):
        targets = tuple((key, key) for key in (*self.FIELDS, "order_submit_buy", "order_submit_sell"))
        report = ScanReport("MT5", targets)
        for number, key in enumerate((*self.FIELDS, *keys_seen)):
            report.candidates[key] = Candidate(key, (10, 40 * number, 90, 40 * number + 20), "")
        element = NS(rectangle=NS(left=0, top=0, right=700, bottom=500), name="Order", automation_id="",
                     control_type="Window", enabled=True, visible=True, children=lambda: [], process_id=1)
        with patch("pywinauto.Desktop") as desktop, patch.object(calibration_scan, "match_all", return_value=report), \
                patch("ctypes.windll.user32.IsIconic", return_value=0):
            desktop.return_value.window.return_value = NS(element_info=element, window_text=lambda: "x")
            return inspect_all_targets(5, "MT5", targets, scan_related=False)

    def test_nothing_is_offered_without_the_two_market_keys(self):
        report = self.scan(())
        self.assertFalse(set(self.FIELDS) & set(report.candidates))
        self.assertIn("市場執行", report.reasons["sl_input"])

    def test_the_market_page_is_as_before(self):
        report = self.scan(("order_submit_buy", "order_submit_sell"))
        self.assertTrue(set(self.FIELDS) <= set(report.candidates))


class FillOnlyTests(WindowCase):
    def test_the_product_is_read_again_when_he_presses_buy_himself(self):
        seen = {("cTrader", "internal"): (1, "GOLD")}
        for auto, kept in ((False, False), (True, True)):
            self.w.automation = NS(product_seen=dict(seen))
            with patch.object(self.w, "_entry_sl_ready", return_value=True), \
                    patch.object(self.w, "_require_instruction", return_value=NS(symbol="GOLD")), \
                    patch.object(self.w, "_preflight_duplicate_entry", side_effect=RuntimeError("far enough")):
                try:
                    self.w._fill_both_task("cTrader", "MT5", auto)
                except Exception:
                    pass
            with self.subTest(auto=auto):
                self.assertEqual(self.w.automation.product_seen == seen, kept)


class OtherSheetTests(unittest.TestCase):
    CONFIG = {"mode": "service_account", "data_layout": "cells", "spreadsheet_url": "x",
              "columns": {"direction": "C4", "internal_balance": "C6", "daily_pnl": "A6", "internal_entry_price": "D6"}}

    def reader(self, title, cells):
        written = []
        tab = NS(title=title, batch_get=lambda refs: [[[cells[ref]]] if ref in cells else [] for ref in refs],
                 batch_update=lambda data, **_k: written.extend(row["range"] for row in data))
        reader = SheetReader()
        reader._open_gspread_worksheet = lambda _config: tab
        return reader, written

    def writers(self, reader):
        return (lambda: reader.write_field_values(self.CONFIG, {"internal_balance": "50310", "daily_pnl": "0"}),
                lambda: reader.write_value(self.CONFIG, "internal_entry_price", "4100"),
                lambda: reader.write_a1_values(self.CONFIG, {"E6": "-6"}))

    def test_nothing_is_written_into_a_tab_without_a_direction(self):
        for title, cells in (("備註", {"C4": "出金紀錄"}), ("工作表1", {}), ("家庭記帳", {"C4": "1200", "C6": "晚餐"})):
            reader, written = self.reader(title, cells)
            for write in self.writers(reader):
                with self.subTest(title), self.assertRaisesRegex(ValidationError, "沒有寫入任何數值") as caught:
                    write()
                self.assertIn(title, str(caught.exception))
                self.assertIn("編輯 → 試算表設定", str(caught.exception))
            self.assertEqual(written, [])

    def test_a_trade_sheet_is_written_as_before(self):
        # his own tab whatever stands in 方向; a tab of another name with one
        for title, cells in (("主要計算區", {}), ("主要計算區", {"C4": "#REF!"}), ("My trades", {"C4": "多"}),
                             ("My trades", {"C4": "sell"})):
            reader, written = self.reader(title, cells)
            for write in self.writers(reader):
                write()
            with self.subTest(title=title, cells=cells):
                self.assertEqual(sorted(written), ["A6", "C6", "D6", "E6"])

    def test_the_words_when_google_is_not_reached(self):
        offline = requests.exceptions.ConnectionError("HTTPSConnectionPool(host='x', port=443): Max retries exceeded")
        for error, words in ((offline, "確認網路"),
                             (requests.exceptions.ProxyError("Cannot connect to proxy"), "代理伺服器"),
                             (requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED"), "時間")):
            self.assertIn(words, plain_sheet_error(error))
            self.assertIn(words, open_failure_text(error))
        # A platform that did not answer in time is not 「連不上 Google」.
        self.assertEqual(plain_sheet_error(TimeoutError("window")), "window")
        self.assertEqual(no_network_text(AutomationError("x")), "")

    def test_the_words_for_a_locked_cell_an_excel_file_and_a_broken_key(self):
        self.assertIn("保護工作表和範圍", plain_sheet_error(RuntimeError(
            "APIError: [400]: You are trying to edit a protected cell or object.")))
        self.assertIn("儲存為 Google 試算表", open_failure_text(RuntimeError(
            "APIError: [400]: This operation is not supported for this document")))
        self.assertIn("金鑰檔的內容不對", open_failure_text(ValueError("Unable to load PEM file. MalformedFraming")))

    def test_a_broken_formula_says_so(self):
        with self.assertRaisesRegex(ValidationError, "公式壞了"):
            _decimal("#REF!", "場內手數")
        with self.assertRaisesRegex(ValidationError, "還在計算"):
            _decimal("載入中...", "場內手數")


if __name__ == "__main__":
    unittest.main()
