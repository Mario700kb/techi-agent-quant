# ruff: noqa: F811 - pytest fixtures imported from the other test modules
"""Intraday intelligence package: usable NVIDIA answers, the temporary pause, the live entry rules in the request, the HOLD
reasons and the separate epochs. No provider is contacted; every row is synthetic."""

from __future__ import annotations

import contextlib
import json
import random
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    AgentOutput,
    AiAccount,
    AiTradePlan,
    AnalysisRequest,
    AnalysisRun,
    FusionDecision,
    ShadowExperiment,
    ShadowPosition,
    SignalPaperTrade,
)
from maq_api.fusion2 import results, shadow
from maq_api.scheduling import context as scheduler_context
from maq_api.services import ai_accounts, ai_diagnostics, api_agents, signal_paper
from maq_api.services.agents import agent_stats, left_out
from maq_api.services.ai_context import RequestFormat
from maq_api.services.analysis import (
    CORE_AGENTS,
    ENTRY_RULES_EPOCH,
    HOLD_REMINDED,
    PROBABILITY_EPOCH,
    PROBABILITY_KEY,
    RESEARCH_AGENTS,
    AnalysisError,
    accepted_schema,
    build_provider_agents,
    hold_reminder,
    probability_question,
    request_epoch,
    schema_for,
)
from maq_api.services.stops import stop_units
from maq_core.config import load_config
from tests.factories import research_signal

from .test_ai_accounts import reauth
from .test_nvidia_agent import MODEL, enabled_account
from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401
from .test_plan_fallback import BAD_RR, plan
from .test_plan_fallback import answer as answered
from .test_signal_paper import env, open_, trades  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
PROMPT = (ROOT / "agents/prompts/system_prompt.md").read_text(encoding="utf-8")
SCHEMA = json.loads((ROOT / "agents/prompts/output_schema.json").read_text(encoding="utf-8"))
UNUSED = ("timestamp", "volume", "horizon", "analysis", "reason_codes", "invalidation")


# ================================================================ 1. NVIDIA: what refuses an answer
@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Callable[..., dict[str, Any]]:
    """One answer of one agent through the real client class, parser and validation; only the transport is replaced."""

    def ask(name: str, signal: dict[str, Any]) -> dict[str, Any]:
        call = api_agents.ApiCall(
            json.dumps(signal), MODEL, {"prompt_tokens": 1, "completion_tokens": 1}
        )
        monkeypatch.setattr(api_agents, "completion_for", lambda *_a, **_k: lambda _s, _p: call)
        account = api_agents.ResolvedAccount("a", name, MODEL, 30, "synthetic")
        (agent,) = build_provider_agents(
            load_config(ROOT / "config"), [name], str(ROOT), accounts={name: account}
        )
        return agent.generate_signal({"symbol": "XAUUSD"})

    return ask


def signal(
    name: str = "nvidia", action: str = "BUY", without: str | None = None, **over: Any
) -> dict[str, Any]:
    out = research_signal(model=name, action=action, **over)
    out.pop(without or "", None)
    return out


@pytest.mark.parametrize("field", UNUSED)
@pytest.mark.parametrize("bad", [None, {"text": "not what was asked"}])
def test_an_unused_field_never_refuses_an_nvidia_answer(answer: Any, field: str, bad: Any) -> None:
    given = (
        signal(without=field)
        if bad is None
        else signal(**{field: None}) | {field: bad if field != "analysis" else "text"}
    )
    got = answer("nvidia", given)
    assert field not in got and got["ignored_fields"] == [field]  # named, not repaired
    assert (got["action"], got["risk"], got["ttl_minutes"]) == (
        "BUY",
        given["risk"],
        given["ttl_minutes"],
    )
    for name in ("gpt", "claude", "gemini", "deepseek"):  # the rule of the others is unchanged
        with pytest.raises(api_agents.MalformedResponseError):
            answer(name, {**given, "model": name})


@pytest.mark.parametrize("change", [
    {"action": "LONG"}, {"confidence": 1.4}, {"confidence": None}, {"context": {"regime": "sideways"}}, {"context": "ranging"},
    {"risk": {"stop_loss_pips": "tight"}}, {"risk": {"risk_fraction_of_initial": 2}}, {"entry": {"type": "stop"}},
    {"ttl_minutes": 0}, {"ttl_minutes": "one hour"}, {"symbol": 5},
])  # fmt: skip
def test_a_field_the_decision_or_the_risk_uses_stays_strict(
    answer: Any, change: dict[str, Any]
) -> None:
    with pytest.raises(api_agents.MalformedResponseError):
        answer(
            "nvidia",
            signal()
            | {k: {**signal()[k], **v} if isinstance(v, dict) else v for k, v in change.items()},
        )


@pytest.mark.parametrize(
    "field",
    ["action", "confidence", "context", "risk", "entry", "symbol", "timeframe", "ttl_minutes"],
)
def test_a_missing_used_field_refuses_the_answer(answer: Any, field: str) -> None:
    with pytest.raises(api_agents.MalformedResponseError):
        answer("nvidia", signal(without=field))


