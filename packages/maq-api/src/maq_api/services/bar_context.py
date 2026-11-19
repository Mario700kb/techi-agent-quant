"""Fresher market context for the models and swing levels for the stop (F17-B2/B3, 2026-11-19).

The gateway returns completed bars only, so a model analysing M15 at 17:12 saw nothing after the
17:00 bar opened: on 2026-11-19 it missed a fall to a new low and the bounce that followed, and
sold into support. The snapshot now also carries:

* ``forming_bar``: the analysed timeframe's bar that has not closed yet, built from the completed
  M1 bars since it opened plus the live bid, labelled ``complete: false``. It is context only:
  ATR, the paper stop checks and ``rates`` keep using completed bars.
* ``recent_m5``: the last few completed M5 bars, when they are current.
* ``levels``: ATR(14), the recent and window high/low, and the nearest *intact* swing high above and
  swing low below the bid (the same levels the paper stop rule of F17-B3 uses).

Swing point: a bar whose high is at least the highs of the ``LEFT`` bars before it and above the
high of the next bar (the forming bar may be that next bar); mirrored for lows. A swing is intact
while no later bar (forming bar included) has traded beyond it.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.services.stops import atr

LEFT = 2
SWING_LOOKBACK = 20
RECENT_BARS = 12
RECENT_M5 = 6
MAX_FORMING_MINUTES = 240  # beyond H4 the M1 history needed is too long: no forming bar
M1_SLACK_MINUTES = 2  # the M1 bars must cover the forming bar's start and its last minutes

_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def timeframe_minutes(timeframe: str) -> int | None:
    return _MINUTES.get(timeframe.upper())


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _iso(when: datetime) -> str:
    return _aware(when).isoformat().replace("+00:00", "Z")


def forming_bar(last_completed: datetime | None, timeframe: str, m1_bars: Sequence[Any],
                bid: float, now: datetime) -> dict[str, Any] | None:  # fmt: skip
    """The bar after the last completed one, while it is still open; None when there is none.

    Its open time comes from the completed bars (last + one period), so the broker's own bar
    alignment is kept. M1 bars from its open onwards give open/high/low/volume; the live bid
    updates the high/low and is the close. Only data that exists at ``now`` is used (completed
    M1 bars and the current bid); the current, unfinished minute contributes the bid only.
    Two minutes into the bar or later, M1 bars that do not cover its start and its last minutes
    (old history) mean no forming bar rather than a misleading one.
    """
    minutes = timeframe_minutes(timeframe)
    if last_completed is None or minutes is None or minutes > MAX_FORMING_MINUTES:
        return None
    opened = _aware(last_completed) + timedelta(minutes=minutes)
    now = _aware(now)
    if not opened <= now < opened + timedelta(minutes=minutes):
        return None  # a gap (session break) or the bars are behind: nothing reliable to build
    end = min(opened + timedelta(minutes=minutes), now)
    # completed M1 bars only (closed by now): nothing after the analysis moment can enter
    inside = [b for b in m1_bars
              if opened <= _aware(b.time) and _aware(b.time) + timedelta(minutes=1) <= end]  # fmt: skip
    elapsed = now - opened
    if elapsed >= timedelta(minutes=M1_SLACK_MINUTES):
        # MT5 can serve old history after a quiet period: without M1 bars covering the start and
        # the last minutes, a bar built from the bid alone would hide the move. Leave it out.
        if (
            not inside
            or _aware(inside[0].time) > opened + timedelta(minutes=M1_SLACK_MINUTES)
            or _aware(inside[-1].time) < now - timedelta(minutes=M1_SLACK_MINUTES + 1)
        ):
            return None
    open_price = float(inside[0].open) if inside else float(bid)
    high = max([float(b.high) for b in inside] + [float(bid)])
    low = min([float(b.low) for b in inside] + [float(bid)])
    return {
        "time": _iso(opened),
        "open": open_price, "high": high, "low": low, "close": float(bid),
        "tick_volume": sum(float(b.tick_volume) for b in inside),
        "complete": False,
        "minutes_elapsed": round((now - opened).total_seconds() / 60, 1),
        "minutes_total": minutes,
        "built_from": f"{len(inside)} completed M1 bar(s) + the live bid",
        "note": "NOT closed yet: it can still change. Context only; rates holds the completed bars.",
    }  # fmt: skip


def recent_closed(
    bars: Sequence[Any], current: bool, count: int = RECENT_M5
) -> list[dict[str, Any]]:
    """The last ``count`` completed bars as plain dicts, or nothing when they are not current."""
    if not current:
        return []
    return [{"time": _iso(b.time), "open": b.open, "high": b.high, "low": b.low,
             "close": b.close, "tick_volume": b.tick_volume} for b in list(bars)[-count:]]  # fmt: skip


def _hl(bar: dict[str, Any]) -> tuple[float, float]:
    return float(bar["high"]), float(bar["low"])


def swings(bars: Sequence[dict[str, Any]], kind: str,
           lookback: int = SWING_LOOKBACK) -> list[dict[str, Any]]:  # fmt: skip
    """Intact swing highs (``kind="high"``) or lows within the last ``lookback`` bars.

    ``bars`` are oldest first; the last one may be the forming bar (it can confirm a swing and
    break one, but is never a swing itself). Newest swing first.
    """
    window = list(bars)[-(lookback + LEFT + 1) :]
    found: list[dict[str, Any]] = []
    for i in range(LEFT, len(window) - 1):
        high, low = _hl(window[i])
        left = window[i - LEFT : i]
        after = window[i + 1 :]
        if kind == "high":
            is_swing = all(high >= _hl(b)[0] for b in left) and high > _hl(window[i + 1])[0]
            intact = all(_hl(b)[0] <= high for b in after)
            price = high
        else:
            is_swing = all(low <= _hl(b)[1] for b in left) and low < _hl(window[i + 1])[1]
            intact = all(_hl(b)[1] >= low for b in after)
            price = low
        if is_swing and intact:
            found.append({"price": price, "time": window[i].get("time")})
    return list(reversed(found))


def nearest_level(bars: Sequence[dict[str, Any]], side: str, price: float,
                  lookback: int = SWING_LOOKBACK) -> dict[str, Any] | None:  # fmt: skip
    """The intact swing a stop must clear: for a SELL the nearest swing high above ``price``,
    for a BUY the nearest swing low below it."""
    if side == "SELL":
        above = [s for s in swings(bars, "high", lookback) if s["price"] > price]
        return min(above, key=lambda s: s["price"]) if above else None
    below = [s for s in swings(bars, "low", lookback) if s["price"] < price]
    return max(below, key=lambda s: s["price"]) if below else None


def levels(rates: Sequence[dict[str, Any]], forming: dict[str, Any] | None, bid: float,
           now: datetime) -> dict[str, Any]:  # fmt: skip
    """ATR and the price levels the models (and the stop rule) look at."""
    series = list(rates) + ([forming] if forming else [])
    recent = series[-(RECENT_BARS + (1 if forming else 0)) :]
    high, low = nearest_level(series, "SELL", bid), nearest_level(series, "BUY", bid)
    atr_value = atr(rates)
    return {
        "atr14": round(atr_value, 10) if atr_value is not None else None,
        "recent_high": max((_hl(b)[0] for b in recent), default=None),
        "recent_low": min((_hl(b)[1] for b in recent), default=None),
        "recent_bars": len(recent),
        # the whole window sent (completed bars + forming bar), not the whole trading day
        "window_high": max((_hl(b)[0] for b in series), default=None),
        "window_low": min((_hl(b)[1] for b in series), default=None),
        "window_start": series[0].get("time") if series else None,
        "window_bars": len(series),
        "swing_high_above": high,
        "swing_low_below": low,
        "definition": (f"swing = a bar whose high (low) is beyond the {LEFT} bars before it and "
                       "the next bar; intact = no later bar traded beyond it; searched in the "
                       f"last {SWING_LOOKBACK} bars, forming bar included. window = every bar sent."),
    }  # fmt: skip
