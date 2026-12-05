"""Development learning eligibility (``techi-dev-lesson/1``): synthetic fixtures and a MOCKED AI only (no paid call).

An eligible development failure (authorized D evidence on the released development span) produces allowlisted
lessons with evidence provenance; the mocked generator turns one into a documented hypothesis and a new immutable
strategy version, which the campaign re-tests automatically. Tier-X lessons are never reclassified, V / C / H /
reserved-D / synthetic evidence never becomes a development lesson, and the generator firewall is unchanged.
"""

from __future__ import annotations

import json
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
    built = dev_lessons.build(_record(), _diag(), random_median_net=-20.0,
                              stress={"scenario": "combined_stress", "net": -140.0})  # fmt: skip
    kinds = {x["kind"] for x in built}
    # policy 2 (v03.9.5): the gross is execution-adjusted (spread and slippage in the fill prices), never "before costs"
    assert kinds == {"negative_execution_adjusted_gross", "cost_sensitivity", "entry_diagnostics", "exit_diagnostics",
                     "stop_take_profit", "session_performance", "month_performance", "random_entry_comparison"}  # fmt: skip
    assert not kinds & set(dev_lessons.LEGACY_KINDS) and dev_lessons.POLICY["format"] == "techi-dev-learning-policy/2"
    gross = next(x for x in built if x["kind"] == "negative_execution_adjusted_gross")
    assert "costs cannot be the cause" not in gross["observation"] and "spread and slippage" in gross["observation"]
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
    )  # buy +, sell -: trade one side
    assert by["session_performance"]["hypothesis"]["title"] == "Skip the asia session"
    assert by["random_entry_comparison"]["metrics"] == {"strategy_net": -90.0, "random_median_net": -20.0,
                                                        "above_random_median": False}  # fmt: skip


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
