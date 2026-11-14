"""operator analysis and agent availability

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-14

Phase 2: operator-confirmed analysis requests, run provenance (mode, duration, data
source and age) and agent availability. Additive only; frozen once applied.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "analysis_requests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("instrument", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("agents", JSON_TYPE, nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("paid_calls", sa.Integer(), nullable=False),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("confirmation_hash", sa.String(length=64), nullable=True),
        sa.Column("confirmation_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cost_acknowledged", sa.Boolean(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("data_source", sa.String(length=32), nullable=True),
        sa.Column("data_age_seconds", sa.Float(), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("progress", JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("analysis_requests", schema=None) as batch_op:
        batch_op.create_index("ix_requests_created", ["created_at"], unique=False)
        batch_op.create_index("ix_requests_state", ["state"], unique=False)

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("last_failure", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("availability", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("availability_detail", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column("availability_checked_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(sa.Column("availability_latency_ms", sa.Float(), nullable=True))

    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("mode", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("duration_ms", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("data_source", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("data_age_seconds", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("request_id", sa.String(length=64), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_analysis_runs_request_id"), ["request_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_analysis_runs_request_id"))
        batch_op.drop_column("request_id")
        batch_op.drop_column("data_age_seconds")
        batch_op.drop_column("data_source")
        batch_op.drop_column("duration_ms")
        batch_op.drop_column("mode")

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_column("availability_latency_ms")
        batch_op.drop_column("availability_checked_at")
        batch_op.drop_column("availability_detail")
        batch_op.drop_column("availability")
        batch_op.drop_column("last_failure")
        batch_op.drop_column("last_failure_at")
        batch_op.drop_column("last_success_at")

    with op.batch_alter_table("analysis_requests", schema=None) as batch_op:
        batch_op.drop_index("ix_requests_state")
        batch_op.drop_index("ix_requests_created")

    op.drop_table("analysis_requests")
