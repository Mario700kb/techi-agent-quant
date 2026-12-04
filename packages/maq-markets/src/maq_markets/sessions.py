"""Trading-session calendar and daily-return convention shared by the factory engine and research (OD-41, 2026-12-04).

``xau-session-17ny/1``:

* a session ends at 17:00 America/New_York (the metals daily break); the Sunday evening open belongs to Monday's
  session, so a UTC date that only holds the Sunday open is NOT a session of its own;
* eligible sessions are Monday to Friday session dates between the first and the last session of the sample;
  a session without a closed trade (research) or without a bar (factory) carries the equity forward and counts as a
  zero-return session;
* the daily return of a session is ``equity at its last mark / equity at the previous session's last mark - 1``,
  starting from the starting balance (compounded equity returns);
* annualization: ``sqrt(ANNUALIZATION_SESSIONS)`` with 252 sessions per year (5 per week less holidays). The gate
  itself always compares per-session against per-session values.

Historical factory runs recorded before this convention used the last equity mark of each UTC date (Sunday opens as
their own day); their Sharpe ratios stay as recorded (``utc-date-marks/1``) and are labelled as such.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

SESSION_CALENDAR: Final = "xau-session-17ny/1"
LEGACY_CALENDAR: Final = "utc-date-marks/1"
ANNUALIZATION_SESSIONS: Final = 252
NEW_YORK: Final = ZoneInfo("America/New_York")
_ROLL: Final = timedelta(hours=7)  # 17:00 New York + 7 h = the next calendar date


def session_date(when: datetime) -> date:
    """The session a UTC instant belongs to (17:00 New York close; Sunday's open counts for Monday)."""
    aware = when if when.tzinfo else when.replace(tzinfo=UTC)
    day = (aware.astimezone(NEW_YORK) + _ROLL).date()
    while day.weekday() >= 5:  # a weekend instant (market closed) belongs to the next session
        day += timedelta(days=1)
    return day


def last_session_before(when: datetime) -> date:
    """The last session that has started before ``when`` (a weekend instant belongs to the previous Friday): the
    calendar end of a sample window."""
    aware = when if when.tzinfo else when.replace(tzinfo=UTC)
    day = (aware.astimezone(NEW_YORK) + _ROLL).date()
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def sessions_between(first: date, last: date) -> list[date]:
    """Monday-to-Friday session dates from ``first`` to ``last`` inclusive."""
    out, day = [], first
    while day <= last:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def session_returns(marks: Iterable[tuple[datetime, float]], balance: float, *,
                    first: date | None = None, last: date | None = None) -> dict[date, float]:  # fmt: skip
    """Per-session compounded equity returns from (UTC time, equity) marks; sessions without a mark carry forward.

    ``first`` / ``last`` widen the calendar to the sample's own window (sessions without any mark included)."""
    closing: dict[date, float] = {}
    for when, equity in marks:
        closing[session_date(when)] = equity
    if not closing and (first is None or last is None):
        return {}
    lo = min([*closing, *([first] if first else [])])
    hi = max([*closing, *([last] if last else [])])
    out: dict[date, float] = {}
    previous = level = balance
    for day in sessions_between(lo, hi):
        level = closing.get(day, level)
        out[day] = level / previous - 1 if previous > 0 else 0.0
        previous = level
    return out


def closed_trade_returns(trades: Iterable[Mapping[str, object]], balance: float, *,
                         first: date | None = None, last: date | None = None) -> dict[date, float]:  # fmt: skip
    """Research evidence (closed trades only): realized equity marked at each exit, then ``session_returns``."""
    equity, marks = balance, []
    for t in sorted(trades, key=lambda t: _time(t["exit"])):
        equity += float(t["net"])  # type: ignore[arg-type]
        marks.append((_time(t["exit"]), equity))
    return session_returns(marks, balance, first=first, last=last)


def _time(value: object) -> datetime:
    when = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=UTC)
