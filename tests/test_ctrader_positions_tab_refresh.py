import unittest
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper.demo_broker_port import DemoUiBrokerPort


class Tab:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def select(self):
        self.calls.append(self.name)


class PositionsTabRefreshTests(unittest.TestCase):
    def setUp(self):
        DemoUiBrokerPort._ctrader_tabs.clear()
        self.calls, self.logs = [], []
        self.port = DemoUiBrokerPort(None, self.logs.append)
        tabs = (Tab("orders", self.calls), Tab("positions", self.calls))
        DemoUiBrokerPort._ctrader_tabs[7] = tabs
        self.patch_find = patch.object(
            DemoUiBrokerPort, "find_ctrader_tabs",
            classmethod(lambda cls, h: cls._ctrader_tabs.setdefault(int(h), tabs)),
        )
        self.patch_find.start()
        self.patch_sleep = patch("trading_helper.demo_broker_port.time.sleep")
        self.patch_sleep.start()

    def tearDown(self):
        self.patch_find.stop()
        self.patch_sleep.stop()
        DemoUiBrokerPort._ctrader_tabs.clear()

    def run_with(self, readable):
        with patch.object(DemoUiBrokerPort, "_ctrader_grid_readable",
                          side_effect=readable):
            self.port.refresh_ctrader_positions_tab(SimpleNamespace(handle=7))

    def test_readable_after_first_toggle_stops(self):
        self.run_with([True])
        self.assertEqual(self.calls, ["orders", "positions"])
        self.assertEqual(self.logs, [])

    def test_unreadable_list_is_toggled_again_with_longer_wait(self):
        with patch("trading_helper.demo_broker_port.time.sleep") as sleep:
            self.run_with([False, True])
        self.assertEqual(self.calls, ["orders", "positions"] * 2)
        self.assertIn(0.5, [c.args[0] for c in sleep.call_args_list])
        self.assertEqual(self.logs, [])

    def test_still_unreadable_warns_at_fill_stage(self):
        self.run_with([False, False])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.logs), 1)
        self.assertIn("持倉表仍讀不到", self.logs[0])

    def test_tabs_not_built_yet_are_waited_for_then_switched(self):
        # Just restored cTrader: the tabs show up a moment later - still switch.
        tabs = DemoUiBrokerPort._ctrader_tabs.pop(7)
        found = iter([None, None, tabs])
        self.patch_find.stop()
        with patch.object(DemoUiBrokerPort, "find_ctrader_tabs",
                          classmethod(lambda cls, h: next(found))):
            self.run_with([False, False, True])
        self.patch_find.start()
        self.assertEqual(self.calls, ["orders", "positions"])
        self.assertEqual(self.logs, [])

    def test_hidden_positions_list_is_shown_before_reading(self):
        # One-side entry reads positions before anything was filled: the
        # Positions tab may not be shown yet - switch to it, then read.
        grid = SimpleNamespace(is_visible=lambda: True,
                               element_info=SimpleNamespace(automation_id="PositionListDataGrid_AId"))
        shown = []
        root = SimpleNamespace(descendants=lambda control_type: list(shown))
        with patch.object(self.port, "_bound", return_value=(None, SimpleNamespace(handle=7))), \
             patch("pywinauto.Desktop", return_value=SimpleNamespace(window=lambda handle: root)), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab",
                          side_effect=lambda win: shown.append(grid)) as refresh:
            self.assertIs(self.port._ctrader_grid("cTrader", "internal"), grid)
        refresh.assert_called_once()

    def test_entry_restores_exact_bound_window_before_tab_recovery(self):
        grid=SimpleNamespace(is_visible=lambda:True,element_info=SimpleNamespace(automation_id='PositionListDataGrid_AId'))
        win=SimpleNamespace(handle=7);shown=[];events=[]
        self.port.automation=SimpleNamespace(windows=SimpleNamespace(focus=lambda w:events.append(('focus',w.handle))),emergency=SimpleNamespace(guard=lambda:None))
        root=SimpleNamespace(descendants=lambda **kw:list(shown))
        def refresh(window):events.append(('refresh',window.handle));shown.append(grid)
        with patch.object(self.port,'_bound',return_value=(None,win)),patch('pywinauto.Desktop',return_value=SimpleNamespace(window=lambda **kw:root)),patch.object(self.port,'refresh_ctrader_positions_tab',side_effect=refresh):
            self.assertIs(self.port._ctrader_grid('cTrader','internal'),grid)
        self.assertEqual(events,[('focus',7),('refresh',7)])

    def test_background_read_never_restores_or_toggles_and_ambiguity_still_blocks(self):
        from unittest.mock import Mock
        from trading_helper.windows import AutomationError
        grid=SimpleNamespace(is_visible=lambda:True,element_info=SimpleNamespace(automation_id='PositionListDataGrid_AId'))
        self.port.automation=SimpleNamespace(windows=SimpleNamespace(focus=Mock()),emergency=SimpleNamespace(guard=lambda:None))
        for count in (0,2):
            self.port.view_only=True
            root=SimpleNamespace(descendants=lambda **kw:[grid]*count)
            with patch.object(self.port,'_bound',return_value=(None,SimpleNamespace(handle=7))),patch('pywinauto.Desktop',return_value=SimpleNamespace(window=lambda **kw:root)),patch.object(self.port,'refresh_ctrader_positions_tab') as refresh:
                with self.assertRaises(AutomationError):self.port._ctrader_grid('cTrader','internal')
            refresh.assert_not_called();self.port.automation.windows.focus.assert_not_called()
        self.port.view_only=False
        with patch.object(self.port,'_bound',return_value=(None,SimpleNamespace(handle=7))),patch('pywinauto.Desktop',return_value=SimpleNamespace(window=lambda **kw:root)),patch.object(self.port,'refresh_ctrader_positions_tab'):
            with self.assertRaisesRegex(AutomationError,'2 個可見清單'):
                self.port._ctrader_grid('cTrader','internal')


if __name__ == "__main__":
    unittest.main()
