"""手機按下單後的結果推播（使用者 2026-12-18 定案示意圖 v2）。

人按完下單會去看 TradingView：結果用和消息一樣的手機推播送來
（粗體標題＋一兩行），成功或沒成功都講。只看推播文字和送不送，
不碰任何平台。"""
import json
import shutil
import subprocess
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as ui_fixture
import test_mobile_remote
from trading_helper.entry_status_report import build_entry_status_report, entry_push
from trading_helper.remote_mobile import ASSETS, JS
from trading_helper.remote_notifications import combined_payload

FILLS = {"internal": {"price": "3628.11", "direction": "BUY"},
         "external": {"price": "3627.96", "direction": "SELL"}}


def push_for(entry, *, success, sync=True, reason="", price=None):
    report = build_entry_status_report(entry, success=success, sync_requested=sync,
                                       tv_requested=False, reason=reason,
                                       internal_platform="cTrader", external_platform="MT5")
    return entry_push(entry, report, sync_requested=sync, price=price)


class EntryPushTextTests(unittest.TestCase):
    def test_both_sides_done_like_the_v2_picture(self):
        push = push_for({"confirmed_both": True, "sl_tp_synchronized": True,
                         "internal_protected": True, "leg_fills": FILLS}, success=True)
        self.assertEqual(push, {"title": "兩邊進場完成",
                                "body": "場內 買入 3628.11 · 場外 賣出 3627.96\n點差 0.15 · SL／TP 已同步"})

    def test_prices_use_the_product_format_and_no_sync_line_when_not_asked(self):
        fills = {"internal": {"price": "21500.5", "direction": "SELL"},
                 "external": {"price": "21501", "direction": "BUY"}}
        push = push_for({"confirmed_both": True, "leg_fills": fills}, success=True, sync=False,
                        price=lambda value: f"{value:.2f}")
        self.assertEqual(push["body"], "場內 賣出 21500.50 · 場外 買入 21501.00\n點差 0.5")

    def test_sl_tp_not_synced(self):
        push = push_for({"confirmed_both": True, "internal_protected": True,
                         "leg_fills": FILLS}, success=False, reason="場外 SL/TP 沒有同步")
        self.assertEqual(push, {"title": "場外 SL／TP 同步未完成",
                                "body": "場內 買入 3628.11 · 場外 賣出 3627.96\n兩邊已進場 · 請回 LAB 核對"})

    def test_only_one_side_confirmed(self):
        entry = {"confirmed_legs": {"internal": "111"}, "leg_fills": {"internal": FILLS["internal"]}}
        self.assertEqual(push_for(entry, success=False),
                         {"title": "場外尚未確認進場", "body": "場內 買入 3628.11 已進場 · 請回 LAB 處理"})
        entry = {"confirmed_legs": {"external": "222"}}
        self.assertEqual(push_for(entry, success=False),
                         {"title": "場內尚未確認進場", "body": "場外 已進場 · 請回 LAB 處理"})

    def test_nothing_confirmed_never_claims_a_rejection(self):
        self.assertEqual(push_for({}, success=False),
                         {"title": "進場結果待確認", "body": "請回 LAB 核對兩邊"})

    def test_ctrader_table_not_read(self):
        push = push_for({"confirmed_legs": {"external": "222"}}, success=False,
                        reason="場內（cTrader）持倉讀取失敗")
        self.assertEqual(push, {"title": "持倉讀取未完成", "body": "請回 LAB 核對兩邊"})

    def test_phone_shows_the_same_title_and_body(self):
        # notify_all sends 「title\nbody」; the phone splits it back the same way.
        push = push_for({"confirmed_both": True, "sl_tp_synchronized": True,
                         "internal_protected": True, "leg_fills": FILLS}, success=True)
        raw = json.dumps(dict(title="對沖小幫手", body=push["title"] + "\n" + push["body"],
                              tag="trade-1", kind="trade", expires=9e9), ensure_ascii=False)
        shown = combined_payload([("phone", "trade-1", raw, 9e9, "{}")])
        self.assertEqual((shown["title"], shown["body"]), (push["title"], push["body"]))


