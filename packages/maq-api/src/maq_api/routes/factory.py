"""Strategy Factory SF-1 routes: the version registry and spread profiles (research only).

GET routes read; the two POST routes register a bundled specification file or store a spread
profile (CONFIGURE permission, CSRF, recorded as events). None backtests, opens a PAPER
position or reaches a broker.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maq_api.factory import campaign as campaigns
from maq_api.factory import (
    cost_models,
    costs,
    dynamic_registry,
    evidence,
    generator,
    lifecycle,
    overview,
    registry,
    research_lab,
)
from maq_api.market_provenance import active_server
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _reauth
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.status import EventCategory, Severity

router = APIRouter(prefix="/factory", tags=["strategy factory (research only)"])
INSTRUMENT = Annotated[str, Query(pattern=r"^[A-Z0-9._]{3,16}$")]
SERVER_RE = r"^[A-Za-z0-9 ._()\-]{1,128}$"  # as a broker account's server (services.mt5_accounts)
SERVER = Annotated[str | None, Query(pattern=SERVER_RE)]
PROFILE_DAYS = 28  # the live profile and a stored one cover the last four weeks


class RegisterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str = Field(max_length=128)


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument: str = Field(pattern=r"^[A-Z0-9._]{3,16}$")
    server: str | None = Field(default=None, pattern=SERVER_RE)  # default: the active account's


def _config_dir(ctx: Ctx) -> Path:
    return Path(ctx.settings.config_dir)


@router.get("/strategies")
def strategies(ctx: Ctx, db: Db) -> dict[str, Any]:
    """Registered versions and the bundled specification files."""
    return registry.view(db, _config_dir(ctx))


@router.get("/research")
def research_overview(db: Db) -> dict[str, Any]:
    """The research dashboard: versions with readiness / outcome / eligibility kept apart,
    recorded backtests (gate matrix, corrected DSR), analysis artifacts, campaigns and candidates,
    the activity trail, broker cost profiles, program accounting and the chain check."""
    return overview.build(db)


@router.get("/versions/{version_id}")
def version(version_id: str, db: Db) -> dict[str, Any]:
    try:
        found = registry.detail(db, version_id)
    except registry.RegistryError as error:  # a version in a newer format than this build
        raise HTTPException(409, detail=str(error)) from None
    if found is None:
        raise HTTPException(404, detail="unknown strategy version")
    return found


@router.post("/versions")
def register(body: RegisterBody, request: Request, ctx: Ctx, db: Db) -> JSONResponse:
    """Register a bundled file as an immutable version (same content: the existing row)."""
    operator = getattr(request.state, "operator_id", None)
    try:
        row, created = registry.register(db, _config_dir(ctx), body.file, operator)
    except registry.RegistryError as error:
        status = (
            404
            if error.code == "not_found"
            else 409
            if error.code == "version_label_taken"
            else 422
        )
        return JSONResponse({"error": error.code, "detail": str(error)}, status)
    if created:
        ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_version_registered",
                            f"strategy {row.strategy_id} {row.version_label} registered ({row.id[:12]})",
                            details={"version_id": row.id, "file": body.file})  # fmt: skip
        ctx.bump()
    found = registry.detail(db, row.id)
    return JSONResponse({**(found or {}), "created": created}, 201 if created else 200)


def _profile_server(db: Db, ctx: Ctx, requested: str | None) -> tuple[str | None, str | None]:
    """The server a profile is of, and why: the requested one, else the active DEMO account's,
    else the server the monitor observes the gateway on (no UI-managed account)."""
    if requested:
        return requested, "requested"
    active = active_server(db)
    if active:
        return active, "active account"
    identity = ctx.monitor.snapshot.identity
    if identity is not None and identity.server:
        return identity.server, "observed gateway account"
    return None, None


@router.get("/cost-profile")
def cost_profile(
    db: Db, ctx: Ctx, instrument: INSTRUMENT = "XAUUSD", server: SERVER = None
) -> dict[str, Any]:
    """The live spread profile of the last four weeks of ONE broker server (computed, not
    stored; ``_profile_server``). Quotes of unknown provenance or of another server never count
    (v03.4.8, F-02)."""
    since = datetime.now(UTC) - timedelta(days=PROFILE_DAYS)
    chosen, basis = _profile_server(db, ctx, server)
    return {**costs.profile(db, instrument, since=since, server=chosen),
            "server_basis": basis, "days_window": PROFILE_DAYS}  # fmt: skip


@router.get("/cost-profiles")
def cost_profiles(db: Db, instrument: INSTRUMENT | None = None) -> list[dict[str, Any]]:
    return costs.stored(db, instrument)


@router.post("/cost-profiles")
def store_cost_profile(body: ProfileBody, request: Request, ctx: Ctx, db: Db) -> JSONResponse:
    """Store the current four-week profile; SF-2 refers to it by its id."""
    operator = getattr(request.state, "operator_id", None)
    since = datetime.now(UTC) - timedelta(days=PROFILE_DAYS)
    try:
        server, _ = _profile_server(db, ctx, body.server)
        row = costs.store(db, body.instrument, operator, since=since, server=server)
    except ValueError as error:
        return JSONResponse({"error": "no_quotes", "detail": str(error)}, 422)
    ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_cost_profile_stored",
                        f"{body.instrument} spread profile stored ({row.samples} ticks, {row.id[:12]})",
                        details={"profile_id": row.id, "server": server})  # fmt: skip
    return JSONResponse({"id": row.id, "samples": row.samples, "server": server,
                         "representative": bool(row.profile.get("representative"))}, 201)  # fmt: skip


# --------------------------------------------------------------------------- Phase C writes
class CampaignAction(Reauth):
    """Password + TOTP (or the session's reauth window); optionally only some candidates."""

    model_config = ConfigDict(extra="forbid")
    candidate_ids: list[Annotated[int, Field(ge=1)]] | None = Field(default=None, max_length=10)


CAMPAIGN = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")]


class CampaignCreate(Reauth):
    """The campaign pre-registration (techi-campaign/1), at most 64 KB; validated by the server."""

    model_config = ConfigDict(extra="forbid")
    preregistration: dict[str, Any]


@router.post("/campaigns")
def create_campaign(body: CampaignCreate, request: Request, ctx: Ctx) -> JSONResponse:
    """Pre-register a research campaign (CONFIGURE + reauth). Nothing is generated or run here."""
    import json as _json

    raw = _json.dumps(body.preregistration).encode()
    if len(raw) > 65_536:
        return JSONResponse(
            {"error": "too_large", "detail": "the pre-registration exceeds 64 KB"}, 413
        )
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            row = campaigns.create(db, raw, operator.id)
            result = {"campaign": row.name, "id": row.id, "preregistration_sha256": row.preregistration_sha256,
                      "prior_runs_at_creation": row.preregistration["prior_runs_at_creation"]}  # fmt: skip
        except AuthError as error:
            refused = error
        except campaigns.CampaignError as error:
            return JSONResponse({"error": "refused", "detail": str(error)}, 422)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_created",
                                f"campaign {result['campaign']} pre-registered", details=result)  # fmt: skip
    if refused is not None:
        return error_response(refused)
    return JSONResponse(result, 201)


