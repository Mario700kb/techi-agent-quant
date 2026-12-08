"""Strategy Factory P3 (v03.4.5): M15 / H1 bars DERIVED from verified M5 bars (``techi-aggregate/1``).

Pure and deterministic (no I/O, no database, no broker; importable on the server image). The output
is research data computed from the registered M5 export: it is **not** broker-verified M15 / H1 data
(no MT5 M15/H1 export, no MT5 indicator parity, no bid-basis evidence of those timeframes). The
provenance of every aggregation says so (``broker_verified: false``).

Rules (docs/phase-3/SF_MTF_MULTI_TIMEFRAME.md):

* Buckets are aligned to the timeframe in UTC: H1 at :00, M15 at :00 / :15 / :30 / :45 (the bucket of
  an M5 bar is its UTC open time floored to the timeframe). Every recorded server rule
  (``fixed_±HH``, ``gmt2_gmt3_us_dst`` / ``eu_dst``) is a whole-hour offset, so the same buckets are
  aligned on the broker server clock too, in winter and in summer (checked per bucket). A DST switch
  only moves the server-clock DAY boundary by one hour; it never cuts an M15 / H1 bucket.
* A bucket is emitted only when it is COMPLETE: every constituent M5 bar is present (3 for M15, 12
  for H1). A bucket with a missing bar (a market closure, the daily break, a data gap) is dropped and
  counted in the gap report; it is never filled, interpolated or shortened.
* A caller-given boundary is never crossed: with ``end`` only the M5 bars ``[0, end)`` are read
  (the bar at ``end`` is looked at for its TIME only, to tell a straddling bucket from a gap), and a
  bucket that would contain bars on both sides of ``end``, or that contains a boundary instant of
  ``boundaries_utc`` strictly inside it, is dropped (``dropped_boundary``).
* OHLC: first open, max high, min low, last close (bid prices, as the M5 bars).
* Spread: the M5 column is the broker-reported bar spread (techi-bar-spread/2; its minimum equivalence is verified
  only for the IC 2024-25 sample), never an execution cost. The bucket keeps
  ``spread_points`` = the minimum of its M5 minimums (the same meaning: the bucket's minimum spread)
  and ``spread_points_max_of_minimums`` (a conservative companion). Execution costs still come from
  the frozen spread profile (``engine.SpreadModel``), never from either column.
* ``techi-aggregate/2`` (WA-1 design R, AQ #29; selected only by a research job's ``gap_policy``
  ``source_minutes/1``): the complete buckets are exactly those of ``techi-aggregate/1`` (same fields,
  same ``bars_sha256`` on data without an incomplete bucket); an incomplete bucket (a constituent M5 bar
  missing, a market closure excluded) is emitted as a PARTIAL bucket (``partial=True``, the OHLC of the
  M5 bars present, ``source_bars`` < the bucket width, ``source_times`` = their open times), never filled
  or interpolated. A partial bucket is never a signal bar: the research engine reads it for the exits of
  an open position only (on its M5 bars). Boundary drops are unchanged. The provenance adds
  ``partial_buckets``, ``aggregation_dropped_minutes`` (the minutes of PRESENT M5 bars a complete-only
  method would discard; reported, never gated) and ``source_gap_minutes`` (the grid minutes missing
  inside partial buckets; the gap rule itself measures open-market minutes on the M5 timeline in the
  engine). The trailing incomplete bucket of the data (no later bar) stays dropped, as in /1.
  ``techi-aggregate/1`` stays intact and selectable for replay.
* Tick volume: omitted by ``techi-aggregate/1`` (its pinned provenance text says the parsed export keeps
  none, which was true when the method was fixed; ``Export.tick_volume`` exists since the native-parity
  tooling, which sums it itself and never through this method).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz

METHOD = "techi-aggregate/1"
#: WA-1 design R (AQ #29): complete buckets as /1 plus PARTIAL buckets (exits only; never a signal bar)
METHOD_V2 = "techi-aggregate/2"
METHODS = (METHOD, METHOD_V2)
SOURCE_TIMEFRAME = "M5"
SOURCE_MINUTES = 5
TARGET_MINUTES = {"M15": 15, "H1": 60}
GAP_EXAMPLES = 20  # the first dropped buckets listed by time (all of them are counted)
LABEL = "derived_from_m5_not_broker_verified"
NOT_CLAIMED = (
    "Not broker-verified M15/H1 data: derived from the M5 export by techi-aggregate/1. No MT5 M15/H1 "
    "export, MT5 indicator parity (C-01..C-03) or bid-basis evidence (C-07) exists for these timeframes."
)
NOT_CLAIMED_V2 = (
    "Not broker-verified M15/H1 data: derived from the M5 export by techi-aggregate/2 (complete buckets as "
    "techi-aggregate/1, plus partial buckets of the M5 bars present, read for exits only). No MT5 M15/H1 "
    "export, MT5 indicator parity (C-01..C-03) or bid-basis evidence (C-07) exists for these timeframes."
)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class AggregationError(ValueError):
    pass


@dataclass(frozen=True)
class SourceBar:
    """One verified M5 bar in UTC (the open time), bid OHLC and the broker-reported bar spread (points)."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    spread_points: int


