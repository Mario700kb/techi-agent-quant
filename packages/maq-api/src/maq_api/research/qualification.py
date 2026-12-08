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

from collections.abc import Iterable, Mapping, Sequence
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
#: G5: the minimum trade count of a stage that requires it (the ONE value; ``gates`` and ``min_trades`` read it)
G5_MIN_TRADES: Final = 100
DEVELOPMENT_SPAN: Final = "xauusd-factory-is"
ROBUSTNESS_SPAN: Final = "xauusd-histdata-d"
EXPLORATORY_LABEL: Final = (
    "exploratory PAPER: not financially qualified; never submits broker orders"
)


def exploratory_paper_eligible(development: str | None, robustness: str | None) -> bool:
    """C3 (OD-45): the ONE rule for exploratory PAPER eligibility (development and robustness passed), used by the
    qualification stage and by the campaigns. It is never a formal qualification and never a broker order."""
    return development == "pass" and robustness == "pass"


def gates(record: Mapping[str, Any]) -> dict[str, str]:
    """G1/G2/G3/G5 of one research record (pass / fail / unavailable / not_evaluated). G2 reads the sealed research
    engine benchmark (``metrics.benchmark``, techi-random-benchmark/1); a record without one is ``not_evaluated``,
    which blocks every stage that requires G2 (fail closed)."""
    m = record.get("metrics") or {}
    expectancy, drawdown, trades = m.get("expectancy"), m.get("max_drawdown"), record.get("trades")
    bench = m.get("benchmark") if isinstance(m.get("benchmark"), Mapping) else None
    if (
        bench is None and record.get("benchmark_p95") is not None
    ):  # a pre-computed summary (tests, comparisons)
        bench = {"g2_pass": float(record.get("net") or 0) > float(record["benchmark_p95"])}
    return {
        "G1": "unavailable" if expectancy is None else ("pass" if expectancy > 0 else "fail"),
        "G2": "not_evaluated"
        if bench is None
        else ("pass" if bench.get("g2_pass") is True else "fail"),
        "G3": "unavailable"
        if drawdown is None
        else ("pass" if float(drawdown) / BALANCE <= 0.10 else "fail"),
        "G5": "unavailable" if trades is None else ("pass" if int(trades) >= G5_MIN_TRADES else "fail"),
    }


def min_trades(stage: str) -> int | None:
    """v03.9.7: the G5 sample requirement of ``stage`` under ``POLICY`` (None: the stage does not require G5). The
    research campaigns read it for evolutionary parent eligibility; never a second threshold."""
    return G5_MIN_TRADES if str(POLICY[stage]["G5"]).startswith("required") else None


# ---------------------------------------------------------------------------- preregistered criteria (OD-45)
#: a registered hypothesis's structured prediction is a criterion of the versions it applies to: on the DEVELOPMENT
#: gating run (the hypothesis's own "D span with costs C2*"); it can only add a failure (never relax a gate), and
#: a metric it names that the evidence cannot provide makes the screen incomplete (fail closed)
PREDICTION_METRICS: Final = {"r.mean": ("r", "mean"), "summary.win_rate": ("summary", "win_rate"),
                             "summary.expectancy": ("summary", "expectancy"), "summary.net": ("summary", "net"),
                             "summary.gross": ("summary", "gross"), "summary.profit_factor": ("summary", "profit_factor"),
                             "summary.trades": ("summary", "trades")}  # fmt: skip
ABSOLUTE: Final = ("at_least", "at_most")


