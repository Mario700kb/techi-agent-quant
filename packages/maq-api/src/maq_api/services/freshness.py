"""Is a quote current? One classifier for the dashboard, the monitor and AI analysis.

Every quote is classified into exactly one state:

=================  ==========================================================
``fresh``          read while connected, younger than the symbol's threshold
``stale``          older than the threshold while the market should be open,
                   or kept from before the gateway link dropped
``market_closed``  older than the threshold, and the market is closed by its
                   calendar (FX/metals weekend, the metals daily break, the
                   25 Dec / 1 Jan holidays). Not an error, but not a price.
``unavailable``    no quote, or a quote time in the future (the broker
                   server's UTC offset is wrong; see ``maq-gateway
                   --server-offset-hours``)
=================  ==========================================================

Only ``fresh`` quotes are current prices. Real (paid) AI analysis requires
``fresh``; nothing else is ever sent to a provider.

Times are UTC throughout. MT5 reports times in the trade server's zone; the
gateway converts them with its configured offset, and a wrong offset shows
up here as a future timestamp (never silently as "fresh").

Calendar: the FX week runs from Sunday 17:00 to Friday 17:00 New York time
(US daylight saving applied, computed here without a tz database so it
works on Windows without ``tzdata``). Metals also pause 17:00-18:00 New York
on weekdays. For anything else the session is ``unknown`` and only the age
threshold applies.

Engines (ADR-0013 amendment, Phase 3.4 decision B-4): the classification depends on where
the quote comes from. ``binance_spot`` instruments are crypto and trade around the clock, but
only while Binance reports the symbol ``TRADING`` (otherwise the session is closed, reason
``halted``). On the ``mt5`` engine a name starting with BTC / ETH is **not** crypto: on
MetaQuotes-Demo those are US stocks and ETFs (GBTC, ETHA ...), so their session is ``unknown``
and never ``always_open`` (T-FRESH-05 / T-FRESH-06).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

#: A quote this far ahead of the API's clock is a clock/offset problem, not a fresh quote.
FUTURE_TOLERANCE_SECONDS = 60

# fmt: off
_CURRENCIES = frozenset((
    "USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD", "SEK", "NOK", "DKK", "PLN", "HUF",
    "CZK", "TRY", "ZAR", "MXN", "SGD", "HKD", "CNH", "CNY", "RUB", "ILS", "THB", "INR", "KRW",
))
# fmt: on
_MAJORS = frozenset(("EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"))
_METALS = ("XAU", "XAG", "XPT", "XPD")
_LETTERS = re.compile(r"[A-Z]+")


MT5 = "mt5"
BINANCE_SPOT = "binance_spot"
ENGINES = (MT5, BINANCE_SPOT)


class Freshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    MARKET_CLOSED = "market_closed"
    UNAVAILABLE = "unavailable"


class AssetClass(StrEnum):
    FX_MAJOR = "fx_major"
    FX = "fx"
    METAL = "metal"
    CRYPTO = "crypto"
    OTHER = "other"


@dataclass(frozen=True)
class Session:
    state: str  # open | closed | always_open | unknown
    reason: str | None = None  # weekend | daily_break | holiday | halted
    opens_at: datetime | None = None  # next open (UTC) when closed


@dataclass(frozen=True)
class Verdict:
    state: Freshness
    reason: str  # ok | no_quote | future_timestamp | not_connected | too_old | weekend | ...
    detail: str
    age_seconds: float | None
    threshold_seconds: int
    session: Session

    @property
    def current(self) -> bool:
        """True only for a quote that may be treated as a current price."""
        return self.state is Freshness.FRESH


def base_symbol(instrument: str) -> str:
    """``XAUUSD.a`` / ``EURUSDm`` / ``#EURUSD`` -> the leading letters (``XAUUSD``, ``EURUSDM``)."""
    match = _LETTERS.search(instrument.upper())
    return match.group(0) if match else instrument.upper()


def _engine(engine: str) -> str:
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")
    return engine


def asset_class(instrument: str, engine: str = MT5) -> AssetClass:
    if _engine(engine) == BINANCE_SPOT:
        return AssetClass.CRYPTO
    name = base_symbol(instrument)
    if name.startswith(_METALS):
        return AssetClass.METAL
    if len(name) >= 6 and name[:3] in _CURRENCIES and name[3:6] in _CURRENCIES:
        pair = {name[:3], name[3:6]}
        return AssetClass.FX_MAJOR if "USD" in pair and pair & _MAJORS else AssetClass.FX
    return AssetClass.OTHER


# Threshold multipliers applied to the base threshold (MAQ_API_STALE_SECONDS, default 120 s).
_CLASS_FACTOR = {
    AssetClass.FX_MAJOR: 1.0,
    AssetClass.METAL: 1.0,
    AssetClass.FX: 1.5,  # crosses and exotics tick less often in quiet hours
    AssetClass.CRYPTO: 2.5,
    AssetClass.OTHER: 2.5,
}


