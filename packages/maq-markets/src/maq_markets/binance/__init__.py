"""Binance Spot public market data (Phase 3.4, BINANCE_INTEGRATION.md).

Public data only: no API key, no signed request, no order path (T-SAFE-02).
"""

from maq_markets.binance.candles import find_gaps, merge_closed
from maq_markets.binance.client import (
    ALLOWED_HOSTS,
    DEFAULT_HOST,
    BinanceBanned,
    BinanceError,
    BinanceForbidden,
    BinancePublicClient,
    BinanceRateLimited,
    BinanceUnavailable,
    BudgetDeferred,
    HostNotAllowed,
    Priority,
)
from maq_markets.binance.models import (
    TIMEFRAMES,
    BookTicker,
    Candle,
    InvalidCandle,
    SymbolRules,
    interval_ms,
    parse_kline,
)

__all__ = [
    "ALLOWED_HOSTS",
    "DEFAULT_HOST",
    "TIMEFRAMES",
    "BinanceBanned",
    "BinanceError",
    "BinanceForbidden",
    "BinancePublicClient",
    "BinanceRateLimited",
    "BinanceUnavailable",
    "BookTicker",
    "BudgetDeferred",
    "Candle",
    "HostNotAllowed",
    "InvalidCandle",
    "Priority",
    "SymbolRules",
    "find_gaps",
    "interval_ms",
    "merge_closed",
    "parse_kline",
]
