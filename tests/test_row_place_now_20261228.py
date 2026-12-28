"""12-28: before changing SL/TP (and before closing in MT5) the place of the
position's line is read again: the list may have been dragged higher or lower
since the calibration. Offline: a made-up list, no window and no click."""
from __future__ import annotations

import unittest
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import win32gui

from trading_helper import bulk_close_calibration, close_both, position_calibration
from trading_helper.demo_broker_port import DemoUiBrokerPort, Position
from trading_helper.windows import WindowController, WindowInfo

MAIN = WindowInfo(500, "Example MT5", 100, 50, 1900, 1000)
POINT = {"x_px": 1250, "y_px": 860, "x": 0.65, "y": 0.86, "window_width": 1900, "window_height": 1000}
AT = (1350, 910)                                 # that point on the screen


def cell(dx=0, dy=0):
    return (1260 + dx, 898 + dy, 1440 + dx, 923 + dy)


class RowPlaceTests(unittest.TestCase):
    def setUp(self):
        self.windows = WindowController(NS(guard=lambda: None))
        for item in (patch.object(win32gui, "IsIconic", lambda _h: False),
                     patch.object(win32gui, "GetWindowRect", lambda _h: (100, 50, 2000, 1050))):
            item.start()
            self.addCleanup(item.stop)

    def now(self, mt5, **how):
        with patch.object(position_calibration, "mt5_row_rect", return_value=mt5) as read:
            point = self.windows.row_point_now(MAIN, POINT, **how)
        self.read = read
        return point

    def test_nothing_changes_while_the_place_is_right(self):
        for rect in (cell(), cell(dx=100), cell(dx=-100), cell(dy=8)):     # the SL or the TP cell of that line
            self.assertIs(self.now(rect), POINT)

    def test_a_dragged_list_is_followed(self):
        point = self.now(cell(dy=-120))
        self.assertEqual((point["x_px"], point["y_px"]), (1250, 740))
        self.assertEqual((point["window_width"], point["window_height"]), (1900, 1000))
        self.assertAlmostEqual(point["y"], 0.74)
        self.assertEqual(POINT["y_px"], 860)                               # the calibration itself stays
        point = self.now(cell(dx=-700))                                    # columns hidden
        self.assertEqual((point["x_px"], point["y_px"]), (550, 860))

    def test_unreadable_or_senseless_places_are_not_used(self):
        for rect in (None, (0, 0, 0, 0), cell(dy=-900), cell(dy=200), cell(dx=900)):
            self.assertIs(self.now(rect), POINT)
        with patch.object(position_calibration, "mt5_row_rect", side_effect=RuntimeError("gone")):
            self.assertIs(self.windows.row_point_now(MAIN, POINT), POINT)
        with patch.object(win32gui, "IsIconic", lambda _h: True):
            self.assertIs(self.now(cell(dy=-120)), POINT)

    def test_ctrader_uses_the_place_its_own_read_gave(self):
        self.assertEqual(self.now(None, rect=cell(dy=-60))["y_px"], 800)
        self.read.assert_not_called()

    def test_closing_uses_it_too(self):
        windows = MagicMock()
        windows.row_point_now.return_value = "moved"
        bulk_close_calibration.open_mt5_context(windows, MAIN, POINT)
        windows.right_click.assert_called_once_with(MAIN, "moved")
        windows.focus.return_value = MAIN
        windows.calibrated_place.return_value = (MAIN, 1, 2)
        with patch.object(close_both, "click_mt5_trade_tab"):
            self.assertEqual(close_both.ready_mt5(windows, MAIN, {"position_order_row": POINT}, lambda: ["one"], MagicMock()), "")
        windows.calibrated_place.assert_called_once_with(MAIN, "moved")


class RowRectTests(unittest.TestCase):
    def rect(self, count=2, cells=(1160, 82, 1344, 107), row=0, place=6):
        area = NS(left=27, top=816, right=1920, bottom=963)
        view = NS(class_name=lambda: "SysListView32", control_id=lambda: 10328, is_visible=lambda: True,
                  item_count=lambda: count, rectangle=lambda: area,
                  columns=lambda: [{"subitem": n} for n in (0, 1, 3, 4, 5, 6, 7, 8)][:place + 1],
                  get_item=lambda r, c: NS(rectangle=lambda: NS(left=cells[0], top=cells[1] + 25 * r, right=cells[2], bottom=cells[3] + 25 * r)))
        with patch("pywinauto.Desktop", lambda backend: NS(window=lambda handle: NS(descendants=lambda: [view]))):
            return position_calibration.mt5_row_rect(500, row)

    def test_the_sl_cell_of_the_line(self):
        self.assertEqual(self.rect(), (1187, 898, 1371, 923))
        self.assertEqual(self.rect(row=1), (1187, 923, 1371, 948))
        self.assertIsNone(self.rect(row=2))                                # no such line
        self.assertIsNone(self.rect(place=5))                              # that column is hidden
        self.assertIsNone(self.rect(cells=(1160, 145, 1344, 170)))         # below the edge of the list


class ModifyTests(unittest.TestCase):
    """The double click that opens the modify window goes to the new place."""

    def run_modify(self, platform, moved, ctrader_place=None):
        position = Position("77", "acct", platform, "XAUUSD", "Buy", D("0.01"), D("4100"), None, None)
        clicks, logs = [], []

        class Windows(WindowController):
            def __init__(self): pass
            mt5_close_left = lambda self, *a, **k: []
            click = wait = click_and_type = lambda self, *a, **k: None
            double_click = lambda self, window, point: clicks.append(point)
            wait_for_broker_modify = lambda self, *a, **k: MAIN
            read_edit_value = lambda self, _w, point: "4080" if point == "sl" else "4130"
            def row_point_now(self, window, point, row=0, rect=None):
                clicks.append(("read", rect))
                return moved or point

        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.automation = NS(windows=Windows(), emergency=NS(guard=lambda: None),
                             _normalize_numeric_input=lambda read, _value: D(read))
        port.log = logs.append
        port._ticket_role, port._fill_reads = {(platform, "77"): "internal"}, {}
        port._sent_order_windows, port._pending_modify_windows = {}, {}
        port._ctrader_row_places = ctrader_place or {}
        port.snapshot_positions = lambda *a, **k: (position,)
        points = {"position_order_row": POINT, "position_sl_input": "sl", "position_tp_input": "tp", "position_modify_confirm": "ok"}
        port._bound = lambda *a: ({"points": points}, MAIN)
        port.set_position_sl_tp(position, D("4080"), D("4130"))
        return clicks, logs

    def test_mt5(self):
        moved = dict(POINT, y_px=740)
        clicks, logs = self.run_modify("MT5", moved)
        self.assertEqual(clicks, [("read", None), moved])
        self.assertTrue(any("改用現在的位置" in text for text in logs))
        clicks, logs = self.run_modify("MT5", None)
        self.assertIs(clicks[-1], POINT)
        self.assertFalse(any("改用現在的位置" in text for text in logs))

    def test_ctrader(self):
        clicks, _logs = self.run_modify("cTrader", None, {("internal", "77"): cell()})
        self.assertEqual(clicks, [("read", cell()), POINT])
        clicks, _logs = self.run_modify("cTrader", None, {("internal", "another"): cell()})
        self.assertEqual(clicks, [POINT])                                  # not read: as calibrated


if __name__ == "__main__":
    unittest.main()
