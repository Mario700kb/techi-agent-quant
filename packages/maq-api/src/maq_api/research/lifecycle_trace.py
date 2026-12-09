"""Priority G: ONE read-only lifecycle trace per strategy version (``techi-lifecycle-trace/1``).

Derived on read from EXISTING records only: research campaign documents (generation provenance, recorded evaluations,
ranking), research evidence and ``research.qualification`` (via ``manager.research_results``), the factory lifecycle state
and the native capability (``research.native``). It stores nothing, changes no state, promotes nothing and is not a
lifecycle engine: missing data is ``unavailable``, never guessed. DEMO eligibility is a record; no lock is lifted.

Workstream 3: every step also names its automation (``automatic`` / ``gate`` and the gate) from the ONE policy
``research.lifecycle_policy`` (``techi-lifecycle-policy/1``), and ``next`` says whether the research orchestrator
takes the next step by itself or which gate it waits for. Still read only.

F2 (fusion plan): the step ``native_acceptance`` (gate ``native_evidence``) shows ``research.native.accepted``: done
only with an accepted executor, imported native evidence and a comparison within the declared tolerances; otherwise
``unavailable`` (``failed`` when a comparison is outside the tolerances). Today every version is ``unavailable``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.orm import Session

FORMAT: Final = "techi-lifecycle-trace/1"
STEPS: Final = ("campaign", "origin", "development", "combined_stress", "robustness", "learning", "candidate",
                "qualification", "native_acceptance", "paper", "demo")  # fmt: skip
DONE, FAILED, PENDING, UNAVAILABLE = "done", "failed", "pending", "unavailable"


def _step(step_id: str, status: str, detail: Any = None, **extra: Any) -> dict[str, Any]:
    from maq_api.research import lifecycle_policy

    rule = lifecycle_policy.step(step_id)
    return {"id": step_id, "status": status, "detail": detail, "automation": rule["automation"],
            "gate": rule["gate"], **extra}  # fmt: skip


def _next(kind: str, step: str | None, gate: str | None = None) -> dict[str, Any]:
    return {"kind": kind, "step": step, "gate": gate}


def _screen(status: str | None) -> str:
    return {"pass": DONE, "fail": FAILED, "pending": PENDING}.get(status or "", UNAVAILABLE if status in (None, "unavailable") else PENDING)


def _campaign_records(session: Session, version: str) -> list[dict[str, Any]]:
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    found = []
    for d in cv.documents(session, campaigns.KIND):
        c = cv.get_version(session, campaigns.KIND, d["key"], d["latest_version"]).content
        if version in campaigns.strategies(c):
            found.append({"key": str(d["key"]), "content": c})
    return found


def trace(session: Session, version: str) -> dict[str, Any]:
    from maq_api.db.models import FactoryStrategyVersion
    from maq_api.factory import lifecycle, manager
    from maq_api.research import native

    records = _campaign_records(session, version)
    result = manager.research_results(session, only=version).get(version)
    row = session.get(FactoryStrategyVersion, version)
    try:
        state: str | None = lifecycle.lifecycle_state(version, session)
    except Exception:  # not a registered version: unknown, never "eligible"
        state = None

    # the newest campaign with a recorded evaluation of this version
    evaluation: Mapping[str, Any] | None = None
    outcome: Mapping[str, Any] = {}
    generated: Mapping[str, Any] | None = None
    for rec in records:
        out = rec["content"].get("outcome") or {}
        for g in rec["content"].get("generated") or []:
            if str(g.get("version")) == version:
                generated = g
        if version in (out.get("evaluations") or {}):
            evaluation, outcome = out["evaluations"][version], out
    stages = (evaluation or {}).get("stages") or {}

    steps: list[dict[str, Any]] = []
    steps.append(_step("campaign", DONE if records else UNAVAILABLE, [r["key"] for r in records] or None))
    if generated is not None:
        origin = "python_optimization" if generated.get("origin") == "python_optimizer" else "ai_generation"
        steps.append(_step("origin", DONE, {"origin": origin, "parent": generated.get("parent"),
                                            "lineage": generated.get("lineage"), "execution": generated.get("execution")}))  # fmt: skip
    else:
        steps.append(_step("origin", DONE if records else UNAVAILABLE, {"origin": "registered" if records else None}))

    dev = stages.get("development") or {}
    dev_status = dev.get("status") or (result or {}).get("development")
    steps.append(_step("development", _screen(dev_status), {"status": dev_status, "reasons": dev.get("reasons", []),
                       "runs": [{"scenario": r.get("scenario"), "role": r.get("role"), "gates": r.get("gates")}
                                for r in dev.get("runs", []) if r.get("role") == "gating"]}))  # fmt: skip
    stress = [r for r in dev.get("runs", []) if r.get("role") == "stress"]
    if stress:
        bad = [r for r in stress if "fail" in (r.get("gates") or {}).values()]
        done = all(r.get("job_state") == "succeeded" or r.get("gates") for r in stress)
        steps.append(_step("combined_stress", FAILED if bad else DONE if done else PENDING,
                           {"scenarios": [{"scenario": r.get("scenario"), "gates": r.get("gates")} for r in stress],
                            "cost_sensitivity": dev.get("cost_sensitivity")}))  # fmt: skip
    else:
        steps.append(_step("combined_stress", UNAVAILABLE, None))
    rob = stages.get("robustness") or {}
    rob_status = rob.get("status") or (result or {}).get("robustness")
    missing = rob.get("unavailable")
    steps.append(_step("robustness", _screen(rob_status),
                       {"status": rob_status, "missing_capability": (missing or {}).get("capability")}))
    lessons = (generated or {}).get("lessons")
    steps.append(_step("learning", DONE if lessons else UNAVAILABLE, {"lessons_used_at_generation": len(lessons) if isinstance(lessons, list) else lessons}))  # fmt: skip
    ranked = [c["strategy_version"] for c in outcome.get("candidates") or []]
    rejected = {r["strategy_version"] for r in outcome.get("rejected") or []}
    if version in ranked:
        steps.append(_step("candidate", DONE, {"rank": ranked.index(version) + 1, "of": len(ranked)}))
    elif version in rejected:
        steps.append(_step("candidate", FAILED, {"rank": None}))
    else:
        steps.append(_step("candidate", UNAVAILABLE, None))
    if result is None:
        steps.append(_step("qualification", UNAVAILABLE, None))
    else:
        steps.append(_step("qualification", DONE if result["stage"] else UNAVAILABLE,
                           {"stage": result["stage"], "next_blocked_by": result["next_blocked_by"],
                            "g4": "diagnostic before formal PAPER"}))  # fmt: skip
    # F2: native acceptance (research.native.accepted, derived on read; missing = unavailable, never inferred)
    try:
        acceptance = native.accepted(session, version) if row is not None else None
    except Exception:  # an unreadable acceptance is never accepted (a GET trace never fails on it)
        acceptance = {"accepted": False, "status": UNAVAILABLE, "reason": "unreadable", "native_evidence": [],
                      "comparisons": []}  # fmt: skip
    steps.append(_step("native_acceptance",
                       DONE if (acceptance or {}).get("accepted") is True else
                       FAILED if (acceptance or {}).get("status") == native.OUTSIDE_TOLERANCE else UNAVAILABLE,
                       {"status": acceptance["status"], "reason": acceptance["reason"],
                        "native_evidence": acceptance["native_evidence"],
                        "comparisons": acceptance["comparisons"]} if acceptance else None))  # fmt: skip
    native_ok = bool((acceptance or {}).get("accepted"))
    paper = (result or {}).get("paper") or {}
    formal = state in ("qualified_paper_eligible", "paper_active", "paper_completed", "demo_eligible")
    steps.append(_step("paper", DONE if paper.get("exploratory_eligible") or formal else
                       (PENDING if result else UNAVAILABLE),
                       {"exploratory_eligible": bool(paper.get("exploratory_eligible")), "formal_state": state,
                        "exploratory": paper.get("exploratory"), "ea": paper.get("ea", []),
                        "ea_compatible": paper.get("ea_compatible")}))  # fmt: skip
    steps.append(_step("demo", DONE if state == "demo_eligible" else (PENDING if state else UNAVAILABLE),
                       {"record_only": True, "lifecycle_state": state}))  # fmt: skip

    by_id = {s["id"]: s for s in steps}
    blocked: list[str] = []
    # Workstream 3: who takes the next step (the orchestrator, an operator button without the opt-in, or a gate)
    from maq_api.research import lifecycle_policy

    auto = any(lifecycle_policy.automatic(r["content"]) for r in records)
    live = any(r["content"].get("status") == "running" for r in records)
    waiting = any(r["content"].get("status") in ("draft", "paused") for r in records)
    by_hand = lifecycle_policy.AUTOMATIC if auto else "operator"

    def _in_campaign(step_id: str, linked: str) -> dict[str, Any]:
        if live:
            return _next(lifecycle_policy.AUTOMATIC, step_id)
        return _next(lifecycle_policy.GATE, "campaign", "operator_start") if waiting else _next(by_hand, linked)

    if not records:
        action, blocked = "operator: add the version to a draft research campaign", ["not in any research campaign"]
        nxt = _next(lifecycle_policy.GATE, "campaign", "operator_start")
    elif dev_status is None:
        action, blocked = "wait: the development screen has no recorded result", ["development: unavailable"]
        nxt = (_next(lifecycle_policy.AUTOMATIC, "development") if live
               else _next(lifecycle_policy.GATE, "campaign", "operator_start"))  # fmt: skip
    elif dev_status in ("pending", "incomplete"):
        action, blocked = ("recover or complete the development runs (technical failures are recovered, never counted)",
                           [f"development: {dev_status}"])  # fmt: skip
        nxt = _in_campaign("development", "recovery")
    elif dev_status == "fail":
        action, blocked = "none: failed the development screen; a new version is a new hypothesis", ["development: fail"]
        nxt = _next("none", None)
    elif rob_status == "unavailable":
        cap = (missing or {}).get("capability")
        action, blocked = f"robustness dataset with {cap or 'the missing capability'}", [f"robustness unavailable: {cap}"]
        nxt = _next(lifecycle_policy.GATE, "robustness_resumption", "dataset_admission")
    elif rob_status in (None, "pending", "incomplete"):
        action, blocked = "operator: start a draft robustness campaign", [f"robustness: {rob_status or 'not run'}"]
        if auto:
            action = "automatic: the research orchestrator runs or resumes the robustness stage"
        nxt = _in_campaign("robustness", "robustness_resumption")
    elif rob_status == "fail":
        action, blocked = "none: failed robustness", ["robustness: fail"]
        nxt = _next("none", None)
    elif not formal and state != "demo_eligible":
        action, blocked = ("formal qualification not run (G4 mandatory, sealed hold-out through factory/promotion)",
                           ["formal qualification not run"])  # fmt: skip
        nxt = (_next(lifecycle_policy.GATE, "paper", "promotion_approval") if state == "holdout_validated"
               else _next(lifecycle_policy.GATE, "qualification", "protected_validation"))  # fmt: skip
    elif state in ("qualified_paper_eligible", "paper_active", "paper_completed", "demo_eligible") and not native_ok:
        action, blocked = ("native acceptance: run the Windows Strategy Tester package and import the evidence "
                           "(required before a qualified PAPER start and mark_demo_eligible)",
                           [f"native acceptance: {(acceptance or {}).get('status', UNAVAILABLE)}"])  # fmt: skip
        nxt = _next(lifecycle_policy.GATE, "native_acceptance", "native_evidence")
    else:
        action = "none: DEMO eligibility is a record; every lock stays"
        nxt = (_next(lifecycle_policy.GATE, "demo", "promotion_approval") if state == "paper_completed"
               else _next(lifecycle_policy.GATE, "paper", "trading_activation") if state != "demo_eligible"
               else _next("none", "demo", "trading_activation"))  # fmt: skip
    # F2: native acceptance becomes the current step only on the formal PAPER path (before it: the earlier rule)
    current = next((s["id"] for s in steps if s["status"] != DONE
                    and (s["id"] != "native_acceptance" or formal)), "demo")  # fmt: skip
    spec = (row.spec if row is not None else None) or None
    return {"format": FORMAT, "strategy_version": version, "current_step": current, "steps": steps,
            "by_step": {k: v["status"] for k, v in by_id.items()}, "lifecycle_state": state,
            "next_required_action": action, "blocked_by": blocked,
            "native": native.summary(spec, version_id=version) if spec else None,
            "automation": {"policy": lifecycle_policy.FORMAT, "automatic": auto, "next": nxt,
                           "campaigns": [{"key": r["key"], "status": r["content"].get("status"),
                                          "automatic": lifecycle_policy.automatic(r["content"])} for r in records],
                           "linked": [lifecycle_policy.step(s) for s in ("recovery", "robustness_resumption",
                                                                          "continuation", "validation")]},
            "native_acceptance": acceptance,
            "read_only": True, "promotes": False}  # fmt: skip
