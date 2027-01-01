"""Market Intelligence P1 (causal regime engine, techi-strategy/4), P2 (external point-in-time alignment) and the
versioned selection policy: offline, deterministic, synthetic fixtures only (no data, no network, no AI)."""

from __future__ import annotations

import copy
import random
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from maq_api.evolution import classify
from maq_api.evolution import controller as ctl
from maq_api.evolution import grammar as gr
from maq_api.evolution import operators as ops
from maq_api.evolution import selection as sel
from maq_api.factory import candidates as cands
from maq_api.factory import indicators_regime as R
from maq_api.factory.campaign import day_exit_bounds
from maq_api.factory.spec import load
from maq_api.features import external as ext
from maq_api.features import registry
from maq_api.research import native_interpreter

ROOT = Path(__file__).resolve().parents[3]


def _bars(n: int = 1400, seed: int = 3) -> tuple[list[datetime], dict[str, list[float]]]:
    rng = random.Random(seed)
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    times = [t0 + timedelta(hours=i) for i in range(n)]
    c = [2000.0]
    for i in range(1, n):
        c.append(c[-1] + rng.gauss(0.08 if (i // 250) % 2 == 0 else -0.08, 1.5))
    o = [c[0], *c[:-1]]
    h = [max(a, b) + abs(rng.gauss(0, 0.5)) for a, b in zip(o, c, strict=True)]
    lo = [min(a, b) - abs(rng.gauss(0, 0.5)) for a, b in zip(o, c, strict=True)]
    return times, {"open": o, "high": h, "low": lo, "close": c}


# --------------------------------------------------------------------------- P1: causal features
@pytest.mark.parametrize("feature", R.FEATURES)
def test_regime_values_never_change_when_future_bars_change(feature: str) -> None:
    times, p = _bars()
    full = R.series(feature, times, p)
    cut = 1000
    perturbed = {k: v[:cut] + [x * 1.07 + 13 for x in v[cut:]] for k, v in p.items()}
    assert R.series(feature, times, perturbed)[:cut] == full[:cut]  # no look-ahead
    assert R.series(feature, times[:cut], {k: v[:cut] for k, v in p.items()}) == full[:cut]


def test_warmup_is_explicit_and_fail_closed() -> None:
    times, p = _bars()
    assert R.WARMUP_BARS == 780
    for f in R.FEATURES:
        assert all(v is None for v in R.series(f, times, p)[: R.WARMUP_BARS])
    short = R.series("trend_up", times[:700], {k: v[:700] for k, v in p.items()})
    assert all(v is None for v in short)  # not enough history: undefined, never guessed


def test_live_window_parity_after_warmup() -> None:
    times, p = _bars()
    k = 300  # a live window that starts later than the historical one
    for f in ("vol_pct", "efficiency", "trend_up", "vol_high", "ema_slope_atr"):
        full = R.series(f, times, p)
        live = R.series(f, times[k:], {a: b[k:] for a, b in p.items()})
        pairs = [(x, y) for x, y in zip(full[k + R.WARMUP_BARS:], live[R.WARMUP_BARS:], strict=True)]
        assert pairs and all(x is not None and y is not None and abs(x - y) < 1e-6 for x, y in pairs), f


def test_transition_onset_is_a_subset_of_the_state() -> None:
    times, p = _bars()
    state = R.series("trend_up", times, p)
    onset = R.series("trend_up", times, p, within=24)
    assert any(v == 1.0 for v in onset)
    assert all(o != 1.0 or s == 1.0 for o, s in zip(onset, state, strict=True))
    with pytest.raises(ValueError):
        R.series("vol_pct", times, p, within=5)  # within applies to a state flag only


# --------------------------------------------------------------------------- P1: specification /4
@cache
def _template() -> dict[str, Any]:
    return dict(yaml.safe_load((ROOT / "config" / "strategies" / "SF-XAU-H1-MOM-001.v0.5.yaml").read_text()))


def _spec_v4(fmt: str = "techi-strategy/4", cond_value: float = 1.0) -> dict[str, Any]:
    d = copy.deepcopy(_template())
    d["format"] = fmt
    d["indicators"]["rg_trend_up"] = dict(cands.REGIME_INDICATORS_V4["rg_trend_up"])
    d["entries"] = [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"},
                                            {"op": "ge", "left": "rg_trend_up", "right": cond_value}]}]  # fmt: skip
    d["exits"] = {**d["exits"], "max_bars": 24}
    return d


def test_regime_needs_format_4_and_validates_its_shape() -> None:
    spec = load(_spec_v4())
    assert spec.format == "techi-strategy/4" and spec.feature_sets() == ["techi-features-regime/1"]
    assert spec.v4_features() == ["indicators.rg_trend_up: feature", "indicators.rg_trend_up: kind regime"]
    with pytest.raises(ValueError, match="techi-strategy/4"):
        load(_spec_v4("techi-strategy/3"))
    with pytest.raises(ValueError):
        load(_spec_v4(cond_value=2.0))  # a flag is compared only with 0..1
    bad = _spec_v4()
    bad["indicators"]["ema20"]["feature"] = "trend_up"
    with pytest.raises(ValueError, match="feature and within belong to the regime kind"):
        load(bad)


def test_historical_formats_load_unchanged() -> None:
    tpl = _template()
    assert load(copy.deepcopy(tpl)).canonical() == load(copy.deepcopy(tpl)).canonical()
    assert load(copy.deepcopy(tpl)).v4_features() == [] and load(copy.deepcopy(tpl)).feature_sets() == []


def test_native_interpreter_refuses_regime_specifications() -> None:
    gaps = native_interpreter.unsupported(_spec_v4())
    assert gaps and gaps[0]["code"] == "unsupported:format"
    assert native_interpreter.native_refusal(_spec_v4()) == "unsupported:format"


def test_engine_runs_a_regime_specification_and_never_signals_before_warmup() -> None:
    from research_engine import engine

    times, p = _bars()
    bars = [engine.Bar(time=t, open=o, high=h, low=lo, close=c, spread=0.2)
            for t, o, h, lo, c in zip(times, p["open"], p["high"], p["low"], p["close"], strict=True)]  # fmt: skip
    spec = load(_spec_v4())
    engine.check_supported(spec)
    values, ready = engine.compute_indicators(spec, bars)
    assert ready >= R.WARMUP_BARS
    assert values["rg_trend_up"][: R.WARMUP_BARS] == [None] * R.WARMUP_BARS


# --------------------------------------------------------------------------- P1: grammar, operators, classifier
@cache
def _grammars() -> tuple[gr.Grammar, gr.Grammar]:
    bounds = day_exit_bounds("H1").model_dump(mode="json")
    return gr.build_grammar(_template(), bounds), gr.build_grammar(_template(), bounds, regimes=True)


def test_the_regime_extension_leaves_every_earlier_grammar_unchanged() -> None:
    plain, reg = _grammars()
    assert "extensions" not in gr.describe(plain) and "rg_trend_up" not in plain.catalog
    assert set(cands.REGIME_INDICATORS_V4) <= set(reg.catalog) and reg.extensions == ("regimes",)
    assert gr.grammar_sha256(plain) != gr.grammar_sha256(reg)
    a, b = random.Random(7), random.Random(7)
    assert [gr.random_condition(a, plain) for _ in range(50)] == [gr.random_condition(b, plain) for _ in range(50)]


def test_regime_candidates_are_valid_v4_specifications_and_mirror_correctly() -> None:
    _, g = _grammars()
    rng = random.Random(11)
    with_regime = 0
    for i in range(60):
        cand = gr.sample(rng, g)
        assert gr.validate(cand, g) == []
        uses = [c for e in cand["entries"] for c in e["all"] if str(c["left"]).startswith("rg_")]
        if uses:
            with_regime += 1
            spec, problems = gr.to_spec(_template(), cand, g, strategy_id=f"SF-MI-T{i}")
            assert problems == [] and spec is not None and spec["format"] == "techi-strategy/4"
            assert native_interpreter.native_refusal(spec) == "unsupported:format"
            cls = classify.classify(cand, g)
            assert any(c.startswith("regime:") for c in cls["contexts"])
            assert cls["primary"] != classify.UNCLASSIFIED or not cls["triggers"]  # a regime is never the trigger
    assert with_regime > 20
    assert gr.mirror_condition({"op": "ge", "left": "rg_trend_up", "right": 1.0}, g)["left"] == "rg_trend_down"
    assert gr.mirror_condition({"op": "ge", "left": "rg_vol_high", "right": 1.0}, g) == \
        {"op": "ge", "left": "rg_vol_high", "right": 1.0}  # fmt: skip


def test_mutation_and_crossover_keep_regime_offspring_valid() -> None:
    _, g = _grammars()
    rng = random.Random(5)
    pool = [gr.sample(rng, g) for _ in range(20)]
    made = 0
    for i in range(80):
        child = ops.mutate(rng, pool[i % 20], g) if i % 2 else ops.crossover(rng, pool[i % 20], pool[(i + 7) % 20], g)
        if child is not None:
            made += 1
            assert gr.validate(child, g) == []
    assert made > 40


# --------------------------------------------------------------------------- campaign configuration
def _gen(**extra: Any) -> dict[str, Any]:
    return {"research_mode": "local", "templates": ["t"], "evolution": {
        "fitness": "techi-sf2-fitness/2", "research_schema": ctl.RESEARCH_SCHEMA_V22, **extra}}


def test_information_levels_and_selection_policy_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctl, "released", lambda: True)
    base = ctl.validate_config(_gen())
    assert base is not None and "information" not in base and "selection_policy" not in base
    cfg = ctl.validate_config(_gen(information="price_regimes", selection_policy="techi-sf22-selection/2"))
    assert cfg is not None and cfg["information"] == "price_regimes"
    assert cfg["feature_sets"] == ["techi-features-regime/1"] and cfg["selection_policy"] == "techi-sf22-selection/2"
    assert "information" not in (ctl.validate_config(_gen(information="price_only")) or {})
    # v03.19.2: the external level passes the configuration (code-level acceptance); its availability depends on the
    # research store and is refused at creation / initialisation without a staged accepted feature file
    assert (ctl.validate_config(_gen(information="price_regimes_external")) or {})["information"] == "price_regimes_external"
    assert registry.creation_problem({"generation": {"evolution": {"information": "price_regimes_external"}}}, {})
    with pytest.raises(ctl.EvolutionRefused):
        ctl.validate_config(_gen(information="macro"))
    with pytest.raises(ctl.EvolutionRefused, match="research_schema"):
        ctl.validate_config({"research_mode": "local", "templates": ["t"],
                             "evolution": {"information": "price_regimes"}})  # fmt: skip


