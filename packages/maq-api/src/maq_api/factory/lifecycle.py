"""Strategy Factory lifecycles: the candidate lifecycle (Phase C) and the strategy VERSION lifecycle
(v03.5.0, second half of this module).

Phase C, the candidate lifecycle (append-only events, allowed edges only).

A candidate's state is its latest lifecycle event. Every event happens at most once per candidate
(a partial unique index, migration 0011), so a repeated or concurrent transition can never be
recorded twice. Only the edges below exist; anything else is refused. No state grants trading
eligibility: promotion needs a passing backtest, a one-time hold-out, forward PAPER and an
operator approval (v03.6), none of which is an edge here.

    accepted ── registered ── evidence_checked ──(campaign frozen)── backtested | abandoned
    refused (terminal)
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import (
    APPROVAL_ACTIONS,
    LIFECYCLE_STATES,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryStrategyVersion,
    FactoryTrial,
    StrategyAssignment,
    StrategyDraft,
    StrategyHoldoutEvaluation,
    StrategyLifecycleEvent,
)
from maq_api.factory.reads import Reads

EDGES: dict[str | None, tuple[str, ...]] = {
    None: ("accepted", "refused"),
    "accepted": ("registered",),
    "registered": ("evidence_checked",),
    "evidence_checked": ("backtested", "abandoned"),  # Phase D, only after the campaign freeze
    "refused": (),
    "backtested": (),
    "abandoned": (),
}
AFTER_FREEZE = {"backtested", "abandoned"}
BEFORE_FREEZE = {"accepted", "refused", "registered", "evidence_checked"}


class LifecycleError(ValueError):
    pass


def events(session: Session, candidate_id: int) -> list[FactoryCandidateEvent]:
    return list(session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.candidate_id == candidate_id).order_by(FactoryCandidateEvent.id)))  # fmt: skip


def state(session: Session, candidate_id: int) -> str | None:
    found = events(session, candidate_id)
    return found[-1].event if found else None


def frozen(session: Session, campaign_id: int) -> bool:
    return session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == campaign_id, FactoryCandidateEvent.candidate_id.is_(None),
        FactoryCandidateEvent.event == "frozen")).first() is not None  # fmt: skip


def transition(session: Session, candidate: FactoryCandidate, event: str, actor: str | None,
               details: dict[str, Any] | None = None) -> FactoryCandidateEvent:  # fmt: skip
    """Record ``event`` if it is an allowed edge from the candidate's current state."""
    current = state(session, candidate.id)
    if event not in EDGES.get(current, ()):
        raise LifecycleError(
            f"candidate {candidate.id}: {current or 'new'} -> {event} is not an allowed transition"
        )
    is_frozen = frozen(session, candidate.campaign_id)
    if event in BEFORE_FREEZE and is_frozen:
        raise LifecycleError(f"candidate {candidate.id}: the campaign is frozen ({event} refused)")
    if event in AFTER_FREEZE and not is_frozen:
        raise LifecycleError(f"candidate {candidate.id}: {event} needs a frozen campaign")
    row = FactoryCandidateEvent(campaign_id=candidate.campaign_id, candidate_id=candidate.id, event=event,
                                actor=actor, details=details or {})  # fmt: skip
    try:
        with session.begin_nested():  # a concurrent identical transition hits the unique index
            session.add(row)
            session.flush()
    except IntegrityError:
        raise LifecycleError(f"candidate {candidate.id}: {event} is already recorded") from None
    return row


