"""Strategy Factory 2.1: benchmark-relative screening edge (``research_engine.edge``), fitness /2, robust crowding and
the controlled synthetic cases of the overnight acceptance (tasks/strategy-factory-v2.1/TEST_ACCEPTANCE_REPORT.md).

SYNTHETIC data only: a seeded H1 random walk over the 2024 search window with an optional PLANTED timing effect (a
deterministic up-move after the 10:00 UTC bar). Synthetic success is an engineering acceptance, never a financial
qualification. No database, no network, no Docker, no paid call."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.evolution import fitness as fit
from maq_api.evolution import selection as sel
from research_engine import edge, engine, protocol, screening

CONTRACT = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01,
                           contract_size=100.0)  # fmt: skip
BASE = engine.Costs(slippage=0.05, commission_per_lot=7.0)
STRESS = engine.Costs(slippage=0.15, commission_per_lot=7.0)
SETTINGS = {
    "bank": 7,
    "l2_seeds": 64,
    "l3_seeds": 200,
    "l3_threshold": 0.5,
    "quarter_min_trades": 10,
}
HOLD = 3
VOLUME = 0.1


def make_bars(*, drift: float = 0.0, planted: float = 0.0, planted_until: datetime | None = None,
              seed: int = 11) -> list[engine.Bar]:  # fmt: skip
    """Weekday H1 bars from 2024-01-15 to 2025-01-01 (exclusive). ``planted``: the three bars after every 10:00 UTC
    bar move up by ``planted`` each (until ``planted_until``)."""
    rng = random.Random(seed)
    bars: list[engine.Bar] = []
    when = datetime(2024, 1, 15, tzinfo=UTC)
    price = 2050.0
    boost = 0
    while when < datetime(2025, 1, 1, tzinfo=UTC):
        if when.weekday() < 5:
            step = rng.gauss(drift, 3.0)
            if boost > 0:
                step += planted
                boost -= 1
            open_ = price
            close = price + step
            bars.append(engine.Bar(time=when, open=open_, high=max(open_, close) + 0.5, low=min(open_, close) - 0.5,
                                   close=close, spread=0.2))  # fmt: skip
            price = close
            if when.hour == 10 and (planted_until is None or when < planted_until):
                boost = HOLD
        when += timedelta(hours=1)
    return bars


def trade(bars: Sequence[engine.Bar], costs: engine.Costs, e: int, side: str, hold: int = HOLD,
          volume: float = VOLUME) -> engine.Trade:  # fmt: skip
    """An open-to-open trade priced exactly like a ``techi-random-benchmark/1`` random trade."""
    vpp = CONTRACT.value_per_price
    if side == "buy":
        fill = bars[e].open + engine.fill_spread(bars, e, costs) + costs.slippage
        exit_price = bars[e + hold].open - costs.slippage
        gross = (exit_price - fill) * vpp * volume
    else:
        fill = bars[e].open - costs.slippage
        exit_price = (
            bars[e + hold].open + engine.fill_spread(bars, e + hold, costs) + costs.slippage
        )
        gross = (fill - exit_price) * vpp * volume
    commission = costs.commission_per_lot * volume
    stop = fill - 5.0 if side == "buy" else fill + 5.0
    return engine.Trade(side=side, signal_index=e - 1, entry_index=e, entry_time=bars[e].time.isoformat(),
                        entry_price=fill, volume=volume, stop=stop, target=None, exit_index=e + hold,
                        exit_time=bars[e + hold].time.isoformat(), exit_price=exit_price, reason="time",
                        gross=gross, commission=commission, net=gross - commission)  # fmt: skip


def result(
    bars: Sequence[engine.Bar], costs: engine.Costs, entries: Sequence[tuple[int, str]]
) -> engine.Result:
    trades, busy = [], -1
    for e, side in sorted(entries):
        if e <= busy or e + HOLD >= len(bars):
            continue  # one position at a time, like the engine
        trades.append(trade(bars, costs, e, side))
        busy = e + HOLD
    return engine.Result(trades=trades, equity=[], skipped={})


def entry_for(bars: Sequence[engine.Bar], entries: Sequence[tuple[int, str]], *,
              stress: engine.Costs = STRESS, level: str = "l2") -> dict[str, Any]:  # fmt: skip
    """A ``techi-screen-result/1`` entry with its SF2.1 ``edge`` block (both scenarios, one level)."""
    runs = {"base": result(bars, BASE, entries), "combined_stress": result(bars, stress, entries)}
    costs = {"base": BASE, "combined_stress": stress}
    blocks = {name: edge.evaluate(bars, runs[name], CONTRACT, costs[name], start=0, settings=SETTINGS, level=level,
                                  quarter_min_trades=SETTINGS["quarter_min_trades"]) for name in runs}  # fmt: skip
    worst = edge.worst_edge(blocks)
    return {"status": "ok", "error": None,
            "scenarios": {name: screening.metrics(runs[name], CONTRACT) for name in runs},
            "edge": {"format": edge.EDGE_FORMAT, "level": 2 if level == "l2" else 3,
                     "status": "ok" if worst is not None else "degenerate", "scenarios": blocks,
                     "worst_edge_z": worst, "period_edge_z": edge.period_edge(blocks)}}  # fmt: skip


def hour_entries(bars: Sequence[engine.Bar], hour: int, side: str = "buy") -> list[tuple[int, str]]:
    return [(i + 1, side) for i, b in enumerate(bars[: -HOLD - 2]) if b.time.hour == hour]


def random_entries(bars: Sequence[engine.Bar], n: int, seed: int, sides: Sequence[str] = ("buy", "sell"),
                   ) -> list[tuple[int, str]]:  # fmt: skip
    rng = random.Random(seed)
    return [(rng.randrange(1, len(bars) - HOLD - 1), rng.choice(list(sides))) for _ in range(n)]


@pytest.fixture(scope="module")
def market() -> list[engine.Bar]:
    return make_bars(drift=0.06, planted=0.8)


@pytest.fixture(scope="module")
def cases(market: list[engine.Bar]) -> dict[str, dict[str, Any]]:
    regime = make_bars(drift=0.06, planted=0.8, planted_until=datetime(2024, 7, 1, tzinfo=UTC))
    return {
        "random": entry_for(market, random_entries(market, 260, seed=3)),
        "trend": entry_for(market, random_entries(market, 260, seed=4, sides=("buy",))),
        "planted": entry_for(market, hour_entries(market, 10)),
        "regime": entry_for(regime, hour_entries(regime, 10)),
        "sparse": entry_for(market, hour_entries(market, 10)[::20]),
        "costly": entry_for(
            market,
            hour_entries(market, 10),
            stress=engine.Costs(slippage=1.2, commission_per_lot=40.0),
        ),
    }


def v2(entry: dict[str, Any], complexity: int = 4) -> dict[str, Any]:
    return fit.objectives_v2(entry, complexity=complexity, min_trades=40)


# ---------------------------------------------------------------------------- the official G2 is unchanged
def test_benchmark_trades_replays_the_official_benchmark_exactly(market: list[engine.Bar]) -> None:
    res = result(market, BASE, random_entries(market, 150, seed=9))
    official = protocol.benchmark(market, res, CONTRACT, BASE, start=0, end=len(market))
    detail = protocol.benchmark_trades(market, res, CONTRACT, BASE, start=0, end=len(market),
                                       seeds=range(protocol.BENCHMARK_SEEDS))  # fmt: skip
    assert len(official) == protocol.BENCHMARK_SEEDS
    assert [sum(n for _, n in s) for s in detail] == pytest.approx(official, abs=1e-9)


def test_the_screening_seed_banks_are_disjoint_from_g2_and_deterministic() -> None:
    l2, l3 = edge.seed_bank(7, "l2", 64), edge.seed_bank(7, "l3", 200)
    assert l2 == edge.seed_bank(7, "l2", 64)
    assert min(l2 + l3) >= edge.SEED_BASE > protocol.BENCHMARK_SEEDS
    assert not set(l2) & set(l3)
    assert edge.seed_bank(8, "l2", 64) != l2  # another campaign, another realization
    with pytest.raises(ValueError):
        edge.seed_bank(7, "l9", 1)


# ---------------------------------------------------------------------------- degenerate and skewed nulls
def test_null_statistics_handle_degenerate_skewed_and_negative_distributions() -> None:
    assert edge.null_stats([], 1.0)["status"] == "empty"
    flat = edge.null_stats([5.0] * 50, 9.0)
    assert flat["status"] == "degenerate" and "edge_z" not in flat
    negative = edge.null_stats([-100.0 + i for i in range(100)], -10.0)
    assert negative["status"] == "ok" and negative["median"] < 0 and negative["edge_z"] > 0
    skewed = edge.null_stats([0.0] * 80 + [1000.0 * i for i in range(1, 21)], 0.0)
    assert skewed["status"] == "ok" and math.isfinite(
        skewed["edge_z"]
    )  # IQR 0 -> stdev scale, never a division by 0
    extreme = edge.null_stats([float(i) for i in range(100)], 1e12)
    assert extreme["edge_z"] == edge.Z_CLAMP and extreme["rank"] == 1.0


# ---------------------------------------------------------------------------- controlled synthetic cases
def test_random_entries_have_no_edge(cases: dict[str, Any]) -> None:
    assert abs(cases["random"]["edge"]["worst_edge_z"]) < 2.5
    assert v2(cases["random"])["feasible"] is True


def test_trend_exposure_alone_is_profitable_but_has_no_edge(cases: dict[str, Any]) -> None:
    trend = cases["trend"]
    assert trend["scenarios"]["combined_stress"]["net"] > 0  # the drift pays a long-only strategy
    assert trend["edge"]["worst_edge_z"] < 2.5  # ... and the same-side random null just as much
    # the /1 fitness ranks it on profit; the /2 fitness does not credit market exposure
    planted = v2(cases["planted"])
    assert planted["objectives"]["edge"] > v2(trend)["objectives"]["edge"] + 2.0


def test_a_planted_timing_advantage_is_detected_and_dominates(cases: dict[str, Any]) -> None:
    planted = v2(cases["planted"])
    assert planted["feasible"] is True
    assert planted["objectives"]["edge"] > 3.0
    assert planted["objectives"]["period_edge"] > 1.0
    members = [{"id": name, "feasible": v2(cases[name])["feasible"], "objectives": v2(cases[name])["objectives"],
                "niche": name} for name in ("random", "trend", "planted")]  # fmt: skip
    ranked = sel.rank(members, fit.OBJECTIVE_KEYS_V2, robust=True)
    assert ranked[0]["id"] == "planted" and ranked[0]["front"] == 0


def test_a_regime_dependent_mechanism_shows_weak_sub_period_stability(
    cases: dict[str, Any],
) -> None:
    regime = cases["regime"]["edge"]
    quarters = regime["scenarios"]["combined_stress"]["quarters"]
    assert quarters["2024Q1"]["edge_z"] > quarters["2024Q4"]["edge_z"]
    assert regime["period_edge_z"] < regime["worst_edge_z"]
    assert (
        v2(cases["regime"])["objectives"]["period_edge"]
        < v2(cases["planted"])["objectives"]["period_edge"]
    )


def test_an_insufficient_sample_is_infeasible_and_not_a_negative_finding(
    cases: dict[str, Any],
) -> None:
    sparse = v2(cases["sparse"])
    assert sparse["feasible"] is False
    # a quarter below the trade floor is "insufficient", never counted as a negative period
    quarters = cases["sparse"]["edge"]["scenarios"]["base"]["quarters"]
    assert all(q["status"] == "insufficient" for q in quarters.values())
    assert cases["sparse"]["edge"]["period_edge_z"] is None
    assert sparse["diagnostics"]["period_evidence"] == "insufficient"
    assert sparse["objectives"]["period_edge"] == min(0.0, sparse["objectives"]["edge"]) / 2.0


def test_high_cost_sensitivity_is_carried_by_expectancy_not_by_the_edge(
    cases: dict[str, Any],
) -> None:
    """The null pays the strategy's costs, so the edge is (to first order) cost invariant: cost sensitivity shows in
    the stressed expectancy objective (and stays G1's question)."""
    cheap, costly = v2(cases["planted"]), v2(cases["costly"])
    assert costly["objectives"]["expectancy_r"] < 0 < cheap["objectives"]["expectancy_r"]
    assert sel.dominates([cheap["objectives"][k] for k in fit.OBJECTIVE_KEYS_V2],
                         [costly["objectives"][k] for k in fit.OBJECTIVE_KEYS_V2]) or \
        cheap["objectives"]["expectancy_r"] > costly["objectives"]["expectancy_r"]  # fmt: skip


def test_level_three_uses_independent_confirmation_seeds(market: list[engine.Bar]) -> None:
    entries = hour_entries(market, 10)
    l2, l3 = entry_for(market, entries, level="l2"), entry_for(market, entries, level="l3")
    assert (
        l3["edge"]["scenarios"]["base"]["seeds"] == 200
        and l2["edge"]["scenarios"]["base"]["seeds"] == 64
    )
    assert l3["edge"]["scenarios"]["base"]["median"] != l2["edge"]["scenarios"]["base"]["median"]
    assert (
        abs(l3["edge"]["worst_edge_z"] - l2["edge"]["worst_edge_z"]) < 1.5
    )  # Monte-Carlo noise only


# ---------------------------------------------------------------------------- fitness /2 contract
def test_fitness_v2_is_bounded_and_never_uses_the_sentinel() -> None:
    out = fit.objectives_v2({"status": "error"}, complexity=3, min_trades=40)
    assert out["format"] == fit.FITNESS_FORMAT_V2 and out["feasible"] is False
    assert set(out["objectives"]) == set(fit.OBJECTIVE_KEYS_V2)
    assert all(math.isfinite(v) and v > fit.WORST / 10 for v in out["objectives"].values())
    assert fit.objective_keys(None) == fit.OBJECTIVE_KEYS
    assert fit.objective_keys(fit.FITNESS_FORMAT_V2) == fit.OBJECTIVE_KEYS_V2


def test_a_degenerate_null_is_infeasible(cases: dict[str, Any]) -> None:
    entry = {
        **cases["planted"],
        "edge": {**cases["planted"]["edge"], "status": "degenerate", "worst_edge_z": None},
    }
    assert v2(entry)["feasible"] is False


# ---------------------------------------------------------------------------- Pareto selection (workstream D)
def _member(ident: str, **objectives: float) -> dict[str, Any]:
    return {"id": ident, "feasible": True, "objectives": objectives, "niche": ident}


def test_a_sentinel_member_gets_no_infinite_crowding_under_the_robust_rule() -> None:
    keys = ("a", "b")
    members = [_member("m1", a=1.0, b=4.0), _member("m2", a=2.0, b=3.0), _member("m3", a=3.0, b=2.0),
               _member("m4", a=4.0, b=1.0), _member("sentinel", a=fit.WORST, b=5.0)]  # fmt: skip
    legacy = {m["id"]: m["crowding"] for m in sel.rank(members, keys)}
    robust = {m["id"]: m["crowding"] for m in sel.rank(members, keys, robust=True)}
    # /1 behaviour is unchanged: the sentinel is a boundary of "a" (infinite distance) and m2/m3 get ~0 from "a"
    assert legacy["sentinel"] == math.inf
    # robust: the sentinel is no boundary of "a"; it is only "b"'s top boundary (a legitimate value)
    assert robust["m2"] > legacy["m2"]
    assert robust["m1"] == math.inf and robust["m4"] == math.inf


def test_ranking_is_deterministic_and_order_independent(cases: dict[str, Any]) -> None:
    members = [{"id": n, "feasible": v2(c)["feasible"], "objectives": v2(c)["objectives"], "niche": n}
               for n, c in cases.items()]  # fmt: skip
    first = sel.rank(members, fit.OBJECTIVE_KEYS_V2, robust=True)
    again = sel.rank(list(reversed(members)), fit.OBJECTIVE_KEYS_V2, robust=True)
    assert [(m["id"], m["front"], m["crowding"]) for m in first] == [(m["id"], m["front"], m["crowding"])
                                                                    for m in again]  # fmt: skip


def test_v2_stagnation_ignores_front_growth() -> None:
    history = [
        {"best_edge": 1.0, "best_expectancy_r": 0.1, "front_size": n} for n in (5, 10, 20, 40)
    ]
    assert sel.stagnated(history, 3, keys=fit.HISTORY_KEYS_V2) is True
    assert (
        sel.stagnated(history, 3) is False
    )  # /1 counts a growing front as progress (kept for /1 campaigns)
    summary = sel.generation_summary_v2([{**_member("x", edge=1.0, expectancy_r=0.1), "front": 0, "crowding": 1.0}],
                                        population=40)  # fmt: skip
    assert summary["front_share"] == 0.025 and summary["front_niches"] == 1
