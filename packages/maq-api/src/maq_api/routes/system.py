"""Overview, health, event history, live updates and the local ingest trigger."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from maq_api import __version__
from maq_api.context import ALL_DOMAINS
from maq_api.db.models import AnalysisRun, FusionDecision, Signal, SystemEvent
from maq_api.routes.deps import Ctx, Db
from maq_api.schemas import (
    AgentSummary,
    BuildView,
    EventView,
    Health,
    IngestResult,
    MessageRefView,
    Overview,
    ProviderStatus,
    RuntimeView,
    SignalsToday,
)
from maq_api.services import paper_outcome
from maq_api.services.agents import listed
from maq_api.services.engine_log import read_engine_events
from maq_api.services.events import list_events
from maq_api.services.runtime import detect_topology
from maq_api.status import AgentState, RunStatus, Severity
from maq_api.views import (
    agent_state,
    broker_view,
    components,
    event_view,
    execution_view,
    fusion_view,
    kill_switch_view,
    paper_view,
    signal_view,
    start_of_day,
    system_status,
)

router = APIRouter(tags=["system"])


@router.get("/overview", response_model=Overview)
def overview(ctx: Ctx, db: Db) -> Overview:
    today = start_of_day()
    ctx.sync_agents(db)
    db.flush()
    agents = list(db.scalars(listed()))
    states = [agent_state(a) for a in agents]
    latest_fusion = db.scalars(
        select(FusionDecision).order_by(FusionDecision.created_at.desc()).limit(1)
    ).first()
    latest_signal = db.scalars(
        select(Signal)
        .options(selectinload(Signal.run).selectinload(AnalysisRun.outputs))
        .order_by(Signal.created_at.desc())
        .limit(1)
    ).first()
    # Today's signal counts are about real analysis: simulated runs are counted separately.
    real_runs = select(AnalysisRun.id).where(AnalysisRun.simulated.is_(False))
    counts = dict(
        db.execute(
            select(Signal.final_action, func.count())
            .where(Signal.created_at >= today, Signal.run_id.in_(real_runs))
            .group_by(Signal.final_action)
        ).all()
    )
    rejected = db.scalar(
        select(func.count())
        .select_from(Signal)
        .where(Signal.created_at >= today, Signal.risk_outcome == "rejected",
               Signal.run_id.in_(real_runs))
    )  # fmt: skip
    simulated_today = db.scalar(
        select(func.count())
        .select_from(AnalysisRun)
        .where(AnalysisRun.started_at >= today, AnalysisRun.simulated.is_(True))
    )
    kill = kill_switch_view(ctx)
    config = ctx.config()
    if kill.engaged:
        risk_status = "halted"
    elif config is None:
        risk_status = "unknown"
    elif not config.risk.enforcement.enabled:
        risk_status = "enforcement_off"
    else:
        risk_status = "enforced"
    parts = components(ctx, db)
    activity = db.scalars(select(SystemEvent).order_by(SystemEvent.id.desc()).limit(12))
    return Overview(
        generated_at=datetime.now(UTC),
        system_status=system_status(parts),
        execution=execution_view(),
        broker=broker_view(ctx, db),
        agents=AgentSummary(
            total=len(agents),
            enabled=sum(a.enabled for a in agents),
            configured=sum(a.enabled and a.configured for a in agents),
            ok=states.count(AgentState.OK),
            failing=sum(s in (AgentState.ERROR, AgentState.TIMEOUT) for s in states),
            never_run=states.count(AgentState.NEVER_RUN),
            unavailable=states.count(AgentState.UNAVAILABLE),
            disabled=states.count(AgentState.DISABLED),
        ),
        latest_fusion=fusion_view(latest_fusion),
        latest_signal=signal_view(latest_signal, paper=paper_outcome.outcomes(db, [latest_signal])[latest_signal.id])
        if latest_signal else None,
        signals_today=SignalsToday(
            total=sum(int(v) for v in counts.values()),
            buy=int(counts.get("BUY", 0)),
            sell=int(counts.get("SELL", 0)),
            hold=int(counts.get("HOLD", 0)),
            risk_rejected=int(rejected or 0),
            simulated=int(simulated_today or 0),
        ),
        kill_switch=kill,
        risk_status=risk_status,
        paper=paper_view(ctx, db, recent=5),
        recent_activity=[event_view(e) for e in activity],
        services=parts,
    )


@router.get("/health", response_model=Health)
def health(ctx: Ctx, db: Db) -> Health:
    now = datetime.now(UTC)
    parts = components(ctx, db)
    config = ctx.config()
    providers = (
        [
            ProviderStatus(agent_id=d.id, provider=d.provider, enabled=d.enabled,
                           configured=d.configured, detail=d.configuration_detail,
                           detail_msg=MessageRefView.model_validate(d.configuration_detail_msg)
                           if d.configuration_detail_msg else None)
            for d in ctx.agent_definitions(db)
        ]
        if config
        else []
    )  # fmt: skip
    succeeded = AnalysisRun.status.in_([RunStatus.COMPLETED.value, RunStatus.PARTIAL.value])
    last_ok = db.scalar(
        select(func.max(AnalysisRun.started_at)).where(succeeded, AnalysisRun.simulated.is_(False))
    )
    last_simulated = db.scalar(
        select(func.max(AnalysisRun.started_at)).where(succeeded, AnalysisRun.simulated.is_(True))
    )
    checkout = ctx.head.current()
    errors = db.scalars(
        select(SystemEvent)
        .where(SystemEvent.severity.in_([Severity.ERROR.value, Severity.CRITICAL.value]))
        .order_by(SystemEvent.id.desc())
        .limit(20)
    )
    try:
        revision = ctx.database.current_revision(db)
    except Exception:
        revision = None
    return Health(
        status=system_status(parts),
        version=__version__,
        git_commit=ctx.build.short_commit,  # the commit this process runs (UNKNOWN if None)
        started_at=ctx.started_at,
        uptime_seconds=(now - ctx.started_at).total_seconds(),
        database=ctx.database.backend,
        schema_revision=revision,
        schema_head=ctx.database.head_revision(),
        components=parts,
        providers=providers,
        execution=execution_view(),
        last_successful_analysis_at=last_ok,
        last_ingest_at=ctx.last_ingest_at,
        recent_errors=[event_view(e) for e in errors],
        build=BuildView.model_validate(ctx.build.as_dict()),
        checkout_commit=checkout[:12] if checkout else None,
        restart_required=_restart_required(ctx.build.commit, checkout),
        last_simulated_analysis_at=last_simulated,
    )


def _restart_required(running: str | None, checkout: str | None) -> bool | None:
    if not running or not checkout:
        return None
    return running != checkout


@router.get("/events", response_model=list[EventView])
def events(
    db: Db,
    category: str | None = None,
    severity: str | None = None,
    before_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[EventView]:
    rows = list_events(db, category=category, severity=severity, before_id=before_id, limit=limit)
    return [event_view(e) for e in rows]


@router.get("/events/engine")
def engine_events(
    ctx: Ctx,
    kind: str | None = None,
    before_seq: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """The engine's hash-chained event log, read-only (``maq audit verify`` checks the chain)."""
    available, items = read_engine_events(
        ctx.settings.event_db_path, limit=limit, kind=kind, before_seq=before_seq
    )
    return {"available": available, "source": ctx.settings.event_db_path.name, "items": items}


