"""v03.4.8: Fusion with degraded providers (FUSION_PROVIDER_FAILURE_VALIDATION.md).

An unavailable, failed, timed-out, cut-off or unparseable model output must never become a
directional vote. Two layers are checked against the SHIPPED ``config/fusion_config.yaml``:

* the fusion engine alone, exhaustively over every failure subset and every vote combination;
* the analysis pipeline end to end (fake agents, simulated MT5 DEMO terminal; no provider is ever
  contacted and nothing is paid).

These tests pin the current semantics; they do not change them.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from fusion.fusion_engine import decision_signal, fuse_signals
from maq_api.db.models import AgentOutput, AnalysisRequest
from maq_api.services import analysis as analysis_module
from maq_api.services.api_agents import ProviderOutputError
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.factories import research_signal
from tests.fakes.mt5_server import SimulatedTerminal

ROOT = Path(__file__).resolve().parents[3]
AGENTS = ("gpt", "claude", "gemini", "deepseek")
ACTIONS = ("BUY", "HOLD", "SELL")
TERMINAL = {"completed", "partial", "failed", "discarded", "expired", "interrupted"}


@pytest.fixture(scope="module")
def shipped() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load((ROOT / "config" / "fusion_config.yaml").read_text())
    # the values this file was written against (operator decisions 2026-11-18 / 2026-11-19)
    assert config["models"] == list(AGENTS)
    assert config["quorum"] == {"normalize_by_configured_models": True, "min_agreeing_agents": 2}
    assert config["regime_agreement"]["min_agreement_ratio"] == 0.66
    assert config["voting"]["thresholds"]["buy"] == 0.35
    return config


def vote(
    model: str, action: str, regime: str = "trending_down", confidence: float = 0.7
) -> dict[str, Any]:
    return {
        "model": model,
        "action": action,
        "confidence": confidence,
        "context": {"regime": regime},
    }


# =========================================================================== fusion engine alone
def test_every_failure_subset_and_vote_combination_keeps_the_invariants(
    shipped: dict[str, Any],
) -> None:
    """All 4^4 = 256 per-agent outcomes (BUY / HOLD / SELL / failed), each with a shared regime and
    with one dissenting regime: a direction needs >= 2 RESPONDING agents voting for it, a score
    over the threshold computed with the CONFIGURED weight (1.0) as the denominator, and the
    regime gate. A failed agent contributes nothing: no score, no count, no regime."""
    checked = 0
    for outcome in itertools.product((*ACTIONS, None), repeat=len(AGENTS)):
        for split_regime in (False, True):
            signals = [vote(model, action, "ranging" if split_regime and i == 0 else "trending_down")
                       for i, (model, action) in enumerate(zip(AGENTS, outcome, strict=True))
                       if action is not None]  # fmt: skip
            if not signals:
                with pytest.raises(ValueError):  # all failed: there is nothing to fuse
                    fuse_signals(signals, shipped)
                continue
            fused = fuse_signals(signals, shipped)
            checked += 1
            counts = {a: sum(1 for s in signals if s["action"] == a) for a in ACTIONS}
            assert fused["counts"] == counts
            assert sum(fused["counts"].values()) == len(signals)  # never more votes than answers
            score = (counts["BUY"] - counts["SELL"]) * 0.25 / 1.0
            assert fused["directional_score"] == pytest.approx(score)
            assert fused["quorum"]["responding_weight"] == pytest.approx(0.25 * len(signals))
            assert fused["quorum"]["normalized_by"] == "configured_models"
            action = fused["action"]
            if action != "HOLD":
                assert counts[action] >= 2
                assert abs(score) >= 0.35 and (score > 0) == (action == "BUY")
                assert fused["regime_ok"] is True and fused["regime_agreement_ratio"] >= 0.66
            assert decision_signal(fused)["action"] == action  # downstream sees the fused action
    assert checked == 2 * (4**4 - 1)


@pytest.mark.parametrize("failed", [1, 2, 3])
def test_failed_providers_are_absent_not_hold_and_not_directional(
    shipped: dict[str, Any], failed: int
) -> None:
    """1, 2 or 3 providers failing: the result equals fusing the answers alone, and no unanimous
    direction of the failed agents could ever be added back (they are simply not there)."""
    answers = [vote(m, "SELL") for m in AGENTS[failed:]]
    fused = fuse_signals(answers, shipped)
    assert fused["counts"]["SELL"] == len(answers) and fused["counts"]["BUY"] == 0
    expected = "SELL" if len(answers) >= 2 else "HOLD"  # quorum: 2 agreeing agents
    assert fused["action"] == expected
    assert fused["directional_score"] == pytest.approx(-0.25 * len(answers))


def test_a_single_survivor_never_trades(shipped: dict[str, Any]) -> None:
    """With equal weights 0.25 one vote scores 0.25; even with a weight >= 0.35 the quorum of 2
    would refuse it (``test_fusion_engine.test_quorum_refuses_a_single_vote...``)."""
    for action in ("BUY", "SELL"):
        fused = fuse_signals([vote("deepseek", action, confidence=1.0)], shipped)
        # |score| = 0.25 < 0.35 already: HOLD by threshold, so the quorum flag is not even needed
        assert fused["action"] == "HOLD" and abs(fused["directional_score"]) == 0.25
        assert decision_signal(fused)["action"] == "HOLD"
        assert decision_signal(fused)["volume"] == 0.0


@pytest.mark.parametrize("bad", ["buy", "Sell", "LONG", "", None, 1])
def test_an_unknown_action_is_refused_never_coerced(shipped: dict[str, Any], bad: Any) -> None:
    with pytest.raises(ValueError, match="Unsupported action"):
        fuse_signals([vote("gpt", "SELL"), vote("claude", "SELL"), {**vote("gemini", "SELL"),
                                                                    "action": bad}], shipped)  # fmt: skip


def test_regime_gate_counts_responding_agents_only(shipped: dict[str, Any]) -> None:
    """Pinned semantics (documented, not changed): the gate's denominator is the agents that
    answered with a regime. Two SELL (trending_down) + one HOLD (ranging) pass 2/3 when the fourth
    agent failed, but not 2/4 when it answered HOLD (ranging)."""
    three = [vote("gpt", "SELL"), vote("claude", "SELL"), vote("gemini", "HOLD", "ranging")]
    fused = fuse_signals(three, shipped)
    assert fused["action"] == "SELL" and fused["regime_agreement_ratio"] == pytest.approx(2 / 3)
    four = [*three, vote("deepseek", "HOLD", "ranging")]
    fused = fuse_signals(four, shipped)
    assert fused["action"] == "HOLD" and fused["regime_ok"] is False
    assert fused["directional_score"] == pytest.approx(-0.5)  # the score alone would have traded


def test_a_dissenters_failure_can_turn_hold_into_a_direction(shipped: dict[str, Any]) -> None:
    """Pinned semantics (documented, not changed): failures abstain, so losing the one dissenting
    vote raises the score of the rest. 2 SELL + 1 BUY + 1 HOLD = -0.25 (HOLD); with the BUY agent
    failed, 2 SELL + 1 HOLD = -0.50 (SELL). Still >= 2 agreeing agents, never a failed vote."""
    full = [vote("gpt", "SELL"), vote("claude", "SELL"), vote("gemini", "BUY"),
            vote("deepseek", "HOLD")]  # fmt: skip
    assert fuse_signals(full, shipped)["action"] == "HOLD"
    degraded = [s for s in full if s["model"] != "gemini"]
    fused = fuse_signals(degraded, shipped)
    assert fused["action"] == "SELL" and fused["counts"]["SELL"] == 2


# =========================================================================== analysis pipeline
class Agent:
    """A fake provider: answers, raises, sleeps or returns malformed output. Never calls anything."""

    def __init__(self, name: str, action: str = "HOLD", regime: str = "trending_down", *,
                 error: Exception | None = None, sleep: float = 0.0, output: Any = None,
                 usage: dict[str, int] | None = None) -> None:  # fmt: skip
        self.name, self.model = name, f"fake-{name}"
        self.action, self.regime, self.error, self.sleep = action, regime, error, sleep
        self.output, self.usage = output, usage
        self.calls = 0
        self.last_usage: dict[str, int] | None = None

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        if self.sleep:
            time.sleep(self.sleep)
        if self.error is not None:
            self.last_usage = self.usage  # what ApiSignalAgent does with a billed cut-off
            raise self.error
        if self.output is not None:
            return self.output  # type: ignore[no-any-return]
        self.last_usage = self.usage
        return research_signal(model=self.name, action=self.action, confidence=0.7,
                               context={"regime": self.regime})  # fmt: skip


@pytest.fixture
def run(make_client: Callable[..., TestClient],
        monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., dict[str, Any]]]:  # fmt: skip
    """``run(*agents)``: one confirmed paid research run with these fake agents; returns the
    finished request, the run detail and the agent objects."""

    def go(*agents: Agent, timeouts: dict[str, float] | None = None) -> dict[str, Any]:
        now = datetime.now(UTC).replace(microsecond=0)
        sim = SimulatedTerminal(now=now)
        sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
        sim.set_rates("EURUSD", [1.08 + i * 0.0001 for i in range(120)],
                      start=int(now.timestamp()) - 60 * 120)  # fmt: skip
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)),
                             paid_analysis_enabled=True, instruments=("EURUSD",))  # fmt: skip
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        by_name = {a.name: a for a in agents}
        service._factory = lambda mode, ids: [by_name[i] for i in ids]
        monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(AGENTS))
        if timeouts is not None:
            monkeypatch.setattr(analysis_module, "TIMEOUT_GRACE_SECONDS", 0)
            monkeypatch.setattr(service, "provider_timeouts", lambda: timeouts)
        client.post("/api/v1/gateway/diagnostics")
        created = client.post("/api/v1/analysis/requests", json={
            "instrument": "EURUSD", "timeframe": "M15", "mode": "research",
            "agents": [a.name for a in agents]}).json()  # fmt: skip
        confirmed = client.post(f"/api/v1/analysis/requests/{created['id']}/confirm", json={
            "confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert confirmed.status_code == 200, confirmed.text
        deadline, body = time.monotonic() + 15, {}
        while time.monotonic() < deadline:
            body = client.get(f"/api/v1/analysis/requests/{created['id']}").json()
            if body["state"] in TERMINAL:
                break
            time.sleep(0.02)
        assert body["state"] in TERMINAL, body
        detail = (client.get(f"/api/v1/analysis-runs/{body['run_id']}").json()
                  if body.get("run_id") else None)  # fmt: skip
        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            request = db.get(AnalysisRequest, created["id"])
            assert request is not None
            paper = (request.provenance or {}).get("paper_trade")
            outputs = {o.agent_id: (o.status, o.action, o.tokens_out)
                       for o in db.scalars(select(AgentOutput))}  # fmt: skip
        return {"request": body, "detail": detail, "paper": paper, "outputs": outputs,
                "agents": by_name}  # fmt: skip

    yield go


def fusion_of(result: dict[str, Any]) -> dict[str, Any]:
    fusion = result["detail"]["fusion"]
    assert fusion is not None
    return fusion  # type: ignore[no-any-return]


def test_errors_timeouts_cut_offs_and_malformed_output_never_vote(
    run: Callable[..., dict[str, Any]],
) -> None:
    """Three agents fail in three different ways, all wanting SELL had they answered; the one
    survivor votes SELL. Quorum (2) is not met: HOLD, no PAPER position."""
    result = run(
        Agent("gpt", "SELL"),
        Agent("claude", error=RuntimeError("provider HTTP 500")),
        Agent("gemini", sleep=1.5),  # timed out (limit 0.3 s)
        Agent("deepseek", error=ProviderOutputError("the answer was cut off (finish_reason: length)"),
              usage={"prompt_tokens": 9000, "completion_tokens": 8192}),
        timeouts={"gpt": 5, "claude": 5, "gemini": 0.3, "deepseek": 5},
    )  # fmt: skip
    assert result["request"]["state"] == "partial"
    assert result["request"]["progress"]["agents"] == {
        "gpt": "done", "claude": "failed", "gemini": "timeout", "deepseek": "failed"}  # fmt: skip
    fusion = fusion_of(result)
    assert fusion["action"] == "HOLD"
    assert fusion["details"]["counts"] == {"BUY": 0, "HOLD": 0, "SELL": 1}
    assert fusion["directional_score"] == pytest.approx(-0.25)  # 1 vote / configured weight 1.0
    assert result["detail"]["signal"]["final_action"] == "HOLD"
    assert result["paper"] == {"opened": False, "reason": "the final signal is HOLD", "reason_code": "final_hold"}
    outputs = result["outputs"]
    assert outputs["gpt"][:2] == ("ok", "SELL")
    for name, status in (("claude", "error"), ("gemini", "timeout"), ("deepseek", "error")):
        assert outputs[name][0] == status and outputs[name][1] is None  # no action stored
    assert outputs["deepseek"][2] == 8192  # the billed cut-off keeps its tokens (cost estimate)
    assert all(agent.calls == 1 for agent in result["agents"].values())  # never retried


@pytest.mark.parametrize("bad", [
    {"action": "MAYBE"}, {"confidence": 0.9}, "SELL", None, ["SELL"],
])  # fmt: skip
def test_unparseable_output_is_an_error_not_a_vote(
    run: Callable[..., dict[str, Any]], bad: Any
) -> None:
    result = run(Agent("gpt", "SELL"), Agent("claude", output=bad if bad is not None else 0))
    assert result["request"]["state"] == "partial"
    assert "invalid output" in result["request"]["error"]
    assert fusion_of(result)["details"]["counts"] == {"BUY": 0, "HOLD": 0, "SELL": 1}
    assert result["outputs"]["claude"][:2] == ("error", None)
    assert fusion_of(result)["action"] == "HOLD"


def test_a_lowercase_action_fails_closed(run: Callable[..., dict[str, Any]]) -> None:
    """Pinned (documented): ``_call_once`` accepts 'sell' (case-insensitive check) but the fusion
    engine refuses it, so the whole fusion fails and nothing trades. API agents never get here:
    the output schema's enum is upper case and is validated before the signal is returned."""
    sell = research_signal(model="claude", action="sell", context={"regime": "trending_down"})
    result = run(Agent("gpt", "SELL"), Agent("claude", output=sell), Agent("gemini", "SELL"))
    assert "Unsupported action" in result["request"]["error"]
    assert result["detail"]["fusion"] is None and result["detail"]["signal"] is None
    assert result["paper"] is None  # no PAPER attempt after a fusion error