def summary(session: Session, campaign_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in session.scalars(
        select(FactoryCandidate).where(FactoryCandidate.campaign_id == campaign_id)
    ):
        key = state(session, c.id) or "new"
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


# ===================================================================================================
# v03.5.0: the strategy VERSION lifecycle (migration 0015_strategy_lifecycle)
# ===================================================================================================
# A registered version's state has two sources, never mixed up:
#
# * EVIDENCE (derived at read time, never stored, never rewritten): ``registered`` (no backtest),
#   ``backtested`` (a backtest without a FAIL and without a campaign PASS: INCONCLUSIVE, or a PASS that is
#   not a recorded campaign result), ``qualification_failed`` (any recorded backtest FAIL) and
#   ``qualification_passed`` (a backtest PASS that its campaign's recorded ``results`` lists as PASS).
# * OPERATOR transitions (``strategy_lifecycle_events``, append-only, hash-chained, each linked to a
#   ``config_audit_events`` event): hold-out request, PAPER stages, demo eligibility, disable, archive...
#
# The effective state is the latest recorded transition; a recorded evidence state follows the evidence,
# and a recorded FAIL dominates every non-terminal state (a failed strategy can never be promoted). Only
# the edges in ``ACTIONS`` exist. The hold-out result (``holdout_validated`` / ``qualification_failed``)
# is written ONLY by ``factory.holdout`` (``via="holdout"``), never by an operator action. A state never
# trades by itself: the execution locks of ``maq_core.safety`` and the router guards stay as they are.
STATES: Final = LIFECYCLE_STATES
EVIDENCE_STATES: Final = ("registered", "backtested", "qualification_passed")  # follow the evidence
FAILED: Final = "qualification_failed"
RUNTIME_STATES: Final = ("experimental_paper", "paper_active")  # a strategy that may be running
TERMINAL_FOR_PROMOTION: Final = (FAILED, "disabled", "archived")
#: D-E2 / ADR-0020: the official forward Qualified PAPER before demo eligibility.
PAPER_MIN_WEEKS: Final = 8
PAPER_MIN_CLOSED_TRADES: Final = 100
QUALIFIED_PAPER_PORTFOLIO: Final = "qualified_paper"
AUDIT_ACTION: Final = "factory.lifecycle_transition"
AUDIT_REFUSED: Final = "factory.lifecycle_refused"
AUDIT_TARGET: Final = "strategy_version"
HOLDOUT_VIA: Final = "holdout"

#: action -> target state (None: computed: the state before ``disable`` / ``archive``)
ACTIONS: Final[dict[str, str | None]] = {
    "request_holdout": "holdout_pending",
    "start_experimental_paper": "experimental_paper",
    "mark_paper_eligible": "qualified_paper_eligible",
    "start_paper": "paper_active",
    "pause_paper": "paper_paused",
    "resume_paper": "paper_active",
    "complete_paper": "paper_completed",
    "mark_demo_eligible": "demo_eligible",
    "disable": "disabled",
    "enable": None,
    "archive": "archived",
    "restore": None,
}
#: state -> the operator actions that exist from it (anything else is refused)
EDGES_FROM: Final[dict[str, tuple[str, ...]]] = {
    "draft": (),
    "registered": ("start_experimental_paper", "disable", "archive"),
    "backtested": ("start_experimental_paper", "disable", "archive"),
    "qualification_failed": ("disable", "archive"),
    "qualification_passed": ("request_holdout", "start_experimental_paper", "disable", "archive"),
    "holdout_pending": ("disable", "archive"),
    "holdout_validated": ("mark_paper_eligible", "disable", "archive"),
    "experimental_paper": ("disable",),
    "qualified_paper_eligible": ("start_paper", "disable", "archive"),
    "paper_active": ("pause_paper", "complete_paper", "disable"),
    "paper_paused": ("resume_paper", "complete_paper", "disable", "archive"),
    "paper_completed": ("mark_demo_eligible", "disable", "archive"),
    "demo_eligible": ("disable", "archive"),
    "disabled": ("enable", "archive"),
    "archived": ("restore",),
}
#: the only transitions the hold-out service may record (never an operator action)
HOLDOUT_EDGES: Final[dict[str, tuple[str, ...]]] = {
    "qualification_passed": ("holdout_pending",),
    "holdout_pending": ("holdout_validated", FAILED),
}
#: re-enabling never resumes a running state by itself
ENABLE_MAP: Final[dict[str, str]] = {"paper_active": "paper_paused"}
#: v03.5.1: these two transitions exist only through an APPROVED operator approval
#: (``factory.promotion``: request -> decision, reauth, evidence hash); a plain operator action is refused.
PROMOTION_ACTIONS: Final = ("mark_paper_eligible", "mark_demo_eligible")
assert set(PROMOTION_ACTIONS) <= set(APPROVAL_ACTIONS)
PROMOTION_VIA: Final = "approval"


@dataclass(frozen=True)
class Grant:
    """An approved operator approval, built only by ``factory.promotion.decide`` while it records the decision.

    ``synthetic_seam`` is True only under the TEST-ONLY promotion policy (the test-only seam of ``factory.promotion``):
    it lets a synthetic hold-out outcome stand in for a real one so the whole lifecycle can be exercised with
    isolated synthetic fixtures. No production path (route, CLI, job) builds a grant with it."""

    request_id: int
    evidence_sha256: str
    synthetic_seam: bool = False


def _now() -> datetime:
    """The lifecycle clock (one place, so a test can move it)."""
    return datetime.now(UTC)


class VersionLifecycleError(LifecycleError):
    """A refused version transition; ``message`` is the coded reason (server message codes)."""

    def __init__(self, code: str, message: messages.MessageRef, status: int = 409) -> None:
        super().__init__(messages.render(message))
        self.code, self.message, self.status = code, message, status


class UnknownVersionError(LookupError):
    pass


def _refuse(code: str, status: int = 409, **params: messages.Param) -> VersionLifecycleError:
    return VersionLifecycleError(
        code.removeprefix("lifecycle."), messages.ref(code, **params), status
    )


# --------------------------------------------------------------------------- derivation (evidence)
@dataclass(frozen=True)
class Derived:
    state: str
    basis: messages.MessageRef
    trial_rows: tuple[int, ...] = ()
    passing_trial: int | None = None
    campaign: str | None = None
    results_event: int | None = None


def _backtests(session: Session, version_id: str, reads: Reads | None = None) -> list[FactoryTrial]:
    from maq_api.factory import evidence

    if reads is not None:
        return [t for t in reads.trials_of.get(version_id, []) if t.kind == evidence.BACKTEST_KIND]
    return list(session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == version_id, FactoryTrial.kind == evidence.BACKTEST_KIND
    ).order_by(FactoryTrial.id)))  # fmt: skip


