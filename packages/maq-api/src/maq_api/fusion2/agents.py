"""Operational diagnostics of the AI agents: reliability, latency, cost, agreement, contribution. Read only.

Four questions are kept apart and never mixed into one score:

* operational  how often an agent answers validly, how fast and at what estimated cost;
* agreement    how often it sides with the fused decision (it is part of that decision: NOT accuracy);
* predictive   not available: no approved outcome data exist for all decisions, HOLD included;
* financial    not attributed to an agent: the executed trades were selected by the fusion itself.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    Fusion2Event,
    FusionDecision,
    Signal,
    SignalPaperTrade,
)
from maq_api.fusion2.contracts import INSTRUMENT

SCHEMA: Final = "techi-agent-operations/1"
MAX_RUNS: Final = 2000


def error_category(status: str, error: str | None) -> str:
    """A coarse, stable category of an unusable answer. The stored text is not returned."""
    text = (error or "").lower()
    if status == "timeout" or "timed out" in text:
        return "timeout"
    if "length" in text or "cut off" in text or "truncat" in text or "max_tokens" in text:
        return "cut_off"
    if "schema" in text or "validation" in text or "is a required property" in text:
        return "schema"
    if (
        "json" in text
        or "malformed" in text
        or "no content" in text
        or "invalid output" in text
        or "empty" in text
    ):
        return "content"
    if any(k in text for k in ("429", "rate limit", "quota")):
        return "rate_limit"
    if any(
        k in text for k in ("connection", "http", "api", "503", "500", "network", "unavailable")
    ):
        return "transport"
    return "other"


def percentile(values: list[float], share: float) -> float | None:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))], 1) if ordered else None


def operations(db: Session, *, since: datetime | None = None) -> dict[str, Any]:
    query = (select(AnalysisRun.id, AnalysisRun.provenance["plan_source"], AnalysisRun.provenance["ai_profile"])
             .where(AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT))  # fmt: skip
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    runs = db.execute(query.order_by(AnalysisRun.started_at.desc()).limit(MAX_RUNS)).all()
    ids = [r[0] for r in runs]
    if not ids:
        return {"schema": SCHEMA, "runs": 0, "agents": [], "management": _management([])}
    in_window = AnalysisRun.id.in_(ids)
    advice = [e.details or {} for e in db.scalars(select(Fusion2Event).where(
        Fusion2Event.event == "management_advice").order_by(Fusion2Event.id.desc()).limit(MAX_RUNS))
        if (e.details or {}).get("run_id") in set(ids)]  # fmt: skip
    fused = dict(db.execute(select(FusionDecision.run_id, FusionDecision.action)
                            .join(AnalysisRun, AnalysisRun.id == FusionDecision.run_id).where(in_window)).all())  # fmt: skip
    approved = set(db.scalars(select(Signal.run_id).join(AnalysisRun, AnalysisRun.id == Signal.run_id)
                              .where(in_window, Signal.risk_outcome == "approved")))  # fmt: skip
    opened = set(
        db.scalars(select(SignalPaperTrade.run_id).where(SignalPaperTrade.run_id.in_(ids)))
    )
    recorded = {
        run_id: source.get("agent") for run_id, source, _ in runs if isinstance(source, dict)
    }
    rows = db.execute(
        select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.model, AgentOutput.status, AgentOutput.action,
               AgentOutput.error, AgentOutput.latency_ms, AgentOutput.tokens_in, AgentOutput.tokens_out,
               AgentOutput.cost_usd, AgentOutput.confidence)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id).where(in_window)
    ).all()  # fmt: skip
    by_agent: dict[str, list[Any]] = defaultdict(list)
    votes: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_agent[row.agent_id].append(row)
        if row.status == "ok":
            votes[row.run_id].append(row)
    agents = []
    for agent, items in sorted(by_agent.items()):
        valid = [r for r in items if r.status == "ok"]
        with_fusion = [r for r in valid if r.run_id in fused]
        alone = sum(r.action in ("BUY", "SELL") and sum(v.action == r.action for v in votes[r.run_id]) == 1
                    for r in valid)  # fmt: skip
        latency = [r.latency_ms for r in items if r.latency_ms is not None]
        cost = [r.cost_usd for r in items if r.cost_usd is not None]
        backed = [
            r for r in valid if r.action in ("BUY", "SELL") and fused.get(r.run_id) == r.action
        ]
        agents.append({
            "agent": agent, "models": dict(Counter(r.model or "unknown" for r in items).most_common()),
            "operational": {
                "answers": len(items), "valid": len(valid),
                "valid_rate": round(len(valid) / len(items), 4),
                "invalid": dict(Counter(error_category(r.status, r.error) for r in items if r.status != "ok")),
                "latency_ms_p50": round(statistics.median(latency), 1) if latency else None,
                "latency_ms_p95": percentile(latency, 0.95),
                "tokens_in": sum(r.tokens_in or 0 for r in items), "tokens_out": sum(r.tokens_out or 0 for r in items),
                "cost_usd_estimate": round(sum(cost), 4), "cost_known": len(cost),
                "cost_coverage": round(len(cost) / len(items), 4),
            },
            "stance": {a.lower(): sum(r.action == a for r in valid) for a in ("BUY", "SELL", "HOLD")},
            "agreement": {
                "with_fusion": sum(fused[r.run_id] == r.action for r in with_fusion), "compared": len(with_fusion),
                "only_directional_voice": alone,
            },
            "contribution": {
                "supported_decisions": len(backed),
                "supported_and_risk_approved": sum(r.run_id in approved for r in backed),
                "supported_and_opened": sum(r.run_id in opened for r in backed),
                "plan_source": sum(recorded.get(i) == agent and fused.get(i) in ("BUY", "SELL") for i in ids),
                "plan_source_known_runs": len(recorded),
                "position_management": _by_agent(advice, agent),
            },
        })  # fmt: skip
    return {
        "schema": SCHEMA, "runs": len(ids), "limit": MAX_RUNS, "agents": agents, "management": _management(advice),
        "predictive": {"available": False, "reason": "No approved outcome data for all decisions (HOLD included)."},
        "financial": {"available": False, "reason": "Executed trades were selected by the fusion; no per-agent result."},
        "notes": ["Agreement with the fusion is not predictive accuracy.",
                  "Confidence is the model's own score, not a calibrated probability.",
                  "Costs are estimates from reported tokens and list prices, not an invoice."],
    }  # fmt: skip


def _by_agent(advice: list[dict[str, Any]], agent: str) -> dict[str, Any] | None:
    given = [a for a in ((r.get("answers") or {}).get(agent) for r in advice) if isinstance(a, dict)]
    if not given:
        return None
    return {"asked": len(given), "usable": sum(a.get("status") == "ok" for a in given),
            "actions": dict(Counter(a["action"] for a in given if a.get("status") == "ok" and a.get("action"))),
            "refused": dict(Counter(a["status"] for a in given if a.get("status") != "ok"))}  # fmt: skip


def _management(advice: list[dict[str, Any]]) -> dict[str, Any]:
    """Rounds of management advice. Advice is not accuracy: no outcome is attributed to an agent."""
    if not advice:
        return {"enabled": False, "rounds": 0, "distribution": None, "reason": "No AI request has asked for position management yet."}
    return {"enabled": True, "rounds": len(advice), "reason": None,
            "distribution": dict(Counter(str(r.get("action") or "no_consensus") for r in advice))}  # fmt: skip
