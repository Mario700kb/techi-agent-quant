"""A7 AI diagnostics: how the AI agents, their consensus and the PAPER trade plans performed.

Read only. Everything is computed from what this system already recorded: the closed AI-signal PAPER
trades of one ledger (``signal_paper_trades``), the real analysis run that opened each of them
(``analysis_runs``, never ``simulated``), its agent outputs and its fusion decision. Nothing is
replayed, no quote or bar is read, no decision, parameter or lock is changed.

Outcomes are measured in R: the realized profit divided by the trade's own loss at the stop
(``risk_money``, costs included), so trades of different sizes and instruments are comparable.

Boundaries:
- Shadow and research ledgers stay apart: only the requested AI-signal PAPER ledger is read (default
  ``mt5``); the Strategy Router's ``paper_shadow``, EA portfolios and factory trials are other tables.
- Evaluation epochs (OD-23 A): every trade carries the epoch of the run that opened it (release,
  fusion configuration, AI profile version). Totals mix epochs; the per-epoch rows do not.
- Hold-out (OD-06 A, GOVERNANCE §3): trades opened on or after 2026-08-10T00:00Z lie in the protected
  window. They are shown to the operator as operational PAPER monitoring, but the evidence export
  marks them ``learning_eligible: false`` until the PAPER forward-data policy (OD-07) decides
  otherwise. The export carries no price level (distances, R and votes only).
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import combinations
from typing import Any

from sqlalchemy import func, not_, select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRun, FusionDecision, Signal, SignalPaperTrade
from maq_api.services import paper_outcome
from maq_api.services.signal_paper import EXCLUDED_REASONS, MT5

SCHEMA = "techi-ai-diagnostics/1"
EVIDENCE_SCHEMA = "techi-ai-evidence/1"
# OD-06 A (2026-11-30): the canonical hold-out boundary for every read.
PROTECTED_FROM = datetime(2026, 8, 10, tzinfo=UTC)
HOLDOUT_STATUS = (
    "HOLD-OUT: NOT EVALUATED AND NOT USED FOR SELECTION OR TUNING, BUT NOT UNTOUCHED (I-01, I-08)"
)
LEARNING_BLOCKED = (
    "Protected window (OD-06 A): learning use needs the PAPER forward-data policy (OD-07, open)."
)
MAX_TRADES = 2000  # the latest closes; bounded so the page stays cheap
MIN_SAMPLE = 30  # below this a rate is shown but flagged as not yet meaningful
DIRECTIONAL = frozenset({"BUY", "SELL"})
CONFIDENCE_BUCKETS = ((0.0, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.0001))
EARLY_STOP = 0.25  # a stop hit within the first quarter of the planned holding time


@dataclass(frozen=True)
class Vote:
    agent_id: str
    model: str | None
    status: str
    action: str | None
    confidence: float | None


@dataclass
class Case:
    """One closed AI-signal PAPER trade with the decision that opened it."""

    trade_id: str
    run_id: str
    instrument: str
    side: str
    opened_at: datetime
    closed_at: datetime
    expires_at: datetime
    close_reason: str
    profit: float
    risk_money: float | None
    confidence: float | None
    details: dict[str, Any]
    epoch: str
    agreement_ratio: float | None
    average_confidence: float | None
    directional_score: float | None
    votes: list[Vote] = field(default_factory=list)

    @property
    def r(self) -> float | None:
        if not self.risk_money or self.risk_money <= 0:
            return None
        return self.profit / self.risk_money

    @property
    def win(self) -> bool:
        return self.profit > 0

    @property
    def held_minutes(self) -> float:
        return max((self.closed_at - self.opened_at).total_seconds() / 60.0, 0.0)

    @property
    def planned_minutes(self) -> float:
        return max((self.expires_at - self.opened_at).total_seconds() / 60.0, 0.0)

    @property
    def protected(self) -> bool:
        return self.opened_at >= PROTECTED_FROM

    def stance(self, vote: Vote) -> str:
        """aligned / opposed / hold / failed, relative to the side the trade took."""
        if vote.status != "ok" or vote.action is None:
            return "failed"
        if vote.action not in DIRECTIONAL:
            return "hold"
        return "aligned" if vote.action == self.side else "opposed"


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def epoch_of(provenance: dict[str, Any] | None) -> str:
    """The evaluation epoch of a run: release (or commit), fusion configuration, AI profile version."""
    p = provenance or {}
    code = p.get("code") or {}
    release = str(code.get("release") or code.get("commit") or "unknown")[:40]
    fusion = str(((p.get("config") or {}).get("fusion_config_sha256")) or "")[:8] or "unknown"
    profile = p.get("ai_profile") or {}
    tag = f"{profile.get('key')}@{profile.get('version')}" if profile.get("key") else "default"
    return f"{release} · fusion {fusion} · profile {tag}"


#: AF21-15 (v03.24.1): what ``epoch_of`` reads of a provenance, without the recorded decision snapshot
_EPOCH = (
    AnalysisRun.provenance["code"], AnalysisRun.provenance["config"]["fusion_config_sha256"],
    AnalysisRun.provenance["ai_profile"],
)  # fmt: skip
#: how many full documents (provenance with its snapshot) are in memory at once
_PORTION = {"yield_per": 50}


def _epoch(code: Any, fusion_sha256: Any, profile: Any) -> str:
    return epoch_of({"code": code, "config": {"fusion_config_sha256": fusion_sha256}, "ai_profile": profile})


#: a close whose result could not be computed: stored as 0.0 with ``profit_unknown`` ("no tick value"), as the
#: paper / demo ledger reads it. It is no result: not a zero, not a loss.
UNKNOWN_RESULT = SignalPaperTrade.details["profit_unknown"].as_string().is_not(None)


def _closed(engine: str, since: datetime | None, until: datetime | None = None) -> list[Any]:
    where: list[Any] = [
        SignalPaperTrade.engine == engine,
        SignalPaperTrade.status == "closed",
        SignalPaperTrade.closed_at.is_not(None),
        SignalPaperTrade.profit.is_not(None),
        SignalPaperTrade.close_reason.not_in(EXCLUDED_REASONS),
        AnalysisRun.simulated.is_(False),
    ]
    if since is not None:
        where.append(SignalPaperTrade.opened_at >= since)
    if until is not None:
        where.append(SignalPaperTrade.opened_at < until)
    return where


def results_unknown(session: Session, *, engine: str = MT5, since: datetime | None = None) -> int:
    """The closed trades ``load_cases`` leaves out because their result is unknown."""
    return int(session.scalar(
        select(func.count()).select_from(SignalPaperTrade).join(AnalysisRun, AnalysisRun.id == SignalPaperTrade.run_id)
        .where(*_closed(engine, since), UNKNOWN_RESULT)) or 0)  # fmt: skip


def load_cases(
    session: Session,
    *,
    engine: str = MT5,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = MAX_TRADES,
) -> list[Case]:
    """The latest closed trades of one ledger with a known result, opened by a real (never simulated) analysis run."""
    query = (
        select(SignalPaperTrade, AnalysisRun.id, *_EPOCH, FusionDecision.agreement_ratio,
               FusionDecision.average_confidence, FusionDecision.directional_score)
        .join(AnalysisRun, AnalysisRun.id == SignalPaperTrade.run_id)
        .outerjoin(FusionDecision, FusionDecision.run_id == AnalysisRun.id)
        .where(*_closed(engine, since, until), not_(UNKNOWN_RESULT))
    )
    rows = session.execute(
        query.order_by(SignalPaperTrade.closed_at.desc(), SignalPaperTrade.id.desc()).limit(limit)
    ).all()
    run_ids = [row[1] for row in rows]
    votes: dict[str, list[Vote]] = defaultdict(list)
    if run_ids:
        for out in session.execute(
            select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.model, AgentOutput.status,
                   AgentOutput.action, AgentOutput.confidence)
            .where(AgentOutput.run_id.in_(run_ids))
            .order_by(AgentOutput.agent_id)
        ):
            votes[out.run_id].append(
                Vote(out.agent_id, out.model, out.status, out.action, out.confidence)
            )
    cases = []
    for trade, run_id, code, fusion_sha256, profile, agreement, confidence, score in rows:
        assert trade.closed_at is not None and trade.profit is not None
        cases.append(
            Case(
                trade_id=trade.id,
                run_id=run_id,
                instrument=trade.instrument,
                side=trade.side,
                opened_at=_utc(trade.opened_at),
                closed_at=_utc(trade.closed_at),
                expires_at=_utc(trade.expires_at),
                close_reason=trade.close_reason or "unknown",
                profit=float(trade.profit),
                risk_money=trade.risk_money,
                confidence=trade.confidence,
                details=dict(trade.details or {}),
                epoch=_epoch(code, fusion_sha256, profile),
                agreement_ratio=agreement,
                average_confidence=confidence,
                directional_score=score,
                votes=votes.get(run_id, []),
            )
        )
    return cases


# --------------------------------------------------------------------------- summaries
def _mean(values: Iterable[float | None]) -> float | None:
    kept = [v for v in values if v is not None]
    return round(statistics.fmean(kept), 4) if kept else None


def known_cost(values: Iterable[float | None]) -> float | None:
    """The sum of the known costs, None when no call has one (a model without a price): unknown is never 0 USD."""
    kept = [v for v in values if v is not None]
    return round(sum(kept), 4) if kept else None


def _median(values: Iterable[float | None]) -> float | None:
    kept = [v for v in values if v is not None]
    return round(statistics.median(kept), 4) if kept else None


def outcome(cases: Sequence[Case]) -> dict[str, Any]:
    """Count, win rate, average R, expectancy, profit factor and money of a set of trades."""
    n = len(cases)
    wins = sum(1 for c in cases if c.win)
    gains = sum(c.profit for c in cases if c.profit > 0)
    losses = -sum(c.profit for c in cases if c.profit < 0)
    return {
        "trades": n,
        "wins": wins,
        "win_rate": round(wins / n, 4) if n else None,
        "avg_r": _mean(c.r for c in cases),
        "total_r": round(sum(c.r for c in cases if c.r is not None), 4) if n else None,
        "profit": round(sum(c.profit for c in cases), 2),
        "profit_factor": round(gains / losses, 4) if losses > 0 else None,
        "sample_ok": n >= MIN_SAMPLE,
    }


def agent_performance(cases: Sequence[Case]) -> list[dict[str, Any]]:
    """Per agent, on the trades its run opened: where it stood and how those trades ended.

    ``directional_hit_rate`` counts the agent as right when it voted with a winning trade or against
    a losing one; HOLD and failures are abstentions, never counted as right or wrong.

    A record of shared trades, never evidence of one agent's skill: the fused decision opened them, so at least two agents wanted
    each, all of them share its one result, and the calls that opened nothing are missing. The dashboard shows the stance only.
    """
    by_agent: dict[str, dict[str, list[Case]]] = defaultdict(lambda: defaultdict(list))
    models: dict[str, Counter[str]] = defaultdict(Counter)
    confidence: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for case in cases:
        for vote in case.votes:
            stance = case.stance(vote)
            by_agent[vote.agent_id][stance].append(case)
            if vote.model:
                models[vote.agent_id][vote.model] += 1
            if stance == "aligned" and vote.confidence is not None:
                confidence[vote.agent_id].append((case.win, vote.confidence))
    rows = []
    for agent_id in sorted(by_agent):
        groups = by_agent[agent_id]
        aligned, opposed = groups.get("aligned", []), groups.get("opposed", [])
        right = sum(1 for c in aligned if c.win) + sum(1 for c in opposed if not c.win)
        decided = len(aligned) + len(opposed)
        seen = sum(len(v) for v in groups.values())
        rows.append({
            "agent_id": agent_id,
            "models": [m for m, _ in models[agent_id].most_common(3)],
            "trades_seen": seen,
            "aligned": len(aligned),
            "opposed": len(opposed),
            "hold": len(groups.get("hold", [])),
            "failed": len(groups.get("failed", [])),
            "directional_hit_rate": round(right / decided, 4) if decided else None,
            "aligned_win_rate": outcome(aligned)["win_rate"],
            "aligned_avg_r": outcome(aligned)["avg_r"],
            "aligned_total_r": outcome(aligned)["total_r"],
            "opposed_trades_lost": sum(1 for c in opposed if not c.win),
            "confidence_on_wins": _mean(v for w, v in confidence[agent_id] if w),
            "confidence_on_losses": _mean(v for w, v in confidence[agent_id] if not w),
            "sample_ok": decided >= MIN_SAMPLE,
        })  # fmt: skip
    return rows


def agent_activity(session: Session, *, since: datetime | None = None,
                   limit: int = 20000) -> list[dict[str, Any]]:  # fmt: skip
    """Per agent, over the latest real analysis runs (traded or not): reliability and stance mix."""
    from maq_api.services.agents import ANSWERED, left_out, rates

    query = (
        select(AgentOutput.agent_id, AgentOutput.status, AgentOutput.action, AgentOutput.confidence,
               AgentOutput.latency_ms, AgentOutput.cost_usd, ANSWERED.label("answered"),
               AgentOutput.payload["hold_reason"].as_string().label("hold_reason"))
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(AnalysisRun.simulated.is_(False))
    )
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    outputs = session.execute(query.order_by(AgentOutput.created_at.desc()).limit(limit)).all()
    by_agent: dict[str, list[Any]] = defaultdict(list)
    for out in outputs:
        by_agent[out.agent_id].append(out)
    rows = []
    missed = left_out(session, since)
    for agent_id in sorted({*by_agent, *missed}):
        outs = by_agent.get(agent_id, [])
        ok = [o for o in outs if o.status == "ok"]
        actions = Counter(o.action for o in ok if o.action)
        rows.append({
            "agent_id": agent_id,
            "outputs": len(outs),
            "ok_rate": round(len(ok) / len(outs), 4) if outs else None,
            "left_out": missed.get(agent_id, 0),
            **rates(len(outs), sum(bool(o.answered) for o in outs), len(ok), missed.get(agent_id, 0)),
            "hold_reasons": dict(Counter(hold_reason_of(o.hold_reason) for o in ok if o.action == "HOLD").most_common()),
            "buy": actions.get("BUY", 0),
            "sell": actions.get("SELL", 0),
            "hold": actions.get("HOLD", 0),
            "avg_confidence": _mean(o.confidence for o in ok),
            "median_latency_ms": _median(o.latency_ms for o in outs),
            "cost_usd": known_cost(o.cost_usd for o in outs),
        })  # fmt: skip
    return rows


def pairwise_agreement(session: Session, *, since: datetime | None = None,
                       limit: int = 20000) -> list[dict[str, Any]]:  # fmt: skip
    """For each agent pair: of the real runs where both answered, how often they took the same side.

    ``both_directional`` counts runs where both voted BUY/SELL; ``same_side`` how many of those agreed.
    """
    query = (
        select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.action)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(AnalysisRun.simulated.is_(False), AgentOutput.status == "ok")
    )
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    per_run: dict[str, dict[str, str | None]] = defaultdict(dict)
    for run_id, agent_id, action in session.execute(
        query.order_by(AgentOutput.created_at.desc()).limit(limit)
    ):
        per_run[run_id][agent_id] = action
    tally: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    for actions in per_run.values():
        for a, b in combinations(sorted(actions), 2):
            t = tally[(a, b)]
            t[0] += 1
            x, y = actions[a], actions[b]
            if x in DIRECTIONAL and y in DIRECTIONAL:
                t[1] += 1
                t[2] += int(x == y)
    return [
        {"agents": [a, b], "runs_both_answered": n, "both_directional": d, "same_side": s,
         "agreement_rate": round(s / d, 4) if d else None}
        for (a, b), (n, d, s) in sorted(tally.items())
    ]  # fmt: skip


#: The reasons an agent may give for its HOLD (``agents/prompts/output_schema.json``)
AGENT_HOLD_REASONS = (
    "no_setup", "conflicting_signals", "setup_not_triggered", "stop_too_far", "costs_too_high",
    "low_volatility", "data_quality",
)  # fmt: skip


def hold_reason_of(value: Any) -> str:
    """An agent's stated reason, as one of the known ones; ``other`` for any other text, ``not_stated`` without one."""
    text = str(value).strip().lower() if value not in (None, "") else ""
    return text if text in AGENT_HOLD_REASONS else "other" if text else "not_stated"


