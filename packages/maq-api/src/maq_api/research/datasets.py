"""A6: historical dataset manifests ``techi-dataset/1`` (inventory, provenance, quality, classification proposal).

A dataset is one MT5 export file (``techi-mt5-export/1`` or ``/2``) or one month of M1 bars derived from a third-party
tick feed (``techi-thirdparty-bars/1``, ``research/acquisition``), identified by the sha256 of its bytes. Its manifest
records, without filling, dropping or guessing anything:

* provenance: source, broker company and server, account kind, terminal build, exporter, export time;
* the symbol specification AT THE EXPORT (one observation; the history is the sequence of registered datasets);
* coverage per year and month (bars present on weekdays), missing intervals (largest weekday gaps), duplicates,
  non-increasing times and impossible OHLC rows (``factory.mt5_export.quality``);
* time: bar times are broker server time; a UTC normalization exists only with a VERIFIED D-SF-9 rule supplied by the
  operator; otherwise ``TIMEZONE_UNVERIFIED`` and no UTC window is claimed;
* prices: bar exports carry bid-based OHLC and the broker-reported bar spread field (``MqlRates.spread``, documented
  by MetaQuotes only as "Spread"; never a tick-level bid/ask spread, never an observed or execution cost, SF-2C);
  ask prices and execution spreads are ``unavailable`` unless a tick dataset supplies them. The meaning is versioned
  (``BAR_SPREAD_SEMANTICS``): manifests registered before ``techi-bar-spread/2`` described the field as the "bar
  MINIMUM" (``techi-bar-spread/1``, legacy wording, immutable and still readable);
* a classification PROPOSAL (OD-18): never an assignment. Overlap with a registered span gives that class; data used
  by any recorded trial or evidence are previously exposed (C); data the program never used are only a V CANDIDATE
  (``llm_exposure: pretraining_possible`` for every pre-cutoff period). Assigning V or D is an operator decision that
  becomes a reviewed span-register commit.

The protected hold-out is never opened: the export header (``last_bar`` / ``requested_to``) is checked BEFORE any
bar row is parsed, and a file reaching 2026-08-10T00:00Z is refused without reading its rows.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.research import instrument_spans, instruments, spans
from maq_api.research.jobs import PROTECTED_FROM

FORMAT: Final = "techi-dataset/1"
BUILDER: Final = "a6-datasets/1"
#: Meaning of the MT5 bar spread column in NEW manifests (H9). Manifests registered earlier call the column the "bar
#: MINIMUM" (``techi-bar-spread/1``: wording only, they carry no ``semantics`` key); they are immutable and stay valid.
BAR_SPREAD_SEMANTICS: Final = "techi-bar-spread/2"
BAR_SPREAD_LEGACY_SEMANTICS: Final = "techi-bar-spread/1"
BAR_SPREAD_MEANING: Final = (
    "broker-reported bar spread field (MqlRates.spread; MetaQuotes documents it only as 'Spread'): not a tick-level "
    "bid/ask spread, never an observed spread and never an execution cost. Equality with the bar's minimum tick spread was "
    "observed only on an IC Markets 2024-2025 sample (SF-2C review: 99.94 % of 1 581 bars); it is not established "
    "universally and is unverified for 2018-2021"
)
MAX_LISTED_GAPS: Final = 20
_HEADER = re.compile(r"^#\s*([a-z_0-9]+)=(.*)$")
_FILE_DATE = re.compile(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})")


class DatasetRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def header(data: bytes) -> dict[str, str]:
    """The ``# key=value`` header lines only (no bar row is read)."""
    out: dict[str, str] = {}
    for raw in data.split(b"\n", 200)[:200]:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("#"):
            break
        match = _HEADER.match(line)
        if match:
            out[match.group(1)] = match.group(2).strip()
    return out


def _server_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), "%Y.%m.%d %H:%M:%S")
    except ValueError:
        return None


