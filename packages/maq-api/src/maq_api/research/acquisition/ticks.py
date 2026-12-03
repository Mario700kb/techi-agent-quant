"""A6 acquisition: one streaming pass over a partition's ticks: the quality report and the derived M1 bid bars.

Nothing is filled, sorted, shifted or guessed, and the original is never changed. Every tick arrives in original row
order with its raw source timestamp, its normalized UTC time and a status (``clock.normalize``):
* ``ok``: used;
* ``duplicate_block``: an exact copy (time, bid, ask, order) of earlier rows; excluded from the bars, recorded with the
  rows it copies;
* ``out_of_order`` / ``ambiguous`` / ``nonexistent``: the partition is QUARANTINED (no bars; validation stays blocked).
Exact consecutive duplicates and repeated timestamps are counted; ticks outside the partition month are counted and
excluded from the bars. Intraday data outages (weekday gaps of 30 min or more outside the 17:00 New York daily break)
are measured: above 24 hours in a month the partition is INCOMPLETE (holidays included in the count). The spread
report says whether the source spread VARIES: a constant ask-bid difference is a source markup and never an observed
spread (and never an execution cost of any broker account).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.research.jobs import PROTECTED_FROM

from . import clock
from .sources import SourceError

MAX_LISTED_GAPS: Final = 20
MAX_LISTED_EXCEPTIONS: Final = 50
GAP_REPORTED: Final = timedelta(minutes=5)
OUTAGE_GAP: Final = timedelta(minutes=30)
INCOMPLETE_HOURS: Final = 24.0


@dataclass
class Bar:
    minute: datetime
    open: float
    high: float
    low: float
    close: float
    ticks: int
    min_spread_points: int


def _daily_break(after: datetime, length: timedelta) -> bool:
    """The CME metals daily break: starts within a few minutes of 17:00 New York and lasts about an hour."""
    ny = after.astimezone(clock.NEW_YORK)
    return (
        (ny.hour == 16 and ny.minute >= 55) or (ny.hour == 17 and ny.minute <= 1)
    ) and length <= timedelta(minutes=75)


def assess(
    ticks: Iterable[clock.NormTick], *, start: datetime, end: datetime, point: float
) -> tuple[dict[str, Any], list[Bar]]:
    """``start``/``end``: the UTC interval of the source file's month [start, end). Returns (quality, bars)."""
    count = inside = outside = same_time = exact_dup = crossed = 0
    statuses: Counter[str] = Counter()
    segments: Counter[str] = Counter()
    exceptions: list[dict[str, Any]] = []
    first: clock.NormTick | None = None
    last: clock.NormTick | None = None
    prev: clock.NormTick | None = None
    spreads: Counter[int] = Counter()
    gaps: list[tuple[datetime, timedelta]] = []
    outages: list[tuple[datetime, timedelta]] = []
    bars: list[Bar] = []
    for tick in ticks:
        count += 1
        statuses[tick.status] += 1
        segments[tick.segment] += 1
        if tick.utc is not None and tick.utc >= PROTECTED_FROM:
            raise SourceError(
                "holdout_refused", "a tick reaches the protected window: the partition is refused"
            )
        if tick.status != clock.OK:
            e = exceptions[-1] if exceptions else None
            if e and e["status"] == tick.status and e["last_row"] == tick.row - 1:
                e.update(last_row=tick.row, rows=e["rows"] + 1, raw_last=tick.raw,
                         utc_last=tick.utc.isoformat() if tick.utc else None)  # fmt: skip
                if tick.duplicate_of is not None:
                    e["duplicate_of_last_row"] = tick.duplicate_of
            elif len(exceptions) < MAX_LISTED_EXCEPTIONS:
                exceptions.append({"status": tick.status, "first_row": tick.row, "last_row": tick.row, "rows": 1,
                                   "raw_first": tick.raw, "raw_last": tick.raw,
                                   "utc_first": tick.utc.isoformat() if tick.utc else None,
                                   "utc_last": tick.utc.isoformat() if tick.utc else None,
                                   "duplicate_of_first_row": tick.duplicate_of,
                                   "duplicate_of_last_row": tick.duplicate_of})  # fmt: skip
            continue
        assert tick.utc is not None
        when, bid, ask = tick.utc, tick.bid, tick.ask
        if prev is not None:
            assert prev.utc is not None
            step = when - prev.utc
            if step < timedelta(0):  # a later row with an earlier UTC time: never reordered
                statuses[clock.OUT_OF_ORDER] += 1
            elif step == timedelta(0):
                if (bid, ask) == (prev.bid, prev.ask):
                    exact_dup += 1
                else:
                    same_time += 1
            elif step < timedelta(hours=24):  # weekends (about 49 h) are not gaps
                if step > GAP_REPORTED:
                    gaps.append((prev.utc, step))
                if step >= OUTAGE_GAP and not _daily_break(prev.utc, step):
                    outages.append((prev.utc, step))
        prev = tick
        first = tick if first is None else first
        last = tick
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
    quarantine = sorted(k for k in statuses if k in clock.QUARANTINE)
    derivable = not quarantine and crossed == 0 and inside > 0
    outage_hours = round(sum(d.total_seconds() for _, d in outages) / 3600, 1)
    incomplete = outage_hours > INCOMPLETE_HOURS
    issues = ([f"timestamp {k}: partition quarantined" for k in quarantine]
              + (["consecutive exact duplicate ticks"] if exact_dup else [])
              + ([f"incomplete: {outage_hours} h of intraday outages"] if incomplete else [])
              + (["ask below bid"] if crossed else []))  # fmt: skip
    quality = {
        "ticks": count, "ticks_in_partition": inside, "outside_partition": outside,
        "first_utc": first.utc.isoformat() if first and first.utc else None,
        "last_utc": last.utc.isoformat() if last and last.utc else None,
        "first_raw": first.raw if first else None, "last_raw": last.raw if last else None,
        "non_increasing": statuses.get(clock.OUT_OF_ORDER, 0), "same_timestamp": same_time,
        "exact_duplicates": exact_dup, "ask_below_bid": crossed,
        "timestamps": {"rule": clock.RULE, "segments": dict(segments), "status": dict(statuses),
                       "duplicate_block_rows": statuses.get(clock.DUPLICATE, 0),
                       "exceptions": exceptions, "exceptions_listed": len(exceptions),
                       "quarantined": bool(quarantine),
                       "note": "raw source timestamps stay in the original; UTC = rule(raw); duplicate_block rows are "
                               "exact copies of earlier rows, excluded from bars only"},
        "spread_points": {"p10": p10, "median": p50, "p90": p90, "min": min(spreads) if spreads else None,
                          "max": max(spreads) if spreads else None, "distinct": len(spreads),
                          "varies": varies,
                          "meaning": "observed source spread" if varies else
                          "CONSTANT from p10 to p90: a source markup, not an observed spread (never an execution cost)"},
        "weekday_gaps_over_5min": len(gaps),
        "largest_gaps": [{"after_utc": a.isoformat(), "minutes": round(d.total_seconds() / 60, 1)}
                         for a, d in gaps[:MAX_LISTED_GAPS]],
        "coverage": {"outage_gaps_over_30min": len(outages), "outage_hours": outage_hours,
                     "threshold_hours": INCOMPLETE_HOURS, "status": "incomplete" if incomplete else "complete",
                     "note": "weekday gaps >= 30 min outside the 17:00 New York daily break; exchange holidays and early "
                             "closes are included, so a few hours per month are expected"},
        "m1_bars": len(bars) if derivable else 0,
        "derivable": derivable,
        "issues": issues,
        "ok": derivable and not issues,
    }  # fmt: skip
    return quality, (bars if derivable else [])


def bar_file(bars: list[Bar], *, source: str, source_sha256: str, partition: str, symbol: str, clock_rule: str,
             derivation: str, excluded: int, point: float, digits: int, spread_varies: bool, start: datetime,
             end: datetime) -> bytes:  # fmt: skip
    """The derived ``techi-thirdparty-bars/1`` file (UTC, bid OHLC, tick count, minimum source spread in points)."""
    if not bars:
        raise SourceError("not_derivable", "no bars: the partition's ticks are not derivable")
    fmt = "%Y.%m.%d %H:%M:%S"
    head = [
        f"# format={mt5_export.FORMAT_THIRD_PARTY}", f"# source={source}", "# source_kind=third_party",
        f"# source_sha256={source_sha256}", f"# partition={partition}", f"# symbol={symbol}",
        "# timeframe=PERIOD_M1", f"# digits={digits}", f"# point={point}", "# time_basis=utc_rule_normalized",
        f"# clock_rule={clock_rule}", f"# timezone_derivation=source-local times converted by {clock_rule}: {derivation}",
        f"# excluded_duplicate_rows={excluded}",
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
