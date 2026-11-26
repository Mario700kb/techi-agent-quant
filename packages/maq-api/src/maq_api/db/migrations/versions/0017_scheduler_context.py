"""Scheduler modes (v03.5.0): AI market contexts and the scanner event log

Revision ID: 0017_scheduler_context
Revises: 0016_ai_model_registry
Create Date: 2026-11-26

Additive only: two new tables, no change to an existing table.

* ``ai_market_contexts``      one ``techi-ai-context/1`` body per analysis request (TECHI EA
                              protocol v1, section 8) with its standardized HOLD reasons and
                              checks; written only when ``analysis_scheduler_mode.context_enabled``
                              is on (default off). The body never changes after insert (ORM guard).
* ``scheduler_scan_events``   the deterministic scanner's events (no AI call); written only while
                              the scheduler mode is EVENT_DRIVEN or ADAPTIVE_HYBRID (default
                              FIXED_INTERVAL writes nothing).

Integration note: written on top of 0013 on its own branch; the v03.5.0 integration chains it
after ``0016_ai_model_registry`` (``down_revision`` only).

Rollback compatibility: older code never maps these tables, so its queries run unchanged against
this schema; its start-up check still refuses an unknown head, so a rollback downgrades first.
Downgrade drops both tables (contexts are advisory analysis records: the analysis runs, requests,
Fusion decisions and PAPER rows they were built from stay).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017_scheduler_context"
down_revision: str | None = "0016_ai_model_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "ai_market_contexts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False, unique=True),
        sa.Column("run_id", sa.String(64), nullable=True),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("body", JSON_TYPE, nullable=False),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("market_data_at", TS, nullable=True),
        sa.Column("analysed_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("delivery", JSON_TYPE, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("state IN ('ACTIONABLE', 'WATCH', 'HOLD')", name="ck_ai_contexts_state"),
    )
    op.create_index("ix_ai_contexts_symbol_created", "ai_market_contexts", ["symbol", "created_at"])
    op.create_table(
        "scheduler_scan_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("dedup_key", sa.String(200), nullable=False, unique=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(8), nullable=True),
        sa.Column("at", TS, nullable=False),
        sa.Column("bar_time", TS, nullable=True),
        sa.Column("detail", JSON_TYPE, nullable=True),
        sa.Column("decision", sa.String(32), nullable=True),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_scan_events_created", "scheduler_scan_events", ["created_at"])
    op.create_index("ix_scan_events_kind_created", "scheduler_scan_events", ["kind", "created_at"])


def downgrade() -> None:
    op.drop_table("scheduler_scan_events")
    op.drop_table("ai_market_contexts")
