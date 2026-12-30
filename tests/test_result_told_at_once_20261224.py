"""使用者 2026-12-24：同步沒完成、單獨按同步，手機都沒通知，點回去才知道。

結果視窗開著等人關時就要推；單獨按同步，成功失敗都有快訊和通知。
MT5 改單視窗剛好自己關掉，不再當成同步沒完成。只用假資料，不碰平台。"""
import json
import subprocess
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import test_mobile_notifications as push_fixture
import test_mobile_remote
from test_models import FakeEmergency, valid_values
from trading_helper import gui
from trading_helper.automation import PlatformAutomation
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.models import TradeInstruction
from trading_helper.remote_mobile import ASSETS
from trading_helper.windows import AutomationError, EmergencyStopped, WindowController, WindowInfo

SYNC = "同步場外止盈止損"
UNSYNCED = dict(title="雙邊開倉已確認，場外 SL／TP 同步未完成", message="…", success=False,
                push=dict(title="場外 SL／TP 同步未完成", body="兩邊已進場 · 請回 LAB 核對"))


class PhoneActionTests(unittest.TestCase):
    _adapter = test_mobile_remote.MobileDesktopAdapterTests
    setUpClass = _adapter.__dict__["setUpClass"]
    tearDown = _adapter.tearDown
    command = _adapter.command

    def setUp(self):
        self._adapter.setUp(self)
        self.push = patch.object(self.w, "_push_trade_message").start()
        self.flash = patch.object(self.w, "_flash_with_phone").start()
        self.addCleanup(patch.stopall)
        box = self.w.auto_entry_on_fill_both
        box.blockSignals(True)
        box.setChecked(True)
        box.blockSignals(False)

    def begin(self, action, **item):
        self.command("refresh_news")
        self.controller.active.update(item, action=action)
        return self.controller

    def look(self, box=True, working=False, times=3):
        """LAB looks at its screen (every 150 ms), 0.7 s after the work ended."""
        c = self.controller
        state = dict(c.snapshot(), dialog=dict(id="box", title="結果") if box else None)
        for _ in range(times):
            c.last_work = c.last_busy = time.monotonic() - 1
            with patch.object(c, "snapshot", return_value=state), patch.object(c, "_working", return_value=working), \
                    patch.object(c.server, "publish"):
                c.tick()

    def ended(self, name, status="completed"):
        self.w.signals.remote_task_result.emit(dict(name=name, status=status))

    # -- 填入兩邊 -------------------------------------------------------------
    def test_not_synced_is_told_while_the_box_is_still_open(self):
        c = self.begin("fill_both", entered_tag="entry-1")
        c._report(UNSYNCED)
        self.look(working=True)
        self.push.assert_not_called()           # still at work
        self.ended("填入兩邊", "failed")
        self.look()
        self.push.assert_called_once_with("場外 SL／TP 同步未完成", "兩邊已進場 · 請回 LAB 核對")
        self.assertIsNotNone(c.active)          # the box is still there
        self.look(box=False)                    # closed an hour later: nothing more
        self.assertIsNone(c.active)
        self.push.assert_called_once()

    def test_a_question_is_not_a_result(self):
        self.begin("fill_both", asked=True)
        self.ended("填入兩邊", "waiting")
        self.look()
        self.push.assert_not_called()

    def test_stopped_before_anything_was_sent(self):
        self.begin("fill_both", errors=["找不到平台視窗"])
        self.ended("填入兩邊", "failed")
        self.look()
        self.push.assert_called_once_with("沒有進場", "填入沒有完成，沒有送單 · 請回 LAB 處理")
        self.push.reset_mock()
        self.controller._order_pressed()                                        # 再填入兩邊
        self.controller._report(UNSYNCED)
        self.ended("填入兩邊", "failed")
        self.look()
        self.push.assert_called_once_with("場外 SL／TP 同步未完成", "兩邊已進場 · 請回 LAB 核對")

    def test_an_error_after_the_order_never_says_nothing_was_sent(self):
        self.begin("fill_both", errors=["讀不到持倉"], order_pressed=True)
        self.ended("填入兩邊", "failed")
        self.look()
        self.push.assert_called_once_with("進場結果待確認", "請回 LAB 核對兩邊")

    def test_one_side_then_its_follow_up_each_in_its_own_words(self):
        half = dict(title="…", message="…", success=False, push=dict(title="場外尚未確認進場", body="b"))
        for after, status, expected in (
                (dict(title="缺少的一邊已補進並核對", message="單號 1", success=True), "completed",
                 [("缺少的一邊已補進並核對", "單號 1")]),
                (dict(title="已平倉並確認兩邊皆無持倉", message="…", success=True, _half_closed=dict(follows=True)),
                 "completed", []),
                (dict(title="已平倉並確認兩邊皆無持倉", message="…", success=True, _half_closed=dict(follows=False)),
                 "completed", [("已平倉並確認兩邊皆無持倉", "…")]),
                (None, "failed", [("進場結果待確認", "請回 LAB 核對兩邊")])):
            with self.subTest(status):
                self.push.reset_mock()
                c = self.begin("fill_both")
                c._report(half)
                self.ended("填入兩邊", "failed")
                self.look()
                self.push.assert_called_once_with("場外尚未確認進場", "b")
                c._order_pressed()
                if after:
                    with patch("trading_helper.half_entry.balance_follows", lambda _app, info: info["follows"]):
                        c._report(after)
                else:
                    c._error("讀不到持倉")
                self.ended("異常後平倉", status)
                self.look()
                self.assertEqual([call.args for call in self.push.call_args_list],
                                 [("場外尚未確認進場", "b"), *expected])
                self.look(box=False)
                self.assertEqual(self.push.call_count, 1 + len(expected))

    def test_other_work_meanwhile_is_not_a_second_result(self):
        self.begin("fill_both")._report(UNSYNCED)
        self.ended("填入兩邊", "failed")
        self.look()
        for name in ("讀取餘額", SYNC):          # e.g. pressed on the computer
            self.ended(name)
            self.look()
        self.push.assert_called_once()

    def test_an_error_raised_by_the_window_itself_does_not_wait_for_its_box(self):
        seen = []
        self.begin("fill_both")

        def box(*_args):
            self.look()
            seen.extend(call.args for call in self.push.call_args_list)
        with patch.object(gui.QMessageBox, "critical", side_effect=box):
            self.w.signals.error.emit("手數換算不同，沒有送單；請確認後再操作一次。")
        self.assertEqual(seen, [("沒有進場", "填入沒有完成，沒有送單 · 請回 LAB 處理")])

    # -- 單獨按同步 ------------------------------------------------------------
    def synced(self, **done):
        self.w._manual_sync_done = dict(dict(sl="3628.10", tp="3660.00", internal=False, mismatch=False, left=""), **done)
        self.ended(SYNC)

    def test_synced_from_the_phone_flashes_and_pushes(self):
        self.begin("sync")
        self.synced()
        self.flash.assert_called_once_with(
            "場外 SL／TP 已同步\n場外止損 3628.10 · 止盈 3660.00", gui.ENTRY_DONE_TOAST_MS, floating=True)
        self.look(box=False)
        self.push.assert_called_once_with("場外 SL／TP 已同步", "場外止損 3628.10 · 止盈 3660.00")
        self.assertIsNone(self.controller.active)

    def test_synced_from_the_computer_flashes_only(self):
        self.synced(internal=True)
        self.assertTrue(self.flash.call_args.args[0].startswith("場內／外 SL／TP 已同步\n"))
        self.push.assert_not_called()

    def test_sync_that_failed_is_told_while_its_box_is_open(self):
        c = self.begin("sync")
        c._error("持倉不是唯一一筆")
        self.ended(SYNC, "failed")
        self.look()
        self.push.assert_called_once_with("場外 SL／TP 同步未完成", "持倉不是唯一一筆\n請回 LAB 核對")
        self.look(box=False)
        self.push.assert_called_once()
        self.flash.assert_not_called()          # never 「已同步」

    def test_nothing_changed_never_reads_as_synced(self):
        self.begin("sync")
        self.synced(mismatch=True)
        self.look()
        self.flash.assert_not_called()
        self.push.assert_called_once_with("場外手數不符，沒有同步", "請回 LAB 核對")
        self.push.reset_mock()
        self.look(box=False)
        self.begin("sync")
        self.ended(SYNC, "stopped")
        self.look(box=False)
        self.flash.assert_not_called()
        self.push.assert_called_once_with("場外 SL／TP 同步已停止", "請回 LAB 核對")

    def test_only_the_other_side_changed_keeps_its_own_words(self):
        self.begin("sync")
        self.synced(left="這次只改了場外；請核對場內。")
        self.flash.assert_not_called()          # that 快訊 is on the screen already
        self.look(box=False)
        self.push.assert_called_once_with("場外 SL／TP 已同步", "這次只改了場外；請核對場內。")

    def test_a_typed_entry_price_has_its_own_notice(self):
        self.begin("sync")
        self.look()                             # still asked for the price
        self.ended("同步到場外")
        self.look()
        self.push.assert_not_called()

    def typed(self, status="completed", **done):
        """進場價 typed on the phone, then 同步到場外."""
        self.w._other_device_sync = dict(entry=Decimal(3500), phone=True, profile="")
        self.w._manual_sync_done = dict(dict(mismatch=False, left="", read_back=True), **done)
        with patch.object(gui.QMessageBox, "information") as good, patch.object(gui.QMessageBox, "warning") as bad:
            self.ended("同步到場外", status)
        self.look()
        return [call.args[0] for call in self.push.call_args_list], good.called, bad.called

    def test_a_typed_price_says_adjusted_only_when_it_was(self):
        for action, extra in (("sync", {}), ("fill_both", dict(single=True))):
            for done, title, good, bad in (
                    ({}, "場外已調整", True, False),
                    (dict(mismatch=True), "場外手數不符，沒有同步", False, False),
                    (dict(read_back=False), gui.TradingHelperApp.SYNC_SENT_ONLY, False, True)):
                with self.subTest(action=action, title=title):
                    self.push.reset_mock()
                    self.begin(action, **extra)
                    self.assertEqual(self.typed(**done), ([title], good, bad))
                    self.look(box=False)
                    self.push.assert_called_once()

    def test_a_typed_price_that_failed_is_told_after_a_one_side_entry_too(self):
        c = self.begin("fill_both", single=True)
        self.ended("倒數進場（場外）")
        self.look()
        self.push.assert_not_called()           # the entry sent its own
        c._error("持倉不是唯一一筆")
        self.assertEqual(self.typed("failed"), (["場外 SL／TP 同步未完成"], False, False))
        self.look(box=False)
        self.push.assert_called_once()

    def test_an_index_without_a_measured_gap_is_told(self):
        # 2026-12-29: the 場外 SL / TP may then be off by the brokers' gap.
        self.begin("sync")
        self.synced(gap_unknown=True)
        self.look(box=False)
        self.assertIn("兩家報價差沒有紀錄", self.flash.call_args.args[0])
        self.assertEqual(self.flash.call_args.args[1], gui.GAP_UNKNOWN_TOAST_MS)
        self.assertIn("兩家報價差沒有紀錄", self.push.call_args.args[1])
        # Also with 「這次只改了場外…」, which used to be the only thing said.
        self.flash.reset_mock()
        self.push.reset_mock()
        self.begin("sync")
        self.synced(gap_unknown=True, left="這次只改了場外")
        self.look(box=False)
        self.assertIn("兩家報價差沒有紀錄", self.flash.call_args.args[0])
        self.assertEqual(self.push.call_args.args[1], "這次只改了場外\n" + gui.TradingHelperApp.GAP_UNKNOWN)

    def test_a_failed_sync_leaves_nothing_for_the_next_result(self):
        def sync(*_args, **_options):
            self.w.automation.index_gap_unknown = True
            raise RuntimeError("持倉不是唯一一筆")
        with patch.object(self.w.automation, "sync_external_sl_tp", side_effect=sync), \
                self.assertRaises(RuntimeError):
            self.w._execute_manual_external_sl_tp(None, "cTrader", "MT5", Decimal(1), entered_internal={})
        self.assertFalse(self.w.automation.index_gap_unknown)

    def test_sync_from_the_price_view_is_told_too(self):
        # 「查看止盈/損」 → 「同步到場外」 said nothing at all when it went well.
        self.w._other_device_sync = None
        self.w._manual_sync_done = dict(sl="3628.10", tp="3660.00", internal=False, mismatch=False, left="")
        self.ended("同步到場外")
        self.assertIn("場外 SL／TP 已同步", self.flash.call_args.args[0])

    def test_a_forgotten_contract_gives_the_sheets_lots_back(self):
        from trading_helper.config import ctrader_learned
        w = self.w
        data = dict(profile_name=w.profiles.active_name, kind="contract", platform="cTrader",
                    role="internal", symbol="GOLD", value="1@",
                    sheet_url=w.store.data["sheet"].get("spreadsheet_url", ""))
        with patch.object(w, "_refresh_random_tpsl") as refresh, patch.object(w, "save_config"):
            w._store_ctrader_learned(data)
            refresh.assert_not_called()
            w._store_ctrader_learned(dict(data, value=""))
            refresh.assert_called_once_with()
        self.assertEqual(ctrader_learned(w.store.data, w.profiles.active_name, "contract",
                                         "cTrader", "internal", "GOLD"), "")

    def test_an_entry_result_says_it_too_and_only_once(self):
        from test_index_products import read
        w = self.w
        for product, told in (("NAS100", True), ("黃金", False)):
            with self.subTest(product=product):
                w.instruction = read(product)
                w.automation.index_gap_unknown = True
                report = dict(title="已補進場內", message="兩邊都有持倉", success=True,
                              push=dict(title="已補進場內", body="兩邊都有持倉"))
                with patch.object(gui.QTimer, "singleShot"):
                    w._queue_auto_entry_result(report)
                    again = dict(title="已補進場內", message="兩邊都有持倉", success=True)
                    w._queue_auto_entry_result(again)
                expected = "兩邊都有持倉" + ("\n" + w.GAP_UNKNOWN if told else "")
                self.assertEqual(report["message"], expected)
                self.assertEqual(report["push"], dict(title="已補進場內", body=expected))
                self.assertEqual(again["message"], "兩邊都有持倉")
                self.assertFalse(w.automation.index_gap_unknown)

    def test_a_typed_index_price_says_when_no_gap_is_known(self):
        # The typed price gives no gap: the market moves between two entries.
        self.assertIn(gui.TradingHelperApp.GAP_UNKNOWN, self.typed_body(gap_unknown=True))
        self.assertNotIn(gui.TradingHelperApp.GAP_UNKNOWN, self.typed_body())

    def typed_body(self, **done):
        self.push.reset_mock()
        self.begin("sync")
        self.typed(**done)
        return self.push.call_args.args[1]

    def test_sent_but_not_seen_in_the_position_is_no_synced(self):
        self.begin("sync")
        self.synced(read_back=False)
        self.look(box=False)
        self.assertIn("還沒讀到新數值，請核對持倉", self.flash.call_args.args[0])
        self.push.assert_called_once_with(gui.TradingHelperApp.SYNC_SENT_ONLY, "場外止損 3628.10 · 止盈 3660.00")

    def test_the_last_result_is_never_shown_for_the_next_sync(self):
        self.synced()
        with patch.object(self.w, "_start") as start:
            self.w.sync_external_sl_tp()
        start.assert_called_once()
        self.assertIsNone(self.w.manual_sync_message)
        self.assertIsNone(self.w._manual_sync_done)

    def test_what_the_worker_hands_over(self):
        def sync(_item, *, internal_left=None, **_options):
            internal_left("只改了場外")
            self.w.automation.last_sync = dict(sl="1", tp="2", internal=False)
        with patch.object(self.w.automation, "sync_external_sl_tp", side_effect=sync):
            self.w._execute_manual_external_sl_tp(None, "cTrader", "MT5", Decimal(1), entered_internal={})
        self.assertEqual(self.w._manual_sync_done, dict(sl="1", tp="2", internal=False, mismatch=False, left="只改了場外"))


