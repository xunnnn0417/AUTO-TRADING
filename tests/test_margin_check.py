"""保證金用量檢查與「方案下拉不列出目前方案」。"""
import os
import unittest
from pathlib import Path
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from trading_helper import gui  # noqa: E402
from trading_helper.compact_controls import HoverStageCombo, LiveProfileCombo  # noqa: E402
from trading_helper.margin_check import (  # noqa: E402
    MARGIN_SHEET_REFERENCES, LiveQuote, after_entry_message, block_message, check_margin,
    near_message, parse_leverage, parse_percent,
)

LARK_GOLD = {"A31": "目前槓桿(1:N)", "B31": "10", "A32": "保證金上限", "B32": "50%",
             "A33": "提醒線(上限×85%)", "B33": "42.5%"}


def gold(lot, **calc):
    return check_margin({**LARK_GOLD, **calc}, label="黃金", per_point=Decimal(100),
                        lot=lot, price="3,794", balance="50000")


class MarginRulesTests(unittest.TestCase):
    def test_reads_the_three_sheet_rows(self):
        self.assertEqual(MARGIN_SHEET_REFERENCES["運算區"],
                         ("A31", "B31", "A32", "B32", "A33", "B33", "B43"))

    def test_leverage_and_percent_forms(self):
        self.assertEqual(parse_leverage("1:30"), 30)
        self.assertEqual(parse_leverage("1:7.4"), Decimal("7.4"))
        self.assertEqual(parse_leverage("100"), 100)
        for blank in ("", None, "abc", "2:30", "0"):
            self.assertIsNone(parse_leverage(blank))
        self.assertEqual(parse_percent("20%"), Decimal("0.2"))
        self.assertEqual(parse_percent("0.75"), Decimal("0.75"))
        self.assertEqual(parse_percent("75"), Decimal("0.75"))

    def test_ok_near_and_over(self):
        ok = gold("0.48")                         # 36.4%
        self.assertEqual(ok.state, "ok")
        self.assertEqual(ok.usage.quantize(Decimal("0.001")), Decimal("0.364"))
        near = gold("0.60")                       # 45.5%
        self.assertEqual(near.state, "near")
        self.assertIsNone(block_message(near))
        title, text, info = near_message(near)
        self.assertEqual(title, "保證金快到上限")
        self.assertIn("45.5%", text)
        self.assertIn("42.5%", text)
        self.assertIn("0.6 手 × 即時價 3,794 × 每點 $100", info)
        over = gold("0.70")                       # 53.1%
        self.assertEqual(over.state, "over")
        title, text, info = block_message(over)
        self.assertEqual(title, "超過保證金上限")
        self.assertIn("不能進場", text)
        self.assertIn("未送單", info)

    def test_index_uses_its_own_point_value(self):
        calc = {**LARK_GOLD, "B32": "75%", "B33": "63.75%"}
        check = check_margin(calc, label="US30", per_point=Decimal(1), lot="7.4",
                             price="50750", balance="50000")
        self.assertEqual(check.state, "over")       # 75.1% > 75%
        check = check_margin(calc, label="NAS100", per_point=Decimal(1), lot="6.1",
                             price="26900", balance="50000")
        self.assertEqual(check.state, "ok")         # 32.8%

    def test_blank_leverage_blocks(self):
        check = gold("0.48", B31="")
        self.assertEqual(check.state, "blank")
        self.assertEqual(block_message(check)[0], "沒有槓桿資料")
        self.assertEqual(gold("0.48", B32="").state, "blank")

    def test_old_sheet_or_missing_numbers_are_skipped(self):
        self.assertEqual(check_margin({}, label="黃金", per_point=100, lot=1, price=1, balance=1).state, "skip")
        self.assertEqual(gold("0.48", A31="").state, "skip")
        missing = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="", price="3794",
                               balance="50000")
        self.assertEqual(missing.state, "skip")
        self.assertIsNone(block_message(missing))
        self.assertIsNone(after_entry_message(missing))

    def test_no_live_price_never_blocks_but_says_so_after_entry(self):
        check = check_margin(LARK_GOLD, label="黃金", per_point=Decimal(100), lot="0.70",
                             price=None, balance="50000")
        self.assertEqual(check.state, "noprice")
        self.assertIsNone(block_message(check))
        title, text, info = after_entry_message(check)
        self.assertEqual(title, "沒有檢查保證金")
        self.assertIn("MT5 即時價、cTrader 當日最高價都沒有", text)
        self.assertIn("只讀", info)
        # Blank leverage still blocks, price or not.
        self.assertEqual(check_margin({**LARK_GOLD, "B31": ""}, label="黃金", per_point=100,
                                      lot="0.7", price=None, balance="1").state, "blank")

    def test_missing_line_falls_back_to_85_percent(self):
        check = gold("0.60", B33="")
        self.assertEqual(check.line, Decimal("0.425"))
        self.assertEqual(check.state, "near")


