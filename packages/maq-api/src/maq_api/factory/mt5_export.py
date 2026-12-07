"""Strategy Factory SF-2: read a ``techi-mt5-export/1`` file (tools/mt5/TechiFactoryExport.mq5).

``techi-mt5-export/2`` (tools/mt5/TechiNativeExport.mq5) is the NATIVE M5/M15/H1 export for the
parity checks of ``factory/native_parity.py``: the same columns, plus a stricter header (row count,
first/last bar, export interval, symbol specification, time-zone provenance). It is read only when a
caller asks for it (``parse(data, formats=FORMATS)``): ``parse(data)`` accepts format 1 only, so the
registered evidence path (``evidence-mt5``, market research, backtests) is unchanged.

The ``spread_points`` column is ``MqlRates.spread`` as the broker reports it for the bar (MetaQuotes documents it only
as "Spread"; points of the symbol where the header's digits/point establish the unit). It is NOT a tick-level bid/ask
spread and NOT an observed execution cost; its equality with the bar's minimum tick spread was observed on an IC Markets
2024-2025 sample only (SF-2C review) and is unverified for other periods (``techi-bar-spread/2``, ``research.datasets``).

The file holds closed bars in broker server time, the bar spread in points, the terminal's own
iMA(20/50 EMA), iRSI(14) and iATR(14) values and the symbol specification. This module only
reads and checks it: the quality report of the dataset register, the indicator evidence of
C-01/C-02/C-03 (canonical formulas vs MT5, tolerances approved 2026-11-23) and the bid-basis
evidence of C-07 (bar closes vs the bid quotes this system recorded). Nothing is traded.
"""

from __future__ import annotations

import csv
import hashlib
import io
import statistics
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, BinaryIO

from maq_api.factory import indicators as ind

FORMAT = "techi-mt5-export/1"
FORMAT_NATIVE = (
    "techi-mt5-export/2"  # TechiNativeExport.mq5 (native parity; never a registered dataset)
)
FORMATS = (FORMAT, FORMAT_NATIVE)
#: A6 acquisition: M1 bid bars DERIVED from a third-party tick feed (``research/acquisition``). Never a broker or
#: DEMO-account export: no account kind, no indicator columns, times in UTC as the SOURCE declares them. Accepted
#: only where a caller names it (the A6 dataset register; the research engine runner with techi-research-costs/2,
#: an approved clock rule and the modeled spread, never the spread column).
FORMAT_THIRD_PARTY = "techi-thirdparty-bars/1"
#: utc_source_declared: converted from the source's declared clock (A6 sample, superseded); utc_rule_normalized:
#: converted by a versioned, evidence-derived clock rule (``clock_rule`` header)
THIRD_PARTY_TIME_BASES = ("utc_source_declared", "utc_rule_normalized")
THIRD_PARTY_REQUIRED = ("source", "source_kind", "source_sha256", "symbol", "timeframe", "digits", "point",
                        "time_basis", "timezone_derivation", "price_basis", "first_bar", "last_bar", "rows",
                        "requested_from", "requested_to", "exporter")  # fmt: skip
NATIVE_TIMEFRAMES = ("PERIOD_M5", "PERIOD_M15", "PERIOD_H1")
# format 2: every key below must be present (format 1 keeps its own, older list)
NATIVE_REQUIRED = ("company", "server", "account_kind", "symbol", "timeframe", "digits", "point",
                   "contract_size", "tick_size", "tick_value", "exported_server_time", "exported_gmt",
                   "server_minus_gmt_seconds_at_export", "time_basis", "requested_from", "requested_to",
                   "first_bar", "last_bar", "rows", "forming_bar_excluded", "exporter")  # fmt: skip
COLUMNS = ("time", "open", "high", "low", "close", "tick_volume", "spread_points", "real_volume",
           "mt5_ema20", "mt5_ema50", "mt5_rsi14", "mt5_atr14")  # fmt: skip
TIMEFRAME_MINUTES = {"PERIOD_M1": 1, "PERIOD_M5": 5, "PERIOD_M15": 15, "PERIOD_M30": 30,
                     "PERIOD_H1": 60, "PERIOD_H4": 240, "PERIOD_D1": 1440}  # fmt: skip
# approved 2026-11-23 (CONDITIONAL GO): EMA 0.01 USD/oz, RSI 0.1 point; ATR: measured and documented
TOLERANCE = {"ema20": 0.01, "ema50": 0.01, "rsi14": 0.1, "atr14": 0.01}
MAX_BYTES = 200 * 1024 * 1024


