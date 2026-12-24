"""Deterministic XAUUSD entry signals from completed M1 bars, confirmed on completed M5 bars. Pure; no AI, no tuning.

The parameters are fixed constants of the protocol, chosen before any observation and never fitted to recorded prices.
Each signal names one strategy, one side and one completed M1 bar; its id is derived from exactly these, so the same thesis
can never become two positions, whatever is replayed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, Final, Protocol

from maq_api.scalping.config import INSTRUMENT, ScalpingConfig
from maq_api.scalping.risk import MIN_STOP_SPREADS, Candidate, Side, costs_in_price
from maq_api.services.stops import atr

SIGNALS: Final[dict[str, Any]] = {
    "engine": "techi-scalping-signals/1",
    "entry_timeframe": "M1", "confirmation_timeframe": "M5", "bars": "completed bars only",
    "breakout": "M1 close beyond the high (low) of the 20 bars before it, in the direction of the M5 trend, bar range at "
                "most 2.5 ATR",
    "pullback": "the previous M1 bar touched EMA20, this one closes back beyond EMA20 and beyond the previous bar, in the "
                "direction of the M5 trend",
    "reversion": "without an M5 trend, RSI14 of M1 comes back above 30 (below 70)",
    "trend": "M5 EMA20 against EMA50, at least 0.25 ATR(14) of M5 apart",
    "stop": "the larger of 1.5 ATR(14) of M1 and 5 spreads, never above 4 ATR",
    "target": "net reward/risk after costs of 1.2, or the configured minimum when higher",
}  # fmt: skip
#: Protocol 6 (OD-52). Chosen before it was tested; another value is another protocol.
SIGNALS_V2: Final[dict[str, Any]] = {
    **SIGNALS, "engine": "techi-scalping-signals/2",
    "trend": "M5 EMA9 against EMA21, at least 0.25 ATR(14) of M5 apart",
    "context": "breakout and pullback only when the close of the last completed M5 bar has moved to the signal's side since the close six "
               "bars (30 minutes, two M15 bars) before it; no move refuses both. A reversion has no such condition",
    "pullback": "the previous M1 bar contained EMA20 (its low at or below it, its high at or above it), this one closes back beyond EMA20 and "
                "beyond the previous bar, in the direction of the M5 trend",
    "level": "the price at which the signal is no longer true: the broken extreme (breakout), EMA20 of M1 at the signal's bar (pullback), the "
             "extreme of the signal's bar and the one before it (reversion)",
}  # fmt: skip
CONTEXT_BARS: Final = 6
MIN_M1: Final = 60
MIN_M5: Final = 60
LOOKBACK: Final = 20
TREND_ATR: Final = 0.25
STOP_ATR: Final = 1.5
MAX_STOP_ATR: Final = 4.0
MAX_BAR_ATR: Final = 2.5
TARGET_R: Final = 1.2


class Bar(Protocol):
    @property
    def time(self) -> datetime: ...
    @property
    def open(self) -> float: ...
    @property
    def high(self) -> float: ...
    @property
    def low(self) -> float: ...
    @property
    def close(self) -> float: ...


def ema(values: Sequence[float], period: int) -> float:
    """Seeded with the mean of the first ``period`` values."""
    value = sum(values[:period]) / period
    alpha = 2.0 / (period + 1)
    for x in values[period:]:
        value += alpha * (x - value)
    return value


def rsi(closes: Sequence[float], period: int = 14) -> float:
    """Wilder's RSI; 50 when nothing moved."""
    moves = [b - a for a, b in pairwise(closes)]
    up = sum(max(m, 0.0) for m in moves[:period]) / period
    down = sum(max(-m, 0.0) for m in moves[:period]) / period
    for m in moves[period:]:
        up = (up * (period - 1) + max(m, 0.0)) / period
        down = (down * (period - 1) + max(-m, 0.0)) / period
    return 50.0 if up + down == 0 else 100.0 * up / (up + down)


def signal_id(strategy: str, side: str, bar_time: datetime, rules: dict[str, Any] = SIGNALS) -> str:
    text = f"{rules['engine']}|{INSTRUMENT}|{strategy}|{side}|{bar_time.astimezone(UTC).isoformat()}"
    return hashlib.sha256(text.encode()).hexdigest()