def fused_hold_reason(fusion: Any) -> str:
    """Why the ensemble said HOLD, from what the fusion recorded (no recomputation). The rule that decided is named, as in
    ``scheduling.context.fusion_reason``: differing regime labels block nothing when the votes asked for no trade."""
    details = fusion.details or {}
    counts = details.get("counts") or {}
    if counts and not counts.get("BUY") and not counts.get("SELL"):
        return "all_agents_hold"
    if (details.get("quorum") or {}).get("ok") is False:
        return "quorum_not_met"  # asked only of a score beyond a threshold, and before the regime
    score, limits = fusion.directional_score, details.get("thresholds") or {}
    inside = (score is not None and None not in (limits.get("buy"), limits.get("sell"))
              and float(limits["sell"]) < score < float(limits["buy"]))  # fmt: skip
    if fusion.regime_ok is False and not inside:  # an old row without a score or thresholds counts as before
        return "regime_disagreement"
    if not counts:
        return "all_agents_hold"
    return "below_threshold"


def signal_frequency(session: Session, *, since: datetime | None = None,
                     limit: int = 20000) -> dict[str, Any]:  # fmt: skip
    """BUY / SELL / HOLD over every real analysis run (traded or not): the ensemble's decision, why
    it held, how many directional decisions became a PAPER trade, and each agent's own mix."""
    query = (
        select(AnalysisRun.id, FusionDecision.action, FusionDecision.regime_ok, FusionDecision.directional_score,
               FusionDecision.details, *_EPOCH,
               AnalysisRun.provenance["paper_trade"].label("paper"), Signal.risk_outcome)
        .join(AnalysisRun, AnalysisRun.id == FusionDecision.run_id)
        .outerjoin(Signal, Signal.run_id == AnalysisRun.id)
        .where(AnalysisRun.simulated.is_(False))
    )
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    rows = session.execute(query.order_by(AnalysisRun.started_at.desc()).limit(limit)).all()
    traded = set(
        session.scalars(
            select(SignalPaperTrade.run_id).where(
                SignalPaperTrade.run_id.in_([row.id for row in rows])
            )
        )
    ) if rows else set()  # fmt: skip
    fused: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    refused: Counter[str] = Counter()  # a decision to trade that opened no position, by the entry's own code
    by_epoch: dict[str, Counter[str]] = defaultdict(Counter)
    directional = opened = 0
    for run in rows:
        action = run.action if run.action in ("BUY", "SELL") else "HOLD"
        fused[action] += 1
        by_epoch[_epoch(*run[5:-2])][action] += 1
        if action == "HOLD":
            reasons[fused_hold_reason(run)] += 1
        else:
            directional += 1
            opened += int(run.id in traded)
            if run.id not in traded:
                refused[paper_outcome.why_not_opened(run.paper, run.risk_outcome)] += 1
    total = sum(fused.values())

    def mix(counts: Counter[str]) -> dict[str, Any]:
        n = sum(counts.values())
        return {"runs": n, **{a.lower(): counts.get(a, 0) for a in ("BUY", "SELL", "HOLD")},
                "hold_share": round(counts.get("HOLD", 0) / n, 4) if n else None}  # fmt: skip

    agents = []
    for row in agent_activity(session, since=since, limit=limit):
        answered = row["buy"] + row["sell"] + row["hold"]
        agents.append({"agent_id": row["agent_id"], "outputs": row["outputs"],
                       "buy": row["buy"], "sell": row["sell"], "hold": row["hold"],
                       "failed": row["outputs"] - answered, "left_out": row["left_out"],
                       "availability_rate": row["availability_rate"], "validity_rate": row["validity_rate"],
                       "hold_reasons": row["hold_reasons"],
                       "hold_share": round(row["hold"] / answered, 4) if answered else None})  # fmt: skip
    return {
        "fused": mix(fused),
        "hold_reasons": dict(reasons.most_common()),
        "refused_entries": dict(refused.most_common()),
        "directional_decisions": directional,
        "opened_paper": opened,
        "conversion_rate": round(opened / directional, 4) if directional else None,
        "agents": agents,
        "by_epoch": [{"epoch": key, **mix(counts)} for key, counts in by_epoch.items()],
        "runs_considered": total,
    }


