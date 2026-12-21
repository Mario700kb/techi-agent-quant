"""Strategy Factory SF-1 routes: the version registry and spread profiles (research only).

GET routes read; the two POST routes register a bundled specification file or store a spread
profile (CONFIGURE permission, CSRF, recorded as events). None backtests, opens a PAPER
position or reaches a broker.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maq_api import messages
from maq_api.db.models import StrategyApprovalRequest
from maq_api.factory import campaign as campaigns
from maq_api.factory import (
    cost_models,
    costs,
    dynamic_registry,
    evidence,
    generator,
    holdout_dataset,
    lifecycle,
    manager,
    overview,
    promotion,
    registry,
    research_lab,
)
from maq_api.market_provenance import active_server
from maq_api.research import ledger_cache
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, Db, client_ip
from maq_api.security import audit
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

# F6a (wave 4, soft variant): the four legacy factory campaign routes keep working until Strategy Research has parity,
# but every call is logged with a message code and answered with deprecation headers (and a coded field on success)
# naming the successor. The ai_step child campaigns call ``factory.campaign`` directly (never these routes) and the
# trial ledger is unchanged.
log = logging.getLogger(__name__)
LEGACY_CODE = "factory.legacy_route_deprecated"
LEGACY_SUCCESSOR = "/api/v1/research/campaigns"


def _legacy_call(route: str, request: Request) -> tuple[str, messages.MessageRef]:
    text, ref = messages.coded(LEGACY_CODE, route=route)
    log.warning(text, extra={"event": "factory_legacy_route", "code": LEGACY_CODE, "route": route,
                             "operator": getattr(request.state, "operator_id", None)})  # fmt: skip
    return text, ref


def _legacy(response: JSONResponse, notice: tuple[str, messages.MessageRef]) -> JSONResponse:
    """The deprecation headers on every answer of a legacy route."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = f'<{LEGACY_SUCCESSOR}>; rel="successor-version"'
    response.headers["X-TECHI-Message-Code"] = LEGACY_CODE
    return response


def _legacy_ok(
    body: dict[str, Any], notice: tuple[str, messages.MessageRef], status: int = 200
) -> JSONResponse:
    """A successful legacy answer: the body plus the coded deprecation fields, serialized once, with the headers."""
    payload = {
        **body,
        "deprecation": notice[0],
        "deprecation_msg": notice[1],
        "successor": LEGACY_SUCCESSOR,
    }
    return _legacy(JSONResponse(payload, status), notice)


class CampaignCreate(Reauth):
    """The campaign pre-registration (techi-campaign/1), at most 64 KB; validated by the server."""

    model_config = ConfigDict(extra="forbid")
    preregistration: dict[str, Any]


@router.post("/campaigns")
def create_campaign(body: CampaignCreate, request: Request, ctx: Ctx) -> JSONResponse:
    """Pre-register a research campaign (CONFIGURE + reauth). Nothing is generated or run here. LEGACY (F6a):
    deprecated in favour of Strategy Research (``/research/campaigns``)."""
    import json as _json

    notice = _legacy_call("POST /factory/campaigns", request)
    raw = _json.dumps(body.preregistration).encode()
    if len(raw) > 65_536:
        return _legacy(
            JSONResponse(
                {"error": "too_large", "detail": "the pre-registration exceeds 64 KB"}, 413
            ),
            notice,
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
            return _legacy(JSONResponse({"error": "refused", "detail": str(error)}, 422), notice)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_created",
                                f"campaign {result['campaign']} pre-registered", details=result)  # fmt: skip
    if refused is not None:
        return _legacy(error_response(refused), notice)
    return _legacy_ok(result, notice, 201)


