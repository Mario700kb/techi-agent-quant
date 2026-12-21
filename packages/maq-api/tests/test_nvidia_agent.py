"""v03.25.0: NVIDIA as the fifth research agent. It votes under the same fusion rules with an equal weight, only in a run that
selected it; without it nothing changes. The four-agent plan of AI Fusion 2.1 never counts it. No provider is contacted."""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from fusion.fusion_engine import fuse_signals
from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    DashboardSetting,
    ShadowExperiment,
    ShadowPosition,
    SignalPaperTrade,
)
from maq_api.fusion2 import activation, position_advice, results, shadow
from maq_api.scheduling import settings as modes
from maq_api.services import ai_context, analysis_schedule, api_agents, providers
from maq_api.services.analysis import (
    CORE_AGENTS,
    RESEARCH_AGENTS,
    AnalysisError,
    build_provider_agents,
    schema_for,
    with_extra_agents,
)
from maq_core.config import load_config
from tests.factories import research_signal

from .test_ai_accounts import ACCOUNTS, NVIDIA_KEY, audit_rows, create, reauth
from .test_fusion2_integration import Desk
from .test_fusion21 import asked, cycle, events, last_run, live, managed, paper_trade  # noqa: F401
from .test_phase25_analysis import Factory, FakeAgent, build, run_research  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
FUSION = ROOT / "config" / "fusion_config.yaml"
MODEL = "nvidia/nemotron-3-ultra-550b-a55b"


def shipped() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(FUSION.read_text())
    return config


def votes(actions: dict[str, str], regimes: dict[str, str] | None = None) -> list[dict[str, Any]]:
    return [{"model": m, "action": a, "confidence": 0.7, "context": {"regime": (regimes or {}).get(m, "trending_up")}}
            for m, a in actions.items()]  # fmt: skip


# ================================================================ the fusion rule
def test_without_the_fifth_agent_the_configuration_is_the_file_itself() -> None:
    config = shipped()
    assert with_extra_agents(config, []) is config


def test_the_fifth_agent_has_the_weight_of_the_others_and_the_rules_stay() -> None:
    config = shipped()
    before = copy.deepcopy(config)
    five = with_extra_agents(config, ["nvidia"])
    assert config == before  # the shared configuration is never changed in place
    assert (
        five["models"] == list(RESEARCH_AGENTS)
        and five["voting"]["default_weights"]["nvidia"] == 0.25
    )
    assert five["quorum"] == config["quorum"]
    assert five["regime_agreement"] == {
        **config["regime_agreement"],
        "min_agreeing_by_valid": {5: 3},
    }
    assert five["voting"]["thresholds"] == config["voting"]["thresholds"]
    fused = fuse_signals(votes(dict.fromkeys(RESEARCH_AGENTS, "BUY")), five)
    assert fused["action"] == "BUY" and fused["directional_score"] == pytest.approx(1.0)
    assert fused["quorum"]["configured_weight"] == pytest.approx(1.25)


def test_every_combination_of_votes_and_failures_follows_the_same_direction_rule() -> None:
    """4^5 outcomes (BUY, HOLD, SELL, failed): a lead of two votes and two agreeing agents, as with four agents. When the
    fifth failed or was not asked, the other four decide exactly what the shipped configuration decides."""
    five, checked = with_extra_agents(shipped(), ["nvidia"]), 0
    for outcome in itertools.product(("BUY", "HOLD", "SELL", None), repeat=5):
        given = {m: a for m, a in zip(RESEARCH_AGENTS, outcome, strict=True) if a is not None}
        if not given:
            continue
        checked += 1
        lead = sum(a == "BUY" for a in given.values()) - sum(a == "SELL" for a in given.values())
        expected = "BUY" if lead >= 2 else "SELL" if lead <= -2 else "HOLD"
        fused = fuse_signals(votes(given), five)
        assert fused["action"] == expected, given
        assert fused["directional_score"] == pytest.approx(lead * 0.2)
        if "nvidia" not in given:
            assert fuse_signals(votes(given), shipped())["action"] == expected
    assert checked == 4**5 - 1


