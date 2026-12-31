"""指錯地方、貼錯表（2026-12-28）：平倉按鈕指到清單外、網頁版和 MT4、藏起來的欄位、
掛單畫面、貼到別的分頁。一律不按、不存、不寫，並且說怎麼做。離線，不碰任何平台。"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests

from trading_helper import bulk_close_calibration as bulk
from trading_helper import calibration_scan, gui, platform_launch
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, Position
from trading_helper.calibration_scan import Candidate, ScanReport, inspect_all_targets
from trading_helper.demo_broker_port import DemoAccount, DemoUiBrokerPort
from trading_helper.entry_status_report import summarize_interruption_reason
from trading_helper.models import NothingWritten, ValidationError, _decimal, without_commas
from trading_helper.products import apply_sheet_product
from trading_helper.position_calibration import scan_position_grid, select_modify_dialog
from trading_helper.sheets import SheetReader, no_network_text, open_failure_text, plain_sheet_error, plain_sheet_link
from trading_helper.windows import AutomationError, WindowInfo

from test_auto_entry_state_machine import FakeBrokerPort, instruction as entry_instruction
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
                ((62, 800, 3400, 970), (1600, 830), True),                     # a very wide screen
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
    def setUp(self):
        super().setUp()
        # The single close button is hidden since 0.1.121 (its way of being
        # pointed at stays): shown again here as the note in gui.py says.
        row = ("position_close_button", "已進場持倉平倉按鈕")
        for change in (patch.dict(gui.CALIBRATION_TARGETS, {"MT5": [*gui.CALIBRATION_TARGETS["MT5"], row]}),
                       patch.object(gui, "POSITION_GRID_KEYS", (*gui.POSITION_GRID_KEYS, row[0]))):
            change.start()
            self.addCleanup(change.stop)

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
                patch.object(gui, "_platform_process_ids", return_value={77}), \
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
        for title, program, words in (("12345 - MetaTrader 5 Web - Chrome", "chrome.exe", "下載電腦版的 MT5"),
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

    def test_a_copied_tab_with_an_empty_direction_is_written(self):
        """The tab copied for a second account, its direction cleared after
        the close: neither the balance nor LAB's own 多／空 could be written."""
        columns = {**self.CONFIG["columns"], "internal_lot": "E8"}
        labels = {"C3": "場內多空(可改)", "C5": "場內餘額(可改)", "E7": "修改後場內手數(倉位)"}
        for title, cells, direction, fine in (
                ("「主要計算區」的副本", {}, "C4", True), ("Copy of 主要計算區", {}, "C4", True),
                ("帳號二", labels, "C4", True), ("帳號二", {"C5": "餘額"}, "C4", False), ("帳號二", {}, "BUY", True)):
            reader, written = self.reader(title, cells)
            config = {**self.CONFIG, "columns": {**columns, "direction": direction}}
            with self.subTest(title=title, cells=cells, direction=direction):
                if fine:
                    reader.write_field_values(config, {"internal_balance": "50310"})
                else:
                    with self.assertRaisesRegex(ValidationError, "沒有寫入任何數值"):
                        reader.write_field_values(config, {"internal_balance": "50310"})
                self.assertEqual(written, ["C6"] if fine else [])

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