def test_learning_cohorts_separate_information_levels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctl, "released", lambda: True)
    plain = {"config": ctl.validate_config(_gen())}
    regime = {"config": ctl.validate_config(_gen(information="price_regimes"))}
    a, b = ctl.learning_cohort(plain, {}), ctl.learning_cohort(regime, {})
    assert "information" not in a and b["information"] == "price_regimes" and a != b


# --------------------------------------------------------------------------- selection policy /2
def _member(i: int, edge: float, pars: float) -> dict[str, Any]:
    return {"id": f"m{i:02d}", "niche": f"n{i}", "feasible": True, "objectives": {
        "edge": edge, "period_edge": edge / 2, "expectancy_r": edge / 10, "neg_drawdown": -100.0, "parsimony": pars}}


def test_selection_v1_is_unchanged_and_v2_uses_parsimony_as_secondary() -> None:
    members = [_member(i, 1.0 + (i % 5) * 0.1, -float(i % 7 + 3)) for i in range(30)]
    v1 = sel.rank(members, sel.OBJECTIVE_KEYS if False else ctl.fit.OBJECTIVE_KEYS_V2, robust=2)
    assert all("secondary" not in m for m in v1)
    keys2 = tuple(k for k in ctl.fit.OBJECTIVE_KEYS_V2 if k != "parsimony")
    v2 = sel.rank(members, keys2, robust=2, secondary="parsimony")
    assert v2 == sel.rank(list(reversed(members)), keys2, robust=2, secondary="parsimony")  # deterministic
    # identical edges: the simpler member wins the tie (parsimony is never discarded, only demoted)
    twins = [_member(1, 2.0, -12.0), _member(2, 2.0, -4.0)]
    order = [m["id"] for m in sel.rank(twins, keys2, robust=2, secondary="parsimony")]
    assert order == ["m02", "m01"]
    assert len(sel.select_survivors(members, 10, keys=keys2, robust=2, secondary="parsimony")) == 10


