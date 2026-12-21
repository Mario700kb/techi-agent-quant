"""UI-4 Research dashboard API (A3 + A4): overview, job queue, equity, comparison, imports and the native workflow.

Reads (permission READ):
* ``GET /research/overview``                      counts: jobs by state, evidence by source / verdict, legacy, packages
* ``GET /research/inputs``                        the research broker's registered inputs (``MAQ_RESEARCH_STORE_DIR``)
* ``GET /research/scalp-study``                   the preregistered scalping study's jobs, progress and records
* ``GET /research/jobs`` / ``/research/jobs/{id}`` the ``research_jobs`` queue (IRE-2) and the evidence of a job
* ``GET /research/evidence/{id}/equity``          cumulative net and drawdown from the stored trades
* ``GET /research/compare?ids=a,b``               metrics and verdicts side by side (2..6 records)
* ``GET /research/packages``                      issued native packages and their evidence

Writes:
* ``POST /research/jobs`` (OPERATE)               queue a typed job (``jobs.submit``: closed spec, hold-out refusal);
                                                  the Docker research engine's broker runs it, the API never does
* ``POST /research/evidence/import`` (CONFIGURE + reauth)       a sealed ``techi-research-evidence/1`` bundle
* ``POST /research/packages`` (CONFIGURE + reauth)              register an issued package (re-checked, stored)
* ``POST /research/packages/{id}/seal`` (CONFIGURE + reauth)    seal the operator's collection, then import

Uploads are base64 in JSON (at most 32 MiB decoded; the body limit applies before parsing). Every import goes through ``maq_api.research.importer``: the
evidence contract, the hold-out and the allow-list are never relaxed here. Nothing here touches a broker, a lock or
the promotion chain; evidence is a record, never a permission.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from maq_api.db.models import (
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchJob,
    ResearchLegacyEvidence,
    ResearchPackageIssue,
)
from maq_api.research import importer, jobs, ledger_cache, worker_status
from maq_api.research.importer import EvidenceStore, ImportRefused
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.status import EventCategory, Severity

router = APIRouter(tags=["research"])

NOTICE: Final = "record only: evidence is never a promotion, PAPER or DEMO permission; financial verdicts are not qualifications"
MAX_UPLOAD: Final = (
    32 * 1024 * 1024
)  # decoded bytes (a native collection holds logs of up to 32 MiB in total)
MAX_BODY: Final = (
    MAX_UPLOAD * 4 // 3 + 64 * 1024
)  # base64 + JSON envelope, enforced before parsing (web_security)
#: The upload routes and their request-body limit (UploadSizeLimit). Every other route keeps its behaviour.
UPLOAD_ROUTE_LIMITS: Final = (
    ("/api/v1/research/evidence/import", MAX_BODY),
    ("/api/v1/research/packages", MAX_BODY),
)
SHA = Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")]
JOB_ID = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9-]{1,64}$")]
PACKAGE_ID = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
QUALIFICATION: Final = (
    "not_qualified"  # evidence never qualifies a strategy (campaign gates do, A5)
)


# ---------------------------------------------------------------------------- helpers
def _store(ctx: Ctx) -> EvidenceStore:
    if ctx.settings.research_evidence_dir is None:
        raise HTTPException(
            503, detail="research evidence store not configured (MAQ_RESEARCH_EVIDENCE_DIR)"
        )
    return EvidenceStore(ctx.settings.research_evidence_dir)


def _allowlist(ctx: Ctx) -> frozenset[str]:
    from maq_api.research import ex5_allowlist

    path = ctx.settings.research_ex5_allowlist
    if path is None or not path.is_file():
        raise HTTPException(
            503, detail="research EX5 allow-list not configured (MAQ_RESEARCH_EX5_ALLOWLIST)"
        )
    return ex5_allowlist.research_package_hashes(path)  # research + research_executor; never pending


def _decode(content: str) -> bytes:
    if len(content) > MAX_UPLOAD * 4 // 3 + 8:
        raise HTTPException(413, detail="the file exceeds 32 MiB")
    try:
        return base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError) as error:
        raise HTTPException(422, detail="content is not valid base64") from error


def _refused(error: ImportRefused) -> JSONResponse:
    return JSONResponse({"error": "refused", "code": error.code, "detail": str(error)[:500]}, 422)


def _statuses(row: ResearchEvidence) -> dict[str, Any]:
    """Engineering acceptance, financial result, qualification and learning eligibility: separate, never merged."""
    return {"engineering": row.engineering_verdict, "financial": row.financial_verdict, "qualification": QUALIFICATION,
            "eligibility": row.eligibility_status, "learning_eligible": row.learning_eligible,
            "promotion_eligible": row.promotion_eligible}  # fmt: skip


def _job(row: ResearchJob, evidence_ids: list[str]) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "state": row.state, "spec": row.spec, "spec_sha256": row.spec_sha256,
            "attempts": row.attempts, "lease_owner": row.lease_owner, "result_sha256": row.result_sha256,
            "error": row.error, "created_at": row.created_at, "finished_at": row.finished_at,
            "evidence": evidence_ids}  # fmt: skip


# ---------------------------------------------------------------------------- reads
@router.get("/research/overview")
def overview(db: Db, ctx: Ctx, request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    job_states = dict(
        db.execute(select(ResearchJob.state, func.count()).group_by(ResearchJob.state)).all()
    )
    by_source = dict(
        db.execute(
            select(ResearchEvidence.source, func.count()).group_by(ResearchEvidence.source)
        ).all()
    )
    financial = dict(db.execute(select(ResearchEvidence.financial_verdict, func.count())
                                .group_by(ResearchEvidence.financial_verdict)).all())  # fmt: skip
    latest = db.scalars(
        select(ResearchEvidence).order_by(ResearchEvidence.imported_at.desc()).limit(5)
    ).all()
    return {
        "notice": NOTICE,
        "jobs": {state: int(job_states.get(state, 0)) for state in jobs.STATES},
        "evidence": {"total": sum(by_source.values()), "by_source": by_source, "financial": financial,
                     "learning_eligible": db.scalar(select(func.count()).select_from(ResearchEvidence)
                                                    .where(ResearchEvidence.learning_eligible.is_(True))) or 0},
        "legacy": db.scalar(select(func.count()).select_from(ResearchLegacyEvidence)) or 0,
        "packages": db.scalar(select(func.count()).select_from(ResearchPackageIssue)) or 0,
        "latest": [{"evidence_id": r.evidence_id, "source": r.source, "trades": r.trades, "net": r.net,
                    "statuses": _statuses(r), "imported_at": r.imported_at} for r in latest],
        "capabilities": {"evidence_store": ctx.settings.research_evidence_dir is not None,
                         "input_store": ctx.settings.research_store_dir is not None,
                         "native_allowlist": ctx.settings.research_ex5_allowlist is not None,
                         "promotion_enabled": ctx.settings.promotion_enabled},
        "reauth_expires_at": _reauth_expires(request, db),
        # F23: the oldest active lease and stuck jobs (read only, bounded; never evidence that a backtest succeeded)
        "worker_leases": worker_status.lease_report(db),
    }  # fmt: skip


def _json_file(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_bytes()[: 1024 * 1024])
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@router.get("/research/inputs")
def inputs(ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    """The broker store's registered inputs: names only (and the strategy's own id / label); never the data.
    v03.9.4-rc3: each strategy carries its organisation (``campaigns.strategy_catalog``: template, generated, variant,
    hypothesis, archived; failed), read from existing records."""
    response.headers["Cache-Control"] = "no-store"
    root = ctx.settings.research_store_dir
    if root is None or not root.is_dir():
        return {"configured": False, "strategies": [], "datasets": [], "cost_models": []}

    def names(folder: str, suffix: str = "") -> list[str]:
        base = root / folder
        if not base.is_dir():
            return []
        return sorted(p.name.removesuffix(suffix) for p in base.iterdir()
                      if p.is_file() and not p.is_symlink() and len(p.name.removesuffix(suffix)) == 64)[:500]  # fmt: skip

    index = _json_file(
        root / "index.json"
    )  # written by the staging tool (names only; the hashes below decide)
    strategies = []
    catalog = _catalog(db)
    for sha in names("strategies", ".json"):
        body = _json_file(root / "strategies" / f"{sha}.json")
        org = catalog.get(sha) or {"category": "unregistered", "failed": False, "generator_ready": False, "parent": None}
        strategies.append({"sha256": sha, "strategy_id": body.get("strategy_id") or body.get("id"),
                           "label": body.get("version_label") or body.get("version") or body.get("name"),
                           "version": body.get("version"), "timeframe": body.get("timeframe"),
                           "status": body.get("status"), "warmup_bars": _warmup_bars(body),
                           "category": org["category"], "failed": org["failed"],
                           "generator_ready": org["generator_ready"], "parent": org["parent"]})  # fmt: skip
    datasets = names("datasets")
    costs = names("costs")
    return {
        "configured": True,
        "strategies": strategies,
        "datasets": datasets,
        "cost_models": costs,
        "dataset_details": [
            _dataset_detail(
                root / "datasets" / sha, sha, (index.get("datasets") or {}).get(sha) or {}
            )
            for sha in datasets
        ],
        "cost_details": [
            _cost_detail(root / "costs" / sha, sha, (index.get("costs") or {}).get(sha) or {})
            for sha in costs
        ],
        "boundaries": _boundaries(),
    }


@router.get("/research/scalp-study")
def scalp_study_view(ctx: Ctx, db: Db, response: Response) -> Any:
    """P1 (2026-12-21): the preregistered scalping study (``research.scalp_view``; not a campaign). Read only: counts,
    progress, leases, recorded per-run results and a labelled ETA projection; never an evaluation or a decision."""
    from maq_api.research import scalp_view

    response.headers["Cache-Control"] = "no-store"
    root = ctx.settings.research_store_dir
    store = root if root is not None and root.is_dir() else None
    index = _json_file(store / "index.json") if store is not None else {}

    def cost(sha: str) -> dict[str, Any] | None:
        if store is None:
            return None
        return _cost_detail(store / "costs" / sha, sha, (index.get("costs") or {}).get(sha) or {})

    def dataset(sha: str) -> dict[str, Any] | None:
        if store is None:
            return None
        return _dataset_detail(store / "datasets" / sha, sha, (index.get("datasets") or {}).get(sha) or {})

    return jsonable_encoder(scalp_view.view(db, describe_cost=cost, describe_dataset=dataset))


_CATALOG: dict[str, Any] = {"at": 0.0, "value": None}
CATALOG_FRESH: Final = 60.0


def _catalog(db: Any) -> dict[str, Any]:
    """v03.22.0 (performance): ``campaigns.strategy_catalog`` (organisation labels for the input list; display only)
    reused for ``CATALOG_FRESH`` seconds; under pytest always fresh (tests register versions within one test)."""
    import sys
    import time

    from maq_api.research import campaigns

    if "pytest" in sys.modules:
        return dict(campaigns.strategy_catalog(db))
    if _CATALOG["value"] is None or time.monotonic() - float(_CATALOG["at"]) > CATALOG_FRESH:
        _CATALOG.update(value=dict(campaigns.strategy_catalog(db)), at=time.monotonic())
    return dict(_CATALOG["value"])


def _warmup_bars(body: dict[str, Any]) -> int | None:
    """The longest indicator period: the minimum number of strategy-timeframe bars before the window start."""
    periods = [int(v["period"]) for v in (body.get("indicators") or {}).values()
               if isinstance(v, dict) and isinstance(v.get("period"), int)]  # fmt: skip
    return max(periods) if periods else None


def _header(path: Path) -> dict[str, str]:
    """The ``# key=value`` header of a bar file (read before any row; at most 8 KiB)."""
    try:
        with path.open("rb") as handle:
            head = handle.read(8192).decode("utf-8", "replace")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in head.splitlines():
        if not line.startswith("#"):
            break
        key, _, value = line[1:].strip().partition("=")
        out[key.strip()] = value.strip()
    return out


