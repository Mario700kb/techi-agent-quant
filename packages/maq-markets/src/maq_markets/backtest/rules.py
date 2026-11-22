"""The pre-declared rule family (crypto plan phase 1, declared on 2026-11-22 before any test).

Every rule answers one question per closed daily candle: should the book be long tomorrow?
Inputs are closed candles up to and including day ``t``; the trade happens at the open of
``t + 1`` (the engine enforces that). Twelve variants, fixed in advance:

* ``sma_N``: long while the close is above the N-day simple moving average (N = 20, 50, 100, 200);
* ``cross_F_S``: long while SMA(F) is above SMA(S) ((20, 50) and (50, 200));
* ``donchian_N``: enter when the close breaks above the highest high of the previous N days,
  leave when it closes below the middle of that channel (N = 10, 20, 50);
* ``tsmom_L``: long while the L-day return is positive (L = 10, 30, 90).

Nothing here is tuned on the results: the list is the hypothesis, and every variant is reported.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from maq_markets.backtest.engine import Bar


@dataclass(frozen=True)
class Rule:
    name: str
    family: str
    lookback: int  # candles needed before the first decision
    desired: Callable[[Sequence[Bar], int, bool], bool | None]
    """``desired(bars, t, long_now)``: long after day t? None: not enough history yet."""


def _sma(bars: Sequence[Bar], t: int, n: int) -> float | None:
    if t + 1 < n:
        return None
    return sum(b.close for b in bars[t + 1 - n : t + 1]) / n


def sma_rule(n: int) -> Rule:
    def desired(bars: Sequence[Bar], t: int, _: bool) -> bool | None:
        average = _sma(bars, t, n)
        return None if average is None else bars[t].close > average

    return Rule(f"sma_{n}", "sma", n, desired)


def cross_rule(fast: int, slow: int) -> Rule:
    def desired(bars: Sequence[Bar], t: int, _: bool) -> bool | None:
        f, s = _sma(bars, t, fast), _sma(bars, t, slow)
        return None if f is None or s is None else f > s

    return Rule(f"cross_{fast}_{slow}", "cross", slow, desired)


def donchian_rule(n: int) -> Rule:
    def desired(bars: Sequence[Bar], t: int, long_now: bool) -> bool | None:
        if t < n:
            return None
        window = bars[t - n : t]  # the previous N days, not today
        high, low = max(b.high for b in window), min(b.low for b in window)
        close = bars[t].close
        if not long_now:
            return close > high
        return close >= (high + low) / 2

    return Rule(f"donchian_{n}", "donchian", n + 1, desired)


def tsmom_rule(lookback: int) -> Rule:
    def desired(bars: Sequence[Bar], t: int, _: bool) -> bool | None:
        if t < lookback:
            return None
        return bars[t].close > bars[t - lookback].close

    return Rule(f"tsmom_{lookback}", "tsmom", lookback + 1, desired)


RULES: tuple[Rule, ...] = (
    sma_rule(20), sma_rule(50), sma_rule(100), sma_rule(200),
    cross_rule(20, 50), cross_rule(50, 200),
    donchian_rule(10), donchian_rule(20), donchian_rule(50),
    tsmom_rule(10), tsmom_rule(30), tsmom_rule(90),
)  # fmt: skip
