"""別人的電腦（2026-12-28）：不同螢幕大小、縮放、第二個螢幕，別家券商的商品代碼、
伺服器名稱和視窗標題，cTrader 的時區、單位和欄位。全部離線，不碰任何平台。"""
import re
import unittest
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import demo_broker_port as port_module, windows as windows_module
from trading_helper.auto_entry import DemoAccount, canonical_symbol, same_symbol
from trading_helper.automation import _mt5_symbol_candidates
from trading_helper.demo_broker_port import DemoUiBrokerPort, WrongProductError
from trading_helper.margin_check import day_high_name_ok
from trading_helper.products import gold_code, gold_name
from trading_helper.uia_inventory import QUANTITY_UNIT_ID, SYMBOL_DESCRIPTION_ID
from trading_helper.windows import (
    CTRADER_MAIN_TITLE, AutomationError, WindowController, WindowInfo, mt5_title_account, screen_photo,
)

GOLD = "Gold vs US Dollar"


class Text:
    def __init__(self, text, left, top, aid=SYMBOL_DESCRIPTION_ID, visible=True):
        self.element_info = NS(control_type="Text", automation_id=aid)
        self.text, self.visible = text, visible
        self.box = NS(left=left, top=top, right=left + 200, bottom=top + 16)

    def is_visible(self): return self.visible
    def window_text(self): return self.text
    def rectangle(self): return self.box


def checked(controls, window, scale, symbol="GOLD"):
    port = DemoUiBrokerPort(NS(), lambda text: None)
    port.set_expected_symbol(symbol)
    with patch.object(port_module, "windows_scale", return_value=scale):
        port._verify_instrument("cTrader", "internal", window, _controls=controls)


class OrderPanelPlaceTests(unittest.TestCase):
    """Measured on the owner's: window (-9,-9,1929,1029) at 125 %, name at (1494,180)."""

    def panel(self, width, height, scale, x=0, y=0, down=0, wider=0):
        k, edge = scale / 1.25, round(9 * scale / 1.25)
        window = WindowInfo(1, "cTrader 5.12.11", x - edge, y - edge, x + width + edge, y + height - 40 + edge)
        return window, round(window.right - (435 + wider) * k), round(window.top + (189 + down) * k)

    SCREENS = [(1920, 1080), (1366, 768), (1280, 720), (1536, 864), (1600, 900), (2560, 1440),
               (2560, 1600), (2880, 1800), (3840, 2160)]

    def test_gold_is_seen_on_every_screen_scaling_and_monitor(self):
        for width, height in self.SCREENS:
            for scale in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5):
                for x, y in ((0, 0), (-width, 0), (1920, 0), (0, -height), (0, 1080)):
                    with self.subTest(width=width, scale=scale, x=x, y=y):
                        window, left, top = self.panel(width, height, scale, x, y)
                        checked([Text(GOLD, left, top)], window, scale)

    def test_scrolled_panel_and_another_product_still_stop(self):
        for width, height in self.SCREENS:
            for scale in (1.0, 1.25, 2.0):
                for down in (-114, 120):
                    window, left, top = self.panel(width, height, scale, down=down)
                    with self.subTest(width=width, scale=scale, down=down), \
                            self.assertRaisesRegex(AutomationError, "捲"):
                        checked([Text(GOLD, left, top)], window, scale)
                window, left, top = self.panel(width, height, scale)
                with self.assertRaisesRegex(AutomationError, "現在顯示「Silver vs US Dollar」"):
                    checked([Text("Silver vs US Dollar", left, top)], window, scale)
                with self.assertRaises(AutomationError):       # two panels: never guess
                    checked([Text(GOLD, left, top), Text(GOLD, left + 5, top + 5)], window, scale)
                with self.assertRaises(AutomationError):       # the left half is no order panel
                    checked([Text(GOLD, window.left + 40, top)], window, scale)

    def test_wider_panel_counts_only_when_the_usual_column_is_empty(self):
        window, left, top = self.panel(1920, 1080, 1.25, wider=200)
        checked([Text(GOLD, left, top)], window, 1.25)
        with self.assertRaises(AutomationError):
            checked([Text(GOLD, left, top), Text("Silver vs US Dollar", left + 200, top)], window, 1.25)

    def test_a_name_scrolled_out_of_sight_is_not_replaced_by_another_box(self):
        window, left, top = self.panel(1920, 1080, 1.25)
        elsewhere = Text(GOLD, 1000, 200)
        checked([elsewhere], window, 1.25)
        with self.assertRaises(AutomationError):
            checked([Text("Silver vs US Dollar", left, top - 140, visible=False), elsewhere], window, 1.25)
        no_place = Text("Silver vs US Dollar", 0, 0, visible=False)
        no_place.box = NS(left=0, top=0, right=0, bottom=0)
        with self.assertRaises(AutomationError):
            checked([no_place, elsewhere], window, 1.25)
        checked([no_place, Text(GOLD, left, top)], window, 1.25)

    def test_the_usual_name_wins_over_another_spelling_beside_it(self):
        window, left, top = self.panel(1920, 1080, 1.25)
        checked([Text(GOLD, left, top), Text("Gold Spot", left + 200, top)], window, 1.25)
        with self.assertRaises(WrongProductError):
            checked([Text(GOLD, left, top), Text(GOLD, left + 200, top)], window, 1.25)

    def test_owner_window_keeps_exactly_the_old_limits(self):
        with patch.object(port_module, "windows_scale", return_value=1.25):
            self.assertEqual(DemoUiBrokerPort._panel_name_area(WindowInfo(1, "", -9, -9, 1929, 1029)),
                             (1400, 960, 145, 280))
        self.assertEqual(DemoUiBrokerPort._panel_name_area(NS(handle=1)), (1400, 1400, 145, 280))


