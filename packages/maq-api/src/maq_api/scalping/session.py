"""When a short position could not be closed in time: the daily break, the weekend, holidays and early closes. Pure.

The broker's exact holiday hours are not known here, so a day with a shortened session has no entry at all."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Final

from maq_api.scalping.config import INSTRUMENT
from maq_api.services.freshness import market_session

CLOSE_MARGIN: Final = timedelta(seconds=60)  # for the quote that has to close the position


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _good_friday(year: int) -> date:
    """Two days before Easter Sunday (Gregorian calendar, Butcher's rule)."""
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    month, day = divmod(h + k - 7 * m + 114, 31)
    return date(year, month, day + 1) - timedelta(days=2)


def no_entry_date(day: date) -> bool:
    """Days on which gold closes or may close early (US and year-end holidays)."""
    if (day.month, day.day) in {(12, 24), (12, 25), (12, 26), (12, 31), (1, 1), (6, 19), (7, 3), (7, 4)}:
        return True
    for beside, weekday in ((day + timedelta(days=1), 4), (day - timedelta(days=1), 0)):  # observed on Friday or Monday
        if day.weekday() == weekday and (beside.month, beside.day) in {(6, 19), (7, 4), (12, 25), (1, 1)}:
            return True
    thanksgiving = _nth(day.year, 11, 3, 4)
    last_monday_of_may = _nth(day.year, 6, 0, 1) - timedelta(days=7)
    return day in {_nth(day.year, 1, 0, 3), _nth(day.year, 2, 0, 3), last_monday_of_may, _nth(day.year, 9, 0, 1),
                   thanksgiving, thanksgiving + timedelta(days=1), _good_friday(day.year)}  # fmt: skip


def entry_hour(at: datetime, start: int, end: int) -> bool:
    """Whether the configured session covers this moment."""
    at = at.astimezone(UTC)
    return at.weekday() < 5 and start <= at.hour < end and not no_entry_date(at.date())


def closes_within(now: datetime, seconds: float, server_offset_hours: float | None) -> bool:
    """Whether the market closes before a position opened now has to be closed. Every closure lasts an hour or more."""
    end = now + timedelta(seconds=seconds) + CLOSE_MARGIN
    return any(market_session(INSTRUMENT, at, server_offset_hours).state != "open" for at in (now, end))