def holdout_guard(meta: Mapping[str, str]) -> None:
    """Refuse from the header alone. Server time may lead UTC by up to 3 h: the guard is 3 h earlier (conservative)."""
    margin = timedelta(hours=3)
    limit = PROTECTED_FROM.replace(tzinfo=None) - margin
    for key in ("last_bar", "requested_to"):
        when = _server_time(meta.get(key))
        if key == "last_bar" and when is None:
            raise DatasetRefused(
                "header_incomplete", "the export header has no last_bar: nothing is read"
            )
        if when is not None and when >= limit:
            raise DatasetRefused(
                "holdout_refused",
                f"{key} {meta.get(key)} reaches the protected window; rows not read",
            )


def guard_filename(name: str) -> None:
    """Inventory guard for files without a header (tick exports): a date in the name inside H is never opened."""
    for match in _FILE_DATE.finditer(name):
        try:
            when = datetime(
                int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=UTC
            )
        except ValueError:
            continue
        if when >= PROTECTED_FROM - timedelta(days=1):
            raise DatasetRefused(
                "holdout_refused",
                f"the file name dates it in the protected window ({match.group(0)})",
            )


def _coverage(times: list[datetime]) -> dict[str, Any]:
    years: Counter[str] = Counter()
    months: Counter[str] = Counter()
    for t in times:
        if t.weekday() < 5:
            years[str(t.year)] += 1
            months[t.strftime("%Y-%m")] += 1
    return {"bars_by_year": dict(sorted(years.items())), "bars_by_month": dict(sorted(months.items())),
            "years": sorted(years)}  # fmt: skip


