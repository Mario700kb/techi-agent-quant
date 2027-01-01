"""Market Intelligence P2: external point-in-time feature sources (``techi-feature-source/1``) and their alignment.

Every external observation carries TWO times: ``observed`` (the period it describes, e.g. the trading day of a yield)
and ``available_at`` (the earliest UTC instant it could have been known: the publication time plus a conservative
delay). A decision at bar close ``t`` may read only observations with ``available_at <= t`` (an as-of join on
``available_at``, never on ``observed``): a daily value is never assumed known at midnight, and nothing is back-filled
into an earlier decision. Missing observations stay missing; a value older than the source's staleness limit is
``None`` at the decision (the condition is false: fail closed). Revisions: a source either is unrevised (documented) or
must be read from first-release vintages; a vintage-less revised series is refused.

Sources are ENABLED only when listed in ``ACCEPTED`` (data quality, licence, causal alignment and a registered
immutable dataset all verified). None is accepted in this release: every source is ``disabled`` with its reason, so the
``price_regimes_external`` information level stays unavailable (``features.registry``).
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

SOURCE_FORMAT: Final = "techi-feature-source/1"
DATASET_FORMAT: Final = "techi-feature-dataset/1"
NEW_YORK: Final = ZoneInfo("America/New_York")

#: the source registry: what each source is, how its availability time is derived and why it is (not) enabled
SOURCES: Final[dict[str, dict[str, Any]]] = {
    "fred_dgs10": {
        "description": "US 10-year nominal Treasury constant-maturity yield (Federal Reserve H.15 via FRED DGS10)",
        "frequency": "daily (US business days)", "unit": "percent",
        "publication": "H.15 daily update; FRED posts the value of day d on the next US business day (observed "
                       "2026-12-08 15:16 CST for 2026-12-07)",
        "availability_rule": "next_business_day_23utc",
        "revisions": "unrevised in practice (constant-maturity yields); vintages kept for audit",
        "licence": "NOT cleared for storage: the FRED terms of use (read 2027-01-01) forbid to store, cache or archive "
                   "FRED content without written consent; the same figures need another lawful source",
        "staleness_business_days": 3,
        "status": "disabled",
        "reason": "point-in-time semantics VERIFIED keyless via ALFRED vintages (next-business-day availability, 0 "
                  "revisions 2018-01..2024-03; maq_api.features.fred); not enabled: no grammar operand and no "
                  "registered vintage dataset transported to the research sandbox yet"},
    "fred_dfii10": {
        "description": "US 10-year real yield (TIPS constant maturity, H.15 via FRED DFII10)",
        "frequency": "daily (US business days)", "unit": "percent",
        "publication": "as fred_dgs10", "availability_rule": "next_business_day_23utc",
        "revisions": "unrevised in practice; vintages kept for audit",
        "licence": "NOT cleared for storage: the FRED terms of use (read 2027-01-01) forbid to store, cache or archive "
                   "FRED content without written consent; the same figures need another lawful source",
        "staleness_business_days": 3, "status": "disabled",
        "reason": "as fred_dgs10"},
    "cboe_vix_close": {
        "description": "Cboe VIX daily close", "frequency": "daily", "unit": "index points",
        "publication": "after the 16:15 ET close", "availability_rule": "same_day_close_plus_1h",
        "revisions": "unrevised", "licence": "UNVERIFIED: Cboe website terms not confirmed; DataShop restricts "
                                             "internal non-display use",
        "staleness_business_days": 3, "status": "disabled",
        "reason": "licence NOT demonstrated: the Cboe website terms require prior written consent for use beyond fair "
                  "use (no paid data, no unapproved licence)"},
    "us_event_schedule": {
        "description": "CPI, NFP and FOMC scheduled release times (event-window flags)", "frequency": "event",
        "unit": "flag", "publication": "official BLS / Federal Reserve schedules",
        "availability_rule": "schedule_known_in_advance_only_if_historically_published",
        "revisions": "rescheduled and unscheduled events must come from historical publications",
        "licence": "US government, public",
        "staleness_business_days": None, "status": "disabled",
        "reason": "historical publication of the past schedules (and reschedulings) is not yet verified; current "
                  "calendars are not historical evidence. No surprise values exist (no consensus source)"},
    "broker_crossasset": {
        "description": "broker cross-asset series (EURUSD, USDJPY, GBPUSD, USDCHF, XAGUSD; H1, same server clock as "
                       "XAUUSD): USD-strength proxy techi-usd-proxy/2 (NOT the ICE DXY) and the silver features of "
                       "techi-features-crossasset/1, delivered to the sandbox as an immutable techi-feature-file/1",
        "frequency": "bar (H1)", "unit": "log index / z / correlation",
        "publication": "bar close on the broker server", "availability_rule": "bar_close",
        "revisions": "unrevised", "licence": "broker data under the existing account terms (internal research)",
        "staleness_business_days": None, "status": "available",
        "reason": "accepted in v03.19.2-rc1: end-to-end sandbox delivery, hash and tamper refusal, protected-period "
                  "isolation, causal alignment and staleness verified (MULTI_SERIES_SANDBOX_ACCEPTANCE); usable only "
                  "when a registered feature file is staged in the research store"},
    "broker_usd_proxy": {
        "description": "synthetic USD-strength proxy from the broker's FX bars (NOT the ICE DXY index)",
        "frequency": "bar (same server clock as XAUUSD)", "unit": "log index",
        "publication": "real time (bar close)", "availability_rule": "bar_close",
        "revisions": "unrevised", "licence": "broker data under the existing account terms",
        "staleness_business_days": None, "status": "disabled",
        "reason": "implemented (techi-usd-proxy/2, four legs; features.crossasset) and broker H1 history acquired "
                  "read-only for the D spans; not enabled: the research sandbox does not yet receive the registered "
                  "multi-series dataset (job transport pending), so a campaign cannot use it end to end"},
    "comex_gc_trades": {
        "description": "COMEX gold futures trades with the side of the aggressor (Databento GLBX.MDP3): the figures of "
                       "techi-features-orderflow/1", "frequency": "trade", "unit": "contracts",
        "publication": "the exchange's matching time; captured by the vendor within milliseconds",
        "availability_rule": "end of the interval or arrival of its last trade, whichever is later, plus the delivery delay",
        "revisions": "unrevised", "licence": "internal research with fixed rules only; no hosted model, no machine learning, no live use (research.comex.GRANTS)",
        "staleness_business_days": None, "status": "disabled",
        "reason": "LAB only: the data stay on the operator's computer; its value is measured by techi-comex-value/1 "
                  "(intelligence/comex_replay.py) before any use"},
}  # fmt: skip
#: the accepted (enabled) external feature sets; empty in this release (fail closed)
ACCEPTED: Final[tuple[str, ...]] = ("broker_crossasset",)


def registry_entries() -> list[dict[str, Any]]:
    return [{"id": f"techi-features-external/{k}", "status": "available" if k in ACCEPTED else "disabled",
             "feature_set": "techi-features-crossasset/1" if k == "broker_crossasset" else None,
             "description": v["description"], "provenance": {k2: v[k2] for k2 in
                                                             ("publication", "availability_rule", "revisions", "licence")},
             "coverage": None, "warnings": [] if k in ACCEPTED else [v["reason"]]} for k, v in SOURCES.items()]  # fmt: skip


def accepted_sets() -> list[str]:
    return [f"techi-features-external/{k}" for k in ACCEPTED]


#: the feature sets whose delivery path (techi-feature-file/1 to the sandbox) is accepted
ACCEPTED_FEATURE_SETS: Final[tuple[str, ...]] = ("techi-features-crossasset/1",)


# --------------------------------------------------------------------------- availability rules
def _next_business_day(d: date, holidays: frozenset[date]) -> date:
    n = d + timedelta(days=1)
    while n.weekday() >= 5 or n in holidays:
        n += timedelta(days=1)
    return n


def available_at(rule: str, observed: date, *, holidays: frozenset[date] | None = None) -> datetime:
    """The conservative earliest UTC instant an observation of ``observed`` is known under ``rule``. A business-day rule
    needs the holiday list: without one, a value would count as known on a day on which nothing is published."""
    if rule == "next_business_day_23utc":
        if holidays is None:
            raise ValueError("the business-day rule needs the publisher's holidays")
        # ALFRED-verified (2026-12-14): day d's H.15 value is in the vintage of the next US business day; FRED posts
        # it mid-afternoon Central time (about 20:15-21:15 UTC); 23:00 UTC covers EST and EDT with margin
        return datetime.combine(_next_business_day(observed, holidays), time(23, 0), tzinfo=UTC)
    if rule == "same_day_close_plus_1h":
        local = datetime.combine(observed, time(17, 15), tzinfo=NEW_YORK)  # 16:15 ET close + 1 h, DST-aware
        return local.astimezone(UTC)
    raise ValueError(f"unknown availability rule {rule!r}")


@dataclass(frozen=True)
class Observation:
    observed: date
    available_at: datetime
    value: float


def observations(rule: str, rows: Sequence[tuple[date, float | None]], *,
                 holidays: frozenset[date] | None = None) -> list[Observation]:  # fmt: skip
    """Point-in-time observations of an unrevised daily series (a missing value is dropped, never filled). A date given twice
    is refused: a rule knows one publication time only, so a revision would count as known from the first one."""
    days = [d for d, v in rows if v is not None]
    if len(set(days)) != len(days):
        raise ValueError("a date is given twice: a revised series needs its vintages")
    out = [Observation(d, available_at(rule, d, holidays=holidays), float(v)) for d, v in rows if v is not None]
    out.sort(key=lambda o: (o.available_at, o.observed))
    return out


def align(decisions: Sequence[datetime], obs: Sequence[Observation], *, staleness: timedelta) -> list[float | None]:
    """The value known at each decision time: of everything published by then, the NEWEST observation (and its latest
    published figure); a late or revised older figure never replaces a newer one. ``None`` before the first publication or
    when that figure was published more than ``staleness`` earlier (a revision counts as published anew: the age of the
    observed day is the caller's to limit). Two figures of one day published at one time are refused. Decisions must be aware."""
    if any(t.tzinfo is None for t in decisions):
        raise ValueError("decision times must be timezone-aware (UTC)")
    ordered = sorted(set(obs), key=lambda o: (o.available_at, o.observed))
    if len({(o.available_at, o.observed) for o in ordered}) != len(ordered):
        raise ValueError("two figures of one day with one publication time")
    times = [o.available_at for o in ordered]
    newest: list[Observation] = []
    for o in ordered:
        newest.append(o if not newest or o.observed >= newest[-1].observed else newest[-1])
    out: list[float | None] = []
    for t in decisions:
        i = bisect.bisect_right(times, t) - 1
        out.append(newest[i].value if i >= 0 and t - newest[i].available_at <= staleness else None)
    return out


def manifest(source: str, obs: Sequence[Observation], *, retrieved_at: datetime, origin: str) -> dict[str, Any]:
    """The immutable ``techi-feature-dataset/1`` manifest of a point-in-time series (row hash over the canonical rows)."""
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}")
    rows = [[o.observed.isoformat(), o.available_at.isoformat(), round(o.value, 10)] for o in obs]
    body = json.dumps(rows, separators=(",", ":"))
    gaps = sum(1 for a, b in itertools.pairwise(obs) if (b.observed - a.observed).days > 4)
    return {"format": DATASET_FORMAT, "source": source, "source_format": SOURCE_FORMAT,
            "availability_rule": SOURCES[source]["availability_rule"], "origin": origin,
            "retrieved_at": retrieved_at.astimezone(UTC).isoformat(), "rows": len(rows),
            "first_observed": rows[0][0] if rows else None, "last_observed": rows[-1][0] if rows else None,
            "gaps_over_4_days": gaps, "rows_sha256": hashlib.sha256(body.encode()).hexdigest()}  # fmt: skip


def staleness_problem(newest: datetime | None, now: datetime, limit: timedelta) -> str | None:
    """A live (PAPER) staleness check: None = fresh, else the refusal reason (fail closed)."""
    if newest is None:
        return "no observation available"
    age = now - newest
    return None if age <= limit else f"stale: newest observation published {age} ago (limit {limit})"


def describe_sources() -> Mapping[str, Any]:
    return {"format": SOURCE_FORMAT, "sources": SOURCES, "accepted": list(ACCEPTED)}
