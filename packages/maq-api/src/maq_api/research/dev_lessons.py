"""Development diagnostic lessons ``techi-dev-lesson/1`` (2026-12-04): what the improvement loop may learn from.

Two kinds of learning material exist and are never mixed:

* ``techi-trial-lesson/2`` (``research.lessons``): observations. Tier-G needs a reproduced validator result; everything
  else is Tier-X, diagnostic only, never in a generator payload. Nothing here changes a tier: a Tier-X lesson stays
  Tier-X and is never reclassified.
* ``techi-dev-lesson/1`` (this module): DEVELOPMENT-ONLY diagnostics of one accepted evidence record, built under the
  reviewed policy ``POLICY``, for the campaign improvement loop only. They say why a strategy failed on the data it
  was developed on and propose a testable change; they never say a strategy is good, never claim validation and never
  feed a promotion, a gate or a qualification.

Eligibility (every rule, fail closed; ``eligibility``):

1. the evidence is accepted, ``learning_eligible``, engineering ``PASS`` and ``authorized_dev`` (never synthetic);
2. its window lies inside the development spans the policy names (``xauusd-factory-is``: D, released) and is
   generator-visible at both ends: V, C, H, unclassified time and RESERVED D spans (the HistData robustness span) never
   qualify, so robustness and validation evidence never become a lesson;
3. at least ``min_trades`` trades;
4. technical failures have no evidence and therefore never produce a lesson.

Content is ALLOWLISTED (``KINDS``, ``METRIC_KEYS``): the execution-adjusted gross (policy 2: the modeled spread and
slippage are inside the fill prices) and the commission-adjusted net, cost sensitivity (the
campaign's mandatory stress run of the same strategy, dataset and window), entry and exit diagnostics, session and
calendar-month performance, stop-loss / take-profit behaviour and the comparison with random entries of the same trade
structure (the random strategies' MEDIAN only: no percentile, no gate threshold, no pass/fail). Every lesson carries
its evidence provenance (evidence id, dataset sha256, window, spans, diagnostics id, policy sha256) and one testable
hypothesis (title, mechanism, prediction, falsification, the kind of change). Gate verdicts, benchmark percentiles,
DSR, trial counts, validation data and anything outside the policy spans never appear; the generator firewall
(``research.firewall``) checks every payload unchanged.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any, Final

from maq_api.research import spans

FORMAT: Final = "techi-dev-lesson/1"
TIER: Final = "D"  # development diagnostic: improvement loop only; never G, never a reclassified X
POLICY: Final[dict[str, Any]] = {
    # v03.9.5: policy 2 corrects the cost semantics (policy 1 called an execution-adjusted gross "before costs")
    "format": "techi-dev-learning-policy/2",
    "spans": ["xauusd-factory-is"],
    "authorization": "authorized_dev",
    "engineering": "PASS",
    "min_trades": 30,
    "min_group_trades": 20,
    "consumer": "campaign improvement loop (generator), development diagnostics only",
    "never": ["validation (V), reused OOS (C) and hold-out (H) data", "reserved D spans (robustness)", "synthetic data",
              "technical failures", "gate verdicts", "benchmark percentiles or thresholds", "DSR", "trial counts",
              "a qualification or promotion claim"],
    "cost_semantics": "gross = execution-adjusted P&L: the modeled spread and slippage are inside the fill prices; "
                      "net = gross - commission + swap (commission-adjusted)",
}  # fmt: skip
POLICY_SHA256: Final = hashlib.sha256(json.dumps(POLICY, sort_keys=True).encode()).hexdigest()
#: policy 2 kinds: an execution-adjusted gross (spread and slippage already paid) at or below zero, and a positive
#: execution-adjusted gross that the commission (and swap) turn negative
EXECUTION_ADJUSTED_KINDS: Final = ("negative_execution_adjusted_gross", "negative_after_commission")
#: policy 1 kinds: never produced again; kept readable for recorded improvement blocks (never rewritten)
LEGACY_KINDS: Final = ("negative_expectancy_before_costs", "negative_expectancy_after_costs")
KINDS: Final = (
    *EXECUTION_ADJUSTED_KINDS,
    *LEGACY_KINDS,
    "cost_sensitivity",
    "entry_diagnostics",
    "exit_diagnostics",
    "stop_take_profit",
    "session_performance",
    "month_performance",
    "random_entry_comparison",
)
CHANGES: Final = ("entry_rule", "side_filter", "exit_rule", "stop_target", "session_filter", "regime_filter",
                  "turnover")  # fmt: skip
PROJECTED: Final = ("lesson_id", "format", "tier", "kind", "span_class", "generator_visible", "provenance",
                    "observation", "metrics", "sample", "hypothesis", "limitations")  # fmt: skip
LIMITATION: Final = (
    "development data only: a diagnosis on the data the strategy was evaluated on, never evidence that a change "
    "will work; every change is a new version, re-tested on the same development data and later on unseen data"
)


def eligibility(record: Mapping[str, Any], trades: int) -> dict[str, Any]:
    """Every policy rule for one evidence record (``record``: the campaign's evidence record view)."""
    reasons: list[str] = []
    if record.get("data_authorization") != POLICY["authorization"]:
        reasons.append(
            f"data authorization {record.get('data_authorization')} (needs {POLICY['authorization']})"
        )
    if record.get("engineering_verdict") != POLICY["engineering"]:
        reasons.append("engineering verdict is not PASS")
    if not record.get("learning_eligible"):
        reasons.append("not learning-eligible")
    found: list[str] = []
    start, end = str(record.get("window_start") or ""), str(record.get("window_end") or "")
    span: dict[str, Any] = {"span_class": "U", "spans": []}
    visible = False
    if start and end:
        try:
            span = spans.classify(start, end)
            found = list(span["spans"])
            visible = spans.generator_visible_at(start) and spans.generator_visible_at(
                spans._aware(end) - timedelta(seconds=1)
            )
        except ValueError:
            span, visible = {"span_class": "U", "spans": []}, False
    if (
        span["span_class"] != "D"
        or not found
        or not set(found) <= set(POLICY["spans"])
        or not visible
    ):
        reasons.append("window outside the development spans of the policy")
    if trades < POLICY["min_trades"]:
        reasons.append(f"{trades} trades (needs {POLICY['min_trades']})")
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "spans": found,
        "policy_sha256": POLICY_SHA256,
    }


