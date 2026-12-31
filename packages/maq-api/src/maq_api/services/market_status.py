"""Is XAUUSD open for trading right now, and if not, why and until when? One answer per terminal (OD-66, operator 2026-12-31).

It replaces the list of holiday dates as a reason to refuse an entry. A date alone closes nothing. What counts:

1. the broker's hours: the weekly schedule in New York time (``scalping.schedule``) and the hours it published for a holiday;
2. the terminal's own word that the instrument may be traded (MT5 ``trade_mode`` FULL), read again about every 30 s;
3. the connection, the clock and the age of the terminal's quotes, and for a tick stream that it has settled and that ticks keep coming.

Ticks alone prove nothing: this broker's terminal sends a few stray ones in closed hours (counted 2026-12-24 to 28). MT5's Python interface
does not give the session table of a symbol, so the weekly hours are the documented ones and not read from the terminal. What cannot be
determined blocks and says so. The facts always come from the terminal that is asked about: the caller passes them, nothing here reads one.

The text and numbers of ``POLICY`` are recorded with every experiment they apply to; another rule is another policy with its own sha256.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final

from maq_api.scalping import schedule
from maq_api.scalping.session import _good_friday, no_entry_date

OPEN: Final = "open"
CLOSED: Final = "closed"
SESSION_BREAK: Final = "session_break"
STREAM_UNSETTLED: Final = "stream_unsettled"
STALE_QUOTES: Final = "stale_quotes"
UNKNOWN: Final = "unknown"
STATES: Final = (OPEN, CLOSED, SESSION_BREAK, STREAM_UNSETTLED, STALE_QUOTES, UNKNOWN)

TRADE_STATUS_SECONDS: Final = 180.0  # the terminal's word is older than this: unknown
AHEAD_SECONDS: Final = 2.0  # a quote's time later than ours by more than this: the clock is wrong
QUOTE_SECONDS: Final = 60.0  # without a new quote for this long an open market is not known to be open
HOLIDAY_SILENCE_SECONDS: Final = 300.0  # ... and on a holiday for this long: closed
HALT: Final = timedelta(minutes=10)  # scheduled-open time without a single M1 bar: the market had stopped, what follows is a reopening
EARLY_CLOSES: Final = (time(13, 0), time(14, 45))  # New York: the earliest and latest early close this broker published for gold, 2019 to 2026

NORMAL: Final = "normal"
ALL_DAY: Final = "closed"
#: The hours the broker published for a session (New York date of its close): normal, closed, or the New York time of an early close.
#: IC Markets, "Holiday trading schedule", 2026-12-14, https://www.ic.com/blog/holiday-trading-schedule-dec-2026-jan-2027/ (metals table, MT4/5,
#: platform time GMT+2; image sha256 c9d983bbefe1103999b0e1479ce593a31a60b98388ec934e4a2bcb4c4f387b7a). A new notice is a reviewed change here.
PUBLISHED: Final[dict[date, str | time]] = {
    date(2026, 12, 24): time(13, 45), date(2026, 12, 25): ALL_DAY, date(2026, 12, 28): NORMAL, date(2026, 12, 30): NORMAL,
    date(2026, 12, 31): NORMAL, date(2027, 1, 1): ALL_DAY,
}  # fmt: skip

POLICY: Final[dict[str, Any]] = {
    "key": "XAU-MARKET-STATUS/1",
    "decision": "OD-66",
    "applies_to": "entries of protocols 4 to 7, in place of their clause that refuses every session dated on a holiday; everything else of a protocol stays",
    "holidays": "a date alone refuses nothing; hours the broker published for a session are followed; without them live evidence decides",
    "live_evidence": {"instrument_tradable": "the engine's own terminal reports trade mode FULL", "max_age_seconds": TRADE_STATUS_SECONDS,
                      "stream": "alive, settled and dense enough, as the protocol asks"},
    "early_close": {"without_published_hours": "on a holiday date no entry that could still be open in the window of possible early closes",
                    "window_new_york": [t.isoformat("minutes") for t in EARLY_CLOSES]},
    "reopening": {"guard": "the protocol's own, also after an interruption of scheduled hours", "interruption_minutes": HALT.total_seconds() / 60},
    "unknown": "no entry, with the reason recorded",
    "unchanged": "signals, exits, risk, spread, cooldowns, the measurement before an activation and the count of trading days",
}  # fmt: skip
POLICY_SHA256: Final = hashlib.sha256(json.dumps(POLICY, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def policy_mark() -> dict[str, str]:
    return {"key": POLICY["key"], "sha256": POLICY_SHA256}


# ---------------------------------------------------------------- the broker's hours
@dataclass(frozen=True)
class Hours:
    state: str  # open | closed | session_break
    reason: str | None  # weekend | daily_break | holiday_closed | early_close
    holiday: bool  # the session's date is a US or year-end holiday: context, never a reason by itself
    published: str | None  # what the broker published for this session: normal | closed | early_close
    closes_at: datetime | None  # the next known close while open
    reopens_at: datetime | None  # while closed
    basis: str  # what the two times rest on: notice | schedule | expected (a holiday whose hours are not published)


def _new_york(day: date, at: time) -> datetime:
    return schedule._utc(datetime.combine(day, at))


def _expected_closed(day: date) -> bool:
    """Only for the time shown while closed. A Sunday's Christmas or New Year is observed on Monday (closed in 2022 and 2023)."""
    return (day.month, day.day) in ((12, 25), (1, 1)) or day == _good_friday(day.year) or (
        day.weekday() == 0 and (day.month, day.day) in ((12, 26), (1, 2)))  # fmt: skip


