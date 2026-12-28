"""12-28: cTrader showed the Nasdaq under another code; LAB typed the first code
it knew, took another product and then said it could not find it.

The real search, choice and name check with a made-up cTrader. No window, click
or order."""
from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper import automation as automation_module
from trading_helper.automation import PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.products import INDEX_PRODUCTS, index_name_matches, index_product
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
        products = {"NDAQ": "Nasdaq Inc", "QQQ": "Invesco Nasdaq 100 ETF"}
        for readable in (True, False):
            shown, told = self.switch("NAS100", products, readable=readable, by_name=True)
            self.assertIn("Nasdaq Inc", told)
            self.assertIn("請在 cTrader 右邊下單面板手動選 那斯達克 100", told)
            self.assertEqual(self.app.switched_products, {})
            self.assertEqual(self.app.learned_ctrader("code", "cTrader", "internal", "NAS100"), "")
        _shown, told = self.switch("NAS100", {"EURUSD": "Euro vs US Dollar"}, readable=False)
        self.assertIn("NAS100、USTEC、US100", told)
        self.assertIn("都搜尋不到", told)

    def test_a_slow_menu_is_not_searched_again(self):
        self.assertEqual(self.switch("NAS100", {"NAS100": "US Nasdaq 100"}, readable=False, slow=6), ("US Nasdaq 100", ""))
        self.assertEqual(self.fake.words, ["NAS100"])

    def test_gold_is_searched_as_ever(self):
        self.assertEqual(self.switch("XAUUSD", {"XAUUSD": "Gold vs US Dollar"}, readable=False, shown="US Nasdaq 100"),
                         ("Gold vs US Dollar", ""))
        self.assertEqual(self.fake.words, ["XAUUSD"])

    def test_names_that_are_something_else(self):
        nasdaq, dow, spx = (INDEX_PRODUCTS[code] for code in ("NAS100", "US30", "SPX500"))
        for product, names in (
                (nasdaq, ("Nasdaq Inc", "US 1000 Small Cap", "Nasdaq 100 Future", "US Nasdaq 100 Mar 27",
                          "ProShares UltraPro Nasdaq 100 3x", "E-mini Nasdaq 100", "Invesco Nasdaq 100 ETF")),
                (dow, ("US 30 Year Treasury Bond", "US 30Y T-Bond", "US 300", "Dow Inc")),
                (spx, ("Plus 500 Ltd", "S&P 500 Volatility Index", "SPDR S&P 500 ETF Trust"))):
            for name in names:
                with self.subTest(name=name):
                    self.assertFalse(index_name_matches(product, name))
        for product, names in (
                (nasdaq, ("US Nasdaq 100", "USA NASDAQ 100 Index", "US Tech 100 Index", "USTEC", "US100 Cash")),
                (dow, ("US Dow Jones 30", "USA Dow Jones IA Index", "US Wall Street 30 Index")),
                (spx, ("US SPX 500", "USA S&P 500 Index", "US S&P 500"))):
            for name in names:
                with self.subTest(name=name):
                    self.assertTrue(index_name_matches(product, name))

    def test_a_position_under_each_code_is_known(self):
        """After the order the platform only shows the code."""
        for product in INDEX_PRODUCTS.values():
            for code in product.aliases:
                for ending in ("", ".cash", "+", "_SB"):
                    with self.subTest(code=code + ending):
                        self.assertIs(index_product(code + ending), product)


if __name__ == "__main__":
    unittest.main()