def campaign_pass(session: Session, trial: FactoryTrial) -> tuple[str, int] | None:
    """(campaign, results event id) when ``trial`` is a PASS that its campaign's recorded ``results``
    lists as PASS (the only source of ``qualification_passed``); else None."""
    from maq_api.db.models import FactoryCampaign

    name = (trial.settings or {}).get("campaign")
    if trial.verdict != "PASS" or not name:
        return None
    camp = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == name)).first()
    if camp is None:
        return None
    ev = session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == camp.id, FactoryCandidateEvent.candidate_id.is_(None),
        FactoryCandidateEvent.event == "results")).first()  # fmt: skip
    if ev is None:
        return None
    for item in (ev.details or {}).get("results", []):
        if item.get("trial_row") == trial.id and item.get("verdict") == "PASS":
            return str(name), ev.id
    return None


def derive(session: Session, version_id: str, reads: Reads | None = None) -> Derived:
    """The evidence state of a registered version (read only; nothing is stored)."""
    trials = _backtests(session, version_id, reads)
    rows = tuple(t.id for t in trials)
    if not trials:
        return Derived("registered", messages.ref("lifecycle.basis_registered"))
    failed = [t.id for t in trials if t.verdict == "FAIL"]
    if failed:
        return Derived(FAILED, messages.ref("lifecycle.basis_failed",
                                            rows=", ".join(f"#{r}" for r in failed)), rows)  # fmt: skip
    for t in reversed(trials):
        found = campaign_pass(session, t)
        if found is not None:
            return Derived("qualification_passed",
                           messages.ref("lifecycle.basis_passed", row=t.id, campaign=found[0],
                                        event=found[1]),
                           rows, t.id, found[0], found[1])  # fmt: skip
    verdicts = ", ".join(f"#{t.id} {t.verdict}" for t in trials)
    return Derived("backtested", messages.ref("lifecycle.basis_backtested", trials=verdicts), rows)


# --------------------------------------------------------------------------- recorded transitions
def version_events(session: Session, version_id: str) -> list[StrategyLifecycleEvent]:
    return list(session.scalars(select(StrategyLifecycleEvent).where(
        StrategyLifecycleEvent.strategy_version_id == version_id).order_by(StrategyLifecycleEvent.id)))  # fmt: skip


@dataclass
class VersionState:
    version_id: str
    state: str
    source: str  # "evidence" | "recorded"
    derived: Derived
    events: list[StrategyLifecycleEvent] = field(default_factory=list)


def _effective(derived: Derived, events: list[StrategyLifecycleEvent]) -> tuple[str, str]:
    if not events:
        return derived.state, "evidence"
    state = events[-1].to_state
    source = "recorded"
    if state in EVIDENCE_STATES:
        state, source = derived.state, "evidence"
    if derived.state == FAILED and state not in TERMINAL_FOR_PROMOTION:
        state, source = FAILED, "evidence"  # a recorded FAIL dominates: never promoted further
    return state, source


