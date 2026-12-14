"""Market Intelligence P2: FRED / ALFRED point-in-time daily series (``techi-fred-pit/1``). Pure, no I/O.

Verified semantics (2026-12-14, keyless ALFRED vintage CSV ``alfredgraph.csv?id=<series>&vintage_date=<d>``, evidence
``alfred_vintage_probe.txt``): for DGS10 and DFII10 the value of day d first appears in the vintage of the NEXT US
business day (Monday's vintage ends on Friday; around 4 July the gap is two days), and 1,543 daily values of 2018-01 ..
2024-03 were identical between the 2024-03-05 and 2025-09-24 vintages (no revision observed).

A point-in-time series is built from vintages, never from today's revised file: for every vintage date v (the day the
values were known), the observations it holds become available at ``v`` + a conservative intraday time
(``VINTAGE_AVAILABLE_UTC`` = 23:00 UTC, after FRED's mid-afternoon Central-time posting in both EST and EDT). At a
decision t the known value of an observation is the one of the LATEST vintage available at or before t (revisions are
applied only from the moment they were published). Missing values ("." / empty) are missing, never filled.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final

FORMAT: Final = "techi-fred-pit/1"
SERIES: Final = ("DGS10", "DFII10")
VINTAGE_AVAILABLE_UTC: Final = time(23, 0)
VINTAGE_URL: Final = "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id={series}&vintage_date={vintage}"


@dataclass(frozen=True)
class Vintage:
    series: str
    vintage: date
    values: Mapping[date, float]  # observation date -> value (missing observations are absent)


def parse_vintage_csv(series: str, vintage: date, text: str) -> Vintage:
    """One ALFRED vintage CSV (header ``observation_date,<SERIES>_<YYYYMMDD>``); refuses a header of another series
    or vintage (a silently mismatched download would rewrite history)."""
    if series not in SERIES:
        raise ValueError(f"unsupported series {series!r}")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) != 2 or rows[0][0] != "observation_date":
        raise ValueError("not an ALFRED vintage CSV")
    expected = f"{series}_{vintage:%Y%m%d}"
    if rows[0][1] != expected:
        raise ValueError(f"header {rows[0][1]!r} is not {expected!r}")
    values: dict[date, float] = {}
    for r in rows[1:]:
        if len(r) != 2 or r[1] in ("", "."):
            continue
        values[date.fromisoformat(r[0])] = float(r[1])
    return Vintage(series=series, vintage=vintage, values=values)


def available_at(vintage: date) -> datetime:
    return datetime.combine(vintage, VINTAGE_AVAILABLE_UTC, tzinfo=UTC)


def known_at(vintages: Sequence[Vintage], t: datetime, *, staleness: timedelta) -> float | None:
    """The value known at decision ``t``: the latest observation of the latest vintage available at or before t;
    None before any vintage, or when that observation is older than ``staleness`` (fail closed)."""
    if t.tzinfo is None:
        raise ValueError("decision time must be timezone-aware (UTC)")
    usable = [v for v in vintages if available_at(v.vintage) <= t and v.values]
    if not usable:
        return None
    latest = max(usable, key=lambda v: v.vintage)
    obs = max(latest.values)
    if t - datetime.combine(obs, time(0, 0), tzinfo=UTC) > staleness:
        return None
    return latest.values[obs]


def revisions(a: Vintage, b: Vintage, *, start: date, end: date) -> list[date]:
    """Observation dates in [start, end) whose values differ between two vintages (revision audit)."""
    return sorted(d for d in a.values if start <= d < end and d in b.values and abs(a.values[d] - b.values[d]) > 1e-12)
