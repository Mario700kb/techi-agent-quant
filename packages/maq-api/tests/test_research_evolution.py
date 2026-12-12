"""v03.9.7 research evolution corrections D1-D5 (review of rc-0016 / rc-0017 / rc-0018).

The parent-selection tests reproduce the recorded production case: C74-01 (the lineage's best version), its children
C78-01 (a filter variant that did not beat it) and C78-02 (71 trades: below the development stage's G5 sample), with
their recorded development-screen numbers and rules. The benchmark v2 tests use synthetic bars only.
"""

from __future__ import annotations

import json
import math
import random
import types
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select

from maq_api.db.models import ResearchEvidence, ResearchJob
from maq_api.factory import candidates as cands
from maq_api.research import campaigns, dev_lessons, firewall, qualification
from maq_api.services import config_versions as cv
from research_engine import engine, protocol, runner

from .test_factory_generator import FakeModel, answer
from .test_research_engine_engine import GOLD, bars_from, simple_spec
from .test_research_engine_external import (
    START,
    _spec_with,
    costs_v2,
    job_for,
    primitives,
    thirdparty_bytes,
)
from .test_research_factory_integration import (
    MODEL,
    _db,
    _drive,
    _finished_generation,
    _state,
    _synthetic_parent_sample,
    _tick,
    _variant,
    world,
)

__all__ = ["_synthetic_parent_sample", "primitives", "world"]  # pytest fixtures re-used from their modules

# ---------------------------------------------------------------------------- the recorded rc-0018 case
C74, C7801, C7802, C79 = "a" * 64, "b" * 64, "c" * 64, "d" * 64
EXITS_74 = {"atr": "atr14", "stop_loss_atr": 3.0, "take_profit_atr": 6.0, "max_bars": 40}
CORE_74 = [{"op": "ge", "left": "hh20", "right": "hh50"}, {"op": "le", "left": "low", "right": "ema20"},
           {"op": "gt", "left": "low", "right": "ema50"}, {"op": "gt", "left": "close", "right": "ema20"},
           {"op": "gt", "left": "close", "right": "open"}, {"op": "gt", "left": "ema50", "right": "ema200"},
           {"op": "ge", "left": "atr14", "right": {"of": "atr14_sma50", "factor": 0.9}},
           {"op": "le", "left": "atr14", "right": {"of": "atr14_sma50", "factor": 1.5}}]  # fmt: skip
WINDOW_74 = [{"clock": "london", "start": "00:00", "end": "08:00"}, {"clock": "london", "start": "13:00", "end": "23:59"}]


def _spec(entries: list[dict[str, Any]], exits: dict[str, Any], window: list[dict[str, Any]] | None) -> dict[str, Any]:
    filters: dict[str, Any] = {"spread_gate": "above_hour_p95", "weekend_close_buffer_minutes": 600}
    if window:
        filters["time_window"] = window
    return {"format": "techi-strategy/2", "entries": [{"side": "buy", "all": entries}], "exits": exits,
            "filters": filters, "risk": {"risk_per_trade": 0.0025}}  # fmt: skip


SPECS = {
    C74: _spec(CORE_74, EXITS_74, WINDOW_74),
    C7801: _spec(CORE_74, EXITS_74, [WINDOW_74[0], {"clock": "london", "start": "13:00", "end": "17:00"}]),
    C7802: _spec([{"op": "lt", "left": "atr14", "right": {"of": "atr14_sma50", "factor": 0.9}},
                  {"op": "ge", "left": "atr14", "right": {"of": "atr14_sma50", "factor": 0.55}}, *CORE_74[:6]],
                 {**EXITS_74, "stop_loss_atr": 4.0, "take_profit_atr": 8.0}, WINDOW_74[:1]),
    C79: _spec([{"op": "ge", "left": "rsi14", "right": 48.0}, *CORE_74[1:6]], EXITS_74, WINDOW_74[:1]),
}  # fmt: skip


def _run(role: str, trades: int, net: float, median: float, p95: float, dd: float) -> dict[str, Any]:
    return {"role": role, "scenario": "base" if role == "gating" else "combined_stress", "job_state": "succeeded",
            "evidence": f"{role}-{trades}-{net}", "trades": trades, "net": net, "benchmark_median": median,
            "benchmark_p95": p95, "max_drawdown": dd}  # fmt: skip


def _evaluation(gating: tuple[float, ...], stress: tuple[float, ...]) -> dict[str, Any]:
    return {"stages": {"development": {"status": "fail", "runs": [_run("gating", *gating), _run("stress", *stress)]}}}


RECORDED = {  # rc-0018 outcome.evaluations (trades, net, random median, random p95, max drawdown)
    C74: _evaluation((126, 625.13643, 229.66, 694.25, 125.03), (124, 401.492002, 108.863, 627.796, 146.15)),
    C7801: _evaluation((101, 543.515716, 94.34, 755.96, 97.9), (100, 341.441144, 26.966, 626.198, 133.15)),
    C7802: _evaluation((71, 444.14857, 106.895, 577.75, 114.15), (71, 341.332285, 60.204, 528.582, 114.3)),
}


def _rc0018(*rounds: str) -> dict[str, Any]:
    return {"strategies": [C74], "continuation": {"parent": C74},
            "generated": [{"version": C7801, "parent": C74}, {"version": C7802, "parent": C74}],
            "iterations": [{"source": s, "at": f"t{i}"} for i, s in enumerate(rounds)]}  # fmt: skip


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(campaigns, "_spec_of", lambda _s, v: SPECS.get(str(v)) if v else None)
    monkeypatch.setattr(campaigns, "parent_sample", _real_parent_sample)  # the real G5 requirement (not the synthetic)


def _real_parent_sample() -> int:
    return int(qualification.min_trades(campaigns.PARENT_STAGE) or 0)


def _kinds(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {r["version"]: r["kind"] for r in rows}


# ---------------------------------------------------------------------------- D1 parent eligibility
def test_the_parent_sample_is_the_development_stage_g5_requirement_and_learning_stays_separate() -> None:
    assert _real_parent_sample() == qualification.G5_MIN_TRADES == 100  # one value, read from the policy
    assert qualification.min_trades("research_eligible") is None  # a stage without G5 requires no sample
    assert qualification.gates({"trades": 99, "metrics": {}})["G5"] == "fail"
    assert qualification.gates({"trades": 100, "metrics": {}})["G5"] == "pass"
    assert dev_lessons.POLICY["min_trades"] == 30  # diagnostic learning eligibility is unchanged and separate


def test_c78_02_cannot_become_a_parent_when_its_g5_sample_fails(recorded: None) -> None:
    rows = campaigns.parent_candidates(None, _rc0018(C74), RECORDED)  # type: ignore[arg-type]
    kinds = _kinds(rows)
    assert kinds[C7802] == "ineligible" and "below the development stage's G5 sample of 100" in next(
        r["reason"] for r in rows if r["version"] == C7802)  # fmt: skip
    assert kinds[C7801] == "inferior_variant"  # 101 trades but did not beat C74-01: never a parent
    first = next(r for r in rows if r["selectable"])
    assert first["version"] == C74 and first["kind"] == "elite_retry"  # the elite keeps the lineage, not C78-02
    # the recorded v03.9.6 order would have taken C78-02 (higher random-median excess, lower stress net)
    assert campaigns.run_merit(RECORDED, C7802)["random_median_excess"] > campaigns.run_merit(RECORDED, C74)["random_median_excess"]  # type: ignore[index]


# ---------------------------------------------------------------------------- D2 elite preservation
def test_an_inferior_child_never_displaces_the_elite(recorded: None, monkeypatch: pytest.MonkeyPatch) -> None:
    content = _rc0018(C74)
    anc = campaigns.ancestry(None, content, RECORDED)  # type: ignore[arg-type]
    assert campaigns.elite(anc)["version"] == C74  # type: ignore[index]
    monkeypatch.setattr(campaigns, "parent_sample", lambda: 50)  # even with C78-02 eligible: not better on both
    assert campaigns.elite(anc)["version"] == C74  # type: ignore[index]
    better = {**RECORDED, C79: _evaluation((140, 700.0, 100.0, 800.0, 90.0), (139, 450.0, 50.0, 600.0, 95.0))}
    content["generated"].append({"version": C79, "parent": C74})
    found = campaigns.elite(campaigns.ancestry(None, content, better))  # type: ignore[arg-type]
    assert found["version"] == C79 and found["replaced"] == [{"from": C74, "to": C79}]  # type: ignore[index]


def test_elite_reselection_is_bounded_and_never_resets_stagnation(recorded: None) -> None:
    once = _kinds(campaigns.parent_candidates(None, _rc0018(C74, C74), RECORDED))  # type: ignore[arg-type]
    assert once[C74] == "elite_exhausted"  # 1 + ELITE_RETRIES attempts used
    rows = campaigns.parent_candidates(None, _rc0018(C74, C74), RECORDED)  # type: ignore[arg-type]
    assert not any(r["selectable"] for r in rows)  # -> no_eligible_parent (a deterministic stop)
    assert campaigns.ELITE_RETRIES == 1 and "never resets the stagnation" in campaigns.EVOLUTION["stopping"]
    # stagnation reads the rounds' children, not their parents: two finished rounds without an improved child stop
    content = {**_rc0018(C74, C74), "ai": [{"kind": "improve", "status": "done", "versions": [C7801]},
                                           {"kind": "improve", "status": "done", "versions": [C7802]}]}  # fmt: skip
    status = {x["version"]: x["improved"] for x in campaigns.lineage(content, RECORDED)}
    assert status == {C7801: False, C7802: False}


# ---------------------------------------------------------------------------- D3 genuine mechanism diversity
def test_a_contextual_filter_never_creates_a_new_mechanism(recorded: None) -> None:
    sig = cands.mechanism_signature
    assert sig(SPECS[C74])["signature"] == sig(SPECS[C7801])["signature"]  # only the session window was retuned
    assert sig(SPECS[C74])["variant_signature"] == sig(SPECS[C7801])["variant_signature"]  # a parameter variant
    assert sig(SPECS[C74])["signature"] == sig(SPECS[C7802])["signature"]  # volatility band + exits: same trigger
    assert sig(SPECS[C7802])["signature"] != sig(SPECS[C79])["signature"]  # breakout replaced by an oscillator
    no_filters = _spec(CORE_74[:5], EXITS_74, None)
    assert sig(no_filters)["signature"] == sig(SPECS[C74])["signature"]  # trend / volatility / session = context
    assert sig(no_filters)["variant_signature"] != sig(SPECS[C74])["variant_signature"]  # added filters: a variant
    SPECS["e" * 64] = no_filters
    try:
        assert campaigns._variation(None, C74, "e" * 64)["variation"] == "filter_variant"  # type: ignore[arg-type]
    finally:
        SPECS.pop("e" * 64)
    assert campaigns._variation(None, C7801, C74)["variation"] == "parameter_variant"  # type: ignore[arg-type]
    assert campaigns._variation(None, C79, C7802)["variation"] == "new_mechanism"  # type: ignore[arg-type]
    rows = campaigns.improvement_order(None, _rc0018(), RECORDED)  # type: ignore[arg-type]
    assert "new_mechanism" not in rows[0] and campaigns.IMPROVEMENT_SELECTION["format"].endswith("/2")


# ---------------------------------------------------------------------------- D4 persistent memory (integration)
def test_a_manual_continuation_keeps_the_permitted_ancestor_learning(world: dict[str, Any],
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)  # the small synthetic dataset (test only)
    monkeypatch.setattr(campaigns, "STAGNATION_ROUNDS", 4)
    w = world
    first = _finished_generation(w)
    with _db(w["client"]).session() as db:
        start = campaigns.latest(db, first)[1]["generated"][0]["version"]
        one = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                            max_generated=1, max_iterations=1, max_variants_per_round=1, parent=start)  # fmt: skip
        campaigns.act(db, w["actor"], str(one["key"]), "start")
    state = _drive(w, str(one["key"]), FakeModel(answer(_variant(4))), rounds=20)
    [child] = [g["version"] for g in state["generated"]]
    with _db(w["client"]).session() as db:
        two = campaigns.create_continuation(db, w["actor"], str(one["key"]), w["store"].index(), model=MODEL,
                                            max_ai_usd=8.0, max_generated=1, max_iterations=1,
                                            max_variants_per_round=1, parent=child)  # fmt: skip
        campaigns.act(db, w["actor"], str(two["key"]), "start")
    _tick(w, str(two["key"]))
    content = _state(w, str(two["key"]))
    assert content["strategies"][0] == child  # the operator's parent; ancestors are learning context, not parents
    [req] = content["ai"]
    memory = req["improvement"]["memory"]
    assert memory["format"] == campaigns.MEMORY_FORMAT
    steps = [s["version"] for s in memory["lineage"]]
    assert steps[-2:] == [start, child]  # the ancestor from the earlier campaign, then the parent
    assert memory["lineage"][-1]["changes_from_parent"]  # the permitted rule changes parent -> child
    assert {"trades", "net", "random_median_net", "net_above_random_median"} <= set(memory["lineage"][-1])
    assert "series" in memory["trade_frequency"] and any("not financial qualification" in r for r in memory["rules"])
    [it] = [i for i in content["iterations"] if not i.get("skipped")]
    assert start in it["lesson_sources"]  # the ancestor's lessons, although it is no longer a campaign strategy
    text = json.dumps(req["improvement"])
    for forbidden in ("benchmark", "p95", "g2_pass", "random_median_excess", "gates", "verdict"):
        assert f'"{forbidden}' not in text  # no percentile, gate or qualification feedback in the generator context
    firewall.check({"improvement": req["improvement"]}, "generator")


