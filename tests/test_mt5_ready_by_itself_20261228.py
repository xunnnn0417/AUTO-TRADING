"""2026-12-28: MT5 without a chart of the product, New Order that opens on
another product, a 「修改持倉」 window left open, the position list searched
without a position, 「平掉」 without the hidden single close button. Offline:
made-up windows only, nothing real is touched."""
import ctypes
import os
import unittest
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from trading_helper import automation as automation_module, close_both, gui, windows as windows_module
from trading_helper.auto_entry import DemoAccount, Position
from trading_helper.automation import PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.models import SideValues, TradeInstruction
from trading_helper.position_calibration import POSITION_GRID_KEYS, scan_position_grid
from trading_helper.windows import AutomationError, WindowController, WindowInfo

D = Decimal
MAIN = WindowInfo(1, "11111111 - Example-Demo", 0, 0, 1900, 1000)
GOLD = DemoUiBrokerPort.mt5_symbol_matcher("GOLD")
MENU = [(40000, "NAS100"), (40001, "XAUUSD+"), (40101, "XAUEUR+"), (40103, "Nikkei225")]


class ChartTests(unittest.TestCase):
    """No chart of the product: 文件 → 新圖 → product, by its menu command."""

    def setUp(self):
        self.windows = WindowController(NS(guard=lambda: None))
        self.charts, self.active, self.posted, self.opens = [(11, "US30")], 11, [], True
        self.windows._mt5_mdi_client = lambda _handle: 99
        self.windows.mt5_charts = lambda _main: list(self.charts)
        self.windows.mt5_new_chart_items = lambda _handle: list(MENU)

        def send(_handle, message, wparam=0, _lparam=0):
            if message == 0x0222:
                self.active = wparam
            return self.active if message == 0x0229 else 0

        def post(handle, message, wparam, lparam):
            self.posted.append((handle, message, wparam, lparam))
            if self.opens:
                self.charts.append((77, dict(self.windows.mt5_new_chart_items(handle))[wparam].upper()))
                self.active = 77
            return 1

        self.windows._send_message = send
        guard = patch.object(windows_module.user32, "PostMessageW", post)
        guard.start()
        self.addCleanup(guard.stop)

    def test_the_products_chart_is_opened(self):
        self.assertEqual(self.windows.mt5_show_chart(MAIN, GOLD, "沒有圖表"), "XAUUSD+")
        self.assertEqual(self.posted, [(1, 0x0111, 40001, 0)])

    def test_not_a_single_chart_open_is_no_problem(self):
        self.charts = []
        self.assertEqual(self.windows.mt5_show_chart(MAIN, GOLD, "沒有圖表"), "XAUUSD+")

    def test_a_chart_there_is_used_as_before(self):
        self.charts.append((12, "XAUUSD+"))
        self.assertEqual(self.windows.mt5_show_chart(MAIN, GOLD, "沒有圖表"), "XAUUSD+")
        self.assertEqual((self.posted, self.active), ([], 12))

    def test_a_product_mt5_does_not_have_stops(self):
        with self.assertRaisesRegex(AutomationError, "沒有圖表"):
            self.windows.mt5_show_chart(MAIN, DemoUiBrokerPort.mt5_symbol_matcher("SILVER"), "沒有圖表")
        self.assertEqual(self.posted, [])

    def test_a_chart_that_does_not_come_up_stops(self):
        self.opens = False
        clock = iter(range(1000))
        with patch.object(windows_module.time, "monotonic", lambda: next(clock)), \
                patch.object(windows_module.time, "sleep"), self.assertRaisesRegex(AutomationError, "沒有圖表"):
            self.windows.mt5_show_chart(MAIN, GOLD, "沒有圖表")
        self.assertEqual(len(self.posted), 1)            # asked for once only

    def test_a_twin_of_the_product_is_never_chosen_by_lab(self):
        """A future, a mini or a cent contract listed before the normal one."""
        for symbol, listed, wanted in (
                ("US30", ["US30-DEC26", "US30"], "US30"),
                ("NAS100", ["US100_Z26", "US100.cash"], "US100.cash"),
                ("US500", ["US500.mini", "US500"], "US500"),
                ("GOLD", ["XAUUSD-DEC26", "XAUUSD.c", "XAUUSD+"], "XAUUSD+"),
                ("GOLD", ["GOLD", "XAUUSDm"], "XAUUSDm"),
                ("GOLD", ["XAUUSD-DEC26"], ""),                 # only a future: the user's choice
                ("NAS100", ["US100_Z"], ""),
                ("NAS100", ["US100_Z", "USTEC.r"], "USTEC.r"),
                ("NAS100", ["US100", "NAS100"], ""),            # two that could be meant: too
                ("GOLD", ["XAUUSD", "XAUUSD+"], "")):
            with self.subTest(symbol=symbol, listed=listed):
                self.setUp()
                menu = [(40000 + n, name) for n, name in enumerate(listed)]
                self.windows.mt5_new_chart_items = lambda _handle: menu
                matches = DemoUiBrokerPort.mt5_symbol_matcher(symbol)
                self.charts = [(11, "EURUSD")]
                self.opened = dict(menu)
                if not wanted:
                    with self.assertRaisesRegex(AutomationError, "沒有圖表"):
                        self.windows.mt5_show_chart(MAIN, matches, "沒有圖表")
                    self.assertEqual(self.posted, [])
                    continue
                self.assertEqual(self.windows.mt5_show_chart(MAIN, matches, "沒有圖表"), wanted.upper())
                self.assertEqual([self.opened[command] for _h, _m, command, _l in self.posted], [wanted])

    def test_the_menu_is_file_new_chart_and_no_other(self):
        """bar: {maximised chart's own menu}, 檔案, 檢視; an indicator named
        like the product stands in another menu's first list."""
        menus = {1: [("", 2), ("檔案(&F)", 3), ("插入(&I)", 4)], 2: [("還原", 9)], 3: [("新圖(&N)", 5), ("開啟", 57601)],
                 4: [("指標", 6)], 5: [("&XAUUSD+", 40001), ("Forex", 7)], 6: [("XAUUSD Trend", 40500)],
                 7: [("EURUSD+\tCtrl+1", 40002), ("Other", 50001)]}
        subs = {key for key in menus}

        def text(menu, place, buffer, _size, _flag):
            buffer.value = menus[getattr(menu, "value", menu)][place][0]
            return 1

        def sub(menu, place):
            below = menus[menu][place][1] if place < len(menus[menu]) else 0
            return below if below in subs else None

        user = NS(GetMenu=MagicMock(return_value=1), GetSubMenu=MagicMock(side_effect=sub),
                  GetMenuItemCount=MagicMock(side_effect=lambda menu: len(menus[menu])),
                  GetMenuItemID=MagicMock(side_effect=lambda menu, place: menus[menu][place][1]),
                  GetMenuStringW=text)
        with patch.object(windows_module, "user32", user):
            self.assertEqual([name.lstrip("&") for _n, name in WindowController.mt5_new_chart_items(1)], ["XAUUSD+", "EURUSD+"])
            menus[3][0] = ("新圖(&N)", 57600)                     # nothing there: no other menu is tried
            self.assertEqual(WindowController.mt5_new_chart_items(1), [])

    def test_a_product_change_only_warns_when_mt5_cannot_open_it(self):
        for code, warns in (("JPN225", False), ("US500", True)):
            windows = NS(find_broker_main_for_display=lambda *_a, **_k: MAIN,
                         mt5_charts=lambda _w: [(5, "XAUUSD")], mt5_new_chart_items=lambda _handle: MENU)
            fake = NS(windows=windows, store=NS(data={"platforms": {
                "MT5": {"window_title": {"external": "b"}, "account_number": {}}}}))
            note = gui.TradingHelperApp._mt5_chart_note(fake, code, code, {"external": "MT5"})
            self.assertEqual(bool(note), warns, (code, note))


