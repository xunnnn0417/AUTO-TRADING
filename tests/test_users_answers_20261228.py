"""What the user decided on 2026-12-28: cTrader on both sides may enter, a
trade closed by hand on the platform ends its record, 「已有持倉」 is said
before anything is filled, one push for a close that left a side open, and
the phone shows 平台開啟中 together with the computer. Offline only."""
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtQml import QJSEngine

from trading_helper import close_history, gui, half_entry, position_status, remote_mobile, trade_notice
from trading_helper.auto_entry import (AutoEntryJournal, AutoEntryWorkflow, DemoAccount,
                                       DuplicateEntryDecisionRequired)
from trading_helper.entry_status_report import ALREADY_HELD_TITLE, already_held_report
from trading_helper.live_pnl import LivePnlMonitor
from trading_helper.windows import AutomationError

import test_auto_entry_state_machine as machine
from test_after_close_update_20261226 import AfterCloseCase
from test_wrong_use_20261225 import WindowCase

BOTH = ("internal", "external")


class TwoCTradersTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.port = machine.FakeBrokerPort()
        self.port.accounts["external"] = DemoAccount("cTrader", "222222", "broker-Demo", True, True)
        self.journal = AutoEntryJournal(Path(folder.name) / "journal.json")
        self.flow = AutoEntryWorkflow(self.port, self.journal, lambda: None, lambda _t: None)

    def go(self, internal="cTrader", external="cTrader", sync=True):
        return self.flow.run(machine.instruction(), internal, external, "A", "sheet",
                             sync_sl_tp=sync, draw_tv=False, fast_pair=True)

    def sent(self):
        return [event[1] for event in self.port.events if event[0] == "submit"]

    def test_both_sides_are_sent_once_and_outside_gets_its_sl_tp(self):
        inside, outside = self.go()
        self.assertEqual(self.sent(), ["internal", "external"])
        self.assertEqual((inside.platform, outside.platform), ("cTrader", "cTrader"))
        self.assertEqual((inside.account_id, outside.account_id), ("111111", "222222"))
        self.assertEqual([event[1] for event in self.port.events if event[0] == "modify"], ["T-external"])
        self.assertEqual(self.journal.status(self.flow.last_key), "complete")

    def test_the_same_account_on_both_sides_sends_nothing(self):
        self.port.accounts["external"] = replace(self.port.accounts["external"], account_id="111111")
        with self.assertRaises(AutomationError):
            self.go()
        self.assertEqual(self.sent(), [])

    def test_an_account_that_is_not_sure_sends_nothing(self):
        self.port.accounts["external"] = replace(self.port.accounts["external"], verified=False)
        with self.assertRaises(AutomationError):
            self.go()
        self.assertEqual(self.sent(), [])

    def test_two_mt5_are_still_refused(self):
        for role in BOTH:
            self.port.accounts[role] = replace(self.port.accounts[role], platform="MT5")
        with self.assertRaisesRegex(AutomationError, "兩邊都是 MT5"):
            self.go("MT5", "MT5")
        self.assertEqual(self.sent(), [])


