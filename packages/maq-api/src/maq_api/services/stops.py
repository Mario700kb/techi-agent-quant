"""Stop-loss units and the minimum stop distance (operator decision 2026-11-18).

The prompt never said what a "pip" is, so models read ``stop_loss_pips`` differently: for XAUUSD
one run meant 1300 pips = 13.00 and another 120 pips = 1.20 (likely 12.00 with a 0.10 pip). The
analysis snapshot now states the unit (``stop_units``), and a stop closer than
``max(5 x spread, 0.5 x ATR(14))`` of the analysed timeframe opens no position.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

ATR_PERIOD = 14
MIN_SPREAD_MULTIPLE = 5.0
MIN_ATR_FRACTION = 0.5


def pip_size(digits: int, point: float) -> float:
    """The legacy convention (risk/position_sizer.py): 10 points on 3/5-digit symbols."""
    return point * 10 if digits in (3, 5) else point


def atr(rates: Sequence[dict[str, Any]], period: int = ATR_PERIOD) -> float | None:
    """Wilder-free simple ATR: the mean true range of the last ``period`` bars."""
    bars = [r for r in rates if all(k in r for k in ("high", "low", "close"))]
    if len(bars) < period + 1:
        return None
    ranges = []
    for previous, bar in zip(bars[-period - 1 : -1], bars[-period:], strict=True):
        high, low, prev_close = float(bar["high"]), float(bar["low"]), float(previous["close"])
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    return sum(ranges) / len(ranges)


def minimum_distance(spread: float, atr_value: float | None) -> float:
    """The closest a stop may sit to the entry, in price."""
    floor = MIN_SPREAD_MULTIPLE * max(spread, 0.0)
    if atr_value is not None and atr_value > 0:
        floor = max(floor, MIN_ATR_FRACTION * atr_value)
    return floor


def stop_units(digits: int, point: float, bid: float, ask: float,
               rates: Sequence[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    """What the models need to state stops in the right unit (added to the analysis snapshot)."""
    pip = pip_size(digits, point)
    spread = max(ask - bid, 0.0)
    atr_value = atr(rates)
    minimum = minimum_distance(spread, atr_value)
    example = round(atr_value / pip) if atr_value else 100
    return {
        "pip_size": pip,
        "definition": (f"1 pip = {pip:g} in price for this symbol. stop_loss_pips and "
                       f"take_profit_pips count these pips: {example} pips = {example * pip:g} in "
                       "price. Do not use any other pip convention."),
        "spread_price": round(spread, 10),
        "spread_pips": round(spread / pip, 1),
        "atr14_price": round(atr_value, 10) if atr_value is not None else None,
        "atr14_pips": round(atr_value / pip, 1) if atr_value is not None else None,
        "minimum_stop_loss_pips": math.ceil(minimum / pip) if pip else None,
        "minimum_rule": "a stop closer than max(5 x spread, 0.5 x ATR(14)) is not traded",
    }  # fmt: skip