def threshold_for(
    instrument: str,
    base_seconds: int,
    overrides: dict[str, int] | None = None,
    *,
    engine: str = MT5,
) -> int:
    """Seconds after which a quote of ``instrument`` is no longer current.

    ``MAQ_API_STALE_SECONDS_MAP`` (``overrides``) wins for a listed symbol; otherwise the
    base threshold scaled by asset class.
    """
    if overrides:
        for key in (instrument.upper(), base_symbol(instrument)):
            if key in overrides:
                return overrides[key]
    return max(5, round(base_seconds * _CLASS_FACTOR[asset_class(instrument, engine)]))


# --------------------------------------------------------------------------- calendar
def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    first_sunday = first + timedelta(days=(6 - first.weekday()) % 7)
    return first_sunday + timedelta(weeks=n - 1)


def new_york_offset(when: datetime) -> timedelta:
    """UTC offset of New York at ``when`` (US rules since 2007: DST 2nd Sun Mar - 1st Sun Nov)."""
    when = when.astimezone(UTC)
    year = when.year
    dst_start = datetime.combine(_nth_sunday(year, 3, 2), datetime.min.time(), UTC) + timedelta(
        hours=7
    )  # 02:00 EST = 07:00 UTC
    dst_end = datetime.combine(_nth_sunday(year, 11, 1), datetime.min.time(), UTC) + timedelta(
        hours=6
    )  # 02:00 EDT = 06:00 UTC
    return timedelta(hours=-4) if dst_start <= when < dst_end else timedelta(hours=-5)


def _ny(when: datetime) -> datetime:
    return (when.astimezone(UTC) + new_york_offset(when)).replace(tzinfo=None)


def _to_utc(ny_local: datetime) -> datetime:
    # Good to the hour around the DST switch, which never falls on a session boundary.
    guess = ny_local.replace(tzinfo=UTC) + timedelta(hours=5)
    return (ny_local.replace(tzinfo=UTC) - new_york_offset(guess)).astimezone(UTC)


def market_session(instrument: str, now: datetime, server_offset_hours: float | None = None, *,
                   engine: str = MT5, exchange_status: str | None = None) -> Session:  # fmt: skip
    """The instrument's calendar session at ``now`` (UTC). Brokers may differ by minutes.

    Metals also pause at the broker's day change: MetaQuotes-Demo stops XAUUSD at 23:00 server
    time (21:00 UTC in winter). With the gateway's server offset, 23:00-01:00 server time counts
    as the daily break; a FRESH quote inside that window still counts as a price.
    """
    if _engine(engine) == BINANCE_SPOT:  # T-FRESH-06: 24/7 only while Binance says TRADING
        return (
            Session("always_open") if exchange_status == "TRADING" else Session("closed", "halted")
        )
    kind = asset_class(instrument, engine)
    if kind is AssetClass.OTHER:
        return Session("unknown")
    local = _ny(now)
    weekday, hour = local.weekday(), local.hour  # Monday = 0
    # Weekend: Friday 17:00 -> Sunday 17:00 New York.
    if (weekday == 4 and hour >= 17) or weekday == 5 or (weekday == 6 and hour < 17):
        sunday = local + timedelta(days=(6 - weekday) % 7)
        next_open = sunday.replace(hour=17, minute=0, second=0, microsecond=0)
        return Session("closed", "weekend", _to_utc(next_open))
    # Holidays most FX brokers observe (25 Dec, 1 Jan, in New York time).
    if (local.month, local.day) in ((12, 25), (1, 1)):
        reopen = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return Session("closed", "holiday", _to_utc(reopen))
    if kind is AssetClass.METAL and hour == 17 and weekday in (0, 1, 2, 3):
        return Session(
            "closed",
            "daily_break",
            _to_utc(local.replace(hour=18, minute=0, second=0, microsecond=0)),
        )
    if kind is AssetClass.METAL and server_offset_hours is not None:
        server = now.astimezone(UTC) + timedelta(hours=server_offset_hours)
        if server.hour in (23, 0):
            reopen = (server + timedelta(hours=1 if server.hour == 0 else 2)).replace(
                minute=0, second=0, microsecond=0)  # fmt: skip
            return Session("closed", "daily_break",
                           (reopen - timedelta(hours=server_offset_hours)).replace(tzinfo=UTC))  # fmt: skip
    return Session("open")