class UnitTests(unittest.TestCase):
    def test_anything_but_lots_stops_before_typing_or_sending(self):
        window = WindowInfo(1, "", -9, -9, 1929, 1029)
        name = Text(GOLD, 1494, 180)
        for unit in ("Lots", "Lot", "手", ""):
            checked([name, Text(unit, 1700, 400, QUANTITY_UNIT_ID)], window, 1.25)
        for unit in ("Ounces", "Units", "盎司"):
            with self.subTest(unit=unit), self.assertRaisesRegex(AutomationError, "Lots"):
                checked([name, Text(unit, 1700, 400, QUANTITY_UNIT_ID)], window, 1.25)
        checked([name, Text("Units", 1700, 400, QUANTITY_UNIT_ID, visible=False)], window, 1.25)


class PositionColumnsBeforeAnOrderTests(unittest.TestCase):
    HEADS = ("Symbol", "Quantity", "Direction", "Entry price", "SL", "TP", "Created (UTC+8)")

    def read(self, heads, before_order=True):
        port = DemoUiBrokerPort(MagicMock(), lambda text: None)
        account = DemoAccount("cTrader", "11111111", "", None, True)
        grid = NS(descendants=lambda control_type: (
            [Text(head, 0, 0) for head in heads] if control_type == "HeaderItem" else []))
        with patch.object(port, "_ctrader_grid", return_value=grid), \
                patch.object(port, "_ctrader_rows", return_value=[]), \
                patch.object(port_module.time, "sleep"), \
                patch.object(port_module.time, "monotonic", side_effect=(n / 2 for n in range(1000))):
            port.inspect_account = lambda *_args, **_options: account
            look = port.snapshot_before_order if before_order else port._snapshot_positions_for_fill_confirmation
            return look("cTrader", "internal")

    def test_empty_list_with_every_column_is_no_position(self):
        self.assertEqual(self.read(self.HEADS), ())
        self.assertEqual(self.read(self.HEADS + ("", "Net $")), ())

    def test_a_missing_column_stops_while_nothing_was_sent_yet(self):
        with self.assertRaisesRegex(AutomationError, "quantity.*右鍵"):
            self.read(self.HEADS[:1] + self.HEADS[2:])
        with self.assertRaisesRegex(AutomationError, "English"):
            self.read(("交易品种", "数量", "方向", "建仓价", "止损", "止盈", "已创建 (UTC+8)"))

    def test_no_names_at_all_or_only_looking_is_as_before(self):
        self.assertEqual(self.read(()), ())
        self.assertEqual(self.read(("", "")), ())

    def test_after_an_order_an_empty_list_is_only_not_yet(self):
        # cTrader redraws the list when the fill comes in; stopping here left
        # both sides open, called unconfirmed and without SL/TP.
        self.assertEqual(self.read(self.HEADS[:2], before_order=False), ())
        gone = MagicMock(side_effect=OSError("element not available"))
        port = DemoUiBrokerPort(MagicMock(), lambda text: None)
        port.inspect_account = lambda *_args, **_options: None
        with patch.object(port, "_ctrader_grid", return_value=NS(descendants=gone)), \
                patch.object(port, "_ctrader_rows", return_value=[]):
            self.assertEqual(port._snapshot_positions_for_fill_confirmation("cTrader", "internal"), ())
            gone.assert_not_called()
            self.assertEqual(port.snapshot_before_order("cTrader", "internal"), ())
            gone.assert_called()
        self.assertFalse(port._before_order)


