"""Build response models from the database, the monitor and the config."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api import messages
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
from maq_api.market_source import PRIMARY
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
    MessageRefView,
    PaperExecution,
    PaperOrderView,
    PaperView,
    QuoteView,
    ReadinessDimension,
    RiskEvaluationView,
    RunSummary,
    SignalView,
)
from maq_api.services import ai_accounts, ai_costs, market_status
from maq_api.services.agents import agent_stats
from maq_api.services.ai_diagnostics import hold_reason_of
from maq_api.services.endpoint import endpoint_security
from maq_api.status import (
    AgentState,
    ConnectionState,
    DataOrigin,
    ReadinessState,
    ServiceState,
)
from maq_core import safety

log = logging.getLogger(__name__)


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
    missed: Mapping[str, int] | None = None,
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
    paused = ai_accounts.paused(session, agent.id)
    return AgentView(
        readiness=readiness_view(agent, activity),
        readiness_checked_at=_checked_at(agent.readiness),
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
        paused_until=paused.until if paused is not None else None,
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
        stats=AgentStats.model_validate(agent_stats(session, agent.id, missed)),
    )


_PROBED = ("installed", "authenticated", "reachable", "model_accessible")


def _checked_at(readiness: dict[str, Any] | None) -> datetime | None:
    raw = (readiness or {}).get("checked_at")
    try:
        return datetime.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def readiness_view(agent: Agent, activity: str) -> dict[str, ReadinessDimension]:
    """Every readiness dimension, separately. Unchecked is ``not_checked``, never ``yes``."""
    stored = agent.readiness or {}
    out: dict[str, ReadinessDimension] = {}
    for name in _PROBED:
        entry = stored.get(name) if isinstance(stored.get(name), dict) else None
        out[name] = ReadinessDimension(
            state=str(entry.get("state")) if entry else ReadinessState.NOT_CHECKED.value,
            detail=entry.get("detail") if entry else "run a connectivity check (free)",
        )
    out["enabled"] = ReadinessDimension(
        state=ReadinessState.YES.value if agent.enabled else ReadinessState.NO.value,
        detail="config/model_config.yaml"
        if agent.transport == "cli"
        else "config/deepseek_config.yaml",
    )
    out["running"] = ReadinessDimension(
        state=ReadinessState.YES.value if activity == "running" else ReadinessState.NO.value,
        detail="an analysis is calling this agent now" if activity == "running" else "idle",
    )
    out["last_real_success"] = ReadinessDimension(
        state=ReadinessState.YES.value if agent.last_success_at else ReadinessState.NO.value,
        detail=(
            agent.last_success_at.isoformat()
            if agent.last_success_at
            else "no successful real (non-simulated) analysis recorded"
        ),
    )
    return out


def output_view(output: AgentOutput, instrument: str | None = None) -> AgentOutputView:
    view = AgentOutputView.model_validate(output)
    view.instrument = instrument
    simulated = bool(output.run.simulated) if output.run is not None else False
    view.simulated = simulated
    if output.status == "ok" and output.action == "HOLD":
        view.hold_reason = hold_reason_of(
            output.payload.get("hold_reason") if output.payload else None
        )
    view.confidence_basis = "simulated_heuristic" if simulated else "model_self_reported"
    return view


def fusion_view(fusion: FusionDecision | None) -> FusionView | None:
    if fusion is None:
        return None
    view = FusionView.model_validate(fusion)
    view.simulated = bool(fusion.run.simulated) if fusion.run is not None else False
    view.consensus_basis = (
        "simulated_agents_not_independent" if view.simulated else "independent_providers"
    )
    return view


def signal_view(signal: Signal, *, with_agents: bool = True, paper: dict[str, Any] | None = None) -> SignalView:
    """``paper``: the signal's ``paper_outcome.outcome`` (absent: not shown, never guessed)."""
    view = SignalView.model_validate(signal, from_attributes=True)
    view.paper_execution = PaperExecution.model_validate(paper) if paper is not None else None
    view.simulated = bool(signal.run.simulated) if signal.run is not None else False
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
    summary.cost_usd, summary.tokens_in, summary.tokens_out = ai_costs.run_cost(run)
    return summary


def risk_view(risk: RiskEvaluation) -> RiskEvaluationView:
    return RiskEvaluationView.model_validate(risk)


