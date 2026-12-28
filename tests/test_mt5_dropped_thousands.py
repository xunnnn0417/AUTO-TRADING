import unittest
from decimal import Decimal as D

from trading_helper.automation import restore_dropped_thousands


class DroppedThousandsTests(unittest.TestCase):
    def test_bid_lost_its_thousands(self):
        assert restore_dropped_thousands(D("644.44"), D("1647.37")) == (D("1644.44"), D("1647.37"))

    def test_ask_lost_its_thousands_when_inverted(self):
        assert restore_dropped_thousands(D("1644.47"), D("647.40")) == (D("1644.47"), D("1647.40"))

    def test_ethusd_test_symbol(self):
        assert restore_dropped_thousands(D("422.25"), D("2425.79")) == (D("2422.25"), D("2425.79"))

    def test_across_a_thousand_boundary(self):
        assert restore_dropped_thousands(D("999.90"), D("2000.10")) == (D("1999.90"), D("2000.10"))

    def test_nothing_to_restore(self):
        assert restore_dropped_thousands(D("1646.42"), D("1646.70")) is None
        assert restore_dropped_thousands(D("999.99"), D("1000.00")) is None

    def test_not_a_thousands_drop_stays_failed(self):
        # 428.52 / 436.02: both short - nothing to borrow, the read still fails
        assert restore_dropped_thousands(D("428.52"), D("436.02")) is None
        assert restore_dropped_thousands(D("4100"), D("4160")) is None


if __name__ == "__main__":
    unittest.main()
