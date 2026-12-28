"""Live hedge P/L: read-only MT5 side, the other side estimated by ratio."""
import unittest
from types import SimpleNamespace

from trading_helper.live_pnl import SideTargets, model, mt5_targets, side_targets


class LivePnlTests(unittest.TestCase):
    def test_sheet_distances_become_money(self):
        t = side_targets(-12.56, 46.63, 0.19, 100)
        self.assertAlmostEqual(t.sl, -238.64)
        self.assertAlmostEqual(t.tp, 885.97)

    def test_external_mt5_estimates_internal_by_the_same_progress(self):
        # 場外 SL −450 / TP +117; now −164 -> about half way (0.504).
        m = model(mt5_role="external", mt5_pnl=-164, mt5=SideTargets(tp=117, sl=-450),
                  other=SideTargets(tp=875, sl=-576), price=3555.41,
                  mt5_sl_price=3563.4, mt5_tp_price=3550.7)
        self.assertAlmostEqual(m["x"], 286 / 567)
        # 場外 at TP <=> 場內 at SL: 875 + x * (−576 − 875)
        self.assertAlmostEqual(m["internal"]["pnl"], round(875 - 286 / 567 * 1451, 2))
        self.assertAlmostEqual(m["zero"], 450 / 567)
        self.assertEqual(m["estimated"], "internal")
        self.assertEqual((m["sl_price"], m["tp_price"]), (3563.4, 3550.7))

    def test_internal_mt5_flips_the_bar(self):
        # MT5 is 場內: 場內 at its TP means 場外 at its SL (left end).
        m = model(mt5_role="internal", mt5_pnl=875, mt5=SideTargets(tp=875, sl=-576),
                  other=SideTargets(tp=117, sl=-450), price=1.0, mt5_sl_price=2.0, mt5_tp_price=3.0)
        self.assertAlmostEqual(m["x"], 0.0)
        self.assertAlmostEqual(m["external"]["pnl"], -450)
        self.assertEqual((m["sl_price"], m["tp_price"]), (3.0, 2.0))

    def test_position_sl_tp_prices_win_over_the_sheet(self):
        pos = SimpleNamespace(type=1, volume=0.25, price_open=3557.1, sl=3563.4, tp=3550.7)
        targets, sl_price, tp_price = mt5_targets(pos, 100, SideTargets(tp=1, sl=-1))
        self.assertAlmostEqual(targets.tp, 160.0)   # (3557.1−3550.7)×0.25×100
        self.assertAlmostEqual(targets.sl, -157.5)
        # No SL/TP on the position: the sheet amounts, prices derived from them.
        bare = SimpleNamespace(type=1, volume=0.25, price_open=3557.1, sl=0.0, tp=0.0)
        targets, sl_price, tp_price = mt5_targets(bare, 100, SideTargets(tp=117, sl=-450))
        self.assertEqual((targets.tp, targets.sl), (117, -450))
        self.assertAlmostEqual(tp_price, 3557.1 - 117 / 25)
        self.assertAlmostEqual(sl_price, 3557.1 + 450 / 25)


class TestProfileSymbolTests(unittest.TestCase):
    def test_test_profile_reads_the_crypto_from_the_mt5_window_title(self):
        from unittest.mock import patch
        from trading_helper import gui
        app = SimpleNamespace(
            internal_platform=SimpleNamespace(currentText=lambda: "cTrader"),
            external_platform=SimpleNamespace(currentText=lambda: "MT5"),
            log=lambda _t: None)
        for title, expected in (("ETHUSD,M1 - 新訂單", "ETHUSD"), ("BTCUSD: Bitcoin", "BTCUSD"),
                                ("XAUUSD,H1", ""), ("", "")):
            with self.subTest(title=title), patch.object(
                    gui, "_bound_broker_main", return_value=SimpleNamespace(title=title)):
                self.assertEqual(gui.TradingHelperApp._test_profile_symbol(app), expected)
        self.assertEqual(gui.TEST_PROFILE_NAME, "測試")
        # 「測試1」 etc. follow the same test rules; other names never do.
        for name, expected in (("測試", True), ("測試1", True), (" 測試12 ", True),
                               ("測試a", False), ("真測試", False), ("", False)):
            self.assertEqual(gui.is_test_profile(name), expected, name)