class ClosedByHandTests(AfterCloseCase):
    def setUp(self):
        super().setUp()
        self.name, self.count = self.w.profiles.active_name, 0

    def enter(self):
        self.count += 1
        self.w._record_trade_entry(dict(profile=self.name, internal_dir="BUY", external_dir="SELL",
                                        balance_before="50000", internal_targets={"ticket": f"inside-{self.count}"}))
        return self.w.close_history.open_entry(self.name)

    def ended(self, **info):
        with patch.object(self.w, "_after_close_update") as update, patch.object(gui.QTimer, "singleShot"):
            self.w._live_pnl_closed(dict(dict(profile=self.name, ticket="mt5-1", outcome=None), **info))
        return update

    def test_mt5_says_who_closed_it(self):
        deals = []
        mt = SimpleNamespace(history_deals_get=lambda position: deals)
        for reasons, by_hand in (((0,), True), ((1,), True), ((2,), True), ((3,), True), ((0, 1), True),
                                 ((6,), False), ((0, 6), False), ((4,), False), ((), False), ((None,), False)):
            deals[:] = [SimpleNamespace(entry=0, reason=0)] + [
                SimpleNamespace(entry=1, **({} if reason is None else {"reason": reason})) for reason in reasons]
            with self.subTest(reasons=reasons):
                self.assertIs(LivePnlMonitor._closed_by_hand(mt, 7), by_hand)
        self.assertFalse(LivePnlMonitor._closed_by_hand(SimpleNamespace(), 7))        # unreadable: not said

    def test_the_row_ends_as_closed_by_hand(self):
        for side, word in (("external", "場外手動平倉"), ("internal", "場內手動平倉")):
            with self.subTest(side=side):
                row_id = self.enter()
                update = self.ended(by_hand=side, ticket="mt5-" + side)
                update.assert_called_once_with()
                row = self.w.close_history.row(row_id)
                self.assertEqual((row["state"], row["outcome"], row["close_reason"]), ("closed", "closed", "手動平倉"))
                self.assertIsNone(self.w.close_history.open_entry(self.name))
                self.assertEqual(trade_notice.result_presentation(self.w.after_close_card)["label"], word)

    def test_a_reason_nobody_knows_stays_as_it_was(self):
        row_id = self.enter()
        self.ended()
        self.assertEqual(self.w.close_history.row(row_id)["state"], "open")

    def test_the_helpers_own_close_is_not_told_twice(self):
        self.enter()
        self.w._close_both_at = gui.time.monotonic() - 3
        self.w._close_both_result_profiles = [self.name]
        self.w._close_both_closed_tickets = {(self.name, "mt5-1")}
        update = self.ended(by_hand="external")
        update.assert_not_called()

    def test_a_half_entry_keeps_its_own_handling(self):
        source = Path(half_entry.__file__).read_text(encoding="utf-8")
        self.assertIn('app._live_pnl_closed(dict(info, by_hand=""))', source)
        row_id = self.enter()
        self.ended(by_hand="")
        self.assertEqual(self.w.close_history.row(row_id)["state"], "open")

    def test_the_page_and_the_phone_say_why_it_ended(self):
        self.assertIn("row.get('close_reason') or '已平倉'", Path(close_history.__file__).read_text(encoding="utf-8"))
        self.assertIn('trEsc(row.close_reason||"已平倉")', Path(remote_mobile.__file__).read_text(encoding="utf-8"))


