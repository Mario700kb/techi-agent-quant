"""Fixtures for the dashboard API: an isolated project root, database and kill switch."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.app import create_app
from maq_api.services.market import BrokerFactory
from maq_api.settings import ApiSettings
from tests.auth_support import (
    LOOPBACK_CLIENT,
    TEST_BASE_URL,
    TEST_ORIGIN,
    authenticate,
    client_settings,
    fast_hashing,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throw-away project root with the shipped config and empty logs/."""
    root = tmp_path / "project"
    shutil.copytree(REPO_ROOT / "config", root / "config")
    (root / "logs" / "cycles").mkdir(parents=True)
    monkeypatch.setenv("MAQ_HOME", str(root))
    monkeypatch.setenv("MAQ_KILL_SWITCH_FILE", str(root / "logs" / "kill_switch.json"))
    for key in ("MAQ_GATEWAY_URL", "MAQ_GATEWAY_TOKEN", "MAQ_API_DATABASE_URL", "NVIDIA_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return root


@pytest.fixture(autouse=True)
def _fast_argon2() -> Iterator[None]:
    fast_hashing()
    yield


@pytest.fixture(autouse=True)
def _synthetic_ledger_floor() -> Iterator[None]:
    """MCI: synthetic databases sit below the PRODUCTION ledger floor; tests use a zero floor unless they set one
    (``test_ledger_floor.py`` checks the real constant)."""
    from maq_api.research import ledger_floor

    ledger_floor.use_test_floor({"at": "test", "release": "synthetic", "n_sel": 0, "n_raw": 0, "n_conf": 0,
                                 "components": {}})  # fmt: skip
    yield
    ledger_floor.use_test_floor(None)


# `maq-api serve` passes these to the app factory through os.environ (cli.py). A test that runs
# `cli.main(["serve", ...])` would otherwise leave them set for every later test (R4-FIX-01).
SERVE_ENVIRONMENT = ("MAQ_API_PORT", "MAQ_API_BEHIND_PROXY")


@pytest.fixture(autouse=True)
def _serve_environment_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register the serve variables with monkeypatch, so each test ends with the values it began
    with (absent stays absent), whatever ``serve`` wrote in between."""
    for key in SERVE_ENVIRONMENT:
        original = os.environ.get(key)
        monkeypatch.setenv(key, original if original is not None else "")
        if original is None:
            monkeypatch.delenv(key)


@pytest.fixture
def settings(project: Path) -> ApiSettings:
    # TestClient talks to Host "testserver" over https (the session cookie is Secure) from a
    # loopback peer; requests carry its origin. The Host/Origin rules themselves are tested in
    # test_web_security.py, the sign-in flow in test_auth.py.
    return client_settings(ApiSettings.from_env({"MAQ_HOME": str(project)}),
                           project.parent / "secrets")  # fmt: skip


@pytest.fixture
def make_client(settings: ApiSettings) -> Iterator[Callable[..., TestClient]]:
    """``make_client(**overrides)``: a started client, signed in unless ``authenticated=False``."""
    clients: list[TestClient] = []

    def make(broker_factory: BrokerFactory | None = None, *, authenticated: bool = True,
             paid_switch: bool = True, binance_transport: Any = None,
             **overrides: Any) -> TestClient:  # fmt: skip
        """``paid_switch``: with ``paid_analysis_enabled=True``, also turn the panel switch on
        (ADR-0018 Amendment 2); ``paid_switch=False`` leaves it off."""
        app = create_app(replace(settings, **overrides), broker_factory=broker_factory,
                         binance_transport=binance_transport)  # fmt: skip
        client = TestClient(app, base_url=TEST_BASE_URL, client=LOOPBACK_CLIENT,
                            headers={"Origin": TEST_ORIGIN})  # fmt: skip
        client.__enter__()
        clients.append(client)
        if authenticated:
            client.operator = authenticate(client)  # type: ignore[attr-defined]
        context = app.state.context
        if paid_switch and context.analysis.paid_allowed:
            with context.database.session() as session:
                context.analysis.set_paid_switch(session, True, None)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


def write_cycle(project: Path, name: str, payload: dict[str, Any]) -> Path:
    path = project / "logs" / "cycles" / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def agent_signal(model: str, action: str, confidence: float, **extra: Any) -> dict[str, Any]:
    return {
        "model": model,
        "timestamp": "2026-11-14T09:00:00Z",
        "symbol": extra.pop("symbol", "EURUSD"),
        "timeframe": "M15",
        "action": action,
        "volume": 0.1,
        "confidence": confidence,
        "risk": {"stop_loss_pips": 20, "take_profit_pips": 40, "risk_fraction_of_initial": 0.01},
        "context": {"regime": "trending_up"},
        "analysis": {"setup": f"{model} sees {action}", "sl_tp_rationale": "levels"},
        **extra,
    }


def run_loop_cycle(symbol: str = "EURUSD", ts: str = "2026-11-14T09:00:00Z") -> dict[str, Any]:
    """What scripts/run_loop.py saves for one symbol (shape of ``full_result``)."""
    return {
        "snapshot_meta": {"symbol": symbol, "timeframe": "M5", "bars": 100, "timestamp": ts},
        "positions": [],
        "signals": [
            agent_signal("gpt", "BUY", 0.7, symbol=symbol),
            agent_signal("claude", "BUY", 0.6, symbol=symbol),
            agent_signal("deepseek", "BUY", 0.65, symbol=symbol),
        ],
        "errors": [{"agent": "gemini", "error": "CLI timed out after 180s"}],
        "fusion": {
            "action": "BUY",
            "agreement_ratio": 0.75,
            "average_confidence": 0.65,
            "directional_score": 0.6,
            "regime": "trending_up",
            "regime_ok": True,
            "counts": {"BUY": 3},
        },
        "final_signal": {"action": "BUY", "symbol": symbol},
        "risk_notes": [],
        "daily_stats": {"trades_today": 0, "pnl_today": 0.0},
        "trading": {"decision": "EXECUTE", "reason": "researched trade"},
        "execution": {"status": "dry_run", "errors": None},
    }


class Samples:
    """Helpers handed to tests as a fixture (test modules cannot import conftest)."""

    def __init__(self, project: Path) -> None:
        self.project = project

    def write_cycle(self, name: str, payload: dict[str, Any]) -> Path:
        return write_cycle(self.project, name, payload)

    agent_signal = staticmethod(agent_signal)
    run_loop_cycle = staticmethod(run_loop_cycle)


@pytest.fixture
def samples(project: Path) -> Samples:
    return Samples(project)