def _gaps(export: mt5_export.Export) -> list[dict[str, Any]]:
    step = timedelta(minutes=export.timeframe_minutes)
    found: list[dict[str, Any]] = []
    for i in range(1, export.rows):
        a, b = export.time[i - 1], export.time[i]
        delta = b - a
        if (
            delta > step and a.weekday() < 5 and delta < timedelta(hours=48)
        ):  # weekend closures are not missing data
            found.append(
                {"after_server": a.isoformat(), "minutes": int(delta.total_seconds() // 60)}
            )
    found.sort(key=lambda g: -int(g["minutes"]))
    return found[:MAX_LISTED_GAPS]


def _utc_window(export: mt5_export.Export, rule: str | None) -> dict[str, Any]:
    if not rule:
        return {"status": "TIMEZONE_UNVERIFIED", "first_utc": None, "last_utc": None,
                "note": "no verified D-SF-9 rule was supplied: no UTC window is claimed"}  # fmt: skip
    first, last = tz.to_utc(rule, export.time[0]), tz.to_utc(rule, export.time[-1])
    return {
        "status": "VERIFIED_RULE_SUPPLIED",
        "rule": rule,
        "first_utc": first.isoformat(),
        "last_utc": last.isoformat(),
    }


def classify_proposal(
    first: datetime | None, last: datetime | None, exposure: Iterable[Mapping[str, Any]], instrument: str = instruments.GOLD
) -> dict[str, Any]:
    """OD-18 proposal (never an assignment). ``exposure``: recorded uses ``{kind, ref, start, end}`` (UTC)."""
    if first is None or last is None:
        return {"proposed_class": "U", "reason": "no verified UTC window: exposure cannot be checked", "exposed_by": [],
                "operator_decision_required": True}  # fmt: skip
    if instrument != instruments.GOLD:
        return _classify_other(first, last, instrument)
    from . import (
        confirmatory_spans,  # MCI: the reserved confirmatory span E wins over every proposal but H
    )

    end = last + timedelta(minutes=1)
    if confirmatory_spans.touches_e(first, end) and not confirmatory_spans.released_window(first, end):
        return {"proposed_class": "E", "reason": "touches the reserved confirmatory span E (2010-2017) or its embargo: "
                "integrity checks and one approved G4-C look only, never development or validation",
                "exposed_by": [], "operator_decision_required": True}  # fmt: skip
    registered = spans.classify(first, last + timedelta(minutes=1))
    hits = [
        e for e in exposure if spans._aware(e["start"]) < last and first < spans._aware(e["end"])
    ]
    if registered["span_class"] == "H":
        proposed, reason = "H", f"overlaps registered spans {registered['spans']}"
    elif hits:  # recorded use wins over any D/V registration: exposed data are never independent
        proposed, reason = (
            "C",
            "previously used by recorded trials or evidence: contaminated, never validation",
        )
    elif registered["spans"] and (
        registered["unclassified_part"]
        or (registered["span_class"] == "V" and any(s.span_class != "V" for s in spans.SPANS
                                                    if s.id in registered["spans"]))
    ):  # fmt: skip
        # H1-D1 G6: a file that mixes registered spans with unclassified time, or validation with any other class,
        # is never proposed as V (or V_candidate): it must be trimmed to one span first
        proposed, reason = (
            "U",
            f"mixes registered spans {registered['spans']} with unclassified time or another class: trim the file "
            "to one span (never validation)",
        )
    elif registered["span_class"] != "U":
        proposed, reason = (
            registered["span_class"],
            f"overlaps registered spans {registered['spans']}",
        )
    else:
        proposed, reason = (
            "V_candidate",
            "not used by any recorded trial or evidence of this program",
        )
    return {"proposed_class": proposed, "reason": reason, "exposed_by": hits[:20],
            "registered": registered, "llm_exposure": "pretraining_possible" if last < datetime(2026, 1, 1, tzinfo=UTC)
            else "unknown", "operator_decision_required": True,
            "note": "older data are not independent by default: V needs an operator decision and a span-register commit"}  # fmt: skip


def _classify_other(first: datetime, last: datetime, instrument: str) -> dict[str, Any]:
    """Another research instrument has periods of its own (``instrument_spans``). Gold's exposure record says nothing about it
    and is not applied; a symbol outside the register gets no class at all."""
    if instrument not in instruments.SYMBOLS:
        return {"proposed_class": "U", "reason": f"{instrument}: not a registered research instrument", "exposed_by": [],
                "operator_decision_required": True}  # fmt: skip
    registered = instrument_spans.classify(first, last + timedelta(minutes=1), instrument)
    whole = len(registered["spans"]) == 1 and not registered["unclassified_part"]
    proposed = registered["span_class"] if whole or registered["span_class"] == "H" else "U"
    return {"proposed_class": proposed, "exposed_by": [], "registered": registered, "operator_decision_required": True,
            "reason": f"spans {registered['spans']} of {instrument}" + ("" if whole else ": trim the file to one span"),
            "note": "LAB instrument: never a dataset of a factory campaign"}  # fmt: skip


def build(data: bytes, *, source: str, provenance: str, timezone_rule: str | None = None,
          exposure: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:  # fmt: skip
    meta = header(data)
    holdout_guard(meta)  # BEFORE any row is parsed
    if timezone_rule is not None and timezone_rule not in _rules():
        raise DatasetRefused("unknown_timezone_rule", timezone_rule)
    try:
        export = mt5_export.parse(
            data, formats=(*mt5_export.FORMATS, mt5_export.FORMAT_THIRD_PARTY)
        )
    except mt5_export.ExportError as error:
        raise DatasetRefused("invalid_export", str(error)[:200]) from error
    if (
        export.format == mt5_export.FORMAT_THIRD_PARTY
        and timezone_rule is not None
        and timezone_rule != "fixed_utc"
    ):
        raise DatasetRefused(
            "unknown_timezone_rule",
            "third-party bars are already UTC: only fixed_utc confirms their clock rule or declaration",
        )
    q = mt5_export.quality(export)
    utc = _utc_window(export, timezone_rule)
    if export.format == mt5_export.FORMAT_THIRD_PARTY and timezone_rule is None:
        utc["status"] = (
            "RULE_NORMALIZED_UNCONFIRMED"
            if export.meta.get("time_basis") == "utc_rule_normalized"
            else "SOURCE_DECLARED_UNVERIFIED"
        )
    first = spans._aware(utc["first_utc"]) if utc["first_utc"] else None
    last = spans._aware(utc["last_utc"]) if utc["last_utc"] else None
    if last is not None and last >= PROTECTED_FROM:
        raise DatasetRefused(
            "holdout_refused", "the verified UTC window reaches the protected boundary"
        )
    third_party = export.format == mt5_export.FORMAT_THIRD_PARTY
    m = export.meta
    prices: dict[str, Any] = {
        "ohlc_basis": "bid (MT5 bars)", "ask": "unavailable (bars carry no ask)",
        "bar_spread_points": {**q["spread_points"], **bar_spread_semantics(export.meta),
                              "regimes": bar_spread_regimes(export.time, export.spread_points)},
        "execution_spread": "unavailable without a tick dataset of the same period"}  # fmt: skip
    if third_party:
        prices = {"ohlc_basis": m.get("price_basis"), "ask": m.get("ask_basis", "unavailable"),
                  "bar_spread_points": {**q["spread_points"], "meaning": m.get("spread_meaning",
                                        "bar MINIMUM source spread: never an execution cost")},
                  "execution_spread": "unavailable: a third-party feed is never a broker account's execution cost",
                  "execution_costs": "not representative of IC Markets or any broker account"}  # fmt: skip
    body = {
        "format": FORMAT, "builder": BUILDER, "sha256": export.sha256, "bytes": len(data), "source": source,
        "source_kind": "third_party" if third_party else "mt5_export",
        "derived_from": {"source": m.get("source"), "source_sha256": m.get("source_sha256"),
                         "partition": m.get("partition"), "exporter": m.get("exporter")} if third_party else None,
        "provenance": provenance, "export_format": export.format,
        "broker": q["broker"], "symbol": export.meta.get("symbol"), "timeframe": export.meta.get("timeframe"),
        "symbol_spec_at_export": {**q["symbol_spec"], "as_of_server": export.meta.get("exported_server_time")},
        "interval_server": q["export_interval"], "rows": q["rows"],
        "quality": {k: q[k] for k in ("duplicates", "non_increasing", "bad_ohlc", "gaps_over_24h", "gaps_under_24h",
                                      "largest_intraday_gap_minutes", "ok")},
        "missing_intervals": _gaps(export), "coverage": _coverage(export.time), "time": {**q["timezone"], **utc},
        "prices": prices,
        "classification": classify_proposal(first, last, exposure, str(export.meta.get("symbol") or instruments.GOLD)),
    }  # fmt: skip
    body["manifest_sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, default=str).encode()
    ).hexdigest()
    return body


REGIMES_FORMAT: Final = "techi-bar-spread-regimes/1"
#: a server day is "zero-dominated" when this share of its bars reports a bar spread of 0
REGIME_DAY_ZERO_SHARE: Final = 0.05
#: consecutive zero-dominated trading days that make a regime (single days are listed only through the count)
REGIME_MIN_DAYS: Final = 5
#: a regime ends after this many consecutive trading days below the day threshold
REGIME_END_DAYS: Final = 3
MAX_LISTED_REGIMES: Final = 20


def bar_spread_regimes(times: Sequence[datetime], spreads: Sequence[int]) -> dict[str, Any]:
    """A DIAGNOSTIC of abrupt zero bar-spread regimes in a new MT5-export manifest (never a gate, never a correction).

    Found on the authorized D part of the 2018-2021 IC Markets GUI export (2026-12-07): the zero share of the bar spread
    field is about 0.01 % for months and then jumps on a single day (2018-12-17 to 2019-01, and from 2020-12-02 through
    2021-12, 32-76 % per month), rising with the bar's tick volume and range. Bars cannot tell why (a feed or history
    change, or the field's aggregation); the block only makes such segments visible to the admission review. Days are
    broker server days; nothing is inferred about tick-level spreads (``techi-bar-spread/2``)."""
    days: dict[Any, list[int]] = {}
    for t, s in zip(times, spreads, strict=True):
        days.setdefault(t.date(), [0, 0])
        days[t.date()][0] += 1
        days[t.date()][1] += s == 0
    ordered = sorted(days.items())
    regimes: list[dict[str, Any]] = []
    run: list[tuple[Any, list[int]]] = []
    inside_zeros: list[int] = []
    below = 0

    def close() -> None:
        hot = [d for d in run if d[1][1] / d[1][0] >= REGIME_DAY_ZERO_SHARE]
        if len(hot) >= REGIME_MIN_DAYS:
            first, last = hot[0][0], hot[-1][0]
            inside = [d for d in run if first <= d[0] <= last]
            bars, zeros = sum(d[1][0] for d in inside), sum(d[1][1] for d in inside)
            inside_zeros.append(zeros)
            regimes.append({"from_server_day": first.isoformat(), "to_server_day": last.isoformat(),
                            "trading_days": len(inside), "bars": bars, "zero_share": round(zeros / bars, 4)})  # fmt: skip

    for day, (n, zeros) in ordered:
        if zeros / n >= REGIME_DAY_ZERO_SHARE:
            run.append((day, [n, zeros]))
            below = 0
        elif run:
            below += 1
            run.append((day, [n, zeros]))
            if below >= REGIME_END_DAYS:
                close()
                run, below = [], 0
    open_at_end = bool(run) and below == 0
    if run:
        close()
    if regimes and open_at_end and regimes[-1]["to_server_day"] == ordered[-1][0].isoformat():
        # the export ends inside the regime: its end is unknown
        regimes[-1]["open_at_data_end"] = True
    total = len(spreads)
    outside = total - sum(r["bars"] for r in regimes)
    zeros_outside = sum(1 for s in spreads if s == 0) - sum(inside_zeros)
    return {"format": REGIMES_FORMAT, "status": "regimes_found" if regimes else "none_found",
            "rule": {"day_zero_share_at_least": REGIME_DAY_ZERO_SHARE, "min_trading_days": REGIME_MIN_DAYS,
                     "end_after_days_below": REGIME_END_DAYS, "day": "broker server day"},
            "zero_share_overall": round(sum(1 for s in spreads if s == 0) / total, 4) if total else None,
            "zero_share_outside_regimes": round(zeros_outside / outside, 4) if outside else None,
            "regimes": regimes[:MAX_LISTED_REGIMES], "regimes_total": len(regimes),
            "meaning": "diagnostic only: an abrupt segment of zero bar spreads makes the field incomparable across the "
                       "segment boundary for strategies that read it; it is never corrected, filled or used as a cost"}  # fmt: skip


def bar_spread_semantics(meta: Mapping[str, str]) -> dict[str, Any]:
    """The ``techi-bar-spread/2`` block of a NEW MT5-export manifest (the numeric summary is unchanged).

    The unit is "symbol points" only when the export header carries both ``digits`` and ``point`` (the unit the source
    metadata establishes); otherwise it is stated as unverified. Minimum-spread equivalence is never claimed.
    """
    has_unit = bool(meta.get("digits")) and bool(meta.get("point"))
    return {
        "semantics": BAR_SPREAD_SEMANTICS,
        "supersedes_wording": BAR_SPREAD_LEGACY_SEMANTICS,
        "meaning": BAR_SPREAD_MEANING,
        "unit": f"symbol points (export header digits={meta.get('digits')} point={meta.get('point')})"
        if has_unit else "unverified: the export header carries no digits/point",
        "minimum_equivalence": {"status": "observed_sample_only",
                                "sample": "IC Markets 2024-2025, SF-2C review: 99.94 % of 1 581 bars",
                                "2018_2021": "unverified"},
    }


def _rules() -> tuple[str, ...]:
    from maq_api.factory.evidence import TIMEZONE_RULES

    return tuple(TIMEZONE_RULES)
