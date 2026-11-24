"""Strategy Factory Phase C: the candidate lifecycle (append-only events, allowed edges only).

A candidate's state is its latest lifecycle event. Every event happens at most once per candidate
(a partial unique index, migration 0011), so a repeated or concurrent transition can never be
recorded twice. Only the edges below exist; anything else is refused. No state grants trading
eligibility: promotion needs a passing backtest, a one-time hold-out, forward PAPER and an
operator approval (v03.6), none of which is an edge here.

    accepted ── registered ── evidence_checked ──(campaign frozen)── backtested | abandoned
    refused (terminal)
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryCandidate, FactoryCandidateEvent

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