def needed(valid: int) -> int:
    """The smallest number of agreeing agents that passes today's rule (0.66) for up to four valid answers; three of five."""
    return {1: 1, 2: 2, 3: 2, 4: 3, 5: 3}[valid]


def test_every_regime_split_needs_three_of_four_and_three_of_five() -> None:
    """Every assignment of three regimes to one to five valid answers that all vote BUY, with and without the fifth agent."""
    plain, five = shipped(), with_extra_agents(shipped(), ["nvidia"])
    for valid in range(1, 6):
        for regimes in itertools.product(("trending_up", "ranging", "volatile"), repeat=valid):
            agreed = max(regimes.count(r) for r in set(regimes)) >= needed(valid)
            for names in itertools.combinations(RESEARCH_AGENTS, valid):
                signals = votes(dict.fromkeys(names, "BUY"), dict(zip(names, regimes, strict=True)))
                fused = fuse_signals(signals, five)
                assert fused["regime_ok"] is agreed, (names, regimes)
                assert fused["action"] == ("BUY" if agreed and valid >= 2 else "HOLD")
                if (
                    "nvidia" not in names
                ):  # four or fewer of the original agents: today's configuration says the same
                    today = fuse_signals(signals, plain)
                    assert (today["regime_ok"], today["action"]) == (
                        fused["regime_ok"],
                        fused["action"],
                    )


def test_every_direction_and_regime_combination_of_five_valid_agents() -> None:
    """3^5 votes x 2^5 regimes: both rules at once, and neither replaces the other."""
    five = with_extra_agents(shipped(), ["nvidia"])
    for actions in itertools.product(("BUY", "HOLD", "SELL"), repeat=5):
        lead = actions.count("BUY") - actions.count("SELL")
        for regimes in itertools.product(
            ("trending_up", "ranging"), repeat=5
        ):  # two regimes: one always has three
            by = dict(zip(RESEARCH_AGENTS, regimes, strict=True))
            fused = fuse_signals(votes(dict(zip(RESEARCH_AGENTS, actions, strict=True)), by), five)
            assert fused["action"] == ("BUY" if lead >= 2 else "SELL" if lead <= -2 else "HOLD")
    split = dict(
        zip(
            RESEARCH_AGENTS,
            ("trending_up", "trending_up", "ranging", "ranging", "volatile"),
            strict=True,
        )
    )
    assert (
        fuse_signals(votes(dict.fromkeys(RESEARCH_AGENTS, "SELL"), split), five)["action"] == "HOLD"
    )


def test_the_global_ratio_is_not_lowered_and_a_stricter_profile_is_kept() -> None:
    config = shipped()
    five = with_extra_agents(config, ["nvidia"])
    assert (
        config["regime_agreement"]["min_agreement_ratio"]
        == five["regime_agreement"]["min_agreement_ratio"]
        == 0.66
    )
    assert "min_agreeing_by_valid" not in config["regime_agreement"]
    strict = {
        **config,
        "regime_agreement": {**config["regime_agreement"], "min_agreement_ratio": 0.8},
    }
    assert "min_agreeing_by_valid" not in with_extra_agents(strict, ["nvidia"])["regime_agreement"]


def test_the_plan_comes_from_the_most_confident_agent_of_the_winning_side() -> None:
    """Confidence never changes a vote; the fifth agent can supply the stop and target like any other."""
    given = votes(
        {"gpt": "BUY", "claude": "BUY", "gemini": "HOLD", "deepseek": "HOLD", "nvidia": "BUY"}
    )
    given[-1]["confidence"], given[2]["confidence"] = 0.9, 0.99
    fused = fuse_signals(given, with_extra_agents(shipped(), ["nvidia"]))
    assert fused["action"] == "BUY" and fused["representative_signal"]["model"] == "nvidia"


# ================================================================ a whole run
def five_agents(**special: Any) -> Factory:
    return Factory(**{n: special.get(n) or FakeAgent(n, "HOLD") for n in RESEARCH_AGENTS})


