"""Continuous statistics of the gold analyses, by agent, model, prompt and fusion version (``techi-decision-statistics/3``).

Read only, computed on read from what every run recorded: the answers of the agents, the fused decision and the closed PAPER trades
in R. Nothing waits for a date and nothing is frozen: a changed model, prompt, request or fusion rule starts a new version by itself.
Day, week and month are those of the trading session (17:00 New York).

What it does not show: where the price went after a call. That reads protected quotes and needs OD-07 (the offline decision
scorecard, closed). PAPER results are the operational monitoring that ``ai_diagnostics`` already shows; they depend on the entry rules, one position
at a time and the plan used, and one trade has one result however many agents voted for it. So R belongs to the fused decision only; an
agent shows how many of the trades it voted for, never a result: that would read as its skill. No figure here changes a weight, a prompt or a limit.

Every share and mean carries its sample and a 95 % interval in which one session counts as one observation
(``scalp_stats.session_interval``): the analyses of one day are not independent.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRequest, AnalysisRun, FusionDecision
from maq_api.research.scalp_stats import session_interval
from maq_api.scalping.schedule import session_date
from maq_api.services import ai_diagnostics
from maq_api.services.agents import ANSWERED, rates

SCHEMA: Final = "techi-decision-statistics/3"
INSTRUMENT: Final = "XAUUSD"
FUSION: Final = "fusion"
PERIODS: Final = ("day", "week", "month", "all")
KEPT: Final = {"day": 14, "week": 8, "month": 12}
MAX_VERSIONS: Final = 12
DIRECTIONS: Final = ("BUY", "SELL")
UNKNOWN: Final = "not recorded"
_OPERATION: Final = ("failed", "left_out", "availability_rate", "validity_rate", "latency_p50_ms", "latency_p95_ms")
#: run id -> what its record says about versions. A finished run never changes, and its record is large: it is read once
_SEEN: dict[str, dict[str, Any]] = {}
_MAX_SEEN: Final = 50_000


@dataclass(frozen=True, slots=True)
class Answer:
    run_id: str
    at: datetime
    session: str
    ok: bool
    action: str | None
    confidence: float | None
    cost: float | None
    version: tuple[str, ...]
    answered: bool = True
    latency: float | None = None


@dataclass(frozen=True, slots=True)
class Trade:
    session: str
    r: float


def _short(value: Any) -> str:
    return str(value)[:8] if value else UNKNOWN


def _versions(session: Session, run_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    missing = [r for r in run_ids if r not in _SEEN]
    if len(_SEEN) + len(missing) > _MAX_SEEN:
        _SEEN.clear()
        missing = list(run_ids)
    prov = AnalysisRun.provenance
    for k in range(0, len(missing), 200):
        for run_id, prompts, request, fusion, epoch, patch in session.execute(
            select(AnalysisRun.id, prov["decision_snapshot"]["prompt_sha256"], prov["request_epoch"],
                   prov["config"]["fusion_config_sha256"], prov["config"]["decision_epoch"], prov["ai_profile"]["fusion_patch"])
            .where(AnalysisRun.id.in_(missing[k : k + 200]))):  # fmt: skip
            _SEEN[run_id] = {"prompts": prompts if isinstance(prompts, dict) else {}, "request": request, "epoch": epoch,
                             "fusion": _short(fusion) + (f"+{hashlib.sha256(json.dumps(patch, sort_keys=True).encode()).hexdigest()[:4]}" if patch else "")}
    return {r: _SEEN[r] for r in run_ids if r in _SEEN}


def _bucket(session: str, period: str) -> str:
    if period == "day":
        return session
    if period == "week":
        day = date.fromisoformat(session)
        return (day - timedelta(days=day.weekday())).isoformat()
    return session[:7] if period == "month" else "all"


def _share(rows: list[tuple[str, float]]) -> dict[str, Any]:
    """A share and its interval, which cannot leave 0 to 1."""
    out = session_interval(rows)
    return {**out, "ci_low": max(0.0, out["ci_low"]), "ci_high": min(1.0, out["ci_high"])} if out["ci_low"] is not None else out


def _asked_model(rows: list[Answer]) -> list[Answer]:
    """A failed call is stored without its model. It belongs to the version in force: the agent's last model for the same prompt and
    request, or the next one when there is none before. A new request that only
    failed so far takes the agent's last model."""
    known: dict[tuple[str, ...], str] = {}
    for a in reversed(rows):
        if a.version[0] != UNKNOWN:
            known[a.version[1:]] = a.version[0]
    out, last = [], next(iter(known.values()), UNKNOWN)
    for a in rows:
        if a.version[0] != UNKNOWN:
            known[a.version[1:]] = last = a.version[0]
        out.append(replace(a, version=(known.get(a.version[1:], last), *a.version[1:])))
    return out


