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
structure (the random strategies' MEDIAN only: no percentile, no gate threshold, no pass/fail). Policy 3 (2026-12-23)
adds the split into the market's own move and the strategy's part and advises a side or a session only on the latter.
Every lesson carries
its evidence provenance (evidence id, dataset sha256, window, spans, diagnostics id, policy sha256) and one testable
hypothesis (title, mechanism, prediction, falsification, the kind of change). Gate verdicts, benchmark percentiles,
DSR, trial counts, validation data and anything outside the policy spans never appear; the generator firewall
(``research.firewall``) checks every payload unchanged.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import time, timedelta
from typing import Any, Final

from maq_api.research import spans

FORMAT: Final = "techi-dev-lesson/1"
TIER: Final = "D"  # development diagnostic: improvement loop only; never G, never a reclassified X
POLICY_V2: Final[dict[str, Any]] = {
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
POLICY_V2_SHA256: Final = hashlib.sha256(json.dumps(POLICY_V2, sort_keys=True).encode()).hexdigest()
#: policy 3 (operator, 2026-12-23): no advice from past net alone. Eligibility and every data rule are policy 2's.
#: Policy 2 lessons stay reproducible (``build(version=2)``) and recorded ones are never rewritten.
POLICY: Final[dict[str, Any]] = {
    **POLICY_V2,
    "format": "techi-dev-learning-policy/3",
    "market": "each result is split into the market's own move and the strategy's part (techi-market-adjusted/1); a "
              "side or a session is only advised on the strategy's part, never on net",
    "benchmark": "the random strategies' median, moved to the strategy's own exposure: the same trade count, side, "
                 "holding time, volume and costs",
    "advice": "only from the strategy's part; a loss or a gain that the market's own move explains gives none",
    # a group is advised against only when the worst and the best differ by this many standard errors: about a 5 %
    # error without any real difference, for two sides and for the extremes of six session buckets
    "min_separation_side": 2.0,
    "min_separation_session": 2.9,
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
    "market_adjusted_result",  # policy 3
)
CHANGES: Final = ("entry_rule", "side_filter", "exit_rule", "stop_target", "session_filter", "regime_filter",
                  "turnover")  # fmt: skip
PROJECTED: Final = ("lesson_id", "format", "tier", "kind", "span_class", "generator_visible", "provenance",
                    "observation", "metrics", "sample", "hypothesis", "limitations")  # fmt: skip
LIMITATION: Final = (
    "development data only: a diagnosis on the data the strategy was evaluated on, never evidence that a change "
    "will work; every change is a new version, re-tested on the same development data and later on unseen data"
)


def eligibility(
    record: Mapping[str, Any], trades: int, *, policy_sha256: str = POLICY_SHA256
) -> dict[str, Any]:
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
        "policy_sha256": policy_sha256,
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


def _fewer() -> dict[str, Any]:
    return _hyp("Fewer, larger trades", "the strategy's own edge per trade is smaller than its costs per trade",
                "market.net_without_market", "increase", 0, "turnover")  # fmt: skip


def _apart(low: Mapping[str, Any], high: Mapping[str, Any], minimum: float) -> bool:
    """Whether two groups' results without the market differ by at least ``minimum`` standard errors."""
    a, b = low.get("standard_error"), high.get("standard_error")
    if a is None or b is None or a + b <= 0:
        return False
    gap = float(high["net_without_market_per_trade"]) - float(low["net_without_market_per_trade"])
    return bool(gap >= minimum * float(a**2 + b**2) ** 0.5)


def _own(groups: Mapping[str, Mapping[str, Any]], minimum: int) -> dict[str, dict[str, Any]]:
    """Policy 3: per group its trades and per-trade result with and without the market's move."""
    return {k: {"trades": g["trades"], "expectancy": round(float(g["net"]) / g["trades"], 4),
                "expectancy_without_market": g["net_without_market_per_trade"], "standard_error": g["standard_error"]}
            for k, g in groups.items() if int(g["trades"]) >= minimum}  # fmt: skip


def _separated(
    groups: Mapping[str, Mapping[str, Any]], minimum: int, distance: float
) -> tuple[str, str] | None:
    """(worst, best) when the worst group loses without the market, the best earns and they are ``distance`` apart."""
    usable = {k: g for k, g in groups.items() if int(g["trades"]) >= minimum}
    if len(usable) < 2:
        return None
    order = sorted(usable, key=lambda k: float(usable[k]["net_without_market_per_trade"]))
    worst, best = order[0], order[-1]
    if not (
        usable[worst]["net_without_market_per_trade"]
        <= 0
        < usable[best]["net_without_market_per_trade"]
    ):
        return None
    return (worst, best) if _apart(usable[worst], usable[best], distance) else None


def build(record: Mapping[str, Any], diag: Mapping[str, Any], *, random_median_net: float | None = None,
          stress: Mapping[str, Any] | None = None, market: Mapping[str, Any] | None = None,
          version: int = 3) -> list[dict[str, Any]]:  # fmt: skip
    """Development lessons of one ELIGIBLE record (``diag``: its ``research.diagnostics`` body). Not eligible: [].

    ``market``: the record's ``directional.from_fills`` view. Without it policy 3 states the facts and advises
    nothing (never a fall-back to net). ``version=2``: the earlier policy, byte for byte, to reproduce its recorded
    lessons; no generator payload is built from it any more."""
    if version not in (2, 3):
        raise ValueError(f"unknown lesson policy version {version}")
    v3 = version == 3
    policy_sha256 = POLICY_SHA256 if v3 else POLICY_V2_SHA256
    view = market if v3 and market and market.get("status") == "available" else None
    edge = (
        view is not None and view["whole"]["strategy_part"] > 0
    )  # before commission, without the market's move
    lost = (
        view is not None and view["whole"]["net_without_market"] <= 0
    )  # after every cost, without it
    s = diag["summary"]
    n = int(s["trades"])
    found = eligibility(record, n, policy_sha256=policy_sha256)
    if not found["eligible"]:
        return []
    provenance = {"evidence_id": record.get("evidence_id"), "strategy_version": record.get("strategy_version"),
                  "dataset_sha256": record.get("dataset_sha256"), "source": record.get("source"),
                  "window": {"start": str(record.get("window_start")), "end": str(record.get("window_end"))},
                  "spans": found["spans"], "diagnostics_id": diag.get("diagnostics_id"),
                  "authorization": record.get("data_authorization"), "policy_sha256": policy_sha256}  # fmt: skip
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
            "and slippage (paid in the fill prices) " + (
                "the entries carry no edge" if not v3 or (view is not None and not edge) else
                "the total is negative, but without the market's own move the entries earn" if edge else
                "the total is negative; the market's own move could not be separated") +
            "; commission and swap are not the cause", {"trades": n, "execution_adjusted_gross": gross, "gross_per_trade": round(gross / n, 6),
                      "net": net, "commission_and_swap": round(gross - net, 6)},
            _hyp("Change the entry signal", "the entries carry no edge after the spread and slippage they pay",
                 "summary.gross" if not v3 else "market.strategy_part", "increase", 0, "entry_rule")
            if not v3 or (view is not None and not edge) else None)  # fmt: skip
    elif net <= 0:
        add("negative_after_commission", "positive execution-adjusted gross, negative after the commission (and "
            "swap): the edge per trade is smaller than the commission per trade",
            {"trades": n, "execution_adjusted_gross": gross, "net": net,
             "commission_and_swap_per_trade": round((gross - net) / n, 6)},
            _hyp("Fewer, larger trades", "the per-trade edge is smaller than the per-trade commission", "summary.net",
                 "increase", 0, "turnover") if not v3 else _fewer() if edge and lost else None)  # fmt: skip
    if view is not None:
        w = view["whole"]
        carried = gross > 0 and w["strategy_part"] <= 0
        add("market_adjusted_result", f"net {w['net']}: the market's own move gives {w['market_part']} of the gross "
            f"{w['gross']}; without it the net is {w['net_without_market']}",
            {"net": w["net"], "gross": w["gross"], "market_part": w["market_part"],
             "strategy_part": w["strategy_part"], "net_without_market": w["net_without_market"],
             "net_without_market_per_trade": w["net_without_market_per_trade"],
             "standard_error": w["standard_error"], "sides_carried_by_market": view["sides_carried_by_market"]},
            _hyp("Replace the entry signal", "the gross is the market's own move over the hours held: any entries on "
                 "these sides for as long would have earned it", "market.strategy_part", "increase", 0, "entry_rule")
            if carried else _fewer() if net > 0 and edge and lost else None)  # fmt: skip
    if stress and stress.get("net") is not None:
        stressed = float(stress["net"])
        sensitivity = round((net - stressed) / abs(net), 6) if net else None
        survives = stressed > 0
        add("cost_sensitivity", f"the mandatory cost stress ({stress.get('scenario')}) moves net from {net} to "
            f"{stressed}", {"base_net": net, "stress_net": stressed, "sensitivity": sensitivity,
                             "stress_scenario": stress.get("scenario"), "survives_stress": survives},
            None if (survives if not v3 else not edge or view is None
                     or stressed - view["whole"]["market_part"] > 0) else _hyp("Require a larger edge per trade", "the result does not survive higher costs",
                                       "stress.net", "increase", 0, "turnover"))  # fmt: skip
    sides = _groups(diag.get("sides") or {}, minimum)
    reversal = {
        "immediate_reversal_share": (diag.get("excursions") or {}).get("immediate_reversal_share")
    }
    if v3 and view is None and sides:
        add("entry_diagnostics", "by side: the market's own move could not be separated, so the sides cannot be "
            "compared", {"sides": sides, **reversal}, None)  # fmt: skip
    elif v3 and view is not None and sides:
        own = _own(view["by_side"], minimum)
        apart = _separated(view["by_side"], minimum, POLICY["min_separation_side"])
        text = ", ".join(f"{k} {g['expectancy']} per trade, {g['expectancy_without_market']} without the market's move"
                         for k, g in sorted(own.items()))  # fmt: skip
        neither = bool(own) and all(
            float(g["expectancy_without_market"]) <= 0 for g in own.values()
        )
        add("entry_diagnostics", f"by side: {text}", {"sides": own, **reversal, "sides_differ": apart is not None},
            _hyp(f"Trade the {apart[1]} side only", f"without the market's move the {apart[0]} entries lose and the "
                 f"{apart[1]} entries earn, further apart than chance explains",
                 f"market.{apart[1]}.net_without_market_per_trade", "at_least", 0, "side_filter") if apart else
            _hyp("Confirm the signal before entering", "neither side earns anything beyond the market's own move",
                 "market.strategy_part", "increase", 0, "entry_rule") if neither else None)  # fmt: skip
    elif sides:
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
            # policy 3: a stop always holds the losses; that alone is no reason to change it
            None if v3 else _hyp(f"Revise the {worst_exit} exit", f"the {worst_exit} exits concentrate the losses",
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
            if breakeven is not None and win_rate is not None and win_rate < breakeven
            # policy 3: moving the exits cannot create an edge the entries do not have
            and (not v3 or (edge and lost)) else None)  # fmt: skip
    sessions = _groups(diag.get("sessions") or {}, minimum)
    if sessions:
        apart_s = (
            _separated(view["by_session"], minimum, POLICY["min_separation_session"])
            if view
            else None
        )
        own_s = _own(view["by_session"], minimum) if view else {}
        figures = {k: g["expectancy_without_market"] for k, g in own_s.items()} or {
            k: g["expectancy"] for k, g in sessions.items()}  # fmt: skip
        worst_s, best_s = (
            min(figures, key=lambda k: figures[k]),
            max(figures, key=lambda k: figures[k]),
        )
        add("session_performance", f"best session {best_s} ({figures[best_s]} per trade), worst "
            f"{worst_s} ({figures[worst_s]})" + (", without the market's move" if own_s else ""),
            {"sessions": own_s or sessions,
             **({"sessions_differ": apart_s is not None} if v3 else {})},
            (_hyp(f"Skip the {apart_s[0]} session", f"without the market's move the {apart_s[0]} entries lose, further "
                  "from the best session than chance explains", f"market.{apart_s[0]}.net_without_market_per_trade",
                  "at_least", 0, "session_filter") if apart_s else None) if v3 else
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
            # policy 3: a month's net follows the market's month; no advice from it
            if not v3 and positive / len(months) < 0.5 else None)  # fmt: skip
    if (
        v3
        and random_median_net is not None
        and view is not None
        and view["benchmark"].get("available")
    ):
        b = view["benchmark"]
        above = b["net_above_benchmark"] > 0
        add("random_entry_comparison", f"net {b['net_above_benchmark']} above the median random strategy with the same "
            "trade count, side, holding time, volume and costs", {
                "strategy_net": net, "matched_random_net": b["matched_net"],
                "net_above_matched_random": b["net_above_benchmark"],
                "exposure_correction": b["exposure_correction"], "above_random_median": above},
            None if above else _hyp("Replace the entry signal", "entries do no better than random entries with the "
                                    "same side, holding time, volume and costs", "market.net_above_random",
                                    "increase", 0, "entry_rule"))  # fmt: skip
    elif random_median_net is not None:
        beaten = net > random_median_net
        add("random_entry_comparison", f"net {net} against {random_median_net} for the median random strategy with "
            "the same trade structure", {"strategy_net": net, "random_median_net": random_median_net,
                                         "above_random_median": beaten},
            # policy 3 without the market view: the exposure cannot be matched, so no advice
            None if beaten or v3 else _hyp("Replace the entry signal", "entries do no better than random entries with the "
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


# ---------------------------------------------------------------------------- P1-03 learning attribution (on read)
# Operator-facing views derived from the RECORDED campaigns (their AI requests keep a copy of every lesson block they
# sent) and the stored evidence. Nothing is stored, nothing is re-run, no lesson is reclassified, and none of this is
# generator-facing except ``cross_timeframe_mechanisms`` (D facts only, firewall-checked by the caller, a preview).
# Technical success (every run produced evidence) and financial results are always reported apart.
ATTRIBUTION_FORMAT: Final = "techi-lesson-attribution/1"
WEAKNESS_FORMAT: Final = "techi-learning-weaknesses/1"
CROSS_TIMEFRAME_FORMAT: Final = "techi-cross-timeframe-mechanisms/1"
INFORMATIONAL: Final = (
    "informational: derived on read from recorded campaigns and stored evidence; never a gate, a filter, a blacklist, "
    "a ranking or a qualification; a run that produced evidence is a technical success, never a financial result"
)
LINKS: Final = (
    "co-occurrence links: the lessons a recorded AI request carried and the candidates it produced; a link is not a "
    "causal attribution (one request carries many lessons); 'cited' marks the lessons of the kind the round's "
    "hypothesis names"
)
#: pre-declared share of a timeframe's versions at which a weakness counts as recurring (never fitted to results)
RECURRING_SHARE: Final = 0.5
MAX_ATTRIBUTED_LESSONS: Final = 500
#: the prediction metrics an outcome carries (the gating run's evidence metrics; the worst stress run's net)
PREDICTED_METRICS: Final = {"summary.gross": ("base", "gross"), "summary.net": ("base", "net"),
                            "summary.expectancy": ("base", "expectancy"), "summary.win_rate": ("base", "win_rate"),
                            "stress.net": ("stress", "net")}  # fmt: skip
WEAKNESS_CODES: Final = {
    "no_execution_adjusted_edge": "base gross at or below zero (spread and slippage paid in the fills)",
    "commission_turns_negative": "positive base gross, base net at or below zero",
    "fails_cost_stress": "worst stress-run net at or below zero",
    "not_above_random_median": "base net at or below the random strategies' median net",
    "below_g5_sample": "fewer base trades than the G5 sample",
    "development_fail": "development stage status fail",
    "robustness_fail": "robustness stage status fail",
}


def duplicate_key(lesson: Mapping[str, Any]) -> tuple[str, str]:
    """Two lessons of the same strategy version and kind (e.g. the gating and the stress run's ``entry_diagnostics``)
    say nearly the same thing; the first one (relevance order) is the one worth its tokens."""
    return str((lesson.get("provenance") or {}).get("strategy_version")), str(lesson.get("kind"))


def dedupe(lessons: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The lessons without exact (same id) and near duplicates (``duplicate_key``), order kept."""
    seen_ids: set[str] = set()
    seen: set[tuple[str, str]] = set()
    out = []
    for lesson in lessons:
        key, lid = duplicate_key(lesson), str(lesson.get("lesson_id"))
        if lid in seen_ids or key in seen:
            continue
        seen_ids.add(lid)
        seen.add(key)
        out.append(dict(lesson))
    return out


def duplicate_stats(lessons: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ids = [str(x.get("lesson_id")) for x in lessons]
    kept = dedupe(lessons)
    return {"lessons": len(lessons), "unique_ids": len(set(ids)), "after_dedupe": len(kept),
            "near_duplicates": len(lessons) - len(kept), "rule": "same lesson id, or same strategy version and kind"}  # fmt: skip


def _stage_facts(
    stage: Mapping[str, Any] | None, metrics: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any] | None:
    if not stage:
        return None
    runs = [r for r in stage.get("runs") or [] if not r.get("unavailable")]
    base = next((r for r in runs if r.get("role") == "gating"), None)
    stress = [r for r in runs if r.get("role") == "stress" and r.get("net") is not None]
    m = dict(metrics.get(str((base or {}).get("evidence"))) or {})
    return {
        "status": stage.get("status"),
        "gating_evidence": (base or {}).get("evidence"),
        "technical": {"runs": len(runs), "with_evidence": sum(1 for r in runs if r.get("evidence")),
                      "evidence_complete": bool(runs) and all(r.get("evidence") for r in runs),
                      "failures": len(stage.get("technical") or [])},
        "financial": {"trades": (base or {}).get("trades"), "gross": m.get("gross"), "net": (base or {}).get("net"),
                      "expectancy": m.get("expectancy"), "win_rate": m.get("win_rate"),
                      "commission": m.get("commission"),
                      "stress_net": min(float(r["net"]) for r in stress) if stress else None,
                      "random_median_net": (base or {}).get("benchmark_median"),
                      "failing_gates": sorted({g for r in runs for g, v in (r.get("gates") or {}).items()
                                               if v == "fail"})},
    }  # fmt: skip


def outcomes(campaigns: Sequence[tuple[str, Mapping[str, Any]]],
             metrics: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """Per strategy version: its recorded development and robustness facts, merged across the campaigns that evaluated
    it (recoveries / continuations / robustness resumptions reuse the same evidence): the first recorded development
    stage with evidence, the latest recorded robustness stage. Recorded outcomes are read, never rewritten."""
    out: dict[str, dict[str, Any]] = {}
    for key, content in sorted(campaigns, key=lambda x: str(x[0])):
        for version, e in ((content.get("outcome") or {}).get("evaluations") or {}).items():
            stages = e.get("stages") or {}
            item = out.setdefault(
                str(version), {"campaigns": [], "development": None, "robustness": None}
            )
            item["campaigns"].append(str(key))
            dev = _stage_facts(stages.get("development"), metrics)
            if dev and (item["development"] is None or (dev["technical"]["evidence_complete"]
                                                        and not item["development"]["technical"]["evidence_complete"])):  # fmt: skip
                item["development"] = dev
            rob = _stage_facts(stages.get("robustness"), metrics)
            if rob and rob["technical"]["runs"]:
                item["robustness"] = rob
    return out


def prediction_values(
    diag: Mapping[str, Any], market: Mapping[str, Any] | None = None
) -> dict[str, float]:
    """The metrics a development-lesson prediction can name (``_hyp``), read from one ``research.diagnostics`` body:
    ``summary.*``, ``sides|sessions|exits.<group>.<field>`` and ``positive_months_share``."""
    out: dict[str, float] = {}
    for k in ("gross", "net", "expectancy", "win_rate", "payoff_ratio", "profit_factor"):
        if (diag.get("summary") or {}).get(k) is not None:
            out[f"summary.{k}"] = float(diag["summary"][k])
    for group in ("sides", "sessions", "exits"):
        for name, g in (diag.get(group) or {}).items():
            for k in ("expectancy", "net", "win_rate"):
                if g.get(k) is not None:
                    out[f"{group}.{name}.{k}"] = float(g[k])
    months = diag.get("months") or {}
    if months:
        out["positive_months_share"] = round(
            sum(1 for m in months.values() if m["net"] > 0) / len(months), 6
        )
    if market and market.get("status") == "available":  # policy 3: what its hypotheses predict
        out["market.strategy_part"] = float(market["whole"]["strategy_part"])
        out["market.net_without_market"] = float(market["whole"]["net_without_market"])
        if market["benchmark"].get("available"):
            out["market.net_above_random"] = float(market["benchmark"]["net_above_benchmark"])
        for name, g in {**market["by_side"], **market["by_session"]}.items():
            if g["net_without_market_per_trade"] is not None:
                out[f"market.{name}.net_without_market_per_trade"] = float(
                    g["net_without_market_per_trade"]
                )
    return out


def _metric(outcome: Mapping[str, Any] | None, metric: str,
            values: Mapping[str, Mapping[str, float]] | None = None) -> float | None:  # fmt: skip
    dev = (outcome or {}).get("development") or {}
    fin = dev.get("financial") or {}
    if metric == "stress.net":
        return None if fin.get("stress_net") is None else float(fin["stress_net"])
    found = (values or {}).get(str(dev.get("gating_evidence") or ""), {}).get(metric)
    if found is not None:
        return float(found)
    known = PREDICTED_METRICS.get(metric)
    value = fin.get(known[1]) if known else None
    return None if value is None else float(value)


def check_prediction(prediction: Mapping[str, Any] | None, parent: Mapping[str, Any] | None,
                     child: Mapping[str, Any] | None,
                     values: Mapping[str, Mapping[str, float]] | None = None) -> dict[str, Any]:  # fmt: skip
    """A recorded hypothesis prediction checked on the child's re-test against its parent (development data only:
    a held prediction is a development observation, never a validation)."""
    if not prediction:
        return {"result": "not_evaluated", "reason": "no recorded prediction"}
    metric, direction = str(prediction.get("metric")), str(prediction.get("direction"))
    size = float(prediction.get("size") or 0)
    base = {"metric": metric, "direction": direction, "size": size}
    after, before = _metric(child, metric, values), _metric(parent, metric, values)
    if after is None or (direction in ("increase", "decrease") and before is None):
        return {
            **base,
            "result": "not_evaluated",
            "reason": "the parent or the child carries no value of this metric (e.g. a group below its sample)",
        }
    if direction in ("increase", "decrease"):
        assert before is not None  # checked above
        delta = after - before if direction == "increase" else before - after
        held = delta > 0 and delta >= size
    elif direction == "at_least":
        held = after >= size
    elif direction == "at_most":
        held = after <= size
    else:
        return {**base, "result": "not_evaluated", "reason": f"unknown direction {direction}"}
    return {**base, "parent": before, "child": after, "result": "held" if held else "failed",
            **({"note": "size 0: only the predicted direction is tested (weakly falsifiable)"}
               if size == 0 and direction in ("increase", "decrease") else {})}  # fmt: skip


def _summary(cands: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def n(pred: Any) -> int:
        return sum(1 for c in cands if pred(c))

    def fin(c: Mapping[str, Any], k: str) -> Any:
        return (((c.get("outcome") or {}).get("development") or {}).get("financial") or {}).get(k)

    def stage(c: Mapping[str, Any], s: str) -> Any:
        return ((c.get("outcome") or {}).get(s) or {}).get("status")

    return {
        "candidates": len(cands),
        "technical": {"evaluated_with_evidence": n(lambda c: ((c.get("outcome") or {}).get("development") or {})
                                                   .get("technical", {}).get("evidence_complete")),
                      "not_evaluated": n(lambda c: not (c.get("outcome") or {}).get("development"))},
        "financial": {"positive_gross": n(lambda c: (fin(c, "gross") or 0) > 0),
                      "positive_net": n(lambda c: (fin(c, "net") or 0) > 0),
                      "positive_stress_net": n(lambda c: (fin(c, "stress_net") or 0) > 0),
                      "development_pass": n(lambda c: stage(c, "development") == "pass"),
                      "robustness_pass": n(lambda c: stage(c, "robustness") == "pass"),
                      "robustness_fail": n(lambda c: stage(c, "robustness") == "fail")},
        "predictions": {r: n(lambda c, r=r: (c.get("prediction") or {}).get("result") == r)
                        for r in ("held", "failed", "not_evaluated")},
    }  # fmt: skip


def attribution(campaigns: Sequence[tuple[str, Mapping[str, Any]]], metrics: Mapping[str, Mapping[str, Any]],
                hypotheses: Mapping[str, Mapping[str, Any]], current_ids: set[str] | None = None,
                values: Mapping[str, Mapping[str, float]] | None = None) -> dict[str, Any]:  # fmt: skip
    """``techi-lesson-attribution/1``: lesson -> AI request -> candidate -> outcome, from the recorded requests.

    ``metrics``: evidence id -> its stored metrics (gross, net, expectancy, win_rate, commission); ``hypotheses``:
    hypothesis key -> content; ``current_ids``: the lesson ids the CURRENT policy reproduces from the stored evidence
    (a recorded id outside it was built under an earlier policy or from data that changed: ``reproduced`` false);
    ``values``: gating evidence id -> ``prediction_values`` (the metrics a prediction can name). A request that
    carried no lesson (an initial generation without history) is listed with ``lessons`` 0."""
    found = outcomes(campaigns, metrics)
    requests: list[dict[str, Any]] = []
    lessons: dict[str, dict[str, Any]] = {}
    for key, content in sorted(campaigns, key=lambda x: str(x[0])):
        generated = {
            str(g.get("version")): g for g in content.get("generated") or [] if g.get("version")
        }
        for r in content.get("ai") or []:
            if r.get("status") != "done":
                continue
            block = r.get("improvement") or r.get("history") or {}
            recorded = [x for x in block.get("lessons") or [] if isinstance(x, Mapping)]
            ids = [
                str(i)
                for i in block.get("lesson_ids") or [str(x.get("lesson_id")) for x in recorded]
            ]
            kinds = {str(x.get("lesson_id")): x for x in recorded}
            source = r.get("source") if r.get("kind") == "improve" else None
            cands = []
            for v in r.get("versions") or []:
                g = generated.get(str(v)) or {}
                hyp = hypotheses.get(str(g.get("hypothesis") or "")) or {}
                parent = str(g.get("parent") or source or "") or None
                cands.append({"version": str(v), "parent": parent, "hypothesis": g.get("hypothesis"),
                              "lineage": g.get("lineage"), "outcome": found.get(str(v)),
                              "prediction": check_prediction(hyp.get("prediction"), found.get(parent or ""),
                                                             found.get(str(v)), values) if source else None})  # fmt: skip
            cited = {str((hypotheses.get(str(c["hypothesis"] or "")) or {}).get("family") or "")
                     .removeprefix("dev-lesson:") for c in cands} - {""}  # fmt: skip
            summary = _summary(cands)
            requests.append({"campaign": str(key), "request": r.get("id"), "kind": r.get("kind"), "source": source,
                             "lessons": len(ids), "reproduced": None if current_ids is None
                             else sum(1 for i in ids if i in current_ids),
                             "duplicates": duplicate_stats(recorded) if recorded else None,
                             "lesson_kinds": dict(sorted(Counter(str(x.get("kind")) for x in recorded).items())),
                             "cited_kinds": sorted(cited), "candidates": cands, "summary": summary})  # fmt: skip
            for lid in ids:
                x = kinds.get(lid) or {}
                item = lessons.setdefault(lid, {"lesson_id": lid, "kind": x.get("kind"),
                                                "strategy_version": (x.get("provenance") or {}).get("strategy_version"),
                                                "requests": [], "campaigns": [], "candidates": [], "cited": False})  # fmt: skip
                item["requests"].append(r.get("id"))
                if str(key) not in item["campaigns"]:
                    item["campaigns"].append(str(key))
                item["cited"] = item["cited"] or (str(x.get("kind")) in cited and source is not None
                                                  and item["strategy_version"] == source)  # fmt: skip
                for c in cands:
                    if c["version"] not in [y["version"] for y in item["candidates"]]:
                        item["candidates"].append(c)
    rows = []
    for item in lessons.values():
        rows.append({**{k: item[k] for k in ("lesson_id", "kind", "strategy_version", "requests", "campaigns",
                                              "cited")},
                     "reproduced": None if current_ids is None else item["lesson_id"] in current_ids,
                     "candidates": [c["version"] for c in item["candidates"]],
                     "outcomes": _summary(item["candidates"])})  # fmt: skip
    rows.sort(key=lambda x: (-len(x["candidates"]), str(x["lesson_id"])))
    every = [c for r in requests for c in r["candidates"]]
    return {"format": ATTRIBUTION_FORMAT, "notice": INFORMATIONAL, "links": LINKS,
            "requests": requests, "lessons": rows[:MAX_ATTRIBUTED_LESSONS], "lessons_total": len(rows),
            "totals": {"requests": len(requests), "lessons": len(rows),
                       "reproduced": None if current_ids is None else sum(1 for x in rows if x["reproduced"]),
                       **_summary(list({c["version"]: c for c in every}.values()))}}  # fmt: skip


def _median(values: Sequence[float]) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    return round(ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2, 6)


def _codes(outcome: Mapping[str, Any], g5: int) -> set[str]:
    dev = outcome.get("development") or {}
    fin = dev.get("financial") or {}
    found: set[str] = set()
    gross, net, stress = fin.get("gross"), fin.get("net"), fin.get("stress_net")
    if gross is not None and gross <= 0:
        found.add("no_execution_adjusted_edge")
    elif gross is not None and net is not None and net <= 0:
        found.add("commission_turns_negative")
    if stress is not None and stress <= 0:
        found.add("fails_cost_stress")
    if (
        net is not None
        and fin.get("random_median_net") is not None
        and net <= float(fin["random_median_net"])
    ):
        found.add("not_above_random_median")
    if fin.get("trades") is not None and int(fin["trades"]) < g5:
        found.add("below_g5_sample")
    if dev.get("status") == "fail":
        found.add("development_fail")
    if (outcome.get("robustness") or {}).get("status") == "fail":
        found.add("robustness_fail")
    return found


def weaknesses(
    versions: Mapping[str, Mapping[str, Any]], *, g5: int | None = None
) -> dict[str, Any]:
    """``techi-learning-weaknesses/1``: recurring weaknesses per timeframe (M5 / M15 / H1 ...), informational only.

    ``versions``: version -> {"timeframe", "mechanism" (key or None), "outcome" (``outcomes``), "costs" (the gating
    run's ``techi-cost-breakdown/1`` totals when consistent, else None)}. A code is recurring in a timeframe when it
    holds for at least ``RECURRING_SHARE`` of the versions evaluated with complete development evidence there."""
    if g5 is None:
        from maq_api.research import qualification

        g5 = qualification.G5_MIN_TRADES
    by_tf: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for v, item in versions.items():
        by_tf.setdefault(str(item.get("timeframe") or "unknown"), []).append((v, item))
    out: dict[str, Any] = {}
    mechanisms: dict[str, dict[str, dict[str, int]]] = {}
    for tf, items in sorted(by_tf.items()):
        done = [(v, x) for v, x in items
                if (((x.get("outcome") or {}).get("development") or {}).get("technical") or {}).get("evidence_complete")]  # fmt: skip
        counts: Counter[str] = Counter()
        gates: Counter[str] = Counter()
        for _v, x in done:
            counts.update(_codes(x["outcome"], g5))
            gates.update(x["outcome"]["development"]["financial"]["failing_gates"])
            m = mechanisms.setdefault(str(x.get("mechanism") or "unknown"), {}).setdefault(
                tf,
                {"versions": 0, "positive_gross": 0, "positive_net": 0, "positive_stress_net": 0},
            )
            fin = x["outcome"]["development"]["financial"]
            m["versions"] += 1
            m["positive_gross"] += int((fin.get("gross") or 0) > 0)
            m["positive_net"] += int((fin.get("net") or 0) > 0)
            m["positive_stress_net"] += int((fin.get("stress_net") or 0) > 0)
        fins = [x["outcome"]["development"]["financial"] for _v, x in done]
        rob = [
            x["outcome"]["robustness"]
            for _v, x in done
            if (x.get("outcome") or {}).get("robustness")
        ]
        costs = [x["costs"] for _v, x in done if x.get("costs")]
        before = sum(c["gross_before_execution"] for c in costs)
        spread, slip = sum(c["spread_cost"] for c in costs), sum(c["slippage_cost"] for c in costs)
        # a missing commission keeps every figure that needs it unavailable (never counted as zero)
        commission = (
            None
            if any(c.get("commission") is None for c in costs)
            else sum(c["commission"] for c in costs)
        )
        execution = None if commission is None else spread + slip + commission
        trades = sum(c["trades"] for c in costs)
        n = len(done)
        out[tf] = {
            "versions": len(items), "evaluated_with_evidence": n, "technical_incomplete": len(items) - n,
            "development_pass": sum(1 for _v, x in done if x["outcome"]["development"]["status"] == "pass"),
            "robustness": {"evaluated": len(rob), "pass": sum(1 for r in rob if r["status"] == "pass"),
                           "fail": sum(1 for r in rob if r["status"] == "fail")},
            "medians": {k: _median([float(f[k]) for f in fins if f.get(k) is not None])
                        for k in ("trades", "gross", "net", "stress_net")},
            "codes": {c: {"count": counts.get(c, 0), "share": round(counts.get(c, 0) / n, 4) if n else None}
                      for c in WEAKNESS_CODES},
            "recurring": sorted(c for c in WEAKNESS_CODES if n and counts.get(c, 0) / n >= RECURRING_SHARE),
            "failing_gates": dict(sorted(gates.items())),
            "execution_costs": {"versions": len(costs), "trades": trades,
                                "gross_before_execution": round(before, 2), "spread_cost": round(spread, 2),
                                "slippage_cost": round(slip, 2),
                                "commission": None if commission is None else round(commission, 2),
                                "cost_per_trade": round(execution / trades, 4) if trades and execution is not None
                                else None,
                                "share_of_gross_before_execution": round(execution / before, 4)
                                if before > 0 and execution is not None else None} if costs else None,
        }  # fmt: skip
    across = sorted({c for tf in out.values() for c in tf["recurring"]})
    return {"format": WEAKNESS_FORMAT, "notice": INFORMATIONAL, "recurring_share": RECURRING_SHARE, "g5_sample": g5,
            "codes": WEAKNESS_CODES, "timeframes": out,
            "cross_timeframe": {c: sorted(tf for tf, x in out.items() if c in x["recurring"]) for c in across},
            "mechanisms": dict(sorted(mechanisms.items()))}  # fmt: skip


def cross_timeframe_mechanisms(
    versions: Mapping[str, Mapping[str, Any]], eligible: set[str]
) -> dict[str, Any]:
    """``techi-cross-timeframe-mechanisms/1``: the generator-safe projection of the mechanism facts across timeframes
    (the same per-mechanism observations ``techi-history/1`` gives for one timeframe: versions, positive
    execution-adjusted gross, net above the random median, survives the cost stress). Only versions whose gating
    evidence is an ELIGIBLE development record (``eligible``: evidence ids under ``POLICY``) count; no gate, verdict,
    percentile, robustness or date. Informational, never binding; the caller firewall-checks it."""
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for item in versions.values():
        dev = (item.get("outcome") or {}).get("development") or {}
        if str(item.get("gating_evidence") or "") not in eligible:
            continue
        fin = dev.get("financial") or {}
        key = (str(item.get("mechanism") or "unknown"), str(item.get("timeframe") or "unknown"))
        a = agg.setdefault(key, {"mechanism": key[0], "timeframe": key[1], "versions": 0,
                                 "positive_execution_adjusted_gross": 0, "above_random_median": 0,
                                 "survives_stress": 0})  # fmt: skip
        a["versions"] += 1
        a["positive_execution_adjusted_gross"] += int((fin.get("gross") or 0) > 0)
        median = fin.get("random_median_net")
        a["above_random_median"] += int(median is not None and fin.get("net") is not None
                                        and float(fin["net"]) > float(median))  # fmt: skip
        a["survives_stress"] += int((fin.get("stress_net") or 0) > 0)
    return {"format": CROSS_TIMEFRAME_FORMAT, "policy_sha256": POLICY_SHA256,
            "observations": sorted(agg.values(), key=lambda a: (a["mechanism"], a["timeframe"])),
            "rule": "observations of development evidence on other timeframes; informational, never binding: a "
                    "mechanism is never blacklisted and a timeframe's result never transfers as a claim"}  # fmt: skip


# ---------------------------------------------------------------------------- WS-D1 diagnostic tier (2026-12-11)
# ``techi-dev-diagnostic/1``: structured, text-free DIAGNOSTIC lessons for EVERY evaluated development record, samples
# below the statistical minimum included (``POLICY["min_trades"]`` keeps every statistical lesson above unchanged: a
# 29-trade version produces no ``techi-dev-lesson/1`` lesson, but it produces diagnostic lessons here). The tier is kept
# apart from the statistical lessons by its own format, tier value ("diagnostic", never "D"), policy and projection:
# ``project`` above never selects one, so every existing generator payload stays byte-identical.
#
# Data rules are the statistical policy's (authorized_dev, engineering PASS, learning-eligible, released D span,
# generator-visible window; fail closed): only the minimum sample is dropped. Wording is neutral (observation CODES,
# ``DIAGNOSTIC_OBSERVATIONS``), never a gate name, verdict, DSR, percentile or validation datum; benchmark percentiles
# a caller supplies stay in the operator-only ``operator`` field, which ``project_diagnostic`` never emits.
DIAGNOSTIC_FORMAT: Final = "techi-dev-diagnostic/1"
DIAGNOSTIC_TIER: Final = "diagnostic"
STATISTICAL_TIER: Final = "statistical"
DIAGNOSTIC_POLICY: Final[dict[str, Any]] = {
    "format": "techi-dev-diagnostic-policy/1",
    "spans": ["xauusd-factory-is"],
    "authorization": "authorized_dev",
    "engineering": "PASS",
    "min_trades": 0,
    # the development sample requirement of a development candidate (equal to qualification.G5_MIN_TRADES; pinned by
    # a test, never read from a result) and the statistical learning minimum (POLICY["min_trades"])
    "development_sample_trades": 100,
    "learning_minimum_trades": 30,
    # excessive_filtering: the child keeps less than this share of its parent's trades
    "min_retained_trade_share": 0.5,
    # excessive_trade_frequency: trades per weekday of the evaluated window above this
    "max_trades_per_weekday": 10.0,
    # directional_concentration: one side's share of the trades at or above this
    "directional_share": 0.8,
    # drawdown: a closed-trade drawdown at least this multiple of a positive net (or any drawdown with net <= 0)
    "max_drawdown_to_net": 1.0,
    # spread / swap sensitivity: a stress scenario that turns a positive net non-positive, or moves net by at least
    # this share of |base net|
    "stress_change_share": 0.5,
    # regime_dependency: the top regime's share of the positive regime nets at or above this
    "regime_share": 0.8,
    "max_regimes": 8,
    "consumer": "campaign improvement loop (generator) and lesson retrieval, development diagnostics only",
    "never": ["validation (V), reused OOS (C) and hold-out (H) data", "reserved D spans (robustness)", "synthetic data",
              "technical failures", "gate verdicts", "benchmark percentiles or thresholds", "DSR", "trial counts",
              "a qualification or promotion claim"],
}  # fmt: skip
DIAGNOSTIC_POLICY_SHA256: Final = hashlib.sha256(
    json.dumps(DIAGNOSTIC_POLICY, sort_keys=True).encode()
).hexdigest()
DIAGNOSTIC_KINDS: Final = (
    "zero_trades",
    "insufficient_sample",
    "excessive_filtering",
    "excessive_trade_frequency",
    "directional_concentration",
    "benchmark_underperformance",
    "failed_structural_improvement",
    "spread_sensitivity",
    "swap_sensitivity",
    "drawdown",
    "regime_dependency",
)
#: the neutral observation of each kind (a code in the lesson; the sentence is constant and may be quoted once)
DIAGNOSTIC_OBSERVATIONS: Final = {
    "zero_trades": "the version opened no trade on the development data",
    "insufficient_sample": "trades below the development sample requirement",
    "excessive_filtering": "the version keeps a small share of its parent's trades",
    "excessive_trade_frequency": "trades per weekday above the frequency the policy names",
    "directional_concentration": "the trades concentrate on one side",
    "benchmark_underperformance": "net at or below the median of random entries with the same trade structure",
    "failed_structural_improvement": "the child does not beat its parent on stress net and net above random entries",
    "spread_sensitivity": "a higher spread removes most of the net or turns it non-positive",
    "swap_sensitivity": "a higher swap removes most of the net or turns it non-positive",
    "drawdown": "closed-trade drawdown large against the net",
    "regime_dependency": "the result depends on one market regime",
}
#: the structured direction of a change a diagnostic suggests (never free text)
DIAGNOSTIC_DIRECTIONS: Final = {
    "zero_trades": "loosen_entry_conditions",
    "insufficient_sample": "increase_trade_count",
    "excessive_filtering": "remove_or_relax_filters",
    "excessive_trade_frequency": "reduce_trade_count",
    "directional_concentration": "test_both_sides",
    "benchmark_underperformance": "change_entry_trigger",
    "failed_structural_improvement": "change_structure",
    "spread_sensitivity": "increase_edge_per_trade",
    "swap_sensitivity": "shorten_holding_time",
    "drawdown": "limit_losing_runs",
    "regime_dependency": "condition_on_regime",
}
#: the cost components each registered stress scenario raises (``services.research_costs`` STANDARD_SCENARIOS and
#: ``services.research_financing`` SWAP_STRESS); an unknown scenario is never classified
STRESS_COMPONENTS: Final = {
    "spread_x1_5": ("spread",),
    "spread_x2": ("spread",),
    "slippage_plus_1pt": ("slippage",),
    "commission_plus_20pct": ("commission",),
    "combined_stress": ("commission", "slippage", "spread"),
    "swap_stress": ("swap",),
}
SCOPE_KEYS: Final = ("instrument", "timeframe", "style", "family", "mechanism", "signature", "variant_signature",
                     "exit", "sides", "cost_profile", "dataset", "regime")  # fmt: skip
DIAGNOSTIC_PROJECTED: Final = ("lesson_id", "format", "tier", "kind", "span_class", "generator_visible", "observation",
                               "direction", "facts", "confidence", "scope", "provenance")  # fmt: skip
_SIDE_NAMES: Final = {"buy": "buy", "long": "buy", "1": "buy", "+1": "buy",
                      "sell": "sell", "short": "sell", "-1": "sell"}  # fmt: skip


def learning_tier(lesson: Mapping[str, Any]) -> str | None:
    """``statistical`` for a ``techi-dev-lesson/1`` lesson, ``diagnostic`` for a ``techi-dev-diagnostic/1`` one,
    None for anything else (never learning material)."""
    if lesson.get("format") == FORMAT and lesson.get("tier") == TIER:
        return STATISTICAL_TIER
    if lesson.get("format") == DIAGNOSTIC_FORMAT and lesson.get("tier") == DIAGNOSTIC_TIER:
        return DIAGNOSTIC_TIER
    return None


def diagnostic_eligibility(record: Mapping[str, Any]) -> dict[str, Any]:
    """The statistical policy's data rules without the minimum sample (fail closed)."""
    found = eligibility(record, int(POLICY["min_trades"]))
    return {"eligible": not found["reasons"], "reasons": found["reasons"], "spans": found["spans"],
            "policy_sha256": DIAGNOSTIC_POLICY_SHA256}  # fmt: skip


def sample_confidence(trades: int) -> dict[str, Any]:
    """Sample-based confidence: the share of the development sample requirement the trades reach (0..1) and its
    level (low below the learning minimum, medium below the development sample, high at or above it)."""
    need, low = (
        int(DIAGNOSTIC_POLICY["development_sample_trades"]),
        int(DIAGNOSTIC_POLICY["learning_minimum_trades"]),
    )
    n = max(int(trades), 0)
    level = "low" if n < low else "medium" if n < need else "high"
    return {"basis": "trades", "trades": n, "score": round(min(n / need, 1.0), 4), "level": level}


def diagnostic_scope(record: Mapping[str, Any], spec: Mapping[str, Any] | None = None, *, classifier: int = 1,
                     **extra: Any) -> dict[str, Any]:  # fmt: skip
    """The scope keys of one record (``SCOPE_KEYS``): instrument, timeframe and dataset from the record, the mechanism
    (key, signature, variant, exit style, sides) from ``spec`` (``candidates.mechanism_signature``), anything else
    (style, family, cost_profile, regime) from ``extra``. Unknown = absent, never guessed."""
    scope: dict[str, Any] = {"instrument": record.get("instrument"), "timeframe": record.get("timeframe"),
                             "dataset": record.get("dataset_sha256")}  # fmt: skip
    if spec:
        from maq_api.factory import candidates

        m = candidates.mechanism_signature(spec, classifier)
        scope.update({"mechanism": m["key"], "signature": m["signature"],
                      "variant_signature": m["variant_signature"], "exit": m["exit"], "sides": m["sides"]})  # fmt: skip
    scope.update({k: v for k, v in extra.items() if k in SCOPE_KEYS})
    return {k: scope[k] for k in SCOPE_KEYS if scope.get(k) is not None}


def _weekdays(start: str, end: str) -> int:
    try:
        lo, hi = spans._aware(start), spans._aware(end)
    except ValueError:
        return 0
    # the calendar days the window touches (an end at midnight is exclusive), counted Monday..Friday
    last = hi.date() if hi.time() != time(0) else hi.date() - timedelta(days=1)
    days = (last - lo.date()).days + 1
    return sum(1 for i in range(max(days, 0)) if (lo.date() + timedelta(days=i)).weekday() < 5)


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stress_facts(
    base_net: float, stress: Mapping[str, Any], component: str
) -> dict[str, Any] | None:
    """The worst registered scenario raising ``component`` (None: none present or nothing to observe)."""
    found = [(float(v["net"]), str(k)) for k, v in sorted(stress.items())
             if component in STRESS_COMPONENTS.get(str(k), ()) and isinstance(v, Mapping) and _num(v.get("net"))
             is not None]  # fmt: skip
    if not found:
        return None
    stressed, scenario = min(found)
    change = round(stressed - base_net, 6)
    relative = round(change / abs(base_net), 6) if base_net else None
    turns = base_net > 0 >= stressed
    share = float(DIAGNOSTIC_POLICY["stress_change_share"])
    if not (turns or (relative is not None and -relative >= share)):
        return None
    return {"scenario": scenario, "components": list(STRESS_COMPONENTS[scenario]), "base_net": base_net,
            "stress_net": stressed, "net_change": change, "relative_change": relative,
            "turns_non_positive": turns}  # fmt: skip


def build_diagnostic(
    record: Mapping[str, Any],
    diag: Mapping[str, Any] | None,
    *,
    campaign: str | None = None,
    parent_version: str | None = None,
    parent_trades: int | None = None,
    random_median_net: float | None = None,
    random_p95_net: float | None = None,
    improvement: Mapping[str, Any] | None = None,
    stress: Mapping[str, Mapping[str, Any]] | None = None,
    regimes: Mapping[str, Mapping[str, Any]] | None = None,
    scope: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Diagnostic lessons (``techi-dev-diagnostic/1``) of ONE evaluated development record, any sample size.

    ``record``: the campaign's evidence record view (``campaigns._diag``'s ``record`` + ``learning_eligible``);
    ``diag``: its ``research.diagnostics`` body (None, or a body without trades: ``zero_trades`` only from
    ``record["trades"]``); ``parent_trades``: the parent's trade count on the same stage (``excessive_filtering``);
    ``random_median_net`` / ``random_p95_net``: the random strategies of the same trade structure (the p95 stays
    operator-only); ``improvement``: ``{"improved": bool | None, "parent": {"stress_net", "net_above_random_median"},
    "child": {...}}`` with ``improved`` the caller's D2 comparison (``campaigns._dominates``);
    ``stress``: scenario -> ``{"net": float}`` (registered scenarios only, ``STRESS_COMPONENTS``); ``regimes``: an
    optional regime attribution label -> ``{"trades": int, "net": float}``; ``scope``: ``diagnostic_scope``.
    Not development data: [] (fail closed)."""
    found = diagnostic_eligibility(record)
    if not found["eligible"]:
        return []
    summary = (diag or {}).get("summary") or {}
    raw = summary.get("trades") if summary.get("trades") is not None else record.get("trades")
    n = int(raw) if raw is not None else 0
    net = _num(summary.get("net"))
    if net is None:
        net = _num(record.get("net"))
    provenance = {"evidence_id": record.get("evidence_id"), "strategy_version": record.get("strategy_version"),
                  "campaign": campaign, "parent_version": parent_version,
                  "dataset_sha256": record.get("dataset_sha256"), "source": record.get("source"),
                  "window": {"start": str(record.get("window_start")), "end": str(record.get("window_end"))},
                  "spans": found["spans"], "diagnostics_id": (diag or {}).get("diagnostics_id"),
                  "authorization": record.get("data_authorization"), "policy_sha256": DIAGNOSTIC_POLICY_SHA256}  # fmt: skip
    provenance = {k: v for k, v in provenance.items() if v is not None}
    confidence = sample_confidence(n)
    lesson_scope = {k: v for k, v in (scope or diagnostic_scope(record)).items()
                    if k in SCOPE_KEYS and v is not None}  # fmt: skip
    out: list[dict[str, Any]] = []

    def add(kind: str, facts: dict[str, Any], operator: dict[str, Any] | None = None) -> None:
        lesson: dict[str, Any] = {
            "format": DIAGNOSTIC_FORMAT, "tier": DIAGNOSTIC_TIER, "kind": kind, "span_class": "D",
            "generator_visible": True, "observation": kind, "direction": DIAGNOSTIC_DIRECTIONS[kind],
            "facts": facts, "confidence": confidence, "scope": lesson_scope, "provenance": provenance,
        }  # fmt: skip
        # the id names the generator-facing body (``project_diagnostic``); the operator-only part is not in it
        lesson["lesson_id"] = _id(lesson)
        if operator:
            lesson["operator"] = operator
        out.append(lesson)

    p = DIAGNOSTIC_POLICY
    need, low = int(p["development_sample_trades"]), int(p["learning_minimum_trades"])
    if n == 0:
        add("zero_trades", {"trades": 0})
    elif n < need:
        add("insufficient_sample", {"trades": n, "development_sample_trades": need, "learning_minimum_trades": low,
                                    "below_learning_minimum": n < low, "shortfall": need - n})  # fmt: skip
    if parent_trades is not None and int(parent_trades) > 0:
        retained = round(n / int(parent_trades), 6)
        if retained < float(p["min_retained_trade_share"]):
            add("excessive_filtering", {"trades": n, "parent_trades": int(parent_trades), "retained_share": retained,
                                        "min_retained_trade_share": p["min_retained_trade_share"]})  # fmt: skip
    if n:
        days = _weekdays(str(record.get("window_start") or ""), str(record.get("window_end") or ""))
        if days:
            rate = round(n / days, 6)
            if rate > float(p["max_trades_per_weekday"]):
                add("excessive_trade_frequency", {"trades": n, "weekdays": days, "trades_per_weekday": rate,
                                                  "max_trades_per_weekday": p["max_trades_per_weekday"]})  # fmt: skip
        sides: dict[str, int] = {}
        for name, g in ((diag or {}).get("sides") or {}).items():
            side = _SIDE_NAMES.get(str(name).lower())
            if side and isinstance(g, Mapping):
                sides[side] = sides.get(side, 0) + int(g.get("trades") or 0)
        basis = "trades"
        if not sum(sides.values()) and lesson_scope.get("sides") in ("long_only", "short_only"):
            sides, basis = {"buy" if lesson_scope["sides"] == "long_only" else "sell": n}, "rules"
        total = sum(sides.values())
        if total:
            top = max(sorted(sides), key=lambda k: sides[k])
            share = round(sides[top] / total, 6)
            if share >= float(p["directional_share"]):
                add("directional_concentration", {"dominant_side": top, "share": share,
                                                  "trades_by_side": dict(sorted(sides.items())), "basis": basis,
                                                  "directional_share": p["directional_share"]})  # fmt: skip
    if net is not None and random_median_net is not None and net <= float(random_median_net):
        operator = None
        if random_p95_net is not None:
            operator = {
                "random_p95_net": float(random_p95_net),
                "above_random_p95": net > float(random_p95_net),
            }
        add("benchmark_underperformance", {"strategy_net": net, "random_median_net": float(random_median_net),
                                           "net_above_random_median": round(net - float(random_median_net), 6)},
            operator)  # fmt: skip
    if improvement is not None and improvement.get("improved") is False:
        parent, child = improvement.get("parent") or {}, improvement.get("child") or {}
        add("failed_structural_improvement", {
            "comparison": "stress_net_and_net_above_random_median",
            "parent_stress_net": _num(parent.get("stress_net")), "child_stress_net": _num(child.get("stress_net")),
            "parent_net_above_random_median": _num(parent.get("net_above_random_median")),
            "child_net_above_random_median": _num(child.get("net_above_random_median")),
        })  # fmt: skip
    if stress and net is not None:
        for kind, component in (("spread_sensitivity", "spread"), ("swap_sensitivity", "swap")):
            facts = _stress_facts(net, stress, component)
            if facts is not None:
                add(kind, facts)
    drawdown = _num(summary.get("max_drawdown"))
    if drawdown is not None and drawdown > 0 and net is not None:
        ratio = round(drawdown / net, 6) if net > 0 else None
        if ratio is None or ratio >= float(p["max_drawdown_to_net"]):
            add("drawdown", {"max_drawdown": drawdown, "net": net, "drawdown_to_net": ratio,
                             "longest_losing_run": summary.get("longest_losing_run"),
                             "basis": "closed_trade_equity", "max_drawdown_to_net": p["max_drawdown_to_net"]})  # fmt: skip
    if regimes:
        groups = {str(k): {"trades": int(v.get("trades") or 0), "net": round(float(v["net"]), 6)}
                  for k, v in sorted(regimes.items())
                  if isinstance(v, Mapping) and _num(v.get("net")) is not None and int(v.get("trades") or 0) > 0}  # fmt: skip
        if len(groups) >= 2:
            ordered = sorted(groups, key=lambda k: (-groups[k]["net"], k))
            best, worst = ordered[0], ordered[-1]
            positive = sum(g["net"] for g in groups.values() if g["net"] > 0)
            top_share = round(groups[best]["net"] / positive, 6) if positive > 0 else None
            split = groups[best]["net"] > 0 >= groups[worst]["net"]
            if split or (top_share is not None and top_share >= float(p["regime_share"])):
                kept = {k: groups[k] for k in ordered[: int(p["max_regimes"])]}
                add("regime_dependency", {"regimes": kept, "best_regime": best, "worst_regime": worst,
                                          "top_positive_share": top_share, "sign_differs": split,
                                          "regime_share": p["regime_share"]})  # fmt: skip
    return out


def project_diagnostic(lessons: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The generator-facing projection of the diagnostic tier: ``techi-dev-diagnostic/1`` lessons of a known kind,
    allowlisted fields only (never ``operator``); anything else is dropped (fail closed)."""
    return [
        {k: lesson[k] for k in DIAGNOSTIC_PROJECTED if k in lesson}
        for lesson in lessons
        if lesson.get("format") == DIAGNOSTIC_FORMAT
        and lesson.get("tier") == DIAGNOSTIC_TIER
        and lesson.get("kind") in DIAGNOSTIC_KINDS
        and lesson.get("span_class") == "D"
        and lesson.get("generator_visible") is True
    ]