class AlreadyHeldTests(WindowCase):
    """「已有持倉，沒有送單」 before any form is touched."""

    def setUp(self):
        super().setUp()
        self.fill = MagicMock()
        self.hook = MagicMock(return_value=True)
        self.port = SimpleNamespace(snapshot_positions=MagicMock(return_value=()), ctrader_to_front=MagicMock())
        self.told = []
        self.w.signals.auto_entry_result.disconnect()
        self.w.signals.auto_entry_result.connect(self.told.append)
        for target, name, value in ((self.w.automation, "fill", self.fill),
                                    (self.w, "_auto_entry_after_fill_both_pending", self.hook),
                                    (self.w, "_require_instruction", machine.instruction),
                                    (self.w, "_entry_sl_ready", lambda: True),
                                    (gui, "DemoUiBrokerPort", lambda *_a, **_k: self.port)):
            made = patch.object(target, name, value)
            made.start()
            self.addCleanup(made.stop)

    def press(self, sees_held=True, preflight=None, **more):
        self.w._fill_sees_held = sees_held
        with patch.object(self.w, "_preflight_duplicate_entry", preflight or MagicMock(return_value=None)):
            return self.w._fill_both_task("cTrader", "MT5", True, fast_pair=True, **more)

    def held(self, *roles):
        self.port.snapshot_positions.side_effect = lambda _platform, role: ("one",) if role in roles else ()

    def test_nothing_is_filled_or_sent(self):
        for roles, words in ((BOTH, "場內（cTrader）、場外（MT5）"), (("external",), "場外（MT5）")):
            with self.subTest(roles=roles):
                self.told.clear()
                self.held(*roles)
                with self.assertRaises(AutomationError) as stopped:
                    self.press()
                self.fill.assert_not_called()
                self.hook.assert_not_called()
                self.assertTrue(stopped.exception._auto_entry_result_emitted)
                self.assertEqual([one["title"] for one in self.told], [ALREADY_HELD_TITLE])
                self.assertIn(words + "目前還有持倉", self.told[0]["message"])

    def test_a_flat_account_goes_on_as_ever(self):
        self.press()
        self.assertEqual([call.args[1] for call in self.fill.call_args_list], list(BOTH))
        self.hook.assert_called_once()
        self.assertEqual(self.told, [])

    def test_no_extra_look_when_nothing_is_held(self):
        self.press(sees_held=False)
        self.port.snapshot_positions.assert_not_called()
        self.assertEqual(self.fill.call_count, 2)

    def test_a_side_that_cannot_be_read_decides_nothing(self):
        self.port.snapshot_positions.side_effect = AutomationError("讀不到")
        self.press()
        self.assertEqual(self.fill.call_count, 2)

    def test_an_attempt_whose_end_is_unknown_keeps_its_question(self):
        self.held(*BOTH)
        for retryable in (False, True):
            with self.subTest(retryable=retryable):
                self.told.clear()
                asks = MagicMock(side_effect=DuplicateEntryDecisionRequired("k", {"status": "complete"}, retryable))
                with self.assertRaises(AutomationError) as stopped:
                    self.press(preflight=asks)
                self.assertEqual(isinstance(stopped.exception, DuplicateEntryDecisionRequired), not retryable)
                self.assertEqual(len(self.told), int(retryable))
                self.fill.assert_not_called()

    def test_said_at_the_press_when_mt5_shows_it_now(self):
        with patch.object(self.w.auto_entry_on_fill_both, "isChecked", return_value=True), \
                patch.object(self.w, "instruction", machine.instruction()), \
                patch.object(self.w, "_unbound_window_reason", return_value=""), \
                patch.object(self.w, "_same_account_both_sides", return_value=""), \
                patch.object(position_status, "seen_now", return_value=True), \
                patch.object(self.w, "_start_fill_worker") as start, \
                patch.object(gui.QMessageBox, "warning") as told, \
                patch.object(self.w, "_unconfirmed_fill_fields") as asks:
            self.w._launch_fill(BOTH)
        start.assert_not_called()
        asks.assert_not_called()
        self.assertEqual(told.call_args.args[1], ALREADY_HELD_TITLE)

    def test_seen_now_needs_a_fresh_read_of_this_profile(self):
        name = self.w.profiles.active_name
        key = ("T1", "1", "s")
        self.w._live_ctx = {"profiles": [dict(profile=name, terminal="T1",
                                              account=SimpleNamespace(account_id="1", server="S"))]}
        now = position_status.time.monotonic()
        for has, read, expected in (({name: True}, {key: now}, True), ({name: True}, {key: now - 60}, False),
                                    ({name: False}, {key: now}, False), ({"別的": True}, {key: now}, False),
                                    ({name: True}, {}, False)):
            with self.subTest(has=has, read=read):
                self.w._live_pnl_monitor = SimpleNamespace(_has_position=has, _read_at=read)
                self.assertIs(position_status.seen_now(self.w, name), expected)
        self.w._live_pnl_monitor = None
        self.assertFalse(position_status.seen_now(self.w, name))

    def test_the_words(self):
        report = already_held_report("cTrader", "cTrader")
        self.assertEqual(report["message"], "這次沒有送出任何訂單。\n請核對兩邊目前持倉；要再進一筆，請先把原本的平掉。")
        self.assertFalse(report["success"])

    def test_one_side_alone_is_told_to_be_checked(self):
        """The other one may be gone, or could not be read: never only 「平掉就好」."""
        for held in (("internal",), ("external",), ()):
            report = already_held_report("cTrader", "MT5", held)
            self.assertIn("請核對兩邊目前持倉", report["message"])
            self.assertIn("請核對兩邊目前持倉", report["push"]["body"])
        both = already_held_report("cTrader", "MT5", BOTH)
        self.assertNotIn("核對", both["message"] + both["push"]["body"])


class OnePushForOneSideTests(AfterCloseCase):
    HALF = "場外 MT5 還沒平（按了平倉但持倉還在），正在再試，請看一下平台。"
    LEFT = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已執行，結果待確認（仍有持倉）。"

    def result(self, text, half=HALF):
        self.w._close_half_pushed = set()
        self.w._close_both_result_profiles = [self.w.profiles.active_name]
        self.w._close_both_at = gui.time.monotonic()
        with patch.object(self.w, "_flash_with_phone"), patch.object(self.w, "read_internal_balance"), \
                patch.object(gui.QTimer, "singleShot"):
            if half:
                self.w._show_close_half(half)
            self.w._show_close_both_result(text)
        for box in self.qtapp.topLevelWidgets():
            if isinstance(box, gui.QMessageBox):
                box.close()
        return [call.args for call in self.pushes.call_args_list]

    def test_the_side_that_is_open_is_told_once(self):
        told = self.result(self.LEFT)
        self.assertEqual([args[0] for args in told], ["還有一邊沒平掉"])
        self.assertIn("平掉了會再通知；沒有再通知就是還沒平", told[0][1])

    def test_without_that_notice_the_result_is_pushed(self):
        self.assertEqual(len(self.result(self.LEFT, half="")), 1)

    def test_a_notice_about_the_other_side_does_not_stand_for_it(self):
        told = self.result(self.LEFT, half=self.HALF.replace("場外 MT5", "場內 cTrader"))
        self.assertEqual(len(told), 2)

    def test_the_next_press_starts_afresh(self):
        self.result(self.LEFT)
        self.pushes.reset_mock()
        self.assertEqual(len(self.result(self.LEFT, half="")), 1)


