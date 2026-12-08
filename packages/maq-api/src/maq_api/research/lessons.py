"""A5 lesson builder ``techi-trial-lesson/2`` (A0 doc 15 §7.2): deterministic lessons from ONE accepted evidence record.

Built on read from the evidence's own trades (never re-estimated, never borrowed from another source), its diagnostics,
the span register (OD-18) and its validator result (OD-09). A lesson is an OBSERVATION: a correlation in past data, never
a proven trading improvement. Each lesson states:

* evidence references, strategy version, source, profile and span class;
* the observed pattern (a failure tag of ``techi-failure-taxonomy/1``, or a pre-declared success group);
* supporting metrics and the sample size, with the uncertainty (standard error and a 95 % interval of the mean
  per-trade result; fewer than ``MIN_SAMPLE`` trades are labelled insufficient);
* limitations (evidence limitations, excursion granularity, span, reproduction status);
* a proposed hypothesis (the operator decides whether to register it) and the validation it would need.

Tier-G (generator-visible) requires: span class D, learning-eligible evidence, non-synthetic data and a ``reproduced``
validator result. Everything else is Tier-X (diagnostic only, never in a generator payload).
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from maq_api.research import diagnostics

FORMAT: Final = "techi-trial-lesson/2"
BUILDER: Final = "a5-lessons/1"
MIN_SAMPLE: Final = 30
MIN_GROUP_TRADES: Final = 20  # pre-declared: a success group needs at least this many trades
SUCCESS_GROUPS: Final = (
    "sessions",
    "sides",
)  # pre-declared groups only (never chosen from results)
VALIDATION_REQUIREMENTS: Final = (
    "an unseen independent validation span (none is registered until A6 data are authorized)",
    "a pre-registration naming the hypothesis, its prediction, the power and the decision rule",
    "at least 100 trades on the validation span (G5)",
    "an independent validator reproduction of every run digest",
    "a DEPLOYMENT_PARITY replay in which the live drawdown latch does not fire",
    "G1-G5 unchanged and the factory/promotion approval chain; N_raw is the binding trial count",
)
OBSERVATIONAL: Final = "observational: a pattern in past data, never a proven trading improvement"
_TEMPLATES: Final = {
    "too_few_trades": ("Collect more evidence before any conclusion", "summary.trades", "at_least", MIN_SAMPLE),
    "no_pre_cost_edge": ("The entry rule has no edge before costs", "summary.gross", "at_most", 0),
    "cost_dominated": ("Costs consume a small pre-cost edge", "summary.net", "at_most", 0),
    "cost_heavy": ("Lower turnover or cheaper execution would matter", "costs.cost_share_of_gross_profit", "at_most", 0.5),
    "regime_concentrated": ("The result depends on one month", "summary.net", "at_most", 0),
    "side_imbalance": ("A one-sided drift, not a symmetric edge", "sides.sell.expectancy", "at_most", 0),
    "exit_asymmetry": ("Losers are too large relative to winners", "r.mean_loss_r", "at_most", 1.0),
    "late_entry": ("Entries come after the move", "excursions.immediate_reversal_share", "at_most", 0.25),
}  # fmt: skip


def _canonical(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode()


def uncertainty(values: Sequence[float]) -> dict[str, Any]:
    n = len(values)
    if n < 2:
        return {"sample_size": n, "mean": values[0] if values else None, "standard_error": None, "ci95": None,
                "sufficient": False}  # fmt: skip
    mean, se = statistics.fmean(values), statistics.stdev(values) / math.sqrt(n)
    return {"sample_size": n, "mean": round(mean, 6), "standard_error": round(se, 6),
            "ci95": [round(mean - 1.96 * se, 6), round(mean + 1.96 * se, 6)], "sufficient": n >= MIN_SAMPLE}  # fmt: skip


def _tier(
    d: Mapping[str, Any], validation: Mapping[str, Any] | None
) -> tuple[str, bool, list[str]]:
    reasons = []
    if d["span"].get("span_class") != "D":
        reasons.append(f"span class {d['span'].get('span_class')} (only D is generator-visible)")
    if not d["acceptance"]["learning_eligible"]:
        reasons.append("not learning-eligible")
    if d.get("data_authorization") == "synthetic":
        reasons.append("synthetic data")
    if (validation or {}).get("verdict") != "reproduced":
        reasons.append("no reproduced validator result")
    return ("G" if not reasons else "X"), not reasons, reasons


def build(record: Mapping[str, Any], rows: Iterable[Mapping[str, Any]],
          validation: Mapping[str, Any] | None = None, *, diagnosed: Mapping[str, Any] | None = None,
          prepared: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """``diagnosed`` / ``prepared``: ``diagnostics.build(record, rows)`` / ``diagnostics._prepare(rows)`` already
    computed for the same record and rows (AQ #30: built once per request, only read here)."""
    rows = list(rows)
    trades = diagnostics._prepare(rows) if prepared is None else prepared
    d = diagnostics.build(record, rows, prepared=trades) if diagnosed is None else diagnosed
    tier, visible, why = _tier(d, validation)
    limits = [*d["limitations"], OBSERVATIONAL, f"span: {d['span'].get('label', 'unclassified')}",
              f"excursions: {(d['excursions'] or {}).get('granularity', 'not recorded')}",
              f"reproduction: {(validation or {}).get('verdict', 'not_validated')}"]  # fmt: skip
    base = {"format": FORMAT, "builder": BUILDER, "evidence_refs": [d["evidence_id"]],
            "strategy_version": d["strategy_version"], "source": d["source"], "profile": d["profile"],
            "span_class": d["span"].get("span_class"), "tier": tier, "generator_visible": visible,
            "not_generator_visible_because": why, "reproduction": (validation or {}).get("verdict", "not_validated"),
            "diagnostics_id": d["diagnostics_id"], "validation_requirements": list(VALIDATION_REQUIREMENTS)}  # fmt: skip
    nets = [t["net"] for t in trades]
    out: list[dict[str, Any]] = []
    for tag in d["failure_reasons"]:
        title, metric, direction, size = _templates(tag["code"])
        out.append({**base, "pattern": {"kind": "failure", "code": tag["code"], "description": tag["detail"]},
                    "metrics": {tag["metric"]: tag["value"], "threshold": tag["threshold"], "trades": len(trades)},
                    "uncertainty": uncertainty(nets), "limitations": limits,
                    "proposed_hypothesis": {"title": title, "mechanism": f"{tag['detail']} ({tag['code']})",
                                            "prediction": {"metric": metric, "direction": direction, "size": size},
                                            "falsification": f"{metric} {_opposite(direction)} {size} on unseen data"}})  # fmt: skip
    for group in SUCCESS_GROUPS:
        key = "session" if group == "sessions" else "side"
        for name, g in d[group].items():
            if g["trades"] < MIN_GROUP_TRADES or g["expectancy"] <= 0:
                continue
            subset = [t["net"] for t in trades if str(t[key]) == name]
            out.append({**base, "pattern": {"kind": "success", "code": f"{group}.{name}.positive",
                                            "description": f"positive expectancy in the {name} {key} group"},
                        "metrics": {**g, "group": f"{group}.{name}"}, "uncertainty": uncertainty(subset),
                        "limitations": [*limits, "a subgroup found by a pre-declared split; other groups were tested too"],
                        "proposed_hypothesis": {"title": f"The {name} {key} carries the edge",
                                                "mechanism": f"the strategy's edge concentrates in the {name} {key}",
                                                "prediction": {"metric": f"{group}.{name}.expectancy", "direction": "at_least", "size": 0},
                                                "falsification": f"a non-positive {name} expectancy on unseen data"}})  # fmt: skip
    for lesson in out:
        lesson["lesson_id"] = hashlib.sha256(_canonical(lesson)).hexdigest()
    return out


def _templates(code: str) -> tuple[str, str, str, float]:
    found = _TEMPLATES.get(code)
    if found is None:
        return (code.replace("_", " "), "summary.expectancy", "at_least", 0)
    return found


def _opposite(direction: str) -> str:
    return {
        "at_most": "above",
        "at_least": "below",
        "increase": "does not increase",
        "decrease": "does not decrease",
    }[direction]


def tier_g(lessons: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The generator-visible projection: Tier-G lessons only, allowlisted fields only (fail closed on anything else)."""
    keep = ("lesson_id", "strategy_version", "span_class", "generator_visible", "pattern", "metrics", "uncertainty",
            "proposed_hypothesis")  # fmt: skip
    return [
        {k: lesson[k] for k in keep}
        for lesson in lessons
        if lesson.get("tier") == "G" and lesson.get("generator_visible") is True
    ]
