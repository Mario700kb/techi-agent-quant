"""GET /api/v1/market/specs/{instrument}/diagnostics against the real gateway app (no order)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from maq_api.services.market import QuoteState
from maq_api.services.mt5_accounts import GatewayAdmin
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app as create_gateway
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 18, 18, tzinfo=UTC)
TOKEN = "r" * 32


def wire(client: TestClient, tick_value: float, calc_contract: float = 100.0) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("XAUUSD", bid=3740.08, ask=3740.23, digits=2, point=0.01, trade_tick_size=0.01,
                   trade_tick_value=tick_value, trade_contract_size=100.0, currency_profit="USD",
                   currency_base="XAU", calc_profit_contract=calc_contract)  # fmt: skip
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO}
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    asyncio.run(broker.connect())
    gw = TestClient(create_gateway(broker, token=TOKEN), base_url="http://gw")

    def forward(request: httpx.Request) -> httpx.Response:
        answer = gw.request(request.method, request.url.path, headers=dict(request.headers),
                            params=dict(request.url.params))  # fmt: skip
        return httpx.Response(answer.status_code, content=answer.content,
                              headers={"content-type": "application/json"})  # fmt: skip

    context = client.app.state.context  # type: ignore[attr-defined]
    context.gateway_admin = GatewayAdmin(url="http://gw", admin_token=None, read_token=TOKEN,
                                         transport=httpx.MockTransport(forward))  # fmt: skip
    snap = context.monitor.snapshot
    snap.quotes["XAUUSD"] = QuoteState("XAUUSD", broker_symbol="XAUUSD", bid=3740.08, ask=3740.23)
    snap.account = SimpleNamespace(currency="USD")
    return sim


def test_the_wrong_field_is_identified_by_mt5s_own_calculation(client: TestClient) -> None:
    sim = wire(client, tick_value=0.1)  # the MetaQuotes-Demo gold case
    body: dict[str, Any] = client.get("/api/v1/market/specs/XAUUSD/diagnostics").json()
    assert body["tick_value_mt5_calc"] == pytest.approx(1.0)
    assert body["tick_value_contract"] == pytest.approx(1.0)
    assert body["matches"]["trade_tick_value"] is False and body["matches"]["contract"] is True
    assert "the field is wrong" in body["verdict"]
    assert sim.sent_requests == [] and "no order was sent" in body["note"]


def test_consistent_values_agree(client: TestClient) -> None:
    wire(client, tick_value=1.0)
    body = client.get("/api/v1/market/specs/XAUUSD/diagnostics").json()
    assert body["verdict"] == "all values agree"


def test_unknown_instrument(client: TestClient) -> None:
    assert client.get("/api/v1/market/specs/NOPE/diagnostics").status_code == 404
