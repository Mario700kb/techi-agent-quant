"""Strategy Factory SF-2C: broker server time from a recorded D-SF-9 rule (pure, no I/O).

The rules are the closed set of ``evidence.TIMEZONE_RULES``: a fixed offset, or GMT+2 / GMT+3 that
switches on the US or the EU daylight-saving dates. The switch is taken at 00:00 UTC of the change
Sunday: the market is closed then (gold reopens Sunday evening UTC), so no trading instant falls
between the official switch hour and this one.

* US DST: second Sunday of March .. first Sunday of November.
* EU DST: last Sunday of March .. last Sunday of October.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache

FIXED = re.compile(r"^fixed_(utc|[+-]\d{2})$")
DST_RULES = ("gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst")


class TimezoneError(ValueError):
    pass


def _nth_sunday(year: int, month: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_sunday(year: int, month: int) -> date:
    d = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - 6) % 7)


@lru_cache(maxsize=256)
def dst_period(rule: str, year: int) -> tuple[datetime, datetime]:
    """[start, end) in UTC of the GMT+3 period of ``rule`` in ``year``."""
    if rule == "gmt2_gmt3_us_dst":
        start, end = _nth_sunday(year, 3, 2), _nth_sunday(year, 11, 1)
    elif rule == "gmt2_gmt3_eu_dst":
        start, end = _last_sunday(year, 3), _last_sunday(year, 10)
    else:
        raise TimezoneError(f"not a DST rule: {rule}")
    return (datetime(start.year, start.month, start.day, tzinfo=UTC),
            datetime(end.year, end.month, end.day, tzinfo=UTC))  # fmt: skip


def offset(rule: str, utc: datetime) -> timedelta:
    """Server time minus UTC at the instant ``utc`` (aware)."""
    if utc.tzinfo is None:
        raise TimezoneError("utc must be timezone-aware")
    match = FIXED.match(rule)
    if match:
        return timedelta(0) if match.group(1) == "utc" else timedelta(hours=int(match.group(1)))
    start, end = dst_period(rule, utc.year)
    return timedelta(hours=3 if start <= utc < end else 2)


def to_server(rule: str, utc: datetime) -> datetime:
    """The broker server clock (naive) at the instant ``utc``."""
    return (utc + offset(rule, utc)).replace(tzinfo=None)


def to_utc(rule: str, server: datetime) -> datetime:
    """The UTC instant of a server-clock time (naive). Server times never fall in a switch gap:
    switches happen while the market is closed."""
    if server.tzinfo is not None:
        raise TimezoneError("server time must be naive (broker clock)")
    for guess in (timedelta(hours=2), timedelta(hours=3), timedelta(0)):
        utc = (server - guess).replace(tzinfo=UTC)
        if offset(rule, utc) == guess:
            return utc
    match = FIXED.match(rule)
    if match:  # a fixed offset other than 0/2/3
        return (server - offset(rule, datetime(2000, 1, 1, tzinfo=UTC))).replace(tzinfo=UTC)
    raise TimezoneError(f"{server} is not a valid server time under {rule}")


def server_midnights(rule: str, opened: datetime, closed: datetime) -> list[datetime]:
    """The UTC instants of every server-clock midnight in (opened, closed] (swap charge times)."""
    out: list[datetime] = []
    day = to_server(rule, opened).date() + timedelta(days=1)
    while True:
        instant = to_utc(rule, datetime(day.year, day.month, day.day))
        if instant > closed:
            return out
        if instant > opened:
            out.append(instant)
        day += timedelta(days=1)
