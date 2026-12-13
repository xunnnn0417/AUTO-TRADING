"""手機回到畫面不再整個重連、同步中只顯示一種狀態、同步中選的階段／方案先排隊、
持倉方案隨時可切；讀表的 A12/A20/E12 沿用同一次讀到的資料。

Stubbed sheets and an isolated local server only: no Google, no platform.
"""
import json
import unittest
from unittest.mock import patch

from PySide6.QtNetwork import QAbstractSocket, QNetworkRequest
from PySide6.QtCore import QUrl
from PySide6.QtWebSockets import QWebSocket

import test_mobile_remote as mobile   # module import: its own tests are not re-collected here
from test_pending_direction_20261211 import ReadingMixin
from trading_helper.operation_state import refresh
from trading_helper.remote_mobile import JS as PAGE
from trading_helper.sheet_balance_sync import SheetBalanceSync
from trading_helper.sheets import SheetReader


class ResumePingTests(mobile.MobileTransportTests):
    def test_resume_ping_is_answered_with_the_state_on_the_open_socket(self):
        status, headers, _ = self.pair()
        self.assertEqual(status, 200)
        socket = QWebSocket(self.server.local_origin)
        self.addCleanup(socket.close)
        messages = []
        socket.textMessageReceived.connect(lambda raw: messages.append(json.loads(raw)))
        request = QNetworkRequest(QUrl(self.server.local_origin.replace("http", "ws")+"/ws"))
        request.setRawHeader(b"Cookie", headers["Set-Cookie"].split(";")[0].encode())
        socket.open(request)
        self.assertTrue(mobile.wait_for(lambda: bool(messages)), socket.errorString())
        messages.clear()
        socket.sendTextMessage(json.dumps({"type": "ping", "echo": 5, "state": True}))
        self.assertTrue(mobile.wait_for(lambda: len(messages) >= 2))
        self.assertEqual([m["type"] for m in messages[:2]], ["pong", "state"])
        self.assertEqual(messages[1]["state"]["value"], "測試")
        messages.clear()
        socket.sendTextMessage(json.dumps({"type": "ping", "echo": 6}))     # a plain ping: pong only
        self.assertTrue(mobile.wait_for(lambda: bool(messages)))
        mobile.QTest.qWait(150)
        self.assertEqual([m["type"] for m in messages], ["pong"])
        # Close it while the server is still up: left open into tearDown it
        # aborted the next HTTP test of the unittest run (GitHub, 2026-12-13).
        socket.close()
        self.assertTrue(mobile.wait_for(lambda: socket.state() == QAbstractSocket.UnconnectedState))

    def test_page_probes_with_state_and_keeps_the_socket_on_pong(self):
        self.assertIn('{type:"ping",echo:Date.now(),state:true}', PAGE)
        self.assertIn('if(message.type==="pong"||message.type==="heartbeat"||message.type==="live")return;', PAGE)


class PhoneQueueTests(ReadingMixin, mobile.MobileDesktopAdapterTests):
    def load_stages(self):
        from trading_helper.sheet_preferences import TradeSheetSettings
        settings = TradeSheetSettings('第一階段', ('第一階段', '真金階段'), dict(C2=False, B6=False, E14=True))
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(), settings, ''))

    def test_whole_sync_shows_one_label(self):
        self.load_stages()
        manager = self.w._sheet_balance_sync()
        for phase in ("queued", "sheet", "ready"):
            manager.phase = phase
            if phase == "sheet":
                self.start_reading("sheet")
            else:
                self.w._active_tasks = 0
            self.controller.tick()
            self.assertEqual(self.controller.server.state["health"], "同步中", phase)
        manager.phase = None
        self.w._parameter_write_active = True          # a real write is still 「執行中」
        try:
            self.controller.tick()
            self.assertEqual(self.controller.server.state["health"], "執行中")
        finally:
            self.w._parameter_write_active = False

    def test_stage_picked_during_the_sync_waits_then_runs(self):
        self.load_stages()
        self.start_reading()
        refresh(self.w)
        self.controller.tick()
        state = self.controller.server.state
        self.assertTrue(state["stage_enabled"])
        self.assertTrue(state["profile_enabled"])
        with patch.object(self.w, "_confirm_trade_setting") as change:
            self.command("stage", {"value": "真金階段"}, revision=-1)   # revisions move during a sync
            self.assertEqual(self.replies[-1].get("status"), "accepted")
            self.controller.tick()
            self.assertEqual(self.controller.server.state["health"], "排隊中")
            change.assert_not_called()                  # never during the read
            self.stop_reading()
            refresh(self.w)
            self.controller.tick()
            change.assert_called_once_with('A4', '真金階段')

    def test_queued_choice_gives_up_after_waiting_too_long(self):
        self.load_stages()
        self.start_reading()
        refresh(self.w)
        with patch.object(self.w, "_confirm_trade_setting") as change:
            self.command("stage", {"value": "真金階段"}, revision=-1)
            self.controller.active["queued"] -= 100
            self.controller.tick()
        change.assert_not_called()
        self.assertIsNone(self.controller.active)
        self.assertEqual(self.replies[-1]["type"], "result")
        self.assertIn("本次未切換", json.dumps(self.replies[-1], ensure_ascii=False))

    def test_live_profile_switch_is_never_blocked(self):
        self.w.live_pnl_payload = {"profile": self.w.profiles.active_name,
                                   "choices": [self.w.profiles.active_name, "第二方案"]}
        self.w._parameter_write_active = True
        try:
            with patch.object(self.w, "set_live_preference") as show:
                self.command("live_profile", {"name": "第二方案"}, revision=-1)
            show.assert_called_once_with("第二方案")
            self.assertEqual(self.replies[-1].get("status"), "applied")
        finally:
            self.w._parameter_write_active = False


