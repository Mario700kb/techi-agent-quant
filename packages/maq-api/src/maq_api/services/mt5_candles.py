"""Closed MT5 candles for deterministic exploratory PAPER (2026-12-04). Opt-in: ``MAQ_API_MT5_CANDLE_RECORDING=1``.

The api already reads completed bars through the monitor's read-only broker (``GET /market/{symbol}/bars``). This
recorder stores the CLOSED ones in the existing ``market_candles`` table (engine ``mt5``, source ``rest``) so the
research worker can replay declarative strategies on them without any broker credential. It never stores the forming
bar, never writes when the account is not DEMO or the link is down, and never reaches an order path.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import MarketCandle

SYMBOLS: Final = ("XAUUSD",)
TIMEFRAMES: Final = {"M5": 5, "M15": 15}
COUNT: Final = 60


def closed(bars: Iterable[Any], minutes: int, now: datetime) -> list[Any]:
    """Only bars whose close time has passed (the forming bar is never stored)."""
    return [b for b in bars if b.time + timedelta(minutes=minutes) <= now]


def store(session: Session, symbol: str, timeframe: str, bars: Sequence[Any], minutes: int) -> int:
    """Insert the bars not yet stored (idempotent on engine, symbol, timeframe, open time)."""
    if not bars:
        return 0
    times = [b.time for b in bars]
    have = set(session.scalars(select(MarketCandle.open_time).where(
        MarketCandle.engine == "mt5", MarketCandle.symbol == symbol, MarketCandle.timeframe == timeframe,
        MarketCandle.open_time.in_(times))))  # fmt: skip
    have = {t if t.tzinfo else t.replace(tzinfo=UTC) for t in have}
    n = 0
    for b in bars:
        if b.time in have:
            continue
        session.add(MarketCandle(engine="mt5", symbol=symbol, timeframe=timeframe, open_time=b.time,
                                 close_time=b.time + timedelta(minutes=minutes), open=Decimal(str(b.open)),
                                 high=Decimal(str(b.high)), low=Decimal(str(b.low)), close=Decimal(str(b.close)),
                                 volume=Decimal(str(b.tick_volume)), quote_volume=None, trades=None, source="rest"))  # fmt: skip
        n += 1
    session.flush()
    return n


async def record_once(context: Any) -> int:
    """One pass on the api's event loop (the broker is async): DEMO account, live link, closed bars only; the
    database writes run in a worker thread (no DB access on the event loop)."""
    from maq_core.domain import Timeframe

    monitor = context.monitor
    snap = monitor.snapshot
    broker = getattr(monitor, "_broker", None)
    if broker is None or snap.account is None or snap.account.kind.value != "demo":
        return 0
    stored = 0
    for symbol in SYMBOLS:
        quote = snap.quotes.get(symbol)
        if quote is None or not quote.broker_symbol:
            continue
        for timeframe, minutes in TIMEFRAMES.items():
            bars = await broker.bars(quote.broker_symbol, Timeframe(timeframe), COUNT)
            done = closed(bars, minutes, datetime.now(UTC))

            def write(
                rows: list[Any] = done, tf: str = timeframe, m: int = minutes, s: str = symbol
            ) -> int:
                with context.database.session() as session:
                    return store(session, s, tf, rows, m)

            stored += await asyncio.to_thread(write)
    return stored


async def run_forever(context: Any, seconds: int = 60) -> None:
    import logging

    log = logging.getLogger(__name__)
    while True:
        try:
            await record_once(context)
        except Exception:  # a failed pass is logged; the next one retries
            log.exception("mt5 candle recording failed")
        await asyncio.sleep(seconds)
