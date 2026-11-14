"""Build response models from the database, the monitor and the config."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.context import AppContext
from maq_api.db.models import (
    Agent,
    AgentOutput,
    AnalysisRun,
    FusionDecision,
    PaperEquityPoint,
    PaperOrder,
    RiskEvaluation,
    Signal,
    SystemEvent,
)
from maq_api.schemas import (
    AccountView,
    AgentOutputView,
    AgentStats,
    AgentView,
    BrokerView,
    ComponentHealth,
    EquityPoint,
    EventView,
    ExecutionAuthorization,
    FusionView,
    KillSwitchView,
    PaperOrderView,
    PaperView,
    QuoteView,
    RiskEvaluationView,
    RunSummary,
    SignalView,
)
from maq_api.services.agents import agent_stats
from maq_api.status import AgentState, ConnectionState, DataOrigin, ServiceState
from maq_core import safety


def start_of_day(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return datetime.combine(now.date(), time(0), tzinfo=UTC)


def execution_view() -> ExecutionAuthorization:
    info = safety.describe()
    return ExecutionAuthorization(
        phase=str(info["phase"]),
        mode=str(info["mode"]),
        broker_writes_locked=bool(info["broker_writes_locked"]),
        broker_writes_permitted=bool(info["broker_writes_permitted"]),
        allowed_account_kinds=list(info["allowed_account_kinds"]),  # type: ignore[call-overload]
        rules=list(info["rules"]),  # type: ignore[call-overload]
    )


def kill_switch_view(ctx: AppContext) -> KillSwitchView:
    switch = ctx.kill_switch()
    state = switch.state()
    if state is None:
        return KillSwitchView(engaged=False, file=switch.path.name)
    return KillSwitchView(
        engaged=True,
        mode=state.mode.value,
        reason=state.reason,
        engaged_at=state.engaged_at,
        engaged_by=state.engaged_by,
        file=switch.path.name,
    )


def event_view(event: SystemEvent) -> EventView:
    return EventView.model_validate(event)


def agent_state(agent: Agent) -> AgentState:
    if not agent.enabled:
        return AgentState.DISABLED
    if not agent.configured:
        return AgentState.UNAVAILABLE
    if agent.last_status is None:
        return AgentState.NEVER_RUN
    try:
        return AgentState(agent.last_status)
    except ValueError:
        return AgentState.ERROR


def agent_view(
    session: Session,
    agent: Agent,
    *,
    running: dict[str, str] | None = None,
    selectable: dict[str, str | None] | None = None,
) -> AgentView:
    state = agent_state(agent)
    if (running or {}).get(agent.id) == "running":
        activity = "running"
    elif state in (AgentState.ERROR, AgentState.TIMEOUT):
        activity = "error"
    else:
        activity = "idle"
    reason = (selectable or {}).get(
        agent.id, "not a research agent" if agent.role != "research" else None
    )
    if agent.role != "research":
        reason = "needs MT5 tools on the Windows machine; not part of Phase 2 analysis"
    return AgentView(
        availability=agent.availability or "unknown",
        availability_detail=agent.availability_detail,
        availability_checked_at=agent.availability_checked_at,
        availability_latency_ms=agent.availability_latency_ms,
        activity=activity,
        last_success_at=agent.last_success_at,
        last_failure_at=agent.last_failure_at,
        last_failure=agent.last_failure,
        analysis_selectable=agent.role == "research" and reason is None,
        analysis_reason=reason,
        id=agent.id,
        display_name=agent.display_name,
        role=agent.role,
        provider=agent.provider,
        model=agent.model,
        transport=agent.transport,
        enabled=agent.enabled,
        configured=agent.configured,
        configuration_detail=agent.configuration_detail,
        state=agent_state(agent).value,
        last_run_at=agent.last_run_at,
        last_status=agent.last_status,
        last_error=agent.last_error,
        last_latency_ms=agent.last_latency_ms,
        stats=AgentStats.model_validate(agent_stats(session, agent.id)),
    )


def output_view(output: AgentOutput, instrument: str | None = None) -> AgentOutputView:
    view = AgentOutputView.model_validate(output)
    view.instrument = instrument
    return view


def fusion_view(fusion: FusionDecision | None) -> FusionView | None:
    return FusionView.model_validate(fusion) if fusion is not None else None


def signal_view(signal: Signal, *, with_agents: bool = True) -> SignalView:
    view = SignalView.model_validate(signal, from_attributes=True)
    if with_agents:
        view.agents = [output_view(o, signal.instrument) for o in signal.run.outputs]
        view.fusion = fusion_view(signal.run.fusion)
    else:
        view.agents, view.fusion = [], None
    return view


def run_summary(run: AnalysisRun) -> RunSummary:
    summary = RunSummary.model_validate(run, from_attributes=True)
    summary.fusion_action = run.fusion.action if run.fusion else None
    summary.final_action = run.signal.final_action if run.signal else None
    return summary


def risk_view(risk: RiskEvaluation) -> RiskEvaluationView:
    return RiskEvaluationView.model_validate(risk)


# --------------------------------------------------------------------------- broker / market
def broker_view(ctx: AppContext) -> BrokerView:
    snap = ctx.monitor.snapshot
    account = ctx.monitor.account_view()
    endpoint = ctx.monitor.endpoint
    terminal = snap.terminal or {}
    return BrokerView(
        last_error_at=snap.last_error_at,
        consecutive_failures=snap.consecutive_failures,
        next_retry_at=snap.next_retry_at,
        gateway_reachable=snap.gateway_reachable,
        rejected_account_kind=snap.rejected_kind,
        terminal_connected=terminal.get("connected"),
        terminal_ping_ms=terminal.get("ping_ms"),
        endpoint_transport=endpoint.transport if endpoint else None,
        endpoint_warning=endpoint.warning if endpoint else None,
        available_symbols=len(snap.available_symbols)
        if snap.available_symbols is not None
        else None,
        state=snap.state.value,
        configured=ctx.monitor.configured,
        detail=snap.detail,
        checked_at=snap.checked_at,
        last_ok_at=snap.last_ok_at,
        latency_ms=snap.latency_ms,
        gateway_version=snap.gateway_version,
        gateway_execution=snap.gateway_execution,
        account=AccountView.model_validate(account) if account else None,
    )


def quote_views(ctx: AppContext) -> list[QuoteView]:
    snap = ctx.monitor.snapshot
    stale_after = ctx.settings.stale_after_seconds
    connected = snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
    origin = snap.origin.value if connected else DataOrigin.UNAVAILABLE.value
    views = []
    for instrument in ctx.monitor.instruments:
        quote = snap.quotes.get(instrument)
        if quote is None or quote.bid is None or quote.ask is None:
            views.append(
                QuoteView(
                    broker_symbol=quote.broker_symbol if quote else None,
                    instrument=instrument, bid=None, ask=None, spread=None, quote_time=None,
                    observed_at=None, age_seconds=None, freshness="unavailable",
                    origin=DataOrigin.UNAVAILABLE.value,
                    error=(quote.error if quote else None) or (None if connected else snap.state.value),
                )
            )  # fmt: skip
            continue
        age = ctx.monitor.age(quote.quote_time)
        # A quote read while connected can still be old (market closed, feed stalled);
        # a quote kept from before a disconnect is stale by definition.
        stale = not connected or age is None or age > stale_after
        views.append(
            QuoteView(
                instrument=instrument,
                broker_symbol=quote.broker_symbol,
                bid=quote.bid,
                ask=quote.ask,
                spread=round(quote.ask - quote.bid, 10),
                quote_time=quote.quote_time,
                observed_at=quote.observed_at,
                age_seconds=age,
                freshness="stale" if stale else "fresh",
                origin=origin if connected else snap.origin.value,
                error=quote.error,
            )
        )
    return views


# --------------------------------------------------------------------------- paper
def paper_view(ctx: AppContext, session: Session, recent: int = 20) -> PaperView:
    from maq_api.context import file_json

    state = file_json(ctx.paper_state_path)
    orders = list(
        session.scalars(select(PaperOrder).order_by(PaperOrder.opened_at.desc()).limit(500))
    )
    points = list(
        session.scalars(select(PaperEquityPoint).order_by(PaperEquityPoint.ts).limit(5000))
    )
    if state is None and not orders and not points:
        return PaperView(
            available=False, source=None, initial_balance=None, balance=None, equity=None,
            realized_pnl=None, closed_trades=0, open_orders=[], recent_closed=[],
            equity_curve=[], updated_at=None,
            note="No paper-trading results recorded yet (run scripts/run_paper_cycle.py).",
        )  # fmt: skip
    closed = [o for o in orders if o.status == "closed"]
    open_orders = [o for o in orders if o.status == "open"]
    profits = [o.profit for o in closed if o.profit is not None]

    def num(key: str) -> float | None:
        value = (state or {}).get(key)
        return float(value) if isinstance(value, int | float) else None

    from maq_api.services.ingest import parse_time

    return PaperView(
        available=True,
        source=ctx.paper_state_path.name,
        initial_balance=num("initial_balance"),
        balance=num("balance"),
        equity=num("equity"),
        realized_pnl=sum(profits) if profits else (0.0 if closed else None),
        closed_trades=len(closed),
        open_orders=[PaperOrderView.model_validate(o) for o in open_orders],
        recent_closed=[PaperOrderView.model_validate(o) for o in closed[:recent]],
        equity_curve=[EquityPoint.model_validate(p) for p in points],
        updated_at=parse_time((state or {}).get("timestamp")),
    )


# --------------------------------------------------------------------------- health
def components(ctx: AppContext) -> list[ComponentHealth]:
    now = datetime.now(UTC)
    out = [ComponentHealth(name="backend", state=ServiceState.OK.value, checked_at=now,
                           detail=f"maq-api, uptime {int((now - ctx.started_at).total_seconds())}s")]  # fmt: skip
    try:
        latency = ctx.database.ping()
        out.append(ComponentHealth(name="database", state=ServiceState.OK.value,
                                   detail=ctx.database.backend, latency_ms=latency, checked_at=now))  # fmt: skip
    except Exception as error:
        out.append(ComponentHealth(name="database", state=ServiceState.DOWN.value,
                                   detail=type(error).__name__, checked_at=now))  # fmt: skip
    snap = ctx.monitor.snapshot
    out.append(
        ComponentHealth(
            name="mt5_gateway",
            state=snap.state.value,
            detail=snap.detail,
            latency_ms=snap.latency_ms,
            checked_at=snap.checked_at,
        )
    )
    config_error = ctx.config_error
    out.append(
        ComponentHealth(
            name="configuration",
            state=ServiceState.DEGRADED.value if config_error else ServiceState.OK.value,
            detail=config_error or f"{ctx.settings.config_dir.name}/ is valid",
            checked_at=now,
        )
    )
    out.append(
        ComponentHealth(
            name="execution",
            state=ServiceState.OK.value,
            detail="DISABLED: broker writes are locked in code (Phase 1)",
            checked_at=now,
        )
    )
    return out


def system_status(parts: list[ComponentHealth]) -> str:
    states = {p.name: p.state for p in parts}
    if states.get("database") == ServiceState.DOWN.value:
        return ServiceState.DOWN.value
    if any(
        s in (ServiceState.DEGRADED.value, ConnectionState.ERROR.value) for s in states.values()
    ):
        return ServiceState.DEGRADED.value
    return ServiceState.OK.value


def count_today(session: Session, column: Any, *conditions: Any) -> int:
    query = select(func.count()).select_from(column.class_).where(*conditions)
    return int(session.scalar(query) or 0)
