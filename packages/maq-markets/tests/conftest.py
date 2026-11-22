from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from maq_markets.binance import BinancePublicClient
from maq_markets.binance.testing import FakeBinance

# 2026-11-22 08:00:00 UTC, a Sunday: crypto trades while FX is closed.
START = 1_795_334_400.0


class Clock:
    def __init__(self, now: float = START) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def ms(self) -> int:
        return int(self.now * 1000)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake(clock: Clock) -> FakeBinance:
    return FakeBinance(clock.ms)


@pytest.fixture
async def client(fake: FakeBinance, clock: Clock) -> AsyncIterator[BinancePublicClient]:
    c = BinancePublicClient(transport=fake.transport(), clock=clock)
    yield c
    await c.close()
