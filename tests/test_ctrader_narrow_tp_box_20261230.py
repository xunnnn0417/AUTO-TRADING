"""2026-12-30: every entry stopped with 「tp_input 沒有唯一可讀欄位（找到 0 個）」.

cTrader 5.12.11 draws the Take profit boxes only as wide as their number, so a
short number (76) no longer reaches the spot calibrated on a longer one. A new
sheet has no pip remembered: the first try types 76.09, the box keeps 76, and
the read-back stopped before LAB could switch to the platform's pip by itself.
Offline: the panel below is a fake with the real sizes measured on screen.
"""
import dataclasses
import os
import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper import windows as win_mod
from trading_helper.automation import PlatformAutomation
from trading_helper.calibration_scan import Control, _ctrader_order_suggestions
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.windows import AutomationError, WindowController, WindowInfo

from test_index_products import read

WIN = WindowInfo(1, "cTrader", 0, 0, 1938, 1038)
SPIN = "SpinnerContent_AId"
# calibrated spots (window pixels), as saved by the automatic scan
SPOTS = {"lot_input": (1542, 413, 88), "sl_input": (1537, 487, 115), "tp_input": (1789, 486, 62),
         "sl_checkbox": (1535, 457, 110), "tp_checkbox": (1810, 457, 131),
         "buy_button": (1780, 292, 192), "sell_button": (1576, 292, 192)}


def spots(**changed):
    points = {key: dict(id=key, x_px=x, y_px=y, bounds_width=w, bounds_source="auto_scan",
                        window_width=1938, window_height=1038)
              for key, (x, y, w) in SPOTS.items()}
    points.update(changed)
    return points


class Node:
    def __init__(self, kind, rect, text="", aid="", on=True, enabled=True):
        self.element_info = SimpleNamespace(control_type=kind, automation_id=aid)
        self.rect, self.text, self.on, self.enabled = rect, text, on, enabled

    def rectangle(self):
        return SimpleNamespace(**dict(zip(("left", "top", "right", "bottom"), self.rect)))

    def is_visible(self): return True
    def is_enabled(self): return self.enabled
    def is_selected(self): return self.on
    def get_toggle_state(self): return int(self.on)
    def get_value(self): return self.text
    def window_text(self): return self.text


class Panel:
    """cTrader's order panel: whole pips only, boxes as wide as measured."""
    price = D("3548.52")
    fee = D("6.99")             # a lot; this broker's money rows include it (-12.59 / 62.10 on screen)

    def __init__(self, *, pip="0.01", sl="-100", tp="100", padding_focuses=True):
        self.pip, self.sl, self.tp, self.lot = D(pip), sl, tp, "0.50"
        self.padding_focuses, self.tp_on = padding_focuses, True
        self.focus, self.selected, self.clip, self.writes = None, False, "", []

    def tp_box(self, text, top):
        return (1758, top, 1758 + 7 * len(text) + 7, top + 24)      # 「76」 = 21 wide

    def nodes(self):
        sl, tp, lot = abs(D(self.sl)), abs(D(self.tp)), D(self.lot)
        money = lambda pips, sign: pips * self.pip * 100 * lot + sign * self.fee * lot
        percent = lambda pips, sign: money(pips, sign) / 1000
        out = [Node("Edit", (1498, 405, 1586, 421), self.lot, "QuantityOrVolumeTextBox_AId"),
               Node("Edit", (1681, 402, 1786, 426), "0", SPIN, enabled=False),
               Node("Edit", (1480, 476, 1595, 499), self.sl, SPIN),
               Node("Edit", (1480, 506, 1595, 529), f"{self.price - sl * self.pip:.2f}", SPIN),
               Node("Edit", (1485, 535, 1518, 558), f"-{percent(sl, 1):.2f}", SPIN),
               Node("Edit", (1493, 565, 1539, 588), f"-{money(sl, 1):.2f}", SPIN),
               Node("RadioButton", (1684, 264, 1876, 321)),
               Node("RadioButton", (1480, 264, 1672, 321), on=False),
               Node("CheckBox", (1480, 449, 1590, 466), "Stop loss", "CheckBoxStopLoss_AId"),
               Node("CheckBox", (1744, 449, 1875, 466), "Take profit 1", "CheckBoxTakeProfit_AId", on=self.tp_on),
               Node("Text", (1300, 20, 1500, 40), "$ 100 000.00 · 1:30", win_mod.ACCOUNT_DETAILS_ID)]
        if self.tp_on:
            for text, top in ((self.tp, 474), (f"{self.price + tp * self.pip:.2f}", 504),
                              (f"{percent(tp, -1):.2f}", 535), (f"{money(tp, -1):.2f}", 565)):
                out.append(Node("Edit", self.tp_box(text, top), text, SPIN))
        return out

    # -- what the mouse and keyboard do to it
    def click(self, x, y):
        self.selected = False
        if 395 <= y <= 425 and x < 1610:
            self.focus = "lot"
        elif 470 <= y <= 500 and 1480 <= x <= 1612:
            self.focus = "sl"
        elif 470 <= y <= 500 and 1750 <= x <= 1875:
            if self.padding_focuses or self.tp_box(self.tp, 474)[0] <= x <= self.tp_box(self.tp, 474)[2]:
                self.focus = "tp"

    def hotkey(self, *keys):
        if keys == ("ctrl", "a"):
            self.selected = True
        elif keys == ("ctrl", "v") and self.focus and self.selected:
            self.writes.append((self.focus, self.clip))
            text = self.clip if self.focus == "lot" else str(int(D(self.clip)))
            setattr(self, self.focus, text)