def test_a_run_with_the_fifth_agent_counts_its_vote_and_is_its_own_cohort(
    build: Callable[..., TestClient],  # noqa: F811
) -> None:
    factory = five_agents(nvidia=FakeAgent("nvidia", "BUY"), gpt=FakeAgent("gpt", "BUY"))
    client = build(factory)
    assert run_research(client, list(RESEARCH_AGENTS))["state"] == "completed"
    assert [a.calls for a in factory.agents.values()] == [1] * 5
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        run = session.scalars(select(AnalysisRun)).one()
        fusion = run.fusion
        assert {o.agent_id for o in run.outputs} == set(RESEARCH_AGENTS)
        assert fusion.action == "BUY" and fusion.directional_score == pytest.approx(
            0.4
        )  # two of five
        assert fusion.details["weights"]["nvidia"] == 0.25
        config = run.provenance["config"]
    plain = hashlib.sha256(FUSION.read_bytes()).hexdigest()
    assert (
        config["fusion_extra_agents"] == ["nvidia"]
        and config["decision_epoch"] == "five-agent-entry/1"
    )
    assert (
        config["fusion_config_sha256"]
        == hashlib.sha256(f"{plain}+nvidia+five-agent-entry/1".encode()).hexdigest()
    )
    replay = client.get("/api/v1/ai-diagnostics/replay").json()
    assert replay["integrity"]["v1_live_reproduces_recorded"] == 1.0


def test_a_failed_fifth_agent_abstains_and_the_others_decide(
    build: Callable[..., TestClient],  # noqa: F811
) -> None:
    buyers = {n: FakeAgent(n, "BUY") for n in ("gpt", "claude")}
    client = build(five_agents(**buyers, nvidia=FakeAgent("nvidia", error="HTTP 429")))
    assert run_research(client, list(RESEARCH_AGENTS))["state"] == "partial"
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        assert session.scalars(select(AnalysisRun)).one().fusion.action == "BUY"


def test_a_run_of_the_four_agents_records_the_file_hash_as_before(
    build: Callable[..., TestClient],  # noqa: F811
) -> None:
    client = build(Factory(**{n: FakeAgent(n, "HOLD") for n in CORE_AGENTS}))
    run_research(client, list(CORE_AGENTS))
    config = last_run(client)[0]["config"]
    assert "fusion_extra_agents" not in config and "decision_epoch" not in config
    assert config["fusion_config_sha256"] == hashlib.sha256(FUSION.read_bytes()).hexdigest()


# ================================================================ the four-agent plan of AI Fusion 2.1
def test_the_fifth_agent_is_never_asked_about_a_position(asked: Any) -> None:  # noqa: F811
    """Its model has no price: asked like the others, it would have stopped the question for all of them."""
    client, factory = asked()
    factory.agents["nvidia"] = managed("nvidia")
    paper_trade(client)
    run_research(client, list(RESEARCH_AGENTS))
    assert factory.agents["nvidia"].calls == 1 and factory.agents["nvidia"].sections == [None]  # type: ignore[attr-defined]
    record = last_run(client)[0]["position_management"]
    assert (
        record["requested"] is True
        and set(record["answers"]) == set(position_advice.AGENTS)
        and record["usable"] == 4
    )


def test_a_failing_fifth_agent_never_trips_a_limit_of_the_approved_plan(live: Desk) -> None:  # noqa: F811
    for i in range(10):
        cycle(live, live.clock + timedelta(minutes=20 * i))
    with live.ctx.database.session() as session:
        for run in session.scalars(select(AnalysisRun)):
            run.outputs.append(
                AgentOutput(agent_id="nvidia", status="timeout", latency_ms=120000.0)
            )
        session.flush()
        rows = activation._cycle_rows(session, limit=20)
    assert len(rows) == 10 and all(
        r["answers"] == r["valid"] == 4 and r["timeouts"] == 0 for r in rows
    )


