"""T-BIN-06 (429 / 418 / 403 / 5xx) and T-BIN-07 (used-weight budget)."""

from __future__ import annotations

import pytest

from maq_markets.binance import (
    BinanceBanned,
    BinanceForbidden,
    BinancePublicClient,
    BinanceRateLimited,
    BinanceUnavailable,
    BudgetDeferred,
)
from maq_markets.binance.testing import FakeBinance

from .conftest import Clock


async def test_429_waits_at_least_sixty_seconds_and_never_retries_at_once(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    fake.force(429)  # no Retry-After header: 60 s minimum
    with pytest.raises(BinanceRateLimited) as caught:
        await client.ping()
    assert caught.value.until == clock.now + 60 and client.budget_state() == "rate_limited"
    sent = len(fake.requests)
    with pytest.raises(BinanceRateLimited):
        await client.book_tickers(["BTCUSDT"])
    assert len(fake.requests) == sent  # refused locally: Binance saw nothing
    clock.now += 61
    await client.ping()
    assert client.budget_state() == "ok"


async def test_429_honours_a_longer_retry_after(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    fake.force(429, retry_after=300)
    with pytest.raises(BinanceRateLimited) as caught:
        await client.ping()
    assert caught.value.until == clock.now + 300


async def test_418_is_a_ban_until_retry_after(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    fake.force(418, retry_after=7200)
    with pytest.raises(BinanceBanned):
        await client.ping()
    assert client.banned and client.budget_state() == "banned"
    clock.now += 3600
    with pytest.raises(BinanceBanned):
        await client.server_time()
    clock.now += 3601
    await client.ping()
    assert not client.banned


async def test_403_and_5xx_and_timeouts_are_reported_not_looped(
    client: BinancePublicClient, fake: FakeBinance
) -> None:
    fake.force(403)
    with pytest.raises(BinanceForbidden):
        await client.ping()
    fake.force(503)
    with pytest.raises(BinanceUnavailable):
        await client.ping()
    fake.force_timeout()
    with pytest.raises(BinanceUnavailable, match="timeout"):
        await client.ping()
    assert len(fake.requests) == 3  # one request each, no hidden retries


async def test_the_budget_defers_optional_then_live_calls(
    client: BinancePublicClient, fake: FakeBinance
) -> None:
    await client.exchange_info(["BTCUSDT"])  # learns the real limit (6000)
    assert client.weight_limit == 6000
    fake.extra_weight = 1300  # another program on this IP used 21 %
    await client.book_tickers(["BTCUSDT"])  # live calls still run below 50 %
    with pytest.raises(BudgetDeferred, match="optional"):
        await client.exchange_info(["BTCUSDT"])
    fake.extra_weight = 3100  # above 50 %: only recovery calls
    await client.book_tickers(["BTCUSDT"])  # this answer reports the new usage
    assert client.budget_state() == "recovery_only"
    with pytest.raises(BudgetDeferred, match="live"):
        await client.book_tickers(["BTCUSDT"])
    await client.klines("BTCUSDT", "M15", limit=3)  # recovery (backfill) still allowed
    fake.extra_weight = 5600
    await client.ping()
    with pytest.raises(BudgetDeferred):
        await client.ping()  # above 90 % nothing is sent


async def test_the_used_weight_resets_with_binances_minute(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    await client.exchange_info(["BTCUSDT"])
    fake.extra_weight = 3500
    await client.ping()
    assert client.budget_state() == "recovery_only"
    clock.now += 60
    assert client.budget_state() == "ok"
