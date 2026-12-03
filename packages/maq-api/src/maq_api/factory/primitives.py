"""``techi-strategy/2`` primitives (B3): pure, deterministic, point-in-time computations.

No I/O, no database, no broker, no market data. The research engine (``research_engine/engine.py``)
calls these for every element of a ``techi-strategy/2`` version; ``techi-strategy/1`` versions never
reach this module, so their results and digests do not change.

Point in time (closed bars only): the value of an indicator at bar ``t`` is computed from bars ``0..t``
(``0..t-1`` where the specification says ``exclude_current``); appending later bars never changes an
earlier value (``tests/test_factory_primitives.py`` checks it for every kind).

Clocks (``spec.Clock``):

* ``london`` / ``new_york``: DST-aware local time from the UTC instant (``zoneinfo`` Europe/London,
  America/New_York; the switches are those of ``ScalpTime.mqh``: EU last Sunday of March / October at
  01:00 UTC, US second Sunday of March / first Sunday of November at 02:00 local). A local time that
  does not exist (inside a spring-forward gap) resolves by PEP 495 ``fold=0``; no B3 time is in a gap.
* ``server``: the broker server clock by the dataset's recorded D-SF-9 rule (``factory.timezone``); an
  unknown or empty rule raises (a session-anchored run never guesses a clock).
* ``utc``.

Elements:

* ``session_open``: the ``source`` price of the bar whose open time is exactly ``at`` on the clock's
  local date of bar ``t``; None until that bar has occurred that day, and None all day when that bar is
  missing (a missing anchor is "missing", never replaced by a later bar).
* a higher ``timeframe`` (M15 / H1 on M5 or M15 decision bars): buckets aligned in UTC exactly as
  ``techi-aggregate/1`` (``timeframes.bucket_start``); a bucket counts only when COMPLETE (every decision
  bar of it present; a gap drops it, never fills or shortens it). The value at bar ``t`` is that of the
  last complete bucket whose last bar is at or before ``t`` (closed), so it never reads a later bar.
* ``filters.time_window``: open iff the instant's local time of day is in [start, end) of any window.
  The engine passes the ENTRY instant (the open of the fill bar t+1, as for its other entry filters).
* ``exits.at_time``: due at the first bar whose open is at or after the first ``time`` instant strictly
  after the entry instant; the exit fills at that bar's open (the same convention as ``max_bars``).
* ``bracket``: stop and target of a fill, the stop floor and cap (a trade outside them is SKIPPED,
  never resized). ``leg_anchors``: the HH / LL bar index of a since-extreme indicator (``once_per``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from maq_api.factory import indicators as ind
from maq_api.factory import timezone as tz
from maq_api.factory.spec import (
    PRICE_FIELDS,
    SINCE_KINDS,
    Exits,
    Indicator,
    LocalTime,
    TimeWindow,
)
from maq_api.factory.timeframes import bucket_start

Series = list[float | None]
ZONES: Final = {"london": "Europe/London", "new_york": "America/New_York"}
TIMEFRAME_MINUTES: Final = {"M5": 5, "M15": 15, "H1": 60}
#: float tolerance of the stop floor / cap comparisons (price units); 2.99 is below a 3.0 floor
EPSILON: Final = 1e-9


class PrimitiveError(ValueError):
    pass


# --------------------------------------------------------------------------- clocks
@lru_cache(maxsize=4)
def _zone(clock: str) -> ZoneInfo:
    try:
        return ZoneInfo(ZONES[clock])
    except ZoneInfoNotFoundError as error:  # fail closed: never a fixed-offset fallback
        raise PrimitiveError(f"no time-zone database entry for {ZONES[clock]}") from error


def _aware(utc: datetime) -> datetime:
    if utc.tzinfo is None or utc.utcoffset() is None:
        raise PrimitiveError("instants must be timezone-aware UTC")
    return utc


def local_time(clock: str, utc: datetime, timezone_rule: str) -> datetime:
    """The naive local wall-clock time of ``clock`` at the instant ``utc``."""
    utc = _aware(utc)
    if clock in ZONES:
        return utc.astimezone(_zone(clock)).replace(tzinfo=None)
    if clock == "server":
        if not timezone_rule:
            raise PrimitiveError("the server clock needs the dataset's recorded time-zone rule")
        return tz.to_server(timezone_rule, utc)
    if clock == "utc":
        return utc.astimezone(UTC).replace(tzinfo=None)
    raise PrimitiveError(f"unknown clock {clock!r}")


def to_utc(clock: str, local: datetime, timezone_rule: str) -> datetime:
    """The UTC instant of a naive local wall-clock time of ``clock``."""
    if local.tzinfo is not None:
        raise PrimitiveError("a local time is naive")
    if clock in ZONES:
        return local.replace(tzinfo=_zone(clock)).astimezone(UTC)
    if clock == "server":
        if not timezone_rule:
            raise PrimitiveError("the server clock needs the dataset's recorded time-zone rule")
        return tz.to_utc(timezone_rule, local)
    if clock == "utc":
        return local.replace(tzinfo=UTC)
    raise PrimitiveError(f"unknown clock {clock!r}")


def _hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def time_window_open(window: TimeWindow | Sequence[TimeWindow], utc: datetime,
                     timezone_rule: str) -> bool:  # fmt: skip
    """True iff the local time of day of ``utc`` lies in [start, end) of any of the windows."""
    windows = [window] if isinstance(window, TimeWindow) else list(window)
    for w in windows:
        now = local_time(w.clock, utc, timezone_rule).time()
        if _hhmm(w.start) <= now < _hhmm(w.end):
            return True
    return False


def next_local_instant(clock: str, hhmm: str, after_utc: datetime, timezone_rule: str) -> datetime:
    """The first instant strictly after ``after_utc`` at which ``clock`` shows ``hhmm``."""
    after_utc = _aware(after_utc)
    day: date = local_time(clock, after_utc, timezone_rule).date()
    at = _hhmm(hhmm)
    for k in range(3):
        instant = to_utc(clock, datetime.combine(day + timedelta(days=k), at), timezone_rule)
        if instant > after_utc:
            return instant
    raise PrimitiveError(f"no {hhmm} on the {clock} clock after {after_utc.isoformat()}")


def at_time_exit_due(exit_at: LocalTime, entry_utc: datetime, utc: datetime,
                     timezone_rule: str) -> bool:  # fmt: skip
    """True iff a position entered at ``entry_utc`` must exit at the open of the bar opening at ``utc``."""
    return _aware(utc) >= next_local_instant(exit_at.clock, exit_at.time, entry_utc, timezone_rule)


# --------------------------------------------------------------------------- indicators
def compute_indicator(spec_ind: Indicator, times_utc: Sequence[datetime],
                      prices: Mapping[str, Sequence[float]], values: Mapping[str, Sequence[float | None]],
                      timezone_rule: str, *, bar_minutes: int | None = None,
                      ready: Mapping[str, int] | None = None) -> tuple[Series, int]:  # fmt: skip
    """``(series aligned to the bars, the first index a signal may use)`` for one indicator.

    ``values`` holds the already computed indicators it reads (``source`` / ``subtrahend``);
    ``bar_minutes`` (the decision timeframe, ``engine.bar_step_minutes``) is REQUIRED for a higher
    ``timeframe``; ``ready`` (the first usable index of those indicators) makes the warm-up of a
    derived indicator exact (without it, the first index where the input is defined is used).
    Every ``techi-strategy/1`` kind gives exactly the series and warm-up of ``engine.compute_indicators``.
    """
    n_bars = len(times_utc)
    for field in PRICE_FIELDS:
        if len(prices[field]) != n_bars:
            raise PrimitiveError("prices and times of different lengths")
    if spec_ind.timeframe is not None:
        if bar_minutes is None:
            raise PrimitiveError(
                "a higher-timeframe indicator needs bar_minutes (the decision timeframe)"
            )
        return _higher_timeframe(spec_ind, times_utc, prices, bar_minutes)
    kind, n, src = spec_ind.kind, spec_ind.period, spec_ind.source

    def series(name: str) -> Sequence[float | None]:
        return prices[name] if name in PRICE_FIELDS else values[name]

    def ready_of(name: str) -> int:
        if name in PRICE_FIELDS:
            return 0
        if ready is not None and name in ready:
            return ready[name]
        return next((t for t, v in enumerate(values[name]) if v is not None), n_bars)

    if kind == "atr":
        return ind.atr(prices["high"], prices["low"], prices["close"], n), ind.ready_from("atr", n)
    if kind in SINCE_KINDS:
        fn = (
            ind.lowest_since_highest if kind == "lowest_since_highest" else ind.highest_since_lowest
        )
        out, _ = fn(prices["high"], prices["low"], n, spec_ind.exclude_current)
        return out, ind.ready_from(kind, n) + (1 if spec_ind.exclude_current else 0)
    if kind == "diff":
        assert spec_ind.subtrahend is not None
        out = ind.diff(series(src), series(spec_ind.subtrahend))
        return out, max(ready_of(src), ready_of(spec_ind.subtrahend))
    if kind == "session_open":
        assert spec_ind.clock is not None and spec_ind.at is not None
        return session_open(times_utc, prices[src], spec_ind.clock, spec_ind.at, timezone_rule), 0
    if src in PRICE_FIELDS:
        return _price_kind(kind, prices[src], n, spec_ind.exclude_current)
    if kind != "sma":  # the engine's v1 rule: only the SMA of a derived series
        raise PrimitiveError(f"{kind} of a derived series is not defined ({src})")
    return ind.sma_series(values[src], n), ready_of(src) + n - 1


def _price_kind(
    kind: str, data: Sequence[float], n: int, exclude_current: bool
) -> tuple[Series, int]:
    if kind == "ema":
        out = ind.ema(data, n)
    elif kind == "rsi":
        out = ind.rsi(data, n)
    elif kind == "sma":
        out = ind.sma_series(list(data), n)
    elif kind == "highest":
        out = ind.highest(data, n, exclude_current)
    elif kind == "lowest":
        out = ind.lowest(data, n, exclude_current)
    else:
        raise PrimitiveError(f"unknown indicator kind {kind!r}")
    return out, ind.ready_from(kind, n) + (1 if exclude_current else 0)


def session_open(times_utc: Sequence[datetime], data: Sequence[float], clock: str, at: str,
                 timezone_rule: str) -> Series:  # fmt: skip
    """The price of the bar opening at ``at`` (local) on the local day of each bar, from that bar on."""
    anchor_time = _hhmm(at)
    out: Series = [None] * len(times_utc)
    day: date | None = None
    value: float | None = None
    for t, utc in enumerate(times_utc):
        local = local_time(clock, utc, timezone_rule)
        if local.date() != day:
            day, value = local.date(), None
        if local.time() == anchor_time:
            value = data[t]
        out[t] = value
    return out


@dataclass(frozen=True)
class _Bucket:
    last: int  # index of the bucket's last decision bar (the bucket is closed at that bar's close)
    open: float
    high: float
    low: float
    close: float


def higher_timeframe_buckets(times_utc: Sequence[datetime], prices: Mapping[str, Sequence[float]],
                             bar_minutes: int, timeframe: str) -> list[_Bucket]:  # fmt: skip
    """The COMPLETE buckets of ``timeframe`` built from the decision bars (techi-aggregate/1 rules)."""
    minutes = TIMEFRAME_MINUTES[timeframe]
    if bar_minutes not in (5, 15) or minutes <= bar_minutes or minutes % bar_minutes:
        raise PrimitiveError(f"{timeframe} is not a higher timeframe of {bar_minutes}-minute bars")
    width = minutes // bar_minutes
    step = timedelta(minutes=bar_minutes)
    out: list[_Bucket] = []
    i, n = 0, len(times_utc)
    while i < n:
        start = bucket_start(_aware(times_utc[i]), minutes)
        j = i
        while j < n and bucket_start(times_utc[j], minutes) == start:
            if j > i and times_utc[j] - times_utc[j - 1] < step:
                raise PrimitiveError(
                    f"bar {j} is less than {bar_minutes} minutes after the previous bar"
                )
            if bucket_start(times_utc[j], bar_minutes) != times_utc[j]:
                raise PrimitiveError(f"bar {j} is not on the {bar_minutes}-minute grid")
            j += 1
        if j - i == width:  # complete: every decision bar of the bucket is present (never filled)
            out.append(_Bucket(last=j - 1, open=prices["open"][i], high=max(prices["high"][i:j]),
                               low=min(prices["low"][i:j]), close=prices["close"][j - 1]))  # fmt: skip
        i = j
    return out


def _higher_timeframe(spec_ind: Indicator, times_utc: Sequence[datetime],
                      prices: Mapping[str, Sequence[float]], bar_minutes: int) -> tuple[Series, int]:  # fmt: skip
    assert spec_ind.timeframe is not None
    buckets = higher_timeframe_buckets(times_utc, prices, bar_minutes, spec_ind.timeframe)
    htf = {
        "open": [b.open for b in buckets],
        "high": [b.high for b in buckets],
        "low": [b.low for b in buckets],
        "close": [b.close for b in buckets],
    }
    n = spec_ind.period
    if spec_ind.kind == "atr":
        hv, h_ready = ind.atr(htf["high"], htf["low"], htf["close"], n), ind.ready_from("atr", n)
    else:
        hv, h_ready = _price_kind(spec_ind.kind, htf[spec_ind.source], n, spec_ind.exclude_current)
    out: Series = [None] * len(times_utc)
    first = len(times_utc)
    k = -1  # the last complete bucket closed at or before bar t
    for t in range(len(times_utc)):
        while k + 1 < len(buckets) and buckets[k + 1].last <= t:
            k += 1
        if k >= 0:
            out[t] = hv[k]
            if k >= h_ready and first == len(times_utc):
                first = t
    return out, first


def leg_anchors(spec_ind: Indicator, prices: Mapping[str, Sequence[float]]) -> list[int | None]:
    """The anchor (HH / LL bar index) per bar of a since-extreme indicator: the key of ``once_per``
    (at most one entry of a side per anchor). None where the indicator has no value."""
    if spec_ind.kind not in SINCE_KINDS:
        raise PrimitiveError(
            "leg anchors exist for lowest_since_highest / highest_since_lowest only"
        )
    fn = (
        ind.lowest_since_highest
        if spec_ind.kind == "lowest_since_highest"
        else ind.highest_since_lowest
    )
    _, anchors = fn(prices["high"], prices["low"], spec_ind.period, spec_ind.exclude_current)
    return anchors


# --------------------------------------------------------------------------- stop and target
@dataclass(frozen=True)
class Bracket:
    stop: float
    target: float | None
    distance: float  # |fill - stop|, the 1 R of the trade


def bracket(exits: Exits, side: str, fill: float, *, atr: float, level: float | None = None,
            cap_reference: float | None = None) -> tuple[Bracket | None, str]:  # fmt: skip
    """The stop and target of a fill, or ``(None, reason)`` when the trade is skipped (never resized).

    Values are those of the SIGNAL bar: ``atr`` = ``exits.atr``; ``level`` = the side's
    ``exits.stop_level`` indicator; ``cap_reference`` = ``exits.max_stop_distance.of``.
    * ATR stop (v1 rule, unchanged): distance = stop_loss_atr x atr from the fill.
    * Level stop: stop = level -/+ stop_loss_atr x atr (below for a buy); distance = |fill - stop|,
      skipped when the fill is not beyond the stop (``stop_wrong_side``).
    * Floor / cap: a distance below ``min_stop_distance`` or above ``max_stop_distance`` skips.
    * Target: take_profit_atr x atr, or take_profit_r x distance, from the fill; or none.
    """
    if side not in ("buy", "sell"):
        raise PrimitiveError(f"unknown side {side!r}")
    sign = 1.0 if side == "buy" else -1.0
    if exits.stop_level is None:
        distance = exits.stop_loss_atr * atr
        stop = fill - distance if side == "buy" else fill + distance
    else:
        if level is None:
            return None, "stop_level_missing"
        stop = level - sign * exits.stop_loss_atr * atr
        distance = sign * (fill - stop)
        if distance <= 0:
            return None, "stop_wrong_side"
    if exits.min_stop_distance is not None and distance < exits.min_stop_distance - EPSILON:
        return None, "stop_below_floor"
    if exits.max_stop_distance is not None:
        if cap_reference is None:
            return None, "stop_cap_missing"
        if distance > exits.max_stop_distance.factor * cap_reference + EPSILON:
            return None, "stop_above_cap"
    target: float | None = None
    if exits.take_profit_atr is not None:
        target = fill + sign * exits.take_profit_atr * atr
    elif exits.take_profit_r is not None:
        target = fill + sign * exits.take_profit_r * distance
    return Bracket(stop=stop, target=target, distance=distance), "ok"
