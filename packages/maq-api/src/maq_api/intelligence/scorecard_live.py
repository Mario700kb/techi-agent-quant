"""The scorecard's live side: the data gate, the registration, the daily record and the report. Host commands only.

Live quotes lie in the protected window (OD-06 A); reading what happened after a decision needs a written operator decision
on OD-07 for exactly ``SCOPE``. ``OD07_DECISION`` is one reviewed constant, never a setting: it names the decision of 2026-12-27
and the one protocol it covers. Nothing before the first session after the registration is read. Were it None, ``register``,
``update`` and ``report`` would refuse before they read a quote. ``status`` never reads one: votes and versions only.

It is separate from ``counterfactual.FORWARD_DATA_POLICY`` (still None) and from the narrow OD-07 scope of AI Fusion 2.1:
approving one opens none of the others.

There is no end date and nothing waits for one. ``update`` records every session that is over, once: what each run answered, under which
version, and how far the price moved afterwards, in ATR (never a price). The quotes may then be pruned. ``report`` reads only these
records, any number of times, and the verdict allows for that (``scorecard.boundary``).

Models, prompts, the snapshot and the fusion may change at any time: every answer is counted under the version its run recorded. What a
change can break is the reading: ``status`` counts the runs of the last days without usable bars, a broker server, a pip size or
replayable fusion rules, and those left out, so that it is seen while it can still be repaired.

Records (``config_versions`` kind ``a7_scorecard``, audited, immutable): ``register`` and one ``session-<date>`` for every session.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    ConfigVersion,
    FusionDecision,
    MarketSnapshot,
    Operator,
)
from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import scorecard as sc
from maq_api.market_provenance import GATEWAY_SOURCE
from maq_api.permissions import Permission
from maq_api.scalping.schedule import closes_at, session_date, session_start
from maq_api.services import config_versions as cv
from maq_api.services.analysis import PROBABILITY_EPOCH, PROBABILITY_KEY

KIND: Final = "a7_scorecard"
#: the operator's written OD-07 decision for SCOPE (its reference and date), or None = closed
OD07_DECISION: Final[str | None] = (
    "OD-07 for the A7 decision scorecard, operator 2026-12-27, protocol "
    "621034c36f4491315a74ef4ca25c19256b49d74bb844832225e5fc0037de2cc4"
)

TAIL: Final = timedelta(minutes=max(sc.HORIZONS), seconds=sc.PROTOCOL["exit"]["max_wait_seconds"])
#: rows of every instrument, about 81,000 a day (2026-12-25): twelve days in which a session can still be recorded
MIN_RETENTION: Final = 1_000_000
STATUS_DAYS: Final = timedelta(days=7)

SCOPE: Final[dict[str, Any]] = {
    "decision": "OD-07, scope of the A7 decision scorecard only (a PROPOSAL until OD07_DECISION names the decision)",
    "instrument": "XAUUSD", "protocol": sc.SCHEMA,
    "quotes": {"table": "market_snapshots", "from": "the first session after the registration", "to": "open: until the operator ends it",
               "terminal": "primary (Intraday); never ea-scalping", "fields": ["bid", "ask", "quote_time"]},
    "votes": {"tables": ["analysis_runs", "agent_outputs", "fusion_decisions"], "from": "the first session after the registration"},
    "purpose": "measure continuously whether each agent knows the direction (its probability in every answer) and whether its calls pay "
               "their costs, while development goes on",
    "kept": "for each decision: the moves after it at 15, 60 and 240 minutes and the spread, in ATR, and the result of each agent's own "
            "simulated plan in R. No price and no quote",
    "excluded": ["every quote and decision before the registration, the 897 earlier gold analyses included",
                 "ticks, Scalping data, other instruments", *sc.PROTOCOL["forbidden_use"]],
    "isolation": ["host command only; no route, no scheduler, no dashboard", "the report holds aggregates: no price, no single decision",
                  "imported by no live, research or Learning module (tested)"],
    "after": "every recorded session counts as seen: it can never serve again as untouched data for an agent, a prompt or a fusion rule, "
             "and it is no evidence for a strategy",
    "end": "the operator can end it at any time; the records stay",
}  # fmt: skip


class ScorecardClosed(Exception):
    """Not allowed now; the message says why. Nothing was read."""


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("protocol_sha256") != sc.protocol_sha256() or content.get("kind") not in ("register", "session"):
        raise cv.VersionError(422, "invalid", "not a record of the current scorecard protocol", "protocol_sha256")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="A7 decision scorecard",
                               permission=Permission.CONFIGURE, audit_values=False))  # fmt: skip


def _require_decision() -> str:
    decision = OD07_DECISION
    if decision is None:
        raise ScorecardClosed("OD-07 is open: no operator decision covers these quotes. Nothing was read")
    return decision


def _record(session: Session, key: str) -> dict[str, Any] | None:
    latest = cv.latest_version(session, KIND, key)
    if not latest:
        return None
    row = cv.get_version(session, KIND, key, latest)
    return None if row is None else dict(row.content)


def _write(session: Session, username: str, key: str, kind: str, body: dict[str, Any]) -> None:
    actor = session.scalar(select(Operator.id).where(Operator.username == username))
    cv.propose(session, actor, KIND, key, {"kind": kind, "protocol_sha256": sc.protocol_sha256(), **body},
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
    """The fusion rules of a run: what the fused decision depends on besides the answers."""
    config = (run.provenance or {}).get("config") or {}
    return {"decision_epoch": config.get("decision_epoch"), "fusion_config_sha256": config.get("fusion_config_sha256"),
            "extra_agents": list(config.get("fusion_extra_agents") or []),
            "fusion_patch": ((run.provenance or {}).get("ai_profile") or {}).get("fusion_patch")}  # fmt: skip


def version_id(version: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(version, sort_keys=True, default=str).encode()).hexdigest()[:12]


#: when, and each subject's version of one run
Seen = tuple[str, Mapping[str, dict[str, Any]]]


def _versions_of(run: AnalysisRun, outputs: Sequence[AgentOutput]) -> dict[str, dict[str, Any]]:
    return {o.agent_id: agent_version(run, o) for o in outputs if o.agent_id in sc.AGENTS and _answered(o)} | {sc.FUSION: run_version(run)}


def _versions_seen(rows: Iterable[Seen]) -> dict[str, list[dict[str, Any]]]:
    """Every version of every subject in the order of its first answer, what changed against the one in force before it,
    and how often it came back."""
    seen: dict[str, dict[str, dict[str, Any]]] = {s: {} for s in sc.SUBJECTS}
    now: dict[str, dict[str, Any]] = {}
    for at, found in rows:
        for subject, detail in found.items():
            before = now.get(subject)
            row = seen[subject].get(key := version_id(detail))
            if row is None:
                old = before["detail"] if before else detail
                row = seen[subject][key] = {"version": key, "first": at, "answers": 0, "came_back": 0, "detail": detail,
                                            "changed": sorted(k for k in detail if detail[k] != old[k])}  # fmt: skip
            elif row is not before:
                row["came_back"] += 1
            row["last"], row["answers"], now[subject] = at, row["answers"] + 1, row
    return {s: list(v.values()) for s, v in seen.items()}


def _unreadable(runs: Sequence[AnalysisRun], replay: sc.Replay | None) -> dict[str, int | None]:
    """Runs that cannot be measured, or only in part: a changed snapshot or lost fusion rules."""
    return {
        "no_usable_bars": sum(_bars(run) is None for run in runs),
        "no_broker_server": sum(not _server(run) for run in runs),
        "no_pip_size": sum(not _pip(run) for run in runs),
        "fusion_rules_not_replayable": None if replay is None else sum(
            sc.rules_replay(replay, run_version(run)) is None for run in runs),
    }  # fmt: skip


def _shown_atr_differs(runs: Sequence[AnalysisRun]) -> int:
    """For information: the agents were shown another ATR than the unit of this measurement."""
    count = 0
    for run in runs:
        shown = _number(((_snapshot(run).get("body") or {}).get("levels") or {}).get("atr14"))
        own = _atr(run)
        count += shown is not None and own is not None and abs(shown - own) > 0.01 * own
    return count


def _context_seen(runs: Sequence[AnalysisRun]) -> dict[str, dict[str, int]]:
    """Beside the versions: the code build and the risk configuration (its entry limits are shown to the agents)."""
    build: Counter[str] = Counter()
    risk: Counter[str] = Counter()
    for run in runs:
        prov = run.provenance or {}
        build[str((prov.get("code") or {}).get("commit"))] += 1
        risk[str((prov.get("config") or {}).get("risk_config_sha256"))] += 1
    return {"code_commit": dict(build), "risk_config_sha256": dict(risk)}


#: real, finished XAUUSD M15 runs; ``_scheduled`` says which the schedule started
_MEASURED: Final = (AnalysisRun.simulated.is_(False), AnalysisRun.instrument == sc.PROTOCOL["instrument"],
                    AnalysisRun.timeframe == sc.PROTOCOL["timeframe"], AnalysisRun.completed_at.is_not(None))  # fmt: skip


def _scheduled(provenance: Any) -> bool:
    return ((provenance or {}).get("trigger") or {}).get("kind") == "schedule"


def _runs(session: Session, start: datetime, end: datetime) -> list[AnalysisRun]:
    rows = session.execute(
        select(AnalysisRun, AnalysisRequest.provenance).join(AnalysisRequest, AnalysisRequest.id == AnalysisRun.request_id)
        .where(*_MEASURED, AnalysisRun.started_at >= start, AnalysisRun.started_at < end).order_by(AnalysisRun.started_at)).all()  # fmt: skip
    return [run for run, prov in rows if _scheduled(prov)]


def _left_out(session: Session, start: datetime, end: datetime) -> dict[str, int]:
    """XAUUSD runs that are not measured, by the first reason: a schedule moved off M15 must not look like silence."""
    out: Counter[str] = Counter()
    for simulated, timeframe, done, prov in session.execute(
        select(AnalysisRun.simulated, AnalysisRun.timeframe, AnalysisRun.completed_at, AnalysisRequest.provenance)
        .outerjoin(AnalysisRequest, AnalysisRequest.id == AnalysisRun.request_id)
        .where(AnalysisRun.instrument == sc.PROTOCOL["instrument"], AnalysisRun.started_at >= start,
               AnalysisRun.started_at < end)):  # fmt: skip
        kind = ((prov or {}).get("trigger") or {}).get("kind")
        if simulated:
            out["simulated"] += 1
        elif kind != "schedule":
            out[f"trigger {kind}"] += 1
        elif timeframe != sc.PROTOCOL["timeframe"]:
            out[f"timeframe {timeframe}"] += 1
        elif done is None:
            out["not finished"] += 1
    return dict(out)


def _outputs(session: Session, run_ids: Sequence[str]) -> dict[str, list[AgentOutput]]:
    out: dict[str, list[AgentOutput]] = {}
    for k in range(0, len(run_ids), 500):
        for row in session.scalars(select(AgentOutput).where(AgentOutput.run_id.in_(run_ids[k : k + 500]))):
            out.setdefault(row.run_id, []).append(row)
    return out


def register(session: Session, username: str, now: datetime, retention: int, replay: sc.Replay | None) -> dict[str, Any]:
    """Fix the rules of the measurement, once. It fixes no model, prompt, context or fusion rule, and needs no date."""
    decision = _require_decision()
    if _record(session, "register") is not None:
        raise ScorecardClosed("the protocol is already registered")
    if retention < MIN_RETENTION:
        raise ScorecardClosed(f"the quote history keeps {retention} rows; the measurement needs {MIN_RETENTION}")
    runs = _runs(session, now - timedelta(days=7), now)[-1:]
    if not runs:
        raise ScorecardClosed("no scheduled run in the last 7 days: nothing shows that the runs can be read")
    broken = sorted(k for k, n in _unreadable(runs, replay).items() if n)
    if broken:
        raise ScorecardClosed(f"the latest scheduled run cannot be read in full: {', '.join(broken)}")
    body = {"od07_decision": decision, "scope": SCOPE, "registered_at": now.isoformat(), "checked_run": runs[0].id,
            "from": closes_at(now).isoformat()}  # fmt: skip
    _write(session, username, "register", "register", body)
    return body


# --------------------------------------------------------------------------- votes
def _number(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def _answered(output: AgentOutput) -> bool:
    return output.status == "ok" and output.action in ("BUY", "SELL", "HOLD")


def _pip(run: AnalysisRun) -> float | None:
    return _number(((_snapshot(run).get("body") or {}).get("stop_units") or {}).get("pip_size"))


def _server(run: AnalysisRun) -> str | None:
    return ((run.provenance or {}).get("market_data") or {}).get("broker_server") or None


def _probability(payload: Mapping[str, Any]) -> float | None:
    value = payload.get(PROBABILITY_KEY)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1 else None


def _asked(run: AnalysisRun) -> bool:
    return str((run.provenance or {}).get("request_epoch")).endswith(PROBABILITY_EPOCH)  # every agent of the run was asked


def _stated(votes: Sequence[Mapping[str, sc.Vote]]) -> dict[str, dict[str, int]]:
    """How many answers gave the probability, and how many different numbers: says nothing about being right."""
    out = {}
    for a in sc.AGENTS:
        said = [v.p_up for run in votes if (v := run.get(a)) is not None and v.status == "ok"]
        out[a] = {"answers": len(said), "given": sum(p is not None for p in said), "distinct": len({p for p in said if p is not None})}
    return out


def _votes(run: AnalysisRun, outputs: Sequence[AgentOutput], fused: str | None) -> dict[str, sc.Vote]:
    pip = _pip(run)
    votes: dict[str, sc.Vote] = {}
    for o in outputs:
        if o.agent_id not in sc.AGENTS:
            continue
        if not _answered(o):
            votes[o.agent_id] = sc.Vote("invalid")  # the fusion got no answer from it
            continue
        payload = o.payload if isinstance(o.payload, dict) else {}
        stop, target = _number(o.stop_loss_pips), _number(o.take_profit_pips)
        votes[o.agent_id] = sc.Vote(
            "ok", o.action, _number(o.confidence), stop * pip if stop and pip else None,
            target * pip if target and pip else None,
            _number(payload.get("ttl_minutes")), payload or None, version_id(agent_version(run, o)), _probability(payload))  # fmt: skip
    if fused is not None:
        action = fused if fused in sc.SIDES else "HOLD"
        votes[sc.FUSION] = sc.Vote("ok", action, version=version_id(run_version(run)))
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


def _recorded(session: Session) -> list[str]:
    """The recorded sessions, in order."""
    keys = session.scalars(select(ConfigVersion.doc_key).where(ConfigVersion.kind == KIND, ConfigVersion.doc_key.like("session-%")))
    return sorted({k.removeprefix("session-") for k in keys})


def _waiting(session: Session, start: datetime, now: datetime, done: Sequence[str]) -> list[str]:
    """Sessions with a finished scheduled run that are over (their last exit included) and not recorded yet. Reads times only."""
    over = now - TAIL - timedelta(minutes=5)
    days: dict[str, datetime] = {}
    for at, prov in session.execute(
        select(AnalysisRun.started_at, AnalysisRequest.provenance).join(AnalysisRequest, AnalysisRequest.id == AnalysisRun.request_id)
        .where(*_MEASURED, AnalysisRun.started_at >= start, AnalysisRun.started_at < now)):  # fmt: skip
        if _scheduled(prov) and closes_at(_utc(at)) <= over:
            days.setdefault(str(session_date(_utc(at))), _utc(at))
    return sorted(set(days) - set(done))


def status(session: Session, now: datetime, retention: int, replay: sc.Replay | None = None) -> dict[str, Any]:
    """What is recorded, what waits, and whether the runs of the last days can be read. Shows no price and no result."""
    registered = _record(session, "register")
    out: dict[str, Any] = {"schema": sc.SCHEMA, "protocol_sha256": sc.protocol_sha256(), "od07_decision": OD07_DECISION,
                           "registered": registered is not None, "retention_is_enough": retention >= MIN_RETENTION}  # fmt: skip
    since = now - STATUS_DAYS
    runs = _runs(session, since, now)
    outputs = _outputs(session, [r.id for r in runs])
    fused = _fused(session, [r.id for r in runs])
    votes = [_votes(r, outputs.get(r.id, []), fused.get(r.id)) for r in runs]
    out["last_7_days"] = {
        "decisions": len(runs), "context_seen": _context_seen(runs), "unreadable_runs": _unreadable(runs, replay),
        "runs_left_out": _left_out(session, since, now), "shown_atr_differs": _shown_atr_differs(runs),
        "versions_seen": _versions_seen((_utc(r.started_at).isoformat(), _versions_of(r, outputs.get(r.id, []))) for r in runs),
        "votes": _counts(votes), "probability": _stated([v for r, v in zip(runs, votes, strict=True) if _asked(r)])}  # fmt: skip
    if registered is None:
        return out
    done, oldest = _recorded(session), _oldest_quote(session)
    waiting = _waiting(session, datetime.fromisoformat(registered["from"]), now, done)
    return {**out, "from": registered["from"], "protocol_unchanged": _same_protocol(registered), "sessions_recorded": len(done),
            "last_session": done[-1] if done else None, "sessions_waiting": waiting,
            "waiting_beyond_the_quote_history": [d for d in waiting if oldest is None or str(session_date(oldest)) >= d]}  # fmt: skip


def _same_protocol(registered: Mapping[str, Any]) -> bool:
    return (registered["protocol_sha256"], registered["scope"], registered["od07_decision"]) == (
        sc.protocol_sha256(), json.loads(json.dumps(SCOPE)), OD07_DECISION)  # fmt: skip


def _fused(session: Session, run_ids: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k in range(0, len(run_ids), 500):
        out |= dict(session.execute(select(FusionDecision.run_id, FusionDecision.action)
                                    .where(FusionDecision.run_id.in_(run_ids[k : k + 500]))).tuples().all())  # fmt: skip
    return out


# --------------------------------------------------------------------------- the daily record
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


def _bars(run: AnalysisRun) -> list[tuple[float, float, float]] | None:
    """(high, low, close) of the last 15 completed bars, or None unless they are M15 bars in order: 15 minutes apart, at
    most four breaks (the daily close, a weekend, a gap)."""
    rows = (_snapshot(run).get("body") or {}).get("rates")
    if not isinstance(rows, list) or len(rows) < 15 or not all(isinstance(r, dict) for r in rows[-15:]):
        return None
    out: list[tuple[float, float, float]] = []
    times: list[datetime] = []
    for r in rows[-15:]:
        high, low, close = _number(r.get("high")), _number(r.get("low")), _number(r.get("close"))
        try:
            times.append(_utc(datetime.fromisoformat(str(r.get("time")).replace("Z", "+00:00"))))
        except ValueError:
            return None
        if high is None or low is None or close is None or not 0 < low <= close <= high:
            return None
        out.append((high, low, close))
    steps = [b - a for a, b in pairwise(times)]
    quarter = timedelta(minutes=15)
    return out if min(steps) >= quarter and sum(s == quarter for s in steps) >= 10 else None


def _atr(run: AnalysisRun) -> float | None:
    """The unit of the measurement: the mean of the last 14 true ranges. Its own formula, part of the protocol."""
    bars = _bars(run)
    if bars is None:
        return None
    value = sum(max(h, before) - min(low, before) for (_, _, before), (h, low, _) in pairwise(bars)) / 14
    return value if value > 0 else None


def _trend(run: AnalysisRun) -> int:
    closes = [b[2] for b in (_bars(run) or [])[-5:]]
    return (closes[-1] > closes[0]) - (closes[-1] < closes[0]) if closes else 0


def _decision(session: Session, run: AnalysisRun, votes: Mapping[str, sc.Vote]) -> sc.Decision | None:
    """None without a quote in the minute after the answers, or without usable bars: counted by the caller."""
    bars, atr = _bars(run), _atr(run)
    done = _utc(run.completed_at)  # type: ignore[arg-type]
    server = _server(run)
    if not server:  # an unknown server never matches
        return None
    quotes: list[Quote] = [(_utc(t), b, a) for t, b, a in session.execute(
        select(MarketSnapshot.quote_time, MarketSnapshot.bid, MarketSnapshot.ask)
        .where(MarketSnapshot.instrument == sc.PROTOCOL["instrument"], MarketSnapshot.broker_server == server,
               MarketSnapshot.source == GATEWAY_SOURCE,
               MarketSnapshot.observed_at >= done, MarketSnapshot.observed_at <= done + TAIL + timedelta(minutes=2),
               MarketSnapshot.quote_time >= done,
               MarketSnapshot.bid > 0, MarketSnapshot.ask >= MarketSnapshot.bid)
        .order_by(MarketSnapshot.quote_time))]  # fmt: skip
    entry = _first(quotes, done, sc.PROTOCOL["entry"]["max_wait_seconds"])
    if entry is None or bars is None or atr is None or abs(bars[-1][2] / entry[1] - 1) > 0.05:
        return None  # the last: bars in another unit than the quotes
    t0, wait = entry[0], sc.PROTOCOL["exit"]["max_wait_seconds"]
    exits = {h: None if (q := _first(quotes, t0 + timedelta(minutes=h), wait)) is None else (q[1], q[2]) for h in sc.HORIZONS}
    return sc.Decision(run.id, t0, entry[1], entry[2], atr, votes, exits, _trend(run), minute_bars(quotes, t0),
                       rules=run_version(run))  # fmt: skip


def _kept(run: AnalysisRun, votes: Mapping[str, sc.Vote], d: sc.Decision | None) -> dict[str, Any]:
    """One run as it is recorded: the answers under their versions, and what followed in ATR. Never a price."""
    row: dict[str, Any] = {"run": run.id, "at": _utc(run.started_at).isoformat(), "rules": version_id(run_version(run)),
                           "votes": {a: [v.status, v.action, v.confidence, v.version, v.p_up] for a, v in sorted(votes.items())}}  # fmt: skip
    if d is None:
        return {**row, "t0": None}
    scaled = {str(h): None if e is None else [round((x - d.bid) / d.atr, 6) for x in e] for h, e in d.exits.items()}
    return {**row, "t0": d.t0.isoformat(), "spread": round((d.ask - d.bid) / d.atr, 6), "fee_unit": round(1 / d.atr, 6), "exits": scaled,
            "trend": d.trend, "plans": {a: p for a in sc.AGENTS if (p := sc.plan_result(d, a)) is not None}}  # fmt: skip


def _again(row: Mapping[str, Any], versions: Mapping[str, Any], answers: Mapping[str, Mapping[str, Any]]) -> sc.Decision | None:
    """The recorded decision, in a scale where the price moves in ATR of the decision times its ATR in price units."""
    if row["t0"] is None:
        return None
    atr = 1 / row["fee_unit"]
    exits = {int(h): None if e is None else (e[0] * atr, e[1] * atr) for h, e in row["exits"].items()}
    votes = {a: sc.Vote(status, action, confidence, payload=answers.get(a), version=version, p_up=p_up)
             for a, (status, action, confidence, version, p_up) in row["votes"].items()}  # fmt: skip
    return sc.Decision(row["run"], datetime.fromisoformat(row["t0"]), 0.0, row["spread"] * atr, atr, votes, exits, row["trend"],
                       rules=versions[row["rules"]], planned=row["plans"])  # fmt: skip


def _registered(session: Session) -> dict[str, Any]:
    _require_decision()
    if (registered := _record(session, "register")) is None:
        raise ScorecardClosed("the protocol is not registered")
    if not _same_protocol(registered):
        raise ScorecardClosed("the protocol, its scope or the decision changed after the registration")
    return registered


def update(session: Session, username: str, now: datetime, replay: sc.Replay | None) -> dict[str, Any]:
    """Record every session that is over and not recorded, each once and in its own transaction. A quote that is gone or missing leaves
    its decision without a result, counted; a recorded session is never read again. A session that fails is named and does not stop the
    later ones; it is tried again the next time."""
    registered = _registered(session)
    start = datetime.fromisoformat(registered["from"])
    oldest = _oldest_quote(session)
    made, failed = [], []
    for day in _waiting(session, start, now, _recorded(session)):
        try:
            made.append(_record_session(session, username, day, start, now, oldest, replay))
        except Exception as error:
            session.rollback()
            failed.append({"session": day, "error": type(error).__name__})
    return {"recorded": made, "failed": failed, "sessions_recorded": len(_recorded(session))}


def _record_session(session: Session, username: str, day: str, start: datetime, now: datetime, oldest: datetime | None,
                    replay: sc.Replay | None) -> dict[str, Any]:  # fmt: skip
    noon = datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)
    first, last = max(start, session_start(noon) - timedelta(hours=1)), closes_at(noon)
    runs = [r for r in _runs(session, first, last) if str(session_date(_utc(r.started_at))) == day]
    outputs, fused = _outputs(session, [r.id for r in runs]), _fused(session, [r.id for r in runs])
    versions: dict[str, Any] = {}
    rows = []
    for run in runs:
        versions |= {version_id(v): v for v in _versions_of(run, outputs.get(run.id, [])).values()}
        votes = _votes(run, outputs.get(run.id, []), fused.get(run.id))
        rows.append(_kept(run, votes, _decision(session, run, votes)))
    body = {"session": day, "recorded_at": now.isoformat(), "versions": versions, "runs": rows,
            "quotes_reach_the_session": oldest is not None and oldest <= first, "unreadable_runs": _unreadable(runs, replay),
            "runs_left_out": _left_out(session, first, last), "shown_atr_differs": _shown_atr_differs(runs),
            "context_seen": _context_seen(runs)}  # fmt: skip
    _write(session, username, f"session-{day}", "session", json.loads(json.dumps(body)))
    session.commit()
    return {"session": day, "runs": len(rows), "without_result": sum(r["t0"] is None for r in rows)}


def _payloads(session: Session, run_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for k in range(0, len(run_ids), 500):
        for run_id, agent, payload in session.execute(
            select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.payload).where(AgentOutput.run_id.in_(run_ids[k : k + 500]))):
            if isinstance(payload, dict):
                out.setdefault(run_id, {})[agent] = payload
    return out


def _added(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for row in rows:
        for k, v in row.items():
            out[k] = _added([out.get(k) or {}, v]) if isinstance(v, dict) else (out.get(k) or 0) + (v or 0)
    return out


def report(session: Session, replay: sc.Replay | None) -> dict[str, Any]:
    """The measurement over every recorded session. Reads the records and the answers, never a quote; the same records always give the
    same figures."""
    registered = _registered(session)
    records = [r for day in _recorded(session) if (r := _record(session, f"session-{day}")) is not None]
    rows = [(row, rec["versions"]) for rec in records for row in rec["runs"]]
    answers = _payloads(session, [row["run"] for row, _ in rows]) if replay is not None else {}
    decisions = [d for row, versions in rows if (d := _again(row, versions, answers.get(row["run"], {}))) is not None]
    seen = _versions_seen((row["at"], {a: versions[v[3]] for a, v in row["votes"].items() if v[0] == "ok"}) for row, versions in rows)
    return {**sc.evaluate(decisions, replay=replay), "od07_decision": OD07_DECISION, "from": registered["from"],
            "sessions_recorded": [r["session"] for r in records], "scheduled_runs": len(rows),
            "runs_without_result": len(rows) - len(decisions), "versions_seen": seen,
            "sessions_with_pruned_quotes": [r["session"] for r in records if not r["quotes_reach_the_session"]],
            "unreadable_runs": _added(r["unreadable_runs"] for r in records), "runs_left_out": _added(r["runs_left_out"] for r in records),
            "shown_atr_differs": sum(r["shown_atr_differs"] for r in records), "context_seen": _added(r["context_seen"] for r in records)}  # fmt: skip


def as_text(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True, default=str)
