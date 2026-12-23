"""One phone notice per 平倉 (使用者 2026-12-23: 「一鍵平倉手機跳兩個通知」):
the result and the balance come together. Offline."""
import unittest
from unittest.mock import patch

import test_compact_followup_controls as ui
from trading_helper import gui

BOTH = "場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：已平倉，並確認無剩餘持倉。"
MONEY = "本筆盈虧：場內 +$1,837.62｜場外 -$437.00\n場內餘額 101,837.62\n場外止盈 · 接近 8 單結束"


class OneClosePushTests(unittest.TestCase):
    setUpClass = classmethod(ui.CompactFollowUpControlsTests.setUpClass.__func__)
    tearDown = ui.CompactFollowUpControlsTests.tearDown

    def setUp(self):
        ui.CompactFollowUpControlsTests.setUp(self)
        self.name, self.later = self.w.profiles.active_name, []
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("MT5")
        self.others = {}
        load = self.w._profile_config
        for item in (patch.object(self.w, "_push_trade_message"), patch.object(self.w, "_balance_after_close_both"),
                     patch.object(self.w, "_publish_balance_note"), patch.object(self.w, "_show_close_result_toast"),
                     patch.object(self.w, "_profile_config", lambda name: self.others.get(name) or load(name)),
                     patch.object(gui.QTimer, "singleShot", lambda *a: self.later.append(a))):
            item.start()
            self.addCleanup(item.stop)
        self.push = self.w._push_trade_message

    def tell(self, name=None, body=MONEY, title="目前持倉已結束 · 餘額已更新"):
        card = self.w._close_followups[name or self.name]
        self.w._after_close_notice(title, body, result=card)

    def run_out(self):
        for call in [a[-1] for a in self.later if a[0] == self.w.CLOSE_PUSH_WAIT_MS]:
            call()

    def test_result_and_balance_are_one_notice(self):
        self.w._show_close_both_result(BOTH)
        self.push.assert_not_called()
        self.tell()
        self.push.assert_called_once()
        title, body = self.push.call_args.args
        self.assertEqual(title, "兩邊平倉結果")
        first = body.splitlines()[0]
        self.assertIn(f"{self.name}｜場內已平倉；場外已平倉 · ", first)
        self.assertRegex(first, r"\d\d:\d\d:\d\d$")                 # 平倉時間
        self.assertTrue(body.endswith(MONEY))
        self.assertLess(len(title + body), 300)                    # the phone cuts there
        self.run_out()                                             # its time is up later: nothing more
        self.push.assert_called_once()

    def test_a_slow_balance_does_not_hold_the_result_back(self):
        self.w._show_close_both_result(BOTH)
        self.run_out()
        self.push.assert_called_once()
        self.assertIn("場內已平倉；場外已平倉", self.push.call_args.args[1])
        self.assertIn("更新中", self.push.call_args.args[1])
        self.tell()                                                # then the balance on its own
        self.assertEqual(self.push.call_count, 2)
        self.assertEqual(self.push.call_args.args, ("兩邊平倉結果", MONEY))

    def test_anything_to_check_is_told_at_once(self):
        for text in ("場內 cTrader：已平倉，並確認無剩餘持倉。\n場外 MT5：沒有完成——無法確認持倉。",
                     "場內 cTrader：無持倉，已略過。\n場外 MT5：無持倉，已略過。"):
            with self.subTest(text):
                self.push.reset_mock()
                self.w._show_close_both_result(text)
                self.push.assert_called_once()
                box = self.w._close_result_batch.get("box")
                if box is not None:
                    box.close()

    def test_no_balance_to_read_is_told_at_once(self):
        self.w.internal_platform.setCurrentText("其他裝置")
        self.w._show_close_both_result("場外 MT5：已平倉，並確認無剩餘持倉。")
        self.push.assert_called_once()

    def test_several_profiles_wait_for_the_last_one(self):
        config = {"ui": {"internal_platform": "cTrader", "external_platform": "MT5"}, "platforms": {}, "sheet": {}}
        self.others["B"] = config
        with patch.object(self.w.profiles, "names", return_value=[self.name, "B"]), \
                patch.object(self.w.profiles, "load_profile", return_value=config):
            self.w._show_close_both_result("\n".join(f"{name}｜{line}" for name in (self.name, "B")
                                                     for line in BOTH.splitlines()))
            self.tell()
            self.push.assert_not_called()
            self.tell("B", "本筆盈虧：場內 -$5.00｜場外 +$4.00\n場內餘額 9.00\n場外止盈 · 接近 1 單結束")
        self.push.assert_called_once()
        body = self.push.call_args.args[1]
        self.assertEqual(body.count("本筆盈虧"), 2)
        self.assertIn("場內餘額 101,837.62", body)
        self.assertIn("場內餘額 9.00", body)
        self.assertNotIn("單結束", body)                            # short: the money of each

    def test_a_notice_about_something_else_comes_after_the_result(self):
        self.w._show_close_both_result(BOTH)
        self.w._after_close_notice("平倉後餘額尚未更新", "程式仍在忙。")
        self.assertEqual([c.args[0] for c in self.push.call_args_list], ["兩邊平倉結果", "平倉後餘額尚未更新"])
        for box in list(self.w._after_close_notices):
            box.close()

    def test_the_next_close_sends_the_waiting_one_first(self):
        self.w._show_close_both_result(BOTH)
        self.w._show_close_both_result(BOTH)
        self.push.assert_called_once()
        self.run_out()
        self.assertEqual(self.push.call_count, 2)

    def test_rest_close_is_one_notice_too(self):
        self.w._close_both_rest = True
        self.w._show_close_both_result(BOTH)
        self.push.assert_not_called()
        self.assertIn("更新中", self.w._close_result_batch["box"]._primary_text.text())     # the screen: at once
        self.tell()
        self.push.assert_called_once()
        self.assertEqual(self.push.call_args.args[0], "休市前平倉結果")
        self.w._close_result_batch["box"].close()


if __name__ == "__main__":
    unittest.main()
