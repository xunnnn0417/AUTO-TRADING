"""cTrader is brought to the front BEFORE the slow reads when it showed the
bound account moments ago; every action still re-checks the account fresh.
Offline only: fakes, no platform window is touched."""
import time
import unittest
from types import SimpleNamespace as NS

from trading_helper import demo_broker_port as port_mod
from trading_helper.windows import AutomationError


class RecentStoreTests(unittest.TestCase):
    def setUp(self):
        port_mod._RECENT_CTRADER.clear()
        self.addCleanup(port_mod._RECENT_CTRADER.clear)

    def test_recent_values_expire(self):
        port_mod.remember_ctrader(11, account="123456", positions=1)
        self.assertEqual(port_mod.recent_ctrader(11, "account"), "123456")
        self.assertTrue(port_mod.recent_ctrader_has_position(11, "123456"))
        self.assertFalse(port_mod.recent_ctrader_has_position(11, "999999"))   # other account
        value, at = port_mod._RECENT_CTRADER[11]["account"]
        port_mod._RECENT_CTRADER[11]["account"] = (value, at - port_mod.RECENT_SECONDS - 1)
        self.assertIsNone(port_mod.recent_ctrader(11, "account"))
        self.assertFalse(port_mod.recent_ctrader_has_position(11, "123456"))

    def test_no_position_or_unknown_handle(self):
        port_mod.remember_ctrader(12, account="123456", positions=0)
        self.assertFalse(port_mod.recent_ctrader_has_position(12, "123456"))
        self.assertFalse(port_mod.recent_ctrader_has_position(None, "123456"))
        port_mod.remember_ctrader("fake", account="1")          # ignored, no error
        self.assertNotIn("fake", port_mod._RECENT_CTRADER)

    def test_prefer_recent_skips_the_slow_read_only_when_asked(self):
        port_mod.remember_ctrader(21, account="555555")
        port = port_mod.DemoUiBrokerPort.__new__(port_mod.DemoUiBrokerPort)
        port._expected_accounts, port._account_binding = {}, {}
        window = NS(handle=21, title="測試 - cTrader")
        port.prefer_recent_account = True
        account = port.inspect_account("cTrader", "internal", _window=window)
        self.assertEqual(account.account_id, "555555")
        port.prefer_recent_account = False
        with self.assertRaises(AutomationError):   # a real read now (no number shown)
            port.inspect_account("cTrader", "internal", _window=window, _controls=())

    def test_prefer_recent_also_takes_the_account_the_close_list_saw(self):
        from trading_helper import windows as win_mod
        win_mod._DISPLAY_ACCOUNT_CACHE.clear()
        self.addCleanup(win_mod._DISPLAY_ACCOUNT_CACHE.clear)
        win_mod._DISPLAY_ACCOUNT_CACHE[22] = (time.monotonic(), "777777")
        port = port_mod.DemoUiBrokerPort.__new__(port_mod.DemoUiBrokerPort)
        port._expected_accounts, port._account_binding = {}, {}
        port.prefer_recent_account = True
        window = NS(handle=22, title="測試 - cTrader")
        self.assertEqual(port.inspect_account("cTrader", "internal", _window=window).account_id,
                         "777777")
        win_mod._DISPLAY_ACCOUNT_CACHE[22] = (time.monotonic() - 61, "777777")   # too old
        with self.assertRaises(AutomationError):
            port.inspect_account("cTrader", "internal", _window=window, _controls=())

    def test_only_the_fill_first_check_with_an_account_point_uses_seen_accounts(self):
        from trading_helper.windows import WindowController
        calls = []
        windows = WindowController.__new__(WindowController)
        windows.find_calibrated_main = lambda *a, **k: calls.append(k) or NS(handle=5)
        config = {"platforms": {"cTrader": {
            "window_title": {"internal": "cTrader"},
            "account_number": {"internal": "123456"},
            "points": {"lot_input": {}, "account_number": {"x": 1}}}}}
        port = port_mod.DemoUiBrokerPort.__new__(port_mod.DemoUiBrokerPort)
        port.automation = NS(config=config, windows=windows)
        port.prefer_recent_account = True
        port._bound("cTrader", "internal")
        port.prefer_recent_account = False
        port._bound("cTrader", "internal")
        port.prefer_recent_account = True
        del config["platforms"]["cTrader"]["points"]["account_number"]
        port._bound("cTrader", "internal")
        self.assertIs(calls[0]["known_account"], port_mod.recent_account)
        self.assertNotIn("known_account", calls[1])     # every other step reads fresh
        self.assertNotIn("known_account", calls[2])     # no fresh check in front later