class LivePublishTests(unittest.TestCase):
    def test_moving_pnl_never_changes_the_command_revision(self):
        import time
        from trading_helper.remote_control import MobileServer
        sent = []
        fake = SimpleNamespace(
            LIVE_KEYS=MobileServer.LIVE_KEYS, _last_encoded=None, lease_until=0.0,
            revision=0, lease="", state=None, sockets={"sock": "phone"},
            store=SimpleNamespace(authorized=lambda _d: True, latest=lambda _d: None),
            send=lambda _sock, data: sent.append(data))
        MobileServer.publish(fake, {"phase": "就緒", "live_pnl": {"x": 0.1}})
        revision, lease = fake.revision, fake.lease
        self.assertEqual(sent[-1]["type"], "state")
        fake.lease_until = time.monotonic() + 30
        MobileServer.publish(fake, {"phase": "就緒", "live_pnl": {"x": 0.2}})
        self.assertEqual((fake.revision, fake.lease), (revision, lease))
        self.assertEqual(sent[-1]["live_pnl"], {"x": 0.2})
        self.assertEqual(sent[-1]["type"], "live")
        self.assertEqual(fake.state["live_pnl"], {"x": 0.2})



class SingleSideViewTests(unittest.TestCase):
    def _state(self, role):
        from trading_helper.live_pnl import SideTargets, model
        return model(mt5_role=role, mt5_pnl=10.0, mt5=SideTargets(tp=100.0, sl=-50.0),
                     other=SideTargets(tp=300.0, sl=-150.0), price=4101.0,
                     mt5_sl_price=4095.0, mt5_tp_price=4110.0, entry_price=4100.0)

    def test_only_external_hides_the_second_row(self):
        from trading_helper.live_pnl import single_view
        view = single_view(self._state("external"), "external")
        self.assertIsNone(view["internal"])
        self.assertEqual(view["top_role"], "external")

    def test_only_internal_moves_it_to_the_top_row(self):
        from trading_helper.live_pnl import single_view
        from trading_helper.live_pnl_view import side_label
        base = self._state("internal")
        view = single_view(base, "internal")
        self.assertIsNone(view["internal"])
        self.assertEqual(view["external"], base["internal"])          # 場內 numbers on top
        self.assertEqual((view["sl_price"], view["tp_price"]), (4095.0, 4110.0))  # its own SL left
        self.assertAlmostEqual(view["x"], 1 - base["x"])
        self.assertEqual(side_label(view, "external"), "場內｜多")

    def test_bar_paints_one_side_without_the_second_row(self):
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl import single_view
        from trading_helper.live_pnl_view import LivePnlBar
        QApplication.instance() or QApplication([])
        bar = LivePnlBar()
        bar.resize(332, 150)
        bar.set_state(single_view(self._state("internal"), "internal"))
        bar.grab()                                                   # paints without error

    def test_entry_label_stays_put_while_price_ticks_near_it(self):
        """Price ticking right next to entry used to push 進場 back and forth
        (the side panel looked like it was shaking). 進場 must stay still;
        only 現價 steps aside, and the two never overlap."""
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl_view import LivePnlBar
        QApplication.instance() or QApplication([])
        bar = LivePnlBar(compact=True)
        bar.resize(336, LivePnlBar.BASE_HEIGHT)
        sl, tp, entry = 3620.00, 3735.00, 3668.35   # 進場 at 42 %
        drawn = []
        original = LivePnlBar._pieces

        def record(self, p, x, y, h, pieces, *, right=False):
            if pieces[0][0] in ("進場 ", "現價 "):
                drawn.append((pieces[0][0], x, self._pieces_width(pieces)))
            return original(self, p, x, y, h, pieces, right=right)

        entry_xs = set()
        with patch.object(LivePnlBar, "_pieces", record):
            # above entry with 進場 left of 45 %: 進場 itself does not slide
            for price in (3668.35, 3668.9, 3669.6, 3670.7, 3671.3):
                drawn.clear()
                bar.set_state(dict(external=dict(pnl=1.0, sl=-400.0, tp=60.0), internal=None,
                                   zero=(entry - sl) / (tp - sl), x=(price - sl) / (tp - sl),
                                   sl_price=sl, tp_price=tp, entry_price=entry, price=price,
                                   top_role="external"))
                bar.grab()
                labels = dict((name, (x, w)) for name, x, w in drawn)
                entry_xs.add(round(labels["進場 "][0], 3))
                (ex, ew), (nx, nw) = labels["進場 "], labels["現價 "]
                self.assertTrue(nx >= ex + ew or nx + nw <= ex, price)   # no overlap
        self.assertEqual(len(entry_xs), 1)

