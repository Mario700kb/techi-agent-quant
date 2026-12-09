"""P1-10: the explicit campaign -> research job link table ``campaign_jobs`` (append-only)

Revision ID: 0022_campaign_jobs
Revises: 0021_trading_terminals
Create Date: 2026-12-09

Additive only: one new table, no change to an existing table, row, trigger or setting; no row is inserted here.

A research job is identified by its specification hash (``research_jobs.spec_sha256`` is UNIQUE), so identical
specifications of several campaigns share ONE job. Until now the campaign -> job relation was implicit (re-planned
from the campaign document on every read); audit A3-09 traced the cross-campaign withdraw / adopt defects of the
rc-0022 / rc-0023 class to that. ``campaign_jobs`` records the relation explicitly: one row per (campaign, job, role);
a job shared by two campaigns has a row for each.

* ``campaign_key``  the research campaign's document key (``config_versions`` kind ``research_campaign``);
* ``job_id``        the job (FK ``research_jobs.id``; jobs are never deleted);
* ``role``          why the campaign uses the job (``maq_api.research.campaign_jobs.ROLES``): development, robustness,
                    recovery, optimization, retry;
* ``recorded_by``   ``campaign_tick`` (the orchestrator, in the transaction of the submission / adoption) or
                    ``backfill`` (the host command ``maq-api research-campaign-jobs backfill``).

The rows of existing campaigns are written by that host command (dry run unless ``--execute``), not by this
migration: the expected links are re-planned with the campaign planner and the research input store index, which a
schema migration must not import or read.

Append-only: the 0010 function ``techi_factory_append_only()`` refuses UPDATE, DELETE and TRUNCATE on PostgreSQL
through ``campaign_jobs_append_only`` / ``campaign_jobs_no_truncate``, so ``techi-dbroles apply`` grants the
application role SELECT and INSERT only (no new privilege). SQLite gets RAISE(ABORT) triggers.

The downgrade refuses while the table holds a row unless ``MAQ_ALLOW_DROP_CAMPAIGN_JOBS=<count>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_campaign_jobs"
down_revision: str | None = "0021_trading_terminals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
TABLE = "campaign_jobs"
ALLOW_DROP = "MAQ_ALLOW_DROP_CAMPAIGN_JOBS"
ROLES = ("development", "robustness", "recovery", "optimization", "retry")
SOURCES = ("campaign_tick", "backfill")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_key", sa.String(64), nullable=False),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("research_jobs.id"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("recorded_by", sa.String(16), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("campaign_key", "job_id", "role", name="uq_campaign_jobs_link"),
        sa.CheckConstraint(f"role IN ({_in(ROLES)})", name="ck_campaign_jobs_role"),
        sa.CheckConstraint(f"recorded_by IN ({_in(SOURCES)})", name="ck_campaign_jobs_recorded_by"),
    )
    op.create_index("ix_campaign_jobs_job", TABLE, ["job_id"])
    op.create_index("ix_campaign_jobs_campaign", TABLE, ["campaign_key"])
    if op.get_bind().dialect.name == "postgresql":  # techi_factory_append_only() exists since 0010
        op.execute(
            f"CREATE TRIGGER {TABLE}_append_only BEFORE UPDATE OR DELETE ON {TABLE} "
            "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()"
        )
        op.execute(
            f"CREATE TRIGGER {TABLE}_no_truncate BEFORE TRUNCATE ON {TABLE} "
            "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()"
        )
        return
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER {TABLE}_no_{verb.lower()} BEFORE {verb} ON {TABLE} "
            f"BEGIN SELECT RAISE(ABORT, '{TABLE} is append-only'); END"
        )


def downgrade() -> None:
    rows = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()  # noqa: S608
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(
            f"{TABLE} holds {rows} link(s) and the downgrade would drop them: export them first, then confirm "
            f"with {ALLOW_DROP}={rows}"
        )
    op.drop_index("ix_campaign_jobs_campaign", table_name=TABLE)
    op.drop_index("ix_campaign_jobs_job", table_name=TABLE)
    op.drop_table(TABLE)  # triggers go with the table (the 0010 function stays)
