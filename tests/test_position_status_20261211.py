"""持倉中／沒有持倉 + 距上次平倉 (主畫面「交易資訊」, 側邊「已核對」那行)."""
import json
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

import test_compact_followup_controls as fixtures
import test_mobile_remote as mobile   # module import: its own tests are not re-collected here
from trading_helper import position_status as ps
from trading_helper.remote_mobile import HTML, JS
from trading_helper.sheet_preferences import TradeSheetSettings

NOW = 1_796_904_000.0


def row(**kw):
    return dict(dict(id="x", profile="A", recorded_at=NOW - 900, entry_at=NOW - 900), **kw)


def fake(rows=(), *, inventory=None, age=10, has=None, read=2, targets=(), opened=None):
    records = {} if inventory is None else {"A": (None, time.monotonic() - age, inventory)}
    account = NS(account_id="1", server="S")
    monitor = NS(_has_position=dict(has or {}), _open=opened or {},
                 _read_at={("T", "1", "s"): time.monotonic() - read})
    return NS(profiles=NS(active_name="A"), store=NS(data={"ui": {"internal_platform": "cTrader"}}),
              close_history=NS(rows=lambda: list(rows)), single_live=NS(targets=dict.fromkeys(targets)),
              _close_inventory=NS(cache=NS(records=records)), _live_pnl_monitor=monitor,
              _live_ctx={"profiles": [{"profile": "A", "terminal": "T", "account": account}]})


