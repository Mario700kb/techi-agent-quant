"""The local plan manager: plan creation from a recorded decision and the persisted lifecycle.

CREATED -> VALIDATED -> ARMED -> TRIGGERED -> EXECUTED, or REJECTED / EXPIRED / INVALIDATED / CANCELLED.

* Every transition is one conditional UPDATE on (state, state_version): of two callers exactly one wins.
* One active plan per experiment and instrument, one plan per analysis run (database constraints).
* A new directional plan replaces the active one (CANCELLED ``replaced``). A HOLD or WATCH decision neither creates
  nor cancels a plan: it is not an instruction.
* TRIGGERED never survives a transaction: the trigger, the risk check and the fill commit together or not at all,
  so a restart finds a plan either still ARMED or finished.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from maq_api.db.models import (
    PLAN_ACTIVE,
    AiTradePlan,
    AnalysisRun,
    Fusion2Event,
    FusionDecision,
    Signal,
)
from maq_api.fusion2.contracts import INSTRUMENT, EntryPlan, finite
from maq_api.fusion2.entry import proposed_entry
from maq_api.fusion2.profiles import Profile

TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "CREATED": frozenset({"VALIDATED", "REJECTED", "CANCELLED"}),
    "VALIDATED": frozenset({"ARMED", "REJECTED", "EXPIRED", "INVALIDATED", "CANCELLED"}),
    "ARMED": frozenset({"TRIGGERED", "EXPIRED", "INVALIDATED", "CANCELLED"}),
    "TRIGGERED": frozenset({"EXECUTED", "REJECTED"}),
}


def sha256_json(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def add_event(db: Session, kind: str, entity_id: str, event: str, at: datetime,
              details: dict[str, Any] | None = None) -> None:  # fmt: skip
    last = db.scalar(select(func.max(Fusion2Event.seq)).where(
        Fusion2Event.entity_kind == kind, Fusion2Event.entity_id == entity_id))  # fmt: skip
    db.add(Fusion2Event(entity_kind=kind, entity_id=entity_id, seq=(last or 0) + 1, event=event, at=at,
                        details=details))  # fmt: skip
    db.flush()


def transition(db: Session, plan: AiTradePlan, to: str, at: datetime, reason: str | None = None,
               **values: Any) -> bool:  # fmt: skip
    """Move ``plan`` from the state this caller read; False when another caller moved it first."""
    if to not in TRANSITIONS.get(plan.state, frozenset()):
        raise ValueError(f"a {plan.state} plan cannot become {to}")
    before, version = plan.state, plan.state_version
    result = db.execute(update(AiTradePlan).where(
        AiTradePlan.id == plan.id, AiTradePlan.state == before, AiTradePlan.state_version == version)
        .values(state=to, state_version=version + 1, reason=reason, updated_at=at, **values)
        .execution_options(synchronize_session=False))  # fmt: skip
    db.refresh(plan)
    if result.rowcount != 1:  # type: ignore[attr-defined]
        return False
    add_event(db, "plan", plan.id, to.lower(), at, {"from": before, "reason": reason})
    return True


def representative(run: AnalysisRun, action: str) -> dict[str, Any] | None:
    """The leading answer of a decision: the most confident agreeing agent, first called on a tie. The shadow arms trade
    its plan. A baseline position may trade the next agreeing agent's plan (``provenance.plan_source.instead_of``)."""
    order = [
        c.get("agent") for c in (run.provenance or {}).get("calls") or [] if isinstance(c, dict)
    ]
    votes = [
        o
        for o in run.outputs
        if o.status == "ok" and o.action == action and isinstance(o.payload, dict)
    ]
    votes.sort(key=lambda o: order.index(o.agent_id) if o.agent_id in order else len(order))
    return max(votes, key=lambda o: o.confidence or 0.0).payload if votes else None


