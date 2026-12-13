"""cTrader left on History / Orders: a check that must not be skipped (close
confirmation, next SL) selects Positions and reads again; the 15 s background
read still never touches cTrader. Offline fakes only."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.windows import AutomationError

GRID = NS(is_visible=lambda: True, element_info=NS(automation_id="PositionListDataGrid_AId"))


class HistoryTabTests(unittest.TestCase):
    def setUp(self):
        DemoUiBrokerPort._ctrader_tabs.clear()
        self.addCleanup(DemoUiBrokerPort._ctrader_tabs.clear)
        self.shown = []
        self.positions = Mock(select=Mock(side_effect=lambda: self.shown.append(GRID)))
        self.port = DemoUiBrokerPort(None, lambda _t: None)
        self.port.automation = NS(windows=NS(focus=Mock()), emergency=NS(guard=lambda: None))
        self.port.view_only = True
        root = NS(descendants=lambda **kw: list(self.shown))
        for item in (patch.object(self.port, "_bound", return_value=(None, NS(handle=7))),
                     patch("pywinauto.Desktop", return_value=NS(window=lambda **kw: root)),
                     patch.object(DemoUiBrokerPort, "find_ctrader_tabs",
                                  classmethod(lambda cls, h: (Mock(), self.positions))),
                     patch("trading_helper.demo_broker_port.time.sleep")):
            item.start()
            self.addCleanup(item.stop)

    def test_next_sl_check_switches_to_positions_and_reads(self):
        self.port.restore_minimized = True
        self.assertIs(self.port._ctrader_grid("cTrader", "internal"), GRID)
        self.positions.select.assert_called_once()
        self.port.automation.windows.focus.assert_not_called()

    def test_background_read_leaves_the_tab_alone(self):
        with self.assertRaises(AutomationError):
            self.port._ctrader_grid("cTrader", "internal")
        self.positions.select.assert_not_called()


    def test_stale_tabs_after_restore_are_found_again(self):
        self.port.restore_minimized = True
        calls = []
        stale = Mock(select=Mock(side_effect=RuntimeError("stale")))
        def lookup(cls, h):
            calls.append(h)
            return (Mock(), stale) if len(calls) == 1 else (Mock(), self.positions)
        with patch.object(DemoUiBrokerPort, "find_ctrader_tabs", classmethod(lookup)):
            self.assertIs(self.port._ctrader_grid("cTrader", "internal"), GRID)
        self.assertEqual(len(calls), 2)

if __name__ == "__main__":
    unittest.main()
