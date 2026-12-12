"""Strategy Factory 2.1: benchmark-relative screening edge (``techi-sf21-edge/1``). NEVER a gate, never evidence.

The official G2 compares a strategy's net with the 95th percentile of 200 random strategies (``protocol.benchmark``,
``techi-random-benchmark/1``, seeds 0..199). The evolutionary search of Strategy Factory 2.0 never looked at that
comparison: it maximised stress net, expectancy, drawdown, ... so it rewarded directional market exposure that a random
strategy with the same side mix and holding times also earns (Research 009: every finalist failed G2). This module gives
the screening an estimate of the strategy's ADVANTAGE over its own matched random null, on the search window only:

* the null is ``techi-random-benchmark/1`` exactly (same trade count, side mix, holding times, volumes and costs; entry
  at a random bar open, exit at a later open; :func:`protocol.benchmark_trades` replays the same draws), so the screening
  objective and G2 measure the same thing;
* the seeds are a SCREENING seed bank disjoint from the official seeds (``10**9 + ...``), derived from the campaign's
  bank number: the search never optimises against the realization G2 will use, and every candidate of one campaign is
  compared with the same seeds (common random numbers). A separate CONFIRMATION bank (level 3) re-estimates promising
  candidates with fresh seeds, so the level-2 winner's curse never enters the recorded value;
* location / scale are robust (median, IQR / 1.349; the sample standard deviation only when the IQR is zero): the random
  nets can be skewed or have a negative median; a degenerate null (scale ~ 0) is reported as such, never divided by;
* ``edge_z`` = (net - median) / scale, ``g2_margin_z`` = (net - empirical p95) / scale and the empirical percentile
  rank, all bounded (``Z_CLAMP``) so that no extreme value can dominate a ranking;
* predeclared sub-periods = calendar quarters of the exit time (never chosen by the optimiser); a quarter with fewer
  than ``quarter_min_trades`` strategy trades is ``insufficient`` (no evidence either way), never a negative result.

Additional seeds on the same market data are NOT independent market validation: they only reduce the Monte-Carlo noise
of the null. The level-3 value replaces the level-2 value (it is not pooled with it)."""

from __future__ import annotations

import hashlib
import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from research_engine import engine, protocol

EDGE_FORMAT: Final = "techi-sf21-edge/1"
#: every screening seed is >= this value; the official G2 seeds are 0..199 (disjoint by construction)
SEED_BASE: Final = 10**9
Z_CLAMP: Final = 8.0
#: a scale at or below this share of max(1, |median|) is degenerate (no usable dispersion of the null)
DEGENERATE: Final = 1e-9


def seed_bank(bank: int, level: str, count: int) -> list[int]:
    """``count`` deterministic seeds of one bank and level (``"l2"`` screening, ``"l3"`` confirmation), all
    ``>= SEED_BASE``. Pure function of its arguments: predeclared before any result exists."""
    if level not in ("l2", "l3"):
        raise ValueError("level is l2 or l3")
    out = []
    for i in range(count):
        digest = hashlib.sha256(f"techi-sf21-seed|{bank}|{level}|{i}".encode()).hexdigest()
        out.append(SEED_BASE + int(digest[:12], 16) % SEED_BASE)
    return out


def _quarter(when: datetime) -> str:
    return f"{when.year}Q{(when.month - 1) // 3 + 1}"


def _clamp(value: float) -> float:
    return max(-Z_CLAMP, min(Z_CLAMP, value))


