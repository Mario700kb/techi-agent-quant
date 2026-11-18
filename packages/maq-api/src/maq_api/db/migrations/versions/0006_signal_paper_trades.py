"""signal_paper_trades: paper positions opened from approved real AI signals (plan step 3)

Revision ID: 0006
Revises: 0005a
Create Date: 2026-11-18

A real (paid, not simulated) analysis whose final signal is BUY/SELL after fusion (with the
quorum) and the risk layer opens one paper position here: entry at the live DEMO quote, stop
loss and take profit from the signal, a risk-sized volume on a paper balance. A background job
closes it at the stop loss, the take profit or the signal's time limit, from live quotes.
Nothing here ever reaches a broker; every row is ``data_origin = 'paper'``.

Downgrade drops the table (data-bearing: take a backup first).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0006"
down_revision: str | None = "0005a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "signal_paper_trades",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("instrument", sa.String(length=32), nullable=False),
        sa.Column("broker_symbol", sa.String(length=64), nullable=True),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("volume", sa.Float(), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("stop_loss", sa.Float(), nullable=False),
        sa.Column("take_profit", sa.Float(), nullable=True),
        sa.Column("risk_money", sa.Float(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_reason", sa.String(length=24), nullable=True),
        sa.Column("profit", sa.Float(), nullable=True),
        sa.Column("last_price", sa.Float(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("data_origin", sa.String(length=16), nullable=False),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_signal_paper_side"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_signal_paper_status"),
        sa.CheckConstraint("data_origin = 'paper'", name="ck_signal_paper_origin"),
        sa.CheckConstraint("volume > 0", name="ck_signal_paper_volume"),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_signal_paper_status", "signal_paper_trades", ["status", "opened_at"])
    op.create_index(
        "ix_signal_paper_instrument", "signal_paper_trades", ["instrument", "opened_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_signal_paper_instrument", table_name="signal_paper_trades")
    op.drop_index("ix_signal_paper_status", table_name="signal_paper_trades")
    op.drop_table("signal_paper_trades")
