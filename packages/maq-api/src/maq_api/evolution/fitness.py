"""SF2-09: multi-objective screening fitness of one candidate (plan §6.3).

Pure, deterministic, standard library only. The input is ONE entry of a ``techi-screen-result/1`` document
(``{"status", "error", "scenarios": {"base": M, "combined_stress": M}}``); the output is a vector of objectives for
the NSGA-II selection (:mod:`maq_api.evolution.selection`), a feasibility flag and diagnostics.

This is exploratory ranking on the search partition only. It is NOT a gate, never a verdict and never qualification
evidence: nothing here may be written to ``research_evidence`` or read as G1-G5.

Conventions:

* every objective is "higher is better" (costs are negated);
* a missing, ``None``, non-numeric or non-finite metric becomes :data:`WORST` (a large negative FINITE number, never
  ``-inf``), so comparisons and sorting stay total and deterministic and the function never raises on bad metrics;
* the primary profit objective is the ``combined_stress`` scenario (cost robustness), not ``base``;
* one-sided candidates are allowed: they are penalised on ``side_balance`` and flagged ``drift_dependent``, never
  excluded, and there is no long-only or frequency forcing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

FITNESS_FORMAT: Final = "techi-sf2-fitness/1"

#: Substitute for a missing / undefined objective: finite so that arithmetic and sorting never see ``-inf`` or NaN.
WORST: Final = -1.0e18
#: Upper clamp of every objective (symmetry with :data:`WORST`; real metrics are far below it).
BEST: Final = 1.0e18

#: Objective names in their fixed order (all maximised).
OBJECTIVE_KEYS: Final[tuple[str, ...]] = (
    "stress_net",  # combined_stress net profit
    "expectancy_r",  # combined_stress expectancy in R
    "neg_drawdown",  # -|combined_stress max drawdown|
    "stability",  # worst quarter net of combined_stress
    "parsimony",  # -complexity (conditions + indicators + management elements)
    "regime_balance",  # share of quarters with a positive combined_stress net, in [0, 1]
    "side_balance",  # min(long_net, short_net) / (|long_net| + |short_net|), in [-1, 0.5]
    "concentration",  # -top5_share of combined_stress
)

#: A side carrying more than this share of the positive net makes the candidate drift dependent (diagnostic flag).
DRIFT_SHARE: Final = 0.8


def _num(value: Any) -> float | None:
    """A finite float, or ``None`` for anything else (``bool`` is not a number here)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _clamp(value: float | None) -> float:
    return WORST if value is None else max(WORST, min(BEST, value))


def _map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _quarter_nets(metrics: Mapping[str, Any]) -> list[float] | None:
    """Quarter nets in key order; a ``None`` quarter (no trades) counts as 0.0, anything else non-numeric makes the
    whole series undefined (``None``)."""
    quarters = metrics.get("quarters")
    if not isinstance(quarters, Mapping) or not quarters:
        return None
    nets: list[float] = []
    for key in sorted(quarters, key=str):
        raw = quarters[key]
        if raw is None:
            nets.append(0.0)
            continue
        number = _num(raw)
        if number is None:
            return None
        nets.append(number)
    return nets


def _side(metrics: Mapping[str, Any], side: str) -> tuple[float | None, float | None]:
    block = _map(metrics.get(side))
    return _num(block.get("net")), _num(block.get("trades"))


def side_balance(long_net: float | None, short_net: float | None) -> float:
    """``min(long, short) / (|long| + |short|)``: 0.5 when both sides earn equally, 0 when one side earns everything
    and the other is flat, negative when a side loses (down to -1). Scale free; never forces a direction."""
    if long_net is None or short_net is None:
        return WORST
    denom = abs(long_net) + abs(short_net)
    if denom == 0.0:
        return 0.0
    return min(long_net, short_net) / denom


