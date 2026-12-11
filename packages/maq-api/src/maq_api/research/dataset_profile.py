"""WS-C: the dataset profile ``techi-dataset-profile/1`` of one dataset file (read-only, no DB, no writes).

A profile describes a registered (or registrable) bar file without changing, filling or guessing anything:

* identity: source, instrument, timeframe, broker, sha256 of the file and of its ``#`` header, the register key the
  A6 register would give it (``ds-<sha256[:16]>``);
* coverage: first / last bar (server clock and UTC), expected bars under the frozen ``xau-ny17-schedule/1`` trading
  schedule versus the bars present;
* missing-bar gaps classified as ``weekend`` / ``session_close`` (every missing slot lies outside the schedule) or
  ``unexplained`` (at least one missing slot inside it: holidays and early closes included; the documented closure
  calendar of the research engine is NOT consulted here);
* duplicates / non-increasing / impossible OHLC (``factory.mt5_export.quality``), spread availability (the MT5
  broker-reported bar spread field, ``techi-bar-spread/2``, or none for third-party bars), tick availability (none:
  bar data);
* the time-zone / DST rule used (``factory.timezone``; without a VERIFIED D-SF-9 rule an MT5 export stays on the
  server clock: no UTC window, no session, no expected-bar count);
* the regime distribution (``research.regimes``: decision-time and retrospective kinds, apart);
* compatibility (``research.resolution``: capabilities and strategy timeframes, the ONE rule);
* intended purpose / span class (``research.spans``, the ONE register).

The protected hold-out is never read: ``read_guarded`` reads the ``#`` header ONE BYTE AT A TIME, refuses it with
``datasets.holdout_guard`` (3 h margin) and only then reads the rows; the parsed bars are checked again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.research import datasets, regimes, resolution, spans
from maq_api.research.jobs import PROTECTED_FROM

FORMAT: Final = "techi-dataset-profile/1"
BUILDER: Final = "ws-c-dataset-profile/1"
SCHEDULE: Final = {
    "id": "xau-ny17-schedule/1",
    "clock": "America/New_York",
    "weekly": "open Sunday 18:00 -> close Friday 17:00 New York",
    "daily_break": "17:00-18:00 New York, Monday to Thursday",
    "holidays": "not modelled: holiday closures and early closes appear as unexplained gaps",
}
NEW_YORK: Final = ZoneInfo("America/New_York")
MAX_LISTED_GAPS: Final = 20
MAX_HEADER_LINES: Final = 200
CHUNK: Final = 1 << 20

PURPOSE: Final = {
    ("D", "in_use"): "development (authorized, generator-visible)",
    (
        "D",
        "reserved",
    ): "development robustness (reserved D: executable for development jobs, not generator-visible)",
    (
        "V",
        "reserved",
    ): "candidate validation (protected: never development, generation or optimization)",
    ("V", "eligible"): "independent validation (evaluated once by the validator)",
    ("C", "burned"): "veto-only confirmation (previously exposed, never validation)",
}


class ProfileRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


# ---------------------------------------------------------------------------- guarded read
def read_guarded(read: Callable[[int], bytes], *, name: str | None = None) -> bytes:
    """Read a dataset through ``read(n)`` (an unbuffered file or stdin): the ``#`` header one byte at a time, the
    hold-out guard on it, and only then the rows. A file named in the protected window is never read."""
    if name:
        datasets.guard_filename(name)
    head = b""
    line = b""
    lines = 0
    while True:
        byte = read(1)
        if not byte:
            head += line
            line = b""
            break
        if not line and byte not in (b"#", b"\xef", b"\xbb", b"\xbf"):
            line = byte  # the first byte of the first bar-file line that is not a header line
            break
        line += byte
        if byte == b"\n":
            head += line
            line = b""
            lines += 1
            if lines > MAX_HEADER_LINES:
                raise ProfileRefused(
                    "header_too_long", f"more than {MAX_HEADER_LINES} header lines"
                )
    datasets.holdout_guard(datasets.header(head))  # BEFORE any row is read
    body = [head, line]
    size = len(head) + len(line)
    while True:
        chunk = read(CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > mt5_export.MAX_BYTES:
            raise ProfileRefused("too_large", "file larger than 200 MB")
        body.append(chunk)
    return b"".join(body)


def header_bytes(data: bytes) -> bytes:
    out = b""
    for raw in data.split(b"\n", MAX_HEADER_LINES)[:MAX_HEADER_LINES]:
        text = raw[3:] if not out and raw[:3] == b"\xef\xbb\xbf" else raw
        if not text.startswith(b"#"):
            break
        out += raw + b"\n"
    return out


# ---------------------------------------------------------------------------- loading
@dataclass(frozen=True)
class Loaded:
    export: mt5_export.Export
    source_kind: str  # mt5_export | third_party
    rule: str | None
    time_status: str
    utc: list[datetime] | None  # None: the server clock is unverified

    def bars(self) -> regimes.Bars:
        e = self.export
        if self.utc is None:
            return regimes.Bars(e.time, e.open, e.high, e.low, e.close, clock="server_unverified")
        return regimes.Bars(self.utc, e.open, e.high, e.low, e.close, clock="utc")


def load(data: bytes, *, timezone_rule: str | None = None) -> Loaded:
    """Parse a guarded dataset and place its bars on UTC with the supplied VERIFIED rule (MT5) or the declared UTC
    basis (third-party bars); refuses anything that reaches the protected window."""
    datasets.holdout_guard(datasets.header(data))
    if timezone_rule is not None and timezone_rule not in datasets._rules():
        raise ProfileRefused("unknown_timezone_rule", timezone_rule)
    try:
        export = mt5_export.parse(
            data, formats=(*mt5_export.FORMATS, mt5_export.FORMAT_THIRD_PARTY)
        )
    except mt5_export.ExportError as error:
        raise ProfileRefused("invalid_export", str(error)[:200]) from error
    third_party = export.format == mt5_export.FORMAT_THIRD_PARTY
    limit = PROTECTED_FROM.replace(tzinfo=None) - timedelta(hours=3)
    if export.time[-1] >= limit:  # defence in depth: the header named an earlier last bar
        raise ProfileRefused("holdout_refused", "a bar reaches the protected window")
    utc: list[datetime] | None
    if third_party:
        if timezone_rule not in (None, "fixed_utc"):
            raise ProfileRefused(
                "unknown_timezone_rule", "third-party bars are already UTC: only fixed_utc applies"
            )
        utc = [t.replace(tzinfo=UTC) for t in export.time]
        status = ("VERIFIED_RULE_SUPPLIED" if timezone_rule else
                  "RULE_NORMALIZED_UNCONFIRMED" if export.meta.get("time_basis") == "utc_rule_normalized"
                  else "SOURCE_DECLARED_UNVERIFIED")  # fmt: skip
        rule = timezone_rule or export.meta.get("clock_rule") or "utc_source_declared"
    elif timezone_rule is None:
        utc, status, rule = None, "TIMEZONE_UNVERIFIED", None
    else:
        utc = [tz.to_utc(timezone_rule, t) for t in export.time]
        status, rule = "VERIFIED_RULE_SUPPLIED", timezone_rule
    if utc is not None and utc[-1] >= PROTECTED_FROM:
        raise ProfileRefused("holdout_refused", "the UTC window reaches the protected boundary")
    return Loaded(export, "third_party" if third_party else "mt5_export", rule, status, utc)


# ---------------------------------------------------------------------------- schedule and gaps
@lru_cache(maxsize=65536)
def _ny_offset(hour_start: datetime) -> timedelta:
    offset = hour_start.astimezone(NEW_YORK).utcoffset()
    assert offset is not None
    return offset


def ny_local(utc: datetime) -> datetime:
    """New York wall time (naive) of a UTC instant (offsets change on whole UTC hours only)."""
    hour = utc.replace(minute=0, second=0, microsecond=0)
    return (utc + _ny_offset(hour)).replace(tzinfo=None)


def in_schedule(utc: datetime) -> bool:
    """``xau-ny17-schedule/1``: is the market open at this instant (holidays not modelled)?"""
    local = ny_local(utc)
    wd, hour = local.weekday(), local.hour
    if wd == 5:
        return False
    if wd == 4:
        return hour < 17
    if wd == 6:
        return hour >= 18
    return hour != 17


def _covers_saturday(start: datetime, end: datetime) -> bool:
    """Does the missing interval [start, end) (UTC) cover a whole New York Saturday?"""
    local_start, local_end = ny_local(start), ny_local(end)
    day = local_start.date()
    while day <= local_end.date():
        if day.weekday() == 5:
            sat = datetime(day.year, day.month, day.day)
            if local_start <= sat and sat + timedelta(days=1) <= local_end:
                return True
        day += timedelta(days=1)
    return False


def _server_weekend(a: datetime, b: datetime) -> bool:
    """Unverified clock: a gap of >= 24 h between two bars with a server-clock Saturday between them."""
    if b - a < timedelta(hours=24):
        return False
    day = a.date()
    while day <= b.date():
        if day.weekday() == 5:
            return True
        day += timedelta(days=1)
    return False


def coverage_and_gaps(loaded: Loaded) -> tuple[dict[str, Any], dict[str, Any]]:
    export = loaded.export
    step = timedelta(minutes=export.timeframe_minutes)
    classes: dict[str, dict[str, int]] = {c: {"count": 0, "minutes": 0, "missing_slots_in_schedule": 0}
                                          for c in ("weekend", "session_close", "unexplained")}  # fmt: skip
    listed: list[dict[str, Any]] = []
    times = loaded.utc if loaded.utc is not None else export.time
    for i in range(1, export.rows):
        a, b = times[i - 1], times[i]
        if b - a <= step:
            continue
        minutes = int((b - a - step).total_seconds() // 60)
        if (
            loaded.utc is None
        ):  # server clock unverified: only a weekend (Saturday on the server clock) is known
            cls = "weekend" if _server_weekend(a, b) else "unexplained"
            inside = 0
        else:
            inside = 0
            slot = a + step
            while slot < b:
                inside += in_schedule(slot)
                slot += step
            cls = (
                "unexplained"
                if inside
                else "weekend"
                if _covers_saturday(a + step, b)
                else "session_close"
            )
        classes[cls]["count"] += 1
        classes[cls]["minutes"] += minutes
        classes[cls]["missing_slots_in_schedule"] += inside
        if cls == "unexplained":
            listed.append({"after": a.isoformat(), "next_bar": b.isoformat(), "missing_minutes": minutes,
                           "missing_slots_in_schedule": inside})  # fmt: skip
    listed.sort(key=lambda g: (-int(g["missing_minutes"]), str(g["after"])))
    gaps = {"classes": classes, "largest_unexplained": listed[:MAX_LISTED_GAPS],
            "clock": "utc" if loaded.utc is not None else "server_unverified",
            "rule": "weekend / session_close: every missing slot lies outside xau-ny17-schedule/1 (weekend when the "
                    "gap covers a whole New York Saturday); unexplained: at least one missing slot inside it"}  # fmt: skip
    if loaded.utc is None:
        gaps["note"] = ("without a verified clock only gaps of >= 24 h over a server Saturday are weekends; "
                        "session closes cannot be told apart from unexplained gaps")  # fmt: skip
        coverage: dict[str, Any] = {"expected_bars": None, "present_bars": export.rows,
                                    "status": "unavailable: no verified clock (TIMEZONE_UNVERIFIED)"}  # fmt: skip
        return coverage, gaps
    utc = loaded.utc
    expected = 0
    slot = utc[0]
    while slot <= utc[-1]:
        expected += in_schedule(slot)
        slot += step
    present_in = sum(1 for t in utc if in_schedule(t))
    coverage = {"schedule": SCHEDULE, "expected_bars": expected, "present_bars": export.rows,
                "present_in_schedule": present_in, "outside_schedule": export.rows - present_in,
                "missing_in_schedule": max(0, expected - present_in),
                "completeness": round(present_in / expected, 6) if expected else None}  # fmt: skip
    return coverage, gaps


# ---------------------------------------------------------------------------- profile
def _dst(rule: str | None, utc: list[datetime] | None) -> dict[str, Any]:
    if rule is None or utc is None:
        return {"rule": None, "periods": []}
    if rule not in tz.DST_RULES:
        return {"rule": rule, "periods": [], "note": "fixed offset or UTC basis: no DST switch"}
    years = range(utc[0].year, utc[-1].year + 1)
    return {"rule": rule, "periods": [{"year": y, "gmt3_from_utc": tz.dst_period(rule, y)[0].isoformat(),
                                       "gmt3_until_utc": tz.dst_period(rule, y)[1].isoformat()} for y in years]}  # fmt: skip


def _purpose(loaded: Loaded) -> dict[str, Any]:
    if loaded.utc is None:
        return {"span_class": None, "purpose": "unavailable: no verified clock, the span cannot be checked",
                "register_sha256": spans.REGISTER_SHA256}  # fmt: skip
    step = timedelta(minutes=loaded.export.timeframe_minutes)
    symbol = str(loaded.export.meta.get("symbol") or "XAUUSD")
    found = spans.classify(loaded.utc[0], loaded.utc[-1] + step, symbol)
    touched = [s for s in spans.SPANS if s.id in found["spans"]]
    if found["unclassified_part"] or not touched:
        purpose = (
            "not executable: the file touches unclassified (U) time; trim it to one registered span"
        )
    elif len({(s.span_class, s.status) for s in touched}) > 1:
        purpose = "mixed spans: trim the file to one span before any use"
    else:
        purpose = PURPOSE.get(
            (touched[0].span_class, touched[0].status), "operator decision required"
        )
    return {**found, "purpose": purpose,
            "note": "the exposure check (C when recorded trials or evidence used the period) needs the database: "
                    "see the registered techi-dataset/1 classification proposal"}  # fmt: skip


def _spread(loaded: Loaded) -> dict[str, Any]:
    e = loaded.export
    if loaded.source_kind == "third_party":
        return {"available": False, "capability": None,
                "reason": "third-party bars: the spread column is a source quote minimum, never a broker spread and "
                          "never read by the research engine"}  # fmt: skip
    spreads = e.spread_points
    zero = sum(1 for s in spreads if s == 0)
    ordered = sorted(spreads)
    return {"available": True, "capability": resolution.BAR_SPREAD_CAPABILITY,
            "summary_points": {"median": ordered[len(ordered) // 2], "max": ordered[-1], "zero_bars": zero,
                               "zero_share": round(zero / len(spreads), 6)},
            **datasets.bar_spread_semantics(e.meta),
            "regimes": datasets.bar_spread_regimes(e.time, spreads)}  # fmt: skip


def _regimes(loaded: Loaded) -> dict[str, Any]:
    """The regime distribution; bars that are not strictly increasing (duplicates) have none (never repaired)."""
    try:
        return regimes.classify(loaded.bars())
    except regimes.RegimeError as error:
        return {
            "format": regimes.FORMAT,
            "status": "unavailable",
            "code": error.code,
            "detail": str(error),
        }


def profile(
    data: bytes, *, timezone_rule: str | None = None, source: str | None = None
) -> dict[str, Any]:
    """The ``techi-dataset-profile/1`` of a dataset already read through ``read_guarded`` (or bytes in memory: the
    header guard runs again before parsing)."""
    loaded = load(data, timezone_rule=timezone_rule)
    e = loaded.export
    q = mt5_export.quality(e)
    coverage, gaps = coverage_and_gaps(loaded)
    try:
        timeframe = resolution.normalize(e.meta.get("timeframe"))
    except resolution.ResolutionError:
        timeframe = str(e.meta.get("timeframe"))
    head = header_bytes(data)
    utc = loaded.utc
    body: dict[str, Any] = {
        "format": FORMAT, "builder": BUILDER, "read_only": True,
        "dataset": {"sha256": e.sha256, "bytes": len(data), "register_key": f"ds-{e.sha256[:16]}",
                    "export_format": e.format, "source_kind": loaded.source_kind,
                    "source": source or e.meta.get("source") or "unstated",
                    "instrument": e.meta.get("symbol"), "timeframe": timeframe,
                    "broker": {"company": e.meta.get("company"), "server": e.meta.get("server"),
                               "account_kind": e.meta.get("account_kind")},
                    "rows": e.rows},
        "checksums": {"file_sha256": e.sha256, "header_sha256": hashlib.sha256(head).hexdigest(),
                      "header_bytes": len(head)},
        "coverage": {"first_bar_server": e.time[0].isoformat(), "last_bar_server": e.time[-1].isoformat(),
                     "first_bar_utc": utc[0].isoformat() if utc else None,
                     "last_bar_utc": utc[-1].isoformat() if utc else None, **coverage},
        "gaps": gaps,
        "quality": {k: q[k] for k in ("duplicates", "non_increasing", "bad_ohlc", "ok")},
        "spread": _spread(loaded),
        "ticks": {"available": False, "reason": "bar data: no tick-level bid/ask in this file"},
        "time": {"status": loaded.time_status, "rule": loaded.rule, "time_basis": e.meta.get("time_basis"),
                 "conversion": "factory.timezone.to_utc" if loaded.source_kind == "mt5_export" and utc else
                 "declared UTC basis" if loaded.source_kind == "third_party" else "none (server clock)",
                 "dst": _dst(loaded.rule, utc)},
        "regimes": _regimes(loaded),
        "compatibility": {**resolution.view(loaded.source_kind, timeframe),
                          "bar_spread_strategies": "supported" if loaded.source_kind == "mt5_export" else
                          "refused (dataset_incompatible: no broker bar spread)"},
        "purpose": _purpose(loaded),
        "holdout": {"boundary": PROTECTED_FROM.isoformat(), "checked": "header before any row, then every bar"},
    }  # fmt: skip
    body["profile_sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return body


def summary_lines(p: dict[str, Any]) -> list[str]:
    """A short human-readable summary (the CLI without --json)."""
    d, c, g, r = p["dataset"], p["coverage"], p["gaps"]["classes"], p["regimes"]
    lines = [
        f"{FORMAT}  {d['register_key']}  {d['instrument']} {d['timeframe']}  {d['source_kind']}  rows {d['rows']}",
        f"server {c['first_bar_server']} .. {c['last_bar_server']}  utc {c['first_bar_utc']} .. {c['last_bar_utc']}",
        f"time {p['time']['status']} rule={p['time']['rule']}",
        f"expected {c.get('expected_bars')} present_in_schedule {c.get('present_in_schedule')} "
        f"missing {c.get('missing_in_schedule')} completeness {c.get('completeness')}",
        "gaps " + "  ".join(f"{k}={v['count']} ({v['minutes']} min)" for k, v in g.items()),
        f"quality {p['quality']}  spread available={p['spread']['available']}  ticks available=False",
        *(
            [f"regimes unavailable: {r.get('code')}"]
            if r.get("status") == "unavailable"
            else [
                "causal trend "
                + ", ".join(
                    f"{k} {v['share']}" for k, v in r["decision_time"]["trend_state"].items()
                ),
                "retrospective market "
                + ", ".join(f"{k} {v['share']}" for k, v in r["retrospective"]["market"].items()),
            ]
        ),
        f"compatibility {p['compatibility']['strategy_timeframes']} capabilities {p['compatibility']['capabilities']}",
        f"span {p['purpose'].get('span_class')} {p['purpose'].get('spans')}: {p['purpose']['purpose']}",
        f"profile_sha256 {p['profile_sha256']}",
    ]
    return lines