def _meta_int(provider_meta: dict[str, Any] | None, *keys: str) -> int | None:
    meta = provider_meta or {}
    details = meta.get("usage_details") or {}
    for key in keys:
        for source in (meta, details):
            value = source.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
    return None


def cost_diagnostics(session: Session, *, since: datetime | None = None,
                     limit: int = 20000) -> dict[str, Any]:  # fmt: skip
    """Per provider/model token and cost profile of real calls, and the cost of a decision.

    Input / output come from the recorded usage; reasoning and cached input tokens only where the
    provider reported them (``None`` = not reported, never 0 by guess). Costs are the recorded
    estimates (``AgentOutput.cost_usd``)."""
    query = (
        select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.model, AgentOutput.tokens_in,
               AgentOutput.tokens_out, AgentOutput.cost_usd, AgentOutput.payload["provider_meta"].label("meta"))
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(AnalysisRun.simulated.is_(False))
    )
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    rows = session.execute(query.order_by(AgentOutput.created_at.desc()).limit(limit)).all()
    groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
    run_ids = list(dict.fromkeys(o.run_id for o in rows))
    for out in rows:
        groups[(out.agent_id, out.model or "unknown")].append(out)
    providers = []
    for (agent, model), outs in sorted(groups.items()):
        reasoning = [_meta_int(o.meta, "reasoning_tokens", "thinking_tokens") for o in outs]
        cached = [_meta_int(o.meta, "cached_tokens", "cache_read_input_tokens") for o in outs]
        providers.append({
            "agent_id": agent, "model": model, "calls": len(outs),
            "avg_input_tokens": _mean(o.tokens_in for o in outs),
            "avg_output_tokens": _mean(o.tokens_out for o in outs),
            "avg_reasoning_tokens": _mean(reasoning),
            "reasoning_reported": sum(1 for v in reasoning if v is not None),
            "avg_cached_tokens": _mean(cached),
            "cached_reported": sum(1 for v in cached if v is not None),
            "cost_usd": known_cost(o.cost_usd for o in outs),
            "cost_per_call": _mean(o.cost_usd for o in outs),
        })  # fmt: skip
    fused = dict(session.execute(select(FusionDecision.run_id, FusionDecision.action)
                                 .where(FusionDecision.run_id.in_(run_ids))).all()) if run_ids else {}  # fmt: skip
    traded = set(session.scalars(select(SignalPaperTrade.run_id)
                                 .where(SignalPaperTrade.run_id.in_(run_ids)))) if run_ids else set()  # fmt: skip
    total = known_cost(o.cost_usd for o in rows)  # None: no call has a known cost

    def per(n: int, digits: int = 4) -> float | None:
        return round(total / n, digits) if total is not None and n else None

    actionable = sum(1 for r in run_ids if fused.get(r) in DIRECTIONAL)
    return {
        "providers": providers,
        "analyses": len(run_ids),
        "total_cost_usd": total,
        "cost_per_analysis": per(len(run_ids), 5),
        "actionable_signals": actionable,
        "cost_per_actionable_signal": per(actionable),
        "paper_trades": len(traded),
        "cost_per_paper_trade": per(len(traded)),
    }


