"""Strategy Factory SF-2B: the evaluation protocol (docs/phase-3/SF_2_BACKTEST_LAB.md).

* Chronological split 60 / 30 / 10 by bar index (never shuffled): in-sample, out-of-sample,
  hold-out. ``split`` fixes the boundaries from the bar count before any result exists.
* Hold-out isolation: ``evaluate`` receives only the bars before the hold-out start; a hold-out
  run needs an operator approval and is allowed once per version (``holdout_allowed``).
* Random benchmark: seeded entries with the same number of trades, side mix and holding times,
  the same costs and sizes; the strategy must beat its 95th percentile (G2).
* Deflated Sharpe: N = every backtest trial recorded for the strategy (``deflated``).
* Gates G1..G5 with the values of the proposal (pending the operator's approval).

SF-2B runs on synthetic data only: nothing here reads a real dataset or a database.
"""

from __future__ import annotations

import bisect
import math
import random
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from maq_api.factory.spec import StrategySpec
from maq_markets import sessions
from maq_markets.backtest.metrics import deflated_sharpe
from research_engine import engine

SPLIT = (0.6, 0.3, 0.1)
GATES = {"min_expectancy": 0.0, "benchmark_percentile": 0.95, "max_drawdown": 0.10, "min_dsr": 0.95,
         "min_oos_trades": 100}  # fmt: skip
BENCHMARK_SEEDS = 200


@dataclass(frozen=True)
class Split:
    is_end: int  # bars [0, is_end) in-sample
    oos_end: int  # [is_end, oos_end) out-of-sample; [oos_end, n) hold-out
    n: int


def split(n: int) -> Split:
    if n < 100:
        raise ValueError("too few bars to split")
    is_end, oos_end = n * 6 // 10, n * 9 // 10  # exact integer boundaries of 60 / 30 / 10
    return Split(is_end, oos_end, n)


def holdout_allowed(approved: bool, previous_holdout_runs: int) -> tuple[bool, str]:
    if not approved:
        return False, "the hold-out needs a recorded operator approval"
    if previous_holdout_runs > 0:
        return False, "the hold-out of this version was already used"
    return True, "ok"


# --------------------------------------------------------------------------- metrics
def daily_returns(result: engine.Result, balance: float) -> list[float]:
    """Per-session compounded equity returns (OD-41, ``maq_markets.sessions`` ``xau-session-17ny/1``): the last
    equity mark of each session (17:00 New York close; the Sunday open counts for Monday), Monday to Friday sessions
    without a bar carry the equity forward. Runs recorded before 2026-12-04 used UTC-date marks (``utc-date-marks/1``)."""
    marks = [(datetime.fromisoformat(stamp), value) for stamp, value in result.equity]
    return list(sessions.session_returns(marks, balance).values())