def _q(ordered: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile of sorted values."""
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def null_stats(nets: Sequence[float], value: float) -> dict[str, Any]:
    """Robust comparison of ``value`` with the random nets: median, scale, empirical p95 (the G2 percentile rule),
    percentile rank (mid-rank ties), ``edge_z`` and ``g2_margin_z``; ``status`` ``ok`` | ``degenerate`` | ``empty``."""
    if not nets:
        return {"status": "empty", "seeds": 0}
    ordered = sorted(nets)
    median = statistics.median(ordered)
    iqr = _q(ordered, 0.75) - _q(ordered, 0.25)
    scale = iqr / 1.349
    basis = "iqr"
    if scale <= DEGENERATE * max(1.0, abs(median)) and len(ordered) > 1:
        scale, basis = statistics.stdev(ordered), "stdev"
    p95 = protocol.percentile(ordered, protocol.GATES["benchmark_percentile"])
    below = sum(1 for x in ordered if x < value)
    ties = sum(1 for x in ordered if x == value)
    out: dict[str, Any] = {"seeds": len(ordered), "median": round(median, 6), "p95": round(p95, 6),
                           "scale": round(scale, 6), "scale_basis": basis,
                           "rank": round((below + 0.5 * ties) / len(ordered), 6)}  # fmt: skip
    if scale <= DEGENERATE * max(1.0, abs(median)):
        out["status"] = "degenerate"
        return out
    out.update({"status": "ok", "edge_z": round(_clamp((value - median) / scale), 6),
                "g2_margin_z": round(_clamp((value - p95) / scale), 6)})  # fmt: skip
    return out


def _evaluate(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract, costs: engine.Costs,
              *, start: int, seeds: Sequence[int], quarter_min_trades: int) -> dict[str, Any]:  # fmt: skip
    closed = [t for t in result.trades if t.exit_index is not None]
    net = sum(t.net for t in result.trades)
    per_seed = protocol.benchmark_trades(
        bars, result, contract, costs, start=start, end=len(bars), seeds=seeds
    )
    totals = [sum(n for _, n in trades) for trades in per_seed]
    overall = null_stats(totals, net)
    # predeclared sub-periods: calendar quarters of the exit time (strategy and random trades alike)
    strategy_q: dict[str, list[float]] = {}
    for t in closed:
        when = (
            bars[t.exit_index].time
            if t.exit_index is not None and t.exit_index < len(bars)
            else None
        )
        if when is not None:
            strategy_q.setdefault(_quarter(when), []).append(t.net)
    random_q: dict[str, list[float]] = {q: [0.0] * len(per_seed) for q in strategy_q}
    for s, trades in enumerate(per_seed):
        for when, n in trades:
            key = _quarter(when)
            if key in random_q:
                random_q[key][s] += n
    quarters: dict[str, Any] = {}
    for key in sorted(strategy_q):
        nets = strategy_q[key]
        block: dict[str, Any] = {"trades": len(nets), "net": round(sum(nets), 6)}
        if len(nets) < quarter_min_trades:
            block["status"] = "insufficient"
        else:
            stats = null_stats(random_q[key], sum(nets))
            block["status"] = stats["status"]
            if stats["status"] == "ok":
                block["edge_z"] = stats["edge_z"]
        quarters[key] = block
    qualified = [b["edge_z"] for b in quarters.values() if b.get("status") == "ok"]
    random_trades = sum(len(t) for t in per_seed)
    return {**overall, "strategy_net": round(net, 6), "trades": len(closed), "quarters": quarters,
            "quarters_qualified": len(qualified),
            "worst_quarter_edge_z": round(min(qualified), 6) if len(qualified) >= 2 else None,
            "random_trades": random_trades, "skipped_random_trades": len(closed) * len(per_seed) - random_trades}  # fmt: skip


def evaluate(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract, costs: engine.Costs, *,
             start: int, settings: Mapping[str, Any], level: str, quarter_min_trades: int) -> dict[str, Any]:  # fmt: skip
    """The edge block of one run at one level (``l2`` = screening bank, ``l3`` = confirmation bank)."""
    count = int(settings["l2_seeds"] if level == "l2" else settings["l3_seeds"])
    seeds = seed_bank(int(settings["bank"]), level, count)
    out = _evaluate(
        bars,
        result,
        contract,
        costs,
        start=start,
        seeds=seeds,
        quarter_min_trades=quarter_min_trades,
    )
    return {"level": level, **out}


def period_edge(scenarios: Mapping[str, Mapping[str, Any]]) -> float | None:
    """Worst-scenario sub-period edge: the smallest ``worst_quarter_edge_z`` over the scenarios; None (insufficient
    evidence, not a negative result) when a scenario has fewer than two qualified quarters."""
    values = [s.get("worst_quarter_edge_z") for s in scenarios.values()]
    if not values or any(v is None for v in values):
        return None
    return float(min(v for v in values if v is not None))


def worst_edge(scenarios: Mapping[str, Mapping[str, Any]]) -> float | None:
    """Worst-scenario overall ``edge_z``; None when any scenario's null is not ``ok``."""
    if not scenarios or any(s.get("status") != "ok" for s in scenarios.values()):
        return None
    return float(min(float(s["edge_z"]) for s in scenarios.values()))