def _reopening(session: date) -> tuple[datetime, str]:
    """The opening of the first session after ``session`` that is not a weekend's and not a closed holiday's."""
    day, basis = session + timedelta(days=1), "schedule"
    while True:
        rule = PUBLISHED.get(day)
        if rule == ALL_DAY:
            basis = "notice"
        elif rule is None and _expected_closed(day) and day.weekday() < 5:
            basis = "expected" if basis == "schedule" else basis
        elif day.weekday() < 5:
            return _new_york(day - timedelta(days=1), time(schedule.OPEN_HOUR)), basis
        day += timedelta(days=1)


def hours(now: datetime) -> Hours:
    """What the broker's known hours say about ``now``. A holiday without published hours stays open here: live evidence decides."""
    now = now.astimezone(UTC)
    session = schedule.session_date(now)
    if not schedule.is_open(now):
        # Friday 17:00 on, Saturday and Sunday before 18:00 belong to no weekday session; 17:00 to 18:00 is the break before ``session``
        coming = session
        while coming.weekday() > 4:
            coming += timedelta(days=1)
        reopens, basis = _reopening(coming - timedelta(days=1))
        weekend = session.weekday() > 4 or schedule._ny(now).weekday() == 6
        holiday = PUBLISHED.get(coming) == ALL_DAY
        state, reason = (CLOSED, "weekend") if weekend else (CLOSED, "holiday_closed") if holiday else (SESSION_BREAK, "daily_break")
        return Hours(state, reason, no_entry_date(coming), "closed" if holiday else None, None, reopens, basis)
    rule, holiday = PUBLISHED.get(session), no_entry_date(session)
    if rule == ALL_DAY:
        reopens, basis = _reopening(session)
        return Hours(CLOSED, "holiday_closed", holiday, "closed", None, reopens, "notice" if basis == "schedule" else basis)
    if isinstance(rule, time):
        close = _new_york(session, rule)
        if now >= close:
            reopens, basis = _reopening(session)
            return Hours(CLOSED, "early_close", holiday, "early_close", None, reopens, basis)
        return Hours(OPEN, None, holiday, "early_close", close, None, "notice")
    return Hours(OPEN, None, holiday, NORMAL if rule == NORMAL else None, schedule.closes_at(now), None,
                 "notice" if rule == NORMAL else "expected" if holiday else "schedule")  # fmt: skip


def resumed_at(m1: Sequence[Any], now: datetime) -> datetime | None:
    """The first M1 bar after the latest interruption: at least ``HALT`` of scheduled-open time without one. A late start of a session counts."""
    for before, after in zip(reversed(m1[:-1]), reversed(m1[1:]), strict=True):
        if schedule.is_open(after.time) and after.time <= now and after.time - max(before.time + timedelta(minutes=1), schedule.opened_at(after.time)) >= HALT:
            return after.time  # type: ignore[no-any-return]
    return None


def entry_guard(now: datetime, holding_seconds: float, m1: Sequence[Any] = ()) -> tuple[str, datetime | None] | None:
    """(why the hours allow no entry, until when), or None. The guards are the protocol's own; a position must be closable before the next close."""
    now, h = now.astimezone(UTC), hours(now)
    if h.state != OPEN:
        return "market_closed", h.reopens_at + schedule.REOPEN_GUARD if h.reopens_at else None
    assert h.closes_at is not None
    session = schedule.session_date(now)
    opened = max(schedule.opened_at(now), resumed_at(m1, now) or schedule.opened_at(now))
    if now - opened < schedule.REOPEN_GUARD:
        return "reopen_guard", opened + schedule.REOPEN_GUARD
    needed, listed = timedelta(seconds=holding_seconds) + schedule.CLOSE_GUARD, schedule.SHORTENED.get(session)
    if h.closes_at - now < needed or (listed is not None and now >= listed[0]):
        return "close_guard", _reopening(session)[0] + schedule.REOPEN_GUARD
    if h.holiday and h.published is None:
        first, last = (_new_york(session, t) for t in EARLY_CLOSES)
        if first - needed < now < last + schedule.CLOSE_GUARD:
            return "early_close_unknown", last + schedule.CLOSE_GUARD
    return None