def _bar_time(value: str | None) -> str | None:
    """``YYYY.MM.DD HH:MM:SS`` (bar files) as ISO UTC text."""
    if not value:
        return None
    return value.replace(".", "-", 2).replace(" ", "T") + "Z"


def _dataset_detail(
    path: Path, sha: str, registered: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Names and range of one staged dataset. The registered UTC range and span class (staging index) win over the
    file header, whose MT5-export times are broker-server time (reading them as UTC showed a D dataset as C)."""
    from maq_api.research import spans

    head = _header(path)
    reg = registered or {}
    if reg.get("first_utc") and reg.get("last_utc"):
        return {"sha256": sha, "symbol": head.get("symbol"), "timeframe": head.get("timeframe"),
                "source": head.get("source") or head.get("server"), "partition": reg.get("partition"),
                "first_bar": str(reg["first_utc"]).replace("+00:00", "Z"),
                "last_bar": str(reg["last_utc"]).replace("+00:00", "Z"), "clock_rule": head.get("clock_rule"),
                "span_class": reg.get("class") or "D"}  # fmt: skip
    first, last = _bar_time(head.get("first_bar")), _bar_time(head.get("last_bar"))
    span_class: str | None = None
    if first and last:
        try:
            span_class = (
                str(spans.classify(first, last.replace("Z", "+00:00"))["span_class"])
                if first != last
                else None
            )
        except (ValueError, KeyError):
            span_class = None
    return {"sha256": sha, "symbol": head.get("symbol"), "timeframe": head.get("timeframe"),
            "source": head.get("source"), "partition": head.get("partition"), "first_bar": first,
            "last_bar": last, "clock_rule": head.get("clock_rule"), "span_class": span_class}  # fmt: skip


def _cost_detail(path: Path, sha: str, named: dict[str, Any]) -> dict[str, Any]:
    doc = _json_file(path)
    profile, scenario = doc.get("cost_profile") or {}, doc.get("scenario") or {}
    commission = (doc.get("execution") or {}).get("commission_per_lot_round_turn") or {}
    return {"sha256": sha, "profile": profile.get("key"), "profile_version": profile.get("version"),
            "name": named.get("name"), "scenario": scenario.get("id"),
            "commission_per_lot_round_turn": commission.get("value"), "commission_status": commission.get("status"),
            "commission_zero_reason": commission.get("zero_reason"), "format": doc.get("format")}  # fmt: skip


def _boundaries() -> dict[str, Any]:
    from maq_api.research import spans

    register = spans.register()
    return {"holdout_from": jobs.PROTECTED_FROM.isoformat(),
            "spans": [{k: s.get(k) for k in ("id", "span_class", "status", "start", "end")}
                      for s in register["spans"]],
            "validation_exclusions": register["validation_exclusions"],
            "rule": "the whole dataset and the range read (warm-up + window) must lie in D for a development job"}  # fmt: skip


def _job_evidence(db: Db, sha: str) -> list[str]:
    return list(
        db.scalars(
            select(ResearchEvidence.evidence_id).where(ResearchEvidence.job_spec_sha256 == sha)
        )
    )


@router.get("/research/jobs")
def list_jobs(db: Db, response: Response,
              state: Literal["queued", "leased", "succeeded", "failed"] | None = None,
              limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:  # fmt: skip
    response.headers["Cache-Control"] = "no-store"
    query = select(ResearchJob).order_by(ResearchJob.created_at.desc()).limit(limit)
    if state is not None:
        query = query.where(ResearchJob.state == state)
    return {"jobs": [_job(row, _job_evidence(db, row.spec_sha256)) for row in db.scalars(query)]}


@router.get("/research/jobs/{job_id}")
def get_job(db: Db, response: Response, job_id: JOB_ID) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    row = db.get(ResearchJob, job_id)
    if row is None:
        raise HTTPException(404, detail="job not found")
    return {**_job(row, _job_evidence(db, row.spec_sha256)), "result": row.result}


@router.get("/research/evidence/{evidence_id}/equity")
def equity(db: Db, response: Response, evidence_id: SHA) -> dict[str, Any]:
    """Cumulative net (account currency) after each closed trade, and the drawdown from its running peak."""
    response.headers["Cache-Control"] = "no-store"
    row = db.get(ResearchEvidence, evidence_id)
    if row is None:
        raise HTTPException(404, detail="evidence not found")
    trades = db.scalars(select(ResearchEvidenceTrade).where(ResearchEvidenceTrade.evidence_id == evidence_id)
                        .order_by(ResearchEvidenceTrade.seq)).all()  # fmt: skip
    ordered = sorted(trades, key=lambda t: (t.exit_at is None, t.exit_at or t.entry_at, t.seq))
    points, cumulative, peak, worst = [], 0.0, 0.0, 0.0
    for trade in ordered:
        cumulative += trade.net_value or 0.0
        peak = max(peak, cumulative)
        worst = min(worst, cumulative - peak)
        points.append({"seq": trade.seq, "t": trade.exit_at or trade.entry_at, "equity": round(cumulative, 2),
                       "drawdown": round(cumulative - peak, 2)})  # fmt: skip
    return {"evidence_id": evidence_id, "basis": "cumulative trade net from trades.csv (not a broker balance)",
            "points": points, "net": round(cumulative, 2), "max_drawdown": round(-worst, 2),
            "metrics_max_drawdown": row.metrics.get("max_drawdown")}  # fmt: skip


COMPARED: Final = ("trades", "wins", "losses", "net", "gross_profit", "gross_loss", "profit_factor", "expectancy",
                   "win_rate", "max_drawdown", "commission", "swap")  # fmt: skip


@router.get("/research/compare")
def compare(
    db: Db, response: Response, ids: str = Query(pattern=r"^[0-9a-f]{64}(,[0-9a-f]{64}){1,5}$")
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    wanted = list(dict.fromkeys(ids.split(",")))
    rows = {
        r.evidence_id: r
        for r in db.scalars(
            select(ResearchEvidence).where(ResearchEvidence.evidence_id.in_(wanted))
        )
    }
    missing = [i for i in wanted if i not in rows]
    if missing:
        raise HTTPException(404, detail=f"evidence not found: {', '.join(m[:12] for m in missing)}")
    return {"notice": NOTICE + "; native and Docker sources are never equivalent", "metrics": list(COMPARED),
            "items": [{"evidence_id": r.evidence_id, "source": r.source, "strategy_version": r.strategy_version,
                       "instrument": r.instrument, "timeframe": r.timeframe, "window_start": r.window_start,
                       "window_end": r.window_end, "statuses": _statuses(r),
                       "values": {k: r.metrics.get(k) for k in COMPARED}} for r in (rows[i] for i in wanted)]}  # fmt: skip


@router.get("/research/packages")
def packages(db: Db, request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    evidence = {r.package_id: r.evidence_id for r in db.scalars(select(ResearchEvidence)
                                                                .where(ResearchEvidence.package_id.is_not(None)))}  # fmt: skip
    rows = db.scalars(
        select(ResearchPackageIssue).order_by(ResearchPackageIssue.registered_at.desc())
    ).all()
    return {
        "packages": [{"package_id": r.package_id, "revision": r.revision, "package_sha256": r.package_sha256,
                      "ex5_sha256": r.ex5_sha256, "created_at": r.created_at, "registered_at": r.registered_at,
                      "spec": r.manifest.get("spec", {}), "files": sorted(r.manifest.get("files", {})),
                      "evidence_id": evidence.get(r.package_id),
                      "state": "evidence_imported" if r.package_id in evidence else "awaiting_collection"} for r in rows],
        "steps": ["AQ builds the package (host command windows_package build) and registers it here",
                  "the operator runs it by hand on Windows (runbook) and collects the evidence ZIP",
                  "the collection is uploaded here: AQ seals it against the stored package and imports the bundle"],
        "reauth_expires_at": _reauth_expires(request, db),
    }  # fmt: skip


# ---------------------------------------------------------------------------- writes
class JobBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spec: dict[str, Any]


@router.post("/research/jobs")
def submit_job(body: JobBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Queue a typed research job; the same specification returns the existing job (it is never run twice)."""
    with ctx.database.session() as db:
        try:
            row = jobs.submit(
                db, body.spec, operator_id=getattr(request.state, "operator_id", None)
            )
        except jobs.JobError as error:
            return JSONResponse(
                {"error": "refused", "code": error.code, "detail": str(error)[:500]}, 422
            )
        view = _job(row, _job_evidence(db, row.spec_sha256))
        ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "research_job_queued",
                            f"research job {row.id} ({row.kind}) queued", details={"job": row.id, "spec_sha256": row.spec_sha256})  # fmt: skip
    return JSONResponse(jsonable_encoder(view), 201)


class UploadBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=255)
    content_b64: str = Field(min_length=4)


def _write(ctx: Ctx, request: Request, body: UploadBody, action: str, work: Any) -> JSONResponse:
    data = _decode(body.content_b64)
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    result = work(db, data, operator.id)
            except ImportRefused as error:
                ctx.recorder.record(db, EventCategory.CONFIG, Severity.WARNING, f"research_{action}_refused",
                                    f"research {action} refused: {error.code}",
                                    details={"code": error.code, "file": body.filename[:120]})  # fmt: skip
                return _refused(error)
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, f"research_{action}",
                                f"research {action}: {result.get('status')}",
                                details={k: v for k, v in result.items() if isinstance(v, str | int | float | bool)})  # fmt: skip
    if refused is not None:
        return error_response(refused)
    return JSONResponse(
        json.loads(json.dumps(result, default=str)),
        201 if result.get("status") != "unchanged" else 200,
    )


@router.post("/research/evidence/import")
def import_evidence(body: UploadBody, request: Request, ctx: Ctx) -> JSONResponse:
    store = _store(ctx)
    allow = _allowlist(ctx) if ctx.settings.research_ex5_allowlist is not None else frozenset()

    def work(db: Any, data: bytes, actor: str) -> dict[str, Any]:
        outcome = importer.import_bundle(db, data, store=store, ex5_allowlist=allow, actor=actor)
        return {"status": outcome.status, "evidence_id": outcome.key, **outcome.details}

    return _write(ctx, request, body, "evidence_import", work)