class OrderListTests(unittest.TestCase):
    """New Order came up on another product: chosen in its own list."""

    ITEMS = {21: ["0.01", "0.10"], 22: ["EURUSD+, Euro", "XAUEUR+, Gold vs Euro", "XAUUSD+, Gold US Dollar"]}

    def pick(self, items, chart="", symbol="GOLD"):
        windows, sent = WindowController(NS(guard=lambda: None)), []

        def send(handle, message, wparam=0, lparam=0):
            rows = items.get(handle, [])
            if message == 0x0146:
                return len(rows)
            if message == 0x0149:
                return len(rows[wparam])
            if message == 0x0148:
                text = ctypes.create_unicode_buffer(rows[wparam])
                ctypes.memmove(lparam, text, ctypes.sizeof(text))
                return len(rows[wparam])
            sent.append((handle, message, wparam, lparam))
            return 0

        def each(_parent, callback, _param):
            for handle in items:
                callback(handle, 0)

        def name(_handle, buffer, _size):
            buffer.value = "ComboBox"

        fake = NS(EnumChildWindows=each, GetClassNameW=name, IsWindowVisible=lambda _h: 1,
                  GetParent=lambda _h: 5, GetDlgCtrlID=lambda _h: 1234)
        windows._send_message = send
        with patch.object(windows_module, "user32", fake):
            return windows.mt5_pick_order_symbol(5, DemoUiBrokerPort.mt5_symbol_matcher(symbol), chart), sent

    def test_gold_is_chosen_and_nothing_else_is_pressed(self):
        picked, sent = self.pick(self.ITEMS)
        self.assertEqual(picked, "XAUUSD+")
        self.assertEqual(sent, [(22, 0x014E, 2, 0), (5, 0x0111, 1234 | (9 << 16), 22),
                                (5, 0x0111, 1234 | (1 << 16), 22)])

    def test_exactly_the_chart_in_front_is_taken(self):
        rows = {22: ["EURUSD, Euro", "US100_Z26, US 100 Dec 26", "US100.cash, US 100", "NAS100, Nasdaq"]}
        self.assertEqual(self.pick(rows, "US100.CASH", "NAS100")[0], "US100.cash")
        self.assertEqual(self.pick(rows, "USTEC", "NAS100"), ("", []))       # not in the list: left alone
        self.assertEqual(self.pick(rows, "", "NAS100"), ("", []))            # no chart to go by, two could be meant

    def test_a_list_without_it_is_left_alone(self):
        self.assertEqual(self.pick({21: ["0.01"], 22: ["EURUSD+, Euro"]}), ("", []))