class StatusTests(unittest.TestCase):
    def held(self, app):
        return ps.holding(app, "A", app.close_history.rows())

    def test_a_position_seen_by_the_live_reads_is_held(self):
        self.assertTrue(self.held(fake(targets=["A"])))
        self.assertTrue(self.held(fake(opened={"k": {"1": "A"}})))

    def test_no_platform_and_no_record_is_unconfirmed_not_none(self):
        self.assertIsNone(self.held(fake()))

    def test_background_list_answers_both_ways(self):
        self.assertFalse(self.held(fake(inventory=dict(rows=[], unknown=[], read=["A"]))))
        self.assertTrue(self.held(fake(inventory=dict(rows=[{"name": "A"}], unknown=[], read=["A"]))))
        self.assertIsNone(self.held(fake(inventory=dict(rows=[], unknown=["A"], read=["A"]))))
        self.assertIsNone(self.held(fake(inventory=dict(rows=[], unknown=[], read=["A"]), age=999)))

    def test_mt5_read_without_a_position(self):
        self.assertFalse(self.held(fake(has={"A": False})))
        self.assertIsNone(self.held(fake(has={"A": False}, read=999)))

    def test_mt5_alone_never_says_none_while_ctrader_may_still_hold(self):
        """2026-12-11 23:29: 場外 hit its TP, 場內 (cTrader) was held one more
        minute until its SL; the screen already said 「沒有持倉」."""
        now = time.time()
        half = [row(state="closed", outcome="tp", side="external", closed_at=now - 20)]
        self.assertIsNone(self.held(fake(half, has={"A": False})))
        # ... also while the list read just before that close said 持倉中 / none.
        for found in ([{"name": "A"}], []):
            self.assertIsNone(self.held(fake(half, has={"A": False}, age=30,
                                             inventory=dict(rows=found, unknown=[], read=["A"]))))
        # 場內 still listed after the close: held; read empty after it: none.
        self.assertTrue(self.held(fake(half, has={"A": False}, age=5,
                                       inventory=dict(rows=[{"name": "A"}], unknown=[], read=["A"]))))
        self.assertFalse(self.held(fake(half, has={"A": False}, age=5,
                                        inventory=dict(rows=[], unknown=[], read=["A"]))))
        # 場內 confirmed closed: none at once, as before.
        whole = [dict(half[0], internal_closed_confirmed_at=now - 10)]
        self.assertFalse(self.held(fake(whole, has={"A": False})))
        # The close is not on record yet (row still 持倉中): not 「沒有持倉」 either.
        self.assertIsNone(self.held(fake([row(state="open", entry_at=now - 900)], has={"A": False})))

    def test_without_a_ctrader_side_mt5_is_the_whole_answer(self):
        app = fake([row(state="closed", outcome="tp", side="external", closed_at=time.time() - 20)], has={"A": False})
        app.store.data["ui"] = {"internal_platform": "MT5", "external_platform": "MT5"}
        self.assertFalse(self.held(app))

    def test_entry_after_the_last_read_wins(self):
        rows = [row(state="open", entry_at=time.time(), recorded_at=time.time())]
        self.assertTrue(self.held(fake(rows, inventory=dict(rows=[], unknown=[], read=["A"]))))

    def test_close_after_the_last_read_wins(self):
        rows = [row(state="closed", outcome="tp", closed_at=time.time())]
        self.assertIsNone(self.held(fake(rows, inventory=dict(rows=[{"name": "A"}], unknown=[], read=["A"]))))

    def test_last_close_is_this_profiles_newest_and_only_confirmed_ones(self):
        rows = [row(state="closed", closed_at=NOW - 400), row(state="closed", outcome="tp", closed_at=NOW - 372),
                row(state="unknown", recorded_at=NOW - 5), row(state="open", recorded_at=NOW - 3),
                row(profile="B", state="closed", closed_at=NOW - 1)]
        self.assertEqual(ps.last_closed(rows, "A"), NOW - 372)
        self.assertIsNone(ps.last_closed([row(state="unknown")], "A"))

    def test_elapsed_words(self):
        for seconds, text in ((0, "0 秒"), (59, "59 秒"), (372, "6 分 12 秒"), (362, "6 分 02 秒"), (3600, "1 小時 0 分"),
                              (7_530, "2 小時 5 分"), (90_000, "1 天 1 小時")):
            self.assertEqual(ps.elapsed(seconds), text)

    def test_clock_shows_the_date_on_another_day(self):
        app = fake([row(state="closed", closed_at=NOW - 372)])
        self.assertRegex(ps.status(app, now=NOW)["clock"], r"^\d\d:\d\d:\d\d$")
        self.assertRegex(ps.status(app, now=NOW + 3 * 86400)["clock"], r"^\d\d/\d\d \d\d:\d\d$")

    def test_texts(self):
        value = ps.status(fake([row(state="closed", closed_at=NOW - 372)],
                               inventory=dict(rows=[], unknown=[], read=["A"])), now=NOW)
        html = ps.main_html(value)
        for part in ("沒有持倉", "距上次平倉", "6 分 12 秒", value["clock"]):
            self.assertIn(part, html)
        self.assertNotIn("前", html)
        plain = [text for text, _ in ps.side_choices(value)]
        self.assertEqual(plain[0], "● 沒有持倉  距上次平倉 6 分 12 秒")
        self.assertEqual(plain[-1], "● 沒有持倉")
        self.assertIn("沒有平倉紀錄", ps.main_html(dict(value, ago="", clock="")))

    def test_while_held_it_shows_how_long_since_the_entry(self):
        rows = [row(state="closed", closed_at=NOW - 3000), row(state="open", entry_at=NOW - 372)]
        value = ps.status(fake(rows), now=NOW)
        self.assertTrue(value["held"])
        self.assertEqual(value["entry_ago"], "6 分 12 秒")
        self.assertRegex(value["entered"], r"^\d\d:\d\d:\d\d$")
        html = ps.main_html(value)
        for part in ("持倉中", "本筆已進場", "6 分 12 秒", "（" + value["entered"] + "）"):
            self.assertIn(part, html)
        self.assertNotIn("平倉", html)
        plain = [text for text, _ in ps.side_choices(value)]
        self.assertEqual(plain[0], f"● 持倉中  本筆已進場 6 分 12 秒（{value['entered']}）")
        self.assertIn("● 持倉中  本筆已進場 6 分 12 秒", plain)        # no room for the time: without it
        self.assertIn("● 持倉中  已進場 6 分 12 秒", plain)            # less room: the shorter word
        self.assertFalse(any("上次" in text for text in plain))
        self.assertEqual(plain[-1], "● 持倉中")
        self.assertFalse(any("平倉" in text for text in plain))
        self.assertEqual((ps.phone(value)["entry_at"], ps.phone(value)["entered"]), (round(NOW - 372), value["entered"]))
        # The entry not on record: the word alone, never the last close.
        gone = dict(value, entry_at=None, entry_ago="", entered="")
        self.assertNotIn("平倉", ps.main_html(gone))
        self.assertNotIn("進場", ps.main_html(gone))
        self.assertEqual([text for text, _ in ps.side_choices(gone)], ["● 持倉中"])
        self.assertIsNone(ps.phone(gone)["entry_at"])
        # Not held: nothing about the entry.
        idle = ps.status(fake([row(state="closed", closed_at=NOW - 372)],
                              inventory=dict(rows=[], unknown=[], read=["A"])), now=NOW)
        self.assertEqual((idle["entry_at"], idle["entry_ago"], idle["entered"]), (None, "", ""))


class ScreenTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def value(self, **kw):
        return dict(dict(held=False, word="沒有持倉", color=ps.IDLE_COLOR, ago="6 分 12 秒", clock="21:44:14"), **kw)

    def test_every_position_panel_says_the_same_when_unconfirmed(self):
        panel = self.panel()
        for held, words in ((None, "持倉未確認，請看平台"), (False, "目前沒有持倉")):
            with patch.object(ps, "status", return_value=self.value(held=held, word=ps.WORDS[held])):
                self.w._refresh_position_status()
            self.assertIn(ps.WORDS[held], self.w.position_status_label.text())
            self.assertEqual(self.w.live_pnl_bar.empty_text, words)
            self.assertEqual(panel.live_bar.empty_text, words)

    def panel(self):
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        self.qtapp.processEvents()
        return self.w.side_panel

    def test_main_and_side_show_it_and_it_never_breaks_the_screen(self):
        panel = self.panel()
        with patch.object(ps, "status", return_value=self.value()):
            self.w._refresh_position_status()
        self.assertIn("6 分 12 秒", self.w.position_status_label.text())
        self.assertIn("沒有持倉", panel.position_status_label.text())
        with patch.object(ps, "status", side_effect=RuntimeError("x")):
            self.w._refresh_position_status()
        self.assertEqual(self.w.position_status_label.text(), "")

    def test_side_line_never_widens_or_heightens_the_panel(self):
        panel = self.panel()
        size = panel.size()
        value = self.value(ago="23 小時 59 分")
        refresh = patch.object(ps, "status", return_value=value)   # the 1-second refresh may run meanwhile
        refresh.start()
        self.addCleanup(refresh.stop)
        for audit in ("", "已核對 21:49:59 · 59 秒前｜數值相同", "正在核對餘額與每日盈虧，請稍候…這是一段很長很長的說明文字"):
            panel.balance_audit_label.setText(audit)
            self.w.position_status_value = value
            panel.show_position_status()
            panel._fit_contents()
            self.qtapp.processEvents()
            self.assertEqual(panel.size(), size)
            self.assertIn("沒有持倉", panel.position_status_label.text())

    def test_a_ticking_second_changes_nothing_but_the_digits(self):
        panel = self.panel()
        seen = set()
        for audit, ago in (("9 秒前", "9 分 09 秒"),
                           ("10 秒前", "9 分 10 秒"),
                           ("59 秒前", "9 分 59 秒"),
                           ("1 分前", "10 分 00 秒")):
            panel.balance_audit_label.setText(audit)
            self.w.position_status_value = self.value(ago=ago)
            panel.show_position_status()
            text = panel.position_status_label.text()
            self.assertIn(ago, text)
            seen.add((panel.position_status_label.width(), text.replace(ago, "")))
        self.assertEqual(len(seen), 1, seen)

    def test_short_audit_text_leaves_room_for_the_whole_sentence(self):
        panel = self.panel()
        self.w.position_status_value = self.value()
        panel.balance_audit_label.setText("")
        panel.show_position_status()
        self.assertIn("距上次平倉", panel.position_status_label.text())
        panel.balance_audit_label.setText("x" * 60)
        panel.show_position_status()
        self.assertNotIn("平倉", panel.position_status_label.text())


class PhoneTests(mobile.MobileDesktopAdapterTests):
    """手機：「目前持倉」右邊的持倉狀態、換商品."""

    def products(self):
        settings = TradeSheetSettings("第一階段", ("第一階段", "真金階段"), dict(C2=False, B6=False, E14=True),
                                      "黃金", ("黃金", "NAS100"))
        self.w._show_trade_sheet_settings((self.w._trade_settings_context(), settings, ""))

    def test_phone_gets_the_computers_status_without_changing_the_revision(self):
        status = dict(held=False, word="沒有持倉", color=ps.IDLE_COLOR, at=NOW - 372.4, ago="6 分 12 秒", clock="")
        with patch.object(ps, "status", return_value=status):
            self.w._refresh_position_status()
        self.controller.tick()
        revision = self.controller.server.revision
        self.assertEqual(self.controller.server.state["position_status"],
                         {"word": "沒有持倉", "color": ps.IDLE_COLOR, "held": False, "at": round(NOW - 372.4),
                          "clock": "", "entry_at": None, "entered": ""})
        with patch.object(ps, "status", return_value=dict(status, held=True, word="持倉中", at=None)):
            self.w._refresh_position_status()
        self.controller.tick()
        self.assertEqual(self.controller.server.state["position_status"]["word"], "持倉中")
        self.assertIsNone(self.controller.server.state["position_status"]["at"])
        self.assertEqual(self.controller.server.revision, revision)     # a command is never refused for it
        self.w.position_status_value = None
        self.assertIsNone(self.controller.snapshot()["position_status"])

    def test_product_is_shown_as_on_the_computer_and_switched_by_the_computer(self):
        self.products()
        self.controller.tick()
        state = self.controller.server.state
        self.assertEqual((state["products"], state["product"], state["product_enabled"]),
                         (["GOLD", "NAS100"], "GOLD", True))
        with patch.object(self.w, "_confirm_trade_setting") as change:
            self.command("product", {"value": "NAS100"})
            self.qtapp.processEvents()
            change.assert_called_once_with("D2", "NAS100")
        with patch.object(self.w, "_confirm_trade_setting") as change:
            self.controller.active = None
            self.command("product", {"value": "BTCUSD"})
            self.qtapp.processEvents()
        change.assert_not_called()
        self.assertEqual(self.replies[-1]["type"], "rejected")

    def test_product_without_the_sheets_list_is_only_shown(self):
        self.controller.tick()
        state = self.controller.server.state
        self.assertFalse(state["product_enabled"])
        self.assertLessEqual(len(state["products"]), 1)
        self.command("product", {"value": "NAS100"})
        self.assertEqual(self.replies[-1]["type"], "rejected")


