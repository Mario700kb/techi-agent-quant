"""The AI Fusion read model for the dashboard. Every number names its population; nothing is estimated."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    PLAN_ACTIVE,
    AgentOutput,
    AiMarketContext,
    AiTradePlan,
    AnalysisRun,
    Fusion2Event,
    FusionDecision,
    ShadowPosition,
    Signal,
    SignalPaperTrade,
)
from maq_api.fusion2 import activation, costs, flags, position_advice, profiles, shadow
from maq_api.fusion2 import position_manager as pm
from maq_api.fusion2.contracts import INSTRUMENT, finite
from maq_api.fusion2.position_context import build
from maq_api.services import paper_outcome
from maq_api.services.signal_paper import EXCLUDED_REASONS, INITIAL_BALANCE, MT5

SCHEMA: Final = "techi-fusion-overview/1"


def quote_of(monitor: Any, now: datetime) -> pm.Quote | None:
    state = monitor.snapshot.quotes.get(INSTRUMENT)
    if state is None or not state.bid or not state.ask or state.ask < state.bid:
        return None
    if not monitor.verdict(INSTRUMENT, now=now).current:
        return None
    return pm.Quote(float(state.bid), float(state.ask), now, state.quote_time)


#: the recorded PAPER result -> the headline of the latest decision
_RESULT = {"EXECUTED": "opened", "REJECTED": "entry_refused", "NOT_EXECUTED": "not_executed", "PENDING": "entry_pending",
           "UNKNOWN": "entry_not_recorded"}  # fmt: skip


def no_trade_reason(
    run: AnalysisRun, fusion: FusionDecision | None, signal: Signal | None, paper: dict[str, Any] | None
) -> dict[str, Any]:
    """Why the latest analysis did or did not open a PAPER position: the first gate that stopped it. ``paper``: its
    ``paper_outcome``."""
    from maq_api.services.ai_diagnostics import fused_hold_reason

    if fusion is None:
        return {"stage": "providers", "code": "no_fusion_decision", "detail": run.error}
    if fusion.action not in ("BUY", "SELL"):
        return {"stage": "fusion", "code": fused_hold_reason(fusion), "detail": None}
    if signal is not None and signal.risk_outcome != "approved":
        items = (signal.warnings or {}).get("items") or []
        return {
            "stage": "risk",
            "code": "risk_rejected",
            "detail": ", ".join(str(i) for i in items)[:300] or None,
        }
    status = paper["status"] if paper is not None else "UNKNOWN"
    return {"stage": "execution", "code": _RESULT[status], "detail": paper["reason"] if paper is not None else None}


def latest_analysis(db: Session, now: datetime) -> dict[str, Any] | None:
    run = db.scalars(select(AnalysisRun).where(AnalysisRun.instrument == INSTRUMENT, AnalysisRun.simulated.is_(False))
                     .order_by(AnalysisRun.started_at.desc()).limit(1)).first()  # fmt: skip
    if run is None:
        return None
    fusion = db.scalars(select(FusionDecision).where(FusionDecision.run_id == run.id)).first()
    signal = db.scalars(select(Signal).where(Signal.run_id == run.id)).first()
    context = db.scalars(
        select(AiMarketContext).where(AiMarketContext.run_id == run.id).limit(1)
    ).first()
    facts = run.provenance or {}
    paper = paper_outcome.outcomes(db, [signal])[signal.id] if signal else None
    published = None
    if context is not None and run.completed_at is not None:
        published = round((context.created_at - run.completed_at).total_seconds() * 1000)
    details = (fusion.details or {}) if fusion else {}
    return {
        "run_id": run.id, "status": run.status, "timeframe": run.timeframe,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None, "duration_ms": run.duration_ms,
        "providers": [{"agent": o.agent_id, "model": o.model, "status": o.status, "action": o.action,
                       "score": o.confidence, "latency_ms": o.latency_ms, "cost_usd": o.cost_usd}
                      for o in run.outputs],
        "fusion": {"action": fusion.action, "score": fusion.directional_score, "regime": fusion.regime,
                   "regime_ok": fusion.regime_ok, "counts": details.get("counts"),
                   "thresholds": details.get("thresholds"),
                   "agreement": fusion.agreement_ratio} if fusion else None,
        "cost_usd": round(sum(o.cost_usd or 0.0 for o in run.outputs), 5) if run.outputs else None,
        "management": facts.get(position_advice.KEY),
        "paper_execution": paper,
        "risk_outcome": signal.risk_outcome if signal else None, "outcome": no_trade_reason(run, fusion, signal, paper),
        "plan_source": facts.get("plan_source"),
        "timing": {**(facts.get("timing") or {}), "context_publication_ms": published,
                   "recorded": "timing" in facts},
        "context": {"state": context.state, "expires_at": context.expires_at.isoformat(),
                    "expired": context.expires_at <= now} if context else None,
    }  # fmt: skip


def budget(db: Session, now: datetime) -> dict[str, Any]:
    from maq_api.scheduling import settings as modes
    from maq_api.services import ai_accounts, analysis_schedule
    from maq_api.services.analysis import AnalysisService

    schedule, cfg, state = analysis_schedule.load(db), modes.load(db), modes.state(db)
    starts = [datetime.fromisoformat(s) for s in state.get("starts") or []]
    hour = [s for s in starts if now - s < timedelta(hours=1)]
    used = analysis_schedule.runs_today(db, now)
    adaptive = cfg["mode"] != modes.Mode.FIXED_INTERVAL.value
    cooldown = (
        max(starts) + timedelta(minutes=int(cfg["cooldown_minutes"]))
        if starts and adaptive
        else None
    )
    periodic = state.get("last_periodic_at")
    return {
        "schedule_enabled": bool(schedule["enabled"]), "mode": cfg["mode"], "dry_run": bool(cfg["dry_run"]),
        "used_today": used, "max_per_day": int(schedule["max_runs_per_day"]),
        "left_today": max(int(schedule["max_runs_per_day"]) - used, 0),
        "started_last_hour": len(hour) if adaptive else None,
        "max_per_hour": int(cfg["max_cycles_per_hour"]) if adaptive else None,
        "cooldown_until": cooldown.isoformat() if cooldown and cooldown > now else None,
        "next_periodic_due": (datetime.fromisoformat(periodic) + timedelta(
            minutes=int(cfg["periodic_context_minutes"]))).isoformat() if adaptive and periodic else None,
        "analysis_timeframe": schedule["timeframe"], "context_timeframes": cfg["context_timeframes"],
        "last_decision": state.get("last_decision"), "resets": "00:00 UTC",
        # AF21-09: the schedule's limit and the hard limit of each AI account are two different limits
        "provider_calls": [{"agent": name, "used_today": ai_accounts.calls_today(db, account.id, now),
                            "limit": account.daily_call_limit}
                           for name, account in sorted(AnalysisService.enabled_accounts(db).items())],
    }  # fmt: skip


def funnel(db: Session, since: datetime | None) -> dict[str, Any]:
    """The decision funnel over real XAUUSD analyses, one population, with the current configuration apart."""
    base = [AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT]
    if since is not None:
        base.append(AnalysisRun.started_at >= since)
    sha = AnalysisRun.provenance["config"]["fusion_config_sha256"].as_string()
    current = db.execute(
        select(sha).where(*base).order_by(AnalysisRun.started_at.desc()).limit(1)
    ).scalar()

    def cohort(*extra: Any) -> dict[str, Any]:
        where = [*base, *extra]
        runs = int(db.scalar(select(func.count(AnalysisRun.id)).where(*where)) or 0)
        answers = db.execute(select(func.count(), func.count().filter(AgentOutput.status == "ok"))
                             .select_from(AgentOutput).join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
                             .where(*where)).one()  # fmt: skip
        score = FusionDecision.directional_score
        fused = select(FusionDecision.action, FusionDecision.regime_ok, score, FusionDecision.details, Signal.risk_outcome,
                       AnalysisRun.id).join(AnalysisRun, AnalysisRun.id == FusionDecision.run_id).outerjoin(
            Signal, Signal.run_id == AnalysisRun.id).where(*where)  # fmt: skip
        decisions = directional = regime = approved = 0
        for action, _ok, value, details, risk, _run in db.execute(fused):
            decisions += 1
            limits = (details or {}).get("thresholds") or {}
            passed = value is not None and (value >= float(limits.get("buy", 0.35))
                                            or value <= float(limits.get("sell", -0.35)))  # fmt: skip
            directional += passed
            final = action in ("BUY", "SELL")
            regime += final
            approved += final and risk == "approved"
        counted = SignalPaperTrade.close_reason.is_(None) | SignalPaperTrade.close_reason.not_in(
            EXCLUDED_REASONS
        )
        opened = int(db.scalar(select(func.count(SignalPaperTrade.id)).join(
            AnalysisRun, AnalysisRun.id == SignalPaperTrade.run_id).where(*where, counted)) or 0)  # fmt: skip
        return {"analysis_cycles": runs, "provider_answers": int(answers[0]), "valid_provider_answers": int(answers[1]),
                "fusion_decisions": decisions, "directional_candidates": directional,
                "regime_and_quorum_approved": regime, "risk_approved": approved, "paper_entries": opened}  # fmt: skip

    return {
        "population": "real XAUUSD analysis runs (simulated runs excluded)",
        "since": since.isoformat() if since else None, "all": cohort(),
        "current_configuration": {"fusion_config_sha256": current, **cohort(sha == current)} if current else None,
        "note": "AI market contexts are a different population and are not part of this funnel.",
    }  # fmt: skip


def performance(db: Session) -> dict[str, Any]:
    """Closed baseline PAPER trades: results in money and R, exits, holding time, drawdown and cost evidence."""
    trades = [t for t in db.scalars(select(SignalPaperTrade).where(
        SignalPaperTrade.engine == MT5, SignalPaperTrade.instrument == INSTRUMENT, SignalPaperTrade.status == "closed")
        .order_by(SignalPaperTrade.closed_at)) if t.close_reason not in EXCLUDED_REASONS]  # fmt: skip
    rows = [costs.breakdown(side=t.side, volume=t.volume, profit=t.profit, risk_money=t.risk_money,
                            close_reason=t.close_reason, details=t.details, opened_at=t.opened_at,
                            closed_at=t.closed_at, entry_price=t.entry_price) for t in trades]  # fmt: skip
    net = [r["net_recorded"] for r in rows if r["net_recorded"] is not None]
    gross = [r["gross"] for r in rows if r["gross"] is not None]
    multiples = [r["realized_r"] for r in rows if r["realized_r"] is not None]
    balance = peak = INITIAL_BALANCE
    drawdown = 0.0
    for value in net:
        balance += value
        peak = max(peak, balance)
        drawdown = max(drawdown, (peak - balance) / peak)
    held = [(t.closed_at - t.opened_at).total_seconds() / 60 for t in trades if t.closed_at]
    exits: dict[str, int] = {}
    for trade in trades:
        exits[trade.close_reason or "unknown"] = exits.get(trade.close_reason or "unknown", 0) + 1

    def factor(values: list[float]) -> float | None:
        losses = -sum(v for v in values if v < 0)
        return round(sum(v for v in values if v > 0) / losses, 4) if losses > 0 else None

    from maq_api.services.ai_diagnostics import MIN_SAMPLE, cost_diagnostics

    ai = cost_diagnostics(db)
    return {
        "trades": len(trades), "net": round(sum(net), 2), "gross": round(sum(gross), 2),
        "profit_factor_money": factor(net), "profit_factor_r": factor(multiples),
        "expectancy_r": round(sum(multiples) / len(multiples), 4) if multiples else None,
        "max_realized_drawdown": round(drawdown, 4) if net else None, "exits": exits,
        "holding_minutes_median": round(sorted(held)[len(held) // 2], 1) if held else None,
        "costs": costs.coverage(rows), "sample_ok": len(trades) >= MIN_SAMPLE,
        "conclusion": "No profitability conclusion: the sample is small and the trades overlap in time.",
        "ai_cost": {"per_analysis_usd": ai["cost_per_analysis"], "per_paper_trade_usd": ai["cost_per_paper_trade"],
                    "total_usd": ai["total_cost_usd"], "basis": "estimate from tokens and list prices"},
    }  # fmt: skip


def management_view(db: Session, trade: SignalPaperTrade, active: bool) -> dict[str, Any]:
    """Recorded advice about the open position and the state of its virtual copies. No result in R (blinded)."""
    copies = db.scalars(select(ShadowPosition).where(
        ShadowPosition.pair_id == trade.id, ShadowPosition.arm != "A0").order_by(ShadowPosition.arm))  # fmt: skip
    return {
        "active": active, "rounds": position_advice.history(db, trade.id, 10),
        "copies": [{"arm": c.arm, "experiment": c.experiment_key, "status": c.status, "close_reason": c.close_reason,
                    "stop": c.stop, "stop_moved": c.stop_moved_at is not None, "state_version": c.state_version}
                   for c in copies],
    }  # fmt: skip


def plan_view(
    db: Session, row: AiTradePlan, quote: pm.Quote | None, now: datetime
) -> dict[str, Any]:
    body = row.body
    limit = finite(body.get("entry_price"))
    market = (quote.ask if row.side == "BUY" else quote.bid) if quote else None
    events = db.scalars(select(Fusion2Event).where(Fusion2Event.entity_kind == "plan", Fusion2Event.entity_id == row.id)
                        .order_by(Fusion2Event.seq))  # fmt: skip
    active = row.state in PLAN_ACTIVE
    return {
        "id": row.id, "ledger": "shadow", "experiment": row.experiment_key, "run_id": row.run_id, "side": row.side,
        "profile": row.profile, "entry_type": row.entry_type, "entry_price": limit, "state": row.state,
        "state_version": row.state_version, "reason": row.reason, "stop_loss_pips": body.get("stop_loss_pips"),
        "take_profit_pips": body.get("take_profit_pips"), "max_risk_fraction": body.get("max_risk_fraction"),
        "valid_until": row.valid_until.isoformat(),
        "remaining_seconds": max(round((row.valid_until - now).total_seconds()), 0) if active else None,
        "distance_to_entry": round(abs(market - limit), 5) if active and market is not None and limit else None,
        "activation": "price reaches the limit" if row.entry_type == "LIMIT" else "first fresh quote after arming",
        "invalidation_price": body.get("invalidation_price"), "invalidation_notes": body.get("invalidation_notes"),
        "max_gap_seconds": row.max_gap_seconds,
        "events": [{"event": e.event, "at": e.at.isoformat(), "reason": (e.details or {}).get("reason")} for e in events],
    }  # fmt: skip


def plan_list(
    db: Session, quote: pm.Quote | None, now: datetime, limit: int = 20
) -> list[dict[str, Any]]:
    rows = db.scalars(select(AiTradePlan).order_by(AiTradePlan.created_at.desc()).limit(limit))
    return [plan_view(db, r, quote, now) for r in rows]


def view(
    ctx: Any, db: Session, since: datetime | None = None, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    ceiling = ctx.settings.fusion2_capabilities
    quote = quote_of(ctx.monitor, now)
    verdict = ctx.monitor.verdict(INSTRUMENT, now=now)
    trade = db.scalars(select(SignalPaperTrade).where(
        SignalPaperTrade.engine == MT5, SignalPaperTrade.instrument == INSTRUMENT, SignalPaperTrade.status == "open")
        .order_by(SignalPaperTrade.opened_at.desc()).limit(1)).first()  # fmt: skip
    from maq_api.services.engine_guard import halted

    halt = halted(MT5)
    active = flags.active(ceiling, db)
    position = build(db, trade, quote, now) if trade else None
    if position is not None and trade is not None:
        position["management"] = management_view(db, trade, flags.POSITION_INTELLIGENCE in active)
    return {
        "schema": SCHEMA, "now": now.isoformat(), "instrument": INSTRUMENT,
        "market": {"session": verdict.session.state, "freshness": verdict.state.value, "detail": verdict.detail,
                   "quote_age_seconds": verdict.age_seconds},
        "kill_switch": halt.reason() if halt else None, "operating": profiles.view(flags.SCALPING_S0 in active),
        "activation": {"status": activation.load(db).get("status") or "not_approved",
                       "server_ready": flags.BY_NAME.keys() <= ceiling},
        "running_agents": dict(ctx.analysis.running),
        "latest": latest_analysis(db, now), "budget": budget(db, now), "funnel": funnel(db, since),
        "position": position,
        "plans": {"capability_active": flags.LOCAL_PLANS in active,
                  "items": plan_list(db, quote, now)},
        "performance": performance(db), "capabilities": flags.view(ceiling, db),
        "shadow": shadow.report(db, active),
        "measurement": {"s0_active": flags.SCALPING_S0 in active,
                        "s0_hours": int(db.scalar(select(func.count()).select_from(Fusion2Event).where(
                            Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "s0_hour")) or 0)},
    }  # fmt: skip
