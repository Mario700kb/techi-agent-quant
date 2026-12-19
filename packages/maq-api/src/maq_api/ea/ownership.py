"""Which EA assignment a broker deal or position belongs to (MT-2). Reads only; nothing is inferred.

A magic number alone does not say it: the number can be used again after an assignment was replaced or withdrawn, and an EA
keeps its old strategy until the next start reaches it. What ran is therefore read from two records: the starts handed to the
terminal (``ea_events``), each naming its assignment, and the EA's own reports (``ea_status_snapshots``), which name the manifest
it really runs:

* a run begins when the EA first reports the started manifest. Between the start and that report, or without one (the EA refused
  it, or never read it), nobody knows which strategy trades;
* it ends at the portfolio's next start, also at one whose answer was lost: the file may have arrived;
* another start of the same assignment goes on with the run;
* a position belongs to the run in which it was OPENED: a later deal of it (its exit) keeps that owner;
* a stop, a revoke or an expiry ends the entries of a run, so nothing opened afterwards belongs to it;
* within ``MARGIN`` of another strategy's run with the same magic number, with an unknown opening time or with more than one
  candidate, the answer is "unknown".
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import EaAssignment, EaEvent, EaStatusSnapshot

#: the broker's clock and ours can differ by a moment, and the EA reads its files every few seconds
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
    certain: bool = True  # False: started, but the EA did not (yet) report it

    def as_dict(self) -> dict[str, Any]:
        return {"portfolio_id": self.portfolio_id, "strategy_version_id": self.strategy_version_id}


def _refused(event: EaEvent) -> bool:
    """A failed start that certainly wrote nothing. Every other failure (no answer, a server error) may have reached the EA."""
    facts = event.details or {}
    status = facts.get("gateway_status")
    return facts.get("gateway_error") == "gateway_not_configured" or (isinstance(status, int) and 400 <= status < 500)


def _later(a: datetime | None, b: datetime | None) -> datetime | None:
    return None if a is None or b is None else max(a, b)


def _first_reports(session: Session, portfolios: set[str]) -> dict[tuple[str, int], datetime]:
    """When the EA first reported each manifest number as the one it runs."""
    seq = EaStatusSnapshot.body["manifest"]["seq"].as_integer()
    rows = session.execute(select(EaStatusSnapshot.portfolio_id, seq, func.min(EaStatusSnapshot.received_at)).where(
        EaStatusSnapshot.portfolio_id.in_(portfolios)).group_by(EaStatusSnapshot.portfolio_id, seq))  # fmt: skip
    return {(pid, int(n)): _aware(at) for pid, n, at in rows if n is not None}


def runs(session: Session, terminal_id: str) -> list[Run]:
    """Every run of this terminal whose assignment carries a magic number."""
    assignments = {a.id: a for a in session.scalars(select(EaAssignment).where(
        EaAssignment.terminal_id == terminal_id, EaAssignment.magic.is_not(None), EaAssignment.status == "active"))}  # fmt: skip
    if not assignments:
        return []
    portfolios = {a.portfolio_id for a in assignments.values()}
    by_portfolio: dict[str, list[EaEvent]] = {}
    for event in session.scalars(select(EaEvent).where(
            EaEvent.kind == "control", EaEvent.outcome.in_(("delivered", "failed")), EaEvent.portfolio_id.in_(portfolios))
            .order_by(EaEvent.id)):  # fmt: skip
        by_portfolio.setdefault(event.portfolio_id, []).append(event)
    reports = _first_reports(session, portfolios)
    return [r for events in by_portfolio.values() for r in _portfolio_runs(events, assignments, reports)]


def _portfolio_runs(events: list[EaEvent], assignments: dict[int, EaAssignment], reports: dict[tuple[str, int], datetime]) -> list[Run]:
    done: list[Run] = []
    now: list[Run] = []  # the latest start: its unconfirmed part, then its confirmed one

    def close(at: datetime) -> None:
        done.extend(replace(r, end=at if r.end is None else min(r.end, at)) for r in now)
        now.clear()

    for event in events:
        at, delivered = _aware(event.created_at), event.outcome == "delivered"
        if delivered and event.action in ENDS_ENTRIES:
            close(at)
        if event.action != "start" or (not delivered and _refused(event)):
            continue
        a = assignments.get(event.assignment_id or 0)
        until = _aware(event.valid_until) if event.valid_until else None
        last = now[-1] if now else None
        if a is not None and last is not None and last.certain and last.assignment_id == a.id and (last.end is None or last.end > at):
            now[-1] = replace(last, end=_later(last.end, until))  # the same strategy either way
            continue
        close(at)
        if a is None:
            continue
        run = Run(event.portfolio_id, a.id, a.strategy_version_id, int(a.magic or 0), at, until, certain=False)
        seen = reports.get((event.portfolio_id, event.seq)) if delivered and event.seq is not None else None
        if seen is None:
            now.append(run)
        else:
            begin = max(at, seen)
            now.extend((replace(run, end=begin), replace(run, start=begin, certain=True)))
    done.extend(now)
    return [r for r in done if r.end is None or r.end > r.start]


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
    if not run.certain:
        return None, "the EA had not reported this strategy as running"
    others = [r for r in mine if r.assignment_id != run.assignment_id]
    if any(abs(at - edge) < MARGIN for r in others for edge in (r.start, r.end) if edge is not None):
        return None, "opened within a minute of a change of strategy"
    return run, None