def version_state(session: Session, version_id: str, reads: Reads | None = None) -> VersionState:
    if session.get(FactoryStrategyVersion, version_id) is None:
        raise UnknownVersionError(version_id)
    derived = derive(session, version_id, reads)
    events = list(reads.events_of.get(version_id, [])) if reads is not None else version_events(session, version_id)
    state, source = _effective(derived, events)
    return VersionState(version_id, state, source, derived, events)


_BOUND: dict[str, Any] = {}


def bind_database(database: Any) -> None:
    """The API's ``Database``, so ``lifecycle_state(version_id)`` works without a session."""
    _BOUND["database"] = database


def lifecycle_state(version_id: str, session: Session | None = None) -> str:
    """The lifecycle state of a registered version or a research draft (interface for the EA bridge).

    Fail closed: an unknown id raises ``UnknownVersionError``; only ``RUNTIME_STATES`` may run."""
    if session is None:
        database = _BOUND.get("database")
        if database is None:
            raise RuntimeError("lifecycle_state needs a session or lifecycle.bind_database()")
        with database.session() as own:
            return lifecycle_state(version_id, own)
    if session.get(FactoryStrategyVersion, version_id) is None:
        if session.get(StrategyDraft, version_id) is not None:
            return "draft"
        raise UnknownVersionError(version_id)
    return version_state(session, version_id).state


# --------------------------------------------------------------------------- bridge interfaces
AssignmentProvider = Callable[[Session, str], list[dict[str, Any]]]
TradeCounter = Callable[[Session, str, datetime], int | None]
_ASSIGNMENT_PROVIDERS: list[AssignmentProvider] = []
_TRADE_COUNTERS: list[TradeCounter] = []


def register_assignment_provider(provider: AssignmentProvider) -> None:
    """The EA bridge registers a function returning a version's ACTIVE runtime assignments."""
    if provider not in _ASSIGNMENT_PROVIDERS:
        _ASSIGNMENT_PROVIDERS.append(provider)


def register_trade_counter(counter: TradeCounter) -> None:
    """The EA bridge may register the closed-trade count of a version's qualified_paper portfolio
    since a time (None = not available). Without one the count is not available (requirement not met)."""
    if counter not in _TRADE_COUNTERS:
        _TRADE_COUNTERS.append(counter)


def _router_assignments(session: Session, version_id: str) -> list[dict[str, Any]]:
    latest: dict[str, StrategyAssignment] = {}
    for row in session.scalars(select(StrategyAssignment).where(
            StrategyAssignment.strategy_version_id == version_id).order_by(StrategyAssignment.id)):  # fmt: skip
        latest[row.gateway_id] = row
    return [{"source": "strategy_router", "gateway_id": g, "mode": r.mode, "id": r.id}
            for g, r in latest.items() if r.mode != "disabled"]  # fmt: skip


def active_assignments(session: Session, version_id: str) -> list[dict[str, Any]]:
    """Every active runtime assignment of a version: the router's latest non-disabled row per gateway
    plus whatever the registered bridge providers return (none registered: none)."""
    out = _router_assignments(session, version_id)
    for provider in _ASSIGNMENT_PROVIDERS:
        out += list(provider(session, version_id))
    return out


def paper_progress(session: Session, version_id: str, now: datetime | None = None,
                   events: list[StrategyLifecycleEvent] | None = None) -> dict[str, Any]:  # fmt: skip
    """The official forward Qualified PAPER requirement: >= 8 weeks IN ``paper_active`` (paused time
    excluded) AND >= 100 closed trades of the version's qualified_paper portfolio since it started."""
    now = now or _now()
    events = version_events(session, version_id) if events is None else events
    active = timedelta(0)
    started: datetime | None = None
    run_from: datetime | None = None
    for e in events:
        if e.to_state == "paper_active":
            started = started or e.created_at
            run_from = run_from or e.created_at
        elif run_from is not None:
            active += e.created_at - run_from
            run_from = None
    if run_from is not None:
        active += now - run_from
    trades: int | None = None
    source = "not_started"
    if started is not None:
        for counter in _TRADE_COUNTERS:
            trades = counter(session, version_id, started)
            if trades is not None:
                source = "bridge"
                break
        if trades is None:
            source = "no_trade_counter"  # the EA bridge registers one at app start (fail closed)
    weeks = active.total_seconds() / (7 * 86400)
    met = (
        started is not None
        and weeks >= PAPER_MIN_WEEKS
        and (trades or 0) >= PAPER_MIN_CLOSED_TRADES
    )
    return {"started_at": started.isoformat() if started else None, "active_weeks": round(weeks, 3),
            "closed_trades": trades, "trades_source": source, "min_weeks": PAPER_MIN_WEEKS,
            "min_closed_trades": PAPER_MIN_CLOSED_TRADES, "met": met}  # fmt: skip


