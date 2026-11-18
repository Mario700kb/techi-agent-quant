"""broker_accounts: MT5 DEMO accounts managed from the dashboard (ADR-0018 §5, plan F4)

Revision ID: 0005a
Revises: 0005
Create Date: 2026-11-18

- ``broker_accounts``: one row per stored MT5 DEMO account. The password is never here:
  ``credential_id`` points into ``credentials`` (AES-256-GCM, ``kind = 'mt5_password'``,
  ``owner_type = 'broker_account'``). The login is stored for the gateway login and served
  masked only. At most one row is active (partial unique index); a REAL account is never
  stored as active (the api checks the gateway's answer). Optimistic concurrency through
  ``version``; soft-deleted rows keep their history.

Downgrade drops the table (data-bearing: take a backup first).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005a"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "broker_accounts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("server", sa.String(length=128), nullable=False),
        sa.Column("login", sa.String(length=20), nullable=False),
        sa.Column("credential_id", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_detail", sa.String(length=255), nullable=True),
        sa.Column("account_kind", sa.String(length=16), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('untested', 'connected', 'failed', 'rejected')",
            name="ck_broker_accounts_status",
        ),
        sa.CheckConstraint(
            "NOT is_active OR account_kind = 'demo'", name="ck_broker_accounts_active_is_demo"
        ),
        sa.ForeignKeyConstraint(["credential_id"], ["credentials.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["operators.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_broker_accounts_one_active",
        "broker_accounts",
        ["is_active"],
        unique=True,
        postgresql_where=sa.text("is_active AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_active AND deleted_at IS NULL"),
    )
    op.create_index(
        "uq_broker_accounts_server_login",
        "broker_accounts",
        ["server", "login"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_broker_accounts_server_login", table_name="broker_accounts")
    op.drop_index("uq_broker_accounts_one_active", table_name="broker_accounts")
    op.drop_table("broker_accounts")
