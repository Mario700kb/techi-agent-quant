"""Operator actions that are not trading: agent connectivity probes, AI analysis requests and the read-only
operator actions inbox (F4: ``GET /operator/actions`` lists pending gates; it never performs one).

None of these routes can reach a broker. A paid analysis needs the server-side
switch (``MAQ_API_ENABLE_PAID_ANALYSIS=1``), a request, and a separate
confirmation with the one-time code and an explicit cost acknowledgement.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from sqlalchemy import select

from maq_api.db.models import AnalysisRequest, DashboardSetting
from maq_api.routes.deps import Ctx, Db, client_ip
from maq_api.schemas import (
    AiPricesBody,
    AnalysisAgentOption,
    AnalysisConfigView,
    AnalysisConfirm,
    AnalysisMode,
    AnalysisPreferences,
    AnalysisRequestCreate,
    AnalysisRequestCreated,
    AnalysisRequestView,
    ProbeResultView,
)
from maq_api.security import audit
from maq_api.services import ai_costs
from maq_api.services import operator_actions as actions_inbox
from maq_api.services.agent_probe import AgentProber, ProbeResult
from maq_api.services.agents import account_readiness, apply_probes, provider_accounts
from maq_api.services.analysis import MODES, TIMEFRAMES, AnalysisError
from maq_api.status import ConnectionState, EventCategory, Severity

router = APIRouter(tags=["operator"])

_STATUS = {"invalid": 422, "disabled": 403, "busy": 409, "conflict": 409, "no_data": 409,
           "halted": 409,
           "expired": 410, "not_found": 404, "duplicate": 409, "usage_limit": 409}  # fmt: skip
ANALYSIS_KEY = "analysis"
NOTICE = (
    "AI analysis is not trading authorization: results are recorded and shown, nothing is sent "
    "to a broker (broker writes are locked). Each paid run calls every selected agent exactly once "
    "-- no automatic retries."
)


def _fail(error: AnalysisError) -> HTTPException:
    return HTTPException(
        _STATUS.get(error.code, 400), detail={"error": error.code, "message": str(error)}
    )


def analysis_preferences(db: Db) -> AnalysisPreferences:
    row = db.get(DashboardSetting, ANALYSIS_KEY)
    if row is None:
        return AnalysisPreferences()
    try:
        return AnalysisPreferences.model_validate(row.value)
    except ValueError:
        return AnalysisPreferences()


# --------------------------------------------------------------------------- actions inbox (F4)
@router.get("/operator/actions")
def operator_actions(ctx: Ctx, db: Db) -> dict[str, Any]:
    """Every pending operator gate in one list (``techi-operator-actions/1``), derived on read from the request's
    session. Each entry names its gate, target, dashboard page and whether that page needs a fresh reauth; nothing
    here starts, approves, enrolls or lifts anything (``executable`` is always false)."""
    return actions_inbox.collect(
        db,
        ea_latest=dict(ctx.ea_importer.latest),
        promotion_enabled=bool(ctx.settings.promotion_enabled),
    )


# --------------------------------------------------------------------------- agents
@router.post("/agents/probe", response_model=list[ProbeResultView])
def probe_agents(ctx: Ctx, db: Db) -> list[ProbeResultView]:
    """Free connectivity checks (``<cli> --version``, the provider's /models). No tokens are used."""
    config = ctx.config()
    if config is None:
        raise HTTPException(
            409, detail={"error": "invalid_config", "message": "configuration is invalid"}
        )
    accounts = provider_accounts(db)
    # AQ #16: release the pooled connection before the external checks (CLI runs, /models calls
    # take seconds); the session re-acquires one for the writes below (expire_on_commit=False).
    db.commit()
    results = [r for r in AgentProber(config).probe_all() if r.agent_id not in accounts]
    ctx.sync_agents(db)
    apply_probes(db, results)
    for name, account in accounts.items():  # API accounts: their last free test (needs reauth)
        readiness = account_readiness(account)
        state = readiness["authenticated"]["state"]
        results.append(ProbeResult(
            name, {"yes": True, "no": False}.get(state), readiness["authenticated"]["detail"],
            None, account.last_checked_at or datetime.now(UTC), readiness,
        ))  # fmt: skip
    ctx.recorder.record(
        db, EventCategory.ANALYSIS, Severity.INFO, "agents_probed",
        "agent connectivity probed: " + ", ".join(
            f"{r.agent_id}={'ok' if r.available else 'n/a' if r.available is None else 'failed'}" for r in results
        ),
    )  # fmt: skip
    ctx.bump()
    return [ProbeResultView.model_validate(r, from_attributes=True) for r in results]


# --------------------------------------------------------------------------- analysis
@router.get("/analysis/config", response_model=AnalysisConfigView)
def analysis_config(ctx: Ctx, db: Db) -> AnalysisConfigView:
    service = ctx.analysis
    selectable = service.selectable_agents(db)
    names = {
        "gpt": "GPT / Codex",
        "claude": "Claude",
        "gemini": "Gemini",
        "deepseek": "DeepSeek (research)",
    }
    active = service.active(db)
    snap = ctx.monitor.snapshot
    live = (
        snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
        and snap.account is not None
    )
    return AnalysisConfigView(
        paid_enabled=service.paid_enabled,
        modes=[
            AnalysisMode(
                id="research",
                label="Research (real AI providers)",
                paid=True,
                description="Selected research agents analyse live, FRESH DEMO market data; "
                "fusion and risk checks run. Each agent is called once (own timeout, no retries) "
                "and may cost money.",
                available=service.disabled_reason("research", db) is None and live,
                reason=service.disabled_reason("research", db)
                or (None if live else "needs a connected MT5 Demo gateway for live market data"),
            ),
            AnalysisMode(
                id="offline_simulation",
                label="Offline simulation (free)",
                paid=False,
                description="Deterministic simulated agents (no provider, no cost) on historical "
                "DEMO bars when the gateway is connected, otherwise on synthetic bars. Results are "
                "labelled SIMULATED and never count as real AI.",
                available=True,
                reason=None,
            ),
        ],
        timeframes=list(TIMEFRAMES),
        instruments=ctx.analysis.instruments(),  # MT5 + Binance symbols while the feed runs
        agents=[
            *[
                AnalysisAgentOption(
                    id=a,
                    display_name=names[a],
                    selectable=selectable.get(a) is None,
                    reason=selectable.get(a),
                )
                for a in ("gpt", "claude", "gemini", "deepseek")
            ],
            AnalysisAgentOption(
                id="trading",
                display_name="DeepSeek (trading department)",
                selectable=False,
                reason="needs MT5 tools on the Windows machine; not part of Phase 2 analysis",
            ),
        ],
        active_request=AnalysisRequestView.model_validate(active) if active else None,
        preferences=analysis_preferences(db),
        market_data=(
            "live DEMO data via the MT5 gateway"
            if live
            else f"MT5 gateway {snap.state.value}: research runs are unavailable"
        ),
        notice=NOTICE,
    )


@router.get("/analysis/requests", response_model=list[AnalysisRequestView])
def list_requests(
    db: Db, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[AnalysisRequestView]:
    rows = db.scalars(
        select(AnalysisRequest).order_by(AnalysisRequest.created_at.desc()).limit(limit)
    )
    return [AnalysisRequestView.model_validate(r) for r in rows]


@router.get("/analysis/requests/{request_id}", response_model=AnalysisRequestView)
def get_request(request_id: str, db: Db) -> AnalysisRequestView:
    row = db.get(AnalysisRequest, request_id)
    if row is None:
        raise HTTPException(
            404, detail={"error": "not_found", "message": "unknown analysis request"}
        )
    return AnalysisRequestView.model_validate(row)


@router.post("/analysis/requests", response_model=AnalysisRequestCreated, status_code=201)
async def create_request(
    body: AnalysisRequestCreate,
    ctx: Ctx,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> AnalysisRequestCreated:
    """Create a request. Research: returns a one-time code to confirm; nothing is called yet.
    Offline simulation: starts at once (no provider, no cost).

    Idempotent with ``Idempotency-Key`` (or ``client_request_id``): a repeat returns the first
    request with 200 and ``replayed: true`` and starts nothing.
    """
    service = ctx.analysis
    key = idempotency_key or body.client_request_id
    with ctx.database.session() as db:
        existing = service.find_by_key(db, key)
        if existing is not None:
            response.status_code = 200
            view = AnalysisRequestCreated.model_validate(existing)
            view.replayed = True
            return view
    market = None
    if body.mode in MODES and not MODES[body.mode]:
        try:
            market = await service.market_context(
                body.instrument.upper(), body.timeframe, body.mode
            )
        except AnalysisError as error:
            raise _fail(error) from None
    with ctx.database.session() as db:
        try:
            request, code = service.create(
                db, instrument=body.instrument, timeframe=body.timeframe, mode=body.mode,
                agents=body.agents, cost_per_call=analysis_preferences(db).cost_per_call_usd,
                idempotency_key=key,
            )  # fmt: skip
        except AnalysisError as error:
            if error.code == "duplicate":  # lost a race with an identical request
                db.rollback()
                existing = service.find_by_key(db, key)
                if existing is not None:
                    response.status_code = 200
                    replay = AnalysisRequestCreated.model_validate(existing)
                    replay.replayed = True
                    return replay
            raise _fail(error) from None
        view = AnalysisRequestCreated.model_validate(request)
        view.confirmation_code = code
    if market is not None:
        service.submit(view.id, market)
    ctx.bump()
    return view


@router.post("/analysis/requests/{request_id}/confirm", response_model=AnalysisRequestView)
async def confirm_request(
    request_id: str, body: AnalysisConfirm, ctx: Ctx, http: Request
) -> AnalysisRequestView:
    """Confirm one paid run: the one-time code and an explicit cost acknowledgement. ENG-05 (v03.4.5): the
    confirmation is recorded in the config audit chain with the operator and address (attributable)."""
    service = ctx.analysis
    with ctx.database.session() as db:
        request = db.get(AnalysisRequest, request_id)
        if request is None:
            raise HTTPException(
                404, detail={"error": "not_found", "message": "unknown analysis request"}
            )
        instrument, timeframe, mode = request.instrument, request.timeframe, request.mode
    try:
        market = await service.market_context(
            instrument, timeframe, mode
        )  # before anything is queued
    except AnalysisError as error:
        raise _fail(error) from None
    with ctx.database.session() as db:
        try:
            request = service.confirm(db, request_id, code=body.confirmation_code,
                                      acknowledge_costs=body.acknowledge_costs)  # fmt: skip
        except AnalysisError as error:
            if error.code == "expired":
                db.commit()  # keep the "expired" state
            raise _fail(error) from None
        view = AnalysisRequestView.model_validate(request)
        audit.append(db, action="analysis.paid_run_confirmed", target_type="analysis_request", target_id=request_id,
                     actor=getattr(http.state, "operator_id", None), ip=client_ip(http),
                     summary=f"paid analysis confirmed: {view.instrument} {view.timeframe}, {view.paid_calls} call(s)",
                     details={"mode": view.mode, "agents": view.agents.get("ids"),
                              "paid_calls": view.paid_calls, "cost_acknowledged": view.cost_acknowledged})  # fmt: skip
    service.submit(request_id, market)
    ctx.bump()
    return view


@router.post("/analysis/requests/{request_id}/discard", response_model=AnalysisRequestView)
def discard_request(request_id: str, ctx: Ctx, db: Db) -> AnalysisRequestView:
    try:
        request = ctx.analysis.discard(db, request_id)
    except AnalysisError as error:
        raise _fail(error) from None
    return AnalysisRequestView.model_validate(request)


@router.get("/ai-costs")
def ai_cost_summary(db: Db) -> dict[str, Any]:
    """Estimated AI spend: tokens reported by each provider x a list price per model."""
    return ai_costs.summary(db)


@router.put("/settings/ai-prices")
def update_ai_prices(body: AiPricesBody, ctx: Ctx, db: Db) -> dict[str, Any]:
    """Operator prices per model (USD per 1M tokens); every real call is re-estimated."""
    value = {"prices": {m: p.model_dump() for m, p in body.prices.items()}}
    row = db.get(DashboardSetting, ai_costs.PRICES_KEY)
    if row is None:
        db.add(DashboardSetting(key=ai_costs.PRICES_KEY, value=value))
    else:
        row.value = value
    db.flush()
    changed = ai_costs.recompute(db)
    ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "ai_prices_updated",
                        f"AI prices updated ({len(body.prices)} model(s)); {changed} call(s) re-estimated",
                        details={"models": sorted(body.prices)})  # fmt: skip
    ctx.bump()
    return ai_costs.summary(db)


@router.put("/settings/analysis", response_model=AnalysisPreferences)
def update_analysis_preferences(body: AnalysisPreferences, ctx: Ctx, db: Db) -> AnalysisPreferences:
    """Analysis defaults and per-call cost estimates (display only; they enable nothing)."""
    row = db.get(DashboardSetting, ANALYSIS_KEY)
    value = body.model_dump()
    if row is None:
        db.add(DashboardSetting(key=ANALYSIS_KEY, value=value))
    else:
        row.value = value
    ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "analysis_preferences_updated",
                        "AI analysis preferences updated")  # fmt: skip
    ctx.bump()
    return body