def instruction(symbol="GOLD", lot="0.60"):
    # D6 (5000) is NOT the price used any more: the live MT5 quote is.
    return SimpleNamespace(symbol=symbol, internal=SimpleNamespace(lot=Decimal(lot)),
                           internal_entry_price=Decimal("5000"), internal_balance=Decimal("50000"))


class FakeSampler:
    def __init__(self, rows=(), error=""):
        self.rows, self.error, self.stopped = list(rows), error, False
        self._process = SimpleNamespace(poll=lambda: None)

    def stop(self):
        self.stopped = True


def quote(ask="3794", bid="3793.5", now=1000.0, age=0.5, error=""):
    rows = [] if ask is None else [{"t": now - age, "bid": bid, "ask": ask}]
    made = []

    def factory(symbol):
        made.append(symbol)
        return FakeSampler(rows, error)
    live = LiveQuote(factory, clock=lambda: now, monotonic=lambda: now)
    live.made = made
    return live


class FillHookTests(unittest.TestCase):
    def fake(self, item, calc=LARK_GOLD, live=None):
        logs = []
        live = live or quote()
        return SimpleNamespace(instruction=item, ruler_sheet_values={"運算區": dict(calc)},
                               log=logs.append, logs=logs, _margin_live_quote=lambda: live)

    def test_only_the_internal_side_of_gold_or_index_is_checked(self):
        check = gui.TradingHelperApp._margin_check_for_fill
        self.assertIsNone(check(self.fake(instruction()), ("external",)))
        self.assertIsNone(check(self.fake(instruction("XAGUSD")), ("internal",)))
        fake = self.fake(instruction())
        self.assertEqual(check(fake, ("internal", "external")).state, "near")
        self.assertIn("保證金用量 45.5%", fake.logs[-1])
        with patch("trading_helper.test_mode.active_test_symbol_override", return_value="BTCUSD"):
            self.assertIsNone(check(self.fake(instruction()), ("internal",)))

    def test_live_price_not_d6_and_sheet_point_value(self):
        check = gui.TradingHelperApp._margin_check_for_fill
        fake = self.fake(instruction(), live=quote(ask="3794"))
        result = check(fake, ("internal",))
        self.assertEqual(result.price, Decimal("3794"))     # not D6 5000
        self.assertEqual(result.state, "near")
        # 運算區 B43 wins over the built-in point value.
        fake = self.fake(instruction(), calc={**LARK_GOLD, "B43": "50"})
        self.assertEqual(check(fake, ("internal",)).per_point, Decimal("50"))
        # A stale quote (MT5 closed) is no price.
        fake = self.fake(instruction(), live=quote(age=30, error="沒有開著的 MT5"))
        result = check(fake, ("internal",))
        self.assertEqual(result.state, "noprice")
        self.assertEqual(fake._margin_live_quote().error(), "沒有開著的 MT5")

    def test_lot_from_the_same_read_as_leverage(self):
        check = gui.TradingHelperApp._margin_check_for_fill
        same = {"運算區": dict(LARK_GOLD), "主要計算區": {"E8": "0.60", "C6": "40,000"}}
        fake = self.fake(instruction())
        fake.ruler_sheet_values = same
        result = check(fake, ("internal",))
        self.assertEqual(result.balance, Decimal("40000"))     # C6 of that same read
        self.assertEqual(result.state, "over")                 # 56.9% at 40,000
        fake.ruler_sheet_values = {**same, "主要計算區": {"E8": "0.65", "C6": "40000"}}
        changed = check(fake, ("internal",))
        self.assertEqual(changed.state, "changed")
        title, text, info = block_message(changed)
        self.assertEqual(title, "試算表剛變過")
        self.assertIn("0.6 手", text)
        self.assertIn("0.65 手", text)
        self.assertIn("未送單", info)

    def test_old_sheet_keeps_the_fill_going(self):
        fake = self.fake(instruction(), calc={})
        result = gui.TradingHelperApp._margin_check_for_fill(fake, ("internal",))
        self.assertEqual(result.state, "skip")
        self.assertIn("保證金檢查略過", fake.logs[-1])

    def test_over_limit_never_starts_the_fill(self):
        shown, started = [], []
        over = gold("0.70")
        fake = SimpleNamespace(
            _random_lines_ready=lambda *_a: True,
            _margin_check_for_fill=lambda roles: over,
            _show_margin_notice=lambda *a: shown.append(a),
            _start=lambda *a, **k: started.append(a),
            auto_entry_on_fill_both=SimpleNamespace(isChecked=lambda: True))
        gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"),
                                                {"internal": "cTrader", "external": "MT5"})
        self.assertEqual(started, [])
        self.assertEqual(shown[0][0], "超過保證金上限")

    def test_near_reminds_only_after_the_task_finished(self):
        emitted = []
        fake = SimpleNamespace(signals=SimpleNamespace(
            margin_reminder=SimpleNamespace(emit=emitted.append)))
        near = gold("0.60")
        wrap = gui.TradingHelperApp._with_margin_reminder
        task = wrap(fake, lambda: "done", near)
        self.assertEqual(emitted, [])
        self.assertEqual(task(), "done")
        self.assertEqual(emitted, [near])

        def fails():
            raise RuntimeError("未送單")
        with self.assertRaises(RuntimeError):
            wrap(fake, fails, near)()
        self.assertEqual(len(emitted), 1)
        plain = lambda: None  # noqa: E731
        self.assertIs(wrap(fake, plain, gold("0.48")), plain)
        self.assertIs(wrap(fake, plain, None), plain)
        unknown = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.6",
                               price=None, balance="50000")
        wrap(fake, plain, unknown)()
        self.assertEqual(emitted[-1], unknown)


