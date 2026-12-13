"""Workstream 3: the automatic strategy lifecycle policy ``techi-lifecycle-policy/1`` (2026-12-07).

ONE declarative policy (``STEPS`` / ``GATES``) that says, for every lifecycle step, whether the EXISTING research
orchestrator performs it automatically or whether it waits for a gate, and which gate. The campaign tick
(``campaigns.tick``) already automates everything inside one campaign; ``advance`` adds the linked, zero-AI
transitions of a FINISHED campaign that were operator buttons before:

* the linked recovery campaign of technically failed jobs (``campaigns.recovery_body``: no AI, the same evaluation,
  successful evidence reused), created AND started, at most ``MAX_AUTOMATIC_RECOVERIES`` deep;
* the H9 robustness resumption (``campaigns.robustness_body``: no AI, development evidence reused), created AND
  started only when ``campaigns.robustness_datasets`` lists a compatible REGISTERED development dataset.

It is not a second engine: no scheduler, no service, no own state. The worker calls it next to ``tick`` (same process,
same store); everything it does goes through the existing campaign functions and their validation, and is recorded as
append-only campaign events (actor ``research-orchestrator``, the operator who opted in at creation as the writer).

Never automatic: a continuation (a NEW paid AI budget and model), protected validation (hold-out / V data),
promotion (``mark_paper_eligible`` / ``mark_demo_eligible``), PAPER / DEMO activation, every lock, the native Windows
Strategy Tester run and its evidence import (gate ``native_evidence``; F2), and a methodology
change (WA-1 design R: the bodies are built without ``gap_policy``, so a linked child keeps its parent's evaluation;
only the operator-created recovery / robustness body records a ``methodology_change``). Opt-in per
campaign (``lifecycle`` recorded at creation, default ON for new campaigns); a campaign WITHOUT the field (every
campaign recorded before this policy, rc-0021 included) behaves exactly as before and is never advanced.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.services import config_versions as cv

FORMAT: Final = "techi-lifecycle-policy/1"
DEFAULT_AUTOMATIC: Final = True  # new campaigns created through the normal create path (absent field = old behaviour)
ACTOR: Final = "research-orchestrator"
MAX_AUTOMATIC_RECOVERIES: Final = 2  # automatic recovery campaigns along one chain (attempts 2 and 3); never a loop
AUTOMATIC, GATE = "automatic", "gate"
FINISHED: Final = ("completed", "stopped_limit")
EVENT: Final = "lifecycle_automatic"  # one automatic transition (parent and child)
SETTLED: Final = "lifecycle_settled"  # the automation looked at a finished campaign: what it did and what waits
KEYS: Final = frozenset({"automatic", "policy", "inherited_from"})
#: MI-W2: the next step of a finished Local campaign (no AI continuation is its default: Local research has no AI budget)
LOCAL_REVIEW: Final = ("local research makes no AI request and has no AI continuation: review the results; any new "
                       "campaign is the operator's decision")

#: gate -> what it takes (never lifted by the orchestrator)
GATES: Final[dict[str, str]] = {
    "operator_start": "The operator creates the research campaign, selects the AI agent (model), its budget and limits, "
                      "and starts it (reauth).",
    "operator_ai_budget": "A new paid AI budget and model: Continue Research is an operator decision (reauth); never "
                          "created automatically.",
    "dataset_admission": "A compatible registered development (D) dataset: datasets are registered only by the "
                         "operator's host command.",
    "operator_recovery": "The automatic recovery attempts are used up: a further recovery is an operator decision.",
    "protected_validation": "Protected validation (sealed hold-out, V data): the host command factory "
                            "holdout-evaluate only; never automatic.",
    "promotion_approval": "mark_paper_eligible / mark_demo_eligible: factory/promotion request -> decision with a "
                          "fresh reauth.",
    "trading_activation": "PAPER / DEMO start and enrolment are operator actions; the maq_core.safety locks are never "
                          "lifted.",
    "native_evidence": "The operator runs the Windows Strategy Tester package and imports the native evidence by host "
                       "command (research.importer); a Windows run is never automatic.",
}  # fmt: skip

#: the lifecycle steps in order (the lifecycle trace's eleven steps + the linked campaign records)
STEPS: Final[tuple[dict[str, Any], ...]] = (
    {"id": "campaign", "automation": GATE, "gate": "operator_start",
     "performed_by": "operator: create (model, budget, limits) and start"},
    {"id": "origin", "automation": AUTOMATIC, "gate": None,
     "performed_by": "tick: AI generation request queued, answered by the api AI step within the campaign's "
                     "operator-authorized AI budget (or the registered versions)"},
    {"id": "development", "automation": AUTOMATIC, "gate": None,
     "performed_by": "tick: plan and submit on the D development dataset; research worker (sandbox)"},
    {"id": "combined_stress", "automation": AUTOMATIC, "gate": None,
     "performed_by": "tick: mandatory stress scenarios with the development screen"},
    {"id": "robustness", "automation": AUTOMATIC, "gate": None, "blocked_gate": "dataset_admission",
     "performed_by": "tick: second D source for development passes; an unavailable stage resumes automatically "
                     "only on a compatible registered dataset"},
    {"id": "learning", "automation": AUTOMATIC, "gate": None,
     "performed_by": "tick: improvement rounds and Python exploration within the campaign's budget, limits and "
                     "stop rules; lessons derived on read"},
    {"id": "candidate", "automation": AUTOMATIC, "gate": None,
     "performed_by": "tick completion: deterministic ranking (never AI)"},
    {"id": "recovery", "automation": AUTOMATIC, "gate": None, "blocked_gate": "operator_recovery",
     "performed_by": "lifecycle advance: linked recovery campaign of technically failed jobs, created and started "
                     "(no AI, same evaluation, successful evidence reused)"},
    {"id": "robustness_resumption", "automation": AUTOMATIC, "gate": None, "blocked_gate": "dataset_admission",
     "performed_by": "lifecycle advance: linked robustness resumption on a compatible registered D dataset, "
                     "created and started (no AI, development evidence reused)"},
    {"id": "continuation", "automation": GATE, "gate": "operator_ai_budget",
     "performed_by": "operator: Continue Research with a new model and AI budget"},
    {"id": "qualification", "automation": GATE, "gate": "protected_validation",
     "automatic_part": "the research qualification stage is derived on read (research.qualification)",
     "performed_by": "formal qualification: sealed hold-out through factory/holdout (host command)"},
    {"id": "validation", "automation": GATE, "gate": "protected_validation",
     "performed_by": "operator: validation on V data (research validator); never automatic"},
    {"id": "native_acceptance", "automation": GATE, "gate": "native_evidence",
     "automatic_part": "compare techi-native-vs-python/1 within the declared tolerances after import (derived on "
                       "read, research.native.accepted)",
     "performed_by": "operator: Windows Strategy Tester run + evidence import; required before a qualified PAPER "
                     "start and mark_demo_eligible"},
    {"id": "paper", "automation": GATE, "gate": "promotion_approval",
     "automatic_part": "exploratory PAPER eligibility is recorded at completion (a record, never an enrolment)",
     "performed_by": "factory/promotion approval (mark_paper_eligible); PAPER start is trading activation"},
    {"id": "demo", "automation": GATE, "gate": "promotion_approval",
     "performed_by": "factory/promotion approval (mark_demo_eligible); a record that lifts no lock"},
)  # fmt: skip
BY_ID: Final = {s["id"]: s for s in STEPS}
NEVER_AUTOMATIC: Final = ("continuation (new AI budget)", "hold-out / V-data validation", "mark_paper_eligible",
                          "mark_demo_eligible", "PAPER / DEMO start or enrolment", "any maq_core.safety lock",
                          "native Windows Strategy Tester run and evidence import")  # fmt: skip


def policy() -> dict[str, Any]:
    """The policy as data (API and dashboard)."""
    return {"format": FORMAT, "default_automatic": DEFAULT_AUTOMATIC, "actor": ACTOR,
            "max_automatic_recoveries": MAX_AUTOMATIC_RECOVERIES, "steps": [dict(s) for s in STEPS],
            "gates": dict(GATES), "never_automatic": list(NEVER_AUTOMATIC)}  # fmt: skip


def step(step_id: str) -> dict[str, Any]:
    """automation / gate of one step (an unknown step is a gate: fail closed)."""
    found = BY_ID.get(step_id)
    if found is None:
        return {"id": step_id, "automation": GATE, "gate": "operator_start"}
    return {"id": step_id, "automation": found["automation"], "gate": found["gate"]}


def automatic(content: Mapping[str, Any]) -> bool:
    """Opted in at creation (absent = the behaviour before this policy)."""
    value = content.get("lifecycle")
    return isinstance(value, Mapping) and value.get("automatic") is True and value.get("policy") == FORMAT


def problem(value: Any) -> str | None:
    """The validation of the recorded field (``campaigns._validate``)."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or not {"automatic", "policy"} <= set(value) <= KEYS \
            or not isinstance(value["automatic"], bool) or value["policy"] != FORMAT \
            or ("inherited_from" in value and not re.fullmatch(r"rc-[0-9]{4,6}", str(value["inherited_from"]))):  # fmt: skip
        return f"lifecycle: {{automatic: true|false}} ({FORMAT})"
    return None