def snapshot_coverage(session: Session, *, since: datetime | None = None,
                      limit: int = 20000) -> dict[str, Any]:  # fmt: skip
    """How many real runs carry their decision snapshot (A7 V3), and with which prompt versions."""
    query = select(AnalysisRun.provenance).where(AnalysisRun.simulated.is_(False))
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    runs = recorded = protected = 0
    prompts: Counter[str] = Counter()
    for (provenance,) in session.execute(
        query.order_by(AnalysisRun.started_at.desc()).limit(limit).execution_options(**_PORTION)
    ):
        runs += 1
        rec = (provenance or {}).get("decision_snapshot")
        if not isinstance(rec, dict):
            continue
        recorded += 1
        protected += int(bool(rec.get("protected_window")))
        for agent, sha in (rec.get("prompt_sha256") or {}).items():
            prompts[f"{agent}:{str(sha)[:12]}"] += 1
    return {"runs": runs, "with_snapshot": recorded, "coverage": round(recorded / runs, 4) if runs else None,
            "protected_window": protected, "learning_eligible": recorded - protected,
            "prompt_versions": dict(prompts.most_common())}  # fmt: skip


def snapshot_status(session: Session, *, limit: int = 500) -> dict[str, Any]:
    """Coverage, integrity and retention of the recorded decision snapshots (read only).

    Integrity: the stored body is hashed again. ``verified`` = equal to the recorded sha256 (the hash
    of what the agents saw); ``redacted_after_hash`` = differs only because the provenance redaction
    masked a value (a login, a secret-like string) after hashing; ``mismatch`` = anything else."""
    import hashlib
    import json

    rows = session.execute(select(AnalysisRun.started_at, AnalysisRun.provenance)
                           .where(AnalysisRun.simulated.is_(False))
                           .order_by(AnalysisRun.started_at.desc()).limit(limit)
                           .execution_options(**_PORTION))  # fmt: skip
    integrity: Counter[str] = Counter()
    sizes: list[int] = []
    times: list[datetime] = []
    formats: Counter[str] = Counter()
    for started, provenance in rows:
        rec = (provenance or {}).get("decision_snapshot")
        if not isinstance(rec, dict):
            continue
        body = rec.get("body") or {}
        text = json.dumps(body, sort_keys=True, default=str)
        sizes.append(len(text))
        times.append(started if started.tzinfo else started.replace(tzinfo=UTC))
        formats[str((rec.get("request_format") or {}).get("context", "standard"))] += 1
        if hashlib.sha256(text.encode()).hexdigest() == rec.get("sha256"):
            integrity["verified"] += 1
        elif "[redacted]" in text or '"*' in text:
            integrity["redacted_after_hash"] += 1
        else:
            integrity["mismatch"] += 1
    span_days = ((max(times) - min(times)).total_seconds() / 86400.0) if len(times) > 1 else None
    total = sum(sizes)
    return {
        "coverage": snapshot_coverage(session, limit=limit),
        "integrity": dict(integrity),
        "request_formats": dict(formats),
        "retention": {
            "policy": "kept with their run (analysis_runs.provenance), included in every backup; never pruned",
            "recorded": len(sizes),
            "body_bytes": total,
            "avg_body_bytes": round(total / len(sizes)) if sizes else None,
            "oldest": min(times).isoformat() if times else None,
            "newest": max(times).isoformat() if times else None,
            "growth_bytes_per_day": round(total / span_days) if span_days else None,
        },
    }