class CTraderReadBackTests(unittest.TestCase):
    """cTrader closes its edit window for a refused change too."""

    class Windows(WindowController):
        def __init__(self):
            self.typed, self.clicked = {}, []
        main, edit = (WindowInfo(1, "cTrader", 0, 0, 100, 100), WindowInfo(2, "Modify", 0, 0, 100, 100))
        find_calibrated_main = lambda self, *a, **k: self.main
        wait_for_broker_modify = lambda self, *a, **k: self.edit
        wait_for_active_window_change = lambda self, *a, **k: self.main
        list_windows = lambda self: [self.main]
        read_number_near = lambda self, _w, _p, expected: expected
        double_click = wait = press = lambda self, *a, **k: None
        click = lambda self, _w, point: self.clicked.append(point["id"])
        click_and_type = lambda self, _w, point, value: self.typed.update({point["id"]: value})
        read_edit_value = lambda self, _w, point: self.typed.get(point["id"], "1")

    def sync(self, *seen, broken=0):
        points = {name: dict(x=.5, y=.5, id=name, window_width=100, window_height=100) for name in (
            "position_sl_input", "position_tp_input", "position_order_lot", "position_order_row",
            "position_modify_confirm")}
        auto = PlatformAutomation({"platforms": {"cTrader": dict(
            window_title=dict(internal="cTrader", external="cTrader"), points=points)}},
            None, FakeEmergency(), lambda _text: None)
        auto.windows = self.Windows()
        item = TradeInstruction.from_mapping(2, valid_values())
        clock = iter(range(0, 10000, 3))
        errors = [OSError("list rebuilt")] * broken

        def read(*_args):
            if errors:
                raise errors.pop()
            sl, tp = seen or (auto.windows.typed[f"position_{side}_input"] for side in ("sl", "tp"))
            return [NS(sl=Decimal(sl), tp=Decimal(tp))]
        with patch.object(PlatformAutomation, "_verify_ctrader_account"), \
                patch("trading_helper.automation.time", NS(sleep=lambda _s: None, monotonic=lambda: next(clock))), \
                patch.object(DemoUiBrokerPort, "snapshot_positions", side_effect=read):
            auto.sync_external_sl_tp(item, internal_platform="其他裝置", external_platform="cTrader",
                                     entry_price_override=Decimal("100"))
        self.assertEqual(auto.windows.clicked, ["position_modify_confirm"])     # sent once, never again
        return auto.last_sync["read_back"]

    def test_only_the_position_list_says_it_was_taken(self):
        self.assertTrue(self.sync())
        self.assertFalse(self.sync("1", "1"))

    def test_a_list_that_cannot_be_read_never_fails_the_sync(self):
        self.assertTrue(self.sync(broken=1))        # read again
        self.assertFalse(self.sync(broken=99))      # 「已送出，還沒讀到」, never 「未完成」