class DecimalCommaTests(WindowCase):
    """「0,40」 is 0.40 where the decimal point is a comma; it was read as 40 lots."""

    def test_only_commas_between_thousands_are_taken_out(self):
        for text, number in (("50,000.00", "50000.00"), ("-1,234.5", "-1234.5"), ("1,234,567", "1234567"),
                             ("~50,310.5", "~50310.5"), ("$50,000.00", "50000.00"), ("=+1,000", "=+1000"),
                             ("0.40", "0.40"), ("", "")):
            self.assertEqual(without_commas(text), number)
        for text in ("0,40", "-6,5", "50,00", "0,400", "50.310,00", "50,0000"):
            self.assertEqual(without_commas(text), text)

    def test_a_lot_with_a_decimal_comma_is_refused(self):
        self.assertEqual(_decimal("0.40", "場內手數"), Decimal("0.40"))
        self.assertEqual(_decimal("1,250.5", "場內手數"), Decimal("1250.5"))
        with self.assertRaisesRegex(ValidationError, "語言代碼"):
            _decimal("0,40", "場內手數")

    def test_such_a_sheet_is_neither_read_nor_written(self):
        from test_sheets_url_gid import SpreadsheetUrlGidTests
        for region, fine in (("de_DE", False), ("vi_VN", False), ("zh_TW", True), ("en_US", True), ("es_MX", True), ("", True)):
            fake, book, tabs = SpreadsheetUrlGidTests._book((7, "主要計算區"))
            tabs[0].spreadsheet = NS(locale=region)
            config = {"spreadsheet_url": "https://docs.google.com/spreadsheets/d/book/edit#gid=7",
                      "service_account_file": "key.json"}
            with self.subTest(region), patch.dict("sys.modules", {"gspread": fake}):
                reader = SheetReader()
                if fine:
                    self.assertIs(reader._open_gspread_worksheet(config), tabs[0])
                else:
                    for _again in range(2):
                        with self.assertRaisesRegex(NothingWritten, "語言代碼"):
                            reader._open_gspread_worksheet(config)

    def test_a_typed_decimal_comma_is_told_and_not_used(self):
        item = NS(expected_sl_points=Decimal("-5"))
        for key, typed in (("expected_sl_combined", "-6,5"), ("internal_balance", "50310,5"),
                           ("internal_entry_price", "4100,3")):
            for entry in self.w.parameter_inputs.values():
                entry.clear()
            self.w.parameter_inputs[key].setText(typed)
            with self.subTest(key), self.assertRaisesRegex(AutomationError, "小數點請打「.」"):
                self.w._instruction_with_parameter_overrides(item)