@router.post("/ingest", response_model=IngestResult)
def ingest(ctx: Ctx) -> IngestResult:
    """Read new cycle files and the paper state now. Local files only: no AI call, no MT5."""
    return ctx.ingest()


@router.get("/version")
def version(ctx: Ctx) -> dict[str, Any]:
    return {
        "name": "TECHI Agent Quant",
        "api_version": __version__,
        "build": ctx.build.build,
        "git_commit": ctx.build.short_commit,
        "branch": ctx.build.branch,
        "phase": execution_view().phase,
    }


@router.get("/runtime", response_model=RuntimeView)
def runtime(ctx: Ctx) -> RuntimeView:
    """What is running where: build, database, gateway and the detected deployment topology."""
    now = datetime.now(UTC)
    snap = ctx.monitor.snapshot
    checkout = ctx.head.current()
    try:
        revision: str | None = ctx.database.current_revision()
    except Exception:
        revision = None
    topology = detect_topology(
        ctx.settings, endpoint=ctx.monitor.endpoint, gateway_configured=ctx.monitor.configured,
        gateway_platform=snap.gateway_platform, gateway_reachable=snap.gateway_reachable,
    )  # fmt: skip
    return RuntimeView(
        generated_at=now,
        build=BuildView.model_validate(ctx.build.as_dict()),
        checkout_commit=checkout[:12] if checkout else None,
        restart_required=_restart_required(ctx.build.commit, checkout),
        started_at=ctx.started_at,
        uptime_seconds=(now - ctx.started_at).total_seconds(),
        database={
            "backend": ctx.database.backend,
            "revision": revision,
            "head": ctx.database.head_revision(),
        },
        gateway={
            "configured": ctx.monitor.configured,
            "state": snap.state.value,
            "version": snap.gateway_version,
            "platform": snap.gateway_platform,
            "uptime_seconds": snap.gateway_uptime_seconds,
            "execution": snap.gateway_execution,
            "last_ok_at": snap.last_ok_at.isoformat() if snap.last_ok_at else None,
        },
        topology=topology,
        timezone={
            "api": "UTC",
            "note": "every timestamp from the API is UTC; the dashboard can show local time",
            "trade_server": snap.server_time,
        },
        dashboard={"served_by_api": ctx.settings.static_dir is not None},
    )