# --------------------------------------------------------------------------- P2: point-in-time alignment
def test_daily_values_are_known_only_after_publication() -> None:
    fri = date(2024, 3, 1)  # a Friday: published Monday (23:00 UTC, the ALFRED-verified next-business-day rule)
    none = frozenset[date]()
    assert ext.available_at("next_business_day_23utc", fri, holidays=none) == datetime(2024, 3, 4, 23, 0, tzinfo=UTC)
    assert ext.available_at("next_business_day_23utc", date(2024, 3, 4),
                            holidays=frozenset({date(2024, 3, 5)})) == datetime(2024, 3, 6, 23, tzinfo=UTC)  # fmt: skip
    # DST-aware close + 1 h: 22:15 UTC in winter, 21:15 UTC in summer
    assert ext.available_at("same_day_close_plus_1h", date(2024, 1, 10)).hour == 22
    assert ext.available_at("same_day_close_plus_1h", date(2024, 7, 10)).hour == 21
    obs = ext.observations("next_business_day_23utc", [(date(2024, 3, 1), 4.2), (date(2024, 3, 4), None),
                                                      (date(2024, 3, 5), 4.3)], holidays=none)  # fmt: skip
    decisions = [datetime(2024, 3, 4, 21, tzinfo=UTC), datetime(2024, 3, 4, 23, tzinfo=UTC),
                 datetime(2024, 3, 6, 23, tzinfo=UTC), datetime(2024, 3, 20, tzinfo=UTC)]  # fmt: skip
    assert ext.align(decisions, obs, staleness=timedelta(days=5)) == [None, 4.2, 4.3, None]  # stale -> None
    with pytest.raises(ValueError):
        ext.align([datetime(2024, 3, 4)], obs, staleness=timedelta(days=1))