def _latency(answers: Sequence[Answer], share: float) -> float | None:
    """Nearest rank: a time that was really measured, never one between two."""
    times = sorted(a.latency for a in answers if a.latency is not None)
    return times[max(0, math.ceil(share * len(times)) - 1)] if times else None


def _figures(answers: Sequence[Answer], trades: Sequence[Trade], *, fused: bool, left_out: int | None = None) -> dict[str, Any]:
    """``left_out``: runs made without the agent because it could not be called; unknown (None) for one version of it."""
    ok = [a for a in answers if a.ok]
    actions = Counter(a.action for a in ok)
    confidence = [a.confidence for a in ok if a.confidence is not None]
    return {
        "asked": len(answers), "answers": len(ok), "sessions": len({a.session for a in answers}),
        "buy": actions["BUY"], "sell": actions["SELL"], "hold": actions["HOLD"],
        "valid_share": _share([(a.session, float(a.ok)) for a in answers]),
        "call_share": _share([(a.session, float(a.action in DIRECTIONS)) for a in ok]),
        "avg_confidence": round(sum(confidence) / len(confidence), 4) if confidence else None,
        "cost_usd": ai_diagnostics.known_cost(a.cost for a in answers),  # None: no call has a known cost
        **(dict.fromkeys(_OPERATION) if fused else _operation(answers, len(ok), left_out)),
        "paper_trades": len(trades), "paper_r": session_interval([(t.session, t.r) for t in trades]) if fused else None,
    }  # fmt: skip


def _operation(answers: Sequence[Answer], ok: int, left_out: int | None) -> dict[str, Any]:
    """Of the calls themselves. Without ``left_out`` the availability is not known."""
    answered = sum(a.answered for a in answers)
    found = rates(len(answers), answered, ok, left_out or 0)
    return {"failed": len(answers) - answered, "left_out": left_out, "validity_rate": found["validity_rate"],
            "availability_rate": None if left_out is None else found["availability_rate"],
            "latency_p50_ms": _latency(answers, 0.5), "latency_p95_ms": _latency(answers, 0.95)}  # fmt: skip


def _named(subject: str, version: tuple[str, ...]) -> dict[str, str]:
    return dict(zip(("fusion", "epoch", "request") if subject == FUSION else ("model", "prompt", "request"), version, strict=True))