def _parent_key(spec: Mapping[str, Any]) -> str | None:
    for link in (spec.get("recovery"), spec.get("continuation"), (spec.get("robustness") or {}).get("substitution")):
        if isinstance(link, Mapping) and link.get("of"):
            return str(link["of"])
    return None


def recorded(session: Session, spec: Mapping[str, Any], *, linked: bool) -> dict[str, Any] | None:
    """The ``lifecycle`` field a new campaign records (``campaigns.create``).

    A linked campaign (recovery / continuation / robustness resumption, built by the server) inherits its parent's
    opt-in and ignores anything in the body; a parent without it gives a child without it. A normal campaign takes
    the operator's ``{automatic: bool}`` or, absent, ``DEFAULT_AUTOMATIC``; any other shape is refused."""
    from maq_api.research import campaigns

    if linked:
        parent = _parent_key(spec)
        if parent is None:
            return None
        try:
            _, content = campaigns.latest(session, parent)
        except cv.VersionError:
            return None
        return {"automatic": True, "policy": FORMAT, "inherited_from": parent} if automatic(content) else None
    raw = spec.get("lifecycle")
    if raw is None:
        return {"automatic": DEFAULT_AUTOMATIC, "policy": FORMAT}
    if not isinstance(raw, Mapping) or not {"automatic"} <= set(raw) <= {"automatic", "policy"} \
            or not isinstance(raw["automatic"], bool) or raw.get("policy", FORMAT) != FORMAT:  # fmt: skip
        raise cv.VersionError(422, "invalid_campaign", f"lifecycle: {{automatic: true|false}} ({FORMAT}); "
                              "inherited_from is set only by the server for linked campaigns", "lifecycle")  # fmt: skip
    return {"automatic": raw["automatic"], "policy": FORMAT}


