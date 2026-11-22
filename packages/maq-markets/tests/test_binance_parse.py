"""T-BIN-01 / T-BIN-02: kline parsing and rejection."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from maq_markets.binance import InvalidCandle, SymbolRules, parse_kline
from maq_markets.binance.models import BookTicker

# A real BTCUSDT M15 row, read from data-api.binance.vision on 2026-11-22 (public data).
REAL_ROW = [1795303800000, "60240.01000000", "60299.21000000", "60211.62000000",
            "60232.83000000", "152.24165000", 1795304699999, "9173151.74148510", 9668,
            "67.46571000", "4064900.68023770", "0"]  # fmt: skip
LATER = 1795306277718  # Binance serverTime of the same test


def test_a_real_row_parses_to_decimals_in_utc() -> None:
    candle = parse_kline(REAL_ROW, "btcusdt", "M15", LATER)
    assert candle.symbol == "BTCUSDT" and candle.timeframe == "M15"
    assert candle.open_time == datetime(2026, 11, 21, 23, 30, tzinfo=UTC)
    assert candle.close_time.microsecond == 999000
    assert candle.open == Decimal("60240.01") and isinstance(candle.close, Decimal)
    assert candle.quote_volume == Decimal("9173151.74148510") and candle.trades == 9668
    assert candle.closed


def _row(**changes: object) -> list[object]:
    row = list(REAL_ROW)
    index = {"open_ms": 0, "open": 1, "high": 2, "low": 3, "close": 4, "volume": 5, "close_ms": 6}
    for key, value in changes.items():
        row[index[key]] = value
    return row


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"open_ms": 1795303800001}, "aligned"),
        ({"close_ms": 1795304700000}, "aligned"),
        ({"high": "60000.00"}, "OHLC"),
        ({"low": "60300.00"}, "OHLC"),
        ({"open": "0"}, "negative"),
        ({"volume": "-1"}, "negative"),
        ({"close": 60232.83}, "decimal string"),  # a float instead of Binance's string
        ({"close": "NaN"}, "finite"),
    ],
)  # fmt: skip
def test_broken_rows_are_rejected_never_repaired(changes: dict[str, object], why: str) -> None:
    with pytest.raises(InvalidCandle, match=why):
        parse_kline(_row(**changes), "BTCUSDT", "M15", LATER)


def test_short_rows_and_unknown_timeframes_are_refused() -> None:
    with pytest.raises(InvalidCandle):
        parse_kline(REAL_ROW[:6], "BTCUSDT", "M15", LATER)
    with pytest.raises(ValueError, match="unsupported"):
        parse_kline(REAL_ROW, "BTCUSDT", "M2", LATER)


def test_symbol_rules_keep_unknown_filters_visible() -> None:
    rules = SymbolRules.parse({
        "symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC", "quoteAsset": "USDT",
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
            {"filterType": "LOT_SIZE", "minQty": "0.00001000", "stepSize": "0.00001000"},
            {"filterType": "NOTIONAL", "minNotional": "5.00000000"},
            {"filterType": "MAX_NUM_ORDER_AMENDS", "maxNumOrderAmends": 10},
        ],
    })  # fmt: skip
    assert rules.trading and rules.tick_size == Decimal("0.01")
    assert rules.min_notional == Decimal("5") and rules.step_size == Decimal("0.00001")
    assert rules.unknown_filters == ("MAX_NUM_ORDER_AMENDS",)
    halted = SymbolRules.parse({"symbol": "ETHUSDT", "status": "HALT", "filters": []})
    assert not halted.trading and halted.tick_size is None


def test_book_ticker_rejects_crossed_or_missing_prices() -> None:
    now = datetime.now(UTC)
    ok = BookTicker.parse({"symbol": "BTCUSDT", "bidPrice": "60306.42", "bidQty": "0.7",
                           "askPrice": "60306.43", "askQty": "4.0"}, now)  # fmt: skip
    assert ok.ask - ok.bid == Decimal("0.01")
    with pytest.raises(ValueError):
        BookTicker.parse({"symbol": "BTCUSDT", "bidPrice": "2", "bidQty": "1",
                          "askPrice": "1", "askQty": "1"}, now)  # fmt: skip
    with pytest.raises(ValueError):
        BookTicker.parse({"symbol": "BTCUSDT", "bidPrice": "1"}, now)
