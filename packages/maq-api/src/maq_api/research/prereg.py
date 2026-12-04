"""A6: the first v2 campaign protocol ``techi-prereg/2`` (A0 doc 15 §8; ``config_versions`` kind
``research_preregistration``, library mode). A protocol is a DRAFT record: it is never executed from here.

A complete draft names: the frozen strategy version; the pre-registered hypotheses (each with prediction and
falsification); the datasets by role (development, validation, veto) with their classification; the cost profile and
which stress scenarios gate; the N accounting (N_raw at creation, planned additional trials, binding basis N_raw);
the frozen gates G1-G5 (``research_engine.protocol.GATES`` values, unchanged); the profile (DEPLOYMENT_PARITY for
any qualification claim, OD-16); the power analysis with its floor and go/no-go; the decision rules and the explicit
acceptance criteria; ``selection_informed_by``.

Execution needs, in this order: every validation dataset classified V in the span register (operator decision + a
reviewed commit), the protocol approved by the operator, and the validator installed. ``blockers`` lists what is
missing; nothing here can start a campaign.
"""

from __future__ import annotations

import re
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.permissions import Permission
from maq_api.research import spans
from maq_api.services import config_versions as cv

KIND: Final = "research_preregistration"
FORMAT: Final = "techi-prereg/2"
#: research_engine.protocol.GATES (frozen copy; a mismatch is refused, never adapted)
GATES: Final = {"G1_expectancy": "> 0.0 (out-of-sample expectancy)", "G2_benchmark": "net > random-benchmark p95",
                "G3_drawdown": "max drawdown <= 10 % (DEPLOYMENT_PARITY latch must not fire)",
                "G4_dsr": "DSR >= 0.95 at N_raw (binding)", "G5_trades": ">= 100 validation trades"}  # fmt: skip
POWER_FLOOR: Final = 0.8
SHA = re.compile(r"^[0-9a-f]{64}$")
REQUIRED: Final = ("format", "title", "strategy_version", "hypotheses", "datasets", "cost_profile", "gating_scenarios",
                   "n_accounting", "gates", "profile", "power", "decision_rules", "acceptance_criteria",
                   "selection_informed_by")  # fmt: skip


def _bad(message: str, field: str) -> cv.VersionError:
    return cv.VersionError(422, "invalid_preregistration", message, field)


