"""隨機 TP/SL 點數: one draw per trade, 場外 keeps the sheet's gap. Offline."""
from dataclasses import replace
from decimal import Decimal
import random
import unittest

from trading_helper import random_targets as rt
from trading_helper.models import SideValues, TradeInstruction


def item(tp="65.00", sl="80.00", ext_tp="79.70", ext_sl="65.30"):
    return TradeInstruction(
        source_row=2, status="", symbol="GOLD", sheet_direction="BUY",
        internal=SideValues(Decimal("0.46"), Decimal(sl), Decimal(tp)),
        external=SideValues(Decimal("0.46"), Decimal(ext_sl), Decimal(ext_tp)),
        estimated_price=None, point_size=Decimal("0.01"), price_digits=2)


RANGE = {"tp_up": Decimal(10), "tp_down": Decimal(10), "sl_down": Decimal(3)}


class RandomTargetsTests(unittest.TestCase):
    def test_draws_stay_in_range_and_sl_only_shrinks(self):
        rng = random.Random(7)
        for _ in range(300):
            factors = rt.draw_factors(RANGE, rng)
            self.assertTrue(Decimal("0.9") <= Decimal(factors["tp"]) <= Decimal("1.1"))
            self.assertTrue(Decimal("0.97") <= Decimal(factors["sl"]) <= Decimal("1"))

    def test_outside_keeps_the_sheet_gap(self):
        base = item()
        out = rt.apply(base, {"tp": "1.037", "sl": "0.98"})
        self.assertEqual(out.internal.tp_points, Decimal("67.41"))      # 65 × 1.037
        self.assertEqual(out.internal.sl_points, Decimal("78.40"))      # 80 × 0.98
        self.assertEqual(out.external.sl_points - out.internal.tp_points, Decimal("0.30"))
        self.assertEqual(out.internal.sl_points - out.external.tp_points, Decimal("0.30"))
        self.assertEqual(out.internal.lot, base.internal.lot)
        self.assertEqual(out.symbol, base.symbol)

    def test_negative_sheet_sl_keeps_its_sign(self):
        out = rt.apply(item(sl="-80.00", ext_sl="-65.30"), {"tp": "1", "sl": "0.97"})
        self.assertEqual(out.internal.sl_points, Decimal("-77.60"))
        self.assertEqual(out.external.sl_points, Decimal("-65.30"))
        self.assertEqual(out.external.tp_points, Decimal("77.30"))

    def test_one_draw_until_close_points_change(self):
        base = item()
        draw = rt.new_draw(base, RANGE, random.Random(1), now=100.0)
        self.assertFalse(rt.needs_new_draw(draw, base, None))
        self.assertFalse(rt.needs_new_draw(draw, base, 90.0))          # close before the draw
        self.assertTrue(rt.needs_new_draw(draw, base, 150.0))          # a close after it
        self.assertTrue(rt.needs_new_draw(draw, item(sl="78.50"), None))   # 自動調 SL / hand edit
        self.assertTrue(rt.needs_new_draw(None, base, None))

    def test_unconfirmed_or_wrong_range_is_not_used(self):
        self.assertIsNone(rt.ranges({"tp_up": "10", "tp_down": "10", "sl_down": "3"}))
        self.assertIsNone(rt.ranges({"confirmed": True, "tp_up": "10", "tp_down": "abc", "sl_down": "3"}))
        self.assertIsNone(rt.ranges({"confirmed": True, "tp_up": "60", "tp_down": "10", "sl_down": "3"}))
        self.assertEqual(rt.ranges({"confirmed": True, "tp_up": "10", "tp_down": "10", "sl_down": "3"}), RANGE)

    def test_a_draw_never_keeps_the_sheet_value(self):
        base = item()
        for seed in range(200):
            used = rt.apply(base, rt.new_draw(base, RANGE, random.Random(seed), now=1.0))
            self.assertNotEqual(used.internal.tp_points, base.internal.tp_points)
            self.assertNotEqual(used.internal.sl_points, base.internal.sl_points)
        # 止損 0%: nothing else to draw, it stays the sheet's.
        zero = dict(RANGE, sl_down=Decimal(0))
        used = rt.apply(base, rt.new_draw(base, zero, random.Random(3), now=1.0))
        self.assertEqual(used.internal.sl_points, base.internal.sl_points)
        self.assertNotEqual(used.internal.tp_points, base.internal.tp_points)

    def test_last_trade_side_at_the_line_keeps_the_sheet_value(self):
        # 50,000; 0.46 手: 止損 80 = $3,680, 止盈 65 = $2,990.
        base = replace(item(), internal_balance=Decimal("50000"))
        self.assertEqual(rt.limit_sides(base, Decimal("46320"), Decimal("56000")), {"sl"})
        self.assertEqual(rt.limit_sides(base, Decimal("46320.40"), None), {"sl"})    # sheet rounding
        self.assertEqual(rt.limit_sides(base, Decimal("46000"), Decimal("52990")), {"tp"})
        self.assertEqual(rt.limit_sides(base, Decimal("46000"), Decimal("52500")), {"tp"})  # passes the goal
        self.assertEqual(rt.limit_sides(base, Decimal("46319"), Decimal("53500")), set())  # $1 left above
        self.assertEqual(rt.limit_sides(item(), Decimal("46320"), Decimal("52990")), set())  # no balance
        draw = {"tp": "1.037", "sl": "0.98"}
        out = rt.apply(base, draw, frozenset({"sl"}))
        self.assertEqual(out.internal.sl_points, base.internal.sl_points)
        self.assertEqual(out.external.tp_points, base.external.tp_points)
        self.assertEqual(out.internal.tp_points, Decimal("67.41"))                  # still drawn
        self.assertEqual(out.external.sl_points - out.internal.tp_points, Decimal("0.30"))
        out = rt.apply(base, draw, frozenset({"tp"}))
        self.assertEqual((out.internal.tp_points, out.external.sl_points),
                         (base.internal.tp_points, base.external.sl_points))
        self.assertEqual(out.internal.sl_points, Decimal("78.40"))
        self.assertEqual(rt.apply(base, draw, frozenset({"tp", "sl"})), base)

    def test_limit_lines_from_the_ruler_cells(self):
        self.assertEqual(rt.limit_lines({"運算區": {"F7": "46,320.00", "B9": "56000"}}),
                         (Decimal("46320.00"), Decimal("56000")))
        self.assertEqual(rt.limit_lines({"運算區": {"F7": "", "B9": "#REF!"}}), (None, None))
        self.assertEqual(rt.limit_lines(None), (None, None))

    def test_money_for_gold_only(self):
        self.assertEqual(rt.money(Decimal("65"), Decimal("0.46"), "GOLD"), "$2,990")
        self.assertEqual(rt.money(Decimal("65"), Decimal("0.46"), "XAUUSD"), "$2,990")
        self.assertEqual(rt.money(Decimal("65"), Decimal("0.46"), "BTCUSD"), "")


if __name__ == "__main__":
    unittest.main()