# ---------------------------------------------------------------------------- automation (called next to the tick)
def datasets_fingerprint(session: Session) -> str:
    """The registered datasets (key + latest version): a robustness resumption waiting for a dataset is looked at
    again only when this changes."""
    from maq_api.services import research_datasets

    docs = sorted((str(d["key"]), int(d["latest_version"])) for d in cv.documents(session, research_datasets.KIND))
    return hashlib.sha256(repr(docs).encode()).hexdigest()[:16]


def recovery_depth(session: Session, content: Mapping[str, Any]) -> int:
    """How many recovery campaigns precede ``content`` on its chain (0 for an original campaign)."""
    from maq_api.research import campaigns

    depth, current = 0, content
    while isinstance(current.get("recovery"), Mapping) and depth < 25:
        depth += 1
        try:
            _, current = campaigns.latest(session, str(current["recovery"]["of"]))
        except cv.VersionError:
            break
    return depth


def _local(content: Mapping[str, Any]) -> bool:
    """MI-W2: a Local algorithmic research campaign (no AI request, no AI budget)."""
    generation = content.get("generation")
    return isinstance(generation, Mapping) and generation.get("research_mode") == "local"


def _did(content: Mapping[str, Any], step_id: str) -> bool:
    return any(e.get("event") == EVENT and e.get("step") == step_id for e in content.get("events") or [])