class NewUserSettingTests(WindowCase):
    def test_a_product_lab_does_not_trade_is_not_taken_for_gold(self):
        values = {"symbol": "GOLD", "point_size": "0.01"}
        for name in ("US100", "比特幣", "BTCUSD", "白銀", "XAGUSD", "EURUSD", "GBP/JPY.r", "原油"):
            with self.subTest(name), self.assertRaisesRegex(ValidationError, "不認得") as caught:
                apply_sheet_product(values, name)
            self.assertIn("NAS100", str(caught.exception))
        for name in ("", "GOLD", "gold", "黃金", "XAUUSD", "XAUUSD.r", "商品", "50000", "Lark 一階"):   # as always
            self.assertIs(apply_sheet_product(values, name), values)
        # Under the sheet's own label every other name is another product.
        label = "標的(歐元英鎊通用)"
        for name in ("Bitcoin", "比特币", "白银", "歐元", "NVDA", "銅", "HK50", "一筆備註"):
            with self.subTest(name), self.assertRaisesRegex(ValidationError, "不認得"):
                apply_sheet_product(values, name, label=label)
        for name in ("XAG/XAU", "SILVER/GOLD", "BTCXAU", "XAUEUR", "XAUUSDT", "GOLDMAN SACHS"):
            with self.subTest(name), self.assertRaisesRegex(ValidationError, "不認得"):
                apply_sheet_product(values, name, label=label)
        for name in ("XAUUSD SILVER", "GOLD SILVER", "Barrick Gold", "XAUUSD/EUR", "GOLD NAS100", "道瓊(XAUUSD)",
                     "XAUUSD 那斯達克", "XAUUSD 歐元", "MGC (XAUUSD)"):
            with self.subTest(name), self.assertRaisesRegex(ValidationError, "不認得"):
                apply_sheet_product(values, name, label=label)
        for name in ("Gold (XAUUSD)", "XAUUSD(GOLD)", "XAU/USD Gold", "OANDA:XAUUSD", "XAUUSD Bybit", "GOLD XAUUSD"):
            self.assertIs(apply_sheet_product(values, name, label=label), values)
        for name in ("", "GOLD", "gold", "黃金", "黄金", "XAUUSD", "XAUUSD.r", "XAUUSD+", "XAU/USD", "XAU", "GOLD#",
                     "黃金 XAUUSD", "黃金(XAUUSD)", "Spot Gold", "Gold Spot"):
            self.assertIs(apply_sheet_product(values, name, label=label), values)
        self.assertEqual(apply_sheet_product(values, "US30", label=label)["symbol"], "US30")
        self.assertEqual(apply_sheet_product(values, "NAS100")["symbol"], "NAS100")

    def test_a_link_of_a_browser_with_several_accounts(self):
        plain = "https://docs.google.com/spreadsheets/d/made-up_1/edit?gid=5#gid=5"
        for link in (plain, plain.replace("spreadsheets/", "spreadsheets/u/1/"),
                     plain.replace("com/", "com/a/school.example/")):
            self.assertEqual(plain_sheet_link(link), plain)
        settings = gui.SettingsDialog(self.w)
        self.addCleanup(settings.deleteLater)
        box = settings.sheet_fields["spreadsheet_url"]
        box.setText(plain.replace("spreadsheets/", "spreadsheets/u/1/"))
        self.assertEqual(box.text(), plain)
        self.assertIn("GID 5", settings.gid_preview.text())

    def test_the_key_file_window_is_chinese_and_can_be_read(self):
        settings = gui.SettingsDialog(self.w)
        dialog, picker = settings._create_service_account_file_dialog()
        for thing in (settings, dialog):
            self.addCleanup(thing.deleteLater)
        self.assertEqual(picker.labelText(gui.QFileDialog.LookIn), "位置：")
        self.assertEqual(picker.labelText(gui.QFileDialog.Reject), "取消")
        self.assertIn("QFileDialog QTreeView", dialog.styleSheet())
        self.assertTrue(picker.sidebarUrls())

    def test_the_line_that_says_where_to_go_is_shown(self):
        said = summarize_interruption_reason("還沒選金鑰檔。\n請到「編輯」選好。", next_step=True)
        self.assertEqual(said, "還沒選金鑰檔。\n請到「編輯」選好。")
        # Where a trade may be open the receipt stays as it was.
        self.assertEqual(summarize_interruption_reason("甲。\n請到「編輯」選好。"), "甲。\n詳細原因見操作記錄。")

    def test_a_side_without_a_platform_needs_no_binding(self):
        self.w.external_platform.setCurrentText(gui.SIDE_OTHER)
        with patch.object(gui.QMessageBox, "information") as told, patch.object(gui.QMessageBox, "warning") as warned:
            self.assertFalse(self.w.bind_role_window("external"))
        self.assertIn("不用綁定", told.call_args.args[2])
        warned.assert_not_called()

    def test_a_refused_write_is_not_called_unconfirmed(self):
        self.w.store.data["sheet"]["spreadsheet_url"] = "x"
        for error, refused in ((NothingWritten("沒有寫入任何數值"), True), (ValidationError("別的"), False)):
            with patch.object(self.w, "_start") as start:
                self.w._write_trade_parameter_values({"internal_balance": "43210"}, "場內餘額", busy=True)
            seen = []
            self.w.signals.sheet_validation.connect(seen.append)
            with patch.object(self.w.reader, "read_field_values", side_effect=error), \
                    self.assertRaises(ValidationError):
                start.call_args.args[1]()
            self.w.signals.sheet_validation.disconnect(seen.append)
            self.assertEqual((self.w._nothing_written, bool(seen)), (refused, not refused))

    def test_mt4_is_told_by_its_program_too(self):
        title = "12345678 - ICMarkets-Demo02 - [EURUSD,H1]"
        for version, mt4 in ((4, True), (5, False), (0, False)):
            with patch.object(platform_launch, "program_name", return_value="terminal.exe"), \
                    patch.object(platform_launch, "program_version", return_value=version):
                self.assertEqual("這是 MT4" in platform_launch.not_the_desktop_program("MT5", 1, title), mt4)
                self.assertEqual("這是 MT4" in platform_launch.not_the_desktop_program(
                    "MT5", 1, "12345678 - Broker-MT4 - Netting - [EURUSD,H1]"), version != 5)
        self.assertGreaterEqual(platform_launch.program_version(sys.executable), 3)
        self.assertEqual(platform_launch.program_name(os.getpid()), Path(sys.executable).name.lower())

    def test_the_balance_is_written_with_another_product_in_the_sheet(self):
        """A gold position closes after 白銀 was written in the sheet: no new
        entry from it, but its result is still written."""
        cells = {"A6": "-120.00", "C4": "多", "C6": "49,500.00", "D1": "標的", "D2": "白銀", "E4": "-5.8",
                 "E6": "-6.50", "E8": "0.40", "F6": "9.10", "G6": "-9.6", "G8": "0.30", "H6": "6.0"}
        rows = [[""] * 10 for _ in range(60)]
        for place, text in cells.items():
            rows[int(place[1:]) - 1][ord(place[0]) - 65] = text
        sheet = self.w.store.data["sheet"]
        sheet.update(mode="service_account", data_layout="cells",
                     spreadsheet_url="https://docs.google.com/spreadsheets/d/x/edit#gid=1")
        with patch.object(self.w.reader, "_fetch_rows", return_value=rows):
            with self.assertRaisesRegex(ValidationError, "不認得"):
                self.w.reader.read(sheet)
            with patch.object(gui.time, "sleep"):
                _row, balance, pnl = self.w._profile_sheet_cash(sheet)
            self.assertEqual((balance, pnl), (Decimal("49500"), Decimal("-120")))
            # The 方案 on the screen: nothing to fill, but its two values are known.
            with patch.object(self.w.reader, "read_a1_values", return_value={}), \
                    patch.object(self.w, "_read_ruler_sheet"), self.assertRaises(ValidationError):
                self.w._read_sheet_task()
            self.qtapp.processEvents()
        self.assertIsNone(self.w.instruction)
        self.assertEqual(self.w._cash_reference_values(), (Decimal("49500"), Decimal("-120")))
        self.w._mark_day("pnl_changed_day")             # (-120 made today, not left from yesterday)
        with patch.object(self.w, "_update_cash_by_itself") as written:
            self.w._write_close_cash(Decimal("50310.25"))
        self.assertEqual(written.call_args.args[0],
                         {"internal_balance": Decimal("50310.25"), "daily_pnl": Decimal("690.25")})

    def test_an_empty_balance_cell_is_not_todays_profit(self):
        self.w.instruction = NS(internal_balance=None, daily_pnl=None, source_row=4)
        self.assertEqual(self.w._resolve_internal_balance_delta_input("~50000"), (Decimal("50000"), Decimal("0")))
        with patch.object(self.w, "_update_cash_by_itself") as written, \
                patch.object(self.w, "_after_close_notice") as told:
            self.w._write_close_cash(Decimal("50310.25"))
        written.assert_not_called()
        self.assertIn("場內餘額是空的", told.call_args.args[1])
        # Another 方案, in the background: nothing is written either.
        seen = []
        self.w.signals.after_close_background.disconnect()
        self.w.signals.after_close_background.connect(seen.append)
        with patch.object(self.w, "_profile_sheet_cash", return_value=(4, None, Decimal("-120"))), \
                patch.object(self.w.reader, "write_field_values") as write, \
                patch.object(self.w, "_read_profile_balance", return_value=Decimal("50310.25")):
            self.w._after_close_background_task("P", {"sheet": {}}, "cTrader", "")
        write.assert_not_called()
        self.assertEqual(seen[0]["kind"], "error")
        self.assertIn("場內餘額是空的", seen[0]["error"])

    def test_a_days_result_that_is_no_number_is_not_written_over(self):
        self.w.signals.after_close_background.disconnect()
        seen = []
        self.w.signals.after_close_background.connect(seen.append)
        for shown, kind in (("載入中...", "error"), ("-120 元", "error"), ("", "done")):
            sent = {}

            def write(_sheet, values, **_kw):
                sent.update(values)
                return {field: field for field in values}

            with self.subTest(shown), \
                    patch.object(self.w, "_profile_sheet_cash", return_value=(4, Decimal("49500"), None)), \
                    patch.object(self.w.reader, "read_field_values",
                                 side_effect=lambda _s, fields, **_k: {f: sent.get(f, shown) for f in fields}), \
                    patch.object(self.w.reader, "write_field_values", side_effect=write), \
                    patch.object(self.w.reader, "read_a1_values", return_value={}), \
                    patch.object(self.w, "_read_profile_balance", return_value=Decimal("50310.25")):
                self.w._after_close_background_task("P", {"sheet": {}}, "cTrader", "")
                self.assertEqual(seen[-1]["kind"], kind, seen[-1])
                self.assertEqual(sent, {} if kind == "error" else
                                 {"internal_balance": "50310.25", "daily_pnl": "810.25"})

    def test_numbers_shown_as_money(self):
        for text, number in (("$49,500.00", "49500"), ("-$120.00", "-120"), ("$-120.00", "-120"), ("US$ 500", "500"),
                             ("($120.00)", "-120"), ("$(1,120.50)", "-1120.50"), ("(120)", "-120")):
            self.assertEqual(Decimal(without_commas(text)), Decimal(number))
            self.assertEqual(gui.decimal_value(text), Decimal(number))
        for text in ("$0,40", "($0,40)", "(120", "50,000 元", "$", "約 $500"):
            self.assertIsNone(gui.decimal_value(text))
        with self.assertRaisesRegex(ValidationError, "單純的數字"):
            _decimal("50,000 元", "場內餘額")

    def test_a_saved_company_link_keeps_its_settings(self):
        name, data = self.w.profiles.active_name, self.w.store.data
        for link in ("https://docs.google.com/a/school.example/spreadsheets/d/madeup/edit#gid=5",
                     "https://docs.google.com/spreadsheets/u/1/d/madeup/edit#gid=5"):
            for pasted in ("", "https://docs.google.com/spreadsheets/d/madeup/edit?gid=5#gid=5"):
                data = self.w.store.data
                data["sheet"].update(spreadsheet_url=link, gid="5")
                gui.set_ctrader_mode_for_profile(data, name, "gooey")
                dialog = gui.SettingsDialog(self.w)
                self.addCleanup(dialog.deleteLater)
                if pasted:
                    dialog.sheet_fields["spreadsheet_url"].setText(pasted)
                dialog.save()
                data = self.w.store.data
                self.assertEqual(data["sheet"]["spreadsheet_url"], link)
                self.assertEqual(gui.ctrader_mode_for_profile(data, name), "gooey")

    def test_thousands_in_the_combined_stop_loss(self):
        self.assertEqual(self.w._parse_expected_sl_combined("-1,234.5 / -1.2"), (Decimal("-1234.5"), Decimal("-1.2")))
        with self.assertRaisesRegex(AutomationError, "不是逗號"):
            self.w._parse_expected_sl_combined("-6,5 / -1.2")

    def test_without_a_sheet_link_no_unconfirmed_update_is_left(self):
        self.w.store.data["sheet"]["spreadsheet_url"] = ""
        with patch.object(self.w, "_start") as start:
            self.w._write_trade_parameter_values({"internal_balance": "43210"}, "場內餘額", busy=True)
        seen = []
        self.w.signals.sheet_validation.connect(seen.append)
        with self.assertRaisesRegex(ValidationError, "尚未填入 Google 試算表網址"):
            start.call_args.args[1]()
        self.assertEqual(seen, [])


