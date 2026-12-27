"""Operator-controlled AI analysis and agent connectivity probes.

No test reaches a provider: agents are fakes injected through the agent
factory, probes use a fake process runner and httpx.MockTransport.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from maq_api.db.models import AgentOutput, AnalysisRequest, AnalysisRun
from maq_api.services import ai_costs
from maq_api.services.agent_probe import AgentProber
from maq_api.services.analysis import SimulatedAgent, build_provider_agents
from maq_brokers.mt5 import Mt5Broker
from maq_core import safety
from maq_core.clock import ManualClock
from maq_core.config import load_config
from tests.fakes.mt5_server import SimulatedTerminal

TERMINAL = {"completed", "partial", "failed", "discarded", "expired", "interrupted"}


class FakeAgent:
    def __init__(self, name: str, action: str = "BUY", confidence: float = 0.7, *,
                 error: str | None = None, gate: threading.Event | None = None) -> None:  # fmt: skip
        self.name, self.model = name, f"fake-{name}"
        self.action, self.confidence, self.error, self.gate = action, confidence, error, gate
        self.calls: list[dict[str, Any]] = []
        self.last_usage: dict[str, int] | None = None

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(snapshot)
        if self.gate is not None:
            self.gate.wait(5)
        if self.error:
            raise RuntimeError(self.error)
        self.last_usage = {"prompt_tokens": 1200, "completion_tokens": 300}
        signal = SimulatedAgent(self.name).generate_signal(snapshot)
        signal.update(action=self.action, confidence=self.confidence)
        signal["analysis"]["setup"] = f"{self.name} fake rationale"
        return signal


class Factory:
    def __init__(self, **agents: FakeAgent) -> None:
        self.agents = agents
        self.invocations: list[tuple[str, list[str]]] = []

    def __call__(self, mode: str, ids: list[str]) -> list[Any]:
        self.invocations.append((mode, ids))
        return [self.agents.get(i) or FakeAgent(i) for i in ids]

    @property
    def calls(self) -> int:
        return sum(len(a.calls) for a in self.agents.values())


def wait_done(client: TestClient, request_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/analysis/requests/{request_id}").json()
        if body["state"] in TERMINAL:
            return body
        time.sleep(0.02)
    raise AssertionError(f"request {request_id} did not finish: {body}")


def demo_terminal(stale: bool = False) -> SimulatedTerminal:
    now = datetime.now(UTC).replace(microsecond=0) - (timedelta(hours=2) if stale else timedelta(0))
    sim = SimulatedTerminal(now=now)
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    # One-minute bars ending at the terminal's clock (research needs current bars).
    sim.set_rates(
        "EURUSD", [1.08 + i * 0.0001 for i in range(120)], start=int(now.timestamp()) - 60 * 120
    )
    sim.account = {**sim.account, "login": 55554444}
    return sim


@pytest.fixture
def paid(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., TestClient]]:
    """A client with paid analysis enabled, all research agents selectable and a demo gateway."""

    def build(
        factory: Factory,
        *,
        sim: SimulatedTerminal | None = None,
        connect: bool = True,
        expect_pass: bool | None = True,
    ) -> TestClient:
        terminal = sim or demo_terminal()
        client = make_client(
            broker_factory=(lambda: Mt5Broker(terminal, clock=ManualClock(terminal.now))) if connect else None,
            paid_analysis_enabled=True, instruments=("EURUSD",),
        )  # fmt: skip
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        service._factory = factory
        monkeypatch.setattr(
            service,
            "selectable_agents",
            lambda *_a, **_k: dict.fromkeys(("gpt", "claude", "gemini", "deepseek")),
        )
        if connect:
            report = client.post("/api/v1/gateway/diagnostics").json()  # polls on the app's loop
            if expect_pass is not None:
                assert report["passed"] is expect_pass
        return client

    yield build


def create(
    client: TestClient, mode: str = "research", agents: list[str] | None = None, **extra: Any
) -> httpx.Response:
    body = {
        "instrument": "EURUSD",
        "timeframe": "M15",
        "mode": mode,
        "agents": agents or ["gpt", "claude", "deepseek"],
    }
    return client.post("/api/v1/analysis/requests", json={**body, **extra})


class TestDisabledByDefault:
    def test_paid_analysis_is_refused_until_the_operator_enables_it(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client()
        factory = Factory()
        client.app.state.context.analysis._factory = factory  # type: ignore[attr-defined]
        config = client.get("/api/v1/analysis/config").json()
        research = {m["id"]: m for m in config["modes"]}["research"]
        assert config["paid_enabled"] is False and research["available"] is False
        assert "MAQ_API_ENABLE_PAID_ANALYSIS" in research["reason"]
        response = create(client)
        assert response.status_code == 403 and response.json()["detail"]["error"] == "disabled"
        assert factory.invocations == []

    def test_the_trading_department_is_not_selectable(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        client = make_client()
        options = {a["id"]: a for a in client.get("/api/v1/analysis/config").json()["agents"]}
        assert "trading" not in options  # removed from the inventory in v03.25.0
        assert create(client, "offline_simulation", ["trading"]).status_code == 422


class TestOfflineSimulation:
    def test_runs_free_and_is_labelled(self, make_client: Callable[..., TestClient]) -> None:
        client = make_client(instruments=("XAUUSD",))
        response = create(client, "offline_simulation", ["gpt", "gemini"], instrument="XAUUSD")
        assert response.status_code == 201
        created = response.json()
        assert created["confirmation_code"] is None and created["paid_calls"] == 0
        done = wait_done(client, created["id"])
        # No gateway: synthetic bars, labelled as such (Phase 2.5: "synthetic", not "simulated").
        assert done["state"] == "completed" and done["data_source"] == "synthetic"
        run = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()
        assert run["run"]["data_origin"] == "synthetic" and run["run"]["source"] == "operator"
        assert run["run"]["simulated"] is True
        assert all("SIMULATED" in (o["rationale"] or "") for o in run["outputs"])
        stages = {s["stage"]: s for s in run["signal"]["lifecycle"]["stages"]}
        assert stages["execution"]["status"] == "not_executed"
        assert "not a trading authorization" in stages["execution"]["detail"]
        # Simulated outputs say nothing about the real providers.
        agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        assert agents["gpt"]["stats"]["outputs"] == 0
        assert agents["gpt"]["last_success_at"] is None and agents["gpt"]["last_latency_ms"] is None

    def test_uses_live_demo_data_when_connected(self, paid: Callable[..., TestClient]) -> None:
        client = paid(Factory())
        client.app.state.context.analysis._factory = (
            client.app.state.context.analysis._default_factory
        )  # type: ignore[attr-defined]
        done = wait_done(client, create(client, "offline_simulation", ["claude"]).json()["id"])
        assert done["data_source"] == "mt5-gateway" and done["data_age_seconds"] is not None


class TestPaidResearch:
    def test_confirmation_flow_calls_each_agent_exactly_once(
        self, paid: Callable[..., TestClient]
    ) -> None:
        factory = Factory(
            gpt=FakeAgent("gpt"),
            claude=FakeAgent("claude"),
            deepseek=FakeAgent("deepseek", "SELL", 0.4),
        )
        client = paid(factory)
        client.put(
            "/api/v1/settings/analysis",
            json={"cost_per_call_usd": {"gpt": 0.02, "claude": 0.03, "deepseek": 0.001}},
        )
        created = create(client).json()
        assert created["state"] == "awaiting_confirmation" and created["paid_calls"] == 3
        assert created["estimated_cost_usd"] == pytest.approx(0.051)
        code = created["confirmation_code"]
        assert code and len(code) == 6
        assert (
            factory.invocations == [] and factory.calls == 0
        )  # nothing called before confirmation
        rid = created["id"]
        wrong = client.post(
            f"/api/v1/analysis/requests/{rid}/confirm",
            json={"confirmation_code": "ZZZZZZ", "acknowledge_costs": True},
        )
        assert wrong.status_code == 422
        unack = client.post(
            f"/api/v1/analysis/requests/{rid}/confirm",
            json={"confirmation_code": code, "acknowledge_costs": False},
        )
        assert unack.status_code == 422
        assert factory.calls == 0
        ok = client.post(
            f"/api/v1/analysis/requests/{rid}/confirm",
            json={"confirmation_code": code, "acknowledge_costs": True},
        )
        assert ok.status_code == 200 and ok.json()["cost_acknowledged"] is True
        # ENG-05: the paid confirmation is attributable in the config audit chain
        from maq_api.db.models import ConfigAuditEvent

        with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            events = [(e.action, e.target_id, e.actor_operator_id, (e.details or {}).get("paid_calls"))
                      for e in db.query(ConfigAuditEvent).filter(ConfigAuditEvent.action == "analysis.paid_run_confirmed")]  # fmt: skip
        assert len(events) == 1 and events[0][1] == rid and events[0][2] and events[0][3] == 3
        done = wait_done(client, rid)
        assert done["state"] == "completed" and done["data_source"] == "mt5-gateway"
        assert [len(a.calls) for a in factory.agents.values()] == [1, 1, 1]
        assert all("login" not in a.calls[0].get("account", {}) for a in factory.agents.values())
        assert "55554444" not in str(factory.agents["gpt"].calls[0])
        run = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()
        assert (
            run["run"]["data_origin"] == "demo"
            and run["fusion"] is not None
            and run["risk"] is not None
        )
        outputs = {o["agent_id"]: o for o in run["outputs"]}
        assert outputs["gpt"]["tokens_in"] == 1200 and outputs["gpt"]["cost_usd"] == 0.02
        assert outputs["deepseek"]["action"] == "SELL"
        again = client.post(
            f"/api/v1/analysis/requests/{rid}/confirm",
            json={"confirmation_code": code, "acknowledge_costs": True},
        )
        assert again.status_code == 409  # single use
        assert [len(a.calls) for a in factory.agents.values()] == [1, 1, 1]

    def test_a_failing_agent_is_recorded_and_never_retried(
        self, paid: Callable[..., TestClient]
    ) -> None:
        broken = FakeAgent("claude", error="upstream 500, key nvapi-abcdefghijklmnopqrstu rejected")
        factory = Factory(gpt=FakeAgent("gpt"), claude=broken)
        client = paid(factory)
        created = create(client, agents=["gpt", "claude"]).json()
        client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                    json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        done = wait_done(client, created["id"])
        assert done["state"] == "partial" and len(broken.calls) == 1
        assert "nvapi-abcdefghijklmnopqrstu" not in done["error"] and "[redacted]" in done["error"]
        outputs = {
            o["agent_id"]: o
            for o in client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["outputs"]
        }
        assert (
            outputs["claude"]["status"] == "error" and outputs["claude"]["latency_ms"] is not None
        )

    def test_all_agents_failing_is_a_failed_run(self, paid: Callable[..., TestClient]) -> None:
        client = paid(Factory(gpt=FakeAgent("gpt", error="timeout")))
        created = create(client, agents=["gpt"]).json()
        client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                    json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        done = wait_done(client, created["id"])
        assert done["state"] == "failed"
        assert (
            client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["run"]["status"]
            == "failed"
        )

    def test_expired_codes_and_discard(self, paid: Callable[..., TestClient]) -> None:
        factory = Factory()
        client = paid(factory)
        created = create(client, agents=["gpt"]).json()
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as session:
            session.execute(
                update(AnalysisRequest).values(
                    confirmation_expires_at=datetime.now(UTC) - timedelta(seconds=1)
                )
            )
        response = client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                               json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert response.status_code == 410
        assert client.get(f"/api/v1/analysis/requests/{created['id']}").json()["state"] == "expired"
        second = create(client, agents=["gpt"]).json()
        assert (
            client.post(f"/api/v1/analysis/requests/{second['id']}/discard").json()["state"]
            == "discarded"
        )
        late = client.post(f"/api/v1/analysis/requests/{second['id']}/confirm",
                           json={"confirmation_code": second["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert late.status_code == 409
        assert factory.calls == 0 and factory.invocations == []

    def test_no_live_demo_data_means_no_paid_run(self, paid: Callable[..., TestClient]) -> None:
        factory = Factory()
        client = paid(factory, connect=False)
        created = create(client, agents=["gpt"]).json()
        response = client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                               json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert response.status_code == 409 and response.json()["detail"]["error"] == "no_data"
        assert (
            client.get(f"/api/v1/analysis/requests/{created['id']}").json()["state"]
            == "awaiting_confirmation"
        )
        assert factory.invocations == []

    def test_stale_quotes_are_not_sent_to_paid_providers(
        self, paid: Callable[..., TestClient]
    ) -> None:
        factory = Factory()
        # Connected, quotes 2 h old: STALE on a weekday, MARKET CLOSED on a weekend (the link
        # itself is then healthy), refused either way.
        client = paid(factory, sim=demo_terminal(stale=True), expect_pass=None)
        created = create(client, agents=["gpt"]).json()
        response = client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                               json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert response.status_code == 409 and "stale" in response.json()["detail"]["message"]
        assert factory.invocations == []

    def test_one_run_at_a_time_and_running_is_visible(
        self, paid: Callable[..., TestClient]
    ) -> None:
        gate = threading.Event()
        client = paid(Factory(gpt=FakeAgent("gpt", gate=gate)))
        created = create(client, agents=["gpt"]).json()
        client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                    json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
            if agents["gpt"]["activity"] == "running":
                break
            time.sleep(0.02)
        assert agents["gpt"]["activity"] == "running"
        assert create(client, agents=["claude"]).status_code == 409
        assert client.get("/api/v1/analysis/config").json()["active_request"]["id"] == created["id"]
        gate.set()
        assert wait_done(client, created["id"])["state"] == "completed"
        assert {a["id"]: a for a in client.get("/api/v1/agents").json()}["gpt"][
            "activity"
        ] == "idle"

    def test_no_broker_write_is_ever_attempted(
        self, paid: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def forbidden(request: Any) -> Any:
            raise AssertionError(f"analysis attempted a broker write: {request}")

        monkeypatch.setattr(safety, "evaluate_write", forbidden)
        client = paid(Factory())
        created = create(client, agents=["gpt", "claude"]).json()
        client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                    json={"confirmation_code": created["confirmation_code"], "acknowledge_costs": True})  # fmt: skip
        assert wait_done(client, created["id"])["state"] == "completed"


@pytest.mark.parametrize(
    ("override", "status"),
    [
        ({"timeframe": "M7"}, 422),
        ({"mode": "live_trading"}, 422),
        ({"agents": ["gpt", "nobody"]}, 422),
        ({"instrument": "EUR/USD;DROP"}, 422),
        ({"agents": []}, 422),
        ({"execute": True}, 422),  # unknown fields are refused
    ],
)
def test_request_validation(
    make_client: Callable[..., TestClient], override: dict[str, Any], status: int
) -> None:
    client = make_client()
    body = {
        "instrument": "EURUSD",
        "timeframe": "M15",
        "mode": "offline_simulation",
        "agents": ["gpt"],
    }
    assert client.post("/api/v1/analysis/requests", json={**body, **override}).status_code == status


def test_analysis_preferences_validate(make_client: Callable[..., TestClient]) -> None:
    client = make_client()
    ok = client.put(
        "/api/v1/settings/analysis",
        json={"default_agents": ["gpt", "gpt", "claude"], "default_mode": "research"},
    )
    assert ok.status_code == 200 and ok.json()["default_agents"] == ["gpt", "claude"]
    for bad in (
        {"cost_per_call_usd": {"gpt": -1}},
        {"default_agents": ["trading"]},
        {"paid_enabled": True},
    ):
        assert client.put("/api/v1/settings/analysis", json=bad).status_code == 422, bad
    assert client.get("/api/v1/analysis/config").json()["preferences"]["default_mode"] == "research"


def test_real_provider_agents_have_every_cost_amplifier_off(
    monkeypatch: pytest.MonkeyPatch, project: Any
) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test-not-real-0000000000")
    [deepseek] = build_provider_agents(
        load_config(project / "config"), ["deepseek"], str(project.parent.parent)
    )
    assert deepseek.client.max_retries == 0  # type: ignore[attr-defined]
    assert deepseek.repair_enabled is False and deepseek.stream is False  # type: ignore[attr-defined]
    assert deepseek.tool_config == {"tool_calls": {"enabled": False}}  # type: ignore[attr-defined]
    [gpt] = build_provider_agents(
        load_config(project / "config"), ["gpt"], str(project.parent.parent)
    )
    assert gpt.tool_config == {"tool_calls": {"enabled": False}}  # type: ignore[attr-defined]


class TestProbes:
    def prober(self, project: Any, *, run: Any = None, transport: Any = None, environ: dict[str, str] | None = None,
               which: Any = None) -> AgentProber:  # fmt: skip
        # The default transport answers every reachability GET: no test touches the network.
        transport = transport or httpx.MockTransport(lambda r: httpx.Response(404))
        return AgentProber(load_config(project / "config"), environ=environ or {}, run=run or self.ok_run,
                           which=which or (lambda c: f"/usr/bin/{c}"), transport=transport,
                           home=project)  # fmt: skip

    @staticmethod
    def ok_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        # never a prompt: only `--version` and the known local sign-in check
        assert cmd[-1] == "--version" or cmd[-2:] == ["login", "status"]
        if cmd[-2:] == ["login", "status"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="Logged in using ChatGPT\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{cmd[0]} 1.2.3\n", stderr="")

    def test_cli_probe_is_version_only_and_honest(self, project: Any) -> None:
        result = self.prober(project).probe_cli("claude")
        assert result.available is True and "sign-in not verified" in result.detail
        missing = self.prober(project, which=lambda c: None).probe_cli("gpt")
        assert missing.available is False and "not found" in missing.detail

        def failing(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="boom")

        assert self.prober(project, run=failing).probe_cli("gemini").available is False

        def slow(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, 10)

        assert "timed out" in self.prober(project, run=slow).probe_cli("gemini").detail

    @pytest.mark.parametrize(
        ("status", "body", "available", "words"),
        [
            # A 200 from /models does not prove the key (Phase 2.5): reachable, key not verified.
            (200, {"data": [{"id": "deepseek-ai/deepseek-v3.2"}]}, True, "key not verified"),
            (200, {"data": [{"id": "other/model"}]}, False, "not listed"),
            (401, {}, False, "key rejected"),
            (503, {}, False, "HTTP 503"),
        ],
    )
    def test_nvidia_probe_lists_models_without_tokens(
        self, project: Any, status: int, body: dict[str, Any], available: bool, words: str
    ) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(status, json=body)

        result = self.prober(project, transport=httpx.MockTransport(handler),
                             environ={"NVIDIA_API_KEY": "nvapi-probe-key-000000000000"}).probe_nvidia()  # fmt: skip
        assert result.available is available and words in result.detail
        assert seen[0].method == "GET" and seen[0].url.path.endswith("/models")
        assert "nvapi-probe-key" not in result.detail

    def test_nvidia_probe_without_a_key_makes_no_request(self, project: Any) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request without a key")

        result = self.prober(project, transport=httpx.MockTransport(handler)).probe_nvidia()
        assert result.available is False and "not set" in result.detail

    def test_probe_route_stores_availability_and_listing_never_probes(
        self, make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, project: Any
    ) -> None:
        def no_process(*_: Any, **__: Any) -> Any:
            raise AssertionError("listing agents must not run a process")

        client = make_client()  # start-up reads git metadata once; listing must run nothing
        monkeypatch.setattr(subprocess, "run", no_process)
        agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        assert agents["gpt"]["availability"] == "unknown"  # never probed: unknown, not "available"
        assert agents["gpt"]["enabled"] is True and agents["gpt"]["activity"] == "idle"
        fake = self.prober(project).probe_all()
        monkeypatch.setattr(AgentProber, "probe_all", lambda self: fake)
        probed = client.post("/api/v1/agents/probe").json()
        assert {p["agent_id"] for p in probed} == {"gpt", "claude", "gemini", "deepseek"}
        agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        assert agents["claude"]["availability"] == "available"
        assert agents["deepseek"]["availability"] == "unavailable"  # no key in this environment
        assert agents["claude"]["availability_checked_at"] is not None


def test_settings_replace_is_unchanged(settings: Any) -> None:
    assert replace(settings, paid_analysis_enabled=True).paid_analysis_enabled is True
    assert settings.paid_analysis_enabled is False  # off unless the operator sets it


# --------------------------------------------------------------------------- AI spend (ai_costs)
# Estimated AI spend: tokens reported by the providers x a list price per model.
def agent(name: str, model: str) -> FakeAgent:
    fake = FakeAgent(name)
    fake.model = model  # the model id the provider answered with
    return fake


def run_once(client: TestClient, agents: list[str], mode: str = "research") -> dict[str, Any]:
    created = create(client, mode=mode, agents=agents).json()
    if mode == "research":
        client.post(f"/api/v1/analysis/requests/{created['id']}/confirm",
                    json={"confirmation_code": created["confirmation_code"],
                          "acknowledge_costs": True})  # fmt: skip
    done = wait_done(client, created["id"])
    return client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()


def test_a_real_run_is_priced_from_its_tokens_and_model(paid: Callable[..., TestClient]) -> None:
    factory = Factory(
        gpt=agent("gpt", "gpt-6.1-terra"), claude=agent("claude", "claude-sonnet-5-5")
    )
    client = paid(factory)
    run = run_once(client, ["gpt", "claude"])
    outputs = {o["agent_id"]: o for o in run["outputs"]}
    # 1200 in / 300 out: gpt 1.00 / 5.00 per 1M, claude 2.00 / 10.00 per 1M
    assert outputs["gpt"]["cost_usd"] == pytest.approx(0.0027)
    assert outputs["claude"]["cost_usd"] == pytest.approx(0.0054)
    assert outputs["gpt"]["model"] == "gpt-6.1-terra"  # the real model, not the agent name
    assert run["run"]["cost_usd"] == pytest.approx(0.0081)
    assert (run["run"]["tokens_in"], run["run"]["tokens_out"]) == (2400, 600)
    summary = client.get("/api/v1/ai-costs").json()
    assert summary["totals"]["today"]["usd"] == pytest.approx(0.0081)
    assert summary["totals"]["all_time"]["calls"] == 2
    assert summary["by_day"][-1]["usd"] == pytest.approx(0.0081) and len(summary["by_day"]) == 30
    assert summary["latest"][0]["usd"] == pytest.approx(0.0081)
    rows = {r["model"]: r for r in summary["by_model"]}
    assert rows["gpt-6.1-terra"]["tokens_in"] == 1200 and rows["gpt-6.1-terra"]["priced"]
    assert "estimate" in summary["basis"] and summary["unpriced_models"] == []


def test_an_unknown_model_is_reported_never_invented(paid: Callable[..., TestClient]) -> None:
    client = paid(Factory(gpt=agent("gpt", "gpt-new-unpriced")))
    run = run_once(client, ["gpt"])
    assert run["outputs"][0]["cost_usd"] is None and run["run"]["cost_usd"] is None
    summary = client.get("/api/v1/ai-costs").json()
    assert summary["unpriced_models"] == ["gpt-new-unpriced"]
    assert summary["totals"]["today"]["unpriced_calls"] == 1
    # P-03: an unpriced call makes the total a lower bound, never a silent zero
    assert summary["totals"]["today"]["complete"] is False
    assert summary["totals"]["today"]["unknown_cost_calls"] == 0


def test_a_failed_call_without_usage_is_an_unknown_cost_not_zero(
    paid: Callable[..., TestClient],
) -> None:
    """P-03: a call that reported no usage is neither free nor "unpriced": its cost is unknown."""
    failing = FakeAgent("claude", error="provider timeout")
    failing.model = "claude-sonnet-5-5"
    client = paid(Factory(gpt=agent("gpt", "gpt-6.1-terra"), claude=failing))
    run_once(client, ["gpt", "claude"])
    today = client.get("/api/v1/ai-costs").json()["totals"]["today"]
    assert today["unknown_cost_calls"] == 1 and today["unpriced_calls"] == 0
    assert today["complete"] is False and today["usd"] == pytest.approx(0.0027)


def test_the_measured_time_and_the_model_asked_are_recorded_not_what_an_answer_claims(
    paid: Callable[..., TestClient],
) -> None:
    """An API answer has no ``model_name`` and nothing stops a model from writing a ``latency_ms`` of its own."""

    class Claims(FakeAgent):
        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            signal = super().generate_signal(snapshot)
            signal.pop("model_name", None)
            return {**signal, "latency_ms": 987654.0}

    client = paid(Factory(gpt=Claims("gpt", confidence=0.9), claude=Claims("claude")))
    run = run_once(client, ["gpt", "claude"])
    measured = {o["agent_id"]: o["latency_ms"] for o in run["outputs"]}
    assert all(v is not None and v < 60_000 for v in measured.values()), measured
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        source = session.get(AnalysisRun, run["run"]["id"]).provenance["plan_source"]
    assert (source["agent"], source["model"]) == ("gpt", "fake-gpt")


def test_gemini_4_hydrogen_is_priced_from_the_official_list(
    paid: Callable[..., TestClient],
) -> None:
    """P-03: Google's Standard paid tier, $1.50 / $7.50 per 1M tokens (pricing page, 2026-11-25)."""
    client = paid(Factory(gpt=agent("gpt", "gemini-4-hydrogen")))
    run = run_once(client, ["gpt"])
    # the fake agent reports 1200 input and 300 output tokens
    assert run["outputs"][0]["cost_usd"] == pytest.approx(1200 * 1.50e-6 + 300 * 7.50e-6)
    summary = client.get("/api/v1/ai-costs").json()
    assert summary["unpriced_models"] == [] and summary["totals"]["today"]["complete"] is True


