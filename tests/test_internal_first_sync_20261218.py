"""同步 SL/TP：進場後改過程式數值（例如每日獲利／虧損）才先改場內、再改場外；
其他情況照舊只改場外（使用者 2026-12-18）。全部離線，不碰任何平台。"""
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from test_fill_workflow_guards import sample
from trading_helper.automation import PlatformAutomation, internal_targets_changed
from trading_helper.models import SideValues
from trading_helper.windows import AutomationError

ENTERED = {"sl": "-6", "tp": "10", "entry": "4100.00"}   # sample(): 場內 SL -6 / TP 10


def changed(item, sl="-7", tp="10"):
    return replace(item, internal=SideValues(item.internal.lot, D(sl), D(tp)))


class ChangedTests(unittest.TestCase):
    def test_only_a_changed_program_value_counts(self):
        item = sample()
        self.assertFalse(internal_targets_changed(item, ENTERED, D("4100")))
        self.assertTrue(internal_targets_changed(changed(item), ENTERED, D("4100")))
        self.assertTrue(internal_targets_changed(changed(item, "-6", "12"), ENTERED, D("4100.0")))

    def test_another_position_or_no_record_never_touches_internal(self):
        item = changed(sample())
        self.assertFalse(internal_targets_changed(item, ENTERED, D("4101")))   # another fill
        self.assertFalse(internal_targets_changed(item, {}, D("4100")))
        self.assertFalse(internal_targets_changed(item, dict(ENTERED, entry=""), D("4100")))


class FakePort:
    def __init__(self, positions, calls):
        self.positions, self.calls = positions, calls

    def __call__(self, automation, log):
        return self

    def snapshot_positions(self, platform, role):
        self.calls.append(("snapshot", platform, role))
        return self.positions

    def remember_verified_position_role(self, platform, role, position):
        self.calls.append(("remember", role))

    def set_position_sl_tp(self, position, sl, tp):
        self.calls.append(("set", sl, tp))

    def verify_position_sl_tp(self, position, sl, tp):
        self.calls.append(("verify", sl, tp))


def position(direction="BUY", volume="0.4", sl="4094", tp="4110"):
    return NS(ticket="1", account_id="A", platform="cTrader", symbol="XAUUSD",
              direction=direction, volume=D(volume), entry_price=D("4100"),
              sl=D(sl), tp=D(tp))


class UpdateInternalTests(unittest.TestCase):
    def run_update(self, positions, item=None):
        calls = []
        bot = object.__new__(PlatformAutomation)
        bot.log = lambda _text: None
        with patch("trading_helper.demo_broker_port.DemoUiBrokerPort", FakePort(positions, calls)):
            bot._update_internal_sl_tp(item or changed(sample()), "cTrader", D("4100"))
        return calls

    def test_sets_the_new_values_then_reads_them_back(self):
        calls = self.run_update((position(),))
        self.assertEqual([c[0] for c in calls], ["snapshot", "remember", "set", "verify"])
        self.assertEqual(calls[2], ("set", D("4093"), D("4110")))   # BUY: 4100 − 7 / 4100 + 10
        self.assertEqual(calls[3], ("verify", D("4093"), D("4110")))

    def test_already_there_is_left_alone(self):
        calls = self.run_update((position(sl="4093", tp="4110"),))
        self.assertEqual([c[0] for c in calls], ["snapshot"])

    def test_stops_unless_exactly_the_one_entered_position(self):
        for positions in ((), (position(), position()), (position(direction="SELL"),),
                          (position(volume="0.5"),)):
            with self.assertRaises(AutomationError) as raised:
                self.run_update(positions)
            self.assertIn("場內和場外都沒有改", str(raised.exception))


class OrderTests(unittest.TestCase):
    """場內 is changed before anything on 場外 (the 場外 part needs a real
    platform: here it stops on the missing calibration right after)."""

    def run_sync(self, item, entered):
        done = []
        bot = object.__new__(PlatformAutomation)
        bot.log = lambda _text: None
        bot.emergency = NS(guard=lambda: None)
        bot.config = {"platforms": {"MT5": {"points": {}}}}
        bot._read_internal_entry_price = lambda *_a: D("4100")
        bot._update_internal_sl_tp = lambda *a: done.append("場內")
        with self.assertRaises(AutomationError) as raised:
            bot.sync_external_sl_tp(item, internal_platform="cTrader", external_platform="MT5",
                                    entered_internal=entered)
        self.assertIn("missing calibration points", str(raised.exception))   # the 場外 part
        return done

    def test_changed_values_do_internal_first(self):
        self.assertEqual(self.run_sync(changed(sample()), ENTERED), ["場內"])

    def test_unchanged_or_no_record_is_external_only_as_before(self):
        self.assertEqual(self.run_sync(sample(), ENTERED), [])
        self.assertEqual(self.run_sync(changed(sample()), None), [])


class AppWiringTests(unittest.TestCase):
    def setUp(self):
        from trading_helper.gui import TradingHelperApp
        self.App = TradingHelperApp
        saved = []
        self.store = NS(data={"ui": {}}, save=lambda: saved.append(True))
        self.saved = saved
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        from trading_helper.close_history import CloseHistory
        self.app = NS(store=self.store, close_history=CloseHistory(Path(folder.name) / "h.json"),
                      log=lambda _text: None, profiles=NS(active_name="A"))

    def test_entry_remembers_internal_values_per_profile(self):
        self.App._record_trade_entry(self.app, dict(
            profile="A", internal_dir="BUY", external_dir="SELL", balance_before="1", spread="0.1",
            internal_targets=ENTERED))
        self.assertEqual(self.store.data["ui"]["entered_internal_targets"]["A"], ENTERED)
        self.assertTrue(self.saved)
        self.assertEqual(self.App._entered_internal_targets(self.app), ENTERED)
        self.app.profiles.active_name = "B"
        self.assertEqual(self.App._entered_internal_targets(self.app), {})

    def test_sync_button_hands_the_record_to_the_sync(self):
        started, ran = [], []
        app = NS(**vars(self.app))
        self.store.data["ui"]["entered_internal_targets"] = {"A": dict(ENTERED)}
        app.internal_platform = NS(currentText=lambda: "cTrader")
        app.external_platform = NS(currentText=lambda: "MT5")
        app.manual_entry_price = None
        app._entered_internal_targets = lambda: self.App._entered_internal_targets(app)
        app._require_instruction = sample
        app._execute_manual_external_sl_tp = lambda *a, **k: ran.append(k)
        app._start = lambda name, task, **_k: started.append(task)
        self.App.sync_external_sl_tp(app)
        started[0]()
        self.assertEqual(ran, [{"entered_internal": ENTERED}])

    def test_receipt_records_the_values_the_entry_used(self):
        import inspect
        source = inspect.getsource(self.App)
        self.assertIn("internal_targets=dict(\n                        sl=str(item.internal.sl_points), "
                      "tp=str(item.internal.tp_points),", source)


if __name__ == "__main__":
    unittest.main()