@router.post("/campaigns/{name}/register")
def register_candidates(
    name: CAMPAIGN, body: CampaignAction, request: Request, ctx: Ctx
) -> JSONResponse:
    """Register the campaign's accepted AI candidates as immutable versions and check their
    evidence (CONFIGURE + reauth). Registration never grants trading eligibility."""
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            result = dynamic_registry.register_campaign(db, name, operator.id, body.candidate_ids)
        except AuthError as error:
            refused = error
        except dynamic_registry.RegistrationError as error:
            return JSONResponse({"error": "refused", "detail": str(error)}, 409)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_candidates_registered",
                                f"campaign {name}: {len(result['candidates'])} candidate(s) processed",
                                details={"campaign": name, "lifecycle": result["lifecycle"]})  # fmt: skip
    if refused is not None:
        return error_response(refused)
    return JSONResponse(result)


@router.post("/campaigns/{name}/freeze")
def freeze_campaign(name: CAMPAIGN, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Freeze the campaign's candidates before any evaluation (CONFIGURE + reauth)."""
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            event = campaigns.freeze(db, campaigns.get(db, name), operator.id)
            result = {"campaign": name, "frozen": event.details["candidates"]}
        except AuthError as error:
            refused = error
        except (campaigns.CampaignError, lifecycle.LifecycleError) as error:
            return JSONResponse({"error": "refused", "detail": str(error)}, 409)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_frozen",
                                f"campaign {name} frozen", details=result)  # fmt: skip
    if refused is not None:
        return error_response(refused)
    return JSONResponse(result)


