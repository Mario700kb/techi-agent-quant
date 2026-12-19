"""MT-3: times on both sides of a clock change, older candles for the operator's chart, and the account they came from.

The trade server's clock moves with the US dates (ICMarketsSC-Demo). 2027-03-14 is the first change after this release."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np
import pytest

from maq_brokers.gateway import HistoryUnsupported, Mt5GatewayBroker
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_core.domain import OrderRequest, OrderType, Side, Timeframe
from maq_mt5_gateway.app import create_app
from maq_mt5_gateway.cli import apply_clock, calibrate_clock
from maq_mt5_gateway.clock import ServerClock
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

from .test_gateway_rates_range import DTYPE, HEADERS, TOKEN, _server_epoch

NOW = datetime(2027, 3, 17, 12, tzinfo=UTC)  # three days after the US change: the server is at GMT+3
WINTER, SUMMER = datetime(2027, 3, 12, 15, tzinfo=UTC), datetime(2027, 3, 16, 15, tzinfo=UTC)


def terminal(server: str = "ICMarketsSC-Demo") -> SimulatedTerminal:
    sim = SimulatedTerminal(now=NOW)
    sim.add_symbol("XAUUSD", bid=1000.0, ask=1000.2, digits=2, point=0.01)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 87654361, "server": server}
    # H1 bars opening 15:00 UTC on both sides: 17:00 on the server's winter clock, 18:00 on its summer clock; and the forming one
    rows = [(_server_epoch(t), 1000.0 + n, 1001.0 + n, 999.0 + n, 1000.5 + n, 100, 20, 0) for n, t in enumerate(
        ("2027-03-11T17:00:00", "2027-03-12T17:00:00", "2027-03-16T18:00:00", "2027-03-17T15:00:00"))]  # fmt: skip
    sim.rates["XAUUSD"] = np.array(rows, dtype=DTYPE)
    return sim


async def connected(sim: SimulatedTerminal, auto: bool = True) -> tuple[Mt5Broker, ServerClock]:
    broker, clock = Mt5Broker(sim, clock=ManualClock(NOW), server_time_offset=timedelta(hours=3)), ServerClock(3.0, utc_clock=ManualClock(NOW))
    await broker.connect()
    await calibrate_clock(broker, clock, trigger="startup", auto=auto, server=sim.account["server"], now=NOW)
    return broker, clock


async def test_a_bar_keeps_its_time_across_the_clock_change() -> None:
    broker, _ = await connected(terminal())
    bars = await broker.bars("XAUUSD", Timeframe.H1, 3)
    assert [b.time for b in bars] == [WINTER - timedelta(days=1), WINTER, SUMMER]  # with one offset both winter bars moved by an hour
    await broker.close()


async def test_deals_and_positions_keep_their_time_too() -> None:
    sim = terminal()
    deal = {"order": 2, "symbol": "XAUUSD", "type": c.DEAL_TYPE_BUY, "entry": c.DEAL_ENTRY_IN, "magic": 7, "position_id": 9, "reason": 0,
            "volume": 0.1, "price": 1000.0, "profit": 0.0, "commission": 0.0, "swap": 0.0, "fee": 0.0, "comment": ""}  # fmt: skip
    sim.deals = [{**deal, "ticket": 1, "time": _server_epoch("2027-03-12T17:00:00"), "time_msc": _server_epoch("2027-03-12T17:00:00") * 1000}]
    broker, _ = await connected(sim)
    (found,) = await broker.deals(WINTER - timedelta(hours=1))
    assert found.time == WINTER
    assert await broker.deals(WINTER + timedelta(minutes=30)) == []  # the limit is compared in UTC, not by today's offset
    await broker.close()


@pytest.mark.parametrize(("server", "auto"), [("Unknown-Demo", True), ("ICMarketsSC-Demo", False)])
async def test_without_a_documented_rule_one_offset_stays(server: str, auto: bool) -> None:
    """An unknown server or an offset the operator fixed: the behaviour before, never a guess."""
    broker, clock = await connected(terminal(server), auto)
    assert clock.time_rule() is None
    bars = await broker.bars("XAUUSD", Timeframe.H1, 3)
    assert [b.time for b in bars] == [WINTER - timedelta(days=1, hours=1), WINTER - timedelta(hours=1), SUMMER]
    await broker.close()


async def test_another_login_takes_the_rule_with_it() -> None:
    sim = terminal()
    broker, clock = await connected(sim)
    await calibrate_clock(broker, clock, trigger="admin_login", auto=True, server="Unknown-Demo", now=NOW)
    assert (await broker.bars("XAUUSD", Timeframe.H1, 2))[0].time == WINTER - timedelta(hours=1)
    await broker.close()


async def gateway(sim: SimulatedTerminal) -> tuple[httpx.AsyncClient, Mt5Broker]:
    broker, clock = await connected(sim)
    app = create_app(broker, token=TOKEN, server_clock=clock)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw", headers=HEADERS), broker


async def test_older_candles_come_with_their_source_and_without_the_forming_one() -> None:
    client, broker = await gateway(terminal())

    async def page(before: datetime, count: int = 100) -> dict[str, Any]:
        answer = await client.get("/bars/XAUUSD/before", params={"timeframe": "H1", "before": before.isoformat(), "count": count})
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    body = await page(NOW + timedelta(days=1))
    assert body["format"] == "techi-gateway-bars-before/1" and body["server"] == "ICMarketsSC-Demo" and body["clock_rule"] == "gmt2_gmt3_us_dst"
    assert body["login_masked"] == "*****361" and "87654361" not in str(body) and body["account_kind"] == "demo"
    assert body["count"] == 3  # 12:00 is still forming
    assert [b["open"] for b in (await page(SUMMER))["bars"]] == [1000.0, 1001.0]  # strictly before
    assert [b["open"] for b in (await page(SUMMER, 1))["bars"]] == [1001.0]  # the nearest ones
    assert (await page(WINTER - timedelta(days=9)))["bars"] == []
    await client.aclose()
    await broker.close()


async def test_requests_for_older_candles_are_bounded_and_need_a_demo_account() -> None:
    sim = terminal()
    client, broker = await gateway(sim)
    url, good = "/bars/XAUUSD/before", {"timeframe": "H1", "before": NOW.isoformat(), "count": 10}
    for wrong in ({"count": 1001}, {"count": 0}, {"timeframe": "W1"}, {"before": "2027-03-17T12:00:00"}):
        assert (await client.get(url, params={**good, **wrong})).status_code == 422, wrong
    assert (await client.get(url, params=good, headers={"Authorization": "Bearer wrong"})).status_code == 401
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}
    assert (await client.get(url, params=good)).status_code == 423
    await client.aclose()
    await broker.close()


async def test_a_switch_of_account_during_the_read_is_refused() -> None:
    sim = terminal()
    client, broker = await gateway(sim)
    real = sim.copy_rates_from

    def switching(*args: Any) -> Any:
        sim.account = {**sim.account, "login": 11112222}
        return real(*args)

    sim.copy_rates_from = switching  # type: ignore[method-assign]
    answer = await client.get("/bars/XAUUSD/before", params={"timeframe": "H1", "before": NOW.isoformat()})
    assert answer.status_code == 409 and answer.json()["detail"]["error"] == "account_changed"
    await client.aclose()
    await broker.close()


async def test_the_client_tells_an_older_gateway_from_an_empty_history() -> None:
    client, broker = await gateway(terminal())
    new = Mt5GatewayBroker("http://gw", token=TOKEN, transport=client._transport, follow_events=False)
    await new.connect()
    body = await new.bars_before("XAUUSD", Timeframe.H1, SUMMER, 5)
    assert [b.time for b in body["bars"]] == [WINTER - timedelta(days=1), WINTER]
    old = Mt5GatewayBroker("http://gw", token=TOKEN, follow_events=False, transport=httpx.MockTransport(
        lambda _: httpx.Response(404, json={"detail": "Not Found"})))  # fmt: skip
    old._client = httpx.AsyncClient(base_url="http://gw", transport=old._transport)  # an old image answers 404 for this route
    with pytest.raises(HistoryUnsupported):
        await old.bars_before("XAUUSD", Timeframe.H1, SUMMER, 5)
    await new.close()
    await old.close()
    await client.aclose()
    await broker.close()


async def test_a_slow_history_read_never_queues_behind_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """The terminal goes on reading after the time limit; a second read in its queue would hold up ticks and account reads."""
    from maq_mt5_gateway import app as module

    monkeypatch.setattr(module, "BEFORE_TIMEOUT", 0.05)
    monkeypatch.setattr(module, "BEFORE_MIN_INTERVAL", 0.0)
    client, broker = await gateway(terminal())
    started, release = [], asyncio.Event()

    async def slow(*args: Any) -> list[Any]:
        started.append(args)
        await release.wait()
        return []

    monkeypatch.setattr(broker, "bars_before", slow)
    url, good = "/bars/XAUUSD/before", {"timeframe": "H1", "before": NOW.isoformat()}
    assert (await client.get(url, params=good)).status_code == 504
    for _ in range(3):
        answer = await client.get(url, params=good)
        assert answer.status_code == 429 and answer.headers["Retry-After"] == "2"
    assert len(started) == 1 and (await client.get("/ticks/XAUUSD")).status_code == 200
    release.set()
    await asyncio.sleep(0)
    assert (await client.get(url, params=good)).status_code == 200 and len(started) == 2
    await client.aclose()
    await broker.close()


async def test_two_requests_at_the_same_time_are_one_read(monkeypatch: pytest.MonkeyPatch) -> None:
    client, broker = await gateway(terminal())
    good = {"timeframe": "H1", "before": NOW.isoformat()}
    answers = await asyncio.gather(*(client.get("/bars/XAUUSD/before", params=good) for _ in range(3)))
    assert sorted(a.status_code for a in answers) == [200, 429, 429]
    await client.aclose()
    await broker.close()


async def test_the_request_uses_the_clock_of_the_asked_time() -> None:
    sim = terminal()
    broker, _ = await connected(sim)
    asked: list[datetime] = []
    real = sim.copy_rates_from
    sim.copy_rates_from = lambda s, t, at, n: asked.append(at) or real(s, t, at, n)  # type: ignore[method-assign,func-returns-value]
    await broker.bars_before("XAUUSD", Timeframe.H1, WINTER, 5)
    await broker.bars_before("XAUUSD", Timeframe.H1, SUMMER, 5)
    assert [a.replace(tzinfo=UTC) for a in asked] == [WINTER + timedelta(hours=2), SUMMER + timedelta(hours=3)]
    await broker.close()


@pytest.mark.parametrize("before", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:30:00Z", "1969-01-01T00:00:00Z"])
async def test_an_impossible_date_is_refused(before: str) -> None:
    client, broker = await gateway(terminal())
    assert (await client.get("/bars/XAUUSD/before", params={"timeframe": "H1", "before": before})).status_code == 422
    await client.aclose()
    await broker.close()


async def test_a_failed_detection_after_a_login_drops_the_other_servers_rule() -> None:
    """What ``app.recalibrate_session`` leaves behind, followed by the next served request (``cli.advance_clock``)."""
    broker, clock = await connected(terminal())
    clock.set_server("Unknown-Demo")
    clock.source = "auto_unverified"
    apply_clock(broker, clock)
    assert (await broker.bars("XAUUSD", Timeframe.H1, 2))[0].time == WINTER - timedelta(hours=1)  # one offset: the winter rule is gone
    await broker.close()


async def test_older_candles_are_read_at_most_once_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_mt5_gateway import app as module

    client, broker = await gateway(terminal())
    pauses: list[float] = []
    real = asyncio.sleep

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)
        await real(0)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    good = {"timeframe": "H1", "before": NOW.isoformat()}
    for _ in range(2):
        assert (await client.get("/bars/XAUUSD/before", params=good)).status_code == 200
    assert 0.5 < max(pauses) <= module.BEFORE_MIN_INTERVAL
    await client.aclose()
    await broker.close()


async def test_a_pending_order_expires_at_the_hour_it_names(simulated_broker_writes: Any) -> None:
    """Written and read back across the clock change: the server's clock at the expiry counts, not today's."""
    sim = terminal()
    sim.now = datetime(2027, 3, 12, 12, tzinfo=UTC)
    broker, clock = Mt5Broker(sim, clock=ManualClock(sim.now), server_time_offset=timedelta(hours=2)), ServerClock(2.0, utc_clock=ManualClock(sim.now))
    await broker.connect()
    await calibrate_clock(broker, clock, trigger="startup", auto=True, server="ICMarketsSC-Demo", now=sim.now)
    assert broker._to_server(SUMMER) - SUMMER == timedelta(hours=3)
    sent: list[dict[str, Any]] = []
    real = sim.order_send
    sim.order_send = lambda request: sent.append(request) or real(request)  # type: ignore[method-assign,func-returns-value]
    await broker.submit(OrderRequest(client_order_id="maq-exp", symbol="XAUUSD", side=Side.BUY, type=OrderType.LIMIT, volume=0.1, price=990.0,
                                     sl=980.0, expires_at=SUMMER))  # fmt: skip
    assert sent[0]["expiration"] == _server_epoch("2027-03-16T18:00:00")
    await broker.close()
