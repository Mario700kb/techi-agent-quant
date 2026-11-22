"""market_data: Binance Spot public market data (Phase 3.4)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-22

Three tables for the Binance public market-data feed (PHASE_3_4_BINANCE_PLAN WP3):
``instruments`` (exchange rules per symbol), ``market_candles`` (closed, validated candles
only) and ``provider_status`` (state changes of the feed). Public prices only: no account,
no balance, no order. ``engine`` replaces the planned connection foreign key (decision B-5).

Downgrade drops the three tables. Everything in them can be fetched from Binance again, and
no other table refers to them, so ``maq-api db downgrade --to 0006`` before switching back to
an older image loses nothing that matters (PHASE_3_4_BINANCE_PLAN §4).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
PRICE = sa.Numeric(28, 10)

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("engine", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("broker_symbol", sa.String(length=32), nullable=True),
        sa.Column("asset_class", sa.String(length=16), nullable=False),
        sa.Column("base_asset", sa.String(length=16), nullable=True),
        sa.Column("quote_asset", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("filters", JSON_TYPE, nullable=True),
        sa.Column("metadata_fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("engine IN ('mt5', 'binance_spot')", name="ck_instruments_engine"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("engine", "symbol", name="uq_instruments_engine_symbol"),
    )
    op.create_table(
        "market_candles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("engine", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("close_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", PRICE, nullable=False),
        sa.Column("high", PRICE, nullable=False),
        sa.Column("low", PRICE, nullable=False),
        sa.Column("close", PRICE, nullable=False),
        sa.Column("volume", PRICE, nullable=False),
        sa.Column("quote_volume", PRICE, nullable=True),
        sa.Column("trades", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("engine IN ('mt5', 'binance_spot')", name="ck_market_candles_engine"),
        sa.CheckConstraint("source IN ('rest', 'ws')", name="ck_market_candles_source"),
        sa.CheckConstraint("low <= high AND low > 0", name="ck_market_candles_ohlc"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "engine", "symbol", "timeframe", "open_time", name="uq_market_candles_key"
        ),
    )
    op.create_table(
        "provider_status",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("engine", sa.String(length=16), nullable=False),
        sa.Column("component", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("rate_limit", JSON_TYPE, nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_provider_status_engine_ts", "provider_status", ["engine", "ts"])


def downgrade() -> None:
    op.drop_index("ix_provider_status_engine_ts", table_name="provider_status")
    op.drop_table("provider_status")
    op.drop_table("market_candles")
    op.drop_table("instruments")
