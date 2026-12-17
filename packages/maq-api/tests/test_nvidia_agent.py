"""v03.25.0: NVIDIA as the fifth research agent. It votes under the same fusion rules with an equal weight, only in a run that
selected it; without it nothing changes. The four-agent plan of AI Fusion 2.1 never counts it. No provider is contacted."""

from __future__ import annotations

import copy
import hashlib
import itertools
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
from maq_api.services import analysis_schedule, api_agents, providers
from maq_api.services.analysis import CORE_AGENTS, RESEARCH_AGENTS, with_extra_agents

from .test_ai_accounts import ACCOUNTS, NVIDIA_KEY, audit_rows, create, reauth
from .test_fusion2_integration import Desk
from .test_fusion21 import asked, cycle, last_run, live, managed, paper_trade  # noqa: F401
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

    db.upgrade()
    assert tests() == 1  # a rebuilt table would have deleted it (ON DELETE CASCADE)
    with db.session() as session:
        session.execute(insert, {"id": "n", "provider": "nvidia"})
    with pytest.raises(RuntimeError, match="MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS=1"):
        db.downgrade("0024_fusion2")
    monkeypatch.setenv("MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS", "1")
    db.downgrade("0024_fusion2")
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


# ================================================================ the hard limits: 3 an hour, 44 a day
def test_stored_values_above_the_hard_limits_count_as_the_limits(client: TestClient) -> None:
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        session.add(DashboardSetting(key="analysis_schedule", value={"max_runs_per_day": 60}))
        session.add(
            DashboardSetting(key="analysis_schedule_crypto", value={"max_runs_per_day": 60})
        )
        session.add(DashboardSetting(key=modes.SETTINGS_KEY, value={"max_cycles_per_hour": 6}))
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        assert analysis_schedule.load(session)["max_runs_per_day"] == 44
        assert (
            analysis_schedule.load(session, analysis_schedule.CRYPTO_PROFILE)["max_runs_per_day"]
            == 60
        )
        assert modes.load(session)["max_cycles_per_hour"] == 3
    seen = client.get("/api/v1/config/analysis-schedule").json()
    assert seen["limits"]["max_runs_cap"] == 44
    for url, change in (("/api/v1/config/analysis-schedule", {"max_runs_per_day": 45}),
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
