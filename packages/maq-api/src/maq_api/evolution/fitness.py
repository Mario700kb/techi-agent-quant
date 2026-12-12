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
