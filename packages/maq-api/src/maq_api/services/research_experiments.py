"""OD-17 + OD-16: the immutable experiment and trial registry ``techi-experiment/1`` (``config_versions`` kind
``research_experiment``, library mode; no migration).

An experiment groups trials (accepted research evidence records) under a declared purpose, profile and hypotheses.
Every change is a new published version, and a new version may only APPEND trials: an existing trial entry is never
changed or removed (history is immutable; a wrong entry is corrected by a note in a later version, never by deletion).

Trial kinds (every selection-relevant trial counts in N_raw, ``research.trial_ledger``):
* ``independent_hypothesis``: the first test of a hypothesis;
* ``variant``: another rule set of the same hypothesis;
* ``optimization``: a parameter trial (each one counts: selection over parameters is selection);
* ``correlated``: an experiment re-using data or rules of another trial (counted; its correlation is reported);
* ``technical_rerun``: the SAME strategy version, configuration and dataset as its parent in this experiment (a
  reproduction): not counted again;
* ``stress_scenario`` (OD-39, ``techi-trial-accounting/2``): a pre-registered mandatory cost-stress run of its parent
  (the SAME strategy version, dataset and window, ANOTHER cost model). The claim must pass at every such scenario
  (conjunctive), so it adds no selection opportunity: counted in N_raw (an execution), not in N_sel. Its Sharpe is
  never the representative one (the parent's, the gating scenario, is).
* ``methodology_reevaluation`` (WA-1 design R, AQ #29, operator decision 2026-12-08): the SAME evaluation as its
  parent in this experiment (strategy version, dataset, window and cost model) re-run under an explicitly recorded
  methodology change (``campaigns`` ``methodology_change``, e.g. the gap policy). Every execution counts in N_raw;
  it is NEVER a new N_sel unit when the version already has a gating unit (it adds no selection opportunity: the
  version was already selected for the test); a version without one gets exactly one unit.
A record belongs to at most one experiment. RESEARCH-profile experiments are uncapped by declaration and never
promotion-eligible; DEPLOYMENT_PARITY experiments are judged with the live latch replay.
"""

from __future__ import annotations

import re
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchEvidence
from maq_api.permissions import Permission
from maq_api.research import profiles
from maq_api.services import config_versions as cv

KIND: Final = "research_experiment"
FORMAT: Final = "techi-experiment/1"
TRIAL_KINDS: Final = (
    "independent_hypothesis",
    "variant",
    "optimization",
    "correlated",
    "technical_rerun",
    "stress_scenario",
    "methodology_reevaluation",
)
PURPOSES: Final = ("development", "validation")
SHA = re.compile(r"^[0-9a-f]{64}$")
HYP = re.compile(r"^h-[0-9]{4,6}$")


