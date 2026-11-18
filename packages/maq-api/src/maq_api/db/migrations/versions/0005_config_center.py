"""config_center: AI accounts and their tests (ADR-0018, CONFIGURATION_CENTER §4)

Revision ID: 0005
Revises: 0004a
Create Date: 2026-11-17

ADR-0015 §14 reserves 0005 for the Configuration Center. This revision adds the AI-provider
part (plan F3). The trading part (``trading_engines``, ``trading_connections``) follows as
``0005a`` (plan F4), as ``0004a`` did before it.

- ``ai_accounts``: one row per configured provider account (``gpt``, ``claude``, ``gemini``,
  ``deepseek``). The API key is never here: ``credential_id`` points into ``credentials``
  (AES-256-GCM, ``kind = 'ai_api_key'``). Optimistic concurrency through ``version``.
  Soft-deleted rows keep their history.
- ``ai_account_tests``: free readiness tests (models list, no prompt) and, later, the paid
  one-prompt test inference (§4.3). Sanitized details only.
- ``agent_outputs.ai_account_id``: the account a new real call used, so daily limits are
  counted per account (a soft reference; ``agents.id`` stays the history key).

Downgrade drops both tables and the column. It is data-bearing (account settings, test
history): take a backup first.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0005"
down_revision: str | None = "0004a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_accounts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("auth_method", sa.String(length=24), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("default_model", sa.String(length=64), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("daily_call_limit", sa.Integer(), nullable=False),
        sa.Column("credential_id", sa.String(length=64), nullable=True),
        sa.Column("readiness", JSON_TYPE, nullable=True),
        sa.Column("status", sa.String(length=16), nullable=True),
        sa.Column("status_detail", sa.String(length=255), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "provider IN ('gpt', 'claude', 'gemini', 'deepseek')", name="ck_ai_accounts_provider"
        ),
        sa.CheckConstraint(
            "auth_method IN ('api_key', 'cli_subscription')", name="ck_ai_accounts_auth_method"
        ),
        sa.CheckConstraint("daily_call_limit >= 0", name="ck_ai_accounts_daily_limit"),
        sa.CheckConstraint("timeout_seconds BETWEEN 5 AND 900", name="ck_ai_accounts_timeout"),
        sa.ForeignKeyConstraint(["credential_id"], ["credentials.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["operators.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_accounts_provider", "ai_accounts", ["provider"])
    op.create_index(
        "uq_ai_accounts_active_name", "ai_accounts", ["name"], unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"), sqlite_where=sa.text("deleted_at IS NULL"),
    )  # fmt: skip
    op.create_table(
        "ai_account_tests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("ai_account_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.String(length=255), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("models", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.CheckConstraint("kind IN ('free', 'inference')", name="ck_ai_account_tests_kind"),
        sa.CheckConstraint(
            "state IN ('yes', 'no', 'unverified')", name="ck_ai_account_tests_state"
        ),
        sa.ForeignKeyConstraint(["ai_account_id"], ["ai_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["operators.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_account_tests_account", "ai_account_tests",
                    ["ai_account_id", "created_at"])  # fmt: skip
    op.add_column("agent_outputs", sa.Column("ai_account_id", sa.String(length=64), nullable=True))
    op.create_index("ix_outputs_account_created", "agent_outputs", ["ai_account_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_outputs_account_created", table_name="agent_outputs")
    with op.batch_alter_table("agent_outputs") as batch:
        batch.drop_column("ai_account_id")
    op.drop_index("ix_ai_account_tests_account", table_name="ai_account_tests")
    op.drop_table("ai_account_tests")
    op.drop_index("uq_ai_accounts_active_name", table_name="ai_accounts")
    op.drop_index("ix_ai_accounts_provider", table_name="ai_accounts")
    op.drop_table("ai_accounts")