class WaitUntilReadyTests(unittest.TestCase):
    """準備好才開始：價格剛連上或試算表那次讀取還沒回來 → 最多等 2 秒。"""

    def fake(self, checks, warming=True, day_high=None):
        timers, started, shown, logs = [], [], [], []
        live = SimpleNamespace(warming=lambda: warming, error=lambda: "")
        fake = SimpleNamespace(
            _margin_check_for_fill=lambda roles, **k: checks.pop(0),
            _margin_day_high=lambda key, platform: day_high,
            DAY_HIGH_WAIT_SECONDS=8.0,
            _margin_live_quote=lambda: live,
            _show_margin_notice=lambda *a: shown.append(a),
            _start=lambda *a, **k: started.append(a),
            _trade_settings_context=lambda: ("方案",),
            emergency=SimpleNamespace(event=SimpleNamespace(is_set=lambda: False)),
            log=logs.append, MARGIN_WAIT_SECONDS=2.0,
            auto_entry_on_fill_both=SimpleNamespace(isChecked=lambda: False),
            _after_close_user_action=lambda: None,
            _random_lines_ready=lambda *_a: True,
            _with_margin_reminder=lambda task, check: task,
            _fill_both_task=lambda *a, **k: None)
        fake._start_fill_worker = lambda roles, platforms, **k: gui.TradingHelperApp._start_fill_worker(
            fake, roles, platforms, **k)
        fake._resume_margin_wait = lambda *a: gui.TradingHelperApp._resume_margin_wait(fake, *a)
        fake.timers, fake.started, fake.shown, fake.logs = timers, started, shown, logs
        return fake

    def run_timers(self, fake):
        while fake.timers:
            fake.timers.pop(0)()

    def test_waits_for_the_price_then_starts(self):
        price = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.48",
                             price="3794", balance="50000")
        nopr = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.48",
                            price=None, balance="50000")
        fake = self.fake([nopr, nopr, price])
        with patch.object(gui.QTimer, "singleShot",
                          side_effect=lambda ms, ctx, fn: fake.timers.append(fn)):
            gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"),
                                                    {"internal": "cTrader", "external": "MT5"})
            self.assertEqual(fake.started, [])            # not yet: waiting
            gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"), {})
            self.assertEqual(len(fake.timers), 1)         # a 2nd click does not double up
            self.run_timers(fake)
        self.assertEqual(len(fake.started), 1)
        self.assertIsNone(fake._margin_wait_token)

    def test_gives_up_after_two_seconds_and_says_so(self):
        nopr = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.48",
                            price=None, balance="50000")
        fake = self.fake([nopr] * 100)
        clock = [100.0]
        with patch.object(gui.time, "monotonic", side_effect=lambda: clock[0]),              patch.object(gui.QTimer, "singleShot",
                          side_effect=lambda ms, ctx, fn: fake.timers.append(fn)):
            gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"),
                                                    {"internal": "cTrader", "external": "MT5"})
            clock[0] = 102.5
            self.run_timers(fake)
        self.assertEqual(len(fake.started), 1)            # no price: still fills
        self.assertIn("沒有檢查", fake.logs[-1])

    def test_no_mt5_at_all_never_waits(self):
        nopr = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.48",
                            price=None, balance="50000")
        fake = self.fake([nopr], warming=False)
        with patch.object(gui.QTimer, "singleShot") as timer:
            gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"),
                                                    {"internal": "cTrader", "external": "MT5"})
        timer.assert_not_called()
        self.assertEqual(len(fake.started), 1)


