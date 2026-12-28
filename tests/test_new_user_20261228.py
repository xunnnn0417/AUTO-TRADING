"""全新使用者（2026-12-28）：找不到的欄位要說是哪一個、怎麼做，能自己指的才讓人指；
沒綁定、Google 沒開功能、金鑰失效都要講白話。離線，不碰任何平台。"""
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QPlainTextEdit

from trading_helper import gui
from trading_helper.calibration_scan import Candidate, ORDER_KEYS_NOT_SEEN, ScanReport
from trading_helper.models import ValidationError, _decimal
from trading_helper.sheets import MISSING_SPREADSHEET_URL_MESSAGE, open_failure_text
from trading_helper.windows import AutomationError, WindowController, WindowInfo

MT5_ORDER = tuple((key, label) for key, label in gui.CALIBRATION_TARGETS["MT5"] if key in (
    "lot_input", "bid_price_left", "ask_price_right", "sl_input", "tp_input",
    "order_submit_buy", "order_submit_sell"))


def three_of_seven():
    report = ScanReport("MT5", MT5_ORDER)
    for n, key in enumerate(("lot_input", "sl_input", "tp_input")):
        report.candidates[key] = Candidate(key, (10, 10 + 40 * n, 100, 30 + 40 * n), "UIA Edit")
    for key in ("bid_price_left", "ask_price_right"):
        report.reasons[key] = "目前視窗沒有唯一可辨識的 UIA 目標"
    for key in ("order_submit_buy", "order_submit_sell"):
        report.reasons[key] = ORDER_KEYS_NOT_SEEN
    return report


class ReportWordsTests(unittest.TestCase):
    def test_found_and_missing_come_first_in_the_users_words(self):
        text = three_of_seven().plain_text()
        self.assertIn("找到 3 個：", text)
        self.assertIn("還沒找到 4 個：", text)
        self.assertIn("左側報價 Bid（賣價）", text)
        self.assertIn("市場執行", text)
        for word in ("UIA", "lot_input", "候選", "勾選後"):
            self.assertNotIn(word, text)
        whole = three_of_seven().as_text()
        self.assertTrue(whole.startswith(text))
        self.assertIn("未儲存", whole)

    def test_every_field_of_both_platforms_says_what_to_do(self):
        for platform in ("cTrader", "MT5"):
            for key, label in gui.CALIBRATION_TARGETS[platform]:
                report = ScanReport(platform, ((key, label),), reasons={key: "尚無可靠的 UIA 類型及識別規則；保留手動校準"})
                if not gui.is_bulk_close_key(key) and key != "ask_price":
                    self.assertNotIn("UIA", report.how_to(key), (platform, key))


