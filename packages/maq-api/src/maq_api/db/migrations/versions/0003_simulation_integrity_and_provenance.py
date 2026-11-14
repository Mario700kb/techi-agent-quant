"""simulation integrity, provenance, idempotency and provider readiness

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-14

Phase 2.5. Additive only; frozen once applied.

* ``analysis_runs.simulated``: true for offline simulations and fixtures. Backfilled from
  ``mode = 'offline_simulation'`` and fixture origin/source, so simulated runs recorded before
  this revision (stored with origin ``demo`` when they used Demo bars) stop counting as real.
* ``analysis_runs.provenance`` / ``analysis_requests.provenance``: what was called, with which
  data, config and code (JSON, redacted).
* ``analysis_requests.idempotency_key``: a repeated create with the same key returns the first
  request instead of creating (and paying for) a second one.
* ``agents.readiness``: per-dimension provider readiness from the free probes.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("provenance", JSON_TYPE, nullable=True))
        batch_op.create_index(
            "ix_runs_simulated_started", ["simulated", "started_at"], unique=False
        )
    op.execute(
        "UPDATE analysis_runs SET simulated = TRUE "
        "WHERE mode = 'offline_simulation' OR source = 'fixture' OR data_origin = 'fixture'"
    )

    with op.batch_alter_table("analysis_requests", schema=None) as batch_op:
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("provenance", JSON_TYPE, nullable=True))
        batch_op.create_index("ix_requests_idempotency_key", ["idempotency_key"], unique=True)

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("readiness", JSON_TYPE, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_column("readiness")

    with op.batch_alter_table("analysis_requests", schema=None) as batch_op:
        batch_op.drop_index("ix_requests_idempotency_key")
        batch_op.drop_column("provenance")
        batch_op.drop_column("idempotency_key")

    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.drop_index("ix_runs_simulated_started")
        batch_op.drop_column("provenance")
        batch_op.drop_column("simulated")