class DayHighFallbackTests(unittest.TestCase):
    """MT5 讀不到：改用場內 cTrader 當日最高價（只讀、偏保守），超過上限照樣擋。"""

    def fake(self, high_states, *, lot="0.48"):
        nopr = check_margin(LARK_GOLD, label="黃金", per_point=100, lot=lot,
                            price=None, balance="50000")
        waiter = WaitUntilReadyTests()
        fake = waiter.fake([], warming=False)
        fake.priced = []

        def margin(roles, price=None, price_source=""):
            if price is None:
                return nopr
            fake.priced.append((price, price_source))
            return check_margin(LARK_GOLD, label="黃金", per_point=100, lot=lot, price=price,
                                balance="50000", price_source=price_source)
        fake._margin_check_for_fill = margin
        fake._margin_day_high = lambda key, platform: high_states.pop(0)
        return fake

    def click(self, fake, clock=None):
        timers = fake.timers
        with patch.object(gui.QTimer, "singleShot",
                          side_effect=lambda ms, ctx, fn: timers.append(fn)):
            gui.TradingHelperApp._start_fill_worker(fake, ("internal", "external"),
                                                    {"internal": "cTrader", "external": "MT5"})
            while timers:
                if clock is not None:
                    clock[0] += 1.0
                timers.pop(0)()

    def test_over_the_limit_by_day_high_is_blocked(self):
        fake = self.fake([{"pending": True}, {"pending": True},
                          {"price": Decimal("3823.01"), "note": "Gold vs US Dollar"}], lot="0.70")
        self.click(fake)
        self.assertEqual(fake.started, [])                    # never filled
        self.assertEqual(fake.shown[0][0], "超過保證金上限")
        self.assertIn("cTrader 當日最高價 3,823.01", fake.shown[0][2])
        self.assertEqual(fake.priced, [(Decimal("3823.01"), "cTrader 當日最高價")])

    def test_below_the_line_fills_without_a_later_notice(self):
        fake = self.fake([{"pending": True}, {"price": Decimal("3823.01"), "note": ""}])
        reminders = []
        fake._with_margin_reminder = lambda task, check: reminders.append(check) or task
        self.click(fake)
        self.assertEqual(len(fake.started), 1)
        self.assertEqual(reminders[0].state, "ok")
        self.assertIsNone(after_entry_message(reminders[0]))

    def test_unreadable_day_high_fills_and_reminds_after(self):
        fake = self.fake([{"pending": True}, {"price": None, "note": "cTrader 下單面板的商品是 GER40"}])
        self.click(fake)
        self.assertEqual(len(fake.started), 1)
        self.assertTrue(any("也讀不到" in x and "GER40" in x for x in fake.logs))
        self.assertIn("沒有檢查", fake.logs[-1])

    def test_slow_read_gives_up_after_eight_seconds(self):
        clock = [100.0]
        fake = self.fake([{"pending": True}] * 100)
        with patch.object(gui.time, "monotonic", side_effect=lambda: clock[0]):
            self.click(fake, clock)
        self.assertEqual(len(fake.started), 1)
        self.assertLessEqual(clock[0], 109.0)

    def test_mt5_price_never_reads_ctrader(self):
        price = check_margin(LARK_GOLD, label="黃金", per_point=100, lot="0.48",
                             price="3794", balance="50000")
        fake = WaitUntilReadyTests().fake([price], warming=False)
        fake._margin_day_high = lambda *a: self.fail("cTrader read without need")
        self.click(fake)
        self.assertEqual(len(fake.started), 1)

    def test_background_read_once_per_click(self):
        from trading_helper import margin_check
        calls = []

        def reader(handle, symbol):
            calls.append((handle, symbol))
            return Decimal("3823.01"), "Gold vs US Dollar"
        fake = SimpleNamespace(_margin_day_high_read=reader, instruction=SimpleNamespace(symbol="GOLD"),
                               log=lambda *_: None)
        fake._margin_day_high_reader = lambda: gui.TradingHelperApp._margin_day_high_reader(fake)
        main = SimpleNamespace(handle=19269914)
        with patch.object(gui, "_bound_broker_main", return_value=main) as bound,              patch.object(gui.QApplication, "platformName", return_value="offscreen"):
            state = gui.TradingHelperApp._margin_day_high(fake, 1.0, "cTrader")
            for _ in range(200):
                if not state.get("pending"):
                    break
                import time
                time.sleep(0.01)
            again = gui.TradingHelperApp._margin_day_high(fake, 1.0, "cTrader")
        self.assertIs(again, state)
        self.assertEqual(state["price"], Decimal("3823.01"))
        self.assertEqual(calls, [(19269914, "GOLD")])
        self.assertEqual(bound.call_args.args[1:3], ("cTrader", "internal"))
        self.assertTrue(bound.call_args.kwargs["display_only"])
        # MT5 inside / offscreen: no cTrader read at all.
        self.assertIsNone(gui.TradingHelperApp._margin_day_high(fake, 2.0, "MT5"))
        plain = SimpleNamespace(instruction=fake.instruction, log=lambda *_: None)
        plain._margin_day_high_reader = lambda: gui.TradingHelperApp._margin_day_high_reader(plain)
        with patch.object(gui.QApplication, "platformName", return_value="offscreen"):
            self.assertIsNone(gui.TradingHelperApp._margin_day_high(plain, 3.0, "cTrader"))
        # Outside tests the real read-only reader is used.
        with patch.object(gui.QApplication, "platformName", return_value="windows"):
            self.assertIs(gui.TradingHelperApp._margin_day_high_reader(plain),
                          margin_check.read_ctrader_day_high)