PRICE_EVERY = 0.2  # seconds between two prices on the live channel


def live_price(ctx: Ctx, feed: Any, tick: Any) -> dict[str, Any]:
    source = feed.source()
    return {"terminal": feed.terminal_id, "instrument": feed.instrument, "bid": tick.bid, "ask": tick.ask, "time": tick.at.isoformat(),
            "age_seconds": round((datetime.now(UTC) - tick.at).total_seconds(), 3), "source": {**source, "account_type": ctx.markets.kept_type(
                feed.terminal_id, source["broker_server"], source["account_login_masked"])}}  # fmt: skip


@router.get("/stream")
async def stream(
    request: Request,
    ctx: Ctx,
    once: bool = False,
    interval: Annotated[float, Query(ge=0.5, le=60)] = 5,
    since: Annotated[int | None, Query(ge=0)] = None,
    prices: bool = False,
) -> StreamingResponse:
    """Server-sent events: a ``tick`` with a change counter; clients refetch when it moves.

    P1-07 (additive): ``domains`` lists what changed since the previous tick of this connection (or since ``since``):
    the API path segments of the writes ("research", "factory", ...), ``["*"]`` when anything else changed or the
    history no longer covers the gap, ``[]`` when nothing changed. Clients without it refetch everything as before.

    MT-4: with ``prices`` the same connection also carries ``event: price``, the latest live tick of the scalping terminal, at most
    five times a second (the engine gets every tick, a screen does not need them)."""

    feed = ctx.tick_feed if prices else None

    async def pause() -> AsyncIterator[str]:
        """Until the next ``tick`` event, with the prices in between."""
        shown, end = 0, asyncio.get_running_loop().time() + interval
        while (left := end - asyncio.get_running_loop().time()) > 0:
            if feed is None:
                await asyncio.sleep(left)
                return
            tick = feed.latest()
            if tick is not None and tick.n != shown and feed.problem() is None:
                shown = tick.n
                yield f"event: price\ndata: {json.dumps(live_price(ctx, feed, tick))}\n\n"
            await asyncio.sleep(min(left, PRICE_EVERY))

    async def events() -> AsyncIterator[str]:
        last = -1 if since is None else since
        while True:
            version = ctx.change_counter
            payload = {
                "type": "tick",
                "ts": datetime.now(UTC).isoformat(),
                "version": version,
                "market": ctx.market_counter,
                "broker": ctx.monitor.snapshot.state.value,
                "changed": version != last,
                "domains": ctx.changed_domains(last) if last >= 0 else [ALL_DOMAINS],
            }
            last = version
            yield f"event: tick\ndata: {json.dumps(payload)}\n\n"
            if once or await request.is_disconnected():
                return
            async for price in pause():
                yield price

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


@router.get("/system/db-pool")
async def db_pool(ctx: Ctx) -> dict[str, Any]:
    """Connection-pool observability (AQ #16): checked out, overflow, waits, timeouts, nested
    checkouts and who holds a connection now. Read only; takes no connection itself and runs on the
    event loop, so it still answers when every worker thread is busy (overload diagnosis)."""
    return ctx.database.pool_monitor.snapshot()
