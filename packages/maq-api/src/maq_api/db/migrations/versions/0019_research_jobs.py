"""IRE-2 research job queue (A3 Integrated Research Engine): one new table

Revision ID: 0019_research_jobs
Revises: 0018_strategy_promotion
Create Date: 2026-12-01

Additive only. ``research_jobs`` holds typed job specifications (``maq_api.research.jobs``: closed schema, hold-out
refusal, no free-form command) and their lease / result state. Rows are never deleted: a trigger refuses DELETE
and any change of the identity and specification columns, for every writer.

Development line only (the release line stops at 0017a); nothing creates or runs a job in production yet. The
downgrade refuses while jobs exist unless ``MAQ_ALLOW_DROP_RESEARCH_JOBS=<count>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_research_jobs"
down_revision: str | None = "0018_strategy_promotion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TABLE = "research_jobs"
ALLOW_DROP = "MAQ_ALLOW_DROP_RESEARCH_JOBS"
MESSAGE = "research_jobs: the identity and specification of a job never change; rows are never deleted"
IMMUTABLE = ("id", "kind", "spec", "spec_sha256", "created_by", "created_at")

_PG_FUNCTION = f"""
CREATE FUNCTION techi_research_jobs_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF {" OR ".join(f"NEW.{c}::text IS DISTINCT FROM OLD.{c}::text" for c in IMMUTABLE)} THEN
        RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("spec", JSON_TYPE, nullable=False),
        sa.Column("spec_sha256", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("lease_owner", sa.String(64), nullable=True),
        sa.Column("lease_expires_at", TS, nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result_sha256", sa.String(64), nullable=True),
        sa.Column("result", JSON_TYPE, nullable=True),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(64), sa.ForeignKey("operators.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.UniqueConstraint("spec_sha256", name="uq_research_jobs_spec"),
        sa.CheckConstraint("state IN ('queued', 'leased', 'succeeded', 'failed')", name="ck_research_jobs_state"),
        sa.CheckConstraint("kind IN ('backtest', 'ea_build')", name="ck_research_jobs_kind"),
    )  # fmt: skip
    op.create_index("ix_research_jobs_state_created", TABLE, ["state", "created_at"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_PG_FUNCTION)
        op.execute(
            f"CREATE TRIGGER research_jobs_guard BEFORE UPDATE OR DELETE ON {TABLE} "
            "FOR EACH ROW EXECUTE FUNCTION techi_research_jobs_guard()"
        )
        return
    op.execute(
        f"CREATE TRIGGER research_jobs_no_update BEFORE UPDATE OF {', '.join(IMMUTABLE)} "
        f"ON {TABLE} BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )
    op.execute(
        f"CREATE TRIGGER research_jobs_no_delete BEFORE DELETE ON {TABLE} "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )


def downgrade() -> None:
    rows = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()  # noqa: S608
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(f"{TABLE} holds {rows} job(s): confirm the drop with {ALLOW_DROP}={rows}")
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER research_jobs_guard ON {TABLE}")
        op.execute("DROP FUNCTION techi_research_jobs_guard()")
    else:
        op.execute("DROP TRIGGER research_jobs_no_delete")
        op.execute("DROP TRIGGER research_jobs_no_update")
    op.drop_index("ix_research_jobs_state_created", table_name=TABLE)
    op.drop_table(TABLE)
