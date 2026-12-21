"""AQ #35: one failing provider never stops the others, never weakens the vote and never causes another call.

Fault injection only: the transport of every provider is replaced, nothing is sent and nothing is paid."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    FusionDecision,
    ScalpPosition,
    SignalPaperTrade,
)
from maq_api.scheduling import settings as modes
from maq_api.security.envelope import CredentialError
from maq_api.services import ai_accounts, analysis, analysis_schedule, api_agents
from maq_api.services.analysis import CORE_AGENTS, RESEARCH_AGENTS, AnalysisError
from tests.factories import research_signal

from .test_fusion2_integration import agents
from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401
from .test_scalping_engine import Rig

NAMES = list(CORE_AGENTS)
ANSWER = research_signal(symbol="EURUSD", action="BUY")


def service(client: TestClient) -> Any:
    return client.app.state.context.analysis  # type: ignore[attr-defined]


# ---------------------------------------------------------------- before a call: the scheduled panel
@pytest.mark.parametrize(("chosen", "blocked", "called"), [
    (NAMES, ["claude"], ["gpt", "gemini", "deepseek"]),
    (list(RESEARCH_AGENTS), ["gpt"], ["claude", "gemini", "deepseek", "nvidia"]),
    (list(RESEARCH_AGENTS), ["gpt", "nvidia"], ["claude", "gemini", "deepseek"]),
    (NAMES, ["nvidia"], NAMES),
    (NAMES, ["gpt", "claude"], None),  # two of four: refused, as before
    (["gpt", "claude", "gemini"], ["gpt"], None),
    (NAMES, NAMES, None),
])  # fmt: skip
def test_a_scheduled_run_leaves_one_unavailable_provider_out_and_needs_three(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, chosen: list[str], blocked: list[str], called: list[str] | None
) -> None:
    found = service(client)
    monkeypatch.setattr(found, "disabled_reason", lambda *_: None)
    monkeypatch.setattr(found, "selectable_agents", lambda *_: {a: "key rejected" if a in blocked else None for a in RESEARCH_AGENTS})
    ask = {"instrument": "XAUUSD", "timeframe": "M15", "mode": "research", "agents": chosen}
    with db(client).session() as session:
        if called is None:
            with pytest.raises(AnalysisError, match="key rejected"):
                found.create(session, **ask, scheduled=True)
            return
        request, _ = found.create(session, **ask, scheduled=True)
        assert request.agents["ids"] == called and request.paid_calls == len(called)
        assert set((request.provenance or {}).get("agents_left_out") or {}) == set(blocked) & set(chosen)
        if set(blocked) & set(chosen):  # a run started by hand still tells the operator
            with pytest.raises(AnalysisError, match="key rejected"):
                found.create(session, **ask)


def test_the_daily_limit_of_one_provider_does_not_stop_the_schedule(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = service(client)
    monkeypatch.setattr(found, "selectable_agents", lambda *_: dict.fromkeys(RESEARCH_AGENTS))
    monkeypatch.setattr(found, "usage_limits", lambda _s, ids, **_: {a: "daily limit reached (48/48)" for a in ids if a == "gpt"})
    with db(client).session() as session:
        assert found.scheduled_panel(session, NAMES) == (["claude", "gemini", "deepseek"], {"gpt": "daily limit reached (48/48)"})
        assert found.scheduled_panel(session, ["gpt", "claude"]) == (["gpt", "claude"], {})  # too few: refused by name


def test_one_unusable_key_stops_only_its_own_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    found = service(client)
    good = api_agents.ResolvedAccount("id", "claude", "model", 30, "synthetic")

    def resolve(ids: list[str], failed: dict[str, Exception]) -> dict[str, Any]:
        failed.update({a: CredentialError("credential_invalid", "detail that stays private") for a in ids if a in broken})
        return {a: good for a in ids if a not in broken}

    monkeypatch.setattr(found, "resolve_accounts", resolve)
    monkeypatch.setattr(analysis, "build_provider_agents", lambda _c, ids, *_a, **_k: [FakeAgent(a) for a in ids])
    broken = {"claude"}
    made = found._default_factory("research", NAMES)
    assert [a.name for a in made] == NAMES  # the call order, and so every tie, is unchanged
    status, signal, error = found._call_once(made[1], {}, 1, True)
    assert (status, signal) == ("error", None) and "not called" in error and "private" not in error
    broken = set(NAMES)
    with pytest.raises(CredentialError):
        found._default_factory("research", NAMES)


# ---------------------------------------------------------------- during a call: every failure of the directive
def http_error(status: int) -> Exception:
    answer = httpx.Response(status, request=httpx.Request("POST", "https://provider.invalid/"))
    kind = {401: openai.AuthenticationError, 429: openai.RateLimitError}.get(status, openai.APIStatusError)
    return kind(f"HTTP {status}", response=answer, body=None)


FAULTS: dict[str, Any] = {
    "invalid_credentials": http_error(401), "insufficient_credits": http_error(402), "rate_limit": http_error(429),
    "outage": http_error(503), "timeout": openai.APITimeoutError(httpx.Request("POST", "https://provider.invalid/")),
    "invalid_json": '{"action": "BUY", ', "not_json": "I would buy here.", "empty_object": "{}",
    "missing_field": json.dumps({k: v for k, v in ANSWER.items() if k != "risk"}),
    "unsupported_value": json.dumps({**ANSWER, "action": "STRONG_BUY"}),
    "confidence_out_of_range": json.dumps({**ANSWER, "confidence": 7}),
}  # fmt: skip


@pytest.mark.parametrize(("fault", "victim"), [(f, RESEARCH_AGENTS[n % 5]) for n, f in enumerate(FAULTS)])
def test_every_fault_costs_one_vote_and_no_second_call(
    build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, fault: str, victim: str  # noqa: F811
) -> None:
    """The real agents, parser and validation; only the HTTP call itself is replaced."""
    calls: list[str] = []

    def completion_for(account: api_agents.ResolvedAccount, *_: Any, **__: Any) -> Any:
        def complete(_system: str, _prompt: str) -> api_agents.ApiCall:
            calls.append(account.provider)
            if account.provider == victim:
                if isinstance(FAULTS[fault], Exception):
                    raise FAULTS[fault]
                return api_agents.ApiCall(FAULTS[fault], "m", {"prompt_tokens": 1, "completion_tokens": 1}, {})
            return api_agents.ApiCall(json.dumps({**ANSWER, "model": account.provider}), "m",
                                      {"prompt_tokens": 1, "completion_tokens": 1}, {})  # fmt: skip

        return complete

    client = build()
    found = service(client)
    monkeypatch.setattr(found, "selectable_agents", lambda *_a, **_k: dict.fromkeys(RESEARCH_AGENTS))
    monkeypatch.setattr(api_agents, "completion_for", completion_for)
    monkeypatch.setattr(found, "resolve_accounts", lambda ids, _failed=None: {
        a: api_agents.ResolvedAccount(None, a, "m", 30, "synthetic") for a in ids})  # type: ignore[arg-type]  # fmt: skip
    assert run_research(client, list(RESEARCH_AGENTS))["state"] == "partial"
    assert sorted(calls) == sorted(RESEARCH_AGENTS)  # one call each, none repeated
    with db(client).session() as session:
        rows = {o.agent_id: o.status for o in session.scalars(select(AgentOutput))}
        assert rows.pop(victim) in ("error", "timeout", "unavailable") and set(rows.values()) == {"ok"}
        fusion = session.scalars(select(FusionDecision)).one()
        assert fusion.action == "BUY" and fusion.directional_score < 1  # the missing vote still counts in the divisor


def test_one_survivor_decides_nothing(build: Callable[..., TestClient]) -> None:  # noqa: F811
    client = build(agents(**{n: FakeAgent(n, error="HTTP 503") for n in NAMES[:3]}))
    assert run_research(client, NAMES)["state"] == "partial"
    with db(client).session() as session:
        assert session.scalars(select(FusionDecision)).one().action == "HOLD"
        assert session.scalars(select(SignalPaperTrade)).all() == []


# ---------------------------------------------------------------- budgets and scalping
def test_the_intraday_budget_is_unchanged() -> None:
    assert (analysis_schedule.MT5_RUNS_CAP, analysis_schedule.MAX_PER_HOUR, modes.MAX_CYCLES_CAP) == (100, 3, 3)  # 1-100 chosen in the dashboard (operator, 2026-12-21); 3 an hour unchanged
    assert ai_accounts.MAX_DAILY_LIMIT == 1000 and analysis.MAX_PARALLEL_PROVIDERS == 5


def test_five_scalping_positions_and_failing_providers_do_not_touch_each_other(
    build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    factory: Factory = agents(gpt=FakeAgent("gpt", error="HTTP 429"), claude=FakeAgent("claude", error="HTTP 401"))
    client = build(factory, scalping_paper=True, background_tasks=False)
    rig = Rig(client, monkeypatch)
    rig.start()
    for n, price in enumerate((1000.0, 1001.2, 1002.4, 1003.6, 1004.8)):
        rig.signal(f"s{n}", price, target=20)
        rig.tick(price)
    assert rig.statuses() == ["open"] * 5 and factory.calls == 0 and rig.rows(AnalysisRun) == []
    before = [(p.id, p.volume, p.stop_loss) for p in rig.rows(ScalpPosition)]
    assert run_research(client, NAMES)["state"] == "partial"
    assert factory.calls == 4  # the analysis itself, once per agent
    rig.tick(1004.8)
    assert [(p.id, p.volume, p.stop_loss) for p in rig.rows(ScalpPosition)] == before and factory.calls == 4