class OneSideEntryWordsTests(unittest.TestCase):
    def stopped(self, presses):
        port = NS(click_attempts=0, verify_order_form=lambda *_a, **_k: None)
        with tempfile.TemporaryDirectory() as folder:
            flow = AutoEntryWorkflow(port, AutoEntryJournal(Path(folder) / "j.json"), lambda: None, lambda _t: None)

            def submit(*_a, **_k):
                port.click_attempts += presses
                raise AutomationError("cTrader 帳號欄位不唯一")
            flow._submit_and_confirm = submit
            item = NS(internal=NS(lot=Decimal("0.4"), sl_points=1, tp_points=1), internal_direction="BUY")
            with self.assertRaises(AutomationError) as caught:
                flow.run_single(item, "internal", "cTrader", "p", "u", prepared=dict(
                    account=None, key="k", before=(), symbol="GOLD"))
        return summarize_interruption_reason(str(caught.exception), next_step=True)

    def test_after_the_press_nothing_says_press_again(self):
        said = self.stopped(1)
        self.assertIn("看這筆有沒有成交", said)
        self.assertNotIn("再按一次", said)
        self.assertIn("再按一次", self.stopped(0))      # nothing was pressed: as before


class AfterTheFillWordsTests(unittest.TestCase):
    """The position is open: 「…再按一次」 may not be the last word."""
    LOST = "cTrader 帳號欄位不唯一，無法安全辨識帳戶。"

    def test_one_side_entry_whose_stop_loss_could_not_be_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            port = FakeBrokerPort()
            flow = AutoEntryWorkflow(port, AutoEntryJournal(Path(folder) / "j.json"), lambda: None, lambda _m: None)
            with patch.object(port, "verify_internal_protection", side_effect=AutomationError(self.LOST)), \
                    self.assertRaises(AutomationError) as stopped:
                flow.run_single(entry_instruction(), "internal", "cTrader", "P", "S")
            self.assertEqual(flow.journal.entry(flow.last_key)["status"], "confirmed_internal")
            self.assertEqual(len([e for e in port.events if e[0] == "submit"]), 1)
        shown = summarize_interruption_reason(str(stopped.exception), next_step=True)
        self.assertIn("已經成交（單號 T-internal）", shown)
        self.assertNotIn("再按一次", shown)
        # (this reason has a wording of its own that says 「無法確認成交」)
        shown = summarize_interruption_reason("這筆已經成交（單號 7），請到 cTrader 平台核對止損、止盈，不要再按進場。"
                                              "cTrader 持倉讀取失敗", next_step=True)
        self.assertIn("已經成交（單號 7）", shown)
        self.assertNotIn("無法確認成交", shown)

    def test_the_missing_side_that_was_sent_and_not_read(self):
        for reason in (self.LOST, "MT5 訂單視窗沒有出現。"):
            shown = summarize_interruption_reason(
                f"單邊重進測試在場內階段中斷；不會再次送單。原因：{reason}", next_step=True)
            self.assertIn("先到平台看這筆有沒有成交", shown)
            self.assertNotIn("，再按一次", shown)
        # Nothing was sent: the usual advice stays.
        self.assertIn("再按一次", summarize_interruption_reason(self.LOST, next_step=True))


