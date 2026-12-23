"""Development learning eligibility (``techi-dev-lesson/1``): synthetic fixtures and a MOCKED AI only (no paid call).

An eligible development failure (authorized D evidence on the released development span) produces allowlisted
lessons with evidence provenance; the mocked generator turns one into a documented hypothesis and a new immutable
strategy version, which the campaign re-tests automatically. Tier-X lessons are never reclassified, V / C / H /
reserved-D / synthetic evidence never becomes a development lesson, and the generator firewall is unchanged.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.research import campaigns, dev_lessons, firewall, lessons

from . import test_research_campaigns as _rc

lab = _rc.lab  # the synthetic campaign fixture

IS_WINDOW = ("2024-03-06T00:00:00+00:00", "2024-03-12T00:00:00+00:00")


def _record(**change: Any) -> dict[str, Any]:
    base = {"evidence_id": "e" * 64, "strategy_version": "a" * 64, "dataset_sha256": "d" * 64,
            "source": "docker_engine", "window_start": IS_WINDOW[0], "window_end": IS_WINDOW[1],
            "data_authorization": "authorized_dev", "engineering_verdict": "PASS", "learning_eligible": True}  # fmt: skip
    return {**base, **change}


def _diag(trades: int = 120, gross: float = -50.0, net: float = -90.0) -> dict[str, Any]:
    def grp(k: int, n: float) -> dict[str, Any]:
        return {
            "trades": k,
            "net": n,
            "expectancy": round(n / k, 6),
            "win_rate": 0.4,
            "mean_r": None,
        }

    return {"diagnostics_id": "f" * 64, "limitations": ["costs_in_fill_prices"],
            "summary": {"trades": trades, "gross": gross, "net": net, "expectancy": net / trades, "win_rate": 0.4,
                        "payoff_ratio": 1.2, "profit_factor": 0.8},
            "r": {"mean_win_r": 0.9, "mean_loss_r": 1.1}, "excursions": None,
            "sides": {"buy": grp(80, 30.0), "sell": grp(40, -120.0)},
            "exits": {"stop": grp(60, -300.0), "target": grp(40, 250.0), "time": grp(20, -40.0)},
            "sessions": {"london": grp(50, 20.0), "asia": grp(40, -100.0), "new_york": grp(30, -10.0)},
            "months": {"2024-03": grp(60, -40.0), "2024-04": grp(60, -50.0)}}  # fmt: skip


def _part(trades: int, net: float, market: float, error: float = 0.2) -> dict[str, Any]:
    own = net - market
    return {"trades": trades, "sufficient": trades >= 30, "gross": net, "net": net, "market_part": market,
            "strategy_part": own, "net_without_market": own, "net_without_market_per_trade": round(own / trades, 4),
            "standard_error": error, "market_share_of_gross": None}  # fmt: skip


def _market(buy: dict[str, Any], sell: dict[str, Any], *, sessions: dict[str, Any] | None = None,
            median: float | None = -20.0, correction: float = 0.0, error: float = 0.2) -> dict[str, Any]:  # fmt: skip
    net, part = buy["net"] + sell["net"], buy["market_part"] + sell["market_part"]
    bench = {"available": False} if median is None else {
        "available": True, "median_net": median, "exposure_correction": correction, "matched_net": median + correction,
        "net_above_benchmark": net - median - correction}  # fmt: skip
    return {"status": "available", "whole": _part(buy["trades"] + sell["trades"], net, part, error),
            "by_side": {"buy": buy, "sell": sell}, "by_session": sessions or {},
            "sides_carried_by_market": [k for k, v in (("buy", buy), ("sell", sell))
                                        if v["net"] > 0 >= v["net_without_market"]], "benchmark": bench}  # fmt: skip


def _by_kind(**kw: Any) -> dict[str, dict[str, Any]]:
    built = dev_lessons.build(_record(), kw.pop("diag", _diag()), random_median_net=-20.0, **kw)
    firewall.check({"development_lessons": dev_lessons.project(built)}, "generator")
    return {x["kind"]: x for x in built}


# ---------------------------------------------------------------------------- policy 3: no advice from net alone
def test_a_side_that_only_rode_the_market_is_never_recommended() -> None:
    # buys earn 30 and sells lose 120, exactly what the market's rise explains
    by = _by_kind(market=_market(_part(80, 30.0, 34.0), _part(40, -120.0, -118.0)))
    entry = by["entry_diagnostics"]
    assert entry["metrics"]["sides_differ"] is False
    assert entry["hypothesis"] is None or entry["hypothesis"]["change"] != "side_filter"
    assert (
        entry["hypothesis"]["title"] == "Confirm the signal before entering"
    )  # neither side earns anything itself
    assert by["market_adjusted_result"]["metrics"]["sides_carried_by_market"] == ["buy"]
    # the same record under policy 2 told the generator to buy only
    old = dev_lessons.build(_record(), _diag(), random_median_net=-20.0, version=2)
    assert (
        next(x for x in old if x["kind"] == "entry_diagnostics")["hypothesis"]["change"]
        == "side_filter"
    )


def test_a_side_is_recommended_when_it_differs_beyond_the_market_and_beyond_chance() -> None:
    clear = _by_kind(market=_market(_part(80, 100.0, 10.0), _part(40, -120.0, -10.0)))[
        "entry_diagnostics"
    ]
    assert (
        clear["hypothesis"]["change"] == "side_filter"
        and clear["hypothesis"]["title"] == "Trade the buy side only"
    )
    noisy = _by_kind(market=_market(_part(80, 100.0, 10.0, 3.0), _part(40, -120.0, -10.0, 3.0)))[
        "entry_diagnostics"
    ]
    assert noisy["metrics"]["sides_differ"] is False and noisy["hypothesis"] is None


def test_a_session_is_skipped_only_beyond_the_market_and_beyond_chance() -> None:
    sides = (_part(80, 100.0, 10.0), _part(40, -120.0, -10.0))
    apart = {
        "london": _part(50, 100.0, 0.0),
        "asia": _part(40, -100.0, 0.0),
        "new_york": _part(30, 3.0, 0.0),
    }
    found = _by_kind(market=_market(*sides, sessions=apart))["session_performance"]
    assert (
        found["hypothesis"]["title"] == "Skip the asia session"
        and found["metrics"]["sessions_differ"] is True
    )
    carried = {**apart, "asia": _part(40, -100.0, -110.0)}
    assert (
        _by_kind(market=_market(*sides, sessions=carried))["session_performance"]["hypothesis"]
        is None
    )


def test_the_random_comparison_uses_the_strategys_own_exposure() -> None:
    # 10 above the median, but 25 of it come from holding the winning side longer than random entries do
    by = _by_kind(market=_market(_part(80, 110.0, 40.0), _part(40, -120.0, -10.0), correction=25.0))
    lesson = by["random_entry_comparison"]
    assert lesson["metrics"] == {"strategy_net": -90.0, "matched_random_net": 5.0, "net_above_matched_random": -15.0,
                                 "exposure_correction": 25.0, "above_random_median": False}  # fmt: skip
    assert lesson["hypothesis"]["change"] == "entry_rule"


def test_without_the_market_view_nothing_is_advised() -> None:
    for market in (None, {"status": "unavailable"}):
        by = _by_kind(market=market, stress={"scenario": "combined_stress", "net": -140.0})
        assert "market_adjusted_result" not in by
        assert not [k for k, x in by.items() if x["hypothesis"]]


def test_a_loss_that_the_falling_market_explains_gives_no_advice() -> None:
    # long only: 90 lost, the market's fall alone would have cost 250; the entries earn 160 of their own
    view = _market(_part(80, 30.0, -170.0), _part(40, -120.0, -80.0), median=-200.0)
    by = _by_kind(market=view, stress={"scenario": "combined_stress", "net": -140.0})
    assert by["month_performance"]["metrics"]["positive_months"] == 0
    assert "carry no edge" not in by["negative_execution_adjusted_gross"]["observation"]
    assert {k for k, x in by.items() if x["hypothesis"]} <= {"entry_diagnostics"}


def test_an_edge_that_the_costs_eat_asks_for_fewer_trades() -> None:
    view = _market(_part(80, 10.0, 4.0), _part(40, -20.0, -2.0))
    view["whole"].update(gross=20.0, strategy_part=18.0, net_without_market=-12.0)
    by = _by_kind(market=view, diag=_diag(gross=20.0, net=-10.0))
    assert by["negative_after_commission"]["hypothesis"]["change"] == "turnover"


def _advice_on_random_entries(seed: int) -> dict[int, set[str | None]]:
    from maq_api.research import diagnostics, directional

    rng, start = random.Random(seed), datetime(2024, 1, 3, tzinfo=UTC)
    price = [2000.0]
    for _ in range(24 * 400):
        price.append(price[-1] + 0.6 + rng.gauss(0, 3))
    rows = []
    for i in range(300):
        a, hold, sign = rng.randrange(10, 24 * 395), rng.randrange(2, 14), rng.choice((1, -1))
        gross = sign * (price[a + hold] - price[a]) * 10
        rows.append({"trade_id": i, "side": "buy" if sign > 0 else "sell", "volume": 0.1, "gross": gross,
                     "entry_time": (start + timedelta(hours=a)).isoformat(), "entry_price": price[a],
                     "exit_time": (start + timedelta(hours=a + hold)).isoformat(), "exit_price": price[a + hold],
                     "net": gross - 3, "commission": 3, "swap": 0, "stop": price[a] - sign * 8,
                     "exit_reason": "time", "entry_reason": "random"})  # fmt: skip
    record = _record(
        window_start="2024-01-03T00:00:00+00:00", window_end="2025-02-20T00:00:00+00:00"
    )
    diag, view = diagnostics.build(record, rows), directional.from_fills(rows, benchmark_median=0.0)
    return {v: {(x["hypothesis"] or {}).get("change") for x in dev_lessons.build(
        record, diag, random_median_net=0.0, market=view, version=v)} for v in (2, 3)}  # fmt: skip


def test_random_entries_in_a_rising_market_rarely_earn_one_sided_advice() -> None:
    """The policy allows about 5 % by chance (11 of 300 seeds measured); policy 2 advised one side every time."""
    found = [_advice_on_random_entries(seed) for seed in range(12)]
    assert sum("side_filter" in f[2] for f in found) == 12
    assert (
        sum("side_filter" in f[3] for f in found) <= 2
        and sum("session_filter" in f[3] for f in found) <= 2
    )


def test_an_unknown_policy_version_is_refused() -> None:
    with pytest.raises(ValueError, match="policy version"):
        dev_lessons.build(_record(), _diag(), version=4)


# ---------------------------------------------------------------------------- eligibility rules
@pytest.mark.parametrize(("change", "reason"), [
    ({"data_authorization": "synthetic"}, "data authorization"),
    ({"engineering_verdict": "FAIL"}, "engineering"),
    ({"learning_eligible": False}, "learning-eligible"),
    ({"window_start": "2019-02-04T00:00:00+00:00", "window_end": "2019-02-09T00:00:00+00:00"}, "development spans"),
    ({"window_start": "2022-03-01T00:00:00+00:00", "window_end": "2022-03-08T00:00:00+00:00"}, "development spans"),
    ({"window_start": "2025-10-01T00:00:00+00:00", "window_end": "2025-10-08T00:00:00+00:00"}, "development spans"),
])  # fmt: skip
def test_every_policy_rule_refuses(change: dict[str, Any], reason: str) -> None:
    found = dev_lessons.eligibility(_record(**change), 120)
    assert found["eligible"] is False and any(reason in r for r in found["reasons"])
    assert (
        dev_lessons.build(_record(**change), _diag()) == []
    )  # reserved D (robustness), V, C: never a lesson


def test_too_few_trades_and_an_eligible_record() -> None:
    assert dev_lessons.eligibility(_record(), 12)["eligible"] is False
    ok = dev_lessons.eligibility(_record(), 120)
    assert ok["eligible"] is True and ok["spans"] == ["xauusd-factory-is"]


def test_lessons_are_allowlisted_with_provenance_and_pass_the_unchanged_firewall() -> None:
    market = _market(_part(80, 100.0, 10.0), _part(40, -190.0, -10.0),
                     sessions={"london": _part(50, 100.0, 0.0), "asia": _part(40, -100.0, 0.0)})  # fmt: skip
    built = dev_lessons.build(_record(), _diag(), random_median_net=-20.0, market=market,
                              stress={"scenario": "combined_stress", "net": -140.0})  # fmt: skip
    kinds = {x["kind"] for x in built}
    # policy 2 (v03.9.5): the gross is execution-adjusted (spread and slippage in the fill prices), never "before costs"
    assert kinds == {"negative_execution_adjusted_gross", "cost_sensitivity", "entry_diagnostics", "exit_diagnostics",
                     "session_performance", "month_performance", "random_entry_comparison",
                     "market_adjusted_result", "stop_take_profit"}  # fmt: skip
    assert (
        not kinds & set(dev_lessons.LEGACY_KINDS)
        and dev_lessons.POLICY["format"] == "techi-dev-learning-policy/3"
    )
    gross = next(x for x in built if x["kind"] == "negative_execution_adjusted_gross")
    assert (
        "costs cannot be the cause" not in gross["observation"]
        and "spread and slippage" in gross["observation"]
    )
    assert set(gross["metrics"]) >= {"execution_adjusted_gross", "net", "commission_and_swap"}
    assert kinds <= set(dev_lessons.KINDS)
    for x in built:
        assert x["tier"] == "D" and x["span_class"] == "D" and x["generator_visible"] is True
        p = x["provenance"]
        assert p["evidence_id"] == "e" * 64 and p["dataset_sha256"] == "d" * 64
        assert (
            p["spans"] == ["xauusd-factory-is"] and p["policy_sha256"] == dev_lessons.POLICY_SHA256
        )
        if x["hypothesis"]:
            assert (
                x["hypothesis"]["change"] in dev_lessons.CHANGES
                and x["hypothesis"]["falsification"]
            )
    projected = dev_lessons.project(built)
    text = json.dumps(projected)
    for forbidden in (
        "p95",
        "g2_pass",
        "gates",
        "verdict",
        "dsr",
        "n_raw",
        "holdout",
        "validation",
    ):
        assert f'"{forbidden}"' not in text
    assert (
        firewall.check({"development_lessons": projected}, "generator")["generator_facing"] is True
    )
    by = {x["kind"]: x for x in built}
    assert (
        by["entry_diagnostics"]["hypothesis"]["change"] == "side_filter"
    )  # the sides differ without the market's move too
    assert by["session_performance"]["hypothesis"]["title"] == "Skip the asia session"
    assert by["random_entry_comparison"]["metrics"]["net_above_matched_random"] == -70.0
    assert by["random_entry_comparison"]["metrics"]["above_random_median"] is False


def test_the_firewall_is_not_weakened() -> None:
    built = dev_lessons.project(dev_lessons.build(_record(), _diag()))
    leaked = json.loads(json.dumps(built))
    leaked[0]["observation"] = "seen again on 2025-11-03"  # a reused-OOS (C) date
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"development_lessons": leaked}, "generator")
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"development_lessons": built, "benchmark": {"p95": 1.0}}, "generator")


def test_tier_x_lessons_are_never_reclassified() -> None:
    record = {**_record(), "window_start": IS_WINDOW[0], "window_end": IS_WINDOW[1], "instrument": "XAUUSD",
              "timeframe": "M5", "financial_verdict": "negative", "eligibility": {}}  # fmt: skip
    rows = [{"trade_id": str(i), "side": "buy", "entry_time": f"2024-03-07T{10 + i % 8:02d}:00:00+00:00",
             "exit_time": f"2024-03-07T{10 + i % 8:02d}:30:00+00:00", "entry_price": 2000.0, "exit_price": 1999.0,
             "stop": 1998.0, "net": -1.0, "gross": -0.5} for i in range(40)]  # fmt: skip
    observed = lessons.build(record, rows)
    assert observed and {x["tier"] for x in observed} == {"X"} and lessons.tier_g(observed) == []
    assert (
        dev_lessons.project(observed) == []
    )  # a Tier-X lesson never passes the development projection


def test_the_generator_sees_executable_fields_only() -> None:
    spec = {"strategy_id": "S", "version": "0.1", "timeframe": "M5", "indicators": {}, "entries": [], "exits": {},
            "risk": {}, "description": "written 2025-11-03", "conventions": [{"decision": "2026-01-05"}]}  # fmt: skip
    projected = campaigns.executable_spec(spec)
    assert (
        projected is not None and "conventions" not in projected and "description" not in projected
    )
    firewall.check({"spec": projected}, "generator")


# The end-to-end improvement loop (an eligible development failure -> a documented hypothesis -> a new immutable
# version -> an automatic re-test) runs through the factory generator with a mocked provider:
# test_research_factory_integration.py.


# ---------------------------------------------------------------------------- P1-03 attribution, dedupe, weaknesses
P0, V1, V2 = "0" * 64, "1" * 64, "2" * 64
E1, E1S, E2, E2S, E3 = "a1" * 32, "a2" * 32, "b1" * 32, "b2" * 32, "c1" * 32


def _lesson(lid: str, kind: str, version: str) -> dict[str, Any]:
    return {"lesson_id": lid, "kind": kind, "provenance": {"strategy_version": version}}


def _stage(gating: str, stress: str | None, *, net: float, stress_net: float | None, status: str = "fail",
           gates: dict[str, str] | None = None) -> dict[str, Any]:  # fmt: skip
    runs = [{"role": "gating", "scenario": "base", "job_state": "succeeded", "evidence": gating, "trades": 120,
             "net": net, "benchmark_median": -20.0, "gates": gates or {"G1": "fail", "G2": "fail"}}]  # fmt: skip
    if stress:
        runs.append({"role": "stress", "scenario": "combined_stress", "job_state": "succeeded", "evidence": stress,
                     "trades": 120, "net": stress_net, "gates": {}})  # fmt: skip
    return {"status": status, "runs": runs, "technical": []}


def _campaigns() -> list[tuple[str, dict[str, Any]]]:
    first = {
        "ai": [{"id": "g1", "kind": "generate", "status": "done", "versions": [V1],
                "history": {"lesson_ids": ["L1", "L2"], "lessons": [
                    _lesson("L1", "negative_execution_adjusted_gross", P0), _lesson("L2", "entry_diagnostics", P0)]}},
               {"id": "i1", "kind": "improve", "status": "done", "source": V1, "versions": [V2],
                "improvement": {"lesson_ids": ["L3", "L4", "L5"], "lessons": [
                    _lesson("L3", "negative_execution_adjusted_gross", V1), _lesson("L4", "entry_diagnostics", V1),
                    _lesson("L5", "entry_diagnostics", V1)]}},  # L5: the stress run's near duplicate of L4
               {"id": "x1", "kind": "improve", "status": "failed", "versions": []}],
        "generated": [{"version": V1, "parent": None, "hypothesis": None, "mechanism": {"key": "breakout|target"}},
                      {"version": V2, "parent": V1, "hypothesis": "h-0001", "mechanism": {"key": "breakout|time"}}],
        "outcome": {"evaluations": {
            V1: {"stages": {"development": _stage(E1, E1S, net=-50.0, stress_net=-90.0)}},
            V2: {"stages": {"development": _stage(E2, E2S, net=30.0, stress_net=5.0, gates={"G2": "fail"})}}}},
    }  # fmt: skip
    # a robustness resumption of V2 (development evidence reused, a robustness run on another D dataset)
    second = {"outcome": {"evaluations": {V2: {"stages": {
        "development": _stage(E2, E2S, net=30.0, stress_net=5.0, gates={"G2": "fail"}),
        "robustness": {"status": "fail", "runs": [{"role": "gating", "evidence": E3, "net": -10.0, "trades": 90,
                                                   "job_state": "succeeded", "gates": {"G1": "fail"}}],
                       "technical": []}}}}}}  # fmt: skip
    return [("rc-0001", first), ("rc-0002", second)]


METRICS = {E1: {"gross": -10.0, "net": -50.0, "expectancy": -0.41, "timeframe": "M5"},
           E2: {"gross": 60.0, "net": 30.0, "expectancy": 0.25, "timeframe": "M15"}}  # fmt: skip
HYPOTHESES = {"h-0001": {"family": "dev-lesson:negative_execution_adjusted_gross",
                         "prediction": {"metric": "summary.gross", "direction": "increase", "size": 0}}}  # fmt: skip


def test_dedupe_removes_exact_and_near_duplicates_in_relevance_order() -> None:
    items = [_lesson("L4", "entry_diagnostics", V1), _lesson("L5", "entry_diagnostics", V1),
             _lesson("L4", "entry_diagnostics", V1), _lesson("L3", "cost_sensitivity", V1),
             _lesson("L6", "entry_diagnostics", V2)]  # fmt: skip
    assert [x["lesson_id"] for x in dev_lessons.dedupe(items)] == ["L4", "L3", "L6"]
    stats = dev_lessons.duplicate_stats(items)
    assert stats["lessons"] == 5 and stats["unique_ids"] == 4 and stats["near_duplicates"] == 2


def test_attribution_links_lessons_to_candidates_and_outcomes_and_keeps_technical_apart() -> None:
    found = dev_lessons.attribution(
        _campaigns(), METRICS, HYPOTHESES, current_ids={"L1", "L3", "L4"}
    )
    assert (
        found["format"] == "techi-lesson-attribution/1"
        and "not a causal attribution" in found["links"]
    )
    generate, improve = found["requests"]  # a failed request is never attributed
    assert (
        generate["kind"] == "generate" and generate["lessons"] == 2 and generate["reproduced"] == 1
    )
    assert (
        generate["candidates"][0]["prediction"] is None
    )  # an initial generation tests no prediction
    assert improve["duplicates"]["near_duplicates"] == 1
    assert improve["cited_kinds"] == ["negative_execution_adjusted_gross"]
    child = improve["candidates"][0]
    assert child["prediction"]["result"] == "held" and (child["prediction"]["parent"], child["prediction"]["child"]) \
        == (-10.0, 60.0)  # fmt: skip
    s = improve["summary"]
    # evidence for every run is a TECHNICAL success; it never reads as a financial or qualification result
    assert s["technical"]["evaluated_with_evidence"] == 1
    assert s["financial"]["positive_net"] == 1 and s["financial"]["development_pass"] == 0
    assert (
        s["financial"]["robustness_fail"] == 1
    )  # merged from the robustness resumption, never rewritten
    lessons = {x["lesson_id"]: x for x in found["lessons"]}
    assert (
        lessons["L3"]["cited"] is True
        and lessons["L4"]["cited"] is False
        and lessons["L1"]["cited"] is False
    )
    assert lessons["L2"]["reproduced"] is False and lessons["L3"]["candidates"] == [V2]
    assert found["totals"]["candidates"] == 2 and found["totals"]["requests"] == 2


def test_a_request_without_lessons_is_listed_with_zero_lessons() -> None:
    content = {"ai": [{"id": "g", "kind": "generate", "status": "done", "versions": [V1]}],
               "outcome": {"evaluations": {V1: {"stages": {"development": _stage(E1, None, net=1.0,
                                                                                  stress_net=None)}}}}}  # fmt: skip
    found = dev_lessons.attribution([("rc-0003", content)], METRICS, {})
    assert found["requests"][0]["lessons"] == 0 and found["requests"][0]["reproduced"] is None


@pytest.mark.parametrize(("prediction", "result"), [
    ({"metric": "summary.gross", "direction": "increase", "size": 0}, "held"),
    ({"metric": "summary.gross", "direction": "increase", "size": 100}, "failed"),
    ({"metric": "stress.net", "direction": "at_least", "size": 0}, "held"),
    ({"metric": "summary.net", "direction": "at_most", "size": 0}, "failed"),
    ({"metric": "sides.buy.expectancy", "direction": "at_least", "size": 0}, "held"),
    ({"metric": "sessions.asia.expectancy", "direction": "at_least", "size": 0}, "not_evaluated"),
    (None, "not_evaluated"),
])  # fmt: skip
def test_recorded_predictions_are_checked_on_the_child_against_its_parent(
    prediction: Any, result: str
) -> None:
    found = dev_lessons.outcomes(_campaigns(), METRICS)
    every = dev_lessons.prediction_values(_diag())
    assert every["sides.buy.expectancy"] == 0.375 and every["positive_months_share"] == 0.0
    assert every["summary.gross"] == -50.0 and every["exits.stop.net"] == -300.0
    # the child's diagnostics (group metrics); its summary comes from the recorded outcome, a group below its sample
    # carries no value
    values = {E2: {k: v for k, v in every.items() if k.startswith("sides.")}}
    assert (
        dev_lessons.check_prediction(prediction, found[V1], found[V2], values)["result"] == result
    )


def _versions() -> dict[str, dict[str, Any]]:
    found = dev_lessons.outcomes(_campaigns(), METRICS)
    costs = {"trades": 120, "gross_before_execution": 100.0, "spread_cost": 60.0, "slippage_cost": 30.0,
             "commission": 20.0, "gross": 10.0}  # fmt: skip
    return {V1: {"timeframe": "M5", "mechanism": "breakout|target", "outcome": found[V1], "gating_evidence": E1,
                 "costs": costs},
            V2: {"timeframe": "M15", "mechanism": "breakout|target", "outcome": found[V2], "gating_evidence": E2,
                 "costs": None}}  # fmt: skip


def test_weaknesses_are_per_timeframe_informational_and_count_pre_declared_codes() -> None:
    found = dev_lessons.weaknesses(_versions(), g5=100)
    assert found["format"] == "techi-learning-weaknesses/1" and found["recurring_share"] == 0.5
    m5, m15 = found["timeframes"]["M5"], found["timeframes"]["M15"]
    assert m5["recurring"] == [
        "development_fail",
        "fails_cost_stress",
        "no_execution_adjusted_edge",
        "not_above_random_median",
    ]
    assert (
        m5["execution_costs"]["share_of_gross_before_execution"] == 1.1
    )  # costs exceed the pre-execution edge
    assert (
        m15["recurring"] == ["development_fail", "robustness_fail"]
        and m15["robustness"]["fail"] == 1
    )
    assert (
        m15["failing_gates"] == {"G2": 1} and m15["execution_costs"] is None
    )  # unavailable, never estimated
    assert found["cross_timeframe"]["development_fail"] == ["M15", "M5"]
    assert found["mechanisms"]["breakout|target"] == {
        "M15": {"versions": 1, "positive_gross": 1, "positive_net": 1, "positive_stress_net": 1},
        "M5": {"versions": 1, "positive_gross": 0, "positive_net": 0, "positive_stress_net": 0},
    }


def test_the_cross_timeframe_preview_is_development_only_and_passes_the_unchanged_firewall() -> (
    None
):
    preview = dev_lessons.cross_timeframe_mechanisms(_versions(), eligible={E1})
    assert [o["timeframe"] for o in preview["observations"]] == [
        "M5"
    ]  # V2's evidence is not an eligible record
    text = json.dumps(preview)
    for forbidden in ("gates", "robustness", "g2_pass", "p95", "status", "verdict", "dsr"):
        assert f'"{forbidden}"' not in text
    assert firewall.check(preview, "generator")["generator_facing"] is True


def test_a_missing_commission_keeps_the_cost_share_unavailable() -> None:
    versions = _versions()
    versions[V1]["costs"] = {**versions[V1]["costs"], "commission": None}
    costs = dev_lessons.weaknesses(versions, g5=100)["timeframes"]["M5"]["execution_costs"]
    assert costs["commission"] is None and costs["cost_per_trade"] is None
    assert costs["share_of_gross_before_execution"] is None and costs["spread_cost"] == 60.0