# ================================================================ the account
def test_the_request_goes_to_nvidia_with_direct_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake(key: str, model: str, timeout: float, **kwargs: Any) -> Any:
        seen.update(key=key, model=model, timeout=timeout, **kwargs)
        return lambda system, prompt: None

    monkeypatch.setattr(api_agents, "openai_completion", fake)
    api_agents.completion_for(
        api_agents.ResolvedAccount("a", "nvidia", MODEL, 60, NVIDIA_KEY), None
    )
    assert seen["base_url"] == "https://integrate.api.nvidia.com/v1" and seen["model"] == MODEL
    assert seen["extra"]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert seen["extra"]["max_tokens"] == 8192
    assert "extra_body" not in api_agents.nvidia_request(
        "moonshotai/kimi-k3.1-pro"
    )  # another model, another switch


def test_the_free_test_asks_nvidia_and_proves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []

    def listing(key: str, timeout: float, *, base_url: str | None = None) -> list[str]:
        seen.append(base_url)
        return [MODEL]

    monkeypatch.setattr(providers, "_test_openai", listing)
    result = providers.free_test("nvidia", NVIDIA_KEY)
    assert (
        result.state == "unverified"
        and result.models == [MODEL]
        and seen == [providers.NVIDIA_API_URL]
    )
    with pytest.raises(providers.KeyShapeError):
        providers.validate_key_shape("nvidia", "sk-" + "test-not-a-real-key-" + "0" * 8)


