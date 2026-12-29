"""Why the ensemble says HOLD: read-only statistics over real (non-simulated) research runs.

The same classification as the production investigation (AQ_SCHEDULER.md, 2026-11-26):

* per agent: BUY/SELL/HOLD of the OK outputs, failures, mean confidence, latency;
* per Fusion decision: ``context.fusion_reason`` (unanimous HOLD, a single directional vote, the
  regime gate, conflicting votes, the quorum) or the direction;
* the risk status (``risk_not_evaluated`` / ``risk_passed`` / ``risk_rejected``) and the PAPER
  outcome of every directional decision (opened, or the refusal reason);
* data timing: how long after the last bar's close the snapshot was taken (candle completion);
* the agents' own HOLD reason codes grouped into themes (``context.reason_theme``).

Nothing is written; simulated and fixture runs are never counted.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRun, FusionDecision, Signal
from maq_api.scheduling.context import fusion_reason, reason_theme, risk_status
from maq_api.scheduling.scanner import TIMEFRAME_MINUTES
from maq_api.services.paper_outcome import why_not_opened

MAX_DAYS = 30
MAX_RUNS = 5000


def _q(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 3)
    return round(statistics.quantiles(values, n=100, method="inclusive")[int(q * 100) - 1], 3)


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def compute(db: Session, *, days: int = 7, now: datetime | None = None,
            instrument: str | None = None) -> dict[str, Any]:  # fmt: skip
    days = max(1, min(int(days), MAX_DAYS))
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    query = (select(AnalysisRun).where(AnalysisRun.simulated.is_(False),
                                       AnalysisRun.mode == "research",
                                       AnalysisRun.started_at >= since)
             .order_by(AnalysisRun.started_at.desc()).limit(MAX_RUNS))  # fmt: skip
    if instrument:
        query = query.where(AnalysisRun.instrument == instrument)
    runs = list(db.scalars(query))
    ids = [r.id for r in runs]
    outputs = (
        list(db.scalars(select(AgentOutput).where(AgentOutput.run_id.in_(ids)))) if ids else []
    )
    fusions = {f.run_id: f for f in db.scalars(select(FusionDecision).where(
        FusionDecision.run_id.in_(ids)))} if ids else {}  # fmt: skip
    signals = {s.run_id: s for s in db.scalars(select(Signal).where(
        Signal.run_id.in_(ids)))} if ids else {}  # fmt: skip

    agents: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "ok": 0, "failed": 0, "BUY": 0, "SELL": 0, "HOLD": 0, "conf_hold": [], "conf_dir": [],
        "latency": []})  # fmt: skip
    themes: Counter[str] = Counter()
    hold_outputs = 0
    for out in outputs:
        row = agents[out.agent_id]
        if out.status == "ok" and out.action in ("BUY", "SELL", "HOLD"):
            row["ok"] += 1
            row[out.action] += 1
            if out.confidence is not None:
                row["conf_hold" if out.action == "HOLD" else "conf_dir"].append(out.confidence)
            if out.latency_ms is not None:
                row["latency"].append(out.latency_ms / 1000)
            if out.action == "HOLD":
                hold_outputs += 1
                codes = (out.payload or {}).get("reason_codes") or []
                for theme in {reason_theme(c) for c in codes if isinstance(c, str)}:
                    themes[theme] += 1
        else:
            row["failed"] += 1

    decisions: Counter[str] = Counter()
    risk: Counter[str] = Counter()
    paper: Counter[str] = Counter()
    lags: list[float] = []
    for run in runs:
        fusion = fusions.get(run.id)
        if fusion is None:
            decisions["no_decision"] += 1
            risk["risk_not_evaluated"] += 1
        else:
            code, _ = fusion_reason({"action": fusion.action, "details": fusion.details or {},
                                     "directional_score": fusion.directional_score,
                                     "regime_ok": fusion.regime_ok})  # fmt: skip
            decisions[code or f"directional_{fusion.action.lower()}"] += 1
            sig = signals.get(run.id)
            status = risk_status(None if sig is None else {
                "research_action": sig.research_action, "final_action": sig.final_action,
                "risk_outcome": sig.risk_outcome})  # fmt: skip
            risk[status] += 1
            if fusion.action in ("BUY", "SELL"):
                trade = (run.provenance or {}).get("paper_trade") or {}
                paper["opened" if trade.get("opened") else why_not_opened(trade, sig.risk_outcome if sig is not None else None)] += 1
        market = (run.provenance or {}).get("market_data") or {}
        last, taken = _parse(market.get("last_bar_time")), _parse(market.get("snapshot_taken_at"))
        step = TIMEFRAME_MINUTES.get(run.timeframe or "", 0)
        if last and taken and step:
            lags.append((taken - (last + timedelta(minutes=step))).total_seconds())

    total = len(runs)
    decided = total - decisions["no_decision"]  # a run whose agents all failed decided nothing: it is no HOLD
    holds = sum(v for k, v in decisions.items() if k != "no_decision" and not k.startswith("directional_"))
    return {
        "window": {"days": days, "since": since.isoformat(), "until": now.isoformat(),
                   "instrument": instrument, "runs": total, "truncated": total >= MAX_RUNS},
        "fused": {"total": total, "decided": decided, "hold": holds,
                  "hold_pct": round(100 * holds / decided, 1) if decided else None,
                  "by_reason": {k: v for k, v in decisions.most_common() if v}},
        "agents": [{"agent": name, "ok": r["ok"], "failed": r["failed"], "buy": r["BUY"],
                    "sell": r["SELL"], "hold": r["HOLD"],
                    "hold_pct": round(100 * r["HOLD"] / r["ok"], 1) if r["ok"] else None,
                    "confidence_hold": round(statistics.fmean(r["conf_hold"]), 3) if r["conf_hold"] else None,
                    "confidence_directional": round(statistics.fmean(r["conf_dir"]), 3) if r["conf_dir"] else None,
                    "latency_p50_s": _q(r["latency"], 0.5), "latency_p90_s": _q(r["latency"], 0.9)}
                   for name, r in sorted(agents.items())],
        "risk": {k: risk.get(k, 0) for k in ("risk_not_evaluated", "risk_passed", "risk_rejected")},
        "paper": dict(paper.most_common()),
        "timing": {"samples": len(lags), "after_close_p50_s": _q(lags, 0.5),
                   "after_close_p90_s": _q(lags, 0.9),
                   "over_5_min": sum(1 for v in lags if v > 300)},
        "hold_themes": {"hold_outputs": hold_outputs, "themes": dict(themes.most_common())},
    }  # fmt: skip