def holiday_closure(instrument: str, now: datetime) -> Session | None:
    """The broker's metals closure around 25 December and 1 January, or None. ``market_session`` knows the New York calendar day only; the
    broker is closed for the whole trading day, which starts the evening before (17:00 New York), and on 24 December from 13:45.
    Observed in its own bars (docs/evidence/b3 and h9: 2019, 2024) and published for 2026 (IC Markets, 2026-12-14). Only the label of an
    old quote and the next opening depend on it: a fresh quote stays a price. ``market_session`` stays as it is for Scalping."""
    if asset_class(instrument) is not AssetClass.METAL:
        return None
    local = _ny(now)
    day = local.date() + timedelta(days=1 if local.hour >= 17 else 0)  # the trading day
    if (day.month, day.day) == (12, 24) and (local.hour, local.minute) >= (13, 45) and local.hour < 17:
        day += timedelta(days=1)
    if (day.month, day.day) not in ((12, 25), (1, 1)):
        return None
    while day.weekday() in (4, 5):  # no evening opening on Friday and Saturday
        day += timedelta(days=1)
    return Session("closed", "holiday", _to_utc(datetime(day.year, day.month, day.day, 18)))


# --------------------------------------------------------------------------- classification
def closed(verdict: Verdict) -> bool:
    """No analysis and no read for one: the market is closed and there is no current price. A stale quote of a closed session (link down
    at the weekend) counts as closed as well."""
    return verdict.state is Freshness.MARKET_CLOSED or (not verdict.current and verdict.session.state == "closed")


def classify(
    instrument: str,
    quote_time: datetime | None,
    *,
    now: datetime | None = None,
    threshold_seconds: int,
    connected: bool = True,
    server_offset_hours: float | None = None,
    engine: str = MT5,
    exchange_status: str | None = None,
) -> Verdict:
    """Classify one quote. ``connected`` is False when it was kept from before a disconnect.

    A Binance symbol that is not ``TRADING`` is never fresh, however recent its quote.
    """
    now = now or datetime.now(UTC)
    session = market_session(instrument, now, server_offset_hours, engine=engine,
                             exchange_status=exchange_status)  # fmt: skip
    if engine == MT5 and session.reason != "weekend":
        session = holiday_closure(instrument, now) or session
    if quote_time is None:
        return Verdict(Freshness.UNAVAILABLE, "no_quote", "no quote received", None,
                       threshold_seconds, session)  # fmt: skip
    age = (now - quote_time).total_seconds()
    if age < -FUTURE_TOLERANCE_SECONDS:
        return Verdict(
            Freshness.UNAVAILABLE, "future_timestamp",
            f"quote time is {-age:.0f}s ahead of UTC: the broker server's UTC offset is wrong "
            "(set maq-gateway --server-offset-hours, or 'auto')",
            age, threshold_seconds, session,
        )  # fmt: skip
    age = max(age, 0.0)
    if not connected:
        source = "the Binance feed" if engine == BINANCE_SPOT else "the gateway link"
        return Verdict(Freshness.STALE, "not_connected",
                       f"kept from before {source} dropped", age, threshold_seconds, session)  # fmt: skip
    if session.reason == "halted":
        return Verdict(Freshness.MARKET_CLOSED, "halted",
                       f"Binance reports the symbol as {exchange_status or 'unknown'} (not TRADING)",
                       age, threshold_seconds, session)  # fmt: skip
    if age <= threshold_seconds:
        return Verdict(Freshness.FRESH, "ok", f"{age:.0f}s old (limit {threshold_seconds}s)",
                       age, threshold_seconds, session)  # fmt: skip
    if session.state == "closed":
        label = {"weekend": "weekend", "holiday": "holiday", "daily_break": "daily break",
                 "halted": "halted"}  # fmt: skip
        return Verdict(
            Freshness.MARKET_CLOSED, session.reason or "closed",
            f"market closed ({label.get(session.reason or '', 'closed')}); last quote {age:.0f}s old",
            age, threshold_seconds, session,
        )  # fmt: skip
    return Verdict(Freshness.STALE, "too_old",
                   f"{age:.0f}s old, limit {threshold_seconds}s, while the market should be open",
                   age, threshold_seconds, session)  # fmt: skip


_TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400,
                      "D1": 86400}  # fmt: skip


def bars_current(
    instrument: str, timeframe: str, last_bar_time: datetime | None, *, now: datetime | None = None
) -> tuple[bool, str]:
    """Are the completed bars recent enough for a real analysis?

    Called only when the quote is FRESH (live ticks prove the market is trading, whatever the
    calendar says): the last *completed* bar must have opened at most two periods ago (plus a
    minute of slack).
    """
    now = now or datetime.now(UTC)
    if last_bar_time is None:
        return False, "no bars"
    period = _TIMEFRAME_SECONDS.get(timeframe.upper(), 3600)
    age = (now - last_bar_time).total_seconds()
    if age < -FUTURE_TOLERANCE_SECONDS:
        return False, f"last bar is {-age:.0f}s in the future (broker server UTC offset is wrong)"
    limit = 2 * period + 60
    if age > limit:
        return False, f"last completed bar opened {age:.0f}s ago (limit {limit}s for {timeframe})"
    return True, "ok"
