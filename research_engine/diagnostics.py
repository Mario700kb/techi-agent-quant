"""Development trade diagnostics (``techi-dev-diagnostics/1``). Pure, deterministic, standard library only, no I/O.

Descriptive diagnostics of one development backtest's trades; never a gate, never validation, never evidence about
unseen data. Missing inputs give None with a ``reason``, never an estimate. Trades are read through
:func:`research_engine.folds.view` (engine ``Trade`` field names: ``entry_time``, ``exit_time``, ``side``, ``net``;
R from ``r``, ``risk`` or the planned risk with ``value_per_price``). Trades without an exit (still open) are excluded
and counted.

Sections:

* ``exposure``: long / short trades, net, expectancy_r; time in market = sum of holding durations / (last exit - first
  entry) (overlapping positions count twice; the engine holds one at a time).
* ``regimes``: with ``regimes_at_entry`` (one mapping per input trade, keys ``trend_state`` / ``volatility_state``, the
  states of ``maq_api.research.regimes``): trades, net, expectancy_r per state; a missing label is ``unavailable``.
* ``concentration``: top-1 / top-5 trade share of the total net and the best day's share (day = UTC date of the exit),
  only when the total net is > 0; Herfindahl index of the absolute monthly / quarterly nets (by exit); ``sensitivity``
  = the net without the best trade, the best 5 trades and the best day.
* ``benchmark``: with ``benchmark_nets`` (e.g. the random-strategy nets): empirical percentile rank of the strategy net
  (share strictly below + half the ties), the empirical median and p95 by the nearest-rank rule of
  ``research_engine.protocol.percentile`` (``sorted[ceil(q n) - 1]``), and the excess over the median per trade. No
  normal assumption.
* ``power``: per-trade R (entry order): mean, sample sd, n, lag-1 autocorrelation, effective sample size
  n_eff = n (1 - rho) / (1 + rho) (rho clamped to [-0.9, 0.9], n_eff to [1, n]) and the one-sided minimum detectable
  effect MDE = (z_{1-a} + z_{power}) sd / sqrt(n_eff) for a = alpha and, with ``burden``, a = alpha / burden.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Any, Final

from research_engine.folds import TradeView, view

FORMAT: Final = "techi-dev-diagnostics/1"
TOP_TRADES: Final = 5
RHO_CLAMP: Final = 0.9
REGIME_KEYS: Final = ("trend_state", "volatility_state")
UNAVAILABLE: Final = "unavailable"
BENCHMARK_PERCENTILE: Final = 0.95  # = research_engine.protocol.GATES["benchmark_percentile"]

ASSUMPTIONS: Final = (
    "trades are treated as independent after the AR(1) adjustment of the sample size (lag-1 autocorrelation only)",
    "the trade frequency is stable: the MDE is per trade at the realised number of trades",
    "normal approximation of the mean R (central limit theorem); fat tails make it optimistic for small n",
    "R is measured on the initial (planned) risk of each trade",
    "the MDE is conditional on the realised standard deviation of R; it is NOT a universal constant",
)
LIMITATIONS: Final = (
    "development data only: the MDE says which effects this sample could detect, never that an effect exists",
    "the sample sd and rho are estimates from the same trades; with few trades both are noisy",
    "higher-order dependence, regime changes and selection across many trials (multiple testing beyond the given "
    "burden) are not modelled",
)


def _r6(value: float) -> float:
    return round(value, 6)


def _none(reason: str, **extra: Any) -> dict[str, Any]:
    return {"value": None, "reason": reason, **extra}


def _mean_r(trades: Sequence[TradeView]) -> float | None:
    rs = [t.r for t in trades if t.r is not None]
    return _r6(math.fsum(rs) / len(rs)) if rs else None


def _group(trades: Sequence[TradeView]) -> dict[str, Any]:
    return {"trades": len(trades), "net": _r6(math.fsum(t.net for t in trades)),
            "expectancy_r": _mean_r(trades), "r_trades": sum(1 for t in trades if t.r is not None)}  # fmt: skip


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank empirical quantile, the definition of ``research_engine.protocol.percentile``."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def _exposure(trades: Sequence[TradeView]) -> dict[str, Any]:
    out: dict[str, Any] = {"long": _group([t for t in trades if t.side == "buy"]),
                           "short": _group([t for t in trades if t.side == "sell"])}  # fmt: skip
    if not trades:
        out["time_in_market"] = _none("no closed trades")
        return out
    first = min(t.entry for t in trades)
    last = max(t.exit for t in trades if t.exit is not None)
    span = (last - first).total_seconds()
    held = math.fsum((t.exit - t.entry).total_seconds() for t in trades if t.exit is not None)
    if span <= 0:
        out["time_in_market"] = _none("zero span between the first entry and the last exit")
    else:
        out["time_in_market"] = {"value": _r6(held / span), "held_seconds": _r6(held), "span_seconds": _r6(span),
                                 "basis": "sum of holding durations / (last exit - first entry)"}  # fmt: skip
    return out


def _regimes(
    trades: Sequence[TradeView], labels: Sequence[Mapping[str, str]] | None
) -> dict[str, Any]:
    if labels is None:
        return _none("no regime labels at entry were given")
    out: dict[str, Any] = {}
    for key in REGIME_KEYS:
        buckets: dict[str, list[TradeView]] = {}
        for t, row in zip(trades, labels, strict=True):
            label = row.get(key) if isinstance(row, Mapping) else None
            name = label if isinstance(label, str) and label else UNAVAILABLE
            buckets.setdefault(name, []).append(t)
        out[key] = {name: _group(buckets[name]) for name in sorted(buckets)}
    return out


def _herfindahl(nets: Mapping[str, float]) -> dict[str, Any]:
    total = math.fsum(abs(v) for v in nets.values())
    if total <= 0:
        return _none("no non-zero period net", periods=len(nets))
    return {
        "value": _r6(math.fsum((abs(v) / total) ** 2 for v in nets.values())),
        "periods": len(nets),
    }


def _concentration(trades: Sequence[TradeView]) -> dict[str, Any]:
    nets = sorted((t.net for t in trades), reverse=True)
    total = math.fsum(nets)
    days: dict[str, float] = {}
    months: dict[str, float] = {}
    quarters: dict[str, float] = {}
    for t in trades:
        assert t.exit is not None
        when = t.exit.astimezone(UTC)
        days[when.date().isoformat()] = days.get(when.date().isoformat(), 0.0) + t.net
        months[f"{when.year}-{when.month:02d}"] = (
            months.get(f"{when.year}-{when.month:02d}", 0.0) + t.net
        )
        quarter = f"{when.year}Q{(when.month - 1) // 3 + 1}"
        quarters[quarter] = quarters.get(quarter, 0.0) + t.net
    best_day = max(days.items(), key=lambda kv: (kv[1], kv[0])) if days else None
    top5 = math.fsum(nets[:TOP_TRADES])
    out: dict[str, Any] = {"total_net": _r6(total), "trades": len(nets)}
    if not nets:
        reason = "no closed trades"
    elif total <= 0:
        reason = "total net is not positive: a share of it is not meaningful"
    else:
        reason = ""
    if reason:
        out.update(
            {"top1_share": None, "top5_share": None, "top1_day_share": None, "share_reason": reason}
        )
    else:
        assert best_day is not None
        out.update({"top1_share": _r6(nets[0] / total), "top5_share": _r6(top5 / total),
                    "top1_day_share": _r6(best_day[1] / total)})  # fmt: skip
    out["best_day"] = None if best_day is None else {"date": best_day[0], "net": _r6(best_day[1])}
    out["month_herfindahl"] = _herfindahl(months)
    out["quarter_herfindahl"] = _herfindahl(quarters)
    out["sensitivity"] = {
        "net_without_best_trade": _r6(total - nets[0]) if nets else None,
        "net_without_best_5_trades": _r6(total - top5) if nets else None,
        "trades_removed_for_best_5": min(TOP_TRADES, len(nets)),
        "net_without_best_day": None if best_day is None else _r6(total - best_day[1]),
    }
    return out


def _benchmark(trades: Sequence[TradeView], nets: Sequence[float] | None) -> dict[str, Any]:
    if nets is None:
        return _none("no benchmark nets were given")
    if not nets:
        return _none("the benchmark is empty", seeds=0)
    value = math.fsum(t.net for t in trades)
    ordered = sorted(float(x) for x in nets)
    below = sum(1 for x in ordered if x < value)
    ties = sum(1 for x in ordered if x == value)
    median = percentile(ordered, 0.5)
    out: dict[str, Any] = {
        "empirical": True, "normal_assumption": False, "seeds": len(ordered), "strategy_net": _r6(value),
        "percentile_rank": _r6((below + 0.5 * ties) / len(ordered)), "median": _r6(median),
        "p95": _r6(percentile(ordered, BENCHMARK_PERCENTILE)),
        "quantile_rule": "nearest rank sorted[ceil(q n) - 1] (research_engine.protocol.percentile)",
    }  # fmt: skip
    if trades:
        out["excess_over_median_per_trade"] = _r6((value - median) / len(trades))
    else:
        out["excess_over_median_per_trade"] = None
        out["excess_reason"] = "no closed trades"
    return out


def _lag1(rs: Sequence[float], mean: float) -> float | None:
    if len(rs) < 3:
        return None
    denom = math.fsum((x - mean) ** 2 for x in rs)
    if denom <= 0:
        return None
    return math.fsum((rs[i] - mean) * (rs[i + 1] - mean) for i in range(len(rs) - 1)) / denom


def _mde(alpha: float, power: float, sd: float, n_eff: float) -> float:
    z = statistics.NormalDist()
    return (z.inv_cdf(1 - alpha) + z.inv_cdf(power)) * sd / math.sqrt(n_eff)


def _power(
    trades: Sequence[TradeView], *, alpha: float, power: float, burden: int | None
) -> dict[str, Any]:
    rs = [t.r for t in trades if t.r is not None]
    n = len(rs)
    out: dict[str, Any] = {"n": n, "trades_without_r": len(trades) - n, "alpha": alpha, "power": power,
                           "burden": burden, "assumptions": list(ASSUMPTIONS),
                           "limitations": list(LIMITATIONS)}  # fmt: skip
    empty = {"mean_r": None, "sd_r": None, "rho": None, "rho_used": None, "n_eff": None,
             "mde_r": None, "mde_r_burden": None}  # fmt: skip
    if n < 2:
        return {**out, **empty, "reason": "fewer than 2 trades with R"}
    mean = math.fsum(rs) / n
    sd = statistics.stdev(rs)
    out.update({**empty, "mean_r": _r6(mean), "sd_r": _r6(sd)})
    rho = _lag1(rs, mean)
    if rho is None:
        out["reason"] = (
            "lag-1 autocorrelation needs at least 3 trades with R"
            if n < 3
            else "R has no dispersion: autocorrelation and MDE undefined"
        )
        return out
    used = max(-RHO_CLAMP, min(RHO_CLAMP, rho))
    n_eff = max(1.0, min(float(n), n * (1 - used) / (1 + used)))
    out.update({"rho": _r6(rho), "rho_used": _r6(used), "n_eff": _r6(n_eff),
                "mde_r": {"alpha": alpha, "value": _r6(_mde(alpha, power, sd, n_eff))}})  # fmt: skip
    if burden is not None:
        adjusted = alpha / burden
        out["mde_r_burden"] = {"alpha": _r6(adjusted), "burden": burden,
                               "value": _r6(_mde(adjusted, power, sd, n_eff))}  # fmt: skip
    return out


def diagnostics(
    trades: Sequence[Any],
    *,
    regimes_at_entry: Sequence[Mapping[str, str]] | None = None,
    benchmark_nets: Sequence[float] | None = None,
    burden: int | None = None,
    alpha: float = 0.05,
    power: float = 0.8,
    value_per_price: float | None = None,
) -> dict[str, Any]:
    """The ``techi-dev-diagnostics/1`` block of one set of trades (see the module doc). JSON-serialisable."""
    if not 0 < alpha < 1 or not 0 < power < 1:
        raise ValueError("alpha and power must lie strictly between 0 and 1")
    if burden is not None and burden < 1:
        raise ValueError("burden must be at least 1")
    if regimes_at_entry is not None and len(regimes_at_entry) != len(trades):
        raise ValueError("regimes_at_entry must have one entry per trade")
    views = [view(t, value_per_price=value_per_price) for t in trades]
    labels = list(regimes_at_entry) if regimes_at_entry is not None else None
    order = sorted(range(len(views)), key=lambda i: (views[i].entry, i))
    closed_idx = [i for i in order if views[i].exit is not None]
    closed = [views[i] for i in closed_idx]
    return {
        "format": FORMAT,
        "trades": len(closed),
        "excluded_open": len(views) - len(closed),
        "exposure": _exposure(closed),
        "regimes": _regimes(closed, None if labels is None else [labels[i] for i in closed_idx]),
        "concentration": _concentration(closed),
        "benchmark": _benchmark(closed, benchmark_nets),
        "power": _power(closed, alpha=alpha, power=power, burden=burden),
    }