for _name in list(vars(mobile.MobileDesktopAdapterTests)):       # its own tests run in test_mobile_remote
    if _name.startswith("test_"):
        setattr(PhoneTests, _name, None)


class PhonePageTests(unittest.TestCase):
    """The page's own script: the line on the 方案 row, and what it says."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def page(self, **state):
        base = dict(profile="A", live_profile="A", live_choices=[], live_closed=None, live_pnl=None,
                    position_status={"word": "沒有持倉", "color": "#8d879b", "at": NOW - 372})
        engine = QJSEngine()
        engine.evaluate("""
            var els={};function cls(){const set=new Set();return{add:n=>set.add(n),remove:n=>set.delete(n),
              toggle:(n,on)=>on?set.add(n):set.delete(n),contains:n=>set.has(n)};}
            function make(){return{style:{},classList:cls(),hidden:false,kids:[],options:[],parentElement:{classList:cls()},
              append(...k){this.kids.push(...k);},replaceChildren(...k){this.kids=k;},
              get text(){return (this.textContent||"")+this.kids.map(k=>typeof k==="string"?k:k.text).join("");}};}
            var document={createElement:make};function $(id){return els[id]=els[id]||make();}
            function node(tag,text,c){const e=make();if(text!==undefined)e.textContent=text;e.className=c;return e;}
            function renderLivePick(){}function renderClosed(){}function lpPaint(){}
            Date.now=()=>%d;""" % (NOW * 1000))
        start, end = JS.index("function renderLive(m){"), JS.index("/* 現價 label beside")
        for code in (JS[start:end], JS[JS.index("function posElapsed"):JS.index("setInterval(renderPosition")]):
            result = engine.evaluate(code)
            self.assertFalse(result.isError(), result.toString())
        result = engine.evaluate("var state=%s;renderLive(state.live_pnl);renderPosition();"
                                 "JSON.stringify([$('livePnl').hidden,$('posStatus').hidden,$('posStatus').text])"
                                 % json.dumps(dict(base, **state)))
        self.assertFalse(result.isError(), result.toString())
        return json.loads(result.toString())

    def test_the_line_is_on_the_profile_row_at_the_top(self):
        row = HTML[HTML.index('<label class="wide">方案'):]
        self.assertIn('id="posStatus"', row[:row.index("</label>")])

    def test_no_position_shows_only_that_line(self):
        self.assertEqual(self.page(), [True, False, "沒有持倉距上次平倉 6 分 12 秒"])

    def test_no_close_on_record_shows_only_the_word(self):
        self.assertEqual(self.page(position_status={"word": "持倉未確認", "color": "#8d879b", "at": None}),
                         [True, False, "持倉未確認"])

    def test_its_own_position_only_says_so(self):
        held = {"word": "持倉中", "color": "#55e597", "held": True, "at": NOW - 372}
        self.assertEqual(self.page(live_pnl={"x": 1}, position_status=held), [False, False, "持倉中"])
        held.update(entry_at=NOW - 372, entered="02:16:43")
        self.assertEqual(self.page(live_pnl={"x": 1}, position_status=held)[:2], [False, False])
        self.assertRegex(self.page(live_pnl={"x": 1}, position_status=held)[2], r"^持倉中本筆已進場 \d+ 分 \d\d 秒（02:16:43）$")

    def test_another_profiles_position_or_closed_card_leaves_it_alone(self):
        for other in (dict(live_pnl={"x": 1}), dict(live_closed={"profile": "B"})):
            self.assertEqual(self.page(live_profile="B", **other),
                             [False, False, "沒有持倉距上次平倉 6 分 12 秒"])

    def test_old_computer_without_the_status_shows_nothing(self):
        self.assertEqual(self.page(position_status=None)[:2], [True, True])


if __name__ == "__main__":
    unittest.main()
