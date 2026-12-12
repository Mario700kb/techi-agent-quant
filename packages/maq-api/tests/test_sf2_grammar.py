"""SF2-02 / SF2-03: the local grammar sampler and the structural operators (offline, deterministic, no AI)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from maq_api.evolution import grammar as gr
from maq_api.evolution import operators as ops
from maq_api.factory import candidates as cands
from maq_api.factory.campaign import day_exit_bounds
from maq_api.factory.spec import FORMATS, load

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = {"H1": "SF-XAU-H1-MOM-001.v0.5.yaml", "M15": "SF-XAU-M15-MOM-001.v0.4.yaml"}


@cache
def template(tf: str) -> dict[str, Any]:
    data = yaml.safe_load((ROOT / "config" / "strategies" / TEMPLATES[tf]).read_text())
    load(data)  # the bundled template itself is valid
    return dict(data)


@cache
def grammar(tf: str, style: str | None = None) -> gr.Grammar:
    bounds = day_exit_bounds(tf).model_dump(mode="json")
    return gr.build_grammar(template(tf), bounds, style=style)


def _digest(items: list[Any]) -> str:
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------- grammar
def test_the_grammar_is_built_from_the_allowed_values_and_its_hash_is_stable() -> None:
    g = grammar("H1")
    assert g.allowed["format"] == cands.ALLOWED_VALUES_FORMAT_V8
    assert set(g.catalog) == set(g.allowed["indicator_definitions"])
    assert (
        "ema50_h1" not in g.catalog and "ema50_h1" in grammar("M15").catalog
    )  # H1 has no H1 indicator
    assert g.numbers["oscillator"][0] == 20.0 and g.numbers["oscillator"][-1] == 80.0
    assert g.numbers["adx"] == (15.0, 20.0, 25.0, 30.0, 35.0, 40.0)
    assert g.numbers["zscore"][0] == -3.0 and g.numbers["zscore"][-1] == 3.0
    assert all(0.95 <= f <= 1.05 and f != 1.0 for f in g.bands["price"])
    assert all(0.5 <= f <= 2.0 and f != 1.0 for f in g.bands["volatility"])
    assert g.exits["stop_loss_atr"][0] == 0.5 and g.exits["stop_loss_atr"][-1] == 5.0
    assert max(g.exits["max_bars"]) == 24  # one H1 day
    assert set(g.archetypes) == set(gr.ARCHETYPES)
    sha = gr.grammar_sha256(g)
    assert sha == gr.grammar_sha256(
        gr.build_grammar(template("H1"), day_exit_bounds("H1").model_dump(mode="json"))
    )
    assert sha != gr.grammar_sha256(grammar("M15")) != gr.grammar_sha256(grammar("H1", "swing"))
    assert gr.describe(g)["format"] == gr.GRAMMAR_FORMAT
    swing = grammar("H1", "swing")
    assert swing.bounds["max_bars"] == [
        24,
        168,
    ]  # the style replaces max_bars, as the campaign does
    with pytest.raises(ValueError, match="does not cover"):
        gr.build_grammar(
            template("H1"), day_exit_bounds("H1").model_dump(mode="json"), style="scalping"
        )


def test_rng_for_is_a_stable_hash_seed() -> None:
    a, b = gr.rng_for("campaign", 7, "gen"), gr.rng_for("campaign", 7, "gen")
    assert [a.random() for _ in range(5)] == [b.random() for _ in range(5)]
    assert gr.rng_for("campaign", 7).random() != gr.rng_for("campaign", 8).random()


# --------------------------------------------------------------------------- sampling
def test_sampling_is_deterministic_for_equal_seeds() -> None:
    g = grammar("M15")
    one = [gr.sample(gr.rng_for("seed", 1), g) for _ in range(1)]
    rng_a, rng_b, rng_c = gr.rng_for("seed", 1), gr.rng_for("seed", 1), gr.rng_for("seed", 2)
    a = [gr.sample(rng_a, g) for _ in range(40)]
    b = [gr.sample(rng_b, g) for _ in range(40)]
    c = [gr.sample(rng_c, g) for _ in range(40)]
    assert a == b and a[0] == one[0]
    assert a != c


def test_sampling_is_identical_in_another_process_with_another_hash_seed() -> None:
    code = (
        "import json, sys, yaml, hashlib\n"
        "from maq_api.evolution import grammar as gr\n"
        "from maq_api.factory.campaign import day_exit_bounds\n"
        f"t = yaml.safe_load(open({str(ROOT / 'config' / 'strategies' / TEMPLATES['M15'])!r}).read())\n"
        "g = gr.build_grammar(t, day_exit_bounds('M15').model_dump(mode='json'))\n"
        "rng = gr.rng_for('proc', 3)\n"
        "items = [gr.sample(rng, g) for _ in range(30)]\n"
        "print(gr.grammar_sha256(g), hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest())\n"
    )
    env = {**os.environ, "PYTHONHASHSEED": "12345"}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    g = grammar("M15")
    rng = gr.rng_for("proc", 3)
    items = [gr.sample(rng, g) for _ in range(30)]
    assert out.stdout.split() == [gr.grammar_sha256(g), _digest(items)]


@pytest.mark.parametrize("tf", ["H1", "M15"])
def test_300_samples_validate_assemble_and_load(tf: str) -> None:
    g, tpl = grammar(tf), template(tf)
    rng = gr.rng_for("sf2-grammar", tf)
    keys: Counter[str] = Counter()
    formats: Counter[str] = Counter()
    one_sided = 0
    for i in range(300):
        cand = gr.sample(rng, g)
        assert gr.validate(cand, g) == []
        model = cands.AiCandidateV8.model_validate(cand)
        assert set(model.indicators) <= set(g.catalog)  # never a non-catalog indicator id
        assert len(model.indicators) <= g.max_indicators
        assert all(len(e.all) <= g.max_conditions for e in model.entries)
        assert (
            cand["filters"] == {}
            and cand["parameter_space"] is None
            and cand["explanation"] is None
        )
        assert cand["evidence_refs"] == [gr.EVIDENCE_REF]
        spec, problems = gr.to_spec(tpl, cand, g, strategy_id=f"SF-SF2-T{i}")
        assert problems == [] and spec is not None
        assert spec["format"] in FORMATS and spec["timeframe"] == tf
        assert load(spec).model_dump(mode="json", exclude_none=True) == spec  # the spec round-trips
        ident = gr.identity(spec)
        assert set(ident) == {"version_id", "fingerprint", "mechanism", "execution"}
        keys[ident["mechanism"]] += 1
        formats[spec["format"]] += 1
        one_sided += len(model.entries) == 1
    assert len(keys) >= 5
    assert formats["techi-strategy/3"] > 0 and formats["techi-strategy/1"] > 0
    assert (
        0 < one_sided < 90
    )  # both sides by default; one-sided only rarely (never forced long-only)


def test_the_archetypes_reach_trend_breakout_and_mean_reversion_mechanisms() -> None:
    g, tpl = grammar("H1"), template("H1")
    rng = gr.rng_for("families")
    triggers: set[str] = set()
    for family in (
        "trend_following",
        "breakout",
        "mean_reversion",
        "pullback",
        "momentum",
        "volatility_filtered",
    ):
        for i in range(25):
            cand = gr.sample(rng, g, family=family)
            assert cand["family"] == family
            spec, problems = gr.to_spec(tpl, cand, g, strategy_id=f"SF-FAM-{i}")
            assert spec is not None, problems
            triggers |= set(cands.mechanism_signature(spec)["core"])
    assert {"ma_cross", "di_cross"} & triggers  # trend
    assert {"breakout_level", "session_range_break"} <= triggers  # breakout
    assert {"band_fade", "oscillator"} <= triggers  # mean reversion
    assert "pullback_touch" in triggers
    with pytest.raises(ValueError, match="no grammar archetype"):
        gr.sample(rng, g, family="arbitrage")


def test_a_style_grammar_always_sets_a_time_limit_inside_the_style() -> None:
    g, tpl = grammar("H1", "swing"), template("H1")
    rng = gr.rng_for("swing")
    for i in range(60):
        cand = gr.sample(rng, g)
        assert 24 <= cand["exits"]["max_bars"] <= 168
        spec, problems = gr.to_spec(tpl, cand, g, strategy_id=f"SF-SW-{i}")
        assert spec is not None, problems


def test_validate_reports_problems_and_never_repairs() -> None:
    g = grammar("H1")
    good = gr.sample(gr.rng_for("broken"), g)
    broken = copy.deepcopy(good)
    broken["indicators"] = ["atr14", "made_up_indicator"]
    assert any("outside the research catalog" in p for p in gr.validate(broken, g))
    assert broken["indicators"] == ["atr14", "made_up_indicator"]  # untouched
    extra = {**copy.deepcopy(good), "operator": "point"}
    assert gr.validate(extra, g)  # a closed model: an extra key is refused
    bad_rsi = copy.deepcopy(good)
    bad_rsi["entries"][0]["all"] = [{"op": "gt", "left": "close", "right": 50.0}]
    assert any("fixed number" in p or "never compared" in p for p in gr.validate(bad_rsi, g))
    no_exit = copy.deepcopy(good)
    no_exit["exits"] = {
        "stop_loss_atr": 1.0,
        "take_profit_atr": None,
        "max_bars": None,
        "management": None,
    }
    assert any("take profit" in p for p in gr.validate(no_exit, g))
    wide = copy.deepcopy(good)
    wide["exits"]["stop_loss_atr"] = 9.0
    assert any("stop_loss_atr" in p for p in gr.validate(wide, g))
    too_many = copy.deepcopy(good)
    too_many["entries"][0]["all"] = [{"op": "gt", "left": "close", "right": n}
                                     for n in ("open", "ema20", "ema50", "ema200", "bb20_mid")]  # fmt: skip
    assert any("grammar:" in p for p in gr.validate(too_many, g))
    spec, problems = gr.to_spec(template("H1"), broken, g, strategy_id="SF-BROKEN-1")
    assert spec is None and problems
    style = grammar("H1", "swing")
    no_time = gr.sample(gr.rng_for("swing-broken"), style)
    no_time["exits"]["max_bars"] = None
    no_time["exits"]["take_profit_atr"] = 2.0
    assert any("needs exits.max_bars" in p for p in gr.validate(no_time, style))


def test_mirror_reflects_price_and_oscillator_conditions() -> None:
    g = grammar("M15")
    m = gr.mirror_condition
    assert m({"op": "gt", "left": "close", "right": "hh20"}, g) == {
        "op": "lt",
        "left": "close",
        "right": "ll20",
    }
    assert m({"op": "cross_above", "left": "plus_di14", "right": "minus_di14"}, g) == {
        "op": "cross_above", "left": "minus_di14", "right": "plus_di14"}  # fmt: skip
    assert m({"op": "lt", "left": "rsi14", "right": 30.0}, g)["right"] == 70.0
    assert m({"op": "gt", "left": "adx14", "right": 25.0}, g) == {
        "op": "gt",
        "left": "adx14",
        "right": 25.0,
    }
    assert m({"op": "between", "left": "rsi14", "low": 55.0, "high": 70.0}, g) == {
        "op": "between", "left": "rsi14", "low": 30.0, "high": 45.0}  # fmt: skip
    assert m({"op": "lt", "left": "zscore20", "right": -2.0}, g) == {
        "op": "gt",
        "left": "zscore20",
        "right": 2.0,
    }
    band = m({"op": "gt", "left": "close", "right": {"factor": 1.02, "of": "ema50"}}, g)
    assert band == {"op": "lt", "left": "close", "right": {"factor": 0.98, "of": "ema50"}}
    vol = {"op": "lt", "left": "atr14", "right": {"factor": 0.8, "of": "atr14_sma50"}}
    assert m(vol, g) == vol


# --------------------------------------------------------------------------- operators
@pytest.mark.parametrize("tf", ["H1", "M15"])
def test_mutation_and_crossover_return_only_valid_assemblable_candidates(tf: str) -> None:
    g, tpl = grammar(tf), template(tf)
    rng = gr.rng_for("ops", tf)
    pop = [gr.sample(rng, g) for _ in range(40)]
    produced: Counter[str] = Counter()
    for i in range(500):
        parent = pop[rng.randrange(len(pop))]
        name, child = ops.mutate_with_name(rng, parent, g)
        assert name in ops.OPERATORS
        if child is None:
            continue
        produced[name] += 1
        assert gr.validate(child, g) == [] and child != parent
        assert set(child) == set(parent)  # a pure candidate: no operator record inside it
        spec, problems = gr.to_spec(tpl, child, g, strategy_id=f"SF-MUT-{i}")
        assert spec is not None, (name, problems)
        pop.append(child)
    assert set(produced) == set(ops.OPERATORS)  # every operator is reachable and productive
    children = 0
    for i in range(200):
        a, b = rng.sample(pop, 2)
        child = ops.crossover(rng, a, b, g)
        if child is None:
            continue
        children += 1
        assert gr.validate(child, g) == [] and child not in (a, b)
        spec, problems = gr.to_spec(tpl, child, g, strategy_id=f"SF-CX-{i}")
        assert spec is not None, problems
    assert children >= 50
    assert gr.validate(ops.immigrant(rng, g), g) == []


def test_operators_are_deterministic() -> None:
    g = grammar("M15")
    pop = [gr.sample(gr.rng_for("det-pop", i), g) for i in range(12)]

    def run(seed: str) -> list[Any]:
        rng = gr.rng_for(seed)
        out: list[Any] = []
        for i in range(60):
            out.append(ops.mutate_with_name(rng, pop[i % len(pop)], g))
            out.append(
                ops.crossover_with_name(rng, pop[i % len(pop)], pop[(i * 5 + 1) % len(pop)], g)
            )
        return out

    assert run("det") == run("det")
    assert run("det") != run("other")


def test_an_invalid_parent_is_never_varied() -> None:
    g = grammar("H1")
    good = gr.sample(gr.rng_for("inv"), g)
    broken = copy.deepcopy(good)
    broken["exits"]["stop_loss_atr"] = 50.0
    rng = gr.rng_for("inv-ops")
    for _ in range(30):
        assert ops.mutate(rng, broken, g) is None
        assert ops.crossover(rng, broken, good, g) is None
        assert ops.crossover(rng, good, broken, g) is None


def test_specific_operators_change_the_structure_as_named() -> None:
    g = grammar("H1")
    rng = gr.rng_for("named")
    pop = [gr.sample(rng, g) for _ in range(30)]
    seen: dict[str, int] = Counter()
    for _ in range(600):
        parent = pop[rng.randrange(len(pop))]
        name, child = ops.mutate_with_name(rng, parent, g)
        if child is None:
            continue
        before = sum(len(e["all"]) for e in parent["entries"])
        after = sum(len(e["all"]) for e in child["entries"])
        if name == "add_condition":
            assert after == before + 1
        elif name == "remove_condition":
            assert after == before - 1
        elif name == "exit_style":
            assert gr.exit_style_of(child["exits"]) != gr.exit_style_of(parent["exits"])
        elif name == "time_window":
            assert child["time_windows"] != parent["time_windows"]
        elif name in ("point", "operand_swap", "op_flip"):
            assert [e["side"] for e in child["entries"]] == [e["side"] for e in parent["entries"]]
        seen[name] += 1
    assert all(
        seen[n] > 0 for n in ("add_condition", "remove_condition", "exit_style", "time_window")
    )