class LeftOpenTests(unittest.TestCase):
    MODIFY = WindowInfo(7, "持倉: #1111111111 buy 0.01 XAUUSD+ 100.00 sl: 99.00 tp: 101.00", 0, 0, 900, 600)
    ORDER = WindowInfo(8, "訂單: XAUUSD+, Gold US Dollar", 0, 0, 900, 600)
    OTHERS = [MAIN, WindowInfo(9, "持倉清單.xlsx - Excel", 0, 0, 900, 600)]

    def closed(self, **options):
        windows, gone = WindowController(NS(guard=lambda: None)), []
        windows.list_windows = lambda: [*self.OTHERS, self.MODIFY, self.ORDER]
        windows.close_dialog = lambda handle, *_words: gone.append(handle)
        with patch.object(DemoUiBrokerPort, "_mt5_owned_order_dialog", staticmethod(lambda main, _h: main == 1)):
            windows.mt5_close_left(MAIN, **options)
        return gone

    def test_only_mt5s_own_windows_are_closed(self):
        self.assertEqual(self.closed(), [7])                       # an entry keeps a New Order window
        self.assertEqual(self.closed(orders=True), [7, 8])         # a close needs the list behind both
        self.assertEqual(self.closed(keep="1111111111"), [])       # the very position being changed

    def test_a_close_first_clears_the_way(self):
        order = []
        controller = NS(mt5_close_left=lambda main, orders: order.append(("left", orders)),
                        focus=lambda main: order.append("front") or main,
                        calibrated_place=lambda window, _point: (window, 1, 1), click=lambda *_a: None)
        with patch.object(close_both.time, "sleep"):
            self.assertEqual(close_both.ready_mt5(controller, MAIN, {"position_order_row": {"x": 1}},
                                                  lambda: (1,), lambda *_a: None), "")
            self.assertEqual(order, [("left", True), "front"])
            order.clear()
            self.assertIn("無持倉", close_both.ready_mt5(controller, MAIN, {}, lambda: (), lambda *_a: None))
            self.assertEqual(order, [])