class PhoneFinishPushTests(unittest.TestCase):
    # Not imported by name: pytest would collect (and rerun) that whole class.
    _adapter = test_mobile_remote.MobileDesktopAdapterTests
    setUpClass = _adapter.__dict__["setUpClass"]
    setUp = _adapter.setUp
    tearDown = _adapter.tearDown
    command = _adapter.command

    def finish(self, *, action="fill_both", report=None, auto=True, **item):
        self.command("refresh_news")
        self.controller.active["action"] = action
        self.controller.active.update(item)
        if report is not None:
            self.controller._report(report)
        box = self.w.auto_entry_on_fill_both
        old = box.isChecked()
        box.blockSignals(True)
        box.setChecked(auto)
        try:
            with patch.object(self.w, "_push_trade_message") as push:
                self.controller.last_busy = 0
                self.controller._finish()
        finally:
            box.setChecked(old)
            box.blockSignals(False)
        return push

    def test_phone_entry_sends_the_receipt_push(self):
        push = self.finish(report=dict(title="雙邊開倉及 SL／TP 同步完成", message="…", success=True,
                                       push=dict(title="兩邊進場完成", body="場內 買入 1")))
        push.assert_called_once_with("兩邊進場完成", "場內 買入 1")

    def test_failed_entry_is_pushed_too(self):
        push = self.finish(report=dict(title="開倉後續結果需要核對", message="…", success=False,
                                       push=dict(title="場外尚未確認進場", body="請回 LAB 處理")))
        push.assert_called_once_with("場外尚未確認進場", "請回 LAB 處理")

    def test_entry_without_a_receipt_still_says_to_check(self):
        push = self.finish(tasks=[dict(status="completed")])
        push.assert_called_once_with("進場結果待確認", "請回 LAB 核對兩邊")
        push = self.finish(errors=["試算表讀取失敗：x"],
                           sheet_notice=dict(title="試算表讀取失敗", message="…"))
        push.assert_called_once_with("試算表讀取失敗", "請回 LAB 處理")

    def test_no_push_for_fill_only_one_side_own_stop_or_other_actions(self):
        self.finish(tasks=[dict(status="completed")], auto=False).assert_not_called()
        self.finish(tasks=[dict(status="completed")], stop_requested=True).assert_not_called()
        self.finish(tasks=[]).assert_not_called()          # nothing ran (e.g. cancelled)
        self.finish(single=True, report=dict(title="場內開倉已確認", message="…", success=True)
                    ).assert_not_called()                  # sends its own push
        self.finish(action="refresh_news", report=dict(title="x", message="…", success=True,
                                                       push=dict(title="t", body="b"))
                    ).assert_not_called()

    def test_single_report_marks_the_action(self):
        self.command("refresh_news")
        self.controller.active["action"] = "fill_both"
        self.controller._single_report(dict(role="internal", platform="cTrader", entry="1",
                                            other_device=False))
        self.assertTrue(self.controller.active["single"])


class SingleSidePushTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui_fixture.CompactFollowUpControlsTests.setUpClass.__func__(cls)
        cls.qtapp = QApplication.instance()
    setUp = ui_fixture.CompactFollowUpControlsTests.setUp
    tearDown = ui_fixture.CompactFollowUpControlsTests.tearDown

    def test_one_side_with_none_uses_the_same_short_push(self):
        w = self.w
        for role, expected in (
                ("internal", ("場內進場完成", "場內 買入 4100.00 · 止盈止損已核對")),
                ("external", ("場外進場完成", "場外 賣出 4100.00 · SL／TP 已核對"))):
            with patch.object(w, "_push_trade_message") as push, \
                    patch.object(w, "_show_auto_entry_result") as notice:
                w._show_single_entry_done(dict(role=role, platform="cTrader", entry="4100.00",
                                               entry_value=D("4100"), sl="1", tp="2",
                                               internal_direction="BUY", other_device=False,
                                               phone=True))
            push.assert_called_once_with(*expected)
            # The computer / phone-page notice itself is unchanged.
            self.assertIn("成交價：4100.00", notice.call_args.args[0]["message"])


class TapOpensTradePageTests(unittest.TestCase):
    def test_trade_push_opens_the_trade_page_news_still_opens_news(self):
        sw = ASSETS["/sw.js"][1]
        self.assertIn("data:{page:data.kind==='trade'?'trade':'news'}", sw)
        self.assertIn("type:trade?'open-trade':'open-news'", sw)
        self.assertIn("clients.openWindow(trade?'/':'/#news')", sw)
        self.assertIn("type==='open-trade')workspace(false)", JS)
        self.assertIn("type==='open-news')workspace(true)", JS)

    @unittest.skipUnless(shutil.which("node") or shutil.which("D:/node.exe"), "node 不在")
    def test_service_worker_still_parses(self):
        import tempfile
        from pathlib import Path
        node = shutil.which("node") or shutil.which("D:/node.exe")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sw.js"
            path.write_text(ASSETS["/sw.js"][1], encoding="utf-8")
            done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