@router.post("/research/packages")
def register_package(body: UploadBody, request: Request, ctx: Ctx) -> JSONResponse:
    store, allow = _store(ctx), _allowlist(ctx)

    def work(db: Any, data: bytes, actor: str) -> dict[str, Any]:
        outcome = importer.register_package(db, data, ex5_allowlist=allow, actor=actor, store=store)
        return {"status": outcome.status, "package_id": outcome.key, **outcome.details}

    return _write(ctx, request, body, "package_registration", work)


@router.post("/research/packages/{package_id}/seal")
def seal_collection(
    package_id: PACKAGE_ID, body: UploadBody, request: Request, ctx: Ctx
) -> JSONResponse:
    store, allow = _store(ctx), _allowlist(ctx)

    def work(db: Any, data: bytes, actor: str) -> dict[str, Any]:
        outcome, report = importer.seal_and_import(
            db, package_id, data, store=store, ex5_allowlist=allow, actor=actor
        )
        return {"status": outcome.status, "evidence_id": outcome.key, **outcome.details,
                "seal": {k: report.get(k) for k in ("terminal_build", "terminal_build_source", "history_files",
                                                    "missing_optional", "preset_installed", "limitations")}}  # fmt: skip

    return _write(ctx, request, body, "collection_seal", work)