def statistics(session: Session, now: datetime) -> dict[str, Any]:
    runs = session.execute(
        select(AnalysisRun.id, AnalysisRun.started_at)
        .where(AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT, AnalysisRun.completed_at.is_not(None))
        .order_by(AnalysisRun.started_at)).all()  # fmt: skip
    began = {r.id: ai_diagnostics._utc(r.started_at) for r in runs}
    known = _versions(session, list(began))
    days = {r: str(session_date(at)) for r, at in began.items()}
    answers: dict[str, list[Answer]] = defaultdict(list)

    def add(subject: str, run_id: str, ok: bool, action: str | None, confidence: float | None, cost: float | None,
            version: tuple[str, ...], answered: bool = True, latency: float | None = None) -> None:  # fmt: skip
        answers[subject].append(Answer(run_id, began[run_id], days[run_id], ok, action, confidence, cost, version, answered, latency))

    real = (AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT, AnalysisRun.completed_at.is_not(None))
    for o in session.execute(
        select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.model, AgentOutput.status, AgentOutput.action,
               AgentOutput.confidence, AgentOutput.cost_usd, AgentOutput.latency_ms, ANSWERED.label("answered"))
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id).where(*real).order_by(AnalysisRun.started_at)):  # fmt: skip
        if o.run_id in known:
            seen = known[o.run_id]
            version = (o.model or UNKNOWN, _short(seen["prompts"].get(o.agent_id)), str(seen["request"] or UNKNOWN))
            add(o.agent_id, o.run_id, o.status == "ok" and o.action is not None, o.action, o.confidence, o.cost_usd, version, bool(o.answered), o.latency_ms)
    for f in session.execute(
        select(FusionDecision.run_id, FusionDecision.action, FusionDecision.average_confidence)
        .join(AnalysisRun, AnalysisRun.id == FusionDecision.run_id).where(*real).order_by(AnalysisRun.started_at)):  # fmt: skip
        if f.run_id in known:
            seen = known[f.run_id]
            action = f.action if f.action in DIRECTIONS else "HOLD"
            version = (seen["fusion"], str(seen["epoch"] or UNKNOWN), str(seen["request"] or UNKNOWN))
            add(FUSION, f.run_id, True, action, f.average_confidence, None, version)
    answers = {s: rows if s == FUSION else _asked_model(rows) for s, rows in answers.items()}
    version_of = {(s, a.run_id): a.version for s, rows in answers.items() for a in rows}
    trades: dict[str, list[tuple[Trade, tuple[str, ...]]]] = defaultdict(list)
    for case in ai_diagnostics.load_cases(session):
        if case.instrument != INSTRUMENT or case.r is None or case.run_id not in days:
            continue
        with_it = {v.agent_id for v in case.votes if case.stance(v) == "aligned"} | {FUSION}
        for subject in with_it:
            if (version_named := version_of.get((subject, case.run_id))) is not None:
                trades[subject].append((Trade(days[case.run_id], case.r), version_named))
    names = AnalysisRequest.provenance["agents_left_out"]
    left: dict[str, list[str]] = defaultdict(list)  # agent -> the session of every run made without it
    for run_id, found in session.execute(select(AnalysisRun.id, names).join(AnalysisRequest, AnalysisRequest.run_id == AnalysisRun.id)
                                         .where(*real, names.as_string().is_not(None))):  # fmt: skip
        for agent in found if isinstance(found, dict) else ():
            if run_id in days:
                left[agent].append(days[run_id])
    today = str(session_date(now))
    return {
        "schema": SCHEMA, "instrument": INSTRUMENT, "as_of": now.isoformat(), "session": today,
        "runs": len(began), "price_after_a_call": {"available": False, "code": "od07_open"}, "changes_anything": False,
        "periods": {p: _period(p, _bucket(today, p), answers, trades, left) for p in PERIODS},
        "history": {p: _history(p, answers, trades) for p in KEPT},
    }  # fmt: skip


Trades = dict[str, list[tuple[Trade, tuple[str, ...]]]]


def _order(subjects: Iterable[str]) -> list[str]:
    return sorted(subjects, key=lambda s: (s == FUSION, s))


def _period(period: str, bucket: str, answers: dict[str, list[Answer]], trades: Trades, left: dict[str, list[str]]) -> dict[str, Any]:
    inside: Callable[[str], bool] = lambda day: _bucket(day, period) == bucket  # noqa: E731
    rows = []
    for subject in _order({*answers, *left}):
        own, without = [a for a in answers.get(subject, []) if inside(a.session)], sum(map(inside, left.get(subject, [])))
        if not own and not without:  # an agent missing from every run is shown, with availability 0
            continue
        results = [(t, v) for t, v in trades.get(subject, []) if inside(t.session)]
        by: dict[tuple[str, ...], list[Answer]] = defaultdict(list)
        for a in own:
            by[a.version].append(a)
        latest = sorted(by, key=lambda v: by[v][-1].at, reverse=True)
        rows.append({
            "subject": subject, **_figures(own, [t for t, _ in results], fused=subject == FUSION, left_out=without),
            "versions_seen": len(by),
            "versions": [{**_named(subject, v), "first": by[v][0].at.isoformat(), "last": by[v][-1].at.isoformat(),
                          **_figures(by[v], [t for t, x in results if x == v], fused=subject == FUSION)} for v in latest[:MAX_VERSIONS]],
        })  # fmt: skip
    return {"from": bucket, "subjects": rows}


def _history(period: str, answers: dict[str, list[Answer]], trades: Trades) -> list[dict[str, Any]]:
    cells: dict[str, dict[str, tuple[list[Answer], list[Trade]]]] = defaultdict(lambda: defaultdict(lambda: ([], [])))
    for subject, rows in answers.items():
        for a in rows:
            cells[_bucket(a.session, period)][subject][0].append(a)
    for subject, results in trades.items():
        for t, _ in results:
            cells[_bucket(t.session, period)][subject][1].append(t)
    out = []
    for key in sorted(cells, reverse=True)[: KEPT[period]]:
        out.append({"from": key, "subjects": [
            {"subject": s, "answers": sum(a.ok for a in cells[key][s][0]), "calls": sum(a.ok and a.action in DIRECTIONS for a in cells[key][s][0]),
             "trades": len(cells[key][s][1]), "total_r": round(sum(t.r for t in cells[key][s][1]), 4) if s == FUSION else None} for s in _order(cells[key])]})  # fmt: skip
    return out