@pytest.mark.parametrize(
    "field", ["stop_loss_pips", "take_profit_pips", "risk_fraction_of_initial"]
)
def test_a_missing_risk_value_refuses_the_answer(answer: Any, field: str) -> None:
    given = signal()
    del given["risk"][field]
    with pytest.raises(api_agents.MalformedResponseError):
        answer("nvidia", given)


def test_a_hold_needs_no_time_limit_and_no_levels(answer: Any) -> None:
    given = signal(action="HOLD", without="ttl_minutes")
    del given["context"]["key_levels"]
    got = answer("nvidia", {**given, "ignored_fields": ["invented by the model"]})
    assert (
        got["ignored_fields"] == ["ttl_minutes", "context.key_levels"] and "ttl_minutes" not in got
    )


def test_nvidia_is_still_asked_for_every_field_and_the_others_keep_one_schema() -> None:
    assert schema_for("nvidia", SCHEMA)["required"] == SCHEMA["required"]
    assert all(accepted_schema(n, SCHEMA) is SCHEMA for n in CORE_AGENTS)
    assert set(SCHEMA["required"]) - set(accepted_schema("nvidia", SCHEMA)["required"]) == {
        *UNUSED,
        "ttl_minutes",
    }


# ================================================================ 1. NVIDIA: the temporary pause
def provider_error(status: int) -> str:
    reply = httpx.Response(
        status,
        request=httpx.Request("POST", "https://provider.invalid/"),
        json={"detail": "synthetic"},
    )
    error = openai.OpenAI(api_key="synthetic")._make_status_error_from_response(reply)
    return f"{type(error).__name__}: {error}"


def calls(
    session: Any,
    account: AiAccount,
    *errors: str | None,
    at: datetime | None = None,
    simulated: bool = False,
) -> None:
    """Recorded calls of the account, oldest first, one minute apart, after its last change."""
    start = at or max(
        account.updated_at, account.last_checked_at or account.updated_at
    ) + timedelta(seconds=1)
    for i, error in enumerate(errors):
        when = start + timedelta(minutes=i)
        run = AnalysisRun(source_key=f"p{when.timestamp()}{simulated}", source="operator", data_origin="demo", instrument="XAUUSD",
                          timeframe="M15", started_at=when, completed_at=when, status="partial", simulated=simulated, provenance={})  # fmt: skip
        run.outputs.append(AgentOutput(agent_id="nvidia", ai_account_id=account.id, status="error" if error else "ok",
                                       error=error, created_at=when))  # fmt: skip
        session.add(run)
    session.flush()


@pytest.fixture
def account(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, str]:
    return client, enabled_account(client, monkeypatch, daily_call_limit=100)["id"]


GONE, DENIED, NO_CREDIT = provider_error(404), provider_error(401), provider_error(402)


@pytest.mark.parametrize(("errors", "is_paused"), [
    ((GONE, DENIED, NO_CREDIT), True), ((None, GONE, GONE, GONE), True), ((provider_error(403), provider_error(410), GONE), True),
    ((GONE, GONE), False), ((GONE, GONE, None), False), ((GONE, None, GONE, GONE), False),
    ((GONE, GONE, provider_error(429)), False), ((provider_error(500),) * 3, False),
    (("provider call timed out after 135s (not retried)",) * 3, False),
    (("MalformedResponseError: malformed answer (ValueError): Error 404 in the text",) * 3, False),
])  # fmt: skip
def test_only_three_permanent_errors_in_a_row_pause_the_agent(
    account: Any, errors: tuple[str | None, ...], is_paused: bool
) -> None:
    client, key = account
    with db(client).session() as session:
        row = session.get(AiAccount, key)
        calls(session, row, *errors)
        last = session.scalars(
            select(AnalysisRun.started_at).order_by(AnalysisRun.started_at.desc())
        ).first()
        found = ai_accounts.pause(session, row, last + timedelta(minutes=1))
        assert (found is not None) is is_paused
        assert session.get(AiAccount, key).enabled is True  # nothing is switched off


def test_the_pause_is_visible_left_out_by_the_schedule_and_changes_no_vote(
    account: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key = account
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "disabled_reason", lambda *_: None)
    real = service.selectable_agents
    monkeypatch.setattr(
        service,
        "selectable_agents",
        lambda *a: {**dict.fromkeys(CORE_AGENTS), "nvidia": real(*a)["nvidia"]},
    )
    ask = {
        "instrument": "XAUUSD",
        "timeframe": "M15",
        "mode": "research",
        "agents": list(RESEARCH_AGENTS),
    }
    with db(client).session() as session:
        assert service.selectable_agents(session)["nvidia"] is None
        calls(session, session.get(AiAccount, key), NO_CREDIT, NO_CREDIT, NO_CREDIT)
        request, _ = service.create(session, **ask, scheduled=True)
        assert request.agents["ids"] == list(
            CORE_AGENTS
        )  # the run, its votes and its quorum are those of four agents
        why = request.provenance["agents_left_out"]["nvidia"]
        assert why.startswith("paused after 3 permanent errors in a row (last: HTTP 402)")
        with pytest.raises(AnalysisError, match="paused after 3"):
            service.create(session, **ask)
        session.rollback()
        calls(session, session.get(AiAccount, key), NO_CREDIT, NO_CREDIT, NO_CREDIT)
    seen = next(a for a in client.get("/api/v1/agents").json() if a["id"] == "nvidia")
    assert (
        seen["paused_until"]
        and seen["analysis_reason"] == why
        and seen["analysis_selectable"] is False
    )
    listed = client.get("/api/v1/config/ai-accounts").json()
    shown = next(a for a in listed["accounts"] if a["id"] == key)
    assert shown["last_call"]["status"] == "error" and "402" in shown["last_call"]["error"]


