"""A5: evidence-based hypothesis tracking ``techi-hypothesis/1`` (``config_versions`` kind ``research_hypothesis``).

One document per hypothesis; every change is a NEW immutable version (library mode: published, audited, never edited
or deleted), so its whole history stays readable. No migration, no AI: hypotheses come from the operator, external
research or MT5 research (the AI diagnosis agent of the design needs a budget approval and is not built here).

Rules (fail closed):
* a hypothesis states a measurable ``prediction`` (metric, direction, size) and the observation that would
  ``falsify`` it;
* ``supported`` and ``rejected`` need at least one accepted, learning-eligible evidence record of a strategy version
  it ``applies_to``; synthetic or unknown evidence is refused (never fabricated support);
* status changes follow ``EDGES`` only; ``retired`` is final;
* OD-64: an idea is written down BEFORE a strategy exists. ``applies_to`` may be empty while it is ``proposed`` (or ends there); a test needs
  the versions it is about. ``study`` says beforehand how it will be judged; it is fixed with the first version and never edited;
* "supported" is a research statement, never a qualification, promotion, PAPER or DEMO permission.
The span classes of the design (D/V/C/H) wait for OD-18: until then every hypothesis records the evidence it cites,
and nothing here is generator-visible.
"""

from __future__ import annotations

import re
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryTrial, ResearchEvidence
from maq_api.permissions import Permission
from maq_api.research import method3
from maq_api.services import config_versions as cv

KIND: Final = "research_hypothesis"
FORMAT: Final = "techi-hypothesis/1"
STATUSES: Final = ("proposed", "under_test", "supported", "rejected", "retired")
EDGES: Final = {
    "proposed": {"under_test", "rejected", "retired"},
    "under_test": {"supported", "rejected", "retired"},
    "supported": {"under_test", "retired"},  # new evidence may reopen it
    "rejected": {"under_test", "retired"},
    "retired": set(),
}
NEEDS_EVIDENCE: Final = frozenset({"supported", "rejected"})
SOURCES: Final = ("operator", "external_research", "mt5_research", "campaign_ai")  # campaign_ai: an automated campaign's bounded improvement
DIRECTIONS: Final = ("increase", "decrease", "at_least", "at_most")
QUALIFICATION: Final = "a hypothesis is never a qualification, promotion, PAPER or DEMO permission"
SHA = re.compile(r"^[0-9a-f]{64}$")
#: how the idea will be judged, written before the test; every text is optional, a budget is a number of counted trials
STUDY_TEXT: Final = {"information": 500, "baseline": 500, "dataset": 200, "criteria": 1000, "stop_rule": 500}
MAX_TRIALS: Final = 100
_TEXT = {
    "title": 120,
    "family": 64,
    "mechanism": 2000,
    "falsification": 1000,
    "status_reason": 1000,
}


def _bad(message: str, field: str) -> cv.VersionError:
    return cv.VersionError(422, "invalid_hypothesis", message, field)


def _study(study: Any) -> None:
    if study is None:
        return
    if not isinstance(study, dict) or not study or set(study) - {*STUDY_TEXT, "trial_budget", "plan"}:
        raise _bad(f"study: {', '.join(STUDY_TEXT)}, trial_budget", "study")
    if "plan" in study:  # OD-70: useful effect, power and looks; not open yet
        if not method3.ACTIVATED:
            raise _bad("study.plan: research method 3 is not active", "study")
        try:
            method3.parse(study["plan"])
        except (TypeError, ValueError) as error:
            raise _bad(f"study.plan: {error}", "study") from None
    for name, limit in STUDY_TEXT.items():
        if name in study and (not isinstance(study[name], str) or not study[name].strip() or len(study[name]) > limit):
            raise _bad(f"study.{name}: 1..{limit} characters", "study")
    budget = study.get("trial_budget")
    if "trial_budget" in study and (type(budget) is not int or not 1 <= budget <= MAX_TRIALS):
        raise _bad(f"study.trial_budget: 1..{MAX_TRIALS} counted trials", "study")


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    allowed = {"format", "title", "family", "mechanism", "prediction", "falsification", "applies_to", "source",
               "status", "status_reason", "evidence_refs", "qualification", "study"}  # fmt: skip
    extra = set(content) - allowed
    if extra:
        raise _bad(f"unknown field {sorted(extra)[0]}", sorted(extra)[0])
    if content.get("format") != FORMAT:
        raise _bad("not a techi-hypothesis/1 document", "format")
    for name, limit in _TEXT.items():
        value = content.get(name)
        required = name in ("title", "mechanism", "falsification")
        if value is None and not required:
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise _bad(f"{name}: 1..{limit} characters", name)
    prediction = content.get("prediction")
    if not isinstance(prediction, dict) or set(prediction) != {"metric", "direction", "size"}:
        raise _bad("prediction: {metric, direction, size}", "prediction")
    if not isinstance(prediction["metric"], str) or not re.fullmatch(
        r"[a-z][a-z0-9_.]{1,63}", prediction["metric"]
    ):
        raise _bad(
            "prediction.metric: a diagnostics field path, e.g. summary.expectancy", "prediction"
        )
    if prediction["direction"] not in DIRECTIONS:
        raise _bad(f"prediction.direction: one of {', '.join(DIRECTIONS)}", "prediction")
    if not isinstance(prediction["size"], int | float) or isinstance(prediction["size"], bool):
        raise _bad("prediction.size: a number", "prediction")
    applies = content.get("applies_to")
    if not isinstance(applies, list) or not all(isinstance(a, str) and SHA.match(a) for a in applies):
        raise _bad("applies_to: strategy version ids (sha256)", "applies_to")
    if not applies and content.get("status") in ("under_test", "supported", "rejected"):
        raise _bad("applies_to: a test needs one or more strategy version ids (sha256)", "applies_to")
    _study(content.get("study"))
    if content.get("source") not in SOURCES:
        raise _bad(f"source: one of {', '.join(SOURCES)}", "source")
    status = content.get("status")
    if status not in STATUSES:
        raise _bad(f"status: one of {', '.join(STATUSES)}", "status")
    refs = content.get("evidence_refs") or []
    if not isinstance(refs, list) or not all(isinstance(r, str) and SHA.match(r) for r in refs):
        raise _bad("evidence_refs: evidence ids (sha256)", "evidence_refs")
    if refs:
        rows = {r.evidence_id: r for r in session.scalars(
            select(ResearchEvidence).where(ResearchEvidence.evidence_id.in_(refs)))}  # fmt: skip
        for ref in refs:
            row = rows.get(ref)
            if row is None:
                raise _bad(f"evidence {ref[:12]} is not accepted evidence", "evidence_refs")
            if not row.learning_eligible:
                raise _bad(
                    f"evidence {ref[:12]} is not learning-eligible (synthetic or no trades)",
                    "evidence_refs",
                )
            if row.strategy_version not in applies:
                raise _bad(f"evidence {ref[:12]} is of another strategy version", "evidence_refs")
    if status in NEEDS_EVIDENCE and not refs:
        raise _bad(
            f"{status} needs at least one accepted, learning-eligible evidence record",
            "evidence_refs",
        )
    if status in NEEDS_EVIDENCE and not content.get("status_reason"):
        raise _bad(f"{status} needs a status reason", "status_reason")
    if content.get("qualification") != QUALIFICATION:
        raise _bad("the qualification notice is fixed", "qualification")
    return {**content, "evidence_refs": sorted(set(refs)), "applies_to": sorted(set(applies))}


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research hypotheses",
                               permission=Permission.CONFIGURE))  # fmt: skip


