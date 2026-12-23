"""使用者 2026-12-22：手機大多沒看到平倉時間；開倉、平倉通知太慢。

時間：「距上次平倉」後面加幾點幾分，場內還沒確認時卡片也先給發現平倉的時間。
通知：發現平倉、兩邊成交確認的那一刻就推，後續（餘額、SL／TP 同步）再推。
只用暫存資料和假的推播，不碰平台。"""
import json
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

import test_auto_entry_state_machine as workflow_fixture
import test_compact_followup_controls as fixtures
import test_mobile_notifications as push_fixture
import test_mobile_remote
from test_auto_entry_state_machine import instruction
from trading_helper import fill_progress, gui
from trading_helper import position_status as ps
from trading_helper.close_followup import public_closed_card
from trading_helper.entry_status_report import both_entered_push
from trading_helper.live_pnl_view import closed_clock, closed_time_text
from trading_helper.remote_mobile import ASSETS

ZONE = timezone(timedelta(hours=8))
NOON = datetime(2026, 12, 22, 12, 0, 0, tzinfo=ZONE).timestamp()
FILLS = {"internal": {"price": "3628.11", "direction": "BUY"},
         "external": {"price": "3627.96", "direction": "SELL"}}


def hms(at):
    return datetime.fromtimestamp(at, ZONE).strftime("%H:%M:%S")


class ClosingTimeTextTests(unittest.TestCase):
    """The computer's card and the phone's say the same."""

    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        script = ASSETS["/app.js"][1]
        cls.engine = QJSEngine()
        code = script[script.index("function lpClosedTime("):script.index("function renderLivePick(")]
        assert not cls.engine.evaluate(code).isError()

    def both(self, card, now=NOON + 60):
        shown = self.engine.evaluate(f"lpClosedTime({json.dumps(public_closed_card(card))},{now})").toString()
        self.assertEqual(shown, closed_time_text(card, now))
        return shown

    def test_the_time_is_there_before_the_other_side_is_confirmed(self):
        card = dict(profile="A", side="external", observed_at=NOON, closure_note="場內平倉尚待確認 · 仍有持倉")
        self.assertEqual(self.both(card), "場外平倉 12:00:00 · 場內平倉尚待確認 · 仍有持倉")
        self.assertEqual(self.both(dict(profile="A", side="internal", observed_at=NOON)), "場內平倉 12:00:00")
        self.assertEqual(self.both(card, NOON + 86400), "場外平倉 12/22 12:00:00 · 場內平倉尚待確認 · 仍有持倉")

    def test_a_confirmed_close_reads_as_before(self):
        card = dict(profile="A", side="external", observed_at=NOON - 8, internal_closed_confirmed_at=NOON)
        self.assertEqual(self.both(card), "場內平倉確認 12:00:00 · 1 分 0 秒前")
        self.assertEqual(closed_clock(card, NOON), "12:00:00")

    def test_no_time_is_made_up(self):
        self.assertEqual(self.both(dict(profile="A", closure_note="場內平倉尚待確認")), "場內平倉尚待確認")
        self.assertEqual(self.both(dict(profile="A", observed_at=float(0))), "")
        self.assertEqual(closed_clock(None), "")


class PhoneStatusLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_the_line_shows_the_clock_after_how_long_ago(self):
        value = dict(held=False, word="沒有持倉", color=ps.IDLE_COLOR, at=NOON, ago="5 秒", clock="12:00:00")
        self.assertEqual(ps.phone(value)["clock"], "12:00:00")
        script = ASSETS["/app.js"][1]
        code = script[script.index("function posElapsed("):script.index("setInterval(renderPosition,1000)")]
        engine = QJSEngine()
        engine.evaluate("""var box={hidden:false,text:'',replaceChildren(...p){this.text=p.map(x=>x.all()).join(' ');}};
          function $(id){return box;}
          function node(tag,text,cls){return {style:{},kids:[text||''],append(...k){this.kids.push(...k);},
            all(){return this.kids.map(k=>typeof k==='string'?k:k.all()).join('');}};}
          var state={};""")
        self.assertFalse(engine.evaluate(code).isError())

        def line(value, now):
            engine.evaluate(f"Date.now=()=>{now * 1000};state.position_status={json.dumps(ps.phone(value))};")
            result = engine.evaluate("renderPosition();box.text")
            self.assertFalse(result.isError(), result.toString())
            return result.toString()

        self.assertEqual(line(value, NOON + 5), "沒有持倉 距上次平倉 5 秒（12:00:00）")
        self.assertEqual(line(dict(value, held=None, word="持倉未確認"), NOON + 5),
                         "持倉未確認 距上次平倉 5 秒（12:00:00）")
        held = dict(value, held=True, word="持倉中", entry_at=NOON, entered="12:00:00")
        self.assertEqual(line(held, NOON + 5), "持倉中 本筆已進場 5 秒（12:00:00）")


class CloseToldAtOnceTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def closed(self, times=1, internal="cTrader", busy=0, wait=True, **info):
        """(pushes in order with 「balance read」 marked, computer 快訊).
        wait: the time a push may wait for the balance runs out."""
        w, told = self.w, []
        w.instruction = replace(instruction(), internal_balance=Decimal("50000"), daily_pnl=Decimal("0"))
        w.internal_platform.setCurrentText(internal)
        event = dict(profile=w.profiles.active_name, ticket="offline-1", outcome="tp", side="external")
        event.update(info)
        w._active_tasks = busy
        try:
            with patch.object(w, "_push_trade_message", side_effect=lambda *a, **k: told.append(a)), \
                 patch.object(w, "_after_close_update", side_effect=lambda *a: told.append("balance read")), \
                 patch.object(w, "_after_close_background", side_effect=lambda *a: told.append("balance read")), \
                 patch.object(w, "_flash_with_phone") as flash, patch.object(gui.QTimer, "singleShot"):
                for _ in range(times):
                    w._live_pnl_closed(dict(event))
                if wait:
                    w._send_held_close(event["profile"])
        finally:
            w._active_tasks = 0
        return told, flash

    def test_told_on_its_own_when_the_balance_takes_too_long(self):
        told, flash = self.closed()
        card = self.w.after_close_card
        self.assertEqual(told[0], "balance read")
        self.assertEqual(len(told), 2)
        title, body = told[1]
        self.assertEqual(title, "場外止盈 · 已平倉")
        self.assertEqual(body, f"{self.w.profiles.active_name} · {hms(card['observed_at'])}\n場內平倉確認中 · 餘額更新中")
        self.assertIn(title, flash.call_args.args[0])       # computer and phone page: the same words

    def notice(self, card, title="目前持倉已結束 · 餘額已更新", body="場內餘額 $1.00"):
        with patch.object(self.w, "_push_trade_message") as push:
            self.w._after_close_notice(title, body, result=card)
            self.w._send_held_close(self.w.profiles.active_name)        # nothing is left waiting
        self.w._after_close_notices[-1].close()
        return [c.args for c in push.call_args_list]

    def test_close_and_balance_are_one_notice(self):
        """使用者 2026-12-23: 「都弄成一個好，這樣才不會太多」."""
        told, flash = self.closed(wait=False, internal_closed_confirmed_at=time.time(), pnl={"external": (139.46, False)})
        self.assertEqual(told, ["balance read"])            # nothing on the phone yet
        self.assertIn("場外止盈 · 已平倉", flash.call_args.args[0])     # the screens: at once
        card = self.w.after_close_card
        (title, body), = self.notice(card)
        self.assertEqual(title, "目前持倉已結束 · 餘額已更新")
        self.assertEqual(body.splitlines(), [
            f"{self.w.profiles.active_name} · 場外止盈 · 已結束 · {hms(card['internal_closed_confirmed_at'])}",
            "本筆盈虧：場內 —｜場外 +$139.46", "場內餘額 $1.00"])

    def test_a_failed_balance_is_one_notice_too(self):
        self.closed(wait=False)
        (title, _body), = self.notice(self.w.after_close_card, "場內平倉待確認 · 餘額未更新", "請到平台查看。")
        self.assertEqual(title, "場內平倉待確認 · 餘額未更新")

    def test_another_trades_notice_never_swallows_a_close(self):
        self.closed(wait=False)
        older = dict(self.w.after_close_card, close_id="older", ticket="older")
        self.assertEqual([title for title, _body in self.notice(older)], ["場外止盈 · 已平倉", "目前持倉已結束 · 餘額已更新"])

    def test_another_profiles_notice_leaves_it_waiting(self):
        self.closed(wait=False)
        titles = [title for title, _body in self.notice(dict(profile="B", ticket="b", close_id="b", outcome="sl",
                                                             side="external", observed_at=time.time()))]
        self.assertEqual(titles, ["目前持倉已結束 · 餘額已更新", "場外止盈 · 已平倉"])     # its own, when its time is up

    def test_a_notice_about_nobody_comes_after_the_close(self):
        self.closed(wait=False)
        self.assertEqual([title for title, _body in self.notice(None, "平倉後餘額尚未更新")],
                         ["場外止盈 · 已平倉", "平倉後餘額尚未更新"])

    def test_the_waiting_time_of_an_earlier_close_does_not_end_the_next(self):
        later = []
        with patch.object(self.w, "_flash_with_phone"), patch.object(self.w, "_push_trade_message") as push, \
                patch.object(gui.QTimer, "singleShot", lambda _ms, _app, call: later.append(call)):
            card = dict(profile=self.w.profiles.active_name, side="external", outcome="tp", observed_at=time.time())
            self.w.internal_platform.setCurrentText("cTrader")
            self.w._say_closed_now(dict(card, close_id="1"))
            self.w._say_closed_now(dict(card, close_id="2", outcome="sl"))
            self.assertEqual(push.call_args.args[0], "場外止盈 · 已平倉")       # the next one: say it now
            later[0]()
            push.assert_called_once()
            later[1]()
            self.assertEqual(push.call_args.args[0], "場外止損 · 已平倉")
            self.assertEqual(push.call_count, 2)

    def test_known_pnl_and_both_sides_confirmed(self):
        told, _ = self.closed(outcome="sl", internal_closed_confirmed_at=time.time(), pnl={"external": (-120.5, False)})
        title, body = told[-1]
        self.assertEqual(title, "場外止損 · 已平倉")
        self.assertIn("本筆盈虧：場內 —｜場外 -$120.50", body)
        self.assertTrue(body.endswith("\n餘額更新中"))
        self.assertNotIn("確認中", body)

    def test_the_same_close_is_told_once(self):
        told, _ = self.closed(times=2)
        self.assertEqual(sum(entry != "balance read" for entry in told), 1)

    def test_not_over_a_platform_lab_is_working_in(self):
        told, flash = self.closed(busy=1)
        self.assertEqual(told[-1][0], "場外止盈 · 已平倉")
        flash.assert_not_called()

    def test_nothing_extra_when_the_full_notice_comes_at_once(self):
        told, flash = self.closed(internal=gui.SIDE_OTHER)
        self.assertEqual(told, ["balance read"])
        flash.assert_not_called()

    def test_a_close_lab_made_is_not_told_twice(self):
        w = self.w
        w._close_both_at = time.monotonic()
        w._close_both_result_profiles = [w.profiles.active_name]
        told, flash = self.closed(outcome="closed")
        self.assertEqual(told, [])
        flash.assert_not_called()

    def test_the_full_notice_has_the_closing_time_on_both_screens(self):
        w = self.w
        card = dict(profile=w.profiles.active_name, ticket="t", outcome="tp", side="external",
                    observed_at=time.time() - 9, internal_closed_confirmed_at=time.time())
        with patch.object(w, "_push_trade_message") as push:
            w._after_close_notice("目前持倉已結束 · 餘額已更新", "場內餘額 $1.00", result=card)
        label = "場外止盈 · 已結束 · " + hms(card["internal_closed_confirmed_at"])
        push.assert_called_once_with("目前持倉已結束 · 餘額已更新", label + "\n場內餘額 $1.00")
        box = w._after_close_notices[-1]
        self.assertEqual(box.property("tradeNotice")["label"], label)
        box.close()