def consensus(cases: Sequence[Case]) -> dict[str, Any]:
    """Outcome by how many agents backed the trade and whether any agent voted against it."""
    by_count: dict[int, list[Case]] = defaultdict(list)
    contested: list[Case] = []
    clean: list[Case] = []
    for case in cases:
        stances = [case.stance(v) for v in case.votes]
        by_count[stances.count("aligned")].append(case)
        (contested if "opposed" in stances else clean).append(case)
    ratio_buckets = (("< 0.75", 0.0, 0.75), ("0.75-0.99", 0.75, 0.9999), ("1.00", 0.9999, 1.01))
    by_ratio = []
    for label, low, high in ratio_buckets:
        group = [
            c for c in cases if c.agreement_ratio is not None and low <= c.agreement_ratio < high
        ]
        by_ratio.append({"bucket": label, **outcome(group)})
    return {
        "by_aligned_agents": [
            {"aligned_agents": k, **outcome(by_count[k])} for k in sorted(by_count)
        ],
        "by_agreement_ratio": by_ratio,
        "contested": outcome(contested),
        "uncontested": outcome(clean),
    }


def calibration(cases: Sequence[Case]) -> list[dict[str, Any]]:
    """Win rate and R by the signal confidence the trade was opened with."""
    rows = []
    for low, high in CONFIDENCE_BUCKETS:
        group = [c for c in cases if c.confidence is not None and low <= c.confidence < high]
        rows.append({"bucket": f"{low:.1f}-{min(high, 1.0):.1f}", "low": low,
                     "high": min(high, 1.0), **outcome(group)})  # fmt: skip
    return rows


