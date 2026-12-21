"""Completed XAUUSD M1 and M5 bars for the local scalping engine, through the read-only DEMO reader of its own terminal.

Only while the engine runs: one M1 read per closed minute and one M5 read per closed five minutes. While a closed bar is not
there yet, the read is repeated every 4 seconds. The engine itself holds no broker; it receives finished bars.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from maq_api.scalping.config import INSTRUMENT
from maq_api.scalping.engine import Bars
from maq_api.services.mt5_candles import closed

log = logging.getLogger(__name__)
COUNT: Final = 120
RETRY: Final = timedelta(seconds=4)


def due(last: datetime | None, minutes: int, now: datetime) -> bool:
    """Whether a bar newer than ``last`` (its open time) has closed."""
    return last is None or now >= last + timedelta(minutes=2 * minutes)


class BarReader:
    def __init__(self, ctx: Any, engine: Any | None = None) -> None:
        self.ctx, self.engine = ctx, engine  # ``engine``: another engine than the official one (the shadow of protocol 4)
        self._tried: datetime | None = None

    async def tick(self, now: datetime | None = None) -> bool:
        from maq_core.domain import Timeframe

        engine, now = self.engine or self.ctx.scalping, now or datetime.now(UTC)
        monitor = engine.monitor  # the experiment's own terminal
        if not engine.running or monitor is None:
            engine.bars = None
            return False
        server, source = engine.server(), engine.source()
        kept = engine.bars if engine.bars is not None and engine.bars.source == source else None
        need_m1 = kept is None or due(kept.m1[-1].time if kept.m1 else None, 1, now)
        need_m5 = kept is None or due(kept.m5[-1].time if kept.m5 else None, 5, now)
        if not (need_m1 or need_m5) or (self._tried is not None and now - self._tried < RETRY):
            return False
        snapshot, broker = monitor.snapshot, getattr(monitor, "_broker", None)
        quote = snapshot.quotes.get(INSTRUMENT)
        if (broker is None or snapshot.account is None or snapshot.account.kind.value != "demo" or quote is None
                or not quote.broker_symbol or not monitor.verdict(INSTRUMENT, now=now).current):  # fmt: skip
            return False
        self._tried = now
        m1 = closed(await broker.bars(quote.broker_symbol, Timeframe("M1"), COUNT), 1, now) if need_m1 else kept.m1  # type: ignore[union-attr]
        m5 = closed(await broker.bars(quote.broker_symbol, Timeframe("M5"), COUNT), 5, now) if need_m5 else kept.m5  # type: ignore[union-attr]
        if engine.source() != source:  # the account or the terminal changed while reading
            return False
        engine.bars = Bars(tuple(m1), tuple(m5), server, source)
        return True


async def run_forever(ctx: Any, seconds: float = 1.0, engine: Any | None = None) -> None:
    import asyncio

    reader = BarReader(ctx, engine)
    while True:
        try:
            await reader.tick()
        except Exception:  # no bars means no new signal; open positions do not need bars
            log.warning("scalping PAPER: the bars could not be read", exc_info=True)
        await asyncio.sleep(seconds)