def test_renamed_duplicates_are_never_added_and_reuse_never_inflates_n(world: dict[str, Any],
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    first = _finished_generation(w)
    with _db(w["client"]).session() as db:
        before = campaigns.trial_view(db)
        jobs = db.scalar(select(func.count()).select_from(ResearchJob))
        evidence = db.scalar(select(func.count()).select_from(ResearchEvidence))
        made = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                             max_generated=2, max_iterations=2, max_variants_per_round=1)  # fmt: skip
        campaigns.act(db, w["actor"], str(made["key"]), "start")
    # the same executable rules as a version of the first campaign, under a new strategy id: a duplicate
    state = _drive(w, str(made["key"]), FakeModel(answer(_variant(0)), answer(_variant(7))), rounds=30)
    first_round = next(r for r in state["ai"] if r["kind"] == "improve")
    assert first_round["versions"] == []  # the identical rules never become a campaign version again (the factory's
    # semantic duplicate check against every registered version)
    new = [g["version"] for g in state["generated"]]
    with _db(w["client"]).session() as db:
        after = campaigns.trial_view(db)
        assert after["n_sel"] - before["n_sel"] == len(new)  # one selection unit per NEW version only
        assert after["n_raw"] - before["n_raw"] == 2 * len(new)  # base + stress of the new versions only
        assert db.scalar(select(func.count()).select_from(ResearchJob)) - jobs == 2 * len(new)
        assert db.scalar(select(func.count()).select_from(ResearchEvidence)) - evidence == 2 * len(new)
        view = campaigns.summary(db, str(made["key"]), w["store"].index())["evolution"]
    inherited = sum(len(e["stages"]["development"]["runs"]) for v, e in state["outcome"]["evaluations"].items()
                    if v not in new)  # fmt: skip
    assert view["evidence"] == {"inherited": inherited, "new": 2 * len(new)}


# ---------------------------------------------------------------------------- D5 benchmark v2 (diagnostic)
def _walk(n: int = 900, seed: int = 3) -> list[engine.Bar]:
    rng = random.Random(seed)
    rows, close = [], 100.0
    for _ in range(n):
        o = close
        close = round(close + rng.uniform(-0.6, 0.62), 2)
        rows.append((o, round(max(o, close) + rng.uniform(0, 0.4), 2), round(min(o, close) - rng.uniform(0, 0.4), 2),
                     close))  # fmt: skip
    return bars_from(rows)


def _windowed(prims: types.ModuleType) -> Any:
    prims.time_window_open = lambda window, utc, rule: utc.hour < 8  # type: ignore[attr-defined]
    filters = SimpleNamespace(time_window=SimpleNamespace(), rollover=None, weekend_close_buffer_minutes=None,
                              spread_gate=None)  # fmt: skip
    return _spec_with(simple_spec(), filters=filters)


def test_benchmark_v2_is_deterministic_and_leaves_the_run_and_benchmark_v1_unchanged() -> None:
    bars, spec = _walk(), simple_spec()
    plain = engine.run(spec, bars, GOLD, engine.Costs(slippage=0.05, commission_per_lot=7.0), start=40)
    ctx = engine.run(spec, bars, GOLD, engine.Costs(slippage=0.05, commission_per_lot=7.0), start=40,
                     benchmark_context=True)  # fmt: skip
    assert plain.context is None and ctx.context is not None
    assert ctx.digest() == plain.digest() and ctx.trades == plain.trades and ctx.skipped == plain.skipped
    costs = engine.Costs(slippage=0.05, commission_per_lot=7.0)
    v1 = protocol.benchmark(bars, plain, GOLD, costs, start=40, end=len(bars))
    assert v1 == protocol.benchmark(bars, ctx, GOLD, costs, start=40, end=len(bars))  # v1 untouched by the context
    one = protocol.benchmark_v2(bars, ctx, GOLD, costs, start=40, end=len(bars), risk_per_trade=0.01)
    assert one == protocol.benchmark_v2(bars, ctx, GOLD, costs, start=40, end=len(bars), risk_per_trade=0.01)
    assert len(one[0]) == protocol.BENCHMARK_SEEDS and one[0] != v1


def test_benchmark_v2_sizes_every_random_trade_with_the_strategy_risk_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    bars, spec = _walk(), simple_spec()
    costs = engine.Costs(slippage=0.05, commission_per_lot=7.0)
    result = engine.run(spec, bars, GOLD, costs, start=40, benchmark_context=True)
    seen: list[tuple[str, int, int, float]] = []
    real = protocol._random_trade

    def spy(b: Any, c: Any, vpp: float, side: str, k: int, hold: int, volume: float, *rest: Any) -> float:
        seen.append((side, k, hold, volume))
        return real(b, c, vpp, side, k, hold, volume, *rest)

    monkeypatch.setattr(protocol, "_random_trade", spy)
    protocol.benchmark_v2(bars, result, GOLD, costs, start=40, end=len(bars), risk_per_trade=0.01, seeds=5)
    assert seen
    values, _ready = engine.compute_indicators(spec, bars)
    for _side, k, _hold, volume in seen:
        atr = values["atr2"][k - 1]  # the decision bar's value: nothing of bar k or later
        stop_dist = spec.exits.stop_loss_atr * atr  # type: ignore[operator]
        per_lot = stop_dist * GOLD.value_per_price + costs.commission_per_lot
        assert volume == round(engine._floor(0.01 * 10_000 / per_lot, GOLD.volume_step), 8)
        assert stop_dist * GOLD.value_per_price * volume <= 0.01 * 10_000 + 1e-9  # never more than the risk budget
    pairs = {(t.side, max(1, t.exit_index - t.entry_index)) for t in result.trades if t.exit_index is not None}  # type: ignore[operator]
    assert {(s, h) for s, _k, h, _v in seen} <= pairs  # the strategy's own (side, holding time) pairs


def test_benchmark_v2_enters_only_where_the_strategy_may_enter_and_never_across_a_gap(
    primitives: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _windowed(primitives)
    bars = _walk(1200)
    shift = timedelta(minutes=60)  # an unsupported gap after bar 600
    bars = [b if k <= 600 else engine.Bar(b.time + shift, b.open, b.high, b.low, b.close, b.spread)
            for k, b in enumerate(bars)]  # fmt: skip
    costs = engine.Costs(slippage=0.05)
    result = engine.run(spec, bars, GOLD, costs, start=40, reject_unsupported_gaps=True, benchmark_context=True)
    ctx = result.context
    assert ctx is not None and 601 in ctx["gaps"] and 601 not in ctx["entries"]
    assert ctx["entries"] and all(bars[k].time.hour < 8 for k in ctx["entries"])  # the strategy's window only
    assert all(bars[t.entry_index].time.hour < 8 for t in result.trades)
    seen: list[tuple[int, int]] = []
    real = protocol._random_trade

    def spy(b: Any, c: Any, vpp: float, side: str, k: int, hold: int, *rest: Any) -> float:
        seen.append((k, hold))
        return real(b, c, vpp, side, k, hold, *rest)

    monkeypatch.setattr(protocol, "_random_trade", spy)
    protocol.benchmark_v2(bars, result, GOLD, costs, start=40, end=len(bars), risk_per_trade=0.01, seeds=20)
    assert seen and all(bars[k].time.hour < 8 for k, _ in seen)
    assert not any(k < 601 <= k + hold for k, hold in seen)  # never open across the unsupported gap


def test_benchmark_v2_reads_no_future_bar(primitives: types.ModuleType) -> None:
    spec = _windowed(primitives)
    bars = _walk(800)
    full = engine.run(spec, bars, GOLD, engine.Costs(), start=40, benchmark_context=True).context
    cut = 500
    future = [*bars[:cut], *(engine.Bar(b.time, b.open * 3, b.high * 3, b.low * 3, b.close * 3, b.spread)
                             for b in bars[cut:])]  # fmt: skip
    changed = engine.run(spec, future, GOLD, engine.Costs(), start=40, benchmark_context=True).context
    assert full is not None and changed is not None
    early = {k: v for k, v in full["entries"].items() if k < cut}
    assert early and early == {k: v for k, v in changed["entries"].items() if k < cut}  # decided before the bar


def test_the_runner_records_v2_as_a_non_gating_diagnostic_and_g2_stays_v1() -> None:
    i = job_for(thirdparty_bytes(START), costs_v2())
    out = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    v2 = out["benchmark_v2"]
    assert v2["format"] == protocol.BENCHMARK_V2 and v2["gating"] is False and v2["percentile"] == 0.95
    assert {"risk_matched", "independent_side_hold", "bracketed", "limitations"} <= set(v2)
    assert out["benchmark"]["method"].startswith("techi-random-benchmark/1")  # the authoritative G2
    again = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    assert again["benchmark_v2"] == v2 and again["benchmark"] == out["benchmark"]  # deterministic
    record = {"trades": 150, "metrics": {"expectancy": 1.0, "max_drawdown": 10.0,
                                          "benchmark": {**out["benchmark"], "g2_pass": False},
                                          "benchmark_v2": {**v2, "risk_matched": {"strategy_above_p95": True}}}}  # fmt: skip
    assert qualification.gates(record)["G2"] == "fail"  # v2 never changes a gate
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"x": {"benchmark_v2": v2}}, "generator")  # never generator-facing
    assert math.isfinite(v2["risk_matched"]["median"])


# ---------------------------------------------------------------------------- v03.9.8 AI improvement failure recovery
class _Seq:
    """Mocked provider answers in turn; ``CUT`` = an answer stopped at max_tokens (incomplete JSON, all thinking)."""

    CUT = object()

    def __init__(self, *answers: Any) -> None:
        self.answers, self.calls, self.prompts = list(answers), 0, []  # type: ignore[var-annotated]

    def __call__(self, system: str, prompt: str) -> Any:
        from maq_api.factory.generator import ApiCall

        self.calls += 1
        self.prompts.append(prompt)
        found = self.answers.pop(0)
        if found is self.CUT:
            return ApiCall('{"candidates": [{"family": "breakout"', "claude-opus-5-5",
                           {"prompt_tokens": 76429, "completion_tokens": 64000}, {"finish_reason": "max_tokens"})  # fmt: skip
        from .test_factory_generator import _as_wire  # v03.14.1: a wire request gets the wire form

        return ApiCall(_as_wire(found, prompt), "claude-opus-5-5", {"prompt_tokens": 9000, "completion_tokens": 3000},
                       {"finish_reason": "end_turn"})  # fmt: skip


def _rc0019(w: dict[str, Any]) -> str:
    from .test_research_factory_integration import _limits, _start

    return _start(w, generation={"model": MODEL, "effort": "xhigh", "templates": [w["m15"]], "generator": None},
                  limits=_limits(max_generated=6, initial_generated=2, max_iterations=2, max_variants_per_round=2,
                                 max_ai_usd=20.0))  # fmt: skip


def _ai_once(w: dict[str, Any], key: str, model: Any) -> dict[str, Any]:
    return campaigns.ai_step(_db(w["client"]).session, key, lambda name: model)


def _until_improve(w: dict[str, Any], key: str, model: Any) -> dict[str, Any]:
    from .test_research_campaigns import _work

    for _ in range(20):
        _tick(w, key)
        content = _state(w, key)
        if any(r["kind"] == "improve" for r in content.get("ai") or []):
            return content
        _ai_once(w, key, model)
        _work(w["client"], {"store": w["store"], "ev": w["ev"]}, authorization="authorized_dev")
    raise AssertionError("no improvement round was queued")


