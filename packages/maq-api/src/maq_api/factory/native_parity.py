"""Strategy Factory: NATIVE broker M5 / M15 / H1 parity (``techi-native-parity/1``), host side, read only.

Compares a native MT5 export (``techi-mt5-export/2``, tools/mt5/TechiNativeExport.mq5, DEMO only, no
orders) of the in-sample window (plus the indicator warm-up before it) with the registered M5 export
(``techi-mt5-export/1``):

* **candles**: native M15 / H1 vs the M15 / H1 aggregated from the registered M5 bars by
  ``techi-aggregate/1`` over the same in-sample window (native M5 vs the registered M5 bars directly):
  timestamps (server clock -> UTC by the recorded D-SF-9 rule), OHLC, tick volume, missing candles on
  either side, the daily break, DST switches and forming candles. Every difference is classified;
  nothing is filled, shifted or repaired.
* **indicators**: the terminal's iMA(20/50, EMA, close), iRSI(14, close) and iATR(14) of the native
  export vs ``factory/indicators.py`` computed on the native bars (and, separately, on the aggregated
  bars), after the canonical warm-up, closed bars only. ``factory/indicators.py`` is not changed.

Pure and deterministic (no database, no network, no broker, no runtime timestamp in the report): the
same files give the same report bytes and the same ``report_sha256``. The protocol split is applied on
the M5 export FIRST (``market_research.split`` = ``protocol.split``, 60/30/10 by M5 bar index); only M5 bars ``[0, is_end)`` are
read for prices (bar ``is_end`` for its time only), and a native export with any bar ending after the
out-of-sample start is refused before anything is compared. A report is evidence for the operator's
review: it registers nothing and never makes derived bars ``broker_verified``.

Label (G6 / R11): this is DATA / INDICATOR parity only (candles and the terminal's built-in indicators vs the
canonical formulas on a DEMO export). It is NOT native execution acceptance: it runs no Strategy Tester, no EX5 and no
trade, and says nothing about fills, costs or results. Execution acceptance is a separate, later gate: a sealed
``mt5_native_tester`` evidence bundle (``research.importer`` -> ``techi-research-evidence/1``) of an allow-listed
research executor compared with its ``docker_engine`` counterpart by ``research.native.accepted``.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from maq_api.factory import indicators as ind
from maq_api.factory import market_research, mt5_export, timeframes
from maq_api.factory import timezone as tz

METHOD = "techi-native-parity/1"
TIMEFRAMES = {"PERIOD_M5": "M5", "PERIOD_M15": "M15", "PERIOD_H1": "H1"}
# OHLC tolerance in points (XAUUSD: 1 point = 0.01 USD). MT5 builds every timeframe from the same
# minute history, so a complete native bar and the aggregate of its complete M5 bars are expected to
# be EQUAL; 1 point only absorbs the printing of prices at `digits` decimals. Anything above is a
# mismatch, classified, never repaired.
PRICE_TOLERANCE_POINTS = {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}
TICK_VOLUME_TOLERANCE = 0  # the sum of the M5 tick volumes is expected to be the native tick volume
# the indicator tolerances approved for C-01..C-03 on M5 (2026-11-23): EMA 0.01 USD, RSI 0.1, ATR 0.01
INDICATOR_TOLERANCE = dict(mt5_export.TOLERANCE)
EXPORT_OFFSET_TOLERANCE_SECONDS = (
    60  # TimeTradeServer() - TimeGMT() vs the rule at the export instant
)
WORST_ROWS = 10
MISMATCH_LIST_MAX = 1000  # entries listed (every mismatch is counted)
DST_WINDOW = timedelta(hours=72)
SHIFTS = (timedelta(hours=-1), timedelta(0), timedelta(hours=1))
SEVERITY = {
    "ohlc_beyond_tolerance": "fail",
    "time_shift_+1h": "fail",
    "time_shift_-1h": "fail",
    "aggregated_only": "fail",
    "off_grid": "fail",
    "forming_bar": "fail",
    "native_only_no_m5": "investigate",
    "native_only_partial_m5_differs": "investigate",
    "native_only_partial_m5_consistent": "info",
    "boundary_dropped": "info",
}
NOT_CLAIMED = (
    "Evidence for the operator's review only: nothing is registered, no dataset is created, and bars "
    "derived by techi-aggregate/1 stay broker_verified: false whatever this report says."
)


class ParityError(ValueError):
    pass


class ParityRefused(ParityError):
    """G14: a NEW native parity read range (indicator warm-up included) touching V or the embargo."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def check_read_range(
    m5: mt5_export.Export, native: mt5_export.Export, rule: str, win: Window
) -> None:
    """G14 (A6 section 11): the bars this report reads, the native warm-up before the registered M5 window included,
    never touch the validation span V or the embargo (``warmup_in_validation_span`` when only the warm-up does).
    Checked before anything is compared; recorded reports are never rewritten."""
    from maq_api.research import validation_exposure

    if not native.time:
        return
    step = timedelta(minutes=native.timeframe_minutes)
    first = min(tz.to_utc(rule, native.time[0]), win.first_utc)
    last = max(tz.to_utc(rule, native.time[-1]) + step, win.is_last_utc + timedelta(minutes=5))
    found = validation_exposure.read_range_problem(first, last, window_start=win.first_utc)
    if found is not None:
        raise ParityRefused(*found)


