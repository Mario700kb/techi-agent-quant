"""T-BIN-03 closed vs forming, T-BIN-04 duplicates, T-BIN-05 gaps, T-BIN-10 REST recovery."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from maq_markets.binance import BinancePublicClient, find_gaps, merge_closed
from maq_markets.binance.candles import last_closed_open
from maq_markets.binance.models import to_utc
from maq_markets.binance.testing import FakeBinance

from .conftest import Clock

M15 = 900_000


async def test_the_forming_candle_is_never_closed(
    client: BinancePublicClient, clock: Clock
) -> None:
    clock.now += 7 * 60  # 08:07: the 08:00 candle is still forming
    candles, invalid = await client.klines("BTCUSDT", "M15", limit=5)
    assert invalid == 0 and len(candles) == 5
    assert [c.closed for c in candles] == [True, True, True, True, False]
    merged = merge_closed({}, candles)
    assert merged.forming is candles[-1] and len(merged.inserted) == 4
    assert all(c.closed for c in merged.inserted)


async def test_a_candle_closes_on_binances_clock_not_ours(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    # 08:15:09.5 on our clock; Binance is one second ahead (08:15:10.5). With the 10 s settle
    # margin the 08:00 candle is closed on Binance's clock (close 08:14:59.999 + 10 s) not on ours.
    clock.now += 15 * 60 + 9.5
    fake.now_ms = lambda: clock.ms() + 1000
    client.skew_ms = 1000
    candles, _ = await client.klines("BTCUSDT", "M15", limit=2)
    assert candles[-1].open_time == to_utc(int((clock.now + 1) * 1000) // M15 * M15)  # 08:15
    assert not candles[-1].closed
    assert candles[-2].closed
    client.skew_ms = 0
    candles, _ = await client.klines("BTCUSDT", "M15", limit=2)
    assert not candles[-2].closed  # on our own clock it is still settling


async def test_a_just_closed_candle_settles_for_ten_seconds(
    client: BinancePublicClient, clock: Clock
) -> None:
    """2026-11-22: Binance still changed volumes 2-3 s after the close; storing them that early
    left 8 slightly wrong candles."""
    clock.now += 3  # 08:00:03: the 07:45 candle closed 3 s ago
    candles, _ = await client.klines("BTCUSDT", "M15", limit=3)
    just = [c for c in candles if c.close_time.timestamp() < clock.now]
    assert just and not just[-1].closed  # closed 3 s ago: not yet
    clock.now += 8
    candles, _ = await client.klines("BTCUSDT", "M15", limit=3)
    assert next(c for c in candles if c.open_time == just[-1].open_time).closed


def test_repeats_are_noops_and_conflicting_repeats_keep_the_first() -> None:
    from maq_markets.binance.models import Candle

    t = to_utc(1_795_334_400_000)
    first = Candle("BTCUSDT", "M15", t, t + timedelta(milliseconds=M15 - 1), Decimal(1), Decimal(2),
                   Decimal("0.5"), Decimal("1.5"), Decimal(10), None, None, True)  # fmt: skip
    same = replace(first, source="ws")
    other = replace(first, close=Decimal("1.6"))
    merged = merge_closed({t: first}, [same, other])
    assert merged.inserted == [] and merged.duplicates == 1 and merged.conflicts == [other]


async def test_gaps_are_found_and_rest_recovery_fills_exactly_the_missing_range(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    btc = fake.symbols["BTCUSDT"]
    now_open = clock.ms() // M15 * M15
    lost = {now_open - 5 * M15, now_open - 4 * M15}
    btc.missing_opens |= lost
    candles, _ = await client.klines("BTCUSDT", "M15", limit=10)
    closed = [c.open_time for c in candles if c.closed]
    gaps = find_gaps(closed, "M15")
    assert gaps == [(to_utc(min(lost)), to_utc(max(lost)))]
    btc.missing_opens.clear()  # Binance has the candles again: backfill only that range
    start, end = gaps[0]
    backfill, _ = await client.klines("BTCUSDT", "M15", start=start, end=end, limit=1000)
    assert [c.open_time for c in backfill] == [to_utc(t) for t in sorted(lost)]
    params = fake.requests[-1][2]
    assert params["startTime"] == str(min(lost)) and params["endTime"] == str(max(lost))
    assert find_gaps(closed + [c.open_time for c in backfill], "M15") == []


async def test_malformed_rows_are_counted_and_dropped(
    client: BinancePublicClient, fake: FakeBinance, clock: Clock
) -> None:
    fake.symbols["ETHUSDT"].malformed_opens.add(clock.ms() // M15 * M15 - 2 * M15)
    candles, invalid = await client.klines("ETHUSDT", "M15", limit=6)
    assert invalid == 1 and len(candles) == 5


def test_last_closed_open() -> None:
    assert last_closed_open(1_795_334_400_000 + 7 * 60_000, "M15") == 1_795_334_400_000 - M15
