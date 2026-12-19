"""Phase 2.5: simulation integrity and the operator-controlled analysis pipeline.

No test reaches a provider: agents are fakes injected through the factory. Paid runs use a
simulated MT5 Demo terminal through the read-only broker.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import AgentOutput, AnalysisRequest, AnalysisRun
from maq_api.services import analysis as analysis_module
from maq_api.services.analysis import SimulatedAgent
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal

TERMINAL = {"completed", "partial", "failed", "discarded", "expired", "interrupted"}
SECRET = "nvapi-SECRETSECRETSECRET1234567890"  # gitleaks:allow (synthetic redaction canary, not a credential)


class FakeAgent:
    def __init__(self, name: str, action: str = "BUY", confidence: float = 0.7, *,
                 error: str | None = None, sleep: float = 0.0,
                 output: dict[str, Any] | None = None) -> None:  # fmt: skip
        self.name, self.model = name, f"fake-{name}"
        self.action, self.confidence, self.error = action, confidence, error
        self.sleep, self.output = sleep, output
        self.calls = 0
        self.last_usage: dict[str, int] | None = None

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        snapshot["rates"] = []  # a misbehaving agent mutates its input: others must not see it
        if self.sleep:
            time.sleep(self.sleep)
        if self.error:
            raise RuntimeError(self.error)
        if self.output is not None:
            return self.output
        signal = SimulatedAgent(self.name).generate_signal({"symbol": "EURUSD"})
        for key in ("simulated", "confidence_basis", "model_name"):
            signal.pop(key)
        signal.update(action=self.action, confidence=self.confidence)
        signal["analysis"]["setup"] = f"{self.name} fake rationale"
        return signal


class Factory:
    def __init__(self, **agents: FakeAgent) -> None:
        self.agents = agents
        self.invocations: list[tuple[str, list[str]]] = []
        self.snapshots: list[int] = []

    def __call__(self, mode: str, ids: list[str]) -> list[Any]:
        self.invocations.append((mode, ids))
        return [self.agents.setdefault(i, FakeAgent(i)) for i in ids]

    @property
    def calls(self) -> int:
        return sum(a.calls for a in self.agents.values())


def demo_terminal(*, ahead: timedelta = timedelta(0), old_bars: bool = False) -> SimulatedTerminal:
    now = datetime.now(UTC).replace(microsecond=0) + ahead
    sim = SimulatedTerminal(now=now)
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    start = 1_700_000_000 if old_bars else int(now.timestamp()) - 60 * 120
    sim.set_rates("EURUSD", [1.08 + i * 0.0001 for i in range(120)], start=start)
    return sim


def wait_done(client: TestClient, request_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/analysis/requests/{request_id}").json()
        if body["state"] in TERMINAL:
            return body
        time.sleep(0.02)
    raise AssertionError(f"request {request_id} did not finish: {body}")


@pytest.fixture
def build(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., TestClient]]:
    def make(factory: Factory | None = None, *, sim: SimulatedTerminal | None = None,
             connect: bool = True, **overrides: Any) -> TestClient:  # fmt: skip
        terminal = sim or demo_terminal()
        client = make_client(
            broker_factory=(lambda: Mt5Broker(terminal, clock=ManualClock(terminal.now))) if connect else None,
            paid_analysis_enabled=True, instruments=("EURUSD",), **overrides,
        )  # fmt: skip
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        if factory is not None:
            service._factory = factory
        monkeypatch.setattr(service, "selectable_agents",
                            lambda *_a, **_k: dict.fromkeys(("gpt", "claude", "gemini", "deepseek")))  # fmt: skip
        if connect:
            client.post("/api/v1/gateway/diagnostics")  # polls on the app's loop
        return client

    yield make


def create(client: TestClient, mode: str = "research", agents: list[str] | None = None,
           headers: dict[str, str] | None = None, **extra: Any) -> httpx.Response:  # fmt: skip
    body = {"instrument": "EURUSD", "timeframe": "M15", "mode": mode,
            "agents": agents or ["gpt", "claude"], **extra}  # fmt: skip
    return client.post("/api/v1/analysis/requests", json=body, headers=headers or {})


def confirm(client: TestClient, created: dict[str, Any], ack: bool = True) -> httpx.Response:
    return client.post(
        f"/api/v1/analysis/requests/{created['id']}/confirm",
        json={"confirmation_code": created["confirmation_code"] or "XXXXXX", "acknowledge_costs": ack},
    )  # fmt: skip


def run_research(client: TestClient, agents: list[str] | None = None) -> dict[str, Any]:
    created = create(client, agents=agents).json()
    assert confirm(client, created).status_code == 200
    return wait_done(client, created["id"])


def db(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


# =========================================================================== simulation integrity
class TestSimulationIntegrity:
    def test_offline_simulation_on_demo_bars_is_labelled_and_never_counts_as_real(
        self, build: Callable[..., TestClient]
    ) -> None:
        client = build()  # default factory: SimulatedAgent, never a provider
        done = wait_done(
            client, create(client, "offline_simulation", ["gpt", "claude", "gemini"]).json()["id"]
        )
        assert done["state"] == "completed" and done["data_source"] == "mt5-gateway"
        detail = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()
        run = detail["run"]
        # The market data is real Demo data; the agents are not real AI.
        assert run["data_origin"] == "demo" and run["simulated"] is True
        assert run["mode"] == "offline_simulation"
        assert detail["provenance"]["agents_kind"] == "simulated"
        assert detail["provenance"]["market_data"]["kind"] in ("live_demo", "historical_demo")
        assert detail["provenance"]["market_data"]["account_kind"] == "demo"
        assert all(o["simulated"] and o["confidence_basis"] == "simulated_heuristic"
                   for o in detail["outputs"])  # fmt: skip
        assert detail["fusion"]["consensus_basis"] == "simulated_agents_not_independent"
        assert any(
            "not independent model consensus" in line for line in detail["fusion_explanation"]
        )
        assert detail["signal"]["simulated"] is True
        assert detail["execution_permitted"] is False
        # Provider statistics, health and today's counts ignore it.
        agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        for name in ("gpt", "claude", "gemini"):
            assert agents[name]["stats"]["outputs"] == 0
            assert agents[name]["last_success_at"] is None
            assert agents[name]["readiness"]["last_real_success"]["state"] == "no"
        health = client.get("/api/v1/health").json()
        assert health["last_successful_analysis_at"] is None
        assert health["last_simulated_analysis_at"] is not None
        today = client.get("/api/v1/overview").json()["signals_today"]
        assert today["total"] == 0 and today["simulated"] == 1
        assert client.get("/api/v1/analysis-runs", params={"kind": "real"}).json()["total"] == 0
        assert (
            client.get("/api/v1/analysis-runs", params={"kind": "simulated"}).json()["total"] == 1
        )
        assert client.get("/api/v1/signals", params={"kind": "real"}).json()["total"] == 0

    def test_real_and_simulated_statistics_stay_separate(
        self, build: Callable[..., TestClient]
    ) -> None:
        factory = Factory()
        client = build(factory)
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        assert run_research(client, ["gpt"])["state"] == "completed"
        service._factory = service._default_factory
        for _ in range(3):
            wait_done(client, create(client, "offline_simulation", ["gpt"]).json()["id"])
        gpt = {a["id"]: a for a in client.get("/api/v1/agents").json()}["gpt"]
        assert gpt["stats"]["outputs"] == 1 and gpt["stats"]["successes"] == 1
        with db(client).session() as session:
            assert session.scalar(select(func.count(AgentOutput.id))) == 4
            assert session.scalar(select(func.count()).where(AnalysisRun.simulated.is_(True))) == 3
        today = client.get("/api/v1/overview").json()["signals_today"]
        assert today["total"] == 1 and today["simulated"] == 3

    def test_risk_approval_is_not_an_execution_permission(
        self, build: Callable[..., TestClient]
    ) -> None:
        sim = demo_terminal()
        client = build(Factory(gpt=FakeAgent("gpt"), claude=FakeAgent("claude")), sim=sim)
        done = run_research(client)
        detail = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()
        assert detail["signal"]["execution_permitted"] is False
        assert detail["execution_permitted"] is False
        stages = {s["stage"]: s for s in detail["signal"]["lifecycle"]["stages"]}
        assert stages["execution"]["status"] == "not_executed"
        assert detail["provenance"]["execution"]["authorized"] is False
        assert sim.sent_requests == []  # nothing reached the terminal


# =========================================================================== pipeline
class TestPipeline:
    def test_no_provider_is_called_without_explicit_approval(
        self, build: Callable[..., TestClient]
    ) -> None:
        factory = Factory()
        client = build(factory)
        created = create(client).json()
        assert created["state"] == "awaiting_confirmation" and factory.invocations == []
        assert confirm(client, {**created, "confirmation_code": "WRONG1"}).status_code == 422
        assert confirm(client, created, ack=False).status_code == 422
        client.get("/api/v1/analysis/config")  # opening pages never calls anything
        client.get("/api/v1/agents")
        assert factory.invocations == [] and factory.calls == 0

    def test_idempotent_create_returns_the_first_request(
        self, build: Callable[..., TestClient]
    ) -> None:
        factory = Factory()
        client = build(factory)
        key = {"Idempotency-Key": "op-click-0001"}
        first = create(client, "offline_simulation", ["gpt"], headers=key)
        assert first.status_code == 201
        wait_done(client, first.json()["id"])
        again = create(client, "offline_simulation", ["gpt"], headers=key)
        assert again.status_code == 200 and again.json()["replayed"] is True
        assert again.json()["id"] == first.json()["id"]
        body_key = create(client, "offline_simulation", ["gpt"], client_request_id="op-click-0001")
        assert body_key.json()["id"] == first.json()["id"]
        assert len(factory.invocations) == 1 and factory.calls == 1
        with db(client).session() as session:
            assert session.scalar(select(func.count(AnalysisRequest.id))) == 1
        # A replayed paid request never re-shows its one-time code.
        paid = create(client, headers={"Idempotency-Key": "op-click-0002"}).json()
        replay = create(client, headers={"Idempotency-Key": "op-click-0002"}).json()
        assert paid["confirmation_code"] and replay["confirmation_code"] is None
        assert create(client, headers={"Idempotency-Key": "bad key!"}).status_code == 422

    def test_a_request_runs_at_most_once(self, build: Callable[..., TestClient]) -> None:
        factory = Factory()
        client = build(factory)
        created = create(client, agents=["gpt"]).json()
        confirm(client, created)
        done = wait_done(client, created["id"])
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        import asyncio

        market = asyncio.run(service.market_context("EURUSD", "M15", "offline_simulation"))
        service.run(created["id"], market)  # a second submit: the claim fails, nothing runs
        assert factory.calls == 1 and len(factory.invocations) == 1
        assert confirm(client, created).status_code == 409  # a double confirm is refused
        assert (
            client.get(f"/api/v1/analysis/requests/{created['id']}").json()["run_id"]
            == done["run_id"]
        )

    def test_a_hanging_provider_times_out_without_retry_and_others_still_run(
        self, build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slow, ok = FakeAgent("gpt", sleep=3), FakeAgent("claude")
        client = build(Factory(gpt=slow, claude=ok))
        service = client.app.state.context.analysis  # type: ignore[attr-defined]
        monkeypatch.setattr(analysis_module, "TIMEOUT_GRACE_SECONDS", 0)
        monkeypatch.setattr(service, "provider_timeouts", lambda: {"gpt": 1, "claude": 5})
        done = run_research(client)
        assert done["state"] == "partial" and "timed out after 1s" in done["error"]
        assert done["progress"]["agents"] == {"gpt": "timeout", "claude": "done"}
        assert slow.calls == 1 and ok.calls == 1  # never retried
        outputs = {
            o["agent_id"]: o
            for o in client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["outputs"]
        }
        assert outputs["gpt"]["status"] == "timeout" and outputs["claude"]["status"] == "ok"

    def test_bad_output_and_input_mutation_are_isolated(
        self, build: Callable[..., TestClient]
    ) -> None:
        bad = FakeAgent("gpt", output={"action": "MAYBE"})
        good = FakeAgent("claude")
        client = build(Factory(gpt=bad, claude=good))
        done = run_research(client)
        assert done["state"] == "partial" and "invalid output" in done["error"]
        assert done["progress"]["agents"]["claude"] == "done"

    def test_a_fusion_failure_keeps_the_agent_results(
        self, build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = build(Factory())
        service = client.app.state.context.analysis  # type: ignore[attr-defined]

        def broken(*_: Any, **__: Any) -> Any:
            raise ValueError("fusion exploded")

        monkeypatch.setattr(service, "_fuse_and_check", broken)
        done = run_research(client)
        assert done["state"] == "partial" and "fusion exploded" in done["error"]
        detail = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()
        assert {o["agent_id"] for o in detail["outputs"]} == {"gpt", "claude"}
        assert detail["fusion"] is None and detail["signal"] is None

    def test_provenance_is_complete(self, build: Callable[..., TestClient]) -> None:
        client = build(Factory())
        done = run_research(client)
        provenance = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["provenance"]
        assert provenance["mode"] == "research" and provenance["simulated"] is False
        assert provenance["agents_kind"] == "real_providers"
        assert provenance["cost_acknowledged"] is True and provenance["confirmed_at"]
        assert provenance["retries"] == 0
        assert {c["agent"] for c in provenance["calls"]} == {"gpt", "claude"}
        assert all(c["attempts"] == 1 and c["timeout_seconds"] for c in provenance["calls"])
        market = provenance["market_data"]
        assert market["kind"] == "live_demo" and market["freshness"] == "fresh"
        assert market["bars_current"] is True and market["quote_time"]
        assert all(len(v) == 64 for v in provenance["config"].values())
        assert "code" in provenance and provenance["execution"]["broker_writes_locked"] is True
        assert (
            done["provenance"]["calls"] and done["provenance"]["market_data"]["kind"] == "live_demo"
        )

    def test_the_decision_snapshot_is_recorded_unchanged(
        self, build: Callable[..., TestClient]
    ) -> None:
        """A7 V3: the run keeps the exact input (the agents' mutation of their copy never reaches it)."""
        from maq_api.services import decision_snapshot as ds
        from maq_api.services.analysis import legacy

        client = build(Factory())
        done = run_research(client)
        record = client.get(f"/api/v1/analysis-runs/{done['run_id']}").json()["provenance"][
            "decision_snapshot"
        ]
        assert (
            record["schema"] == ds.SCHEMA and record["body"]["rates"]
        )  # FakeAgent emptied its copy
        assert record["sha256"] == ds.sha256_json(record["body"])
        root = client.app.state.context.analysis.project_root  # type: ignore[attr-defined]
        shipped = legacy("agents.prompt_loader", root).load_system_prompt()
        assert record["prompt_sha256"] == {a: ds.sha256_text(shipped) for a in ("claude", "gpt")}
        assert len(record["output_schema_sha256"]) == 64
        assert record["protected_window"] is True and record["learning_eligible"] is False

    def test_future_dated_quotes_are_refused_for_real_analysis(
        self, build: Callable[..., TestClient]
    ) -> None:
        factory = Factory()
        client = build(factory, sim=demo_terminal(ahead=timedelta(hours=2)))
        created = create(client).json()
        response = confirm(client, created)
        assert response.status_code == 409
        message = response.json()["detail"]["message"]
        assert "refuses stale market data" in message and "UNAVAILABLE" in message
        assert factory.invocations == []

    def test_old_bars_are_refused_for_real_analysis(self, build: Callable[..., TestClient]) -> None:
        factory = Factory()
        client = build(factory, sim=demo_terminal(old_bars=True))
        response = confirm(client, create(client).json())
        assert (
            response.status_code == 409
            and "bars are not current" in response.json()["detail"]["message"]
        )
        assert factory.invocations == []

    def test_secrets_never_reach_the_database(
        self, build: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, project: Any
    ) -> None:
        monkeypatch.setenv("NVIDIA_API_KEY", SECRET)
        leaky = FakeAgent("gpt", error=f"401 for key {SECRET} (Authorization: Bearer {SECRET})")
        client = build(Factory(gpt=leaky, claude=FakeAgent("claude")))
        done = run_research(client)
        assert SECRET not in done["error"]
        client.post("/api/v1/agents/probe")  # probes read the key for a header only
        for agent in client.get("/api/v1/agents").json():
            assert SECRET not in str(agent)
        db(client).dispose()
        for path in (project / "logs").glob("techi_dashboard.db*"):
            assert SECRET.encode() not in path.read_bytes(), path.name


# =========================================================================== recovery
class TestRecovery:
    def test_backend_restart_keeps_history_and_reopens_sqlite(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        first = make_client()
        done = wait_done(first, create(first, "offline_simulation", ["gpt"]).json()["id"])
        first.__exit__(None, None, None)  # stop the API (lifespan shutdown)
        second = make_client()  # same SQLite file
        history = second.get("/api/v1/analysis/requests").json()
        assert [r["id"] for r in history] == [done["id"]]
        detail = second.get(f"/api/v1/analysis-runs/{done['run_id']}")
        assert detail.status_code == 200 and detail.json()["run"]["simulated"] is True
        health = second.get("/api/v1/health").json()
        assert health["schema_revision"] == health["schema_head"] == "0027_account_type_ea_magic"

    def test_an_interrupted_run_is_closed_at_restart_and_never_resumed(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        first = make_client()
        with db(first).session() as session:
            session.add(AnalysisRequest(
                id="r-interrupted", instrument="EURUSD", timeframe="M15", mode="research",
                agents={"ids": ["gpt", "claude"]}, state="running", paid_calls=2,
                cost_acknowledged=True, started_at=datetime.now(UTC),
                progress={"agents": {"gpt": "done", "claude": "running"}},
            ))  # fmt: skip
        first.__exit__(None, None, None)
        second = make_client()
        factory = Factory()
        second.app.state.context.analysis._factory = factory  # type: ignore[attr-defined]
        row = second.get("/api/v1/analysis/requests/r-interrupted").json()
        assert row["state"] == "interrupted" and "not resumed" in row["error"]
        assert "claude" in row["error"]  # the call in flight is named: outcome unknown
        assert row["progress"]["agents"] == {"gpt": "done", "claude": "interrupted"}
        assert factory.invocations == []
        events = second.get("/api/v1/events", params={"category": "analysis"}).json()
        assert any(e["code"] == "analysis_interrupted" for e in events)
        # Not stuck "busy": a new request can be made.
        assert create(second, "offline_simulation", ["gpt"]).status_code == 201

    def test_duplicate_ingestion_is_idempotent(self, client: TestClient, samples: Any) -> None:
        samples.write_cycle("20261114T090000Z_EURUSD.json", samples.run_loop_cycle())
        assert client.post("/api/v1/ingest").json()["cycles_ingested"] == 1
        assert client.post("/api/v1/ingest").json()["cycles_ingested"] == 0
        assert client.get("/api/v1/analysis-runs").json()["total"] == 1
        run = client.get("/api/v1/analysis-runs").json()["items"][0]
        assert run["simulated"] is False and run["source"] == "cycle_file"

    def test_gateway_disconnect_and_reconnect(self, make_client: Callable[..., TestClient]) -> None:
        from maq_brokers.base import BrokerConnectionError

        sim = demo_terminal()
        up = threading.Event()

        def factory() -> Any:
            if not up.is_set():
                raise BrokerConnectionError("gateway down")
            return Mt5Broker(sim, clock=ManualClock(sim.now))

        client = make_client(broker_factory=factory, paid_analysis_enabled=True,
                             instruments=("EURUSD",))  # fmt: skip
        client.app.state.context.analysis.selectable_agents = (  # type: ignore[attr-defined]
            lambda *_a, **_k: dict.fromkeys(("gpt", "claude", "gemini", "deepseek"))
        )
        client.post("/api/v1/gateway/diagnostics")
        assert client.get("/api/v1/broker").json()["state"] == "disconnected"
        refused = confirm(client, create(client).json())
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == "no_data"
        quotes = client.get("/api/v1/market").json()["instruments"]
        assert all(q["freshness"] != "fresh" for q in quotes)
        up.set()
        client.post("/api/v1/gateway/diagnostics")  # forced poll: reconnects
        broker = client.get("/api/v1/broker").json()
        assert broker["state"] == "connected" and broker["consecutive_failures"] == 0
        assert client.get("/api/v1/market").json()["instruments"][0]["freshness"] == "fresh"
        states = [
            e["code"] for e in client.get("/api/v1/events", params={"category": "broker"}).json()
        ]
        assert "broker_connected" in states and "broker_disconnected" in states

    def test_dashboard_refresh_has_no_side_effects(self, client: TestClient) -> None:
        paths = ("/overview", "/health", "/agents", "/analysis/config", "/analysis/requests",
                 "/analysis-runs", "/market", "/broker", "/runtime", "/risk", "/settings")  # fmt: skip
        first = {p: client.get(f"/api/v1{p}").status_code for p in paths}
        for _ in range(2):
            assert {p: client.get(f"/api/v1{p}").status_code for p in paths} == first
        assert set(first.values()) == {200}
        assert client.get("/api/v1/analysis/requests").json() == []
