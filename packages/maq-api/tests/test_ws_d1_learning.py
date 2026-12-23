"""WS-D1 learning engine part 1: diagnostic lessons, mechanism memory and lesson retrieval (synthetic fixtures only).

The fixtures reproduce the rc-0030..rc-0034 review: a 29-trade child of a 115-trade parent (no statistical lesson, but
``insufficient_sample`` + ``excessive_filtering`` diagnostics), long-only versions (``directional_concentration``) and
the mechanism ``breakout_level+candle_structure|target`` tried five times in four campaigns (repeated, with diversity
guidance that never blacklists). Existing ``techi-dev-lesson/1`` kinds, ids, ``POLICY`` and ``POLICY_SHA256`` are
pinned byte for byte.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
from typing import Any

import pytest

from maq_api.research import (
    dev_lessons,
    firewall,
    lesson_retrieval,
    mechanism_memory,
    qualification,
)

IS_WINDOW = ("2024-03-06T00:00:00+00:00", "2024-03-12T00:00:00+00:00")  # Wed..Mon: 4 weekdays


def _record(**change: Any) -> dict[str, Any]:
    base = {"evidence_id": "e" * 64, "strategy_version": "a" * 64, "dataset_sha256": "d" * 64,
            "source": "docker_engine", "window_start": IS_WINDOW[0], "window_end": IS_WINDOW[1],
            "instrument": "XAUUSD", "timeframe": "M15",
            "data_authorization": "authorized_dev", "engineering_verdict": "PASS", "learning_eligible": True}  # fmt: skip
    return {**base, **change}


def _grp(k: int, n: float) -> dict[str, Any]:
    return {"trades": k, "net": n, "expectancy": round(n / k, 6), "win_rate": 0.4, "mean_r": None}


def _diag(
    trades: int = 120, gross: float = -50.0, net: float = -90.0, **extra: Any
) -> dict[str, Any]:
    """The existing test_research_dev_lessons fixture (synthetic), with optional overrides."""
    body = {"diagnostics_id": "f" * 64, "limitations": ["costs_in_fill_prices"],
            "summary": {"trades": trades, "gross": gross, "net": net, "expectancy": net / trades if trades else None,
                        "win_rate": 0.4, "payoff_ratio": 1.2, "profit_factor": 0.8},
            "r": {"mean_win_r": 0.9, "mean_loss_r": 1.1}, "excursions": None,
            "sides": {"buy": _grp(80, 30.0), "sell": _grp(40, -120.0)},
            "exits": {"stop": _grp(60, -300.0), "target": _grp(40, 250.0), "time": _grp(20, -40.0)},
            "sessions": {"london": _grp(50, 20.0), "asia": _grp(40, -100.0), "new_york": _grp(30, -10.0)},
            "months": {"2024-03": _grp(60, -40.0), "2024-04": _grp(60, -50.0)}}  # fmt: skip
    body.update(extra)
    return body


def _spec(*, sides: tuple[str, ...] = ("buy",), trigger: str = "breakout", target: bool = True,
          context: bool = False) -> dict[str, Any]:  # fmt: skip
    """A synthetic techi-strategy spec; ``breakout`` + candle = ``breakout_level+candle_structure``."""
    conds: list[dict[str, Any]] = []
    if trigger == "breakout":
        conds += [
            {"left": "close", "op": "gt", "right": "hh20"},
            {"left": "close", "op": "gt", "right": "open"},
        ]
    elif trigger == "oscillator":
        conds += [{"left": "rsi14", "op": "lt", "right": 30}]
    if context:
        conds.append({"left": "ema50", "op": "gt", "right": "ema200"})
    indicators = {"hh20": {"kind": "highest"}, "atr14": {"kind": "atr"}}
    if trigger == "oscillator":
        indicators = {"rsi14": {"kind": "rsi"}, "atr14": {"kind": "atr"}}
    exits: dict[str, Any] = {"stop_loss_atr": 1.5, "max_bars": 24}
    if target:
        exits["take_profit_atr"] = 2.0
    return {
        "indicators": indicators,
        "entries": [{"side": s, "all": conds} for s in sides],
        "exits": exits,
    }


# ---------------------------------------------------------------------------- byte identity of the statistical tier
def test_existing_policy_kinds_and_lesson_bytes_are_unchanged() -> None:
    assert dev_lessons.FORMAT == "techi-dev-lesson/1" and dev_lessons.TIER == "D"
    assert (
        dev_lessons.POLICY_V2_SHA256
        == "5dee67eb09a50663b145757eb212906be6a0e461999a2091c4a080ac09decf30"
    )
    assert dev_lessons.POLICY_SHA256 != dev_lessons.POLICY_V2_SHA256  # policy 3 is its own version
    assert dev_lessons.KINDS == (
        "negative_execution_adjusted_gross", "negative_after_commission", "negative_expectancy_before_costs",
        "negative_expectancy_after_costs", "cost_sensitivity", "entry_diagnostics", "exit_diagnostics",
        "stop_take_profit", "session_performance", "month_performance", "random_entry_comparison",
        "market_adjusted_result")  # fmt: skip
    rec = {k: v for k, v in _record().items() if k not in ("instrument", "timeframe")}
    diag = dict(_diag().items())
    built = dev_lessons.build(rec, diag, random_median_net=-20.0,
                              stress={"scenario": "combined_stress", "net": -140.0}, version=2)  # fmt: skip
    digest = hashlib.sha256(json.dumps(built, sort_keys=True).encode()).hexdigest()
    assert digest == "326fc9ca5b8f1ff5aad91b2c27ce0452c0ed84b9c39a08b3d2f3c38343264a46"
    # the existing projection never selects a diagnostic lesson: every earlier generator payload keeps its bytes
    diagnostic = dev_lessons.build_diagnostic(
        _record(trades=29), _diag(trades=29, net=-5.0), parent_trades=115
    )
    assert diagnostic and dev_lessons.project(diagnostic) == []
    assert dev_lessons.project_diagnostic(built) == []


def test_diagnostic_policy_is_frozen_and_reads_the_existing_values() -> None:
    p = dev_lessons.DIAGNOSTIC_POLICY
    assert p["development_sample_trades"] == qualification.G5_MIN_TRADES == 100
    assert p["learning_minimum_trades"] == dev_lessons.POLICY["min_trades"] == 30
    assert (
        p["spans"] == dev_lessons.POLICY["spans"]
        and p["authorization"] == dev_lessons.POLICY["authorization"]
    )
    assert dev_lessons.DIAGNOSTIC_POLICY_SHA256 == (
        "d4c7d388bbef153abc4b7be31f0efdacf503fdab893d112999b789602dc8c5b8"
    )
    assert set(dev_lessons.DIAGNOSTIC_KINDS) == set(dev_lessons.DIAGNOSTIC_OBSERVATIONS)
    assert set(dev_lessons.DIAGNOSTIC_KINDS) == set(dev_lessons.DIAGNOSTIC_DIRECTIONS)
    assert not set(dev_lessons.DIAGNOSTIC_KINDS) & set(dev_lessons.KINDS)
    for text in dev_lessons.DIAGNOSTIC_OBSERVATIONS.values():
        assert not {"G5", "gate", "fail", "verdict", "DSR", "validation"} & set(text.split())


# ---------------------------------------------------------------------------- the observed situation
def _child_29() -> list[dict[str, Any]]:
    diag = _diag(trades=29, gross=12.0, net=-6.0, sides={"buy": _grp(29, -6.0)})
    return dev_lessons.build_diagnostic(
        _record(strategy_version="c" * 64, trades=29), diag, campaign="rc-0031", parent_version="p" * 64,
        parent_trades=115, scope=dev_lessons.diagnostic_scope(_record(), _spec(), style="intraday",
                                                              cost_profile="cp-0001"))  # fmt: skip


def test_a_29_trade_child_of_a_115_trade_parent_gives_diagnostics_but_no_statistical_lesson() -> (
    None
):
    rec = _record(strategy_version="c" * 64, trades=29)
    assert (
        dev_lessons.build(rec, _diag(trades=29, gross=12.0, net=-6.0)) == []
    )  # POLICY min_trades 30 unchanged
    built = _child_29()
    kinds = {x["kind"] for x in built}
    assert {"insufficient_sample", "excessive_filtering", "directional_concentration"} <= kinds
    sample = next(x for x in built if x["kind"] == "insufficient_sample")
    assert sample["facts"] == {"trades": 29, "development_sample_trades": 100, "learning_minimum_trades": 30,
                               "below_learning_minimum": True, "shortfall": 71}  # fmt: skip
    assert sample["tier"] == "diagnostic" and sample["format"] == "techi-dev-diagnostic/1"
    assert sample["confidence"] == {"basis": "trades", "trades": 29, "score": 0.29, "level": "low"}
    assert (
        sample["observation"] == "insufficient_sample"
        and sample["direction"] == "increase_trade_count"
    )
    filt = next(x for x in built if x["kind"] == "excessive_filtering")
    assert filt["facts"]["parent_trades"] == 115 and filt["facts"]["retained_share"] == round(
        29 / 115, 6
    )
    prov = sample["provenance"]
    assert prov["campaign"] == "rc-0031" and prov["parent_version"] == "p" * 64
    assert (
        prov["evidence_id"] == "e" * 64
        and prov["policy_sha256"] == dev_lessons.DIAGNOSTIC_POLICY_SHA256
    )
    scope = sample["scope"]
    assert (
        scope["mechanism"] == "breakout_level+candle_structure|target"
        and scope["sides"] == "long_only"
    )
    assert (
        scope["instrument"] == "XAUUSD"
        and scope["timeframe"] == "M15"
        and scope["dataset"] == "d" * 64
    )
    assert scope["style"] == "intraday" and scope["cost_profile"] == "cp-0001"
    # 30..99 trades: still insufficient for the development sample, above the learning minimum
    mid = dev_lessons.build_diagnostic(_record(), _diag(trades=60, net=-5.0))
    found = next(x for x in mid if x["kind"] == "insufficient_sample")
    assert (
        found["facts"]["below_learning_minimum"] is False
        and found["confidence"]["level"] == "medium"
    )
    assert not any(
        x["kind"] == "insufficient_sample" for x in dev_lessons.build_diagnostic(_record(), _diag())
    )


def test_a_long_only_version_gives_directional_concentration_by_trades_or_by_rules() -> None:
    by_trades = dev_lessons.build_diagnostic(_record(), _diag(sides={"long": _grp(120, -90.0)}))
    lesson = next(x for x in by_trades if x["kind"] == "directional_concentration")
    assert lesson["facts"]["dominant_side"] == "buy" and lesson["facts"]["share"] == 1.0
    assert lesson["facts"]["basis"] == "trades"
    scope = dev_lessons.diagnostic_scope(_record(), _spec(sides=("sell",)))
    by_rules = dev_lessons.build_diagnostic(_record(), _diag(sides={}), scope=scope)
    lesson = next(x for x in by_rules if x["kind"] == "directional_concentration")
    assert lesson["facts"]["dominant_side"] == "sell" and lesson["facts"]["basis"] == "rules"
    balanced = dev_lessons.build_diagnostic(
        _record(), _diag(sides={"buy": _grp(60, 1.0), "sell": _grp(60, 1.0)})
    )
    assert not any(x["kind"] == "directional_concentration" for x in balanced)
    # 80 / 120 = 0.667 < 0.8: the default fixture is not concentrated
    assert not any(
        x["kind"] == "directional_concentration"
        for x in dev_lessons.build_diagnostic(_record(), _diag())
    )


def test_zero_trades_without_a_diagnostics_body() -> None:
    built = dev_lessons.build_diagnostic(_record(trades=0), None)
    assert [x["kind"] for x in built] == ["zero_trades"]
    assert built[0]["confidence"]["score"] == 0.0 and built[0]["facts"] == {"trades": 0}


@pytest.mark.parametrize("change", [
    {"data_authorization": "synthetic"}, {"engineering_verdict": "FAIL"}, {"learning_eligible": False},
    {"window_start": "2019-02-04T00:00:00+00:00", "window_end": "2019-02-09T00:00:00+00:00"},  # reserved D
    {"window_start": "2022-03-01T00:00:00+00:00", "window_end": "2022-03-08T00:00:00+00:00"},
    {"window_start": "2025-10-01T00:00:00+00:00", "window_end": "2025-10-08T00:00:00+00:00"},
    {"window_start": "2026-08-10T00:00:00+00:00", "window_end": "2026-08-12T00:00:00+00:00"},  # hold-out
])  # fmt: skip
def test_non_development_records_never_give_a_diagnostic(change: dict[str, Any]) -> None:
    assert dev_lessons.diagnostic_eligibility(_record(**change))["eligible"] is False
    assert (
        dev_lessons.build_diagnostic(_record(**change), _diag(trades=10), parent_trades=115) == []
    )


def test_every_other_diagnostic_kind() -> None:
    diag = _diag(
        trades=200, gross=300.0, net=100.0, sides={"buy": _grp(100, 50.0), "sell": _grp(100, 50.0)}
    )
    diag["summary"].update({"max_drawdown": 250.0, "longest_losing_run": 9})
    built = dev_lessons.build_diagnostic(
        _record(), diag, random_median_net=150.0, random_p95_net=400.0,
        improvement={"improved": False, "parent": {"stress_net": 80.0, "net_above_random_median": 5.0},
                     "child": {"stress_net": 60.0, "net_above_random_median": -50.0}},
        stress={"combined_stress": {"net": -10.0}, "swap_stress": {"net": 40.0}, "unknown": {"net": -999.0}},
        regimes={"trend": {"trades": 120, "net": 140.0}, "range": {"trades": 80, "net": -40.0}})  # fmt: skip
    by = {x["kind"]: x for x in built}
    assert set(by) == {"excessive_trade_frequency", "benchmark_underperformance", "failed_structural_improvement",
                       "spread_sensitivity", "swap_sensitivity", "drawdown", "regime_dependency"}  # fmt: skip
    assert by["excessive_trade_frequency"]["facts"]["weekdays"] == 4
    assert by["excessive_trade_frequency"]["facts"]["trades_per_weekday"] == 50.0
    bench = by["benchmark_underperformance"]
    assert bench["facts"]["net_above_random_median"] == -50.0
    assert bench["operator"] == {"random_p95_net": 400.0, "above_random_p95": False}
    assert by["spread_sensitivity"]["facts"]["scenario"] == "combined_stress"
    assert by["spread_sensitivity"]["facts"]["turns_non_positive"] is True
    assert by["swap_sensitivity"]["facts"]["relative_change"] == -0.6
    assert by["drawdown"]["facts"]["drawdown_to_net"] == 2.5
    assert by["regime_dependency"]["facts"]["best_regime"] == "trend"
    assert by["regime_dependency"]["facts"]["sign_differs"] is True
    assert by["failed_structural_improvement"]["facts"]["child_stress_net"] == 60.0
    # nothing to observe: no lesson (an improved child, a robust stress, a small drawdown, no regime split)
    quiet = dev_lessons.build_diagnostic(
        _record(window_end="2024-05-01T00:00:00+00:00"), {**diag, "summary": {**diag["summary"], "max_drawdown": 20}},
        random_median_net=50.0, improvement={"improved": True}, stress={"spread_x2": {"net": 90.0}},
        regimes={"trend": {"trades": 100, "net": 60.0}, "range": {"trades": 100, "net": 40.0}})  # fmt: skip
    assert quiet == []


def test_lesson_ids_are_deterministic_and_name_the_bytes() -> None:
    a, b = _child_29(), _child_29()
    assert [x["lesson_id"] for x in a] == [x["lesson_id"] for x in b]
    for x in a:
        body = {k: v for k, v in x.items() if k != "lesson_id"}
        assert (
            x["lesson_id"]
            == hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        )


def test_the_generator_facing_projection_passes_the_firewall_and_drops_operator_fields() -> None:
    diag = _diag(trades=29, gross=12.0, net=-6.0, sides={"buy": _grp(29, -6.0)})
    diag["summary"]["max_drawdown"] = 30.0
    built = dev_lessons.build_diagnostic(_record(trades=29), diag, parent_trades=115, random_median_net=5.0,
                                         random_p95_net=40.0, scope=dev_lessons.diagnostic_scope(_record(), _spec()))  # fmt: skip
    assert any("operator" in x for x in built)
    projected = dev_lessons.project_diagnostic(built)
    assert len(projected) == len(built)
    text = json.dumps(projected)
    for forbidden in ("p95", "operator", "g2_pass", "gates", "verdict", "dsr", "n_raw", "holdout", "validation",
                      "G5"):  # fmt: skip
        assert forbidden not in text
    assert all(set(x) <= set(dev_lessons.DIAGNOSTIC_PROJECTED) for x in projected)
    for x in projected:  # the id names the generator-facing body (the operator part is outside it)
        body = {k: v for k, v in x.items() if k != "lesson_id"}
        assert (
            x["lesson_id"] == hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        )
    assert (
        firewall.check({"diagnostic_lessons": projected}, "generator")["generator_facing"] is True
    )
    # fail closed: a quarantined or unknown item is dropped
    bad = [
        {**built[0], "generator_visible": False},
        {**built[0], "kind": "gate_failure"},
        {**built[0], "tier": "D"},
    ]
    assert dev_lessons.project_diagnostic(bad) == []
    # the full (operator) lesson is not generator-facing material
    assert dev_lessons.learning_tier(built[0]) == "diagnostic"


# ---------------------------------------------------------------------------- mechanism memory
def _obs(
    version: str, campaign: str, *, spec: dict[str, Any] | None = None, **change: Any
) -> dict[str, Any]:
    base = {"version": version, "campaign": campaign, "span_class": "D", "spec": spec or _spec(),
            "dataset": "d" * 64, "timeframe": "M15", "style": "intraday", "trades": 60, "gross": -20.0,
            "net": -60.0, "stress_net": -90.0, "random_median_net": -30.0}  # fmt: skip
    return {**base, **change}


def _five_in_four() -> list[dict[str, Any]]:
    return [_obs("v1", "rc-0030"), _obs("v2", "rc-0031", trades=29), _obs("v3", "rc-0032"),
            _obs("v4", "rc-0032", spec=_spec(context=True)), _obs("v5", "rc-0034", trades=115),
            _obs("v6", "rc-0033", spec=_spec(trigger="oscillator", target=False), net=20.0, stress_net=5.0)]  # fmt: skip


def test_identity_reuses_the_candidates_signature() -> None:
    from maq_api.factory import candidates

    ident = mechanism_memory.identity(_spec())
    sig = candidates.mechanism_signature(_spec())
    assert ident["key"] == "breakout_level+candle_structure|target" == sig["key"]
    assert ident["signature"] == sig["signature"] and ident["sides"] == "long_only"
    assert ident["indicators"] == ["atr14", "hh20"]


def test_structural_similarity_is_a_weighted_jaccard() -> None:
    a = mechanism_memory.identity(_spec())
    assert mechanism_memory.similarity(a, a)["score"] == 1.0
    b = mechanism_memory.identity(_spec(context=True, sides=("buy", "sell")))
    sim = mechanism_memory.similarity(a, b)
    assert sim["components"]["trigger"] == 1.0 and sim["components"]["context"] == 0.0
    assert sim["components"]["sides"] == 0.0 and sim["score"] == pytest.approx(0.7)
    c = mechanism_memory.identity(_spec(trigger="oscillator", target=False))
    assert mechanism_memory.similarity(a, c)["score"] < 0.5


def test_the_same_mechanism_five_times_in_four_campaigns_is_repeated_with_diversity_guidance() -> (
    None
):
    memory = mechanism_memory.build(
        _five_in_four(), {"dataset": "d" * 64, "timeframe": "M15", "style": "intraday"}
    )
    assert memory["format"] == "techi-mechanism-memory/1" and memory["tries"] == 6
    rep = memory["repeated"]
    assert len(rep) == 1 and rep[0]["key"] == "breakout_level+candle_structure|target"
    assert rep[0]["tries"] == 5 and rep[0]["distinct_campaigns"] == 4
    mech = next(m for m in memory["mechanisms"] if m["key"] == rep[0]["key"])
    assert mech["variants"] == 2 and mech["trades"] == {"min": 29.0, "median": 60.0, "max": 115.0}
    assert mech["net"] == {"best": -60.0, "median": -60.0, "worst": -60.0}
    assert mech["failure_observations"]["non_positive_execution_adjusted_gross"] == 5
    assert mech["failure_observations"]["trades_below_development_sample"] == 4
    g = next(x for x in memory["guidance"] if x["key"] == rep[0]["key"])
    assert g["status"] == "repeated" and g["retry_allowed"] is True
    assert g["penalty"] == 0.75 and g["priority"] == 0.25  # capped: never a blacklist
    assert (
        g["inputs"]["tries_same_context"] == 5
        and g["inputs"]["effective_unsuccessful_tries"] == 5.0
    )
    other = next(x for x in memory["guidance"] if x["key"] != rep[0]["key"])
    assert other["penalty"] == 0.0 and other["status"] == "open"
    assert memory["guidance"][0]["key"] == other["key"]  # highest priority first
    # a different dataset: the same tries count partially, the untried context is named
    elsewhere = mechanism_memory.build(_five_in_four(), {"dataset": "x" * 64, "timeframe": "M15"})
    g2 = next(x for x in elsewhere["guidance"] if x["key"] == rep[0]["key"])
    assert g2["untried_contexts"] == ["dataset"] and g2["penalty"] == round(0.15 * 5 * 0.25, 6)
    assert g2["status"] == "deprioritized" and g2["priority"] > g["priority"]


def test_memory_is_deterministic_and_dedupes_reused_versions() -> None:
    obs = _five_in_four()
    shuffled = copy.deepcopy(obs)
    random.Random(7).shuffle(shuffled)
    a, b = mechanism_memory.build(obs), mechanism_memory.build(shuffled)
    assert a == b and a["memory_id"] == b["memory_id"]
    again = mechanism_memory.build(
        [*obs, _obs("v1", "rc-0035")]
    )  # a continuation reusing v1's evidence
    mech = next(m for m in again["mechanisms"] if m["tries"] == 5)
    assert "rc-0035" in mech["campaigns"] and again["tries"] == 6


def test_memory_excludes_non_development_inputs_fail_closed() -> None:
    memory = mechanism_memory.build([_obs("v1", "a", span_class="C"), _obs("v2", "a", generator_visible=False),
                                     _obs("", "a"), {**_obs("v3", "a"), "spec": None}, _obs("v4", "a")])  # fmt: skip
    assert memory["tries"] == 1
    assert memory["excluded"] == {"no_mechanism": 1, "no_version": 1, "not_development": 2}


def test_the_exploration_policy_is_configurable_but_never_a_blacklist() -> None:
    p = mechanism_memory.policy({"penalty_per_try": 0.3, "repeat_after": 2})
    assert p["penalty_per_try"] == 0.3 and p["max_penalty"] == 0.75
    for bad in ({"max_penalty": 1.0}, {"max_penalty": 2}, {"unknown": 1}, {"penalty_per_try": -1},
                {"other_context_weight": 1.5}, {"repeat_after": 0}, {"penalty_per_try": "x"}):  # fmt: skip
        with pytest.raises(mechanism_memory.MechanismMemoryError) as err:
            mechanism_memory.policy(bad)
        assert err.value.code == "exploration_policy_invalid"
    assert mechanism_memory.EXPLORATION_SHA256 == (
        "919372164c0da19234d8c539a0837978c944828f6874189f7e8a155b2b933261"
    )


def test_candidate_guidance_passes_the_penalty_of_similar_mechanisms() -> None:
    memory = mechanism_memory.build(_five_in_four(), {"dataset": "d" * 64})
    same = mechanism_memory.candidate_guidance(memory, mechanism_memory.identity(_spec()))
    assert same["penalty"] == 0.75 and same["retry_allowed"] is True and same["nearest"]
    # a side change is a variant of the same mechanism (D3): the same penalty
    sides = mechanism_memory.candidate_guidance(
        memory, mechanism_memory.identity(_spec(sides=("buy", "sell")))
    )
    assert sides["penalty"] == same["penalty"]
    # another exit style is another mechanism; structurally similar (0.9 >= 0.8): a partial penalty
    near = mechanism_memory.candidate_guidance(
        memory, mechanism_memory.identity(_spec(context=True, target=False))
    )
    assert (
        near["penalty"] == round(0.75 * 0.9, 6) and near["nearest"][0]["similarity"]["score"] == 0.9
    )
    new = mechanism_memory.candidate_guidance(
        memory, mechanism_memory.identity(_spec(trigger="none"))
    )
    assert new["penalty"] == 0.0 and new["priority"] == 1.0


def test_the_generator_view_passes_the_firewall() -> None:
    memory = mechanism_memory.build(_five_in_four(), {"dataset": "d" * 64})
    view = mechanism_memory.generator_view(memory)
    assert firewall.check({"memory": view}, "generator")["generator_facing"] is True
    assert view["mechanisms"][0]["tries"] == 5 and "versions" not in view["mechanisms"][0]
    text = json.dumps(view)
    for forbidden in ("p95", "verdict", "holdout", "validation", "benchmark"):
        assert forbidden not in text


# ---------------------------------------------------------------------------- lesson retrieval
def _statistical(version: str, *, side: str = "buy", trades: int = 120) -> list[dict[str, Any]]:
    sides = {"buy": _grp(80, 30.0), "sell": _grp(40, -120.0)}
    if side == "sell":
        sides = {"buy": _grp(80, -30.0), "sell": _grp(40, 120.0)}
    rec = _record(strategy_version=version, evidence_id=version[:1] * 64)

    def part(g: dict[str, Any]) -> dict[str, Any]:  # the whole result is the strategy's own
        own = {
            "net_without_market": g["net"],
            "net_without_market_per_trade": g["net"] / g["trades"],
        }
        return {
            **g,
            "gross": g["net"],
            "market_part": 0.0,
            "strategy_part": g["net"],
            "standard_error": 0.1,
            **own,
        }

    view = {"status": "available", "by_side": {k: part(g) for k, g in sides.items()}, "by_session": {},
            "whole": part(_grp(trades, -90.0)), "sides_carried_by_market": [], "benchmark": {"available": False}}  # fmt: skip
    return dev_lessons.project(
        dev_lessons.build(
            rec, _diag(trades=trades, sides=sides), random_median_net=-20.0, market=view
        )
    )


def _scopes() -> dict[str, dict[str, Any]]:
    base = dev_lessons.diagnostic_scope(_record(), _spec())
    return {"a" * 64: {**base, "sequence": 30}, "b" * 64: {**base, "sequence": 34},
            "o" * 64: {**base, "instrument": "EURUSD", "sequence": 34}}  # fmt: skip


def test_select_lessons_scores_scope_lineage_confidence_and_recency() -> None:
    parent = _statistical("a" * 64)
    sibling = _statistical("b" * 64, side="sell")
    foreign = _statistical("o" * 64)
    child = dev_lessons.project_diagnostic(_child_29())
    query = {"instrument": "XAUUSD", "timeframe": "M15", "mechanism": "breakout_level+candle_structure|target",
             "version": "a" * 64, "lineage": ["z" * 64]}  # fmt: skip
    selected, stats = lesson_retrieval.select_lessons([*foreign, *sibling, *child, *parent], query,
                                                      {"max_lessons": 40}, scopes=_scopes())  # fmt: skip
    assert stats["excluded"] == {"instrument_mismatch": len(foreign)}
    assert (
        stats["format"] == "techi-lesson-retrieval/1"
        and stats["policy_sha256"] == lesson_retrieval.POLICY_SHA256
    )
    # the parent's own lessons first (lineage self)
    own = {x["lesson_id"] for x in parent}
    assert {x["lesson_id"] for x in selected[: len(parent)]} == own
    score = stats["scores"][0]
    assert set(score["components"]) == {"scope", "confidence", "recency", "provenance"}
    assert (
        score["scope_components"]["lineage"] == 1.0
        and score["scope_components"]["mechanism"] == 1.0
    )
    assert stats["by_tier"]["diagnostic"] == len([x for x in selected if x["tier"] == "diagnostic"])
    # contradiction: the parent's "trade the buy side only" beats the sibling's "sell side only" for one mechanism
    assert stats["contradictions"]["dropped"] >= 1
    entry = [x for x in selected if x["kind"] == "entry_diagnostics"]
    assert [x["provenance"]["strategy_version"] for x in entry] == ["a" * 64]
    assert firewall.check({"lessons": selected}, "generator")["generator_facing"] is True


def test_select_lessons_dedupes_and_is_deterministic() -> None:
    parent = _statistical("a" * 64)
    child = dev_lessons.project_diagnostic(_child_29())
    twin = [
        {**x, "lesson_id": str(i) * 64} for i, x in enumerate(child)
    ]  # near-identical copies (same tier, kind, version)
    pool = [*parent, *parent, *child, *twin]
    query = {"instrument": "XAUUSD", "version": "a" * 64}
    selected, stats = lesson_retrieval.select_lessons(
        pool, query, {"max_lessons": 50}, scopes=_scopes()
    )
    assert stats["duplicates"]["exact"] >= len(parent)
    assert stats["duplicates"]["near"] >= len(child)
    assert len({x["lesson_id"] for x in selected}) == len(selected)
    shuffled = list(pool)
    random.Random(3).shuffle(shuffled)
    again, again_stats = lesson_retrieval.select_lessons(
        shuffled, query, {"max_lessons": 50}, scopes=_scopes()
    )
    assert again == selected and again_stats == stats


def test_select_lessons_respects_the_budget() -> None:
    pool = [*_statistical("a" * 64), *dev_lessons.project_diagnostic(_child_29())]
    query = {"instrument": "XAUUSD", "version": "a" * 64}
    selected, stats = lesson_retrieval.select_lessons(
        pool, query, {"max_lessons": 3}, scopes=_scopes()
    )
    assert len(selected) == 3 and stats["budget"]["skipped"]["max_lessons"] >= 1
    small, stats = lesson_retrieval.select_lessons(
        pool, query, {"max_bytes": 2500}, scopes=_scopes()
    )
    assert lesson_retrieval.size(small) <= 2500 and stats["budget"][
        "used_bytes"
    ] == lesson_retrieval.size(small)
    _tokens, stats = lesson_retrieval.select_lessons(
        pool, query, {"max_tokens": 600}, scopes=_scopes()
    )
    assert stats["budget"]["approx_tokens"] <= 600
    none_diag, stats = lesson_retrieval.select_lessons(
        pool, query, {"max_diagnostic": 0}, scopes=_scopes()
    )
    assert none_diag and all(x["tier"] == "D" for x in none_diag)
    _default, stats = lesson_retrieval.select_lessons(pool, query, None, scopes=_scopes())
    assert stats["budget"]["max_lessons"] == 30 and stats["budget"]["max_bytes"] == 20480
    with pytest.raises(lesson_retrieval.RetrievalError) as err:
        lesson_retrieval.select_lessons(pool, query, {"max_lesons": 3})
    assert err.value.code == "budget_invalid"


def test_select_lessons_excludes_non_learning_material_and_never_emits_operator_fields() -> None:
    full = dev_lessons.build_diagnostic(_record(trades=29), _diag(trades=29, net=-6.0), random_median_net=5.0,
                                        random_p95_net=40.0)  # fmt: skip
    assert any("operator" in x for x in full)
    trial = {"format": "techi-trial-lesson/2", "tier": "X", "kind": "anything", "span_class": "D",
             "generator_visible": True}  # fmt: skip
    hidden = {**full[0], "generator_visible": False}
    other_span = {**full[0], "span_class": "C"}
    selected, stats = lesson_retrieval.select_lessons(
        [*full, trial, hidden, other_span], {"instrument": "XAUUSD"}
    )
    assert stats["excluded"] == {"not_development_visible": 2, "not_learning_material": 1}
    assert selected and all("operator" not in x for x in selected)
    assert "p95" not in json.dumps(selected)
