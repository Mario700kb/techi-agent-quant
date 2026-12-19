"""The /api/v1 routes: empty states, ingested engine output, filters, paper, events."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.services.ingest import classify_agent_error, parse_time
from maq_api.status import AgentState
from maq_engine import EventStore
from maq_risk.kill_switch import KillSwitch
from maq_risk.models import KillSwitchMode

GET_ROUTES = [
    "/api/v1/overview", "/api/v1/health", "/api/v1/agents", "/api/v1/analysis-runs",
    "/api/v1/fusion-decisions", "/api/v1/signals", "/api/v1/risk", "/api/v1/broker",
    "/api/v1/market", "/api/v1/market/EURUSD/history", "/api/v1/trading/positions",
    "/api/v1/trading/deals", "/api/v1/paper", "/api/v1/events", "/api/v1/events/engine",
    "/api/v1/settings", "/api/v1/version", "/api/v1/instruments/analysed",
]  # fmt: skip


class TestEmptyState:
    """A fresh install: nothing recorded, no gateway. Everything answers; nothing is invented."""

    @pytest.mark.parametrize("path", GET_ROUTES)
    def test_every_route_answers(self, client: TestClient, path: str) -> None:
        assert client.get(path).status_code == 200

    def test_overview_shows_unavailable_not_zero(self, client: TestClient) -> None:
        body = client.get("/api/v1/overview").json()
        assert body["execution"]["label"] == "DISABLED"
        assert body["execution"]["broker_writes_locked"] is True
        assert body["broker"]["state"] == "not_configured"
        assert body["broker"]["account"] is None
        assert body["latest_fusion"] is None and body["latest_signal"] is None
        assert body["paper"]["available"] is False
        assert body["paper"]["balance"] is None and body["paper"]["equity_curve"] == []
        assert body["signals_today"]["total"] == 0
        assert body["kill_switch"]["engaged"] is False
        assert body["risk_status"] == "enforced"
        # UI-1 (A7-07): every agent falls in exactly one counted state.
        agents = body["agents"]
        assert agents["total"] == sum(
            agents[k] for k in ("ok", "failing", "never_run", "unavailable", "disabled")
        )

    def test_market_is_unavailable_per_instrument(self, client: TestClient) -> None:
        market = client.get("/api/v1/market").json()
        assert market["broker_state"] == "not_configured"
        assert {q["instrument"] for q in market["instruments"]} >= {"XAUUSD", "EURUSD"}
        assert all(
            q["freshness"] == "unavailable" and q["bid"] is None for q in market["instruments"]
        )
        assert all(q["origin"] == "unavailable" for q in market["instruments"])

    def test_positions_are_unknown_not_empty(self, client: TestClient) -> None:
        positions = client.get("/api/v1/trading/positions").json()
        assert positions["available"] is False and positions["origin"] == "unavailable"

    def test_agents_are_listed_from_config_without_running_them(self, client: TestClient) -> None:
        agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
        assert set(agents) == {"gpt", "claude", "gemini", "deepseek", "nvidia"}
        assert agents["nvidia"]["enabled"] is agents["nvidia"]["configured"] is False  # no account yet
        assert agents["deepseek"]["configured"] is False  # no NVIDIA_API_KEY in the test env
        assert agents["deepseek"]["state"] == "unavailable"
        assert all(a["stats"]["outputs"] == 0 for a in agents.values())

    def test_engine_log_absent_is_reported_and_not_created(
        self, client: TestClient, project: Path
    ) -> None:
        body = client.get("/api/v1/events/engine").json()
        assert body == {"available": False, "source": "events.db", "items": []}
        assert not (project / "logs" / "events.db").exists()

    def test_startup_is_recorded(self, client: TestClient) -> None:
        codes = [e["code"] for e in client.get("/api/v1/events").json()]
        assert "api_started" in codes


class TestIngestedCycles:
    @pytest.fixture
    def loaded(self, client: TestClient, samples: Any) -> TestClient:
        samples.write_cycle("20261114T090000Z_EURUSD.json", samples.run_loop_cycle())
        held = samples.run_loop_cycle("XAUUSD", "2026-11-14T09:15:00Z")
        held["final_signal"] = {"action": "HOLD"}
        held["risk_notes"] = ["daily_loss_limit_reached"]
        samples.write_cycle("20261114T091500Z_XAUUSD.json", held)
        samples.write_cycle(
            "20261114T093000Z_GBPUSD.json",
            {"symbol": "GBPUSD", "error": "All analysts on vacation", "signals": [],
             "errors": [{"agent": "deepseek", "error": "NVIDIA_API_KEY not set (api key)"}],
             "snapshot_meta": {"symbol": "GBPUSD", "timestamp": "2026-11-14T09:30:00Z"}},
        )  # fmt: skip
        samples.write_cycle("20261114T094500Z_BROKEN.json", {"unexpected": True})
        (samples.project / "logs" / "cycles" / "20261114T100000Z_BAD.json").write_text("{not json")
        report = client.post("/api/v1/ingest").json()
        assert report["cycles_ingested"] == 4 and report["cycles_failed"] == 1
        return client

    def test_runs_outputs_fusion_and_signals(self, loaded: TestClient) -> None:
        runs = loaded.get("/api/v1/analysis-runs").json()
        assert runs["total"] == 4  # EURUSD, XAUUSD, the failed GBPUSD run, the shapeless file
        by_instrument = {r["instrument"]: r for r in runs["items"]}
        assert by_instrument["EURUSD"]["status"] == "partial"  # gemini timed out
        assert by_instrument["GBPUSD"]["status"] == "failed"
        assert by_instrument["EURUSD"]["data_origin"] == "unknown"  # account type not recorded
        detail = loaded.get(f"/api/v1/analysis-runs/{by_instrument['EURUSD']['id']}").json()
        statuses = {o["agent_id"]: o["status"] for o in detail["outputs"]}
        assert statuses == {"gpt": "ok", "claude": "ok", "deepseek": "ok", "gemini": "timeout"}
        assert detail["fusion"]["action"] == "BUY"
        assert detail["fusion"]["agreement_ratio"] == 0.75
        assert detail["signal"]["risk_outcome"] == "approved"
        assert detail["risk"]["outcome"] == "approved"

    def test_risk_rejection_is_visible(self, loaded: TestClient) -> None:
        signals = loaded.get("/api/v1/signals", params={"instrument": "XAUUSD"}).json()["items"]
        [signal] = signals
        assert signal["research_action"] == "BUY" and signal["final_action"] == "HOLD"
        assert signal["risk_outcome"] == "rejected"
        assert "daily_loss_limit_reached" in signal["warnings"]["items"]
        stages = {s["stage"]: s for s in signal["lifecycle"]["stages"]}
        assert stages["execution"]["detail"].startswith("Not executed: broker writes are locked")

    @pytest.mark.parametrize(
        ("params", "expected"),
        [
            ({}, 2),  # only runs with a fusion decision produce a signal
            ({"instrument": "eurusd"}, 1),
            ({"outcome": "BUY"}, 1),
            ({"outcome": "HOLD"}, 1),
            ({"risk": "rejected"}, 1),
            ({"agent": "claude"}, 2),
            ({"agent": "nobody"}, 0),
            ({"date_from": "2026-11-14", "date_to": "2026-11-14"}, 2),
            ({"date_from": "2026-11-15"}, 0),
            ({"timeframe": "M5"}, 2),
            ({"timeframe": "h1"}, 0),
        ],
    )
    def test_signal_filters(
        self, loaded: TestClient, params: dict[str, str], expected: int
    ) -> None:
        assert loaded.get("/api/v1/signals", params=params).json()["total"] == expected

    def test_rejection_reasons_and_timeframes(
        self, loaded: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert loaded.get("/api/v1/timeframes/analysed").json() == ["M5"]
        # The fixture cycles are dated 2026-11-14; count them as "this week".
        import maq_api.routes.trading as trading

        real = trading.datetime

        class Fixed(real):  # type: ignore[misc, valid-type]
            @classmethod
            def now(cls, tz: Any = None) -> Any:
                return real(2026, 11, 15, tzinfo=UTC)

        monkeypatch.setattr(trading, "datetime", Fixed)
        risk = loaded.get("/api/v1/risk").json()
        assert risk["rejection_reasons"] == {"daily_loss_limit_reached": 1}
        assert risk["live_daily"] is None  # no gateway: unknown, not zero

    def test_bad_date_is_a_422(self, loaded: TestClient) -> None:
        assert loaded.get("/api/v1/signals", params={"date_from": "yesterday"}).status_code == 422

    def test_agent_detail_and_stats(self, loaded: TestClient) -> None:
        gemini = loaded.get("/api/v1/agents/gemini").json()
        assert gemini["agent"]["last_status"] == "timeout"
        assert gemini["recent_outputs"][0]["error"].startswith("CLI timed out")
        claude = loaded.get("/api/v1/agents/claude").json()["agent"]["stats"]
        assert claude["outputs"] == 2 and claude["success_rate"] == 1.0
        assert claude["cost_usd"] is None  # not recorded, not invented
        assert loaded.get("/api/v1/agents/nobody").status_code == 404

    def test_overview_counts_today(
        self, loaded: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from maq_api import views

        monkeypatch.setattr(
            views, "start_of_day", lambda now=None: datetime(2026, 11, 14, tzinfo=UTC)
        )
        import maq_api.routes.system as system

        monkeypatch.setattr(
            system, "start_of_day", lambda now=None: datetime(2026, 11, 14, tzinfo=UTC)
        )
        body = loaded.get("/api/v1/overview").json()
        assert body["signals_today"] == {
            "total": 2,
            "buy": 1,
            "sell": 0,
            "hold": 1,
            "risk_rejected": 1,
            "simulated": 0,
        }
        assert body["latest_fusion"] is not None

    def test_unreadable_files_become_events(self, loaded: TestClient) -> None:
        codes = [
            e["code"] for e in loaded.get("/api/v1/events", params={"category": "ingest"}).json()
        ]
        assert "cycle_file_unreadable" in codes and "cycles_ingested" in codes

    def test_unknown_ids_are_404(self, loaded: TestClient) -> None:
        for path in ("/api/v1/analysis-runs/x", "/api/v1/signals/x", "/api/v1/agent-outputs/x"):
            assert loaded.get(path).status_code == 404

    def test_analysed_instruments(self, loaded: TestClient) -> None:
        # A file without a symbol is recorded as UNKNOWN (and as a failed run), not dropped.
        assert loaded.get("/api/v1/instruments/analysed").json() == [
            "EURUSD", "GBPUSD", "UNKNOWN", "XAUUSD",
        ]  # fmt: skip


class TestPaper:
    def test_paper_results_are_labelled_paper(self, client: TestClient, project: Path) -> None:
        state = {
            "initial_balance": 10000.0, "balance": 10012.5, "equity": 10020.0,
            "timestamp": "2026-11-14T10:00:00Z", "next_id": 3,
            "open_positions": [{"id": 2, "symbol": "EURUSD", "direction": "BUY", "volume": 0.1,
                                "entry_price": 1.08, "entry_time": "2026-11-14T09:00:00Z",
                                "stop_loss": 1.078, "take_profit": 1.084}],
            "trades": [{"id": 1, "symbol": "XAUUSD", "direction": "SELL", "volume": 0.01,
                        "entry_price": 2650.0, "exit_price": 2637.5, "profit": 12.5,
                        "entry_time": "2026-11-14T08:00:00Z", "exit_time": "2026-11-14T08:30:00Z",
                        "reason": "take_profit"}],
        }  # fmt: skip
        (project / "logs" / "paper_state.json").write_text(json.dumps(state))
        client.post("/api/v1/ingest")
        paper = client.get("/api/v1/paper").json()
        assert paper["available"] is True and paper["origin"] == "paper"
        assert paper["realized_pnl"] == 12.5 and paper["closed_trades"] == 1
        assert [o["instrument"] for o in paper["open_orders"]] == ["EURUSD"]
        assert all(
            o["data_origin"] == "paper" for o in paper["open_orders"] + paper["recent_closed"]
        )
        assert [p["equity"] for p in paper["equity_curve"]] == [10020.0]
        client.post("/api/v1/ingest")  # same timestamp: no duplicate point
        assert len(client.get("/api/v1/paper").json()["equity_curve"]) == 1

    def test_corrupt_paper_state_is_an_event(self, client: TestClient, project: Path) -> None:
        (project / "logs" / "paper_state.json").write_text("{oops")
        client.post("/api/v1/ingest")
        codes = [e["code"] for e in client.get("/api/v1/events").json()]
        assert "paper_state_unreadable" in codes


class TestKillSwitchAndRisk:
    def test_engaged_kill_switch_is_shown_and_recorded(
        self, client: TestClient, project: Path
    ) -> None:
        KillSwitch().engage(KillSwitchMode.FLATTEN, "test halt", by="pytest")
        client.post("/api/v1/ingest")
        overview = client.get("/api/v1/overview").json()
        assert overview["kill_switch"]["engaged"] is True
        assert overview["kill_switch"]["mode"] == "flatten"
        assert overview["kill_switch"]["file"] == "kill_switch.json"  # no path
        assert overview["risk_status"] == "halted"
        risk = client.get("/api/v1/risk").json()
        assert risk["kill_switch"]["engaged"] is True
        assert "kill_switch_engaged" in [e["code"] for e in risk["safety_events"]]

    def test_risk_centre_shows_limits_and_hard_caps(self, client: TestClient) -> None:
        risk = client.get("/api/v1/risk").json()
        assert risk["limits"]["trade_level"]["per_trade_risk"] is not None
        assert risk["hard_limits"]["max_account_drawdown"] == 0.5
        assert risk["execution"]["broker_writes_locked"] is True
        assert risk["exposure"]["available"] is False
        assert risk["daily"] is None  # no daily_state.json yet: not invented

    def test_invalid_config_is_reported_not_hidden(self, client: TestClient, project: Path) -> None:
        (project / "config" / "risk_config.yaml").write_text("enforcment: {}\n")
        health = client.get("/api/v1/health").json()
        config = next(c for c in health["components"] if c["name"] == "configuration")
        assert config["state"] == "degraded"
        assert client.get("/api/v1/overview").json()["risk_status"] == "unknown"


class TestEngineLog:
    def test_reads_the_hash_chained_log_read_only(self, client: TestClient, project: Path) -> None:
        from maq_engine.events import DayStarted

        path = project / "logs" / "events.db"
        with EventStore(path) as store:
            store.append(DayStarted(ts=datetime(2026, 11, 14, tzinfo=UTC),
                                    day=datetime(2026, 11, 14).date(), balance=1.0, equity=1.0))  # fmt: skip
        body = client.get("/api/v1/events/engine").json()
        assert body["available"] is True
        assert body["items"][0]["kind"] == "account.day_started"
        assert len(body["items"][0]["hash"]) == 64


def test_stream_sends_a_tick(client: TestClient) -> None:
    with client.stream("GET", "/api/v1/stream", params={"once": "true"}) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    assert text.startswith("event: tick")
    assert json.loads(text.split("data: ", 1)[1])["type"] == "tick"


def test_preferences_validate_and_persist(client: TestClient) -> None:
    ok = client.put("/api/v1/settings/preferences",
                    json={"instruments": ["xauusd", "EURUSD", "XAUUSD"], "refresh_seconds": 30})  # fmt: skip
    assert ok.status_code == 200
    assert ok.json()["instruments"] == ["XAUUSD", "EURUSD"]
    assert client.get("/api/v1/market").json()["instruments"][0]["instrument"] == "XAUUSD"
    for bad in ({"refresh_seconds": 1}, {"instruments": ["EUR/USD; DROP"]}, {"theme": "neon"},
                {"broker_writes_locked": False}, {"risk": {"per_trade_risk": 1}}):  # fmt: skip
        assert client.put("/api/v1/settings/preferences", json=bad).status_code == 422, bad
    settings = client.get("/api/v1/settings").json()
    assert settings["execution"]["broker_writes_locked"] is True
    assert "cannot be disabled" in settings["read_only_notice"]
    assert settings["schedules"]["automatic_analysis_from_dashboard"].startswith("disabled")
    assert "one-time code" in settings["schedules"]["manual_analysis_trigger"]


def test_the_dashboard_language_is_a_stored_preference(client: TestClient) -> None:
    assert client.get("/api/v1/settings").json()["preferences"]["language"] == "en"  # default
    ok = client.put("/api/v1/settings/preferences", json={"language": "sq"})
    assert ok.status_code == 200 and ok.json()["language"] == "sq"
    assert client.get("/api/v1/settings").json()["preferences"]["language"] == "sq"
    # other preferences are kept, and only the two languages are accepted
    assert (
        client.put("/api/v1/settings/preferences", json={"refresh_seconds": 20}).json()["language"]
        == "sq"
    )
    assert client.put("/api/v1/settings/preferences", json={"language": "fr"}).status_code == 422


def test_fixtures_are_labelled_and_removable(client: TestClient) -> None:
    from maq_api import fixtures

    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as session:
        assert fixtures.seed(session, context.recorder) == 12
        assert fixtures.seed(session, context.recorder) == 0
    runs = client.get("/api/v1/analysis-runs", params={"limit": 100}).json()["items"]
    assert runs and all(r["data_origin"] == "fixture" and r["source"] == "fixture" for r in runs)
    signals = client.get("/api/v1/signals", params={"limit": 100}).json()["items"]
    assert all(s["data_origin"] == "fixture" for s in signals)
    assert client.get("/api/v1/paper").json()["available"] is False  # never fake P&L
    with context.database.session() as session:
        assert fixtures.clear(session) == 12


@pytest.mark.parametrize(
    ("message", "state"),
    [
        ("CLI timed out after 180s", AgentState.TIMEOUT),
        ("command not found: codex", AgentState.UNAVAILABLE),
        ("NVIDIA_API_KEY missing (api key)", AgentState.UNAVAILABLE),
        ("schema validation failed", AgentState.ERROR),
    ],
)
def test_agent_error_classification(message: str, state: AgentState) -> None:
    assert classify_agent_error(message) is state


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-14T09:00:00Z", datetime(2026, 11, 14, 9, tzinfo=UTC)),
        ("2026-11-14T11:00:00+02:00", datetime(2026, 11, 14, 9, tzinfo=UTC)),
        ("20261114T090000Z", datetime(2026, 11, 14, 9, tzinfo=UTC)),
        (1_763_110_800, datetime(2025, 11, 14, 9, tzinfo=UTC)),
        ("garbage", None),
        (None, None),
    ],
)
def test_parse_time(value: object, expected: datetime | None) -> None:
    assert parse_time(value) == expected


def test_cli_commands(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    from maq_api.cli import main

    monkeypatch.setenv("MAQ_API_DATABASE_URL", f"sqlite:///{project / 'logs' / 'cli.db'}")
    assert main(["db", "upgrade"]) == 0
    assert "revision: 0027_account_type_ea_magic" in capsys.readouterr().out
    assert main(["ingest"]) == 0
    assert '"cycles_scanned": 0' in capsys.readouterr().out
    assert main(["fixtures", "seed"]) == 0
    assert "seeded 12 FIXTURE" in capsys.readouterr().out
    assert main(["fixtures", "clear"]) == 0
    assert main(["db", "current"]) == 0


def test_spa_is_served_without_path_traversal(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>TECHI</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("do not serve")
    client = make_client(static_dir=dist)
    assert client.get("/").text == "<html>TECHI</html>"
    assert client.get("/signals").text == "<html>TECHI</html>"  # SPA route
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert "do not serve" not in client.get("/../secret.txt").text
    assert "do not serve" not in client.get("/%2e%2e/secret.txt").text
    assert client.get("/api/v1/nothing").status_code == 404


def test_installable_app_files_are_served_with_the_right_types(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    """2026-11-22 PWA: browsers refuse a manifest or worker served as HTML (the SPA fallback)."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>TECHI</html>")
    (dist / "manifest.json").write_text('{"name": "TECHI Agent Quant"}')
    (dist / "sw.js").write_text("self.addEventListener('fetch', () => {});")
    (dist / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    client = make_client(static_dir=dist)
    assert client.get("/manifest.json").headers["content-type"].startswith("application/json")
    worker = client.get("/sw.js")
    assert worker.headers["content-type"].split(";")[0] in (
        "text/javascript",
        "application/javascript",
    )
    assert worker.headers["x-content-type-options"] == "nosniff"
    assert client.get("/icon-192.png").headers["content-type"] == "image/png"
    # the worker and manifest are same-origin, so the existing CSP already allows them
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]