# ---------------------------------------------------------------------------- automated campaigns (2026-12-04)
class _ApiStore:
    """The research input store, read only (the api never writes it)."""

    def __init__(self, root: Path | None) -> None:
        self.root = root

    def index(self) -> dict[str, Any]:
        return _json_file(self.root / "index.json") if self.root is not None else {}

    def ensure_strategy(self, version_id: str, spec: Any) -> None:  # the worker stages strategies
        return None


class CampaignBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    mode: Literal["existing", "generate"]
    strategies: list[str] = Field(default_factory=list, max_length=30)
    roles: dict[str, dict[str, Any]] = Field(default_factory=dict)
    generation: dict[str, Any] | None = None
    development: dict[str, Any]
    robustness: dict[str, Any]
    limits: dict[str, Any]
    exploratory_paper: dict[str, Any]
    seed: int = Field(default=1, ge=0, le=2**31 - 1)
    note: str | None = Field(default=None, max_length=500)
    # Workstream 3: {automatic: bool}; absent = the policy default (techi-lifecycle-policy/1), validated by the campaign
    lifecycle: dict[str, Any] | None = None


class CampaignAction(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "pause", "resume", "cancel"]


# P1-07: the static parts of the campaign list (the creation form's inputs), also served alone by
# GET /research/campaigns/config. The list keeps them by default (compatibility; the default bytes are unchanged).
CAMPAIGN_CONFIG_KEYS: Final = ("preset", "defaults", "generation", "limits_max", "styles", "statuses", "actions",
                               "lifecycle_policy",
                               "market_intelligence")  # MI: config route only (the list's bytes are unchanged)  # fmt: skip
CAMPAIGN_KEY = r"^rc-[0-9]{4,6}$"


def _campaign_config(db: Db, ctx: Ctx, index: Mapping[str, Any]) -> dict[str, Any]:
    from maq_api.factory import research_lab
    from maq_api.features import registry as features
    from maq_api.research import campaigns, lifecycle_policy, styles

    available, reason = campaigns.generation_status()
    templates = campaigns.ai_templates(db)  # computed once; the styles availability reuses it
    return {
        "preset": campaigns.b3_preset(index), "defaults": campaigns.resolved_defaults(index),
        "generation": {"available": available, "reason": reason, "models": research_lab.research_models(),
                       "templates": templates},
        "limits_max": campaigns.HARD_LIMITS, "styles": styles.availability(db, templates=templates, index=index),
        "statuses": list(campaigns.STATUSES), "actions": list(campaigns.ACTIONS),
        "lifecycle_policy": lifecycle_policy.policy(),
        # MI: the information levels of SF2.2 evolution research (availability, feature provenance, coverage, warnings)
        "market_intelligence": features.market_intelligence_view(index),
    }  # fmt: skip


