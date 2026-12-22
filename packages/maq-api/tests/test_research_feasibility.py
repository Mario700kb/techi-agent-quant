"""The cost feasibility sheet (diagnostic) and the known behaviour of gate G3. Synthetic numbers only."""

from __future__ import annotations

import json
import math
import random

import pytest

from maq_api.research import evidence, feasibility, qualification
from maq_api.research.feasibility import Plan, scalping_plan, sheet, trades_needed
from maq_api.scalping import risk
from maq_api.scalping.config import ScalpingConfig

STUDY = {"stop": 1.0, "spread": 0.20, "slippage": 0.10, "commission": 0.07, "target_r": 1.2}


def test_the_sheet_names_what_a_stop_of_one_dollar_costs() -> None:
    out = sheet(Plan(**STUDY, edge_r=0.10, trades=3600))
    assert out["gating"] is False
    assert out["cost_r"] == pytest.approx(0.47 / 1.17, abs=1e-4)
    assert out["cost_r_stress"] == pytest.approx(0.87 / 1.17, abs=1e-4)
    assert out["win_rate"]["needed_stress"] > 0.60 > 0.28 > out["win_rate"]["no_edge"]
    assert out["objections"] == ["edge_below_cost"] and out["edge"]["trades_needed"] is None


def test_a_feasible_plan_has_no_objection_and_each_problem_is_named() -> None:
    wide = {**STUDY, "stop": 10.0}
    assert sheet(Plan(**wide, edge_r=0.20, trades=5000))["objections"] == []
    assert sheet(Plan(**wide, edge_r=0.20, trades=50))["objections"] == ["too_few_trades"]
    assert sheet(Plan(**wide, edge_r=0.06))["objections"] == ["edge_below_stressed_cost"]
    assert sheet(Plan(**wide))["objections"] == ["no_edge_claimed"]  # never a silent "feasible"


def test_the_scalping_plan_uses_the_frozen_rules() -> None:
    config = ScalpingConfig()
    plan = scalping_plan(0.38, 0.20)
    assert plan is not None and plan.stop == pytest.approx(
        1.0
    )  # the floor of five spreads, not 1.5 ATR
    assert plan.slippage + plan.commission == pytest.approx(risk.costs_in_price(config, 100.0))
    target = plan.target_r * (plan.stop + 0.17) + 0.17  # type: ignore[operator]
    assert risk.net_reward_risk(config, plan.stop, target, 100.0) == pytest.approx(plan.target_r)
    assert scalping_plan(0.38, 0.35) is None  # above 4 ATR the rules open nothing
    assert scalping_plan(1.0, 0.5) is None  # nor above the largest spread


def test_the_no_edge_win_rate_is_that_of_a_random_walk() -> None:
    plan = Plan(**STUDY)
    planned, step, rng, wins, runs = 1.17, 0.05, random.Random(7), 0, 4000
    down = round((plan.stop - 0.30) / step)
    up = round((1.2 * planned + 0.17 + 0.30) / step)
    for _ in range(runs):
        at = 0
        while -down < at < up:
            at += rng.choice((-1, 1))
        wins += at == up
    assert wins / runs == pytest.approx(sheet(plan)["win_rate"]["no_edge"], abs=0.025)


def test_the_number_of_trades() -> None:
    assert trades_needed(0.10, 1.05) == 682 and trades_needed(0.0) is None
    assert trades_needed(0.10, 1.05, hypotheses=17) > 1.7 * 682  # type: ignore[operator]


@pytest.mark.parametrize("bad", [{"stop": 0.0}, {"spread": -0.1}, {"spread_stress": 0.5}, {"stop": math.nan},
                                 {"hypotheses": 0}, {"edge_r": math.inf}])  # fmt: skip
def test_wrong_input_is_refused(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        Plan(**{**STUDY, **bad})


def test_the_command_reports_an_objection_without_failing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = [
        "--stop",
        "1",
        "--spread",
        "0.2",
        "--slippage",
        "0.1",
        "--commission",
        "0.07",
        "--target-r",
        "1.2",
        "--edge-r",
        "0.1",
    ]
    assert feasibility.main(args) == 0
    assert json.loads(capsys.readouterr().out)["objections"] == ["edge_below_cost"]


# --------------------------------------------------------------------------- G3, known problem (diagnosis 2026-12-22, F-3)
def _compounding(
    results_r: list[float], fraction: float = 0.0025
) -> tuple[evidence.Metrics, float]:
    """The metrics of an account that risks ``fraction`` of its balance, and its worst fall from the running peak."""
    balance = peak = qualification.BALANCE
    worst, rows = 0.0, []
    for r in results_r:
        net = r * fraction * balance
        balance += net
        peak = max(peak, balance)
        worst = max(worst, 1 - balance / peak)
        rows.append(dict.fromkeys(evidence.TRADE_COLUMNS, "") | {"gross": str(net), "net": str(net), "commission": "0", "swap": "0"})  # fmt: skip
    return evidence.compute_metrics(rows), worst


def _g3(metrics: evidence.Metrics) -> str:
    return qualification.gates({"metrics": {"expectancy": metrics.expectancy, "max_drawdown": metrics.max_drawdown},
                                "trades": metrics.trades})["G3"]  # fmt: skip


def test_g3_refuses_a_growing_account_for_a_small_fall_from_its_peak() -> None:
    """KNOWN PROBLEM, pinned and not approved: the USD drawdown of a compounding account is divided by the fixed 10 000.
    The same results pass while the account is small. A correction is a new gate version (docs/phase-3/G3_DRAWDOWN_REVIEW.md)."""
    dip = [-1.0] * 12  # 12 losses in a row at 0.25 %: about 3 % of the account
    small, fall_small = _compounding([0.5, *dip])
    grown, fall_grown = _compounding([0.5] * 1200 + dip)
    assert fall_small == pytest.approx(fall_grown) and fall_grown < 0.03
    assert _g3(small) == "pass" and _g3(grown) == "fail"