def test_operator_prices_re_estimate_every_real_call(paid: Callable[..., TestClient]) -> None:
    client = paid(Factory(gpt=agent("gpt", "gpt-new-unpriced")))
    run = run_once(client, ["gpt"])
    response = client.put("/api/v1/settings/ai-prices", json={"prices": {
        "gpt-new-unpriced": {"input_per_mtok": 10, "output_per_mtok": 20},
        "claude-sonnet-5-5": {"input_per_mtok": 3, "output_per_mtok": 15}}})  # fmt: skip
    assert response.status_code == 200
    body = response.json()
    assert body["totals"]["all_time"]["usd"] == pytest.approx(0.018)  # 1200 x 10 + 300 x 20
    prices = {p["model"]: p for p in body["prices"]}
    assert prices["claude-sonnet-5-5"]["source"] == "operator"
    assert prices["gpt-6.1-terra"]["source"] == "default"
    again = client.get(f"/api/v1/analysis-runs/{run['run']['id']}").json()
    assert again["outputs"][0]["cost_usd"] == pytest.approx(0.018)
    events = client.get("/api/v1/events", params={"limit": 20}).json()
    items = events["items"] if isinstance(events, dict) else events
    assert any(e["code"] == "ai_prices_updated" for e in items)


@pytest.mark.parametrize("body", [
    {"prices": {"bad name!": {"input_per_mtok": 1, "output_per_mtok": 1}}},
    {"prices": {"gpt-x": {"input_per_mtok": -1, "output_per_mtok": 1}}},
    {"prices": {"gpt-x": {"input_per_mtok": 1, "output_per_mtok": 5000}}},
])  # fmt: skip
def test_bad_prices_are_refused(paid: Callable[..., TestClient], body: dict[str, Any]) -> None:
    client = paid(Factory())
    assert client.put("/api/v1/settings/ai-prices", json=body).status_code == 422


def test_a_simulated_run_never_costs_anything(paid: Callable[..., TestClient]) -> None:
    client = paid(Factory(gpt=agent("gpt", "gpt-6.1-terra")))
    run = run_once(client, ["gpt"], mode="offline_simulation")
    assert run["run"]["simulated"] and run["run"]["cost_usd"] is None
    assert all(o["cost_usd"] is None for o in run["outputs"])
    assert client.get("/api/v1/ai-costs").json()["totals"]["all_time"]["calls"] == 0


def test_start_up_re_estimates_the_history(paid: Callable[..., TestClient]) -> None:
    """Calls recorded before this change kept cost None: the next start fills them."""
    client = paid(Factory(gpt=agent("gpt", "gpt-6.1-terra")))
    run_once(client, ["gpt"])
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        for output in db.scalars(select(AgentOutput)):
            output.cost_usd, output.model = None, output.agent_id  # as the older code stored it
    with context.database.session() as db:
        assert ai_costs.recompute(db) == 1
    with context.database.session() as db:
        output = db.scalars(select(AgentOutput)).one()
        assert output.cost_usd == pytest.approx(0.0027) and output.model == "gpt-6.1-terra"
