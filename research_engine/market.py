"""The market of one instrument for ``engine.run(market=...)``: money in the account currency, financing, calendar.

Not a second engine. Without a market the engine is what it was (gold, byte for byte); with one it asks this module three
things it used to hold as constants: what a unit of the profit currency is worth at an instant (``rate``), what a night costs
(``swap``) and when the market is closed (``closed``).

* Conversion: the last CLOSED bar of the currency pair before the instant, never a later one, at most ``MAX_RATE_AGE`` old.
  The broker converts at its own rate; its margin is not modelled.
* Financing: dated rows only (``recorded`` by us, or ``modelled`` from published policy rates with the mark-up stated). A night
  without a row stops the simulation (``FinancingUnavailable``): today's rate is never spread over the past, and a night is
  never free. Saturday and Sunday nights are not charged; the triple day carries them.
* Calendar: the instrument's own weekly sessions on the server clock. No holiday is assumed: a day the broker did not trade is
  a gap (no entry; an open position across it rejects the simulation).
"""

from __future__ import annotations

import bisect
import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from maq_api.factory import timezone as tz
from maq_api.research import instruments
from research_engine import engine

AGGREGATION: Final = "techi-aggregate-session/1"
MAX_RATE_AGE: Final = timedelta(hours=96)  # a long weekend
FINANCING_BASES: Final = ("recorded", "modelled")
#: the currency pairs that give a USD rate: symbol -> (currency, True when the pair quotes USD per unit of it)
PAIRS: Final[Mapping[str, tuple[str, bool]]] = {"EURUSD": ("EUR", True), "USDJPY": ("JPY", False)}


class MarketError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class FinancingUnavailable(MarketError):
    def __init__(self, detail: str) -> None:
        super().__init__("financing_unavailable", detail)


# --------------------------------------------------------------------------- conversion
@dataclass(frozen=True)
class RateSeries:
    """USD per unit of ``currency``, known from each bar's CLOSE on."""

    currency: str
    known_at: tuple[datetime, ...]
    usd: tuple[float, ...]
    source_sha256: str

    @classmethod
    def from_bars(cls, pair: str, bars: Sequence[engine.Bar], step: timedelta, source_sha256: str) -> RateSeries:
        if pair not in PAIRS:
            raise MarketError("no_rate_for_pair", pair)
        currency, direct = PAIRS[pair]
        if not bars or any(not b.close > 0 for b in bars):
            raise MarketError("invalid_rates", pair)
        return cls(currency, tuple(b.time + step for b in bars),
                   tuple(b.close if direct else 1.0 / b.close for b in bars), source_sha256)  # fmt: skip

    def at(self, when: datetime) -> float:
        k = bisect.bisect_right(self.known_at, when) - 1
        if k < 0 or when - self.known_at[k] > MAX_RATE_AGE:
            raise MarketError("rate_unavailable", f"no {self.currency} rate known at {when.isoformat()}")
        return self.usd[k]


# --------------------------------------------------------------------------- financing
@dataclass(frozen=True)
class FinancingRow:
    """The rates of the server days ``[first, last]`` in the instrument's own swap unit."""

    first: date
    last: date
    long: float
    short: float
    basis: str
    source: str


@dataclass(frozen=True)
class Financing:
    rows: tuple[FinancingRow, ...] = ()

    def __post_init__(self) -> None:
        for r in self.rows:
            if r.basis not in FINANCING_BASES or not r.source or r.last < r.first:
                raise MarketError("invalid_financing", "a row needs its days, its source and a basis: recorded or modelled")
        ordered = sorted(self.rows, key=lambda r: r.first)
        if any(b.first <= a.last for a, b in itertools.pairwise(ordered)):
            raise MarketError("invalid_financing", "two rows cover the same day")

    def on(self, day: date) -> FinancingRow:
        for r in self.rows:
            if r.first <= day <= r.last:
                return r
        raise FinancingUnavailable(f"no dated rate for the night after {day.isoformat()}")

    def view(self) -> dict[str, Any]:
        """What a result says about its nights: how many rows, on which basis, from where."""
        return {"rows": len(self.rows), "basis": sorted({r.basis for r in self.rows}), "sources": sorted({r.source for r in self.rows})}