class DayHighTextTests(unittest.TestCase):
    def control(self, aid, text, visible=True):
        return SimpleNamespace(element_info=SimpleNamespace(automation_id=aid),
                               window_text=lambda: text, is_visible=lambda: visible)

    def read(self, symbol, *items):
        from trading_helper.margin_check import CTRADER_HIGH_ID, day_high_from_controls
        from trading_helper.uia_inventory import SYMBOL_DESCRIPTION_ID
        ids = {"name": SYMBOL_DESCRIPTION_ID, "high": CTRADER_HIGH_ID}
        return day_high_from_controls([self.control(ids[k], t, *v) for k, t, *v in items], symbol)

    def test_cTrader_split_digits(self):
        from trading_helper.margin_check import parse_quote_text
        self.assertEqual(parse_quote_text("3823.01 "), Decimal("3823.01"))
        self.assertEqual(parse_quote_text("27087.2 0"), Decimal("27087.20"))
        self.assertEqual(parse_quote_text("53833. 0"), Decimal("53833.0"))
        for bad in ("", None, "-", "abc", "0"):
            self.assertIsNone(parse_quote_text(bad))

    def test_only_the_same_product(self):
        price, _ = self.read("GOLD", ("name", "Gold vs US Dollar"), ("high", "3823.01 "))
        self.assertEqual(price, Decimal("3823.01"))
        price, _ = self.read("JPN225", ("name", "Japan Nikkei 225"), ("high", "60321. 5"))
        self.assertEqual(price, Decimal("60321.5"))
        price, _ = self.read("NAS100", ("name", "USA NASDAQ 100 Index"), ("high", "27087.2 0"))
        self.assertEqual(price, Decimal("27087.20"))
        price, note = self.read("GOLD", ("name", "German DAX 40"), ("high", "25917.0"))
        self.assertIsNone(price)
        self.assertIn("German DAX 40", note)
        price, _ = self.read("GOLD", ("name", "Gold vs US Dollar"), ("name", "Silver vs US Dollar"),
                             ("high", "3823.01"))
        self.assertIsNone(price)
        price, _ = self.read("GOLD", ("name", "Gold vs US Dollar"), ("high", "3823.01", False))
        self.assertIsNone(price)


