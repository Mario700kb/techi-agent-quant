"""Fusion phase A: the two proposed rules on synthetic votes and quotes. No live path uses them."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fusion.fusion_engine import fuse_signals
from maq_api.db.models import AnalysisRun, FusionDecision
from maq_api.intelligence import replay
from maq_api.services import signal_paper
from maq_api.services.analysis import CORE_AGENTS, RESEARCH_AGENTS, with_extra_agents

from .test_nvidia_agent import five_agents, shipped
from .test_phase25_analysis import FakeAgent, build, run_research  # noqa: F401
from .test_signal_paper import NOW, XAUUSD, FakeMonitor

LABELS = ("trending_up", "trending_down", "ranging", "volatile")
VOTES = tuple(itertools.product(("BUY", "HOLD", "SELL"), LABELS))
MIRROR = {"BUY": "SELL", "SELL": "BUY", "HOLD": "HOLD", "trending_up": "trending_down",
          "trending_down": "trending_up", "ranging": "ranging", "volatile": "volatile"}  # fmt: skip
Vote = tuple[str, str]


def answers(votes: tuple[Vote, ...]) -> list[dict[str, Any]]:
    return [{"model": m, "action": a, "confidence": 0.6, "context": {"regime": r}}
            for m, (a, r) in zip(RESEARCH_AGENTS, votes, strict=False)]  # fmt: skip


@pytest.mark.parametrize("panel", [4, 5])
def test_every_combination_only_tightens_and_treats_both_sides_alike(panel: int) -> None:
    config = shipped() if panel == 4 else with_extra_agents(shipped(), ["nvidia"])
    signals = kept = strict = 0
    for size in range(1, panel + 1):
        for votes in itertools.combinations_with_replacement(VOTES, size):
            given = answers(votes)
            today = fuse_signals(given, config)["action"]
            shared, winners = (replay.tightened(given, today, r) for r in ("shared", "winners"))
            assert shared in (today, "HOLD") and winners in (shared, "HOLD")
            assert replay.tightened(given[::-1], today, "shared") == shared
            mirrored = tuple((MIRROR[a], MIRROR[r]) for a, r in votes)
            other = fuse_signals(answers(mirrored), config)["action"]
            assert replay.tightened(answers(mirrored), other, "shared") == MIRROR[shared]
            if shared != "HOLD":
                own = {r for a, r in votes if a == shared}
                assert own != {replay.OPPOSITE_TREND[shared]}
                if size < panel:  # one more agent that agrees never turns the signal into HOLD
                    for label in LABELS:
                        more = answers((*votes, (shared, label)))
                        again = fuse_signals(more, config)["action"]
                        assert replay.tightened(more, again, "shared") == shared
            signals, kept, strict = (
                signals + (today != "HOLD"),
                kept + (shared != "HOLD"),
                strict + (winners != "HOLD"),
            )
    assert signals > kept > strict > 0


def test_the_cases_the_rule_was_written_for() -> None:
    up, down, flat = "trending_up", "trending_down", "ranging"
    against = answers((("BUY", down), ("BUY", down), ("BUY", down), ("HOLD", flat)))
    only_holds = answers((("BUY", up), ("BUY", up), ("HOLD", down), ("HOLD", down), ("HOLD", down)))
    two_votes = answers((("BUY", up), ("BUY", up), ("HOLD", up), ("HOLD", flat)))
    five = with_extra_agents(shipped(), ["nvidia"])
    assert (
        fuse_signals(against, shipped())["action"]
        == fuse_signals(only_holds, five)["action"]
        == "BUY"
    )
    assert replay.tightened(against, "BUY", "shared") == "HOLD"
    assert replay.tightened(only_holds, "BUY", "shared") == "HOLD"
    # where the two readings differ: a quorum of two stays two only under "shared"
    assert fuse_signals(two_votes, shipped())["action"] == "BUY"
    assert replay.tightened(two_votes, "BUY", "shared") == "BUY"
    assert replay.tightened(two_votes, "BUY", "winners") == "HOLD"


# ================================================================ the next agreeing plan, with the real entry check
def plan(
    model: str,
    confidence: float,
    stop: float,
    target: float,
    action: str = "BUY",
    risk: float = 0.01,
) -> dict[str, Any]:
    return {"model": model, "action": action, "confidence": confidence, "context": {"regime": "trending_up"},
            "risk": {"stop_loss_pips": stop, "take_profit_pips": target, "risk_fraction_of_initial": risk}}  # fmt: skip


@pytest.fixture
def check(client: TestClient) -> Callable[..., Any]:
    monitor = FakeMonitor()
    monitor.snapshot.specs["XAUUSD"] = dict(XAUUSD)
    monitor.quote(2000.0, 2000.2, "XAUUSD")

    def run(answer: dict[str, Any], *, fresh: bool = True) -> Any:
        monitor.fresh = fresh
        with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
            return signal_paper.sized_entry(
                session, monitor, side=answer["action"], instrument="XAUUSD", final_signal=answer, per_trade_risk=0.01,
                atr_value=8.0, structure_cfg={"enabled": True, "max_stop_atr": 3.0}, now=NOW,
                checks={"require_take_profit": True, "min_reward_risk": 1.0}, max_margin_usage=0.5)  # fmt: skip

    return run


@pytest.mark.parametrize(("stop", "target", "code"), [
    (1000, 800, "reward_risk_below_minimum"), (100, 800, "stop_too_tight"), (2500, 6000, "stop_too_far"),
    (0, 800, "no_stop_loss"), (1000, 0, "no_take_profit"),
])  # fmt: skip
def test_a_broken_plan_gives_way_to_the_next_agreeing_one(
    check: Any, stop: float, target: float, code: str
) -> None:
    broken = plan("gemini", 0.9, stop, target)
    votes = [plan("gpt", 0.5, 900, 2000), plan("claude", 0.6, 1000, 2000, risk=0.5), broken,
             plan("deepseek", 0.95, 1000, 2000, "SELL")]  # fmt: skip
    assert check(broken).code == code
    entry = replay.first_valid_plan(votes, "BUY", check)
    assert isinstance(entry, signal_paper.SizedEntry)
    assert entry.stop == pytest.approx(1990.2) and entry.target == pytest.approx(
        2020.2
    )  # claude's, on the BUY side
    assert (
        entry.risk_money <= 100.0
    )  # 1 % of the synthetic 10 000, whatever fraction the agent asked for
    assert replay.first_valid_plan([broken], "BUY", check).code == code


def test_a_valid_first_plan_is_kept_and_a_market_refusal_is_never_worked_around(check: Any) -> None:
    votes = [plan("gpt", 0.5, 900, 2000), plan("claude", 0.6, 1000, 2000)]
    assert replay.first_valid_plan(votes, "BUY", check).stop == pytest.approx(1990.2)
    asked: list[str] = []

    def stale(answer: dict[str, Any]) -> Any:
        asked.append(answer["model"])
        return check(answer, fresh=False)

    assert replay.first_valid_plan(votes, "BUY", stale).code == "no_fresh_quote" and asked == [
        "claude"
    ]
    assert replay.first_valid_plan(votes, "SELL", check) is None


# ================================================================ counting on recorded runs
def test_recorded_runs_are_counted_without_an_outcome_and_nothing_changes(
    build: Callable[..., TestClient],  # noqa: F811
) -> None:
    client = build(five_agents(gpt=FakeAgent("gpt", "BUY"), claude=FakeAgent("claude", "BUY")))
    run_research(client, list(CORE_AGENTS))
    run_research(client, list(RESEARCH_AGENTS))
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        runs = list(session.scalars(select(AnalysisRun).order_by(AnalysisRun.started_at)))

        def count() -> dict[str, Any]:
            return replay.proposed_rules(session, fuse_signals, shipped(), extend=with_extra_agents)

        assert count()["decisions"] == 0  # the synthetic runs are EURUSD: only gold is counted
        for run, code in zip(runs, ("stop_too_tight", "no_fresh_quote"), strict=True):
            run.instrument = "XAUUSD"
            run.provenance = {
                **run.provenance,
                "paper_trade": {"opened": False, "reason_code": code},
            }
        session.flush()
        found = count()
        assert found["decisions"] == found["signals"] == found["signals_with_two_votes"] == 2
        assert (
            found["regime_rules"]["shared"]["kept"] == 2
            and found["regime_rules"]["winners"]["kept"] == 0
        )
        assert found["plan_fallback"] == {"refused_for_the_plan": 1, "another_agreeing_plan": 1}
        assert (
            found["ai_calls"] == 0 and "profit" not in str(found) and "realized" not in str(found)
        )
        session.scalars(select(FusionDecision)).first().action = "SELL"
        session.flush()
        assert count()["not_reproduced"] == 1


def test_no_live_module_uses_the_proposed_rules() -> None:
    source = Path(replay.__file__).parents[1]
    users = {p.name for p in source.rglob("*.py")
             if any(name in p.read_text() for name in ("tightened(", "first_valid_plan(", "proposed_rules("))}  # fmt: skip
    assert users == {"replay.py"}