class FillTests(unittest.TestCase):
    """The step that opens New Order, with everything around it made up."""

    def fill(self, *, pick):
        side = SideValues(D("0.10"), D("5"), D("5"))
        item = TradeInstruction(1, "", "GOLD", "SELL", side, side, D("4000"), D("0.1"), 2)
        windows, log, state = WindowController(NS(guard=lambda: None)), [], NS(title="訂單: EURUSD+, Euro", clicks=0)
        points = {"new_order_button": {"x": 1, "y": 1}, "lot_input": {"window_width": 900, "window_height": 600},
                  "sl_input": {"x": 1}, "tp_input": {"x": 1}}
        app = PlatformAutomation({"platforms": {"MT5": {
            "window_title": {"external": "x"}, "points": points}}}, windows, windows.emergency, log.append)
        shown = lambda: [MAIN] + ([WindowInfo(8, state.title, 0, 0, 900, 600)] if state.clicks else [])

        def choose(_handle, matches, _chart):
            if pick and matches("XAUUSD+"):
                state.title = "訂單: XAUUSD+, Gold US Dollar"
                return "XAUUSD+"
            return ""

        def click(_window, point):
            self.assertIs(point, points["new_order_button"])
            state.clicks += 1

        class Reached(Exception):
            pass

        with patch.multiple(windows, create=True, list_windows=shown, click=click, focus=lambda window: window,
                            mt5_show_chart=lambda *_a: "", mt5_pick_order_symbol=choose, mt5_close_left=lambda *_a, **_k: []), \
                patch.object(DemoUiBrokerPort, "_bound", lambda port, platform, _role: (port.automation.config["platforms"][platform], MAIN)), \
                patch.object(DemoUiBrokerPort, "_mt5_owned_order_dialog", staticmethod(lambda *_a: True)), \
                patch.object(app, "_window_for_point", return_value=MAIN, create=True), \
                patch.object(windows, "find_calibrated_main", return_value=MAIN, create=True), \
                patch.object(app, "_check_mt5_symbol_spec", side_effect=Reached), \
                patch.object(automation_module, "MT5_ORDER_WINDOW_WAIT", 1.2), \
                patch.object(automation_module, "MT5_FRONT_SETTLE", 0):
            try:
                app.fill("MT5", "external", item)
            except Reached:
                return state, log, ""
            except AutomationError as exc:
                return state, log, str(exc)
        self.fail("the fill went on")

    def test_another_product_is_changed_to_this_one(self):
        state, log, said = self.fill(pick=True)
        self.assertEqual((said, state.clicks), ("", 1))
        self.assertTrue(any("已改選 XAUUSD+" in line for line in log), log)

    def test_when_it_cannot_be_changed_it_stops_and_says_which_setting(self):
        state, _log, said = self.fill(pick=False)
        self.assertEqual(state.clicks, 1)
        for words in ("打開的是 EURUSD+", "沒有下單", "Ctrl+O", "自動"):
            self.assertIn(words, said)


