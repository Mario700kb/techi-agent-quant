"""Binance Spot public data models: candles, best bid/ask and symbol rules.

Prices and quantities are ``Decimal`` parsed from Binance's strings (never through ``float``).
Times are UTC. Contract verified against developers.binance.com on 2026-11-14 and re-checked
live from the on-prem VM on 2026-11-22 (PHASE_3_4_BINANCE_PLAN §1).

Kline array (12 fields): ``[0] open time ms, [1] open, [2] high, [3] low, [4] close,
[5] volume, [6] close time ms, [7] quote volume, [8] trades, [9] taker buy base,
[10] taker buy quote, [11] ignore``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

#: Dashboard timeframe -> (Binance interval, length in ms). All are aligned to the Unix epoch.
TIMEFRAMES: dict[str, tuple[str, int]] = {
    "M1": ("1m", 60_000),
    "M5": ("5m", 300_000),
    "M15": ("15m", 900_000),
    "M30": ("30m", 1_800_000),
    "H1": ("1h", 3_600_000),
    "H4": ("4h", 14_400_000),
    "D1": ("1d", 86_400_000),
}

#: A candle opening this far after Binance's clock is a clock problem, never data.
FUTURE_TOLERANCE_MS = 60_000
#: Binance keeps adding the last trades to a kline for a few seconds after its close (measured
#: 2026-11-22: volumes still changed 2-3 s after the close). A candle counts as closed only this
#: long after its close time.
SETTLE_MS = 10_000


class InvalidCandle(ValueError):
    """A kline row that breaks the documented shape or OHLC sanity; it is rejected, never fixed."""


def interval_ms(timeframe: str) -> int:
    try:
        return TIMEFRAMES[timeframe.upper()][1]
    except KeyError:
        raise ValueError(f"unsupported timeframe {timeframe!r}") from None


def to_utc(ms: int) -> datetime:
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)


def to_ms(when: datetime) -> int:
    delta = when.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


def _dec(value: Any, name: str) -> Decimal:
    if not isinstance(value, str):  # Binance sends prices as strings; a number means a bad row
        raise InvalidCandle(f"{name} is not a decimal string")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise InvalidCandle(f"{name} is not a decimal") from None
    if not number.is_finite():
        raise InvalidCandle(f"{name} is not finite")
    return number


@dataclass(frozen=True)
class Candle:
    symbol: str
    timeframe: str
    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    quote_volume: Decimal | None
    trades: int | None
    closed: bool
    source: str = "rest"

    def same_values(self, other: Candle) -> bool:
        """Identical market data (a repeat of the same closed candle is a no-op, not a conflict)."""
        return (self.open, self.high, self.low, self.close, self.volume) == (
            other.open, other.high, other.low, other.close, other.volume,
        )  # fmt: skip


def parse_kline(row: Any, symbol: str, timeframe: str, server_now_ms: int) -> Candle:
    """One kline row -> a validated ``Candle`` (T-BIN-01/02/03).

    ``closed`` is decided by Binance's clock: a candle whose close time is not yet past
    ``server_now_ms`` minus ``SETTLE_MS`` is the forming one, never treated as closed.
    """
    if not isinstance(row, list) or len(row) < 11:
        raise InvalidCandle("kline row does not have the documented 12 fields")
    period = interval_ms(timeframe)
    open_ms, close_ms = row[0], row[6]
    if not isinstance(open_ms, int) or not isinstance(close_ms, int):
        raise InvalidCandle("kline times are not integers (ms)")
    if open_ms % period != 0 or close_ms != open_ms + period - 1:
        raise InvalidCandle("kline is not aligned to its interval")
    if open_ms > server_now_ms + FUTURE_TOLERANCE_MS:
        raise InvalidCandle("kline opens in the future (clock skew)")
    o, h, low, c = (
        _dec(row[i], n) for i, n in ((1, "open"), (2, "high"), (3, "low"), (4, "close"))
    )
    volume = _dec(row[5], "volume")
    if min(o, h, low, c) <= 0 or volume < 0:
        raise InvalidCandle("zero or negative price, or negative volume")
    if not (low <= min(o, c) and max(o, c) <= h):
        raise InvalidCandle("OHLC out of order (low <= open, close <= high)")
    quote_volume = _dec(row[7], "quote volume") if isinstance(row[7], str) else None
    trades = row[8] if isinstance(row[8], int) and row[8] >= 0 else None
    return Candle(
        symbol=symbol.upper(), timeframe=timeframe.upper(), open_time=to_utc(open_ms),
        close_time=to_utc(close_ms), open=o, high=h, low=low, close=c, volume=volume,
        quote_volume=quote_volume, trades=trades, closed=close_ms < server_now_ms - SETTLE_MS,
    )  # fmt: skip


@dataclass(frozen=True)
class BookTicker:
    """Best bid / ask. Binance's REST bookTicker carries no event time: ``received_at`` is ours."""

    symbol: str
    bid: Decimal
    ask: Decimal
    bid_qty: Decimal
    ask_qty: Decimal
    received_at: datetime

    @classmethod
    def parse(cls, item: Any, received_at: datetime) -> BookTicker:
        if not isinstance(item, dict) or not isinstance(item.get("symbol"), str):
            raise ValueError("bookTicker item without a symbol")
        try:
            bid, ask = _dec(item.get("bidPrice"), "bid"), _dec(item.get("askPrice"), "ask")
            bid_qty, ask_qty = (
                _dec(item.get("bidQty"), "bid qty"),
                _dec(item.get("askQty"), "ask qty"),
            )
        except InvalidCandle as error:
            raise ValueError(str(error)) from None
        if bid <= 0 or ask <= 0 or ask < bid:
            raise ValueError("bookTicker prices are not a valid bid <= ask pair")
        return cls(item["symbol"].upper(), bid, ask, bid_qty, ask_qty, received_at)