class EntryToldAtOnceTests(unittest.TestCase):
    _adapter = test_mobile_remote.MobileDesktopAdapterTests
    setUpClass = _adapter.__dict__["setUpClass"]
    setUp = _adapter.setUp
    tearDown = _adapter.tearDown
    command = _adapter.command

    def begin(self, action="fill_both", sync=True, **item):
        self.command("refresh_news")
        c = self.controller
        c.active.update(item, action=action)
        c._fill_steps = {"done": frozenset(), "entry": True, "sync": sync, "directions": {}}
        return c

    def finish(self, push):
        box = self.w.auto_entry_on_fill_both
        box.blockSignals(True)
        box.setChecked(True)
        box.blockSignals(False)
        self.controller._report(dict(title="…", message="…", success=True, push=push))
        self.controller.last_busy = 0
        self.controller._finish()

    def test_pushed_once_at_the_fills_when_all_goes_well(self):
        c = self.begin()
        with patch.object(self.w, "_push_trade_message") as push:
            fill_progress.notify_status("confirmed_external", {"leg_fills": FILLS})
            push.assert_not_called()                        # one side only: nothing yet
            for _ in range(2):
                fill_progress.notify_status("both_confirmed", {"leg_fills": FILLS})
            push.assert_called_once()
            self.assertEqual(push.call_args.args, (
                "兩邊已進場", "場內 買入 3628.11 · 場外 賣出 3627.96\n點差 0.15 · SL／TP 同步中，沒同步好才會再通知"))
            self.assertEqual(push.call_args.kwargs["tag"], "entry-" + c.active["id"])
            self.finish(dict(title="兩邊進場完成", body="SL／TP 已同步"))
            push.assert_called_once()       # one entry, one notice (使用者 2026-12-22)

    def test_a_problem_afterwards_is_a_notice_of_its_own(self):
        self.begin()
        with patch.object(self.w, "_push_trade_message") as push:
            fill_progress.notify_status("both_confirmed", {"leg_fills": FILLS})
            self.finish(dict(title="場外 SL／TP 同步未完成", body="請回 LAB 核對"))
        push.assert_called_with("場外 SL／TP 同步未完成", "請回 LAB 核對")

    def test_only_for_an_entry_started_on_the_phone_that_still_syncs(self):
        with patch.object(self.w, "_push_trade_message") as push:
            fill_progress.notify_status("both_confirmed", {"leg_fills": FILLS})     # started on the computer
            self.begin(sync=False)                                                  # result comes right away
            fill_progress.notify_status("both_confirmed", {"leg_fills": FILLS})
        push.assert_not_called()

    def test_products_with_other_decimals(self):
        fills = {"internal": {"price": "21500.5", "direction": "SELL"}, "external": {"price": "21501", "direction": "BUY"}}
        self.assertEqual(both_entered_push({"leg_fills": fills}, lambda v: f"{v:.2f}")["body"],
                         "場內 賣出 21500.50 · 場外 買入 21501.00\n點差 0.5 · SL／TP 同步中，沒同步好才會再通知")
        self.assertEqual(both_entered_push({}), dict(title="兩邊已進場", body="SL／TP 同步中，沒同步好才會再通知"))