def _id(lesson: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(lesson, sort_keys=True, default=str).encode()).hexdigest()


def _hyp(
    title: str, mechanism: str, metric: str, direction: str, size: float, change: str
) -> dict[str, Any]:
    opposite = {"increase": "does not increase", "decrease": "does not decrease", "at_least": "stays below",
                "at_most": "stays above"}[direction]  # fmt: skip
    return {"title": title, "mechanism": mechanism, "prediction": {"metric": metric, "direction": direction, "size": size},
            "falsification": f"{metric} {opposite} {size} on the re-test of the new version", "change": change}  # fmt: skip


def _groups(groups: Mapping[str, Mapping[str, Any]], minimum: int) -> dict[str, dict[str, Any]]:
    return {k: {"trades": int(g["trades"]), "net": g["net"], "expectancy": g["expectancy"], "win_rate": g["win_rate"]}
            for k, g in groups.items() if int(g["trades"]) >= minimum}  # fmt: skip


def build(record: Mapping[str, Any], diag: Mapping[str, Any], *, random_median_net: float | None = None,
          stress: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """Development lessons of one ELIGIBLE record (``diag``: its ``research.diagnostics`` body). Not eligible: []."""
    s = diag["summary"]
    n = int(s["trades"])
    found = eligibility(record, n)
    if not found["eligible"]:
        return []
    provenance = {"evidence_id": record.get("evidence_id"), "strategy_version": record.get("strategy_version"),
                  "dataset_sha256": record.get("dataset_sha256"), "source": record.get("source"),
                  "window": {"start": str(record.get("window_start")), "end": str(record.get("window_end"))},
                  "spans": found["spans"], "diagnostics_id": diag.get("diagnostics_id"),
                  "authorization": record.get("data_authorization"), "policy_sha256": POLICY_SHA256}  # fmt: skip
    minimum = int(POLICY["min_group_trades"])
    out: list[dict[str, Any]] = []

    def add(
        kind: str, observation: str, metrics: dict[str, Any], hypothesis: dict[str, Any] | None
    ) -> None:
        lesson = {"format": FORMAT, "tier": TIER, "kind": kind, "span_class": "D", "generator_visible": True,
                  "provenance": provenance, "observation": observation, "metrics": metrics,
                  "sample": {"trades": n, "sufficient": n >= POLICY["min_trades"]}, "hypothesis": hypothesis,
                  "limitations": [LIMITATION, *[str(x) for x in diag.get("limitations") or []][:4]]}  # fmt: skip
        lesson["lesson_id"] = _id(lesson)
        out.append(lesson)

    gross, net = float(s["gross"]), float(s["net"])
    # policy 2: the gross already pays the modeled spread and slippage (they are in the fill prices); only the
    # commission and the swap separate it from the net
    if gross <= 0:
        add("negative_execution_adjusted_gross", "execution-adjusted gross at or below zero: after the modeled spread "
            "and slippage (paid in the fill prices) the entries carry no edge; commission and swap are not the "
            "cause", {"trades": n, "execution_adjusted_gross": gross, "gross_per_trade": round(gross / n, 6),
                      "net": net, "commission_and_swap": round(gross - net, 6)},
            _hyp("Change the entry signal", "the entries carry no edge after the spread and slippage they pay",
                 "summary.gross", "increase", 0, "entry_rule"))  # fmt: skip
    elif net <= 0:
        add("negative_after_commission", "positive execution-adjusted gross, negative after the commission (and "
            "swap): the edge per trade is smaller than the commission per trade",
            {"trades": n, "execution_adjusted_gross": gross, "net": net,
             "commission_and_swap_per_trade": round((gross - net) / n, 6)},
            _hyp("Fewer, larger trades", "the per-trade edge is smaller than the per-trade commission", "summary.net",
                 "increase", 0, "turnover"))  # fmt: skip
    if stress and stress.get("net") is not None:
        stressed = float(stress["net"])
        sensitivity = round((net - stressed) / abs(net), 6) if net else None
        survives = stressed > 0
        add("cost_sensitivity", f"the mandatory cost stress ({stress.get('scenario')}) moves net from {net} to "
            f"{stressed}", {"base_net": net, "stress_net": stressed, "sensitivity": sensitivity,
                             "stress_scenario": stress.get("scenario"), "survives_stress": survives},
            None if survives else _hyp("Require a larger edge per trade", "the result does not survive higher costs",
                                       "stress.net", "increase", 0, "turnover"))  # fmt: skip
    sides = _groups(diag.get("sides") or {}, minimum)
    if sides:
        worst = min(sides, key=lambda k: sides[k]["expectancy"])
        best = max(sides, key=lambda k: sides[k]["expectancy"])
        split = sides[best]["expectancy"] > 0 >= sides[worst]["expectancy"] and best != worst
        add("entry_diagnostics", f"by side: {best} expectancy {sides[best]['expectancy']}, {worst} "
            f"{sides[worst]['expectancy']}", {"sides": sides,
                                              "immediate_reversal_share": (diag.get("excursions") or {}).get(
                                                  "immediate_reversal_share")},
            _hyp(f"Trade the {best} side only", f"the {worst} entries lose on this data", f"sides.{best}.expectancy",
                 "at_least", 0, "side_filter") if split else
            _hyp("Confirm the signal before entering", "neither side carries an edge", "summary.expectancy",
                 "increase", 0, "entry_rule"))  # fmt: skip
    exits = _groups(diag.get("exits") or {}, 1)
    if exits:
        worst_exit = min(exits, key=lambda k: exits[k]["net"])
        add("exit_diagnostics", f"the {worst_exit} exits carry the largest loss ({exits[worst_exit]['net']})",
            {"exits": exits, "mean_win_r": (diag.get("r") or {}).get("mean_win_r"),
             "mean_loss_r": (diag.get("r") or {}).get("mean_loss_r")},
            _hyp(f"Revise the {worst_exit} exit", f"the {worst_exit} exits concentrate the losses",
                 f"exits.{worst_exit}.net", "increase", 0, "exit_rule"))  # fmt: skip
        stops = sum(v["trades"] for k, v in exits.items() if k.startswith("stop"))
        targets = exits.get("target", {}).get("trades", 0)
        payoff, win_rate = s.get("payoff_ratio"), s.get("win_rate")
        breakeven = round(1 / (1 + payoff), 6) if payoff else None
        add("stop_take_profit", f"stops {stops}, targets {targets} of {n} trades; win rate {win_rate} against a "
            f"break-even win rate {breakeven}", {"stop_share": round(stops / n, 6), "target_share": round(targets / n, 6),
                                                  "stop_gap_exits": exits.get("stop_gap", {}).get("trades", 0),
                                                  "payoff_ratio": payoff, "win_rate": win_rate,
                                                  "breakeven_win_rate": breakeven},
            _hyp("Rebalance the stop and the target", "the win rate is below the break-even win rate of the payoff",
                 "summary.win_rate", "at_least", breakeven or 0.5, "stop_target")
            if breakeven is not None and win_rate is not None and win_rate < breakeven else None)  # fmt: skip
    sessions = _groups(diag.get("sessions") or {}, minimum)
    if sessions:
        worst_s = min(sessions, key=lambda k: sessions[k]["expectancy"])
        best_s = max(sessions, key=lambda k: sessions[k]["expectancy"])
        add("session_performance", f"best session {best_s} ({sessions[best_s]['expectancy']} per trade), worst "
            f"{worst_s} ({sessions[worst_s]['expectancy']})", {"sessions": sessions},
            _hyp(f"Skip the {worst_s} session", f"the {worst_s} session loses on this data",
                 f"sessions.{worst_s}.expectancy", "at_least", 0, "session_filter")
            if sessions[worst_s]["expectancy"] < 0 else None)  # fmt: skip
    months = _groups(diag.get("months") or {}, 1)
    if len(months) >= 2:
        positive = sum(1 for m in months.values() if m["net"] > 0)
        add("month_performance", f"{positive} of {len(months)} calendar months positive",
            {"months": len(months), "positive_months": positive,
             "worst_month_net": min(m["net"] for m in months.values()),
             "best_month_net": max(m["net"] for m in months.values())},
            _hyp("Add a regime condition", "the result changes with the market regime from month to month",
                 "positive_months_share", "increase", 0.5, "regime_filter")
            if positive / len(months) < 0.5 else None)  # fmt: skip
    if random_median_net is not None:
        beaten = net > random_median_net
        add("random_entry_comparison", f"net {net} against {random_median_net} for the median random strategy with "
            "the same trade structure", {"strategy_net": net, "random_median_net": random_median_net,
                                         "above_random_median": beaten},
            None if beaten else _hyp("Replace the entry signal", "entries do no better than random entries with the "
                                     "same holding times, sides and costs", "summary.net", "increase",
                                     random_median_net, "entry_rule"))  # fmt: skip
    return out


def project(lessons: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The generator-facing projection: development lessons only, allowlisted fields only (fail closed)."""
    return [
        {k: lesson[k] for k in PROJECTED}
        for lesson in lessons
        if lesson.get("format") == FORMAT
        and lesson.get("tier") == TIER
        and lesson.get("kind") in KINDS
    ]
