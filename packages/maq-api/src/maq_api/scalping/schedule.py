"""The broker's XAUUSD schedule for protocol 4: when an entry may be considered at all. Pure; New York time, so the US clock change is in it.

IC Markets (ICMarketsSC) quotes XAUUSD from Sunday 18:00 to Friday 17:00 New York time, with a break from 17:00 to 18:00 on the other
weekdays. Observed in the broker's own M5 bars of 2018-2021 and 2024-2025 (the break was 60 minutes in 796 of 798 cases, at 21:00 UTC in
US summer and 22:00 UTC in US winter) and in the live quotes of December 2026 (audit of 2026-12-21, AQ #31). A trading session runs
from one reopening to the next close and carries the New York date of its close: Sunday 18:00 to Monday 17:00 is Monday's session.

Nothing here is a permission. Inside an open session an entry still needs every live condition of the engine and of protocol 4.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Final

from maq_api.scalping.session import no_entry_date
from maq_api.services.freshness import new_york_offset

REOPEN_GUARD: Final = timedelta(minutes=60)  # after every reopening: late first quotes and wide spreads (Sunday and daily)
CLOSE_GUARD: Final = timedelta(minutes=15)  # on top of the full holding time, before every close
CLOSE_HOUR: Final = 17  # New York
OPEN_HOUR: Final = 18  # New York
#: Shortened sessions whose hours the broker published: (no entry from, the broker's close). Protocol 6 only; a day not listed stays closed to
#: entries. IC Markets notice of 2026-12-14: XAUUSD closes at 20:45 platform time (GMT+2); entries until 18:00 UTC (operator, 2026-12-24).
SHORTENED: Final[dict[date, tuple[datetime, datetime]]] = {
    date(2026, 12, 24): (datetime(2026, 12, 24, 18, 0, tzinfo=UTC), datetime(2026, 12, 24, 18, 45, tzinfo=UTC)),
}


def _ny(at: datetime) -> datetime:
    """New York wall time, without a zone."""
    return (at.astimezone(UTC) + new_york_offset(at)).replace(tzinfo=None)


def _utc(local: datetime) -> datetime:
    """The UTC moment of a New York wall time. Sessions start and end at 17:00 and 18:00, never inside a clock change (02:00)."""
    guess = local.replace(tzinfo=UTC) + timedelta(hours=5)
    return (local.replace(tzinfo=UTC) - new_york_offset(guess)).astimezone(UTC)


def is_open(at: datetime) -> bool:
    """Whether the broker's schedule has XAUUSD open at ``at``. Holidays are not in it: see ``no_entry``."""
    local = _ny(at)
    weekday, hour = local.weekday(), local.hour  # Monday = 0
    if weekday == 5 or (weekday == 4 and hour >= CLOSE_HOUR) or (weekday == 6 and hour < OPEN_HOUR):
        return False
    return not (weekday in (0, 1, 2, 3) and hour == CLOSE_HOUR)


def session_date(at: datetime) -> date:
    """The New York date of the close that ends the session ``at`` belongs to."""
    local = _ny(at)
    return local.date() if local.hour < CLOSE_HOUR else local.date() + timedelta(days=1)


def day_key(at: datetime) -> str:
    """The key of a session's loss budget: ``S`` and its date. Never equal to an earlier protocol's UTC date key."""
    return "S" + session_date(at).strftime("%Y%m%d")


def opened_at(at: datetime) -> datetime:
    """The latest reopening at or before ``at`` (meaningful while open)."""
    local = _ny(at)
    day = local.date() if local.hour >= OPEN_HOUR else local.date() - timedelta(days=1)
    return _utc(datetime.combine(day, datetime.min.time()).replace(hour=OPEN_HOUR))


def closes_at(at: datetime) -> datetime:
    """The next close at or after ``at``: the daily break or, on Friday, the weekend."""
    local = _ny(at)
    day = local.date() if local.hour < CLOSE_HOUR else local.date() + timedelta(days=1)
    return _utc(datetime.combine(day, datetime.min.time()).replace(hour=CLOSE_HOUR))


def session_start(at: datetime) -> datetime:
    """When the session of ``at`` began: its reopening."""
    return _utc(datetime.combine(session_date(at) - timedelta(days=1), datetime.min.time()).replace(hour=OPEN_HOUR))


def no_entry(at: datetime, holding_seconds: float, *, shortened: bool = False) -> str | None:
    """Why the schedule allows no entry at ``at``, or None. A position opened now must be closable before the next close.
    ``shortened``: a listed shortened session may be traded up to its own times (protocol 6)."""
    at = at.astimezone(UTC)
    if not is_open(at):
        return "market_closed"
    early = SHORTENED.get(session_date(at)) if shortened else None
    if early is None and no_entry_date(session_date(at)):
        return "holiday_session"  # closed or shortened: the broker's exact hours of such a day are not known here
    if at - opened_at(at) < REOPEN_GUARD:
        return "reopen_guard"
    close = early[1] if early is not None else closes_at(at)
    if close - at < timedelta(seconds=holding_seconds) + CLOSE_GUARD or (early is not None and at >= early[0]):
        return "close_guard"
    return None


def tradable_hour(hour: datetime, holding_seconds: float) -> bool:
    """Whether an entry may be considered at some moment of this clock hour (every 5 minutes is enough: every boundary is on one)."""
    return any(no_entry(hour + timedelta(minutes=m), holding_seconds) is None for m in range(0, 60, 5))
