"""Which EA assignment a broker deal or position belongs to (MT-2). Reads only; nothing is inferred.

A magic number alone does not say it: the number can be used again after an assignment was replaced or withdrawn, and an EA
keeps its old strategy until the next start reaches it. What ran is therefore read from two records: the starts handed to the
terminal (``ea_events``), each naming its assignment, and the EA's own reports (``ea_status_snapshots``), which name the manifest
it really runs:

* a run begins when the EA first reports the started manifest (by its unique id) as the one it runs. Between the start and that
  report, or without one (the EA refused it, or never read it), nobody knows which strategy trades;
* it ends at the portfolio's next start, also at one whose answer was lost: the file may have arrived. It ends as well when the EA
  reports a manifest that no start here explains;
* another start of the same assignment goes on with the run;
* a position belongs to the run in which it was OPENED: a later deal of it (its exit) keeps that owner;
* a stop, a revoke or an expiry ends the entries of a run, so nothing opened afterwards belongs to it;
* within ``MARGIN`` of another strategy's run with the same magic number, with an unknown opening time or with more than one
  candidate, the answer is "unknown".
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import accumulate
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


def _first_reports(session: Session, portfolios: set[str]) -> dict[str, dict[str, datetime]]:
    """Per portfolio: when the EA first reported each manifest as the one it runs. A refused manifest never ran. The id is compared as
    text: the number can repeat (a lost gateway state), and a malformed report must never stop the reader."""
    manifest = EaStatusSnapshot.body["manifest"]["manifest_id"].as_string()
    refusal = EaStatusSnapshot.body["manifest"]["refusal"].as_string()
    rows = session.execute(select(EaStatusSnapshot.portfolio_id, manifest, func.min(EaStatusSnapshot.received_at)).where(
        EaStatusSnapshot.portfolio_id.in_(portfolios), EaStatusSnapshot.state != "refused", func.coalesce(refusal, "") == "")
        .group_by(EaStatusSnapshot.portfolio_id, manifest))  # fmt: skip
    out: dict[str, dict[str, datetime]] = {}
    for portfolio_id, name, at in rows:
        if name:
            out.setdefault(portfolio_id, {})[str(name)] = _aware(at)
    return out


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
    return [r for pid, events in by_portfolio.items() for r in _portfolio_runs(events, assignments, reports.get(pid, {}))]


def _portfolio_runs(events: list[EaEvent], assignments: dict[int, EaAssignment], reports: dict[str, datetime]) -> list[Run]:
    """``events`` in the order they were recorded. A clock that was wrong for a while gives stamps that contradict this order: an event then
    lies somewhere between the earliest stamp from it on and the latest stamp up to it. A start also came before the EA's own report of it.
    Nothing is certain in between."""
    stamps = [_aware(e.created_at) for e in events]
    before = [min(at, reports.get(e.file_id or "", at)) for at, e in zip(stamps, events, strict=True)]
    latest, earliest = list(accumulate(stamps, max)), list(accumulate(reversed(before), min))[::-1]
    unknown = [at for name, at in reports.items() if name not in {e.file_id for e in events}]  # started by nobody we know of
    done: list[Run] = []
    now: list[Run] = []  # the latest start: its unconfirmed part, then its confirmed one

    def close(at: datetime) -> None:
        done.extend(replace(r, end=at if r.end is None else min(r.end, at)) for r in now)
        now.clear()

    for event, low, high in zip(events, earliest, latest, strict=True):
        delivered, seen = event.outcome == "delivered", reports.get(event.file_id or "")
        if delivered and event.action in ENDS_ENTRIES:
            close(low)
        if event.action != "start" or (not delivered and seen is None and _refused(event)):
            continue
        a = assignments.get(event.assignment_id or 0)
        until = _aware(event.valid_until) if event.valid_until else None
        last = now[-1] if now else None
        if (a is not None and last is not None and last.certain and last.assignment_id == a.id and (last.end is None or last.end > high)
                and not any(last.start <= at <= high for at in unknown)):  # fmt: skip
            now[-1] = replace(last, end=_later(last.end, until))  # the same strategy either way
            continue
        close(low)
        if a is None:
            continue
        run = Run(event.portfolio_id, a.id, a.strategy_version_id, int(a.magic or 0), low, until, certain=False)
        begin = high if seen is None else max(high, seen)
        if seen is None or any(seen <= at < begin for at in unknown):  # never reported, or another one was before the stamps agree
            now.append(run)
        else:
            now.extend((replace(run, end=begin), replace(run, start=begin, certain=True)))
    done.extend(now)
    for at in unknown:  # what ran before it ended up to a minute earlier; a manifest the EA reports for the first time later runs again
        done = [replace(r, end=at - MARGIN) if r.start <= at and (r.end is None or r.end > at - MARGIN) else r for r in done]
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
