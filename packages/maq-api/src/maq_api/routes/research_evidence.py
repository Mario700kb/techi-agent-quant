"""A4: read-only research evidence (``research_*``, migration 0020). Nothing here writes, imports or permits.

* ``GET /research/evidence``                  accepted evidence, newest first (``source`` / ``strategy_version``)
* ``GET /research/evidence/{evidence_id}``    one record: identity, engine, dataset, metrics, verdicts, raw reference
* ``GET /research/evidence/{evidence_id}/trades``  its trades, values as the exact strings of ``trades.csv``
* ``GET /research/legacy``                    LEGACY_UNVERIFIED archives (W8), kept apart from accepted evidence
* ``GET /research/results``                   per strategy version: accepted evidence by source and verdict, plus
                                              the legacy archives by strategy id (diagnostic only)

Every answer states that evidence is a record, never a promotion, PAPER or DEMO permission.
"""

from __future__ import annotations

import re
from typing import Any, Final, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import select

from maq_api import attribution
from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade, ResearchLegacyEvidence
from maq_api.research import evidence
from maq_api.routes.deps import Db

router = APIRouter(tags=["research"])

NOTICE: Final = "record only: evidence is never a promotion, PAPER or DEMO permission; financial verdicts are not qualifications"
_SHA = r"^[0-9a-f]{64}$"


def _summary(row: ResearchEvidence) -> dict[str, Any]:
    return {
        "evidence_id": row.evidence_id, "source": row.source, "strategy_version": row.strategy_version,
        "package_id": row.package_id, "instrument": row.instrument, "timeframe": row.timeframe,
        "window_start": row.window_start, "window_end": row.window_end, "data_authorization": row.data_authorization,
        "trades": row.trades, "net": row.net, "engineering_verdict": row.engineering_verdict,
        "financial_verdict": row.financial_verdict, "eligibility_status": row.eligibility_status,
        "learning_eligible": row.learning_eligible, "promotion_eligible": row.promotion_eligible,
        "imported_at": row.imported_at,
    }  # fmt: skip


@router.get("/research/evidence")
def list_evidence(
    db: Db,
    response: Response,
    source: Literal["docker_engine", "mt5_native_tester"] | None = None,
    strategy_version: str | None = Query(default=None, pattern=_SHA),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    query = select(ResearchEvidence).order_by(ResearchEvidence.imported_at.desc()).limit(limit)
    if source is not None:
        query = query.where(ResearchEvidence.source == source)
    if strategy_version is not None:
        query = query.where(ResearchEvidence.strategy_version == strategy_version)
    return {"notice": NOTICE, "evidence": [_summary(row) for row in db.scalars(query)]}


def _get(db: Db, evidence_id: str) -> ResearchEvidence:
    row = db.get(ResearchEvidence, evidence_id)
    if row is None:
        raise HTTPException(404, "evidence not found")
    return row


@router.get("/research/evidence/{evidence_id}")
def get_evidence(db: Db, response: Response, evidence_id: str) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if not re.fullmatch(_SHA[1:-1], evidence_id):
        raise HTTPException(404, "evidence not found")
    row = _get(db, evidence_id)
    return {
        "notice": NOTICE, **_summary(row),
        "format": row.format, "duplicate_key": row.duplicate_key, "nonce": row.nonce,
        "job_spec_sha256": row.job_spec_sha256, "cost_model_sha256": row.cost_model_sha256,
        "config_sha256": row.config_sha256,
        "engine": {"kind": row.engine_kind, "ex5_sha256": row.ex5_sha256, "terminal_build": row.terminal_build,
                   "tester_model": row.tester_model, "image": row.engine_image, "engine_sha256": row.engine_sha256},
        "dataset_sha256": row.dataset_sha256, "holdout_boundary": row.holdout_boundary,
        "metrics": row.metrics, "eligibility": row.eligibility, "files": row.manifest.get("files", {}),
        "raw": {"bundle_sha256": row.bundle_sha256, "bundle_bytes": row.bundle_bytes, "storage_ref": row.storage_ref},
        "attribution": attribution.of_research_evidence(row).view(),
        "generated_at": row.generated_at, "imported_by": row.imported_by,
    }  # fmt: skip


@router.get("/research/evidence/{evidence_id}/trades")
def get_trades(db: Db, response: Response, evidence_id: str) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if not re.fullmatch(_SHA[1:-1], evidence_id):
        raise HTTPException(404, "evidence not found")
    _get(db, evidence_id)
    rows = db.scalars(select(ResearchEvidenceTrade).where(ResearchEvidenceTrade.evidence_id == evidence_id)
                      .order_by(ResearchEvidenceTrade.seq))  # fmt: skip
    return {"notice": NOTICE, "evidence_id": evidence_id, "columns": list(evidence.TRADE_COLUMNS),
            "trades": [{"seq": t.seq, **{c: getattr(t, c) for c in evidence.TRADE_COLUMNS}} for t in rows]}  # fmt: skip


def _legacy(row: ResearchLegacyEvidence) -> dict[str, Any]:
    return {
        "id": row.id, "label": row.label, "strategy_id": row.strategy_id, "original_name": row.original_name,
        "classification": row.classification, "learning_eligible": row.learning_eligible,
        "promotion_eligible": row.promotion_eligible, "archive_bytes": row.archive_bytes,
        "storage_ref": row.storage_ref, "entries": row.entries, "summary": row.summary, "note": row.note,
        "registered_at": row.registered_at,
    }  # fmt: skip


@router.get("/research/legacy")
def list_legacy(db: Db, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    rows = db.scalars(select(ResearchLegacyEvidence).order_by(ResearchLegacyEvidence.registered_at))
    return {"notice": "LEGACY_UNVERIFIED: historical reference and diagnostics only; no provenance binding; "
                      "never learning- or promotion-eligible", "legacy": [_legacy(row) for row in rows]}  # fmt: skip


@router.get("/research/results")
def results(db: Db, response: Response) -> dict[str, Any]:
    """Research results by strategy version: what accepted evidence exists, from which source, with which verdicts."""
    response.headers["Cache-Control"] = "no-store"
    groups: dict[str, dict[str, Any]] = {}
    for row in db.scalars(select(ResearchEvidence).order_by(ResearchEvidence.imported_at)):
        group = groups.setdefault(row.strategy_version, {
            "strategy_version": row.strategy_version, "evidence": 0, "by_source": {}, "financial": {},
            "learning_eligible": 0, "native_references": [], "latest_imported_at": None,
        })  # fmt: skip
        group["evidence"] += 1
        group["by_source"][row.source] = group["by_source"].get(row.source, 0) + 1
        group["financial"][row.financial_verdict] = (
            group["financial"].get(row.financial_verdict, 0) + 1
        )
        group["learning_eligible"] += int(row.learning_eligible)
        if row.source == "mt5_native_tester":
            group["native_references"].append({"evidence_id": row.evidence_id, "package_id": row.package_id,
                                               "trades": row.trades, "net": row.net})  # fmt: skip
        group["latest_imported_at"] = row.imported_at
    legacy: dict[str, int] = {}
    for archive in db.scalars(select(ResearchLegacyEvidence)):
        key = archive.strategy_id or "unknown"
        legacy[key] = legacy.get(key, 0) + 1
    return {"notice": NOTICE, "strategies": list(groups.values()), "legacy_by_strategy": legacy,
            "sources_never_equivalent": True}  # fmt: skip
