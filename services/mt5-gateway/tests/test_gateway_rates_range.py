"""Read-only historical date-range export (``GET /bars/{symbol}/range``): UTC bounds, the server's documented DST
rule per bar, bounded requests, the protected hold-out refused, DEMO only, no write path."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import numpy as np
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import RANGE_MAX_DAYS, create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 14, 12, tzinfo=UTC)
TOKEN = "g" * 32
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
DTYPE = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"),
         ("spread", "i4"), ("real_volume", "i8")]  # fmt: skip


def _server_epoch(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


def terminal(server: str = "ICMarketsSC-Demo", trade_mode: int = c.ACCOUNT_TRADE_MODE_DEMO) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("XAUUSD", bid=2650.1, ask=2650.4, digits=2, point=0.01)
    sim.account = {**sim.account, "trade_mode": trade_mode, "login": 87654321, "server": server}
    # server-clock bars: a winter week (GMT+2) and a summer week (GMT+3; US DST)
    rows = [(_server_epoch(t), 1800.0, 1801.0, 1799.0, 1800.5, 120, 23, 0) for t in (
        "2022-01-03T02:00:00", "2022-01-03T02:05:00", "2022-07-04T03:00:00", "2022-07-04T03:05:00")]
    sim.rates["XAUUSD"] = np.array(rows, dtype=DTYPE)
    return sim


@pytest.fixture
async def gw() -> AsyncIterator[tuple[httpx.AsyncClient, SimulatedTerminal]]:
    sim = terminal()
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
                               base_url="http://gw", headers=HEADERS)  # fmt: skip
    yield client, sim
    await client.aclose()
    await broker.close()


async def _get(client: httpx.AsyncClient, **params: Any) -> httpx.Response:
    return await client.get("/bars/XAUUSD/range", params={"timeframe": "M5", **params})


async def test_bars_carry_server_time_and_utc_by_the_documented_dst_rule(gw: Any) -> None:
    client, _ = gw
    winter = (await _get(client, start="2022-01-03T00:00:00Z", end="2022-01-04T00:00:00Z")).json()
    assert winter["format"] == "techi-gateway-rates-range/1" and winter["clock_rule"] == "gmt2_gmt3_us_dst"
    assert [b["time_utc"] for b in winter["bars"]] == ["2022-01-03T00:00:00+00:00", "2022-01-03T00:05:00+00:00"]
    assert winter["bars"][0]["server_time"] == "2022-01-03T02:00:00" and winter["bars"][0]["spread"] == 23
    summer = (await _get(client, start="2022-07-04T00:00:00Z", end="2022-07-05T00:00:00Z")).json()
    assert [b["time_utc"] for b in summer["bars"]] == ["2022-07-04T00:00:00+00:00", "2022-07-04T00:05:00+00:00"]
    assert summer["terminal"]["maxbars"] == 100000 and summer["server"] == "ICMarketsSC-Demo"
    # end exclusive: the second winter bar is outside [start, 00:05)
    one = (await _get(client, start="2022-01-03T00:00:00Z", end="2022-01-03T00:05:00Z")).json()
    assert one["count"] == 1
    empty = (await _get(client, start="2022-03-01T00:00:00Z", end="2022-03-02T00:00:00Z")).json()
    assert empty["count"] == 0 and empty["first_bar_utc"] is None and empty["terminal"]["maxbars"] == 100000


async def test_bounded_and_protected(gw: Any) -> None:
    client, _ = gw
    holdout = await _get(client, start="2026-08-01T00:00:00Z", end="2026-08-11T00:00:00Z")
    assert holdout.status_code == 403 and holdout.json()["detail"]["error"] == "protected_holdout"
    too_long = await _get(client, start="2022-01-01T00:00:00Z", end="2022-03-01T00:00:00Z")
    assert too_long.status_code == 422 and too_long.json()["detail"]["error"] == "range_too_long"
    assert RANGE_MAX_DAYS[c_tf("M5")] == 32
    naive = await _get(client, start="2022-01-03T00:00:00", end="2022-01-04T00:00:00")
    assert naive.status_code == 422 and naive.json()["detail"]["error"] == "utc_required"
    backwards = await _get(client, start="2022-01-04T00:00:00Z", end="2022-01-03T00:00:00Z")
    assert backwards.status_code == 422
    unauth = await httpx.AsyncClient(transport=client._transport, base_url="http://gw").get(
        "/bars/XAUUSD/range", params={"timeframe": "M5", "start": "2022-01-03T00:00:00Z", "end": "2022-01-04T00:00:00Z"})
    assert unauth.status_code == 401


def c_tf(name: str) -> Any:
    from maq_core.domain import Timeframe

    return Timeframe(name)


async def test_an_unknown_server_rule_and_a_live_account_are_refused() -> None:
    for sim, status in ((terminal(server="Other-Demo"), 409), (terminal(trade_mode=c.ACCOUNT_TRADE_MODE_REAL), 423)):
        broker = Mt5Broker(sim, clock=ManualClock(T0))
        await broker.connect()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
                                   base_url="http://gw", headers=HEADERS)  # fmt: skip
        r = await _get(client, start="2022-01-03T00:00:00Z", end="2022-01-04T00:00:00Z")
        assert r.status_code == status
        assert not sim.sent_requests  # never an order
        await client.aclose()
        await broker.close()


def test_the_route_is_a_get_and_no_write_route_was_added() -> None:
    from pathlib import Path

    from maq_mt5_gateway import app as gw_app

    source = Path(gw_app.__file__).read_text()
    block = source[source.index('@app.get("/bars/{symbol}/range"'):source.index('@app.get("/positions"')]
    assert "order_send" not in block and "login" not in block.replace("no login", "")


async def test_the_export_serves_the_research_allowlist_only(gw: Any) -> None:
    client, _ = gw
    refused = await client.get("/bars/BTCUSD/range", params={"timeframe": "H1", "start": "2022-01-03T00:00:00Z",
                                                              "end": "2022-01-04T00:00:00Z"})  # fmt: skip
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "symbol_not_allowed"
    ok = await _get(client, start="2022-01-03T00:00:00Z", end="2022-01-04T00:00:00Z")
    assert ok.status_code == 200
    # the hold-out boundary still refuses an allowed symbol
    late = await client.get("/bars/EURUSD/range", params={"timeframe": "H1", "start": "2026-08-01T00:00:00Z",
                                                           "end": "2026-08-11T00:00:00Z"})  # fmt: skip
    assert late.status_code == 403 and late.json()["detail"]["error"] == "protected_holdout"