def _etag_response(request: Request, content: Any) -> Response:
    """The JSON response of ``content`` (the same bytes FastAPI would render) with a strong ETag; 304 without a body
    when the request's If-None-Match names it (P1-07)."""
    response = JSONResponse(content)
    etag = '"' + hashlib.sha256(response.body).hexdigest()[:32] + '"'
    header = request.headers.get("if-none-match", "")
    wanted = {tag.strip().removeprefix("W/") for tag in header.split(",")}
    if etag in wanted or "*" in wanted:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-store"})
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/research/campaigns")
def campaigns_list(
    db: Db,
    ctx: Ctx,
    request: Request,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    cursor: Annotated[str | None, Query(pattern=CAMPAIGN_KEY)] = None,
    include_config: bool = True,
) -> Response:
    """Every campaign (newest key first) and, by default, the creation form's configuration.

    P1-07 (all optional; without them the response is byte for byte the earlier one):
    ``limit`` (+ ``cursor`` = the ``next_cursor`` of the previous page) pages the campaigns and adds ``next_cursor``
    (null on the last page); ``include_config=false`` leaves out the static parts (GET /research/campaigns/config);
    ``If-None-Match`` with the response's ``ETag`` answers 304 without a body."""
    from maq_api.research import campaigns, qualification

    # the store index is read once per request (no cache across requests)
    index = _ApiStore(ctx.settings.research_store_dir).index()
    rows = campaigns.listing(db)
    page: dict[str, Any] = {}
    if limit is not None or cursor is not None:
        if cursor is not None:
            rows = [r for r in rows if str(r["key"]) < cursor]
        size = limit or 50
        more = len(rows) > size
        rows = rows[:size]
        page = {"next_cursor": str(rows[-1]["key"]) if more and rows else None}
    config = _campaign_config(db, ctx, index) if include_config else {}
    body: dict[str, Any] = {"campaigns": rows}
    for key in ("preset", "defaults", "generation", "limits_max", "styles"):  # earlier key order
        if key in config:
            body[key] = config[key]
    # = trial_view(db), kept while its inputs are unchanged (AQ perf, v03.13.1)
    body["trial_accounting"] = campaigns.trial_view_memo(db)
    body["validation"] = validation_availability()  # SF2 closure: is an independent validation span released?
    body["exploratory_label"] = qualification.EXPLORATORY_LABEL
    for key in ("statuses", "actions", "lifecycle_policy"):
        if key in config:
            body[key] = config[key]
    body.update(page)
    return _etag_response(request, jsonable_encoder(body))


def validation_availability() -> dict[str, Any]:
    """SF2 closure: whether an independent validation span (class V, not reserved) is registered
    (``research.spans``, the one reviewed register). Without one, no strategy can pass the validation that formal
    promotion requires (``factory.promotion`` ``validation_missing``)."""
    from maq_api.research import spans

    reg = spans.register()
    available = bool(reg["validation_spans"])
    return {"available": available, "validation_spans": list(reg["validation_spans"]),
            "reserved_spans": list(reg["reserved_spans"]),
            "notice": "independent validation is available" if available else
            "no independent validation span is released: research results cannot be validated or promoted"}  # fmt: skip


@router.get("/research/campaigns/config")
def campaigns_config(db: Db, ctx: Ctx, request: Request) -> Response:
    """P1-07: the creation form's static configuration (preset, resolved defaults, generation models and templates,
    hard limits, styles, statuses, actions, lifecycle policy): the same values as in GET /research/campaigns. Read
    only; ETag / If-None-Match as there."""
    index = _ApiStore(ctx.settings.research_store_dir).index()
    return _etag_response(request, jsonable_encoder(_campaign_config(db, ctx, index)))


@router.get("/research/styles")
def trading_styles(db: Db, ctx: Ctx, response: Response) -> Any:
    """v03.10.2 (C): the trading style profiles (``techi-style-profile/1``) with their computed availability (datasets,
    templates, cost profiles, engine features) and the exact missing capability of an unavailable one. Read only."""
    from maq_api.research import styles

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(styles.availability(db, index=_ApiStore(ctx.settings.research_store_dir).index()))


#: AQ #38 (B14): a campaign's view for display, kept per campaign and store index until one of the tables it read changes
CAMPAIGN_VIEW: Final = ledger_cache.View("campaign", entries=16, long=True)


@router.get("/research/campaigns/{key}")
def campaign_detail(key: Annotated[str, PathParam(pattern=CAMPAIGN_KEY)], db: Db, ctx: Ctx,
                    response: Response) -> Any:  # fmt: skip
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    response.headers["Cache-Control"] = "no-store"
    index = _ApiStore(ctx.settings.research_store_dir).index()
    # the store index is a file, not a table: the view is kept per (campaign, index) and recomputed when either changes
    # a hybrid campaign's next optimization step also reads the free storage (fail closed): part of the key
    kept = (key, hashlib.sha256(json.dumps(index, sort_keys=True, default=str).encode()).hexdigest(),
            campaigns.storage_ok()[0])
    try:
        body, how = CAMPAIGN_VIEW.get(db, lambda s: jsonable_encoder(campaigns.summary(s, key, index)), kept,
                                      sessions=ctx.database.session)  # fmt: skip
    except cv.VersionError as error:
        raise HTTPException(error.status, detail=error.message) from None
    response.headers["X-Display-Cache"] = how
    return body