# --------------------------------------------------------------------------- the market
@dataclass(frozen=True)
class Market:
    instrument: instruments.Instrument
    rates: Mapping[str, RateSeries] = field(default_factory=dict)
    financing: Financing = Financing()
    rule: str = instruments.TIMEZONE_RULE

    def __post_init__(self) -> None:
        needed = {self.instrument.profit_currency}
        missing = sorted(c for c in needed if c != instruments.ACCOUNT_CURRENCY and c not in self.rates)
        if missing:
            raise MarketError("rate_missing", f"{self.instrument.symbol} needs dated rates for {', '.join(missing)}")
        if any(name != series.currency for name, series in self.rates.items()):
            raise MarketError("invalid_rates", "a series filed under another currency")

    def contract(self) -> engine.Contract:
        """The contract in the PROFIT currency; ``rate`` turns it into the account's."""
        i = self.instrument
        return engine.Contract(tick_size=i.tick_size, tick_value=i.contract_size * i.tick_size, volume_min=i.volume_min,
                               volume_step=i.volume_step, point=i.point, contract_size=i.contract_size)  # fmt: skip

    def _usd(self, currency: str, when: datetime) -> float:
        if currency == instruments.ACCOUNT_CURRENCY:
            return 1.0
        if currency not in self.rates:
            raise MarketError("rate_missing", currency)
        return self.rates[currency].at(when)

    def rate(self, when: datetime) -> float:
        return self._usd(self.instrument.profit_currency, when)

    def swap(self, side: str, volume: float, opened: datetime, closed: datetime) -> float:
        """Account currency; negative = paid. One charge at each server midnight that ends a weekday."""
        i, total = self.instrument, 0.0
        for instant in tz.server_midnights(self.rule, opened, closed):
            ended = tz.to_server(self.rule, instant).date() - timedelta(days=1)
            if ended.weekday() > 4:
                continue
            row = self.financing.on(ended)
            nights = 3 if ended.weekday() == i.swap.triple_weekday else 1
            amount = (row.long if side == "buy" else row.short) * nights * volume
            if i.swap.unit == "points":
                total += amount * i.point * i.contract_size * self._usd(i.profit_currency, instant)
            else:
                currency = i.base_currency if i.swap.unit == "base_currency" else i.margin_currency
                total += amount * self._usd(currency, instant)
        return total

    def closed(self, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]:
        """The closed stretches (UTC, merged) of every server day that touches ``[lo, hi)``."""
        out: list[tuple[datetime, datetime]] = []
        day = tz.to_server(self.rule, lo).date() - timedelta(days=1)
        last = tz.to_server(self.rule, hi).date() + timedelta(days=1)
        while day <= last:
            cursor = 0
            for a, b in (*self.instrument.sessions.of(day.weekday()), (1440, 1440)):
                if a > cursor:
                    out.append((self._utc(day, cursor), self._utc(day, a)))
                cursor = max(cursor, b)
            day += timedelta(days=1)
        merged: list[tuple[datetime, datetime]] = []
        for lo_, hi_ in sorted(out):
            if merged and lo_ <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi_))
            else:
                merged.append((lo_, hi_))
        return merged

    def _utc(self, day: date, minute: int) -> datetime:
        return tz.to_utc(self.rule, datetime(day.year, day.month, day.day) + timedelta(minutes=minute))

    def open_minutes(self, lo: datetime, hi: datetime) -> float:
        if hi <= lo:
            return 0.0
        shut = sum((min(hi, b) - max(lo, a) for a, b in self.closed(lo, hi) if a < hi and lo < b), timedelta())
        return (hi - lo - shut).total_seconds() / 60

    def daily_break(self) -> tuple[int, int]:
        """``(close, open)`` minutes of the server day around midnight, Monday to Thursday (entry filter of the strategy)."""
        tuesday = self.instrument.sessions.of(1)
        return tuesday[-1][1], tuesday[0][0]


# --------------------------------------------------------------------------- H1 / H4 / D1 from finer bars
def aggregate(bars: Sequence[engine.Bar], source_minutes: int, target_minutes: int, market: Market
              ) -> tuple[list[engine.Bar], dict[str, Any]]:  # fmt: skip
    """Buckets of the SERVER clock (a day is the broker's day). A bucket is kept only when every source bar its sessions
    call for is present; else it is dropped, never filled. Its time is that of its first source bar: gold's first H4 bar of a
    day starts at 01:00, and no price exists before."""
    if target_minutes <= source_minutes or target_minutes % source_minutes or 1440 % target_minutes:
        raise MarketError("timeframe_mismatch", f"{source_minutes} minutes do not make {target_minutes}")
    groups: dict[tuple[date, int], list[engine.Bar]] = {}
    for b in bars:
        server = tz.to_server(market.rule, b.time)
        minute = server.hour * 60 + server.minute
        groups.setdefault((server.date(), minute // target_minutes), []).append(b)
    expected: dict[tuple[int, int], int] = {}

    def wanted(day: date, slot: int) -> int:
        key = (day.weekday(), slot)
        if key not in expected:
            starts = range(slot * target_minutes, (slot + 1) * target_minutes, source_minutes)
            week = market.instrument.sessions.of(day.weekday())
            expected[key] = sum(1 for m in starts if any(a < m + source_minutes and m < b for a, b in week))
        return expected[key]

    out: list[engine.Bar] = []
    dropped = 0
    last_day = max((d for d, _ in groups), default=None)
    for (day, slot), group in groups.items():
        if len(group) != wanted(day, slot):
            dropped += 1
            continue
        out.append(engine.Bar(group[0].time, group[0].open, max(b.high for b in group), min(b.low for b in group),
                              group[-1].close, min(b.spread for b in group)))  # fmt: skip
    if any(b.time <= a.time for a, b in itertools.pairwise(out)):
        raise MarketError("invalid_bars", "bars are not in time order")
    return out, {"method": AGGREGATION, "clock": market.rule, "source_minutes": source_minutes, "target_minutes": target_minutes,
                 "buckets": len(out), "dropped_incomplete": dropped, "last_server_day": None if last_day is None else last_day.isoformat()}  # fmt: skip


def utc(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=UTC)