# --------------------------------------------------------------------------- the transition check
def _holdout_completed(session: Session, version_id: str) -> StrategyHoldoutEvaluation | None:
    return session.scalars(select(StrategyHoldoutEvaluation).where(
        StrategyHoldoutEvaluation.strategy_version_id == version_id,
        StrategyHoldoutEvaluation.kind == "completed")).first()  # fmt: skip


def _prior(events: list[StrategyLifecycleEvent], to_state: str) -> str | None:
    """The state the latest transition INTO ``to_state`` came from."""
    for e in reversed(events):
        if e.to_state == to_state:
            return e.from_state
    return None


def target_of(session: Session, st: VersionState, action: str) -> str:
    """The state ``action`` leads to from ``st`` (refused when the action does not exist from it)."""
    if action not in ACTIONS:
        raise _refuse("lifecycle.unknown_action", 422, action=action)
    if action not in EDGES_FROM.get(st.state, ()):
        raise _refuse("lifecycle.not_allowed", action=action, state=st.state)
    fixed = ACTIONS[action]
    if fixed is not None:
        return fixed
    before = _prior(st.events, "disabled" if action == "enable" else "archived")
    if before is None:
        raise _refuse("lifecycle.no_prior_state", action=action)
    if action == "enable":
        before = ENABLE_MAP.get(before, before)
        if before == "experimental_paper":
            before = st.derived.state  # a stopped experiment returns to its evidence state
    if before in EVIDENCE_STATES or (
        st.derived.state == FAILED and before not in ("disabled", "archived")
    ):
        before = st.derived.state  # the evidence decides; a failed version comes back as failed
    return before


def holdout_accepted(done: StrategyHoldoutEvaluation | None, *, synthetic_ok: bool = False) -> bool:
    """A completed hold-out evaluation that validated the version (a synthetic one only under the test seam)."""
    return done is not None and done.outcome == "validated" and (not done.synthetic or synthetic_ok)


def check(session: Session, st: VersionState, action: str, *, grant: Grant | None = None,
          preview: bool = False) -> str:  # fmt: skip
    """Every guard of ``action``; returns the target state or raises ``VersionLifecycleError``.

    ``preview`` (the actions list only) checks everything except the approval of a ``PROMOTION_ACTIONS``
    transition; a recorded transition needs the ``grant`` of an approved approval (``factory.promotion``)."""
    to = target_of(session, st, action)
    failed = st.derived.state == FAILED
    if failed and to not in TERMINAL_FOR_PROMOTION and to != FAILED:
        raise _refuse("lifecycle.failed_never_promoted", basis=st.derived.basis)
    if action == "request_holdout":
        if st.derived.state != "qualification_passed" or st.derived.passing_trial is None:
            raise _refuse("lifecycle.needs_campaign_pass")
        if session.scalars(select(StrategyHoldoutEvaluation).where(
                StrategyHoldoutEvaluation.strategy_version_id == st.version_id)).first() is not None:  # fmt: skip
            raise _refuse("lifecycle.holdout_already_used")
    synthetic_ok = grant is not None and grant.synthetic_seam
    # a promotion checks the whole chain again: the qualification PASS and a validated hold-out
    if action in PROMOTION_ACTIONS:
        if st.derived.state != "qualification_passed" or st.derived.passing_trial is None:
            raise _refuse("lifecycle.needs_campaign_pass")
        if not holdout_accepted(
            _holdout_completed(session, st.version_id), synthetic_ok=synthetic_ok
        ):
            raise _refuse("lifecycle.needs_holdout_validated")
    if action in ("complete_paper", "mark_demo_eligible"):
        progress = paper_progress(session, st.version_id, events=st.events)
        if not progress["met"]:
            raise _refuse("lifecycle.paper_requirement", weeks=progress["active_weeks"],
                          min_weeks=PAPER_MIN_WEEKS, trades=str(progress["closed_trades"] if progress["closed_trades"] is not None else "n/a"),
                          min_trades=PAPER_MIN_CLOSED_TRADES)  # fmt: skip
    # F2: native acceptance (derived on read; missing = unavailable, never inferred)
    if action == "mark_demo_eligible":
        from maq_api.research import native

        found = native.accepted(session, st.version_id)
        if found["accepted"] is not True:
            raise VersionLifecycleError("native_acceptance_missing", messages.ref(
                "promotion.native_acceptance_missing", acceptance=str(found["status"]),
                reason=str(found["reason"] or "none")))  # fmt: skip
    if action == "archive":
        active = active_assignments(session, st.version_id)
        if active:
            raise _refuse("lifecycle.active_assignment", count=len(active))
    if action in PROMOTION_ACTIONS and grant is None and not preview:
        raise _refuse("lifecycle.needs_approval", action=action)
    return to  # a state is a record: running anything stays behind the execution locks


