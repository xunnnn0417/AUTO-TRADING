"""US holidays that change the gold (CME metals) session, computed by rule.

Times follow CME's usual holiday schedule for metals (New York time). CME
publishes the exact hours about two weeks before each holiday and they can
differ, so every message says 「通常」 and the user can type the day's time
in 休市平倉 → 自訂. Reminders / scheduling only; no trading operations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .trading_day import is_us_dst

TAIPEI = timezone(timedelta(hours=8))
EARLY = "early"      # opens, but closes early (rest starts early)
CLOSED = "closed"    # no gold trading that New York day


@dataclass(frozen=True)
class SpecialDay:
    ny_date: date
    name: str
    kind: str
    close_ny: time | None = None   # early close, New York time

    def close_at(self) -> datetime | None:
        """The early close as an aware Taipei time (None for CLOSED)."""
        if self.close_ny is None:
            return None
        naive = datetime.combine(self.ny_date, self.close_ny)
        probe = datetime.combine(self.ny_date, time(12), TAIPEI)
        offset = timedelta(hours=-4 if is_us_dst(probe) else -5)
        return naive.replace(tzinfo=timezone(offset)).astimezone(TAIPEI)


def _nth_weekday(year, month, weekday, n):
    first = date(year, month, 1)
    day = first + timedelta(days=(weekday - first.weekday()) % 7)
    return day + timedelta(weeks=n - 1)


def _last_weekday(year, month, weekday):
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    day = nxt - timedelta(days=1)
    return day - timedelta(days=(day.weekday() - weekday) % 7)


def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(year, month, (h + l - 7 * m + 114) % 31 + 1)


def _observed(day):
    return day - timedelta(days=1) if day.weekday() == 5 else \
        day + timedelta(days=1) if day.weekday() == 6 else day


def special_days(year: int) -> list[SpecialDay]:
    """US holidays of one year that change the gold session."""
    halt, short = time(13, 30), time(13, 45)
    days = [
        SpecialDay(_observed(date(year, 1, 1)), "元旦", CLOSED),
        SpecialDay(_nth_weekday(year, 1, 0, 3), "馬丁路德金紀念日", EARLY, halt),
        SpecialDay(_nth_weekday(year, 2, 0, 3), "總統日", EARLY, halt),
        SpecialDay(_easter(year) - timedelta(days=2), "耶穌受難日", CLOSED),
        SpecialDay(_last_weekday(year, 5, 0), "陣亡將士紀念日", EARLY, halt),
        SpecialDay(_observed(date(year, 6, 19)), "六月節", EARLY, halt),
        SpecialDay(_observed(date(year, 7, 4)), "美國獨立紀念日", EARLY, halt),
        SpecialDay(_nth_weekday(year, 9, 0, 1), "勞動節", EARLY, halt),
        SpecialDay(_nth_weekday(year, 11, 3, 4), "感恩節", EARLY, halt),
        SpecialDay(_nth_weekday(year, 11, 3, 4) + timedelta(days=1), "感恩節隔天", EARLY, short),
        SpecialDay(_observed(date(year, 12, 25)), "聖誕節", CLOSED),
    ]
    eve = date(year, 12, 24)
    if eve.weekday() < 5 and _observed(date(year, 12, 25)) != eve:
        days.append(SpecialDay(eve, "聖誕節前夕", EARLY, short))
    return sorted(days, key=lambda d: d.ny_date)


def early_close_for(rest_start: datetime) -> SpecialDay | None:
    """The EARLY holiday whose close comes before this normal rest start
    (same New York trading day), if any."""
    ny_day = (rest_start.astimezone(TAIPEI) - timedelta(hours=12)).date()
    for day in special_days(ny_day.year):
        if day.kind == EARLY and day.ny_date == ny_day:
            return day
    return None


def closed_day_for(rest_start: datetime) -> SpecialDay | None:
    """A CLOSED New York day that this rest start would fall in."""
    ny_day = (rest_start.astimezone(TAIPEI) - timedelta(hours=12)).date()
    for day in special_days(ny_day.year):
        if day.kind == CLOSED and day.ny_date == ny_day:
            return day
    return None


def upcoming_special(now: datetime, days: int = 7) -> list[SpecialDay]:
    """Special New York days from yesterday to `days` ahead."""
    today = now.astimezone(TAIPEI).date()
    found = []
    for year in {today.year - 1, today.year, today.year + 1}:
        for day in special_days(year):
            if today - timedelta(days=1) <= day.ny_date <= today + timedelta(days=days):
                found.append(day)
    return sorted(found, key=lambda d: d.ny_date)