def _moments(xs: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(xs)
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / max(n - 1, 1)
    sd = math.sqrt(var)
    if sd == 0:
        return mean, 0.0, 0.0, 3.0
    skew = sum(((x - mean) / sd) ** 3 for x in xs) / n
    kurt = sum(((x - mean) / sd) ** 4 for x in xs) / n  # raw (3 for a normal distribution)
    return mean, sd, skew, kurt


def metrics(result: engine.Result, balance: float) -> dict[str, Any]:
    closed = [t for t in result.trades if t.exit_index is not None]
    nets = [t.net for t in closed]
    peak, worst = balance, 0.0
    for _, value in result.equity:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    rets = daily_returns(result, balance)
    mean, sd, skew, kurt = _moments(rets) if len(rets) > 1 else (0.0, 0.0, 0.0, 3.0)
    return {"trades": len(closed), "net": round(sum(nets), 6),
            "expectancy": round(sum(nets) / len(nets), 6) if nets else None,
            "win_rate": round(sum(1 for x in nets if x > 0) / len(nets), 6) if nets else None,
            "profit_factor": (round(sum(x for x in nets if x > 0) / -sum(x for x in nets if x <= 0), 6)
                              if any(x < 0 for x in nets) else None),
            "max_drawdown": round(-worst, 6), "days": len(rets),
            "daily_sharpe": round(mean / sd, 8) if sd > 0 else 0.0, "skew": round(skew, 6),
            "kurtosis": round(kurt, 6),
            "reasons": dict(sorted({r: sum(1 for t in closed if t.reason == r) for r in {t.reason for t in closed if t.reason}}.items())),
            "label": result.label}  # fmt: skip


def deflated(best_daily_sharpe: float, all_trial_sharpes: Sequence[float], days: int, skew: float,
             kurtosis: float) -> float:  # fmt: skip
    """DSR probability with N = every recorded backtest trial of the strategy (never reset)."""
    if not all_trial_sharpes:
        raise ValueError("the trial count includes the current trial")
    return deflated_sharpe(best_daily_sharpe, list(all_trial_sharpes), days, skew, kurtosis)


def series(result: engine.Result, bars: Sequence[engine.Bar], contract: engine.Contract,
           costs: engine.Costs, balance: float) -> dict[str, Any]:  # fmt: skip
    """D-B4 (2026-11-24): what a trial persists beside the metrics, for review and charts:
    the daily equity curve (last mark of each UTC day) with its drawdown from the running peak,
    the net by exit month, and the cost breakdown (spread paid once per trade: BUY at the entry
    ask, SELL at the exit ask; slippage at the entry and at every exit that is not a target;
    swap and commission as charged). Derived from the same run; the digests do not change."""
    last: dict[str, float] = {}
    for stamp, value in result.equity:  # the last mark of each session (OD-41: same calendar as the metrics)
        last[sessions.session_date(datetime.fromisoformat(stamp)).isoformat()] = value
    peak, daily = balance, []
    for day, value in last.items():
        peak = max(peak, value)
        daily.append([day, round(value, 2), round((value / peak - 1) * 100, 3)])
    closed = [t for t in result.trades if t.exit_index is not None]
    monthly: dict[str, float] = {}
    spread = slip = 0.0
    vpp = contract.value_per_price
    for t in closed:
        month = (t.exit_time or "")[:7]
        monthly[month] = monthly.get(month, 0.0) + t.net
        i = t.entry_index if t.side == "buy" else t.exit_index
        assert i is not None
        spread += engine.fill_spread(bars, i, costs) * vpp * t.volume
        slip += costs.slippage * vpp * t.volume * (1 + (t.reason != "target"))
    return {"daily": daily, "monthly_net": {k: round(v, 2) for k, v in sorted(monthly.items())},
            "costs": {"spread": round(spread, 2), "slippage": round(slip, 2),
                      "swap": round(sum(t.swap for t in closed), 2),
                      "commission": round(sum(t.commission for t in closed), 2)}}  # fmt: skip


# --------------------------------------------------------------------------- random benchmark
def _complete_counts(bars: Sequence[engine.Bar]) -> list[int] | None:
    """Gap policy source_minutes/1 (WA-1 design R): ``counts[i]`` = the complete bars before bar i (i in
    0..len(bars)), or None when no bar is a partial bucket (every benchmark then runs exactly as before)."""
    if not any(b.partial for b in bars):
        return None
    counts, seen = [], 0
    for b in bars:
        counts.append(seen)
        seen += 0 if b.partial else 1
    counts.append(seen)
    return counts


def benchmark(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
              costs: engine.Costs, *, start: int, end: int, seeds: int = BENCHMARK_SEEDS,
              financing: bool = True) -> list[float]:  # fmt: skip
    """Net results of ``seeds`` random strategies with the same trades count, side mix, holding
    times and volumes as ``result`` (same costs; entry at a bar open, exit at a later open).

    With partial buckets (gap policy source_minutes/1) the random strategies live on the COMPLETE bars, like the
    strategy's entries and time exits: entries and exits at complete bar opens only, holding times counted in
    complete bars (an exit inside a partial bucket counts up to the next complete bar). The G2 rule is unchanged."""
    closed = [t for t in result.trades if t.exit_index is not None]
    if not closed:
        return [0.0] * seeds
    counts = _complete_counts(bars)
    allowed: list[int] | None = None  # complete-bar entries not preceded by a partial bucket (complete indices)
    if counts is not None:
        holds = [
            max(1, counts[t.exit_index or t.entry_index] - counts[t.entry_index]) for t in closed
        ]
        allowed = [counts[i] for i, b in enumerate(bars) if not b.partial and not (i and bars[i - 1].partial)]
        bars, start, end = [b for b in bars if not b.partial], counts[start], counts[end]
    else:
        holds = [max(1, (t.exit_index or t.entry_index) - t.entry_index) for t in closed]
    sides = [t.side for t in closed]
    volumes = [t.volume for t in closed]
    vpp = contract.value_per_price
    out: list[float] = []
    for seed in range(seeds):
        rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible benchmark, not a secret
        net = 0.0
        for _ in range(len(closed)):
            hold = holds[rng.randrange(len(holds))]
            if end - start <= hold + 1:
                continue
            if allowed is None:
                e = rng.randrange(start, end - hold)
            else:  # gap policy source_minutes/1: never an entry right after a partial bucket (as the strategy)
                lo, hi = bisect.bisect_left(allowed, start), bisect.bisect_left(allowed, end - hold)
                if hi <= lo:
                    continue
                e = allowed[lo + rng.randrange(hi - lo)]
            side, volume = sides[rng.randrange(len(sides))], volumes[rng.randrange(len(volumes))]
            entry_bar, exit_bar = bars[e], bars[e + hold]
            # the same spread function as the strategy (SF-2C: the execution profile)
            if side == "buy":
                fill = entry_bar.open + engine.fill_spread(bars, e, costs) + costs.slippage
                exit_price = exit_bar.open - costs.slippage
                gross = (exit_price - fill) * vpp * volume
            else:
                fill = entry_bar.open - costs.slippage
                exit_price = (
                    exit_bar.open + engine.fill_spread(bars, e + hold, costs) + costs.slippage
                )
                gross = (fill - exit_price) * vpp * volume
            carry = (engine.swap_charge(side, volume, entry_bar.time, exit_bar.time, costs, contract)
                     if financing else 0.0)  # fmt: skip
            net += gross - costs.commission_per_lot * volume + carry
        out.append(net)
    return out


def benchmark_trades(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
                     costs: engine.Costs, *, start: int, end: int,
                     seeds: Sequence[int], financing: bool = True) -> list[list[tuple[datetime, float]]]:  # fmt: skip
    """SF2.1 screening (never a gate): the SAME random strategies as :func:`benchmark` (``techi-random-benchmark/1``
    semantics, identical draws for an identical seed) for an explicit list of ``seeds``, returned per seed as the list
    of ``(exit bar time, net)`` of every placed random trade, so that a caller can attribute random trades to
    predeclared sub-periods. ``sum(net)`` of seed ``s`` equals ``benchmark(...)`` for that seed (pinned by a test).
    The official G2 keeps calling :func:`benchmark` with seeds ``0..199``; screening passes disjoint seed banks."""
    closed = [t for t in result.trades if t.exit_index is not None]
    if not closed:
        return [[] for _ in seeds]
    counts = _complete_counts(bars)
    allowed: list[int] | None = None
    if counts is not None:
        holds = [
            max(1, counts[t.exit_index or t.entry_index] - counts[t.entry_index]) for t in closed
        ]
        allowed = [counts[i] for i, b in enumerate(bars) if not b.partial and not (i and bars[i - 1].partial)]
        bars, start, end = [b for b in bars if not b.partial], counts[start], counts[end]
    else:
        holds = [max(1, (t.exit_index or t.entry_index) - t.entry_index) for t in closed]
    sides = [t.side for t in closed]
    volumes = [t.volume for t in closed]
    vpp = contract.value_per_price
    out: list[list[tuple[datetime, float]]] = []
    for seed in seeds:
        rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible benchmark, not a secret
        placed: list[tuple[datetime, float]] = []
        for _ in range(len(closed)):
            hold = holds[rng.randrange(len(holds))]
            if end - start <= hold + 1:
                continue
            if allowed is None:
                e = rng.randrange(start, end - hold)
            else:
                lo, hi = bisect.bisect_left(allowed, start), bisect.bisect_left(allowed, end - hold)
                if hi <= lo:
                    continue
                e = allowed[lo + rng.randrange(hi - lo)]
            side, volume = sides[rng.randrange(len(sides))], volumes[rng.randrange(len(volumes))]
            entry_bar, exit_bar = bars[e], bars[e + hold]
            if side == "buy":
                fill = entry_bar.open + engine.fill_spread(bars, e, costs) + costs.slippage
                exit_price = exit_bar.open - costs.slippage
                gross = (exit_price - fill) * vpp * volume
            else:
                fill = entry_bar.open - costs.slippage
                exit_price = (
                    exit_bar.open + engine.fill_spread(bars, e + hold, costs) + costs.slippage
                )
                gross = (fill - exit_price) * vpp * volume
            carry = (engine.swap_charge(side, volume, entry_bar.time, exit_bar.time, costs, contract)
                     if financing else 0.0)  # fmt: skip
            placed.append((exit_bar.time, gross - costs.commission_per_lot * volume + carry))
        out.append(placed)
    return out


#: SF2.2 / audit F01: every random-entry null pays the strategy's financing (``engine.swap_charge``: same points,
#: rollover clock, server-midnight rule and triple day) for the time it holds; with no modelled swap the nets are
#: bit-identical to the earlier benchmark. Recorded beside every benchmark result from v03.18.0.
FINANCING: Final = "techi-benchmark-financing/1"


# --------------------------------------------------------------------------- random benchmark v2 (diagnostic only)
BENCHMARK_V2: Final = "techi-random-benchmark/2"
V2_MAX_TRIES: Final = 64  # entry draws per random trade before it is counted as skipped (no permitted entry)
V2_LIMITATIONS: Final = (
    "diagnostic only: G2 reads techi-random-benchmark/1; the percentile (p95) is unchanged",
    "the strategy's own path-dependent rules (cooldown, trades per day, daily loss stop, once-per-leg) are not "
    "replayed: they depend on the strategy's own trades, not on exogenous time",
    "volumes are risk-sized on the starting balance (the strategy compounds its balance); margin is not re-checked",
    "random trades are independent and may overlap (the strategy holds at most one position)",
    "swap is charged with the strategy's financing model (techi-benchmark-financing/1); exits without a bracket "
    "leave at a later bar open (as v1)",
    "the eligible-entry mask is computed on the job's window from the decision bar's information only",
)  # fmt: skip


def _gap_inside(gaps: Sequence[int], k: int, last: int) -> bool:
    """An unsupported gap lies before a bar in (k, last] (a position there would reject the simulation)."""
    i = bisect.bisect_right(gaps, k)
    return i < len(gaps) and gaps[i] <= last


def _random_trade(bars: Sequence[engine.Bar], costs: engine.Costs, vpp: float, side: str, k: int, hold: int,
                  volume: float, stop: float | None, target: float | None,
                  contract: engine.Contract | None = None) -> float:  # fmt: skip
    """The net of one random trade entered at the open of bar k: with a bracket (``stop``), the engine's exit order
    (gap stop, gap target, stop first inside a bar, target) until the time exit at the open of k + hold; without one,
    the v1 exit at that open. ``k + hold`` is the exit bar's index; a partial bucket on the way (gap policy
    source_minutes/1) is evaluated on its source bars in order, as the engine does (never an entry or a time exit)."""
    spread_k = engine.fill_spread(bars, k, costs)
    fill = bars[k].open + spread_k + costs.slippage if side == "buy" else bars[k].open - costs.slippage
    exit_price = None
    closed_at = bars[k + hold].time
    if stop is not None:
        for j in range(k, k + hold):
            bar = bars[j]
            for piece in bar.source if bar.partial and bar.source else (bar,):
                spread = 0.0 if side == "buy" else engine.bar_spread(piece, costs)
                hit = engine.level_exit(side, stop, target, piece, spread, costs.slippage)
                if hit is not None:
                    exit_price, closed_at = hit[0], piece.time
                    break
            if exit_price is not None:
                break
    if exit_price is None:
        out = bars[k + hold]
        exit_price = (out.open - costs.slippage if side == "buy"
                      else out.open + engine.fill_spread(bars, k + hold, costs) + costs.slippage)  # fmt: skip
    gross = ((exit_price - fill) if side == "buy" else (fill - exit_price)) * vpp * volume
    carry = engine.swap_charge(side, volume, bars[k].time, closed_at, costs, contract) if contract is not None else 0.0
    return gross - costs.commission_per_lot * volume + carry


def benchmark_v2(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
                 costs: engine.Costs, *, start: int, end: int, risk_per_trade: float, balance: float = 10_000.0,
                 seeds: int = BENCHMARK_SEEDS, joint: bool = True, bracket: bool = False) -> tuple[list[float], int]:  # fmt: skip
    """``techi-random-benchmark/2`` (a DIAGNOSTIC; never a gate): the nets of ``seeds`` random strategies with the
    strategy's trade count and (``joint``) its (side, holding time) pairs, entered only at bars where the strategy's
    exogenous rules permit an entry (``result.context``: warm indicators, time window, session / rollover, weekend
    buffer, spread gate, no gap before the entry, no unsupported gap while open), sized by the strategy's risk policy
    from the decision bar's ATR stop (``risk_per_trade`` x ``balance`` / (stop distance x value per price +
    commission), floored to the volume step), the same costs. ``bracket``: the strategy's stop / target levels at the
    random entry. Never conditioned on the strategy's entry signal. Deterministic (seeds 0..seeds-1). Returns the nets
    and the number of random trades that found no permitted entry."""
    ctx = result.context
    closed = [t for t in result.trades if t.exit_index is not None]
    if not closed or ctx is None:
        return [0.0] * seeds, 0
    # gap policy source_minutes/1: holding times in complete bars, entries (``ctx``) and time exits at complete bars
    # only; a partial bucket on the way is evaluated for the bracket exits on its source bars (``_random_trade``)
    counts = _complete_counts(bars)
    complete = [i for i, b in enumerate(bars) if not b.partial] if counts is not None else []

    def exit_bar(k: int, hold: int) -> int:
        if counts is None:
            return k + hold
        c = counts[k] + hold
        return complete[c] if c < len(complete) else len(bars) + c

    pairs = [(t.side, max(1, (t.exit_index or t.entry_index) - t.entry_index)) if counts is None
             else (t.side, max(1, counts[t.exit_index or t.entry_index] - counts[t.entry_index]))
             for t in closed]  # fmt: skip
    entries = ctx["entries"]
    eligible = sorted(k for k in entries if start <= k < end)
    gaps = list(ctx["gaps"])
    vpp = contract.value_per_price
    out: list[float] = []
    skipped = 0
    for seed in range(seeds):
        rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible benchmark, not a secret
        net = 0.0
        for _ in range(len(closed)):
            if joint:
                side, hold = pairs[rng.randrange(len(pairs))]
            else:
                side, hold = pairs[rng.randrange(len(pairs))][0], pairs[rng.randrange(len(pairs))][1]
            placed = False
            for _try in range(V2_MAX_TRIES if eligible else 0):
                k = eligible[rng.randrange(len(eligible))]
                levels = entries[k].get(side)
                last = exit_bar(k, hold)
                if last >= end or levels is None or _gap_inside(gaps, k, last):
                    continue
                stop_dist, stop, target = levels
                per_lot = stop_dist * vpp + costs.commission_per_lot
                volume = engine._floor(risk_per_trade * balance / per_lot, contract.volume_step) if per_lot > 0 else 0.0
                if volume + 1e-12 < contract.volume_min:
                    continue
                net += _random_trade(bars, costs, vpp, side, k, last - k, round(volume, 8),
                                     stop if bracket else None, target if bracket else None,
                                     contract)  # fmt: skip
                placed = True
                break
            skipped += int(not placed)
        out.append(net)
    return out, skipped


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


# --------------------------------------------------------------------------- evaluation
def _verdict(gates: dict[str, bool]) -> str:
    return "INCONCLUSIVE" if not gates["G5_trades"] else ("PASS" if all(gates.values()) else "FAIL")


def with_trial_dsr(ev: dict[str, Any], all_trial_sharpes: Sequence[float]) -> dict[str, Any]:
    """``ev`` (one ``evaluate`` result) deflated with N = ``all_trial_sharpes``: every recorded
    backtest trial run, including EVERY run of the current trial (E-1, 2026-11-24). ``evaluate``
    alone only knows the runs before it; a trial applies this to each of its runs after the last
    one, so run 1 and run 15 are deflated against the same N. G4 and the verdict follow the new
    DSR; nothing else changes (the digests do not depend on the DSR)."""
    oos = ev["out_of_sample"]
    if oos["daily_sharpe"] not in all_trial_sharpes:
        raise ValueError("the trial count must include the run itself")
    dsr = deflated(
        oos["daily_sharpe"], all_trial_sharpes, oos["days"], oos["skew"], oos["kurtosis"]
    )
    gates = {**ev["gates"], "G4_dsr": dsr >= GATES["min_dsr"]}
    return {**ev, "dsr": round(dsr, 6), "trial_count": len(all_trial_sharpes), "gates": gates,
            "verdict": _verdict(gates)}  # fmt: skip


def evaluate(spec: StrategySpec, bars: Sequence[engine.Bar], contract: engine.Contract,
             costs: engine.Costs, *, balance: float = 10_000.0, prior_trial_sharpes: Sequence[float] = (),
             seeds: int = BENCHMARK_SEEDS, is_end: int | None = None) -> dict[str, Any]:  # fmt: skip
    """In-sample and out-of-sample results and the gates. ``bars`` must end at the hold-out start:
    the caller passes ``bars[:split(n).oos_end]`` (the hold-out bars never reach this function).

    ``is_end`` (v03.4.7, derived bars only): the first out-of-sample bar index when the bars were derived
    from M5 AFTER the M5 split (``backtest.trial_bars``); the boundary is then the M5 one, never a re-split
    of the derived bars. Without it (every M5 trial) the boundary is ``len(bars) * 2 // 3`` as before."""
    oos_end = len(bars)
    if is_end is None:
        is_end = oos_end * 2 // 3  # 60 of the 90 % before the hold-out
    elif not 0 < is_end < oos_end:
        raise ValueError(
            "is_end must split the bars into a non-empty in-sample and out-of-sample part"
        )
    ins = engine.run(spec, bars, contract, costs, balance=balance, start=0, end=is_end)
    oos = engine.run(spec, bars, contract, costs, balance=balance, start=is_end, end=oos_end)
    m_is, m_oos = metrics(ins, balance), metrics(oos, balance)
    m_is["series"] = series(ins, bars, contract, costs, balance)
    m_oos["series"] = series(oos, bars, contract, costs, balance)
    bench = benchmark(bars, oos, contract, costs, start=is_end, end=oos_end, seeds=seeds)
    p95 = percentile(bench, GATES["benchmark_percentile"])
    sharpes = [*prior_trial_sharpes, m_oos["daily_sharpe"]]
    dsr = deflated(m_oos["daily_sharpe"], sharpes, m_oos["days"], m_oos["skew"], m_oos["kurtosis"])
    gates = {
        "G1_expectancy": m_oos["expectancy"] is not None and m_oos["expectancy"] > GATES["min_expectancy"],
        "G2_benchmark": m_oos["net"] > p95,
        "G3_drawdown": m_oos["max_drawdown"] <= GATES["max_drawdown"],
        "G4_dsr": dsr >= GATES["min_dsr"],
        "G5_trades": m_oos["trades"] >= GATES["min_oos_trades"],
    }  # fmt: skip
    verdict = _verdict(gates)
    return {"split": {"is_end": is_end, "oos_end": oos_end, "bars": len(bars)},
            "in_sample": m_is, "out_of_sample": m_oos,
            "benchmark": {"seeds": seeds, "p95": round(p95, 6), "median": round(statistics.median(bench), 6)},
            "dsr": round(dsr, 6), "trial_count": len(sharpes), "gates": gates, "verdict": verdict,
            "digest": {"in_sample": ins.digest(), "out_of_sample": oos.digest()}, "label": oos.label,
            "spread_model": oos.settings.get("spread_model"),
            "swap_modelled": oos.settings["swap_modelled"],
            "benchmark_note": "random entries exit at a later bar open (no stop or target): a model-free guard"}  # fmt: skip