@dataclass(frozen=True)
class Ref:
    """A reference candle of the registered M5 export (UTC open time)."""

    utc: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int | None
    real_volume: int | None
    spread_points: int  # min of the M5 bar spread fields (recorded wording kept in reports)
    m5_bars: int
    needed: int

    @property
    def complete(self) -> bool:
        return self.m5_bars == self.needed


@dataclass(frozen=True)
class Window:
    """The protocol split of the registered M5 export (times only)."""

    is_end: int
    first_utc: datetime
    is_last_utc: datetime
    oos_from_utc: datetime


# --------------------------------------------------------------------------- inputs
def _check_rule(rule: str) -> None:
    if not (tz.FIXED.match(rule) or rule in tz.DST_RULES):
        raise ParityError(f"unknown time-zone rule {rule!r} (the server's recorded D-SF-9 rule)")


#: The operator's own exporter writes the format-1 columns with a native IS-only header
#: (TechiMultiTimeframeExport, 2026-11-25). Accepted here only when the header says so.
NATIVE_FORMAT1_HEADER = {"data_source": "native_mt5_bars", "research_scope": "IS_ONLY"}
NATIVE_FORMAT1_REQUIRED = ("company", "server", "account_kind", "symbol", "timeframe", "digits", "point",
                           "exported_server_time", "exported_gmt", "server_minus_gmt_seconds_at_export",
                           "time_basis", "requested_from", "requested_to", "end_exclusive", "first_bar",
                           "last_bar", "row_count", "exporter")  # fmt: skip


def _check_native_format1(native: mt5_export.Export) -> None:
    """A format-1 file counts as a native export only with the native IS-only header, a matching row
    count, M15/H1/M5 bars and no bar at or after its own end_exclusive (closed bars only)."""
    meta = native.meta
    for key, value in NATIVE_FORMAT1_HEADER.items():
        if meta.get(key) != value:
            raise ParityError(f"a format-1 file is a native export only with header {key}={value}")
    missing = [k for k in NATIVE_FORMAT1_REQUIRED if k not in meta]
    if missing:
        raise ParityError(f"native format-1 header missing: {', '.join(missing)}")
    if meta["timeframe"] not in mt5_export.NATIVE_TIMEFRAMES:
        raise ParityError(f"a native export is M5, M15 or H1, not {meta['timeframe']}")
    if int(meta["row_count"]) != len(native.time):
        raise ParityError(f"row_count {meta['row_count']} but {len(native.time)} bars")
    end = datetime.strptime(meta["end_exclusive"], "%Y.%m.%d %H:%M:%S")
    step = timedelta(minutes=mt5_export.TIMEFRAME_MINUTES[meta["timeframe"]])
    if native.time and native.time[-1] + step > end:
        raise ParityError("the last native bar closes after end_exclusive (a forming bar)")


def load(m5_data: bytes, native_data: bytes) -> tuple[mt5_export.Export, mt5_export.Export]:
    """The registered M5 export (format 1 only) and the native export (format 2, or format 1 with the
    native IS-only header of the operator's exporter)."""
    m5 = mt5_export.parse(m5_data)
    if m5.meta["timeframe"] != "PERIOD_M5":
        raise ParityError(f"the registered export must be M5, not {m5.meta['timeframe']}")
    native = mt5_export.parse(native_data, formats=mt5_export.FORMATS)
    if native.meta.get("format") == mt5_export.FORMAT:
        _check_native_format1(native)
    for key in ("server", "symbol", "company", "digits", "point"):
        a, b = (m5.meta.get(key) or "").strip(), (native.meta.get(key) or "").strip()
        if key == "point":
            same = float(a) == float(b)
        else:
            same = a == b
        if not same:
            raise ParityError(
                f"{key} differs: registered M5 {a!r}, native {b!r} (never compare two brokers)"
            )
    return m5, native