class NamesOfOtherBrokersTests(unittest.TestCase):
    def test_gold_codes_are_one_product_before_and_after_the_order(self):
        accepts = DemoUiBrokerPort.mt5_symbol_matcher("GOLD")
        for code in ("XAUUSD", "XAUUSD+", "XAUUSD.r", "XAUUSD-ECN", "XAUUSD#", "XAUUSD_i", "XAUUSD!",
                     "XAUUSDm", "XAUUSDpro", "GOLD", "GOLD#", "GOLD.r", "GOLDm", "XAU/USD"):
            title = f"訂單: {code}, Gold vs US Dollar"
            with self.subTest(code=code):
                self.assertTrue(accepts(title) and accepts(code))
                self.assertIn(code, _mt5_symbol_candidates(title, "GOLD"))
                self.assertTrue(same_symbol(code, "GOLD"))

    def test_other_gold_products_are_not(self):
        accepts = DemoUiBrokerPort.mt5_symbol_matcher("XAUUSD")
        for code in ("XAUEUR", "XAUUSDc", "XAUUSDT", "GOLDEUR", "GOLDSILVER", "GOLD_Z6", "GOLD.fut", "GOLDmicro",
                     "XAGUSD", "EURUSD", "NAS100"):
            with self.subTest(code=code):
                self.assertFalse(accepts(f"Order: {code}, Gold vs Euro") or gold_code(code))
                self.assertNotEqual(canonical_symbol(code), "XAUUSD")

    def test_unknown_endings_of_xauusd_are_not_gold_once_held(self):
        for code in ("XAUUSD_Z6", "XAUUSD_T", "XAUUSD/EUR", "XAUUSD 24", "XAUUSD_fut"):
            self.assertFalse(gold_code(code) or canonical_symbol(code) == "XAUUSD", code)

    def test_a_code_not_known_after_the_order_stops_before_it(self):
        port = DemoUiBrokerPort(NS(), lambda text: None)
        for symbol, title, stops in (
                ("GOLD", "訂單: XAUUSD+, Gold US Dollar", False), ("GOLD", "訂單: XAUUSDm, Gold", False),
                ("GOLD", "訂單: GOLD, Gold", False), ("GOLD", "Order: XAUUSD_SB, Gold vs US Dollar", True),
                ("GOLD", "Order: XAUUSD/EUR, Gold", True), ("NAS100", "Order: NAS100.r, US Tech", False),
                ("NAS100", "Order: USTEC, US Tech", False), ("NAS100", "Order: NAS100#, US Tech", True)):
            port.set_expected_symbol(symbol)
            with self.subTest(title=title):
                if stops:
                    with self.assertRaisesRegex(WrongProductError, "未送單"):
                        port._stop_if_not_known_after("MT5", NS(title=title))
                else:
                    port._stop_if_not_known_after("MT5", NS(title=title))
                port._stop_if_not_known_after("cTrader", NS(title=title))

    def test_a_share_called_gold_is_not_gold(self):
        accepts = DemoUiBrokerPort.mt5_symbol_matcher("GOLD")
        for title in ("訂單: GOLD, Barrick Gold Corporation", "Order: GOLD.r, Gold Fields Ltd", "Order: GOLD",
                      "訂單: GOLD, Gold Futures"):
            self.assertFalse(accepts(title), title)
        for title in ("訂單: GOLD, Gold vs US Dollar", "Order: GOLD#, Gold Spot", "Order: XAUUSDm, Example words",
                      "GOLD,M5", "GOLD.r,Daily"):
            self.assertTrue(accepts(title), title)

    def test_the_usual_code_is_taken_before_a_chart_called_gold(self):
        for charts, front, shown in (
            ([(1, "GOLD"), (2, "XAUUSD+")], 1, 2), ([(3, "EURUSD"), (1, "GOLD"), (2, "XAUUSD+")], 3, 2),
            ([(1, "GOLD"), (2, "XAUUSDm")], 1, 2), ([(1, "XAUUSDm"), (2, "XAUUSD")], 1, 2), ([(1, "XAUUSD_Z6"), (2, "XAUUSD+")], 1, 2), ([(1, "XAUUSD"), (2, "XAUUSD+")], 2, 2),
            ([(2, "XAUUSD+"), (1, "GOLD")], 2, 2), ([(3, "EURUSD"), (1, "GOLD")], 3, 1), ([(1, "GOLD")], 1, 1),
        ):
            controller, active = WindowController(MagicMock()), [front]

            def send(_handle, message, wparam=0, _lparam=0):
                if message == 0x0222:
                    active[0] = wparam
                return active[0]
            controller._mt5_mdi_client, controller._send_message = (lambda _handle: 1), send
            controller.mt5_charts = lambda _main: charts
            controller.mt5_show_chart(NS(handle=9), DemoUiBrokerPort.mt5_symbol_matcher("GOLD"), "沒有圖表")
            self.assertEqual(active[0], shown, charts)

    def test_every_code_behind_an_accepted_ctrader_name_is_gold_afterwards(self):
        for code in ("XAUUSD", "GOLDUSD", "GOLD/USD", "XAU", "XAU/USD", "SPOTGOLD", "SPOT_GOLD", "GOLDUSD.r", "XAUUSD.r"):
            self.assertTrue(same_symbol(code, "GOLD"), code)
        for code in ("XAUEUR", "GOLD/EUR", "GOLDSILVER", "XAUXAG", "XAUUSDT", "GOLDMAN", "SILVER", "NAS100", "",
                     "XAU/SEK", "XAU/NOK", "XAU/BTC", "GOLD/PLATINUM", "GOLD.NYSE", "GOLD.24", "GOLD_Z6",
                     "XAUUSD_Z6", "XAUUSD_T", "XAUUSD/EUR"):
            self.assertFalse(same_symbol(code, "GOLD"), code)

    def test_ctrader_names_of_gold(self):
        for name in (GOLD, "Gold Spot", "Spot Gold", "XAU/USD", "Gold/US Dollar", "Gold vs. US Dollar"):
            self.assertTrue(gold_name(name) and day_high_name_ok("GOLD", name), name)
        for name in ("Gold vs Euro", "Gold vs Silver", "Gold Futures", "Gold Mini", "Barrick Gold", "", "US Dollar", "Gold", "XAU"):
            self.assertFalse(gold_name(name) or day_high_name_ok("GOLD", name), name)

    def test_mt5_server_with_spaces(self):
        for title, server in (
            ("12345678 - Example-Live: 真實帳戶 - 對沖 - [XAUUSD+,M5]", "Example-Live"),
            ("12345678 - Example-Live 3: Demo Account - Hedge - [XAUUSD,H1]", "Example-Live 3"),
            ("12345678 - Example-Demo - [XAUUSD,H1]", "Example-Demo"),
            ("12345678 - Example Demo 2 - Netting", "Example Demo 2"),
            ("12345678 - Example-Demo [XAUUSD,H1]", "Example-Demo"),
            ("12345678 - Example-Demo", "Example-Demo"),
        ):
            self.assertEqual(mt5_title_account(title), ("12345678", server), title)
        for title in ("訂單: XAUUSD", "", None, "1234 - Example-Demo"):
            self.assertIsNone(mt5_title_account(title), title)

    def test_broker_ctrader_titles(self):
        def main(title): return bool(re.match(CTRADER_MAIN_TITLE, title, re.IGNORECASE))
        for title in ("cTrader 5.12.11", "方案 100k - cTrader 5.12.11", "cTrader 5.12.11 - Default",
                      "IC Markets cTrader 5.12.11", "方案 - Example Broker cTrader 5.12.11"):
            self.assertTrue(main(title), title)
        for title in ("Modify order or position - cTrader", "GooeyTrade cTrader 5.12.11", "cTrader",
                      "About cTrader 5.12.11", "Example - GooeyTrade cTrader 5.12.11"):
            self.assertFalse(main(title), title)

    def test_a_page_about_ctrader_is_no_ctrader(self):
        real = WindowInfo(10, "cTrader 5.12.11", 0, 0, 1920, 1030)
        for title, program, count in (
            ("What's New in cTrader 5.12.11", "ctrader.exe", 1), ("New cTrader 5.12 - YouTube - Google Chrome", "chrome.exe", 1),
            ("cTrader 5.12 - YouTube - Google Chrome", "chrome.exe", 1),
            ("IC Markets cTrader 5.12.11 | Download - Google Chrome", "chrome.exe", 1), ("IC Markets cTrader 5.12.11", "", 1),
            ("IC Markets cTrader 5.12.11", "ctrader.exe", 2),
        ):
            controller = WindowController(MagicMock())
            controller.list_windows = lambda: [WindowInfo(20, title, 0, 0, 900, 700), real]
            controller.window_program = lambda handle: program if handle == 20 else "ctrader.exe"
            with self.subTest(title=title, program=program), patch("trading_helper.fast_cores.platform_window"):
                if count == 1:
                    self.assertEqual(controller.find_broker_main("cTrader", platform="cTrader").handle, 10)
                else:
                    with self.assertRaisesRegex(AutomationError, "2 個"):
                        controller.find_broker_main("cTrader", platform="cTrader")

    def test_prices_with_a_decimal_comma(self):
        for text, value in (("4,101.45", "4101.45"), ("4.101,45", "4101.45"), ("4 101.45", "4101.45"),
                            ("4101,45", "4101.45"), ("1.234.567,8", "1234567.8")):
            self.assertEqual(DemoUiBrokerPort._decimal(text), D(value), text)