def test_an_nvidia_account_is_enabled_next_to_deepseek(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's case of 2026-12-17: DeepSeek stays on; the NVIDIA key gets its own agent."""
    listed = {"ids": [MODEL, "moonshotai/kimi-k3.1-pro"]}
    monkeypatch.setattr(providers, "free_test", lambda provider, key, **_: providers.TestResult(
        "yes" if provider == "deepseek" else "unverified", "listed", 5.0, listed["ids"]))  # fmt: skip

    def enable(
        account: dict[str, Any], **change: Any
    ) -> Any:  # inside the five-minute window of ``create``
        body = {"version": account["version"], "enabled": True, **change}
        return client.put(f"{ACCOUNTS}/{account['id']}", json=body)

    direct = "sk-" + "test-not-a-real-key-" + "0" * 8
    deepseek = create(client, key=direct, provider="deepseek", name="DeepSeek main").json()
    assert enable(deepseek, default_model="deepseek-flash").status_code == 200
    schedule = {"agents": [*CORE_AGENTS, "nvidia"]}
    early = client.put("/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)})
    assert early.status_code == 409 and early.json()["error"] == "agent_not_ready"

    nvidia = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA main").json()
    assert nvidia["default_model"] == MODEL and nvidia["enabled"] is False
    for partial in ({}, {"usage_basis": "evaluation"}, {"data_handling_confirmed": True},
                    {"usage_basis": "evaluation", "data_handling_confirmed": False}):  # fmt: skip
        assert enable(nvidia, **partial).json()["error"] == "usage_terms_unconfirmed"
    confirmed = {"usage_basis": "evaluation", "data_handling_confirmed": True}
    assert (
        enable(nvidia, default_model="deepseek-ai/deepseek-v3.2", **confirmed).json()["error"]
        == "model_not_listed"
    )
    nvidia = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == nvidia["id"])
    enabled = enable(nvidia, **confirmed).json()
    assert enabled.get("enabled") is True, enabled
    assert enabled["usage_approval"]["basis"] == "evaluation"
    (entry,) = [
        e
        for e in audit_rows(client)
        if e.target_id == nvidia["id"] and e.action == "credential.enabled"
    ]
    assert entry.details["usage_approval"]["terms"][
        "version"
    ] == "2025-09-19" and "test-not-a-real-key" not in str(entry.details)
    accounts = {a["provider"]: a["enabled"] for a in client.get(ACCOUNTS).json()["accounts"]}
    assert accounts == {"deepseek": True, "nvidia": True}
    low = client.put("/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)})
    assert (
        low.status_code == 409 and low.json()["error"] == "agent_limit_too_low"
    )  # 10 calls, 40 runs a day
    version = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == nvidia["id"])[
        "version"
    ]
    raised = client.put(
        f"{ACCOUNTS}/{nvidia['id']}",
        json={"version": version, "daily_call_limit": 48, **reauth(client)},
    )
    assert raised.status_code == 200
    # every chosen agent is checked before saving (operator 2026-12-21): DeepSeek's 10 calls cannot carry 40 runs either
    still = client.put("/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)})
    assert still.status_code == 409 and still.json()["error"] == "agent_limit_too_low"
    assert "deepseek" in still.json()["message"] and "nvidia" not in still.json()["message"]
    version = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == deepseek["id"])["version"]
    assert client.put(f"{ACCOUNTS}/{deepseek['id']}",
                      json={"version": version, "daily_call_limit": 48, **reauth(client)}).status_code == 200  # fmt: skip
    agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
    assert agents["nvidia"]["configured"] is True and agents["nvidia"]["model"] == MODEL
    assert (
        client.put(
            "/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)}
        ).status_code
        == 200
    )


def test_the_migration_keeps_accounts_and_their_tests_both_ways(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import command

    from maq_api.db.session import Database, alembic_config

    db = Database(f"sqlite:///{tmp_path / 'm.db'}")
    with db.engine.begin() as connection:
        config = alembic_config(db.url)
        config.attributes["connection"] = connection
        command.upgrade(config, "0024_fusion2")
    insert = text("INSERT INTO ai_accounts (id, provider, name, auth_method, enabled, timeout_seconds, daily_call_limit, "
                  "version, created_at, updated_at) "
                  "VALUES (:id, :provider, :id, 'api_key', 1, 120, 10, 1, '2026-01-01', '2026-01-01')")  # fmt: skip
    with db.session() as session:
        session.execute(insert, {"id": "a", "provider": "gpt"})
        session.execute(text("INSERT INTO ai_account_tests (id, ai_account_id, kind, state, detail, created_at) "
                             "VALUES ('t', 'a', 'free', 'yes', 'd', '2026-01-01')"))  # fmt: skip

    def tests() -> int:
        with db.session() as session:
            return int(session.execute(text("SELECT count(*) FROM ai_account_tests")).scalar() or 0)

    with db.engine.begin() as connection:  # this test is about 0025 alone, whatever the newest revision is
        config = alembic_config(db.url)
        config.attributes["connection"] = connection
        command.upgrade(config, "0025_nvidia_agent")
    assert tests() == 1  # a rebuilt table would have deleted it (ON DELETE CASCADE)
    with db.session() as session:
        session.execute(insert, {"id": "n", "provider": "nvidia"})
    with pytest.raises(RuntimeError, match="MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS=1"):
        db.downgrade("0024_fusion2")
    monkeypatch.setenv("MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS", "1")
    agents = [*CORE_AGENTS, "nvidia"]
    with db.session() as session:
        session.add(
            DashboardSetting(key="analysis_schedule", value={"enabled": True, "agents": agents})
        )
        session.add(
            DashboardSetting(
                key="analysis", value={"default_agents": agents, "cost_per_call_usd": {"nvidia": 1}}
            )
        )
        session.add(DashboardSetting(key="preferences", value={"note": "nvidia"}))
    db.downgrade("0024_fusion2")
    with (
        db.session() as session
    ):  # an older build refuses a schedule that names an agent it does not know
        left = {r.key: r.value for r in session.scalars(select(DashboardSetting))}
        assert left["analysis_schedule"] == {"enabled": True, "agents": list(CORE_AGENTS)}
        assert left["analysis"] == {"default_agents": list(CORE_AGENTS), "cost_per_call_usd": {}}
        assert left["preferences"] == {"note": "nvidia"}
    with db.session() as session:
        row = session.execute(
            text("SELECT provider, enabled, deleted_at IS NOT NULL FROM ai_accounts WHERE id = 'n'")
        ).one()
    assert tuple(row) == ("deepseek", 0, 1) and tests() == 1


def test_switching_the_agent_off_ends_the_confirmation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        providers,
        "free_test",
        lambda *_, **__: providers.TestResult("unverified", "listed", 5.0, [MODEL]),
    )
    account = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA main").json()

    def put(**change: Any) -> dict[str, Any]:
        seen = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == account["id"])
        body = {"version": seen["version"], **change, **reauth(client)}
        answer: dict[str, Any] = client.put(f"{ACCOUNTS}/{account['id']}", json=body).json()
        return answer

    assert (
        put(enabled=True, usage_basis="subscription", data_handling_confirmed=True)["enabled"]
        is True
    )
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    assert service.selectable_agents()["nvidia"] is None
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        session.execute(text("DELETE FROM dashboard_settings WHERE key = 'nvidia_usage_approval'"))
    assert (
        "terms of use are not confirmed" in service.selectable_agents()["nvidia"]
    )  # an enabled row alone is not enough
    assert put(enabled=False)["usage_approval"] is None
    assert put(enabled=True)["error"] == "usage_terms_unconfirmed"