class CompactTextSizeTests(unittest.TestCase):
    def _sizes(self, compact):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl_view import LivePnlBar
        QApplication.instance() or QApplication([])
        bar = LivePnlBar(compact=compact)
        bar.resize(336, LivePnlBar.BASE_HEIGHT)
        bar.set_state(dict(external=dict(pnl=-26.25, sl=-423.99, tp=63.84),
                           internal=dict(pnl=132.4, sl=-382.4, tp=2405.2), zero=0.87, x=0.82,
                           sl_price=3607.78, tp_price=3677.47, entry_price=3668.35, price=3664.6,
                           estimated="internal", top_role="external"))
        seen = {}
        original = LivePnlBar._pieces

        def record(self, p, x, y, h, pieces, *, right=False):
            for text, _color, font in pieces:
                seen.setdefault(text, font.pointSize())
            return original(self, p, x, y, h, pieces, right=right)

        with patch.object(LivePnlBar, "_pieces", record):
            bar.grab()
        return seen

    def test_side_panel_and_pip_use_one_size_smaller_under_the_prices(self):
        big, small = self._sizes(False), self._sizes(True)
        for text in ("SL ", "-$423.99", "離 SL ", "估 ", "+$132.40"):
            self.assertEqual(small[text], big[text] - 1, text)
        self.assertEqual(small["場內｜空"], big["場內｜空"])           # the 場內 tag keeps its size
        self.assertEqual(small["進場 "], big["進場 "])                 # prices row unchanged


