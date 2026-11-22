"""crypto_strategy_ledgers: two more crypto PAPER ledgers (crypto plan phase 2)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-22

``signal_paper_trades.engine`` may now also be ``binance_rule`` (the D1 trend ensemble alone) and
``binance_veto`` (the same signal with the AI agents' veto). ``binance_spot`` stays the AI-first
ledger. Nothing here is ever an exchange or broker order.

Downgrade deletes the rows of the two new ledgers (an older build cannot read them), then
restores the old check. Take a backup first (data-bearing).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW = "engine IN ('mt5', 'binance_spot', 'binance_rule', 'binance_veto')"
OLD = "engine IN ('mt5', 'binance_spot')"


def upgrade() -> None:
    with op.batch_alter_table("signal_paper_trades") as batch:
        batch.drop_constraint("ck_signal_paper_engine", type_="check")
        batch.create_check_constraint("ck_signal_paper_engine", NEW)


def downgrade() -> None:
    op.execute("DELETE FROM signal_paper_trades WHERE engine IN ('binance_rule', 'binance_veto')")
    with op.batch_alter_table("signal_paper_trades") as batch:
        batch.drop_constraint("ck_signal_paper_engine", type_="check")
        batch.create_check_constraint("ck_signal_paper_engine", OLD)