def test_the_agent_returns_without_a_restart(account: Any) -> None:
    """After the waiting time (one more try, then the pause is renewed), after a free test, and after a change of the account."""
    client, key = account

    def state(at: datetime | None = None) -> Any:
        with db(client).session() as session:
            return ai_accounts.pause(session, session.get(AiAccount, key), at)

    def fail(*errors: str, at: datetime | None = None) -> None:
        with db(client).session() as session:
            calls(session, session.get(AiAccount, key), *errors, at=at)

    fail(GONE, GONE, GONE)
    first = state()
    assert first is not None and state(first.until) is None
    fail(GONE, at=first.until + timedelta(minutes=1))
    renewed = state(first.until + timedelta(minutes=2))
    assert renewed is not None and renewed.until > first.until
    with db(
        client
    ).session() as session:  # the recorded calls now lie in the past of the operator's action
        for run in session.scalars(select(AnalysisRun)):
            run.started_at = datetime.now(UTC) - timedelta(minutes=5)
        session.get(AiAccount, key).updated_at = datetime.now(UTC) - timedelta(hours=1)
        session.get(AiAccount, key).last_checked_at = datetime.now(UTC) - timedelta(hours=1)
    assert state() is not None
    assert (
        client.post(f"/api/v1/config/ai-accounts/{key}/test", json=reauth(client)).status_code
        == 200
    )
    assert state() is None


def test_the_time_a_model_writes_orders_nothing(build: Any) -> None:
    """A good answer dated years away: the server's time counts, for the daily limit, the pause and the last call."""
    said = FakeAgent("nvidia").generate_signal({"rates": []})
    said.update(action="HOLD", timestamp="2030-01-01T00:00:00Z")
    client = build(
        Factory(
            **{n: FakeAgent(n, "HOLD") for n in CORE_AGENTS},
            nvidia=FakeAgent("nvidia", output=said),
        )
    )
    run_research(client, list(RESEARCH_AGENTS))
    with db(client).session() as session:
        output = session.scalars(select(AgentOutput).where(AgentOutput.agent_id == "nvidia")).one()
        assert output.status == "ok" and output.created_at == output.run.started_at
        row = AiAccount(
            provider="nvidia",
            name="synthetic",
            updated_at=output.run.started_at - timedelta(days=1),
        )
        session.add(row)
        session.flush()
        output.ai_account_id, output.created_at = (
            row.id,
            datetime(2030, 1, 1, tzinfo=UTC),
        )  # a row of an earlier release
        calls(session, row, GONE, GONE, GONE, at=output.run.started_at + timedelta(minutes=1))
        now = output.run.started_at + timedelta(minutes=5)
        assert ai_accounts.pause(session, row, now) is not None
        assert ai_accounts.last_call(session, row.id)["status"] == "error"
        session.rollback()


# ================================================================ 1. availability and validity, apart
def test_the_two_rates_are_apart_and_no_failure_disappears(account: Any) -> None:
    client, key = account
    malformed = "MalformedResponseError: malformed answer (ValueError): <root>: 'context' is a required property"
    with db(client).session() as session:
        row = session.get(AiAccount, key)
        calls(
            session,
            row,
            None,
            None,
            None,
            malformed,
            "ProviderOutputError: cut off",
            GONE,
            "ProviderOutputError: the provider answered HTTP 503 (busy)",
        )
        calls(session, row, None, simulated=True)
        skipped = session.scalars(
            select(AnalysisRun).where(AnalysisRun.simulated.is_(False))
        ).first()
        run = AnalysisRun(source_key="without", source="operator", data_origin="demo", instrument="XAUUSD", timeframe="M15",
                          started_at=skipped.started_at, status="completed", simulated=False, provenance={})  # fmt: skip
        session.add(run)
        session.flush()
        session.add(AnalysisRequest(instrument="XAUUSD", timeframe="M15", mode="research", agents={"ids": ["gpt"]}, state="completed",
                                    run_id=run.id, provenance={"agents_left_out": {"nvidia": "paused after 3"}}))  # fmt: skip
        session.flush()
        missed = left_out(session)
        assert (
            missed == {"nvidia": 1}
            and left_out(session, datetime.now(UTC) + timedelta(days=9)) == {}
        )
        stats = agent_stats(session, "nvidia", missed)
        activity = next(
            a for a in ai_diagnostics.agent_activity(session) if a["agent_id"] == "nvidia"
        )
    assert (stats["outputs"], stats["successes"], stats["failures"]) == (7, 3, 4)
    assert stats["success_rate"] == pytest.approx(3 / 7)  # every failure stays in the denominator
    assert (stats["availability_rate"], stats["validity_rate"]) == (
        0.625,
        0.6,
    )  # 5 answers of 8 runs; 3 usable of 5
    assert (activity["availability_rate"], activity["validity_rate"], activity["left_out"]) == (
        0.625,
        0.6,
        1,
    )


