"""The MT5 link as the dashboard sees it: connected, stale, disconnected, wrong token, REAL."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from maq_api.services.freshness import market_session
from maq_api.services.market import MarketMonitor
from maq_brokers.base import BrokerConnectionError
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal


def terminal(now: datetime | None = None, **account: Any) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=now or datetime.now(UTC).replace(microsecond=0))
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    sim.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    sim.account = {**sim.account, **account}
    return sim


def poll(client: TestClient) -> None:
    monitor: MarketMonitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    asyncio.run(monitor.poll_once())


class TestConnectedDemo:
    @pytest.fixture
    def connected(
        self, make_client: Callable[..., TestClient]
    ) -> tuple[TestClient, SimulatedTerminal]:
        sim = terminal()
        sim.positions.append(
            {"ticket": 7, "identifier": 7, "symbol": "EURUSD", "type": 0, "volume": 0.1,
             "price_open": 1.084, "price_current": 1.085, "sl": 1.082, "tp": 1.09, "profit": 10.0,
             "swap": 0.0, "magic": 20250121, "comment": "", "time": int(sim.now.timestamp()),
             "time_msc": int(sim.now.timestamp() * 1000)}
        )  # fmt: skip
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
        poll(client)
        return client, sim

    def test_account_is_demo_and_masked(
        self, connected: tuple[TestClient, SimulatedTerminal]
    ) -> None:
        client, _ = connected
        broker = client.get("/api/v1/broker").json()
        assert broker["state"] == "connected" and broker["execution"] == "DISABLED"
        account = broker["account"]
        assert account["kind"] == "demo" and account["origin"] == "demo"
        assert account["balance"] == 10_000.0
        assert account["login_masked"] == "*001"
        # the whole number: the microseconds of a time may hold the same digits (…09.950010Z)
        assert re.search(r"(?<![\d.])5001(?!\d)", str(broker)) is None

    def test_fresh_quotes(self, connected: tuple[TestClient, SimulatedTerminal]) -> None:
        client, _ = connected
        quotes = {q["instrument"]: q for q in client.get("/api/v1/market").json()["instruments"]}
        assert quotes["EURUSD"]["freshness"] == "fresh" and quotes["EURUSD"]["origin"] == "demo"
        assert quotes["EURUSD"]["spread"] == pytest.approx(0.00012)
        assert quotes["XAUUSD"]["bid"] == 2650.10
        assert quotes["GBPUSD"]["freshness"] == "unavailable"  # not offered by this terminal
        history = client.get("/api/v1/market/EURUSD/history").json()
        assert len(history) == 1 and history[0]["data_origin"] == "demo"

    def test_positions_and_exposure(self, connected: tuple[TestClient, SimulatedTerminal]) -> None:
        client, _ = connected
        positions = client.get("/api/v1/trading/positions").json()
        assert positions["available"] and positions["origin"] == "demo"
        assert [p["position_id"] for p in positions["items"]] == ["7"]
        exposure = client.get("/api/v1/risk").json()["exposure"]
        assert exposure["available"] and exposure["net_lots_by_symbol"] == {"EURUSD": 0.1}

    def test_link_changes_are_recorded_once(
        self, connected: tuple[TestClient, SimulatedTerminal]
    ) -> None:
        client, _ = connected
        poll(client)
        codes = [
            e["code"] for e in client.get("/api/v1/events", params={"category": "broker"}).json()
        ]
        assert codes.count("broker_connected") == 1

    def test_the_monitor_has_no_write_methods(
        self, connected: tuple[TestClient, SimulatedTerminal]
    ) -> None:
        client, sim = connected
        monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
        broker = monitor._broker
        for name in ("submit", "close_position", "modify_position", "cancel"):
            assert not hasattr(broker, name)
        assert sim.sent_requests == []


def test_old_quotes_are_stale(make_client: Callable[..., TestClient]) -> None:
    sim = terminal(now=datetime.now(UTC).replace(microsecond=0) - timedelta(hours=3))
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
    poll(client)
    market = client.get("/api/v1/market").json()
    quotes = {q["instrument"]: q for q in market["instruments"]}
    # Never "fresh". On a weekend the calendar explains the age (market closed); on a weekday the
    # quote is stale and so is the link (deterministic cases: tests/test_phase25_freshness.py).
    closed = market_session("EURUSD", datetime.now(UTC)).state == "closed"
    assert quotes["EURUSD"]["freshness"] == ("market_closed" if closed else "stale")
    assert quotes["EURUSD"]["age_seconds"] > 3 * 3600 - 60
    assert market["broker_state"] == ("connected" if closed else "stale")


def test_disconnected_broker(make_client: Callable[..., TestClient]) -> None:
    class Down:
        name = "down"

        async def connect(self) -> None:
            raise BrokerConnectionError("gateway unreachable")

        async def close(self) -> None:
            pass

    client = make_client(broker_factory=Down)
    poll(client)
    broker = client.get("/api/v1/broker").json()
    assert broker["state"] == "disconnected" and broker["account"] is None
    assert "unreachable" in broker["detail"]
    assert client.get("/api/v1/trading/positions").json()["available"] is False
    assert client.get("/api/v1/trading/deals").json()["available"] is False
    assert all(
        q["freshness"] == "unavailable" for q in client.get("/api/v1/market").json()["instruments"]
    )
    health = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    assert health["mt5_gateway"]["state"] == "disconnected"
    assert client.get("/api/v1/overview").status_code == 200


def test_quotes_kept_from_before_a_disconnect_are_stale(
    make_client: Callable[..., TestClient],
) -> None:
    sim = terminal()
    state = {"up": True}

    def factory() -> Mt5Broker:
        if not state["up"]:
            raise BrokerConnectionError("lost")
        return Mt5Broker(sim, clock=ManualClock(sim.now))

    client = make_client(broker_factory=factory)
    poll(client)
    monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    asyncio.run(monitor.close())
    state["up"] = False
    poll(client)
    quotes = {q["instrument"]: q for q in client.get("/api/v1/market").json()["instruments"]}
    assert quotes["EURUSD"]["bid"] == 1.085 and quotes["EURUSD"]["freshness"] == "stale"


@pytest.mark.parametrize("mode", [c.ACCOUNT_TRADE_MODE_REAL, c.ACCOUNT_TRADE_MODE_CONTEST])
def test_a_non_demo_account_is_rejected_and_nothing_is_kept(
    make_client: Callable[..., TestClient], mode: int
) -> None:
    # Distinctive account values: a substring search for the default 10000 balance also matched
    # unrelated floats such as a health-check latency of 0.47669100000291564 (flaky in CI).
    leaked = {"login": 97_315_011, "balance": 73_159.27, "equity": 73_159.27,
              "margin_free": 73_159.27}  # fmt: skip
    sim = terminal(trade_mode=mode, **leaked)
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
    poll(client)
    broker = client.get("/api/v1/broker").json()
    assert broker["state"] == "rejected" and broker["account"] is None
    assert broker["rejected_account_kind"] in ("real", "contest")
    assert client.get("/api/v1/trading/positions").json()["available"] is False
    assert all(q["bid"] is None for q in client.get("/api/v1/market").json()["instruments"])
    events = client.get("/api/v1/events", params={"category": "safety"}).json()
    assert [e["code"] for e in events] == ["non_demo_account_rejected"]
    assert events[0]["severity"] == "critical"
    # Nothing of the rejected account reaches the overview: no number equals one of its values
    # and no string contains one (with or without thousands separators).
    secrets = set(leaked.values())
    texts = {f"{v}" for v in secrets} | {f"{v:,}" for v in secrets} | {"73159.3", "73,159.3"}
    for value in scalars(client.get("/api/v1/overview").json()):
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int | float):
            assert value not in secrets, value
        else:
            assert not any(t in str(value) for t in texts), value


def scalars(node: Any) -> list[Any]:
    """Every leaf value of a JSON document."""
    if isinstance(node, dict):
        return [leaf for item in node.values() for leaf in scalars(item)]
    if isinstance(node, list):
        return [leaf for item in node for leaf in scalars(item)]
    return [node]


def test_gateway_over_http_unreachable(make_client: Callable[..., TestClient]) -> None:
    client = make_client(gateway_url="http://127.0.0.1:9", gateway_token="t" * 32)
    poll(client)
    broker = client.get("/api/v1/broker").json()
    assert broker["configured"] is True and broker["state"] == "disconnected"


def test_gateway_with_a_wrong_token_is_an_error(make_client: Callable[..., TestClient]) -> None:
    from maq_brokers.gateway import Mt5GatewayBroker

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "missing or wrong bearer token"})

    client = make_client(
        broker_factory=lambda: Mt5GatewayBroker(
            "http://gw", token="x" * 32, transport=httpx.MockTransport(refuse), follow_events=False
        )
    )
    poll(client)
    assert client.get("/api/v1/broker").json()["state"] == "error"
