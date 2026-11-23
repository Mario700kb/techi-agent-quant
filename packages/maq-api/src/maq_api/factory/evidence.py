"""Strategy Factory SF-2: datasets and evidence records (append-only, hash-chained trials).

Evidence is stored as ``factory_trials`` rows whose ``kind`` starts with ``evidence_``; they are
never counted as strategy trials (the deflated Sharpe counts ``backtest`` kinds only). A
convention's ``requires`` is satisfied by the latest evidence of its kind for that version:

* C-01, C-02, C-03  <- ``evidence_indicators`` PASS (ATR: PASS or DOCUMENTED, never hidden)
* C-07              <- ``evidence_bid_basis`` PASS
* C-18              <- ``evidence_broker_costs`` RECORDED (commission from the operator's broker
                       source, swap from the MT5 export)
* C-16              <- computed by the backtest engine per trial (SF-2b): stays open here
* D-SF-9            <- ``evidence_timezone`` RECORDED: the broker's time-zone rule, from a closed
                       set, with its named source. Until then every dataset is TIMEZONE_UNVERIFIED
                       and no backtest may run (no GMT+2/GMT+3 assumption)
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryDataset, FactoryStrategyVersion, FactoryTrial, MarketSnapshot
from maq_api.factory import mt5_export
from maq_api.factory.spec import load

COVERS = {"evidence_indicators": ("C-01", "C-02", "C-03"), "evidence_bid_basis": ("C-07",),
          "evidence_broker_costs": ("C-18",)}  # fmt: skip
SATISFIED = {"evidence_indicators": ("PASS",), "evidence_bid_basis": ("PASS",),
             "evidence_broker_costs": ("RECORDED",)}  # fmt: skip


class EvidenceError(ValueError):
    pass


def _version(session: Session, version_id: str) -> FactoryStrategyVersion:
    row = session.get(FactoryStrategyVersion, version_id)
    if row is None:
        raise EvidenceError("unknown strategy version (register it first)")
    return row


def register_dataset(
    session: Session, export: mt5_export.Export, operator: str | None
) -> tuple[FactoryDataset, bool]:
    existing = session.get(FactoryDataset, export.sha256)
    if existing is not None:
        return existing, False
    report = mt5_export.quality(export)
    utc = mt5_export.utc_times(export)
    tf = export.meta["timeframe"].removeprefix("PERIOD_")
    row = FactoryDataset(
        id=export.sha256, instrument=export.meta["symbol"], timeframe=tf,
        source=f"mt5-export:{export.meta.get('company', '?')[:24]}/{export.meta.get('server', '?')[:24]}",
        first_bar=utc[0], last_bar=utc[-1], rows=export.rows,
        quality={**report, "meta": export.meta,
                 "utc_note": "first/last bar: server time minus the offset at the export, an "
                             "approximation until the time-zone rule is verified (TIMEZONE_UNVERIFIED)"},
        registered_by=operator,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row, True


def append_trial(session: Session, *, version_id: str, dataset_id: str | None, kind: str,
                 settings: dict[str, Any], result: dict[str, Any] | None, verdict: str) -> FactoryTrial:  # fmt: skip
    last = session.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc()).limit(1)).first()
    prev = last.row_hash if last else None
    created = datetime.now(UTC)
    body = json.dumps({"prev": prev, "version": version_id, "dataset": dataset_id, "kind": kind,
                       "settings": settings, "result": result, "verdict": verdict,
                       "created_at": created.isoformat()}, sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
    row = FactoryTrial(strategy_version_id=version_id, dataset_id=dataset_id, kind=kind,
                       settings=settings, result=result, verdict=verdict, created_at=created,
                       prev_hash=prev, row_hash=hashlib.sha256(body.encode()).hexdigest())  # fmt: skip
    session.add(row)
    session.flush()
    return row


def mt5_evidence(
    session: Session, version_id: str, data: bytes, operator: str | None
) -> dict[str, Any]:
    """Register the export as a dataset and record the C-01/02/03 and C-07 evidence."""
    _version(session, version_id)
    export = mt5_export.parse(data)
    dataset, created = register_dataset(session, export, operator)
    indicators = mt5_export.indicator_evidence(export)
    utc = mt5_export.utc_times(export)
    quotes = [(q.quote_time, q.bid, q.ask) for q in session.scalars(
        select(MarketSnapshot).where(MarketSnapshot.instrument == export.meta["symbol"],
                                     MarketSnapshot.source == "mt5-gateway",
                                     MarketSnapshot.quote_time >= utc[0]))]  # fmt: skip
    bid = mt5_export.bid_basis_evidence(export, quotes)
    ind_row = append_trial(session, version_id=version_id, dataset_id=dataset.id, kind="evidence_indicators",
                           settings={"tolerance": mt5_export.TOLERANCE, "operator": operator},
                           result=indicators, verdict=indicators["verdict"])  # fmt: skip
    bid_row = append_trial(session, version_id=version_id, dataset_id=dataset.id, kind="evidence_bid_basis",
                           settings={"recent_days": 14, "operator": operator}, result=bid,
                           verdict=bid["verdict"])  # fmt: skip
    return {"dataset": {"id": dataset.id, "created": created, "rows": dataset.rows, "quality": dataset.quality},
            "indicators": {"trial": ind_row.id, **indicators}, "bid_basis": {"trial": bid_row.id, **bid}}  # fmt: skip


def broker_costs(session: Session, version_id: str, *, commission_per_lot: float, currency: str,
                 source: str, operator: str | None) -> FactoryTrial:  # fmt: skip
    """C-18: the operator's verified commission; the swap comes from the latest MT5 export."""
    _version(session, version_id)
    if commission_per_lot < 0 or commission_per_lot > 1000:
        raise EvidenceError("commission per lot (round trip) must be 0..1000")
    if len(source.strip()) < 5:
        raise EvidenceError("name the source of the commission (document, page, statement)")
    latest = session.scalars(
        select(FactoryDataset).order_by(FactoryDataset.registered_at.desc()).limit(1)
    ).first()
    meta = ((latest.quality or {}).get("meta") or {}) if latest else {}
    swap = {k: meta.get(k) for k in ("swap_mode", "swap_long", "swap_short", "swap_rollover3days")}
    verdict = "RECORDED" if latest is not None and swap["swap_long"] is not None else "INCOMPLETE"
    return append_trial(session, version_id=version_id, dataset_id=latest.id if latest else None,
                        kind="evidence_broker_costs",
                        settings={"commission_per_lot_round_trip": commission_per_lot, "currency": currency,
                                  "source": source.strip()[:300], "operator": operator},
                        result={"swap": swap, "swap_source": "mt5 export header" if latest else None},
                        verdict=verdict)  # fmt: skip


