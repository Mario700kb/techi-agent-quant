"""Strategy Factory rules replayed beside COMEX order flow: the decisions ``comex_value`` judges (``techi-comex-replay/1``).

LAB, offline, on our own computer: imported by no live, research-worker or Learning module. It reuses the factory's own parts: the
strategy file, the registered M5 export and the signal rules of ``research.rule_screen``. Nothing is generated or optimised, and nothing
is stored. A run on real data is an execution like any other: approved first, and counted as a trial by the one who starts it.

What it says is narrow. A decision is a signal at its bar's close, priced at the open of the next bar and left at fixed horizons; the
strategy's own stop, target and position rules are NOT replayed. The question is only whether the signals the flow opposes are worse.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.factory import indicators
from maq_api.features import orderflow as of
from maq_api.intelligence import comex_value as cv
from maq_api.intelligence.scorecard import Decision, Vote
from maq_api.research import comex, rule_screen

SCHEMA: Final = "techi-comex-replay/1"
#: one-minute cells the flow is summed over: ONE window an engine, fixed before any result
WINDOW: Final[dict[str, int]] = {"scalping": 5, "intraday": 15}
ATR_PERIOD: Final = 14
MIN_COVERAGE: Final = 0.9  # below it the decisions with a flow figure are a selection, and no verdict is given
_SESSION: Final = timedelta(hours=26)
SpreadOf = Callable[[datetime], float]


def decisions(spec: Any, bars: rule_screen.Frame, prices: rule_screen.Frame, start: datetime, end: datetime, spread_of: SpreadOf,
              engine: str) -> list[Decision]:  # fmt: skip
    """The signals of ``spec`` on ``bars``, priced on ``prices`` (the finest registered bars, bid). While one is being judged (the
    longest horizon) no other is taken: the same move is not counted twice. A horizon without a bar at its end has no result."""
    horizons = cv.PROTOCOL["horizons_minutes"][engine]
    found = rule_screen.signals(spec, bars, rule_screen._Indicators(bars), start, end)
    atr = indicators.atr(bars.prices["high"], bars.prices["low"], bars.prices["close"], ATR_PERIOD)
    opens = dict(zip(prices.times, prices.prices["open"], strict=True))
    step, out, free = timedelta(minutes=bars.minutes), [], start
    for i, side in found.items():
        at, size = bars.times[i] + step, atr[i]
        if at < free or at not in opens or size is None or size <= 0:
            continue
        free = at + timedelta(minutes=max(horizons))
        exits: dict[int, tuple[float, float] | None] = {}
        for h in horizons:
            then = at + timedelta(minutes=h)
            exits[h] = (opens[then], opens[then] + spread_of(then)) if then in opens and then < end else None
        action = {"buy": "BUY", "sell": "SELL"}[side]
        out.append(Decision(f"{bars.timeframe}:{at.isoformat()}", at, opens[at], opens[at] + spread_of(at), float(size), {cv.SYSTEM: Vote("ok", action)}, exits))
    return out


def flow_sides(found: Sequence[Decision], minute_cells: Sequence[of.Cell], engine: str, delay: timedelta) -> dict[str, int]:
    """The side of the flow known at each decision; a decision without a figure is left out, never read as "no opinion"."""
    starts, out = [c.start for c in minute_cells], {}
    for d in found:
        near = minute_cells[bisect.bisect_left(starts, d.t0 - _SESSION) : bisect.bisect_left(starts, d.t0)]
        seen = of.view(near, d.t0, delay=delay, window=WINDOW[engine])
        if seen["status"] == "ok":
            out[d.run_id] = of.side(seen)
    return out


def evaluate(found: Sequence[Decision], minute_cells: Sequence[of.Cell], engine: str, *, source: str, start: datetime, end: datetime,
             authorization_ref: str | None = None, resamples: int = cv.PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:  # fmt: skip
    """``comex_value`` at the assumed delay and at twice it. A rule adds value only when both say so."""
    comex.check_window(start, end, source=source, authorization_ref=authorization_ref)
    if any(not start <= d.t0 < end for d in found) or any(not start <= c.start < end for c in minute_cells):
        raise comex.ComexClosed("a decision or a trade lies outside the declared window")
    runs: list[Mapping[str, Any]] = []
    coverage = []
    for delay in (comex.ASSUMED_DELAY, 2 * comex.ASSUMED_DELAY):
        sides = flow_sides(found, minute_cells, engine, delay)
        coverage.append(len(sides) / len(found) if found else 0.0)
        runs.append(cv.evaluate(cv.with_flow([d for d in found if d.run_id in sides], sides), engine, resamples=resamples))
    enough = min(coverage) >= MIN_COVERAGE
    verdicts = {}
    for name in runs[0]["tests"]:
        said = [r["tests"][name]["verdict"] for r in runs]
        verdicts[name] = "not_enough_coverage" if not enough else said[0] if said[0] == said[1] else "no_added_value_shown"
    return {"schema": SCHEMA, "engine": engine, "decisions": len(found), "coverage": [round(c, 4) for c in coverage], "window_cells": WINDOW[engine],
            "delays_seconds": [comex.ASSUMED_DELAY.total_seconds(), 2 * comex.ASSUMED_DELAY.total_seconds()], "verdicts": verdicts, "runs": runs,
            "restrictions": {"learning": False, "generator": False, "hosted_ai": False, "engine_change": False}}  # fmt: skip