class Rect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class EmptyListTests(unittest.TestCase):
    """The numbers are of real, empty lists: the places found are the very
    ones saved earlier from a list with one position."""

    TARGETS = tuple((key, key) for key in POSITION_GRID_KEYS)

    def scan(self, platform, root):
        with patch("pywinauto.Desktop") as desktop:
            desktop.return_value.window.return_value = root
            return scan_position_grid(1, platform, self.TARGETS)

    def ctrader(self, rows, bottom=934, headers=True):
        names = [("Quantity", 284, 393), ("Entry price", 502, 658), ("TP", 658, 783)] if headers else []
        head = [NS(window_text=lambda n=n: n, rectangle=lambda a=a, b=b: Rect(a, 561, b, 589)) for n, a, b in names]
        parts = {"DataItem": [NS(rectangle=lambda: Rect(62, 589, 1426, 621))] * rows, "HeaderItem": head}
        grid = NS(element_info=NS(automation_id="PositionListDataGrid_AId"), is_visible=lambda: True,
                  rectangle=lambda: Rect(62, 561, 1426, bottom), descendants=lambda control_type: parts[control_type])
        parts["DataItem"] += [NS(rectangle=lambda: Rect(0, 0, 0, 0))]        # a hidden row of an empty list
        return self.scan("cTrader", NS(descendants=lambda control_type: [grid]))

    def test_ctrader_finds_the_same_places_with_and_without_a_position(self):
        empty, one = self.ctrader(0), self.ctrader(1)
        self.assertEqual({k: c.rect for k, c in empty.candidates.items()}, {k: c.rect for k, c in one.candidates.items()})
        self.assertEqual(empty.candidates["position_order_row"].rect, (658, 589, 783, 621))
        self.assertIn("沒有持倉", empty.candidates["position_order_row"].evidence)
        self.assertNotIn("沒有持倉", one.candidates["position_order_row"].evidence)

    def test_ctrader_list_too_low_or_without_names_or_with_two_is_refused(self):
        for result, words in ((self.ctrader(0, bottom=600), "拉高"), (self.ctrader(0, headers=False), "欄名"),
                              (self.ctrader(2), "2 筆")):
            self.assertFalse(result.candidates)
            self.assertIn(words, result.reasons["position_order_row"])

    def mt5(self, rows):
        columns = [{"subitem": n} for n in (0, 1, 3, 4, 5, 6, 7, 8, 9, 12)]
        cell = lambda i, j: NS(text=lambda: rows[i][j] if j < len(rows[i]) else "",
                               rectangle=lambda: Rect(27 + j * 184, 25 + 25 * i, 211 + j * 184, 50 + 25 * i))
        view = NS(class_name=lambda: "SysListView32", control_id=lambda: 10328, is_visible=lambda: True,
                  columns=lambda: columns, item_count=lambda: len(rows), get_item=cell,
                  rectangle=lambda: Rect(27, 816, 1920, 963))
        return self.scan("MT5", NS(descendants=lambda: [view]))

    def test_mt5_finds_the_same_places_with_and_without_a_position(self):
        position = ["XAUUSD+", "1111111111"]
        summary = ["餘額: 1 000.00"]
        empty, balance, one, readable = (self.mt5(rows) for rows in (
            [[]], [summary], [position, []], [position, summary]))
        self.assertEqual(set(empty.candidates), set(POSITION_GRID_KEYS))
        for other in (balance, one, readable):
            self.assertEqual({k: c.rect for k, c in empty.candidates.items()},
                             {k: c.rect for k, c in other.candidates.items()})
        self.assertIn("沒有持倉", empty.candidates["position_order_row"].evidence)
        self.assertFalse(self.mt5([position, position, []]).candidates)
        self.assertFalse(self.mt5([position, summary, position]).candidates)     # a pending order below
        self.assertFalse(self.mt5([summary, position]).candidates)
        self.assertFalse(self.mt5([]).candidates)