def objectives(
    result_entry: Mapping[str, Any], *, complexity: int, min_trades: int
) -> dict[str, Any]:
    """Objectives, feasibility and diagnostics of one screening result entry.

    ``feasible`` is True only when the entry's status is ``"ok"`` and the combined_stress trade count is at least
    ``min_trades`` (plan §6.3 feasibility floor; not a gate: infeasible members are ranked after feasible ones).
    ``complexity`` and ``min_trades`` are caller-side integers (>= 0); a wrong type or a negative value is a
    programming error and raises ``ValueError``. Metric problems never raise.
    """
    if isinstance(complexity, bool) or not isinstance(complexity, int) or complexity < 0:
        raise ValueError("complexity must be a non-negative int")
    if isinstance(min_trades, bool) or not isinstance(min_trades, int) or min_trades < 0:
        raise ValueError("min_trades must be a non-negative int")
    entry = _map(result_entry)
    status = entry.get("status")
    scenarios = _map(entry.get("scenarios"))
    stress = _map(scenarios.get("combined_stress"))
    base = _map(scenarios.get("base"))

    trades = _num(stress.get("trades"))
    feasible = status == "ok" and trades is not None and trades >= min_trades

    drawdown = _num(stress.get("max_drawdown"))
    quarters = _quarter_nets(stress)
    long_net, long_trades = _side(stress, "long")
    short_net, short_trades = _side(stress, "short")
    top5 = _num(stress.get("top5_share"))

    raw: dict[str, float | None] = {
        "stress_net": _num(stress.get("net")),
        "expectancy_r": _num(stress.get("expectancy_r")),
        "neg_drawdown": None if drawdown is None else -abs(drawdown),
        "stability": None if quarters is None else min(quarters),
        "parsimony": -float(complexity),
        "regime_balance": (
            None if quarters is None else sum(1 for q in quarters if q > 0.0) / len(quarters)
        ),
        "side_balance": None
        if long_net is None or short_net is None
        else side_balance(long_net, short_net),
        "concentration": None if top5 is None else -top5,
    }
    values = {key: _clamp(raw[key]) for key in OBJECTIVE_KEYS}
    missing = [key for key in OBJECTIVE_KEYS if raw[key] is None]

    positive_long = max(long_net or 0.0, 0.0)
    positive_short = max(short_net or 0.0, 0.0)
    positive = positive_long + positive_short
    dominant: str | None = None
    share: float | None = None
    if positive > 0.0:
        dominant = "long" if positive_long >= positive_short else "short"
        share = max(positive_long, positive_short) / positive
    error = entry.get("error")
    return {
        "format": FITNESS_FORMAT,
        "feasible": feasible,
        "objectives": values,
        "diagnostics": {
            "status": status if isinstance(status, str) else None,
            "error": error if isinstance(error, str) else None,
            "trades": trades,
            "min_trades": min_trades,
            "gross": _num(stress.get("gross")),
            "profit_factor": _num(stress.get("profit_factor")),
            "base_net": _num(base.get("net")),
            "long_net": long_net,
            "short_net": short_net,
            "long_trades": long_trades,
            "short_trades": short_trades,
            "dominant_side": dominant,
            "positive_side_share": share,
            "drift_dependent": share is not None and share > DRIFT_SHARE,
            "missing": missing,
        },
    }


# --------------------------------------------------------------------------- Strategy Factory 2.1 (techi-sf2-fitness/2)
FITNESS_FORMAT_V2: Final = "techi-sf2-fitness/2"
#: the screening engine a /2 campaign asks the sandbox for (``research.jobs.ScreenFitness``)
EDGE_ENGINE: Final = "techi-sf21-edge/1"
#: bound of every benchmark-relative z value (``research_engine.edge.Z_CLAMP``; mirrored here, the api image does not
#: ship the engine)
Z_BOUND: Final = 8.0
#: bound of the expectancy objective (R per trade); real values are far inside it
R_BOUND: Final = 10.0

