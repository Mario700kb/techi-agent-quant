"""Controlled strategy promotion and operator approvals (v03.5.1; docs/phase-3/SF_PROMOTION_PIPELINE.md).

The single promotion service. A version is promoted only along the full chain, every link recorded:

    qualification_passed (a recorded campaign PASS)
      -> hold-out (once; validated; NON-synthetic)                    factory.holdout (host command only)
      -> operator approval (request -> decision)                      this module
      -> qualified_paper_eligible -> paper_active (operator action; the EA qualified_paper portfolio, whose start
         needs native acceptance, F2)
      -> >= 8 active weeks AND >= 100 closed qualified_paper trades -> paper_completed (operator action)
      -> native acceptance re-checked (F2: research.native.accepted, derived on read)
      -> operator approval (request -> decision)                      this module
      -> demo_eligible   (a RECORD: the execution locks of maq_core.safety stay; nothing trades)

Approvals are two-step and append-only (``strategy_approval_requests`` / ``strategy_approval_decisions``):

* a REQUEST names the version, the transition and the evidence it rests on (``evidence``: the passing trial,
  the hold-out rows, the sealed dataset, the lifecycle head, the frozen gates and paper minimums, the locks)
  with its sha256; it is refused unless every guard of the transition already passes;
* a DECISION (approved / rejected, at most one per request) needs a FRESH password + TOTP (the reauth window
  never counts, enforced by the route), names the evidence sha256 it approves, and is refused when the
  evidence changed since the request (a new FAIL, another lifecycle event, a lock...). ``approved`` records the
  lifecycle transition in the same transaction through ``lifecycle.transition_version(grant=...)``, which
  re-checks every guard: the approval never bypasses a gate, a FAIL or the hold-out rule;
* the self-approval policy is a recorded decision (OD-P4, ``promotion_decisions.DECISIONS.self_approval``:
  ``allowed`` (default, single operator), ``forbidden`` or ``forbidden_if_multiple_operators``); the policy in
  force is stored with every request and decision, and ``self_approval`` says whether the decider was the
  requester. OD-P1 (``holdout_needs_approval``) adds the ``evaluate_holdout`` approval (no transition: the host
  evaluation checks it before the claim).

A synthetic hold-out outcome never promotes in production code paths. ``synthetic_test_policy`` is the ONLY
seam that lets one stand in for a real outcome, so the complete lifecycle can be exercised with isolated
synthetic fixtures; it refuses outside pytest, and every row it produces carries ``synthetic_seam: true``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import (
    FactoryStrategyVersion,
    FactoryTrial,
    Operator,
    StrategyApprovalDecision,
    StrategyApprovalRequest,
    StrategyHoldoutEvaluation,
)
from maq_api.factory import lifecycle, promotion_decisions

AUDIT_REQUESTED: Final = "factory.approval_requested"
AUDIT_APPROVED: Final = "factory.approval_approved"
AUDIT_REJECTED: Final = "factory.approval_rejected"
AUDIT_REFUSED: Final = "factory.approval_refused"
AUDIT_TARGET: Final = "strategy_approval"
EVIDENCE_FORMAT: Final = "techi-promotion-evidence/1"
DECISIONS: Final = ("approved", "rejected")
#: OD-P1: the approval of the one-time hold-out evaluation (only while ``holdout_needs_approval`` is decided)
HOLDOUT_ACTION: Final = "evaluate_holdout"


class PromotionError(lifecycle.VersionLifecycleError):
    pass


def _refuse(code: str, status: int = 409, **params: messages.Param) -> PromotionError:
    return PromotionError(code.split(".", 1)[1], messages.ref(code, **params), status)


# --------------------------------------------------------------------------- policy
@dataclass(frozen=True)
class Policy:
    self_approval: Literal["allowed", "forbidden"] = "allowed"  # resolved from the OD-P4 rule
    operators: int | None = None
    synthetic_seam: bool = False  # TEST ONLY (synthetic_test_policy)
    rule: str = "allowed"  # OD-P4 as decided (promotion_decisions.DECISIONS.self_approval)
    decisions: tuple[tuple[str, Any], ...] = ()  # the recorded OD-P1..OD-P4 decisions in force

    def record(self) -> dict[str, Any]:
        return {"self_approval": self.self_approval, "rule": self.rule, "operators": self.operators,
                "synthetic_seam": self.synthetic_seam, "decisions": dict(self.decisions)}  # fmt: skip


def _operators(session: Session | None) -> int | None:
    if session is None:
        return None
    return int(
        session.scalar(
            select(func.count()).select_from(Operator).where(Operator.disabled_at.is_(None))
        )
        or 0
    )


def _policy(session: Session | None, *, synthetic_seam: bool) -> Policy:
    d = promotion_decisions.current()
    operators = _operators(session)
    forbidden = d.self_approval == "forbidden" or (
        d.self_approval == "forbidden_if_multiple_operators"
        and (operators is None or operators > 1)
    )  # an unknown operator count never allows it under the conditional rule (fail closed)
    return Policy(self_approval="forbidden" if forbidden else "allowed", operators=operators,
                  synthetic_seam=synthetic_seam, rule=d.self_approval,
                  decisions=tuple(sorted(d.record().items())))  # fmt: skip


def production_policy(session: Session | None = None) -> Policy:
    """The policy of every route and host command (OD-P4 from ``promotion_decisions``): never the seam."""
    return _policy(session, synthetic_seam=False)


def synthetic_test_policy(session: Session | None = None) -> Policy:
    """TEST-ONLY seam: a synthetic hold-out outcome may stand in for a real one (recorded as such)."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        raise RuntimeError("the synthetic promotion seam exists for the test suite only")
    return _policy(session, synthetic_seam=True)