# ================================================================ the hard limits: 3 an hour, 100 a day (44 until 2026-12-21, then 54)
def test_stored_values_above_the_hard_limits_count_as_the_limits(client: TestClient) -> None:
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        session.add(DashboardSetting(key="analysis_schedule", value={"max_runs_per_day": 170}))
        session.add(
            DashboardSetting(key="analysis_schedule_crypto", value={"max_runs_per_day": 60})
        )
        session.add(DashboardSetting(key=modes.SETTINGS_KEY, value={"max_cycles_per_hour": 6}))
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        assert analysis_schedule.load(session)["max_runs_per_day"] == 100
        assert (
            analysis_schedule.load(session, analysis_schedule.CRYPTO_PROFILE)["max_runs_per_day"]
            == 60
        )
        assert modes.load(session)["max_cycles_per_hour"] == 3
    seen = client.get("/api/v1/config/analysis-schedule").json()
    assert seen["limits"]["max_runs_cap"] == 100
    for url, change in (("/api/v1/config/analysis-schedule", {"max_runs_per_day": 101}),
                        ("/api/v1/scheduler/settings", {"max_cycles_per_hour": 4})):  # fmt: skip
        assert client.put(url, json={**change, **reauth(client)}).status_code == 422


# ================================================================ the experiments keep their two epochs apart
def test_five_agent_entries_are_never_pooled_with_the_four_agent_pairs(live: Desk) -> None:  # noqa: F811
    at = live.clock
    with live.ctx.database.session() as session:
        session.add(
            ShadowExperiment(
                key=shadow.TRAIL_EXPERIMENT,
                kind="exit_pair",
                protocol={},
                protocol_sha256="x",
                status="running",
                observation_start=at,
                data_use_reference="synthetic",
            )
        )
        session.flush()
        for i in range(4):
            extra = {"decision_epoch": "five-agent-entry/1"} if i == 3 else {}
            run = AnalysisRun(source_key=f"e{i}", source="operator", data_origin="demo", instrument="XAUUSD", timeframe="M15",
                              started_at=at, completed_at=at, status="completed", simulated=False,
                              provenance={"config": {"fusion_config_sha256": "x", **extra}})  # fmt: skip
            session.add(run)
            session.flush()
            session.add(SignalPaperTrade(id=f"t{i}", run_id=run.id, engine="mt5", instrument="XAUUSD", side="BUY", volume=0.1,
                                         entry_price=1000, stop_loss=990, take_profit=1030, risk_money=100, status="closed",
                                         opened_at=at, expires_at=at, closed_at=at, details={}))  # fmt: skip
            for arm, r in (("A0", 0.1), ("P5", 0.2)):
                session.add(ShadowPosition(experiment_key=shadow.TRAIL_EXPERIMENT, arm=arm, pair_id=f"t{i}", instrument="XAUUSD",
                                           side="BUY", volume=0.1, entry_price=1000, initial_stop=990, stop=990, initial_risk=100,
                                           money_per_price=10, opened_at=at, expires_at=at, status="closed", closed_at=at,
                                           realized_r=r, net=10, details={"evaluable": True}))  # fmt: skip
        session.flush()
        assert results.five_agent_pairs(session, shadow.TRAIL_EXPERIMENT) == {"t3"}
        seen = results.exit_pairs(session, shadow.TRAIL_EXPERIMENT)
    assert seen["comparison"]["evaluable_pairs"] == 3 and seen["technical"]["evaluable_pairs"] == 4
    assert seen["five_agent_epoch"]["pairs"] == 1
    assert (
        seen["comparison"]["mean_difference_r"]
        is seen["five_agent_epoch"]["comparison"]["mean_difference_r"]
        is None
    )