def test_all_providers_failing_gives_no_decision_and_no_trade(
    run: Callable[..., dict[str, Any]],
) -> None:
    result = run(*(Agent(name, error=RuntimeError("down")) for name in AGENTS))
    assert result["request"]["state"] == "failed"
    assert result["detail"]["fusion"] is None and result["detail"]["signal"] is None
    assert result["paper"] is None
    assert {status for status, _, _ in result["outputs"].values()} == {"error"}


@pytest.mark.parametrize("failing, expected", [
    (0, "SELL"),  # 4 SELL
    (1, "SELL"),  # 3 SELL + 1 failed
    (2, "SELL"),  # 2 SELL + 2 failed: quorum 2 met, score -0.50
    (3, "HOLD"),  # 1 SELL + 3 failed: quorum not met
    (4, None),    # all failed: no fusion at all
])  # fmt: skip
def test_one_to_four_providers_failing(run: Callable[..., dict[str, Any]], failing: int,
                                       expected: str | None) -> None:  # fmt: skip
    agents = [Agent(name, error=RuntimeError("down")) if i < failing else Agent(name, "SELL")
              for i, name in enumerate(AGENTS)]  # fmt: skip
    result = run(*agents)
    if expected is None:
        assert result["detail"]["fusion"] is None and result["paper"] is None
        return
    fusion = fusion_of(result)
    assert fusion["action"] == expected
    assert fusion["details"]["counts"]["SELL"] == len(AGENTS) - failing
    assert sum(fusion["details"]["counts"].values()) == len(AGENTS) - failing
    assert fusion["directional_score"] == pytest.approx(-0.25 * (len(AGENTS) - failing))
    if expected == "HOLD":
        assert result["paper"] == {"opened": False, "reason": "the final signal is HOLD", "reason_code": "final_hold"}


def test_the_regime_gate_with_a_failed_provider(run: Callable[..., dict[str, Any]]) -> None:
    """2 SELL + 1 HOLD with three regimes 2:1 and one failed agent -> 2/3 >= 0.66 passes (SELL);
    the same with the regimes split 1:1:1 fails the gate -> HOLD."""
    passed = run(Agent("gpt", "SELL"), Agent("claude", "SELL"), Agent("gemini", "HOLD", "ranging"),
                 Agent("deepseek", error=RuntimeError("down")))  # fmt: skip
    assert fusion_of(passed)["action"] == "SELL" and fusion_of(passed)["regime_ok"] is True
    split = run(Agent("gpt", "SELL", "trending_down"), Agent("claude", "SELL", "volatile"),
                Agent("gemini", "HOLD", "ranging"), Agent("deepseek", error=RuntimeError("down")))  # fmt: skip
    assert fusion_of(split)["action"] == "HOLD" and fusion_of(split)["regime_ok"] is False
    assert split["paper"] == {"opened": False, "reason": "the final signal is HOLD", "reason_code": "final_hold"}
