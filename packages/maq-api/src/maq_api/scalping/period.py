"""Whole sessions and periods of the Scalping PAPER ledger, for reading only: every closed position of a period, never a last page.

* A session is the broker's: it carries the New York date of its close (17:00). Here it begins at the close before it, so Monday's begins at
  Friday's close and no position is left out (the rule of ``techi-daily-summary``). A position belongs to the session it was CLOSED in.
* Experiments, protocols and evidence classes are never added up.
* The database adds the figures, so a period has no row limit. Realized R = net / planned risk. Commission is the booked one; spread and
  slippage are the modelled costs of the ledger, computed from the same columns as ``ledger.close`` does.
* No price level is in any answer.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import Integer, case, extract, func, literal, select
from sqlalchemy.orm import Session

from maq_api.db.models import ScalpDay, ScalpEvent, ScalpExperiment, ScalpPosition
from maq_api.scalping import protocol
from maq_api.scalping.session import no_entry_date

NEW_YORK: Final = ZoneInfo("America/New_York")
CLOSE: Final = time(17)
MAX_SESSIONS: Final = 31
PAGE: Final = 50
MAX_DECISIONS: Final = 50_000  # recorded decisions counted in one answer
CLOCK_MARGIN: Final = timedelta(hours=1)  # events are numbered in the order they were stored; a clock set back stays inside this
#: version -> (key, sha256, body) of every recorded protocol
PROTOCOLS: Final[dict[int, tuple[str, str, dict[str, Any]]]] = {
    1: (protocol.EXPERIMENT_V1, protocol.PROTOCOL_V1_SHA256, protocol.PROTOCOL_V1),
    2: (protocol.EXPERIMENT, protocol.PROTOCOL_SHA256, protocol.PROTOCOL),
    3: (protocol.EXPERIMENT_V3, protocol.PROTOCOL_V3_SHA256, protocol.PROTOCOL_V3),
    4: (protocol.EXPERIMENT_V4, protocol.PROTOCOL_V4_SHA256, protocol.PROTOCOL_V4),
    5: (protocol.EXPERIMENT_V5, protocol.PROTOCOL_V5_SHA256, protocol.PROTOCOL_V5),
    6: (protocol.EXPERIMENT_V6, protocol.PROTOCOL_V6_SHA256, protocol.PROTOCOL_V6),
    7: (protocol.EXPERIMENT_V7, protocol.PROTOCOL_V7_SHA256, protocol.PROTOCOL_V7),
}
VERSION_OF: Final = {sha: version for version, (_, sha, _) in PROTOCOLS.items()}


class PeriodRefused(ValueError):
    """The asked period cannot be read as asked."""


# ---------------------------------------------------------------- sessions
@dataclass(frozen=True)
class Span:
    """One session: from the close before it to its own close."""

    day: date
    start: datetime
    end: datetime


def _close(day: date) -> datetime:
    return datetime.combine(day, CLOSE, NEW_YORK).astimezone(UTC)


def session_of(at: datetime) -> date:
    """The session a moment belongs to; from Friday's close on it is Monday's."""
    local = at.astimezone(NEW_YORK)
    day = local.date() + timedelta(days=1) if local.time() >= CLOSE else local.date()
    return day + timedelta(days=7 - day.weekday()) if day.weekday() >= 5 else day


def span(day: date) -> Span:
    if day.weekday() >= 5:
        raise PeriodRefused("no session ends on a Saturday or Sunday")
    return Span(day, _close(day - timedelta(days=3 if day.weekday() == 0 else 1)), _close(day))


def spans(first: date, last: date) -> list[Span]:
    """Every session from ``first`` to ``last``, oldest first."""
    if first > last:
        raise PeriodRefused("the period ends before it begins")
    if (last - first).days > 2 * MAX_SESSIONS:
        raise PeriodRefused(f"at most {MAX_SESSIONS} sessions in one answer")
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    found = [span(d) for d in days if d.weekday() < 5]
    if not found:
        raise PeriodRefused("no session ends on a Saturday or Sunday")
    if len(found) > MAX_SESSIONS:
        raise PeriodRefused(f"at most {MAX_SESSIONS} sessions in one answer")
    return found


def latest_finished(now: datetime) -> date:
    day = session_of(now) - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def latest_active(db: Session) -> date | None:
    """The latest session with a closed position, a reservation or a recorded decision."""
    decided = db.scalar(select(ScalpEvent.at).where(ScalpEvent.kind == "decision").order_by(ScalpEvent.id.desc()).limit(1))
    seen = [t for t in (decided, db.scalar(select(func.max(ScalpPosition.closed_at))), db.scalar(select(func.max(ScalpPosition.reserved_at))))
            if t is not None]  # fmt: skip
    return session_of(max(seen)) if seen else None


def chosen(db: Session, first: date | None, last: date | None, now: datetime) -> list[Span]:
    """The asked sessions. Without dates: the latest one with activity. Only a first date: up to the present session."""
    present = session_of(now)
    if first is None and last is None:
        day = latest_active(db) or present
        return spans(day, day)
    if first is None:
        assert last is not None
        first = last
    if first > present:
        raise PeriodRefused("the period lies in the future")
    return spans(first, min(last or present, present))


# ---------------------------------------------------------------- experiments
@dataclass(frozen=True)
class Experiment:
    id: str
    sha256: str
    key: str | None
    activated_at: datetime
    slippage: float | None

    @property
    def version(self) -> int | None:
        return VERSION_OF.get(self.sha256)

    @property
    def label(self) -> str:
        return f"P{self.version}" if self.version else "unknown"

    def name(self) -> dict[str, Any]:
        return {"experiment": self.id[:8], "protocol": self.label}

    def view(self) -> dict[str, Any]:
        return {"experiment": self.id[:8], "experiment_id": self.id, "protocol": self.label, "protocol_key": self.key,
                "protocol_version": self.version, "protocol_sha": self.sha256[:12], "activated_at": self.activated_at.isoformat()}  # fmt: skip


def experiments(db: Session) -> dict[str, Experiment]:
    """Every activation, oldest first."""
    e, out = ScalpExperiment, {}
    for eid, sha, key, at, slippage in db.execute(select(
            e.id, e.protocol_sha256, e.protocol["key"].as_string(), e.activated_at, e.config["slippage_per_side"].as_float())
            .order_by(e.activated_at, e.id)):  # fmt: skip
        known = VERSION_OF.get(sha)
        out[str(eid)] = Experiment(str(eid), str(sha), PROTOCOLS[known][0] if known else key, at, slippage)
    return out


def named(known: Mapping[str, Experiment], experiment_id: str | None) -> dict[str, Any]:
    found = known.get(experiment_id or "")
    return found.name() if found else {"experiment": (experiment_id or "")[:8] or None, "protocol": "unknown"}


# ---------------------------------------------------------------- figures
def number(value: Any, digits: int = 2) -> float | None:
    """A finite rounded figure; unknown stays None, never zero."""
    return round(float(value), digits) if value is not None and math.isfinite(float(value)) else None


@dataclass
class Sums:
    n: int = 0
    won: int = 0
    lost: int = 0
    net: float = 0.0
    r: float = 0.0
    held: float = 0.0
    commission: float = 0.0
    spread: float = 0.0
    slippage: float = 0.0

    def add(self, other: Sums) -> None:
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))

    def view(self) -> dict[str, Any]:
        return {"n": self.n, "won": self.won, "lost": self.lost, "net": number(self.net), "sum_r": number(self.r, 3),
                "avg_r": number(self.r / self.n, 4) if self.n else None, "held_s_avg": number(self.held / self.n, 1) if self.n else None,
                "costs": {"commission": number(self.commission), "spread": number(self.spread), "slippage": number(self.slippage)}}  # fmt: skip


@dataclass(frozen=True)
class Group:
    session: date
    experiment_id: str
    evidence: str
    strategy: str
    side: str
    reason: str
    sums: Sums


def totals(groups: Iterable[Group], key: Callable[[Group], tuple[Any, ...]]) -> dict[tuple[Any, ...], Sums]:
    out: dict[tuple[Any, ...], Sums] = {}
    for g in groups:
        out.setdefault(key(g), Sums()).add(g.sums)
    return out


def _segment(column: Any, ends: Sequence[datetime]) -> Any:
    """The number of the part of the period a moment lies in: ``ends`` are the ends of its parts, in order."""
    return case(*((column < end, literal(n, Integer)) for n, end in enumerate(ends)), else_=literal(len(ends), Integer))


def _wanted(known: Mapping[str, Experiment], version: int | None) -> list[str] | None:
    return None if version is None else [e.id for e in known.values() if e.version == version]


def _where(period: Sequence[Span], ids: list[str] | None, strategy: str | None, side: str | None, evidence: str | None = None,
           status: str = "closed") -> list[Any]:  # fmt: skip
    p = ScalpPosition
    found = [p.status == status, p.closed_at >= period[0].start, p.closed_at < period[-1].end]
    if ids is not None:
        found.append(p.experiment_id.in_(ids))
    if strategy is not None:
        found.append(p.strategy == strategy)
    if side is not None:
        found.append(p.side == side)
    if evidence is not None:
        found.append(func.coalesce(p.evidence, "inconclusive") == evidence)
    return found


def groups(db: Session, period: Sequence[Span], known: Mapping[str, Experiment], *, version: int | None = None, strategy: str | None = None,
           side: str | None = None) -> list[Group]:  # fmt: skip
    """One grouped read of every closed position of the period."""
    p = ScalpPosition
    rows = select(
        _segment(p.closed_at, [s.end for s in period]).label("part"), p.experiment_id.label("experiment"),
        func.coalesce(p.evidence, "inconclusive").label("evidence"), p.strategy.label("strategy"), p.side.label("side"),
        func.coalesce(p.close_reason, "unknown").label("reason"), p.net.label("net"), (p.net / p.risk_money).label("r"),
        (extract("epoch", p.closed_at) - extract("epoch", p.opened_at)).label("held"), p.commission.label("commission"),
        ((p.entry_ask - p.entry_bid) * p.money_per_price).label("spread"), p.money_per_price.label("size"),
    ).where(*_where(period, _wanted(known, version), strategy, side)).subquery()  # fmt: skip
    c = rows.c
    by = (c.part, c.experiment, c.evidence, c.strategy, c.side, c.reason)
    out = []
    for part, eid, evidence, strat, direction, reason, n, won, lost, net, r, held, commission, spread, size in db.execute(select(
            *by, func.count(), func.count().filter(c.net > 0), func.count().filter(c.net < 0), func.sum(c.net), func.sum(c.r), func.sum(c.held),
            func.sum(c.commission), func.sum(c.spread), func.sum(c.size)).group_by(*by)):  # fmt: skip
        experiment = known.get(str(eid))
        slippage = experiment.slippage if experiment is not None and experiment.slippage is not None else math.nan  # unknown, never zero
        out.append(Group(period[int(part)].day, str(eid), str(evidence), str(strat), str(direction), str(reason), Sums(
            int(n), int(won), int(lost), float(net or 0), float(r or 0), float(held or 0), float(commission or 0), float(spread or 0),
            2 * slippage * float(size or 0))))  # fmt: skip
    return sorted(out, key=lambda g: (-g.session.toordinal(), g.experiment_id, g.evidence, g.strategy, g.side, g.reason))


def fills(db: Session, period: Sequence[Span], known: Mapping[str, Experiment], *, version: int | None = None, strategy: str | None = None,
          side: str | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """How the virtual entries were filled, by experiment and evidence. Up to protocol 6 a fill needs a quote newer than the signal's, not newer than the decision, and no
    order time is modelled: ``quote_before_decision`` counts the fills an order would hardly have had
    (broker's clock against the server's: the count moves with their difference). ``moved_against``: money between the
    signal's side of the quote and the entry's, more is worse; the modelled slippage is not in it."""
    p = ScalpPosition
    late = extract("epoch", p.entry_quote_time) - extract("epoch", p.reserved_at)
    moved = case((p.side == "BUY", p.entry_ask - p.signal_ask), else_=p.signal_bid - p.entry_bid) * p.money_per_price
    evidence = func.coalesce(p.evidence, "inconclusive")
    found = db.execute(select(p.experiment_id, evidence, func.count(), func.count().filter(p.entry_quote_time < p.reserved_at), func.min(late), func.avg(late), func.sum(moved),
                              func.avg(moved / p.risk_money)).where(*_where(period, _wanted(known, version), strategy, side), p.entry_quote_time.is_not(None))
                       .group_by(p.experiment_id, evidence).order_by(p.experiment_id, evidence))  # fmt: skip
    return [{**named(known, str(eid)), "evidence": str(kind), "fills": int(n), "quote_before_decision": int(before), "earliest_quote_s": number(first, 3),
             "quote_after_decision_s_avg": number(mean, 3), "moved_against": number(money), "moved_against_r_avg": number(r, 4)}
            for eid, kind, n, before, first, mean, money, r in found]  # fmt: skip


def coverage(db: Session, period: Sequence[Span], included: Iterable[Group]) -> dict[str, Any]:
    """What the figures cover, so that a missing session is never read as a session without trades."""
    p, inside = ScalpPosition, list(included)
    closed = db.scalar(select(func.count()).select_from(p).where(*_where(period, None, None, None))) or 0
    open_now, waiting = db.execute(select(func.count().filter(p.status == "open"), func.count().filter(p.status == "reserved"))
                                   .where(p.status.in_(("open", "reserved")))).one()  # fmt: skip
    ran = {str(d) for d in db.scalars(select(ScalpDay.day).where(
        ScalpDay.day.in_([k for s in period for k in (s.day.isoformat(), f"S{s.day:%Y%m%d}")])))}  # fmt: skip
    have = {g.session for g in inside}
    return {
        "closed_in_period": int(closed), "included": sum(g.sums.n for g in inside), "open_now": int(open_now), "reserved_now": int(waiting),
        "sessions": len(period),
        "sessions_without_data": [{"session": s.day.isoformat(), "engine_saw_a_price": bool({s.day.isoformat(), f"S{s.day:%Y%m%d}"} & ran),
                                   "holiday": no_entry_date(s.day)} for s in period if s.day not in have],
    }  # fmt: skip


# ---------------------------------------------------------------- positions
def trades(db: Session, period: Sequence[Span], known: Mapping[str, Experiment], *, page: int = 1, version: int | None = None,
           strategy: str | None = None, side: str | None = None, evidence: str | None = None,
           outcome: str = "all") -> tuple[int, list[dict[str, Any]]]:  # fmt: skip
    """(how many match, one page of them, newest first)."""
    p = ScalpPosition
    where = _where(period, _wanted(known, version), strategy, side, evidence)
    if outcome != "all":
        where.append(p.net > 0 if outcome == "won" else p.net < 0)
    total = int(db.scalar(select(func.count()).select_from(p).where(*where)) or 0)
    out = []
    for row in db.execute(select(
            p.id, p.experiment_id, p.strategy, p.side, p.evidence, p.close_reason, p.reserved_at, p.opened_at, p.closed_at, p.net, p.gross,
            p.commission, p.risk_money, p.reward_risk, p.entry_quote_age, p.max_gap_seconds, p.money_per_price,
            ((p.entry_ask - p.entry_bid) * p.money_per_price).label("spread"), p.details["notes"].label("notes"))
            .where(*where).order_by(p.closed_at.desc(), p.id).limit(PAGE).offset((page - 1) * PAGE)):  # fmt: skip
        experiment = known.get(row.experiment_id)
        slip = experiment.slippage if experiment is not None else None
        out.append({
            "id": row.id, "session": session_of(row.closed_at).isoformat(), **named(known, row.experiment_id), "strategy": row.strategy,
            "side": row.side, "evidence": row.evidence or "inconclusive", "exit_reason": row.close_reason,
            "opened_at": row.opened_at.isoformat() if row.opened_at else None, "closed_at": row.closed_at.isoformat(),
            "held_s": number((row.closed_at - row.opened_at).total_seconds(), 1) if row.opened_at else None,
            "entry_delay_s": number((row.opened_at - row.reserved_at).total_seconds(), 2) if row.opened_at else None,
            "entry_quote_age_s": number(row.entry_quote_age, 2), "longest_gap_s": number(row.max_gap_seconds, 1),
            "net": number(row.net), "gross": number(row.gross), "r": number(row.net / row.risk_money, 3), "planned_risk": number(row.risk_money),
            "planned_reward_risk": number(row.reward_risk),
            "costs": {"commission": number(row.commission), "spread": number(row.spread),
                      "slippage": number(2 * slip * row.money_per_price) if slip is not None else None},
            "notes": [n for n in row.notes or [] if isinstance(n, str) and n.replace("_", "").isalpha()] if isinstance(row.notes, list) else [],
        })  # fmt: skip
    return total, out


# ---------------------------------------------------------------- decisions
@dataclass(frozen=True)
class Decided:
    session: date
    experiment_id: str | None
    accepted: bool
    strategy: str | None
    side: str | None
    code: str | None
    n: int


def _first_id(db: Session, at: datetime) -> int | None:
    """The first recorded decision at or after ``at``. ``scalp_events`` has an index on (kind, id) only: this asks it about 20 times
    instead of reading the table."""
    e = ScalpEvent
    first, last = db.execute(select(func.min(e.id), func.max(e.id)).where(e.kind == "decision")).one()
    if first is None:
        return None
    low, high = int(first), int(last) + 1
    while low < high:
        middle = (low + high) // 2
        eid, when = db.execute(select(e.id, e.at).where(e.kind == "decision", e.id >= middle).order_by(e.id).limit(1)).one()
        if when < at:
            low = int(eid) + 1
        else:
            high = middle
    return low


def decisions(db: Session, period: Sequence[Span], known: Mapping[str, Experiment], *, version: int | None = None, strategy: str | None = None,
              side: str | None = None) -> tuple[list[Decided], datetime | None]:  # fmt: skip
    """(accepted and refused signals counted, None or since when they are counted because the limit cut the older ones). Of the recorded
    details only the strategy and the side are read. A decision belongs to the experiment that was active at its moment."""
    e, start, end = ScalpEvent, period[0].start, period[-1].end
    low, high = _first_id(db, start - CLOCK_MARGIN), _first_id(db, end + CLOCK_MARGIN)
    if low is None or high is None or low >= high:
        return [], None
    runs = sorted(known.values(), key=lambda x: (x.activated_at, x.id))
    ends = sorted({s.end for s in period} | {x.activated_at for x in runs if start < x.activated_at < end})
    parts = [(session_of(a), next((x.id for x in reversed(runs) if x.activated_at <= a), None)) for a in [start, *ends[:-1]]]
    rows = select(_segment(e.at, ends).label("part"), e.event.label("event"), e.code.label("code"), e.details["strategy"].as_string().label("strategy"),
                  e.details["side"].as_string().label("side"), e.at.label("at")).where(
        e.kind == "decision", e.id >= low, e.id < high, e.at >= start, e.at < end).order_by(e.id.desc()).limit(MAX_DECISIONS).subquery()  # fmt: skip
    c = rows.c
    by = (c.part, c.event, c.code, c.strategy, c.side)
    out, seen, oldest = [], 0, None
    for part, event, code, strat, direction, n, since in db.execute(select(*by, func.count(), func.min(c.at)).group_by(*by)):
        seen, oldest = seen + int(n), since if oldest is None else min(oldest, since)
        day, eid = parts[int(part)]
        if (version is None or (eid is not None and known[eid].version == version)) and strategy in (None, strat) and side in (None, direction):
            out.append(Decided(day, eid, event == "accepted", strat, direction, code, int(n)))
    out.sort(key=lambda d: (-d.session.toordinal(), d.experiment_id or "", d.accepted, -d.n, d.code or "", d.strategy or "", d.side or ""))
    return out, oldest if seen >= MAX_DECISIONS else None


def cancelled(db: Session, period: Sequence[Span], known: Mapping[str, Experiment], *, version: int | None = None, strategy: str | None = None,
              side: str | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """Accepted signals that never became a position: refused again at the fill, or expired."""
    p = ScalpPosition
    rows = select(_segment(p.closed_at, [s.end for s in period]).label("part"), p.experiment_id.label("experiment"), p.strategy.label("strategy"),
                  p.side.label("side"), p.close_reason.label("code")).where(
        *_where(period, _wanted(known, version), strategy, side, status="cancelled")).subquery()  # fmt: skip
    by = (rows.c.part, rows.c.experiment, rows.c.strategy, rows.c.side, rows.c.code)
    found = [{"session": period[int(part)].day.isoformat(), **named(known, eid), "strategy": strat, "side": direction, "code": code, "n": int(n)}
             for part, eid, strat, direction, code, n in db.execute(select(*by, func.count()).group_by(*by))]  # fmt: skip
    return sorted(found, key=lambda r: (r["session"], r["n"]), reverse=True)
