"""A6 acquisition: one streaming pass over a partition's ticks: the quality report and the derived M1 bid bars.

Nothing is filled, dropped or guessed. Ticks out of order make the partition NOT derivable (no bars are written);
exact duplicates and repeated timestamps are counted; ticks outside the partition month are counted and excluded
from the bars. The spread report says whether the source spread VARIES: a constant ask-bid difference is a source
markup and never an observed spread (and never an execution cost of any broker account).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.research.jobs import PROTECTED_FROM

from .sources import SourceError, Tick

MAX_LISTED_GAPS: Final = 20
GAP_REPORTED: Final = timedelta(minutes=5)


@dataclass
class Bar:
    minute: datetime
    open: float
    high: float
    low: float
    close: float
    ticks: int
    min_spread_points: int


def assess(
    ticks: Iterable[Tick], *, start: datetime, end: datetime, point: float
) -> tuple[dict[str, Any], list[Bar]]:
    """``start``/``end``: the UTC interval of the source file's month [start, end). Returns (quality, bars)."""
    count = inside = outside = non_increasing = same_time = exact_dup = crossed = 0
    first: datetime | None = None
    last: datetime | None = None
    prev: Tick | None = None
    spreads: Counter[int] = Counter()
    gaps: list[tuple[datetime, timedelta]] = []
    bars: list[Bar] = []
    for tick in ticks:
        when, bid, ask = tick
        count += 1
        if when >= PROTECTED_FROM:
            raise SourceError(
                "holdout_refused", "a tick reaches the protected window: the partition is refused"
            )
        if prev is not None:
            if when < prev[0]:
                non_increasing += 1
            elif when == prev[0]:
                if tick == prev:
                    exact_dup += 1
                else:
                    same_time += 1
            elif (
                when - prev[0] > GAP_REPORTED
                and prev[0].weekday() < 5
                and when - prev[0] < timedelta(hours=48)
            ):
                gaps.append((prev[0], when - prev[0]))
        prev = tick
        first = when if first is None else first
        last = when
        if not ask >= bid > 0:
            crossed += 1
            continue
        spread = round((ask - bid) / point)
        spreads[spread] += 1
        if not start <= when < end:
            outside += 1
            continue
        inside += 1
        minute = when.replace(second=0, microsecond=0)
        if bars and bars[-1].minute == minute:
            b = bars[-1]
            b.high, b.low, b.close = max(b.high, bid), min(b.low, bid), bid
            b.ticks += 1
            b.min_spread_points = min(b.min_spread_points, spread)
        elif not bars or minute > bars[-1].minute:
            bars.append(Bar(minute, bid, bid, bid, bid, 1, spread))
    total = sum(spreads.values())

    def pct(q: float) -> int | None:
        if not total:
            return None
        target, seen = q * (total - 1), 0
        for value in sorted(spreads):
            seen += spreads[value]
            if seen > target:
                return value
        return max(spreads)

    p10, p50, p90 = pct(0.1), pct(0.5), pct(0.9)
    varies = p10 is not None and p10 != p90
    gaps.sort(key=lambda g: -g[1])
    derivable = non_increasing == 0 and crossed == 0 and inside > 0
    quality = {
        "ticks": count, "ticks_in_partition": inside, "outside_partition": outside,
        "first_utc": first.isoformat() if first else None, "last_utc": last.isoformat() if last else None,
        "non_increasing": non_increasing, "same_timestamp": same_time, "exact_duplicates": exact_dup,
        "ask_below_bid": crossed,
        "spread_points": {"p10": p10, "median": p50, "p90": p90, "min": min(spreads) if spreads else None,
                          "max": max(spreads) if spreads else None, "distinct": len(spreads),
                          "varies": varies,
                          "meaning": "observed source spread" if varies else
                          "CONSTANT from p10 to p90: a source markup, not an observed spread (never an execution cost)"},
        "weekday_gaps_over_5min": len(gaps),
        "largest_gaps": [{"after_utc": a.isoformat(), "minutes": round(d.total_seconds() / 60, 1)}
                         for a, d in gaps[:MAX_LISTED_GAPS]],
        "m1_bars": len(bars) if derivable else 0,
        "derivable": derivable,
        "ok": derivable and exact_dup == 0,
    }  # fmt: skip
    return quality, (bars if derivable else [])


def bar_file(bars: list[Bar], *, source: str, source_sha256: str, partition: str, symbol: str, clock: str,
             point: float, digits: int, spread_varies: bool, start: datetime, end: datetime) -> bytes:  # fmt: skip
    """The derived ``techi-thirdparty-bars/1`` file (UTC, bid OHLC, tick count, minimum source spread in points)."""
    if not bars:
        raise SourceError("not_derivable", "no bars: the partition's ticks are not derivable")
    fmt = "%Y.%m.%d %H:%M:%S"
    head = [
        f"# format={mt5_export.FORMAT_THIRD_PARTY}", f"# source={source}", "# source_kind=third_party",
        f"# source_sha256={source_sha256}", f"# partition={partition}", f"# symbol={symbol}",
        "# timeframe=PERIOD_M1", f"# digits={digits}", f"# point={point}", "# time_basis=utc_source_declared",
        f"# timezone_derivation=converted to UTC from the source clock: {clock}",
        "# price_basis=bid (from source ticks)",
        "# ask_basis=source ask " + ("(varies)" if spread_varies else "(constant markup: not an observed spread)"),
        "# spread_meaning=bar MINIMUM source ask-bid in points: never an execution cost",
        f"# requested_from={start.strftime(fmt)}", f"# requested_to={(end - timedelta(minutes=1)).strftime(fmt)}",
        f"# first_bar={bars[0].minute.strftime(fmt)}", f"# last_bar={bars[-1].minute.strftime(fmt)}",
        f"# rows={len(bars)}", "# exporter=maq_api.research.acquisition/1", ",".join(mt5_export.COLUMNS),
    ]  # fmt: skip
    rows = [f"{b.minute.strftime(fmt)},{b.open:.{digits}f},{b.high:.{digits}f},{b.low:.{digits}f},{b.close:.{digits}f},"
            f"{b.ticks},{b.min_spread_points},0,,,," for b in bars]  # fmt: skip
    return ("\n".join(head + rows) + "\n").encode("ascii")