class ExportError(ValueError):
    pass


@dataclass(frozen=True)
class Export:
    sha256: str
    meta: dict[str, str]
    time: list[datetime]  # broker server time (naive)
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    spread_points: list[int]
    mt5: dict[str, list[float | None]]
    # read since the native-parity tooling (both formats); never part of a bar's identity elsewhere.
    # Format 1: None where a field is not an integer (format 1 never validated these columns).
    tick_volume: list[int | None] = field(default_factory=list)
    real_volume: list[int | None] = field(default_factory=list)

    @property
    def format(self) -> str:
        return self.meta["format"]

    @property
    def rows(self) -> int:
        return len(self.time)

    @property
    def timeframe_minutes(self) -> int:
        return TIMEFRAME_MINUTES[self.meta["timeframe"]]

    @property
    def server_offset(self) -> timedelta:
        return timedelta(seconds=int(self.meta["server_minus_gmt_seconds_at_export"]))


def _int_or_none(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def parse(data: bytes, *, formats: tuple[str, ...] = (FORMAT,)) -> Export:
    """Read an export. ``formats``: the accepted formats (default: format 1 only, the registered
    evidence path); the native parity tooling passes ``FORMATS``."""
    if not set(formats) <= {*FORMATS, FORMAT_THIRD_PARTY}:
        raise ExportError(f"unknown export formats {formats!r}")
    if len(data) > MAX_BYTES:
        raise ExportError("file larger than 200 MB")
    digest = hashlib.sha256(data).hexdigest()
    text = data.decode("utf-8-sig") if data[:3] == b"\xef\xbb\xbf" else data.decode("latin-1")
    meta: dict[str, str] = {}
    body: list[str] = []
    # IC-2a audit: the header (and so the broker server) is written once, before the column line;
    # a repeated key or a "#" line among the bars would silently relabel the file: refused
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("#"):
            if body:
                raise ExportError(f"line {number}: a header line after the column header")
            key, _, value = line[1:].strip().partition("=")
            key = key.strip()
            if key in meta:
                raise ExportError(f"line {number}: header {key} given twice")
            meta[key] = value.strip()
        elif line.strip():
            body.append(line)
    fmt = meta.get("format")
    if fmt not in formats:
        if fmt == FORMAT_NATIVE:
            raise ExportError(f"a {FORMAT_NATIVE} (native parity) file is not accepted here: "
                              "use maq-api factory native-parity")  # fmt: skip
        raise ExportError(f"not a {' or '.join(formats)} file")
    native = fmt == FORMAT_NATIVE
    third_party = fmt == FORMAT_THIRD_PARTY
    if third_party:
        if "account_kind" in meta:
            raise ExportError("third-party bars never claim an account kind")
        if (
            meta.get("source_kind") != "third_party"
            or meta.get("time_basis") not in THIRD_PARTY_TIME_BASES
        ):
            raise ExportError(
                "third-party bars: source_kind=third_party and time_basis in "
                + "/".join(THIRD_PARTY_TIME_BASES)
            )
        if meta["time_basis"] == "utc_rule_normalized" and not meta.get("clock_rule"):
            raise ExportError("utc_rule_normalized bars must name their clock_rule")
    elif meta.get("account_kind") != "demo":
        raise ExportError("the export must come from a DEMO account")
    if meta.get("timeframe") not in TIMEFRAME_MINUTES:
        raise ExportError(f"unknown timeframe {meta.get('timeframe')!r}")
    for key in (
        NATIVE_REQUIRED
        if native
        else THIRD_PARTY_REQUIRED
        if third_party
        else ("symbol", "digits", "point", "server_minus_gmt_seconds_at_export")
    ):
        if key not in meta:
            raise ExportError(f"header {key} missing")
    if native and meta["timeframe"] not in NATIVE_TIMEFRAMES:
        raise ExportError(f"a {FORMAT_NATIVE} file is M5, M15 or H1, not {meta['timeframe']}")
    reader = csv.reader(io.StringIO("\n".join(body)))
    header = next(reader, None)
    if header is None or tuple(h.strip() for h in header) != COLUMNS:
        raise ExportError(f"columns must be {','.join(COLUMNS)}")
    cols: dict[str, list[Any]] = {c: [] for c in COLUMNS}
    for number, row in enumerate(reader, start=2):
        if len(row) != len(COLUMNS):
            raise ExportError(f"row {number}: {len(row)} fields")
        try:
            cols["time"].append(datetime.strptime(row[0].strip(), "%Y.%m.%d %H:%M:%S"))
            for i, name in enumerate(("open", "high", "low", "close"), start=1):
                cols[name].append(float(row[i]))
            cols["spread_points"].append(int(row[6]))
            if native or third_party:  # the volumes are integers (format 1 never checked them)
                cols["tick_volume"].append(int(row[5]))
                cols["real_volume"].append(int(row[7]))
            else:
                cols["tick_volume"].append(_int_or_none(row[5].strip()))
                cols["real_volume"].append(_int_or_none(row[7].strip()))
            for i, name in enumerate(("mt5_ema20", "mt5_ema50", "mt5_rsi14", "mt5_atr14"), start=8):
                cols[name].append(float(row[i]) if row[i].strip() else None)
        except ValueError as error:
            raise ExportError(f"row {number}: {error}") from None
    if not cols["time"]:
        raise ExportError("no bars")
    if native or third_party:
        _check_native_header(meta, cols["time"], third_party=third_party)
    return Export(sha256=digest, meta=meta, time=cols["time"], open=cols["open"], high=cols["high"],
                  low=cols["low"], close=cols["close"], spread_points=cols["spread_points"],
                  mt5={k[4:]: cols[k] for k in ("mt5_ema20", "mt5_ema50", "mt5_rsi14", "mt5_atr14")},
                  tick_volume=cols["tick_volume"], real_volume=cols["real_volume"])  # fmt: skip


def _check_native_header(
    meta: dict[str, str], times: list[datetime], *, third_party: bool = False
) -> None:
    """Format 2 and third-party bars: the header must describe the bars below it (row count, first/last bar)."""
    try:
        rows = int(meta["rows"])
    except ValueError:
        raise ExportError(f"header rows={meta['rows']!r} is not an integer") from None
    if rows != len(times):
        raise ExportError(
            f"header rows={rows} but the file holds {len(times)} bars (cut or edited file)"
        )
    for key, when in (("first_bar", times[0]), ("last_bar", times[-1])):
        try:
            stated = datetime.strptime(meta[key], "%Y.%m.%d %H:%M:%S")
        except ValueError:
            raise ExportError(f"header {key}={meta[key]!r} is not a server time") from None
        if stated != when:
            raise ExportError(f"header {key}={meta[key]} is not the bar {when:%Y.%m.%d %H:%M:%S}")
    if third_party:
        return
    if meta["forming_bar_excluded"] != "true":
        raise ExportError("the export must exclude the forming bar (forming_bar_excluded=true)")
    if meta["time_basis"] != "broker_server_time":
        raise ExportError("time_basis must be broker_server_time")


def quality(export: Export) -> dict[str, Any]:
    """The dataset register's quality report (nothing is filled or dropped)."""
    step = timedelta(minutes=export.timeframe_minutes)
    duplicates = non_increasing = bad_ohlc = 0
    gaps: list[tuple[datetime, timedelta]] = []
    for i, t in enumerate(export.time):
        o, h, lo, c = export.open[i], export.high[i], export.low[i], export.close[i]
        if not (lo <= min(o, c) and h >= max(o, c) and lo > 0):
            bad_ohlc += 1
        if i:
            delta = t - export.time[i - 1]
            if delta == timedelta(0):
                duplicates += 1
            elif delta < timedelta(0):
                non_increasing += 1
            elif delta > step:
                gaps.append((export.time[i - 1], delta))
    weekend = [g for g in gaps if g[1] >= timedelta(hours=24)]
    intraday = [g for g in gaps if g[1] < timedelta(hours=24)]
    spreads = export.spread_points
    m = export.meta
    return {
        "broker": {"company": m.get("company"), "server": m.get("server"), "account_kind": m.get("account_kind"),
                   "terminal_build": m.get("terminal_build"), "exporter": m.get("exporter")},
        "symbol_spec": {k: m.get(k) for k in ("symbol", "digits", "point", "contract_size", "tick_size",
                        "tick_value", "volume_min", "volume_step", "currency_profit", "swap_mode",
                        "swap_long", "swap_short", "swap_rollover3days")},
        "export_interval": {"requested_from": m.get("requested_from"), "requested_to": m.get("requested_to"),
                            "first_bar_server": export.time[0].isoformat(),
                            "last_bar_server": export.time[-1].isoformat()},
        "timezone": timezone_meta(export),
        "rows": export.rows, "first_bar": export.time[0].isoformat(), "last_bar": export.time[-1].isoformat(),
        "time_basis": export.meta.get("time_basis"), "duplicates": duplicates,
        "non_increasing": non_increasing, "bad_ohlc": bad_ohlc,
        "gaps_over_24h": len(weekend), "gaps_under_24h": len(intraday),
        "largest_intraday_gap_minutes": max((g[1].total_seconds() / 60 for g in intraday), default=0),
        "spread_points": {"median": statistics.median(spreads), "max": max(spreads),
                          "zero": sum(1 for s in spreads if s == 0)},
        "ok": duplicates == 0 and non_increasing == 0 and bad_ohlc == 0,
    }  # fmt: skip


def timezone_meta(export: Export) -> dict[str, Any]:
    """What the export tells about time: only the offset at the export. The historical rule is
    never assumed (no GMT+2/GMT+3 guess): it stays TIMEZONE_UNVERIFIED until D-SF-9 evidence."""
    m = export.meta
    if m.get("time_basis") == "utc_rule_normalized":
        return {"status": "RULE_NORMALIZED_UNCONFIRMED", "time_basis": m.get("time_basis"),
                "clock_rule": m.get("clock_rule"), "timezone_derivation": m.get("timezone_derivation"),
                "excluded_duplicate_rows": m.get("excluded_duplicate_rows"),
                "note": "bar times are UTC as converted by a versioned, evidence-derived clock rule; until the operator "
                        "confirms the rule (fixed_utc) no UTC window is claimed"}  # fmt: skip
    if m.get("time_basis") == "utc_source_declared":
        return {"status": "SOURCE_DECLARED_UNVERIFIED", "time_basis": m.get("time_basis"),
                "timezone_derivation": m.get("timezone_derivation"),
                "note": "bar times are UTC as converted from the SOURCE's declared clock; until the operator verifies "
                        "the declaration (rule fixed_utc) no UTC window is claimed"}  # fmt: skip
    return {"status": "TIMEZONE_UNVERIFIED", "time_basis": m.get("time_basis"),
            "server_minus_gmt_seconds_at_export": (
                int(m["server_minus_gmt_seconds_at_export"])
                if "server_minus_gmt_seconds_at_export" in m
                else None
            ),
            "exported_server_time": m.get("exported_server_time"), "exported_gmt": m.get("exported_gmt"),
            "note": "bar times are broker server time; a UTC conversion for the whole history needs the "
                    "broker's verified time-zone rule (D-SF-9)"}  # fmt: skip


def indicator_evidence(export: Export) -> dict[str, Any]:
    """C-01/C-02/C-03: canonical indicators vs the terminal's, after the warm-up."""
    ours = {
        "ema20": (ind.ema(export.close, 20), ind.ready_from("ema", 20)),
        "ema50": (ind.ema(export.close, 50), ind.ready_from("ema", 50)),
        "rsi14": (ind.rsi(export.close, 14), ind.ready_from("rsi", 14)),
        "atr14": (ind.atr(export.high, export.low, export.close, 14), ind.ready_from("atr", 14)),
    }  # fmt: skip
    out: dict[str, Any] = {}
    for name, (values, start) in ours.items():
        worst, at, compared = 0.0, None, 0
        for i in range(start, export.rows):
            mine, theirs = values[i], export.mt5[name][i]
            if mine is None or theirs is None:
                continue
            compared += 1
            diff = abs(mine - theirs)
            if diff > worst:
                worst, at = diff, export.time[i].isoformat()
        within = compared > 0 and worst <= TOLERANCE[name]
        verdict = "PASS" if within else ("DOCUMENTED" if name == "atr14" and compared else "FAIL")
        out[name] = {"compared": compared, "max_abs_diff": round(worst, 10), "at": at,
                     "tolerance": TOLERANCE[name], "verdict": verdict}  # fmt: skip
    out["verdict"] = (
        "FAIL" if any(v["verdict"] == "FAIL" for k, v in out.items() if k != "verdict") else "PASS"
    )
    return out


def utc_times(export: Export) -> list[datetime]:
    """Bar times in UTC with the server offset measured at the export. Valid only near the export
    date (a DST change moves the offset): C-07 uses the most recent bars only."""
    return [(t - export.server_offset).replace(tzinfo=UTC) for t in export.time]


# C-07 thresholds (operator decision 2026-11-23): bid bars hold every recorded bid inside their
# high/low; the ask (bid + spread) must leave the range above the high at least once.
BID_INSIDE_MIN = 0.999
MIN_BARS, MIN_QUOTES = 100, 1000


def _containment(export: Export, quotes: list[tuple[datetime, float, float]], offset: timedelta,
                 horizon: datetime) -> dict[str, Any]:  # fmt: skip
    step = export.timeframe_minutes
    index = {(t - offset).replace(tzinfo=UTC): i for i, t in enumerate(export.time)}
    c: dict[str, Any] = {"quotes": 0, "bid_inside": 0, "bid_above_high": 0, "bid_below_low": 0,
                         "ask_above_high": 0, "ask_below_low": 0}  # fmt: skip
    bars: set[int] = set()
    for qt, bid, ask in quotes:
        if qt < horizon:
            continue
        start = qt.replace(second=0, microsecond=0) - timedelta(minutes=qt.minute % step)
        if step >= 60:
            start = start.replace(minute=0) - timedelta(hours=start.hour % (step // 60))
        i = index.get(start)
        if i is None:
            continue
        lo, hi = export.low[i], export.high[i]
        bars.add(i)
        c["quotes"] += 1
        if lo - 1e-9 <= bid <= hi + 1e-9:
            c["bid_inside"] += 1
        c["bid_above_high"] += bid > hi + 1e-9
        c["bid_below_low"] += bid < lo - 1e-9
        c["ask_above_high"] += ask > hi + 1e-9
        c["ask_below_low"] += ask < lo - 1e-9
    c["bars"] = len(bars)
    c["bid_inside_share"] = round(c["bid_inside"] / c["quotes"], 6) if c["quotes"] else 0.0
    return c


def legacy_close_proximity(export: Export, quotes: list[tuple[datetime, float, float]],
                           recent_days: int = 14) -> dict[str, Any]:  # fmt: skip
    """The first C-07 method (replaced 2026-11-23, kept for the record, never used for a verdict on
    C-07): for recent bars, the bar close is compared with the last recorded bid and ask in the last
    30 s before the bar's end. Too noisy with 10-second samples (gold moves more than half a spread
    in seconds); its result is stored next to the containment result as information only."""
    if not quotes:
        return {
            "method": "close_proximity",
            "verdict": "INCONCLUSIVE",
            "reason": "no recorded quotes",
        }
    step = timedelta(minutes=export.timeframe_minutes)
    times = utc_times(export)
    horizon = times[-1] - timedelta(days=recent_days)
    ordered = sorted(quotes)
    qi, last = 0, None
    near_bid = near_ask = compared = 0
    for i, t in enumerate(times):
        if t < horizon:
            continue
        end = t + step
        while qi < len(ordered) and ordered[qi][0] < end:
            last = ordered[qi]
            qi += 1
        if last is None or end - last[0] > timedelta(seconds=30):
            continue
        compared += 1
        if abs(export.close[i] - last[1]) <= abs(export.close[i] - last[2]):
            near_bid += 1
        else:
            near_ask += 1
    if compared < 100:
        return {"method": "close_proximity", "verdict": "INCONCLUSIVE", "compared": compared,
                "reason": "fewer than 100 overlapping bars"}  # fmt: skip
    share = near_bid / compared
    return {"method": "close_proximity", "verdict": "PASS" if share >= 0.95 else "FAIL", "compared": compared,
            "closer_to_bid": near_bid, "closer_to_ask": near_ask, "share_bid": round(share, 4),
            "informational_only": True}  # fmt: skip


def _bid_basis_containment(export: Export, quotes: list[tuple[datetime, float, float]],
                           recent_days: int = 14) -> dict[str, Any]:  # fmt: skip
    """C-07 (method of 2026-11-23): are the bars bid bars? Every recorded quote (broker tick time)
    is placed in its bar. Bid bars contain every recorded bid within their high/low, while the ask
    leaves the range above the high now and then. PASS needs >= 99.9 % of the bids inside, at least
    one ask above a high, no bid outside below a low, >= 100 bars and >= 1000 quotes, and the time
    alignment of the export offset must be the best of offset and offset +/- 1 h (only the last
    ``recent_days`` before the export are used: the offset is the one measured at the export)."""
    offset = export.server_offset
    if not quotes:
        return {
            **_base(export),
            "verdict": "INCONCLUSIVE",
            "reason": "no recorded quotes overlap the export",
        }
    horizon = utc_times(export)[-1] - timedelta(days=recent_days)
    main = _containment(export, quotes, offset, horizon)
    alignment = {f"{int((offset + d).total_seconds() // 3600):+d}h": _containment(export, quotes, offset + d, horizon)["bid_inside_share"]
                 for d in (timedelta(hours=-1), timedelta(hours=1))}  # fmt: skip
    return _verdict(export, main, alignment)


def _base(export: Export) -> dict[str, Any]:
    return {"method": "containment", "server_offset_seconds": int(export.server_offset.total_seconds()),
            "thresholds": {"bid_inside_min": BID_INSIDE_MIN, "min_bars": MIN_BARS, "min_quotes": MIN_QUOTES}}  # fmt: skip


def _verdict(export: Export, main: dict[str, Any], alignment: dict[str, float]) -> dict[str, Any]:
    """The C-07 thresholds on the counts at the export offset and at offset +/- 1 h."""
    offset = export.server_offset
    base = _base(export)
    result = {
        **base,
        **main,
        "alignment_bid_inside_share": {
            f"{int(offset.total_seconds() // 3600):+d}h": main["bid_inside_share"],
            **alignment,
        },
    }
    if main["bars"] < MIN_BARS or main["quotes"] < MIN_QUOTES:
        return {
            **result,
            "verdict": "INCONCLUSIVE",
            "reason": "fewer than 100 bars or 1000 quotes overlap",
        }
    if any(v >= main["bid_inside_share"] for v in alignment.values()):
        return {
            **result,
            "verdict": "INCONCLUSIVE",
            "reason": "the export offset is not the best time alignment",
        }
    ok = (
        main["bid_inside_share"] >= BID_INSIDE_MIN
        and main["ask_above_high"] > 0
        and main["bid_below_low"] == 0
    )
    return {**result, "verdict": "PASS" if ok else "FAIL"}


@dataclass(frozen=True)
class Ticks:
    """An MT5 tick export (Symbols -> Ticks -> Export) of the same server as a bars export."""

    sha256: str
    quotes: list[tuple[datetime, float, float]]  # (UTC with the export's offset, bid, ask)
    rows: int
    skipped: int  # rows before both sides were known, or without a bid/ask change

    def summary(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "rows": self.rows, "quotes": len(self.quotes),
                "skipped": self.skipped,
                "first": self.quotes[0][0].isoformat() if self.quotes else None,
                "last": self.quotes[-1][0].isoformat() if self.quotes else None}  # fmt: skip


def parse_ticks(data: bytes, export: Export) -> Ticks:
    """Read an MT5 tick export (tab separated ``<DATE> <TIME> <BID> <ASK> <LAST> <VOLUME> <FLAGS>``,
    broker server time with milliseconds; an empty BID or ASK means "unchanged"). The times are
    moved to UTC with the bars export's offset: use ticks from the days just before the export."""
    if len(data) > MAX_BYTES:
        raise ExportError("tick file larger than 200 MB")
    digest = hashlib.sha256(data).hexdigest()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16")
    else:
        text = data.decode("utf-8-sig") if data[:3] == b"\xef\xbb\xbf" else data.decode("latin-1")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ExportError("empty tick file")
    head = [h.strip().strip("<>").upper() for h in lines[0].split("\t")]
    if not {"DATE", "TIME", "BID", "ASK"} <= set(head):
        raise ExportError("tick columns must include <DATE> <TIME> <BID> <ASK> (MT5 tick export)")
    di, ti, bi, ai = (head.index(k) for k in ("DATE", "TIME", "BID", "ASK"))
    offset = export.server_offset
    bid = ask = None
    quotes: list[tuple[datetime, float, float]] = []
    skipped = 0
    for number, line in enumerate(lines[1:], start=2):
        p = line.split("\t")
        if len(p) <= max(di, ti, bi, ai):
            raise ExportError(f"tick row {number}: {len(p)} fields")
        try:
            stamp = f"{p[di].strip()} {p[ti].strip()}"
            when = datetime.strptime(
                stamp, "%Y.%m.%d %H:%M:%S.%f" if "." in p[ti] else "%Y.%m.%d %H:%M:%S"
            )
            changed = False
            if p[bi].strip():
                bid, changed = float(p[bi]), True
            if p[ai].strip():
                ask, changed = float(p[ai]), True
        except ValueError as error:
            raise ExportError(f"tick row {number}: {error}") from None
        if not changed or bid is None or ask is None:
            skipped += 1
            continue
        quotes.append(((when - offset).replace(tzinfo=UTC), bid, ask))
    if not quotes:
        raise ExportError("no ticks with both bid and ask")
    quotes.sort(key=lambda q: q[0])
    return Ticks(sha256=digest, quotes=quotes, rows=len(lines) - 1, skipped=skipped)


def _text_lines(stream: Any) -> Iterator[str]:
    """Lines of a tick file, decoded by its BOM (UTF-16 / UTF-8) or as latin-1, one at a time."""
    head = stream.read(4)
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = io.TextIOWrapper(
            io.BufferedReader(_Prefixed(head, stream)), encoding="utf-16", newline=None
        )
    elif head[:3] == b"\xef\xbb\xbf":
        text = io.TextIOWrapper(
            io.BufferedReader(_Prefixed(head, stream)), encoding="utf-8-sig", newline=None
        )
    else:
        text = io.TextIOWrapper(
            io.BufferedReader(_Prefixed(head, stream)), encoding="latin-1", newline=None
        )
    yield from text


class _Prefixed(io.RawIOBase):
    """``stream`` with ``prefix`` (the bytes already read) put back in front."""

    def __init__(self, prefix: bytes, stream: Any) -> None:
        self._prefix, self._stream = prefix, stream

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        if self._prefix:
            n = min(len(buffer), len(self._prefix))
            buffer[:n], self._prefix = self._prefix[:n], self._prefix[n:]
            return n
        data = self._stream.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


class _Hashing(io.RawIOBase):
    """Reads ``stream`` and hashes every byte on the way (the tick file's sha256)."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream, self.sha = stream, hashlib.sha256()

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        data = self._stream.read(len(buffer))
        self.sha.update(data)
        buffer[: len(data)] = data
        return len(data)

    def read(self, size: int = -1) -> bytes:
        data = self._stream.read(size)
        self.sha.update(data)
        return data


def bid_basis_from_ticks(export: Export, stream: BinaryIO,
                         recent_days: int = 14) -> tuple[dict[str, Any], dict[str, Any]]:  # fmt: skip
    """C-07 from an MT5 tick export **streamed** (never loaded whole; IC-2a follow-up 2026-11-24).
    Same counts and verdict as ``bid_basis_evidence(export, parse_ticks(...).quotes)``: one pass
    places every tick (server clock) in its bar at the export offset and at +/- 1 h, and keeps only
    the last tick of each bar for the informational close-proximity result."""
    hashing = _Hashing(stream)
    lines = _text_lines(hashing)
    header = next(lines, "")
    head = [h.strip().strip("<>").upper() for h in header.rstrip("\r\n").split("\t")]
    if not {"DATE", "TIME", "BID", "ASK"} <= set(head):
        raise ExportError("tick columns must include <DATE> <TIME> <BID> <ASK> (MT5 tick export)")
    di, ti, bi, ai = (head.index(k) for k in ("DATE", "TIME", "BID", "ASK"))
    need = max(di, ti, bi, ai)
    step = export.timeframe_minutes
    index = {t: i for i, t in enumerate(export.time)}
    horizon = export.time[-1] - timedelta(days=recent_days)  # server clock (same as UTC - offset)
    shifts = {"main": timedelta(0), "-1h": timedelta(hours=-1), "+1h": timedelta(hours=1)}
    counts: dict[str, dict[str, Any]] = {k: {"quotes": 0, "bid_inside": 0, "bid_above_high": 0, "bid_below_low": 0,
                  "ask_above_high": 0, "ask_below_low": 0, "bars": set()} for k in shifts}  # fmt: skip
    last_in_bar: dict[int, tuple[datetime, float, float]] = {}
    bid = ask = None
    rows = skipped = 0
    first = last = None
    for number, line in enumerate(lines, start=2):
        line = line.rstrip("\r\n")
        if not line.strip():
            continue
        rows += 1
        p = line.split("\t")
        if len(p) <= need:
            raise ExportError(f"tick row {number}: {len(p)} fields")
        try:
            stamp = f"{p[di].strip()} {p[ti].strip()}"
            when = datetime.strptime(
                stamp, "%Y.%m.%d %H:%M:%S.%f" if "." in p[ti] else "%Y.%m.%d %H:%M:%S"
            )
            changed = False
            if p[bi].strip():
                bid, changed = float(p[bi]), True
            if p[ai].strip():
                ask, changed = float(p[ai]), True
        except ValueError as error:
            raise ExportError(f"tick row {number}: {error}") from None
        if not changed or bid is None or ask is None:
            skipped += 1
            continue
        first = when if first is None or when < first else first
        last = when if last is None or when > last else last
        start = when.replace(second=0, microsecond=0) - timedelta(minutes=when.minute % step)
        if step >= 60:
            start = start.replace(minute=0) - timedelta(hours=start.hour % (step // 60))
        i0 = index.get(start)
        if i0 is not None:
            prev = last_in_bar.get(i0)
            if prev is None or when >= prev[0]:
                last_in_bar[i0] = (when, bid, ask)
        if when < horizon:
            continue
        for key, shift in shifts.items():
            i = index.get(start + shift)
            if i is None:
                continue
            c, lo, hi = counts[key], export.low[i], export.high[i]
            c["bars"].add(i)
            c["quotes"] += 1
            c["bid_inside"] += lo - 1e-9 <= bid <= hi + 1e-9
            c["bid_above_high"] += bid > hi + 1e-9
            c["bid_below_low"] += bid < lo - 1e-9
            c["ask_above_high"] += ask > hi + 1e-9
            c["ask_below_low"] += ask < lo - 1e-9
    if first is None or last is None:
        raise ExportError("no ticks with both bid and ask")
    for c in counts.values():
        c["bars"] = len(c["bars"])
        c["bid_inside_share"] = round(c["bid_inside"] / c["quotes"], 6) if c["quotes"] else 0.0
    offset = export.server_offset
    hours = int(offset.total_seconds() // 3600)
    if not counts["main"]["quotes"]:
        result = {
            **_base(export),
            "verdict": "INCONCLUSIVE",
            "reason": "no recorded quotes overlap the export",
        }
    else:
        result = _verdict(export, counts["main"],
                          {f"{hours - 1:+d}h": counts["-1h"]["bid_inside_share"],
                           f"{hours + 1:+d}h": counts["+1h"]["bid_inside_share"]})  # fmt: skip
    result["legacy_close_proximity"] = _legacy_from_last(export, last_in_bar, recent_days)
    summary = {"sha256": hashing.sha.hexdigest(), "rows": rows, "quotes": rows - skipped, "skipped": skipped,
               "first": (first - offset).replace(tzinfo=UTC).isoformat(),
               "last": (last - offset).replace(tzinfo=UTC).isoformat(), "streamed": True}  # fmt: skip
    return result, summary


def _legacy_from_last(export: Export, last_in_bar: dict[int, tuple[datetime, float, float]],
                      recent_days: int) -> dict[str, Any]:  # fmt: skip
    """``legacy_close_proximity`` from the last tick of each bar (information only)."""
    if not last_in_bar:
        return {
            "method": "close_proximity",
            "verdict": "INCONCLUSIVE",
            "reason": "no recorded quotes",
        }
    step = timedelta(minutes=export.timeframe_minutes)
    horizon = export.time[-1] - timedelta(days=recent_days)
    near_bid = near_ask = compared = 0
    for i, t in enumerate(export.time):
        if t < horizon or i not in last_in_bar:
            continue
        when, bid, ask = last_in_bar[i]
        if t + step - when > timedelta(seconds=30):
            continue
        compared += 1
        if abs(export.close[i] - bid) <= abs(export.close[i] - ask):
            near_bid += 1
        else:
            near_ask += 1
    if compared < 100:
        return {"method": "close_proximity", "verdict": "INCONCLUSIVE", "compared": compared,
                "reason": "fewer than 100 overlapping bars"}  # fmt: skip
    share = near_bid / compared
    return {"method": "close_proximity", "verdict": "PASS" if share >= 0.95 else "FAIL", "compared": compared,
            "closer_to_bid": near_bid, "closer_to_ask": near_ask, "share_bid": round(share, 4),
            "informational_only": True}  # fmt: skip


def bid_basis_evidence(export: Export, quotes: list[tuple[datetime, float, float]],
                       recent_days: int = 14) -> dict[str, Any]:  # fmt: skip
    """C-07: the containment verdict, with the legacy close-proximity result kept beside it
    (``legacy_close_proximity``, information only: it never decides C-07)."""
    result = _bid_basis_containment(export, quotes, recent_days)
    result["legacy_close_proximity"] = legacy_close_proximity(export, quotes, recent_days)
    return result
