"""WS-B1: the ``techi-strategy/3`` indicators (Python research engine only; pure, deterministic, no I/O).

Every function returns one value per bar (``None`` where the value is not defined yet) and is **point in time**: the
value at bar ``t`` is computed from bars ``0..t`` only, so appending later bars never changes an earlier value
(``test_ws_b1_indicators.py`` checks it for every kind). ``factory/indicators.py`` (the /1 and /2 formulas) is not
changed by this module. Part of the research engine identity (``research_engine.runner.INDICATOR_FILES``).

Formulas (n = ``period``; a window ``W_t`` = the source values of bars t-n+1..t, the current bar included):

* ``stdev`` (distance class): the POPULATION standard deviation of ``W_t``: m = sum(W_t)/n,
  sd = sqrt(sum((x - m)^2 for x in W_t)/n) (two passes per window, no running sums). First at t = n-1.
* ``bollinger`` (price class): mid = m (the window mean); upper = m + k x sd; lower = m - k x sd. First at t = n-1.
* ``zscore`` (unitless): (x_t - m) / sd; None when sd = 0 (a flat window has no z-score). First at t = n-1.
* ``plus_di`` / ``minus_di`` / ``adx`` (oscillator 0-100, Wilder): for t >= 1 up = H_t - H_t-1, down = L_t-1 - L_t;
  +DM = up if up > down and up > 0 else 0; -DM = down if down > up and down > 0 else 0; TR as ``indicators.true_range``.
  Wilder averages: the first at t = n is the simple mean of the values of bars 1..n, then
  A_t = (A_t-1 x (n-1) + x_t) / n (the RSI rule of C-02). +DI = 100 x A(+DM) / A(TR), -DI = 100 x A(-DM) / A(TR)
  (0 when A(TR) = 0); DX = 100 x |+DI - -DI| / (+DI + -DI) (0 when both are 0). ADX: the simple mean of DX at
  n..2n-1 (first at t = 2n-1), then Wilder's average of DX. Recursive like EMA / RSI, so the values depend on the
  loaded window: ``ready_from`` = 10 x n for +DI / -DI and 10 x n + n - 1 for ADX (the C-01 / C-02 warm-up factor).
* ``session_high`` / ``session_low`` (price class): the highest bid high / lowest bid low of the bars whose OPEN
  instant shows a local time in [start, end) on the clock (``primitives.local_time``: london / new_york DST-aware,
  server by the dataset's recorded D-SF-9 rule, utc), grouped by that local date. A session instance is COMPLETE at
  the close of bar t when its end instant (local ``end`` on its date, ``primitives.to_utc``) is at or before
  ``bar t open + bar length``. The value at bar t is that of the LATEST complete instance holding at least one bar
  (i.e. the previous session for every bar after it); None before the first one. Missing bars inside a window are
  simply absent (never filled); a window without any bar never becomes an instance; the instance the loaded data starts
  inside of (first loaded bar after its start) is truncated and never published.
* ``prev_day_high`` / ``prev_day_low`` (price class): the same rule with the whole local day of the clock as the
  window (complete at the next local midnight): the high / low of the last COMPLETED day.
* ``retest`` (flag 0 / 1): a state machine over one ``level`` instance (the level series is constant while an
  instance lasts; a new value or a None restarts it). Direction ``above``: armed -> broken when source_t > L_t;
  broken -> inside when source_t <= L_t; inside -> 1.0 (the re-break) when source_t > L_t, then broken again.
  ``below`` is the mirror (break: source_t < L_t, inside: source_t >= L_t). 0.0 at every other bar with a level, None
  where the level is undefined. The bar that breaks first never emits: a retest needs a return inside on a LATER
  closed bar.

Timeframes: band and directional kinds on any decision timeframe; clock windows and days on intraday bars only (M1,
M5, M15, M30, H1) with ``start`` / ``end`` on the bar grid (the specification validates it).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from maq_api.factory import indicators as ind

Series = list[float | None]
FORMAT: Final = "techi-strategy/3"
WARMUP_FACTOR: Final = ind.WARMUP_FACTOR


class IndicatorError(ValueError):
    pass


# --------------------------------------------------------------------------- rolling windows
def _windows(values: Sequence[float], n: int) -> list[tuple[float, float] | None]:
    """(mean, population standard deviation) per bar; two passes per window."""
    if n < 2:
        raise IndicatorError("n >= 2")
    out: list[tuple[float, float] | None] = [None] * len(values)
    for t in range(n - 1, len(values)):
        window = values[t - n + 1 : t + 1]
        mean = sum(window) / n
        variance = sum((x - mean) * (x - mean) for x in window) / n
        out[t] = (mean, math.sqrt(variance))
    return out


def stdev(values: Sequence[float], n: int) -> Series:
    return [None if w is None else w[1] for w in _windows(values, n)]


def bollinger(values: Sequence[float], n: int, band: str, k: float | None = None) -> Series:
    if band not in ("mid", "upper", "lower"):
        raise IndicatorError(f"unknown band {band!r}")
    if (band == "mid") != (k is None):
        raise IndicatorError("k is required by the upper / lower band and unused by mid")
    sign = {"mid": 0.0, "upper": 1.0, "lower": -1.0}[band]
    width = 0.0 if k is None else k
    return [None if w is None else w[0] + sign * width * w[1] for w in _windows(values, n)]


def zscore(values: Sequence[float], n: int) -> Series:
    out: Series = []
    for t, w in enumerate(_windows(values, n)):
        out.append(None if w is None or w[1] == 0.0 else (values[t] - w[0]) / w[1])
    return out


# --------------------------------------------------------------------------- Wilder directional movement
def directional(high: Sequence[float], low: Sequence[float], close: Sequence[float],
                n: int) -> tuple[Series, Series, Series]:  # fmt: skip
    """(+DI, -DI, ADX) per bar (module notes)."""
    if n < 1:
        raise IndicatorError("n >= 1")
    if not len(high) == len(low) == len(close):
        raise IndicatorError("series of different lengths")
    size = len(high)
    plus: Series = [None] * size
    minus: Series = [None] * size
    adx: Series = [None] * size
    if size <= n:
        return plus, minus, adx
    tr = ind.true_range(high, low, close)
    pdm: list[float] = [0.0] * size
    mdm: list[float] = [0.0] * size
    for t in range(1, size):
        up, down = high[t] - high[t - 1], low[t - 1] - low[t]
        pdm[t] = up if up > down and up > 0 else 0.0
        mdm[t] = down if down > up and down > 0 else 0.0
    a_tr = sum(float(tr[t] or 0.0) for t in range(1, n + 1)) / n
    a_p = sum(pdm[1 : n + 1]) / n
    a_m = sum(mdm[1 : n + 1]) / n
    dx: Series = [None] * size
    for t in range(n, size):
        if t > n:
            a_tr = (a_tr * (n - 1) + float(tr[t] or 0.0)) / n
            a_p = (a_p * (n - 1) + pdm[t]) / n
            a_m = (a_m * (n - 1) + mdm[t]) / n
        p = 100.0 * a_p / a_tr if a_tr > 0 else 0.0
        m = 100.0 * a_m / a_tr if a_tr > 0 else 0.0
        plus[t], minus[t] = p, m
        dx[t] = 100.0 * abs(p - m) / (p + m) if p + m > 0 else 0.0
    first = 2 * n - 1
    if size > first:
        current = sum(float(dx[t] or 0.0) for t in range(n, first + 1)) / n
        adx[first] = current
        for t in range(first + 1, size):
            current = (current * (n - 1) + float(dx[t] or 0.0)) / n
            adx[t] = current
    return plus, minus, adx


# --------------------------------------------------------------------------- completed clock periods
def _hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def _period_extremes(times_utc: Sequence[datetime], high: Sequence[float], low: Sequence[float], bar_minutes: int,
                     key_of: Callable[[datetime], date | None], start_of: Callable[[date], datetime],
                     end_of: Callable[[date], datetime]) -> tuple[Series, Series]:  # fmt: skip
    """(high, low) of the latest COMPLETE period at the close of each bar (module notes). A period the loaded data
    starts INSIDE of (its first bar is the first loaded bar and opens after the period's start) is truncated and never
    published: its range is unknown."""
    size = len(times_utc)
    out_hi: Series = [None] * size
    out_lo: Series = [None] * size
    step = timedelta(minutes=bar_minutes)
    current: list[Any] | None = None  # [key, end_utc, high, low, truncated]
    done: tuple[float, float] | None = None

    def finish(period: list[Any]) -> tuple[float, float] | None:
        return done if period[4] else (period[2], period[3])

    for t in range(size):
        key = key_of(times_utc[t])
        if key is not None:
            if (
                current is not None and current[0] != key
            ):  # a later period started: the earlier one is over
                done, current = finish(current), None
            if current is None:
                truncated = t == 0 and start_of(key) < times_utc[0]
                current = [key, end_of(key), high[t], low[t], truncated]
            else:
                current[2], current[3] = max(current[2], high[t]), min(current[3], low[t])
        if current is not None and current[1] <= times_utc[t] + step:
            done, current = finish(current), None
        if done is not None:
            out_hi[t], out_lo[t] = done
    return out_hi, out_lo


def session_extremes(times_utc: Sequence[datetime], high: Sequence[float], low: Sequence[float], clock: str,
                     start: str, end: str, timezone_rule: str, bar_minutes: int) -> tuple[Series, Series]:  # fmt: skip
    from maq_api.factory import primitives

    lo_t, hi_t = _hhmm(start), _hhmm(end)
    if lo_t >= hi_t:
        raise IndicatorError("start < end (no wrap past midnight)")

    def key_of(utc: datetime) -> date | None:
        local = primitives.local_time(clock, utc, timezone_rule)
        return local.date() if lo_t <= local.time() < hi_t else None

    def start_of(day: date) -> datetime:
        return primitives.to_utc(clock, datetime.combine(day, lo_t), timezone_rule)

    def end_of(day: date) -> datetime:
        return primitives.to_utc(clock, datetime.combine(day, hi_t), timezone_rule)

    return _period_extremes(times_utc, high, low, bar_minutes, key_of, start_of, end_of)


def day_extremes(times_utc: Sequence[datetime], high: Sequence[float], low: Sequence[float], clock: str,
                 timezone_rule: str, bar_minutes: int) -> tuple[Series, Series]:  # fmt: skip
    from maq_api.factory import primitives

    def key_of(utc: datetime) -> date | None:
        return primitives.local_time(clock, utc, timezone_rule).date()

    def start_of(day: date) -> datetime:
        return primitives.to_utc(clock, datetime.combine(day, time(0, 0)), timezone_rule)

    def end_of(day: date) -> datetime:
        return primitives.to_utc(
            clock, datetime.combine(day + timedelta(days=1), time(0, 0)), timezone_rule
        )

    return _period_extremes(times_utc, high, low, bar_minutes, key_of, start_of, end_of)


# --------------------------------------------------------------------------- retest
def retest(source: Sequence[float], level: Sequence[float | None], direction: str) -> Series:
    if direction not in ("above", "below"):
        raise IndicatorError(f"unknown direction {direction!r}")
    if len(source) != len(level):
        raise IndicatorError("series of different lengths")
    sign = 1.0 if direction == "above" else -1.0
    out: Series = [None] * len(source)
    state = "armed"
    previous: float | None = None
    for t, lv in enumerate(level):
        if lv is None:
            previous, state = None, "armed"
            continue
        if previous is None or lv != previous:
            state = "armed"
        previous = lv
        beyond = sign * (source[t] - lv) > 0
        emitted = 0.0
        if state == "armed" and beyond:
            state = "broken"
        elif state == "broken" and not beyond:
            state = "inside"
        elif state == "inside" and beyond:
            emitted, state = 1.0, "broken"
        out[t] = emitted
    return out


# --------------------------------------------------------------------------- the engine entry point
def ready_from(kind: str, n: int) -> int:
    """The first bar index at which a signal may use the indicator."""
    if kind in ("stdev", "bollinger", "zscore"):
        return n - 1
    if kind in ("plus_di", "minus_di"):
        return WARMUP_FACTOR * n
    if kind == "adx":
        return WARMUP_FACTOR * n + n - 1
    return 0  # clock periods and retest: None until they exist


def compute(spec_ind: Any, times_utc: Sequence[datetime], prices: Mapping[str, Sequence[float]],
            values: Mapping[str, Sequence[float | None]], timezone_rule: str,
            bar_minutes: int) -> tuple[Series, int]:  # fmt: skip
    """``(series aligned to the bars, the first index a signal may use)`` of one ``techi-strategy/3`` indicator.
    ``values`` holds the indicators it reads (``retest``: its ``level``, computed before)."""
    kind, n = spec_ind.kind, spec_ind.period
    if kind in ("stdev", "bollinger", "zscore"):
        data = prices[spec_ind.source]
        if kind == "stdev":
            return stdev(data, n), ready_from(kind, n)
        if kind == "zscore":
            return zscore(data, n), ready_from(kind, n)
        return bollinger(data, n, spec_ind.band, spec_ind.k), ready_from(kind, n)
    if kind in ("plus_di", "minus_di", "adx"):
        plus, minus, adx = directional(prices["high"], prices["low"], prices["close"], n)
        return {"plus_di": plus, "minus_di": minus, "adx": adx}[kind], ready_from(kind, n)
    if kind in ("session_high", "session_low"):
        hi, lo = session_extremes(times_utc, prices["high"], prices["low"], spec_ind.clock, spec_ind.start,
                                  spec_ind.end, timezone_rule, bar_minutes)  # fmt: skip
        return (hi if kind == "session_high" else lo), 0
    if kind in ("prev_day_high", "prev_day_low"):
        hi, lo = day_extremes(
            times_utc, prices["high"], prices["low"], spec_ind.clock, timezone_rule, bar_minutes
        )
        return (hi if kind == "prev_day_high" else lo), 0
    if kind == "retest":
        return retest(prices[spec_ind.source], list(values[spec_ind.level]), spec_ind.direction), 0
    raise IndicatorError(f"not a {FORMAT} indicator kind: {kind!r}")
