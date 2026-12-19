"""Which EA assignment a broker deal or position belongs to (MT-2). Reads only; nothing is inferred.

A magic number alone does not say it: the number can be used again after an assignment was replaced or withdrawn, and an EA
keeps its old strategy until the next start reaches it. What ran is therefore read from the starts that were DELIVERED to the
terminal (``ea_events``), each naming its assignment:

* a run begins when the gateway accepted the start, and ends at the portfolio's next delivered start;
* a position belongs to the run in which it was OPENED: a later deal of it (its exit) keeps that owner;
* a stop, a revoke or an expiry ends the entries of a run, so nothing opened afterwards belongs to it;
* within ``MARGIN`` of a change, with an unknown opening time or with more than one candidate, the answer is "unknown".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import EaAssignment, EaEvent

#: the EA reads its files every few seconds, and the broker's clock and ours can differ by a moment
MARGIN: Final = timedelta(seconds=60)
ENDS_ENTRIES: Final = frozenset({"stop", "emergency_stop", "revoke"})


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Run:
    portfolio_id: str
    assignment_id: int
    strategy_version_id: str
    magic: int
    start: datetime
    end: datetime | None  # None: still the delivered one

    def as_dict(self) -> dict[str, Any]:
        return {"portfolio_id": self.portfolio_id, "strategy_version_id": self.strategy_version_id}


def runs(session: Session, terminal_id: str) -> list[Run]:
    """Every delivered run of this terminal whose assignment carries a magic number."""
    assignments = {a.id: a for a in session.scalars(select(EaAssignment).where(
        EaAssignment.terminal_id == terminal_id, EaAssignment.magic.is_not(None), EaAssignment.status == "active"))}  # fmt: skip
    if not assignments:
        return []
    out: list[Run] = []
    by_portfolio: dict[str, list[EaEvent]] = {}
    for event in session.scalars(select(EaEvent).where(
            EaEvent.kind == "control", EaEvent.outcome == "delivered",
            EaEvent.portfolio_id.in_({a.portfolio_id for a in assignments.values()})).order_by(EaEvent.id)):  # fmt: skip
        by_portfolio.setdefault(event.portfolio_id, []).append(event)
    for portfolio_id, events in by_portfolio.items():
        for n, event in enumerate(events):
            if event.action != "start" or event.assignment_id not in assignments:
                continue
            a, start = assignments[event.assignment_id], _aware(event.created_at)
            later = [_aware(e.created_at) for e in events[n + 1 :] if e.action == "start" or e.action in ENDS_ENTRIES]
            ends = [t for t in (later[0] if later else None, _aware(event.valid_until) if event.valid_until else None) if t]
            out.append(Run(portfolio_id, a.id, a.strategy_version_id, int(a.magic or 0), start, min(ends) if ends else None))
    return out


def owner(found: list[Run], magic: int, opened_at: datetime | None) -> tuple[Run | None, str | None]:
    """(the run a position with this magic opened in, None) or (None, why it stays unattributed)."""
    if magic == 0:
        return None, "magic 0: opened by hand or by a tool without a magic number"
    mine = [r for r in found if r.magic == magic]
    if not mine:
        return None, "no strategy with this magic was started on this terminal"
    if opened_at is None:
        return None, "the opening of this position is not known"
    at = _aware(opened_at)
    inside = [r for r in mine if r.start <= at and (r.end is None or at < r.end)]
    if len(inside) != 1:
        return None, "opened while no strategy with this magic was running" if not inside else "more than one strategy could own it"
    run = inside[0]
    near_end = run.end is not None and run.end - at < MARGIN
    others = any(r is not run and abs(at - r.start) < MARGIN for r in mine) or any(
        r is not run and r.end is not None and abs(at - r.end) < MARGIN for r in mine)  # fmt: skip
    if near_end or others:
        return None, "opened within a minute of a change of strategy"
    return run, None