@router.post("/campaigns/{name}/register")
def register_candidates(
    name: CAMPAIGN, body: CampaignAction, request: Request, ctx: Ctx
) -> JSONResponse:
    """Register the campaign's accepted AI candidates as immutable versions and check their
    evidence (CONFIGURE + reauth). Registration never grants trading eligibility. LEGACY (F6a)."""
    notice = _legacy_call("POST /factory/campaigns/{name}/register", request)
    refused: AuthError | None = None
    result: dict[str, Any] = {}
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            result = dynamic_registry.register_campaign(db, name, operator.id, body.candidate_ids)
        except AuthError as error:
            refused = error
        except dynamic_registry.RegistrationError as error:
            return _legacy(JSONResponse({"error": "refused", "detail": str(error)}, 409), notice)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_candidates_registered",
                                f"campaign {name}: {len(result['candidates'])} candidate(s) processed",
                                details={"campaign": name, "lifecycle": result["lifecycle"]})  # fmt: skip
    if refused is not None:
        return _legacy(error_response(refused), notice)
    return _legacy_ok(result, notice)


@router.post("/campaigns/{name}/freeze")
def freeze_campaign(name: CAMPAIGN, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Freeze the campaign's candidates before any evaluation (CONFIGURE + reauth). LEGACY (F6a)."""
    notice = _legacy_call("POST /factory/campaigns/{name}/freeze", request)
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
            return _legacy(JSONResponse({"error": "refused", "detail": str(error)}, 409), notice)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_frozen",
                                f"campaign {name} frozen", details=result)  # fmt: skip
    if refused is not None:
        return _legacy(error_response(refused), notice)
    return _legacy_ok(result, notice)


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
    the approved preview rolls everything back. Generation is NOT started (host command only). LEGACY (F6a)."""
    notice = _legacy_call("POST /factory/lab/campaigns", request)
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
            return _legacy(_lab_refused(error), notice)
        if refused is None:
            ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_campaign_created",
                                f"campaign {result['campaign']} pre-registered", details=result)  # fmt: skip
    if refused is not None:
        return _legacy(error_response(refused), notice)
    return _legacy_ok(result, notice, 201)


# --------------------------------------------------------------------------- v03.5.0 Strategy Manager
# GET routes read only. Every POST needs CONFIGURE, CSRF and the admin reauth (password + TOTP, or the
# 5-minute window); a recorded transition is a ``strategy_lifecycle_events`` row linked to a
# ``config_audit_events`` event, a refused one only an audit event. Nothing here backtests, opens PAPER,
# reaches a broker, evaluates the hold-out or deletes a registered record.
VERSION_ID = Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")]
DRAFT_ID = Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")]
TARGET_ID = Annotated[str, PathParam(pattern=r"^([0-9a-f]{32}|[0-9a-f]{64})$")]
FILTER = Annotated[str | None, Query(max_length=64, pattern=r"^[A-Za-z0-9_.\- ]*$")]
ACTION = Literal["request_holdout", "start_experimental_paper", "mark_paper_eligible", "start_paper",
                 "pause_paper", "resume_paper", "complete_paper", "mark_demo_eligible", "disable", "enable",
                 "archive", "restore"]  # fmt: skip


class TransitionBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: ACTION
    reason: str = Field(min_length=3, max_length=500)


class BulkBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(min_length=1, max_length=50)
    action: Literal["archive", "restore", "disable"]
    reason: str = Field(min_length=3, max_length=500)


class CloneBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^([0-9a-f]{32}|[0-9a-f]{64})$")
    version: str = Field(pattern=r"^\d+\.\d+(\.\d+)?$", max_length=16)
    note: str = Field(default="", max_length=500)


def _lifecycle_error(error: lifecycle.VersionLifecycleError) -> JSONResponse:
    return JSONResponse(
        {"error": error.code, "detail": str(error), "detail_msg": error.message}, error.status
    )


#: AQ #38 (B14): every registered version's row for display, kept until one of the tables it read changes
MANAGER_VIEW: Final = ledger_cache.View("manager")


@router.get("/manager")
def manager_list(request: Request, ctx: Ctx, response: Response,
                 view: Literal["active", "archived", "all"] = "active",
                 q: FILTER = None, state: FILTER = None, family: FILTER = None, timeframe: FILTER = None,
                 campaign: FILTER = None, verdict: FILTER = None) -> dict[str, Any]:  # fmt: skip
    """The Strategy Manager list (``active`` hides archived versions; ``archived`` is the archived view)."""
    with ctx.database.session() as db:
        kept, how = MANAGER_VIEW.get(db, manager.every_row, sessions=ctx.database.session)
        body = manager.listing(db, view=view, q=q, state=state, family=family, timeframe=timeframe,
                               campaign=campaign, verdict=verdict, kept=kept)  # fmt: skip
        body["reauth_expires_at"] = _reauth_expires(request, db)
    response.headers["X-Display-Cache"] = how
    return body


@router.get("/manager/compare")
def manager_compare(
    db: Db, ids: Annotated[str, Query(max_length=400, pattern=r"^[0-9a-f,]+$")]
) -> JSONResponse:
    try:
        return JSONResponse(manager.compare(db, [i for i in ids.split(",") if i]))
    except lifecycle.VersionLifecycleError as error:
        return _lifecycle_error(error)


@router.get("/manager/versions/{version_id}")
def manager_version(version_id: VERSION_ID, db: Db) -> dict[str, Any]:
    try:
        found = manager.detail(db, version_id)
    except registry.RegistryError as error:
        raise HTTPException(409, detail=str(error)) from None
    if found is None:
        raise HTTPException(404, detail="unknown strategy version")
    return found


@router.get("/lifecycle/{version_id}")
def lifecycle_view(version_id: VERSION_ID, db: Db) -> dict[str, Any]:
    try:
        return lifecycle.view(db, version_id)
    except lifecycle.UnknownVersionError:
        raise HTTPException(404, detail="unknown strategy version") from None


def _audit_refusal(db: Db, request: Request, operator: str, target: str, action: str,
                   error: lifecycle.VersionLifecycleError) -> None:  # fmt: skip
    audit.append(db, action=lifecycle.AUDIT_REFUSED, target_type=lifecycle.AUDIT_TARGET, target_id=target,
                 summary=f"lifecycle: {action} refused ({error.code})",
                 details={"action": action, "code": error.code, "detail": str(error)},
                 actor=operator, ip=client_ip(request), severity="warning")  # fmt: skip


PROMOTION_DISABLED = {
    "error": "promotion_disabled",
    "detail": "strategy promotion is disabled in this release (OD-10; MAQ_API_ENABLE_PROMOTION)",
}


def _promotion_off(ctx: Ctx) -> JSONResponse | None:
    """OD-10: approvals and promotion transitions are refused unless promotion is explicitly enabled."""
    return None if ctx.settings.promotion_enabled else JSONResponse(PROMOTION_DISABLED, 403)


@router.post("/lifecycle/{version_id}")
def lifecycle_transition(version_id: VERSION_ID, body: TransitionBody, request: Request,
                         ctx: Ctx) -> JSONResponse:  # fmt: skip
    if body.action in lifecycle.PROMOTION_ACTIONS and (off := _promotion_off(ctx)) is not None:
        return off
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    event = lifecycle.transition_version(db, version_id, body.action, actor=operator.id,
                                                         reason=body.reason, ip=client_ip(request))  # fmt: skip
            except lifecycle.UnknownVersionError:
                raise HTTPException(404, detail="unknown strategy version") from None
            except lifecycle.VersionLifecycleError as error:
                _audit_refusal(db, request, operator.id, version_id, body.action, error)
                return _lifecycle_error(error)
            ctx.bump()
            return JSONResponse({"event": event.id, "from": event.from_state, "to": event.to_state,
                                 "audit_event_id": event.audit_event_id,
                                 "lifecycle": lifecycle.view(db, version_id)}, 201)  # fmt: skip
    assert refused is not None
    return error_response(refused)


@router.post("/manager/bulk")
def manager_bulk(body: BulkBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Archive / restore / disable several versions: all or nothing."""
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                done = manager.bulk(db, body.ids, body.action, actor=operator.id, reason=body.reason,
                                    ip=client_ip(request))  # fmt: skip
            except manager.BulkRefused as error:
                audit.append(db, action=lifecycle.AUDIT_REFUSED, target_type=lifecycle.AUDIT_TARGET,
                             summary=f"lifecycle: bulk {body.action} refused ({len(error.refused)} version(s))",
                             details={"action": body.action, "refused": [r["version_id"] for r in error.refused]},
                             actor=operator.id, ip=client_ip(request), severity="warning")  # fmt: skip
                return JSONResponse({"error": "bulk_refused", "refused": error.refused}, 409)
            except lifecycle.VersionLifecycleError as error:
                return _lifecycle_error(error)
            ctx.bump()
            return JSONResponse({"done": done}, 201)
    assert refused is not None
    return error_response(refused)