class BarPositionTests(unittest.TestCase):
    """Near TP / far SL: 進場 starts at most at 75 %, sliding with the price."""

    def test_normal_lines_stay_by_price(self):
        from trading_helper.live_pnl_view import bar_positions
        for zero, x in ((0.3, 0.95), (0.45, 0.7), (0.6, 0.2), (0.5, 0.1), (0.5, 0.5)):
            for got, want in zip(bar_positions(zero, x), (zero, x)):
                self.assertAlmostEqual(got, want)

    def test_entry_right_of_middle_starts_true_and_still_reaches_middle_at_tp(self):
        from trading_helper.live_pnl_view import bar_positions
        self.assertAlmostEqual(bar_positions(0.7, 0.7)[0], 0.7)        # starts at its true spot
        self.assertAlmostEqual(bar_positions(0.8, 0.8)[0], 0.75)       # ...but no further right than 75 %
        self.assertAlmostEqual(bar_positions(0.7, 1.0), (0.45, 1.0))    # TP: 45 %
        self.assertAlmostEqual(bar_positions(0.7, 0.35), (0.7, 0.35))   # SL side: true spot

    def test_entry_starts_at_three_quarters_and_slides_left_toward_tp(self):
        from trading_helper.live_pnl_view import ENTRY_RIGHT as ENTRY_CAP, bar_positions
        zero = 0.907
        self.assertAlmostEqual(bar_positions(zero, zero)[0], ENTRY_CAP)
        entries = [bar_positions(zero, zero + (1 - zero) * f)[0] for f in (0, .25, .5, .75, 1)]
        self.assertEqual(entries, sorted(entries, reverse=True))      # moves left smoothly
        self.assertAlmostEqual(bar_positions(zero, 1.0), (0.45, 1.0))  # TP: entry at 45 %

    def test_entry_slides_right_toward_its_true_spot_near_sl(self):
        from trading_helper.live_pnl_view import ENTRY_RIGHT as ENTRY_CAP, bar_positions
        zero = 0.907
        entries = [bar_positions(zero, zero * f)[0] for f in (1, .75, .5, .25, 0)]
        self.assertEqual(entries, sorted(entries))
        self.assertAlmostEqual(entries[0], ENTRY_CAP)
        self.assertAlmostEqual(bar_positions(zero, 0.0), (zero, 0.0))  # SL end stays at 0

    def test_price_and_entry_keep_their_order(self):
        from trading_helper.live_pnl_view import bar_positions
        for zero in (0.0, 0.05, 0.2, 0.48, 0.86, 0.95, 1.0):
            for i in range(21):
                x = i / 20
                c, now = bar_positions(zero, x)
                self.assertTrue(0 <= now <= 1 and 0 <= c <= 1)
                self.assertEqual(now >= c, x >= zero)

    def test_mirror_near_sl_starts_at_a_quarter_and_slides_to_middle_at_sl(self):
        from trading_helper.live_pnl_view import bar_positions
        zero = 0.1                                                    # SL near, TP far
        self.assertAlmostEqual(bar_positions(zero, zero)[0], 0.25)      # starts at 25 %
        self.assertAlmostEqual(bar_positions(zero, 0.0), (0.5, 0.0))    # SL: 50 %
        for got, want in zip(bar_positions(zero, 1.0), (zero, 1.0)):    # TP: its true spot
            self.assertAlmostEqual(got, want)
        entries = [bar_positions(zero, zero * f)[0] for f in (1, .75, .5, .25, 0)]
        self.assertEqual(entries, sorted(entries))                    # moves right toward SL
        self.assertAlmostEqual(bar_positions(0.3, 0.0)[0], 0.5)        # 30 %: starts true, 50 % at SL

    def test_phone_page_uses_the_same_positions(self):
        from PySide6.QtQml import QJSEngine
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl_view import bar_positions
        from trading_helper.remote_mobile import ASSETS
        QApplication.instance() or QApplication([])
        script = ASSETS["/app.js"][1]
        source = script[script.index("function lpBar("):script.index("function lpPaint(")]
        engine = QJSEngine()
        self.assertFalse(engine.evaluate(source).isError())
        for zero, x in ((0.5, 0.3), (0.1, 0.05), (0.1, 0.6), (0.48, 0.2), (0.48, 0.9), (0.7, 0.9), (0.7, 0.2), (0.907, 0.95), (0.907, 0.4), (0.95, 1.0), (1.0, 0.99)):
            got = engine.evaluate(f"lpBar({zero},{x})").toVariant()
            for a, b in zip(got, bar_positions(zero, x)):
                self.assertAlmostEqual(a, b)


if __name__ == "__main__":
    unittest.main()


