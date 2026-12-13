"""Schedule clock and restart deduplication; no source or broker requests."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtWidgets import QApplication
from trading_helper.calendar_events import CalendarEvent, EconomicCalendar


class ScheduleReminderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_before_and_release_are_deduplicated_after_restart(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'calendar.json'
            service = EconomicCalendar(path)
            self.addCleanup(service.close)
            service.events = [CalendarEvent(now + timedelta(minutes=10), 'USD', 'CPI')]
            service.source_times['ff'] = service.fetched_at = now
            seen = []
            service.announcements.connect(seen.extend)
            service._check_reminders(now)
            service._check_reminders(now + timedelta(seconds=5))
            self.assertEqual(len(seen), 1)
            self.assertIn('10 分鐘後公布', seen[0].title)
            restored = EconomicCalendar(path)
            self.addCleanup(restored.close)
            restored.announcements.connect(seen.extend)
            restored._check_reminders(now + timedelta(seconds=10))
            self.assertEqual(len(seen), 1)
            restored._check_reminders(now + timedelta(minutes=10))
            restored._check_reminders(now + timedelta(minutes=10, seconds=5))
            self.assertEqual(len(seen), 2)
            self.assertIn('公布時間已到', seen[-1].title)
            self.assertNotIn('請查看消息確認公布結果', seen[-1].title)

    def test_one_hour_fifteen_minutes_and_release_each_notify_once(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            service = EconomicCalendar(Path(folder) / 'calendar.json')
            self.addCleanup(service.close)
            service.events = [CalendarEvent(now + timedelta(hours=1), 'USD', 'CPI')]
            seen = []
            service.announcements.connect(seen.extend)
            for offset in (0, 1, 30, 44, 45, 46, 59, 60):
                at = now + timedelta(minutes=offset)
                service.source_times['ff'] = service.fetched_at = at
                service._check_reminders(at)
            self.assertEqual([item.title.split(' · ')[0] for item in seen],
                             ['1 小時後公布', '15 分鐘後公布', '公布時間已到'])
            self.assertEqual([item.reminder_kind for item in seen], ['before:60', 'before', 'release'])

    def test_only_gold_moving_us_releases_get_reminders(self):
        from trading_helper.calendar_events import reminder_wanted
        wanted = ['CPI m/m', 'Core CPI m/m', 'PPI m/m', 'Non-Farm Employment Change',
                  'Unemployment Rate', 'Federal Funds Rate', 'FOMC Statement',
                  'FOMC Press Conference', 'FOMC Meeting Minutes', 'Core PCE Price Index m/m',
                  'Prelim GDP q/q', 'Retail Sales m/m', 'Fed Chair Powell Speaks', '美國 GDP',
                  'ADP Non-Farm Employment Change']
        skipped = ['Flash Manufacturing PMI', 'CB Consumer Confidence', 'Prelim GDP Price Index q/q',
                   'Unemployment Claims',
                   'FOMC Member Waller Speaks', 'ISM Manufacturing PMI', 'JOLTS Job Openings']
        now = datetime.now(timezone.utc)
        for title in wanted:
            self.assertTrue(reminder_wanted(CalendarEvent(now, 'USD', title)), title)
        for title in skipped:
            self.assertFalse(reminder_wanted(CalendarEvent(now, 'USD', title)), title)
        self.assertFalse(reminder_wanted(CalendarEvent(now, 'AUD', 'CPI y/y')))

    def test_missing_very_old_or_past_schedule_never_notifies(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            service = EconomicCalendar(Path(folder) / 'calendar.json')
            self.addCleanup(service.close)
            service.events = [CalendarEvent(now + timedelta(minutes=5), 'USD', 'CPI')]
            seen = []
            service.announcements.connect(seen.extend)
            service._check_reminders(now)                       # never loaded
            service.source_times['ff'] = now - timedelta(days=8)
            service._check_reminders(now)                       # last week's schedule
            service.source_times['ff'] = now
            service.events = [CalendarEvent(now - timedelta(minutes=2), 'USD', 'CPI')]
            service._check_reminders(now)                       # already past
            self.assertEqual(seen, [])
            service.close()
            service.events = [CalendarEvent(now + timedelta(minutes=5), 'USD', 'CPI')]
            service._check_reminders(now)
            self.assertEqual(seen, [])

    def test_failed_refresh_still_reminds_from_the_stored_schedule(self):
        """2026-12-04: the feed was 3 h old (asleep, offline, HTTP 429) and the
        jobs report (非農 / 失業率 / 時薪) gave no reminder at all."""
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            service = EconomicCalendar(Path(folder) / 'calendar.json')
            self.addCleanup(service.close)
            service.events = [CalendarEvent(now + timedelta(minutes=14), 'USD', 'Unemployment Rate')]
            service.source_times['ff'] = now - timedelta(hours=3)
            service.source_errors['ff'] = 'HTTP 429'
            seen = []
            service.announcements.connect(seen.extend)
            service._check_reminders(now)
            self.assertEqual(len(seen), 1)
            self.assertIn('日曆未更新', seen[0].title)
            service.source_errors.clear()
            service.source_times['ff'] = now
            service.events = [CalendarEvent(now + timedelta(minutes=50), 'USD', 'CPI')]
            service._check_reminders(now)
            self.assertNotIn('日曆未更新', seen[-1].title)
