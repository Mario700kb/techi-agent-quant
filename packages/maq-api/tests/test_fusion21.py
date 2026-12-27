"""AI Fusion 2.1: the management question inside the scheduled request, trailing and AI policies, the MARKET / LIMIT pair
and the controlled activation. Mocked providers, a simulated terminal and synthetic quotes only."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from maq_api.db.models import (
    AgentOutput,
    AiTradePlan,
    AnalysisRun,
    ConfigAuditEvent,
    ConfigVersion,
    DashboardSetting,
    Fusion2Event,
    ShadowExperiment,
    ShadowPosition,
    SignalPaperTrade,
)
from maq_api.fusion2 import (
    activation,
    costs,
    flags,
    position_advice,
    resources,
    results,
    s0,
    shadow,
)
from maq_api.fusion2 import position_manager as pm
from maq_api.scheduling import settings as modes
from maq_api.scheduling import state_aware
from maq_api.scheduling.gate import Decision
from maq_api.services import ai_costs, analysis, api_agents
from maq_api.services.analysis_schedule import MT5_PROFILE
from tests.factories import research_signal

from .test_fusion2_engine import T0, parsed, position, quote
from .test_fusion2_integration import ALL, NAMES, Desk, desk, reauth, record_run, switch  # noqa: F401
from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401

PRICE = ai_costs.Price(1.0, 5.0, "test")
BASE = "/api/v1/fusion2"


def test_the_protocols_of_the_previous_release_are_unchanged() -> None:
    """The sha256 values deployed with v03.23.0: a changed text would be a new experiment."""
    assert shadow.protocol_sha256(shadow.EXIT_EXPERIMENT) == (
        "459d5a9c79c61addaf67e8a3b076df1d88a53ca9267e8866583720e7be4c2854")  # fmt: skip
    assert shadow.protocol_sha256(shadow.PLAN_EXPERIMENT) == (
        "03f87d272632e2591e3b173ddf3af09e679747df3c1dc3c71fb745b3701598ea")  # fmt: skip
    assert activation.plan_sha256() == activation.plan_sha256()


# ================================================================ position policies
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_the_trailing_stop_arms_at_one_r_follows_in_steps_and_never_loosens(side: str) -> None:
    sign = 1 if side == "BUY" else -1
    held = position(side)
    assert pm.step(held, quote(1000 + sign * 9.9, side), policy="P5").stop_moved is None
    armed = pm.step(held, quote(1000 + sign * 12, side), policy="P5").position
    assert armed.stop == pytest.approx(1000 + sign * 2) and armed.trail_distance == 10.0
    small = pm.step(armed, quote(1000 + sign * 12.5, side, 2), policy="P5")
    assert small.stop_moved is None and small.position.state_version == armed.state_version
    back = pm.step(armed, quote(1000 + sign * 5, side, 2), policy="P5")
    assert back.stop_moved is None and back.close_reason is None
    up = pm.step(armed, quote(1000 + sign * 20, side, 2), policy="P5").position
    assert up.stop == pytest.approx(1000 + sign * 10)
    out = pm.step(up, quote(1000 + sign * 9, side, 3), policy="P5")
    assert out.close_reason == "stop_loss" and out.exit_price == 1000 + sign * 9


def test_proposed_protection_is_checked_and_is_never_a_hidden_close() -> None:
    def propose(now: float, **protection: Any) -> pm.Step:
        advice = parsed(action="PROTECT", protection=protection)
        return pm.step(position(), quote(now), policy="P-AI", recommendation=advice)

    close = propose(1005.0, kind="stop", price=1004.0)  # 0.1 R away: two agents must not be able to close
    assert close.stop_moved is None and "protection_refused:proposed_stop_too_close" in close.notes
    assert propose(1005.0, kind="trail", distance=0.5).stop_moved is None
    assert propose(1005.0, kind="stop", price=985.0).stop_moved is None  # wider than the stop
    assert propose(1005.0, kind="stop", price=999.0).position.stop == 999.0
    trail = propose(1005.0, kind="trail", distance=5.0).position
    assert trail.stop == 1000.0 and trail.trail_distance == 5.0
    assert pm.step(trail, quote(1010.0, minutes=2), policy="P-AI").position.stop == 1005.0
    # the deterministic stop at the same quote stays the reason
    both = pm.step(position(), quote(989.0), policy="P-AI", recommendation=parsed())
    assert both.close_reason == "stop_loss"


# ================================================================ the combined request
def managed(agent: str, **change: Any) -> Any:
    """Answers the second question like a model would: it copies the ids from the section it was sent."""

    class Manager(FakeAgent):
        def __init__(self) -> None:
            super().__init__(agent, "HOLD", 0.4)
            self.extra_section: str | None = None
            self.extra_key: str | None = None
            self.last_extra: Any = None
            self.sections: list[str | None] = []

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            self.sections.append(self.extra_section)
            if self.extra_section is not None:
                facts = json.loads(self.extra_section.partition("(JSON): ")[2])
                self.last_extra = {
                    "position_id": facts["position_id"], "expected_state_version": facts["state_version"],
                    "action": "CLOSE", "reason": "synthetic", "confidence": 0.8, "protection": None, **change}  # fmt: skip
            return super().generate_signal(snapshot)

    return Manager()


def paper_trade(client: TestClient, instrument: str = "EURUSD") -> str:
    now = datetime.now(UTC)
    with db(client).session() as session:
        trade = SignalPaperTrade(
            engine="mt5", instrument=instrument, side="BUY", volume=0.1, entry_price=1.085, stop_loss=1.075,
            take_profit=1.115, risk_money=100.0, status="open", opened_at=now - timedelta(minutes=30),
            expires_at=now + timedelta(hours=2),
            details={"sizing_version": 2, "tick_size": 0.00001, "tick_value_used": 1.0, "commission_per_lot": 0.0},
        )  # fmt: skip
        session.add(trade)
        session.flush()
        return str(trade.id)


@pytest.fixture
def asked(build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:  # noqa: F811
    """The running analysis service with the question switched on (the synthetic terminal trades EURUSD)."""
    monkeypatch.setattr(position_advice, "INSTRUMENT", "EURUSD")
    monkeypatch.setattr(ai_costs, "prices", lambda _db: {f"fake-{n}": PRICE for n in NAMES})

    def make(*on: str, **special: Any) -> tuple[TestClient, Factory]:
        factory = Factory(**{n: special.get(n) or managed(n) for n in NAMES})
        client = build(factory, fusion2_capabilities=ALL)
        switch(client, *(on or (flags.SHADOW_PAPER, flags.POSITION_MANAGEMENT, flags.POSITION_INTELLIGENCE)))
        return client, factory

    return make


def last_run(client: TestClient) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    with db(client).session() as session:
        run = session.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at.desc())).first()
        assert run is not None
        return dict(run.provenance or {}), [dict(o.payload or {}) for o in run.outputs]


def events(client: TestClient, name: str) -> list[dict[str, Any]]:
    with db(client).session() as session:
        return [
            e.details or {}
            for e in session.scalars(select(Fusion2Event).where(Fusion2Event.event == name))
        ]


def test_all_four_agents_are_asked_once_in_the_same_request_and_the_baseline_stays(asked: Any) -> None:
    client, factory = asked()
    trade = paper_trade(client)
    run_research(client, NAMES)
    assert [a.calls for a in factory.agents.values()] == [1, 1, 1, 1]
    sections = {a.sections[0] for a in factory.agents.values()}  # type: ignore[attr-defined]
    assert len(sections) == 1 and None not in sections  # the same text for everybody
    facts, payloads = last_run(client)
    record = facts["position_management"]
    assert record["requested"] is True and record["ledger"] == "baseline" and record["usable"] == 4
    assert (record["action"], record["code"]) == ("CLOSE", "consensus")
    assert all("position_management" not in p for p in payloads)  # never part of the entry answer
    (advice,) = events(client, "management_advice")
    assert advice["managed_id"] == trade and advice["answers"]["gemini"]["action"] == "CLOSE"
    with db(client).session() as session:  # advice only
        assert session.get(SignalPaperTrade, trade).status == "open"  # type: ignore[union-attr]
    body = client.get(f"{BASE}/agents").json()
    assert body["management"]["enabled"] is False  # the read model counts XAUUSD runs only


@pytest.mark.parametrize("case", ["off", "no_position", "cost_limit", "no_price", "broken"])
def test_without_the_question_the_request_is_the_baseline_request(
    asked: Any, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    client, factory = asked(*((flags.SHADOW_PAPER,) if case == "off" else ()))
    if case != "no_position":
        paper_trade(client)
    if case == "cost_limit":
        monkeypatch.setattr(position_advice, "MAX_ADDED_USD_PER_DAY", 0.0001)
    if case == "no_price":
        monkeypatch.setattr(ai_costs, "prices", lambda _db: {})
    if case == "broken":
        monkeypatch.setattr(position_advice, "prepare", lambda *a, **k: 1 / 0)
    assert run_research(client, NAMES)["state"] == "completed"
    assert all(a.sections == [None] for a in factory.agents.values())  # type: ignore[attr-defined]
    record = last_run(client)[0].get("position_management")
    reason = {"cost_limit": "added_cost_limit", "no_price": "price_unknown", "broken": "not_built"}.get(case)
    assert record is None if reason is None else record["requested"] is False and record["reason"] == reason
    assert events(client, "management_advice") == []


def test_stale_wrong_malformed_and_missing_advice_never_counts(asked: Any) -> None:
    client, _ = asked(
        gpt=managed("gpt", position_id="another"), claude=managed("claude", expected_state_version=7),
        gemini=managed("gemini", volume=2.0), deepseek=FakeAgent("deepseek", error="HTTP 503"),
    )  # fmt: skip
    paper_trade(client)
    # one agent without the second question: nobody is asked, the cycle itself is untouched
    assert run_research(client, NAMES)["state"] == "partial"
    assert last_run(client)[0]["position_management"]["reason"] == "transport_unsupported"
    failing = managed("deepseek")
    failing.error = "HTTP 503"
    client.app.state.context.analysis._factory.agents["deepseek"] = failing  # type: ignore[attr-defined]
    run_research(client, NAMES)
    record = last_run(client)[0]["position_management"]
    assert record["answers"] == {"gpt": "wrong_position", "claude": "stale_state_version",
                                 "gemini": "invalid_response", "deepseek": "missing_response"}  # fmt: skip
    assert record["action"] is None and record["usable"] == 0


def test_the_daily_added_cost_is_summed_over_the_recorded_runs(asked: Any) -> None:
    client, _ = asked()
    paper_trade(client)
    run_research(client, NAMES)
    run_research(client, NAMES)
    each = last_run(client)[0]["position_management"]["estimated_added_usd"]
    with db(client).session() as session:
        assert position_advice.added_today(session, datetime.now(UTC)) == pytest.approx(2 * each, rel=0.05)
        rounds = position_advice.rounds(session, datetime.now(UTC) - timedelta(hours=1))
    assert len(rounds) == 2 and 0 < each < 0.05


@pytest.mark.parametrize("compact", [False, True])
def test_every_provider_transport_appends_the_section_and_returns_the_plain_entry_answer(
    monkeypatch: pytest.MonkeyPatch, compact: bool
) -> None:
    from maq_api.services.ai_context import RequestFormat
    from maq_core.config import load_config

    from .conftest import REPO_ROOT

    seen: list[tuple[str, str]] = []
    entry = research_signal(symbol="XAUUSD", action="HOLD")
    question = {"position_id": "p", "action": "KEEP"}

    def complete(system: str, prompt: str) -> api_agents.ApiCall:
        seen.append((system, prompt))
        return api_agents.ApiCall(json.dumps({**entry, position_advice.KEY: question}), "m", None, {})

    monkeypatch.setattr(api_agents, "completion_for", lambda *a, **k: complete)
    accounts = {n: api_agents.ResolvedAccount(n, n, "m", 30, "not-a-key") for n in NAMES}
    agents = analysis.build_provider_agents(load_config(REPO_ROOT / "config", {}), NAMES, str(REPO_ROOT),
                                            accounts=accounts, request_format=RequestFormat(compact))  # fmt: skip
    snapshot = {"symbol": "XAUUSD", "rates": [{"close": 1.0}, {"close": 2.0}]}
    for agent in agents:
        agent.generate_signal(dict(snapshot))
        agent.extra_section, agent.extra_key = "\nSECOND", position_advice.KEY  # type: ignore[attr-defined]
        answer = agent.generate_signal(dict(snapshot))
        (system, plain), (system_again, extended) = seen[-2:]
        assert system == system_again and extended == plain + "\nSECOND"  # the baseline text is an exact prefix
        assert position_advice.KEY not in answer and answer["action"] == "HOLD"
        assert agent.last_extra == question  # type: ignore[attr-defined]
    assert len(agents) == 4 and len(seen) == 8


@pytest.mark.parametrize("block", ['{"action": KEEP}', '{"reason": "said "no""}', '<object>', '{"action": "KEEP", }, x'])
def test_an_unreadable_second_block_never_costs_the_entry_answer(monkeypatch: pytest.MonkeyPatch, block: str) -> None:
    from maq_core.config import load_config

    from .conftest import REPO_ROOT

    entry = json.dumps(research_signal(symbol="XAUUSD", action="BUY"))
    text = entry[:-1] + f', "{position_advice.KEY}": {block}}}'
    monkeypatch.setattr(api_agents, "completion_for", lambda *a, **k: lambda *_: api_agents.ApiCall(text, "m", None, {}))
    account = {"claude": api_agents.ResolvedAccount("c", "claude", "m", 30, "not-a-key")}
    (agent,) = analysis.build_provider_agents(load_config(REPO_ROOT / "config", {}), ["claude"], str(REPO_ROOT),
                                              accounts=account)  # fmt: skip
    agent.extra_section, agent.extra_key = "?", position_advice.KEY  # type: ignore[attr-defined]
    answer = agent.generate_signal({"symbol": "XAUUSD"})
    assert answer["action"] == "BUY" and position_advice.KEY not in answer
    agent.extra_key = None  # type: ignore[attr-defined]
    with pytest.raises(api_agents.MalformedResponseError):  # without the question the rule is the old one
        agent.generate_signal({"symbol": "XAUUSD"})


@pytest.mark.parametrize("written", [".55", "+0.55", "55%", "0,55", "1/2", "unknown", "0.5 // no view", "0.5, // no view\n", "\n .55", ""])
@pytest.mark.parametrize("after", ["", ', "note": "p, {x}"'])
def test_a_badly_written_probability_never_costs_the_vote(monkeypatch: pytest.MonkeyPatch, written: str, after: str) -> None:
    from maq_core.config import load_config

    from .conftest import REPO_ROOT

    entry = json.dumps(research_signal(symbol="XAUUSD", action="BUY"))[:-1]
    if written.endswith("\n"):
        after = after.removeprefix(",")  # the comma stands before the comment
    said = {"text": f'{entry}, "{analysis.PROBABILITY_KEY}": {written}{after}}}'}
    monkeypatch.setattr(api_agents, "completion_for", lambda *a, **k: lambda *_: api_agents.ApiCall(said["text"], "m", None, {}))
    account = {"claude": api_agents.ResolvedAccount("c", "claude", "m", 30, "not-a-key")}
    (agent,) = analysis.build_provider_agents(load_config(REPO_ROOT / "config", {}), ["claude"], str(REPO_ROOT),
                                              accounts=account)  # fmt: skip
    answer = agent.generate_signal({"symbol": "XAUUSD"})
    assert answer["action"] == "BUY" and analysis.PROBABILITY_KEY not in answer
    assert answer["ignored_fields"] == [analysis.PROBABILITY_KEY] and answer.get("note") == ("p, {x}" if after else None)
    said["text"] = said["text"].replace('"BUY"', "BUY", 1)  # nothing else is ever repaired
    with pytest.raises(api_agents.MalformedResponseError):
        agent.generate_signal({"symbol": "XAUUSD"})


def test_the_cut_finds_only_the_top_level_key() -> None:
    cut = api_agents.without_top_level_key
    assert cut('{"a": {"k": 1}, "s": "\\"k\\": 2", "k": ?}', "k") == '{"a": {"k": 1}, "s": "\\"k\\": 2"}'
    assert cut('{"a": "k"}', "k") is None and cut("no json", "k") is None


# ================================================================ shadow arms
def advise(desk: Desk, action: str, **extra: Any) -> dict[str, Any]:  # noqa: F811
    """One recorded management round about the open baseline position."""
    with desk.ctx.database.session() as session:
        trade = position_advice.open_trade(session)
        assert trade is not None
        row = position_advice.managed_row(session, trade.id)
        facts = position_advice.context(session, trade, row, None, desk.clock)
        ask = position_advice.Ask(trade.id, row.id if row else trade.id, "shadow" if row else "baseline",
                               facts["state_version"], "", facts, 0.0)  # fmt: skip
        answer = {"position_id": facts["position_id"], "expected_state_version": facts["state_version"],
                  "action": action, "reason": "r", "confidence": 0.7, **extra}  # fmt: skip
        return position_advice.record(session, ask, "run", dict.fromkeys(NAMES, answer), NAMES, now=desk.clock)


def arms(desk: Desk, key: str) -> dict[str, ShadowPosition]:  # noqa: F811
    return {r.arm: r for r in desk.rows(ShadowPosition) if r.experiment_key == key}


def test_ai_advice_acts_once_on_the_copy_and_never_on_the_baseline(desk: Desk) -> None:  # noqa: F811
    switch(desk.client, flags.POSITION_INTELLIGENCE)
    desk.start(shadow.AI_EXPERIMENT)
    desk.start(shadow.TRAIL_EXPERIMENT)
    desk.open()
    desk.poll(1006.0)
    assert advise(desk, "PROTECT", protection={"kind": "breakeven"})["code"] == "consensus"
    desk.poll(1006.0)
    desk.poll(1006.0)
    copy = arms(desk, shadow.AI_EXPERIMENT)["P-AI"]
    assert copy.state_version == 2 and copy.breakeven_done and copy.status == "open"
    applied = [e for e in desk.rows(Fusion2Event) if e.event == "management_applied"]
    assert len(applied) == 1 and applied[0].details["effect"] == "stop_moved"
    stale = advise(desk, "CLOSE", expected_state_version=1)
    assert stale["usable"] == 0 and stale["action"] is None
    assert advise(desk, "CLOSE")["action"] == "CLOSE"
    desk.poll(1007.0)
    both = arms(desk, shadow.AI_EXPERIMENT)
    assert (both["P-AI"].close_reason, both["P-AI"].exit_price) == ("ai_close", 1007.0)
    assert both["A0"].status == "open" and arms(desk, shadow.TRAIL_EXPERIMENT)["P5"].status == "open"
    trade = desk.rows(SignalPaperTrade)[0]
    assert trade.status == "open" and trade.stop_loss == both["A0"].stop
    # the copy is closed: later advice is about the baseline position and can act on nothing
    assert advise(desk, "CLOSE")["code"] == "consensus"
    desk.poll(1007.0)
    assert len([e for e in desk.rows(Fusion2Event) if e.event == "management_applied"]) == 2
    desk.poll(1012.0)
    trailing = arms(desk, shadow.TRAIL_EXPERIMENT)["P5"]
    assert trailing.stop == pytest.approx(1002.0, abs=0.3) and trailing.details["trail_distance"] > 0


def test_a_stop_loss_and_an_ai_close_at_the_same_quote_close_once(desk: Desk) -> None:  # noqa: F811
    switch(desk.client, flags.POSITION_INTELLIGENCE)
    desk.start(shadow.AI_EXPERIMENT)
    desk.open()
    desk.poll(1001.0)
    advise(desk, "CLOSE")
    desk.poll(980.0)
    both = arms(desk, shadow.AI_EXPERIMENT)
    assert {r.close_reason for r in both.values()} == {"stop_loss"} and both["A0"].details["evaluable"]


def test_an_unexplained_mismatch_stops_the_experiment_and_lost_quotes_do_not(desk: Desk) -> None:  # noqa: F811
    desk.start(shadow.A0_EXPERIMENT)
    desk.open()
    desk.poll(1001.0)
    with desk.ctx.database.session() as session:  # the baseline closes while no shadow poll sees it
        from maq_api.services import signal_paper

        signal_paper.evaluate(session, desk.ctx.recorder, desk.monitor, now=desk.clock + timedelta(hours=2))
    desk.clock += timedelta(hours=2)
    desk.poll(1001.0)
    assert desk.rows(ShadowExperiment)[0].status == "running"
    assert [e.event for e in desk.rows(Fusion2Event) if e.event in ("coverage_lost", "a0_mismatch")] == ["coverage_lost"]
    desk.open()
    desk.poll(1001.0)
    with desk.ctx.database.session() as session:
        # the copy is no longer the baseline's (a bulk statement: the row itself refuses the change)
        session.execute(update(ShadowPosition).where(ShadowPosition.status == "open").values(take_profit=1003.0))
    desk.poll(1004.0)
    desk.poll(980.0)
    (stopped,) = desk.rows(ShadowExperiment)
    assert stopped.status == "stopped" and "A0 did not reproduce" in stopped.stop_reason


def test_market_and_limit_use_the_same_decision_in_separate_arms(desk: Desk) -> None:  # noqa: F811
    desk.start(shadow.ENTRY_EXPERIMENT)
    record_run(desk, {"type": "limit", "price": 995.0})
    desk.poll(1000.0)
    desk.poll(1000.0)
    zero = arms(desk, shadow.ENTRY_EXPERIMENT)
    assert set(zero) == {"E0"} and zero["E0"].entry_price == 1000.2  # at the ask, whatever was proposed
    desk.poll(994.0)
    pair = arms(desk, shadow.ENTRY_EXPERIMENT)
    assert pair["E1"].entry_price == 995.0 and pair["E1"].pair_id == pair["E0"].pair_id
    record_run(desk, {"type": "market", "price": None})  # both arms take it while the first pair is open
    desk.poll(1000.0)
    desk.poll(1000.0)
    market = [r for r in desk.rows(ShadowPosition) if r.pair_id != pair["E0"].pair_id]
    assert {r.arm for r in market} == {"E0", "E1"} and len({(r.entry_price, r.volume, r.stop) for r in market}) == 1
    assert desk.rows(SignalPaperTrade) == []
    with desk.ctx.database.session() as session:
        seen = results.entry_pairs(session, shadow.ENTRY_EXPERIMENT)
    assert seen["technical"]["limit_fill_rate"] == 1.0 and seen["technical"]["entry_improvement_r_median"] >= 0
    assert seen["comparison"]["mean_difference_r"] is None and seen["arms"] is None  # blinded


def test_a_paused_experiment_takes_nothing_new_and_finishes_what_is_open(desk: Desk) -> None:  # noqa: F811
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.start(shadow.ENTRY_EXPERIMENT)
    first = desk.open()
    desk.poll(1001.0)
    record_run(desk, {"type": "limit", "price": 990.0})
    desk.poll(1001.0)
    for key in (shadow.EXIT_EXPERIMENT, shadow.ENTRY_EXPERIMENT):
        answer = desk.client.post(f"{BASE}/experiments/{key}/pause", json={"reason": "test pause"})
        assert answer.status_code == 200
    assert [r.reason for r in desk.rows(AiTradePlan)] == ["experiment_paused"]
    desk.poll(980.0)
    assert {r.status for r in desk.rows(ShadowPosition) if r.pair_id == first} == {"closed"}
    desk.open()
    record_run(desk, {"type": "market", "price": None})
    desk.poll(1000.5)
    desk.poll(1000.5)
    assert len(arms(desk, shadow.EXIT_EXPERIMENT)) == 2 and len(desk.rows(AiTradePlan)) == 1
    status = {e["key"]: e["status"] for e in desk.client.get(f"{BASE}/overview").json()["shadow"]}
    assert status[shadow.EXIT_EXPERIMENT] == "paused"
    resume = f"{BASE}/experiments/{shadow.EXIT_EXPERIMENT}/resume"
    assert desk.client.post(resume, json={}).status_code == 403
    assert desk.client.post(resume, json=reauth(desk.client)).status_code == 200


def test_a_pair_with_missing_quotes_is_not_compared(desk: Desk) -> None:  # noqa: F811
    desk.start(shadow.ENTRY_EXPERIMENT)
    record_run(desk, {"type": "market", "price": None})
    desk.poll(1000.0)
    desk.poll(1000.0)
    desk.poll(980.0, seconds=1200)  # both arms close at the first quote after the gap
    record_run(desk, {"type": "market", "price": None})
    desk.poll(1000.0)
    desk.poll(1000.0)
    desk.poll(980.0)
    with desk.ctx.database.session() as session:
        seen = results.entry_pairs(session, shadow.ENTRY_EXPERIMENT)
    assert seen["technical"]["not_comparable"] == 1 and seen["comparison"]["evaluable_pairs"] == 1


def test_a_pause_before_the_first_quote_opens_neither_arm(desk: Desk) -> None:  # noqa: F811
    desk.start(shadow.ENTRY_EXPERIMENT)
    record_run(desk, {"type": "limit", "price": 995.0})
    desk.poll(1000.0)
    desk.client.post(f"{BASE}/experiments/{shadow.ENTRY_EXPERIMENT}/pause", json={"reason": "test pause"})
    desk.poll(994.0)
    assert desk.rows(ShadowPosition) == []


def test_low_disk_pauses_the_collection_and_not_the_baseline(
    desk: Desk, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    desk.start(shadow.EXIT_EXPERIMENT)
    desk.open()
    monkeypatch.setattr(resources, "CHECK_SECONDS", -1.0)
    monkeypatch.setattr(resources, "free_gb", lambda: 4.0)
    desk.poll(1001.0)
    assert desk.rows(ShadowPosition) == []
    monkeypatch.setattr(resources, "free_gb", lambda: 5.5)  # above the pause limit, below the resume limit
    assert resources.collection_paused() is True
    desk.poll(980.0)
    assert desk.rows(SignalPaperTrade)[0].close_reason == "stop_loss"
    monkeypatch.setattr(resources, "free_gb", lambda: 8.0)
    assert resources.collection_paused() is False


# ================================================================ activation
def cycle(desk: Desk, at: datetime, *, mode: str = "parallel", valid: int = 4, asked: dict[str, str] | None = None,  # noqa: F811
          attempts: int = 1) -> None:  # fmt: skip
    """A recorded real cycle (synthetic facts)."""
    facts: dict[str, Any] = {"timing": {"providers_mode": mode, "providers_wall_ms": 12000.0},
                             "calls": [{"agent": n, "attempts": attempts} for n in NAMES]}  # fmt: skip
    if asked is not None:
        facts[position_advice.KEY] = {"requested": True, "estimated_added_usd": 0.006, "answers": asked}
    with desk.ctx.database.session() as session:
        run = AnalysisRun(source_key=f"c:{at.isoformat()}:{mode}", source="operator", data_origin="demo", instrument="XAUUSD",
                          timeframe="M15", started_at=at, completed_at=at, status="completed", simulated=False,
                          duration_ms=15000.0, provenance=facts)  # fmt: skip
        for i, name in enumerate(NAMES):
            run.outputs.append(AgentOutput(agent_id=name, status="ok" if i < valid else "timeout", latency_ms=5000.0,
                                           cost_usd=0.01, tokens_in=100, tokens_out=50))  # fmt: skip
        session.add(run)


@pytest.fixture
def live(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Desk:
    """An app like production: everything allowed by the server, nothing switched on, the schedule enabled."""
    client = make_client(fusion2_capabilities=ALL, background_tasks=False)
    with db(client).session() as session:
        session.add(DashboardSetting(key=MT5_PROFILE.config_key, value={"enabled": True, "max_runs_per_day": 44}))
        session.add(DashboardSetting(key=modes.SETTINGS_KEY, value={"dry_run": False}))
    monkeypatch.setattr(resources, "free_gb", lambda: 12.0)
    monkeypatch.setattr(resources, "CHECK_SECONDS", -1.0)
    return Desk(client, monkeypatch)


def approve(live: Desk, **change: Any) -> Any:
    body = {"plan_sha256": activation.plan_sha256(), "data_use_confirmed": True, **reauth(live.client), **change}
    return live.client.post(f"{BASE}/activation/start", json=body)


def stages(live: Desk, at: datetime | None = None) -> dict[str, tuple[str, str]]:
    activation.tick(live.ctx, at)
    with live.ctx.database.session() as session:
        return {k: (v["state"], v["code"]) for k, v in activation.load(session)["stages"].items()}


def on(live: Desk) -> frozenset[str]:
    with live.ctx.database.session() as session:
        return flags.active(ALL, session)


def test_nothing_activates_without_one_authenticated_approval_of_the_exact_plan(
    live: Desk, make_client: Callable[..., TestClient]
) -> None:
    assert activation.tick(live.ctx) is False and on(live) == frozenset()
    start = f"{BASE}/activation/start"
    body = {"plan_sha256": activation.plan_sha256(), "data_use_confirmed": True}
    assert live.client.put(f"{BASE}/flags", json={"flags": {"parallel_ai": False}, **reauth(live.client)}).status_code == 200
    assert live.client.post(start, json=body).status_code == 422  # the reauthentication window is not enough
    wrong = {**body, "password": "wrong", "code": "000000"}
    assert live.client.post(start, json=wrong).status_code in (401, 403)
    for name in flags.GUARDED:  # nothing that changes the live analysis without the plan that watches it
        refused = live.client.put(f"{BASE}/flags", json={"flags": {name: True}, **reauth(live.client)})
        assert refused.json()["error"] == "needs_activation"
    assert approve(live, plan_sha256="0" * 64).json()["error"] == "plan_changed"
    assert approve(live, data_use_confirmed=False).status_code == 422
    closed = make_client(fusion2_capabilities=frozenset({flags.SHADOW_PAPER}), background_tasks=False)
    assert closed.post(start, json={**body, **reauth(closed)}).json()["error"] == "server_ceiling"
    anonymous = make_client(authenticated=False, background_tasks=False, fusion2_capabilities=ALL)
    assert anonymous.post(start, json=body).status_code in (401, 403)
    assert on(live) == frozenset() and live.rows(ShadowExperiment) == []


def test_the_approval_is_recorded_and_the_first_pass_starts_only_the_independent_stages(live: Desk) -> None:
    answer = approve(live)
    assert answer.status_code == 201, answer.text
    (document,) = [v for v in live.rows(ConfigVersion) if v.kind == activation.AUTHORIZATION_KIND]
    assert document.status == "active" and document.content["scope"]["decision"].startswith("OD-07")
    assert document.created_by is not None
    seen = stages(live)
    assert seen["health"] == ("passed", "healthy") and seen["parallel_ai"] == ("active", "collecting")
    assert seen["observation"][0] == seen["a0"][0] == seen["entry"][0] == seen["s0"][0] == "active"
    assert seen["exits"][0] == seen["intelligence"][0] == seen["management_ai"][0] == "waiting"
    assert seen["s1"] == ("blocked", "s0_accepted")
    assert {e.key for e in live.rows(ShadowExperiment)} == {shadow.A0_EXPERIMENT, shadow.ENTRY_EXPERIMENT}
    assert all(document.content_sha256[:16] in e.data_use_reference for e in live.rows(ShadowExperiment))
    assert on(live) == {flags.PARALLEL_AI, flags.SHADOW_PAPER, flags.VERSIONED_ENTRY, flags.LOCAL_PLANS, flags.SCALPING_S0}
    assert approve(live).json()["error"] == "already_running"
    with live.ctx.database.session() as session:
        actions = set(session.scalars(select(ConfigAuditEvent.action)))
    assert {"fusion2.activation_approved", "config.fusion2_flags", "fusion2.experiment_started"} <= actions
    view = live.client.get(f"{BASE}/activation").json()
    assert view["status"] == "running" and len(view["s1_gates"]) == 15
    assert next(g for g in view["s1_gates"] if g["key"] == "plan_source")["ok"] is False


def test_the_stages_advance_on_evidence_and_survive_a_restart(live: Desk) -> None:
    approve(live)
    begin = live.clock
    for i in range(9):
        cycle(live, begin + timedelta(minutes=20 * (i + 1)))
    assert stages(live)["parallel_ai"][0] == "active" and flags.POSITION_INTELLIGENCE not in on(live)
    cycle(live, begin + timedelta(minutes=200))
    later = begin + timedelta(minutes=210)
    assert stages(live, later)["parallel_ai"] == ("passed", "checkpoint_reached")
    assert stages(live, later)["intelligence"] == ("active", "collecting")
    assert flags.POSITION_INTELLIGENCE in on(live)
    ok = dict.fromkeys(NAMES, "ok")
    for i in range(5):
        cycle(live, later + timedelta(minutes=20 * (i + 1)), asked=ok)
    end = later + timedelta(minutes=110)
    seen = stages(live, end)
    assert seen["intelligence"] == ("passed", "accepted") and seen["management_ai"][0] == "waiting"  # A0 is not accepted
    with live.ctx.database.session() as session:
        for i in range(5):
            session.add(ShadowPosition(experiment_key=shadow.A0_EXPERIMENT, arm="A0", pair_id=f"t{i}", instrument="XAUUSD",
                                       side="BUY", volume=0.1, entry_price=1000, initial_stop=990, stop=990, initial_risk=100,
                                       money_per_price=10, opened_at=begin, expires_at=end, status="closed", closed_at=end,
                                       realized_r=0.1, net=10, details={"reproduced": True, "evaluable": True}))  # fmt: skip
    seen = stages(live, end)
    assert seen["a0"] == ("passed", "accepted") and seen["exits"][0] == seen["management_ai"][0] == "active"
    running = {e.key for e in live.rows(ShadowExperiment) if e.status == "running"}
    assert running == {shadow.A0_EXPERIMENT, shadow.ENTRY_EXPERIMENT, shadow.EXIT_EXPERIMENT, shadow.TRAIL_EXPERIMENT,
                       shadow.AI_EXPERIMENT}  # fmt: skip
    before = stages(live, end)
    assert before == stages(live, end) == seen  # nothing is started twice; only the database remembers
    assert flags.STATE_SCHEDULER not in on(live)
    view = live.client.get(f"{BASE}/activation").json()
    assert [c["name"] for c in view["checkpoints"]] == ["ten_cycles"]
    assert view["checkpoints"][0]["report"]["financial_conclusion"].startswith("none")


@pytest.mark.parametrize(("bad", "code"), [
    ({"valid": 3}, "low_valid_answer_rate"), ({"valid": 1}, "two_cycles_without_quorum"),
    ({"attempts": 2}, "repeated_provider_call"),
])  # fmt: skip
def test_a_bad_parallel_run_returns_to_sequential_by_itself_and_stays_there(live: Desk, bad: Any, code: str) -> None:
    approve(live)
    for i in range(4):
        cycle(live, live.clock + timedelta(minutes=20 * (i + 1)), **bad)
    assert stages(live)["parallel_ai"] == ("reverted", code)
    assert flags.PARALLEL_AI not in on(live) and flags.SHADOW_PAPER in on(live)
    for i in range(12):
        cycle(live, live.clock + timedelta(hours=3, minutes=i))
    seen = stages(live)
    assert seen["parallel_ai"] == ("reverted", code) and seen["intelligence"][0] == "waiting"


def test_one_failing_stage_never_blocks_the_rollback_of_another(live: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    approve(live)
    for i in range(4):
        cycle(live, live.clock + timedelta(minutes=20 * (i + 1)), valid=1)
    for name in ("health", "observation", "checkpoints"):
        monkeypatch.setattr(activation.Tick, name, lambda self: 1 / 0)
    assert stages(live)["parallel_ai"][0] == "reverted" and flags.PARALLEL_AI not in on(live)


def test_a_reverted_function_is_watched_again_when_the_operator_returns_it(live: Desk) -> None:
    approve(live)
    for i in range(4):
        cycle(live, live.clock + timedelta(minutes=i + 1), valid=1)
    assert stages(live)["parallel_ai"][0] == "reverted"
    body = {"flags": {"parallel_ai": True}, **reauth(live.client)}
    assert live.client.put(f"{BASE}/flags", json=body).status_code == 200
    later = live.clock + timedelta(hours=1)
    assert stages(live, later)["parallel_ai"] == ("active", "collecting")  # the old cycles no longer count
    for i in range(2):
        cycle(live, later + timedelta(minutes=i + 1), valid=1)
    assert stages(live, later + timedelta(minutes=5))["parallel_ai"] == ("reverted", "two_cycles_without_quorum")


def test_one_stage_never_undoes_an_operator_off_of_another(live: Desk) -> None:
    approve(live)
    with live.ctx.database.session() as session:
        state = activation.load(session)
        state["stages"]["a0"].update(state="passed", code="accepted")
        activation._save(session, state)
    live_a0 = activation.Tick.a0
    activation.Tick.a0 = lambda self: None  # type: ignore[method-assign]
    try:
        assert stages(live)["exits"][0] == "active" and flags.POSITION_MANAGEMENT in on(live)
        live.client.put(f"{BASE}/flags", json={"flags": {"position_management": False}})
        for i in range(10):
            cycle(live, live.clock + timedelta(minutes=i + 1))
        seen = stages(live, live.clock + timedelta(hours=1))
    finally:
        activation.Tick.a0 = live_a0  # type: ignore[method-assign]
    assert seen["parallel_ai"][0] == "passed" and flags.POSITION_MANAGEMENT not in on(live)
    assert seen["exits"] == seen["intelligence"] == ("off", "switched_off_by_operator")


def test_damaged_entry_answers_switch_the_question_off_again(live: Desk) -> None:
    approve(live)
    for i in range(10):
        cycle(live, live.clock + timedelta(minutes=i + 1))
    later = live.clock + timedelta(hours=1)
    assert stages(live, later)["intelligence"][0] == "active"
    for i in range(4):
        cycle(live, later + timedelta(minutes=i + 1), valid=3, asked=dict.fromkeys(NAMES, "ok"))
    assert stages(live, later + timedelta(hours=1))["intelligence"] == ("reverted", "low_valid_answer_rate")
    assert flags.POSITION_INTELLIGENCE not in on(live) and flags.PARALLEL_AI in on(live)


def test_an_operator_off_a_pause_and_the_emergency_stop_are_final(live: Desk) -> None:
    approve(live)
    client = live.client
    assert client.put(f"{BASE}/flags", json={"flags": {"parallel_ai": False}}).status_code == 200
    assert stages(live)["parallel_ai"] == ("off", "switched_off_by_operator") and flags.PARALLEL_AI not in on(live)
    assert client.post(f"{BASE}/activation/pause", json={"reason": "look first"}).status_code == 200
    with live.ctx.database.session() as session:
        assert activation.running(session)
    assert client.post(f"{BASE}/activation/resume", json=reauth(client)).status_code == 200
    stop = client.post(f"{BASE}/emergency-stop", json={"reason": "operator test"}).json()
    assert set(stop["stopped"]) == {shadow.A0_EXPERIMENT, shadow.ENTRY_EXPERIMENT}
    assert activation.tick(live.ctx) is False and on(live) == frozenset()
    assert {e.status for e in live.rows(ShadowExperiment)} == {"stopped"}


# ================================================================ measurement, results, costs
def test_the_scheduler_is_measured_before_it_may_change_anything(live: Desk) -> None:
    live.open()
    start = Decision("start", "start", {"kind": "context_expired", "key": "context_expired|M15"})
    idle = Decision("idle", "no_trigger")
    state: dict[str, Any] = {}

    def refine(decision: Decision, now: datetime) -> str:
        with live.ctx.database.session() as session:
            return str(live.ctx.scheduler.modes._refine(session, "XAUUSD", decision, [live.clock - timedelta(minutes=20)],
                                                        state, {"periodic_context_minutes": 60}, now)[1].code)  # fmt: skip

    assert refine(start, live.clock) == "start" and state == {}  # no approval: nothing is even measured
    approve(live)
    assert refine(start, live.clock) == "start"  # the gate's decision stays
    near = live.clock + timedelta(minutes=45)  # 15 minutes before the time limit
    for _ in range(3):
        assert refine(idle, near) == "no_trigger"
    measured = state["state_measure"]
    assert measured["gate_starts"] == 1 and measured["would_skip"] == {"state_position_new": 1}
    assert measured["would_ask"] == {"position_expiring": 1}
    with live.ctx.database.session() as session:  # an unusable row never stops the schedule
        session.execute(update(SignalPaperTrade).values(stop_loss=2000.0))
    assert refine(start, near) == "start"
    held = state_aware.TradingState("p", T0 - timedelta(hours=2))
    assert state_aware.wanted(held, now=T0, last_start=None, expires_at=None, current_r=-0.6) == "position_adverse"
    assert state_aware.wanted(held, now=T0, last_start=T0 - timedelta(minutes=5), expires_at=None, current_r=-0.6) is None


def s0_hour(**change: Any) -> dict[str, Any]:
    q = lambda p95: {"n": 1700, "p50": p95 / 2, "p95": p95, "max": p95 * 2}  # noqa: E731
    return {"polls": 1700, "unavailable": 3, "gaps_over_10s": 2, "poll_interval_s": q(2.2), "quote_age_s": q(1.5),
            "distinct_quote_interval_s": q(3.0), "spread_bps_by_session": {"europe": q(0.9)}, "trigger_delay_s": q(2.0),
            "risk_check_ms": q(20.0), "shadow_tick_ms": q(40.0), "api_memory_mb": 400.0, **change}  # fmt: skip


def test_s0_is_judged_by_the_fixed_limits_only_after_ten_complete_days() -> None:
    monday = datetime(2026, 1, 5, tzinfo=UTC)
    weeks = [monday + timedelta(days=d, hours=h) for d in range(14) for h in range(23)]
    hours = [(at, s0_hour()) for at in weeks if at.weekday() < 5]
    assert s0.acceptance([])["status"] == "collecting"
    assert s0.acceptance(hours[: 23 * 9])["status"] == "collecting"
    assert s0.acceptance(hours)["status"] == "passed"
    wide = [(at, s0_hour(spread_bps_by_session={"europe": {"p95": 4.0}})) for at, _ in hours]
    failed = s0.acceptance(wide)
    assert failed["status"] == "failed"
    assert [c["name"] for c in failed["checks"] if not c["ok"]] == ["spread_hours_within_limit"]
    assert s0.acceptance([(at, s0_hour(trigger_delay_s={"p95": None})) for at, _ in hours])["status"] == "failed"


def test_a_comparison_is_blinded_before_fifty_pairs_and_never_calls_a_winner() -> None:
    def pairs(n: int) -> list[tuple[datetime, float]]:
        return [(T0 + timedelta(hours=6 * i), 0.3 if i % 3 else -0.2) for i in range(n)]

    early = results.comparison(pairs(49))
    assert early["mean_difference_r"] is None and early["interval_95"] is None and early["sd_difference_r"] > 0
    full = results.comparison(pairs(60))
    assert full["status"] == "shown_not_conclusive" and full["interval_95"][0] < full["mean_difference_r"]
    assert full == results.comparison(pairs(60))  # deterministic
    assert results.day_bootstrap([(date(2026, 1, 5), 1.0)] * 60) is None  # one day is one observation


def test_new_trades_name_their_cost_model_and_old_ones_stay_unknown() -> None:
    snapshot = {"tick": {"bid": 1000.0, "ask": 1000.2, "time": "2026-01-05T12:00:00Z"}}
    facts = {"tick_size": 0.01, "tick_value_used": 1.0, "spread_at_entry": 0.2, "commission_per_lot": 0.0,
             "exit_slippage": 0.1, "entry_semantics": costs.entry_record(snapshot)}  # fmt: skip
    day = datetime(2026, 1, 5, 12, tzinfo=UTC)
    common: dict[str, Any] = {"side": "BUY", "volume": 0.1, "profit": 10.0, "risk_money": 100.0, "close_reason": "stop_loss"}
    new = costs.breakdown(**common, details=facts, opened_at=day, closed_at=day + timedelta(hours=2), entry_price=1000.5)
    assert new["cost_model"] == costs.BASELINE_MODEL and new["decision_to_entry_money"] == 3.0
    assert new["basis"] == {"spread": "observed", "entry_slippage": "modelled", "exit_slippage": "observed",
                            "commission": "configured", "swap": "not_applicable"}  # fmt: skip
    assert "swap" not in new["missing"] and "entry_slippage" in new["missing"]
    held = costs.breakdown(**common, details=facts, opened_at=day, closed_at=day + timedelta(hours=11))  # past 22:00 UTC
    assert held["basis"]["swap"] == "unknown" and "swap" in held["missing"]
    old = costs.breakdown(**common, details={"tick_size": 0.01, "tick_value_used": 1.0})
    assert old["cost_model"] is None and set(old["basis"].values()) == {"unknown"}
    assert costs.coverage([new, old])["basis"]["commission"] == {"configured": 1, "unknown": 1}


def test_the_question_tells_the_model_exactly_the_contract() -> None:
    text = position_advice.INSTRUCTION
    for word in ("KEEP", "CLOSE", "PROTECT", "INVALIDATE", "position_id", "expected_state_version", "breakeven", "trail", "stop"):
        assert word in text
    assert re.search(r"as if this section did not exist", text) and len(text) < 2600