class ModifyWindowGoneTests(unittest.TestCase):
    """7 of 465 entries said 「同步未完成」 with SL／TP already right."""

    def port(self, seen, press):
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        windows = NS(list_windows=MagicMock(side_effect=[[NS(handle=h) for h in handles] for handles in seen]),
                     press=MagicMock(side_effect=press))
        port.automation = NS(windows=windows, emergency=NS(guard=lambda: None))
        port.log = lambda _text: None
        return port, windows

    def test_gone_by_itself_in_that_moment_is_closed(self):
        port, windows = self.port([[5], []], AutomationError("自動操作期間目標視窗已關閉。"))
        port._dismiss_verified_modify_window(NS(handle=5))
        windows.press.assert_called_once()

    def test_still_there_or_stopped_is_told_as_before(self):
        port, _ = self.port([[5], [5]], AutomationError("無法切到前景"))
        with self.assertRaisesRegex(AutomationError, "無法切到前景"):
            port._dismiss_verified_modify_window(NS(handle=5))
        port, _ = self.port([[5], []], EmergencyStopped("停止"))
        with self.assertRaises(EmergencyStopped):
            port._dismiss_verified_modify_window(NS(handle=5))


class ArrivedTests(unittest.TestCase):
    """「sent」 only means Apple took it over: the phone keeps what reached it."""
    setUpClass = classmethod(push_fixture.MobileNotificationTests.setUpClass.__func__)
    setUp = push_fixture.MobileNotificationTests.setUp
    tearDown = push_fixture.MobileNotificationTests.tearDown

    def test_recorded_with_the_time_it_took(self):
        self.service.subscription(self.device, self.origin, self.sub)
        with patch.object(self.service, "_dispatch"):
            self.service.notify_all("目前持倉已結束", "…", tag="entry-1")
        event, created = self.store.db.execute("SELECT event,created FROM push_deliveries").fetchone()
        self.service.seen(self.device, [dict(tag="entry-1", at=created * 1000 + 1500), dict(tag="", at=1e12)])
        rows = json.loads((self.service.db_path.parent / "diagnostics" / "mobile-notifications.json").read_text())
        self.assertEqual([(r["kind"], r["event"], r["after_ms"]) for r in rows],
                         [("seen", event[:24], 1500), ("seen", "", None)])

    def test_anything_else_is_refused(self):
        for bad in (None, [], [{}], [dict(tag="a b", at=1)], [dict(tag="a", at="1")], [dict(tag="a", at=True)],
                    [dict(tag="a", at=float("nan"))], [dict(tag="a", at=1)] * 21):
            with self.assertRaises(ValueError):
                self.service.seen(self.device, bad)

    def test_the_notice_shows_even_when_the_phone_cannot_keep_it(self):
        import shutil
        node = shutil.which("node") or shutil.which("D:/node.exe")
        if not node:
            self.skipTest("node 不在")
        script = """
const handlers={},shown=[],kept=[];
globalThis.self={addEventListener:(n,f)=>handlers[n]=f,registration:{showNotification:async(t,o)=>{shown.push([t,o.tag]);}}};
const request=()=>{const r={};setTimeout(()=>{r.result={createObjectStore(){},close(){},transaction(){const t={objectStore:()=>({add:v=>kept.push(v.tag)})};
setTimeout(()=>t.oncomplete(),1);return t;}};r.onupgradeneeded();r.onsuccess();},1);return r;};
""" + ASSETS["/sw.js"][1] + """
(async()=>{for(const db of [undefined,{open(){throw new Error('no');}},{open(){const r={};setTimeout(()=>r.onerror(),1);return r;}},{open:request}]){
globalThis.indexedDB=db;let wait;handlers.push({data:{json:()=>({title:'t',tag:'a'})},waitUntil:p=>wait=p});await wait;}
console.log(JSON.stringify([shown.length,kept]));})();
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=20)
        self.assertEqual((done.stdout.strip(), done.stderr), ('[4,["a"]]', ""))


if __name__ == "__main__":
    unittest.main()
