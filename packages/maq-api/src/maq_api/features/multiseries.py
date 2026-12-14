"""Market Intelligence: multi-instrument broker bar datasets (``techi-multiseries-dataset/1``) and their causal alignment.

A research run on XAUUSD may read further bar series of the SAME broker server (EURUSD, GBPUSD, USDJPY, USDCHF,
USDCAD, AUDUSD, USDSEK, XAGUSD). A bar is identified by its UTC OPEN time; its CLOSE is known only at
``open + timeframe``. A decision is taken at the close ``t`` of a primary (XAUUSD) bar.

Causality (the as-of rule of :func:`align`): at decision ``t`` a secondary series contributes the close of its LATEST
bar whose close time ``open + timeframe <= t``. A bar that closes after ``t`` is never read (no look-ahead, also when
the secondary bars are offset or use another timeframe); nothing is interpolated; a value is carried forward at most
``max_staleness`` after its bar closed, older values are ``None`` (fail closed). Missing bars stay missing: the
quality report classifies gaps (weekend / daily break / other) and NEVER fills them.

The manifest is the immutable identity of a dataset: per instrument the quality report, the sha256 of the canonical
rows (UTC ISO times, prices rounded to 10 decimals) and the source; the combined sha256 over every instrument. It
refuses naive times, unordered rows, mismatched timeframes, a different broker server and any bar that reaches into
the protected window (a bar whose close is after ``protected_from``). Standard library only, no I/O.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

FORMAT: Final = "techi-multiseries-dataset/1"
NEW_YORK: Final = ZoneInfo("America/New_York")
#: canonical price precision of the row hash
PRICE_DECIMALS: Final = 10
#: at most this many examples of unexplained ("other") gaps are listed in a quality report
GAP_EXAMPLES: Final = 10
FIELDS: Final = ("open", "high", "low", "close")
#: the CME daily break: 17:00 America/New_York (21:00 UTC in US summer time, 22:00 UTC in winter), at most one hour
DAILY_BREAK_LOCAL: Final = time(17, 0)
DAILY_BREAK_MAX: Final = timedelta(hours=1)
#: the weekend: first missing bar on Friday from 16:00 New York (about 21:00 UTC), reopening Sunday 17:00..19:59
#: New York (about 21:00-23:59 UTC), the closed span shorter than 3 days
WEEKEND_CLOSE_FROM: Final = time(16, 0)
WEEKEND_OPEN_FROM: Final = time(17, 0)
WEEKEND_OPEN_UNTIL: Final = time(20, 0)
WEEKEND_MAX: Final = timedelta(days=3)

#: (UTC open time, open, high, low, close)
Row = tuple[datetime, float, float, float, float]


@dataclass(frozen=True)
class Series:
    """One instrument's bar series of one timeframe (rows by open time, expected strictly increasing)."""

    symbol: str
    timeframe_minutes: int
    rows: tuple[Row, ...]
    source: Mapping[str, Any] = field(default_factory=dict)  # server, gateway_format, acquired_at

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        if not isinstance(self.timeframe_minutes, int) or self.timeframe_minutes <= 0:
            raise ValueError(f"{self.symbol}: timeframe_minutes must be a positive integer")

    @property
    def timeframe(self) -> timedelta:
        return timedelta(minutes=self.timeframe_minutes)


# --------------------------------------------------------------------------- checks
def _require_aware(series: Series) -> None:
    for r in series.rows:
        if r[0].tzinfo is None or r[0].utcoffset() is None:
            raise ValueError(f"{series.symbol}: naive bar time {r[0].isoformat()} (UTC-aware times required)")


def _require_aware_times(name: str, times: Sequence[datetime]) -> None:
    for t in times:
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError(f"{name}: naive time {t.isoformat()} (UTC-aware times required)")


def _require_increasing(series: Series) -> None:
    for a, b in itertools.pairwise(series.rows):
        if b[0] <= a[0]:
            raise ValueError(f"{series.symbol}: bar times not strictly increasing at {b[0].isoformat()}")


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