class ScreenPhotoTests(unittest.TestCase):
    def photo(self, metrics, *box):
        shot, grab = MagicMock(return_value="main"), MagicMock()
        grab.return_value.convert.return_value = "all"
        with patch.object(windows_module, "user32") as user32, patch("pyautogui.screenshot", shot), \
                patch("PIL.ImageGrab.grab", grab):
            user32.GetSystemMetrics.side_effect = lambda index: metrics[index]
            return screen_photo(*box), shot, grab

    ONE = {0: 1920, 1: 1080, 76: 0, 77: 0, 78: 1920, 79: 1080}
    LEFT = {0: 1920, 1: 1080, 76: -1920, 77: -200, 78: 3840, 79: 1280}

    def test_one_monitor_is_photographed_as_before(self):
        got, shot, grab = self.photo(self.ONE, 500, 300, 150, 70)
        self.assertEqual(got, (500, 300, "main"))
        shot.assert_called_once_with(region=(500, 300, 150, 70))
        got, shot, _ = self.photo(self.ONE, -20, -5, 150, 70)
        self.assertEqual(got, (0, 0, "main"))
        grab.assert_not_called()

    def test_another_monitor_gives_its_own_picture(self):
        got, shot, grab = self.photo(self.LEFT, -700, 300, 150, 70)
        self.assertEqual(got, (-700, 300, "all"))
        shot.assert_not_called()
        grab.assert_called_once_with(bbox=(-700, 300, -550, 370), all_screens=True)
        self.assertEqual(self.photo(self.LEFT, -1990, -260, 150, 70)[0], (-1920, -200, "all"))
        self.assertEqual(self.photo(self.LEFT, 500, 300, 150, 70)[0], (500, 300, "main"))


