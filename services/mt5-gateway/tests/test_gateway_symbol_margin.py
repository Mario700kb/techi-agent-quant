"""GET /symbols/{symbol}/margin (v03.4.8): MT5's order_calc_margin, read-only, no order."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from maq_brokers.base import BrokerError
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_core.domain import Side
from maq_mt5_gateway.app import create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 25, 15, tzinfo=UTC)
TOKEN = "g" * 32


def terminal(kind: int = c.ACCOUNT_TRADE_MODE_DEMO) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("XAUUSD", bid=3999.80, ask=4000.00, digits=2, point=0.01,
                   trade_tick_size=0.01, trade_tick_value=1.0, trade_contract_size=100.0,
                   currency_profit="USD", currency_base="XAU")  # fmt: skip
    sim.account = {**sim.account, "trade_mode": kind, "login": 11111111, "leverage": 500}
    return sim


async def client_for(sim: SimulatedTerminal) -> tuple[httpx.AsyncClient, Mt5Broker]:
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
                               base_url="http://gw", headers={"Authorization": f"Bearer {TOKEN}"})  # fmt: skip
    return client, broker


async def test_reports_mt5_margin_without_any_order() -> None:
    sim = terminal()
    client, broker = await client_for(sim)
    response = await client.get("/symbols/XAUUSD/margin", params={"side": "BUY", "volume": 0.01})
    assert response.status_code == 200, response.text
    body = response.json()
    # 0.01 lot = 1 oz at the 4,000.00 ask / 1:500
    assert body == {"symbol": "XAUUSD", "side": "BUY", "volume": 0.01, "price": None,
                    "margin": pytest.approx(8.0)}  # fmt: skip
    priced = await client.get("/symbols/XAUUSD/margin",
                              params={"side": "SELL", "volume": 0.5, "price": 3000})  # fmt: skip
    assert priced.json()["margin"] == pytest.approx(0.5 * 100 * 3000 / 500)
    assert sim.sent_requests == []  # order_calc_margin only computes
    assert "11111111" not in response.text
    await client.aclose()
    await broker.close()


async def test_needs_the_token_a_demo_account_and_valid_input() -> None:
    client, broker = await client_for(terminal())
    params = {"side": "BUY", "volume": 0.01}
    assert (await client.get("/symbols/XAUUSD/margin", params=params,
                             headers={"Authorization": "x"})).status_code == 401  # fmt: skip
    assert (await client.get("/symbols/NOPE/margin", params=params)).status_code == 404
    for bad in ({"side": "BUY", "volume": 0}, {"side": "HOLD", "volume": 0.01},
                {"side": "BUY"}, {"side": "BUY", "volume": 0.01, "price": -1}):  # fmt: skip
        assert (await client.get("/symbols/XAUUSD/margin", params=bad)).status_code == 422
    await client.aclose()
    await broker.close()
    real, broker = await client_for(terminal(c.ACCOUNT_TRADE_MODE_REAL))
    assert (await real.get("/symbols/XAUUSD/margin", params=params)).status_code == 423
    await real.aclose()
    await broker.close()


async def test_a_failed_calculation_is_an_error_never_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = terminal()
    monkeypatch.setattr(sim, "order_calc_margin", lambda *args: None)
    client, broker = await client_for(sim)
    response = await client.get("/symbols/XAUUSD/margin", params={"side": "BUY", "volume": 0.01})
    assert response.status_code == 502 and "order_calc_margin failed" in response.text
    await client.aclose()
    await broker.close()


async def test_the_gateway_client_reads_it() -> None:
    sim = terminal()
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    gateway = Mt5GatewayBroker("http://gateway", token=TOKEN,
                               transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
                               follow_events=False)  # fmt: skip
    await gateway.connect()
    assert await gateway.calculate_margin("XAUUSD", Side.BUY, 0.02) == pytest.approx(16.0)
    sim.symbols.pop("XAUUSD")
    with pytest.raises(BrokerError):  # unknown symbol: an error, never a number
        await gateway.calculate_margin("XAUUSD", Side.BUY, 0.02)
    await gateway.close()
    await broker.close()


async def test_the_adapter_refuses_a_bad_volume() -> None:
    broker = Mt5Broker(terminal(), clock=ManualClock(T0))
    await broker.connect()
    with pytest.raises(ValueError, match="volume"):
        await broker.calculate_margin("XAUUSD", Side.BUY, 0.0)
    await broker.close()