class EntryWorkflowOrderTests(unittest.TestCase):
    setUp = workflow_fixture.AutoEntryWorkflowTests.setUp
    tearDown = workflow_fixture.AutoEntryWorkflowTests.tearDown
    run_case = workflow_fixture.AutoEntryWorkflowTests.run_case

    def run_with(self, listener):
        fill_progress.add_entered_listener(listener)
        try:
            return self.run_case(draw=False)
        finally:
            fill_progress.remove_listener(listener)

    def test_told_once_after_both_fills_and_before_the_sync(self):
        seen = []
        self.run_with(lambda entry: seen.append((entry, [event[0] for event in self.port.events])))
        self.assertEqual(len(seen), 1)
        entry, before = seen[0]
        self.assertEqual(set(entry["leg_fills"]), {"internal", "external"})
        self.assertEqual(before.count("submit"), 2)
        self.assertNotIn("verify_sl_tp", before)
        self.assertIn("verify_sl_tp", [event[0] for event in self.port.events])

    def test_a_broken_listener_never_disturbs_the_entry(self):
        def broken(_entry):
            raise RuntimeError("phone gone")
        first, second = self.run_with(broken)
        self.assertEqual((first.ticket, second.ticket), ("T-internal", "T-external"))
        self.assertEqual(self.port.events[-1][0], "verify_sl_tp")


class PushQueueTests(unittest.TestCase):
    setUpClass = classmethod(push_fixture.MobileNotificationTests.setUpClass.__func__)
    setUp = push_fixture.MobileNotificationTests.setUp
    tearDown = push_fixture.MobileNotificationTests.tearDown

    def rows(self):
        return self.store.db.execute("SELECT event,payload,status FROM push_deliveries ORDER BY rowid").fetchall()

    def test_the_same_tag_twice_is_sent_twice_and_replaces_on_the_phone(self):
        self.service.notify_all("兩邊已進場", "a", tag="entry-1")
        self.service.notify_all("兩邊進場完成", "b", tag="entry-1")
        self.service.notify_all("目前持倉已結束", "c")
        rows = self.rows()
        self.assertEqual(len({row[0] for row in rows}), 3)
        tags = [json.loads(row[1])["tag"] for row in rows]
        self.assertEqual(tags[:2], ["entry-1", "entry-1"])
        self.assertEqual(tags[2], rows[2][0])

    def test_one_queued_during_a_sending_leaves_as_soon_as_that_is_done(self):
        self.dispatch.stop()
        started = []
        try:
            with patch("trading_helper.remote_notifications.threading.Thread",
                       side_effect=lambda **k: started.append(k["args"][0]) or SimpleNamespace(start=lambda: None)):
                self.service.notify_all("兩邊已進場", "a", tag="entry-1")
                self.service.notify_all("兩邊進場完成", "b", tag="entry-1")
                self.assertEqual(len(started), 1)               # the second waits
                device, event, *_ = started[0][0]
                self.service._complete([(device, event, json.dumps(self.sub), 201, "trade")])
                self.assertEqual(len(started), 2)
                self.assertIn("兩邊進場完成", json.loads(started[1][0][2])["body"])
                # A failed one keeps its pause: no endless resending.
                device, event, *_ = started[1][0]
                self.service._complete([(device, event, json.dumps(self.sub), 503, "trade")])
                self.assertEqual(len(started), 2)
        finally:
            self.dispatch.start()


if __name__ == "__main__":
    unittest.main()
