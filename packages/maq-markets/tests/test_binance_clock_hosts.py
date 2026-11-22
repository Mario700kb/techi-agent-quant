"""T-BIN-11 (clock offset, future candles) and T-BIN-12 (host and path allowlist)."""

from __future__ import annotations

import pytest

from maq_markets.binance import (
    ALLOWED_HOSTS,
    DEFAULT_HOST,
    BinancePublicClient,
    HostNotAllowed,
    InvalidCandle,
    parse_kline,
)
from maq_markets.binance.client import PATH_WEIGHTS
from maq_markets.binance.testing import FakeBinance

from .conftest import Clock


async def test_server_time_measures_the_offset(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    fake.now_ms = lambda: clock.ms() + 2500  # Binance is 2.5 s ahead of us
    await client.server_time()
    assert client.skew_ms == 2500
    assert client.server_now_ms() == clock.ms() + 2500


async def test_the_clock_offset_uses_the_shortest_round_trip(clock: Clock) -> None:
    """The first request carries the TLS handshake: a midpoint from it is ~0.4 s off."""
    import httpx

    delays = iter([1.0, 0.2])  # cold, then warm (seconds spent before Binance stamps the time)

    def handler(request: httpx.Request) -> httpx.Response:
        delay = next(delays)
        clock.now += delay  # the request travels; Binance answers at that moment (no skew)
        stamped = clock.ms()
        clock.now += 0.1  # the answer travels back
        return httpx.Response(200, json={"serverTime": stamped})

    c = BinancePublicClient(transport=httpx.MockTransport(handler), clock=clock)
    await c.server_time()
    await c.close()
    # cold sample alone: midpoint 0.55 s after sending vs stamp at 1.0 s -> +450 ms (wrong);
    # warm sample: midpoint 0.15 s vs stamp 0.2 s -> +50 ms, close to the true 0
    assert abs(c.skew_ms) <= 60


def test_a_candle_from_the_future_is_rejected() -> None:
    now = 1_795_334_400_000
    future = [
        now + 900_000 * 2,
        "1",
        "1",
        "1",
        "1",
        "1",
        now + 900_000 * 3 - 1,
        "1",
        1,
        "0",
        "0",
        "0",
    ]
    with pytest.raises(InvalidCandle, match="future"):
        parse_kline(future, "BTCUSDT", "M15", now)


@pytest.mark.parametrize("host", ["evil.example", "api.binance.com.evil", "testnet.binance.vision",
                                  "demo-api.binance.com", "fapi.binance.com"])  # fmt: skip
def test_other_hosts_are_refused_before_any_request(host: str) -> None:
    with pytest.raises(HostNotAllowed):
        BinancePublicClient(host)


async def test_paths_outside_the_allowlist_are_refused_locally(
    client: BinancePublicClient, fake: FakeBinance
) -> None:
    with pytest.raises(HostNotAllowed):
        await client._get(
            "/api/v3/account", None, __import__("maq_markets.binance").binance.Priority.RECOVERY
        )
    assert fake.requests == []


def test_the_whole_surface_is_public_market_data() -> None:
    assert DEFAULT_HOST == "data-api.binance.vision" and DEFAULT_HOST in ALLOWED_HOSTS
    assert set(PATH_WEIGHTS) == {"/api/v3/ping", "/api/v3/time", "/api/v3/exchangeInfo",
                                 "/api/v3/klines", "/api/v3/ticker/bookTicker"}  # fmt: skip
    assert all(h.endswith((".binance.com", ".binance.vision")) for h in ALLOWED_HOSTS)


async def test_every_request_is_a_get_without_credentials(
    client: BinancePublicClient, fake: FakeBinance
) -> None:
    await client.server_time()
    await client.exchange_info(["BTCUSDT", "ETHUSDT"])
    await client.klines("BTCUSDT")
    await client.book_tickers(["BTCUSDT", "ETHUSDT"])
    assert {method for method, _, _ in fake.requests} == {"GET"}
    assert all("signature" not in params and "timestamp" not in params
               for _, _, params in fake.requests)  # fmt: skip
    assert not any(name.lower().startswith("x-mbx") for name in client._http.headers)
