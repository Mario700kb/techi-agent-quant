"""Contract between the API and the dashboard.

The dashboard's tests render against JSON captured from this API in two
scenarios (``dashboard/src/test/fixtures/{empty,loaded}.json``). This test
rebuilds both scenarios and fails if the *shape* of any response (its keys,
recursively) no longer matches the committed fixtures, so the TypeScript types
and the UI tests cannot silently drift from the backend.

Regenerate after an intentional API change::

    UPDATE_DASHBOARD_FIXTURES=1 uv run pytest packages/maq-api/tests/test_api_contract.py
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_markets.binance.testing import FakeBinance
from tests.fakes.mt5_server import SimulatedTerminal


class _SteadyFakeBinance(FakeBinance):
    """ENG-01 (v03.4.5): candle prices independent of the wall clock. The stock fake moves its prices with the
    minute of the day, so the crypto PAPER rule ledger opened or skipped a position depending on the day the test
    ran, and the captured response shape (``open``: empty or not) changed with the calendar. The clock itself stays
    real (the feed's health check compares the server time with it)."""

    def price_at(self, s: Any, open_ms: int) -> Decimal:
        return s.price


FIXTURES = Path(__file__).resolve().parents[3] / "dashboard" / "src" / "test" / "fixtures"
UPDATE = os.environ.get("UPDATE_DASHBOARD_FIXTURES") == "1"
ROUTES = [
    "overview", "health", "agents", "analysis-runs", "signals", "fusion-decisions",
    "instruments/analysed", "risk", "broker", "market", "market/EURUSD/history",
    "market/EURUSD/bars", "market/ticks",
    "trading/positions", "trading/deals", "paper", "events", "events/engine", "settings",
    "market/specs", "timeframes/analysed", "analysis/config", "analysis/requests", "runtime",
    "config/ai-providers", "config/ai-accounts", "config/mt5-accounts", "paper/signals",
    "config/analysis-schedule",
    # v03.5.0: AI Models / AI Profiles / Configuration history
    "config/ai-models", "config/ai-profiles", "config/versions",
    # Phase 3.4: Binance public market data
    "crypto/instruments", "crypto/ticks", "crypto/health", "crypto/strategy",
    "ai-costs", "ai-diagnostics", "ai-diagnostics/experiments", "ai-diagnostics/replay",
    "ai-diagnostics/decision-statistics", "ai-diagnostics/scorecard", "market-context",
    "ai-diagnostics/cost-optimization", "ai-usage", "ai-diagnostics/snapshots", "ai-diagnostics/learning-evidence",
    # Strategy Factory SF-1
    "factory/strategies", "factory/cost-profile", "factory/cost-profiles",
    # v03.5 research laboratory
    "factory/lab", "factory/cost-models",
    # v03.5.0 scheduler modes
    "scheduler", "scheduler/hold-analytics", "control-state",
    # v03.23.0 AI Fusion 2.0 read model
    "fusion2/overview", "fusion2/agents", "fusion2/activation",
    # multi-terminal view (read only)
    "terminals",
    # F4 (wave 4): the operator actions inbox (read only)
    "operator/actions",
]  # fmt: skip
POST_ROUTES = ["gateway/diagnostics"]  # records an event, so it is not a GET (ADR-0015 §3)


def capture(client: TestClient) -> dict[str, Any]:
    out: dict[str, Any] = {path: client.get(f"/api/v1/{path}").json() for path in ROUTES}
    out.update({path: client.post(f"/api/v1/{path}").json() for path in POST_ROUTES})
    out["agents/gpt"] = client.get("/api/v1/agents/gpt").json()
    out["crypto/BTCUSDT/bars"] = client.get("/api/v1/crypto/BTCUSDT/bars").json()
    out["config/analysis-schedule:binance_spot"] = client.get(
        "/api/v1/config/analysis-schedule", params={"profile": "binance_spot"}
    ).json()
    for ledger in ("binance_spot", "binance_rule", "binance_veto"):
        out[f"paper/signals:{ledger}"] = client.get(
            "/api/v1/paper/signals", params={"engine": ledger}
        ).json()
    runs = out["analysis-runs"]["items"]
    signals = out["signals"]["items"]
    if runs:
        out["analysis-runs/:id"] = client.get(f"/api/v1/analysis-runs/{runs[0]['id']}").json()
    if signals:
        out["signals/:id"] = client.get(f"/api/v1/signals/{signals[0]['id']}").json()
    return out


def shape(value: Any) -> Any:
    if isinstance(value, dict):
        # Maps keyed by data (instrument -> lots, UTC hour "00".."23" -> spread, ...) have no
        # fixed keys; the hour keys depend on the time of the run.
        if value and all(isinstance(k, str) and (k.isupper() or k.isdigit()) for k in value):
            return "map"
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [shape(value[0])] if value and isinstance(value[0], dict) else "list"
    return "value"


def check(name: str, data: dict[str, Any]) -> None:
    path = FIXTURES / f"{name}.json"
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return
    if not path.exists():
        pytest.fail(f"{path} is missing: run with UPDATE_DASHBOARD_FIXTURES=1")
    committed = json.loads(path.read_text(encoding="utf-8"))
    assert set(committed) == set(data), "a captured route was added or removed"
    for route in data:
        assert shape(data[route]) == shape(committed[route]), (
            f"response shape of /api/v1/{route} changed: update dashboard/src/api/types.ts "
            "and regenerate the fixtures"
        )


@pytest.fixture(autouse=True)
def _an_open_market(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sessions of /market-context have other keys while gold is closed (nightly, at weekends): the recorded shape is that of an
    open Tuesday, whatever the hour of the run."""
    from maq_api.services import market_context

    tuesday = datetime(2026, 12, 8, 14, tzinfo=UTC)
    for name in ("sessions", "events"):
        real = getattr(market_context, name)
        monkeypatch.setattr(market_context, name, lambda _now, real=real: real(tuesday))


def test_empty_install_contract(client: TestClient) -> None:
    check("empty", capture(client))


def add_crypto_paper_trade(client: TestClient) -> None:
    """One open crypto PAPER position (Phase 3.5) so the dashboard fixture shows the ledger."""
    from datetime import UTC, datetime, timedelta

    from maq_api.db.models import SignalPaperTrade

    now = datetime.now(UTC)
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        session.add(SignalPaperTrade(
            instrument="BTCUSDT", broker_symbol="BTCUSDT", side="BUY", volume=0.11111,
            entry_price=60300.01, stop_loss=59400.0, take_profit=62300.0, risk_money=100.0,
            confidence=0.7, opened_at=now - timedelta(minutes=40),
            expires_at=now + timedelta(hours=3), status="open", last_price=60350.0,
            last_checked_at=now, data_origin="paper", engine="binance_spot",
            details={"sizing_version": 2, "engine": "binance_spot", "fee_rate": 0.001,
                     "notional": 6700.0, "tick_size": 0.01, "tick_value_used": 0.01},
        ))  # fmt: skip


def add_ai_account(client: TestClient) -> None:
    """One Claude account with a (synthetic) key and a passed free test, as the UI creates it."""
    from maq_api.services import ai_accounts, providers

    context = client.app.state.context  # type: ignore[attr-defined]
    store = context.auth.store()
    with context.database.session() as db:
        account = ai_accounts.create(db, None, provider="claude", name="Claude main",
                                     default_model=None, timeout_seconds=None,
                                     daily_call_limit=None)  # fmt: skip
        ai_accounts.set_key(db, None, account.id, "sk-ant-" + "contract-fixture-" + "0" * 8, store)
        ai_accounts.record_test(db, None, account, providers.TestResult(
            "yes", "key accepted (models listed; no prompt sent)", 85.0,
            ["claude-opus-5-5", "claude-sonnet-5-5"]))  # fmt: skip
        from maq_api.services import mt5_accounts

        mt5_accounts.create(db, None, store, label="Demo main", server="MetaQuotes-Demo",
                            login="12345678", password="contract-fixture-pass")  # fmt: skip


def test_loaded_contract(
    make_client: Callable[..., TestClient], samples: Any, project: Path, monkeypatch: Any
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    # The offline simulation stamps its snapshot with the wall clock floored to the minute, the
    # cycles below use `now`. When `now` fell on second 0 (a tie) or the minute rolled over
    # during the test, the simulation sorted first and the "first item" shapes of /risk and
    # /overview changed (CI run 43720372896). Pin the simulation one minute before `now`: the
    # order the committed fixture was recorded with (cycle, simulation, XAUUSD cycle).
    from maq_api.services import analysis

    synthetic = analysis._synthetic_snapshot
    sim_stamp = (now - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr(
        analysis, "_synthetic_snapshot", lambda *a: {**synthetic(*a), "timestamp": sim_stamp}
    )
    # The gold cycle below is 15 minutes old. In the quarter of an hour after 17:00 New York it belongs to yesterday's session and
    # "today" of the decision statistics is empty (CI run 52016251908, 22:12 UTC). Everything here is one session.
    from maq_api.services import decision_stats

    today = decision_stats.session_date(now)
    monkeypatch.setattr(decision_stats, "session_date", lambda at: today)
    samples.write_cycle(
        f"{now:%Y%m%dT%H%M%SZ}_EURUSD.json", samples.run_loop_cycle("EURUSD", now.isoformat())
    )
    held = samples.run_loop_cycle("XAUUSD", (now - timedelta(minutes=15)).isoformat())
    held["final_signal"] = {"action": "HOLD"}
    held["risk_notes"] = ["daily_loss_limit_reached"]
    samples.write_cycle(f"{now - timedelta(minutes=15):%Y%m%dT%H%M%SZ}_XAUUSD.json", held)
    (project / "logs" / "paper_state.json").write_text(json.dumps({
        "initial_balance": 10000.0, "balance": 10012.5, "equity": 10020.0,
        "timestamp": now.isoformat(), "next_id": 3,
        "open_positions": [{"id": 2, "symbol": "EURUSD", "direction": "BUY", "volume": 0.1,
                            "entry_price": 1.08, "entry_time": now.isoformat(),
                            "stop_loss": 1.078, "take_profit": 1.084}],
        "trades": [{"id": 1, "symbol": "XAUUSD", "direction": "SELL", "volume": 0.01,
                    "entry_price": 2650.0, "exit_price": 2637.5, "profit": 12.5,
                    "entry_time": now.isoformat(), "exit_time": now.isoformat(),
                    "reason": "take_profit"}],
    }))  # fmt: skip
    terminal = SimulatedTerminal(now=now)
    terminal.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    terminal.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    terminal.set_rates(
        "EURUSD", [1.0800 + 0.0002 * ((i * 7) % 11) + 0.00003 * i for i in range(60)]
    )
    binance = _SteadyFakeBinance(lambda: int(time.time() * 1000))
    client = make_client(broker_factory=lambda: Mt5Broker(terminal, clock=ManualClock(now)),
                         binance_transport=binance.transport(), binance_enabled=True,
                         binance_reachability_passed="2026-11-22")  # fmt: skip
    client.portal.call(client.app.state.context.binance.poll_once)  # type: ignore[attr-defined, union-attr]
    add_crypto_paper_trade(client)
    client.portal.call(client.app.state.context.strategy.tick)  # type: ignore[attr-defined, union-attr]
    add_ai_account(client)
    client.post("/api/v1/ingest")
    client.post("/api/v1/gateway/diagnostics")  # connects on the app's own event loop
    created = client.post(
        "/api/v1/analysis/requests",
        json={
            "instrument": "EURUSD",
            "timeframe": "M15",
            "mode": "offline_simulation",
            "agents": ["gpt", "claude"],
        },
    ).json()
    for _ in range(200):
        if client.get(f"/api/v1/analysis/requests/{created['id']}").json()["state"] == "completed":
            break
        time.sleep(0.02)
    data = capture(client)
    assert data["analysis/requests"][0]["state"] == "completed"
    assert data["broker"]["state"] == "connected"
    assert (
        data["crypto/health"]["state"] == "connected" and data["crypto/BTCUSDT/bars"]["available"]
    )
    assert data["signals"]["total"] == 3  # two cycles + the operator simulation
    check("loaded", data)
