"""Strategy Factory SF-2: the canonical indicators of ``techi-strategy/1`` (SF-XAU-M5-MOM-001 v0.2).

Every function returns one value per bar (``None`` where the value is not defined yet) and is
**point in time**: the value at bar ``t`` is computed from bars ``0..t`` only, so appending
future bars never changes an earlier value (``tests/test_factory_indicators.py`` checks it).
The formulas are the ones decided in C-01..C-05 of v0.2; equality with MT5 iMA / iRSI / iATR is
**verified** on an MT5 export (evidence), never assumed.

* EMA_n (C-01): alpha = 2/(n+1); seed = SMA of the first n values of the loaded window, placed at
  its n-th bar; then E_t = alpha*x_t + (1-alpha)*E_t-1. ``ready_from`` = 10*n bars of warm-up.
* RSI_n (C-02, Wilder): d_t = x_t - x_t-1; the first averages are the simple means of the first
  n gains and losses (at bar n); then avg = (avg_prev*(n-1) + value)/n; RSI = 100 - 100/(1+RS);
  avg_loss = 0 gives 100, both averages 0 give 50.
* ATR_n (C-03): TR_t = max(H_t - L_t, |H_t - C_t-1|, |L_t - C_t-1|) from bar 1; ATR_n(t) = the
  simple mean of TR over t-n+1..t (first at bar n). Not assumed equal to MT5 iATR.
* SMA_n of a series (C-04): the mean of its last n values, all defined, the current one included.
* highest / lowest of n (C-05): over t-n+1..t, or t-n..t-1 with ``exclude_current``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

Series = list[float | None]
WARMUP_FACTOR = 10  # C-01 / C-02: no signal before 10 x n bars of the loaded window


def ema(values: Sequence[float], n: int) -> Series:
    if n < 1:
        raise ValueError("n >= 1")
    out: Series = [None] * len(values)
    if len(values) < n:
        return out
    alpha = 2.0 / (n + 1.0)
    current = sum(values[:n]) / n
    out[n - 1] = current
    for t in range(n, len(values)):
        current = alpha * values[t] + (1.0 - alpha) * current
        out[t] = current
    return out


def rsi(values: Sequence[float], n: int) -> Series:
    if n < 1:
        raise ValueError("n >= 1")
    out: Series = [None] * len(values)
    if len(values) <= n:
        return out
    gains = [max(values[t] - values[t - 1], 0.0) for t in range(1, n + 1)]
    losses = [max(values[t - 1] - values[t], 0.0) for t in range(1, n + 1)]
    avg_gain, avg_loss = sum(gains) / n, sum(losses) / n
    out[n] = _rsi(avg_gain, avg_loss)
    for t in range(n + 1, len(values)):
        change = values[t] - values[t - 1]
        avg_gain = (avg_gain * (n - 1) + max(change, 0.0)) / n
        avg_loss = (avg_loss * (n - 1) + max(-change, 0.0)) / n
        out[t] = _rsi(avg_gain, avg_loss)
    return out


def _rsi(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0.0:
        return 50.0 if avg_gain == 0.0 else 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def true_range(high: Sequence[float], low: Sequence[float], close: Sequence[float]) -> Series:
    _same_length(high, low, close)
    out: Series = [None] * len(high)
    for t in range(1, len(high)):
        prev = close[t - 1]
        out[t] = max(high[t] - low[t], abs(high[t] - prev), abs(low[t] - prev))
    return out


def atr(high: Sequence[float], low: Sequence[float], close: Sequence[float], n: int) -> Series:
    return sma_series(true_range(high, low, close), n)


def sma_series(values: Sequence[float | None], n: int) -> Series:
    """The mean of the last n values ending at t; None unless all n are defined."""
    if n < 1:
        raise ValueError("n >= 1")
    out: Series = [None] * len(values)
    window_sum, defined = 0.0, 0
    for t, value in enumerate(values):
        if value is not None:
            window_sum += value
            defined += 1
        if t >= n:
            old = values[t - n]
            if old is not None:
                window_sum -= old
                defined -= 1
        if t >= n - 1 and defined == n:
            out[t] = window_sum / n
    return out


def highest(values: Sequence[float], n: int, exclude_current: bool = False) -> Series:
    return _extreme(values, n, exclude_current, max)


def lowest(values: Sequence[float], n: int, exclude_current: bool = False) -> Series:
    return _extreme(values, n, exclude_current, min)


def _extreme(values: Sequence[float], n: int, exclude_current: bool,
             pick: Callable[[Sequence[float]], float]) -> Series:  # fmt: skip
    if n < 1:
        raise ValueError("n >= 1")
    out: Series = [None] * len(values)
    shift = 1 if exclude_current else 0
    for t in range(len(values)):
        end = t - shift  # inclusive
        start = end - n + 1
        if start >= 0:
            out[t] = pick(values[start : end + 1])
    return out


def ready_from(kind: str, n: int) -> int:
    """The first bar index at which a signal may use the indicator (warm-up of C-01 / C-02)."""
    if kind in ("ema", "rsi"):
        return WARMUP_FACTOR * n - 1 if kind == "ema" else WARMUP_FACTOR * n
    if kind == "atr":
        return n
    return n - 1


def _same_length(*series: Sequence[float]) -> None:
    if len({len(s) for s in series}) != 1:
        raise ValueError("series of different lengths")
