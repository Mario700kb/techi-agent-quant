"""The scorecard's live side: the data gate, the frozen versions, a blind status and the one look. Host commands only.

CLOSED. Live quotes lie in the protected window (OD-06 A); reading what happened after a decision needs a written
operator decision on OD-07 for exactly ``SCOPE``. ``OD07_DECISION`` is one reviewed constant, never a setting. While it is
None, ``freeze`` and ``look`` refuse before they read a quote. ``status`` never reads one: votes and versions only.

It is separate from ``counterfactual.FORWARD_DATA_POLICY`` (still None) and from the narrow OD-07 scope of AI Fusion 2.1:
approving one opens none of the others.

Records (``config_versions`` kind ``a7_scorecard``, audited, immutable): ``freeze`` (the versions, before the start),
``look`` (the claim, committed BEFORE the first quote is read: a failed look is used up, never repeated) and ``result``
(the whole report, stored before it is shown).
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    FusionDecision,
    MarketSnapshot,
    Operator,
)
from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import scorecard as sc
from maq_api.market_provenance import GATEWAY_SOURCE
from maq_api.permissions import Permission
from maq_api.services import config_versions as cv

KIND: Final = "a7_scorecard"
#: the operator's written OD-07 decision for SCOPE (its reference and date), or None = closed
OD07_DECISION: Final[str | None] = None

START: Final = datetime.fromisoformat(sc.PROTOCOL["period"]["start"])
END: Final = datetime.fromisoformat(sc.PROTOCOL["period"]["end"])
LOOK_FROM: Final = datetime.fromisoformat(sc.PROTOCOL["period"]["look_not_before"])
#: rows of every instrument in 13 weeks and the days to the look: about 81,000 a day (2026-12-25)
MIN_RETENTION: Final = 9_000_000
TAIL: Final = timedelta(minutes=max(sc.HORIZONS), seconds=sc.PROTOCOL["exit"]["max_wait_seconds"])

SCOPE: Final[dict[str, Any]] = {
    "decision": "OD-07, scope of the A7 decision scorecard only (a PROPOSAL until OD07_DECISION names the decision)",
    "instrument": "XAUUSD", "protocol": sc.SCHEMA,
    "quotes": {"table": "market_snapshots", "from": START.isoformat(), "to": (END + TAIL).isoformat(),
               "terminal": "primary (Intraday); never ea-scalping", "fields": ["bid", "ask", "quote_time"]},
    "votes": {"tables": ["analysis_runs", "agent_outputs", "fusion_decisions"], "from": START.isoformat(), "to": END.isoformat()},
    "purpose": "measure once whether each agent's vote carries information",
    "looks": 1, "look_not_before": LOOK_FROM.isoformat(),
    "excluded": ["every quote and decision before the start, the 897 earlier gold analyses included",
                 "ticks, Scalping data, other instruments", *sc.PROTOCOL["forbidden_use"]],
    "isolation": ["host command only; no route, no scheduler, no dashboard before the look",
                  "the status shows votes and versions, never a price or a result",
                  "the report holds aggregates: no price, no quote, no single decision",
                  "imported by no live, research or Learning module (tested)"],
    "after_the_look": "the period counts as seen: it can never serve again as untouched data for an agent, a prompt or "
                      "a fusion rule, and it is no evidence for a strategy",
}  # fmt: skip


class ScorecardClosed(Exception):
    """Not allowed now; the message says why. Nothing was read."""


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("protocol_sha256") != sc.protocol_sha256() or content.get("kind") not in ("freeze", "look", "result"):
        raise cv.VersionError(422, "invalid", "not a record of the current scorecard protocol", "protocol_sha256")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="A7 decision scorecard",
                               permission=Permission.CONFIGURE))  # fmt: skip


def _require_decision() -> str:
    if OD07_DECISION is None:
        raise ScorecardClosed("OD-07 is open: no operator decision covers these quotes. Nothing was read")
    return OD07_DECISION


def _record(session: Session, key: str) -> dict[str, Any] | None:
    latest = cv.latest_version(session, KIND, key)
    if not latest:
        return None
    row = cv.get_version(session, KIND, key, latest)
    return None if row is None else dict(row.content)


def _write(session: Session, username: str, key: str, body: dict[str, Any]) -> None:
    actor = session.scalar(select(Operator.id).where(Operator.username == username))
    cv.propose(session, actor, KIND, key, {"kind": key, "protocol_sha256": sc.protocol_sha256(), **body},
               base_version=0, note="A7 scorecard")  # once: a second writer gets 409


# --------------------------------------------------------------------------- versions
def _snapshot(run: AnalysisRun) -> dict[str, Any]:
    found = (run.provenance or {}).get("decision_snapshot")
    return found if isinstance(found, dict) else {}


def agent_version(run: AnalysisRun, output: AgentOutput) -> dict[str, Any]:
    snap, agent = _snapshot(run), output.agent_id
    own = (snap.get("output_schema_sha256_by_agent") or {}).get(agent)
    return {"model": output.model, "prompt_sha256": (snap.get("prompt_sha256") or {}).get(agent),
            "schema_sha256": own or snap.get("output_schema_sha256"),
            "request_format": (snap.get("request_format_by_agent") or {}).get(agent),
            "request_epoch": (run.provenance or {}).get("request_epoch"),
            "snapshot_fields": sorted(snap.get("body") or {})}  # fmt: skip


def run_version(run: AnalysisRun) -> dict[str, Any]:
    """What the fused decision depends on besides the five answers. A run without the fifth agent has another sha."""
    config = (run.provenance or {}).get("config") or {}
    return {"decision_epoch": config.get("decision_epoch"), "fusion_config_sha256": config.get("fusion_config_sha256"),
            "fusion_patch": ((run.provenance or {}).get("ai_profile") or {}).get("fusion_patch")}  # fmt: skip


def _context_seen(runs: Sequence[AnalysisRun]) -> dict[str, dict[str, int]]:
    """Recorded, not frozen: the code build and the risk configuration (its entry limits are shown to the agents)."""
    build: Counter[str] = Counter()
    risk: Counter[str] = Counter()
    for run in runs:
        prov = run.provenance or {}
        build[str((prov.get("code") or {}).get("commit"))] += 1
        risk[str((prov.get("config") or {}).get("risk_config_sha256"))] += 1
    return {"code_commit": dict(build), "risk_config_sha256": dict(risk)}


def _runs(session: Session, start: datetime, end: datetime) -> list[AnalysisRun]:
    """Real, scheduled XAUUSD M15 runs that finished."""
    rows = session.execute(
        select(AnalysisRun, AnalysisRequest.provenance)
        .join(AnalysisRequest, AnalysisRequest.id == AnalysisRun.request_id)
        .where(AnalysisRun.simulated.is_(False), AnalysisRun.instrument == sc.PROTOCOL["instrument"],
               AnalysisRun.timeframe == sc.PROTOCOL["timeframe"], AnalysisRun.completed_at.is_not(None),
               AnalysisRun.started_at >= start, AnalysisRun.started_at < end)
        .order_by(AnalysisRun.started_at)).all()  # fmt: skip
    return [run for run, prov in rows if ((prov or {}).get("trigger") or {}).get("kind") == "schedule"]


def _outputs(session: Session, run_ids: Sequence[str]) -> dict[str, list[AgentOutput]]:
    out: dict[str, list[AgentOutput]] = {}
    for k in range(0, len(run_ids), 500):
        for row in session.scalars(select(AgentOutput).where(AgentOutput.run_id.in_(run_ids[k : k + 500]))):
            out.setdefault(row.run_id, []).append(row)
    return out


def freeze(session: Session, username: str, now: datetime, retention: int) -> dict[str, Any]:
    """Record the versions of the latest scheduled run in which all five agents answered. Before the start, once."""
    decision = _require_decision()
    if _record(session, "freeze") is not None:
        raise ScorecardClosed("the versions are already frozen; a change is a new protocol")
    if now >= START:
        raise ScorecardClosed("the period has started: a freeze after the start would choose what it measures")
    if retention < MIN_RETENTION:
        raise ScorecardClosed(f"the quote history keeps {retention} rows; the look needs {MIN_RETENTION}")
    runs = _runs(session, now - timedelta(days=7), now)
    outputs = _outputs(session, [r.id for r in runs])
    for run in reversed(runs):
        mine = {o.agent_id: o for o in outputs.get(run.id, []) if o.status == "ok"}
        if set(sc.AGENTS) <= set(mine):
            body = {"od07_decision": decision, "scope": SCOPE, "frozen_at": now.isoformat(), "from_run": run.id,
                    "agents": {a: agent_version(run, mine[a]) for a in sc.AGENTS}, "run": run_version(run)}  # fmt: skip
            missing = [a for a in sc.AGENTS if None in body["agents"][a].values()]  # type: ignore[index]
            if missing:
                raise ScorecardClosed(f"the run does not record every version of {', '.join(missing)}")
            if run_version(run)["fusion_patch"]:  # the replay reads fusion_config.yaml only
                raise ScorecardClosed("the live AI profile changes the fusion rules; the replay would not follow them")
            _write(session, username, "freeze", body)
            return body
    raise ScorecardClosed("in no scheduled run of the last 7 days did all five agents answer")


# --------------------------------------------------------------------------- votes
def _number(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def _votes(run: AnalysisRun, outputs: Sequence[AgentOutput], fused: str | None,
           frozen: Mapping[str, Any]) -> dict[str, sc.Vote]:  # fmt: skip
    pip = _number(((_snapshot(run).get("body") or {}).get("stop_units") or {}).get("pip_size"))
    votes: dict[str, sc.Vote] = {}
    same = run_version(run) == frozen["run"]
    for o in outputs:
        if o.agent_id not in sc.AGENTS:
            continue
        if o.status != "ok" or o.action not in ("BUY", "SELL", "HOLD"):
            votes[o.agent_id] = sc.Vote("invalid")  # it records no model, and the fusion got no answer from it
            continue
        if agent_version(run, o) != frozen["agents"][o.agent_id]:
            votes[o.agent_id] = sc.Vote("other_version")
            same = False
            continue
        payload = o.payload if isinstance(o.payload, dict) else {}
        stop, target = _number(o.stop_loss_pips), _number(o.take_profit_pips)
        votes[o.agent_id] = sc.Vote(
            "ok", o.action, _number(o.confidence), stop * pip if stop and pip else None,
            target * pip if target and pip else None,
            _number(payload.get("ttl_minutes")), payload or None)  # fmt: skip
    if fused is not None:
        votes[sc.FUSION] = sc.Vote("ok", fused if fused in sc.SIDES else "HOLD") if same else sc.Vote("other_version")
    return votes


def _counts(votes: Sequence[Mapping[str, sc.Vote]]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {s: Counter() for s in sc.SUBJECTS}
    for run in votes:
        for subject, vote in run.items():
            counts[subject][str(vote.action) if vote.status == "ok" else vote.status] += 1
    return {s: dict(c) for s, c in counts.items()}


def _oldest_quote(session: Session) -> datetime | None:
    """A time, never a price."""
    kept = session.scalar(select(MarketSnapshot.observed_at).order_by(MarketSnapshot.id).limit(1))
    return None if kept is None else _utc(kept)


def status(session: Session, now: datetime, retention: int) -> dict[str, Any]:
    """Blind: how many votes there are, whether the versions still hold and whether the quote history will last. Shows
    no price and no result."""
    frozen = _record(session, "freeze")
    out: dict[str, Any] = {"schema": sc.SCHEMA, "protocol_sha256": sc.protocol_sha256(), "period": sc.PROTOCOL["period"],
                           "od07_decision": OD07_DECISION, "frozen": frozen is not None,
                           "look_used": _record(session, "look") is not None,
                           "result_stored": _record(session, "result") is not None,
                           "retention_is_enough": retention >= MIN_RETENTION}  # fmt: skip
    if frozen is None or now < START:
        return {**out, "votes": None}
    runs = _runs(session, START, min(now, END))
    outputs = _outputs(session, [r.id for r in runs])
    fused = _fused(session, [r.id for r in runs])
    oldest = _oldest_quote(session)
    return {**out, "decisions": len(runs), "history_reaches_the_start": oldest is not None and oldest <= START,
            "protocol_unchanged": _same_protocol(frozen), "context_seen": _context_seen(runs),
            "votes": _counts([_votes(r, outputs.get(r.id, []), fused.get(r.id), frozen) for r in runs])}  # fmt: skip


def _same_protocol(frozen: Mapping[str, Any]) -> bool:
    return (frozen["protocol_sha256"], frozen["scope"], frozen["od07_decision"]) == (
        sc.protocol_sha256(), json.loads(json.dumps(SCOPE)), OD07_DECISION)  # fmt: skip


def _fused(session: Session, run_ids: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k in range(0, len(run_ids), 500):
        out |= dict(session.execute(select(FusionDecision.run_id, FusionDecision.action)
                                    .where(FusionDecision.run_id.in_(run_ids[k : k + 500]))).tuples().all())  # fmt: skip
    return out


# --------------------------------------------------------------------------- the one look
Quote = tuple[datetime, float, float]


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _first(quotes: Sequence[Quote], at: datetime, wait: int) -> Quote | None:
    found = next((q for q in quotes if q[0] >= at), None)
    return found if found is not None and found[0] <= at + timedelta(seconds=wait) else None


def minute_bars(quotes: Sequence[Quote], after: datetime) -> list[cf.Bar]:
    """Minute bid bars from the first full minute after ``after``. The history keeps a quote about every 10 seconds:
    a high or low between two of them is not seen, so a stop or target touched for a moment can be missed."""
    cells: dict[datetime, list[float]] = {}
    for when, bid, _ in quotes:
        minute = when.replace(second=0, microsecond=0)
        if minute >= after:
            cells.setdefault(minute, []).append(bid)
    return [cf.Bar(m, b[0], max(b), min(b), b[-1]) for m, b in sorted(cells.items())]


def _trend(body: Mapping[str, Any]) -> int:
    closes = [c for r in (body.get("rates") or [])[-5:] if isinstance(r, dict) and (c := _number(r.get("close"))) is not None]
    return 0 if len(closes) < 5 else (closes[-1] > closes[0]) - (closes[-1] < closes[0])


def _decision(session: Session, run: AnalysisRun, votes: Mapping[str, sc.Vote]) -> sc.Decision | None:
    """None without a quote in the minute after the answers, or without ATR: counted by the caller."""
    body = _snapshot(run).get("body") or {}
    atr = _number((body.get("levels") or {}).get("atr14"))
    done = _utc(run.completed_at)  # type: ignore[arg-type]
    server = ((run.provenance or {}).get("market_data") or {}).get("broker_server")
    if not server:  # an unknown server never matches
        return None
    quotes: list[Quote] = [(_utc(t), b, a) for t, b, a in session.execute(
        select(MarketSnapshot.quote_time, MarketSnapshot.bid, MarketSnapshot.ask)
        .where(MarketSnapshot.instrument == sc.PROTOCOL["instrument"], MarketSnapshot.broker_server == server,
               MarketSnapshot.source == GATEWAY_SOURCE,
               MarketSnapshot.observed_at >= done, MarketSnapshot.observed_at <= done + TAIL + timedelta(minutes=2),
               MarketSnapshot.quote_time >= done, MarketSnapshot.quote_time <= END + TAIL,
               MarketSnapshot.bid > 0, MarketSnapshot.ask >= MarketSnapshot.bid)
        .order_by(MarketSnapshot.quote_time))]  # fmt: skip
    entry = _first(quotes, done, sc.PROTOCOL["entry"]["max_wait_seconds"])
    if entry is None or not atr or atr <= 0:
        return None
    t0, wait = entry[0], sc.PROTOCOL["exit"]["max_wait_seconds"]
    exits = {h: None if (q := _first(quotes, t0 + timedelta(minutes=h), wait)) is None else (q[1], q[2]) for h in sc.HORIZONS}
    return sc.Decision(run.id, t0, entry[1], entry[2], atr, votes, exits, _trend(body), minute_bars(quotes, t0))


def look(session: Session, username: str, now: datetime,
         fuse: Callable[[list[dict[str, Any]]], str] | None) -> dict[str, Any]:  # fmt: skip
    """The one look. The claim is committed before the first quote is read. Afterwards: the stored report, unchanged."""
    decision = _require_decision()
    if (stored := _record(session, "result")) is not None:
        return dict(stored["report"])
    frozen = _record(session, "freeze")
    if frozen is None:
        raise ScorecardClosed("the versions were not frozen before the start")
    if not _same_protocol(frozen):
        raise ScorecardClosed("the protocol, its scope or the decision changed after the freeze; the look was not used")
    if now < LOOK_FROM:
        raise ScorecardClosed(f"the one look opens at {LOOK_FROM.isoformat()}")
    if _record(session, "look") is not None:
        raise ScorecardClosed("the one look was used and failed: no report exists")
    oldest = _oldest_quote(session)
    if oldest is None or oldest > START:
        raise ScorecardClosed("the quote history no longer reaches the start (snapshot retention); the look was not used")
    _write(session, username, "look", {"claimed_at": now.isoformat(), "od07_decision": decision})
    session.commit()
    runs = _runs(session, START, END)
    outputs = _outputs(session, [r.id for r in runs])
    fused = _fused(session, [r.id for r in runs])
    votes = [_votes(run, outputs.get(run.id, []), fused.get(run.id), frozen) for run in runs]
    decisions = [d for run, v in zip(runs, votes, strict=True) if (d := _decision(session, run, v)) is not None]
    report = {**sc.evaluate(decisions, fuse=fuse), "od07_decision": decision, "period": sc.PROTOCOL["period"], "versions": {
        "agents": frozen["agents"], "run": frozen["run"]}, "scheduled_runs": len(runs),
        "runs_without_entry_quote_or_atr": len(runs) - len(decisions), "votes_in_all_scheduled_runs": _counts(votes),
        "context_seen": _context_seen(runs)}  # fmt: skip
    _write(session, username, "result", {"report": json.loads(as_text(report))})
    session.commit()  # stored before it is shown: a lost terminal or a full disk loses nothing
    return report


def as_text(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True, default=str)
