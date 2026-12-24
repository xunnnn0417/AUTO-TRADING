import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from trading_helper import market_holidays as mh  # noqa: E402
from trading_helper.calendar_events import events_for_display, holiday_events, parse_events  # noqa: E402
from trading_helper.rest_reminders import early_close_for_moment, normal_rest_start, rest_occurrences  # noqa: E402

TPE = timezone(timedelta(hours=8))
ON = {"enabled": True, "minutes": [60]}


class HolidayRules(unittest.TestCase):
    def test_dates_of_2026(self):
        days = {d.name: d for d in mh.special_days(2026)}
        self.assertEqual(days["感恩節"].ny_date, date(2026, 11, 26))
        self.assertEqual(days["感恩節隔天"].ny_date, date(2026, 11, 27))
        self.assertEqual(days["耶穌受難日"].ny_date, date(2026, 4, 3))
        self.assertEqual(days["美國獨立紀念日"].ny_date, date(2026, 7, 3))   # Sat 4th -> Fri
        self.assertEqual(days["聖誕節"].kind, mh.CLOSED)

    def test_early_close_moves_the_rest_start_in_taipei_time(self):
        times = rest_occurrences(ON, datetime(2026, 11, 25, 12, tzinfo=TPE))
        local = [t.astimezone(TPE).strftime("%m/%d %H:%M") for t in times]
        self.assertIn("11/27 02:30", local)        # Thanksgiving 13:30 New York
        self.assertIn("11/28 02:45", local)        # day after, 13:45 New York
        self.assertNotIn("11/27 06:00", local)
        early = [t for t in times if t.astimezone(TPE).strftime("%m/%d %H:%M") == "11/27 02:30"][0]
        self.assertEqual(early_close_for_moment(early).name, "感恩節")
        self.assertEqual(normal_rest_start(early).astimezone(TPE).strftime("%H:%M"), "06:00")

    def test_summer_early_close_is_an_hour_earlier_in_taipei(self):
        times = rest_occurrences(ON, datetime(2026, 7, 1, 12, tzinfo=TPE))
        self.assertIn("07/04 01:30", [t.astimezone(TPE).strftime("%m/%d %H:%M") for t in times])

    def test_a_day_without_gold_trading_has_no_rest_close(self):
        times = rest_occurrences(ON, datetime(2027, 3, 24, 12, tzinfo=TPE))
        local = [t.astimezone(TPE).strftime("%m/%d") for t in times]
        self.assertIn("03/26", local)              # Thursday's close as usual
        self.assertNotIn("03/27", local)           # Good Friday: nothing open

    def test_news_shows_holidays_even_without_rest_reminder(self):
        class Calendar:
            events = []
            rest_settings = staticmethod(lambda: {})
        now = datetime(2026, 11, 26, 12, tzinfo=TPE)
        titles = [e.title for e in events_for_display(Calendar, now)]
        self.assertIn("黃金提早休市（感恩節）", titles)
        self.assertIn("黃金提早休市（感恩節隔天）", titles)
        rows = holiday_events(datetime(2026, 12, 23, 12, tzinfo=TPE))
        self.assertIn("黃金整天休市（聖誕節）", [e.title for e in rows])

    def test_the_whole_day_says_how_the_session_before_it_ends(self):
        def details(now, name):
            return next(e.details for e in holiday_events(now) if e.title == f"黃金整天休市（{name}）")
        text = details(datetime(2026, 12, 23, 12, tzinfo=TPE), "聖誕節")
        self.assertIn("前一盤 2:45 AM 就提早休市", text)
        self.assertNotIn("照常", text)
        self.assertIn("前一盤 6:00 AM 照常休市", details(datetime(2026, 12, 30, 12, tzinfo=TPE), "元旦"))
        self.assertIn("前一盤 5:00 AM 照常休市", details(datetime(2027, 3, 24, 12, tzinfo=TPE), "耶穌受難日"))

    def test_bank_holidays_are_kept_without_reminders(self):
        rows = [{"title": "Bank Holiday", "country": "GBP", "impact": "Holiday",
                 "date": "2026-12-28T00:00:00-05:00"},
                {"title": "Bank Holiday", "country": "NZD", "impact": "Holiday",
                 "date": "2026-12-28T00:00:00-05:00"}]
        events = parse_events(rows)
        self.assertEqual([(e.currency, e.source) for e in events], [("GBP", "銀行假日")])
        self.assertIn("流動性", events[0].details)