def _key(session: Session) -> str:
    taken = {d["key"] for d in cv.documents(session, KIND)}
    n = len(taken) + 1
    while f"h-{n:04d}" in taken:
        n += 1
    return f"h-{n:04d}"


def _with_a_result(session: Session, versions: set[str]) -> set[str]:
    """The versions somebody could already have picked by their result: accepted evidence, or a recorded backtest."""
    return {*session.scalars(select(ResearchEvidence.strategy_version).where(ResearchEvidence.strategy_version.in_(versions))),
            *session.scalars(select(FactoryTrial.strategy_version_id).where(FactoryTrial.strategy_version_id.in_(versions), ~FactoryTrial.kind.startswith("evidence_", autoescape=True)))}


def create(session: Session, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    content = {"applies_to": [], **body, "format": FORMAT, "status": "proposed", "evidence_refs": body.get("evidence_refs") or [],
               "qualification": QUALIFICATION}  # fmt: skip
    content.pop("status_reason", None)
    if content.get("study") and (known := sorted(_with_a_result(session, {a for a in content["applies_to"] if isinstance(a, str)}))):
        raise _bad(f"applies_to: {known[0][:12]} already has a result; criteria are written before a test, not after it", "applies_to")
    row = cv.propose(session, actor, KIND, _key(session), content, note="hypothesis proposed")
    return cv.view(row)


def change_status(session: Session, actor: str, key: str, *, status: str, reason: str,
                  evidence_refs: list[str], base_version: int, applies_to: list[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """``applies_to`` names the versions that were written for the idea, once: when its test begins. Nobody may choose them after a result:
    a version that already has one is refused, here and in ``create`` for an idea that states its criteria."""
    latest = cv.latest_version(session, KIND, key)
    if latest == 0:
        raise cv.VersionError(404, "unknown_hypothesis", f"no hypothesis {key}")
    current = dict(cv.get_version(session, KIND, key, latest).content)
    if status not in EDGES.get(str(current.get("status")), set()):
        raise cv.VersionError(409, "invalid_transition", f"{current.get('status')} -> {status} is not allowed",
                              "status")  # fmt: skip
    if applies_to and (current.get("status"), status) != ("proposed", "under_test"):
        raise _bad("applies_to: the versions are named when the test begins, never later", "applies_to")
    if new := set(applies_to or []) - set(current.get("applies_to") or []):
        if evidence_refs:
            raise _bad("evidence_refs: a version that is named now has no result yet", "evidence_refs")
        if known := sorted(new & _with_a_result(session, new)):
            raise _bad(f"applies_to: {known[0][:12]} already has a result; an idea is not judged by a test that was read before", "applies_to")
    content = {**current, "status": status, "status_reason": reason,
               "applies_to": sorted(set(current.get("applies_to") or []) | set(applies_to or [])),
               "evidence_refs": sorted(set(current.get("evidence_refs") or []) | set(evidence_refs))}  # fmt: skip
    row = cv.propose(session, actor, KIND, key, content, base_version=base_version,
                     note=f"hypothesis {current.get('status')} -> {status}")  # fmt: skip
    return cv.view(row)


def listing(session: Session) -> list[dict[str, Any]]:
    """Every hypothesis at its latest version, with its version count (history: ``cv.history``)."""
    out = []
    for d in cv.documents(session, KIND):
        row = cv.get_version(session, KIND, d["key"], d["latest_version"])
        out.append({**cv.view(row), "versions": d["latest_version"]})
    return sorted(out, key=lambda r: str(r["key"]))