def window(m5: mt5_export.Export, rule: str) -> Window:
    sp = market_research.split(m5.rows)
    return Window(is_end=sp.is_end, first_utc=tz.to_utc(rule, m5.time[0]),
                  is_last_utc=tz.to_utc(rule, m5.time[sp.is_end - 1]),
                  oos_from_utc=tz.to_utc(rule, m5.time[sp.is_end]))  # fmt: skip


def _sum(values: Sequence[int | None]) -> int | None:
    return None if any(v is None for v in values) else sum(v for v in values if v is not None)


def reference(m5: mt5_export.Export, rule: str, target: str, win: Window
              ) -> tuple[dict[datetime, Ref], set[datetime], dict[str, Any] | None]:  # fmt: skip
    """Reference candles of the in-sample M5 bars ``[0, is_end)``: complete and partial buckets, the
    buckets dropped at the in-sample boundary, and the ``techi-aggregate/1`` provenance (M15 / H1)."""
    src = timeframes.source_bars(
        m5, rule
    )  # UTC by the rule; prices of [0, is_end) only are read below
    tv, rv = m5.tick_volume, m5.real_volume
    if target == "M5":
        refs = {b.time: Ref(b.time, b.open, b.high, b.low, b.close, tv[i], rv[i], b.spread_points, 1, 1)
                for i, b in enumerate(src[: win.is_end])}  # fmt: skip
        return refs, set(), None
    agg = timeframes.aggregate(src, target, dataset_sha256=m5.sha256, rule=rule, end=win.is_end)
    width = agg.minutes // timeframes.SOURCE_MINUTES
    refs = {}
    for b in agg.bars:
        k = slice(b.source_first, b.source_first + b.source_bars)
        refs[b.time] = Ref(b.time, b.open, b.high, b.low, b.close, _sum(tv[k]), _sum(rv[k]), b.spread_points,
                           b.source_bars, width)  # fmt: skip
    boundary = {datetime.fromisoformat(t) for t in agg.provenance["gap_report"]["boundary_dropped"]}
    # partial buckets (dropped by techi-aggregate/1): rebuilt here for CLASSIFICATION only, never emitted
    groups: dict[datetime, list[int]] = {}
    for i in range(win.is_end):
        start = timeframes.bucket_start(src[i].time, agg.minutes)
        groups.setdefault(start, []).append(i)
    for start, idx in groups.items():
        if start in refs or start in boundary:
            continue
        bars = [src[i] for i in idx]
        refs[start] = Ref(start, bars[0].open, max(b.high for b in bars), min(b.low for b in bars), bars[-1].close,
                          _sum([tv[i] for i in idx]), _sum([rv[i] for i in idx]),
                          min(b.spread_points for b in bars), len(bars), width)  # fmt: skip
    return refs, boundary, agg.provenance


def _native_utc(native: mt5_export.Export, rule: str, win: Window) -> list[datetime]:
    """Native bar open times in UTC; refused if a bar reaches the out-of-sample window or the order breaks."""
    step = timedelta(minutes=native.timeframe_minutes)
    out: list[datetime] = []
    for i, t in enumerate(native.time):
        utc = tz.to_utc(rule, t)
        if out and utc <= out[-1]:
            raise ParityError(
                f"native bar {i} ({t}) is not after the previous bar in UTC under {rule}"
            )
        if utc + step > win.oos_from_utc:
            raise ParityError(
                f"native bar {t:%Y.%m.%d %H:%M} (server) ends after the out-of-sample start "
                f"{win.oos_from_utc.isoformat()}: refused, nothing compared (export the in-sample window only)"
            )
        out.append(utc)
    return out


# --------------------------------------------------------------------------- statistics
def _percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (deterministic, no interpolation)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def _stats(diffs: Sequence[float], tolerance: float) -> dict[str, Any]:
    return {"compared": len(diffs), "max": round(max(diffs, default=0.0), 10),
            "p50": round(_percentile(diffs, 0.50), 10), "p95": round(_percentile(diffs, 0.95), 10),
            "p99": round(_percentile(diffs, 0.99), 10), "tolerance": tolerance,
            "over_tolerance": sum(1 for d in diffs if d > tolerance + 1e-9)}  # fmt: skip


def _within(native: mt5_export.Export, i: int, ref: Ref, point: float) -> bool:
    return all(abs(getattr(native, f)[i] - getattr(ref, f)) / point <= PRICE_TOLERANCE_POINTS[f] + 1e-9
               for f in ("open", "high", "low", "close"))  # fmt: skip


def dst_switches(rule: str, start: datetime, end: datetime) -> list[datetime]:
    """The rule's DST switch instants (UTC) in [start, end]."""
    if rule not in tz.DST_RULES:
        return []
    out: list[datetime] = []
    for year in range(start.year, end.year + 1):
        out.extend(s for s in tz.dst_period(rule, year) if start <= s <= end)
    return sorted(out)