def plan_effectiveness(cases: Sequence[Case]) -> dict[str, Any]:
    """Entry, stop, target and time limit: what ended each trade and what that cost or earned."""
    n = len(cases)
    exits = []
    for reason in sorted({c.close_reason for c in cases}):
        group = [c for c in cases if c.close_reason == reason]
        exits.append({
            "reason": reason, "share": round(len(group) / n, 4) if n else None,
            "avg_held_fraction": _mean(c.held_minutes / c.planned_minutes
                                       for c in group if c.planned_minutes > 0),
            **outcome(group),
        })  # fmt: skip
    stops = [c for c in cases if c.close_reason == "stop_loss"]
    targets = [c for c in cases if c.close_reason == "take_profit"]
    expired = [c for c in cases if c.close_reason == "expired"]
    early = [c for c in stops if c.planned_minutes > 0
             and c.held_minutes / c.planned_minutes < EARLY_STOP]  # fmt: skip
    planned_rr = [c.details.get("reward_risk") for c in targets]
    spread_to_stop = [
        float(c.details["spread_at_entry"]) / float(c.details["used_sl_distance"])
        for c in cases
        if c.details.get("spread_at_entry") is not None and c.details.get("used_sl_distance")
    ]
    return {
        "exits": exits,
        "stop": {
            "hits": len(stops),
            "avg_r": _mean(c.r for c in stops),  # about -1.0; lower means slippage beyond the stop
            "early_hits": len(early),
            "early_share": round(len(early) / len(stops), 4) if stops else None,
            "structure_stop_share": round(sum(1 for c in cases if c.details.get("structure_stop"))
                                          / n, 4) if n else None,
        },
        "target": {
            "hits": len(targets),
            "avg_r": _mean(c.r for c in targets),
            "avg_planned_reward_risk": _mean(float(v) for v in planned_rr if v is not None),
        },
        "expiry": {
            "expired": len(expired),
            "share": round(len(expired) / n, 4) if n else None,
            "in_profit": sum(1 for c in expired if c.win),
            "avg_r": _mean(c.r for c in expired),
            "median_planned_minutes": _median(c.planned_minutes for c in cases),
        },
        "entry": {
            "median_spread_to_stop": _median(spread_to_stop),
            "avg_exit_slippage": _mean(float(c.details["exit_slippage"]) for c in cases
                                       if c.details.get("exit_slippage") is not None),
        },
    }  # fmt: skip


