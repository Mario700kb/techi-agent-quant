"""End to end: the existing engine's cycle output appears, unchanged in meaning, in the dashboard API.

orchestrator.run_once (fake MT5, fake agents, no provider call) -> data.cycle_store.save_cycle
-> maq_api ingest -> /api/v1 routes.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from data.cycle_store import save_cycle
from maq_api.app import create_app
from maq_api.settings import ApiSettings
from tests.auth_support import client_settings, signed_in_client
from tests.factories import research_signal

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "config", root / "config")
    (root / "logs" / "cycles").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("MAQ_KILL_SWITCH_FILE", str(root / "logs" / "kill_switch.json"))
    return root


def run_engine_cycle(
    monkeypatch: pytest.MonkeyPatch, config_dir: Path, mt5_cfg: dict[str, Any]
) -> dict[str, Any]:
    from orchestrator import cycle

    class Agent:
        def __init__(self, name: str, action: str, confidence: float) -> None:
            self.name, self.model = name, f"{name}-model"
            self._signal = research_signal(model=name, action=action, confidence=confidence)

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            return self._signal

    class Broken:
        name, model = "gemini", "gemini-model"

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            raise TimeoutError("CLI timed out after 180s")

    real_load = cycle.load_yaml

    def load_yaml(path: Path) -> dict[str, Any]:
        data = real_load(path)
        if Path(path).name == "tool_config.yaml":
            data["mt5"] = {**data.get("mt5", {}), **mt5_cfg}
        return data

    monkeypatch.setattr(cycle, "load_yaml", load_yaml)
    monkeypatch.setattr(cycle.mt5_connection, "initialize", lambda **_: None)
    monkeypatch.setattr(cycle.mt5_connection, "shutdown", lambda: None)
    monkeypatch.setattr(cycle, "get_open_positions", lambda: [])
    monkeypatch.setattr(cycle, "get_open_orders", lambda: [])
    monkeypatch.setattr(cycle, "get_deals_today", lambda: [])
    monkeypatch.setattr(
        cycle, "build_snapshot",
        lambda *a, **k: {"timestamp": "2026-11-14T09:00:00Z",
                         "account": {"balance": 10_000.0, "equity": 10_000.0, "trade_mode": 0}},
    )  # fmt: skip
    monkeypatch.setattr(
        cycle, "load_agents",
        lambda _: [Agent("gpt", "BUY", 0.72), Agent("claude", "BUY", 0.64),
                   Agent("deepseek", "BUY", 0.6), Broken()],
    )  # fmt: skip
    monkeypatch.setattr(cycle, "load_deepseek_config", lambda _: {})
    return cycle.run_once(config_dir, symbol="EURUSD", execute=False)


def test_an_engine_cycle_is_represented_in_the_dashboard(
    project: Path, monkeypatch: pytest.MonkeyPatch, mt5_cfg: dict[str, Any]
) -> None:
    result = run_engine_cycle(monkeypatch, project / "config", mt5_cfg)
    save_cycle(result, project / "logs" / "cycles")

    settings = client_settings(ApiSettings.from_env({"MAQ_HOME": str(project)}),
                               project.parent / "secrets")  # fmt: skip
    with signed_in_client(create_app(settings)) as client:
        assert client.post("/api/v1/ingest").json()["cycles_ingested"] == 1
        [run] = client.get("/api/v1/analysis-runs").json()["items"]
        assert run["instrument"] == "EURUSD"
        assert run["status"] == "partial"  # gemini failed
        assert run["data_origin"] == "demo"  # trade_mode 0 recorded by run_once
        assert run["fusion_action"] == result["fusion"]["action"]
        assert run["final_action"] == result["final_signal"]["action"]

        detail = client.get(f"/api/v1/analysis-runs/{run['id']}").json()
        outputs = {o["agent_id"]: o for o in detail["outputs"]}
        assert {k: o["action"] for k, o in outputs.items() if o["status"] == "ok"} == {
            "gpt": "BUY", "claude": "BUY", "deepseek": "BUY",
        }  # fmt: skip
        assert outputs["gemini"]["status"] == "timeout"
        assert all(o["latency_ms"] is not None for o in outputs.values())
        assert detail["fusion"]["agreement_ratio"] == pytest.approx(
            result["fusion"]["agreement_ratio"]
        )

        [signal] = client.get("/api/v1/signals").json()["items"]
        stages = {s["stage"]: s["status"] for s in signal["lifecycle"]["stages"]}
        assert stages["execution"] == "not_executed"  # execute=False: the executor never ran
        assert signal["data_origin"] == "demo"