@dataclass(frozen=True)
class ActionView:
    action: str
    to: str | None
    allowed: bool
    blocked: str | None
    blocked_msg: messages.MessageRef | None
    approval: bool = False  # v03.5.1: recorded only through an approved operator approval (``allowed``: may be requested)


def actions(session: Session, st: VersionState) -> list[ActionView]:
    """Every operator action from the current state with whether it is allowed and why not. For a
    ``PROMOTION_ACTIONS`` transition ``allowed`` means "an approval may be requested" (``approval: true``)."""
    out = []
    for action in EDGES_FROM.get(st.state, ()):
        approval = action in PROMOTION_ACTIONS
        try:
            to = check(session, st, action, preview=True)
            out.append(ActionView(action, to, True, None, None, approval))
        except VersionLifecycleError as error:
            out.append(
                ActionView(action, ACTIONS.get(action), False, str(error), error.message, approval)
            )
    return out


# --------------------------------------------------------------------------- recording (append-only)
def _event_hash(prev: str | None, row: StrategyLifecycleEvent) -> str:
    from maq_api.factory import evidence

    body = json.dumps({"prev": prev, "version": row.strategy_version_id, "action": row.action,
                       "from": row.from_state, "to": row.to_state, "reason": row.reason, "actor": row.actor,
                       "audit_event_id": row.audit_event_id, "details": row.details,
                       "created_at": evidence._iso(row.created_at)},
                      sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
    return hashlib.sha256(body.encode()).hexdigest()


def verify_lifecycle_chain(session: Session) -> dict[str, Any]:
    rows = list(session.scalars(select(StrategyLifecycleEvent).order_by(StrategyLifecycleEvent.id)))
    prev: str | None = None
    for row in rows:
        if row.prev_hash != prev or _event_hash(prev, row) != row.row_hash:
            return {"rows": len(rows), "ok": False, "first_bad": row.id, "head": None}
        prev = row.row_hash
    return {"rows": len(rows), "ok": True, "first_bad": None, "head": prev}


def _lock(session: Session) -> None:
    from maq_api.security import audit

    audit.lock_chain(session)  # PostgreSQL: serialises read-decide-append with the audit chain


def _append(session: Session, version: FactoryStrategyVersion, *, action: str, from_state: str,
            to_state: str, reason: str, actor: str | None, ip: str | None,
            details: dict[str, Any]) -> StrategyLifecycleEvent:  # fmt: skip
    from maq_api.factory import evidence
    from maq_api.security import audit

    details = evidence.canonical(details)
    audit_row = audit.append(
        session, action=AUDIT_ACTION, target_type=AUDIT_TARGET, target_id=version.id,
        summary=f"lifecycle: {version.strategy_id} {version.version_label} {from_state} -> {to_state} ({action})",
        details={"action": action, "from": from_state, "to": to_state, "reason": reason, **details},
        actor=actor, ip=ip,
    )  # fmt: skip
    last = session.scalars(
        select(StrategyLifecycleEvent).order_by(StrategyLifecycleEvent.id.desc()).limit(1)
    ).first()
    prev = last.row_hash if last else None
    row = StrategyLifecycleEvent(strategy_version_id=version.id, action=action, from_state=from_state,
                                 to_state=to_state, reason=reason, actor=actor, audit_event_id=audit_row.id,
                                 details=details, created_at=_now(), prev_hash=prev)  # fmt: skip
    row.row_hash = _event_hash(prev, row)
    session.add(row)
    session.flush()
    return row


def transition_version(session: Session, version_id: str, action: str, *, actor: str | None,
                       reason: str, ip: str | None = None, grant: Grant | None = None) -> StrategyLifecycleEvent:  # fmt: skip
    """Record one OPERATOR action if every guard passes (call inside one transaction). A
    ``PROMOTION_ACTIONS`` transition needs the ``grant`` of an approved approval (``factory.promotion``)."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise _refuse("lifecycle.reason_required", 422)
    _lock(session)
    st = version_state(session, version_id)
    to = check(session, st, action, grant=grant)
    version = session.get(FactoryStrategyVersion, version_id)
    assert version is not None
    details: dict[str, Any] = {"via": PROMOTION_VIA if grant is not None else "operator", "source": st.source,
                               "derived": {"state": st.derived.state, "basis": messages.render(st.derived.basis),
                                           "trial_rows": list(st.derived.trial_rows),
                                           "campaign": st.derived.campaign,
                                           "results_event": st.derived.results_event}}  # fmt: skip
    if action in ("complete_paper", "mark_demo_eligible"):
        details["paper_progress"] = paper_progress(session, version_id, events=st.events)
    if grant is not None:
        details["approval"] = {"request": grant.request_id, "evidence_sha256": grant.evidence_sha256,
                               "synthetic_seam": grant.synthetic_seam}  # fmt: skip
    return _append(session, version, action=action, from_state=st.state, to_state=to, reason=reason,
                   actor=actor, ip=ip, details=details)  # fmt: skip


def record_holdout_transition(session: Session, version_id: str, to_state: str, *, actor: str | None,
                              reason: str, details: dict[str, Any], _via: str) -> StrategyLifecycleEvent:  # fmt: skip
    """Only ``factory.holdout`` calls this (``_via=HOLDOUT_VIA``): its own edges, never an operator's."""
    if _via != HOLDOUT_VIA:
        raise _refuse("lifecycle.holdout_only")
    st = version_state(session, version_id)
    if to_state not in HOLDOUT_EDGES.get(st.state, ()):
        raise _refuse("lifecycle.not_allowed", action=f"holdout:{to_state}", state=st.state)
    if to_state != FAILED and st.derived.state != "qualification_passed":
        raise _refuse("lifecycle.needs_campaign_pass")
    version = session.get(FactoryStrategyVersion, version_id)
    assert version is not None
    return _append(session, version, action=f"holdout_{to_state}"[:32], from_state=st.state,
                   to_state=to_state, reason=reason, actor=actor, ip=None,
                   details={"via": HOLDOUT_VIA, **details})  # fmt: skip


def view(session: Session, version_id: str, now: datetime | None = None) -> dict[str, Any]:
    """The lifecycle panel of one version (read only)."""
    st = version_state(session, version_id)
    holdout = session.scalars(select(StrategyHoldoutEvaluation).where(
        StrategyHoldoutEvaluation.strategy_version_id == version_id).order_by(StrategyHoldoutEvaluation.id)).all()  # fmt: skip
    return {
        "version_id": version_id, "state": st.state, "source": st.source,
        "derived": {"state": st.derived.state, "basis": messages.render(st.derived.basis),
                    "basis_msg": st.derived.basis, "trial_rows": list(st.derived.trial_rows),
                    "passing_trial": st.derived.passing_trial, "campaign": st.derived.campaign,
                    "results_event": st.derived.results_event},
        "actions": [{"action": a.action, "to": a.to, "allowed": a.allowed, "blocked": a.blocked,
                     "blocked_msg": a.blocked_msg, "approval": a.approval} for a in actions(session, st)],
        "events": [{"id": e.id, "action": e.action, "from": e.from_state, "to": e.to_state, "reason": e.reason,
                    "actor": e.actor, "audit_event_id": e.audit_event_id, "at": e.created_at.isoformat(),
                    "row_hash": e.row_hash} for e in st.events],
        "holdout": [{"kind": h.kind, "outcome": h.outcome, "synthetic": h.synthetic,
                     "at": h.created_at.isoformat()} for h in holdout],
        "paper": paper_progress(session, version_id, now, st.events),
        "assignments": active_assignments(session, version_id),
        "runtime": st.state in RUNTIME_STATES,
    }  # fmt: skip