def test_a_business_day_rule_without_holidays_is_refused() -> None:
    july3 = date(2024, 7, 3)  # published on 5 July: nothing is published on the 4th
    with pytest.raises(ValueError, match="holidays"):
        ext.available_at("next_business_day_23utc", july3)
    with pytest.raises(ValueError, match="holidays"):
        ext.observations("next_business_day_23utc", [(july3, 1.0)])
    assert ext.available_at("next_business_day_23utc", july3, holidays=frozenset({date(2024, 7, 4)})).date() == date(2024, 7, 5)


def test_a_late_older_figure_never_replaces_a_newer_one() -> None:
    def at(day: int) -> datetime:
        return datetime(2024, 1, day, 23, tzinfo=UTC)

    newer, late = ext.Observation(date(2024, 1, 9), at(12), 100.0), ext.Observation(date(2024, 1, 2), at(15), -5.0)
    revised = ext.Observation(date(2024, 1, 9), at(17), 101.0)
    week = timedelta(days=7)
    for obs in ([newer, late, revised], [revised, late, newer]):  # the order given does not matter
        assert ext.align([at(11), at(13), at(16), at(18)], obs, staleness=week) == [None, 100.0, 100.0, 101.0]
    clash = ext.Observation(date(2024, 1, 9), at(12), 99.0)
    with pytest.raises(ValueError, match="one publication time"):
        ext.align([at(13)], [newer, clash], staleness=week)
    assert ext.align([at(13)], [newer, newer], staleness=week) == [100.0]  # the same figure twice is no conflict
    with pytest.raises(ValueError, match="given twice"):  # a revision under a rule would be known from the first publication
        ext.observations("same_day_close_plus_1h", [(date(2024, 1, 9), 1.0), (date(2024, 1, 9), 2.0)])
    assert ext.align([at(20)], [newer, late], staleness=week) == [None]  # the late figure does not renew the newer one


