# ruff: noqa: F811 - pytest fixtures imported from the other test modules
"""A signal whose leading plan is refused as a plan uses the next agreeing agent's plan (technical correction).

The vote, the quorum, the regime gate, the thresholds and every entry check stay as they are. Synthetic data only."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AnalysisRun, FusionDecision, SignalPaperTrade
from maq_api.fusion2.position_context import thesis
from maq_api.services import signal_paper
from tests.factories import research_signal

from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401
from .test_signal_paper import env, open_, trades  # noqa: F401


def plan(
    model: str, stop: float | None, target: float | None, confidence: float = 0.6, **over: Any
) -> dict[str, Any]:
    risk = {
        "stop_loss_pips": stop,
        "take_profit_pips": target,
        "risk_fraction_of_initial": over.pop("fraction", 0.01),
    }
    return research_signal(model=model, confidence=confidence, risk=risk, **over)


BAD_RR = plan("gpt", 20, 10, 0.9)  # reward/risk below 1


def test_a_valid_leading_plan_never_looks_at_the_others(env: Any) -> None:
    open_(env, plan("gpt", 20, 40, 0.9), alternates=[plan("claude", 15, 45)])
    (trade,) = trades(env)
    assert trade.details["stop_loss_pips"] == 20 and "plan_fallback" not in trade.details


def test_the_next_agreeing_plan_is_used_whole_and_named(env: Any) -> None:
    semantics = {"proposed_type": "market", "executed_as": "market", "session": "x"}
    open_(
        env,
        BAD_RR,
        entry_semantics=semantics,
        alternates=[
            plan("claude", 20, 5),
            plan("gemini", 15, 45, ttl_minutes=30, entry={"type": "limit", "price": 1.09}),
        ],
    )
    (trade,) = trades(env)
    assert (
        trade.details["stop_loss_pips"],
        trade.details["take_profit_pips"],
        trade.details["ttl_minutes"],
    ) == (15, 45, 30)
    assert trade.confidence == 0.9 and trade.side == "BUY"  # the decision's own
    assert trade.details["plan_fallback"]["agent"] == "gemini"
    assert trade.details["plan_fallback"]["refused"] == [
        {"agent": a, "code": "reward_risk_below_minimum"} for a in ("gpt", "claude")
    ]
    assert (
        trade.details["entry_semantics"]["proposed_type"] == "limit"
        and trade.details["entry_semantics"]["session"] == "x"
    )


def test_when_no_plan_is_valid_the_first_refusal_stands(env: Any) -> None:
    alone = open_(env, BAD_RR)
    both = open_(env, BAD_RR, alternates=[plan("claude", None, 40), plan("gemini", 0.1, 40)])
    assert alone == both and both.code == "reward_risk_below_minimum" and trades(env) == []
    assert alone.plans_refused == [] and [t["agent"] for t in both.plans_refused] == [
        "gpt",
        "claude",
        "gemini",
    ]


def test_a_later_refusal_keeps_the_plans_refused_before_it(env: Any) -> None:
    """The second plan is valid, but its size or an open position stops it: the leading refusal is not lost."""
    small = open_(env, BAD_RR, alternates=[plan("claude", 15, 45, fraction=1e-9)])
    assert small.code == "volume_below_minimum" and trades(env) == []
    open_(env, plan("gpt", 20, 40, 0.9))
    held = open_(env, BAD_RR, alternates=[plan("claude", 15, 45)])
    assert held.code == "position_already_open" and len(trades(env)) == 1
    for refusal in (small, held):
        assert refusal.plans_refused == [{"agent": "gpt", "code": "reward_risk_below_minimum"}]


def test_a_refusal_about_the_market_never_tries_another_plan(
    env: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []
    real = signal_paper.sized_entry
    monkeypatch.setattr(
        signal_paper,
        "sized_entry",
        lambda *a, **k: calls.append(k["final_signal"]) or real(*a, **k),
    )
    env[2].fresh = False
    refusal = open_(env, plan("gpt", 20, 40), alternates=[plan("claude", 15, 45)])
    assert refusal.code == "no_fresh_quote" and len(calls) == 1


@pytest.mark.parametrize(
    ("leading", "other", "used"), [(0.0025, 0.01, 0.0025), (0.01, 0.004, 0.004)]
)
def test_the_smaller_risk_fraction_holds(
    env: Any,
    leading: float,
    other: float,
    used: float,
) -> None:
    """A drawdown throttle sits in the decision's fraction: another plan never lifts it."""
    open_(
        env,
        plan("gpt", 20, 10, 0.9, fraction=leading),
        alternates=[plan("claude", 15, 45, fraction=other)],
    )
    (trade,) = trades(env)
    assert trade.details["risk_fraction"] == used