def _bad(message: str, field: str) -> cv.VersionError:
    return cv.VersionError(422, "invalid_experiment", message, field)


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    allowed = {
        "format",
        "title",
        "purpose",
        "profile",
        "hypotheses",
        "trials",
        "selection_informed_by",
        "note",
    }
    extra = set(content) - allowed
    if extra:
        raise _bad(f"unknown field {sorted(extra)[0]}", sorted(extra)[0])
    if content.get("format") != FORMAT:
        raise _bad("not a techi-experiment/1 document", "format")
    title = content.get("title")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        raise _bad("title: 1..120 characters", "title")
    if content.get("purpose") not in PURPOSES:
        raise _bad(f"purpose: one of {', '.join(PURPOSES)}", "purpose")
    if content.get("purpose") == "validation":
        raise _bad(
            "validation experiments need a registered validation span (A6): none exists", "purpose"
        )
    if content.get("profile") not in profiles.PROFILES:
        raise _bad("profile: RESEARCH or DEPLOYMENT_PARITY (declared explicitly)", "profile")
    hyps = content.get("hypotheses") or []
    if not isinstance(hyps, list) or not all(isinstance(h, str) and HYP.match(h) for h in hyps):
        raise _bad("hypotheses: hypothesis keys (h-0001)", "hypotheses")
    informed = content.get("selection_informed_by") or []
    if not isinstance(informed, list) or not all(
        isinstance(s, str) and len(s) <= 64 for s in informed
    ):
        raise _bad("selection_informed_by: span ids", "selection_informed_by")
    trials = content.get("trials")
    if not isinstance(trials, list):
        raise _bad("trials: a list", "trials")
    ids = [t.get("evidence_id") for t in trials if isinstance(t, dict)]
    if len(ids) != len(trials) or len(set(ids)) != len(ids):
        raise _bad("each trial appears once", "trials")
    rows = {
        r.evidence_id: r
        for r in session.scalars(
            select(ResearchEvidence).where(ResearchEvidence.evidence_id.in_(ids))
        )
    }
    for t in trials:
        if set(t) - {"evidence_id", "kind", "parent", "note"}:
            raise _bad("trial: {evidence_id, kind, parent, note}", "trials")
        ev, kind, parent = t.get("evidence_id"), t.get("kind"), t.get("parent")
        if not isinstance(ev, str) or not SHA.match(ev) or ev not in rows:
            raise _bad(f"trial {str(ev)[:12]} is not accepted evidence", "trials")
        if kind not in TRIAL_KINDS:
            raise _bad(f"trial kind: one of {', '.join(TRIAL_KINDS)}", "trials")
        if kind == "technical_rerun":
            if parent not in ids or parent == ev:
                raise _bad("a technical rerun names its parent trial in this experiment", "trials")
            a, b = rows[ev], rows[parent]
            if (a.strategy_version, a.config_sha256, a.dataset_sha256) != (
                b.strategy_version,
                b.config_sha256,
                b.dataset_sha256,
            ):
                raise _bad(
                    "a technical rerun has the strategy, configuration and dataset of its parent",
                    "trials",
                )
        elif kind == "stress_scenario":
            if parent not in ids or parent == ev:
                raise _bad("a stress scenario names its gating trial in this experiment", "trials")
            a, b = rows[ev], rows[parent]
            same = (a.strategy_version, a.dataset_sha256, a.window_start, a.window_end) == (
                b.strategy_version, b.dataset_sha256, b.window_start, b.window_end)  # fmt: skip
            if not same or a.cost_model_sha256 == b.cost_model_sha256:
                raise _bad("a stress scenario has the strategy, dataset and window of its gating trial and another "
                           "cost model", "trials")  # fmt: skip
        elif kind == "methodology_reevaluation":
            if parent not in ids or parent == ev:
                raise _bad(
                    "a methodology re-evaluation names its earlier trial in this experiment",
                    "trials",
                )
            a, b = rows[ev], rows[parent]
            if (a.strategy_version, a.dataset_sha256, a.window_start, a.window_end, a.cost_model_sha256) != (
                    b.strategy_version, b.dataset_sha256, b.window_start, b.window_end, b.cost_model_sha256):  # fmt: skip
                raise _bad("a methodology re-evaluation has the strategy, dataset, window and cost model of its "
                           "earlier trial", "trials")  # fmt: skip
            if not _only_gap_policy_changed(session, a, b):
                raise _bad("a methodology re-evaluation re-runs the SAME job specification of its earlier trial "
                           "with only the gap policy changed (legacy -> current)", "trials")  # fmt: skip
        elif parent is not None and (not isinstance(parent, str) or parent not in ids):
            raise _bad("parent: a trial of this experiment", "trials")
    return content