# --------------------------------------------------------------------------- evidence
def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def _sha(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _holdout_rows(session: Session, version_id: str) -> list[StrategyHoldoutEvaluation]:
    return list(session.scalars(select(StrategyHoldoutEvaluation).where(
        StrategyHoldoutEvaluation.strategy_version_id == version_id).order_by(StrategyHoldoutEvaluation.id)))  # fmt: skip


def native_acceptance(session: Session, version_id: str) -> dict[str, Any]:
    """F2: the version's native acceptance (``research.native.accepted``, derived on read; nothing written)."""
    from maq_api.research import native

    found = native.accepted(session, version_id)
    return {"format": found["format"], "accepted": found["accepted"], "status": found["status"],
            "reason": found["reason"], "native_evidence": found["native_evidence"],
            "comparisons": found["comparisons"]}  # fmt: skip


def _require_native(session: Session, version_id: str) -> None:
    """F2: ``mark_demo_eligible`` is refused without native acceptance (coded reason; missing = unavailable)."""
    found = native_acceptance(session, version_id)
    if found["accepted"] is not True:
        raise _refuse("promotion.native_acceptance_missing", acceptance=str(found["status"]),
                      reason=str(found["reason"] or "none"))  # fmt: skip


def _require_validation(session: Session, version_id: str) -> None:
    """SF2 (OD-SF2-03 / -04): a version found by local evolution (registered from ``evolution:<campaign>``) is refused
    every promotion step until a recorded validator result with purpose ``validation`` and verdict ``pass`` exists
    for one of its evidence records. No validation span is released today, so this refuses (fail closed)."""
    from maq_api.db.models import ResearchEvidence
    from maq_api.services import research_validations

    version = session.get(FactoryStrategyVersion, version_id)
    if version is None or not str(version.source_file or "").startswith("evolution:"):
        return
    ids = set(session.scalars(select(ResearchEvidence.evidence_id).where(
        ResearchEvidence.strategy_version == version_id)))  # fmt: skip
    passed = [k for k, r in research_validations.latest(session).items()
              if k in ids and r.get("purpose") == "validation" and r.get("verdict") == "pass"]  # fmt: skip
    if not passed:
        raise _refuse("promotion.validation_missing", detail="no passing validation result is recorded (no "
                                                            "validation span is released)")  # fmt: skip


def locks() -> dict[str, bool]:
    from maq_core import safety

    return {"broker_writes_locked": safety.BROKER_WRITES_LOCKED,
            "manual_demo_writes_enabled": safety.MANUAL_DEMO_WRITES_ENABLED,
            "auto_demo_writes_enabled": safety.AUTO_DEMO_WRITES_ENABLED}  # fmt: skip


def evidence(
    session: Session, st: lifecycle.VersionState, action: str, *, policy: Policy
) -> dict[str, Any]:
    """What an approval of ``action`` rests on (canonical, hashed). Read only."""
    from maq_api.db.models import StrategyHoldoutDataset
    from maq_api.factory.campaign_results import (
        GATES,
    )  # = protocol.GATES (pinned; the release has no protocol)

    trial = (
        session.get(FactoryTrial, st.derived.passing_trial) if st.derived.passing_trial else None
    )
    version = session.get(FactoryStrategyVersion, st.version_id)
    assert version is not None
    rows = _holdout_rows(session, st.version_id)
    claim = next((r for r in rows if r.kind == "claimed"), None)
    done = next((r for r in rows if r.kind == "completed"), None)
    dataset_id = (done.details or {}).get("dataset") if done else None
    dataset = session.get(StrategyHoldoutDataset, dataset_id) if dataset_id else None
    head = st.events[-1] if st.events else None
    body: dict[str, Any] = {
        "format": EVIDENCE_FORMAT, "action": action, "version_id": st.version_id,
        "strategy_id": version.strategy_id, "version": version.version_label, "state": st.state,
        "qualification": {"state": st.derived.state, "passing_trial": st.derived.passing_trial,
                          "passing_trial_hash": trial.row_hash if trial else None,
                          "campaign": st.derived.campaign, "results_event": st.derived.results_event},
        "holdout": {"claim": claim.id if claim else None,
                    "completed": done.id if done else None, "outcome": done.outcome if done else None,
                    "synthetic": done.synthetic if done else None,
                    "details_sha256": _sha(done.details) if done else None,
                    "dataset": dataset_id, "data_sha256": dataset.data_sha256 if dataset else None},
        "lifecycle_head": {"id": head.id, "row_hash": head.row_hash, "to": head.to_state} if head else None,
        "gates": dict(GATES),
        "paper_minimum": {"weeks": lifecycle.PAPER_MIN_WEEKS, "closed_trades": lifecycle.PAPER_MIN_CLOSED_TRADES},
        "locks": locks(), "synthetic_seam": policy.synthetic_seam,
        "decisions": promotion_decisions.current().record(),
    }  # fmt: skip
    if action == "mark_demo_eligible":
        completed = next((e for e in reversed(st.events) if e.to_state == "paper_completed"), None)
        body["paper"] = None if completed is None else {
            "completed_event": completed.id, "row_hash": completed.row_hash,
            "progress": (completed.details or {}).get("paper_progress")}  # fmt: skip
        # F2: the native acceptance it rests on (a changed acceptance refuses the decision)
        body["native_acceptance"] = native_acceptance(session, st.version_id)
    return body


def evidence_sha256(body: dict[str, Any]) -> str:
    return _sha(body)


# --------------------------------------------------------------------------- requests and decisions
def decision_of(session: Session, request_id: int) -> StrategyApprovalDecision | None:
    return session.scalars(select(StrategyApprovalDecision).where(
        StrategyApprovalDecision.request_id == request_id)).first()  # fmt: skip


def open_request(session: Session, version_id: str, action: str) -> StrategyApprovalRequest | None:
    for req in session.scalars(select(StrategyApprovalRequest).where(
            StrategyApprovalRequest.strategy_version_id == version_id, StrategyApprovalRequest.action == action)
            .order_by(StrategyApprovalRequest.id.desc())):  # fmt: skip
        if decision_of(session, req.id) is None:
            return req
    return None


def _reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise lifecycle._refuse("lifecycle.reason_required", 422)
    return reason


def _preview_grant(policy: Policy) -> lifecycle.Grant | None:
    return lifecycle.Grant(0, "", synthetic_seam=True) if policy.synthetic_seam else None


def _holdout_target(session: Session, st: lifecycle.VersionState) -> str:
    """OD-P1: the hold-out evaluation may be approved only while it is decided to need it, and only for a
    version that could be evaluated now (qualified, the one-time claim unused)."""
    from maq_api.factory import holdout

    if not promotion_decisions.current().holdout_needs_approval:
        raise _refuse("promotion.holdout_approval_not_required", 422)
    if st.state not in holdout.QUALIFIED or st.derived.state != "qualification_passed":
        raise holdout._refuse("lifecycle.holdout_needs_qualified", state=st.state)
    if holdout.claimed(session, st.version_id):
        raise holdout._refuse("lifecycle.holdout_already_used")
    return "holdout_pending"


def holdout_approval(session: Session, version_id: str) -> StrategyApprovalRequest | None:
    """OD-P1: the latest APPROVED ``evaluate_holdout`` request of the version whose evidence is unchanged
    (recomputed under the production policy), else None."""
    reqs = list(session.scalars(select(StrategyApprovalRequest).where(
        StrategyApprovalRequest.strategy_version_id == version_id, StrategyApprovalRequest.action == HOLDOUT_ACTION)
        .order_by(StrategyApprovalRequest.id.desc())))  # fmt: skip
    for req in reqs:
        d = decision_of(session, req.id)
        if d is None or d.decision != "approved":
            continue
        st = lifecycle.version_state(session, version_id)
        body = evidence(session, st, HOLDOUT_ACTION, policy=production_policy(session))
        return req if evidence_sha256(body) == req.evidence_sha256 else None
    return None


def request_approval(session: Session, version_id: str, action: str, *, actor: str | None, reason: str,
                     policy: Policy, ip: str | None = None) -> StrategyApprovalRequest:  # fmt: skip
    """Step 1: refused unless every guard of ``action`` passes now (call inside one transaction)."""
    from maq_api.security import audit

    if action not in (*lifecycle.PROMOTION_ACTIONS, HOLDOUT_ACTION):
        raise _refuse("promotion.not_an_approval_action", 422, action=action)
    reason = _reason(reason)
    lifecycle._lock(session)
    st = lifecycle.version_state(session, version_id)
    _require_validation(session, version_id)  # SF2: evolution findings need independent validation first
    if action == HOLDOUT_ACTION:
        to = _holdout_target(session, st)
    else:
        to = lifecycle.check(session, st, action, grant=_preview_grant(policy), preview=True)
        if action == "mark_demo_eligible":
            _require_native(session, version_id)
    found = open_request(session, version_id, action)
    if found is not None:
        raise _refuse("promotion.request_open", action=action, request=found.id)
    body = evidence(session, st, action, policy=policy)
    sha = evidence_sha256(body)
    version = session.get(FactoryStrategyVersion, version_id)
    assert version is not None
    audit_row = audit.append(
        session, action=AUDIT_REQUESTED, target_type=AUDIT_TARGET, target_id=version_id,
        summary=f"approval requested: {version.strategy_id} {version.version_label} {action} ({st.state} -> {to})",
        details={"action": action, "from": st.state, "to": to, "evidence_sha256": sha, "reason": reason,
                 "policy": policy.record()},
        actor=actor, ip=ip,
    )  # fmt: skip
    row = StrategyApprovalRequest(strategy_version_id=version_id, action=action, from_state=st.state, to_state=to,
                                  evidence=body, evidence_sha256=sha, reason=reason, requested_by=actor,
                                  policy=policy.record(), audit_event_id=audit_row.id,
                                  created_at=lifecycle._now())  # fmt: skip
    session.add(row)
    session.flush()
    return row


def decide(session: Session, request_id: int, decision: str, *, actor: str | None, reason: str,
           evidence_sha: str, policy: Policy, ip: str | None = None) -> StrategyApprovalDecision:  # fmt: skip
    """Step 2: approve (records the transition, every guard re-checked) or reject. Never edits a row."""
    from maq_api.security import audit

    if decision not in DECISIONS:
        raise _refuse("promotion.not_an_approval_action", 422, action=decision)
    reason = _reason(reason)
    lifecycle._lock(session)
    req = session.get(StrategyApprovalRequest, request_id)
    if req is None:
        raise _refuse("promotion.unknown_request", 404, request=request_id)
    done = decision_of(session, req.id)
    if done is not None:
        raise _refuse("promotion.already_decided", request=req.id, decision=done.decision)
    if evidence_sha != req.evidence_sha256:
        raise _refuse(
            "promotion.evidence_mismatch",
            given=evidence_sha[:12],
            requested=req.evidence_sha256[:12],
        )
    own = actor is not None and actor == req.requested_by
    if decision == "approved" and own and policy.self_approval == "forbidden":
        raise _refuse("promotion.self_approval_forbidden", 403)
    event_id: int | None = None
    if decision == "approved":
        st = lifecycle.version_state(session, req.strategy_version_id)
        current = evidence_sha256(evidence(session, st, req.action, policy=policy))
        if current != req.evidence_sha256:
            raise _refuse(
                "promotion.evidence_changed",
                requested=req.evidence_sha256[:12],
                current=current[:12],
            )
        if (
            req.action == HOLDOUT_ACTION
        ):  # OD-P1: no transition; the host evaluation consumes it once
            _holdout_target(session, st)
        else:
            if req.action == "mark_demo_eligible":
                _require_native(session, req.strategy_version_id)  # F2: re-checked at the decision
            grant = lifecycle.Grant(
                req.id, req.evidence_sha256, synthetic_seam=policy.synthetic_seam
            )
            event = lifecycle.transition_version(session, req.strategy_version_id, req.action, actor=actor,
                                                 reason=f"approval #{req.id}: {reason}", ip=ip, grant=grant)  # fmt: skip
            event_id = event.id
    version = session.get(FactoryStrategyVersion, req.strategy_version_id)
    assert version is not None
    audit_row = audit.append(
        session, action=AUDIT_APPROVED if decision == "approved" else AUDIT_REJECTED, target_type=AUDIT_TARGET,
        target_id=req.strategy_version_id,
        summary=f"approval #{req.id} {decision}: {version.strategy_id} {version.version_label} {req.action}",
        details={"request": req.id, "action": req.action, "decision": decision, "evidence_sha256": req.evidence_sha256,
                 "reason": reason, "self_approval": own, "policy": policy.record(), "lifecycle_event": event_id},
        actor=actor, ip=ip,
    )  # fmt: skip
    row = StrategyApprovalDecision(request_id=req.id, strategy_version_id=req.strategy_version_id, decision=decision,
                                   evidence_sha256=req.evidence_sha256, reason=reason, decided_by=actor,
                                   self_approval=own, policy=policy.record(), lifecycle_event_id=event_id,
                                   audit_event_id=audit_row.id, created_at=lifecycle._now())  # fmt: skip
    session.add(row)
    session.flush()
    return row


# --------------------------------------------------------------------------- views (read only)
def request_view(session: Session, req: StrategyApprovalRequest) -> dict[str, Any]:
    version = session.get(FactoryStrategyVersion, req.strategy_version_id)
    d = decision_of(session, req.id)
    return {
        "id": req.id, "version_id": req.strategy_version_id,
        "strategy_id": version.strategy_id if version else None, "version": version.version_label if version else None,
        "action": req.action, "from": req.from_state, "to": req.to_state, "reason": req.reason,
        "requested_by": req.requested_by, "requested_at": _iso(req.created_at), "evidence": req.evidence,
        "evidence_sha256": req.evidence_sha256, "policy": req.policy, "audit_event_id": req.audit_event_id,
        "status": "pending" if d is None else d.decision,
        "decision": None if d is None else {
            "id": d.id, "decision": d.decision, "reason": d.reason, "decided_by": d.decided_by,
            "decided_at": _iso(d.created_at), "self_approval": d.self_approval, "policy": d.policy,
            "lifecycle_event_id": d.lifecycle_event_id, "audit_event_id": d.audit_event_id},
    }  # fmt: skip


def approvals(
    session: Session, *, status: str = "all", version_id: str | None = None
) -> list[dict[str, Any]]:
    query = select(StrategyApprovalRequest).order_by(StrategyApprovalRequest.id.desc())
    if version_id is not None:
        query = query.where(StrategyApprovalRequest.strategy_version_id == version_id)
    out = [request_view(session, r) for r in session.scalars(query)]
    if status == "pending":
        return [r for r in out if r["status"] == "pending"]
    if status == "decided":
        return [r for r in out if r["status"] != "pending"]
    return out


def _step(key: str, status: str, code: str, **params: messages.Param) -> dict[str, Any]:
    text, ref = messages.coded(code, **params)
    return {"key": key, "status": status, "detail": text, "detail_msg": ref}


def _approval_step(session: Session, key: str, version_id: str, action: str) -> dict[str, Any]:
    reqs = list(session.scalars(select(StrategyApprovalRequest).where(
        StrategyApprovalRequest.strategy_version_id == version_id, StrategyApprovalRequest.action == action)
        .order_by(StrategyApprovalRequest.id)))  # fmt: skip
    if not reqs:
        return _step(key, "missing", "promotion.step_approval_none")
    last = reqs[-1]
    d = decision_of(session, last.id)
    if d is None:
        return _step(key, "pending", "promotion.step_approval_pending", request=last.id)
    if d.decision == "approved":
        return _step(key, "met", "promotion.step_approval_approved", request=last.id)
    return _step(key, "missing", "promotion.step_approval_rejected", request=last.id)


def _reached(st: lifecycle.VersionState, key: str, state: str) -> dict[str, Any]:
    if any(e.to_state == state for e in st.events):
        return _step(key, "met", "promotion.step_reached")
    return _step(key, "missing", "promotion.step_not_reached")


def _holdout_step(rows: list[StrategyHoldoutEvaluation]) -> dict[str, Any]:
    done = next((r for r in rows if r.kind == "completed"), None)
    if not rows:
        return _step("holdout", "missing", "promotion.step_holdout_unused")
    if done is None:
        return _step("holdout", "pending", "promotion.step_holdout_claimed")
    if done.outcome == "error":
        return _step("holdout", "failed", "promotion.step_holdout_error",
                     error=str((done.details or {}).get("error", "error")))  # fmt: skip
    if done.outcome != "validated":
        return _step("holdout", "failed", "promotion.step_holdout_failed")
    if done.synthetic:
        return _step("holdout", "blocked", "promotion.step_holdout_synthetic")
    return _step("holdout", "met", "promotion.step_holdout_validated")


def chain(session: Session, version_id: str, now: datetime | None = None) -> dict[str, Any]:
    """The gating chain of a version: every link with what is met and what is missing (read only)."""
    from maq_api.db.models import StrategyHoldoutDataset
    from maq_api.factory import holdout_dataset

    st = lifecycle.version_state(session, version_id)
    d = st.derived
    if d.state == "qualification_passed":
        qual = _step("qualification", "met", "promotion.step_qualification_met", row=d.passing_trial or 0,
                     campaign=d.campaign or "")  # fmt: skip
    elif d.state == lifecycle.FAILED:
        qual = {
            "key": "qualification",
            "status": "failed",
            "detail": messages.render(d.basis),
            "detail_msg": d.basis,
        }
    else:
        qual = _step("qualification", "missing", "promotion.step_qualification_missing")
    rows = _holdout_rows(session, version_id)
    progress = lifecycle.paper_progress(session, version_id, now, st.events)
    trades = progress["closed_trades"]
    paper = _step("paper_requirement", "met" if progress["met"] else ("pending" if progress["started_at"] else "missing"),
                  "promotion.step_paper_progress", weeks=progress["active_weeks"], min_weeks=progress["min_weeks"],
                  trades=str(trades) if trades is not None else "n/a", min_trades=progress["min_closed_trades"])  # fmt: skip
    decided = promotion_decisions.current()
    steps = [
        qual,
        *(
            [_approval_step(session, "approval_holdout", version_id, HOLDOUT_ACTION)]
            if decided.holdout_needs_approval
            else []
        ),
        _holdout_step(rows),
        _approval_step(session, "approval_paper", version_id, "mark_paper_eligible"),
        _reached(st, "qualified_paper_eligible", "qualified_paper_eligible"),
        _reached(st, "paper_active", "paper_active"),
        paper,
        _reached(st, "paper_completed", "paper_completed"),
        _approval_step(session, "approval_demo", version_id, "mark_demo_eligible"),
        _reached(st, "demo_eligible", "demo_eligible"),
        _step("execution", "locked", "promotion.step_execution_locked"),
    ]
    # a recorded FAIL dominates: nothing after it can be met any more
    if d.state == lifecycle.FAILED:
        for s in steps[1:-1]:
            if s["status"] != "met":
                s["status"] = "blocked"
    nxt = next((s["key"] for s in steps if s["status"] not in ("met", "locked")), None)
    claim = next((r for r in rows if r.kind == "claimed"), None)
    done = next((r for r in rows if r.kind == "completed"), None)
    latest = done or claim
    dataset_id = (latest.details or {}).get("dataset") if latest is not None else None
    dataset = session.get(StrategyHoldoutDataset, dataset_id) if dataset_id else None
    return {
        "version_id": version_id, "state": st.state, "steps": steps, "next": nxt,
        "holdout": {"status": "unused" if not rows else ("claimed" if done is None else (done.outcome or "error")),
                    "synthetic": bool(latest.synthetic) if latest is not None else None,
                    "claimed_at": _iso(claim.created_at) if claim else None,
                    "completed_at": _iso(done.created_at) if done else None,
                    "verdict": ((done.details or {}).get("metrics") or {}).get("verdict") if done else None,
                    "dataset": holdout_dataset.view(dataset) if dataset else None},
        "paper": progress, "locks": locks(), "policy": production_policy(session).record(),
        "decisions": decided.record(),
        "approvals": approvals(session, version_id=version_id),
    }  # fmt: skip