# --------------------------------------------------------------------------- broker / market
def broker_view(ctx: AppContext, db: Session | None = None) -> BrokerView:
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
        terminal_build=terminal.get("build") if isinstance(terminal.get("build"), int) else None,
        terminal_company=str(terminal["company"])[:80] if terminal.get("company") else None,
        endpoint_transport=endpoint.transport if endpoint else None,
        endpoint_warning=endpoint.warning if endpoint else None,
        endpoint_security=endpoint_security(
            endpoint, ca_bundle=ctx.settings.gateway_ca_bundle, reachable=snap.gateway_reachable
        ),
        available_symbols=len(snap.available_symbols)
        if snap.available_symbols is not None
        else None,
        server_time=snap.server_time,
        gateway_platform=snap.gateway_platform,
        gateway_uptime_seconds=snap.gateway_uptime_seconds,
        state=snap.state.value,
        configured=ctx.monitor.configured,
        detail=snap.detail,
        checked_at=snap.checked_at,
        last_ok_at=snap.last_ok_at,
        latency_ms=snap.latency_ms,
        gateway_version=snap.gateway_version,
        gateway_execution=snap.gateway_execution,
        account=AccountView.model_validate(account) if account else None,
        managed_account=_managed(ctx, account, db),
        account_transition=ctx.mt5_transitions.view(),
    )


def _managed(ctx: AppContext, account: dict[str, Any] | None,
             session: Session | None = None) -> dict[str, Any] | None:  # fmt: skip
    from maq_api.services.mt5_accounts import management

    login, server = (account or {}).get("login_masked"), (account or {}).get("server")
    try:
        if session is not None:  # AQ #16: the request's own session, never a second connection
            return management(session, login, server)
        with ctx.database.session() as db:
            return management(db, login, server)
    except Exception:  # the view must never fail on this hint
        log.exception("could not read the MT5 account management state")
        return None


def quote_views(ctx: AppContext) -> list[QuoteView]:
    """One view per monitored instrument, classified by ``services.freshness``."""
    snap = ctx.monitor.snapshot
    connected = snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
    views = []
    for instrument in ctx.monitor.instruments:
        quote = snap.quotes.get(instrument)
        verdict = ctx.monitor.verdict(instrument)
        common = {
            "freshness": verdict.state.value,
            "freshness_reason": verdict.reason,
            "freshness_detail": verdict.detail,
            "threshold_seconds": verdict.threshold_seconds,
            "session": verdict.session.state,
            "next_open_at": verdict.session.opens_at,
            # OD-66: gold only, for display. Intraday's own rule stays the verdict above
            "market_status": market_status.of_monitor(ctx.monitor, PRIMARY, instrument, datetime.now(UTC)).view() if instrument == "XAUUSD" else None,
        }
        if quote is None or quote.bid is None or quote.ask is None:
            views.append(
                QuoteView(
                    broker_symbol=quote.broker_symbol if quote else None,
                    instrument=instrument, bid=None, ask=None, spread=None, quote_time=None,
                    observed_at=None, age_seconds=None, origin=DataOrigin.UNAVAILABLE.value,
                    error=(quote.error if quote else None) or (None if connected else snap.state.value),
                    **common,
                )
            )  # fmt: skip
            continue
        views.append(
            QuoteView(
                instrument=instrument,
                broker_symbol=quote.broker_symbol,
                # A future-dated quote is not a price: its numbers are withheld.
                bid=quote.bid if verdict.reason != "future_timestamp" else None,
                ask=quote.ask if verdict.reason != "future_timestamp" else None,
                spread=round(quote.ask - quote.bid, 10),
                quote_time=quote.quote_time,
                observed_at=quote.observed_at,
                age_seconds=verdict.age_seconds,
                origin=snap.origin.value,  # labelled STALE when kept from before a drop
                error=quote.error,
                **common,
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
def components(ctx: AppContext, db: Session | None = None) -> list[ComponentHealth]:
    now = datetime.now(UTC)
    uptime, uptime_msg = messages.coded(
        "health.backend_uptime", seconds=int((now - ctx.started_at).total_seconds())
    )
    out = [ComponentHealth(name="backend", state=ServiceState.OK.value, checked_at=now,
                           detail=uptime, detail_msg=MessageRefView.model_validate(uptime_msg))]  # fmt: skip
    try:
        latency = ctx.database.ping(db)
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
    valid, valid_msg = messages.coded("health.config_valid", directory=ctx.settings.config_dir.name)
    out.append(
        ComponentHealth(
            name="configuration",
            state=ServiceState.DEGRADED.value if config_error else ServiceState.OK.value,
            detail=config_error or valid,
            detail_msg=None
            if config_error
            else MessageRefView.model_validate(valid_msg),  # a validation error stays as written
            checked_at=now,
        )
    )
    disabled, disabled_msg = messages.coded("health.execution_disabled")
    out.append(
        ComponentHealth(
            name="execution",
            state=ServiceState.OK.value,
            detail=disabled,
            detail_msg=MessageRefView.model_validate(disabled_msg),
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