class CloseOneSideTests(unittest.TestCase):
    """「平掉場內／場外」 uses 全關, the single button is hidden."""

    POSITION = Position("P1", "11111111", "cTrader", "XAUUSD", "BUY", D("0.1"), D("4000"))

    def close(self, told, after=()):
        automation = MagicMock()
        port = DemoUiBrokerPort(automation, lambda _text: None)
        account = DemoAccount("cTrader", "11111111", "", None, True)
        port.inspect_account = lambda platform, role: port._bind_verified_account(platform, role, account)
        port.snapshot_positions = Mock(side_effect=[(self.POSITION,), after])
        port._bound = Mock(return_value=({"points": {}}, NS(handle=5, title="cTrader")))
        port.close_whole_side = Mock(return_value=told)
        try:
            port.close_position_once(self.POSITION, "internal")
            said = ""
        except AutomationError as exc:
            said = str(exc)
        automation.windows.click.assert_not_called()          # never the hidden button's place
        return port, said

    def test_closed_with_the_platforms_own_close_all_and_read_back(self):
        port, said = self.close("cTrader：已平倉，並確認無剩餘持倉。")
        self.assertEqual(said, "")
        port.close_whole_side.assert_called_once_with(self.POSITION, "internal")
        self.assertEqual(port.snapshot_positions.call_count, 2)

    def test_not_calibrated_or_not_closed_stops_with_the_reason(self):
        self.assertIn("全部平倉按鈕", self.close("")[1])
        self.assertIn("自己到 cTrader 平倉", self.close("")[1])
        self.assertEqual(self.close("cTrader：讀不到按鈕，沒有平倉。")[1], "cTrader：讀不到按鈕，沒有平倉。")

    def test_two_positions_are_never_closed_together(self):
        automation = MagicMock()
        port = DemoUiBrokerPort(automation, lambda _text: None)
        account = DemoAccount("cTrader", "11111111", "", None, True)
        port.inspect_account = lambda platform, role: port._bind_verified_account(platform, role, account)
        port.snapshot_positions = Mock(return_value=(self.POSITION, self.POSITION))
        port.close_whole_side = Mock()
        with self.assertRaisesRegex(AutomationError, "未點擊平倉"):
            port.close_position_once(self.POSITION, "internal")
        port.close_whole_side.assert_not_called()

    def really(self, platform, reads, captions=("",)):
        """The real close with a made-up platform: what is pressed?"""
        import pyautogui
        mine = Position("111111", "11111111", platform, "XAUUSD", "BUY", D("0.1"), D("4000"))
        other = Position("222222", "11111111", platform, "EURUSD", "BUY", D("1"), D("1.1"))
        book, clicks, captions = {0: (), 1: (mine,), 2: (mine, other), 3: (other,)}, [], list(captions)
        left = [book[number] for number in reads]
        nxt = lambda rows: rows.pop(0) if len(rows) > 1 else rows[0]
        data = {"platforms": {platform: {"points": {"position_order_row": {"x": 1}, "bulk_close_button": {"x": 1}},
                                         "window_title": {"internal": "x"}, "account_number": {"internal": "11111111"}}}}
        emergency = NS(guard=lambda: None, commit=lambda: None, committed=False)
        windows = MagicMock(focus=lambda window: window, close_click_guard=lambda _told: (lambda *_a: False),
                            read_ctrader_account=lambda _window: "11111111")
        app = NS(store=NS(data=data), windows=windows, emergency=emergency, log=lambda _text: None,
                 signals=MagicMock(), OPERATION_HINT="")
        app._close_one_side = lambda entry, **options: gui.TradingHelperApp._close_one_side(app, entry, **options)
        port = DemoUiBrokerPort(NS(config=data, windows=windows, emergency=emergency), lambda _text: None)
        account = DemoAccount(platform, "11111111", "Example-Demo", None, True)
        port.inspect_account = lambda name, role: port._bind_verified_account(name, role, account)
        port.close_whole_side = lambda position, role: gui.TradingHelperApp._close_confirmed_side(app, position, role)
        with patch.object(gui, "_bound_broker_main", lambda *_a, **_k: MAIN), \
                patch.object(DemoUiBrokerPort, "snapshot_positions", lambda *_a, **_k: nxt(left)), \
                patch.multiple(close_both, open_mt5_context=lambda *_a: None, hover_mt5_bulk_actions=lambda *_a: None,
                               find_mt5_menu_item=lambda *_a, **_k: (10, 10, 20, 20), last_mt5_match_enabled=lambda: True,
                               ctrader_close_all_state=lambda _w: ((10, 10, 20, 20), nxt(captions)),
                               find_ctrader_confirmation=lambda *_a: {"yes": (30, 30, 40, 40)}, hold_on_top=lambda *_a: None), \
                patch.object(close_both.time, "sleep"), \
                patch("trading_helper.bulk_close_calibration.mt5_menu_at", lambda *_a: None), \
                patch.object(pyautogui, "click", lambda x, y: clicks.append((x, y))):
            try:
                port.close_position_once(mine, "internal")
                return "", clicks
            except AutomationError as exc:
                return str(exc), clicks

    def test_a_second_position_that_came_in_between_stops_it(self):
        """全關 closes everything there: only pressed while this one is alone."""
        self.assertEqual(self.really("MT5", (1, 1, 0)), ("", [(15, 15)]))
        self.assertEqual(self.really("cTrader", (1, 0), ("Close 1", "Close 1", "Nothing to close")),
                         ("", [(15, 15), (35, 35)]))
        for said, clicks in (self.really("MT5", (1, 2, 0)), self.really("MT5", (1, 3, 0)),
                             self.really("cTrader", (1, 0), ("Close 2", "Close 2", "Nothing to close"))):
            self.assertIn("沒有平倉", said)
            self.assertEqual(clicks, [])

    def test_an_empty_look_before_the_press_is_not_a_close(self):
        """Nothing pressed: never told as closed, the position is still open."""
        for said, clicks in (self.really("MT5", (1, 0)),
                             self.really("cTrader", (1, 0), ("Nothing to close",))):
            self.assertIn("沒有按平倉", said)
            self.assertEqual(clicks, [])

    def test_an_old_read_is_not_pressed_on(self):
        """Something covered MT5 on the way there, wherever that was: another
        position may have come in meanwhile."""
        clock, clicks, keys, slow = [100.0], [], [], [""]

        def step(name):
            def run(*_a):
                clock[0] += 3.2 if name == slow[0] else 0.3     # normally all of it takes 0.7 s
                return True
            return run

        clear = step("item")

        def close(only_one):
            return close_both.close_mt5(
                NS(focus=lambda window: window), MAIN, {"position_order_row": {"x": 1}}, lambda _h: 7,
                NS(guard=lambda: None), lambda x, y: clicks.append((x, y)), keys.append,
                clear=clear, tab_ready=True, only_one=only_one)

        with patch.multiple(close_both, open_mt5_context=step("list"), hover_mt5_bulk_actions=step("header"),
                            find_mt5_menu_item=lambda *_a, **_k: (10, 10, 20, 20), last_mt5_match_enabled=lambda: True), \
                patch.object(close_both.time, "monotonic", lambda: clock[0]), \
                patch("trading_helper.bulk_close_calibration.mt5_menu_at", lambda *_a: None):
            for slow[0] in ("list", "header", "item"):
                with self.subTest(slow=slow[0]):
                    clicks.clear(), keys.clear()
                    with self.assertRaisesRegex(close_both.ReadTooOld, "沒有平倉"):
                        close(True)
                    self.assertEqual((clicks, keys), ([], ["esc"] * 3))
                    close(False)                                    # 兩邊平倉: as ever
                    self.assertEqual(clicks, [(15, 15)])
            slow[0] = ""
            clicks.clear()
            close(True)
            self.assertEqual(clicks, [(15, 15)])

    def test_after_an_old_read_it_is_read_and_tried_once_more(self):
        position = Position("P1", "1", "MT5", "XAUUSD", "BUY", D("0.1"), D("4000"))
        points = {"position_order_row": {"x": 1}, "bulk_close_button": {"x": 1}}
        for answers, wanted in (([close_both.ReadTooOld("沒有平倉"), ("MT5：已平倉。", None)], "MT5：已平倉。"),
                                ([close_both.ReadTooOld("沒有平倉")] * 2, None),
                                ([AutomationError("別的原因")], None)):
            one = MagicMock(side_effect=list(answers))
            app = NS(store=NS(data={"platforms": {"MT5": {"points": points}}}), _close_one_side=one)
            with self.subTest(wanted=wanted), patch.object(close_both, "missing_calibration", return_value=""):
                if wanted:
                    self.assertEqual(gui.TradingHelperApp._close_confirmed_side(app, position, "internal"), wanted)
                else:
                    with self.assertRaises(AutomationError):
                        gui.TradingHelperApp._close_confirmed_side(app, position, "internal")
                self.assertEqual(one.call_count, len(answers))

    def test_ctrader_looks_again_when_its_question_was_covered(self):
        for caption, pressed in (("Close 1", 2), ("Close 2", 1)):
            clicks, captions, waits = [], ["Close 1", caption], [False, True, False]
            with self.subTest(caption=caption), patch.multiple(
                    close_both, ctrader_close_all_state=lambda _w: ((10, 10, 20, 20), captions.pop(0) if captions else "Nothing to close"),
                    find_ctrader_confirmation=lambda *_a: {"yes": (30, 30, 40, 40)}, hold_on_top=lambda *_a: None), \
                    patch.object(close_both.time, "sleep"):
                close = lambda: close_both.close_ctrader(
                    NS(focus=lambda window: window), MAIN, {}, lambda: [], lambda _h: 7, NS(guard=lambda: None),
                    lambda x, y: clicks.append((x, y)), focus_first=True, clear=lambda *_a: waits.pop(0), only_one=True)
                if pressed == 2:
                    self.assertIn("已平倉", close())
                else:
                    with self.assertRaisesRegex(AutomationError, "沒有平倉.*還沒按 Yes"):
                        close()
                self.assertEqual(len(clicks), pressed)

    def test_the_window_hands_over_exactly_that_side(self):
        sides = []
        points = {"bulk_close_button": {"x": 1}}
        fake = NS(store=NS(data={"platforms": {"cTrader": {"points": points}}}), emergency=NS(),
                  _close_one_side=lambda entry, only: sides.append((entry, only)) or ("等確認", lambda: "cTrader：已平倉。"))
        self.assertEqual(gui.TradingHelperApp._close_confirmed_side(fake, self.POSITION, "internal"), "cTrader：已平倉。")
        self.assertEqual(sides, [(("internal", "場內", "cTrader", points), "P1")])
        points.clear()
        self.assertEqual(gui.TradingHelperApp._close_confirmed_side(fake, self.POSITION, "internal"), "")
        self.assertEqual(len(sides), 1)


if __name__ == "__main__":
    unittest.main()
