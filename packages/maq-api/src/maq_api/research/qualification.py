"""OD-40 stage-specific qualification policy ``techi-qualification-policy/1`` (operator decision 2026-12-04). Read only.

One reviewed constant (``POLICY``) and an assessment computed on read from recorded evidence and the lifecycle; it
never promotes, never changes a lifecycle state and never enables an order (promotion stays with
``factory/promotion``; locks stay in ``maq_core.safety``). The DSR threshold (0.95) is unchanged.

G1 expectancy > 0 · G2 net above the p95 of 200 seeded random strategies · G3 max drawdown <= 10 % · G4 DSR >= 0.95
(binding basis N_sel, ``techi-trial-accounting/2``) · G5 >= 100 trades.

* research_eligible: a registered version; no gate.
* development_candidate: a D gating record (``xauusd-factory-is`` screen) and each of its registered stress
  scenarios pass G1, G3, G5; G2 required; G4 diagnostic.
* robustness_candidate: the same on a second, independent D source (``xauusd-histdata-d``, C-02); G4 diagnostic.
* exploratory_paper_eligible: a robustness candidate; needs an operator approval; NON-EXECUTING (the existing
  ``experimental_paper`` record, ``not_qualification``), never a qualification input, never a broker order.
* formally_qualified_paper: the existing lifecycle (``qualification_passed`` and later, the pre-registered
  confirmation of OD-08 B); G1-G5 with G4 MANDATORY.
* controlled_demo_eligible: lifecycle ``demo_eligible`` (paper completed, forward G1/G3/G5, G4 mandatory) plus a
  separate reviewed lock decision; this flag lifts nothing.
* real_eligible: never (GOVERNANCE section 2).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

FORMAT: Final = "techi-qualification-policy/1"
BALANCE: Final = 10_000.0  # the research basis of max drawdown (G3) and of the daily returns
STAGES: Final = (
    "research_eligible", "development_candidate", "robustness_candidate", "exploratory_paper_eligible",
    "formally_qualified_paper", "controlled_demo_eligible", "real_eligible",
)  # fmt: skip
POLICY: Final = {
    "research_eligible": {"G1": "-", "G2": "-", "G3": "-", "G4": "-", "G5": "-", "execution": "none"},
    "development_candidate": {"G1": "required", "G2": "required", "G3": "required", "G4": "diagnostic",
                              "G5": "required", "execution": "none"},
    "robustness_candidate": {"G1": "required", "G2": "required", "G3": "required", "G4": "diagnostic",
                             "G5": "required", "execution": "none"},
    "exploratory_paper_eligible": {"G1": "-", "G2": "-", "G3": "-", "G4": "diagnostic", "G5": "-",
                                   "execution": "non-executing experimental PAPER record (not financially qualified, "
                                                "never a broker order); operator approval"},
    "formally_qualified_paper": {"G1": "required", "G2": "required", "G3": "required", "G4": "mandatory",
                                 "G5": "required", "execution": "PAPER only"},
    "controlled_demo_eligible": {"G1": "required (forward)", "G2": "-", "G3": "required (forward)",
                                 "G4": "mandatory (forward)", "G5": "required", "execution": "DEMO after a separate "
                                                                                            "reviewed lock decision"},
    "real_eligible": {"G1": "-", "G2": "-", "G3": "-", "G4": "-", "G5": "-", "execution": "prohibited"},
}  # fmt: skip
FORMAL_STATES: Final = ("qualification_passed", "holdout_pending", "holdout_validated", "qualified_paper_eligible",
                        "paper_active", "paper_paused", "paper_completed", "demo_eligible")  # fmt: skip
DEVELOPMENT_SPAN: Final = "xauusd-factory-is"
ROBUSTNESS_SPAN: Final = "xauusd-histdata-d"
EXPLORATORY_LABEL: Final = (
    "exploratory PAPER: not financially qualified; never submits broker orders"
)


def gates(record: Mapping[str, Any]) -> dict[str, str]:
    """G1/G2/G3/G5 of one research record (pass / fail / unavailable / not_evaluated). G2 reads the sealed research
    engine benchmark (``metrics.benchmark``, techi-random-benchmark/1); a record without one is ``not_evaluated``,
    which blocks every stage that requires G2 (fail closed)."""
    m = record.get("metrics") or {}
    expectancy, drawdown, trades = m.get("expectancy"), m.get("max_drawdown"), record.get("trades")
    bench = m.get("benchmark") if isinstance(m.get("benchmark"), Mapping) else None
    if bench is None and record.get("benchmark_p95") is not None:  # a pre-computed summary (tests, comparisons)
        bench = {"g2_pass": float(record.get("net") or 0) > float(record["benchmark_p95"])}
    return {
        "G1": "unavailable" if expectancy is None else ("pass" if expectancy > 0 else "fail"),
        "G2": "not_evaluated" if bench is None else ("pass" if bench.get("g2_pass") is True else "fail"),
        "G3": "unavailable" if drawdown is None else ("pass" if float(drawdown) / BALANCE <= 0.10 else "fail"),
        "G5": "unavailable" if trades is None else ("pass" if int(trades) >= 100 else "fail"),
    }


def _screen(records: list[Mapping[str, Any]], span: str, stress: set[str]) -> dict[str, Any]:
    """The best-documented gating record of one span with its stress scenarios: all must pass (conjunctive)."""
    gating = [
        r for r in records if span in (r.get("spans") or []) and r["evidence_id"] not in stress
    ]
    if not gating:
        return {"status": "no_evidence"}
    results = []
    for g in gating:
        group = [g] + [
            r for r in records if r["evidence_id"] in stress and r.get("parent") == g["evidence_id"]
        ]
        per = {r["evidence_id"]: gates(r) for r in group}
        values = [v for gs in per.values() for v in gs.values()]
        status = ("fail" if "fail" in values else "incomplete" if any(v in ("unavailable", "not_evaluated")
                                                                        for v in values) else "pass")  # fmt: skip
        results.append(
            {"gating": g["evidence_id"], "scenarios": len(group), "status": status, "gates": per}
        )
    best = next((r for r in results if r["status"] == "pass"), results[0])
    return best


def assess(version: str, records: Iterable[Mapping[str, Any]], *, lifecycle_state: str | None,
           stress: set[str], executions: int, selection_trials: int, dsr: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """The highest stage reached and why the next one is not (computed on read; changes nothing)."""
    rows = [r for r in records if r.get("data_authorization") != "synthetic"]
    development = _screen(rows, DEVELOPMENT_SPAN, stress)
    robustness = _screen(rows, ROBUSTNESS_SPAN, stress)
    formal = lifecycle_state in FORMAL_STATES
    reached = ["research_eligible"] if lifecycle_state is not None or rows else []
    blocked: str | None = None
    if development.get("status") == "pass":
        reached.append("development_candidate")
        if robustness.get("status") == "pass":
            reached += ["robustness_candidate", "exploratory_paper_eligible"]
        else:
            blocked = f"robustness: {robustness.get('status')}"
    else:
        blocked = f"development: {development.get('status')}"
    if formal:
        reached.append("formally_qualified_paper")
    if lifecycle_state == "demo_eligible":
        reached.append("controlled_demo_eligible")
    stage = reached[-1] if reached else None
    g4_role = POLICY.get(stage or "research_eligible", {}).get("G4", "-")
    return {
        "format": FORMAT, "strategy_version": version, "stage": stage, "reached": reached, "next_blocked_by": blocked,
        "lifecycle_state": lifecycle_state, "executions": executions, "selection_trials": selection_trials,
        "qualification": "formally qualified (PAPER)" if formal else "not financially qualified",
        "exploratory_paper": {"eligible": "exploratory_paper_eligible" in reached, "label": EXPLORATORY_LABEL,
                              "needs": "operator approval; non-executing"},
        "g4": {"role": "mandatory" if formal else ("diagnostic" if g4_role == "diagnostic" else g4_role),
               "dsr": dict(dsr) if dsr else None, "threshold": 0.95},
        "screens": {"development": development, "robustness": robustness},
        "real_eligible": False,
    }  # fmt: skip
