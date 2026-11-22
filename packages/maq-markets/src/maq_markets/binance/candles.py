"""Closed-candle bookkeeping: duplicates (T-BIN-04) and gaps (T-BIN-05).

Only closed candles are stored. A repeat of a closed candle with identical values is a no-op;
a repeat with different values keeps the first and is counted as a conflict (the caller records
a WARNING). Gaps between consecutive closed candles are reported so they can be backfilled, and
an unfillable gap makes analysis refuse (``no_data: gap``). No candle is ever synthesised.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from maq_markets.binance.models import Candle, interval_ms


@dataclass
class MergeResult:
    inserted: list[Candle] = field(default_factory=list)
    duplicates: int = 0
    conflicts: list[Candle] = field(default_factory=list)  # the rejected (second) versions
    forming: Candle | None = None  # the newest not-yet-closed candle, kept apart


def merge_closed(existing: Mapping[datetime, Candle], incoming: Iterable[Candle]) -> MergeResult:
    """Sort ``incoming`` into new closed candles, repeats, conflicts and the forming candle.

    ``existing`` maps open time -> stored closed candle; it is not modified.
    """
    result = MergeResult()
    seen: dict[datetime, Candle] = {}
    for candle in sorted(incoming, key=lambda c: c.open_time):
        if not candle.closed:
            if result.forming is None or candle.open_time >= result.forming.open_time:
                result.forming = candle
            continue
        first = existing.get(candle.open_time) or seen.get(candle.open_time)
        if first is None:
            seen[candle.open_time] = candle
            result.inserted.append(candle)
        elif first.same_values(candle):
            result.duplicates += 1
        else:
            result.conflicts.append(candle)
    return result


def find_gaps(open_times: Iterable[datetime], timeframe: str) -> list[tuple[datetime, datetime]]:
    """Missing ranges ``(first missing open, last missing open)`` between consecutive candles."""
    step = timedelta(milliseconds=interval_ms(timeframe))
    ordered = sorted(set(open_times))
    gaps: list[tuple[datetime, datetime]] = []
    for before, after in itertools.pairwise(ordered):
        if after - before > step:
            gaps.append((before + step, after - step))
    return gaps


def last_closed_open(now_ms: int, timeframe: str) -> int:
    """Open time (ms) of the newest candle that is closed at ``now_ms``."""
    period = interval_ms(timeframe)
    return (now_ms // period) * period - period