def _context(server: datetime, utc: datetime, switches: Sequence[datetime]) -> dict[str, Any]:
    wd = server.weekday()
    return {"server": server.isoformat(), "utc": utc.isoformat(), "server_weekday": wd, "server_hour": server.hour,
            "daily_break_adjacent": server.hour in (23, 0, 1),
            "weekend_adjacent": (wd == 4 and server.hour >= 21) or (wd == 0 and server.hour <= 2),
            "dst_window": any(abs(utc - s) <= DST_WINDOW for s in switches)}  # fmt: skip


# --------------------------------------------------------------------------- candles
def candle_parity(m5: mt5_export.Export, native: mt5_export.Export, rule: str) -> dict[str, Any]:
    """Native candles vs the reference candles of the registered M5 export (see the module doc)."""
    _check_rule(rule)
    target = TIMEFRAMES.get(native.meta["timeframe"])
    if target is None:
        raise ParityError(f"native timeframe {native.meta['timeframe']} is not M5, M15 or H1")
    win = window(m5, rule)
    point = float(native.meta["point"])
    minutes = native.timeframe_minutes
    step = timedelta(minutes=minutes)
    utc = _native_utc(native, rule, win)
    refs, boundary, provenance = reference(m5, rule, target, win)
    overlap_from = timeframes.bucket_start(win.first_utc, minutes)
    switches = dst_switches(rule, min(utc[0], overlap_from), max(utc[-1], win.is_last_utc))
    exported = datetime.strptime(native.meta["exported_server_time"], "%Y.%m.%d %H:%M:%S")

    classes: dict[str, int] = dict.fromkeys(SEVERITY, 0)
    listed: list[dict[str, Any]] = []
    diffs: dict[str, list[float]] = {f: [] for f in ("open", "high", "low", "close")}
    spread_diffs: list[float] = []
    vol_diffs: list[dict[str, Any]] = []
    vol_compared = vol_equal = 0
    vol_rel: list[float] = []
    by_hour: dict[str, int] = {}
    seen: set[datetime] = set()
    warmup_before = matched = 0

    def note(cls: str, i: int | None, when: datetime, **extra: Any) -> None:
        classes[cls] += 1
        server = native.time[i] if i is not None else tz.to_server(rule, when)
        hour = f"{server.hour:02d}"
        if SEVERITY[cls] != "info":
            by_hour[hour] = by_hour.get(hour, 0) + 1
        if len(listed) < MISMATCH_LIST_MAX:
            listed.append(
                {
                    "class": cls,
                    "severity": SEVERITY[cls],
                    **_context(server, when, switches),
                    **extra,
                }
            )

    for i, t in enumerate(utc):
        server = native.time[i]
        if server.second or server.minute % minutes or (minutes == 60 and server.minute) or \
                timeframes.bucket_start(t, minutes) != t:  # fmt: skip
            note("off_grid", i, t)
            continue
        if server + step > exported:
            seen.add(t)  # the candle exists natively but was still forming: never compared
            note("forming_bar", i, t)
            continue
        if t < overlap_from:
            warmup_before += 1  # warm-up before the registered M5 window (indicators only)
            continue
        seen.add(t)
        ref = refs.get(t)
        prices = {f: getattr(native, f)[i] for f in ("open", "high", "low", "close")}
        if ref is not None and ref.complete:
            for f in diffs:
                diffs[f].append(abs(prices[f] - getattr(ref, f)) / point)
            spread_diffs.append(float(abs(native.spread_points[i] - ref.spread_points)))
            if _within(native, i, ref, point):
                matched += 1
                nv = native.tick_volume[i]
                if ref.tick_volume is not None and nv is not None:
                    vol_compared += 1
                    d = abs(nv - ref.tick_volume)
                    vol_rel.append(d / max(ref.tick_volume, 1))
                    if d <= TICK_VOLUME_TOLERANCE:
                        vol_equal += 1
                    elif len(vol_diffs) < MISMATCH_LIST_MAX:
                        vol_diffs.append({**_context(server, t, switches), "native": nv,
                                          "m5_sum": ref.tick_volume})  # fmt: skip
                continue
        # not matched at the rule's time: a complete reference candle one hour away that matches means the
        # server clock of the export and the recorded rule disagree (a DST shift), whatever is found at t
        shifted = [x for x in SHIFTS if x and (r := refs.get(t + x)) is not None and r.complete
                   and _within(native, i, r, point)]  # fmt: skip
        if shifted:
            seen.add(t + shifted[0])
            r = refs[t + shifted[0]]
            note("time_shift_+1h" if shifted[0] > timedelta(0) else "time_shift_-1h", i, t, native=prices,
                 matches_m5_utc=(t + shifted[0]).isoformat(),
                 m5={"open": r.open, "high": r.high, "low": r.low, "close": r.close})  # fmt: skip
        elif ref is None:
            note("boundary_dropped" if t in boundary else "native_only_no_m5", i, t, native=prices)
        elif not ref.complete:
            cls = "native_only_partial_m5_consistent" if _within(native, i, ref, point) \
                else "native_only_partial_m5_differs"  # fmt: skip
            note(cls, i, t, native=prices, m5_bars=ref.m5_bars, needed=ref.needed,
                 partial_m5={"open": ref.open, "high": ref.high, "low": ref.low, "close": ref.close})  # fmt: skip
        else:
            note("ohlc_beyond_tolerance", i, t, native=prices,
                 m5={"open": ref.open, "high": ref.high, "low": ref.low, "close": ref.close},
                 diff_points={f: round((prices[f] - getattr(ref, f)) / point, 4) for f in prices})  # fmt: skip
    first_native, last_native = utc[0], utc[-1]
    outside = 0
    for when, ref in sorted(refs.items()):
        if not ref.complete or when in seen:
            continue
        if first_native <= when <= last_native:
            note("aggregated_only", None, when, m5={"open": ref.open, "high": ref.high, "low": ref.low,
                                                    "close": ref.close, "m5_bars": ref.m5_bars})  # fmt: skip
        else:
            outside += 1

    alignment = _alignment(native, utc, refs, point, overlap_from)
    fails = sum(n for c, n in classes.items() if SEVERITY[c] == "fail")
    investigate = sum(n for c, n in classes.items() if SEVERITY[c] == "investigate")
    rule_offset = tz.offset(
        rule,
        datetime.strptime(native.meta["exported_gmt"], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC),
    )
    header_offset = int(native.meta["server_minus_gmt_seconds_at_export"])
    export_offset_ok = (
        abs(header_offset - rule_offset.total_seconds()) <= EXPORT_OFFSET_TOLERANCE_SECONDS
    )
    reasons = []
    if fails:
        reasons.append(f"{fails} candle(s) in a fail class")
    if alignment["best"] != "+0h":
        reasons.append(f"the best time alignment is {alignment['best']}, not the recorded rule")
    if matched == 0:
        reasons.append("no complete candle compared")
    if not export_offset_ok:
        reasons.append("the server offset at the export is not the rule's offset at that instant")
    if fails or alignment["best"] != "+0h" or matched == 0:
        verdict = "FAIL"
    elif investigate or not export_offset_ok:
        verdict = "INVESTIGATE"
        if investigate:
            reasons.append(
                f"{investigate} candle(s) to investigate (missing or partial M5 buckets)"
            )
    else:
        verdict = "PASS"
    complete_refs = sum(1 for r in refs.values() if r.complete)
    m5_has_volume = all(v is not None for v in m5.tick_volume[: win.is_end])
    real_zero = all(v == 0 for v in native.real_volume) and all(
        v == 0 for v in m5.real_volume[: win.is_end]
    )
    return {
        "verdict": verdict, "reasons": reasons, "target": target, "minutes": minutes,
        "reference": {"method": "registered M5 bars" if target == "M5" else timeframes.METHOD,
                      "complete": complete_refs, "partial": len(refs) - complete_refs,
                      "boundary_dropped": len(boundary), "bars_sha256": (provenance or {}).get("bars_sha256"),
                      "broker_verified": target == "M5"},
        "native_rows": native.rows, "native_warmup_before_m5_window": warmup_before,
        "compared_complete": len(diffs["close"]), "matched_within_tolerance": matched,
        "reference_outside_native_range": outside,
        "timestamps": {"rule": rule, "native_first_server": native.time[0].isoformat(),
                       "native_first_utc": first_native.isoformat(), "native_last_server": native.time[-1].isoformat(),
                       "native_last_utc": last_native.isoformat(), "overlap_from_utc": overlap_from.isoformat(),
                       "is_last_m5_bar_utc": win.is_last_utc.isoformat(), "oos_from_utc": win.oos_from_utc.isoformat(),
                       "export_offset_seconds": header_offset, "rule_offset_at_export_seconds": int(rule_offset.total_seconds()),
                       "export_offset_consistent": export_offset_ok},
        "alignment": alignment,
        "ohlc_points": {f: _stats(d, PRICE_TOLERANCE_POINTS[f]) for f, d in diffs.items()},
        "spread_points_informational": {**_stats(spread_diffs, 0.0), "note": "native spread vs the min of the M5 "
                                        "bar minimum spreads; never an execution cost, never a verdict"},
        "tick_volume": _volume_verdict(m5_has_volume, vol_compared, vol_equal, vol_rel, vol_diffs),
        "real_volume": ("not comparable: 0 on both sides (no exchange volume for this CFD)" if real_zero
                        else "not compared (informational column)"),
        "classes": {c: {"count": n, "severity": SEVERITY[c]} for c, n in classes.items()},
        "mismatches_by_server_hour": dict(sorted(by_hour.items())),
        "daily_break": _daily_break(native, utc, refs, overlap_from, rule),
        "dst_switches": _dst_section(native, utc, switches, listed, rule),
        "mismatches": sorted(listed, key=lambda m: (m["utc"], m["class"])),
        "mismatches_listed": len(listed), "mismatch_list_max": MISMATCH_LIST_MAX,
    }  # fmt: skip