#: Strategy Factory 2.1 objectives (all maximised, all bounded and finite; no sentinel ever enters a ranking):
#: - ``edge``: worst-scenario (base, combined_stress) robust z of the net against the strategy's own matched random
#:   null (techi-random-benchmark/1 semantics, screening seed bank) -- the quantity G2 tests;
#: - ``period_edge``: worst predeclared calendar-quarter edge over both scenarios (>= 2 qualified quarters each);
#:   with insufficient quarterly evidence it is ``min(0, edge) / 2``: no credit for unproven stability, no penalty
#:   beyond the overall edge (a quarter's z is about half the overall z over four quarters);
#: - ``expectancy_r`` (combined_stress), ``neg_drawdown`` (combined_stress), ``parsimony``.
#: Dropped from /1 (kept as diagnostics): ``stress_net`` (rewards market exposure the null also earns), ``stability`` /
#: ``regime_balance`` (replaced by ``period_edge``), ``side_balance`` (forced symmetry; the null already carries the
#: strategy's side mix) and ``concentration`` (undefined for net <= 0: the RC-0042 -1e18 sentinel).
OBJECTIVE_KEYS_V2: Final[tuple[str, ...]] = (
    "edge",
    "period_edge",
    "expectancy_r",
    "neg_drawdown",
    "parsimony",
)
#: the per-generation summary keys of a /2 campaign (stagnation reads them; front size is telemetry only)
HISTORY_KEYS_V2: Final[tuple[str, ...]] = ("best_edge", "best_expectancy_r")


def _bound(value: float | None, bound: float, missing: float) -> float:
    return missing if value is None else max(-bound, min(bound, value))


def objectives_v2(
    result_entry: Mapping[str, Any], *, complexity: int, min_trades: int
) -> dict[str, Any]:
    """``techi-sf2-fitness/2`` of one SF2.1 screening entry (with its ``edge`` block). ``feasible`` = status ok, both
    scenarios at or above ``min_trades`` and a usable (non-degenerate) null in both scenarios. Every objective is
    finite and bounded; a missing value is the bound's worst end, never :data:`WORST`. The /1 objectives are kept in
    the diagnostics for comparison (never ranked)."""
    legacy = objectives(result_entry, complexity=complexity, min_trades=min_trades)
    entry = _map(result_entry)
    block = _map(entry.get("edge"))
    scenarios = _map(entry.get("scenarios"))
    trades = [_num(_map(scenarios.get(s)).get("trades")) for s in ("base", "combined_stress")]
    enough = all(t is not None and t >= min_trades for t in trades)
    edge = _num(block.get("worst_edge_z"))
    period = _num(block.get("period_edge_z"))
    stress = _map(scenarios.get("combined_stress"))
    drawdown = _num(stress.get("max_drawdown"))
    edge_value = _bound(edge, Z_BOUND, -Z_BOUND)
    period_value = (
        _bound(period, Z_BOUND, -Z_BOUND) if period is not None else min(0.0, edge_value) / 2.0
    )
    values = {
        "edge": edge_value,
        "period_edge": period_value,
        "expectancy_r": _bound(_num(stress.get("expectancy_r")), R_BOUND, -R_BOUND),
        "neg_drawdown": -abs(drawdown) if drawdown is not None else -1.0e9,
        "parsimony": -float(complexity),
    }
    feasible = (
        entry.get("status") == "ok" and enough and block.get("status") == "ok" and edge is not None
    )
    edge_scenarios = _map(block.get("scenarios"))
    per_scenario = {name: {k: _map(edge_scenarios.get(name)).get(k)
                           for k in ("median", "p95", "scale", "rank", "edge_z", "g2_margin_z", "status",
                                     "quarters_qualified", "worst_quarter_edge_z")}
                    for name in ("base", "combined_stress") if name in edge_scenarios}  # fmt: skip
    return {
        "format": FITNESS_FORMAT_V2,
        "feasible": feasible,
        "objectives": values,
        "diagnostics": {
            **legacy["diagnostics"],
            "edge_level": block.get("level"),
            "edge_status": block.get("status"),
            "period_evidence": "sufficient" if period is not None else "insufficient",
            "edge_by_scenario": per_scenario,
            "g2_margin_z": min(
                (
                    float(v)
                    for v in (s.get("g2_margin_z") for s in per_scenario.values())
                    if isinstance(v, int | float)
                ),
                default=None,
            ),
            "objectives_v1": legacy["objectives"],
        },
    }


def objective_keys(fitness_format: str | None) -> tuple[str, ...]:
    """The ranked objective keys of a fitness format (absent = /1, every campaign recorded before SF2.1)."""
    return OBJECTIVE_KEYS_V2 if fitness_format == FITNESS_FORMAT_V2 else OBJECTIVE_KEYS