def predictions(
    session: Any, version: str, hypotheses: Sequence[Mapping[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The absolute predictions of every registered hypothesis that applies to ``version`` (a relative prediction,
    or a campaign improvement hypothesis about a NEW version, is never a criterion of this one).

    ``hypotheses``: ``research_hypotheses.listing(session)`` already read by the same request (AQ #30; only read)."""
    from maq_api.services import research_hypotheses as hyp

    out = []
    for h in hyp.listing(session) if hypotheses is None else hypotheses:
        c = h["content"]
        p = c.get("prediction") or {}
        if version in (c.get("applies_to") or []) and c.get("source") != "campaign_ai" and \
                p.get("direction") in ABSOLUTE and p.get("metric") in PREDICTION_METRICS and \
                isinstance(p.get("size"), int | float):  # fmt: skip
            out.append({"hypothesis": h["key"], "metric": p["metric"], "direction": p["direction"],
                        "size": float(p["size"])})  # fmt: skip
    return out


def check_prediction(
    prediction: Mapping[str, Any], diagnostics_body: Mapping[str, Any]
) -> dict[str, Any]:
    block, field = PREDICTION_METRICS[str(prediction["metric"])]
    value = (diagnostics_body.get(block) or {}).get(field)
    size = float(prediction["size"])
    if value is None:
        result = "unavailable"
    elif prediction["direction"] == "at_least":
        result = "pass" if float(value) >= size else "fail"
    else:
        result = "pass" if float(value) <= size else "fail"
    return {**prediction, "value": value, "result": result}


def preregistered_results(
    session: Any,
    version: str,
    *,
    hypotheses: Sequence[Mapping[str, Any]] | None = None,
    stress: set[str] | None = None,
) -> list[dict[str, Any]]:
    """The predictions checked on the version's development gating evidence (non-synthetic, D development span, not
    a registered stress scenario), computed on read from the evidence's own trades.

    ``hypotheses`` / ``stress``: ``research_hypotheses.listing`` / ``research_experiments.stress_scenarios`` already
    read by the same request (AQ #30; only read); absent, they are read here."""
    from sqlalchemy import select

    from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade
    from maq_api.research import diagnostics, evidence, spans
    from maq_api.services import research_experiments as exps

    preds = predictions(session, version, hypotheses)
    if not preds:
        return []
    stress = exps.stress_scenarios(session) if stress is None else stress
    out = []
    for row in session.scalars(
        select(ResearchEvidence).where(ResearchEvidence.strategy_version == version)
    ):
        try:
            found = spans.classify(row.window_start, row.window_end)["spans"]
        except ValueError:
            continue
        if (
            row.data_authorization == "synthetic"
            or row.evidence_id in stress
            or DEVELOPMENT_SPAN not in found
        ):
            continue
        trades = session.scalars(select(ResearchEvidenceTrade).where(
            ResearchEvidenceTrade.evidence_id == row.evidence_id).order_by(ResearchEvidenceTrade.seq))  # fmt: skip
        record = {"evidence_id": row.evidence_id, "source": row.source, "window_start": row.window_start.isoformat(),
                  "window_end": row.window_end.isoformat(), "eligibility": row.eligibility}  # fmt: skip
        try:
            body = diagnostics.build(
                record, [{c: getattr(t, c) for c in evidence.TRADE_COLUMNS} for t in trades]
            )
        except diagnostics.DiagnosticsError:
            continue
        out += [{"evidence_id": row.evidence_id, **check_prediction(p, body)} for p in preds]
    return out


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
           stress: set[str], executions: int, selection_trials: int, dsr: Mapping[str, Any] | None,
           preregistered: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:  # fmt: skip
    """The highest stage reached and why the next one is not (computed on read; changes nothing). ``preregistered``
    (``preregistered_results``): a failed or unavailable prediction of the development gating record stops the
    development screen (a stricter criterion; never a relaxation)."""
    rows = [r for r in records if r.get("data_authorization") != "synthetic"]
    development = _screen(rows, DEVELOPMENT_SPAN, stress)
    mine = [p for p in preregistered if p.get("evidence_id") == development.get("gating")]
    if development.get("status") == "pass" and mine and any(p["result"] != "pass" for p in mine):
        development = {
            **development,
            "status": "fail" if any(p["result"] == "fail" for p in mine) else "incomplete",
        }
    if mine:
        development = {**development, "preregistered": list(mine)}
    robustness = _screen(rows, ROBUSTNESS_SPAN, stress)
    formal = lifecycle_state in FORMAL_STATES
    reached = ["research_eligible"] if lifecycle_state is not None or rows else []
    blocked: str | None = None
    if development.get("status") == "pass":
        reached.append("development_candidate")
        if exploratory_paper_eligible(development.get("status"), robustness.get("status")):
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
