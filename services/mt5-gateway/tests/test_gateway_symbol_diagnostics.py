"""GET /symbols/{symbol}/diagnostics: raw tick-value fields and order_calc_profit, no order."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 18, 18, tzinfo=UTC)
TOKEN = "g" * 32


@pytest.fixture
async def gold() -> tuple[httpx.AsyncClient, SimulatedTerminal, Mt5Broker]:
    sim = SimulatedTerminal(now=T0)
    # The MetaQuotes-Demo case of 2026-11-18: tick value field 0.1, contract 100, tick 0.01.
    sim.add_symbol("XAUUSD", bid=3740.08, ask=3740.23, digits=2, point=0.01,
                   trade_tick_size=0.01, trade_tick_value=0.1, trade_tick_value_profit=0.1,
                   trade_tick_value_loss=0.1, trade_contract_size=100.0, trade_calc_mode=0,
                   currency_profit="USD", currency_base="XAU")  # fmt: skip
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 11111111}
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
                               base_url="http://gw", headers={"Authorization": f"Bearer {TOKEN}"})  # fmt: skip
    return client, sim, broker


async def test_reports_fields_and_mt5_profit_without_any_order(
    gold: tuple[httpx.AsyncClient, SimulatedTerminal, Mt5Broker],
) -> None:
    client, sim, broker = gold
    response = await client.get("/symbols/XAUUSD/diagnostics")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (
        body["fields"]["trade_tick_value"] == 0.1 and body["fields"]["trade_contract_size"] == 100.0
    )
    assert body["fields"]["currency_profit"] == "USD" and body["move"] == 1.0
    rows = {(r["side"], r["volume"]): r for r in body["calc"]}
    assert set(rows) == {(s, v) for s in ("BUY", "SELL") for v in (0.01, 0.1, 1.0)}
    assert rows[("SELL", 0.01)]["profit"] == pytest.approx(-1.0)  # 1.00 against 0.01 lot x 100 oz
    assert rows[("BUY", 1.0)]["profit"] == pytest.approx(-100.0)
    assert all(r["implied_tick_value"] == pytest.approx(1.0) for r in body["calc"])
    assert sim.sent_requests == []  # order_calc_profit computes; nothing was sent
    assert "11111111" not in response.text
    await client.aclose()
    await broker.close()


async def test_needs_the_token(
    gold: tuple[httpx.AsyncClient, SimulatedTerminal, Mt5Broker],
) -> None:
    client, _, broker = gold
    assert (
        await client.get("/symbols/XAUUSD/diagnostics", headers={"Authorization": "x"})
    ).status_code == 401
    assert (await client.get("/symbols/NOPE/diagnostics")).status_code == 404
    await client.aclose()
    await broker.close()