# the broker server's rule: a fixed offset, or GMT+2 / GMT+3 switching on the US or EU DST dates
TIMEZONE_RULES = ("fixed_utc", *(f"fixed_{s}{h:02d}" for s in "+-" for h in range(1, 13)),
                  "gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst")  # fmt: skip


def timezone_rule(session: Session, version_id: str, *, rule: str, source: str,
                  operator: str | None) -> FactoryTrial:  # fmt: skip
    """D-SF-9: the broker's server time-zone rule with the source that states it."""
    _version(session, version_id)
    if rule not in TIMEZONE_RULES:
        raise EvidenceError(f"rule must be one of {', '.join(TIMEZONE_RULES)}")
    if len(source.strip()) < 5:
        raise EvidenceError("name the source of the rule (broker document, support answer, date)")
    return append_trial(session, version_id=version_id, dataset_id=None, kind="evidence_timezone",
                        settings={"rule": rule, "source": source.strip()[:300], "operator": operator},
                        result={"status": "TIMEZONE_VERIFIED"}, verdict="RECORDED")  # fmt: skip


def status(session: Session, version_id: str) -> dict[str, Any]:
    """Which ``requires`` are satisfied by recorded evidence, and what still blocks a backtest."""
    row = _version(session, version_id)
    spec = load(row.spec)
    trials = list(session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == version_id, FactoryTrial.kind.startswith("evidence_"))
        .order_by(FactoryTrial.id)))  # fmt: skip
    latest: dict[str, FactoryTrial] = {}
    for t in trials:
        latest[t.kind] = t
    satisfied: dict[str, dict[str, Any]] = {}
    for kind, ids in COVERS.items():
        found = latest.get(kind)
        if found is not None and found.verdict in SATISFIED[kind]:
            for cid in ids:
                satisfied[cid] = {"trial": found.id, "kind": kind, "verdict": found.verdict,
                                  "at": found.created_at.isoformat()}  # fmt: skip
    open_items = [f"{c.id} needs evidence: {r}" for c in spec.conventions for r in (c.requires or [])
                  if c.id not in satisfied]  # fmt: skip
    unresolved = [
        f"{c.id} unresolved: {c.topic}" for c in spec.conventions if c.status == "unresolved"
    ]
    tz = latest.get("evidence_timezone")
    if tz is None or tz.verdict != "RECORDED":
        open_items.append(
            "D-SF-9 TIMEZONE_UNVERIFIED: the broker server time-zone rule is not recorded"
        )
    timezone = (
        {"status": "TIMEZONE_VERIFIED", "rule": tz.settings.get("rule"), "trial": tz.id}
        if (tz is not None and tz.verdict == "RECORDED")
        else {"status": "TIMEZONE_UNVERIFIED"}
    )
    return {"version_id": version_id, "satisfied": satisfied, "open": unresolved + open_items,
            "timezone": timezone,
            "backtest_ready": not unresolved and not open_items,
            "evidence": [{"trial": t.id, "kind": t.kind, "verdict": t.verdict, "dataset": t.dataset_id,
                          "at": t.created_at.isoformat()} for t in trials]}  # fmt: skip
