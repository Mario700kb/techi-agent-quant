"""A5 Research Learning Engine (first increment): diagnostics, strategy comparison and hypothesis tracking.

Reads (permission READ):
* ``GET /research/evidence/{id}/diagnostics``  ``techi-strategy-diagnostics/1`` of one accepted evidence record
* ``GET /research/learning``                   the strategy comparison (``techi-strategy-comparison/1``, sources never
                                               pooled, never ranked), the hypotheses and the failure taxonomy
* ``GET /research/hypotheses/{key}``           one hypothesis with its immutable version history
Writes (CONFIGURE + reauth; audited ``config_versions``):
* ``POST /research/hypotheses``                propose a hypothesis (``techi-hypothesis/1``)
* ``POST /research/hypotheses/{key}/status``   move it along ``EDGES``; supported / rejected need eligible evidence

Diagnostics are computed on read from stored evidence: nothing is re-run, stored, estimated or fetched from a broker,
and nothing here touches a lock, PAPER, DEMO or the promotion chain. Engineering acceptance and financial results are
reported apart; no diagnostic, comparison or hypothesis is ever a qualification.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Final

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade
from maq_api.research import diagnostics, evidence
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _reauth
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.services import config_versions as cv
from maq_api.services import research_hypotheses as hyp

router = APIRouter(tags=["research"])

SHA = Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")]
KEY = Annotated[str, PathParam(pattern=r"^h-[0-9]{4,6}$")]
MAX_COMPARED: Final = 200  # the newest accepted records in the comparison


def _record(row: ResearchEvidence) -> dict[str, Any]:
    return {
        "evidence_id": row.evidence_id, "source": row.source, "strategy_version": row.strategy_version,
        "instrument": row.instrument, "timeframe": row.timeframe, "dataset_sha256": row.dataset_sha256,
        "window_start": row.window_start.isoformat(), "window_end": row.window_end.isoformat(),
        "data_authorization": row.data_authorization, "engineering_verdict": row.engineering_verdict,
        "financial_verdict": row.financial_verdict, "learning_eligible": row.learning_eligible,
        "eligibility": row.eligibility,
    }  # fmt: skip


def _diagnose(db: Any, row: ResearchEvidence) -> dict[str, Any]:
    trades = db.scalars(select(ResearchEvidenceTrade).where(ResearchEvidenceTrade.evidence_id == row.evidence_id)
                        .order_by(ResearchEvidenceTrade.seq))  # fmt: skip
    rows = [{c: getattr(t, c) for c in evidence.TRADE_COLUMNS} for t in trades]
    return diagnostics.build(_record(row), rows)


@router.get("/research/evidence/{evidence_id}/diagnostics")
def evidence_diagnostics(db: Db, response: Response, evidence_id: SHA) -> Any:
    response.headers["Cache-Control"] = "no-store"
    row = db.get(ResearchEvidence, evidence_id)
    if row is None:
        raise HTTPException(404, "evidence not found")
    try:
        return jsonable_encoder(_diagnose(db, row))
    except diagnostics.DiagnosticsError as error:
        return JSONResponse({"error": error.code, "detail": str(error)[:300]}, 422)


@router.get("/research/learning")
def learning(db: Db, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    rows = db.scalars(
        select(ResearchEvidence).order_by(ResearchEvidence.imported_at.desc()).limit(MAX_COMPARED)
    )
    built, refused = [], []
    for row in rows:
        try:
            built.append(_diagnose(db, row))
        except diagnostics.DiagnosticsError as error:
            refused.append({"evidence_id": row.evidence_id, "code": error.code})
    return jsonable_encoder({
        "comparison": diagnostics.compare(built), "refused": refused, "hypotheses": hyp.listing(db),
        "taxonomy": {"format": diagnostics.TAXONOMY, "thresholds": diagnostics.THRESHOLDS},
        "hypothesis_statuses": list(hyp.STATUSES), "hypothesis_edges": {k: sorted(v) for k, v in hyp.EDGES.items()},
        "blocked": {"span_classes": "OD-18 open: no D/V/C/H classification, nothing is generator-visible",
                    "trial_count_binding": "OD-17 open: N bases are not reported here",
                    "ai_diagnosis": "needs an AI budget approval (LL-4); not built"},
        "notice": diagnostics.QUALIFICATION,
    })  # fmt: skip


@router.get("/research/hypotheses/{key}")
def hypothesis(db: Db, response: Response, key: KEY) -> Any:
    response.headers["Cache-Control"] = "no-store"
    latest = cv.latest_version(db, hyp.KIND, key)
    if latest == 0:
        raise HTTPException(404, "hypothesis not found")
    return jsonable_encoder({"hypothesis": cv.view(cv.get_version(db, hyp.KIND, key, latest)),
                             "history": cv.history(db, hyp.KIND, key)})  # fmt: skip


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    direction: str
    size: float


class HypothesisBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    family: str | None = Field(default=None, max_length=64)
    mechanism: str = Field(min_length=1, max_length=2000)
    prediction: Prediction
    falsification: str = Field(min_length=1, max_length=1000)
    applies_to: list[str] = Field(min_length=1, max_length=20)
    source: str
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)


class StatusBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    status: str
    reason: str = Field(min_length=3, max_length=1000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)
    base_version: int = Field(ge=1)


def _write(ctx: Ctx, request: Request, body: Reauth, work: Any) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            return error_response(error)
        try:
            with db.begin_nested():
                result = work(db, operator.id)
        except cv.VersionError as error:
            return JSONResponse(error.body(), error.status)
    ctx.bump()
    return JSONResponse(jsonable_encoder(result), 201)


@router.post("/research/hypotheses")
def propose_hypothesis(body: HypothesisBody, request: Request, ctx: Ctx) -> JSONResponse:
    fields = body.model_dump(exclude={"password", "code"}, exclude_none=True)
    return _write(ctx, request, body, lambda db, actor: hyp.create(db, actor, fields))


@router.post("/research/hypotheses/{key}/status")
def hypothesis_status(key: KEY, body: StatusBody, request: Request, ctx: Ctx) -> JSONResponse:
    if not all(re.fullmatch(r"[0-9a-f]{64}", r) for r in body.evidence_refs):
        return JSONResponse({"error": "invalid_hypothesis", "field": "evidence_refs",
                             "message": "evidence ids (sha256)"}, 422)  # fmt: skip
    return _write(ctx, request, body, lambda db, actor: hyp.change_status(
        db, actor, key, status=body.status, reason=body.reason, evidence_refs=body.evidence_refs,
        base_version=body.base_version))  # fmt: skip
