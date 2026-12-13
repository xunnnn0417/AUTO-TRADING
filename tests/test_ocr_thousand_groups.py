"""MT5 prints prices with a space between thousands (「1 646.42」)."""
import unittest
from decimal import Decimal

from trading_helper.windows import _extract_decimal_candidates, _join_thousand_groups


def piece(text, left, right, top=50, bottom=150):
    return [[(left, top), (right, top), (right, bottom), (left, bottom)], text, 0.9]


class ThousandGroupTests(unittest.TestCase):
    def test_split_pieces_on_one_line_are_joined_first(self):
        # Seen on the real MT5 order window: the 「1」 box overlaps a little.
        result = [piece("646.42", 137, 449), piece("1", 91, 172, 57, 143)]
        joined = _join_thousand_groups(result)
        self.assertEqual(joined, ["1646.42"])
        values = _extract_decimal_candidates(joined + [p[1] for p in result])
        self.assertEqual(values[0], Decimal("1646.42"))

    def test_pieces_far_apart_or_on_other_lines_are_left_alone(self):
        self.assertEqual(_join_thousand_groups([piece("1", 0, 20), piece("646.42", 400, 600)]), [])
        self.assertEqual(_join_thousand_groups(
            [piece("1", 0, 20), piece("646.42", 30, 200, 300, 400)]), [])
        self.assertEqual(_join_thousand_groups([piece("4053.59", 0, 200)]), [])


if __name__ == "__main__":
    unittest.main()