class ClosedDetectionTests(unittest.TestCase):
    """Only a real close (same account + MT5 exit deal) may start the
    after-close update; another 方案's empty account must not."""

    def setUp(self):
        from trading_helper.live_pnl import LivePnlMonitor
        NS = SimpleNamespace
        self.closed = []
        self.mon = LivePnlMonitor(lambda: None, lambda _v: None, closed=self.closed.append)
        self.deals = []
        self.mt = NS(positions=[NS(ticket=7)], account=NS(login=1, server="S"),
                     history_deals_get=lambda position: self.deals)
        self.mt.account_info = lambda: self.mt.account
        self.mt.positions_get = lambda: self.mt.positions
        self.mt.initialize = lambda **_k: True
        self.entry = {"profile": "測試", "terminal": "T1", "mt5_role": "external",
                      "account": NS(account_id="1", server="S")}
        self.mon._read_account(self.mt, self.entry)   # ticket 7 seen open
        self.mt.positions = []

    def test_exit_deal_on_the_same_account_is_a_close(self):
        self.deals = [SimpleNamespace(entry=0), SimpleNamespace(entry=1)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed, [{"ticket": 7, "profile": "測試", "still_open": [], "outcome": None}])

    def test_tp_or_sl_close_says_which_external_side_hit(self):
        # MT5 is 場外 here: its own TP close (reason 5) is 場外止盈.
        self.deals = [SimpleNamespace(entry=1, reason=5)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed[-1]["outcome"], "tp")
        from trading_helper.live_pnl import LivePnlMonitor
        # MT5 is 場內: its SL (reason 4) means 場外 hit TP; manual close = none.
        self.deals = [SimpleNamespace(entry=1, reason=4)]
        self.assertEqual(LivePnlMonitor._close_outcome(self.mt, 7, "internal"), "tp")
        self.deals = [SimpleNamespace(entry=1, reason=0)]
        self.assertIsNone(LivePnlMonitor._close_outcome(self.mt, 7, "external"))

    def test_other_account_without_positions_is_not_a_close(self):
        self.deals = [SimpleNamespace(entry=1)]
        self.mt.account = SimpleNamespace(login=2, server="S")
        other = dict(self.entry, profile="別的", terminal="T2",
                     account=SimpleNamespace(account_id="2", server="S"))
        self.mon._read_account(self.mt, other)
        self.assertEqual(self.closed, [])
        self.assertTrue(self.mon._has_position["測試"])   # still open in its own account

    def test_no_exit_deal_is_not_a_close(self):
        self.deals = [SimpleNamespace(entry=0)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed, [])

    def test_confirmed_internal_mt5_exit_carries_internal_confirmation_time(self):
        self.entry['mt5_role'] = 'internal'
        self.deals = [SimpleNamespace(entry=1, reason=4)]
        self.mon._read_account(self.mt, self.entry)
        self.assertGreater(self.closed[-1]['internal_closed_confirmed_at'], 0)
        self.assertEqual(self.closed[-1]['outcome'], 'tp')  # existing external outcome mapping

    def test_shared_account_does_not_change_the_saved_positions_side(self):
        self.entry['mt5_role'] = 'internal'
        self.mon._targets[7] = {'profile': '測試', 'mt5_role': 'external'}
        self.deals = [SimpleNamespace(entry=1, reason=4)]
        self.mon._read_account(self.mt, self.entry)
        self.assertNotIn('internal_closed_confirmed_at', self.closed[-1])