class PhoneBrowserTests(unittest.TestCase):
    IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15"
    ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"

    def hint(self, agent):
        from PySide6.QtQml import QJSEngine
        from trading_helper import remote_mobile
        lines = [line for line in remote_mobile.JS.splitlines()
                 if line.startswith(("const insideApp=", "const appleDevice=", "const outsideText=", "const whyNoPush="))]
        self.assertEqual(len(lines), 4)
        engine = QJSEngine()
        return engine.evaluate("const navigator={userAgent:%r,platform:'',maxTouchPoints:5};" % agent
                               + "\n".join(lines) + "\nwhyNoPush()").toString()

    def test_each_phone_is_told_its_own_way(self):
        self.assertEqual(self.hint(self.IPHONE + " Version/18.5 Mobile Safari/604.1"),
                         "iPhone 請先加入主畫面，再從圖示開啟以啟用通知。")               # as before
        self.assertIn("改用 Chrome", self.hint("Mozilla/5.0 (Android 15; Mobile) Gecko Firefox/133.0"))
        for agent, browser in ((self.IPHONE + " Safari Line/14.20.0", "Safari"), (self.ANDROID + " Line/14.20.0/IAB", "Chrome")):
            said = self.hint(agent)
            self.assertIn("用預設瀏覽器開啟", said)
            self.assertIn(browser, said)


if __name__ == "__main__":
    unittest.main()