class SameReadTests(unittest.TestCase):
    def test_two_tabs_in_one_request_and_fallback(self):
        from trading_helper.sheets import SheetReader
        calls = []

        class Book:
            def values_batch_get(self, ranges):
                calls.append(list(ranges))
                return {"valueRanges": [{"values": [["10"]]}, {}, {"values": [["0.46"]]}]}
        reader = SheetReader()
        config = {"mode": "service_account"}
        with patch.object(reader, "_open_gspread_worksheet",
                          return_value=SimpleNamespace(spreadsheet=Book())):
            got = reader.read_tabs_a1_values(config, {"運算區": ("B31", "B32"),
                                                       "主要計算區": ("E8",)})
        self.assertEqual(calls, [["'運算區'!B31", "'運算區'!B32", "'主要計算區'!E8"]])
        self.assertEqual(got, {"運算區": {"B31": "10", "B32": ""}, "主要計算區": {"E8": "0.46"}})
        # Not possible in one request (no service account here): tab by tab, as before.
        with patch.object(reader, "read_a1_values",
                          side_effect=lambda cfg, cells: {c: cfg["worksheet"] for c in cells}):
            got = reader.read_tabs_a1_values({"mode": "csv"}, {"運算區": ("B31",),
                                                               "主要計算區": ("E8",)})
        self.assertEqual(got, {"運算區": {"B31": "運算區"}, "主要計算區": {"E8": "主要計算區"}})


class LiveQuoteTests(unittest.TestCase):
    def test_fresh_ask_restart_on_new_symbol_and_disabled_offscreen(self):
        live = quote(ask="26938.4", bid="26937.9")
        self.assertEqual(live.price("NAS100"), Decimal("26938.4"))
        self.assertEqual(live.made, ["NAS100"])
        live.price("NAS100")
        self.assertEqual(live.made, ["NAS100"])            # same symbol: same sampler
        first = live._sampler
        live.price("GOLD")
        self.assertTrue(first.stopped)
        self.assertEqual(live.made, ["NAS100", "GOLD"])
        self.assertIsNone(quote(age=6).price("GOLD"))         # older than 5 s
        self.assertIsNone(quote(ask=None).price("GOLD"))
        self.assertIsNone(LiveQuote(None).price("GOLD"))      # no factory: never reads MT5


class HideCurrentProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def check(self, combo, hidden=True):
        combo.addItems(["Lark_50k_考試", "Lark_50k_真金", "測試"]) if combo.count() == 0 else None
        combo.setCurrentIndex(0)
        combo.showPopup()
        view = combo.view()
        self.assertEqual([view.isRowHidden(r) for r in range(3)], [hidden, False, False])
        combo.hidePopup()
        self.assertEqual([view.isRowHidden(r) for r in range(3)], [False, False, False])

    def test_main_window_lists_every_profile(self):
        # 主畫面照舊全部列出（可拖曳排序目前方案）。
        combo = gui.DraggableProfileCombo()
        combo.set_names(["Lark_50k_考試", "Lark_50k_真金", "測試"])
        self.check(combo, hidden=False)
        live = LiveProfileCombo()
        live.set_locked(False)
        self.check(live, hidden=False)

    def test_side_panel_lists_leave_out_the_current_profile(self):
        from trading_helper import side_panel
        source = Path(side_panel.__file__).read_text(encoding="utf-8")
        self.assertIn("self.profile_selector.hide_current_in_list = True", source)
        self.assertIn("self.live_profile.hide_current_in_list = True", source)
        side = HoverStageCombo()
        side.hide_current_in_list = True
        self.check(side)
        live = LiveProfileCombo()
        live.hide_current_in_list = True
        live.set_locked(False)
        self.check(live)

    def test_other_dropdowns_and_single_profile_unchanged(self):
        stage = HoverStageCombo()
        stage.addItems(["第一階段", "第二階段"])
        stage.showPopup()
        self.assertFalse(stage.view().isRowHidden(stage.currentIndex()))
        stage.hidePopup()
        one = gui.DraggableProfileCombo()
        one.set_names(["測試"])
        one.showPopup()
        self.assertFalse(one.view().isRowHidden(0))
        one.hidePopup()


if __name__ == "__main__":
    unittest.main()