class SpecialDayNotice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qtapp = QApplication.instance() or QApplication([])

    setUp = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.setUp
    tearDown = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.tearDown

    def test_told_once_with_the_news_template_and_red_dots(self):
        from trading_helper import gui
        now = datetime(2026, 11, 26, 20, tzinfo=TPE)        # before the 02:30 early close
        self.w.store.data["ui"].update(rest_close_enabled=True, rest_close_minutes=30)
        with patch.object(self.w, "_queue_news_alerts") as queued, \
             patch.object(self.w, "_push_trade_message") as push:
            self.w._check_special_days(now)
            self.w._check_special_days(now)                 # not twice
        queued.assert_called_once()
        item = queued.call_args.args[0][0]
        # Same time format as the other news alerts.
        self.assertTrue(item.title.startswith("提早休市 · 2:30 AM"))
        self.assertIn("平常 6:00 AM", item.title)
        self.assertIn("休市平倉改在 2:00 AM", item.title)
        push.assert_called_once()
        self.assertTrue(self.w.rest_settings_dot.isVisibleTo(self.w.rest_close_settings_button))
        with patch.object(gui.RestCloseSettingsDialog, "exec", return_value=0):
            self.w.open_rest_close_settings()
        self.assertFalse(self.w.rest_settings_dot.isVisibleTo(self.w.rest_close_settings_button))
        self.w.store.data["ui"]["rest_close_enabled"] = False

    def test_only_the_real_program_looks_by_its_own_clock(self):
        """On 2026-12-24 every test window left its holiday box open, until
        the whole run on GitHub hit its time limit."""
        from trading_helper import gui
        with patch.object(self.w, "_special_day_items", return_value=[]) as looked:
            self.w._check_special_days()
            looked.assert_not_called()
            with patch.object(gui.QApplication, "platformName", return_value="windows"):
                self.w._check_special_days()
            looked.assert_called_once()

    def test_a_restart_does_not_tell_the_same_holiday_again(self):
        import tempfile
        from trading_helper import gui
        now = datetime(2026, 11, 26, 20, tzinfo=TPE)
        store = Path(tempfile.mkdtemp()) / "special-day-notified.json"
        self.addCleanup(lambda: store.unlink(missing_ok=True))
        with patch.object(self.w, "_special_day_store", return_value=store), \
             patch.object(self.w, "_queue_news_alerts") as queued, \
             patch.object(self.w, "_push_trade_message") as push:
            self.w._special_day_notified = self.w._load_special_day_notified()
            self.w._check_special_days(now)
            self.assertEqual(push.call_count, 1)
            # LAB closed and opened again: what was told is read back.
            self.w._special_day_notified = self.w._load_special_day_notified()
            self.w._check_special_days(now)
        self.assertEqual((push.call_count, queued.call_count), (1, 1))
        with patch.object(self.w, "_special_day_store", return_value=store), \
             patch.object(gui.time, "time", return_value=10**10):   # days later: dropped
            self.assertEqual(self.w._load_special_day_notified(), set())

    def test_settings_say_the_early_close_under_the_time(self):
        from trading_helper import gui
        self.w.store.data["ui"].update(rest_close_minutes=30)
        when = datetime(2026, 11, 27, 2, 0, tzinfo=TPE)
        with patch.object(gui, "next_rest_close_time", return_value=when), \
             patch.object(self.w, "save_config"):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
        self.assertFalse(dialog.holiday_note.isHidden())
        self.assertIn("提早休市 02:30（平常 06:00），改在 02:00 平倉", dialog.holiday_note.text())


if __name__ == "__main__":
    unittest.main()
