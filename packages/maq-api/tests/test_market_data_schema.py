"""WP3: migration 0007 (market data) and `maq-api db downgrade --to` (PHASE_3_4_BINANCE_PLAN §4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from maq_api.db.models import MarketCandle, MarketInstrument, ProviderStatus, SignalPaperTrade
from maq_api.db.session import Database

T0 = datetime(2026, 11, 22, 8, 0, tzinfo=UTC)


def _candle(**changes: Any) -> MarketCandle:
    values: dict[str, Any] = {
        "engine": "binance_spot", "symbol": "BTCUSDT", "timeframe": "M15", "open_time": T0,
        "close_time": T0 + timedelta(minutes=15) - timedelta(milliseconds=1),
        "open": Decimal("60240.01"), "high": Decimal("60299.21"), "low": Decimal("60211.62"),
        "close": Decimal("60232.83"), "volume": Decimal("152.24165"), "source": "rest",
    }  # fmt: skip
    values.update(changes)
    return MarketCandle(**values)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(f"sqlite:///{tmp_path / 'market.db'}")
    database.upgrade()
    yield database
    database.dispose()


def test_closed_candles_keep_exact_decimals_and_are_unique(db: Database) -> None:
    with db.session() as session:
        session.add(_candle())
    with db.session() as session:
        stored = session.scalars(select(MarketCandle)).one()
        assert stored.open == Decimal("60240.01") and stored.open_time == T0
    with pytest.raises(IntegrityError), db.session() as session:
        session.add(_candle(close=Decimal("1")))  # same key: the first candle stays


def test_constraints_refuse_unknown_engines_and_broken_ohlc(db: Database) -> None:
    with pytest.raises(IntegrityError), db.session() as session:
        session.add(_candle(engine="kraken", open_time=T0 + timedelta(minutes=15)))
    with pytest.raises(IntegrityError), db.session() as session:
        session.add(_candle(low=Decimal("70000"), open_time=T0 + timedelta(minutes=30)))


def test_instruments_and_provider_status(db: Database) -> None:
    with db.session() as session:
        session.add(MarketInstrument(id="binance_spot:BTCUSDT", engine="binance_spot",
                                     symbol="BTCUSDT", asset_class="crypto", base_asset="BTC",
                                     quote_asset="USDT", status="TRADING",
                                     filters={"PRICE_FILTER": {"tickSize": "0.01"}},
                                     metadata_fetched_at=T0))  # fmt: skip
        session.add(ProviderStatus(engine="binance_spot", component="rest", state="connected",
                                   detail="ok", latency_ms=350.0))  # fmt: skip
    with db.session() as session:
        assert session.get(MarketInstrument, "binance_spot:BTCUSDT").status == "TRADING"
        assert session.scalars(select(ProviderStatus.state)).all() == ["connected"]


def test_downgrade_to_0006_drops_only_the_market_tables(db: Database) -> None:
    with db.session() as session:
        session.add(_candle())
    assert db.current_revision() == "0027_account_type_ea_magic"
    db.downgrade("0006")
    assert db.current_revision() == "0006"
    tables = set(inspect(db.engine).get_table_names())
    assert not {"instruments", "market_candles", "provider_status"} & tables
    assert SignalPaperTrade.__tablename__ in tables  # PAPER trades are untouched
    db.upgrade()
    assert db.current_revision() == "0027_account_type_ea_magic"


def test_downgrade_refuses_unknown_or_newer_revisions(db: Database) -> None:
    with pytest.raises(ValueError, match="unknown"):
        db.downgrade("9999")
    db.downgrade("0006")
    with pytest.raises(ValueError, match="newer"):
        db.downgrade("0010")


def test_cli_db_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    from maq_api.cli import main

    monkeypatch.setenv("MAQ_API_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    assert main(["db", "upgrade"]) == 0
    capsys.readouterr()
    assert main(["db", "downgrade"]) == 2  # --to is required
    assert main(["db", "downgrade", "--to", "0006"]) == 0
    assert "revision: 0006 (was 0027_account_type_ea_magic)" in capsys.readouterr().out
    assert main(["db", "downgrade", "--to", "0010"]) == 2  # never "downgrade" forwards
