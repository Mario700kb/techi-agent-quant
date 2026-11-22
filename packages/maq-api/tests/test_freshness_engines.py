"""T-FRESH-02..06: freshness by engine (ADR-0013 amendment, Phase 3.4 decision B-4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maq_api.services.freshness import (
    AssetClass,
    Freshness,
    asset_class,
    classify,
    market_session,
    threshold_for,
)

SATURDAY = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)  # FX closed, crypto open
WEDNESDAY = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


def test_t_fresh_02_a_200_with_old_data_is_stale_not_fresh() -> None:
    v = classify("BTCUSDT", WEDNESDAY - timedelta(minutes=30), now=WEDNESDAY,
                 threshold_seconds=300, engine="binance_spot", exchange_status="TRADING")  # fmt: skip
    assert v.state is Freshness.STALE and v.reason == "too_old"


def test_t_fresh_03_a_symbol_that_is_not_trading_is_market_closed_halted() -> None:
    v = classify("ETHUSDT", SATURDAY - timedelta(seconds=2), now=SATURDAY, threshold_seconds=300,
                 engine="binance_spot", exchange_status="HALT")  # fmt: skip
    assert v.state is Freshness.MARKET_CLOSED and v.reason == "halted"
    assert not v.current and "HALT" in v.detail
    unknown = classify("ETHUSDT", SATURDAY, now=SATURDAY, threshold_seconds=300,
                       engine="binance_spot")  # rules not read yet: never fresh  # fmt: skip
    assert unknown.state is Freshness.MARKET_CLOSED


def test_t_fresh_04_crypto_on_binance_is_fresh_at_the_weekend() -> None:
    v = classify("BTCUSDT", SATURDAY - timedelta(seconds=3), now=SATURDAY, threshold_seconds=300,
                 engine="binance_spot", exchange_status="TRADING")  # fmt: skip
    assert v.current and v.session.state == "always_open"
    fx = classify("EURUSD", SATURDAY - timedelta(hours=14), now=SATURDAY, threshold_seconds=120)
    assert fx.state is Freshness.MARKET_CLOSED and fx.reason == "weekend"


@pytest.mark.parametrize("symbol", ["BTC", "ETH", "BTCUSD", "ETHE", "GBTC", "ETHA"])
def test_t_fresh_05_mt5_btc_and_eth_names_are_not_crypto(symbol: str) -> None:
    assert asset_class(symbol) is not AssetClass.CRYPTO
    assert market_session(symbol, SATURDAY).state == "unknown"
    old = classify(symbol, SATURDAY - timedelta(hours=1), now=SATURDAY, threshold_seconds=120)
    assert old.state is Freshness.STALE  # no 24/7 promise, no weekend excuse either


def test_t_fresh_06_always_open_only_for_binance_trading() -> None:
    for symbol in ("BTCUSD", "XAUUSD", "EURUSD", "US500"):
        assert market_session(symbol, SATURDAY).state != "always_open"
    assert market_session("BTCUSDT", SATURDAY, engine="binance_spot",
                          exchange_status="BREAK").state == "closed"  # fmt: skip
    assert asset_class("BTCUSDT", "binance_spot") is AssetClass.CRYPTO
    assert threshold_for("BTCUSDT", 120, engine="binance_spot") == 300
    with pytest.raises(ValueError):
        asset_class("BTCUSDT", "kraken")
