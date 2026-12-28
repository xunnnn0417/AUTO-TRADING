"""12-28: cTrader showed the Nasdaq under another code; LAB typed the first code
it knew, took another product and then said it could not find it.

The real search, choice and name check with a made-up cTrader. No window, click
or order."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from test_auto_entry_state_machine import FakeBrokerPort
from trading_helper import automation as automation_module
from trading_helper.automation import PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper import products as products_module
from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow, DemoAccount, same_symbol
from trading_helper.config import ctrader_learned
from trading_helper.models import SideValues, TradeInstruction
from trading_helper.products import (
    INDEX_PRODUCTS, index_name_matches, index_product, load_position_codes, pickable_index_code, position_symbol)
from trading_helper.windows import AutomationError, WindowController, WindowInfo

MAIN = WindowInfo(7, "Example - cTrader", 0, 0, 1920, 1040)


class Rect(NS):
    pass


class FakeCTrader:
    """products: code -> full name, in the order listed. readable: the rows
    can be read (some cTrader versions only draw them)."""

    def __init__(self, products, readable, shown="Gold vs US Dollar", by_name=False, slow=0):
        self.products, self.readable, self.shown, self.by_name = products, readable, shown, by_name
        self.open, self.typed, self.words, self.slow, self.late = False, "", [], slow, 0
        self.box = NS(iface_value=NS(SetValue=self.type), parent=lambda: self.menu,
                      rectangle=lambda: Rect(left=100, top=200, bottom=224))
        self.menu = NS(rectangle=self.menu_rect,
                       parent=lambda: NS(rectangle=lambda: Rect(width=lambda: 1900)))

    def type(self, text):
        self.typed = text
        self.words.append(text)

    def rows(self):
        text = self.typed.upper()
        return [code for code, name in self.products.items()
                if text in code.upper() or self.by_name and text in name.upper()]

    def menu_rect(self):
        return Rect(left=90, right=440, top=150, bottom=224 + (74 if self.rows() else 32), width=lambda: 350)

    def results(self, *_a):
        return [NS(window_text=lambda code=code: code, click_input=lambda code=code: self.take(code))
                for code in self.rows()] if self.readable else []

    def take(self, code):
        self.shown, self.late = self.products[code], self.slow
        self.open = False

    def search_box(self, _wait=2.0):
        if self.late:                       # the closed menu is still seen for a while
            self.late -= 1
            return self.box
        return self.box if self.open else None

    def click(self, x, y, *_a, **_k):
        if (x, y) == (50, 60):
            self.open = not self.open
        elif self.open and (x, y) == (126, 260) and self.rows():
            self.take(self.rows()[0])

    def panel(self, _window=None):
        text = NS(element_info=NS(control_type="Text", automation_id="A_SymbolQuickInfoTemplates__TextBlock_Description_AId"),
                  is_visible=lambda: True, window_text=lambda: self.shown,
                  rectangle=lambda: NS(left=1500, right=1600, top=200, bottom=220))
        return [text]


class OtherNamesTests(unittest.TestCase):
    def switch(self, symbol, products, **how):
        """-> (full name the panel shows then, what the user is told)"""
        fake = FakeCTrader(products, **how)
        windows = WindowController(NS(guard=lambda: None))
        windows._wait_point_clear = MagicMock()
        windows._uia_find = fake.results
        windows.ctrader_pick_symbol = lambda window, codes, near=None, like=None: (
            windows._ctrader_pick_from_menu(window, codes, 50, 60, fake.search_box, like))
        config = {"sheet": {"spreadsheet_url": "https://docs.google.com/a"}}
        app = PlatformAutomation(config, windows, MagicMock(), lambda *_: None, profile_name="Alpha")
        clock = [0.0]
        sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        with patch.dict(sys.modules, {"pyautogui": NS(click=fake.click)}), \
                patch.object(automation_module.time, "sleep", sleep), \
                patch.object(automation_module.time, "monotonic", lambda: clock[0]), \
                patch.object(DemoUiBrokerPort, "_fresh_form_controls", staticmethod(fake.panel)):
            try:
                self.assertEqual(app._ctrader_product_ready("cTrader", "internal", MAIN, symbol, "場內"), "switched")
                return fake.shown, ""
            except AutomationError as exc:
                return fake.shown, str(exc)
            finally:
                self.fake, self.app = fake, app

    def test_each_brokers_own_code_and_name(self):
        for symbol, products, wanted in (
                ("NAS100", {"US100.cash": "US 100 Cash CFD"}, "US 100 Cash CFD"),
                ("NAS100", {"NDX100": "Nasdaq 100 Index"}, "Nasdaq 100 Index"),
                ("NAS100", {"NSDQ100": "NSDQ 100"}, "NSDQ 100"),
                ("NAS100", {"USTECH100": "US Tech 100"}, "US Tech 100"),
                ("NAS100", {"NAS100": "US Nasdaq 100"}, "US Nasdaq 100"),
                ("US30", {"DJI30": "Wall Street 30"}, "Wall Street 30"),
                ("US30", {"US30.cash": "US 30 Cash CFD"}, "US 30 Cash CFD"),
                ("SPX500", {"US500.cash": "US 500 Cash CFD"}, "US 500 Cash CFD"),
                ("GER40", {"GERMANY40": "Germany 40 Cash"}, "Germany 40 Cash"),
                ("JPN225", {"JAPAN225": "Japan 225 Cash"}, "Japan 225 Cash")):
            for readable in (True, False):
                with self.subTest(products=products, readable=readable):
                    self.assertEqual(self.switch(symbol, products, readable=readable), (wanted, ""))

    def test_a_wrong_first_hit_is_not_the_end(self):
        """「NAS100」 is another product there: the next code finds it."""
        products = {"NAS100.mini": "US Nasdaq 100 Mini", "NAS100-DEC26": "US Nasdaq 100 Dec 26", "USTEC": "US Tech 100 Index"}
        for readable in (True, False):
            with self.subTest(readable=readable):
                self.assertEqual(self.switch("NAS100", products, readable=readable), ("US Tech 100 Index", ""))
                self.assertEqual(self.fake.words, ["NAS100", "USTEC"])
                self.assertEqual(self.app.learned_ctrader("code", "cTrader", "internal", "NAS100"), "USTEC")
        # Rows that can be read: the normal contract, wherever it is listed.
        products = {"US100-DEC26": "US Nasdaq 100 Dec 26", "US100.r": "US Nasdaq 100"}
        self.assertEqual(self.switch("NAS100", products, readable=True), ("US Nasdaq 100", ""))

    def test_nothing_like_it_stops_and_says_what_was_there(self):
        products = {"NAS100.F": "Nasdaq 100 Future", "USTEC.x3": "Nasdaq 100 3x"}
        for readable in (True, False):
            shown, told = self.switch("NAS100", products, readable=readable)
            self.assertIn("找到的是「Nasdaq 100 Future」" + ("，" if readable else "、「Nasdaq 100 3x」"), told)
            self.assertIn("請在 cTrader 右邊下單面板手動選 那斯達克 100", told)
            self.assertEqual(self.app.switched_products, {})
            self.assertEqual(self.app.learned_ctrader("code", "cTrader", "internal", "NAS100"), "")
        _shown, told = self.switch("NAS100", {"EURUSD": "Euro vs US Dollar"}, readable=False)
        self.assertIn("NAS100、USTEC、US100", told)
        self.assertIn("都搜尋不到", told)

    def test_codes_without_the_number(self):
        """Chosen by the user once; what they are is learned from the position."""
        for symbol, code, name in (
                ("NAS100", "NDX", "Nasdaq 100 Index"), ("GER40", "DAX", "Germany 40 Index"),
                ("US30", "DJI", "Dow Jones Industrial"), ("SPX500", "SPX", "US SPX 500"), ("JPN225", "NIKKEI", "Nikkei 225")):
            # Chosen by the user: LAB does not search for such a word itself.
            self.assertIn("手動選", self.switch(symbol, {code: name}, readable=False)[1])
            self.assertTrue(index_name_matches(INDEX_PRODUCTS[symbol], name))
            self.assertFalse(same_symbol(code, symbol))                    # an MT5 share called DAX is not it
            self.assertFalse(DemoUiBrokerPort.mt5_symbol_matcher(symbol)(f"Order: {code}, {name}"))
            for held in (code, code + ".cash", "XAUUSD", "NAS100", "US100.cash", "EURUSD", ""):
                self.assertEqual(position_symbol(held), held)                # nothing is guessed

    def test_what_is_something_else_is_not_taken(self):
        for symbol, products in (
                ("NAS100", {"NASDAQ.COMP": "Nasdaq Composite", "AMZN.US": "Amazon.com (NASDAQ)"}),
                ("GER40", {"MDAX": "MDAX 50", "TECDAX": "TecDAX 30"}), ("US30", {"US30Y": "US 30Y T-Note"})):
            for readable in (True, False):
                with self.subTest(products=products, readable=readable):
                    self.assertIn("自動切換商品沒有成功", self.switch(symbol, products, readable=readable, by_name=True)[1])
                    self.assertEqual(self.app.learned_ctrader("code", "cTrader", "internal", symbol), "")
        for product in INDEX_PRODUCTS.values():
            port = DemoUiBrokerPort(NS(), lambda _t: None)
            for code in port.ctrader_symbol_codes("cTrader", "internal", product.code):
                self.assertTrue(same_symbol(code, product.code), code)

    def test_the_codes_read_in_the_list(self):
        nasdaq = INDEX_PRODUCTS["NAS100"]
        for code in ("NAS100", "#US100", ".US100", "US100.cash", "NDX100", "US100.lmax", "USTEC.r", "NAS100.x", "NAS100USD"):
            self.assertTrue(pickable_index_code(code, nasdaq), code)
        self.assertEqual(self.switch("NAS100", {"NAS100.x": "US Nasdaq 100 x", "NAS100.cash": "US Nasdaq 100"}, readable=True),
                         ("US Nasdaq 100", ""))
        for code in ("US100_Z26", "US100-DEC26", "US100_Z", "NAS100.mini", "US100MICRO", "NDX_Z26", "NQ-DEC26", "US1000", "US30",
                     "XAUUSD", "EURUSD", "BTCUSD", "", None):
            self.assertFalse(pickable_index_code(code, nasdaq), code)
        for better, worse in (("US100.cash", "US100.x"), ("NAS100.x", "NDX"), ("US100ft", "NDX")):
            self.assertGreater(pickable_index_code(better, nasdaq), pickable_index_code(worse, nasdaq))

    def test_a_row_out_of_sight_is_not_clicked(self):
        row = lambda top: NS(rectangle=lambda: Rect(top=top, bottom=top + 24))
        menu = NS(rectangle=lambda: Rect(top=150, bottom=300))
        self.assertTrue(WindowController._row_in_sight(row(250), menu))
        self.assertFalse(WindowController._row_in_sight(row(300), menu))
        self.assertTrue(WindowController._row_in_sight(NS(), menu))         # cannot be told: as before

    def test_an_mt5_window_is_known_by_its_code_only(self):
        """A fund's description says 「S&P500」 too: its order window left
        open was taken for the index."""
        for symbol, title in (
                ("SPX500", "訂單: SPY.US, SPDR S&P500 ETF Trust"), ("SPX500", "Order: ES_Z26, US500 E-mini Future"),
                ("NAS100", "訂單: QQQ.US, Invesco NASDAQ100 ETF"), ("NAS100", "Order: MNQ_Z26, Micro NAS100"),
                ("GER40", "Order: EXS1.DE, iShares GERMANY40 ETF"), ("US30", "Order: DIA.US, DJ30 ETF")):
            self.assertFalse(DemoUiBrokerPort.mt5_symbol_matcher(symbol)(title), title)
        for symbol, title in (
                ("NAS100", "訂單: NAS100, US Nasdaq 100"), ("NAS100", "NDX100.c,M5"), ("SPX500", "Order: .US500Cash, x"),
                ("US30", "#US30,H1"), ("XAUUSD", "Order: XAUUSD+, Gold"), ("XAUUSD", "訂單: GOLD, Gold vs US Dollar")):
            self.assertEqual(DemoUiBrokerPort.mt5_symbol_matcher(symbol)(title), "Cash" not in title, title)

    def test_mt5_takes_the_usual_code_when_both_are_listed(self):
        pick = lambda *codes: WindowController._only_code(codes, DemoUiBrokerPort.mt5_symbol_matcher("NAS100"))
        self.assertEqual(pick("NDX100", "US100", "EURUSD"), "US100")
        self.assertEqual(pick("NDX100", "EURUSD"), "NDX100")
        self.assertEqual(pick("NDX100", "USA100"), "")
        self.assertEqual(pick("US100", "NAS100"), "")

    def test_a_slow_menu_is_not_searched_again(self):
        self.assertEqual(self.switch("NAS100", {"NAS100": "US Nasdaq 100"}, readable=False, slow=6), ("US Nasdaq 100", ""))
        self.assertEqual(self.fake.words, ["NAS100"])

    def test_gold_is_searched_as_ever(self):
        self.assertEqual(self.switch("XAUUSD", {"XAUUSD": "Gold vs US Dollar"}, readable=False, shown="US Nasdaq 100"),
                         ("Gold vs US Dollar", ""))
        self.assertEqual(self.fake.words, ["XAUUSD"])

    def test_names_that_are_something_else(self):
        nasdaq, dow, spx, dax, nikkei = (INDEX_PRODUCTS[code] for code in ("NAS100", "US30", "SPX500", "GER40", "JPN225"))
        for product, names in (
                (nasdaq, ("Nasdaq Inc", "US 1000 Small Cap", "Nasdaq 100 Future", "US Nasdaq 100 Mar 27",
                          "Nasdaq 100 Stocks", "US Stock Index 100", "ProShares UltraPro Nasdaq 100 3x", "E-mini Nasdaq 100", "Invesco Nasdaq 100 ETF",
                          "Amazon.com (NASDAQ)", "Nasdaq Composite", "Nasdaq 100 Technology Sector", "China Tech 100",
                          "US 100 oz Gold", "Global Indxx", "Nasdaq-100 Weekend", "Nasdaq 100 Bear")),
                (dow, ("US 30 Year Treasury Bond", "US 30Y T-Bond", "US 300", "Dow Inc", "US30Y", "Dow Jones Transportation",
                       "Wall Street Journal Index", "Weekend Wall Street")),
                (dax, ("MDAX 50", "TecDAX 30", "SDAX", "Adaxio")),
                (spx, ("Plus 500 Ltd", "S&P 500 Volatility Index", "SPDR S&P 500 ETF Trust", "SPX Technologies",
                       "S&P 500 Energy Sector"))):
            for name in names:
                with self.subTest(name=name):
                    self.assertFalse(index_name_matches(product, name))
        for product, names in (
                (nasdaq, ("US Nasdaq 100", "USA NASDAQ 100 Index", "US Tech 100 Index", "USTEC", "US100 Cash", "Nasdaq",
                          "US Nasdaq-100 Index", "NASDAQ 100 Stock Market Index", "US 100 Cash CFD (USD)", "Nasdaq 100 (1 USD per point)", "US100Cash")),
                (dow, ("US Dow Jones 30", "USA Dow Jones IA Index", "US Wall Street 30 Index", "Dow Jones Industrial Average")),
                (dax, ("German Stock Index DAX", "DAX 40 German Stock Index", "Xetra DAX", "German DAX 40", "Germany 40", "DAX Index", "DE40 Cash", "Germany 30")),
                (nikkei, ("Nikkei 225 Stock Average", "Nikkei Stock Average", "Japan Nikkei 225", "Nikkei Index", "Japan 225 Cash", "JP 225")),
                (spx, ("US SPX 500", "USA S&P 500 Index", "US S&P 500", "SPX", "S&P500"))):
            for name in names:
                with self.subTest(name=name):
                    self.assertTrue(index_name_matches(product, name))

    def test_a_position_under_each_code_is_known(self):
        """After the order the platform only shows the code."""
        for product in INDEX_PRODUCTS.values():
            for code in product.codes:
                for ending in ("", ".cash", "+", "_SB"):
                    with self.subTest(code=code + ending):
                        self.assertIs(index_product(code + ending), product)
                        self.assertIs(index_product("#" + code + ending), product)
        for code in ("NDX", "DAX", "DOW", "SPX", "#", ".", "#XAUUSD", "US1000", "S&P500"):
            self.assertIsNone(index_product(code), code)


class PositionCodeTests(unittest.TestCase):
    """The order panel shows the full name only, the position its code only:
    real check before Send, real position list, real confirmation."""

    NAMES = ("Symbol", "Quantity", "Direction", "Entry price", "SL", "TP", "Created (UTC+0)")
    LEFTS = (30, 200, 350, 480, 1000, 1120, 1290, 1390)

    def setUp(self):
        item = patch.dict(products_module._HELD_CODES, clear=True)
        item.start()
        self.addCleanup(item.stop)
        self.config = {"sheet": {"spreadsheet_url": "https://docs.google.com/a"}}
        self.app = self.fresh_app()

    def fresh_app(self, name="Alpha"):
        return PlatformAutomation(self.config, MagicMock(), NS(guard=lambda: None), lambda *_: None, profile_name=name)

    def port(self, symbol, name):
        port = DemoUiBrokerPort(self.app, MagicMock())
        port.set_expected_symbol(symbol)
        port._verify_ctrader_unit = lambda _controls: None
        port._panel_names = lambda _controls, _window: [(name, True)]
        port.inspect_account = lambda *_a, **_k: DemoAccount("cTrader", "1", "", None, True)
        port._account_binding = {("cTrader", "internal"): port.inspect_account()}
        port._close_left_order_window = lambda *_a: None
        return port

    def grid(self, *rows):
        at = lambda left, top, right, bottom: Rect(left=left, top=top, right=right, bottom=bottom, width=lambda: right - left)
        spans = list(zip(self.LEFTS, self.LEFTS[1:]))
        heads = [NS(window_text=lambda n=n: n, rectangle=lambda s=s: at(s[0], 870, s[1], 895)) for n, s in zip(self.NAMES, spans)]
        lines = []
        for number, values in enumerate(rows):
            top = 895 + 25 * number
            cells = [NS(window_text=lambda v=v: v, rectangle=lambda s=s, t=top: at(s[0] + 3, t + 4, s[1] - 3, t + 20),
                        element_info=NS(control_type="Text")) for v, s in zip(values, spans)]
            lines.append(NS(rectangle=lambda t=top: at(20, t, 1390, t + 25), is_visible=lambda: True,
                            descendants=lambda cells=cells, **_k: cells))
        return NS(descendants=lambda control_type=None: heads if control_type == "HeaderItem" else lines,
                  iface_grid=NS(CurrentRowCount=len(rows)), rectangle=lambda: at(20, 870, 1390, 1000))

    def line(self, code, side="Buy", lots="1 Lots", at="01:00:00.111"):
        return (code, lots, side, "100", "90", "110", "28/12/2026 " + at)

    def order(self, symbol, name, code, side="Buy", lots="1 Lots"):
        """-> (the port, the position as LAB takes it after its own order)"""
        port = self.port(symbol, name)
        port._verify_instrument("cTrader", "internal", MAIN, _controls=[])
        port._ctrader_grid = lambda *_a, **_k: self.grid(self.line(code, side, lots))
        return port, port.confirm_new_position("cTrader", "internal", (), "BUY", D("1"), "1")

    def valid(self, position, symbol):
        AutoEntryWorkflow._validate_position(position, "cTrader", "BUY", D("1"), DemoAccount("cTrader", "1", "", None, True), symbol)

    def test_every_way_a_broker_writes_it(self):
        for symbol, name, code in (
                ("NAS100", "Nasdaq 100 Index", "NDX"), ("NAS100", "US TECH 100", "US TECH 100"), ("NAS100", "NAS 100", "NAS100ft"),
                ("NAS100", "Nasdaq 100 Index", "NDX100m"), ("NAS100", "US Tech 100", "USTECm"), ("NAS100", "US 100 Cash", "US100Cash"),
                ("US30", "US 30", "US 30"), ("US30", "US 30 Cash", "US30m"), ("US30", "Wall Street 30", "WALLSTREET"),
                ("SPX500", "USA 500 Index", "USA500IDXUSD"), ("GER40", "Germany 40", "GERMANY 40"), ("GER40", "DAX Index", "GDAXI"),
                ("JPN225", "JP 225", "JP 225"), ("XAUUSD", "Gold vs US Dollar", "GLD SPOT X")):
            with self.subTest(code=code):
                port, position = self.order(symbol, name, code)
                self.valid(position, symbol)
                self.assertTrue(same_symbol(position.symbol, symbol))
                again = port.snapshot_positions("cTrader", "internal")      # before SL/TP, before closing
                self.assertEqual(again, (position,))
                # LAB opened again: still known, and searched for by itself.
                products_module._HELD_CODES.clear()
                self.assertEqual(position_symbol(code), code)
                app = self.fresh_app("Beta")
                self.assertTrue(same_symbol(position_symbol(code), symbol))
                self.assertEqual(ctrader_learned(app.config, "Alpha", "held", "cTrader", "internal", symbol), code)
                if symbol != "XAUUSD":
                    self.assertIn(code.upper(), port.ctrader_symbol_codes("cTrader", "internal", symbol)[:1])

    def test_a_known_code_is_left_alone(self):
        for symbol, name, code in (("XAUUSD", "Gold vs US Dollar", "XAUUSD"), ("XAUUSD", "Gold vs US Dollar", "GOLD"),
                                   ("NAS100", "US Nasdaq 100", "NAS100"), ("NAS100", "US Nasdaq 100", "US100.cash")):
            _port, position = self.order(symbol, name, code)
            self.assertEqual(position.symbol, code)
            self.valid(position, symbol)
        self.assertEqual(products_module._HELD_CODES, {})
        self.assertNotIn("ui", self.config)

    def test_what_another_product_is_called_is_never_learned(self):
        for symbol, name, code in (("NAS100", "US Nasdaq 100", "XAUUSD"), ("NAS100", "US Nasdaq 100", "US30"), ("NAS100", "US Nasdaq 100", "EURUSD"),
                                   ("XAUUSD", "Gold vs US Dollar", "NAS100"), ("XAUUSD", "Gold vs US Dollar", "BTCUSD"), ("XAUUSD", "Gold vs US Dollar", "XAGUSD")):
            _port, position = self.order(symbol, name, code)
            self.assertEqual(position.symbol, code)
            with self.assertRaises(AutomationError):
                self.valid(position, symbol)
        for how in (dict(side="Sell"), dict(lots="2 Lots")):                # not the order LAB sent
            _port, position = self.order("NAS100", "Nasdaq 100 Index", "NDX", **how)
            self.assertEqual(position.symbol, "NDX")
        self.assertEqual(products_module._HELD_CODES, {})

    def test_only_a_name_checked_right_before(self):
        for name in ("Nasdaq Composite", ""):
            port = self.port("NAS100", name)
            with self.assertRaises(AutomationError):
                port._verify_instrument("cTrader", "internal", MAIN, _controls=[])
            port._ctrader_grid = lambda *_a, **_k: self.grid(self.line("NDX"))
            self.assertEqual(port.confirm_new_position("cTrader", "internal", (), "BUY", D("1"), "1").symbol, "NDX")
        port, _position = self.order("NAS100", "Nasdaq 100 Index", "NDX")
        self.assertEqual(port.as_ordered("cTrader", "external", NS(ticket="9", symbol="DAX", direction="BUY", volume=D("1")), "BUY", D("1")).symbol, "DAX")
        self.assertEqual(products_module._HELD_CODES, {"NDX": "NAS100"})

    def test_a_whole_entry_gets_both_sides_in(self):
        """Only one side went in when the position's code was not known."""
        for fast in (False, True):
            for code in ("NDX", "US TECH 100", "NAS100ft", "NAS100"):
                with self.subTest(code=code, fast=fast), tempfile.TemporaryDirectory() as folder:
                    products_module._HELD_CODES.clear()
                    real, broker, logs = self.port("NAS100", "Nasdaq 100 Index"), FakeBrokerPort(), []
                    account = broker.accounts["internal"]
                    real.inspect_account = lambda *_a, **_k: account
                    real._account_binding = {("cTrader", "internal"): account}
                    real._ctrader_grid = lambda *_a, **_k: self.grid(self.line(code))
                    checked, confirmed = broker.verify_order_form, broker.confirm_new_position

                    def check(platform, role, direction, lot):
                        if role == "internal":
                            real._verify_instrument(platform, role, MAIN, _controls=[])
                        checked(platform, role, direction, lot)

                    def confirm(platform, role, before, direction, volume, account_id):
                        if role == "internal":
                            return real.confirm_new_position(platform, role, before, direction, volume, account_id)
                        return replace(confirmed(platform, role, before, direction, volume, account_id), symbol="NAS100")

                    broker.verify_order_form, broker.confirm_new_position = check, confirm
                    side = SideValues(D("1"), D("100"), D("200"))
                    item = TradeInstruction(source_row=1, status="", symbol="NAS100", sheet_direction="BUY", internal=side,
                                            external=side, estimated_price=D("100"), point_size=D("1"), price_digits=1)
                    flow = AutoEntryWorkflow(broker, AutoEntryJournal(Path(folder) / "journal.json"), lambda: None, logs.append)
                    first, second = flow.run(item, "cTrader", "MT5", "A", "https://docs.google.com/a",
                                             sync_sl_tp=False, draw_tv=False, fast_pair=fast)
                    self.assertTrue(same_symbol(first.symbol, "NAS100") and same_symbol(second.symbol, "NAS100"))
                    self.assertEqual(sorted(event[1] for event in broker.events if event[0] == "submit"), ["external", "internal"])

    def test_a_late_second_look_learns_it_too(self):
        port = self.port("NAS100", "Nasdaq 100 Index")
        port._verify_instrument("cTrader", "internal", MAIN, _controls=[])
        port._ctrader_grid = lambda *_a, **_k: self.grid(self.line("NDX"))
        flow = AutoEntryWorkflow(port, MagicMock(), lambda: None, lambda _t: None)
        account = DemoAccount("cTrader", "1", "", None, True)
        position = flow._visual_second_chance("cTrader", "internal", (), "BUY", D("1"), account, "NAS100", "key")
        self.assertTrue(same_symbol(position.symbol, "NAS100"))

    def test_each_scheme_keeps_it(self):
        """Known from 方案 A already: 方案 B, with its own settings, still knows
        its position when LAB is opened again."""
        self.order("NAS100", "Nasdaq 100 Index", "NDX")
        self.config = {"sheet": {"spreadsheet_url": "https://docs.google.com/b"}}
        self.app = self.fresh_app("Beta")
        _port, position = self.order("NAS100", "Nasdaq 100 Index", "NDX")
        self.valid(position, "NAS100")
        products_module._HELD_CODES.clear()
        self.fresh_app("Beta")
        self.assertEqual(position_symbol("NDX"), "NAS100")

    def test_a_wrong_one_is_put_right_by_the_next_order(self):
        products_module._HELD_CODES["DJX"] = "NAS100"
        _port, position = self.order("US30", "US Wall Street 30", "DJX")
        self.valid(position, "US30")
        self.assertEqual(position_symbol("DJX"), "US30")

    def test_broken_or_foreign_settings_are_ignored(self):
        for learned in (None, [], {"x": 1}, {"[1]": {"held": "NDX"}}, {"no json": {"held": "NDX"}}, {'{"a":1}': {"held": "NDX"}},
                        {"[" * 100000: {"held": "NDX"}},
                        {'["A","","cTrader","internal","EURUSD"]': {"held": "NDX"}}, {'["A","","cTrader","internal","NAS100"]': {"held": "XAUUSD"}}):
            load_position_codes({"ui": {"ctrader_learned": learned}})
        load_position_codes(None)
        self.assertEqual(products_module._HELD_CODES, {})


if __name__ == "__main__":
    unittest.main()