def _rows(bars: Sequence[Bar]) -> list[dict[str, Any]]:
    return [{"high": b.high, "low": b.low, "close": b.close} for b in bars]


def trend(m5: Sequence[Bar], fast: int = 20, slow: int = 50) -> tuple[int, dict[str, float]] | None:
    """+1 / -1 / 0 of the M5 bars with its numbers, or None without enough bars."""
    width = atr(_rows(m5))
    if len(m5) < MIN_M5 or not width:
        return None
    closes = [b.close for b in m5]
    distance = ema(closes, fast) - ema(closes, slow)
    direction = 0 if abs(distance) < TREND_ATR * width else 1 if distance > 0 else -1
    return direction, {"m5_ema_distance": round(distance, 4), "m5_atr": round(width, 4),
                       "m15_change": round(closes[-1] - closes[-4], 3),
                       "h1_change": round(closes[-1] - closes[-13], 3)}  # fmt: skip


def evaluate(m1: Sequence[Bar], m5: Sequence[Bar], spread: float, value_per_price: float,
             config: ScalpingConfig, *, v2: bool = False) -> list[Candidate]:  # fmt: skip
    """Every signal of the newest completed M1 bar (usually none). ``v2``: the rules of ``SIGNALS_V2`` (protocol 6)."""
    width = atr(_rows(m1))
    context = trend(m5, 9, 21) if v2 else trend(m5)
    if len(m1) < MIN_M1 or not width or context is None:
        return []
    direction, facts = context
    closes = [b.close for b in m1]
    last, before = m1[-1], m1[-2]
    found: list[tuple[str, Side]] = []
    if direction and last.high - last.low <= MAX_BAR_ATR * width:
        window = m1[-LOOKBACK - 1 : -1]
        if direction > 0 and last.close > max(b.high for b in window):
            found.append(("breakout", "BUY"))
        if direction < 0 and last.close < min(b.low for b in window):
            found.append(("breakout", "SELL"))
        level, level_before = ema(closes, 20), ema(closes[:-1], 20)
        if direction > 0 and before.low <= level_before and last.close > max(level, before.high):
            found.append(("pullback", "BUY"))
        if direction < 0 and before.high >= level_before and last.close < min(level, before.low):
            found.append(("pullback", "SELL"))
        if v2:
            touched = before.low <= level_before <= before.high
            moved = direction * (m5[-1].close - m5[-1 - CONTEXT_BARS].close) > 0
            found = [f for f in found if moved and (touched or f[0] != "pullback")]
    if not direction:
        now, previous = rsi(closes), rsi(closes[:-1])
        if previous < 30 <= now:
            found.append(("reversion", "BUY"))
        if previous > 70 >= now:
            found.append(("reversion", "SELL"))
    stop = max(STOP_ATR * width, MIN_STOP_SPREADS * spread)
    if not found or stop > MAX_STOP_ATR * width:
        return []
    cost = costs_in_price(config, value_per_price)
    target = max(TARGET_R, config.min_reward_risk) * (stop + cost) + cost
    if not v2:
        return [Candidate(signal_id=signal_id(name, side, last.time), strategy=name, side=side, stop_distance=stop,
                          target_distance=target, atr=width, bar_time=last.time, facts=dict(facts))
                for name, side in found]  # fmt: skip
    window = m1[-LOOKBACK - 1 : -1]
    levels = {("breakout", "BUY"): max(b.high for b in window), ("breakout", "SELL"): min(b.low for b in window),
              ("pullback", "BUY"): ema(closes, 20), ("pullback", "SELL"): ema(closes, 20),
              ("reversion", "BUY"): min(last.low, before.low), ("reversion", "SELL"): max(last.high, before.high)}  # fmt: skip
    facts["m30_change"] = round(m5[-1].close - m5[-1 - CONTEXT_BARS].close, 3)
    return [Candidate(signal_id=signal_id(name, side, last.time, SIGNALS_V2), strategy=name, side=side, stop_distance=stop,
                      target_distance=target, atr=width, bar_time=last.time,
                      facts={**facts, "level": levels[name, side], "close": last.close})
            for name, side in found]  # fmt: skip
