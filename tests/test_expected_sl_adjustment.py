from decimal import Decimal
import unittest

from trading_helper.expected_sl_adjustment import (
    choose_repeat_adjustment, choose_widened_sl, random_repeat_adjustment_range, rule_numbers,
    widened_sl_range,
)


class WidenedSlSuggestionTests(unittest.TestCase):
    def test_range_is_original_to_two_and_a_half_points_farther(self):
        self.assertEqual(widened_sl_range(Decimal("-6.70")), (Decimal("-9.20"), Decimal("-6.70")))
        self.assertIsNone(widened_sl_range(Decimal("1.2")))   # would cross zero
        self.assertIsNone(widened_sl_range(None))

    def test_choice_is_two_decimals_inside_the_range(self):
        class Last:
            def randrange(self, n):
                return n - 1
        self.assertEqual(choose_widened_sl(Decimal("-6.70"), rng=Last()), Decimal("-6.70"))
        for _ in range(50):
            value = choose_widened_sl(Decimal("-6.70"))
            self.assertTrue(Decimal("-9.20") <= value <= Decimal("-6.70"))
            self.assertEqual(value, value.quantize(Decimal("0.01")))


class ExpectedSlAdjustmentTests(unittest.TestCase):
    def test_subtracts_one_from_previous_negative_stop(self):
        bounds = random_repeat_adjustment_range(
            Decimal("-8.35"), Decimal("-8.59")
        )
        self.assertEqual(bounds, (Decimal("-9.59"), Decimal("-8.35")))

    def test_subtracts_one_from_previous_positive_stop(self):
        bounds = random_repeat_adjustment_range(
            Decimal("8.35"), Decimal("8.59")
        )
        self.assertEqual(bounds, (Decimal("7.59"), Decimal("8.35")))

    def test_rejects_missing_or_opposite_sign_inputs(self):
        self.assertIsNone(random_repeat_adjustment_range(None, Decimal("-8.59")))
        self.assertIsNone(random_repeat_adjustment_range(
            Decimal("-8.35"), Decimal("8.59")
        ))

    def test_rejects_adjustment_that_crosses_zero_or_has_no_new_value(self):
        self.assertIsNone(random_repeat_adjustment_range(
            Decimal("0.25"), Decimal("0.50")
        ))
        self.assertIsNone(random_repeat_adjustment_range(
            Decimal("-8.35"), Decimal("-7.35")
        ))

    def test_random_value_has_two_decimals_and_stays_inside_range(self):
        class FirstChoice:
            def randrange(self, count):
                return 0

        value = choose_repeat_adjustment(
            Decimal("-8.35"), Decimal("-8.59"), rng=FirstChoice()
        )
        self.assertEqual(value, Decimal("-9.59"))
        self.assertEqual(value.as_tuple().exponent, -2)

    def test_random_value_never_repeats_previous_value(self):
        class LastChoice:
            def randrange(self, count):
                return count - 1

        value = choose_repeat_adjustment(
            Decimal("-8.35"), Decimal("-8.59"), rng=LastChoice()
        )
        self.assertNotEqual(value, Decimal("-8.59"))
        self.assertGreaterEqual(value, Decimal("-9.59"))
        self.assertLessEqual(value, Decimal("-8.35"))



class IndexScaleTests(unittest.TestCase):
    """Indices: −2.5 / ±0.15 / 減 1 grow with the 點數倍數 (運算區 B46)."""

    def test_gold_is_unchanged_by_scale_one_or_none(self):
        for scale in (None, Decimal("1"), Decimal("0"), "x"):
            self.assertEqual(widened_sl_range(Decimal("-6.70"), scale=scale),
                             widened_sl_range(Decimal("-6.70")))
            self.assertEqual(
                random_repeat_adjustment_range(Decimal("-8.35"), Decimal("-8.59"), scale=scale),
                random_repeat_adjustment_range(Decimal("-8.35"), Decimal("-8.59")))
        self.assertEqual(rule_numbers(None), (Decimal("1"), Decimal("0.15"), Decimal("2.5")))

    def test_nas100_multiplier(self):
        m = Decimal("8.19")
        self.assertEqual(rule_numbers(m), (Decimal("8.19"), Decimal("1.23"), Decimal("20.48")))
        # Lark 50K: gold E4 -7.60 x 8.19 = -62.24; farthest -62.24 - 20.475.
        self.assertEqual(widened_sl_range(Decimal("-62.24"), scale=m),
                         (Decimal("-82.71"), Decimal("-62.24")))
        low, high = random_repeat_adjustment_range(Decimal("-62.24"), Decimal("-62.24"), scale=m)
        self.assertEqual((low, high), (Decimal("-70.43"), Decimal("-63.47")))
        for _ in range(50):
            value = choose_repeat_adjustment(Decimal("-62.24"), Decimal("-62.24"), scale=m)
            self.assertGreater(abs(value - Decimal("-62.24")), Decimal("0.15") * m)
            self.assertTrue(low <= value <= high)


if __name__ == "__main__":
    unittest.main()
