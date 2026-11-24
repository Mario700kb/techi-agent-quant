"""factory_campaigns: AI research campaigns of the Strategy Factory (Phase B, v03.4)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-24

Four tables, all append-only like the other ``factory_*`` tables (database triggers refuse
UPDATE and DELETE, and TRUNCATE on PostgreSQL; the 0010 trigger function is reused):

* ``factory_campaigns``: the pre-registration of a research campaign (scope, template version,
  indicator allow-list, budget, gates, trial-count method, hold-out window and selection rule),
  fixed before any generation.
* ``factory_generation_runs``: one row per budget reservation (written BEFORE a paid call, so a
  crash can never hide a call) and one per outcome (completed / failed), with model provenance,
  usage and cost.
* ``factory_candidates``: every candidate a generation proposed, accepted or refused, with its
  research metadata, canonical specification, hash and rule fingerprint.
* ``factory_candidate_events``: lifecycle events (accepted, refused, frozen, ...).

Nothing here is a trade, a PAPER position or an order. Existing tables are not changed, so the
v03.3 image still reads every older record.

Downgrade drops the four tables and their records. Take a backup first (data-bearing); the
v03.4 rollback script refuses while campaign rows exist unless the operator confirms.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TABLES = ("factory_campaigns", "factory_generation_runs", "factory_candidates",
          "factory_candidate_events")  # fmt: skip


def upgrade() -> None:
    op.create_table(
        "factory_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("program", sa.String(48), nullable=False),
        sa.Column("template_version_id", sa.String(64),
                  sa.ForeignKey("factory_strategy_versions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(64), sa.ForeignKey("factory_datasets.id"),
                  nullable=False),
        sa.Column("server", sa.String(64), nullable=False),
        sa.Column("preregistration", JSON_TYPE, nullable=False),
        sa.Column("preregistration_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
    )  # fmt: skip
    op.create_table(
        "factory_generation_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("factory_campaigns.id"),
                  nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),  # reserved | completed | failed
        sa.Column("reservation_id", sa.Integer(), nullable=True),
        # reserved rows take slot 1..max_calls; the unique index below makes two concurrent
        # reservations of the same slot impossible (no budget bypass by racing processes)
        sa.Column("reservation_slot", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )  # fmt: skip
    op.create_index("ix_factory_generation_runs_campaign_id", "factory_generation_runs",
                    ["campaign_id"])  # fmt: skip
    op.create_index(
        "uq_factory_generation_slot",
        "factory_generation_runs",
        ["campaign_id", "reservation_slot"],
        unique=True,
    )  # NULLs never collide
    op.create_table(
        "factory_candidates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("factory_campaigns.id"),
                  nullable=False),
        sa.Column("generation_run_id", sa.Integer(),
                  sa.ForeignKey("factory_generation_runs.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),  # accepted | refused
        sa.Column("strategy_id", sa.String(48), nullable=True),
        sa.Column("spec", JSON_TYPE, nullable=True),
        sa.Column("spec_sha256", sa.String(64), nullable=True),
        sa.Column("rule_fingerprint", sa.String(64), nullable=True),
        sa.Column("research", JSON_TYPE, nullable=False),
        sa.Column("problems", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )  # fmt: skip
    op.create_index("ix_factory_candidates_campaign_id", "factory_candidates", ["campaign_id"])
    op.create_table(
        "factory_candidate_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("factory_campaigns.id"),
                  nullable=False),
        sa.Column("candidate_id", sa.Integer(), sa.ForeignKey("factory_candidates.id"),
                  nullable=True),  # None: a campaign-level event (frozen)
        sa.Column("event", sa.String(24), nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.Column("actor", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
    )  # fmt: skip
    op.create_index("ix_factory_candidate_events_campaign_id", "factory_candidate_events",
                    ["campaign_id"])  # fmt: skip
    # every lifecycle event happens at most once per candidate, and a campaign-level event (frozen)
    # at most once per campaign: concurrent or repeated transitions cannot both be recorded
    op.create_index("uq_factory_candidate_event", "factory_candidate_events", ["candidate_id", "event"],
                    unique=True, postgresql_where=sa.text("candidate_id IS NOT NULL"),
                    sqlite_where=sa.text("candidate_id IS NOT NULL"))  # fmt: skip
    op.create_index("uq_factory_campaign_event", "factory_candidate_events", ["campaign_id", "event"],
                    unique=True, postgresql_where=sa.text("candidate_id IS NULL"),
                    sqlite_where=sa.text("candidate_id IS NULL"))  # fmt: skip
    op.create_index("uq_factory_candidate_position", "factory_candidates",
                    ["generation_run_id", "position"], unique=True)  # fmt: skip
    if op.get_bind().dialect.name == "postgresql":
        for table in TABLES:  # techi_factory_append_only() exists since 0010
            op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                       "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
            op.execute(f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                       "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
        return
    for table in TABLES:
        for verb in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                       f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")  # fmt: skip


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)  # its triggers go with it (the 0010 function stays)