class OpeningNoticeTests(WindowCase):
    def test_the_phone_gets_the_words_of_the_computer(self):
        shown = []
        self.w._phone_controller = None
        with patch.object(gui, "flash_toast", lambda _p, text, _ms=0, **_k: shown.append(text)):
            self.assertEqual(self.w.platform_launch_text(), "")
            self.w._show_platform_launch_progress({"done": 1, "total": 5, "lines": []})
            self.assertTrue(self.w.platform_launch_text().startswith("平台開啟中（1/5）"))
            self.w._show_platform_launch_progress(None)
            self.assertEqual(self.w.platform_launch_text(), "")
        self.assertTrue(shown)

    def test_a_long_notice_stays_longer_everywhere(self):
        self.assertEqual(gui.toast_ms("短的", 3000), 3000)
        self.assertGreater(gui.toast_ms("字" * 80, 3000), 6000)
        self.assertEqual(gui.toast_ms("字" * 900, 3000), 20000)

    def test_every_quick_notice_of_the_computer_is_on_the_phone(self):
        """A new flash_toast( must come with its phone copy (使用者: 要顯示就一起顯示)."""
        lines = Path(gui.__file__).read_text(encoding="utf-8").splitlines()
        alone, inside = [], ""
        for number, line in enumerate(lines):
            inside = line.split("def ", 1)[1].split("(")[0] if line.startswith("    def ") else inside
            shows = r"(?<!def )\b_show_close_result_toast\(" + ("" if inside == "_show_close_result_toast" else r"|(?<!def )\bflash_toast\(")
            if re.search(shows, line) and "已複製" not in line:
                near = "\n".join(lines[max(0, number - 14):number + 15])
                if not re.search(r"_publish_balance_note|platform_launch_text|_flash_with_phone|phone_ms", near):
                    alone.append(f"{number + 1}: {line.strip()}")
        self.assertEqual(alone, [])

    def test_the_page_shows_it_as_long_as_the_state_has_it(self):
        script = remote_mobile.ASSETS["/app.js"][1]
        script = script.decode("utf-8") if isinstance(script, bytes) else script
        start = script.index("openingToast=\"\"", script.index("function platformOpening(") - 400)
        part = script[start:script.index("function pipRestoreSound(")]
        engine = QJSEngine()
        made = engine.evaluate("""
            var state = null, pip = {}, shown = [], timers = [], made = null;
            var classes = {list: {}, toggle(n, on) {this.list[n] = !!on;}, add(n) {this.list[n] = true;},
                           remove(n) {this.list[n] = false;}, contains(n) {return !!this.list[n];}};
            var element = {classList: classes, setAttribute() {}, textContent: ""};
            function $(id) {return made;}
            var document = {createElement() {return element;}, body: {appendChild(e) {made = e;}},
                            querySelector() {return made;}, querySelectorAll() {return [];}};
            function setInterval(f, ms) {timers.push(f); return 1;}
            function setTimeout(f, ms) {timers.push(f); return timers.length;}
            function clearTimeout() {}
            function renderTradeNotice() {}
            function connected() {return true;}
        """ + "var " + part)
        self.assertFalse(made.isError(), made.toString())

        def page(call):
            answer = engine.evaluate(call)
            self.assertFalse(answer.isError(), answer.toString())
            return (engine.evaluate("made ? made.textContent : ''").toString(),
                    engine.evaluate("made ? classes.contains('show') : false").toBool())
        for nothing in ("undefined", "null", '""'):
            self.assertEqual(page(f"platformOpening({nothing})"), ("", False))
        self.assertEqual(page('platformOpening("平台開啟中（1/5）...")'), ("平台開啟中（1/5）...", True))
        self.assertEqual(page('platformOpening("平台開啟中（2/5）...；場內：開好了")'),
                         ("平台開啟中（2/5）...\n場內：開好了", True))
        self.assertEqual(page('platformOpening("")')[1], False)
        self.assertEqual(page('pipToast("全部開好了", 4000)'), ("全部開好了", True))
        self.assertEqual(page('platformOpening("")'), ("全部開好了", True))     # an ordinary 快訊 is left alone


if __name__ == "__main__":
    unittest.main()