class FillFrontFirstTests(unittest.TestCase):
    def setUp(self):
        from trading_helper import windows as win_mod
        for seen in (port_mod._RECENT_CTRADER, win_mod._DISPLAY_ACCOUNT_CACHE):
            seen.clear()
            self.addCleanup(seen.clear)
        from trading_helper.automation import PlatformAutomation
        self.calls = []
        auto = PlatformAutomation.__new__(PlatformAutomation)
        auto.windows = NS(focus=lambda w: self.calls.append(("focus", w.handle)) or w)
        auto.emergency = NS(guard=lambda: None)
        auto.log = lambda _t: None
        self.auto = auto
        self.profile = {"account_number": {"internal": "123456"}}
        self.window = NS(handle=31)

    def test_bound_account_seen_lately_goes_to_front_first(self):
        port_mod.remember_ctrader(31, account="123456")
        self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)
        self.assertEqual(self.calls, [("focus", 31)])

    def test_wrong_account_seen_lately_stops_without_touching_the_window(self):
        port_mod.remember_ctrader(31, account="999999")
        with self.assertRaises(AutomationError):
            self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)
        self.assertEqual(self.calls, [])

    def test_nothing_known_keeps_the_old_order(self):
        self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)
        self.assertEqual(self.calls, [])

    def seen_by_the_close_list(self, account, ago=0.0):
        """The entry's first check took this and read nothing itself."""
        from trading_helper import windows as win_mod
        win_mod._DISPLAY_ACCOUNT_CACHE[31] = (time.monotonic() - ago, account)

    def test_the_account_the_close_list_saw_counts_too(self):
        for ago in (5, 300):
            self.calls.clear()
            self.seen_by_the_close_list("123456", ago)
            self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)
            self.assertEqual(self.calls, [("focus", 31)], ago)

    def test_another_or_old_account_on_the_close_list_keeps_the_old_order(self):
        # No refusal from it either: the fresh check right after decides.
        for account, ago in (("999999", 5), ("123456", 700)):
            self.seen_by_the_close_list(account, ago)
            same = self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window)
            self.assertIs(same, self.window)
        self.assertEqual(self.calls, [])

    def test_focus_failure_falls_back(self):
        port_mod.remember_ctrader(31, account="123456")
        def fail(_w):
            raise AutomationError("前景鎖")
        self.auto.windows = NS(focus=fail)
        self.assertIs(self.auto._ctrader_to_front_first("cTrader", self.profile, "internal", self.window),
                      self.window)


class SingleEntryFrontFirstTests(unittest.TestCase):
    """One-side entry: the bound cTrader is in front BEFORE its checks."""

    def setUp(self):
        from trading_helper import windows as win_mod
        self.seen = win_mod._DISPLAY_ACCOUNT_CACHE
        self.seen.clear()
        self.addCleanup(self.seen.clear)
        self.calls = []
        windows = win_mod.WindowController.__new__(win_mod.WindowController)
        windows.find_calibrated_main = (
            lambda *a, **k: self.calls.append(("find", k)) or NS(handle=51))
        windows.focus = lambda w: self.calls.append(("focus", w.handle)) or w
        self.windows = windows
        self.config = {"platforms": {
            "cTrader": {"window_title": {"internal": "cTrader"},
                        "account_number": {"internal": "123456"},
                        "points": {"lot_input": {"x": 1}, "account_number": {"x": 1}}},
            "MT5": {"window_title": {"external": "777"}, "points": {}}}}
        port = port_mod.DemoUiBrokerPort.__new__(port_mod.DemoUiBrokerPort)
        port.automation = NS(config=self.config, windows=windows)
        port.log = lambda _t: None
        self.port = port

    def names(self):
        return [name for name, _ in self.calls]

    def test_the_window_seen_with_the_bound_account_goes_to_front(self):
        now = time.monotonic()
        self.seen[51], self.seen[52] = (now - 300, "123456"), (now - 300, "999999")
        self.port.ctrader_to_front("cTrader", "internal")
        self.assertEqual(self.names(), ["find", "focus"])
        find = self.calls[0][1]
        self.assertEqual(find["expected_account"], "123456")
        self.assertEqual(find["known_account"](52), "999999")

    def test_a_window_seen_with_another_account_is_not_touched(self):
        self.seen[51] = (time.monotonic(), "999999")
        self.port.ctrader_to_front("cTrader", "internal")
        self.assertEqual(self.names(), ["find"])

    def test_mt5_and_an_uncalibrated_account_keep_the_old_order(self):
        self.port.ctrader_to_front("MT5", "external")
        del self.config["platforms"]["cTrader"]["points"]["account_number"]
        self.port.ctrader_to_front("cTrader", "internal")
        self.assertEqual(self.calls, [])

    def test_a_refused_switch_goes_on_but_a_stop_stops(self):
        from trading_helper.windows import EmergencyStopped

        def refuse(_w):
            raise AutomationError("前景鎖")

        def stopped(_w):
            raise EmergencyStopped("停止")

        self.windows.focus = refuse
        self.port.ctrader_to_front("cTrader", "internal")     # no error
        self.windows.focus = stopped
        with self.assertRaises(EmergencyStopped):
            self.port.ctrader_to_front("cTrader", "internal")

    def test_single_entry_puts_it_in_front_before_any_read(self):
        import tempfile
        from pathlib import Path
        from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow
        from test_auto_entry_state_machine import FakeBrokerPort, instruction
        order = []
        broker = FakeBrokerPort()
        broker.ctrader_to_front = lambda *a: order.append(("front",) + a)
        for name in ("inspect_account", "snapshot_positions"):
            real = getattr(broker, name)
            setattr(broker, name, lambda *a, _n=name, _r=real, **k: order.append((_n,)) or _r(*a, **k))
        with tempfile.TemporaryDirectory() as folder:
            flow = AutoEntryWorkflow(broker, AutoEntryJournal(Path(folder) / "j.json"),
                                     lambda: None, lambda _m: None)
            flow.prepare_single(instruction(), "internal", "cTrader", "P", "S")
        self.assertEqual([entry[0] for entry in order],
                         ["front", "inspect_account", "snapshot_positions"])
        self.assertFalse([e for e in broker.events if e[0] == "submit"])