def epochs(cases: Sequence[Case]) -> list[dict[str, Any]]:
    by_epoch: dict[str, list[Case]] = defaultdict(list)
    for case in cases:
        by_epoch[case.epoch].append(case)
    rows = [
        {"epoch": key, "first_opened_at": min(c.opened_at for c in group).isoformat(),
         "last_opened_at": max(c.opened_at for c in group).isoformat(), **outcome(group)}
        for key, group in by_epoch.items()
    ]  # fmt: skip
    return sorted(rows, key=lambda r: r["last_opened_at"], reverse=True)


def diagnostics(
    session: Session,
    *,
    engine: str = MT5,
    since: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The whole A7 diagnostics view of one AI-signal PAPER ledger."""
    now = now or datetime.now(UTC)
    cases = load_cases(session, engine=engine, since=since)
    protected = sum(1 for c in cases if c.protected)
    return {
        "schema": SCHEMA,
        "generated_at": now.isoformat(),
        "engine": engine,
        "since": since.isoformat() if since else None,
        "window": {"trades": len(cases), "limit": MAX_TRADES, "min_sample": MIN_SAMPLE,
                   "result_unknown": results_unknown(session, engine=engine, since=since),
                   "first_opened_at": min(c.opened_at for c in cases).isoformat() if cases else None,
                   "last_closed_at": max(c.closed_at for c in cases).isoformat() if cases else None},
        "summary": outcome(cases),
        "agents": agent_performance(cases),
        "activity": agent_activity(session, since=since),
        "frequency": signal_frequency(session, since=since),
        "costs": cost_diagnostics(session, since=since),
        "snapshots": snapshot_coverage(session, since=since),
        "pairwise": pairwise_agreement(session, since=since),
        "consensus": consensus(cases),
        "calibration": calibration(cases),
        "plan": plan_effectiveness(cases),
        "epochs": epochs(cases),
        "policy": {
            "holdout_boundary": PROTECTED_FROM.isoformat(),
            "holdout_decision": "OD-06 A",
            "trades_in_protected_window": protected,
            "learning_eligible_trades": len(cases) - protected,
            "learning_note": LEARNING_BLOCKED if protected else None,
            "holdout_status": HOLDOUT_STATUS,
            "evaluation_policy": "OD-23 A: frozen epochs, read-only; no live PAPER change",
            "isolation": "AI-signal PAPER ledger only; shadow, EA and factory records excluded",
            "live_effect": "none: read only, decisions, parameters and locks unchanged",
        },
    }  # fmt: skip


def evidence(
    session: Session, *, engine: str = MT5, since: datetime | None = None,
    limit: int = MAX_TRADES, now: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Structured per-trade records for the future Learning Engine (no price levels)."""
    now = now or datetime.now(UTC)
    cases = load_cases(session, engine=engine, since=since, limit=limit)
    links: dict[str, dict[str, Any]] = {}
    for run_id, provenance in session.execute(
        select(AnalysisRun.id, AnalysisRun.provenance).where(AnalysisRun.id.in_([c.run_id for c in cases]))
        .execution_options(**_PORTION)
    ) if cases else []:  # fmt: skip
        rec = (provenance or {}).get("decision_snapshot")
        if isinstance(rec, dict):  # hashes only: the snapshot body (prices) never leaves here
            links[run_id] = {"sha256": rec.get("sha256"), "prompt_sha256": rec.get("prompt_sha256"),
                             "output_schema_sha256": rec.get("output_schema_sha256")}  # fmt: skip
    records = []
    for c in cases:
        records.append({
            "trade_id": c.trade_id,
            "run_id": c.run_id,
            "epoch": c.epoch,
            "instrument": c.instrument,
            "side": c.side,
            "opened_at": c.opened_at.isoformat(),
            "closed_at": c.closed_at.isoformat(),
            "decision": {
                "confidence": c.confidence,
                "agreement_ratio": c.agreement_ratio,
                "average_confidence": c.average_confidence,
                "directional_score": c.directional_score,
                "votes": [{"agent_id": v.agent_id, "model": v.model, "status": v.status,
                           "action": v.action, "confidence": v.confidence,
                           "stance": c.stance(v)} for v in c.votes],
            },
            "plan": {
                "stop_loss_pips": c.details.get("stop_loss_pips"),
                "planned_reward_risk": c.details.get("reward_risk"),
                "risk_pct": c.details.get("risk_pct"),
                "planned_minutes": round(c.planned_minutes, 2),
                "structure_stop": bool(c.details.get("structure_stop")),
            },
            "outcome": {
                "close_reason": c.close_reason,
                "r_multiple": round(c.r, 4) if c.r is not None else None,
                "win": c.win,
                "held_minutes": round(c.held_minutes, 2),
            },
            "snapshot": links.get(c.run_id),
            "protected_window": c.protected,
            "learning_eligible": not c.protected,
        })  # fmt: skip
    return {
        "schema": EVIDENCE_SCHEMA,
        "generated_at": now.isoformat(),
        "engine": engine,
        "policy": {"holdout_boundary": PROTECTED_FROM.isoformat(), "holdout_status": HOLDOUT_STATUS,
                   "learning_note": LEARNING_BLOCKED, "price_levels": "excluded"},
        "interface": {
            "schema": "techi-learning-evidence/1",
            "eligibility": "learning_eligible = opened before the OD-06 boundary; protected-window records are monitoring only until OD-07",
            "eligible_records": sum(1 for r in records if r["learning_eligible"]),
            "joins": "snapshot.sha256 identifies the exact input (AnalysisRun.provenance.decision_snapshot); votes carry model and stance",
        },
        "records": records,
    }  # fmt: skip