def test_rc0019_a_cut_off_improvement_is_recovered_compactly_and_counted_once(world: dict[str, Any],
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    key = _rc0019(w)
    model = _Seq(answer(_variant(0), _variant(9)), _Seq.CUT, answer(_variant(5)), answer(_variant(6)))
    content = _until_improve(w, key, model)
    [first] = [r for r in content["ai"] if r["kind"] == "improve"]
    elite_v = first["source"]
    assert first["candidates"] == 2 and first["improvement"].get("memory")
    out = _ai_once(w, key, model)  # the rc-0019 call: cut off at the output limit, paid, nothing parsed
    assert out["status"] == "failed" and "max_tokens" in out["error"]
    content = _state(w, key)
    failed, recovery = [r for r in content["ai"] if r["kind"] == "improve"]
    assert failed["retry"] == {"queued": True, "request": recovery["id"], "mode": "compact", "effort": "high",
                               "candidates": 1, "max_output_tokens": 64_000}  # fmt: skip
    assert recovery["source"] == elite_v and recovery["retry_of"] == failed["id"]  # the SAME parent
    assert len(recovery["improvement"]["lessons"]) <= campaigns.RECOVERY_LESSONS
    assert recovery["improvement"]["memory"]["lineage"] == failed["improvement"]["memory"]["lineage"]  # kept
    assert recovery["recovery"]["context_bytes"][1] <= recovery["recovery"]["context_bytes"][0]
    firewall.check({"improvement": recovery["improvement"]}, "generator")
    with _db(w["client"]).session() as db:  # while the recovery is open: no round used, the elite not "improved"
        assert campaigns._iterations_used(content) == 1 and campaigns.technical_attempts(content) == 0
        jobs, calls = db.scalar(select(func.count()).select_from(ResearchJob)), model.calls
    _tick(w, key)  # restart safety: nothing queued twice, nothing called twice
    assert [r["id"] for r in _state(w, key)["ai"]] == [r["id"] for r in content["ai"]] and model.calls == calls
    done = _ai_once(w, key, model)  # the recovery: one version, the same parent
    assert done["status"] == "done" and len(done["versions"]) == 1 and model.calls == calls + 1
    assert _ai_once(w, key, model).get("idle") is True  # idempotent
    state = _drive(w, key, model, rounds=30)
    assert state["status"] == "completed"
    [it] = [i for i in state["iterations"] if i["request"] == failed["id"]]
    assert it["recovered_by"] == recovery["id"] and it["versions"] == done["versions"]
    summary = state["outcome"]["generation"]
    assert summary["failed"] == 0 and summary["recovered"] == 1 and summary["technical_attempts"] == 0
    assert summary["failed_cost_usd"] == pytest.approx(failed["cost_usd"])
    assert state["outcome"]["evaluation"] == "complete"  # the recovered failure leaves no technical gap
    with _db(w["client"]).session() as db:  # every call charged exactly once (the factory ledger)
        assert campaigns.ai_spent(db, key) == pytest.approx(sum(r["cost_usd"] for r in state["ai"]), abs=1e-6)
        assert db.scalar(select(func.count()).select_from(ResearchJob)) - jobs == 2 * (len(state["generated"]) - 2)


def test_rc0019_a_failed_recovery_is_a_bounded_technical_attempt_and_the_elite_stays_eligible(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    key = _rc0019(w)
    model = _Seq(answer(_variant(0), _variant(9)), _Seq.CUT, _Seq.CUT, answer(_variant(5)))
    content = _until_improve(w, key, model)
    elite_v = next(r for r in content["ai"] if r["kind"] == "improve")["source"]
    with _db(w["client"]).session() as db:
        before = campaigns.trial_view(db)
    assert _ai_once(w, key, model)["status"] == "failed" and _ai_once(w, key, model)["status"] == "failed"
    assert _ai_once(w, key, model).get("idle") is True and model.calls == 3  # a recovery is never retried
    state = _drive(w, key, model, rounds=30)
    assert state["status"] == "completed" and model.calls == 3
    assert state["outcome"]["stop"]["reason"] == "technical_failures"  # bounded (MAX_AI_FAILURES), never endless
    with _db(w["client"]).session() as db:
        planned, _p, st = campaigns._planned_state(db, state, w["store"].index())
        rows = campaigns.parent_candidates(db, state, campaigns.evaluate(db, state, planned, st))
        after = campaigns.trial_view(db)
    elite = next(r for r in rows if r["version"] == elite_v)
    assert elite["kind"] == "elite" and elite["selectable"]  # never "elite_exhausted" by a technical attempt
    assert elite["attempts"] == 0 and elite["technical_attempts"] == 1
    assert campaigns._iterations_used(state) == 0 and campaigns.technical_attempts(state) == 1
    assert after == before  # nothing was generated: N_sel and N_raw unchanged
    view = state["outcome"]
    assert view["evaluation"] == "complete" and view["generation"]["status"] == "incomplete"  # backtests complete
    assert view["generation"]["failed"] == 2 and view["result"] in (campaigns.NO_CANDIDATE, "CANDIDATES")
    # an operator-authorized continuation from the elite: no evidence re-run
    with _db(w["client"]).session() as db:
        jobs = db.scalar(select(func.count()).select_from(ResearchJob))
        made = campaigns.create_continuation(db, w["actor"], key, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                             max_generated=1, max_iterations=1, max_variants_per_round=1, parent=elite_v)  # fmt: skip
        campaigns.act(db, w["actor"], str(made["key"]), "start")
    _tick(w, str(made["key"]))
    cont = _state(w, str(made["key"]))
    assert cont["strategies"][0] == elite_v and [r["source"] for r in cont["ai"]] == [elite_v]
    with _db(w["client"]).session() as db:
        assert db.scalar(select(func.count()).select_from(ResearchJob)) == jobs  # evidence reused, never re-run


def test_rc0019_the_recorded_outcome_reads_backtests_and_ai_requests_apart() -> None:
    runs = [{"role": r, "scenario": "base", "job_state": "succeeded", "evidence": f"e{i}{r}"} for i in range(8)
            for r in ("gating", "stress")]  # fmt: skip
    evaluations = {f"v{i}": {"stages": {"development": {"status": "fail", "runs": runs[2 * i:2 * i + 2]}}}
                   for i in range(8)}  # fmt: skip
    failure = {"stage": "generation", "code": "generation_failed", "request": "e4cf09f4efa14c95", "cost_usd": 3.171432,
               "detail": "the answer was cut off at 64000 tokens (stop_reason: max_tokens)", "strategy_version": None}  # fmt: skip
    recorded = {"result": campaigns.INCONCLUSIVE, "evaluation": "completed_with_technical_errors",
                "technical_failures": [failure], "evaluations": evaluations, "candidates": [],
                "rejected": [{"strategy_version": f"v{i}", "reasons": ["base: G2 fail"]} for i in range(8)], "incomplete": []}  # fmt: skip
    view = campaigns.outcome_view(recorded, "completed", [], [{"id": "e4cf09f4efa14c95", "kind": "improve"}])
    assert view is not None and view["result"] == campaigns.NO_CANDIDATE and view["evaluation"] == "complete"
    assert view["recorded_result"] == campaigns.INCONCLUSIVE and view["derived_at_read"] is True  # never rewritten
    assert view["backtests"] == {"runs": 16, "with_evidence": 16, "technical_failures": 0}
    assert view["ai_requests"] == {"failed": 1, "failed_cost_usd": 3.171432, "unconfirmed_cost_usd": 0}  # v03.14.1 key
    assert "AI improvement incomplete" in view["summary"]
    initial = campaigns.outcome_view(recorded, "completed", [], [{"id": "e4cf09f4efa14c95", "kind": "generate"}])
    assert initial is not None and initial["result"] == campaigns.INCONCLUSIVE  # an initial generation gap stays


def test_rc0019_a_technical_attempt_never_exhausts_the_elite(recorded: None) -> None:
    content = {**_rc0018(), "iterations": [{"source": C74, "request": "r1", "at": "t0"}],
               "ai": [{"id": "r1", "kind": "improve", "status": "failed", "source": C74, "cost_usd": 3.17}]}  # fmt: skip
    rows = campaigns.parent_candidates(None, content, RECORDED)  # type: ignore[arg-type]
    elite = next(r for r in rows if r["version"] == C74)
    assert elite["kind"] in ("manual", "elite") and elite["selectable"] and elite["technical_attempts"] == 1
    assert campaigns._iterations_used(content) == 0 and campaigns.round_status(content, content["iterations"][0]) == "technical"
    content["ai"].append({"id": "r2", "kind": "improve", "status": "done", "retry_of": "r1", "versions": [C7801]})
    assert campaigns.round_status(content, content["iterations"][0]) == "round" and campaigns._iterations_used(content) == 1


# ---------------------------------------------------------------------------- v03.9.9 H2 listing and round capacity
def test_h2_the_campaign_list_reads_a_recorded_outcome_like_the_detail(world: dict[str, Any]) -> None:
    from .test_research_factory_integration import _body, _m15_strategy

    w = world
    lead = _m15_strategy(w)
    runs = [{"role": r, "scenario": "base", "job_state": "succeeded", "evidence": f"e{r}"} for r in ("gating", "stress")]
    legacy = {"result": campaigns.INCONCLUSIVE, "evaluation": "completed_with_technical_errors", "candidates": [],
              "rejected": [{"strategy_version": lead, "reasons": ["base: G2 fail"]}], "incomplete": [],
              "evaluations": {lead: {"strategy_version": lead, "stages": {"development": {"status": "fail", "runs": runs}}}},
              "technical_failures": [{"stage": "generation", "code": "generation_failed", "request": "r1",
                                      "cost_usd": 3.17, "detail": "cut off", "strategy_version": None}]}  # fmt: skip
    with _db(w["client"]).session() as db:
        key = str(campaigns.create(db, w["actor"], _body(w, mode="existing", strategies=[lead],
                                                         roles={lead: {"kind": "independent_hypothesis"}}))["key"])  # fmt: skip
        version, content = campaigns.latest(db, key)
        recorded = {**content, "status": "completed", "outcome": legacy,
                    "ai": [{"id": "r1", "kind": "improve", "status": "failed", "source": lead, "cost_usd": 3.17}]}  # fmt: skip
        campaigns._write(db, w["actor"], key, recorded, "a v03.9.7 record (test)", version)
        row = next(x for x in campaigns.listing(db) if x["key"] == key)
        detail = campaigns.summary(db, key, w["store"].index())
        assert campaigns.latest(db, key)[1]["outcome"]["result"] == campaigns.INCONCLUSIVE  # never rewritten
    assert row["outcome"] == detail["outcome_view"]["result"] == campaigns.NO_CANDIDATE
    assert row["evaluation"] == detail["outcome_view"]["evaluation"] == "complete"


def test_h2_rounds_beyond_the_version_reserve_are_refused_at_creation_only(world: dict[str, Any]) -> None:
    from .test_research_factory_integration import _body, _limits

    w = world
    rc0020 = {"max_generated": 2, "initial_generated": 0, "max_iterations": 3, "max_variants_per_round": 2}
    assert campaigns.allocation(rc0020, "existing") == {"total": 2, "initial": 0, "reserved_for_improvement": 2,
                                                         "rounds": 3, "per_round": 2, "rounds_guaranteed": 1,
                                                         "rounds_possible": 2}  # fmt: skip
    with _db(w["client"]).session() as db:
        with pytest.raises(cv.VersionError, match="cannot all run"):
            campaigns.create(db, w["actor"], _body(w, limits=_limits(max_generated=4, initial_generated=2,
                                                                      max_iterations=3, max_variants_per_round=1)))  # fmt: skip
        made = campaigns.create(db, w["actor"], _body(w, limits=_limits(max_generated=4, initial_generated=2,
                                                                         max_iterations=2, max_variants_per_round=1)))  # fmt: skip
        key = str(made["key"])
        version, content = campaigns.latest(db, key)
        # a recorded campaign (as rc-0020: 3 rounds, 2 reserved) stays writable: the rule never re-validates records
        campaigns._write(db, w["actor"], key, {**content, "limits": {**content["limits"], "max_iterations": 3}},
                         "a v03.9.8 record (test)", version)  # fmt: skip
        detail = campaigns.summary(db, key, w["store"].index())
    assert detail["allocation"]["rounds_possible"] == 2 and detail["allocation"]["rounds"] == 3


# ---------------------------------------------------------------------------- v03.9.9 H3 Pareto evolution (rc-0020)
P85, P8901, P8902, PDOM = "1" * 64, "2" * 64, "3" * 64, "4" * 64
_COND = [{"op": "gt", "left": "close", "right": "ema50_h1"}, {"op": "gt", "left": "ema20", "right": "ema50"},
         {"op": "ge", "left": "hh20", "right": "hh50"}, {"op": "le", "left": "low", "right": "ema20"},
         {"op": "gt", "left": "close", "right": "ema20"}, {"op": "gt", "left": "close", "right": "open"}]  # fmt: skip
_SELL = [{"op": "lt", "left": "close", "right": "ema50_h1"}, {"op": "lt", "left": "ema20", "right": "ema50"},
         {"op": "le", "left": "ll20", "right": "ll50"}, {"op": "ge", "left": "high", "right": "ema20"},
         {"op": "lt", "left": "close", "right": "ema20"}, {"op": "lt", "left": "close", "right": "open"}]  # fmt: skip
_ROLL = {"rule": "server_session_window", "source": "broker_session", "after_open_minutes": 15, "before_break_minutes": 30}
RC0020_SPECS = {  # the recorded rules of SF-XAU-M15-MOM-001-C85-01 / C89-01 / C89-02 (immutable; copied, never changed)
    P85: {"entries": [{"side": "buy", "all": _COND}, {"side": "sell", "all": _SELL}],
          "exits": {"atr": "atr14", "max_bars": 32, "trailing": "none", "stop_loss_atr": 2.0, "take_profit_atr": 4.0},
          "filters": {"rollover": _ROLL, "spread_gate": "above_hour_p95", "weekend_close_buffer_minutes": 480}},
    P8901: {"entries": [{"side": "buy", "all": _COND}],
            "exits": {"atr": "atr14", "max_bars": 40, "trailing": "none", "stop_loss_atr": 2.5, "take_profit_atr": 5.0},
            "filters": {"rollover": _ROLL, "spread_gate": "above_hour_p95", "weekend_close_buffer_minutes": 480,
                        "time_window": [{"end": "07:00", "clock": "utc", "start": "00:00"},
                                        {"end": "21:00", "clock": "utc", "start": "09:00"}]}},
    P8902: {"entries": [{"side": "buy", "all": [
                {"op": "gt", "left": "ema50", "right": "ema200"}, {"op": "gt", "left": "close", "right": "ema200"},
                {"op": "lt", "left": "close", "right": "ema50"},
                {"op": "between", "low": 25.0, "high": 40.0, "left": "rsi14", "bounds": "inclusive"},
                {"op": "lt", "left": "atr14", "right": {"of": "atr14_sma50", "factor": 1.25}}]}],
            "exits": {"atr": "atr14", "max_bars": 24, "trailing": "none", "stop_loss_atr": 3.0},
            "filters": {"rollover": _ROLL, "spread_gate": "above_hour_p95", "weekend_close_buffer_minutes": 480}},
}  # fmt: skip
RC0020_SPECS[PDOM] = {**RC0020_SPECS[P8901], "exits": {**RC0020_SPECS[P8901]["exits"], "max_bars": 36}}


def _run20(role: str, trades: int, net: float, median: float, p95: float, dd: float, r: float | None) -> dict[str, Any]:
    gates = {"G1": "pass" if r and r > 0 else "fail", "G2": "pass" if net > p95 else "fail", "G3": "pass",
             "G5": "pass" if trades >= 100 else "fail"}  # fmt: skip
    return {"role": role, "scenario": "base" if role == "gating" else "combined_stress", "job_state": "succeeded",
            "evidence": f"{role}-{trades}-{net}", "trades": trades, "net": net, "benchmark_median": median,
            "benchmark_p95": p95, "max_drawdown": dd, "expectancy_r": r, "gates": gates}  # fmt: skip


def _eval20(gating: tuple[Any, ...], stress: tuple[Any, ...]) -> dict[str, Any]:
    return {"stages": {"development": {"status": "fail", "runs": [_run20("gating", *gating), _run20("stress", *stress)]}}}


RC0020 = {  # rc-0020 outcome.evaluations: trades, net, random median, random p95, max drawdown, expectancy R
    P85: _eval20((743, 724.925714, -630.73, 899.33, 569.878573, 0.052317),
                 (754, -145.021711, -1651.177, -156.556, 946.326859, -0.004224)),
    P8901: _eval20((377, 1340.307494, 404.865, 1801.33, 458.448217, 0.165826),
                   (379, 1100.319637, 175.86, 1346.622, 428.248003, 0.13435)),
    P8902: _eval20((223, 263.716431, 203.03, 1063.48, 274.532143, 0.078148),
                   (224, -38.910568, 40.368, 819.262, 322.786858, 0.011245)),
}  # fmt: skip


def _rc0020(*more: dict[str, Any], ai: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    return {"strategies": [P85], "continuation": {"parent": P85},
            "generated": [{"version": P8901, "parent": P85}, {"version": P8902, "parent": P85}],
            "iterations": [{"source": P85, "request": "r1", "at": "t0", "selection": {"kind": "manual"}}, *more],
            "ai": [{"id": "r1", "kind": "improve", "status": "done", "versions": [P8901, P8902]}, *ai]}  # fmt: skip


@pytest.fixture
def rc0020(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(campaigns, "_spec_of", lambda _s, v: RC0020_SPECS.get(str(v)) if v else None)
    monkeypatch.setattr(campaigns, "parent_sample", _real_parent_sample)


def test_h3_rc0020_c89_01_is_a_pareto_research_parent_and_c85_01_stays_the_statistical_elite(rc0020: None) -> None:
    content = _rc0020()
    anc = campaigns.ancestry(None, content, RC0020)  # type: ignore[arg-type]
    assert campaigns.elite(anc)["version"] == P85  # type: ignore[index]  # D2 unchanged
    status = {x["version"]: x["improved"] for x in campaigns.lineage(content, RC0020)}
    assert status == {P8901: False, P8902: False}  # the D2 improvement criterion is unchanged
    rows = {r["version"]: r for r in campaigns.parent_candidates(None, content, RC0020, anc)}  # type: ignore[arg-type]
    assert rows[P8901]["kind"] == "pareto" and rows[P8901]["selectable"] and rows[P8901]["pareto_front"]
    assert rows[P8902]["kind"] == "exploration"  # its mechanism-exploration class is kept
    assert rows[P85]["kind"] == "elite_retry" and rows[P85]["elite"]
    order = [r["version"] for r in campaigns.parent_candidates(None, content, RC0020, anc) if r["selectable"]]  # type: ignore[arg-type]
    assert order[0] == P8901  # the elite cannot starve it: the Pareto round goes first after a non-Pareto round
    dev = RC0020[P8901]["stages"]["development"]
    assert dev["status"] == "fail" and {r["gates"]["G2"] for r in dev["runs"]} == {"fail"}  # never qualified
    assert campaigns.EVOLUTION["format"] == "techi-evolution/2" and campaigns.STAGNATION_ROUNDS == 2


def test_h3_dominated_incomplete_or_non_finite_versions_never_enter_the_front(rc0020: None) -> None:
    evals = {**RC0020, PDOM: _eval20((300, 900.0, 404.0, 1801.0, 470.0, 0.12), (300, 700.0, 175.0, 1346.0, 450.0, 0.10))}
    content = _rc0020()
    content["generated"].append({"version": PDOM, "parent": P85})
    front = {r["version"] for r in campaigns.pareto_front(campaigns.ancestry(None, content, evals))}  # type: ignore[arg-type]
    assert PDOM not in front and {P85, P8901, P8902} == front  # dominated by C89-01 on every objective
    for bad in (None, float("nan"), float("inf")):
        broken = {**RC0020, P8901: _eval20((377, 1340.3, 404.9, 1801.3, 458.4, 0.17), (379, 1100.3, 175.9, 1346.6, 428.2, bad))}
        assert P8901 not in {r["version"] for r in campaigns.pareto_front(campaigns.ancestry(None, _rc0020(), broken))}  # type: ignore[arg-type]
    base_only = {**RC0020, P8901: {"stages": {"development": {"status": "fail", "runs": [RC0020[P8901]["stages"]["development"]["runs"][0]]}}}}
    assert P8901 not in {r["version"] for r in campaigns.pareto_front(campaigns.ancestry(None, _rc0020(), base_only))}  # type: ignore[arg-type]


def test_h3_one_successful_attempt_per_pareto_candidate_technical_failures_do_not_count_and_restarts_are_stable(
    rc0020: None,
) -> None:
    failed = _rc0020({"source": P8901, "request": "r2", "at": "t1", "selection": {"kind": "pareto"}},
                     ai=({"id": "r2", "kind": "improve", "status": "failed", "source": P8901},))  # fmt: skip
    rows = {r["version"]: r for r in campaigns.parent_candidates(None, failed, RC0020)}  # type: ignore[arg-type]
    assert rows[P8901]["kind"] == "pareto" and rows[P8901]["technical_attempts"] == 1  # still eligible
    done = _rc0020({"source": P8901, "request": "r2", "at": "t1", "selection": {"kind": "pareto"}},
                   ai=({"id": "r2", "kind": "improve", "status": "done", "source": P8901, "versions": []},))  # fmt: skip
    first = campaigns.parent_candidates(None, done, RC0020)  # type: ignore[arg-type]
    again = campaigns.parent_candidates(None, done, RC0020)  # type: ignore[arg-type]
    assert first == again  # deterministic: a restart re-reads the same attempts, nothing is reset or duplicated
    rows = {r["version"]: r for r in first}
    assert not rows[P8901]["selectable"] and rows[P8901]["attempts"] == 1  # its one successful attempt is used
    assert campaigns._pareto_rounds(None, done) == (1, "pareto")  # type: ignore[arg-type]
    sequence = [r["kind"] for r in first if r["selectable"]]
    assert sequence[0] != "pareto"  # after a Pareto round the statistical side goes first again


def test_h3_at_most_three_pareto_candidates_per_lineage_in_a_deterministic_order(rc0020: None) -> None:
    variants, evals = [], dict(RC0020)
    for i in range(5):  # five mutually non-dominated filter variants of C85-01 (net up, drawdown up, excess down)
        v = f"{i + 5}" * 64
        RC0020_SPECS[v] = {**RC0020_SPECS[P8901], "exits": {**RC0020_SPECS[P8901]["exits"], "max_bars": 41 + i}}
        evals[v] = _eval20((400, 1000.0 + i, 400.0, 1800.0, 400.0, 0.1),
                           (400, 600.0 + 100 * i, 100.0 + 20 * i, 1400.0, 300.0 + 40 * i, 0.20 - 0.01 * i))
        variants.append(v)
    try:
        content = _rc0020()
        content["generated"] += [{"version": v, "parent": P85} for v in variants]
        rows = campaigns.parent_candidates(None, content, evals)  # type: ignore[arg-type]
        pareto = [r["version"] for r in rows if r["kind"] == "pareto"]
        assert len(pareto) == campaigns.PARETO_MAX
        front = campaigns.pareto_front(campaigns.ancestry(None, content, evals))  # type: ignore[arg-type]
        ranked = [r["version"] for r in front if r["version"] in set(variants) | {P8901}]
        assert pareto == ranked[:3] == sorted(pareto, key=ranked.index)  # by front rank (stress net first)
    finally:
        for v in variants:
            RC0020_SPECS.pop(v, None)


def test_h3_a_continuation_carries_the_pareto_front_without_re_running_evidence(world: dict[str, Any],
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    first = _finished_generation(w)
    with _db(w["client"]).session() as db:
        _, prev = campaigns.latest(db, first)
        start = prev["generated"][0]["version"]
        front = [r["version"] for r in campaigns.pareto_front(campaigns.ancestry(db, prev, prev["outcome"]["evaluations"]))]
        jobs = db.scalar(select(func.count()).select_from(ResearchJob))
        made = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                             max_generated=1, max_iterations=1, max_variants_per_round=1, parent=start)  # fmt: skip
        campaigns.act(db, w["actor"], str(made["key"]), "start")
    _tick(w, str(made["key"]))
    content = _state(w, str(made["key"]))
    assert content["strategies"][0] == start and set(front) <= set(content["strategies"])
    with _db(w["client"]).session() as db:
        assert db.scalar(select(func.count()).select_from(ResearchJob)) == jobs  # reused, never re-run


# ---------------------------------------------------------------------------- v03.9.9 H5 cost and context
def _lesson(i: int, parent: str) -> dict[str, Any]:
    own = i < 8
    return {"format": "techi-dev-lesson/1", "tier": "D", "span_class": "D", "generator_visible": True, "hypothesis": None,
            "kind": ["random_entry_comparison", "cost_sensitivity", "stop_take_profit"][i % 3], "lesson_id": f"{i:064x}",
            "limitations": ["development data only: a diagnosis on the data the strategy was evaluated on",
                            "costs_in_fill_prices: spread and slippage are inside the fills", "no_mfe_mae"],
            "metrics": {"strategy_net": 100.0 + i, "random_median_net": 20.0}, "observation": f"net {100 + i} vs 20",
            "sample": {"trades": 120, "sufficient": True},
            "provenance": {"spans": ["xauusd-factory-is"], "source": "docker_engine", "authorization": "authorized_dev",
                           "window": {"start": "2024-01-05T00:00:00+00:00", "end": "2025-09-25T00:00:00+00:00"},
                           "policy_sha256": "5" * 64, "dataset_sha256": "1" * 64, "evidence_id": f"{i + 100:064x}",
                           "diagnostics_id": f"{i + 200:064x}", "strategy_version": parent if own else f"{i + 300:064x}"}}  # fmt: skip


def test_h5_lesson_compaction_is_lossless_keeps_the_parent_first_and_passes_the_firewall() -> None:
    parent = "a" * 64
    lessons = [_lesson(i, parent) for i in range(30)]
    full, shared = campaigns.compact_lessons(lessons)
    assert campaigns.expand_lessons(full, shared) == lessons  # nothing dropped: identical fields once, in ``shared``
    assert set(shared) == {"format", "tier", "limitations", "provenance"} and "evidence_id" not in shared["provenance"]
    assert campaigns._size(full) + campaigns._size(shared) < 0.7 * campaigns._size(lessons)
    capped, shared2 = campaigns.compact_lessons(lessons, 8_000)
    assert 0 < len(capped) < 30 and campaigns._size(capped) <= 8_000
    assert [x["provenance"]["strategy_version"] for x in capped[:8]] == [parent] * 8  # the parent's own first
    assert all(x["provenance"]["evidence_id"] and x["lesson_id"] for x in capped)  # provenance per lesson kept
    firewall.check({"improvement": {"lessons": capped, "shared": shared2}}, "generator")


def test_h5_the_research_snapshot_as_tables_is_lossless() -> None:
    from maq_api.services.ai_context import columnar_deep, expand_deep

    snapshot = {"by_horizon": {str(h): {"samples": 100 + h, "up_share": 0.51, "median_abs_move_atr": 0.4 * h}
                               for h in (1, 4, 16, 64)},
                "buckets": [{"bucket": b, "spread": 0.2 + i / 10, "range": 1.5} for i, b in enumerate(("asia", "london", "ny"))],
                "mixed": [{"a": 1}, {"b": 2}], "two": {"x": {"k": 1}, "y": {"k": 2}}, "scalar": 3, "refs": ["ds:1", "mr:2"]}  # fmt: skip
    table = columnar_deep(snapshot)
    assert table["by_horizon"]["columns"] == ["median_abs_move_atr", "samples", "up_share"]
    assert table["buckets"]["columns"] == ["bucket", "range", "spread"] and table["mixed"] == snapshot["mixed"]
    assert table["two"] == snapshot["two"]  # fewer than three records: kept as is
    assert expand_deep(table) == snapshot
    assert len(json.dumps(table)) < len(json.dumps(snapshot))


def test_h5_a_research_improvement_uses_the_compact_layout_and_a_cache_breakpoint(world: dict[str, Any],
                                                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.factory import generator as fgen
    from maq_api.services.api_agents import structured_request

    from .test_research_factory_integration import _child_pre, _limits, _start

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    seen: list[int] = []
    real = fgen.estimate_usd
    monkeypatch.setattr(fgen, "estimate_usd", lambda pre, chars, out, cacheable=0: (seen.append(cacheable), real(pre, chars, out, cacheable))[1])
    key = _rc0019(w)  # max_generated 6, 2 initial, 2 rounds, explicit effort xhigh, 20 USD
    model = _Seq(answer(_variant(0), _variant(9)), answer(_variant(5)), answer(_variant(6)))
    content = _until_improve(w, key, model)
    [req] = [r for r in content["ai"] if r["kind"] == "improve"]
    assert req["context"]["format"] == campaigns.CONTEXT_FORMAT and req["context"]["lessons"][1] <= req["context"]["lessons"][0]
    assert "effort" not in req  # the operator's explicit effort (xhigh) is kept
    assert _ai_once(w, key, model)["status"] == "done"
    pre = _child_pre(w, key)
    assert pre["prompt_layout"] == fgen.PROMPT_LAYOUT_V2 and pre["prompt_cache"] is True  # 2 rounds possible
    assert seen[-1] > 0  # the reservation priced the cacheable prefix as a worst-case 1-hour cache write
    prompt = model.prompts[-1]
    stable, dynamic = fgen.split_prompt(prompt)  # type: ignore[misc]
    assert "IMPROVEMENT" in dynamic and "IMPROVEMENT" not in stable and pre["name"] not in stable
    assert "ANSWER_JSON_SCHEMA" not in prompt and '\\"lessons\\"' not in prompt and '"lessons":[' in prompt  # single-encoded
    assert '"memory":' in dynamic and '"parent_spec":' in dynamic  # lineage memory and the parent kept
    body = structured_request("claude-opus-5-5", 1000, "S", prompt, None, None, prompt_cache=True)
    first, second = body["messages"][0]["content"]
    assert first["cache_control"] == {"type": "ephemeral", "ttl": "1h"} and "cache_control" not in second
    assert structured_request("claude-opus-5-5", 1000, "S", prompt, None)["messages"][0]["content"] == prompt  # no cache
    state = _state(w, key)
    [done] = [r for r in state["ai"] if r["kind"] == "improve"]
    assert done["usage"]["input_tokens"] == 9000 and done["usage"]["prompt_cache"] is True  # request telemetry
    assert campaigns.generation_summary(state)["tokens"]["input_tokens"] >= 9000
    # one improvement round possible: never a cache write that no read could repay
    key2 = _start(w, name="one round", generation={"model": MODEL, "templates": [w["m15"]]},
                  limits=_limits(max_generated=3, initial_generated=2, max_iterations=1, max_variants_per_round=1, max_ai_usd=20.0))  # fmt: skip
    model2 = _Seq(answer(_variant(3), _variant(4)), answer(_variant(7)))  # rules not registered yet (no duplicates)
    content2 = _until_improve(w, key2, model2)
    [req2] = [r for r in content2["ai"] if r["kind"] == "improve"]
    assert req2["effort"] == "high"  # no operator effort and enough budget: improvement defaults to high
    _ai_once(w, key2, model2)
    assert "prompt_cache" not in _child_pre(w, key2) and _child_pre(w, key2)["prompt_layout"] == fgen.PROMPT_LAYOUT_V2


def test_h5_cache_accounting_hit_miss_write_and_worst_case_reservation(world: dict[str, Any],
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.factory import generator as fgen

    from .test_research_factory_integration import _child_pre

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    key = _rc0019(w)
    model = _Seq(answer(_variant(0), _variant(9)), answer(_variant(5)))
    _until_improve(w, key, model)
    _ai_once(w, key, model)
    pre = _child_pre(w, key)  # a priced Opus 5.5 profile: input 4, output 20, cache read 0.20, 1-hour write 8 USD / Mtok
    usage = {"prompt_tokens": 1_000, "completion_tokens": 2_000}
    miss = fgen.actual_usd(pre, usage, 99.0, {"cache_creation_input_tokens": 20_000, "cache_read_input_tokens": 0})
    hit = fgen.actual_usd(pre, usage, 99.0, {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 20_000})
    plain = fgen.actual_usd(pre, usage, 99.0, {})
    assert miss == pytest.approx((1_000 * 4 + 2_000 * 20 + 20_000 * 8) / 1e6)
    assert hit == pytest.approx((1_000 * 4 + 2_000 * 20 + 20_000 * 0.20) / 1e6)
    assert plain == pytest.approx((1_000 * 4 + 2_000 * 20) / 1e6) and hit < plain + 20_000 * 4 / 1e6 < miss
    b = fgen.basis(pre)
    chars = int(21_000 * b.chars_per_token)
    worst = fgen.estimate_usd(pre, chars, 2_000, int(20_000 * b.chars_per_token))
    assert worst >= miss and worst > fgen.estimate_usd(pre, chars, 2_000)  # never under-reserved on a cache miss
    no_cache = {k: v for k, v in pre.items() if k != "prompt_cache"}
    assert not fgen.prompt_cache_enabled(no_cache) and "prompt_cache" not in fgen.call_options(no_cache)
    unpriced = {**pre, "model_profile": {**pre["model_profile"], "pricing": {
        k: v for k, v in pre["model_profile"]["pricing"].items() if not k.startswith("cache")}}}  # fmt: skip
    assert not fgen.prompt_cache_enabled(unpriced)  # a provider/model without cache prices: no breakpoint (fallback)
    assert fgen.prompt_cache_enabled({**pre, "prompt_layout": fgen.PROMPT_LAYOUT_V2, "prompt_cache": True})


def test_h5_a_recovery_keeps_the_layout_without_a_cache_write_and_lowers_the_effort(world: dict[str, Any],
                                                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.db.models import FactoryCampaign

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    key = _rc0019(w)
    model = _Seq(answer(_variant(0), _variant(9)), _Seq.CUT, answer(_variant(5)))
    _until_improve(w, key, model)
    assert _ai_once(w, key, model)["status"] == "failed"
    assert _ai_once(w, key, model)["status"] == "done"
    with _db(w["client"]).session() as db:
        children = [c.preregistration for c in db.scalars(select(FactoryCampaign).order_by(FactoryCampaign.id))
                    if c.preregistration.get("parent_campaign") == key]  # fmt: skip
    cut, recovered = children[-2], children[-1]
    assert cut["prompt_cache"] is True and cut["effort"] == "xhigh"
    assert "prompt_cache" not in recovered and recovered["effort"] == "high" and recovered["prompt_layout"]
    assert len(recovered["improvement"]["lessons"]) <= campaigns.RECOVERY_LESSONS
    assert recovered["improvement"].get("shared") == cut["improvement"].get("shared")  # the compact block survives


# ---------------------------------------------------------------------------- v03.9.9 H4 hybrid parameter exploration
SPACE_8901 = [{"path": "exits.stop_loss_atr", "values": [2.0, 2.5, 3.0]},
              {"path": "exits.take_profit_atr", "values": [4.0, 5.0, 6.0]},
              {"path": "exits.max_bars", "values": [32, 40, 48]}]  # fmt: skip


def test_h4_selection_is_deterministic_spread_out_and_exhausts_cleanly() -> None:
    parent = {"exits.stop_loss_atr": 2.5, "exits.take_profit_atr": 5.0, "exits.max_bars": 40.0}
    one = campaigns.select_points(SPACE_8901, parent, [], 4, "seed-a")
    assert one == campaigns.select_points(SPACE_8901, parent, [], 4, "seed-a")  # reproducible
    assert len(one) == 4 and parent not in one and len({json.dumps(p, sort_keys=True) for p in one}) == 4
    lo = {s["path"]: min(s["values"]) for s in SPACE_8901}
    hi = {s["path"]: max(s["values"]) for s in SPACE_8901}
    assert all(one[0][k] in (lo[k], hi[k]) for k in lo)  # farthest first: a corner of the 3x3x3 grid
    assert all(one[1][k] == (hi[k] if one[0][k] == lo[k] else lo[k]) for k in lo)  # then the opposite corner

    def norm(point: dict[str, float]) -> list[float]:
        return [(point[k] - lo[k]) / (hi[k] - lo[k]) for k in lo]

    chosen = [norm(parent), *(norm(x) for x in one)]
    assert min(sum(abs(a - b) for a, b in zip(x, y, strict=True))
               for i, x in enumerate(chosen) for y in chosen[i + 1:]) >= 1.0  # never adjacent (0.5) combinations
    nxt = campaigns.select_points(SPACE_8901, parent, one, 4, "seed-a")
    assert not {json.dumps(p, sort_keys=True) for p in nxt} & {json.dumps(p, sort_keys=True) for p in one}
    everything = campaigns.select_points(SPACE_8901, parent, [], 99, "seed-a")
    assert len(everything) == 26  # 27 points minus the parent
    assert campaigns.select_points(SPACE_8901, parent, everything, 4, "seed-a") == []  # an exhausted space


def test_h4_variants_change_only_the_numbers_and_keep_the_mechanism(rc0020: None) -> None:
    point = {"exits.stop_loss_atr": 3.0, "exits.take_profit_atr": 6.0, "exits.max_bars": 48.0}
    variant = campaigns.apply_parameters(RC0020_SPECS[P8901], point)
    assert variant["exits"] == {**RC0020_SPECS[P8901]["exits"], "stop_loss_atr": 3.0, "take_profit_atr": 6.0, "max_bars": 48}
    assert {k: v for k, v in variant.items() if k != "exits"} == {k: v for k, v in RC0020_SPECS[P8901].items() if k != "exits"}
    assert cands.mechanism_signature(variant)["signature"] == cands.mechanism_signature(RC0020_SPECS[P8901])["signature"]
    assert RC0020_SPECS[P8901]["exits"]["stop_loss_atr"] == 2.5  # the immutable fixture is unchanged


def test_h4_the_generator_7_contract_validates_bounded_parameter_spaces() -> None:
    from maq_api.factory import campaign as fc

    from .test_factory_generator import proposal

    allowed = cands.allowed_values_v6({"timeframe": "M15"}, fc.PARITY_INDICATORS,
                                      {"stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 96]}, 4)  # fmt: skip
    catalog, bounds = allowed["indicator_definitions"], allowed["exits"]
    assert "parameter_space" in json.dumps(cands.contract_v7(allowed))
    assert "parameter_space" not in json.dumps(cands.contract_v6(allowed))  # v6 unchanged
    base = proposal(family="momentum", indicators=["atr14", "ema20", "atr14_sma50"],
                    entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"},
                                                     {"op": "gt", "left": "atr14", "right": {"factor": 1.1, "of": "atr14_sma50"}}]}],
                    exits={"stop_loss_atr": 1.0, "take_profit_atr": 2.0, "max_bars": 8})  # fmt: skip

    def problems(space: list[dict[str, Any]]) -> list[str]:
        return cands.parameter_space_problems(cands.AiCandidateV7.model_validate({**base, "parameter_space": space}), catalog, bounds)

    good = [{"path": "exits.stop_loss_atr", "values": [0.8, 1.2]}, {"path": "entries.0.all.1.factor", "values": [1.2, 1.4]},
            {"path": "exits.max_bars", "values": [6, 10, 12]}]  # fmt: skip
    assert problems(good) == []
    cand = cands.AiCandidateV7.model_validate({**base, "parameter_space": good})
    assert cands.parameter_space_to_spec(cand)[1]["path"] == "entries.0.all.1.right.factor"
    assert problems([good[0], good[0]])  # a path twice
    assert problems([{"path": "entries.0.all.5.factor", "values": [1.2, 1.4]}])  # no such condition
    assert problems([{"path": "entries.0.all.0.factor", "values": [1.2, 1.4]}])  # not a band
    assert problems([{"path": "exits.max_bars", "values": [6.5, 10]}])  # whole bars only
    assert problems([{"path": "exits.stop_loss_atr", "values": [1.0, 9.0]}])  # a combination out of bounds
    with pytest.raises(Exception):  # noqa: B017 - more than 3 dimensions / values, or an expression: refused by the model
        cands.AiCandidateV7.model_validate({**base, "parameter_space": [*good, good[0]]})
    with pytest.raises(Exception):  # noqa: B017
        cands.AiCandidateV7.model_validate({**base, "parameter_space": [{"path": "__import__('os')", "values": [1, 2]}]})


def _content20(**limits: Any) -> dict[str, Any]:
    content = _rc0020()
    content.update(name="hybrid fixture", mode="existing", generation={"hybrid": True, "templates": ["t"], "model": MODEL},
                   development={"stress_scenarios": ["combined_stress"]}, robustness={"enabled": False},
                   limits={"max_generated": 20, "max_backtests": 300, "max_iterations": 0, "max_ai_usd": 20.0, **limits})  # fmt: skip
    for g in content["generated"]:
        g["parameter_space"] = {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": SPACE_8901}
    content["strategies"] = [P85]
    return content


def test_h4_plans_start_with_the_elite_then_the_pareto_front_and_respect_every_limit(rc0020: None,
                                                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    content = _content20()
    content["generated"].insert(0, {"version": P85, "parent": None,
                                    "parameter_space": {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": SPACE_8901}})
    plan = campaigns.optimization_plan(None, content, RC0020, 6)  # type: ignore[arg-type]
    assert plan["parent"] == P85 and plan["k"] == 4 and len(plan["points"]) == 4  # the statistical elite first
    assert plan == campaigns.optimization_plan(None, content, RC0020, 6)  # type: ignore[arg-type]  # deterministic
    content["optimization"] = {"cycles": [{"at": "t1", "parent": P85, "space_root": P85, "seed": plan["seed"],
                                           "points": plan["points"], "versions": []}]}  # fmt: skip
    content["optimization"]["cycles"][0]["versions"] = ["9" * 64] * 4  # its 4 variants per parent are used
    plan2 = campaigns.optimization_plan(None, content, RC0020, 14)  # type: ignore[arg-type]
    assert plan2["parent"] == P8901  # then the Pareto front by rank (C89-01 is front rank 1)
    assert "versions" not in campaigns.optimization_plan(None, _content20(max_optimization_variants=1), RC0020, 6)  # type: ignore[arg-type]
    full = campaigns.optimization_plan(None, _content20(max_backtests=6), RC0020, 6)  # type: ignore[arg-type]
    assert full == {"none": "the backtest limit is reached"}
    capped = campaigns.optimization_plan(None, _content20(max_generated=2), RC0020, 6)  # type: ignore[arg-type]
    assert capped == {"none": "the campaign's version limit is reached"}
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (False, "1.0 GiB free: below the storage reserve"))
    assert campaigns.optimization_plan(None, _content20(), RC0020, 6) == {"none": "1.0 GiB free: below the storage reserve"}  # type: ignore[arg-type]


def test_h4_two_cycles_without_improvement_escalate_to_ai_deterministically(rc0020: None,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    content = _content20()
    worse = _eval20((300, 500.0, 400.0, 1800.0, 600.0, 0.05), (300, 300.0, 150.0, 1300.0, 600.0, 0.03))
    evals = dict(RC0020)
    cycles = []
    for i in range(2):
        v = f"{'a' if i == 0 else 'b'}" * 63 + "0"
        evals[v] = worse
        content["generated"].append({"version": v, "parent": P8901, "origin": campaigns.OPTIMIZATION_ORIGIN})
        cycles.append({"at": f"2026-12-06T0{i + 1}:00:00Z", "parent": P8901, "space_root": P8901, "seed": "s",
                       "points": [], "versions": [v]})  # fmt: skip
    content["optimization"] = {"cycles": cycles}
    state = campaigns.optimization_state(None, content, evals)  # type: ignore[arg-type]
    assert [c["improved"] for c in state["cycles"]] == [False, False] and state["stagnation"] == 2
    assert "without improvement" in campaigns.optimization_plan(None, content, evals, 10)["none"]  # type: ignore[arg-type]
    content["ai"] = [{"kind": "improve", "at": "2026-12-06T03:00:00Z", "status": "done"}]  # an AI round resets it
    assert campaigns.optimization_state(None, content, evals)["stagnation"] == 0  # type: ignore[arg-type]
    pending = {**evals}
    pending.pop("b" * 63 + "0")
    assert campaigns.optimization_state(None, {**content, "ai": []}, pending)["cycles"][1]["improved"] is None  # type: ignore[arg-type]


def _hybrid_proposal(i: int) -> dict[str, Any]:
    return {**_variant(i), "parameter_space": [{"path": "exits.stop_loss_atr", "values": [0.5 + 0.05 * i, 0.85, 1.25]},
                                               {"path": "exits.take_profit_atr", "values": [0.6 + 0.05 * i, 0.95, 1.45]}]}  # fmt: skip


def test_h4_a_hybrid_campaign_explores_in_python_counts_every_variant_and_escalates_to_ai(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services import research_experiments as exps

    from .test_research_campaigns import _work
    from .test_research_factory_integration import _limits, _start

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    w = world
    with _db(w["client"]).session() as db:
        before = campaigns.trial_view(db)
    # the H4 workflow as recorded before techi-allocation-policy/1 (an explicit null: the earlier behaviour; the
    # synthetic proposals have a negative execution-adjusted gross, so P1-01 would never explore them in Python)
    key = _start(w, name="hybrid pilot", generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                 limits=_limits(max_generated=12, initial_generated=2, max_iterations=1, max_variants_per_round=1,
                                max_backtests=40, max_ai_usd=20.0, optimization_variants_per_parent=3,
                                max_optimization_variants=6), allocation_policy=None)  # fmt: skip
    model = _Seq(answer(_hybrid_proposal(1), _hybrid_proposal(12)), answer(_variant(20)))
    lab = {"store": w["store"], "ev": w["ev"]}
    for _ in range(90):
        _tick(w, key)
        _ai_once(w, key, model)
        _work(w["client"], lab, authorization="authorized_dev")
        if _state(w, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(w, key)
    assert state["status"] == "completed", (state["status"], (state.get("outcome") or {}).get("stop"))
    gen = state["generated"]
    python = [g for g in gen if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN]
    ai = [g for g in gen if g.get("origin") != campaigns.OPTIMIZATION_ORIGIN]
    assert ai and all(g.get("parameter_space") for g in ai[:2])  # the AI declared spaces (techi-generator/7)
    assert 1 <= len(python) <= 6 and all(g["optimization"]["changes"] for g in python)
    per_parent: dict[str, int] = {}
    for g in python:
        per_parent[g["parent"]] = per_parent.get(g["parent"], 0) + 1
        assert g["mechanism"]["signature"] == next(x for x in gen if x["version"] == g["parent"])["mechanism"]["signature"]
    assert max(per_parent.values()) <= 3  # optimization_variants_per_parent (per actual parent version)
    for g in python:  # every variant: base AND combined stress, with evidence
        runs = state["outcome"]["evaluations"][g["version"]]["stages"]["development"]["runs"]
        assert {r["role"] for r in runs} == {"gating", "stress"} and all(r["evidence"] for r in runs)
    assert model.calls == 2  # one generation; then AI only after Python exploration could not continue
    [esc] = state["optimization"]["escalations"]
    assert esc["reason"] and esc["request"] == next(r["id"] for r in state["ai"] if r["kind"] == "improve")
    tried = [(c["space_root"], json.dumps(pt, sort_keys=True)) for c in state["optimization"]["cycles"]
             for pt in [*c["points"], *(x["point"] for x in c.get("skipped") or [])]]  # fmt: skip
    assert len(tried) == len(set(tried))  # no point is ever proposed twice (registered or skipped)
    with _db(w["client"]).session() as db:
        after = campaigns.trial_view(db)
        trials = cv.get_version(db, exps.KIND, state["experiment"],
                                cv.latest_version(db, exps.KIND, state["experiment"])).content["trials"]  # fmt: skip
        jobs = db.scalar(select(func.count()).select_from(ResearchJob))
    assert sum(1 for t in trials if t["kind"] == "optimization") == len(python)
    assert after["n_sel"] - before["n_sel"] == len(gen)  # every unique evaluated version, Python ones included
    assert after["n_raw"] - before["n_raw"] == 2 * len(gen)  # base + stress of each
    _tick(w, key)  # a restart after completion: nothing registered or scheduled again
    with _db(w["client"]).session() as db:
        assert db.scalar(select(func.count()).select_from(ResearchJob)) == jobs
    assert len(_state(w, key)["generated"]) == len(gen)


def test_h4_paused_or_cancelled_campaigns_never_explore_and_ai_only_campaigns_are_unchanged(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_research_factory_integration import _limits, _start

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    w = world
    key = _start(w, name="hybrid paused", generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                 limits=_limits(max_generated=8, initial_generated=2, max_iterations=1, max_variants_per_round=1, max_ai_usd=20.0),
                 allocation_policy=None)  # fmt: skip  # the H4 workflow before techi-allocation-policy/1
    model = _Seq(answer(_hybrid_proposal(2), _hybrid_proposal(14)))
    from .test_research_campaigns import _work

    for _ in range(6):  # the generation and its evaluation only
        _tick(w, key)
        _ai_once(w, key, model)
        _work(w["client"], {"store": w["store"], "ev": w["ev"]}, authorization="authorized_dev")
    with _db(w["client"]).session() as db:
        campaigns.act(db, w["actor"], key, "pause")
    before = len(_state(w, key)["generated"])
    _tick(w, key)
    assert len(_state(w, key)["generated"]) == before  # paused: no exploration
    with _db(w["client"]).session() as db:
        campaigns.act(db, w["actor"], key, "cancel")
    _tick(w, key)
    assert len(_state(w, key)["generated"]) == before and _state(w, key)["status"] == "cancelled"
    plain = _start(w, name="ai only", generation={"model": MODEL, "templates": [w["m15"]]}, limits=_limits())
    _tick(w, plain)
    assert "optimization" not in _state(w, plain)  # an AI-only campaign: no exploration state at all
    with _db(w["client"]).session() as db:
        assert campaigns.summary(db, plain, w["store"].index())["optimization"]["mode"] == "ai_only"


# ---------------------------------------------------------------------------- v03.9.9 H6 integration checks
def test_h6_a_pareto_variant_is_progress_and_may_explore_but_an_inferior_variant_never(rc0020: None,
                                                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    content = _content20(optimization_variants_per_parent=1)
    space = {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": SPACE_8901}
    content["generated"] = [{"version": P85, "parent": None, "parameter_space": space},
                            {"version": P8901, "parent": P85, "origin": campaigns.OPTIMIZATION_ORIGIN, "parameter_space": space,
                             "optimization": {"space_root": P85}},
                            {"version": PDOM, "parent": P85, "origin": campaigns.OPTIMIZATION_ORIGIN, "parameter_space": space,
                             "optimization": {"space_root": P85}}]  # fmt: skip
    evals = {P85: RC0020[P85], P8901: RC0020[P8901],
             PDOM: _eval20((300, 900.0, 404.0, 1801.0, 470.0, 0.12), (300, 700.0, 175.0, 1346.0, 450.0, 0.10))}  # fmt: skip
    content["optimization"] = {"cycles": [{"at": "2026-12-07T01:00:00Z", "parent": P85, "space_root": P85, "seed": "s",
                                           "points": [], "versions": [P8901, PDOM]}]}  # fmt: skip
    state = campaigns.optimization_state(None, content, evals)  # type: ignore[arg-type]
    cycle = state["cycles"][0]
    assert cycle["improved"] is False and cycle["pareto"] == [P8901] and cycle["progress"] is True
    assert state["stagnation"] == 0  # a D2 failure that enters the Pareto front is not stagnation
    plan = campaigns.optimization_plan(None, content, evals, 6)  # type: ignore[arg-type]
    assert plan["parent"] == P8901  # the elite's per-parent cap (1) is used: the Pareto variant explores next
    content["optimization"]["cycles"].append({"at": "2026-12-07T02:00:00Z", "parent": P8901, "space_root": P85,
                                              "seed": "s", "points": [], "versions": ["e" * 64]})  # fmt: skip
    assert "parent" not in campaigns.optimization_plan(None, content, evals, 8)  # type: ignore[arg-type]  # never PDOM


def test_h6_python_exploration_never_takes_the_configured_ai_rounds_capacity(rc0020: None,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    monkeypatch.setattr(campaigns, "generation_status", lambda: (True, "ok"))
    content = _content20(max_generated=8, max_iterations=2, max_variants_per_round=2)
    content["generated"].insert(0, {"version": P85, "parent": None,
                                    "parameter_space": {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": SPACE_8901}})
    content["iterations"] = []
    content["ai"] = []
    monkeypatch.setattr(campaigns, "improvement_stop", lambda *a, **k: None)
    assert campaigns.ai_reserve(None, "rc-x", content, RC0020) == 4  # type: ignore[arg-type]  # 2 rounds x 2 versions
    assert campaigns.optimization_plan(None, content, RC0020, 6)["k"] == 1  # type: ignore[arg-type]  # 8 - 3 - 4
    monkeypatch.setattr(campaigns, "improvement_stop", lambda *a, **k: {"reason": "budget_exhausted", "detail": "x"})
    assert campaigns.ai_reserve(None, "rc-x", content, RC0020) == 0  # type: ignore[arg-type]  # released
    assert campaigns.optimization_plan(None, content, RC0020, 6)["k"] == 4  # type: ignore[arg-type]
    assert campaigns.hybrid_capacity({"max_generated": 6, "initial_generated": 2, "max_iterations": 2,
                                      "max_variants_per_round": 2}, "generate") == 0  # fmt: skip


def test_h6_a_new_hybrid_campaign_without_room_for_exploration_is_refused(world: dict[str, Any]) -> None:
    from .test_research_factory_integration import _body, _limits

    w = world
    with _db(w["client"]).session() as db, pytest.raises(cv.VersionError, match="hybrid campaign needs"):
        campaigns.create(db, w["actor"], _body(w, generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                                               limits=_limits(max_generated=4, initial_generated=2, max_iterations=2,
                                                              max_variants_per_round=1)))  # fmt: skip


def _finished_legacy(w: dict[str, Any]) -> str:
    """``_finished_generation`` recorded before techi-allocation-policy/1 (its continuation keeps the earlier policy)."""
    from .test_research_factory_integration import _limits, _start

    key = _start(w, limits=_limits(max_generated=2, initial_generated=2, max_iterations=0), allocation_policy=None)
    state = _drive(w, key, FakeModel(answer(_variant(0), _variant(9))))
    assert state["status"] == "completed" and len(state["generated"]) == 2 and "allocation_policy" not in state
    return key


def test_h6_a_legacy_version_enters_a_hybrid_continuation_through_ai_then_python(world: dict[str, Any],
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from .test_research_campaigns import _work

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    w = world
    first = _finished_legacy(w)  # AI-only (techi-generator/6): no parameter space anywhere
    with _db(w["client"]).session() as db:
        _, prev = campaigns.latest(db, first)
        start = prev["generated"][0]["version"]
        spec_before = campaigns._spec_of(db, start)
        jobs_before = {j.spec_sha256 for j in db.scalars(select(ResearchJob))}
        made = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=10.0,
                                             max_generated=6, max_iterations=1, max_variants_per_round=1, parent=start,
                                             hybrid=True, optimization_variants_per_parent=2, max_optimization_variants=4)  # fmt: skip
        key = str(made["key"])
        campaigns.act(db, w["actor"], key, "start")
    content = _state(w, key)
    assert content["generation"]["hybrid"] is True and content["limits"]["max_optimization_variants"] == 4
    model = _Seq(answer(_hybrid_proposal(30)))
    for _ in range(60):
        _tick(w, key)
        _ai_once(w, key, model)
        _work(w["client"], {"store": w["store"], "ev": w["ev"]}, authorization="authorized_dev")
        if _state(w, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(w, key)
    assert state["status"] == "completed", (state["status"], (state.get("outcome") or {}).get("stop"))
    [esc] = state["optimization"]["escalations"]
    assert "parameter space" in esc["reason"] and esc["parent"] == start  # no space yet: AI first, explained
    from .test_research_factory_integration import _child_pre

    assert _child_pre(w, key)["generator"]["version"] == "techi-generator/7"
    ai_version = next(g for g in state["generated"] if g.get("origin") != campaigns.OPTIMIZATION_ORIGIN)
    assert ai_version["parameter_space"]["parameters"]  # the AI supplied a valid structural candidate and a space
    python = [g for g in state["generated"] if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN]
    assert python and all(g["optimization"]["space_root"] == ai_version["version"] for g in python)
    with _db(w["client"]).session() as db:
        assert campaigns._spec_of(db, start) == spec_before  # the legacy specification is never modified
        reused = [r["evidence"] for r in state["outcome"]["evaluations"][start]["stages"]["development"]["runs"]]
        assert all(db.get(ResearchEvidence, e) for e in reused)
        new_jobs = {j.spec_sha256 for j in db.scalars(select(ResearchJob))} - jobs_before
    assert len(new_jobs) == 2 * len(state["generated"])  # inherited evidence reused: only new versions ran
    assert not any(g.get("parameter_space") for g in state["generated"] if g["version"] == start)  # no fabricated space


# ---------------------------------------------------------------------------- P1-01 / P1-02 techi-allocation-policy/1
# The rc-0025 (M5 scalping, hybrid) and rc-0029 (H1 intraday, hybrid) development numbers as recorded in production
# (trades, net, execution-adjusted gross from the evidence diagnostics, random median, random p95, max drawdown, R).
# The rules below are synthetic stand-ins with the recorded MECHANISMS (entry triggers + exit style), never the records.
R25_F919, R25_8C2A, R25_39FE = "f9" * 32, "8c" * 32, "39" * 32
R29_88D2, R29_65D7, R29_7DA6 = "88" * 32, "65" * 32, "7d" * 32
_EXITS = {"atr": "atr14", "stop_loss_atr": 1.0, "take_profit_atr": 1.5, "max_bars": 6}
_BREAKOUT_CANDLE = [{"op": "gt", "left": "close", "right": "hh20"}, {"op": "gt", "left": "close", "right": "open"}]
_RSI = {"op": "ge", "left": "rsi14", "right": 55.0}
P1_SPECS = {
    R25_F919: _spec(_BREAKOUT_CANDLE, _EXITS, None),  # breakout_level+candle_structure|target
    R25_8C2A: _spec([*_BREAKOUT_CANDLE, _RSI], _EXITS, None),  # breakout_level+candle_structure+oscillator|target
    R25_39FE: _spec([_BREAKOUT_CANDLE[1], _RSI], _EXITS, None),  # candle_structure+oscillator|target
    R29_88D2: _spec(_BREAKOUT_CANDLE, _EXITS, None),
    R29_7DA6: _spec([*_BREAKOUT_CANDLE, {"op": "gt", "left": "ema20", "right": "ema50"}], _EXITS, None),
    R29_65D7: _spec([_BREAKOUT_CANDLE[1], _RSI], _EXITS, None),
}  # fmt: skip
P1_SPACE = [{"path": "exits.stop_loss_atr", "values": [0.8, 1.0, 1.4]},
            {"path": "exits.take_profit_atr", "values": [1.2, 1.5, 2.0]}]  # fmt: skip


def _p1_run(role: str, trades: int, net: float, gross: float | None, median: float, p95: float, dd: float,
            r: float) -> dict[str, Any]:  # fmt: skip
    return {**_run20(role, trades, net, median, p95, dd, r), "gross": gross}


def _p1_eval(gating: tuple[Any, ...], stress: tuple[Any, ...]) -> dict[str, Any]:
    return {"stages": {"development": {"status": "fail", "runs": [_p1_run("gating", *gating), _p1_run("stress", *stress)]}}}


P1_EVALS = {
    R25_F919: _p1_eval((539, -913.704991, -723.724991, -1202.63, -128.73, 1627.417491, -0.07399),
                       (543, -1632.90628, -1413.83428, -2035.034, -1163.952, 2200.091851, -0.14635)),
    R25_8C2A: _p1_eval((1233, -2970.777871, -2444.237871, -3671.77, -2041.65, 3030.040012, -0.125387),
                       (1234, -4455.627146, -3904.587146, -5381.76, -3727.646, 4455.627146, -0.21747)),
    R25_39FE: _p1_eval((25, -202.528216, -192.238216, -44.05, 166.92, 235.470359, -0.348318),
                       (25, -243.604644, -231.424644, -110.552, 74.856, 275.998787, -0.445768)),
    R29_88D2: _p1_eval((123, 127.852855, 138.562855, 33.175, 399.72, 163.472856, 0.067878),
                       (123, 114.67057, 127.43857, -19.161, 336.766, 165.444856, 0.056443)),
    R29_7DA6: _p1_eval((235, 65.036071, 109.276071, -104.125, 643.11, 346.609643, 0.035756),
                       (237, -341.870502, -289.622502, -292.198, 441.318, 609.328215, -0.044882)),
    R29_65D7: _p1_eval((170, -74.928568, -49.868568, -80.255, 448.3, 252.602856, -0.019315),
                       (170, -131.000068, -101.096068, -201.247, 325.29, 256.912856, -0.028272)),
}  # fmt: skip


@pytest.fixture
def p1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(campaigns, "_spec_of", lambda _s, v: P1_SPECS.get(str(v)) if v else None)
    monkeypatch.setattr(campaigns, "parent_sample", _real_parent_sample)
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))


def _p1_content(roots: list[str], policy: bool = True, **limits: Any) -> dict[str, Any]:
    space = {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": P1_SPACE}
    content: dict[str, Any] = {
        "name": "p1 fixture", "mode": "generate", "strategies": [], "iterations": [], "ai": [],
        "generated": [{"version": v, "parent": None, "parameter_space": space} for v in roots],
        "generation": {"hybrid": True, "templates": ["t"], "model": MODEL},
        "development": {"stress_scenarios": ["combined_stress"]}, "robustness": {"enabled": False},
        "limits": {"max_generated": 20, "max_backtests": 300, "max_iterations": 0, "max_ai_usd": 20.0, **limits}}  # fmt: skip
    if policy:
        content["allocation_policy"] = campaigns.ALLOCATION_POLICY
    return content


def test_p1_rc0025_replay_no_python_cycle_on_negative_gross_parents(p1: None, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = [R25_F919, R25_8C2A, R25_39FE]
    evals = {v: P1_EVALS[v] for v in roots}
    legacy = campaigns.optimization_plan(None, _p1_content(roots, policy=False), evals, 6)  # type: ignore[arg-type]
    assert legacy["parent"] in (R25_F919, R25_8C2A)  # recorded campaigns: the earlier plan, unchanged (the rc-0025 waste)
    plan = campaigns.optimization_plan(None, _p1_content(roots), evals, 6)  # type: ignore[arg-type]
    assert "parent" not in plan and "no parent shows promise" in plan["none"] and "structural (AI)" in plan["none"]
    assert {x["version"] for x in plan["excluded"]} == {R25_F919, R25_8C2A}  # 39fe: below the G5 sample anyway
    assert all(x["rule"] == "python_parent" and "at or below zero" in x["reason"] for x in plan["excluded"])
    assert plan == campaigns.optimization_plan(None, _p1_content(roots), evals, 6)  # type: ignore[arg-type]  # deterministic
    good = {R29_88D2: P1_EVALS[R29_88D2]}
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (False, "1.0 GiB free: below the storage reserve"))
    assert "storage" in campaigns.optimization_plan(None, _p1_content([R29_88D2]), good, 6)["none"]  # type: ignore[arg-type]
    recorded = campaigns.optimization_plan(None, _p1_content([R29_88D2]), good, 6, check_storage=False)  # type: ignore[arg-type]
    assert recorded["parent"] == R29_88D2  # an outcome never records the host's disk state
    for v in roots:  # the gate verdicts and the merit stay exactly as recorded (research allocation only)
        assert campaigns.run_merit(evals, v) == campaigns.run_merit({v: _eval20(*(
            tuple(r[k] for k in ("trades", "net", "benchmark_median", "benchmark_p95", "max_drawdown", "expectancy_r"))
            for r in P1_EVALS[v]["stages"]["development"]["runs"]))}, v)  # fmt: skip


def test_p1_promising_parents_still_explore_and_missing_gross_fails_closed(p1: None) -> None:
    roots = [R29_88D2, R29_7DA6, R29_65D7]
    evals = {v: P1_EVALS[v] for v in roots}
    plan = campaigns.optimization_plan(None, _p1_content(roots), evals, 6)  # type: ignore[arg-type]
    assert plan["parent"] == R29_88D2 and plan["points"]  # gross > 0 on base AND stress: exploration preserved
    assert campaigns.promise(evals, R29_88D2)["promising"] is True
    assert "combined_stress" in campaigns.promise(evals, R29_7DA6)["reason"]  # base > 0 but stress <= 0: no promise
    assert campaigns.promise(evals, R29_65D7)["promising"] is False
    unknown = {R29_88D2: json.loads(json.dumps(P1_EVALS[R29_88D2]))}
    unknown[R29_88D2]["stages"]["development"]["runs"][1]["gross"] = None  # diagnostics unavailable
    assert campaigns.promise(unknown, R29_88D2)["reason"] == "execution-adjusted gross unavailable"
    assert "parent" not in campaigns.optimization_plan(None, _p1_content([R29_88D2]), unknown, 6)  # type: ignore[arg-type]


def test_p1_a_mechanism_whose_python_cycles_keep_failing_is_not_re_optimized(p1: None,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    roots = [R29_88D2]
    content = _p1_content(roots)
    evals = {R29_88D2: P1_EVALS[R29_88D2]}
    worse = _p1_eval((120, 100.0, 110.0, 30.0, 400.0, 170.0, 0.05), (120, 90.0, 100.0, -20.0, 340.0, 170.0, 0.04))
    cycles = []
    for i, v in enumerate(("e1" * 32, "e2" * 32)):
        evals[v] = worse
        monkeypatch.setitem(P1_SPECS, v, P1_SPECS[R29_88D2])
        content["generated"].append({"version": v, "parent": R29_88D2, "origin": campaigns.OPTIMIZATION_ORIGIN,
                                     "optimization": {"space_root": R29_88D2}})  # fmt: skip
        cycles.append({"at": f"2026-12-08T0{i + 1}:00:00Z", "parent": R29_88D2, "space_root": R29_88D2, "seed": "s",
                       "points": [], "versions": [v]})  # fmt: skip
    content["optimization"] = {"cycles": cycles}
    content["ai"] = [{"kind": "improve", "at": "2026-12-08T03:00:00Z", "status": "done"}]  # resets the stagnation
    assert campaigns.optimization_state(None, content, evals)["stagnation"] == 0  # type: ignore[arg-type]
    legacy = {k: v for k, v in content.items() if k != "allocation_policy"}
    assert campaigns.optimization_plan(None, legacy, evals, 6)["parent"] == R29_88D2  # type: ignore[arg-type]
    anc = campaigns.ancestry(None, content, evals)  # type: ignore[arg-type]
    exhausted = campaigns.mechanism_exhaustion(None, content, evals, anc)  # type: ignore[arg-type]
    [(sig, why)] = exhausted.items()
    assert why["cycles_without_progress"] == 2 and why["parents"] == [R29_88D2] and "no progress" in why["reason"]
    plan = campaigns.optimization_plan(None, content, evals, 6)  # type: ignore[arg-type]
    assert "parent" not in plan and plan["excluded"][0]["rule"] == "mechanism_exhaustion"
    other = "a1" * 32  # another mechanism with promise still explores (exploration preserved)
    monkeypatch.setitem(P1_SPECS, other, _spec([*_BREAKOUT_CANDLE, _RSI], {**_EXITS, "max_bars": 8}, None))  # + RSI
    evals[other] = P1_EVALS[R29_88D2]
    content["generated"].append({"version": other, "parent": None,
                                 "parameter_space": {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": P1_SPACE}})  # fmt: skip
    assert cands.mechanism_signature(P1_SPECS[other])["signature"] != sig
    assert campaigns.optimization_plan(None, content, evals, 6)["parent"] == other  # type: ignore[arg-type]
    content["generated"].pop()  # the other mechanism leaves again


def test_p1_new_promising_ai_evidence_reopens_an_exhausted_mechanism(p1: None, monkeypatch: pytest.MonkeyPatch) -> None:
    content = _p1_content([R29_88D2])
    evals = {R29_88D2: P1_EVALS[R29_88D2]}
    worse = _p1_eval((120, 100.0, 110.0, 30.0, 400.0, 170.0, 0.05), (120, 90.0, 100.0, -20.0, 340.0, 170.0, 0.04))
    space = {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": P1_SPACE}

    def cycle(parent: str, variant: str, at: str) -> None:
        evals[variant] = worse
        monkeypatch.setitem(P1_SPECS, variant, P1_SPECS[R29_88D2])
        content["generated"].append({"version": variant, "parent": parent, "origin": campaigns.OPTIMIZATION_ORIGIN,
                                     "optimization": {"space_root": parent}})  # fmt: skip
        content.setdefault("optimization", {"cycles": []})["cycles"].append(
            {"at": at, "parent": parent, "space_root": parent, "seed": "s", "points": [], "versions": [variant]})

    cycle(R29_88D2, "e1" * 32, "2026-12-08T01:00:00Z")
    cycle(R29_88D2, "e2" * 32, "2026-12-08T02:00:00Z")
    anc = campaigns.ancestry(None, content, evals)  # type: ignore[arg-type]
    assert campaigns.mechanism_exhaustion(None, content, evals, anc)  # type: ignore[arg-type]  # exhausted
    child = "c3" * 32  # an AI improvement: the same trigger + exit, new positive-gross evidence and its own space
    monkeypatch.setitem(P1_SPECS, child, {**P1_SPECS[R29_88D2], "exits": {**_EXITS, "max_bars": 9}})
    evals[child] = _p1_eval((140, 160.0, 175.0, 30.0, 400.0, 150.0, 0.08), (140, 140.0, 150.0, -20.0, 340.0, 150.0, 0.07))
    content["generated"].append({"version": child, "parent": R29_88D2, "parameter_space": space})
    content["ai"] = [{"kind": "improve", "at": "2026-12-08T03:00:00Z", "status": "done"}]  # the round that made it
    anc = campaigns.ancestry(None, content, evals)  # type: ignore[arg-type]
    assert campaigns.mechanism_exhaustion(None, content, evals, anc) == {}  # type: ignore[arg-type]  # re-opened
    plan = campaigns.optimization_plan(None, content, evals, 6)  # type: ignore[arg-type]
    assert "parent" in plan and plan["parent"] in (child, R29_88D2)
    weak = "c4" * 32  # a NEGATIVE-gross AI version of the mechanism never re-opens it
    content["generated"].pop()
    monkeypatch.setitem(P1_SPECS, weak, P1_SPECS[child])
    evals[weak] = P1_EVALS[R29_7DA6]
    content["generated"].append({"version": weak, "parent": R29_88D2, "parameter_space": space})
    anc = campaigns.ancestry(None, content, evals)  # type: ignore[arg-type]
    assert campaigns.mechanism_exhaustion(None, content, evals, anc)  # type: ignore[arg-type]
    content["generated"][-1] = {"version": child, "parent": R29_88D2, "parameter_space": space}
    cycle(child, "e5" * 32, "2026-12-08T05:00:00Z")  # the re-opened mechanism fails twice more: exhausted again
    cycle(child, "e6" * 32, "2026-12-08T06:00:00Z")
    anc = campaigns.ancestry(None, content, evals)  # type: ignore[arg-type]
    [why] = campaigns.mechanism_exhaustion(None, content, evals, anc).values()  # type: ignore[arg-type]
    assert why["since"] == child and why["cycles_without_progress"] == 2 and "since its latest promising AI" in why["reason"]


def test_p1_ai_parents_with_promise_go_first_inside_their_class(p1: None, monkeypatch: pytest.MonkeyPatch) -> None:
    weak, strong = "a2" * 32, "b2" * 32  # weak: the better merit, a non-positive stress gross; strong: promise
    for v in (weak, strong):
        monkeypatch.setitem(P1_SPECS, v, P1_SPECS[R29_7DA6])
    evals = {R29_88D2: P1_EVALS[R29_88D2],
             weak: _p1_eval((150, 40.0, 60.0, -150.0, 450.0, 200.0, 0.02), (150, -5.0, -1.0, -200.0, 400.0, 220.0, 0.0)),
             strong: _p1_eval((150, 70.0, 90.0, -10.0, 450.0, 200.0, 0.04), (150, 50.0, 60.0, 0.0, 400.0, 210.0, 0.03))}  # fmt: skip
    content = _p1_content([R29_88D2, weak, strong])
    legacy = {k: v for k, v in content.items() if k != "allocation_policy"}
    before = [r for r in campaigns.parent_candidates(None, legacy, evals) if r["selectable"]]  # type: ignore[arg-type]
    after = [r for r in campaigns.parent_candidates(None, content, evals) if r["selectable"]]  # type: ignore[arg-type]
    assert [(r["version"], r["kind"]) for r in before] == [(R29_88D2, "elite"), (weak, "root"), (strong, "root")]
    assert all("promise" not in r for r in before)  # recorded campaigns: the earlier rows and order
    assert [(r["version"], r["kind"]) for r in after] == [(R29_88D2, "elite"), (strong, "root"), (weak, "root")]
    assert after[1]["promise"]["promising"] is True and "combined_stress" in after[2]["promise"]["reason"]


def test_p2_diversity_facts_and_refusal_rule() -> None:
    spec = P1_SPECS[R25_F919]
    mech = cands.mechanism_signature(spec)
    tested = {"signature": mech["signature"], "mechanism": mech["key"],
              **cands.diversity_facts(3, 0, [mech["variant_signature"]])}  # fmt: skip
    assert tested["repeated_failure"] is True and tested["non_positive_execution_adjusted_gross"] == 3
    history = {"tested_mechanisms": [tested], "retrieval": {"structural_diversity": dict(cands.DIVERSITY)}}
    [problem] = cands.diversity_problems(mech, history)
    assert problem.startswith(cands.DIVERSITY_PROBLEM) and mech["variant_key"] in problem
    retuned = cands.mechanism_signature({**spec, "exits": {**spec["exits"], "stop_loss_atr": 2.0}})
    assert cands.diversity_problems(retuned, history)  # only numbers changed: the same tested variant
    contextual = cands.mechanism_signature(_spec([*_BREAKOUT_CANDLE, {"op": "gt", "left": "ema20", "right": "ema50"}],
                                                 _EXITS, None))  # fmt: skip
    assert contextual["signature"] == mech["signature"] and not cands.diversity_problems(contextual, history)
    assert not cands.diversity_problems(mech, {**history, "retrieval": {}})  # an earlier block: no rule
    assert not cands.diversity_problems(mech, {**history, "tested_mechanisms": [
        {**tested, **cands.diversity_facts(3, 1, [mech["variant_signature"]])}]})  # one positive version: not repeated
    assert cands.diversity_facts(1, 0, [])["repeated_failure"] is False  # a single version is never a repetition
    firewall.check({"history": history}, "generator")  # generator-facing: no gate, DSR, verdict or validation key


def test_p1_a_new_hybrid_campaign_spends_no_version_on_negative_gross_parents_and_escalates_to_ai(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_research_campaigns import _work
    from .test_research_factory_integration import _body, _limits, _start

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    w = world
    # the policy is recorded at creation; only the recorded value is accepted
    with _db(w["client"]).session() as db, pytest.raises(cv.VersionError, match="allocation_policy"):
        campaigns.create(db, w["actor"], _body(w, allocation_policy="techi-allocation-policy/0"))
    key = _start(w, name="hybrid p1", generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                 limits=_limits(max_generated=12, initial_generated=2, max_iterations=1, max_variants_per_round=1,
                                max_backtests=40, max_ai_usd=20.0, optimization_variants_per_parent=3,
                                max_optimization_variants=6))  # fmt: skip
    assert _state(w, key)["allocation_policy"] == campaigns.ALLOCATION_POLICY
    model = _Seq(answer(_hybrid_proposal(1), _hybrid_proposal(12)), answer(_variant(20)))
    for _ in range(90):
        _tick(w, key)
        _ai_once(w, key, model)
        _work(w["client"], {"store": w["store"], "ev": w["ev"]}, authorization="authorized_dev")
        if _state(w, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(w, key)
    assert state["status"] == "completed", (state["status"], (state.get("outcome") or {}).get("stop"))
    evals = state["outcome"]["evaluations"]
    roots = [g["version"] for g in state["generated"] if g.get("parent") is None]
    assert all(r.get("gross") is not None for v in roots for r in evals[v]["stages"]["development"]["runs"])
    assert not any(campaigns.promise(evals, v)["promising"] for v in roots)  # the synthetic proposals lose gross
    assert not [g for g in state["generated"] if g.get("origin") == campaigns.OPTIMIZATION_ORIGIN]  # no Python version
    assert not (state.get("optimization") or {}).get("cycles")
    [esc] = state["optimization"]["escalations"]  # the structural AI round instead, with every exclusion explained
    assert "no parent shows promise" in esc["reason"] and esc["excluded"]
    assert {x["rule"] for x in esc["excluded"]} == {"python_parent"} and esc["parent"] in roots
    assert model.calls == 2
    exploration = state["outcome"]["exploration"]
    assert exploration["policy"] == campaigns.ALLOCATION_POLICY and exploration["excluded"]
    with _db(w["client"]).session() as db:
        view = campaigns.summary(db, key, w["store"].index())["optimization"]
        assert view["allocation"]["format"] == campaigns.ALLOCATION_POLICY and view["versions"]["python"] == 0
        made = campaigns.create_continuation(db, w["actor"], key, w["store"].index(), model=MODEL, max_ai_usd=5.0,
                                             max_generated=2, max_iterations=1, max_variants_per_round=1)  # fmt: skip
        assert campaigns.latest(db, str(made["key"]))[1]["allocation_policy"] == campaigns.ALLOCATION_POLICY


def _contextual(i: int) -> dict[str, Any]:
    """``_variant`` with a trend context (EMA20 vs EMA50): the same trigger and exit, another contextual condition."""
    body = _variant(i)
    body["indicators"] = ["atr14", "ema20", "ema50"]
    body["entries"] = [{"side": "buy", "all": [*body["entries"][0]["all"], {"op": "gt", "left": "ema20", "right": "ema50"}]},
                       {"side": "sell", "all": [*body["entries"][1]["all"], {"op": "lt", "left": "ema20", "right": "ema50"}]}]  # fmt: skip
    return body


def test_p2_an_initial_generation_refuses_a_repeated_failed_variant_and_logs_it(world: dict[str, Any],
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.db.models import FactoryCandidate

    from .test_research_factory_integration import _limits, _start

    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    _finished_legacy(w)  # an earlier campaign: two versions of one variant, both with a non-positive gross
    key = _start(w, limits=_limits(max_generated=2, initial_generated=2, max_iterations=0))
    state = _drive(w, key, FakeModel(answer(_variant(3), _contextual(4))))
    [req] = state["ai"]
    [tested] = [m for m in req["history"]["tested_mechanisms"] if m.get("repeated_failure")]
    assert tested["non_positive_execution_adjusted_gross"] == 2 and len(tested["tested_variants"]) == 1
    assert req["history"]["retrieval"]["structural_diversity"]["format"] == cands.DIVERSITY_FORMAT
    [refusal] = req["diversity_refusals"]  # logged on the campaign, never silent
    assert refusal["reason"].startswith(cands.DIVERSITY_PROBLEM) and refusal["position"] == 1
    assert len(state["generated"]) == 1 and req["refused_candidates"] == 0  # the contextual variant is tested
    assert req["refusals"] == {"registration": 0, "structural_diversity": 1, "other_validation": 0}
    with _db(w["client"]).session() as db:
        row = db.get(FactoryCandidate, refusal["candidate"])
        assert row is not None and row.status == "refused" and row.problems[0] == refusal["reason"]
    legacy = _start(w, limits=_limits(max_generated=2, initial_generated=2, max_iterations=0), allocation_policy=None)
    before = _drive(w, legacy, FakeModel(answer(_variant(5))))
    [old] = before["ai"]  # a campaign without the policy: the earlier history block and no refusal
    assert "structural_diversity" not in old["history"]["retrieval"] and "diversity_refusals" not in old
    assert "refusals" not in old  # the earlier request record, unchanged
    with _db(w["client"]).session() as db:  # the summary stays additive: no allocation_policy key on such a campaign
        assert "allocation_policy" not in campaigns.summary(db, legacy, w["store"].index())
        assert campaigns.summary(db, key, w["store"].index())["allocation_policy"] == campaigns.ALLOCATION_POLICY
    assert not any("repeated_failure" in m for m in old["history"]["tested_mechanisms"])
    assert len(before["generated"]) == 1
