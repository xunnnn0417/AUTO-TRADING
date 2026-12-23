"""目前持倉 for a one-side cTrader position priced from MT5 (offline, fakes only)."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper.single_live import (
    SingleLive, hit, make_target, sheet_extras, target_state,
)


def target(direction="BUY", role="internal"):
    long_ = direction == "BUY"
    return make_target(profile="考試", role=role, platform="cTrader", ticket="T1",
                       direction=direction, entry=4100.0,
                       sl_price=4090.0 if long_ else 4110.0, tp_price=4130.0 if long_ else 4070.0,
                       lot=D("0.10"), contract=100, sl_points=D("-10"), tp_points=D("30"),
                       extras=(0.3, 0.3))


def quote(bid, ask=None):
    return {"t": 0, "bid": bid, "ask": bid + 0.2 if ask is None else ask}


class SheetExtrasTests(unittest.TestCase):
    def test_extras_come_from_the_sheet_values(self):
        item = SimpleNamespace(internal=SimpleNamespace(sl_points=D("-12.19"), tp_points=D("81.16")),
                               external=SimpleNamespace(sl_points=D("-81.46"), tp_points=D("11.89")))
        self.assertEqual(sheet_extras(item), (0.3, 0.3))


class TargetTests(unittest.TestCase):
    def test_lines_are_pushed_away_from_the_entry(self):
        long_ = target("BUY")
        self.assertAlmostEqual(long_["tp_line"], 4130.3)
        self.assertAlmostEqual(long_["sl_line"], 4089.7)
        short = target("SELL")
        self.assertAlmostEqual(short["tp_line"], 4069.7)
        self.assertAlmostEqual(short["sl_line"], 4110.3)

    def test_state_is_one_row_on_top(self):
        state = target_state(target(), quote(4110.0))
        self.assertIsNone(state["internal"])
        self.assertEqual(state["top_role"], "internal")
        self.assertAlmostEqual(state["external"]["pnl"], 100.0)      # (4110-4100)*0.1*100
        self.assertEqual((state["sl_price"], state["tp_price"]), (4089.7, 4130.3))
        self.assertTrue(0 < state["zero"] < state["x"] < 1)

    def test_no_mt5_quote(self):
        self.assertEqual(target_state(target(), None), {"no_quote": True, "top_role": "internal"})

    def test_hit_once_until_the_price_is_back_half_way(self):
        t = target()                                    # BUY 4100, TP line 4130.3, SL line 4089.7
        self.assertIsNone(hit(t, quote(4130.1)))        # cTrader TP, not yet the pushed line
        self.assertEqual(hit(t, quote(4130.4)), "tp")
        self.assertIsNone(hit(t, quote(4130.5)))        # told once
        for price in (4129.0, 4130.4, 4128.0, 4131.0, 4120.0, 4130.4):
            self.assertIsNone(hit(t, quote(price)))     # bouncing on the line: still once
        self.assertIsNone(hit(t, quote(4110.0)))        # back half way to the entry: armed again
        self.assertEqual(hit(t, quote(4130.4)), "tp")
        self.assertEqual(hit(t, quote(4089.6)), "sl")   # the other line always tells
        short = target("SELL")
        self.assertEqual(hit(short, quote(4069.4, 4069.6)), "tp")   # short closes at Ask


class SingleLiveStoreTests(unittest.TestCase):
    def test_quote_needs_a_running_stream(self):
        class Sampler:
            def __init__(self, *_a, **_k):
                import time
                self.rows = [{"t": time.time(), "bid": 1.0, "ask": 1.2}]
                self._process = SimpleNamespace(poll=lambda: None)

            def stop(self):
                pass
        live = SingleLive(None, sampler_factory=Sampler)
        self.assertIsNone(live.quote())                 # nothing to show: no stream
        live.add(target(), "GOLD")
        self.assertIsNone(live.quote())                 # first call starts the stream
        self.assertEqual(live.quote()["bid"], 1.0)
        live.rename("考試", "考試二")
        self.assertIn("考試二", live.targets)
        live.remove("考試二")
        self.assertEqual(live.targets, {})


class OwnMt5Tests(unittest.TestCase):
    def test_the_stream_reads_the_mt5_saved_with_the_target(self):
        made = []

        class Sampler:
            def __init__(self, symbol, **k):
                import time
                made.append((symbol, k.get("terminal")))
                self.rows = [{"t": time.time(), "bid": 1.0, "ask": 1.2}]
                self._process = SimpleNamespace(poll=lambda: None)

            def stop(self):
                pass
        live = SingleLive(None, sampler_factory=Sampler)
        live.add(target(), "GOLD")                       # old target: any MT5
        live.quote()
        live.add(dict(target(), profile="測試", mt5_terminal="C:/IC/terminal64.exe"), "GOLD")
        live.quote()
        live.quote()                                     # same MT5: no new link
        self.assertEqual(made, [("GOLD", ""), ("GOLD", "C:/IC/terminal64.exe")])
        with tempfile.TemporaryDirectory() as folder:   # kept across a restart
            path = Path(folder) / "single-live.json"
            saved = SingleLive(path, sampler_factory=Sampler)
            saved.add(dict(target(), mt5_terminal="C:/Bybit/terminal64.exe"), "GOLD")
            self.assertEqual(SingleLive(path)._terminal, "C:/Bybit/terminal64.exe")


class ReconnectTests(unittest.TestCase):
    def test_a_silent_stream_is_restarted_quickly(self):
        import time
        from trading_helper import single_live
        made = []

        class Sampler:
            def __init__(self, *_a, **_k):
                self.rows = [{"t": time.time() - 60, "bid": 1.0, "ask": 1.2}]   # MT5 closed: old
                self._process = SimpleNamespace(poll=lambda: None)
                made.append(self)

            def stop(self):
                pass
        live = SingleLive(None, sampler_factory=Sampler)
        live.add(target(), "GOLD")
        live.quote()                                  # starts the first stream
        self.assertIsNone(live.quote())
        live._started -= single_live.RETRY_SECONDS + single_live.QUOTE_FRESH_SECONDS + 0.1
        live.quote()
        self.assertEqual(len(made), 2)                # a fresh link, not waiting forever


class GuiSingleLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_compact_followup_controls as fixtures
        fixtures.CompactFollowUpControlsTests.setUpClass.__func__(cls)

    def setUp(self):
        import test_compact_followup_controls as fixtures
        fixtures.CompactFollowUpControlsTests.setUp(self)
        self.w.single_live = SingleLive(None)
        self.w._single_pending = {}
        self.t = dict(target(), profile=self.w.profiles.active_name)
        self.w.single_live.add(self.t, "GOLD")

    def tearDown(self):
        import test_compact_followup_controls as fixtures
        fixtures.CompactFollowUpControlsTests.tearDown(self)

    def test_two_side_entry_ticket_is_never_taken_as_one_side(self):
        # 真金 (one side) and 測試 (two sides) share a cTrader account: the
        # 測試 entry's cTrader ticket must not become 真金's 單邊 position.
        self.w.single_live = SingleLive(None)
        pos = SimpleNamespace(ticket="b20e5c", symbol="ETHUSD")
        with patch.object(self.w, "_hedge_tickets", return_value={"b20e5c"}):
            self.w._single_live_checked({"profile": "真金", "discover": True, "positions": [pos],
                                         "role": "internal", "platform": "cTrader"})
        self.assertNotIn("真金", self.w.single_live.targets)

    def test_two_side_ticket_remembered_before_is_dropped(self):
        name = self.w.profiles.active_name
        with patch.object(self.w, "_hedge_tickets", return_value={str(self.t["ticket"])}):
            self.w._single_live_check()
        self.assertNotIn(name, self.w.single_live.targets)

    def test_payload_shows_the_one_side_position(self):
        with patch.object(self.w.single_live, "quote", return_value=quote(4110.0)):
            self.w._on_live_raw(None)
        payload = self.w.live_pnl_payload
        self.assertEqual(payload["profile"], self.w.profiles.active_name)
        self.assertIn(self.w.profiles.active_name, payload["choices"])
        self.assertAlmostEqual(payload["state"]["external"]["pnl"], 100.0)

    def test_closed_after_a_hit_makes_the_card_and_removes_the_position(self):
        name = self.w.profiles.active_name
        with patch.object(self.w, "_push_trade_message"), \
             patch.object(self.w, "_single_notice_box"), \
             patch.object(self.w, "_single_live_check"):
            self.w._single_live_hit(name, "tp")
        with patch.object(self.w, "_live_pnl_closed") as closed:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "positions": []})
        info = closed.call_args.args[0]
        self.assertEqual((info["outcome"], info["side"]), ("tp", "internal"))
        self.assertNotIn(name, self.w.single_live.targets)

    def test_still_open_asks_with_the_live_bar(self):
        name = self.w.profiles.active_name
        self.w._single_pending[name] = "tp"
        position = SimpleNamespace(ticket="T1", sl=D("4092"), tp=D("4135"))
        with patch.object(self.w, "_push_trade_message"), \
             patch.object(self.w, "_single_notice_box") as box:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "positions": [position]})
        self.assertTrue(box.call_args.kwargs["live"])
        self.assertEqual([b[0] for b in box.call_args.kwargs["buttons"]], ["平掉場內", "先不要"])
        self.assertAlmostEqual(self.w.single_live.targets[name]["tp_line"], 4135.3)   # moved TP followed
        self.assertIn(name, self.w.single_live.targets)

    def test_moved_sl_tp_on_the_platform_moves_the_amounts_too(self):
        # BUY 0.10 lot at 4100 (size 10): sheet SL 4090 / TP 4130 = -$100 / +$300.
        name = self.w.profiles.active_name
        self.assertAlmostEqual(self.w.single_live.targets[name]["tp_money"], 300.0)
        position = SimpleNamespace(ticket="T1", sl=D("4105"), tp=D("4150"))   # SL past the entry
        self.w._single_live_checked({"profile": name, "ticket": "T1", "positions": [position]})
        t = self.w.single_live.targets[name]
        self.assertAlmostEqual(t["tp_money"], 500.0)
        self.assertAlmostEqual(t["sl_money"], 50.0)                  # a locked-in gain
        self.assertAlmostEqual(t["tp_line"], 4150.3)
        with patch.object(self.w.single_live, "quote", return_value=quote(4110.0)):
            self.w._on_live_raw(None)
        shown = self.w.live_pnl_payload["state"]["external"]
        self.assertEqual((shown["tp"], shown["sl"]), (500.0, 50.0))

    def test_unchanged_sl_tp_keep_the_sheet_amounts(self):
        name = self.w.profiles.active_name
        position = SimpleNamespace(ticket="T1", sl=D("4090"), tp=D("4130"))
        self.w._single_live_checked({"profile": name, "ticket": "T1", "positions": [position]})
        t = self.w.single_live.targets[name]
        self.assertAlmostEqual(t["tp_money"], 300.0)
        self.assertAlmostEqual(t["sl_money"], -100.0)

    def test_closed_without_a_quote_hit_uses_neutral_close_result(self):
        name = self.w.profiles.active_name
        with patch.object(self.w, "_live_pnl_closed") as closed:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "positions": []})
        self.assertEqual(closed.call_args.args[0]["outcome"], "closed")
        self.assertNotIn(name, self.w.single_live.targets)

    def test_unreadable_platform_asks_the_user_to_look(self):
        name = self.w.profiles.active_name
        self.w._single_pending[name] = "sl"
        with patch.object(self.w, "_single_notice_box") as box:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "error": "分頁沒開"})
        self.assertIn("讀不到", box.call_args.args[2])
        self.assertIn(name, self.w.single_live.targets)
        buttons = box.call_args.kwargs["buttons"]
        self.assertEqual([b[0] for b in buttons], ["已平倉，更新餘額", "還沒平倉"])
        self.w.single_live.targets[name]["awaiting"] = "sl"
        buttons[1][1]()                             # 還沒平倉: keep following it, may tell again
        self.assertIn(name, self.w.single_live.targets)
        self.assertNotIn("awaiting", self.w.single_live.targets[name])

    def test_price_bouncing_on_the_sl_line_alerts_the_phone_once(self):
        # 真金 one side closed by SL on cTrader; MT5's price keeps crossing
        # the SL line and cTrader's Positions list cannot be read.
        name = self.w.profiles.active_name
        pushes, boxes = [], []
        prices = [4089.6, 4089.9, 4089.5, 4089.8, 4089.4] * 4

        def checked(profile=None, **_):
            if profile is not None:                  # the hit's own read: unreadable
                self.w._single_live_checked({"profile": name, "ticket": "T1", "error": "縮小中"})
        with patch.object(self.w, "_push_trade_message", side_effect=lambda *a: pushes.append(a)), \
             patch.object(self.w, "_single_notice_box",
                          side_effect=lambda p, title, body, **k: boxes.append((title, k))), \
             patch.object(self.w, "_single_live_check", side_effect=checked):
            for price in prices:
                with patch.object(self.w.single_live, "quote", return_value=quote(price)):
                    self.w._single_live_tick()
        self.assertEqual(len(pushes), 1)                              # one phone alert
        self.assertEqual([t for t, _ in boxes], ["場內好像已經止損了", "場內止損：請確認有沒有平倉"])
        self.assertEqual([b[0] for b in boxes[-1][1]["buttons"]], ["已平倉，更新餘額", "還沒平倉"])
        self.assertEqual(self.w.single_live.targets[name]["awaiting"], "sl")

    def test_told_before_a_restart_asks_again_without_a_phone_alert(self):
        from trading_helper.single_live import awaiting_outcomes
        name = self.w.profiles.active_name
        self.w.single_live.targets[name]["awaiting"] = "sl"
        pending = awaiting_outcomes(self.w.single_live.targets)
        self.assertEqual(pending, {name: "sl"})       # what start-up restores
        self.w._single_pending = pending
        with patch.object(self.w, "_push_trade_message") as push, \
             patch.object(self.w, "_single_notice_box") as box:
            with patch.object(self.w.single_live, "quote", return_value=quote(4089.0)):
                self.w._single_live_tick()
            self.w._single_live_checked({"profile": name, "ticket": "T1", "error": "縮小中"})
        push.assert_not_called()
        self.assertEqual(box.call_args.args[1], "場內止損：請確認有沒有平倉")

    def test_user_says_closed_runs_the_close_lifecycle(self):
        name = self.w.profiles.active_name
        self.w._single_pending[name] = "sl"
        with patch.object(self.w, "_single_notice_box") as box:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "error": "縮小中"})
        closed_action = box.call_args.kwargs["buttons"][0][1]
        with patch.object(self.w, "_live_pnl_closed") as closed:
            closed_action()
        info = closed.call_args.args[0]
        self.assertEqual((info["outcome"], info["side"], info["ticket"]), ("sl", "internal", "T1"))
        self.assertNotIn(name, self.w.single_live.targets)

    def test_user_answer_for_an_old_ticket_changes_nothing(self):
        name = self.w.profiles.active_name
        with patch.object(self.w, "_live_pnl_closed") as closed:
            self.w._single_user_closed(name, "OLD-TICKET", "sl")
        closed.assert_not_called()
        self.assertIn(name, self.w.single_live.targets)

    def test_close_flow_reading_no_position_ends_the_one_side_position(self):
        name = self.w.profiles.active_name
        sent = []
        self.w.signals.single_live_check.connect(sent.append)
        try:
            with patch.object(self.w, "_live_pnl_closed") as closed:   # the app's own handler runs too
                self.w._emit_single_platform_empty("場內", "internal", self.t["platform"])
                self.w._emit_single_platform_empty("場內", "external", self.t["platform"])   # other side: nothing
        finally:
            self.w.signals.single_live_check.disconnect(sent.append)
        self.assertEqual(len(sent), 1)
        self.assertEqual(closed.call_count, 1)
        self.assertEqual(closed.call_args.args[0]["outcome"], "closed")
        self.assertNotIn(name, self.w.single_live.targets)


class DiscoverTests(GuiSingleLiveTests):
    def test_an_already_open_position_is_picked_up(self):
        name = self.w.profiles.active_name
        self.w.single_live.remove(name)
        position = SimpleNamespace(ticket="OLD1", direction="SELL", volume=D("0.30"),
                                   entry_price=D("3640.00"), sl=D("3650.00"), tp=D("3600.00"),
                                   symbol="GOLD")
        self.w._single_live_checked({"profile": name, "discover": True, "role": "internal",
                                     "platform": "cTrader", "ticket": None, "positions": [position]})
        t = self.w.single_live.targets[name]
        self.assertFalse(t["long"])
        self.assertAlmostEqual(t["tp_money"], 1200.0)                 # 40 x 0.3 x 100
        self.assertGreater(t["sl_line"], 3650.0)                      # pushed out, short side

    def test_only_one_real_non_mt5_side_is_looked_for(self):
        w = self.w
        w.internal_platform.setCurrentText("cTrader")
        w.external_platform.setCurrentText("無")
        rows = [r[:3] for r in w._single_side_profiles() if r[0] == w.profiles.active_name]
        self.assertEqual(rows, [(w.profiles.active_name, "internal", "cTrader")])
        w.external_platform.setCurrentText("MT5")
        self.assertFalse([r for r in w._single_side_profiles() if r[0] == w.profiles.active_name])


class NextOneSideEntryTests(GuiSingleLiveTests):
    """真金 one side (cTrader, nothing on MT5 - its read loop sends nothing):
    closed by SL, then the next entry on the same 方案 shows at once."""

    def setUp(self):
        super().setUp()
        self.w._live_raw_mt5 = None
        self.w._live_prev_choices = []            # MT5 read loop: no position

    def close_by_sl(self, name):
        from trading_helper import gui
        with patch.object(self.w, "_after_close_update"), \
             patch.object(self.w, "_after_close_background"), \
             patch.object(gui.QTimer, "singleShot"):
            self.w._single_live_closed(name, "sl")

    def enter_again(self, name, ticket="T2"):
        new = dict(target("SELL"), profile=name, ticket=ticket)
        with patch.object(self.w, "_show_single_entry_done_notice"), \
             patch.object(self.w, "_record_trade_entry"):
            self.w._show_single_entry_done({"role": "internal", "platform": "cTrader",
                                            "single_target": new, "symbol": "GOLD"})

    def test_next_entry_replaces_the_closed_card_at_once(self):
        name = self.w.profiles.active_name
        with patch.object(self.w.single_live, "quote", return_value=quote(4110.0)):
            self.w._on_live_raw(None)                       # first entry shown
            self.close_by_sl(name)
            self.assertIsNotNone(self.w.shown_after_close_card())
            self.assertNotIn(name, self.w._live_prev_choices)
            self.enter_again(name)
        self.assertNotIn(name, self.w._after_close_cards())  # not waiting for a countdown
        payload = self.w.live_pnl_payload
        self.assertEqual(payload["profile"], name)
        self.assertIsNotNone(payload["state"])
        self.assertAlmostEqual(payload["state"]["entry_price"], 4100.0)

    def test_closed_position_is_not_shown_again_after_the_card(self):
        name = self.w.profiles.active_name
        with patch.object(self.w.single_live, "quote", return_value=quote(4110.0)):
            self.w._on_live_raw(None)
            self.close_by_sl(name)
            self.w._expire_after_close_card(self.w._after_close_cards()[name])
        payload = self.w.live_pnl_payload
        self.assertIsNone(payload["state"])                  # no frozen old position
        self.assertNotIn(name, payload["choices"])


class ViewOnlyGridTests(unittest.TestCase):
    def test_background_check_never_clicks_the_positions_tab(self):
        from trading_helper.demo_broker_port import DemoUiBrokerPort
        from trading_helper.windows import AutomationError
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.view_only = True
        window = SimpleNamespace(handle=1)
        root = SimpleNamespace(descendants=lambda **k: [])
        with patch.object(DemoUiBrokerPort, "_bound", return_value=({}, window)), \
             patch("pywinauto.Desktop", return_value=SimpleNamespace(window=lambda handle: root)), \
             patch.object(DemoUiBrokerPort, "refresh_ctrader_positions_tab") as tab:
            with self.assertRaises(AutomationError):
                port._ctrader_grid("cTrader", "internal")
        tab.assert_not_called()

    def test_background_check_never_restores_or_maximizes_ctrader(self):
        from trading_helper.demo_broker_port import DemoUiBrokerPort
        from trading_helper.windows import AutomationError, WindowController
        windows = WindowController.__new__(WindowController)
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.automation = SimpleNamespace(windows=windows, config={"platforms": {"cTrader": {
            "window_title": {"internal": "cTrader"}, "account_number": {"internal": "123"},
            "points": {"lot_input": {"window_width": 800, "window_height": 600}}}}})
        port.view_only = True
        main = SimpleNamespace(handle=7)
        with patch.object(WindowController, "find_broker_main_for_display", return_value=main) as find, \
             patch.object(WindowController, "find_calibrated_main") as calibrated, \
             patch.object(WindowController, "is_minimized", return_value=True):
            with self.assertRaises(AutomationError):
                port._bound("cTrader", "internal")
        calibrated.assert_not_called()          # that one restores + maximizes
        find.assert_called_once_with("cTrader", platform="cTrader", expected_account="123")
        with patch.object(WindowController, "find_broker_main_for_display", return_value=main), \
             patch.object(WindowController, "find_calibrated_main") as calibrated, \
             patch.object(WindowController, "is_minimized", return_value=False):
            self.assertIs(port._bound("cTrader", "internal")[1], main)
        calibrated.assert_not_called()

    def test_required_check_opens_minimized_ctrader_without_focus_then_minimizes_it(self):
        from trading_helper.demo_broker_port import DemoUiBrokerPort
        from trading_helper.windows import WindowController
        windows = WindowController.__new__(WindowController)
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.automation = SimpleNamespace(windows=windows, config={"platforms": {"cTrader": {
            "window_title": {"internal": "cTrader"}, "account_number": {"internal": "123"}}}})
        port.view_only = True
        port.restore_minimized = True
        main, shown = SimpleNamespace(handle=7), SimpleNamespace(handle=7, title="cTrader")
        with patch.object(WindowController, "find_broker_main_for_display", return_value=main), \
             patch.object(WindowController, "find_calibrated_main") as calibrated, \
             patch.object(WindowController, "focus") as focus, \
             patch.object(WindowController, "is_minimized", return_value=True), \
             patch.object(WindowController, "show_for_reading", return_value=shown) as show, \
             patch.object(WindowController, "minimize_quietly") as minimize:
            self.assertIs(port._bound("cTrader", "internal")[1], shown)
            minimize.assert_not_called()
            port.put_back_minimized()
        show.assert_called_once_with(main)
        minimize.assert_called_once_with(7)
        calibrated.assert_not_called()
        focus.assert_not_called()

    def no_list_port(self, caption, rect=(1285, 531, 1426, 555), view_only=True):
        from trading_helper.demo_broker_port import DemoUiBrokerPort
        from trading_helper.windows import AutomationError
        port = DemoUiBrokerPort.__new__(DemoUiBrokerPort)
        port.view_only = view_only
        window = SimpleNamespace(handle=19269914)
        patches = [
            patch.object(DemoUiBrokerPort, "_bound", return_value=({}, window)),
            patch.object(DemoUiBrokerPort, "_ctrader_grid",
                         side_effect=AutomationError("cTrader 持倉分頁未確認（0 個可見清單）")),
            patch("trading_helper.bulk_close_calibration.ctrader_close_all_state",
                  return_value=(rect, caption)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return port

    def test_empty_account_without_a_list_reads_nothing_to_close(self):
        # 真金 one side closed, no position left: cTrader shows no Positions
        # list, only 'Nothing to close' - the closed position must still end.
        from trading_helper.windows import AutomationError
        account = SimpleNamespace(account_id="5000001")
        port = self.no_list_port("Nothing to close")
        self.assertEqual(port._ctrader_positions("cTrader", "internal", account), ())
        port = self.no_list_port("Close   1")                       # a position is there
        with self.assertRaises(AutomationError):
            port._ctrader_positions("cTrader", "internal", account)
        port = self.no_list_port("Nothing to close", rect=None)      # button not shown
        with self.assertRaises(AutomationError):
            port._ctrader_positions("cTrader", "internal", account)
        port = self.no_list_port("Nothing to close", view_only=False)  # entry checks: as before
        with self.assertRaises(AutomationError):
            port._ctrader_positions("cTrader", "internal", account)


class MustReadAfterHitTests(GuiSingleLiveTests):
    """Price reached SL while cTrader is minimized: the confirmation read
    opens it without focus (like the close confirmation), never skips it."""

    def run_check(self, profile=None, *, unreadable=False):
        from trading_helper import gui
        ports, results = [], []

        class Port:
            def __init__(self, proxy, log):
                self.restore_minimized = False
                self.put_back = 0
                ports.append(self)

            def snapshot_positions(self, platform, role):
                if not self.restore_minimized or unreadable:
                    raise gui.AutomationError("cTrader 縮小中，略過這次讀取。")
                return []

            def put_back_minimized(self):
                self.put_back += 1

        class Thread:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()
        self.w.signals.single_live_check.connect(results.append)
        try:
            with patch.object(gui, "DemoUiBrokerPort", Port), \
                 patch.object(gui.threading, "Thread", Thread), \
                 patch.object(self.w, "_hedge_tickets", return_value=set()):
                self.w._single_live_check(profile)
        finally:
            self.w.signals.single_live_check.disconnect(results.append)
        return ports, results

    def test_ordinary_check_skips_a_minimized_ctrader(self):
        ports, results = self.run_check()
        name = self.w.profiles.active_name
        mine = [r for r in results if r["profile"] == name and not r["discover"]]
        self.assertTrue(mine and "error" in mine[0] and mine[0]["must"] is False)
        self.assertFalse(any(p.restore_minimized for p in ports))
        self.assertTrue(all(p.put_back == 1 for p in ports))

    def test_after_a_hit_the_read_opens_it_and_ends_the_closed_position(self):
        name = self.w.profiles.active_name
        self.w._single_pending[name] = "sl"
        with patch.object(self.w, "_live_pnl_closed") as closed:
            ports, results = self.run_check(name)
        self.assertTrue(ports[0].restore_minimized)
        self.assertEqual(ports[0].put_back, 1)                       # minimized again
        self.assertEqual(results[0]["positions"], [])
        self.assertEqual(closed.call_args.args[0]["outcome"], "sl")  # ends + balance update
        self.assertNotIn(name, self.w.single_live.targets)

    def test_a_position_closed_by_hand_while_minimized_is_found_within_two_minutes(self):
        # 2026-12-08: closed by hand on a minimized 真金 cTrader, it stayed on
        # 目前持倉 for over an hour (ordinary reads skip a minimized window).
        from trading_helper import gui
        name = self.w.profiles.active_name
        ports, _results = self.run_check()
        self.assertFalse(any(p.restore_minimized for p in ports))    # not yet
        self.w._single_seen_at[name] -= gui.SINGLE_STALE_SECONDS
        with patch.object(self.w, "_live_pnl_closed") as closed:
            ports, _results = self.run_check()
        self.assertTrue(any(p.restore_minimized for p in ports))     # read like a confirmation
        self.assertTrue(all(p.put_back == 1 for p in ports))          # minimized again
        self.assertEqual(closed.call_args.args[0]["outcome"], "closed")
        self.assertNotIn(name, self.w.single_live.targets)

    def test_the_forced_read_is_not_repeated_more_often_than_every_two_minutes(self):
        from trading_helper import gui
        name = self.w.profiles.active_name
        self.run_check()
        self.w._single_seen_at[name] -= gui.SINGLE_STALE_SECONDS
        ports, _results = self.run_check(unreadable=True)            # e.g. not on Positions
        self.assertTrue(any(p.restore_minimized for p in ports))
        ports, _results = self.run_check(unreadable=True)
        self.assertFalse(any(p.restore_minimized for p in ports))    # waits 2 minutes again
        self.assertIn(name, self.w.single_live.targets)              # nothing assumed

    def test_an_ordinary_skipped_read_does_not_ask_before_the_must_read(self):
        name = self.w.profiles.active_name
        self.w._single_pending[name] = "sl"
        with patch.object(self.w, "_single_notice_box") as box:
            self.w._single_live_checked({"profile": name, "ticket": "T1", "must": False,
                                         "error": "cTrader 縮小中，略過這次讀取。"})
        box.assert_not_called()
        self.assertEqual(self.w._single_pending[name], "sl")

    def test_a_check_asked_while_another_runs_waits_instead_of_being_dropped(self):
        from trading_helper import gui
        name = self.w.profiles.active_name
        self.w._single_checking = True
        with patch.object(gui.QTimer, "singleShot") as later:
            self.w._single_live_check(name)
        self.assertEqual(later.call_args.args[0], 2000)
        self.w._single_checking = False


if __name__ == "__main__":
    unittest.main()


class OneWindowAccountCheckTests(unittest.TestCase):
    def test_single_ctrader_window_of_another_account_is_not_read(self):
        # Only 測試's cTrader (10000003) is open; 真金 is bound to 5000001.
        from trading_helper.windows import AutomationError, WindowController, WindowInfo
        controller = WindowController.__new__(WindowController)
        controller.emergency = SimpleNamespace(guard=lambda: None)
        win = WindowInfo(handle=5, title="測試 - cTrader 5.10.22", left=0, top=0, right=800, bottom=600)
        with patch.object(WindowController, "find_all", return_value=[win]), \
             patch.object(WindowController, "_broker_main_title", return_value=".*cTrader"), \
             patch("trading_helper.windows._display_ctrader_account", return_value="10000003"):
            with self.assertRaises(AutomationError):
                controller.find_broker_main_for_display("cTrader", platform="cTrader",
                                                        expected_account="5000001")
