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
from maq_api.db.models import AgentOutput, AnalysisRun
from maq_api.fusion2 import activation, position_advice
from maq_api.services import api_agents, providers
from maq_api.services.analysis import CORE_AGENTS, RESEARCH_AGENTS, with_extra_agents

from .test_ai_accounts import ACCOUNTS, NVIDIA_KEY, Calls, create, reauth, tests_run  # noqa: F401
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
    for part in ("quorum", "regime_agreement"):
        assert five[part] == config[part]
    assert five["voting"]["thresholds"] == config["voting"]["thresholds"]
    fused = fuse_signals(votes(dict.fromkeys(RESEARCH_AGENTS, "BUY")), five)
    assert fused["action"] == "BUY" and fused["directional_score"] == pytest.approx(1.0)
    assert fused["quorum"]["configured_weight"] == pytest.approx(1.25)


def test_every_combination_of_five_votes_follows_the_same_rule() -> None:
    """3^5 votes plus a failed fifth agent: a direction needs a lead of two votes and two agreeing agents, as with four."""
    five = with_extra_agents(shipped(), ["nvidia"])
    for outcome in itertools.product(("BUY", "HOLD", "SELL", None), repeat=5):
        given = {m: a for m, a in zip(RESEARCH_AGENTS, outcome, strict=True) if a is not None}
        if not given:
            continue
        lead = sum(a == "BUY" for a in given.values()) - sum(a == "SELL" for a in given.values())
        expected = "BUY" if lead >= 2 else "SELL" if lead <= -2 else "HOLD"
        assert fuse_signals(votes(given), five)["action"] == expected, given
        four = {m: a for m, a in given.items() if m != "nvidia"}
        if (
            four and "nvidia" not in given
        ):  # it failed: the other four decide exactly as they do today
            assert (
                fuse_signals(votes(four), five)["action"]
                == fuse_signals(votes(four), shipped())["action"]
            )


def test_the_regime_rule_needs_four_of_five() -> None:
    five = with_extra_agents(shipped(), ["nvidia"])
    buy = dict.fromkeys(RESEARCH_AGENTS, "BUY")
    one = fuse_signals(votes(buy, {"gpt": "ranging"}), five)
    two = fuse_signals(votes(buy, {"gpt": "ranging", "claude": "ranging"}), five)
    assert one["action"] == "BUY" and two["action"] == "HOLD" and two["regime_ok"] is False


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
    assert config["fusion_extra_agents"] == ["nvidia"]
    assert config["fusion_config_sha256"] == hashlib.sha256(f"{plain}+nvidia".encode()).hexdigest()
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
    assert "fusion_extra_agents" not in config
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

    def enable(account: dict[str, Any], **change: Any) -> Any:
        return client.put(f"{ACCOUNTS}/{account['id']}", json={
            "version": account["version"], "enabled": True, **change, **reauth(client)})  # fmt: skip

    direct = "sk-" + "test-not-a-real-key-" + "0" * 8
    deepseek = create(client, key=direct, provider="deepseek", name="DeepSeek main").json()
    assert enable(deepseek, default_model="deepseek-flash").status_code == 200
    schedule = {"agents": [*CORE_AGENTS, "nvidia"]}
    early = client.put("/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)})
    assert early.status_code == 409 and early.json()["error"] == "agent_not_ready"

    nvidia = create(client, key=NVIDIA_KEY, provider="nvidia", name="NVIDIA main").json()
    assert nvidia["default_model"] == MODEL and nvidia["enabled"] is False
    assert (
        enable(nvidia, default_model="deepseek-ai/deepseek-v3.2").json()["error"]
        == "model_not_listed"
    )
    nvidia = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == nvidia["id"])
    assert enable(nvidia).json()["enabled"] is True
    accounts = {a["provider"]: a["enabled"] for a in client.get(ACCOUNTS).json()["accounts"]}
    assert accounts == {"deepseek": True, "nvidia": True}
    low = client.put("/api/v1/config/analysis-schedule", json={**schedule, **reauth(client)})
    assert low.status_code == 409 and low.json()["error"] == "agent_limit_too_low"  # 10 calls, 40 runs a day
    version = next(a for a in client.get(ACCOUNTS).json()["accounts"] if a["id"] == nvidia["id"])["version"]
    raised = client.put(f"{ACCOUNTS}/{nvidia['id']}", json={"version": version, "daily_call_limit": 48, **reauth(client)})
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
