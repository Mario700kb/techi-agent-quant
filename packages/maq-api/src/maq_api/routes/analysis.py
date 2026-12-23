"""Agents, analysis runs, fusion decisions and signals (read-only)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from maq_api.db.models import Agent, AgentOutput, AnalysisRun, FusionDecision, Signal
from maq_api.explain import fusion_explanation, risk_explanations, votes
from maq_api.redaction import redact
from maq_api.routes.deps import Ctx, Db
from maq_api.schemas import (
    AgentDetail,
    AgentOutputView,
    AgentView,
    FusionView,
    Page,
    RiskReason,
    RunDetail,
    RunSummary,
    SignalView,
    Vote,
)
from maq_api.services import paper_outcome
from maq_api.services.agents import left_out, listed
from maq_api.views import (
    agent_view,
    fusion_view,
    output_view,
    risk_view,
    run_summary,
    signal_view,
)

router = APIRouter(tags=["analysis"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


def _day(value: str | None, *, end: bool = False) -> datetime | None:
    if not value:
        return None
    try:
        day = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, detail=f"not an ISO date: {value!r}") from None
    if day.tzinfo is None:
        if len(value) <= 10:  # a bare date: the whole UTC day
            day = datetime.combine(day.date(), time.max if end else time.min, tzinfo=UTC)
        else:
            day = day.replace(tzinfo=UTC)
    return day.astimezone(UTC)


# --------------------------------------------------------------------------- agents
@router.get("/agents", response_model=list[AgentView])
def list_agents(ctx: Ctx, db: Db) -> list[AgentView]:
    ctx.sync_agents(db)
    db.flush()
    agents = db.scalars(listed().order_by(Agent.id))
    running, selectable = ctx.analysis.running, ctx.analysis.selectable_agents(db)
    missed = left_out(db)
    return [
        agent_view(db, a, running=running, selectable=selectable, missed=missed) for a in agents
    ]


@router.get("/agents/{agent_id}", response_model=AgentDetail)
def get_agent(agent_id: str, ctx: Ctx, db: Db, limit: Limit = 50) -> AgentDetail:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(404, detail="unknown agent")
    outputs = db.execute(
        select(AgentOutput, AnalysisRun.instrument)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(AgentOutput.agent_id == agent_id)
        .order_by(AgentOutput.created_at.desc())
        .limit(limit)
    ).all()
    return AgentDetail(
        agent=agent_view(
            db,
            agent,
            running=ctx.analysis.running,
            selectable=ctx.analysis.selectable_agents(db),
            missed=left_out(db),
        ),
        recent_outputs=[output_view(output, instrument) for output, instrument in outputs],
    )


@router.get("/agent-outputs/{output_id}", response_model=AgentOutputView)
def get_agent_output(output_id: str, db: Db) -> AgentOutputView:
    output = db.get(AgentOutput, output_id)
    if output is None:
        raise HTTPException(404, detail="unknown agent output")
    return output_view(output, output.run.instrument)


# --------------------------------------------------------------------------- runs
@router.get("/analysis-runs", response_model=Page[RunSummary])
def list_runs(
    db: Db,
    instrument: str | None = None,
    status: str | None = None,
    timeframe: str | None = None,
    source: Literal["cycle_file", "operator", "fixture"] | None = None,
    kind: Literal["real", "simulated"] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[RunSummary]:
    """Analysis history. ``kind=real`` excludes every simulated or fixture run."""
    query = select(AnalysisRun)
    if instrument:
        query = query.where(AnalysisRun.instrument == instrument.upper())
    if status:
        query = query.where(AnalysisRun.status == status)
    if timeframe:
        query = query.where(AnalysisRun.timeframe == timeframe.upper())
    if source:
        query = query.where(AnalysisRun.source == source)
    if kind:
        query = query.where(AnalysisRun.simulated.is_(kind == "simulated"))
    start, end = _day(date_from), _day(date_to, end=True)
    if start:
        query = query.where(AnalysisRun.started_at >= start)
    if end:
        query = query.where(AnalysisRun.started_at <= end)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    runs = db.scalars(
        query.options(
            selectinload(AnalysisRun.fusion),
            selectinload(AnalysisRun.signal),
            selectinload(AnalysisRun.outputs),
        )
        .order_by(AnalysisRun.started_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page[RunSummary](
        items=[run_summary(run) for run in runs], total=total, limit=limit, offset=offset
    )


@router.get("/analysis-runs/{run_id}", response_model=RunDetail)
def get_run(run_id: str, db: Db) -> RunDetail:
    run = db.get(AnalysisRun, run_id)
    if run is None:
        raise HTTPException(404, detail="unknown analysis run")
    signal = run.signal
    notes = [
        str(n)
        for n in ((signal.risk.notes or {}).get("notes", []) if signal and signal.risk else [])
    ]
    weights = (run.fusion.details or {}).get("weights") if run.fusion else None
    return RunDetail(
        run=run_summary(run),
        outputs=[output_view(o, run.instrument) for o in run.outputs],
        fusion=fusion_view(run.fusion),
        signal=_with_paper(db, [signal], with_agents=False)[0] if signal else None,
        risk=risk_view(signal.risk) if signal and signal.risk else None,
        votes=[Vote.model_validate(v) for v in votes(list(run.outputs), weights)],
        fusion_explanation=fusion_explanation(
            run.fusion, list(run.outputs), simulated=run.simulated
        ),
        risk_reasons=[RiskReason.model_validate(r) for r in risk_explanations(notes)],
        provenance=redact(run.provenance) if run.provenance else None,
    )


@router.get("/fusion-decisions", response_model=list[FusionView])
def list_fusion(db: Db, instrument: str | None = None, limit: Limit = 50) -> list[FusionView]:
    query = select(FusionDecision).order_by(FusionDecision.created_at.desc()).limit(limit)
    if instrument:
        query = query.where(FusionDecision.instrument == instrument.upper())
    return [FusionView.model_validate(f) for f in db.scalars(query)]


# --------------------------------------------------------------------------- signals
def _with_paper(db: Session, signals: Iterable[Signal], *, with_agents: bool = True) -> list[SignalView]:
    rows = list(signals)  # a query result can be read only once
    found = paper_outcome.outcomes(db, rows)
    return [signal_view(s, with_agents=with_agents, paper=found[s.id]) for s in rows]


@router.get("/signals", response_model=Page[SignalView])
def list_signals(
    db: Db,
    instrument: str | None = None,
    timeframe: str | None = None,
    agent: str | None = None,
    outcome: Literal["BUY", "SELL", "HOLD"] | None = None,
    risk: Literal["approved", "rejected", "not_applicable"] | None = None,
    kind: Literal["real", "simulated"] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[SignalView]:
    query = select(Signal)
    if instrument:
        query = query.where(Signal.instrument == instrument.upper())
    if timeframe:
        query = query.where(
            Signal.run_id.in_(
                select(AnalysisRun.id).where(AnalysisRun.timeframe == timeframe.upper())
            )
        )
    if outcome:
        query = query.where(Signal.final_action == outcome)
    if risk:
        query = query.where(Signal.risk_outcome == risk)
    if kind:
        query = query.where(
            Signal.run_id.in_(
                select(AnalysisRun.id).where(AnalysisRun.simulated.is_(kind == "simulated"))
            )
        )
    start, end = _day(date_from), _day(date_to, end=True)
    if start:
        query = query.where(Signal.created_at >= start)
    if end:
        query = query.where(Signal.created_at <= end)
    if agent:
        query = query.where(
            Signal.run_id.in_(select(AgentOutput.run_id).where(AgentOutput.agent_id == agent))
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    signals = db.scalars(
        query.options(
            selectinload(Signal.run).selectinload(AnalysisRun.outputs),
            selectinload(Signal.run).selectinload(AnalysisRun.fusion),
        )
        .order_by(Signal.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page[SignalView](
        items=_with_paper(db, signals), total=total, limit=limit, offset=offset
    )


@router.get("/signals/{signal_id}", response_model=SignalView)
def get_signal(signal_id: str, db: Db) -> SignalView:
    signal = db.get(Signal, signal_id)
    if signal is None:
        raise HTTPException(404, detail="unknown signal")
    return _with_paper(db, [signal])[0]


@router.get("/timeframes/analysed", response_model=list[str])
def analysed_timeframes(db: Db) -> list[str]:
    rows = db.scalars(
        select(AnalysisRun.timeframe).where(AnalysisRun.timeframe.is_not(None)).distinct()
    )
    return sorted(t for t in rows if t)


@router.get("/instruments/analysed", response_model=list[str])
def analysed_instruments(db: Db) -> list[str]:
    """Instruments that have at least one analysis run (for filters)."""
    rows = db.scalars(select(AnalysisRun.instrument).distinct().order_by(AnalysisRun.instrument))
    return list(rows)
