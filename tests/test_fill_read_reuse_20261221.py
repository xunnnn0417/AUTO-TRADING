"""進場後加快：場內 SL/TP 核對沿用剛才成交讀回的那一列（使用者 2026-12-21）。
有任何疑慮（太舊、還沒有 SL/TP、之後改過單）就照舊重讀。全部離線，不碰任何平台。"""
import unittest
from decimal import Decimal as D
from unittest.mock import MagicMock, patch

from trading_helper.auto_entry import DemoAccount, Position
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.phase_timing_report import PhaseTimingRun, _ACTIVE_REPORT
from trading_helper.windows import AutomationError


def pos(ticket="T1", sl="4090", tp="4120", direction="BUY", entry="4100"):
    return Position(ticket, "111", "cTrader", "XAUUSD", direction, D("0.1"), D(entry),
                    D(sl) if sl is not None else None, D(tp) if tp is not None else None)


class FillReadReuseTests(unittest.TestCase):
    def setUp(self):
        self.port = DemoUiBrokerPort(MagicMock(), lambda message: None)
        self.port._account_binding[("cTrader", "internal")] = DemoAccount("cTrader", "111", "S", True, True)
        self.reads = []

    def confirm(self, row, baseline=()):
        """The real confirm_new_position, with the list read faked."""
        with patch.object(self.port, "_snapshot_positions_for_fill_confirmation",
                          return_value=tuple(baseline) + (row,)):
            return self.port.confirm_new_position("cTrader", "internal", tuple(baseline),
                                                  row.direction, row.volume, "111")

    def fresh(self, *rows):
        def read(platform, role, **kw):
            self.reads.append((platform, role))
            return rows
        return patch.object(self.port, "snapshot_positions", side_effect=read)

    def test_valid_sl_tp_at_fill_needs_no_second_read(self):
        first = self.confirm(pos())
        with self.fresh(pos()):
            self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(self.reads, [])

    def test_used_once_only(self):
        first = self.confirm(pos())
        with self.fresh(pos()):
            self.port.verify_internal_protection(first, D("-10"), D("20"))
            self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 1)

    def test_sl_tp_not_shown_yet_reads_again(self):
        first = self.confirm(pos(sl=None, tp=None))
        with self.fresh(pos()):
            self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 1)
        # Still missing on the fresh read: refused exactly as before.
        first = self.confirm(pos("T2", sl=None, tp=None), baseline=(pos(),))
        with self.fresh(pos(), pos("T2", sl=None, tp=None)):
            with self.assertRaisesRegex(AutomationError, "沒有有效"):
                self.port.verify_internal_protection(first, D("-10"), D("20"))

    def test_wrong_side_sl_tp_at_fill_reads_again(self):
        first = self.confirm(pos(sl="4120", tp="4090"))
        with self.fresh(pos(sl="4120", tp="4090")):
            with self.assertRaisesRegex(AutomationError, "方向不合理"):
                self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 1)

    def test_old_read_is_not_used(self):
        first = self.confirm(pos())
        row, at = self.port._fill_reads[("cTrader", "T1")]
        self.port._fill_reads[("cTrader", "T1")] = (row, at - 3.5)
        with self.fresh(pos()):
            self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 1)

    def test_another_position_object_reads_again(self):
        # Same ticket, but the caller holds a re-read row (the first one was
        # refused, e.g. a wrong lot): only a fresh read may judge it.
        self.confirm(pos())
        reread = Position("T1", "111", "cTrader", "XAUUSD", "BUY", D("1"), D("4100"), D("4090"), D("4120"))
        with self.fresh(pos(sl=None, tp=None)):
            with self.assertRaisesRegex(AutomationError, "沒有有效"):
                self.port.verify_internal_protection(reread, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 1)

    def test_only_a_ctrader_internal_fill_is_kept(self):
        row = Position("M1", "111", "MT5", "XAUUSD", "BUY", D("0.1"), D("4100"), D("4090"), D("4120"))
        self.port._account_binding[("MT5", "internal")] = DemoAccount("MT5", "111", "S", True, True)
        self.port._account_binding[("cTrader", "external")] = DemoAccount("cTrader", "111", "S", True, True)
        with patch.object(self.port, "_snapshot_positions_for_fill_confirmation", return_value=(row,)):
            self.port.confirm_new_position("MT5", "internal", (), "BUY", D("0.1"), "111")
        with patch.object(self.port, "_snapshot_positions_for_fill_confirmation", return_value=(pos("E1"),)):
            self.port.confirm_new_position("cTrader", "external", (), "BUY", D("0.1"), "111")
        self.assertEqual(self.port._fill_reads, {})

    def test_a_modify_makes_the_fill_read_stale(self):
        first = self.confirm(pos())
        self.port._ticket_role[("cTrader", "T1")] = "internal"
        with self.fresh(), self.assertRaises(AutomationError):   # stops at its own check
            self.port.set_position_sl_tp(first, D("4080"), D("4130"))
        self.assertNotIn(("cTrader", "T1"), self.port._fill_reads)
        with self.fresh(pos()):
            self.port.verify_internal_protection(first, D("-10"), D("20"))
        self.assertEqual(len(self.reads), 2)


class ModifyTimingTests(unittest.TestCase):
    def test_modify_steps_are_timed(self):
        port = DemoUiBrokerPort(MagicMock(), lambda message: None)
        position = Position("9", "111", "MT5", "XAUUSD", "SELL", D("0.2"), D("4100"),
                            D("4110"), D("4080"))
        port._ticket_role[("MT5", "9")] = "external"
        points = {k: {"x_px": 1, "y_px": 1} for k in (
            "trade_tab", "position_order_row", "position_sl_input",
            "position_tp_input", "position_modify_confirm")}
        port.automation.windows.read_edit_value.side_effect = ["4111", "4079"]
        port.automation._normalize_numeric_input.side_effect = lambda read, value: D(read)
        run = PhaseTimingRun("填入兩邊與自動進場", {})
        token = _ACTIVE_REPORT.set(run)
        try:
            with patch.object(port, "snapshot_positions", return_value=(position,)), \
                 patch.object(port, "_bound", return_value=({"points": points}, MagicMock())):
                port.set_position_sl_tp(position, D("4111"), D("4079"))
        finally:
            _ACTIVE_REPORT.reset(token)
        names = [p["phase"] for p in run.phases]
        self.assertEqual(names, ["改單前讀持倉", "改單切交易分頁", "開啟改單視窗",
                                 "改單填入止損", "改單填入止盈", "改單按確認"])
        port.automation.windows.click.assert_called()   # MagicMock windows: nothing real


if __name__ == "__main__":
    unittest.main()