class MultiProfileTests(unittest.TestCase):
    """目前持倉 shows the active 方案, or another one that holds a position;
    each position's amounts are remembered from opening until closing."""

    def make(self, tmp):
        from trading_helper.live_pnl import LivePnlMonitor
        NS = SimpleNamespace
        mon = LivePnlMonitor(lambda: None, lambda _v: None, store_path=tmp + "/t.json")
        accounts = {"T1": NS(login=1, server="S", positions=[]),
                    "T2": NS(login=2, server="S", positions=[
                        NS(ticket=9, time_msc=1, symbol="XAUUSD", type=0, volume=0.2, price_open=4000.0,
                           sl=0.0, tp=0.0, profit=10.0, price_current=4005.0)])}
        mt = NS(current="T1", history_deals_get=lambda position: [])
        def initialize(path, timeout):
            mt.current = path
            return True
        mt.initialize = initialize
        mt.account_info = lambda: accounts[mt.current]
        mt.positions_get = lambda: accounts[mt.current].positions
        mt.symbol_info = lambda _s: NS(trade_contract_size=100)
        entries = [{"profile": "A", "terminal": "T1", "mt5_role": "external",
                    "account": NS(account_id="1", server="S"), "instruction": None},
                   {"profile": "B", "terminal": "T2", "mt5_role": "external",
                    "account": NS(account_id="2", server="S"), "instruction": None}]
        return mon, mt, entries

    def test_shows_the_other_profile_with_a_position(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            mon, mt, entries = self.make(tmp)
            mon._targets[9] = {"profile": "B", "mt5_role": "external",
                               "mine": [117.0, -450.0], "other": [875.0, -576.0]}
            out = mon._tick(mt, {"active": "A", "profiles": entries}, 100.0)
            self.assertEqual((out["profile"], out["choices"]), ("B", ["B"]))
            self.assertIsNotNone(out["state"])

    def test_amounts_are_saved_until_the_position_closes(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            mon, mt, entries = self.make(tmp)
            side = SimpleNamespace(sl_points=10, tp_points=5, lot=0.2)
            entries[1]["instruction"] = SimpleNamespace(external=side, internal=side)
            mon._tick(mt, {"active": "B", "profiles": entries}, 100.0)
            saved = json.load(open(tmp + "/t.json", encoding="utf-8"))
            self.assertIn("9", saved)
            mt.current = "T2"
            mt.account_info().positions = []
            mon._tick(mt, {"active": "B", "profiles": entries}, 200.0)
            self.assertEqual(json.load(open(tmp + "/t.json", encoding="utf-8")), {})


    def test_shared_account_new_position_belongs_to_the_open_profile(self):
        # 測試 and 真金 use the same account; 測試 is open. Even when only
        # 真金's read sees the new position (測試's read failed), it is 測試's.
        import tempfile
        NS = SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            mon, mt, entries = self.make(tmp)
            shared = NS(account_id="2", server="S")
            test = {"profile": "測試", "terminal": "T2", "mt5_role": "external",
                    "account": shared, "instruction": None}
            real = {"profile": "真金", "terminal": "T2", "mt5_role": "external",
                    "account": shared, "instruction": None}
            ctx = {"active": "測試", "profiles": [test, real]}
            mon._tick(mt, {"active": "測試", "profiles": []}, 0.0)   # nothing yet
            mon._active_name, mon._active_account = "測試", ("2", "s")
            mon._read_account(mt, real)            # 真金 happens to read first
            self.assertEqual(mon._ticket_profile[9], "測試")
            out = mon._tick(mt, ctx, 100.0)
            self.assertEqual(out["choices"], ["測試"])


class StaleTargetTests(unittest.TestCase):
    def test_positions_closed_while_not_running_are_forgotten(self):
        import tempfile
        from trading_helper.live_pnl import LivePnlMonitor
        NS = SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            mon = LivePnlMonitor(lambda: None, lambda _v: None, store_path=tmp + "/t.json")
            mon._targets = {5: {"profile": "A", "mine": [1, -1], "other": [1, -1]},
                            6: {"profile": "B", "mine": [1, -1], "other": [1, -1]}}
            closed = []
            mon.closed = closed.append
            mt = NS(account=NS(login=1, server="S"), history_deals_get=lambda position: [NS(entry=1)])
            mt.account_info = lambda: mt.account
            mt.positions_get = lambda: []
            mt.initialize = lambda **_k: True
            mon._read_account(mt, {"profile": "A", "terminal": "T", "account": NS(account_id="1", server="S")})
            self.assertEqual(list(mon._targets), [6])   # A's old ticket dropped, B untouched
            self.assertEqual(closed, [])                # no after-close update for it


class MainScreenLiveProfileTests(unittest.TestCase):
    """Main screen shows the same 方案 as the side panel / phone."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        import sys
        sys.path.insert(0, "tests")
        import test_compact_followup_controls as fx
        fx.CompactFollowUpControlsTests.setUp(self)
        self._fx = fx

    def tearDown(self):
        self._fx.CompactFollowUpControlsTests.tearDown(self)

    def test_main_follows_the_shared_choice(self):
        w = self.w
        state = {"x": 0.5, "zero": 0.5}
        w._show_live_pnl({"profile": "lark", "choices": ["測試", "lark"], "state": state})
        self.assertEqual(w.live_pnl_bar.state, state)          # shown even if not active
        self.assertEqual(w.live_pnl_profile.currentText(), "lark")
        self.assertFalse(w.live_pnl_profile.locked)
        w.set_live_preference("測試")
        self.assertEqual(w._live_prefer, "測試")