class PairSendFrontFirstTests(unittest.TestCase):
    """Two-sided entry: cTrader is in front again before the position read
    right before sending; the checks and the clicks stay as they were."""

    def run_pair(self, swapped=False, to_front=None, positions=()):
        import tempfile
        from pathlib import Path
        from trading_helper.auto_entry import AutoEntryJournal, AutoEntryWorkflow
        from test_auto_entry_state_machine import FakeBrokerPort, instruction
        broker = FakeBrokerPort(mt5_internal=swapped)
        broker.open_positions["internal"] = positions
        if to_front is not False:
            broker.ctrader_to_front = to_front or (
                lambda platform, role: broker.events.append(("front", platform, role)))
        platforms = ("MT5", "cTrader") if swapped else ("cTrader", "MT5")
        error = None
        with tempfile.TemporaryDirectory() as folder:
            flow = AutoEntryWorkflow(broker, AutoEntryJournal(Path(folder) / "j.json"),
                                     lambda: None, lambda _m: None)
            try:
                flow.run(instruction(), *platforms, "P", "S", sync_sl_tp=False,
                         draw_tv=False, fast_pair=True)
            except Exception as exc:
                error = exc
        return broker.events, error

    def test_each_platform_is_shown_right_before_its_position_read(self):
        for swapped in (False, True):
            events, error = self.run_pair(swapped)
            self.assertIsNone(error)
            inner, outer = ("MT5", "cTrader") if swapped else ("cTrader", "MT5")
            start = events.index(("front", outer, "external"))
            self.assertEqual(events[start:start + 4], [
                ("front", outer, "external"), ("baseline", "external"),
                ("front", inner, "internal"), ("baseline", "internal")])

    def test_nothing_else_changes(self):
        shown, error = self.run_pair()
        plain, plain_error = self.run_pair(to_front=False)
        self.assertIsNone(error)
        self.assertIsNone(plain_error)
        self.assertEqual([e for e in shown if e[0] != "front"], plain)
        self.assertEqual([e[1] for e in shown if e[0] == "submit"], ["internal", "external"])

    def test_a_stop_or_a_wrong_window_there_sends_nothing(self):
        from trading_helper.windows import EmergencyStopped
        for kind in (EmergencyStopped, AutomationError):
            def refuse(_platform, _role, kind=kind):
                raise kind("停止")
            events, error = self.run_pair(to_front=refuse)
            self.assertIsInstance(error, kind)
            self.assertFalse([e for e in events if e[0] in ("submit", "preflight")])

    def test_an_open_position_still_stops_it(self):
        events, error = self.run_pair(positions=(object(),))
        self.assertIsInstance(error, AutomationError)
        self.assertFalse([e for e in events if e[0] == "submit"])


class CloseFrontFirstTests(unittest.TestCase):
    def run_close(self, focus_first):
        from trading_helper import close_both
        order = []
        main = NS(handle=41)
        controller = NS(focus=lambda w: order.append("focus") or w)
        abort = NS(guard=lambda: None)
        states = iter([((0, 0, 10, 10), "Close 1")] * 5)
        original = close_both.ctrader_close_all_state
        close_both.ctrader_close_all_state = lambda _w: (order.append("read") or next(states))
        self.addCleanup(setattr, close_both, "ctrader_close_all_state", original)
        original_find = close_both.find_ctrader_confirmation
        close_both.find_ctrader_confirmation = lambda *_a: None
        self.addCleanup(setattr, close_both, "find_ctrader_confirmation", original_find)
        with self.assertRaises(close_both.AutomationError):    # no question came, still 「Close 1」
            close_both.close_ctrader(controller, main, {}, lambda: [], lambda _w: 1, abort,
                                     lambda *_xy: order.append("click"),
                                     verify_account=lambda _w: order.append("verify"),
                                     focus_first=focus_first)
        return order

    def test_old_order_without_recent_position(self):
        order = self.run_close(False)
        self.assertEqual(order[:4], ["verify", "read", "focus", "read"])

    def test_front_first_still_verifies_before_clicking(self):
        order = self.run_close(True)
        self.assertEqual(order[:3], ["focus", "verify", "read"])
        self.assertLess(order.index("verify"), order.index("click"))


if __name__ == "__main__":
    unittest.main()