@router.post("/drafts")
def create_draft(body: CloneBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Clone a version (or a draft) into a new research DRAFT; the source is never changed."""
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    row = manager.clone(
                        db, body.source_id, body.version, actor=operator.id, note=body.note
                    )
            except lifecycle.VersionLifecycleError as error:
                return _lifecycle_error(error)
            audit.append(db, action="factory.draft_created", target_type="strategy_draft", target_id=row.id,
                         summary=f"draft {row.strategy_id} {row.version_label} cloned from {body.source_id[:12]}",
                         details={"source_id": body.source_id, "spec_sha256": row.spec_sha256},
                         actor=operator.id, ip=client_ip(request))  # fmt: skip
            ctx.bump()
            return JSONResponse(manager.draft(db, row.id), 201)
    assert refused is not None
    return error_response(refused)


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: DRAFT_ID, db: Db) -> dict[str, Any]:
    found = manager.draft(db, draft_id)
    if found is None:
        raise HTTPException(404, detail="unknown draft")
    return found


@router.get("/deletion/{target_id}")
def deletion_check(target_id: TARGET_ID, db: Db) -> dict[str, Any]:
    """Whether an id (draft or version) may be deleted, and why not (read only)."""
    return manager.deletion_eligibility(db, target_id)


@router.post("/drafts/{target_id}/delete")
def delete_draft(target_id: TARGET_ID, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Physically delete an ELIGIBLE draft; a registered version is always refused."""
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    gone = manager.delete_draft(db, target_id)
            except lifecycle.VersionLifecycleError as error:
                _audit_refusal(db, request, operator.id, target_id, "delete", error)
                return _lifecycle_error(error)
            audit.append(db, action="factory.draft_deleted", target_type="strategy_draft", target_id=target_id,
                         summary=f"draft {gone['strategy_id']} {gone['version']} deleted",
                         details={"spec_sha256": gone["spec_sha256"]}, actor=operator.id, ip=client_ip(request))  # fmt: skip
            ctx.bump()
            return JSONResponse({"deleted": gone}, 200)
    assert refused is not None
    return error_response(refused)


# --------------------------------------------------------------------------- v03.5.1 promotion + approvals
# GET routes read only (the gating chain, the approvals, the sealed hold-out descriptors: never a bar). The
# two POST routes are the two steps of an operator approval: a REQUEST (CONFIGURE + reauth) and a DECISION
# (CONFIGURE + a FRESH password + TOTP in the request: the reauth window never covers a decision). An
# approved decision records the lifecycle transition through ``factory.promotion`` (every guard re-checked).
# No route evaluates the hold-out (host command ``maq-api factory holdout-evaluate`` only), and the synthetic
# promotion seam is never used here (``promotion.production_policy``).
REQUEST_ID = Annotated[int, PathParam(ge=1, le=2_147_483_647)]


class ApprovalRequestBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal[
        "mark_paper_eligible", "mark_demo_eligible", "evaluate_holdout"
    ]  # the last: OD-P1
    reason: str = Field(min_length=3, max_length=500)


class ApprovalDecisionBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=3, max_length=500)
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _audit_approval_refusal(db: Db, request: Request, operator: str, target: str, what: str,
                            error: lifecycle.VersionLifecycleError) -> None:  # fmt: skip
    audit.append(db, action=promotion.AUDIT_REFUSED, target_type=promotion.AUDIT_TARGET, target_id=target,
                 summary=f"approval: {what} refused ({error.code})",
                 details={"what": what, "code": error.code, "detail": str(error)},
                 actor=operator, ip=client_ip(request), severity="warning")  # fmt: skip