@dataclass(frozen=True)
class AggBar:
    """A derived bucket. ``time`` = the bucket's UTC open time. ``techi-aggregate/1`` emits complete buckets only;
    ``techi-aggregate/2`` also emits partial ones (``partial=True``, ``source_times`` = the open times of the M5
    bars present; a complete bucket's M5 times are implied: ``time`` + 5 x k)."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    spread_points: int  # min of the M5 minimums (the bucket's minimum spread)
    spread_points_max_of_minimums: int  # conservative companion (not an execution cost)
    source_first: int  # index of the first constituent M5 bar
    source_bars: (
        int  # minutes // 5 for a complete bucket; fewer for a partial one (techi-aggregate/2)
    )
    partial: bool = False
    source_times: tuple[datetime, ...] = ()  # partial buckets only (techi-aggregate/2)


@dataclass(frozen=True)
class Aggregation:
    target: str
    minutes: int
    bars: list[AggBar]
    provenance: dict[str, Any]


def minutes_of(timeframe: str) -> int:
    """Bar length in minutes of ``M5`` / ``M15`` / ``H1`` (the research-supported timeframes)."""
    if timeframe == SOURCE_TIMEFRAME:
        return SOURCE_MINUTES
    if timeframe not in TARGET_MINUTES:
        raise AggregationError(f"unsupported timeframe {timeframe!r} (M5, M15 or H1)")
    return TARGET_MINUTES[timeframe]


def source_bars(export: mt5_export.Export, rule: str) -> list[SourceBar]:
    """The export's M5 bars in UTC by the recorded rule (= ``backtest.load_bars`` /
    ``market_research.load_bars``, spread column kept in points)."""
    if export.timeframe_minutes != SOURCE_MINUTES:
        raise AggregationError(f"the source must be an M5 export, not {export.meta['timeframe']}")
    out: list[SourceBar] = []
    for i, t in enumerate(export.time):
        utc = tz.to_utc(rule, t)
        if out and utc <= out[-1].time:
            raise AggregationError(
                f"bar {i} ({t}) is not after the previous bar in UTC under {rule}"
            )
        out.append(SourceBar(utc, export.open[i], export.high[i], export.low[i], export.close[i],
                             export.spread_points[i]))  # fmt: skip
    return out


def bucket_start(utc: datetime, minutes: int) -> datetime:
    """The UTC open time of the bucket that holds ``utc`` (floored to ``minutes`` since the epoch)."""
    if utc.tzinfo is None:
        raise AggregationError("bar times must be timezone-aware UTC")
    seconds = int((utc - _EPOCH).total_seconds())
    return _EPOCH + timedelta(seconds=seconds - seconds % (minutes * 60))


def _check_source(bars: Sequence[SourceBar], end: int) -> None:
    step = timedelta(minutes=SOURCE_MINUTES)
    for i in range(end):
        t = bars[i].time
        if t.tzinfo is None or t.utcoffset() != timedelta(0):
            raise AggregationError(f"source bar {i} is not a UTC time")
        if t.second or t.microsecond or t.minute % SOURCE_MINUTES:
            raise AggregationError(f"source bar {i} ({t.isoformat()}) is not on the M5 grid")
        if i and t - bars[i - 1].time < step:
            raise AggregationError(f"source bar {i} is not at least 5 minutes after the previous")


def _whole_hour_offset(rule: str, utc: datetime) -> bool:
    return tz.offset(rule, utc) % timedelta(hours=1) == timedelta(0)


def bars_sha256(bars: Sequence[AggBar]) -> str:
    """The identity of an aggregated series (canonical JSON of every field). A complete bucket's row is the
    ``techi-aggregate/1`` row; a partial bucket's row appends ``"partial"`` and its M5 times."""
    rows: list[list[Any]] = []
    for b in bars:
        row: list[Any] = [b.time.isoformat(), b.open, b.high, b.low, b.close, b.spread_points,
                          b.spread_points_max_of_minimums, b.source_first, b.source_bars]  # fmt: skip
        if b.partial:
            row += ["partial", [t.isoformat() for t in b.source_times]]
        rows.append(row)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def aggregate(bars: Sequence[SourceBar], target: str, *, dataset_sha256: str, rule: str,
              end: int | None = None, boundaries_utc: Sequence[datetime] = (),
              method: str = METHOD) -> Aggregation:  # fmt: skip
    """Complete ``target`` buckets of the M5 ``bars[:end]`` (see the module rules); with ``method``
    ``techi-aggregate/2`` the incomplete buckets too, as partial buckets."""
    if method not in METHODS:
        raise AggregationError(f"unknown aggregation method {method!r} ({', '.join(METHODS)})")
    minutes = minutes_of(target)
    if minutes == SOURCE_MINUTES:
        raise AggregationError("M5 is the source timeframe: nothing to aggregate")
    end = len(bars) if end is None else end
    if not 0 < end <= len(bars):
        raise AggregationError("end must be in 1..len(bars)")
    _check_source(bars, end)
    width = minutes // SOURCE_MINUTES
    span = timedelta(minutes=minutes)
    cuts = sorted(boundaries_utc)
    next_time = bars[end].time if end < len(bars) else None  # time only: never its prices
    out: list[AggBar] = []
    gaps: list[dict[str, Any]] = []
    gap_hours: dict[str, int] = {}
    dropped_boundary: list[str] = []
    partial_hours: dict[str, int] = {}
    partials: list[dict[str, Any]] = []
    present_minutes = missing_minutes = 0
    i = 0
    while i < end:
        start = bucket_start(bars[i].time, minutes)
        j = i
        while j < end and bucket_start(bars[j].time, minutes) == start:
            j += 1
        group = bars[i:j]
        straddles_end = (
            next_time is not None and j == end and bucket_start(next_time, minutes) == start
        )
        cut_inside = any(start < c < start + span for c in cuts)
        if straddles_end or cut_inside:
            dropped_boundary.append(start.isoformat())
        elif len(group) != width and method == METHOD_V2 and (j < end or next_time is not None):
            # a partial bucket (techi-aggregate/2); the trailing bucket of the data (nothing after it) stays dropped
            if not _whole_hour_offset(rule, start):
                raise AggregationError(f"{rule} is not a whole-hour offset at {start.isoformat()}")
            hour = f"{start.hour:02d}"
            partial_hours[hour] = partial_hours.get(hour, 0) + 1
            if len(partials) < GAP_EXAMPLES:
                partials.append(
                    {"bucket_utc": start.isoformat(), "m5_bars": len(group), "needed": width}
                )
            present_minutes += len(group) * SOURCE_MINUTES
            missing_minutes += (width - len(group)) * SOURCE_MINUTES
            spreads = [b.spread_points for b in group]
            out.append(AggBar(time=start, open=group[0].open, high=max(b.high for b in group),
                              low=min(b.low for b in group), close=group[-1].close,
                              spread_points=min(spreads), spread_points_max_of_minimums=max(spreads),
                              source_first=i, source_bars=len(group), partial=True,
                              source_times=tuple(b.time for b in group)))  # fmt: skip
        elif len(group) != width:
            hour = f"{start.hour:02d}"
            gap_hours[hour] = gap_hours.get(hour, 0) + 1
            if len(gaps) < GAP_EXAMPLES:
                gaps.append(
                    {"bucket_utc": start.isoformat(), "m5_bars": len(group), "needed": width}
                )
        else:
            if not _whole_hour_offset(rule, start):  # every recorded rule is whole hours (checked)
                raise AggregationError(f"{rule} is not a whole-hour offset at {start.isoformat()}")
            spreads = [b.spread_points for b in group]
            out.append(AggBar(time=start, open=group[0].open, high=max(b.high for b in group),
                              low=min(b.low for b in group), close=group[-1].close,
                              spread_points=min(spreads), spread_points_max_of_minimums=max(spreads),
                              source_first=i, source_bars=len(group)))  # fmt: skip
        i = j
    dropped_gap = sum(gap_hours.values())
    complete = [b for b in out if not b.partial]
    provenance: dict[str, Any] = {
        "method": method, "label": LABEL, "broker_verified": False,
        "not_claimed": NOT_CLAIMED if method == METHOD else NOT_CLAIMED_V2,
        "source": {"dataset_sha256": dataset_sha256, "timeframe": SOURCE_TIMEFRAME, "rule": rule,
                   "m5_bars_read": end, "m5_first_bar_utc": bars[0].time.isoformat(),
                   "m5_last_bar_utc": bars[end - 1].time.isoformat()},
        "target": target, "minutes": minutes, "m5_bars_per_bucket": width,
        "alignment": f"UTC, buckets of {minutes} minutes from 00:00 UTC; the server rule is a whole-hour "
                     "offset, so the buckets are aligned on the server clock too",
        "rules": {"open": "first M5 open", "high": "max M5 high", "low": "min M5 low", "close": "last M5 close",
                  "spread_points": "min of the M5 bar minimum spreads (the bucket minimum; never a cost)",
                  "spread_points_max_of_minimums": "max of the M5 bar minimum spreads (conservative; never a cost)",
                  "tick_volume": "omitted: the parsed export keeps no tick volume"},
        "completeness": "a bucket is emitted only with every constituent M5 bar present; never filled",
        "end_index": end, "boundaries_utc": [c.isoformat() for c in cuts],
        "complete_buckets": len(complete), "dropped_gap": dropped_gap, "dropped_boundary": len(dropped_boundary),
        "first_bucket_utc": out[0].time.isoformat() if out else None,
        "last_bucket_utc": out[-1].time.isoformat() if out else None,
        "gap_report": {"dropped_by_utc_hour": dict(sorted(gap_hours.items())),
                       "first_dropped": gaps, "boundary_dropped": dropped_boundary},
        "bars_sha256": bars_sha256(out),
    }  # fmt: skip
    if method == METHOD_V2:
        provenance["completeness"] = (
            "a complete bucket has every constituent M5 bar present (as techi-aggregate/1); an incomplete bucket is "
            "emitted as a PARTIAL bucket of the M5 bars present (never filled): never a signal bar, exits only"
        )
        provenance.update({
            "partial_buckets": len(out) - len(complete),
            "aggregation_dropped_minutes": present_minutes,
            "source_gap_minutes": missing_minutes,
            "partial_report": {"partial_by_utc_hour": dict(sorted(partial_hours.items())),
                               "first_partial": partials},
            "complete_bars_sha256": bars_sha256(complete),
            "minutes_rules": {
                "aggregation_dropped_minutes": "minutes of PRESENT M5 bars inside partial buckets (the prices a "
                                               "complete-only method would discard); reported, never gated",
                "source_gap_minutes": "M5 grid minutes missing inside partial buckets (clock minutes); the gap rule "
                                      "measures open-market minutes on the M5 timeline in the engine"},
        })  # fmt: skip
    return Aggregation(target=target, minutes=minutes, bars=out, provenance=provenance)


def aggregate_export(export: mt5_export.Export, rule: str, target: str, *, end: int | None = None,
                     boundaries_utc: Sequence[datetime] = (), method: str = METHOD) -> Aggregation:  # fmt: skip
    """``aggregate`` of a registered M5 export (identity = its sha256)."""
    return aggregate(source_bars(export, rule), target, dataset_sha256=export.sha256, rule=rule,
                     end=end, boundaries_utc=boundaries_utc, method=method)  # fmt: skip