class LowScreenTests(unittest.TestCase):
    """A laptop at 175 %: 「儲存」 was below the screen's edge."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, room):
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout
        from trading_helper.window_chrome import ThemedDialog

        class Low(ThemedDialog):
            def screen(self): return NS(availableGeometry=lambda: QRect(0, 0, 800, room))

        dialog = Low()
        self.addCleanup(dialog.deleteLater)
        rows = QVBoxLayout(dialog)
        line = QHBoxLayout()
        dialog.number = QSpinBox()
        dialog.number.setValue(15)
        line.addWidget(dialog.number)
        rows.addLayout(line)
        for n in range(20):
            rows.addWidget(QLabel(f"列 {n}"))
        dialog.hidden = QCheckBox("藏著的")
        rows.addWidget(dialog.hidden)
        dialog.hidden.hide()
        dialog.save = QPushButton("儲存")
        rows.addWidget(dialog.save)
        dialog.install_chrome()
        dialog.show()
        self.app.processEvents()
        dialog.fit_screen(dialog.sizeHint().height(), scroll_rows=True)
        self.app.processEvents()
        return dialog

    def test_save_stays_on_the_screen_and_the_rest_scrolls(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        dialog = self.dialog(300)
        self.assertLessEqual(dialog.height(), 300)
        self.assertGreaterEqual(dialog.y(), 0)
        self.assertLessEqual(dialog.y() + dialog.height(), 300)
        self.assertLess(dialog.save.mapTo(dialog, QPoint(0, 0)).y() + dialog.save.height(), dialog.height() + 1)
        bar = dialog._rows_scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertTrue(dialog.number.isVisible() and dialog.save.isVisible())
        self.assertTrue(dialog.hidden.isHidden())
        middle = QPointF(dialog.number.rect().center())
        self.app.sendEvent(dialog.number, QWheelEvent(
            middle, QPointF(dialog.number.mapToGlobal(middle.toPoint())), QPoint(0, -120), QPoint(0, -120),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        self.assertEqual(dialog.number.value(), 15)

    def test_rows_that_grow_wider_are_not_cut_off(self):
        dialog = self.dialog(300)
        dialog.hidden.setText("很長" * 60)
        dialog.hidden.show()
        for _ in range(4):
            self.app.processEvents()
        self.assertGreaterEqual(dialog._rows_scroll.viewport().width(), dialog.hidden.minimumSizeHint().width())

    def test_a_window_that_just_fits_is_moved_onto_the_screen(self):
        dialog = self.dialog(1000)
        height = dialog.height()
        for x, start, left, top in ((30, 700, 30, 1000 - height), (30, 10, 30, 10),
                                    (790, 10, 800 - dialog.width(), 10), (-40, -9, 0, 0)):
            dialog.move(x, start)
            dialog.fit_screen(height, scroll_rows=True)
            self.assertEqual((dialog.x(), dialog.y(), dialog.height()), (left, top, height))
        self.assertIsNone(getattr(dialog, "_rows_scroll", None))

    def test_a_normal_screen_changes_nothing(self):
        dialog = self.dialog(1000)
        self.assertIsNone(getattr(dialog, "_rows_scroll", None))
        self.assertEqual(dialog.height(), dialog.sizeHint().height())


class ModifyWindowScalingTests(unittest.TestCase):
    """cTrader's change-SL/TP window: the price box is the second box under its tick."""

    class Node(Text):
        def __init__(self, kind, aid, text, box):
            super().__init__(text, 0, 0, aid)
            self.element_info.control_type = kind
            self.box = NS(**dict(zip(("left", "top", "right", "bottom"), (round(n) for n in box))))

    def found(self, scale, step=30):
        from trading_helper.position_calibration import scan_open_modify_dialog
        k, nodes = scale / 1.25, []
        for x, aid, text in ((0, "CheckBoxStopLoss_AId", "Stop loss"), (300, "CheckBoxTakeProfit_AId", "Take profit 1")):
            nodes.append(self.Node("CheckBox", aid, text, ((x + 100) * k, 100 * k, (x + 200) * k, 120 * k)))
            for n in range(2):
                top = 130 + n * step
                nodes.append(self.Node("Edit", "SpinnerContent_AId", "1", ((x + 60) * k, top * k, (x + 160) * k, (top + 20) * k)))
        root = NS(descendants=lambda control_type=None: [
            n for n in nodes if control_type in (None, n.element_info.control_type)])
        with patch("pywinauto.Desktop", return_value=NS(window=lambda handle: root)), \
                patch.object(windows_module, "windows_scale", return_value=scale):
            return scan_open_modify_dialog(1, "cTrader", (("position_sl_input", "SL"), ("position_tp_input", "TP")))

    def test_found_at_every_scaling(self):
        for scale in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5):
            report, k = self.found(scale), scale / 1.25
            self.assertEqual(set(report.candidates), {"position_sl_input", "position_tp_input"}, scale)
            self.assertEqual(report.candidates["position_sl_input"].rect[1], round(160 * k))

    def test_not_certain_says_what_to_do(self):
        report = self.found(1.25, step=60)
        self.assertFalse(report.candidates)
        self.assertIn("再尋找一次", report.reasons["position_sl_input"])


if __name__ == "__main__":
    unittest.main()