def test_manifest_is_deterministic_and_unaccepted_sources_stay_disabled() -> None:
    obs = ext.observations("next_business_day_23utc", [(date(2024, 3, 1), 4.2), (date(2024, 3, 5), 4.3)],
                           holidays=frozenset())
    at = datetime(2026, 12, 14, tzinfo=UTC)
    a = ext.manifest("fred_dgs10", obs, retrieved_at=at, origin="fixture")
    assert a == ext.manifest("fred_dgs10", obs, retrieved_at=at, origin="fixture") and a["rows"] == 2
    view = registry.market_intelligence_view()
    assert {o["id"]: o["available"] for o in registry.market_intelligence_view({})["options"]} == {
        "price_only": True, "price_regimes": True, "price_regimes_external": False}  # nothing staged
    assert {e["id"] for e in view["feature_sets"] if e["status"] == "available"} == {
        "techi-features-regime/1", "techi-features-external/broker_crossasset"}  # FRED, VIX, events stay disabled
    assert ext.staleness_problem(None, at, timedelta(days=1)) is not None


# --------------------------------------------------------------------------- P0 integration: one synthetic run
def test_one_synthetic_run_carries_non_gating_fold_and_regime_diagnostics() -> None:
    from types import SimpleNamespace as NS

    from research_engine import engine, protocol, runner

    times, p = _bars(2600, seed=9)
    bars = [engine.Bar(time=t, open=o, high=h, low=lo, close=c, spread=0.2)
            for t, o, h, lo, c in zip(times, p["open"], p["high"], p["low"], p["close"], strict=True)]  # fmt: skip
    contract = engine.Contract(0.01, 1, 0.01, 0.01, 0.01, 100)
    costs = engine.Costs()
    out = {}
    def simple(d: dict[str, Any]) -> dict[str, Any]:
        d = copy.deepcopy(d)
        d.pop("filters", None)  # synthetic bars have no broker session clock or spread statistics
        if d.get("format") != "techi-strategy/4":
            d["entries"] = [{"side": "buy", "all": [{"op": "gt", "left": "ema20", "right": "ema50"}]},
                            {"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}]}]  # fmt: skip
        return d

    for name, spec_json in (("price", simple(_template())), ("regime", simple(_spec_v4()))):
        spec = load(spec_json)
        result = engine.run(spec, bars, contract, costs, start=800)
        nets = protocol.benchmark(bars, result, contract, costs, start=800, end=len(bars))
        diag = runner.development_diagnostics(bars, result, contract, spec, start=800,
                                              window=NS(start=times[800], end=times[-1] + timedelta(hours=1)),
                                              benchmark_nets=nets)  # fmt: skip
        assert diag["gating"] is False and diag["folds"]["format"] == "techi-dev-folds/1"
        assert len(diag["folds"]["blocks"]) == 4
        closed = [t for t in result.trades if t.exit_index is not None]
        counts = diag["folds"]["counts"]
        assert counts["total"] == len(closed)
        assert counts["kept"] + counts["purged"] + counts["embargoed"] + counts["outside"] + counts["open"] == len(closed)
        if closed:
            assert diag["trades"]["benchmark"]["empirical"] is True
            assert set(diag["trades"]["regimes"]) >= {"trend_state", "volatility_state"} or "reason" in diag["trades"]["regimes"]
        out[name] = len(closed)
    assert out["price"] > 0
