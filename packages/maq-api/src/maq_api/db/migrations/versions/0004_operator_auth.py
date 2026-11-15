"""operator authentication, credential store and audit chain

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-15

Phase 3.2a / M5 (ADR-0015 §14, M0-D6, D-48). Create-only; frozen once applied.

Create order (every FK points backwards; no cycle, no ALTER ... ADD CONSTRAINT):

1. ``operators`` (incl. ``totp_enabled_at``, ``totp_last_step``, ``enrolment_expires_at``)
2. ``operator_sessions`` -> operators (CASCADE)
3. ``operator_recovery_codes`` -> operators (CASCADE)
4. ``credentials`` (``kek_provider``, ``key_version``; partial unique index on the active
   owner/kind) ``created_by`` -> operators (SET NULL; NULL for host CLI actions)
5. ``config_audit_events`` ``actor_operator_id`` -> operators (SET NULL; NULL = system)

There is **no** ``operators -> credentials`` FK: an operator's TOTP secret is the active
``credentials`` row with ``owner_type = 'operator'``, ``owner_id = operators.id`` and
``kind = 'totp_secret'``.

Downgrade drops the tables in reverse order. It is data-bearing (encrypted TOTP secrets, the
audit chain): take a backup first (the ``--i-have-a-backup`` rule).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "operators",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_logins", sa.Integer(), nullable=False),
        sa.Column("lockouts", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("totp_enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("totp_last_step", sa.BigInteger(), nullable=True),
        sa.Column("enrolment_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('admin')", name="ck_operators_role"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username"),
    )
    op.create_table(
        "operator_sessions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("operator_id", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("stage", sa.String(length=16), nullable=False),
        sa.Column("totp_attempts", sa.Integer(), nullable=False),
        sa.Column("mfa_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reauth_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_operator_sessions_operator", "operator_sessions", ["operator_id"])
    op.create_index("ix_operator_sessions_expires", "operator_sessions", ["expires_at"])
    op.create_table(
        "operator_recovery_codes",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("operator_id", sa.String(length=64), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["operator_id"], ["operators.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_operator_recovery_codes_operator", "operator_recovery_codes", ["operator_id"]
    )
    op.create_table(
        "credentials",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("owner_type", sa.String(length=32), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("kek_provider", sa.String(length=16), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("display_hint", sa.String(length=16), nullable=True),
        sa.Column("fingerprint", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["operators.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_credentials_owner", "credentials", ["owner_type", "owner_id"])
    op.create_index(
        "uq_credentials_active_owner_kind", "credentials", ["owner_type", "owner_id", "kind"],
        unique=True, postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )  # fmt: skip
    op.create_table(
        "config_audit_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_operator_id", sa.String(length=64), nullable=True),
        sa.Column("actor_ip", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("summary", sa.String(length=255), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["actor_operator_id"], ["operators.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hash"),
        sa.UniqueConstraint("prev_hash"),
    )
    op.create_index("ix_config_audit_events_ts", "config_audit_events", ["ts"])
    op.create_index(
        "ix_config_audit_events_target", "config_audit_events", ["target_type", "target_id", "ts"]
    )
    op.create_index("ix_config_audit_events_action", "config_audit_events", ["action", "ts"])


def downgrade() -> None:
    for index, table in (
        ("ix_config_audit_events_action", "config_audit_events"),
        ("ix_config_audit_events_target", "config_audit_events"),
        ("ix_config_audit_events_ts", "config_audit_events"),
    ):
        op.drop_index(index, table_name=table)
    op.drop_table("config_audit_events")
    op.drop_index("uq_credentials_active_owner_kind", table_name="credentials")
    op.drop_index("ix_credentials_owner", table_name="credentials")
    op.drop_table("credentials")
    op.drop_index("ix_operator_recovery_codes_operator", table_name="operator_recovery_codes")
    op.drop_table("operator_recovery_codes")
    op.drop_index("ix_operator_sessions_expires", table_name="operator_sessions")
    op.drop_index("ix_operator_sessions_operator", table_name="operator_sessions")
    op.drop_table("operator_sessions")
    op.drop_table("operators")