def _last_settled(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((e for e in reversed(content.get("events") or []) if e.get("event") == SETTLED), None)


def _create_and_start(session: Session, actor: str, parent: str, body: dict[str, Any], step_id: str, reason: str,
                      at: str) -> str:  # fmt: skip
    """The linked campaign through the existing create path (validated, opt-in inherited), then started."""
    from maq_api.research import campaigns

    made = campaigns.create(session, actor, body, linked=True)
    child = str(made["key"])
    version, content = campaigns.latest(session, child)
    if content["status"] != "draft" or not automatic(content):  # never start a child that did not inherit
        raise cv.VersionError(409, "lifecycle_not_inherited", f"{child} did not inherit the automatic lifecycle")
    content = {**content, "status": "running",
               "events": [*content["events"], {"at": at, "event": "start", "actor": ACTOR, "policy": FORMAT,
                                               "automatic": step_id, "of": parent, "reason": reason}]}  # fmt: skip
    campaigns._write(session, actor, child, content, f"lifecycle: automatic {step_id} of {parent} started", version)
    return child


def advance(session: Session, key: str, *, store: Any, now: datetime | None = None) -> list[str]:
    """One idempotent automatic step for a FINISHED, opted-in campaign; returns what it did (empty: nothing).

    Safe to repeat: every transition happens once (recorded events, the existing ``_open_recovery`` /
    ``_open_robustness`` checks) and the whole step is one savepoint written with ``base_version`` (a conflict rolls
    back the child too and is retried at the next call). It never asks AI, never touches the hold-out, promotion,
    PAPER / DEMO or a lock, and never creates a continuation (recorded as the waiting ``operator_ai_budget`` gate)."""
    from maq_api.research import campaigns

    base_version, content = campaigns.latest(session, key)
    if not automatic(content) or content["status"] not in FINISHED:
        return []
    fingerprint = datasets_fingerprint(session)
    settled = _last_settled(content)
    if settled is not None and (settled.get("final") or settled.get("datasets") == fingerprint):
        return []
    actor = str(cv.get_version(session, campaigns.KIND, key, 1).created_by or "")
    if not actor:  # the operator who opted in writes (and authorized) every step; none: nothing happens
        return []
    at = campaigns._iso(now or campaigns._now())
    index = store.index()
    done: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    final = True
    current = "recovery"
    try:
        with session.begin_nested():
            planned, _, state = campaigns._planned_state(session, content, index)
            # the ONE recoverable rule (campaigns.summary / recovery_body): an evaluation with evidence in any attempt
            # is reused, never recovered again
            recoverable = campaigns._without_evidence(session, campaigns._recoverable(planned, state, content))
            if recoverable:
                if campaigns._open_recovery(session, key) or _did(content, "recovery"):
                    pass  # recovered already (automatically or by the operator); an operator cancellation is final
                elif recovery_depth(session, content) >= MAX_AUTOMATIC_RECOVERIES:
                    waiting.append({"step": "recovery", "gate": "operator_recovery",
                                    "detail": f"{len(recoverable)} technically failed job(s) after "
                                              f"{MAX_AUTOMATIC_RECOVERIES} automatic recovery attempts"})  # fmt: skip
                else:
                    reason = f"{len(recoverable)} technically failed job(s) without evidence"
                    child = _create_and_start(session, actor, key, campaigns.recovery_body(session, key, index),
                                              "recovery", reason, at)  # fmt: skip
                    done.append({"step": "recovery", "created": child, "reason": reason})
            else:
                current = "robustness_resumption"
                rob = content.get("robustness") or {}
                if rob.get("enabled") and not rob.get("substitution") and not _did(content, current) \
                        and not campaigns._open_robustness(session, key):  # fmt: skip
                    versions = campaigns.robustness_pending(campaigns.evaluate(session, content, planned, state))
                    offered = sorted(campaigns.robustness_datasets(session, content, versions),
                                     key=lambda d: str(d["key"])) if versions else []  # fmt: skip
                    if offered:
                        dataset = str(offered[0]["sha256"])
                        reason = (f"robustness pending for {len(versions)} development candidate(s); compatible "
                                  f"registered dataset {offered[0]['key']}")  # fmt: skip
                        child = _create_and_start(session, actor, key,
                                                  campaigns.robustness_body(session, key, index, dataset),
                                                  current, reason, at)  # fmt: skip
                        done.append({"step": current, "created": child, "reason": reason, "dataset": dataset})
                    elif versions:
                        final = False  # looked at again when the registered datasets change
                        waiting.append({"step": current, "gate": "dataset_admission",
                                        "detail": f"no compatible registered dataset for {len(versions)} "
                                                  "development candidate(s)"})  # fmt: skip
            current = "continuation"
            if (content.get("generation") or {}).get("templates") and not _local(content) \
                    and not campaigns._open_continuation(session, key):  # MI-W2: Local research waits for no AI budget
                waiting.append({"step": "continuation", "gate": "operator_ai_budget",
                                "detail": "Continue Research needs a new model and AI budget (operator)"})  # fmt: skip
            record = {"at": at, "event": SETTLED, "actor": ACTOR, "policy": FORMAT, "waiting": waiting,
                      "datasets": fingerprint, "final": final}  # fmt: skip
            if settled is not None and not done and settled.get("waiting") == waiting and not final:
                record["note"] = "registered datasets changed; still waiting"
            events = [{"at": at, "event": EVENT, "actor": ACTOR, "authorized_by": actor, "policy": FORMAT, **d}
                      for d in done]  # fmt: skip
            campaigns._write(session, actor, key, {**content, "events": [*content["events"], *events, record]},
                             f"lifecycle: {', '.join(d['step'] for d in done) or 'settled'}", base_version)  # fmt: skip
    except cv.VersionError as error:
        if error.code in ("version_conflict", "unchanged"):
            return ["conflict"]  # another writer was first: the next call re-reads and decides again
        return _refused(session, key, actor, current, error, at, fingerprint)
    return [f"{d['step']}:{d['created']}" for d in done] or ["settled"]


def _refused(session: Session, key: str, actor: str, step_id: str, error: cv.VersionError, at: str,
             fingerprint: str) -> list[str]:  # fmt: skip
    """A step the campaign rules refused (never a conflict): recorded once as an operator gate, never retried."""
    from maq_api.research import campaigns

    try:
        with session.begin_nested():
            base_version, content = campaigns.latest(session, key)
            gate = "dataset_admission" if step_id == "robustness_resumption" else (
                "operator_ai_budget" if step_id == "continuation" else "operator_recovery")
            record = {"at": at, "event": SETTLED, "actor": ACTOR, "policy": FORMAT, "final": True,
                      "datasets": fingerprint, "waiting": [{"step": step_id, "gate": gate,
                                                            "detail": f"refused: {error.code}: {error.message}"[:300]}]}  # fmt: skip
            campaigns._write(session, actor, key, {**content, "events": [*content["events"], record]},
                             f"lifecycle: {step_id} refused ({error.code})", base_version)  # fmt: skip
    except cv.VersionError:
        return ["conflict"]
    return [f"refused:{step_id}:{error.code}"]


# ---------------------------------------------------------------------------- read side
def _has_evaluated_version(content: Mapping[str, Any], summary: Mapping[str, Any]) -> bool:
    """v03.14.1: the continuation rule of ``campaigns._continuable`` (a version with a development-screen merit), read
    from the recorded evaluations, else the summary's."""
    from maq_api.research import campaigns

    recorded = content.get("outcome")
    outcome: Mapping[str, Any] = recorded if isinstance(recorded, Mapping) else {}
    evals = outcome.get("evaluations") if "evaluations" in outcome else summary.get("evaluations")
    if evals is None:
        return True  # unknown (an outcome recorded before it carried evaluations): the earlier behaviour
    return any(campaigns.run_merit(evals, v) is not None for v in campaigns.strategies(content))


def _has_parent_sample(content: Mapping[str, Any], summary: Mapping[str, Any]) -> bool:
    """SF21-J1: at least one evaluated version reaches the evolution parent sample (``campaigns.parent_sample``, the
    G5 trade floor in every development run). A necessary condition of continuation eligibility (the full policy
    lives in ``campaigns.continuation_parents``); unknown evaluations keep the earlier behaviour (True)."""
    from maq_api.research import campaigns

    recorded = content.get("outcome")
    outcome: Mapping[str, Any] = recorded if isinstance(recorded, Mapping) else {}
    evals = outcome.get("evaluations") if "evaluations" in outcome else summary.get("evaluations")
    if evals is None:
        return True
    floor = campaigns.parent_sample()
    for version in campaigns.strategies(content):
        merit = campaigns.run_merit(evals, version)
        if merit is not None and int(merit.get("trades_min") or 0) >= floor:
            return True
    return False


def linked_children(session: Session, key: str) -> list[dict[str, Any]]:
    """F25: the campaigns linked UNDER ``key`` (recovery / continuation / robustness resumption), oldest first: their
    stage (status), the cost ceilings they run under (``max_ai_usd`` 0 = zero-AI, ``max_backtests``) and whether the
    lifecycle automation created them (``automatic``: a recorded ``lifecycle_automatic`` event of ``key`` names the
    child). Read only; derived from the recorded links, never stored."""
    from maq_api.research import campaigns

    try:
        _, content = campaigns.latest(session, key)
    except cv.VersionError:
        return []
    created = {str(e.get("created")) for e in content.get("events") or [] if e.get("event") == EVENT}
    out: list[dict[str, Any]] = []
    for row in cv.latest_rows(session, campaigns.KIND):
        child = row.content
        link = campaigns.link_of(child)
        if link is None or link[1] != key:
            continue
        limits = child.get("limits") or {}
        found = child.get("outcome")
        outcome: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
        out.append({"key": str(row.doc_key), "relation": link[0], "name": child.get("name"),
                    "status": child.get("status"), "automatic": str(row.doc_key) in created,
                    "zero_ai": not limits.get("max_ai_usd"), "max_ai_usd": limits.get("max_ai_usd"),
                    "max_backtests": limits.get("max_backtests"), "result": outcome.get("result")})  # fmt: skip
    return sorted(out, key=lambda c: c["key"])


def campaign_view(content: Mapping[str, Any], summary: Mapping[str, Any]) -> dict[str, Any]:
    """The automation state of one campaign for the dashboard: opt-in, linked steps, automatic events and the next
    automatic action or the waiting gate. Read only."""
    auto = automatic(content)
    status = str(content.get("status"))
    res = summary.get("robustness_resumption") or None
    recoverable = int(summary.get("recoverable") or 0)
    nxt: dict[str, Any]
    manual = "operator"  # automation off (a campaign recorded before the policy, or opted out): an operator button
    if status == "draft":
        nxt = {"kind": GATE, "step": "campaign", "gate": "operator_start", "detail": "start the campaign"}
    elif status == "paused":
        nxt = {"kind": GATE, "step": "campaign", "gate": "operator_start", "detail": "resume the campaign"}
    elif status == "running":
        nxt = {"kind": AUTOMATIC, "step": "development", "gate": None,
               "detail": "the research orchestrator advances the campaign (generation, backtests, robustness, "
                         "learning, ranking)"}  # fmt: skip
    elif status == "cancelled":
        nxt = {"kind": "none", "step": None, "gate": None, "detail": "cancelled"}
    elif recoverable > 0 and not summary.get("recovered_by"):
        nxt = {"kind": AUTOMATIC if auto else manual, "step": "recovery", "gate": None,
               "detail": f"{recoverable} technically failed job(s): linked recovery campaign"}
    elif res and not res.get("open"):
        nxt = ({"kind": AUTOMATIC if auto else manual, "step": "robustness_resumption", "gate": None,
                "detail": "robustness resumption on a compatible registered dataset"} if res.get("datasets") else
               {"kind": GATE, "step": "robustness_resumption", "gate": "dataset_admission",
                "detail": "no compatible registered dataset"})  # fmt: skip
    elif _local(content) and not summary.get("continued_by"):
        # MI-W2: Local research made no AI request and has no AI budget: Continue Research (a new model and AI budget)
        # is never its default next step; the operator reviews the results and decides on any new campaign
        nxt = {"kind": "none", "step": None, "gate": None, "detail": LOCAL_REVIEW}
    elif content.get("generation") and not summary.get("continued_by") and not _has_evaluated_version(content, summary):
        # v03.14.1 (rc-0035): a continuation needs an evaluated version (campaigns._continuable refuses
        # nothing_to_continue); never recommend one when the generation produced no version
        nxt = {"kind": "none", "step": None, "gate": None,
               "detail": "no strategy version was evaluated: nothing can be continued; a new campaign is needed"}
    elif content.get("generation") and not summary.get("continued_by") and not _has_parent_sample(content, summary):
        # SF2.1 (SF21-J1): every evaluated version is below the G5 parent sample (D1), so a continuation by merit would
        # stop with no_eligible_parent before its first round; never recommend it
        nxt = {"kind": "none", "step": None, "gate": None,
               "detail": "no evaluated version reaches the G5 parent sample: a continuation would stop with "
                         "no_eligible_parent; a new campaign is needed"}  # fmt: skip
    elif content.get("generation") and not summary.get("continued_by"):
        nxt = {"kind": GATE, "step": "continuation", "gate": "operator_ai_budget",
               "detail": "Continue Research needs a new model and AI budget"}
    else:
        nxt = {"kind": "none", "step": None, "gate": None, "detail": "nothing further in this campaign"}
    settled = _last_settled(content)
    if auto and nxt["kind"] == AUTOMATIC and settled is not None and nxt["step"] in {
            w.get("step") for w in settled.get("waiting") or []}:  # fmt: skip
        w = next(x for x in settled["waiting"] if x.get("step") == nxt["step"])
        nxt = {"kind": GATE, "step": nxt["step"], "gate": w.get("gate"), "detail": w.get("detail")}
    value = content.get("lifecycle") if isinstance(content.get("lifecycle"), Mapping) else {}
    return {"format": FORMAT, "automatic": auto, "recorded": bool(value),
            "inherited_from": (value or {}).get("inherited_from"),
            "max_automatic_recoveries": MAX_AUTOMATIC_RECOVERIES,  # F25 (additive)
            "steps": [{**step(s), "performed_by": BY_ID[s]["performed_by"]}
                      for s in ("recovery", "robustness_resumption", "continuation")],
            "events": [e for e in content.get("events") or [] if e.get("event") in (EVENT, SETTLED)
                       or (e.get("event") == "start" and e.get("actor") == ACTOR)][-10:],
            "next": nxt}  # fmt: skip
