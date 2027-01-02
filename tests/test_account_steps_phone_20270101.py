"""進下一階段／換新帳號／出金 from the phone (2027-01-01): the key over the
ruler, the same rows as on the computer, and an entry that only asks while a
payout is waited for. Offline: fake sheet, fake balance, no browser."""
import json
import re
import secrets
import unittest
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from trading_helper import account_step as steps
from trading_helper import gui
from trading_helper.progress_ruler import mobile_ruler_key, render_mobile_ruler
from trading_helper.remote_mobile import ASSETS
from trading_helper.remote_ui import RemoteController
import test_account_steps_20270101 as base

D = Decimal
SCRIPT = ASSETS["/app.js"][1]


class PhoneSteps(unittest.TestCase):
    setUp = base.AccountSteps.setUp
    prepare, run_until_idle = base.AccountSteps.prepare, base.AccountSteps.run_until_idle
    bind, ui, end = base.AccountSteps.bind, base.AccountSteps.ui, base.AccountSteps.end
    unbound = base.AccountSteps.unbound

    @classmethod
    def setUpClass(cls):
        base.AccountSteps.setUpClass.__func__(cls)

    def tearDown(self):
        self.controller.stop()
        self.w._mobile_resume_timer.stop()
        self.controller.store.db.close()
        self.w.remote_controller = None
        base.AccountSteps.tearDown(self)

    def begin(self, *args, **kwargs):
        w = base.AccountSteps.begin(self, *args, **kwargs)
        p = patch("trading_helper.remote_ui.interactive_desktop", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.controller = RemoteController(w)
        self.controller._desktop_ok = True
        self.controller.start(port=0)
        w.remote_controller = self.controller
        self.device, _ = self.controller.store.pair("測試手機")
        self.replies, self.pushes = [], []
        for target, name, side in ((self.controller.server, "reply", lambda d, m: self.replies.append(m)),
                                   (w, "_push_trade_message", lambda *a, **k: self.pushes.append(a))):
            p = patch.object(target, name, side_effect=side)
            p.start()
            self.addCleanup(p.stop)
        return w

    def command(self, action, args=None):
        self.controller.server.lease_until = gui.time.monotonic() + 60
        self.controller.server.publish(self.controller.snapshot())
        self.controller._command(self.device, dict(
            id=secrets.token_hex(12), action=action, args=args or {},
            revision=self.controller.server.revision, lease=self.controller.server.lease))

    def phone(self, action, *answers):
        """Presses action on the phone, then answers each window there:
        (button, fields). A wrong answer is followed by the next one."""
        left, self.windows, before = list(answers), [], None

        def look():
            nonlocal before
            self.controller.tick()
            shown = self.controller._dialog_snapshot()
            if not shown or not shown["id"] or not left:
                return
            if before is not None and shown["id"] == before and self.replies[-1]["type"] != "rejected":
                return
            button, fields = left.pop(0)
            before = shown["id"]
            self.windows.append(shown)
            key = next(b["id"] for b in shown["buttons"] if b["text"] == button)
            args = {"dialog": shown["id"], "button": key, "checks": {}}
            if fields is not None:
                args["fields"] = fields
            self.command("dialog", args)
        timer = QTimer()
        timer.timeout.connect(look)
        timer.start(25)
        self.command(action)
        end = gui.time.monotonic() + 12
        while gui.time.monotonic() < end and (left or self.controller.active or self.w._active_tasks
                                              or QApplication.activeModalWidget() is not None):
            self.qtapp.processEvents()
            gui.time.sleep(0.005)
        timer.stop()
        self.assertEqual(left, [])
        self.assertIsNone(self.controller.active)
        self.run_until_idle()
        return next(m["operation"] for m in reversed(self.replies) if m["type"] == "result")

    # ----
    def test_key_lies_where_the_picture_shows_it(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        state = self.controller.snapshot()
        left, top, width, height = state["ruler_key"]
        self.assertEqual(state["ruler"]["key"], "出金")
        self.assertTrue(state["actions"]["account_step"])
        image = QImage.fromData(self.controller.server.ruler_image)
        box = [round(v * n / 100) for v, n in zip((left, top, width, height), (image.width(), image.height()) * 2)]
        self.assertGreaterEqual(box[0], 0)
        self.assertLessEqual(box[0] + box[2], image.width())
        x, y = box[0] + box[2] // 2, box[1]
        rows = [image.pixelColor(x, y + step).alpha() for step in (0, 1, 2, box[3] // 2)]
        self.assertTrue(any(rows), "按鍵的框不在圖上這個位置")
        # what is below the picture's key is not covered by the finger's button
        self.assertLess(box[1] + box[3], image.height())
        plain = replace(w.account_ruler.state, end="", sub="", key="")
        w.account_ruler.set_state(plain)
        self.assertEqual(self.controller.snapshot()["ruler_key"], [])
        self.assertFalse(self.controller.snapshot()["actions"]["account_step"])
        self.assertEqual(mobile_ruler_key(plain, render_mobile_ruler(plain)), [])

    def test_payout_from_the_phone_then_an_entry_only_asks(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        result = self.phone("account_step", ("記下這筆", {"amount": "9,999"}), ("記下這筆", {"amount": "5,520"}))
        first = self.windows[0]
        self.assertFalse(first["desktop_required"])
        self.assertEqual([b["text"] for b in first["buttons"]], ["取消", "記下這筆"])
        self.assertEqual([r["label"] for r in first["form"]["rows"]], ["場內餘額", "出金金額", "出金後餘額"])
        self.assertEqual(first["text"], "這次出金多少？")
        self.assertTrue(any(m["type"] == "rejected" for m in self.replies))
        self.assertEqual(result["status"], "completed")
        self.assertIn("已記下出金 5,520.00", result["result"]["message"])
        self.assertEqual(steps.payout(w)["amount"], D("5520"))
        state = self.controller.snapshot()
        self.assertEqual((state["health"], state["ruler"]["key"]), ("等待出金", "改金額"))
        self.assertTrue(state["actions"]["fill_both"])
        with patch.object(w, "_start") as start:
            result = self.phone("fill_both", ("還沒", {}))
        start.assert_not_called()
        self.assertEqual(self.windows[0]["title"], "出金完成了嗎？")
        self.assertEqual(result["result"]["message"], "還在等待出金，沒有進場。")
        self.assertFalse(result["result"]["popup_required"])
        self.platform = D("46000")
        result = self.phone("fill_both", ("完成了", {}))
        self.assertEqual(result["status"], "completed")
        self.assertIn("重新開始", result["result"]["message"])
        self.assertEqual(D(self.sheet.cash["internal_balance"]), D("46000"))
        self.assertIsNone(steps.payout(w))
        self.assertEqual(self.pushes, [])

    def test_lost_account_from_the_phone(self):
        w = self.begin("43900", "-500")
        result = self.phone("account_step", ("開始換", {"stage": "第二階段", "size": "100,000"}))
        rows = {r["label"]: r for r in self.windows[0]["form"]["rows"]}
        self.assertEqual(rows["綁定新帳號"]["value"], "要在電腦完成")
        self.assertNotIn("試算表", rows)
        self.assertIn("電腦綁定好之前，不能進場。", self.windows[0]["form"]["note"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual((self.sheet.stage, self.sheet.size), ("第二階段", D("100000")))
        self.assertTrue(self.unbound())
        self.assertEqual(self.bound, [])
        self.assertTrue(w._unbound_window_reason(("internal",), {"internal": "cTrader"}))

    def test_cancel_and_strange_answers_change_nothing(self):
        w = self.begin("43900", "-500")
        before = json.dumps(w.store.data, sort_keys=True, default=str)
        result = self.phone("account_step", ("開始換", {"stage": "第九階段"}), ("開始換", {"sheet": "換一份"}),
                            ("還沒結束", {}))
        self.assertEqual(sum(m["type"] == "rejected" for m in self.replies), 2)
        self.assertEqual(result["status"], "not_started")
        self.assertFalse(result["result"]["popup_required"])
        self.assertEqual(json.dumps(w.store.data, sort_keys=True, default=str), before)
        self.assertEqual(self.sheet.writes, [])

    def test_no_key_no_command(self):
        self.begin("50500", "500")
        self.command("account_step", {"value": "x"})
        self.assertEqual(self.replies[-1]["type"], "rejected")
        with patch.object(steps, "pay_out") as pay:
            self.phone("account_step")
        pay.assert_not_called()


class PageRows(unittest.TestCase):
    """What the page counts while an amount is typed."""

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def function(self, name):
        found = re.search(rf"^const {name}=.*?;$", SCRIPT, re.M | re.S)
        self.assertIsNotNone(found, name)
        return found.group(0)

    def test_amounts(self):
        engine = QJSEngine()
        engine.evaluate(self.function("cents").replace("const ", "var ", 1))
        for text, value in (("1,520.00", 152000), ("0.1", 10), ("19.99", 1999), ("1234567.89", 123456789),
                            ("", None), ("-5", None), ("1.234", None), ("abc", None), ("1e3", None)):
            with self.subTest(text=text):
                got = engine.evaluate(f"cents({json.dumps(text)})")
                self.assertFalse(got.isError(), got.toString())
                self.assertEqual(None if got.isNull() else got.toInt(), value)


if __name__ == "__main__":
    unittest.main()