class NarrowBoxTests(unittest.TestCase):
    def controller(self, panel):
        control = WindowController(SimpleNamespace(guard=lambda: None))
        control.focus = MagicMock(return_value=WIN)
        control._wait_point_clear = MagicMock(return_value=False)
        # Never the windows of the computer this runs on (GitHub has no cTrader).
        control.find_all = MagicMock(side_effect=AssertionError("looked for a real window"))
        control.find_calibrated_main = MagicMock(return_value=WIN)
        root = SimpleNamespace(descendants=lambda **_k: panel.nodes())
        for item in (patch("pywinauto.Desktop", return_value=SimpleNamespace(window=lambda **_k: root)),
                     patch("pyautogui.click", side_effect=panel.click),
                     patch("pyautogui.hotkey", side_effect=panel.hotkey),
                     patch("pyperclip.copy", side_effect=lambda text: setattr(panel, "clip", text)),
                     patch.object(win_mod, "UIA_FIELD_SETTLE_SECONDS", 0.2)):
            item.start()
            self.addCleanup(item.stop)
        return control

    def test_the_panel_of_that_moment(self):
        """12-30 的真畫面：-7／76 pips、0.90 手，金額 -12.59／62.10。"""
        panel = Panel(sl="-7", tp="76")
        panel.lot = "0.90"
        got = self.controller(panel).read_fill_snapshot(WIN, spots(), ctrader=True)
        self.assertEqual(got["values"], {"lot_input": "0.90", "sl_input": "-7", "tp_input": "76"})
        self.assertEqual((got["risk_rows"]["sl_money"], got["risk_rows"]["tp_money"]), ("-12.59", "62.11"))

    def test_a_short_number_is_still_read(self):
        for tp in ("5", "76", "760", "7609", "76090"):
            with self.subTest(tp=tp):
                got = self.controller(Panel(tp=tp)).read_fill_snapshot(WIN, spots(), ctrader=True)
                self.assertEqual(got["values"], {"lot_input": "0.50", "sl_input": "-100", "tp_input": tp})
                self.assertTrue(got["risk_rows"]["tp_price"])

    def test_a_spot_picked_by_hand_in_the_middle_of_the_spinner(self):
        hand = dict(id="tp_input", x_px=1812, y_px=486, window_width=1938, window_height=1038)
        on_the_number = dict(hand, x_px=1788, bounds_width=35, bounds_source="manual_uia")
        for point in (hand, on_the_number):
            got = self.controller(Panel(tp="76")).read_fill_snapshot(WIN, spots(tp_input=point), ctrader=True)
            self.assertEqual(got["values"]["tp_input"], "76")
        self.assertEqual(self.controller(Panel(tp="76")).read_edit_value(WIN, spots()["tp_input"]), "76")

    def test_never_another_box(self):
        """止盈關掉、面板移過位置、不是數字格：照舊停下來，不拿別格的數字。"""
        off, moved = Panel(tp="76"), Panel(tp="76")
        off.tp_on = False
        moved.tp_box = lambda text, top: (1730, top, 1730 + 7 * len(text) + 7, top + 24)
        other = Panel(tp="76")
        nodes = other.nodes
        def renamed():
            out = nodes()
            for node in out:
                if node.rect[0] == 1758:
                    node.element_info.automation_id = "Other_AId"
            return out
        other.nodes = renamed
        hand = dict(id="tp_input", x_px=1812, y_px=486, window_width=1938, window_height=1038)
        close = dict(hand, x_px=1690)      # a panel pulled narrow: the stop loss box is near
        for name, panel, points in (("off", off, spots()), ("off, by hand", off, spots(tp_input=hand)),
                                    ("off, narrow panel", off, spots(tp_input=close)),
                                    ("moved", moved, spots()), ("not a number box", other, spots())):
            with self.subTest(name):
                with self.assertRaisesRegex(AutomationError, "tp_input 沒有唯一可讀欄位（找到 0 個）"):
                    self.controller(panel).read_fill_snapshot(WIN, points, ctrader=True)

    def test_typing_goes_into_the_box_itself_once_it_is_known(self):
        panel = Panel(tp="76", padding_focuses=False)
        control, point = self.controller(panel), spots()["tp_input"]
        control.read_fill_snapshot(WIN, spots(), ctrader=True)
        control.click_and_type(WIN, point, "7609")
        self.assertEqual(panel.tp, "7609")
        control.read_fill_snapshot(WIN, spots(), ctrader=True)      # reaches the spot again
        self.assertEqual(control._shrunk_boxes, {})

    def fill(self, panel):
        config = {"platforms": {"cTrader": {"window_title": {"internal": "cTrader", "external": "cTrader"},
                                            "points": spots()}},
                  "sheet": {"spreadsheet_url": "https://docs.google.com/new"}}
        self.logs = []
        control = self.controller(panel)
        control.ctrader_order_panel_to_top = MagicMock(return_value=False)
        control.click = MagicMock()
        control.read_text = MagicMock(return_value="")
        automation = PlatformAutomation(config, control, MagicMock(), self.logs.append, profile_name="Alpha")
        automation._window_for_point = lambda *_a: WIN
        item = read("黃金")
        item = dataclasses.replace(item, internal=dataclasses.replace(
            item.internal, lot=D("0.90"), sl_points=D("-7.39"), tp_points=D("76.09")))
        os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
             patch.object(PlatformAutomation, "_ctrader_product_ready", return_value="same"), \
             patch.object(PlatformAutomation, "_ctrader_still_this_product"), \
             patch.object(PlatformAutomation, "_ensure_ctrader_risk_fields"), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab"), \
             patch.object(DemoUiBrokerPort, "_verify_instrument"), \
             patch.object(DemoUiBrokerPort, "_fresh_form_controls", return_value=[]), \
             patch.object(control, "find", return_value=WIN):
            automation.fill("cTrader", "internal", item)
        return automation

    def test_first_entry_with_a_new_sheet_finds_the_pip_by_itself(self):
        """剛剛那次：止盈 76.09 被收成 76 → 自動改用 0.01 重填成 7609，並記住。"""
        for padding in (True, False):
            for before in ("7609", "76"):
                with self.subTest(padding_focuses=padding, box_before=before):
                    panel = Panel(tp=before, padding_focuses=padding)
                    automation = self.fill(panel)
                    self.assertEqual((D(panel.lot), panel.sl, panel.tp), (D("0.90"), "-739", "7609"))
                    self.assertEqual(automation.learned_ctrader("pip", "cTrader", "internal", "GOLD"), "0.01")
                    self.assertTrue(any("止損金額核對通過" in line for line in self.logs))

    def test_a_platform_where_one_pip_is_one_dollar_keeps_a_short_number(self):
        panel = Panel(pip="1", tp="76")
        real = Panel.hotkey
        def decimals(*keys):                                   # this one takes 76.09 as typed
            if keys == ("ctrl", "v") and panel.focus in ("sl", "tp"):
                panel.writes.append((panel.focus, panel.clip))
                setattr(panel, panel.focus, panel.clip)
            else:
                real(panel, *keys)
        panel.hotkey = decimals
        self.fill(panel)
        self.assertEqual((panel.sl, panel.tp), ("-7.39", "76.09"))
        self.assertEqual(len(panel.writes), 3)

    def test_modify_window_calibration_counts_a_short_pips_box_as_a_row(self):
        """改單視窗：點數只有一兩位時，價格格仍是第二列，不能選到 %。"""
        from trading_helper import position_calibration
        for pips in ("5", "76", "760", "7609"):
            for scale in (1.0, 1.25, 1.5):
                with self.subTest(pips=pips, scale=scale):
                    panel = Panel(sl="-739", tp=pips)
                    nodes = [node for node in panel.nodes() if node.element_info.control_type != "Edit"
                             or (node.enabled and node.element_info.automation_id == SPIN)]
                    root = SimpleNamespace(descendants=lambda control_type=None, **_k: [
                        node for node in nodes if control_type in (None, node.element_info.control_type)])
                    with patch("pywinauto.Desktop", return_value=SimpleNamespace(window=lambda **_k: root)), \
                         patch.object(win_mod, "windows_scale", return_value=scale):
                        report = position_calibration.scan_open_modify_dialog(
                            1, "cTrader", (("position_sl_input", "止損"), ("position_tp_input", "止盈")))
                    price = f"{panel.price + D(pips) * panel.pip:.2f}"
                    self.assertEqual(report.candidates["position_tp_input"].rect, panel.tp_box(price, 504))
                    self.assertEqual(report.candidates["position_sl_input"].rect, (1480, 506, 1595, 529))

    def test_calibration_finds_a_box_with_one_digit(self):
        def control(kind, aid, rect):
            return Control(kind=kind, name="", automation_id=aid, rect=rect, enabled=True, visible=True)
        base = [control("Edit", "QuantityOrVolumeTextBox_AId", (1498, 405, 1586, 421)),
                control("CheckBox", "CheckBoxStopLoss_AId", (1480, 449, 1590, 466)),
                control("CheckBox", "CheckBoxTakeProfit_AId", (1744, 449, 1875, 466)),
                control("Edit", SPIN, (1480, 476, 1595, 499)), control("Edit", SPIN, (1480, 506, 1595, 529))]
        for text in ("5", "76", "7609"):
            boxes = [control("Edit", SPIN, (1758, top, 1772 + 7 * (len(text) - 1), top + 24)) for top in (474, 504)]
            found = _ctrader_order_suggestions(base + boxes)
            self.assertEqual(found["tp_input"].rect, boxes[0].rect, text)


if __name__ == "__main__":
    unittest.main()