def blockers(content: dict[str, Any]) -> list[str]:
    out = []
    v_spans = {
        s.id for s in spans.SPANS if s.span_class == "V" and s.status != "reserved"
    }  # reserved: not eligible
    validation = (content.get("datasets") or {}).get("validation") or []
    if not v_spans:
        out.append(
            "no validation span is registered (A6 data + operator classification + span-register commit)"
        )
    if not validation:
        out.append("no validation dataset is named")
    if any(d.get("span_id") not in v_spans for d in validation):
        out.append("a validation dataset is not a registered V span")
    power = content.get("power") or {}
    if power.get("go_no_go") != "go":
        out.append("the power analysis does not say go")
    out.append("operator approval of this protocol")
    out.append("validator installed in production (capacity check + authorization)")
    return out


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    missing = [k for k in REQUIRED if k not in content]
    if missing:
        raise _bad(f"missing {', '.join(missing)}", missing[0])
    if content["format"] != FORMAT:
        raise _bad("not a techi-prereg/2 document", "format")
    if not isinstance(content["strategy_version"], str) or not SHA.match(
        content["strategy_version"]
    ):
        raise _bad("strategy_version: the frozen version id (sha256)", "strategy_version")
    hyps = content["hypotheses"]
    if (
        not isinstance(hyps, list)
        or not hyps
        or not all(
            isinstance(h, dict) and {"key", "prediction", "falsification"} <= set(h) for h in hyps
        )
    ):
        raise _bad("hypotheses: each {key, prediction, falsification}", "hypotheses")
    ds = content["datasets"]
    if not isinstance(ds, dict) or set(ds) != {"development", "validation", "veto"}:
        raise _bad("datasets: {development, validation, veto}", "datasets")
    for role, items in ds.items():
        for d in items:
            if not isinstance(d, dict) or not {"dataset", "span_id", "class"} <= set(d):
                raise _bad(f"datasets.{role}: each {{dataset, span_id, class}}", "datasets")
            if d["class"] == "H":
                raise _bad(
                    "the protected hold-out is never part of a v2 campaign protocol", "datasets"
                )
    if content["gates"] != GATES:
        raise _bad("gates: the frozen G1-G5 text (never changed by a protocol)", "gates")
    if content["profile"] != "DEPLOYMENT_PARITY":
        raise _bad("profile: DEPLOYMENT_PARITY (a RESEARCH result never qualifies)", "profile")
    n = content["n_accounting"]
    if (  # OD-39 (techi-trial-accounting/2): N_sel binds; N_raw is recorded beside it
        not isinstance(n, dict)
        or n.get("binding") != "N_sel"
        or not isinstance(n.get("n_sel_at_creation"), int)
        or not isinstance(n.get("n_raw_at_creation"), int)
    ):
        raise _bad(
            "n_accounting: {binding N_sel, n_sel_at_creation, n_raw_at_creation, planned_additional}",
            "n_accounting",
        )
    power = content["power"]
    if (
        not isinstance(power, dict)
        or power.get("floor") != POWER_FLOOR
        or power.get("go_no_go") not in ("go", "no_go", "pending")
    ):
        raise _bad(
            f"power: {{k, T, sigma_r, mu_min, power, floor {POWER_FLOOR}, go_no_go}}", "power"
        )
    if power.get("go_no_go") == "go" and not (
        isinstance(power.get("power"), int | float) and power["power"] >= POWER_FLOOR
    ):
        raise _bad("go needs power at or above the floor (L-6)", "power")
    if (
        not isinstance(content["acceptance_criteria"], list)
        or len(content["acceptance_criteria"]) < 3
    ):
        raise _bad("acceptance_criteria: explicit criteria", "acceptance_criteria")
    return {**content, "status": "draft", "blockers": blockers(content), "executable": False}


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="v2 campaign protocols",
                               permission=Permission.CONFIGURE))  # fmt: skip


def first_v2_draft(
    *,
    strategy_version: str,
    n_raw: int,
    cost_profile: str | None,
    hypotheses: list[dict[str, Any]],
    n_sel: int = 0,
) -> dict[str, Any]:
    """The first v2 campaign protocol skeleton: every open choice is marked, nothing is assumed."""
    return {
        "format": FORMAT, "title": "First v2 campaign (XAUUSD, independent validation)",
        "strategy_version": strategy_version, "hypotheses": hypotheses,
        "datasets": {"development": [{"dataset": "factory IS export", "span_id": "xauusd-factory-is", "class": "D"}],
                     "validation": [], "veto": [{"dataset": "factory OOS", "span_id": "xauusd-factory-oos", "class": "C"}]},
        "cost_profile": cost_profile or "operator decision required (techi-cost-profile/3 with the account type, OD-33)",
        "gating_scenarios": ["base", "combined_stress"],
        "n_accounting": {"binding": "N_sel", "n_sel_at_creation": n_sel, "n_raw_at_creation": n_raw,
                         "methodology": "techi-trial-accounting/2", "planned_additional": "at most 6 variants"},
        "gates": GATES, "profile": "DEPLOYMENT_PARITY",
        "power": {"k": None, "T": None, "sigma_r": None, "mu_min": None, "power": None, "floor": POWER_FLOOR,
                  "go_no_go": "pending"},
        "decision_rules": ["one finalist by the pre-declared rule", "nothing passes = NO QUALIFIED VARIANT; V is burned",
                           "no rescue, no re-run on V, no parameter change after V"],
        "acceptance_criteria": ["every gate G1-G5 passes on V under DEPLOYMENT_PARITY",
                                "the validator reproduces every run digest", "the combined-stress cost scenario keeps G1",
                                "the C-span veto does not fire", "N_raw counts every trial of the campaign"],
        "selection_informed_by": ["xauusd-factory-is", "xauusd-factory-oos"],
    }  # fmt: skip