def test_agent_timing_and_account_type_from_new_cycle_files(
    client: TestClient, samples: Any
) -> None:
    cycle = samples.run_loop_cycle()
    cycle["account_kind"] = "demo"
    cycle["agent_runs"] = [
        {"agent": "gpt", "model": "gpt", "status": "ok", "latency_ms": 2140.5, "error": None},
        {"agent": "gemini", "model": "gemini", "status": "error", "latency_ms": 180000.0,
         "error": "CLI timed out after 180s"},
    ]  # fmt: skip
    samples.write_cycle("20261114T090000Z_EURUSD.json", cycle)
    client.post("/api/v1/ingest")
    run = client.get("/api/v1/analysis-runs").json()["items"][0]
    assert run["data_origin"] == "demo"
    outputs = {
        o["agent_id"]: o for o in client.get(f"/api/v1/analysis-runs/{run['id']}").json()["outputs"]
    }
    assert outputs["gpt"]["latency_ms"] == 2140.5
    assert outputs["gemini"]["latency_ms"] == 180000.0 and outputs["gemini"]["status"] == "timeout"
    assert outputs["claude"]["latency_ms"] is None  # not recorded, not invented
    agents = {a["id"]: a for a in client.get("/api/v1/agents").json()}
    assert agents["gpt"]["last_latency_ms"] == 2140.5