@pytest.mark.parametrize(("other", "used"), [(0.004, 0.002), (0.02, 0.005)])
def test_the_drawdown_throttle_scales_the_second_agents_own_request(
    env: Any,
    other: float,
    used: float,
) -> None:
    open_(
        env,
        plan("gpt", 20, 10, 0.9, fraction=0.005),
        alternates=[plan("claude", 15, 45, fraction=other)],
        throttle=0.5,
    )
    (trade,) = trades(env)
    assert trade.details["risk_fraction"] == pytest.approx(used)


def test_only_agreeing_answers_are_candidates_most_confident_first() -> None:
    signals = [
        plan("gpt", 1, 1, 0.9),
        plan("claude", 1, 1, 0.5),
        plan("gemini", 1, 1, 0.99, action="SELL"),
        plan("deepseek", 1, 1, 0.7),
        plan("nvidia", 1, 1, 0.7),
        plan("x", 1, 1, 0.99, action="HOLD"),
    ]
    assert [s["model"] for s in signal_paper.agreeing_plans(signals, "BUY", "gpt")] == [
        "deepseek",
        "nvidia",
        "claude",
    ]


# ------------------------------------------------------------------ the whole analysis path (mocked agents)
def answer(name: str, action: str, confidence: float, stop: float, target: float) -> FakeAgent:
    made = FakeAgent(name).generate_signal({"rates": []})
    made.update(action=action, confidence=confidence)
    made["risk"] = {
        "stop_loss_pips": stop,
        "take_profit_pips": target,
        "risk_fraction_of_initial": 0.01,
    }
    made["context"]["regime"] = "trending_up"
    return FakeAgent(name, output=made)


def outcome(client: TestClient) -> tuple[Any, dict[str, Any], list[Any]]:
    with db(client).session() as session:
        run = session.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at.desc())).first()
        fused = session.scalars(select(FusionDecision).where(FusionDecision.run_id == run.id)).one()
        rows = list(
            session.scalars(select(SignalPaperTrade).where(SignalPaperTrade.run_id == run.id))
        )
        return (
            fused.action,
            dict(run.provenance),
            [(t.side, t.details["stop_loss_pips"]) for t in rows],
        )


def test_a_run_opens_with_the_second_agents_plan_and_says_so(
    build: Callable[..., TestClient],
) -> None:
    client = build(
        Factory(
            gpt=answer("gpt", "BUY", 0.9, 10, 3),
            claude=answer("claude", "BUY", 0.7, 10, 20),
            gemini=answer("gemini", "SELL", 0.95, 10, 20),
            deepseek=answer("deepseek", "BUY", 0.6, 10, 15),
        )
    )
    run_research(client, ["gpt", "claude", "gemini", "deepseek"])
    action, facts, opened = outcome(client)
    assert action == "BUY", facts
    assert facts["paper_trade"]["opened"] is True, facts["paper_trade"]
    assert opened == [("BUY", 10)] and facts["paper_trade"]["plan_fallback"]["agent"] == "claude"
    source = facts["plan_source"]
    assert (source["agent"], source["instead_of"], source["action"]) == ("claude", "gpt", "BUY")
    assert "timing" in facts and source["executed_as"] == "market"
    with (
        db(client).session() as session
    ):  # an open position is described by the plan it trades, not the refused one
        run = session.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at.desc())).first()
        assert thesis(run, "BUY")["plan_agent"] == "claude"
        run.provenance = {
            k: v for k, v in run.provenance.items() if k != "plan_source"
        }  # an older run
        assert thesis(run, "BUY")["plan_agent"] == "gpt"
        session.rollback()


def test_a_hold_and_a_side_with_one_vote_stay_a_hold(build: Callable[..., TestClient]) -> None:
    client = build(
        Factory(
            gpt=answer("gpt", "BUY", 0.9, 10, 3),
            claude=answer("claude", "HOLD", 0.7, 10, 20),
            gemini=answer("gemini", "HOLD", 0.9, 10, 20),
            deepseek=answer("deepseek", "HOLD", 0.6, 10, 15),
        )
    )
    run_research(client, ["gpt", "claude", "gemini", "deepseek"])
    action, facts, opened = outcome(client)
    assert action == "HOLD" and opened == [] and "plan_fallback" not in facts["paper_trade"]