def _campaign_write(
    ctx: Ctx, request: Request, body: Reauth, work: Any, *, reauth: bool
) -> JSONResponse:
    from maq_api.services import config_versions as cv

    with ctx.database.session() as db:
        if reauth:
            try:
                operator = _reauth(ctx, request, db, body)
            except AuthError as error:
                return error_response(error)
            actor = operator.id
        else:
            actor = getattr(request.state, "operator_id", None) or "operator"
        try:
            with db.begin_nested():
                result = work(db, actor)
        except cv.VersionError as error:
            return JSONResponse(error.body(), error.status)
    ctx.bump()
    return JSONResponse(jsonable_encoder(result), 201)


@router.post("/research/campaigns")
def campaign_create(body: CampaignBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Configure a campaign (reauth). A 'generate' campaign is refused while paid generation is not released."""
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    if body.mode == "generate":
        available, reason = campaigns.generation_status()
        if not available:
            return JSONResponse(
                cv.VersionError(409, "generation_unavailable", reason, "mode").body(), 409
            )
    fields = body.model_dump(exclude={"password", "code"})
    from maq_api.features import registry as features

    refused = features.creation_problem(fields, _ApiStore(ctx.settings.research_store_dir).index())
    if refused is not None:  # Market Intelligence: an external level needs a staged accepted feature file
        return JSONResponse(cv.VersionError(422, "invalid_campaign", refused, "generation").body(), 422)
    return _campaign_write(
        ctx, request, body, lambda db, actor: campaigns.create(db, actor, fields), reauth=True
    )


# P2-02: the creation wizard's live validation. POST because it takes a campaign body, but it has NO side effect: it
# runs the one create path in a savepoint that is always rolled back, then rolls the request's transaction back, so
# nothing is recorded and no key is reserved. No reauth: a validation authorizes nothing (create still needs reauth).
@router.post("/research/campaigns/validate")
def campaign_validate(body: dict[str, Any], request: Request, ctx: Ctx, suggest: bool = True) -> JSONResponse:
    """Would ``POST /research/campaigns`` accept this body? The same problems create reports (``techi-campaign-
    validation/1``), the independent checks, the capacity, the compatible robustness datasets and an allocation the
    rules accept. Never records anything."""
    from pydantic import ValidationError

    from maq_api.services import campaign_wizard

    if "password" in body or "code" in body:  # never a credential on a route that needs none
        return JSONResponse({"error": "invalid_request", "message": "a validation takes no password or code"}, 422)
    try:
        fields = CampaignBody.model_validate(body).model_dump(exclude={"password", "code"})
    except ValidationError as error:
        problems = [{"error": "invalid_request", "field": ".".join(str(x) for x in e["loc"]) or None,
                     "message": str(e["msg"])} for e in error.errors()]  # fmt: skip
        return JSONResponse(jsonable_encoder({"format": campaign_wizard.FORMAT, "valid": False, "busy": False, "problems": problems,
                                              "checks": [], "capacity": None, "records": False,
                                              "suggestions": {"robustness": None, "allocation": None},
                                              "evaluation": None, "effective_allocation": None}))  # fmt: skip
    actor = getattr(request.state, "operator_id", None) or "operator"
    index = _ApiStore(ctx.settings.research_store_dir).index()  # WS-A D-1: staging of the resolved evaluation
    with ctx.database.session() as db:
        try:
            result = campaign_wizard.validate(db, actor, fields, suggest=suggest,
                                              index=index)  # suggest=false: no robustness scan  # fmt: skip
        finally:
            db.rollback()  # nothing of the request's transaction is ever kept
    return JSONResponse(jsonable_encoder(result))


@router.post("/research/campaigns/{key}/actions")
def campaign_action(key: Annotated[str, PathParam(pattern=r"^rc-[0-9]{4,6}$")], body: CampaignAction,
                    request: Request, ctx: Ctx) -> JSONResponse:  # fmt: skip
    """start / resume need a fresh reauth (they schedule backtests); pause / cancel only reduce work."""
    from maq_api.research import campaigns

    return _campaign_write(ctx, request, body, lambda db, actor: campaigns.act(db, actor, key, body.action),
                           reauth=body.action in ("start", "resume"))  # fmt: skip


class CampaignRecovery(Reauth):
    model_config = ConfigDict(extra="forbid")
    # WA-1 design R (AQ #29): the operator's explicit, recorded methodology change of a legacy parent; absent = the
    # parent's evaluation unchanged (the only accepted value is the current gap policy, re-checked by the campaign)
    gap_policy: Literal["source_minutes/1"] | None = None


@router.post("/research/campaigns/{key}/recovery")
def campaign_recovery(key: Annotated[str, PathParam(pattern=r"^rc-[0-9]{4,6}$")], body: CampaignRecovery,
                      request: Request, ctx: Ctx) -> JSONResponse:  # fmt: skip
    """Prepare (as a draft, reauth) the linked recovery campaign of a finished campaign's technically failed jobs.
    Nothing runs until the operator starts it; successful jobs are reused, never re-run."""
    from maq_api.research import campaigns

    index = _ApiStore(ctx.settings.research_store_dir).index()
    return _campaign_write(ctx, request, body,
                           lambda db, actor: campaigns.create_recovery(db, actor, key, index, body.gap_policy),
                           reauth=True)  # fmt: skip


class CampaignRobustness(Reauth):
    """H9: the operator's substitute robustness dataset (validated again by the campaign rules)."""

    model_config = ConfigDict(extra="forbid")
    dataset: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    # WA-1 design R: as CampaignRecovery.gap_policy
    gap_policy: Literal["source_minutes/1"] | None = None


@router.post("/research/campaigns/{key}/robustness")
def campaign_robustness(key: Annotated[str, PathParam(pattern=r"^rc-[0-9]{4,6}$")], body: CampaignRobustness,
                        request: Request, ctx: Ctx) -> JSONResponse:  # fmt: skip
    """H9: prepare (as a draft, reauth) the linked campaign that runs only the missing robustness stage of a finished
    campaign's development candidates on a compatible dataset. No generation, no AI; development evidence reused."""
    from maq_api.research import campaigns

    index = _ApiStore(ctx.settings.research_store_dir).index()
    return _campaign_write(ctx, request, body,
                           lambda db, actor: campaigns.create_robustness(db, actor, key, index, body.dataset,
                                                                         body.gap_policy),
                           reauth=True)  # fmt: skip


class CampaignContinuation(Reauth):
    """v03.9.6: the operator's choices for a linked continuation (validated again by the campaign rules)."""

    model_config = ConfigDict(extra="forbid")
    parent: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None  # None: every evaluated version, by merit
    model: Annotated[str, Field(min_length=3, max_length=64)]
    effort: Literal["low", "medium", "high", "xhigh"] | None = None
    max_ai_usd: Annotated[float, Field(gt=0)]
    max_generated: Annotated[int, Field(ge=1, le=20)]
    max_iterations: Annotated[int, Field(ge=1, le=5)]
    max_variants_per_round: Annotated[int, Field(ge=1, le=10)] = 1
    retry_on_truncation: bool = False
    # v03.9.9 (H6): hybrid research (Python parameter exploration before AI); limits validated by the campaign rules
    hybrid: bool = False
    optimization_variants_per_parent: Annotated[int, Field(ge=1, le=6)] | None = None
    max_optimization_variants: Annotated[int, Field(ge=1, le=24)] | None = None
    # WS-A D-4: the dashboard sends the campaign's style; it must equal the continued campaign's (else 422
    # style_change_refused, checked by campaigns.continuation_body); absent = the continued campaign's style
    style: Annotated[str, Field(min_length=1, max_length=32)] | None = None


@router.get("/research/campaigns/{key}/population")
def campaign_population(key: Annotated[str, PathParam(pattern=CAMPAIGN_KEY)], db: Db, response: Response,
                        generation: int | None = None) -> Any:  # fmt: skip
    """SF2: the evolution view of a local / hybrid evolution campaign (phase, partition, trial ledger, niches,
    finalists, selection look) and its screened members (at most 200, newest last; optionally one generation).
    Read only; screening results are exploratory, never evidence and never a gate verdict."""
    from maq_api.evolution import controller as evolution
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    response.headers["Cache-Control"] = "no-store"
    try:
        _, content = campaigns.latest(db, key)
    except cv.VersionError as error:
        raise HTTPException(error.status, detail=error.message) from None
    found = evolution.view(db, key, content)
    if found is None:
        raise HTTPException(404, detail=f"{key} is not a local or hybrid evolution campaign")
    return jsonable_encoder({**found, "members": evolution.members_view(db, key, generation)})


@router.get("/research/campaigns/{key}/continuation-parents")
def campaign_continuation_parents(key: Annotated[str, PathParam(pattern=CAMPAIGN_KEY)], db: Db, ctx: Ctx,
                                  response: Response) -> Any:  # fmt: skip
    """WS-A D-3: which evaluated version may start a continuation of a finished campaign (manual) and whether a
    continuation by merit could select a parent (``techi-continuation-parents/1``), simulated on the draft the
    continuation would create with the evolution policy. Read only: nothing is recorded, no call is made."""
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    response.headers["Cache-Control"] = "no-store"
    try:
        return jsonable_encoder(
            campaigns.continuation_parents(db, key, _ApiStore(ctx.settings.research_store_dir).index())
        )
    except cv.VersionError as error:
        raise HTTPException(error.status, detail=error.message) from None


@router.post("/research/campaigns/{key}/continuation")
def campaign_continuation(key: Annotated[str, PathParam(pattern=r"^rc-[0-9]{4,6}$")], body: CampaignContinuation,
                          request: Request, ctx: Ctx) -> JSONResponse:  # fmt: skip
    """Prepare (as a draft, reauth) a linked continuation of a finished campaign: improvement only, from a chosen
    version or by merit, with its own budget, versions and rounds. The earlier campaign is never changed."""
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    available, reason = campaigns.generation_status()
    if not available:
        return JSONResponse(cv.VersionError(409, "generation_unavailable", reason, "model").body(), 409)
    index = _ApiStore(ctx.settings.research_store_dir).index()
    choice = body.model_dump(exclude={"password", "code"})
    return _campaign_write(ctx, request, body,
                           lambda db, actor: campaigns.create_continuation(db, actor, key, index, **choice), reauth=True)  # fmt: skip


@router.get("/research/exploratory-paper")
def exploratory_paper_list(db: Db, response: Response) -> Any:
    from maq_api.research import exploratory_paper as xp

    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder({"released": xp.EXPLORATORY_PAPER_RELEASED, "label": xp.LABEL,
                             "enrollments": xp.listing(db), "broker_orders": "never"})  # fmt: skip