#: Filters TECHI understands; any other type is kept raw and listed (never silently ignored).
KNOWN_FILTERS = frozenset(
    ("PRICE_FILTER", "LOT_SIZE", "MARKET_LOT_SIZE", "NOTIONAL", "MIN_NOTIONAL")
)


@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    status: str
    base_asset: str
    quote_asset: str
    tick_size: Decimal | None
    step_size: Decimal | None
    min_qty: Decimal | None
    min_notional: Decimal | None
    filters: dict[str, dict[str, Any]] = field(default_factory=dict)
    unknown_filters: tuple[str, ...] = ()

    @property
    def trading(self) -> bool:
        return self.status == "TRADING"

    @classmethod
    def parse(cls, item: dict[str, Any]) -> SymbolRules:
        filters = {
            str(f.get("filterType")): dict(f)
            for f in item.get("filters") or []
            if isinstance(f, dict) and f.get("filterType")
        }

        def num(kind: str, key: str) -> Decimal | None:
            raw = filters.get(kind, {}).get(key)
            try:
                return Decimal(raw) if isinstance(raw, str) else None
            except InvalidOperation:
                return None

        tick = num("PRICE_FILTER", "tickSize")
        notional = num("NOTIONAL", "minNotional") or num("MIN_NOTIONAL", "minNotional")
        return cls(
            symbol=str(item.get("symbol", "")).upper(), status=str(item.get("status", "UNKNOWN")),
            base_asset=str(item.get("baseAsset", "")), quote_asset=str(item.get("quoteAsset", "")),
            tick_size=tick if tick else None,  # a tickSize of 0 disables the check (documented)
            step_size=num("LOT_SIZE", "stepSize"), min_qty=num("LOT_SIZE", "minQty"),
            min_notional=notional, filters=filters,
            unknown_filters=tuple(sorted(k for k in filters if k not in KNOWN_FILTERS)),
        )  # fmt: skip
