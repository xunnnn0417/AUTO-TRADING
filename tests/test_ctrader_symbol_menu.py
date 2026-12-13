"""cTrader product menu (2026-12-10 real test on the IC demo): the rows are
not in UIA, IC lists DE40 but nothing for GER40, ESC does not close it.
Offline: fake menu, no real window or click."""
from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper.windows import WindowController, same_symbol_code


class Rect(SimpleNamespace):
    pass


class FakeMenu:
    """Search box + menu; `listing` says what each code lists."""

    def __init__(self, listing):
        self.listing, self.typed, self.open, self.chosen = listing, None, False, None
        self.box = SimpleNamespace(
            iface_value=SimpleNamespace(SetValue=self.type),
            rectangle=lambda: Rect(left=100, top=200, bottom=224),
            parent=lambda: self.menu)
        self.menu = SimpleNamespace(rectangle=self.menu_rect,
                                    parent=lambda: SimpleNamespace(rectangle=lambda: Rect(width=lambda: 1900)))

    def type(self, code):
        self.typed = code

    def menu_rect(self):
        # Seen on the IC demo: nothing listed -> 32 px under the box (above
        # the first row, y 260 here); one row -> 74 px.
        rows = self.listing.get(self.typed)
        return Rect(left=90, right=440, top=150, bottom=224 + (74 if rows else 32),
                    width=lambda: 350)

    def search_box(self, wait=2.0):
        return self.box if self.open else None

    def click(self, x, y, *a, **k):
        if (x, y) == (50, 60):                  # the menu button toggles it
            self.open = not self.open
        elif self.open and (x, y) == (126, 260):  # the first row
            self.chosen, self.open = self.listing.get(self.typed), False


def controller():
    ctrl = WindowController(SimpleNamespace(guard=lambda: None))
    ctrl._wait_point_clear = MagicMock()
    ctrl._uia_find = staticmethod(lambda *_: [])
    return ctrl


class SymbolMenuTests(unittest.TestCase):
    def pick(self, listing, codes):
        menu = FakeMenu(listing)
        ctrl = controller()
        with patch.dict(sys.modules, {"pyautogui": SimpleNamespace(click=menu.click)}), \
                patch("trading_helper.windows.time.sleep"):
            picked = ctrl._ctrader_pick_from_menu(SimpleNamespace(), codes, 50, 60, menu.search_box)
        return picked, menu

    def test_code_with_nothing_listed_is_never_clicked(self):
        picked, menu = self.pick({"DE40": "DE40"}, ["GER40", "DE40", "DAX40"])
        self.assertEqual((picked, menu.chosen), ("DE40", "DE40"))

    def test_nothing_listed_for_any_code_picks_nothing(self):
        picked, menu = self.pick({}, ["GER40", "DAX40"])
        self.assertEqual((picked, menu.chosen), ("", None))
        self.assertTrue(menu.open)            # the caller closes it (button)

    def test_menu_closed_by_its_button_not_esc_when_nothing_picked(self):
        ctrl = controller()
        ctrl.focus = lambda window: window
        ctrl._ctrader_symbol_button = lambda *_: SimpleNamespace(
            rectangle=lambda: Rect(left=40, right=60, top=50, bottom=70))
        menu = FakeMenu({})
        clicks = []

        def click(x, y, *a, **k):
            clicks.append((x, y))
            menu.click(x, y)
        info = SimpleNamespace(automation_id=WindowController.CTRADER_SYMBOL_SEARCH, parent=None)
        with patch.dict(sys.modules, {"pyautogui": SimpleNamespace(click=click)}), \
                patch("trading_helper.windows.time.sleep"), \
                patch("pywinauto.uia_element_info.UIAElementInfo.from_point",
                      side_effect=lambda *_: info if menu.open else None), \
                patch("pywinauto.controls.uiawrapper.UIAWrapper", side_effect=lambda _n: menu.box):
            self.assertEqual(ctrl.ctrader_pick_symbol(SimpleNamespace(), ["GER40"]), "")
        self.assertEqual(clicks, [(50, 60), (50, 60)])   # opened, then shut
        self.assertFalse(menu.open)

    def test_codes_match_case_marks_and_misread_letters(self):
        self.assertTrue(same_symbol_code(" de40 ", "DE40"))
        self.assertTrue(same_symbol_code("US30.", "US30"))
        self.assertTrue(same_symbol_code("DE4O", "DE40"))
        self.assertFalse(same_symbol_code("DE40", "GER40"))
        self.assertFalse(same_symbol_code("", ""))


if __name__ == "__main__":
    unittest.main()