def _only_gap_policy_changed(
    session: Session, child: ResearchEvidence, parent: ResearchEvidence
) -> bool:
    """WA-1 (T7): the two records' job specifications (``research_jobs`` by ``job_spec_sha256``) differ ONLY in the
    gap policy: the parent's is legacy (no ``gap_policy``; any ``attempt``), the child's carries the CURRENT policy
    (no ``attempt``) and is otherwise identical. Anything else (the same spec re-run, an engine-only change, another
    field changed, a record without a job spec) is not a methodology re-evaluation."""
    from maq_api.db.models import ResearchJob
    from maq_api.research import jobs

    if not child.job_spec_sha256 or not parent.job_spec_sha256:
        return False
    specs = {r.spec_sha256: dict(r.spec or {}) for r in session.scalars(select(ResearchJob).where(
        ResearchJob.spec_sha256.in_([child.job_spec_sha256, parent.job_spec_sha256])))}  # fmt: skip
    c, p = specs.get(child.job_spec_sha256), specs.get(parent.job_spec_sha256)
    if c is None or p is None or "gap_policy" in p or "attempt" in c:
        return False
    if c.get("gap_policy") != jobs.GAP_POLICY_CURRENT:
        return False
    child_rest = {k: v for k, v in c.items() if k != "gap_policy"}
    return child_rest == {k: v for k, v in p.items() if k != "attempt"}


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research experiments",
                               permission=Permission.CONFIGURE))  # fmt: skip


def _registered_elsewhere(session: Session, key: str | None) -> dict[str, str]:
    taken: dict[str, str] = {}
    for d in cv.documents(session, KIND):
        if d["key"] == key:
            continue
        content = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        for t in content.get("trials") or []:
            taken[t["evidence_id"]] = d["key"]
    return taken


def _no_double(session: Session, key: str | None, trials: list[dict[str, Any]]) -> None:
    taken = _registered_elsewhere(session, key)
    for t in trials:
        if t["evidence_id"] in taken:
            raise _bad(
                f"trial {t['evidence_id'][:12]} already belongs to {taken[t['evidence_id']]}",
                "trials",
            )


def create(session: Session, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    trials = [{k: v for k, v in t.items() if v is not None} for t in body.get("trials") or []]
    _no_double(session, None, trials)
    n = len(cv.documents(session, KIND)) + 1
    key = f"x-{n:04d}"
    content = {"format": FORMAT, "title": body["title"], "purpose": body["purpose"], "profile": body["profile"],
               "hypotheses": body.get("hypotheses") or [], "trials": trials,
               "selection_informed_by": body.get("selection_informed_by") or [], "note": body.get("note") or ""}  # fmt: skip
    return cv.view(cv.propose(session, actor, KIND, key, content, note="experiment registered"))


def append_trials(session: Session, actor: str, key: str, trials: list[dict[str, Any]], *, base_version: int,
                  note: str) -> dict[str, Any]:  # fmt: skip
    latest = cv.latest_version(session, KIND, key)
    if latest == 0:
        raise cv.VersionError(404, "unknown_experiment", f"no experiment {key}")
    current = dict(cv.get_version(session, KIND, key, latest).content)
    clean = [{k: v for k, v in t.items() if v is not None} for t in trials]
    _no_double(session, key, clean)
    content = {**current, "trials": [*current.get("trials", []), *clean], "note": note[:500]}
    return cv.view(
        cv.propose(
            session, actor, KIND, key, content, base_version=base_version, note="trials appended"
        )
    )


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        row = cv.get_version(session, KIND, d["key"], d["latest_version"])
        out.append({**cv.view(row), "versions": d["latest_version"]})
    return sorted(out, key=lambda r: str(r["key"]))


def _of_kind(session: Session, kind: str) -> set[str]:
    out: set[str] = set()
    for d in cv.documents(session, KIND):
        for t in (
            cv.get_version(session, KIND, d["key"], d["latest_version"]).content.get("trials") or []
        ):
            if t.get("kind") == kind:
                out.add(t["evidence_id"])
    return out


def reruns(session: Session) -> set[str]:
    """Evidence registered as technical reruns (counted once, through their parent)."""
    return _of_kind(session, "technical_rerun")


def reevaluations(session: Session) -> set[str]:
    """Evidence registered as methodology re-evaluations (N_raw executions; never a new N_sel unit for a version that
    already has one)."""
    return _of_kind(session, "methodology_reevaluation")


def stress_scenarios(session: Session) -> set[str]:
    """Evidence registered as mandatory stress scenarios (N_raw executions, never N_sel selection trials)."""
    return _of_kind(session, "stress_scenario")