# --------------------------------------------------------------------------- v03.5 research laboratory
# Compose / preview / create only. No route here (or anywhere in the API) starts a paid generation call:
# research_lab.PAID_GENERATION_FROM_UI is False and paid calls stay the host command --confirm-paid-call.
class LabPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    form: dict[str, Any]


class LabCreate(Reauth):
    """The previewed form, the operator's explicit approval of its exact USD budget and the two shas the
    operator saw (the request is rendered again and must be byte-identical)."""

    model_config = ConfigDict(extra="forbid")
    form: dict[str, Any]
    approve_budget_usd: float = Field(gt=0, le=campaigns.ABSOLUTE_MAX_USD)
    preregistration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _lab_refused(error: Exception) -> JSONResponse:
    return JSONResponse({"error": "refused", "detail": str(error)}, 422)


_LAB_ERRORS = (research_lab.LabError, campaigns.CampaignError, generator.GenerationError, evidence.EvidenceError,
               cost_models.CostModelError)  # fmt: skip


@router.get("/lab")
def lab_options(db: Db) -> dict[str, Any]:
    """The research laboratory's choices (models, templates, snapshots, cost profiles, limits) and the scheduled
    research setting (disabled; not released)."""
    from maq_api.db.models import DashboardSetting

    stored = db.get(DashboardSetting, research_lab.SCHEDULE_SETTING_KEY)
    return {**research_lab.options(db),
            "scheduled_research": research_lab.schedule_setting(stored.value if stored else None)}  # fmt: skip


@router.get("/cost-models")
def cost_model_list(db: Db) -> dict[str, Any]:
    """Standard (techi-cost-profile/1, the recorded C-16/C-18 evidence, read only) next to Raw
    (techi-cost-profile/2): the recorded documents and, per Standard profile, the Raw document that the host
    command would record (built read only; never recorded from here)."""
    opts = research_lab.options(db)
    candidates: list[dict[str, Any]] = []
    for view in opts["cost_profiles"]["standard"]:
        try:
            doc = cost_models.build_raw(db, view["template_version_id"], view["server"])
        except (cost_models.CostModelError, evidence.EvidenceError) as error:
            candidates.append({"template_version_id": view["template_version_id"], "server": view["server"],
                               "available": False, "reason": str(error)})  # fmt: skip
            continue
        digest = cost_models.sha256(doc)
        candidates.append({"template_version_id": view["template_version_id"], "server": view["server"],
                           "available": True, "sha256": digest, "recorded": cost_models.find(db, digest) is not None,
                           "document": doc})  # fmt: skip
    return {"standard": opts["cost_profiles"]["standard"], "raw_recorded": opts["cost_profiles"]["raw_recorded"],
            "raw_candidates": candidates, "default": "standard",
            "record_command": "maq-api factory raw-cost-model --version <template> --server <server> "
                              "[--execute --approve-sha256 <sha256> --operator <name>]"}  # fmt: skip


@router.post("/lab/preview")
def lab_preview(body: LabPreview, request: Request, ctx: Ctx) -> JSONResponse:
    """The pre-registration and the exact first request of a form, in a transaction that is always rolled back:
    nothing is recorded, reserved or sent (no provider is contacted)."""
    operator = getattr(request.state, "operator_id", None)
    with ctx.database.session() as db:
        try:
            result = research_lab.preview(db, body.form, operator)
        except _LAB_ERRORS as error:
            db.rollback()
            return _lab_refused(error)
        finally:
            db.rollback()
    return JSONResponse(result)


@router.post("/lab/campaigns")
def lab_create(body: LabCreate, request: Request, ctx: Ctx) -> JSONResponse:
    """Create the previewed campaign (CONFIGURE + reauth + the explicit budget approval). Any difference from
    the approved preview rolls everything back. Generation is NOT started (host command only)."""
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            result = research_lab.create(db, body.form, operator.id, approved_budget_usd=body.approve_budget_usd,
                                         expected_preregistration_sha256=body.preregistration_sha256,
                                         expected_request_sha256=body.request_sha256)  # fmt: skip
        except AuthError as error:
            refused = error
        except _LAB_ERRORS as error:
            db.rollback()
            return _lab_refused(error)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_created",
                                f"campaign {result['campaign']} pre-registered", details=result)  # fmt: skip
    if refused is not None:
        return error_response(refused)
    return JSONResponse(result, 201)