def test_the_frozen_protocols_and_the_plan_have_the_deployed_hashes() -> None:
    deployed = {"SQ-XAU-A0-00": "5c216059", "SQ-XAU-ENTRY-01": "ba994d2a", "SQ-XAU-EXIT-01": "459d5a9c",
                "SQ-XAU-EXIT-02": "4026ae0c", "SQ-XAU-EXIT-03": "bf47ed77", "SQ-XAU-SCALP-01": "cdedfc6e"}  # fmt: skip
    assert {k: shadow.protocol_sha256(k)[:8] for k in deployed} == deployed
    assert activation.plan_sha256()[:16] == "5c435167861f14ed"


# ================================================================ findings of the independent review (2026-12-17)
def enabled_account(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, **fields: Any
) -> dict[str, Any]:
    listing = providers.TestResult("unverified", "listed", 5.0, [MODEL])
    monkeypatch.setattr(providers, "free_test", lambda *_, **__: listing)
    account = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA main", **fields).json()
    body = {
        "version": account["version"],
        "enabled": True,
        "usage_basis": "evaluation",
        "data_handling_confirmed": True,
    }
    done: dict[str, Any] = client.put(f"{ACCOUNTS}/{account['id']}", json=body).json()
    assert done.get("enabled") is True, done
    return done


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("named", ["nvidia", "nemotron-3-ultra", "gpt"])
def test_the_real_parser_accepts_the_fifth_agent_whatever_it_calls_itself(
    monkeypatch: pytest.MonkeyPatch, named: str, compact: bool
) -> None:
    """The shared schema lists four names: every answer of the fifth agent would have been refused."""
    sent: dict[str, str] = {}

    def completion(account: Any, _params: Any, **_: Any) -> Any:
        def complete(system: str, prompt: str) -> api_agents.ApiCall:
            sent[account.provider] = system + prompt
            return api_agents.ApiCall(
                json.dumps(research_signal(model=named, action="BUY")), account.model, None
            )

        return complete

    monkeypatch.setattr(api_agents, "completion_for", completion)
    accounts = {
        n: api_agents.ResolvedAccount(n, n, f"m-{n}", 60, "k" * 24) for n in ("gpt", "nvidia")
    }
    fmt = ai_context.RequestFormat(compact_context=compact)
    gpt, nvidia = build_provider_agents(
        load_config(ROOT / "config"),
        ["gpt", "nvidia"],
        str(ROOT),
        accounts=accounts,
        request_format=fmt,
    )
    signal = nvidia.generate_signal({"symbol": "XAUUSD", "timeframe": "M15", "rates": []})
    assert signal["model"] == "nvidia" and signal["action"] == "BUY"
    if named == "gpt":
        assert (
            gpt.generate_signal({"symbol": "XAUUSD", "timeframe": "M15", "rates": []})["model"]
            == "gpt"
        )
        assert (
            "nvidia" not in sent["gpt"] and '"deepseek"' in sent["gpt"]
        )  # the four agents' requests are untouched
    shared = json.loads((ROOT / "agents/prompts/output_schema.json").read_text())
    assert schema_for("gpt", shared) is shared and schema_for("nvidia", shared)["properties"][
        "model"
    ]["enum"] == ["nvidia"]
    assert shared["properties"]["model"]["enum"] == ["gpt", "claude", "gemini", "deepseek"]


def test_an_unavailable_fifth_agent_is_left_out_of_a_scheduled_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "disabled_reason", lambda *_: None)
    monkeypatch.setattr(service, "selectable_agents",
                        lambda *_: {**dict.fromkeys(CORE_AGENTS), "nvidia": "needs an enabled NVIDIA account"})  # fmt: skip
    ask = {
        "instrument": "XAUUSD",
        "timeframe": "M15",
        "mode": "research",
        "agents": list(RESEARCH_AGENTS),
    }
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        request, _ = service.create(session, **ask, scheduled=True)
        assert request.agents["ids"] == list(CORE_AGENTS) and request.paid_calls == 4
        assert "NVIDIA account" in request.provenance["agents_left_out"]["nvidia"]
        with pytest.raises(AnalysisError, match="nvidia"):  # chosen by hand: the operator is told
            service.create(session, **ask)
        with pytest.raises(AnalysisError):
            service.create(session, **{**ask, "agents": ["nvidia"]}, scheduled=True)


