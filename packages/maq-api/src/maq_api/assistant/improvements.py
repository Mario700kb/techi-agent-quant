"""What became of a recommendation: the audit of its claims, the change, the commits, the tests, the release and the measurement after it.

Two parts, never mixed. ``improvement_register.json`` is reviewed text, shipped with the code like the knowledge register: a verdict per
claim with what was found. The rest is computed here on read: since when the release runs and what the platform recorded since then.
Nothing here says that a recommendation worked: written code is no success, and the operator records the end (``tasks.record_outcome``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AnalysisRun,
    FusionDecision,
    ScalpEvent,
    ScalpPosition,
    Signal,
    SignalPaperTrade,
    SystemEvent,
)

FORMAT: Final = "techi-improvement-register/1"
FILE: Final = Path(__file__).with_name("improvement_register.json")
MAX_ROWS: Final = 5000
GOLD: Final = "XAUUSD"
#: the first start of a release never changes once it is known: kept for each database, so that a list does not search it again
_FIRST: Final[WeakKeyDictionary[Engine, dict[str, datetime]]] = WeakKeyDictionary()

Text = Annotated[str, StringConstraints(min_length=3, max_length=900, strip_whitespace=True)]
Verdict = Literal["confirmed", "partly_confirmed", "not_confirmed"]
Measure = Literal["refusal_reasons", "scalping_limits", "provider_failures", "experiment_pairs"]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Finding(_Closed):
    claim: Text
    verdict: Verdict
    found: Text


class Measurement(_Closed):
    key: Measure
    question: Text
    #: what was recorded before the change, with its period
    baseline: Text
    #: cases that answer the question, needed before the figure says anything (pairs: of the present request, whenever it began)
    needs: int = Field(ge=1, le=1000)


class Improvement(_Closed):
    recommendation_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    issue: Annotated[str, StringConstraints(pattern=r"^AQ #\d+$")]
    reviewed: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    verdict: Verdict
    findings: tuple[Finding, ...] = Field(min_length=1, max_length=8)
    changes: tuple[Text, ...] = Field(default=(), max_length=8)
    #: proposed and deliberately not done, with the reason
    not_done: tuple[Text, ...] = Field(default=(), max_length=6)
    waits_for_operator: Text | None = None
    commits: tuple[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,40}$")], ...] = ()
    tests: tuple[Annotated[str, StringConstraints(pattern=r"^test_[a-z0-9_]+\.py::test_[a-z0-9_]+$")], ...] = ()
    release: Annotated[str, StringConstraints(pattern=r"^v\d{2}\.\d+\.\d+(?:-rc\d+)?$")] | None = None
    measurement: Measurement | None = None

    @model_validator(mode="after")
    def _rules(self) -> Self:
        if self.changes and not (self.tests and self.release):
            raise ValueError(f"{self.recommendation_id}: a change names its tests and its release")
        if self.measurement is not None and self.release is None:
            raise ValueError(f"{self.recommendation_id}: a measurement begins with a release")
        return self


class RestoreProof(_Closed):
    """The record of ``tools/release/restore_proof.sh`` for one real local set. Structure and counts only."""

    set: Annotated[str, StringConstraints(pattern=r"^\d{8}T\d{6}Z$")]
    verified_at: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")]
    tables: int
    revision: str
    seconds: float


class Register(_Closed):
    format: Literal["techi-improvement-register/1"]
    restore_proof: RestoreProof | None
    records: tuple[Improvement, ...]

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({r.recommendation_id for r in self.records}) != len(self.records):
            raise ValueError("a recommendation has one record")
        return self


@lru_cache(maxsize=1)
def load() -> Register:
    """Read at the first call, never at import: a broken file must not stop the api."""
    return Register.model_validate_json(FILE.read_text(encoding="utf-8"))


def of(recommendation_id: str) -> Improvement | None:
    return next((r for r in load().records if r.recommendation_id == recommendation_id), None)


# ---------------------------------------------------------------- since when, and what was recorded since
def installed_since(db: Session, release: str | None) -> datetime | None:
    """The first start of this release that the platform recorded. None: it never ran here."""
    if release is None:
        return None
    known = _FIRST.setdefault(db.get_bind().engine, {})
    if release in known:
        return known[release]
    start = db.scalar(select(func.min(SystemEvent.ts)).where(SystemEvent.code == "api_started", SystemEvent.details["release"].as_string() == release))
    # the events are kept to a number of rows; the analyses stay
    run = db.scalar(select(func.min(AnalysisRun.started_at)).where(AnalysisRun.provenance["code"]["release"].as_string() == release,
                                                                   AnalysisRun.simulated.is_(False)))  # fmt: skip
    first = min((x for x in (start, run) if x is not None), default=None)
    if first is not None:
        known[release] = first
    return first


def _refusals(db: Session, since: datetime) -> dict[str, Any]:
    from maq_api.services import paper_outcome

    r, f, s, t = AnalysisRun, FusionDecision, Signal, SignalPaperTrade
    ledger = (t.engine == "mt5", t.instrument == GOLD)
    traded = select(t.id).where(t.run_id == r.id, *ledger).exists()
    rows = db.execute(select(r.provenance["paper_trade"].label("paper"), s.risk_outcome, traded.label("traded"))
                      .join(f, f.run_id == r.id).outerjoin(s, s.run_id == r.id)
                      .where(r.started_at >= since, r.simulated.is_(False), r.instrument == GOLD, f.action.in_(("BUY", "SELL"))).limit(MAX_ROWS)).all()  # fmt: skip
    refused = [x for x in rows if not x.traded]
    codes = Counter(paper_outcome.why_not_opened(x.paper, x.risk_outcome) for x in refused)
    closed = db.execute(select(t.details["exit_evidence"].label("evidence")).where(t.closed_at >= since, t.status == "closed", *ledger).limit(MAX_ROWS))
    exits = [isinstance(x.evidence, Mapping) for x in closed]
    # the question is about refusals and exits: a decision that opened a position answers nothing yet
    return {"cases": len(refused) + len(exits), "directional_decisions": len(rows), "refused": len(refused), "refused_without_a_reason": codes["not_recorded"],
            "closed_trades": len(exits), "closed_without_exit_evidence": exits.count(False)}  # fmt: skip


def technical_refusals(db: Session, since: datetime, until: datetime | None = None) -> dict[str, Any]:
    """Scalping signals and intents stopped by ``overload`` or ``stream_unsettled``, by the limit and the cause they recorded."""
    e = ScalpEvent
    rows = db.execute(select(e.event, e.code, e.details["overload"].label("overload"), e.details["stream_unsettled"].label("stream"))
                      .where(e.at >= since, *([e.at < until] if until is not None else []), e.code.in_(("overload", "stream_unsettled")),
                             e.event.in_(("refused", "cancelled"))).order_by(e.id.desc()).limit(MAX_ROWS)).all()  # fmt: skip
    causes: Counter[tuple[str, str]] = Counter()
    for row in rows:
        facts = (row.overload if row.code == "overload" else row.stream) or {}
        causes[(row.code, limit_of(row.code, facts))] += 1
    unnamed = sum(n for (_, cause), n in causes.items() if cause == "not_recorded")
    return {"cases": len(rows), "without_a_named_limit": unnamed,
            "by_cause": [{"code": code, "cause": cause, "n": n} for (code, cause), n in causes.most_common()]}  # fmt: skip


def limit_of(code: str, facts: dict[str, Any]) -> str:
    """One closed word for what a refusal measured: for an overload which limit and where the time went."""
    if not facts:
        return "not_recorded"
    if code == "stream_unsettled":
        return str(facts.get("cause") or "not_recorded").split(":")[0]
    limit, spent, spans = facts.get("limit"), float(facts.get("seconds") or 0), facts.get("spans") or {}
    if limit == "between_passes" and float(facts.get("pass_seconds") or 0) >= spent / 2:  # the gap was the pass before it
        limit, spent = "pass_seconds", float(facts["pass_seconds"])
    if limit != "pass_seconds":
        return str(limit or "not_recorded")
    commit, cpu = sum(float(v) for k, v in spans.items() if k.endswith("_commit")), float(facts.get("cpu_seconds") or 0)
    share = "commit" if commit >= spent / 2 else "own_work" if cpu >= spent / 2 else "waiting"
    return f"pass_seconds_{share}"


def _limits(db: Session, since: datetime) -> dict[str, Any]:
    opened = db.scalar(select(func.count()).select_from(ScalpPosition).where(ScalpPosition.opened_at >= since))
    return {**technical_refusals(db, since), "positions_opened": int(opened or 0)}


def _providers(db: Session, since: datetime) -> dict[str, Any]:
    from maq_api.services import provider_failures

    found = provider_failures.summary(db, since)
    return {"cases": found["runs"], "partial_runs": found["partial_runs"], "failures": found["failures"][:12]}


def _pairs(db: Session, since: datetime) -> dict[str, Any]:
    from maq_api.fusion2 import results

    found = results.current_request(db)
    # an open or unusable pair answers nothing, and below the needed number every comparison stays closed
    return {"cases": max((p["pairs_evaluable"] or 0 for p in found["experiments"]), default=0), **found}


_MEASURES: Final[dict[str, Callable[[Session, datetime], dict[str, Any]]]] = {
    "refusal_reasons": _refusals, "scalping_limits": _limits, "provider_failures": _providers, "experiment_pairs": _pairs}  # fmt: skip


def view(db: Session, recommendation_id: str, *, measure: bool = False) -> dict[str, Any] | None:
    """``stage``: reviewed (nothing to change) / waiting_for_operator / implemented (not installed here) / measuring / measured. ``measured``
    only means that enough cases were recorded; whether the advice was right stays the operator's word."""
    found = of(recommendation_id)
    if found is None:
        return None
    body = found.model_dump(mode="json")
    since = installed_since(db, found.release)
    body["installed_since"] = since.isoformat() if since is not None else None
    if found.release is not None and since is None:
        stage = "implemented"
    elif found.waits_for_operator is not None:
        stage = "waiting_for_operator"
    else:
        stage = "reviewed" if found.measurement is None else "measuring"
    if measure and since is not None and found.measurement is not None:
        figures = _MEASURES[found.measurement.key](db, since)
        enough = figures["cases"] >= found.measurement.needs
        body["measured"] = {**figures, "enough": enough}
        if enough and stage == "measuring":
            stage = "measured"
    body["stage"] = stage
    return body