class SyncWaitReasonTests(unittest.TestCase):
    def test_wait_reason_names_the_operation(self):
        class App:
            _active_tasks = 1
            _active_task_name = "讀取中"
            _parameter_write_active = _parameter_write_pending = _trade_settings_busy = False
            _update_in_progress = _fill_waiting_for_sheet = _balance_read_running = False
            def _next_sl_busy(self):
                return False
        sync = SheetBalanceSync.__new__(SheetBalanceSync)
        sync.app = App()
        self.assertEqual(sync.operation_reason(), "task:讀取中")
        sync.app._active_tasks = 0
        sync.app._balance_read_running = True
        self.assertEqual(sync.operation_reason(), "balance_read_running")
        sync.app._balance_read_running = False
        self.assertEqual(sync.operation_reason(), "")
        self.assertFalse(sync.operation_busy())


class SameReadNotesTests(unittest.TestCase):
    def test_a12_a20_e12_come_from_the_rows_read_just_fetched(self):
        reader = SheetReader()
        config = {"mode": "service_account", "spreadsheet_url": "u", "worksheet": "交易",
                  "data_layout": "cells"}
        rows = [[""] * 5 for _ in range(20)]
        rows[11][0] = "今日提醒"            # A12
        rows[11][4] = "保證金不足"          # E12
        with patch.object(reader, "_fetch_rows", return_value=rows), \
                patch.object(reader, "_read_cells", return_value="instruction"), \
                patch.object(reader, "read_a1_values") as request:
            self.assertEqual(reader.read(config), "instruction")
            notes = reader.read_a1_values_after_read(config, ["A12", "A20", "E12"])
            request.assert_not_called()          # no second request
        self.assertEqual(notes, {"A12": "今日提醒", "A20": "", "E12": "保證金不足"})
        other = dict(config, worksheet="別的分頁")
        with patch.object(reader, "read_a1_values", return_value={"A12": "x"}) as request:
            reader.read_a1_values_after_read(other, ["A12"])
        request.assert_called_once()             # another sheet: a normal read

    def test_a_failed_read_never_leaves_old_rows_behind(self):
        reader = SheetReader()
        config = {"mode": "service_account", "spreadsheet_url": "u", "data_layout": "cells"}
        reader._last_read.rows = (reader._rows_key(config), [["舊"]])
        with patch.object(reader, "_fetch_rows", side_effect=RuntimeError("離線")):
            with self.assertRaises(RuntimeError):
                reader.read(config)
        with patch.object(reader, "read_a1_values", return_value={"A1": "新"}) as request:
            self.assertEqual(reader.read_a1_values_after_read(config, ["A1"]), {"A1": "新"})
        request.assert_called_once()


for _base, _cls in ((mobile.MobileTransportTests, ResumePingTests),
                    (mobile.MobileDesktopAdapterTests, PhoneQueueTests)):
    for _name in [n for n in vars(_base) if n.startswith("test_")]:
        setattr(_cls, _name, None)
del _base, _cls, _name   # module names pytest would otherwise collect as test classes

if __name__ == "__main__":
    unittest.main()