# ================================================================ 2. the request states the live rules
def test_the_prompt_holds_no_copy_of_a_configured_limit() -> None:
    rules = [
        line
        for line in PROMPT.splitlines()
        if "entry_rules" in line or "ttl_minutes" in line or "risk limit" in line
    ]
    assert len(rules) >= 3 and "1 % risk" not in PROMPT
    text = "\n".join(rules).replace("ATR(14)", "").replace("(e.g., 60)", "")
    assert not re.search(r"\d", text.split("`entry_rules`", 1)[1]), text
    for name in signal_paper.stated_rules(None, None, {}):
        if name != "take_profit_required":  # self-explaining in the snapshot
            assert f"`{name}`" in PROMPT, name


def test_the_snapshot_states_the_configuration_in_use(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = Factory(gpt=FakeAgent("gpt", "HOLD"), claude=FakeAgent("claude", "HOLD"))
    client = build(factory)
    service = client.app.state.context.analysis
    seen: list[dict[str, Any]] = []
    real = FakeAgent.generate_signal
    monkeypatch.setattr(
        FakeAgent, "generate_signal", lambda self, snap: seen.append(snap) or real(self, snap)
    )
    done = run_research(client)
    config = service._config().risk
    rules = seen[0]["entry_rules"]
    assert (
        rules["min_reward_risk"] == config.paper_entry.min_reward_risk
        and rules["max_stop_atr"] == config.structure_stop.max_stop_atr
    )
    assert rules["max_stop_loss_pips"] == pytest.approx(
        rules["max_stop_atr"] * seen[0]["stop_units"]["atr14_pips"], abs=1
    )
    assert (
        client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["provenance"]["request_epoch"]
        == ENTRY_RULES_EPOCH
    )
    settings = service._entry_settings("mt5")
    changed = ({**settings[1], "max_stop_atr": 2.0}, {**settings[2], "min_reward_risk": 1.5})
    monkeypatch.setattr(service, "_entry_settings", lambda _e: (settings[0], *changed, settings[3]))
    tick = SimpleNamespace(**seen[0]["tick"])
    again = service._entry_rules("EURUSD", seen[0], tick, 0, seen[0]["symbol_info"]["point"])
    assert (again["max_stop_atr"], again["min_reward_risk"]) == (2.0, 1.5)


def walk(seed: int, count: int = 40, size: float = 4.0) -> list[dict[str, Any]]:
    """Synthetic bars around 5000."""
    g, price, out = random.Random(seed), 5000.0, []
    for i in range(count):
        steps = [price]
        for _ in range(6):
            steps.append(steps[-1] + g.gauss(0, size / 2))
        price = steps[-1]
        out.append(
            {
                "time": f"b{i}",
                "open": steps[0],
                "high": max(steps),
                "low": min(steps),
                "close": price,
            }
        )
    return out


def final_distance(
    side: str, entry: float, spread: float, width: float, floor: float, bars: Any, cfg: Any, stop: float
) -> float | None:
    """The stop distance the entry would use for this proposal, or None when it refuses the plan."""
    if stop < floor - 1e-9:
        return None
    out = signal_paper.structure_stop(side, entry, stop, spread, width, bars, cfg)
    return None if isinstance(out, str) else float(out["used_distance"]) if out else stop


def test_a_stop_at_the_stated_distance_is_kept_and_a_closer_one_is_not() -> None:
    """The number the agents read is the number the entry's own checks use, on both sides."""
    cfg = {"enabled": True, "lookback_bars": 20, "buffer_atr": 0.1, "buffer_spread": 2.0, "max_stop_atr": 3.0}  # fmt: skip
    kept = closed = swings = 0
    for seed in range(300):
        bars, spread, level = walk(seed), (0.05, 0.3, 2.0)[seed % 3], (0, 250)[seed % 2]
        bid = round(bars[-1]["close"], 2)
        ask = round(bid + spread, 2)
        units = stop_units(2, 0.01, bid, ask, bars)
        width, pip = units["atr14_price"], units["pip_size"]
        closest = signal_paper.closest_stops(
            bid, ask, width, bars, cfg, stops_level=level, point=0.01
        )
        stated = signal_paper.stated_rules(cfg, None, units, closest=closest)
        floor = signal_paper.closest_stop(ask - bid, width, level, 0.01)
        for side, entry in (("BUY", ask), ("SELL", bid)):

            final = partial(final_distance, side, entry, ask - bid, width, floor, bars, cfg)
            number = stated["min_stop_loss_pips"][side]
            if number == signal_paper.NOT_TRADEABLE:
                closed += 1
                assert all(
                    final(p * pip) is None for p in range(1, stated["max_stop_loss_pips"] + 500, 7)
                )
                continue
            kept += 1
            assert number <= stated["max_stop_loss_pips"]
            assert final(number * pip) == pytest.approx(number * pip, abs=pip)  # at most rounding
            nearer = final((number - 2) * pip)
            assert nearer is None or nearer > (number - 2) * pip  # refused or widened, never kept
            swings += nearer is not None
    assert kept > 300 and closed > 20 and swings > 100  # every branch was met


def test_the_stated_closest_stop_covers_the_cases_without_a_swing_rule() -> None:
    bars = walk(1)
    of = signal_paper.closest_stops
    assert of(5000, 5000.2, 6.0, bars, None) == {"BUY": 3.0, "SELL": 3.0}  # the general minimum
    assert of(5000, 5002.0, 6.0, None, {"enabled": True}) == {
        "BUY": pytest.approx(10.0),
        "SELL": pytest.approx(10.0),
    }
    assert set(of(5000, 5000.2, 6.0, bars, None, engine=signal_paper.BINANCE_SPOT)) == {"BUY"}
    assert of(5000, 5000.2, None, bars, None) == {}
    assert signal_paper.stated_rules(None, None, {}, closest={})["min_stop_loss_pips"] is None


def test_only_the_two_agents_that_left_it_out_are_reminded_of_the_hold_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: dict[str, tuple[str, str]] = {}
    call = api_agents.ApiCall(json.dumps(signal("x", "HOLD")), MODEL, None)

    def completion(account: Any, *_a: Any, **_k: Any) -> Any:
        return lambda system, prompt: sent.update({account.provider: (system, prompt)}) or call

    monkeypatch.setattr(api_agents, "completion_for", completion)
    accounts = {
        n: api_agents.ResolvedAccount("a", n, MODEL, 30, "synthetic") for n in RESEARCH_AGENTS
    }
    for compact in (False, True):
        for agent in build_provider_agents(
            load_config(ROOT / "config"),
            list(RESEARCH_AGENTS),
            str(ROOT),
            accounts=accounts,
            request_format=RequestFormat(compact_context=compact),
        ):
            with contextlib.suppress(api_agents.MalformedResponseError):
                agent.generate_signal({"symbol": "XAUUSD"})
        for name in RESEARCH_AGENTS:
            assert sent[name][1].endswith(hold_reminder()) is (name in HOLD_REMINDED), name
            assert (hold_reminder().strip() in "".join(sent[name])) is (name in HOLD_REMINDED)
        assert len({sent[n][1] for n in ("gpt", "claude", "gemini")}) == 1
    assert all(reason in hold_reminder() for reason in ai_diagnostics.AGENT_HOLD_REASONS)


def test_every_agent_is_asked_for_the_probability_on_gold_and_no_other_request_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: dict[str, str] = {}
    call = api_agents.ApiCall(json.dumps(signal("x", "HOLD")), MODEL, None)
    monkeypatch.setattr(
        api_agents,
        "completion_for",
        lambda account, *_a, **_k: (
            lambda _system, prompt: sent.update({account.provider: prompt}) or call
        ),
    )
    accounts = {
        n: api_agents.ResolvedAccount("a", n, MODEL, 30, "synthetic") for n in RESEARCH_AGENTS
    }
    gold = {"symbol": "XAUUSD", "entry_rules": {"min_reward_risk": 1.0}}
    question = probability_question(gold)
    assert f"`{PROBABILITY_KEY}`" in question and "must not change your decision" in question
    mixed = request_epoch(gold, ["gpt", "claude"])  # two agents on the old transport: a kind of its own
    assert mixed == request_epoch(gold) + " without claude,gpt"
    assert request_epoch({}, ["gpt"]) == request_epoch({})
    for snapshot in (gold, {"symbol": "XAUUSD"}, {**gold, "symbol": "BTCUSD"}):
        assert (probability_question(snapshot) == question) is (snapshot is gold)
        assert (PROBABILITY_EPOCH in request_epoch(snapshot)) is (snapshot is gold)
        for compact in (False, True):
            for agent in build_provider_agents(
                load_config(ROOT / "config"),
                list(RESEARCH_AGENTS),
                str(ROOT),
                accounts=accounts,
                request_format=RequestFormat(compact_context=compact),
            ):
                with contextlib.suppress(api_agents.MalformedResponseError):
                    agent.generate_signal(snapshot)
            for name in RESEARCH_AGENTS:  # at the end, before the reminder of the two agents that get one
                body = sent[name].removesuffix(hold_reminder() if name in HOLD_REMINDED else "")
                assert body.endswith(question) is (snapshot is gold), name
                assert (PROBABILITY_KEY in body) is (snapshot is gold)


@pytest.mark.parametrize("name", RESEARCH_AGENTS)
def test_a_probability_is_kept_as_given_and_a_bad_one_never_refuses_the_answer(
    answer: Any, name: str
) -> None:
    plain = answer(name, signal(name, "HOLD"))
    assert PROBABILITY_KEY not in plain and PROBABILITY_KEY not in plain.get("ignored_fields", [])
    for good in (0, 0.47, 1):
        got = answer(name, signal(name, "HOLD") | {PROBABILITY_KEY: good})
        assert got == plain | {PROBABILITY_KEY: good}
    for bad in (None, "0.6", 55, -0.1, True, [0.5], float("nan")):
        got = answer(name, signal(name, "BUY") | {PROBABILITY_KEY: bad})
        assert got["action"] == "BUY" and PROBABILITY_KEY not in got
        assert got["ignored_fields"] == [PROBABILITY_KEY]


def test_the_probability_moves_no_vote() -> None:
    from fusion.fusion_engine import decision_signal, fuse_signals
    from maq_api.services.analysis import legacy

    config = legacy("tools.config_loader", str(ROOT)).load_yaml(ROOT / "config/fusion_config.yaml")
    rng = random.Random(4)
    for _ in range(40):
        votes = [
            signal(n, rng.choice(["BUY", "SELL", "HOLD"]), confidence=round(rng.random(), 2))
            for n in ("gpt", "claude", "gemini", "deepseek")
        ]
        plain = fuse_signals([dict(v) for v in votes], config)
        told = fuse_signals([{**v, PROBABILITY_KEY: rng.random()} for v in votes], config)
        strip = lambda x: json.loads(  # noqa: E731
            re.sub(rf', "{PROBABILITY_KEY}": [0-9.e-]+', "", json.dumps(x, default=str))
        )
        assert strip(told) == strip(plain)
        assert strip(decision_signal(told)) == strip(decision_signal(plain))


@pytest.mark.parametrize("structure", [None, {"enabled": False, "max_stop_atr": 3.0}])
def test_a_limit_that_is_off_is_stated_as_none(structure: Any) -> None:
    stated = signal_paper.stated_rules(
        structure, {"min_reward_risk": 0.2}, {"atr14_price": 5.0, "pip_size": 0.1}
    )
    assert stated["max_stop_atr"] is stated["max_stop_loss_pips"] is None
    assert stated["min_reward_risk"] == 1.0  # the entry never goes below 1 either


def test_the_farthest_stop_is_never_stated_above_the_real_limit() -> None:
    units = {
        "atr14_price": 0.0096,
        "atr14_pips": 1.0,
        "pip_size": 0.01,
    }  # the rounded ATR would allow 3 pips
    assert (
        signal_paper.stated_rules({"enabled": True, "max_stop_atr": 3.0}, None, units)[
            "max_stop_loss_pips"
        ]
        == 2
    )


@pytest.mark.parametrize(
    ("engine", "price", "cost"), [("mt5", 4000.0, 7.0), (signal_paper.BINANCE_SPOT, 60000.0, 120.0)]
)
def test_the_stated_cost_is_the_cost_the_entry_applies(
    engine: str, price: float, cost: float
) -> None:
    assert (
        signal_paper.stated_rules(
            None, {"commission_per_lot": 7.0}, {}, engine=engine, price=price
        )["commission_per_lot"]
        == cost
    )


# ================================================================ 2. whose HOLD, and why
def test_a_hold_reason_is_kept_normalised_and_never_required(answer: Any) -> None:
    assert set(ai_diagnostics.AGENT_HOLD_REASONS) == set(
        re.findall(r"[a-z]+_[a-z_]+", SCHEMA["properties"]["hold_reason"]["description"])
    )
    assert all(reason in PROMPT for reason in ai_diagnostics.AGENT_HOLD_REASONS)
    for name in RESEARCH_AGENTS:
        for given in ("no_setup", None, "because of the news", ["no_setup"]):
            assert answer(name, signal(name, "HOLD", hold_reason=given))["action"] == "HOLD"
        assert answer(name, signal(name, "HOLD"))["action"] == "HOLD"
    of = ai_diagnostics.hold_reason_of
    assert (of(" No_Setup "), of(None), of("news"), of(["x"])) == (
        "no_setup",
        "not_stated",
        "other",
        "other",
    )


def test_the_agents_reason_the_fusion_reason_and_a_refused_entry_are_three_lists(
    build: Any,
) -> None:
    class Reasoned(FakeAgent):
        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            return {**super().generate_signal(snapshot), "hold_reason": "stop_too_far"}

    factory = Factory(gpt=Reasoned("gpt", "HOLD"), claude=FakeAgent("claude", "HOLD"))
    client = build(factory)
    done = run_research(client)
    with db(client).session() as session:
        run = AnalysisRun(source_key="refused", source="operator", data_origin="demo", instrument="EURUSD", timeframe="M15",
                          started_at=datetime.now(UTC), status="completed", simulated=False,
                          provenance={"paper_trade": {"opened": False, "reason_code": "reward_risk_below_minimum"}})  # fmt: skip
        run.fusion = FusionDecision(
            instrument="EURUSD", action="BUY", directional_score=0.5, details={}
        )
        session.add(run)
        session.flush()
        found = ai_diagnostics.signal_frequency(session)
    by = {a["agent_id"]: a["hold_reasons"] for a in found["agents"]}
    assert by == {"gpt": {"stop_too_far": 1}, "claude": {"not_stated": 1}}
    assert found["hold_reasons"] == {"all_agents_hold": 1}
    assert found["refused_entries"] == {"reward_risk_below_minimum": 1}
    outputs = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["outputs"]
    assert {o["agent_id"]: o["hold_reason"] for o in outputs} == {
        "gpt": "stop_too_far",
        "claude": "not_stated",
    }


# ================================================================ 3. the reserve plan and an opposite position
def test_the_opposite_position_is_closed_only_after_a_plan_passed_every_check(
    env: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sell = plan("gpt", 20, 40, 0.9, action="SELL")
    open_(env, sell)
    order: list[str] = []
    checked, closed = signal_paper.sized_entry, signal_paper._close
    monkeypatch.setattr(
        signal_paper, "sized_entry", lambda *a, **k: order.append("check") or checked(*a, **k)
    )
    monkeypatch.setattr(
        signal_paper, "_close", lambda *a, **k: order.append("close") or closed(*a, **k)
    )
    refused = open_(env, BAD_RR, alternates=[plan("claude", 20, 5)])
    assert refused.code == "reward_risk_below_minimum" and order == ["check", "check"]
    assert [t.status for t in trades(env)] == ["open"]  # no valid plan: the SELL stays
    order.clear()
    open_(env, BAD_RR, alternates=[plan("claude", 15, 45)])
    assert order == ["check", "check", "close"]
    assert sorted((t.side, t.status) for t in trades(env)) == [("BUY", "open"), ("SELL", "closed")]


def test_the_reserve_plans_own_risk_is_throttled_in_a_whole_run(
    build: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refused, reserve = answered("gpt", "BUY", 0.9, 10, 3), answered("claude", "BUY", 0.7, 10, 20)
    reserve.output["risk"]["risk_fraction_of_initial"] = 0.004
    client = build(Factory(gpt=refused, claude=reserve))
    monkeypatch.setattr(signal_paper, "account_checks", lambda *_a, **_k: ([], 0.5))
    run_research(client)
    with db(client).session() as session:
        (trade,) = session.scalars(select(SignalPaperTrade)).all()
        assert trade.details["plan_fallback"]["agent"] == "claude"
        assert 0 < trade.risk_money <= 0.004 * 0.5 * signal_paper.balance(session, "mt5") + 1e-6


@pytest.mark.parametrize(
    ("engine", "throttle", "reserves"),
    [
        ("mt5", None, ["claude"]),
        ("mt5", 0.5, ["claude"]),
        ("mt5", 0.0, []),
        (signal_paper.BINANCE_SPOT, None, []),
    ],
)
def test_only_the_mt5_ledger_has_reserve_plans(client: TestClient, monkeypatch: pytest.MonkeyPatch, engine: str,
                                               throttle: float | None, reserves: list[str]) -> None:  # fmt: skip
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    seen: dict[str, Any] = {}
    monkeypatch.setattr(service, "market_for", lambda _i: (engine, service.monitor))
    monkeypatch.setattr(service, "_entry_settings", lambda _e: (0.01, None, None, {}))
    monkeypatch.setattr(
        signal_paper,
        "open_from_signal",
        lambda *_a, **k: seen.update(k) or signal_paper.Refusal("synthetic", "x"),
    )
    lead, other = plan("gpt", 10, 3, 0.9), plan("claude", 10, 20)
    payload = {
        "final_signal": lead,
        "signals": [lead, other],
        "fusion": {"representative_signal": lead},
        "risk_multiplier": throttle,
    }
    with db(client).session() as session:
        assert (
            service._open_paper(session, "r", "q", "XAUUSD", payload, {"rates": []})["reason_code"]
            == "x"
        )
    assert [p["model"] for p in seen["alternates"]] == reserves


def test_the_scheduler_context_describes_the_plan_that_is_traded() -> None:
    def expires(paper: dict[str, Any] | None) -> datetime:
        outputs = [{"agent": a, "status": "ok", "action": "BUY", "confidence": c, "ttl_minutes": ttl, "stop_loss_pips": 10}
                   for a, c, ttl in (("gpt", 0.9, 15), ("claude", 0.7, 90))]  # fmt: skip
        built = scheduler_context.build({
            "symbol": "XAUUSD", "analysis_id": "a", "run_id": "r", "timeframe": "M15", "outputs": outputs, "paper": paper,
            "market_data": {"quote_time": "2026-12-01T09:59:59+00:00"},
            "fusion": {"action": "BUY", "average_confidence": 0.8, "details": {}}, "signal": None,
            "analysed_at": "2026-12-01T10:00:00+00:00"}, ttl_minutes=120)  # fmt: skip
        return datetime.fromisoformat(built.body["expires_at"].replace("Z", "+00:00"))

    start = datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert expires(None) - start == timedelta(minutes=15)
    assert expires({"opened": True, "plan_fallback": {"agent": "claude"}}) - start == timedelta(
        minutes=90
    )


# ================================================================ the epochs of the experiments
def test_pairs_of_the_new_request_are_never_pooled_with_the_earlier_ones(
    client: TestClient,
) -> None:
    at, key = datetime(2026, 12, 1, tzinfo=UTC), shadow.TRAIL_EXPERIMENT
    five, rules = (
        {"config": {"decision_epoch": "five-agent-entry/1"}},
        {"request_epoch": ENTRY_RULES_EPOCH},
    )
    with db(client).session() as session:
        session.add(ShadowExperiment(key=key, kind="exit_pair", protocol={}, protocol_sha256="x", status="running",
                                     observation_start=at, data_use_reference="synthetic"))  # fmt: skip
        session.flush()
        for i, facts in enumerate([{}, {}, {}, five, five, rules, {**five, **rules}]):
            run = AnalysisRun(source_key=f"e{i}", source="operator", data_origin="demo", instrument="XAUUSD", timeframe="M15",
                              started_at=at, status="completed", simulated=False, provenance=facts)  # fmt: skip
            session.add(run)
            session.flush()
            session.add(SignalPaperTrade(id=f"t{i}", run_id=run.id, engine="mt5", instrument="XAUUSD", side="BUY", volume=0.1,
                                         entry_price=1000, stop_loss=990, take_profit=1030, risk_money=100, status="closed",
                                         opened_at=at, expires_at=at, closed_at=at, details={}))  # fmt: skip
            for arm in ("A0", "P5"):
                session.add(ShadowPosition(experiment_key=key, arm=arm, pair_id=f"t{i}", instrument="XAUUSD", side="BUY", volume=0.1,
                                           entry_price=1000, initial_stop=990, stop=990, initial_risk=100, money_per_price=10,
                                           opened_at=at, expires_at=at, status="closed", closed_at=at, realized_r=0.1, net=10,
                                           details={"evaluable": True}))  # fmt: skip
        session.flush()
        seen = results.exit_pairs(session, key)
        session.rollback()
    assert seen["comparison"]["evaluable_pairs"] == 3 and seen["technical"]["evaluable_pairs"] == 7
    assert [
        seen[k]["pairs"]
        for k in ("five_agent_epoch", "entry_rules_epoch", "entry_rules_five_agent_epoch")
    ] == [2, 1, 1]


def test_entry_pairs_of_the_new_request_are_compared_apart_too(client: TestClient) -> None:
    at, key = datetime(2026, 12, 1, tzinfo=UTC), shadow.ENTRY_EXPERIMENT
    five, rules = (
        {"config": {"decision_epoch": "five-agent-entry/1"}},
        {"request_epoch": ENTRY_RULES_EPOCH},
    )
    old = {"request_epoch": "entry-rules/1"}
    with db(client).session() as session:
        session.add(ShadowExperiment(key=key, kind="entry_plan", protocol={}, protocol_sha256="x", status="running",
                                     observation_start=at, data_use_reference="synthetic"))  # fmt: skip
        session.flush()
        for i, facts in enumerate(
            [{}, {}, {}, {}, five, five, five, rules, rules, {**five, **rules}, {**five, **old}, old]
        ):
            run = AnalysisRun(source_key=f"n{i}", source="operator", data_origin="demo", instrument="XAUUSD", timeframe="M15",
                              started_at=at - timedelta(days=facts.get("request_epoch") == "entry-rules/1"), status="completed", simulated=False, provenance=facts)  # fmt: skip
            session.add(run)
            session.flush()
            session.add(AiTradePlan(id=f"p{i}", experiment_key=key, analysis_id=f"a{i}", run_id=run.id, instrument="XAUUSD",
                                    profile="intraday", side="BUY", entry_type="LIMIT", body={}, body_sha256=f"{i}", valid_from=at,
                                    valid_until=at, state="EXPIRED"))  # fmt: skip
            session.flush()
            session.add(ShadowPosition(experiment_key=key, arm="E0", pair_id=f"p{i}", instrument="XAUUSD", side="BUY", volume=0.1,
                                       entry_price=1000, initial_stop=990, stop=990, initial_risk=100, money_per_price=10,
                                       opened_at=at, expires_at=at, status="closed", closed_at=at, realized_r=0.1, net=10,
                                       details={}))  # fmt: skip
        session.flush()
        seen = results.entry_pairs(session, key)
        session.rollback()
    assert seen["comparison"]["evaluable_pairs"] == 4
    assert [
        seen[k]["pairs"]
        for k in ("five_agent_epoch", "entry_rules_epoch", "entry_rules_five_agent_epoch")
    ] == [3, 2, 1]
    assert (
        seen["technical"]["superseded_request_pairs"] == 2
    )  # an earlier request: counted, never pooled
