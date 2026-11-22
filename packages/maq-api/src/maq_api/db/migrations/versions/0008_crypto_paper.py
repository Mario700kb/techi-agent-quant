"""crypto_paper: a separate PAPER ledger per engine (Phase 3.5)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-22

``signal_paper_trades.engine`` says which PAPER ledger a position belongs to: ``mt5`` (every
existing row, unchanged) or ``binance_spot`` (Phase 3.5: crypto PAPER positions on Binance
public prices, long only, operator decisions 2026-11-22). Each ledger has its own 10,000
balance and its own risk limits; nothing here is ever a broker or exchange order.

Downgrade deletes the ``binance_spot`` PAPER rows first (an older build would read them as MT5
paper trades), then drops the column. Take a backup first (data-bearing).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("signal_paper_trades") as batch:
        batch.add_column(sa.Column("engine", sa.String(length=16), nullable=False,
                                   server_default="mt5"))  # fmt: skip
        batch.create_check_constraint("ck_signal_paper_engine", "engine IN ('mt5', 'binance_spot')")
        batch.create_index("ix_signal_paper_engine_status", ["engine", "status"])


def downgrade() -> None:
    op.execute("DELETE FROM signal_paper_trades WHERE engine <> 'mt5'")
    with op.batch_alter_table("signal_paper_trades") as batch:
        batch.drop_index("ix_signal_paper_engine_status")
        batch.drop_constraint("ck_signal_paper_engine", type_="check")
        batch.drop_column("engine")
