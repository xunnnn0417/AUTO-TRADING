"""選方案平倉: positions from what the helper already knows; the second side
is pressed only once the first is really closed."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from trading_helper.close_history import CloseHistory
from trading_helper.close_selection import QuickPort


def config(mt5="111", ctrader="222"):
    return {"platforms": {"MT5": {"account_number": {"external": mt5}},
                          "cTrader": {"account_number": {"internal": ctrader}}}}


class QuickPortTests(unittest.TestCase):
    def app(self, **kw):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return NS(close_history=CloseHistory(Path(folder.name) / "h.json"), **kw)

    def test_mt5_comes_from_the_live_reads_without_reading_again(self):
        monitor = NS(_open={("T", "111", "s"): {7: "A"}}, _read_at={("T", "111", "s"): time.monotonic()},
                     _directions={7: "SELL"})
        port = Mock()
        quick = QuickPort(self.app(_live_pnl_monitor=monitor), "A", config(), port)
        positions = quick.snapshot_positions("MT5", "external")
        self.assertEqual([(p.ticket, p.direction, p.account_id) for p in positions], [("7", "SELL", "111")])
        port.snapshot_positions.assert_not_called()

    def test_stale_live_read_falls_back_to_the_full_read(self):
        monitor = NS(_open={("T", "111", "s"): {7: "A"}}, _read_at={("T", "111", "s"): time.monotonic() - 60},
                     _directions={7: "SELL"})
        port = Mock()
        QuickPort(self.app(_live_pnl_monitor=monitor), "A", config(), port).snapshot_positions("MT5", "external")
        port.snapshot_positions.assert_called_once_with("MT5", "external")

    def test_ctrader_reads_only_the_close_all_button(self):
        app = self.app()
        app.close_history.record_entry("A", internal_dir="BUY", external_dir="SELL", balance_before="1")
        port = Mock()
        port._bound.return_value = ({}, "window")
        with patch("trading_helper.bulk_close_calibration.ctrader_close_all_state", return_value=(None, "Close 2")):
            positions = QuickPort(app, "A", config(), port).snapshot_positions("cTrader", "internal")
        self.assertEqual([p.direction for p in positions], ["BUY", "BUY"])
        port.snapshot_positions.assert_not_called()
        with patch("trading_helper.bulk_close_calibration.ctrader_close_all_state", return_value=(None, "Nothing to close")):
            self.assertEqual(QuickPort(app, "A", config(), port).snapshot_positions("cTrader", "internal"), [])

    def test_ctrader_position_not_from_the_helper_reads_the_list(self):
        port = Mock()
        port._bound.return_value = ({}, "window")
        with patch("trading_helper.bulk_close_calibration.ctrader_close_all_state", return_value=(None, "Close 1")):
            QuickPort(self.app(), "A", config(), port).snapshot_positions("cTrader", "internal")
        port.snapshot_positions.assert_called_once_with("cTrader", "internal")


class OneAfterTheOtherTests(unittest.TestCase):
    def test_both_are_checked_then_each_is_pressed_and_confirmed_in_turn(self):
        from trading_helper import close_both
        order = []

        def ctrader(*_a, confirm_later=None, **_k):
            order.append("press cTrader")
            confirm_later.append(lambda: (order.append("check cTrader"), "cTrader：已平倉，並確認無剩餘持倉。")[1])
            return close_both.CONFIRM_PENDING

        def mt5(*_a, confirm_later=None, **_k):
            order.append("press MT5")
            confirm_later.append(lambda: (order.append("check MT5"), "MT5：已平倉，並確認無剩餘持倉。")[1])
            return close_both.CONFIRM_PENDING
        from trading_helper import gui
        results, emitted = [], []
        ready = lambda name: lambda *_a: (order.append("ready " + name), "")[1]
        app = NS(emergency=NS(guard=lambda: None), windows=Mock(), store=NS(data={}), log=lambda *_: None,
                 signals=NS(close_both_result=NS(emit=emitted.append)), _close_account_aliases={})
        app._close_one_side = lambda *a, **k: gui.TradingHelperApp._close_one_side(app, *a, **k)
        plan = [("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {"position_order_row": {"x": 1}})]
        with patch.object(close_both, "close_ctrader", ctrader), patch.object(close_both, "close_mt5", mt5), \
             patch.object(close_both, "ready_ctrader", ready("cTrader")), patch.object(close_both, "ready_mt5", ready("MT5")), \
             patch.object(gui, "_bound_broker_main", return_value="main"), \
             patch("trading_helper.mouse_guard.PhysicalMouseGuard"), \
             patch.object(gui, "DemoUiBrokerPort", Mock()):
            gui.TradingHelperApp._run_close_both_sides(app, plan, results)
        self.assertEqual(order, ["ready MT5", "ready cTrader", "press cTrader", "check cTrader", "press MT5", "check MT5"])
        self.assertIn("場內 cTrader：已平倉", emitted[0])
        self.assertIn("場外 MT5：已平倉", emitted[0])