def test_runs_with_one_core_agent_and_the_fifth_never_judge_the_parallel_stage(live: Desk) -> None:  # noqa: F811
    with live.ctx.database.session() as session:
        for i in range(2):
            called = [{"agent": a, "attempts": 1} for a in ("gpt", "nvidia")]
            run = AnalysisRun(source_key=f"m{i}", source="operator", data_origin="demo", instrument="XAUUSD", timeframe="M15",
                              started_at=live.clock, completed_at=live.clock, status="completed", simulated=False,
                              provenance={"calls": called, "timing": {"providers_mode": "parallel"}})  # fmt: skip
            run.outputs += [AgentOutput(agent_id=c["agent"], status="ok") for c in called]
            session.add(run)
        session.flush()
        assert activation._cycle_rows(session, limit=20) == []


def test_a_run_of_the_fifth_agent_alone_asks_nothing_about_the_position(asked: Any) -> None:  # noqa: F811
    client, factory = asked()
    factory.agents["nvidia"] = managed("nvidia")
    paper_trade(client)
    run_research(client, ["nvidia"])
    assert (
        "position_management" not in last_run(client)[0]
        and events(client, "management_advice") == []
    )


def test_every_way_to_stop_the_account_ends_the_confirmation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maq_api.services import ai_accounts

    def approval() -> Any:
        with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
            return ai_accounts.usage_approval(session)

    account = enabled_account(client, monkeypatch)
    assert account["timeout_seconds"] == 60 and approval() is not None
    changed = client.put(
        f"{ACCOUNTS}/{account['id']}",
        json={"version": account["version"], "default_model": "nvidia/other"},
    )
    assert changed.json()["error"] == "model_not_listed"  # also while it is enabled
    monkeypatch.setattr(
        providers, "free_test", lambda *_, **__: providers.TestResult("no", "key rejected", 5.0, [])
    )
    assert (
        client.post(f"{ACCOUNTS}/{account['id']}/test", json={}).json()["enabled"] is False
        and approval() is None
    )
    monkeypatch.setattr(
        providers,
        "free_test",
        lambda *_, **__: providers.TestResult("unverified", "not reachable", 5.0, []),
    )
    version = next(a for a in client.get(ACCOUNTS).json()["accounts"])["version"]
    body = {
        "version": version,
        "enabled": True,
        "usage_basis": "evaluation",
        "data_handling_confirmed": True,
    }
    assert (
        client.put(f"{ACCOUNTS}/{account['id']}", json=body).json()["error"] == "test_required"
    )  # nothing was listed


def test_deleting_the_account_ends_the_confirmation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = enabled_account(client, monkeypatch)
    assert client.post(f"{ACCOUNTS}/{account['id']}/delete", json={}).status_code == 200
    again = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA main").json()
    assert again["usage_approval"] is None and again["enabled"] is False


def test_the_recorded_name_of_the_deepseek_provider_is_unchanged() -> None:
    info = providers.PROVIDERS["deepseek"]
    assert info.label == "DeepSeek (NVIDIA or DeepSeek API)" and info.shown == "DeepSeek"


@pytest.mark.parametrize("stop", ["delete", "delete_key", "disable"])
def test_stopping_a_spare_account_keeps_the_confirmation_of_the_enabled_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    enabled_account(client, monkeypatch)
    spare = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA spare").json()
    url = f"{ACCOUNTS}/{spare['id']}"
    done = (
        client.put(url, json={"version": spare["version"], "enabled": False})
        if stop == "disable"
        else client.post(f"{url}/delete" if stop == "delete" else f"{url}/key/delete", json={})
    )
    assert done.status_code == 200
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    assert service.selectable_agents()["nvidia"] is None