# ---------------------------------------------------------------- the answer
@dataclass(frozen=True)
class TradeStatus:
    """The terminal's own word about the instrument."""

    allowed: bool
    read_at: datetime


@dataclass(frozen=True)
class Status:
    state: str
    reason: str | None  # why it is not open, or while open why no entry is made now
    detail: str | None
    terminal_id: str
    checked_at: datetime
    holiday: bool
    published: str | None
    closes_at: datetime | None
    reopens_at: datetime | None
    basis: str
    entries_from: datetime | None  # the earliest moment the hours allow an entry again; None: not known, or nothing to wait for
    trade_allowed: bool | None
    trade_checked_at: datetime | None
    quote_age_seconds: float | None

    def view(self) -> dict[str, Any]:
        return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in self.__dict__.items()}


def trade_problem(trade: TradeStatus | None, now: datetime) -> str | None:
    """Why the terminal's word is no yes: ``instrument_not_tradable``, or ``market_status_unknown`` when it was never read or is too old."""
    if trade is None or not timedelta(seconds=-AHEAD_SECONDS) <= now - trade.read_at <= timedelta(seconds=TRADE_STATUS_SECONDS):
        return "market_status_unknown"
    return None if trade.allowed else "instrument_not_tradable"


def judge(now: datetime, terminal_id: str, *, link: str | None, trade: TradeStatus | None, quote_age: float | None, quote_limit: float = QUOTE_SECONDS,
          settled: tuple[float | None, float] | None = None, sparse: bool = False,
          guard: tuple[str, datetime | None] | None = None) -> Status:  # fmt: skip
    """``link``: what is wrong with the connection, or None. ``settled``: (seconds since the stream's last interruption, the seconds it needs).
    ``guard``: ``entry_guard`` for an engine that has one. What the known hours say comes first: they hold with or without a connection."""
    h = hours(now)
    kept = trade if trade is not None and trade_problem(trade, now) != "market_status_unknown" else None
    base = Status(h.state, h.reason, None, terminal_id, now, h.holiday, h.published, h.closes_at, h.reopens_at, h.basis,
                  guard[1] if guard else None, kept.allowed if kept else None, trade.read_at if trade else None,
                  round(quote_age, 1) if quote_age is not None else None)  # fmt: skip

    def because(state: str, reason: str, detail: str | None = None, until: datetime | None = None, **more: Any) -> Status:
        return replace(base, state=state, reason=reason, detail=detail, entries_from=until, **more)

    if h.state != OPEN:
        return base
    if link is not None:
        return because(UNKNOWN, "no_connection", link)
    if quote_age is not None and quote_age < -AHEAD_SECONDS:
        return because(UNKNOWN, "clock_ahead")
    problem = trade_problem(trade, now)
    if problem is not None:
        return because(CLOSED if problem == "instrument_not_tradable" else UNKNOWN, problem)
    if quote_age is None:
        return because(UNKNOWN, "no_quote")
    if quote_age > quote_limit:
        if h.holiday and h.published is None and quote_age >= HOLIDAY_SILENCE_SECONDS:  # published hours say open: silence is then a fault, no closure
            reopens, basis = _reopening(schedule.session_date(now))
            return because(CLOSED, "holiday_no_quotes", until=reopens + schedule.REOPEN_GUARD if settled is not None else None, reopens_at=reopens, basis="notice" if basis == "notice" else "expected")
        return because(STALE_QUOTES, "quotes_old")
    if settled is not None and (settled[0] is None or settled[0] < settled[1]):
        until = None if settled[0] is None else max(now + timedelta(seconds=settled[1] - settled[0]), (guard[1] if guard else None) or now)
        return because(STREAM_UNSETTLED, "stream_unsettled", until=until)
    if sparse:
        return because(STALE_QUOTES, "ticks_too_sparse")
    return replace(base, reason=guard[0] if guard else None)


def of_monitor(monitor: Any, terminal_id: str, instrument: str, now: datetime) -> Status:
    """For an engine that reads the monitor's polled quotes (Intraday): the same one classifier it follows, with the hours and the terminal's word."""
    from maq_api.services.freshness import Freshness

    verdict = monitor.verdict(instrument, now=now)
    link = verdict.detail if verdict.reason == "not_connected" else None
    age = None if verdict.state is Freshness.UNAVAILABLE and verdict.reason != "future_timestamp" else verdict.age_seconds
    if verdict.reason == "no_quote" and getattr(monitor.snapshot.state, "value", monitor.snapshot.state) not in ("connected", "stale"):
        link = str(monitor.snapshot.detail or "not connected")
    return judge(now, terminal_id, link=link, trade=monitor.trade_status(instrument), quote_age=age, quote_limit=float(verdict.threshold_seconds))