def _bad_ohlc(r: Row) -> bool:
    _, o, h, lo, c = r
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in (o, h, lo, c)):
        return True
    return h < max(o, c) or lo > min(o, c) or h < lo


def classify_gap(prev_open: datetime, next_open: datetime, timeframe: timedelta) -> str:
    """``weekend`` / ``daily_break`` / ``other`` for the missing span between two consecutive bars (DST-aware)."""
    first_missing = prev_open + timeframe
    missing = next_open - first_missing
    fm = first_missing.astimezone(NEW_YORK)
    nx = next_open.astimezone(NEW_YORK)
    if (fm.weekday() == 4 and fm.time() >= WEEKEND_CLOSE_FROM and nx.weekday() == 6
            and WEEKEND_OPEN_FROM <= nx.time() < WEEKEND_OPEN_UNTIL and missing < WEEKEND_MAX):  # fmt: skip
        return "weekend"
    if fm.weekday() <= 3 and fm.time() == DAILY_BREAK_LOCAL and timedelta(0) < missing <= DAILY_BREAK_MAX:
        return "daily_break"  # Mon..Thu 17:00 New York; for H1 exactly one missing bar
    return "other"


# --------------------------------------------------------------------------- quality
def quality(series: Series) -> dict[str, Any]:
    """The data-quality report of one series (never changes or fills the rows)."""
    _require_aware(series)
    tf = series.timeframe
    duplicates = non_increasing = irregular = 0
    gaps: dict[str, Any] = {"weekend": 0, "daily_break": 0, "other": 0, "other_examples": []}
    for a, b in itertools.pairwise(series.rows):
        delta = b[0] - a[0]
        if delta == timedelta(0):
            duplicates += 1
            continue
        if delta < timedelta(0):
            non_increasing += 1
            continue
        if delta % tf:
            irregular += 1  # spacing not a multiple of the timeframe
        if delta <= tf:
            continue
        kind = classify_gap(a[0], b[0], tf)
        gaps[kind] += 1
        if kind == "other" and len(gaps["other_examples"]) < GAP_EXAMPLES:
            gaps["other_examples"].append({"after": _iso(a[0]), "next": _iso(b[0]),
                                           "missing_bars": delta // tf - 1})  # fmt: skip
    return {"symbol": series.symbol, "timeframe_minutes": series.timeframe_minutes, "rows": len(series.rows),
            "first_open": _iso(series.rows[0][0]) if series.rows else None,
            "last_open": _iso(series.rows[-1][0]) if series.rows else None,
            "duplicates": duplicates, "non_increasing": non_increasing, "irregular_spacing": irregular,
            "bad_ohlc": sum(1 for r in series.rows if _bad_ohlc(r)), "gaps": gaps, "filled": 0}  # fmt: skip


# --------------------------------------------------------------------------- identity
def canonical_rows(series: Series) -> list[list[Any]]:
    """``[[UTC ISO open, open, high, low, close], ...]`` with prices rounded to ``PRICE_DECIMALS``."""
    _require_aware(series)
    return [[_iso(r[0]), *(round(float(v), PRICE_DECIMALS) for v in r[1:])] for r in series.rows]


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def sha256(series: Series) -> str:
    """The sha256 of the canonical rows (deterministic; symbol, timeframe and source are not part of it)."""
    return _digest(canonical_rows(series))


def _json_safe(v: Any) -> Any:
    if isinstance(v, datetime):
        return _iso(v) if v.tzinfo is not None else v.isoformat()
    if isinstance(v, Mapping):
        return {str(k): _json_safe(x) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def manifest(primary: Series, secondaries: Sequence[Series], *, window_start: datetime, window_end: datetime,
             protected_from: datetime) -> dict[str, Any]:  # fmt: skip
    """The ``techi-multiseries-dataset/1`` manifest (refuses instead of repairing; see the module docstring)."""
    _require_aware_times("window", (window_start, window_end, protected_from))
    if window_start >= window_end:
        raise ValueError("window_start must be before window_end")
    if window_end > protected_from:
        raise ValueError("the window reaches into the protected window (window_end after protected_from)")
    every = [primary, *sorted(secondaries, key=lambda s: s.symbol)]
    symbols = [s.symbol for s in every]
    if len(set(symbols)) != len(symbols):
        raise ValueError(f"duplicate symbols: {symbols}")
    server = primary.source.get("server")
    if not server:
        raise ValueError(f"{primary.symbol}: source server missing")
    instruments: list[dict[str, Any]] = []
    for role, s in zip(("primary", *("secondary",) * len(secondaries)), every, strict=True):
        _require_aware(s)
        if s.timeframe_minutes != primary.timeframe_minutes:
            raise ValueError(f"{s.symbol}: timeframe {s.timeframe_minutes} != primary {primary.timeframe_minutes}")
        if s.source.get("server") != server:
            raise ValueError(f"{s.symbol}: broker server differs from the primary's (same server required)")
        _require_increasing(s)
        reaching = [r[0] for r in s.rows if r[0] + s.timeframe > protected_from]
        if reaching:
            raise ValueError(f"{s.symbol}: {len(reaching)} bar(s) reach the protected window from "
                             f"{_iso(protected_from)} (first {_iso(reaching[0])}); refused")  # fmt: skip
        outside = sum(1 for r in s.rows if not window_start <= r[0] < window_end)
        instruments.append({"role": role, "symbol": s.symbol, "timeframe_minutes": s.timeframe_minutes,
                            "rows_sha256": sha256(s), "quality": quality(s), "outside_window": outside,
                            "source": _json_safe(s.source)})  # fmt: skip
    identity = [{k: i[k] for k in ("role", "symbol", "timeframe_minutes", "rows_sha256")} for i in instruments]
    return {"format": FORMAT, "server": str(server), "timeframe_minutes": primary.timeframe_minutes,
            "window": {"start": _iso(window_start), "end": _iso(window_end), "protected_from": _iso(protected_from)},
            "instruments": instruments, "sha256": _digest({"server": str(server), "instruments": identity})}  # fmt: skip


# --------------------------------------------------------------------------- alignment
def align_field(primary_closes: Sequence[datetime], series: Series, field_name: str, *,
                max_staleness: timedelta) -> list[float | None]:  # fmt: skip
    """``field_name`` (open/high/low/close) of the latest secondary bar CLOSED at or before each decision time.

    ``None`` before the first such bar, when that bar closed more than ``max_staleness`` before the decision, or when
    its value is not finite. Never reads a bar closing after the decision, never interpolates, never fills further.
    """
    if field_name not in FIELDS:
        raise ValueError(f"field must be one of {FIELDS}")
    if max_staleness < timedelta(0):
        raise ValueError("max_staleness must not be negative")
    _require_aware_times("primary_closes", primary_closes)
    _require_aware(series)
    _require_increasing(series)
    col = FIELDS.index(field_name)
    closes = [r[0] + series.timeframe for r in series.rows]
    out: list[float | None] = []
    for t in primary_closes:
        i = bisect.bisect_right(closes, t) - 1
        if i < 0 or t - closes[i] > max_staleness:
            out.append(None)
            continue
        r = series.rows[i]
        v = float((r[1], r[2], r[3], r[4])[col])
        out.append(v if math.isfinite(v) else None)
    return out


def align(primary_closes: Sequence[datetime], series: Series, *, max_staleness: timedelta) -> list[float | None]:
    """The secondary CLOSE known at each primary decision time (see :func:`align_field`)."""
    return align_field(primary_closes, series, "close", max_staleness=max_staleness)


def decision_times(primary: Series) -> list[datetime]:
    """The decision times of the primary series: each bar's close (``open + timeframe``), UTC."""
    _require_aware(primary)
    return [(r[0] + primary.timeframe).astimezone(UTC) for r in primary.rows]