def plan_from_run(db: Session, run: AnalysisRun, *, profile: Profile, per_trade_risk: float, commission_per_lot: float,
                  min_reward_risk: float, now: datetime) -> EntryPlan | str:  # fmt: skip
    """The entry plan of a recorded decision, or why there is none. Nothing is guessed or converted."""
    from maq_api.services.stops import atr

    if run.simulated or run.instrument != INSTRUMENT or run.completed_at is None:
        return "not_a_real_xauusd_run"
    fusion = db.scalars(select(FusionDecision).where(FusionDecision.run_id == run.id)).first()
    signal = db.scalars(select(Signal).where(Signal.run_id == run.id)).first()
    if fusion is None or signal is None:
        return "no_fusion_decision"
    side = signal.final_action
    if fusion.action not in ("BUY", "SELL"):
        return "decision_is_hold"
    if side != fusion.action or signal.risk_outcome != "approved":
        return "risk_not_approved"
    answer = representative(run, side)
    entry = proposed_entry(answer)
    if answer is None or isinstance(entry, str):
        return "no_representative" if answer is None else str(entry)
    raw_risk = answer.get("risk")
    risk: dict[str, Any] = raw_risk if isinstance(raw_risk, dict) else {}
    body = ((run.provenance or {}).get("decision_snapshot") or {}).get("body") or {}
    atr_value = atr(body.get("rates") or [])
    if atr_value is None or atr_value <= 0:
        return "no_decision_snapshot"
    ttl = finite(answer.get("ttl_minutes"))
    if ttl is None or ttl < 1:
        return "no_time_limit"
    wanted = finite(risk.get("risk_fraction_of_initial"))
    validity = timedelta(minutes=min(profile.entry_validity_minutes, int(ttl)))
    provenance = run.provenance or {}
    try:
        plan = EntryPlan(
            analysis_id=run.request_id or run.id, run_id=run.id, fusion_decision_id=fusion.id, instrument="XAUUSD",
            profile=profile.name, side=side, entry_type=entry[0], entry_price=entry[1],
            valid_from=run.completed_at, valid_until=run.completed_at + validity,
            stop_loss_pips=risk.get("stop_loss_pips") or 0, take_profit_pips=risk.get("take_profit_pips") or 0,
            position_ttl_minutes=min(int(ttl), profile.max_position_minutes),
            max_risk_fraction=min(v for v in (wanted, per_trade_risk, 0.01) if v),
            atr_at_decision=atr_value, commission_per_lot=commission_per_lot, min_reward_risk=min_reward_risk,
            invalidation_notes=tuple(str(x)[:300] for x in (answer.get("invalidation") or [])[:10]),
            config_identity={**(provenance.get("config") or {}), "code": provenance.get("code"),
                             "agent": answer.get("model"), "model": answer.get("model_name")},
        )  # fmt: skip
    except (ValidationError, TypeError):
        return "incomplete_plan"
    return plan if plan.valid_until > now else "plan_already_expired"


def active_plan(db: Session, experiment_key: str) -> AiTradePlan | None:
    return db.scalars(select(AiTradePlan).where(AiTradePlan.experiment_key == experiment_key,
                                                AiTradePlan.state.in_(PLAN_ACTIVE))).first()  # fmt: skip


def create(db: Session, experiment_key: str, plan: EntryPlan, now: datetime) -> AiTradePlan | None:
    """Store a plan (CREATED), replacing the active one. None: this run already has a plan."""
    known = select(AiTradePlan.id).where(AiTradePlan.experiment_key == experiment_key,
                                         AiTradePlan.run_id == plan.run_id)  # fmt: skip
    if db.scalar(known) is not None:
        return None
    current = active_plan(db, experiment_key)
    if current is not None and not transition(db, current, "CANCELLED", now, "replaced"):
        return None  # it changed meanwhile: decide on the next pass
    body = plan.model_dump(mode="json")
    row = AiTradePlan(
        experiment_key=experiment_key, analysis_id=plan.analysis_id, run_id=plan.run_id,
        fusion_decision_id=plan.fusion_decision_id, instrument=plan.instrument, profile=plan.profile, side=plan.side,
        entry_type=plan.entry_type, body=body, body_sha256=sha256_json(body), valid_from=plan.valid_from,
        valid_until=plan.valid_until, state="CREATED", state_version=1, created_at=now, updated_at=now,
    )  # fmt: skip
    db.add(row)
    db.flush()
    add_event(db, "plan", row.id, "created", now, {"body_sha256": row.body_sha256})
    return row


def load(row: AiTradePlan) -> EntryPlan:
    if sha256_json(row.body) != row.body_sha256:
        raise ValueError(f"plan {row.id}: the stored body does not match its sha256")
    return EntryPlan.model_validate(row.body)