def _volume_verdict(m5_has_volume: bool, compared: int, equal: int, rel: list[float],
                    listed: list[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    if not m5_has_volume:
        return {
            "verdict": "NOT_COMPARABLE",
            "reason": "the registered M5 export has no integer tick volume",
        }
    verdict = (
        "PASS"
        if compared and equal == compared
        else ("INVESTIGATE" if compared else "NOT_COMPARABLE")
    )
    return {"verdict": verdict, "method": "sum of the M5 tick volumes of the bucket vs the native tick volume "
            "(complete candles whose prices match)", "tolerance": TICK_VOLUME_TOLERANCE, "compared": compared,
            "equal": equal, "relative_diff": {"max": round(max(rel, default=0.0), 10),
                                             "p95": round(_percentile(rel, 0.95), 10)},
            "differences": listed}  # fmt: skip


def _alignment(native: mt5_export.Export, utc: Sequence[datetime], refs: dict[datetime, Ref], point: float,
               overlap_from: datetime) -> dict[str, Any]:  # fmt: skip
    """Native candles matching a complete reference candle at the rule's time, and at -1 h / +1 h."""
    counts: dict[str, int] = {}
    for s in SHIFTS:
        n = 0
        for i, t in enumerate(utc):
            if t < overlap_from:
                continue
            r = refs.get(t + s)
            if r is not None and r.complete and _within(native, i, r, point):
                n += 1
        counts[f"{int(s.total_seconds() // 3600):+d}h"] = n
    best = max(counts, key=lambda k: (counts[k], k == "+0h"))
    return {"matches_by_shift": counts, "best": best}


def _daily_break(native: mt5_export.Export, utc: Sequence[datetime], refs: dict[datetime, Ref],
                 overlap_from: datetime, rule: str) -> dict[str, Any]:  # fmt: skip
    """Candles per server hour around the daily break (21..02), native vs complete / partial reference."""
    hours = (21, 22, 23, 0, 1, 2)
    out: dict[str, dict[str, int]] = {f"{h:02d}": {"native": 0, "reference_complete": 0, "reference_partial": 0}
                                      for h in hours}  # fmt: skip
    for i, t in enumerate(utc):
        if t >= overlap_from and native.time[i].hour in hours:
            out[f"{native.time[i].hour:02d}"]["native"] += 1
    for when, r in refs.items():
        hour = tz.to_server(rule, when).hour
        if hour in hours:
            out[f"{hour:02d}"]["reference_complete" if r.complete else "reference_partial"] += 1
    return {
        "by_server_hour": out,
        "note": "candles counted by the server hour of their open time (the recorded "
        "rule); the daily-break hour (00 server on IC Markets) holds no bar on either side",
    }


def _dst_section(native: mt5_export.Export, utc: Sequence[datetime], switches: Sequence[datetime],
                 listed: Sequence[dict[str, Any]], rule: str) -> list[dict[str, Any]]:  # fmt: skip
    out: list[dict[str, Any]] = []
    for s in switches:
        before = [i for i, t in enumerate(utc) if t < s]
        after = [i for i, t in enumerate(utc) if t >= s]
        near = [
            m
            for m in listed
            if abs(datetime.fromisoformat(m["utc"]) - s) <= DST_WINDOW and m["severity"] != "info"
        ]
        entry: dict[str, Any] = {"switch_utc": s.isoformat(),
                                 "offset_before_hours": tz.offset(rule, s - timedelta(seconds=1)).total_seconds() / 3600,
                                 "offset_after_hours": tz.offset(rule, s).total_seconds() / 3600,
                                 "native_within_72h": sum(1 for t in utc if abs(t - s) <= DST_WINDOW),
                                 "mismatches_within_72h": len(near)}  # fmt: skip
        if before:
            i = before[-1]
            entry["last_native_before"] = {
                "server": native.time[i].isoformat(),
                "utc": utc[i].isoformat(),
            }
        if after:
            i = after[0]
            entry["first_native_after"] = {
                "server": native.time[i].isoformat(),
                "utc": utc[i].isoformat(),
            }
        out.append(entry)
    return out


# --------------------------------------------------------------------------- indicators
INDICATORS = (
    ("ema20", "ema", 20),
    ("ema50", "ema", 50),
    ("rsi14", "rsi", 14),
    ("atr14", "atr", 14),
)


def _engine(
    high: Sequence[float], low: Sequence[float], close: Sequence[float]
) -> dict[str, ind.Series]:
    return {"ema20": ind.ema(close, 20), "ema50": ind.ema(close, 50), "rsi14": ind.rsi(close, 14),
            "atr14": ind.atr(high, low, close, 14)}  # fmt: skip


def _indicator_verdict(
    name: str, compared: int, worst: float, *, informational: bool = False
) -> str:
    """The C-01..C-03 rule of ``mt5_export.indicator_evidence``: ATR beyond tolerance is DOCUMENTED.
    Nothing compared: FAIL on the native bars (too short a warm-up), NOT_COMPARED for the derived view."""
    if informational and not compared:
        return "NOT_COMPARED"
    if compared and worst <= INDICATOR_TOLERANCE[name]:
        return "PASS"
    return "DOCUMENTED" if name == "atr14" and compared else "FAIL"


def _compare(name: str, ours: ind.Series, theirs: Sequence[float | None], rows: Sequence[int],
             server: Sequence[datetime], utc: Sequence[datetime], start: int,
             informational: bool = False) -> dict[str, Any]:  # fmt: skip
    """``rows[k]`` = the native row compared with our value ``ours[k]`` (k >= start; -1: no native row)."""
    found: list[tuple[float, int, float, float]] = []  # (abs diff, native row, ours, mt5)
    for k in range(start, len(ours)):
        mine, j = ours[k], rows[k]
        if j < 0 or mine is None:
            continue
        mt5 = theirs[j]
        if mt5 is None:
            continue
        found.append((abs(mine - mt5), j, mine, mt5))
    diffs = [f[0] for f in found]
    worst = max(diffs, default=0.0)
    top = sorted(found, key=lambda f: (-f[0], f[1]))[:WORST_ROWS]
    return {**_stats(diffs, INDICATOR_TOLERANCE[name]), "warmup_index": start,
            "verdict": _indicator_verdict(name, len(diffs), worst, informational=informational),
            "worst_rows": [{"server": server[j].isoformat(), "utc": utc[j].isoformat(), "techi": round(mine, 10),
                            "mt5": round(mt5, 10), "abs_diff": round(d, 10)} for d, j, mine, mt5 in top]}  # fmt: skip


def indicator_parity(m5: mt5_export.Export, native: mt5_export.Export, rule: str) -> dict[str, Any]:
    """MT5 EMA20 / EMA50 / RSI14 / ATR14 of the native export vs ``factory/indicators.py``:

    * ``on_native_bars``: the canonical formulas on the native bars (closed bars, applied price close),
      compared from the canonical warm-up index (``ready_from``) of the native series on;
    * ``on_aggregated_bars``: the canonical formulas on the reference candles (complete buckets of
      ``techi-aggregate/1``, in-sample, from the first M5 bar; M5: the registered bars), compared with the
      native MT5 value of the same UTC candle from the warm-up index of the aggregated series on. Dropped
      (incomplete) buckets change the derived series: this measures what research on derived bars sees.

    Point in time: every value at bar t uses bars 0..t only (``indicators`` module); no later bar is read."""
    _check_rule(rule)
    win = window(m5, rule)
    utc = _native_utc(native, rule, win)
    native_rows = list(range(native.rows))
    ours = _engine(native.high, native.low, native.close)
    on_native = {name: _compare(name, ours[name], native.mt5[name], native_rows, native.time, utc,
                                ind.ready_from(kind, n)) for name, kind, n in INDICATORS}  # fmt: skip
    target = TIMEFRAMES[native.meta["timeframe"]]
    refs, _, _ = reference(m5, rule, target, win)
    complete = [r for _, r in sorted(refs.items()) if r.complete]
    index = {t: i for i, t in enumerate(utc)}
    rows = [index.get(r.utc, -1) for r in complete]
    agg = _engine(
        [r.high for r in complete], [r.low for r in complete], [r.close for r in complete]
    )
    on_agg = {name: _compare(name, agg[name], native.mt5[name], rows, native.time, utc,
                             ind.ready_from(kind, n), True) for name, kind, n in INDICATORS}  # fmt: skip
    dropped = sum(1 for r in refs.values() if not r.complete)
    verdict = "FAIL" if any(v["verdict"] == "FAIL" for v in on_native.values()) else "PASS"
    agg_verdicts = {v["verdict"] for v in on_agg.values()}
    agg_verdict = next((x for x in ("FAIL", "NOT_COMPARED") if x in agg_verdicts), "PASS")
    return {
        "verdict": verdict, "tolerance": INDICATOR_TOLERANCE,
        "definitions": {"ema20": "iMA(20, 0, MODE_EMA, PRICE_CLOSE) vs indicators.ema(close, 20)",
                        "ema50": "iMA(50, 0, MODE_EMA, PRICE_CLOSE) vs indicators.ema(close, 50)",
                        "rsi14": "iRSI(14, PRICE_CLOSE) vs indicators.rsi(close, 14) (Wilder)",
                        "atr14": "iATR(14) vs indicators.atr(high, low, close, 14) (SMA of TR)"},
        "warmup_rule": "ready_from: EMA 10*n-1, RSI 10*n, ATR n bars of the series",
        "on_native_bars": on_native,
        "on_aggregated_bars": {**on_agg, "verdict": agg_verdict, "reference_dropped_buckets": dropped, "informational": True,
                               "note": "derived (or registered M5) candles start at the first M5 bar without the "
                                       "native warm-up, and dropped buckets are absent from the derived series"},
    }  # fmt: skip


# --------------------------------------------------------------------------- report
def report(m5_data: bytes, native_data: bytes, rule: str) -> dict[str, Any]:
    """The whole ``techi-native-parity/1`` report (deterministic; ``report_sha256`` = its identity)."""
    _check_rule(rule)
    m5, native = load(m5_data, native_data)
    win = window(m5, rule)
    check_read_range(m5, native, rule, win)  # G14: before anything is compared
    candles = candle_parity(m5, native, rule)
    indicators = indicator_parity(m5, native, rule)
    if "FAIL" in (candles["verdict"], indicators["verdict"]):
        verdict = "FAIL"
    elif "INVESTIGATE" in (candles["verdict"], candles["tick_volume"]["verdict"]):
        verdict = "INVESTIGATE"
    else:
        verdict = "PASS"
    body = {
        "format": METHOD, "verdict": verdict, "not_claimed": NOT_CLAIMED,
        "inputs": {"registered_m5": {"sha256": m5.sha256, "format": m5.format, "rows": m5.rows,
                                     "server": m5.meta.get("server"), "symbol": m5.meta.get("symbol")},
                   "native": {"sha256": native.sha256, "format": native.format, "rows": native.rows,
                              "header": dict(sorted(native.meta.items()))},
                   "rule": rule},
        "protocol": {"split": "60/30/10 by M5 bar index (protocol.split) on the registered M5 export",
                     "is_end_index": win.is_end, "is_first_bar_utc": win.first_utc.isoformat(),
                     "is_last_bar_utc": win.is_last_utc.isoformat(), "oos_from_utc": win.oos_from_utc.isoformat(),
                     "m5_prices_read": f"[0, {win.is_end})"},
        "tolerances": {"ohlc_points": PRICE_TOLERANCE_POINTS, "tick_volume": TICK_VOLUME_TOLERANCE,
                       "indicators": INDICATOR_TOLERANCE,
                       "export_offset_seconds": EXPORT_OFFSET_TOLERANCE_SECONDS},
        "candles": candles, "indicators": indicators,
    }  # fmt: skip
    return {**body, "report_sha256": sha256(body)}


def sha256(body: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def summary(rep: dict[str, Any]) -> dict[str, Any]:
    """The short view printed by the host command."""
    c, i = rep["candles"], rep["indicators"]
    return {"format": rep["format"], "verdict": rep["verdict"], "report_sha256": rep["report_sha256"],
            "target": c["target"], "native_sha256": rep["inputs"]["native"]["sha256"],
            "registered_m5_sha256": rep["inputs"]["registered_m5"]["sha256"], "rule": rep["inputs"]["rule"],
            "candles": {"verdict": c["verdict"], "reasons": c["reasons"], "compared_complete": c["compared_complete"],
                        "matched_within_tolerance": c["matched_within_tolerance"],
                        "alignment": c["alignment"], "classes": {k: v["count"] for k, v in c["classes"].items() if v["count"]},
                        "ohlc_max_points": {f: s["max"] for f, s in c["ohlc_points"].items()}},
            "tick_volume": c["tick_volume"]["verdict"],
            "indicators_on_native": {k: {"verdict": v["verdict"], "max": v["max"], "compared": v["compared"]}
                                     for k, v in i["on_native_bars"].items()},
            "indicators_on_aggregated": {k: {"verdict": v["verdict"], "max": v["max"], "compared": v["compared"]}
                                         for k, v in i["on_aggregated_bars"].items() if isinstance(v, dict)}}  # fmt: skip