@router.get("/promotion/{version_id}")
def promotion_chain(version_id: VERSION_ID, db: Db) -> dict[str, Any]:
    """The gating chain of one version: every link, what is met and what is missing (read only)."""
    try:
        return promotion.chain(db, version_id)
    except lifecycle.UnknownVersionError:
        raise HTTPException(404, detail="unknown strategy version") from None


@router.get("/approvals")
def approval_list(request: Request, ctx: Ctx,
                  status: Literal["pending", "decided", "all"] = "all") -> dict[str, Any]:  # fmt: skip
    with ctx.database.session() as db:
        return {"approvals": promotion.approvals(db, status=status),
                "policy": promotion.production_policy(db).record(),
                "reauth_expires_at": _reauth_expires(request, db)}  # fmt: skip


@router.get("/holdout-datasets")
def holdout_datasets(db: Db) -> dict[str, Any]:
    """The registered SEALED hold-out descriptors (sha256, server, window, provenance; never a bar)."""
    return {"datasets": holdout_dataset.listing(db)}


@router.post("/approvals")
def approval_request(body: ApprovalRequestBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Step 1: request the approval of a promotion transition (refused unless every guard passes now)."""
    if (off := _promotion_off(ctx)) is not None:
        return off
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    row = promotion.request_approval(db, body.version_id, body.action, actor=operator.id,
                                                     reason=body.reason, policy=promotion.production_policy(db),
                                                     ip=client_ip(request))  # fmt: skip
            except lifecycle.UnknownVersionError:
                raise HTTPException(404, detail="unknown strategy version") from None
            except lifecycle.VersionLifecycleError as error:
                _audit_approval_refusal(
                    db, request, operator.id, body.version_id, f"request {body.action}", error
                )
                return _lifecycle_error(error)
            ctx.bump()
            return JSONResponse(promotion.request_view(db, row), 201)
    assert refused is not None
    return error_response(refused)


@router.post("/approvals/{request_id}/decision")
def approval_decision(request_id: REQUEST_ID, body: ApprovalDecisionBody, request: Request,
                      ctx: Ctx) -> JSONResponse:  # fmt: skip
    """Step 2: approve or reject; needs a FRESH password + TOTP (never the reauth window)."""
    if (off := _promotion_off(ctx)) is not None:
        return off
    refused: AuthError | None = None
    with ctx.database.session() as db:
        try:
            if body.password is None or body.code is None:  # the window never covers an approval
                raise AuthError(403, "reauth_required")
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            refused = error
        else:
            try:
                with db.begin_nested():
                    row = promotion.decide(db, request_id, body.decision, actor=operator.id, reason=body.reason,
                                           evidence_sha=body.evidence_sha256,
                                           policy=promotion.production_policy(db), ip=client_ip(request))  # fmt: skip
            except lifecycle.VersionLifecycleError as error:
                _audit_approval_refusal(
                    db, request, operator.id, str(request_id), f"decision {body.decision}", error
                )
                return _lifecycle_error(error)
            ctx.bump()
            req = db.get(StrategyApprovalRequest, row.request_id)
            assert req is not None
            return JSONResponse({**promotion.request_view(db, req),
                                 "lifecycle": lifecycle.view(db, req.strategy_version_id)}, 201)  # fmt: skip
    assert refused is not None
    return error_response(refused)