class PointingByHandTests(unittest.TestCase):
    ORDER = WindowInfo(5, "訂單: XAUUSD, Gold vs US Dollar", 500, 200, 1100, 700)
    MAIN = WindowInfo(4, "12345678 - Example-Demo - [XAUUSD,M5]", 0, 0, 1920, 1030)

    def problem(self, key, window, x, y, kind="", points=None, price=lambda: 1, name=""):
        with patch.object(gui, "windows_scale", return_value=1.25):
            return gui.manual_field_problem(key, window, x, y, kind, name, points or {}, price)

    def test_only_places_that_can_never_send_or_close(self):
        self.assertEqual(set(gui.MANUAL_FIELD_HINTS),
                         {"new_order_button", "trade_tab", "bid_price_left", "ask_price_right"})

    def test_quotes(self):
        self.assertEqual(self.problem("bid_price_left", self.ORDER, 700, 400), "")
        self.assertIn("新訂單", self.problem("bid_price_left", self.MAIN, 700, 400))

        def unreadable(): raise AutomationError("x")
        self.assertIn("讀不到", self.problem("bid_price_left", self.ORDER, 700, 400, price=unreadable))
        ask = {"ask_price_right": {"x_px": 350, "window_width": 600}}
        self.assertEqual(self.problem("bid_price_left", self.ORDER, 700, 400, points=ask), "")
        self.assertIn("弄反", self.problem("bid_price_left", self.ORDER, 900, 400, points=ask))
        bid = {"bid_price_left": {"x_px": 200, "window_width": 600}}
        self.assertIn("弄反", self.problem("ask_price_right", self.ORDER, 600, 400, points=bid))
        self.assertIn("同一個", self.problem("ask_price_right", self.ORDER, 700, 400, points=bid))
        self.assertIn("輸入欄", self.problem("bid_price_left", self.ORDER, 700, 260, "Edit"))

    def test_tab_and_toolbar_never_on_a_position_row_or_the_chart(self):
        for name in ("交易", "Trade"):
            self.assertEqual(self.problem("trade_tab", self.MAIN, 40, 985, "TabItem", name=name), "")
        for x, y, kind, name in ((40, 900, "Pane", ""), (1890, 985, "Pane", ""), (40, 985, "ListItem", ""),
                                 (40, 100, "Button", ""), (900, 960, "Text", "✕"), (900, 960, "Text", ""),
                                 (900, 960, "Text", "交易"), (160, 985, "TabItem", "歷史"), (40, 985, "TabItem", ""),
                                 (40, 985, "TabItem", "交易品種"), (40, 985, "", ""), (40, 1020, "StatusBar", "")):
            self.assertTrue(self.problem("trade_tab", self.MAIN, x, y, kind, name=name), (x, y, kind, name))
        for kind, name in (("Button", "新訂單"), ("MenuItem", "New Order")):
            self.assertEqual(self.problem("new_order_button", self.MAIN, 400, 60, kind, name=name), "")
        for x, y, kind, name in ((60, 140, "Pane", ""), (60, 140, "", ""), (400, 800, "Button", "新訂單"),
                                 (1890, 15, "Button", "關閉"), (300, 60, "Button", "演算法交易"), (30, 40, "MenuItem", "檔案"),
                                 (80, 150, "Button", "SELL"), (400, 60, "Button", "")):
            self.assertTrue(self.problem("new_order_button", self.MAIN, x, y, kind, name=name), (x, y, kind, name))
        self.assertTrue(self.problem("trade_tab", self.ORDER, 520, 690, "TabItem", name="交易"))


class CalibrationPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, points, platform="MT5"):
        parent = QMainWindow()
        parent.store = NS(data={"ui": {"show_calibration_badges": True},
                                "platforms": {platform: {"points": points}}})
        dialog = gui.CalibrationDialog(parent, platform)
        self.addCleanup(parent.close)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog._hover_outline.close)
        return dialog

    def test_red_dot_beside_each_missing_field_and_opens_there(self):
        saved = {"x": .5, "y": .5}
        dialog = self.dialog({"new_order_button": saved, "trade_tab": saved, "lot_input": saved,
                              "sl_input": saved, "tp_input": saved})
        self.assertEqual(dialog._calibration_tabs.currentIndex(), 1)
        shown = {key for key, dot in dialog._field_capture_dots.items() if not dot.isHidden()}
        self.assertTrue({"bid_price_left", "ask_price_right", "order_submit_buy", "order_submit_sell"} <= shown)
        self.assertFalse(shown & {"new_order_button", "trade_tab", "lot_input", "sl_input", "tp_input"})
        by_hand = {key for key in gui.MANUAL_FIELD_HINTS if not dialog._field_capture_buttons[key].isHidden()}
        self.assertEqual(by_hand, {"bid_price_left", "ask_price_right"})
        self.assertNotIn("order_submit_buy", dialog._field_capture_buttons)

    def test_a_fresh_page_searches_first(self):
        dialog = self.dialog({})
        self.assertEqual(dialog._calibration_tabs.currentIndex(), 0)
        self.assertTrue(all(dialog._field_capture_buttons[key].isHidden() for key in gui.MANUAL_FIELD_HINTS))

    def test_escape_while_the_number_is_read_saves_nothing(self):
        for escape in (True, False):
            dialog = self.dialog({"lot_input": {"x": .5, "y": .5}})
            app = dialog.app
            app.operation_hint = QLabel(app)
            app._hide_for_operation = app._restore_after_operation = app.set_operation_hint_text = Mock()
            app.log = app.save_config = Mock()
            app.automation = NS(config=None)
            app.store.save = Mock()
            app.profiles = NS(active_name="x", sync_calibration_point=Mock(), load_profile=lambda: app.store.data)

            def read(_window, _point):
                if escape:
                    dialog._calibration_abort.event.set()
                return 4100
            app.windows = NS(window_at_cursor=lambda: PointingByHandTests.ORDER, cursor_position=lambda: (700, 400),
                             relative_point=lambda *_args: {"x": .2, "y": .3, "x_px": 200, "y_px": 200}, read_number=read)
            dialog.radios["bid_price_left"].setChecked(True)
            with patch.object(gui.threading, "Thread") as thread:
                dialog.capture()
            with patch.object(gui, "capture_over_wrong_program", return_value=""), \
                    patch.object(gui, "_bound_broker_main", side_effect=AutomationError("none")), \
                    patch.object(gui, "hover_snapshot", side_effect=OSError), \
                    patch.object(gui, "process_id_for_window", return_value=1), \
                    patch("trading_helper.mouse_guard.PhysicalMouseGuard"), \
                    patch.object(type(dialog._calibration_abort.event), "wait", return_value=False), \
                    patch.object(gui.QMessageBox, "warning"):
                thread.call_args.kwargs["target"]()
            saved = "bid_price_left" in app.store.data["platforms"]["MT5"]["points"]
            with self.subTest(escape=escape):
                self.assertEqual(saved, not escape)
                self.assertEqual(app.profiles.sync_calibration_point.called, not escape)

    def test_result_window_fits_a_low_screen(self):
        dialog, seen = self.dialog({}), []
        with patch.object(gui.ThemedDialog, "exec", lambda details: seen.append(details.property("fitHeight"))):
            dialog._finish_inventory(three_of_seven())
        self.assertEqual(seen, [700])

    def test_result_window_names_the_way_out(self):
        dialog = self.dialog({})
        seen = {}

        def look(details):
            seen["hint"] = [label.text() for label in details.findChildren(QLabel, "calibrationByHandHint")]
            seen["text"] = details.findChild(QPlainTextEdit).toPlainText()
        with patch.object(gui.ThemedDialog, "exec", look):
            dialog._finish_inventory(three_of_seven())
        self.assertIn("手動擷取", seen["hint"][0])
        self.assertIn("左側報價 Bid", seen["hint"][0])
        self.assertNotIn("送單鍵", seen["hint"][0])
        self.assertIn("還沒找到 4 個", seen["text"])
        self.assertFalse(dialog._field_capture_buttons["bid_price_left"].isHidden())


class PlainMessagesTests(unittest.TestCase):
    def test_calibrating_before_binding_says_not_bound(self):
        class Finder(WindowController):
            def __init__(self): pass
            def find_broker_main_for_display(self, *a, **k): raise AutomationError("找不到綁定的平台視窗")
        for bound, words in ((False, "還沒綁定"), (True, "找不到綁定的平台視窗")):
            app = NS(store=NS(data={"platforms": {"MT5": {"window_title": {"internal": "MetaTrader"}}}}),
                     windows=Finder(), _window_role_is_bound=lambda platform, role: bound)
            with self.assertRaisesRegex(AutomationError, words):
                gui._bound_broker_main(app, "MT5", "internal", display_only=True)

    def test_google_reasons(self):
        off = PermissionError()
        off.__cause__ = RuntimeError("APIError: [403]: Google Sheets API has not been used in project 1 before or it is disabled.")
        self.assertIn("第 2 步", open_failure_text(off))
        self.assertIn("分享", open_failure_text(PermissionError()))
        self.assertIn("金鑰已經不能用", open_failure_text(RuntimeError("('invalid_grant: Invalid JWT Signature.', {})")))
        self.assertIn("時間不對", open_failure_text(RuntimeError(
            "('invalid_grant: Invalid JWT: Token must be a short-lived token (60 minutes) and in a reasonable timeframe. "
            "Check your iat and exp values in the JWT claim.', {})")))
        self.assertIn("一步一步教我設定", MISSING_SPREADSHEET_URL_MESSAGE)

    def test_a_word_in_a_number_cell_is_shown(self):
        with self.assertRaisesRegex(ValidationError, "場內手數 必須是數字（現在是「abc」）"):
            _decimal("abc", "場內手數")
        with self.assertRaisesRegex(ValidationError, "現在是空的"):
            _decimal("", "場內手數")


if __name__ == "__main__":
    unittest.main()
