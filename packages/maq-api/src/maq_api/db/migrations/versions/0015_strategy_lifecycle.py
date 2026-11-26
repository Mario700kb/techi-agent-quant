"""strategy lifecycle: append-only lifecycle transitions, the once-only hold-out guard, research drafts

Revision ID: 0015_strategy_lifecycle
Revises: 0014_ea_portfolios
Create Date: 2026-11-26

Three new tables (v03.5.0, ``maq_api.factory.lifecycle`` / ``factory.holdout`` / ``factory.manager``):

* ``strategy_lifecycle_events``: one row per recorded lifecycle transition of a registered strategy
  version (action, from/to state, reason, operator, the linked ``config_audit_events`` id, details),
  hash-chained (``prev_hash`` / ``row_hash``). Append-only: the 0010 trigger function
  ``techi_factory_append_only()`` refuses UPDATE, DELETE and TRUNCATE on PostgreSQL; SQLite gets
  RAISE(ABORT) triggers.
* ``strategy_holdout_evaluations``: the persisted guard that the one-time hold-out evaluation of a
  version runs at most once (UNIQUE version + kind: ``claimed`` before the evaluation, ``completed``
  with its outcome). Append-only like the lifecycle table.
* ``strategy_drafts``: research drafts (for example a clone of a version with a new label). A draft is
  NOT a registered version and the only Strategy Factory record that may be deleted, and only while it
  is unregistered and has no evidence or dependents (checked by the service, refused otherwise).

Nothing existing changes: no ``factory_*`` row, trial, campaign, DSR basis or gate is read or
written, and no state is stored for the existing versions: their initial lifecycle state is derived
at read time from the recorded evidence (``lifecycle.derive``).

Integration note: written after 0013 on its own branch; the v03.5.0 integration chains it after
0014_ea_portfolios (``down_revision`` only).

Downgrade drops the three tables (the 0010 function stays). The two append-only tables are
data-bearing: the downgrade refuses while they hold a record unless
``MAQ_ALLOW_DROP_STRATEGY_LIFECYCLE=<lifecycle rows>+<hold-out rows>`` (export them first), as 0012.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_strategy_lifecycle"
down_revision: str | None = "0014_ea_portfolios"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
EVENTS = "strategy_lifecycle_events"
HOLDOUT = "strategy_holdout_evaluations"
DRAFTS = "strategy_drafts"
APPEND_ONLY = (EVENTS, HOLDOUT)
ALLOW_DROP = "MAQ_ALLOW_DROP_STRATEGY_LIFECYCLE"
STATES = (
    "draft", "registered", "backtested", "qualification_failed", "qualification_passed",
    "holdout_pending", "holdout_validated", "experimental_paper", "qualified_paper_eligible",
    "paper_active", "paper_paused", "paper_completed", "demo_eligible", "disabled", "archived",
)  # fmt: skip
STATE_LIST = ", ".join(f"'{s}'" for s in STATES)


def upgrade() -> None:
    op.create_table(
        EVENTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "strategy_version_id",
            sa.String(64),
            sa.ForeignKey("factory_strategy_versions.id"),
            nullable=False,
        ),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("from_state", sa.String(32), nullable=False),
        sa.Column("to_state", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(64), nullable=True),
        sa.Column("audit_event_id", sa.Integer(), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=True),
        sa.Column("row_hash", sa.String(64), nullable=False),
        sa.CheckConstraint(f"from_state IN ({STATE_LIST})", name="ck_lifecycle_from_state"),
        sa.CheckConstraint(f"to_state IN ({STATE_LIST})", name="ck_lifecycle_to_state"),
        sa.UniqueConstraint("prev_hash"),
        sa.UniqueConstraint("row_hash"),
    )
    op.create_index("ix_strategy_lifecycle_version", EVENTS, ["strategy_version_id", "id"])
    op.create_table(
        HOLDOUT,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "strategy_version_id",
            sa.String(64),
            sa.ForeignKey("factory_strategy_versions.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=True),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.Column("actor", sa.String(64), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("strategy_version_id", "kind", name="uq_strategy_holdout_once"),
        sa.CheckConstraint("kind IN ('claimed', 'completed')", name="ck_strategy_holdout_kind"),
    )
    op.create_table(
        DRAFTS,
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("strategy_id", sa.String(48), nullable=False),
        sa.Column("version_label", sa.String(16), nullable=False),
        sa.Column("spec", JSON_TYPE, nullable=False),
        sa.Column("spec_sha256", sa.String(64), nullable=False),
        sa.Column(
            "source_version_id",
            sa.String(64),
            sa.ForeignKey("factory_strategy_versions.id"),
            nullable=True,
        ),
        sa.Column("source_draft_id", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_strategy_drafts_strategy_id", DRAFTS, ["strategy_id"])
    op.create_index("ix_strategy_drafts_spec_sha256", DRAFTS, ["spec_sha256"])
    if op.get_bind().dialect.name == "postgresql":  # techi_factory_append_only() exists since 0010
        for table in APPEND_ONLY:
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()"
            )
        return
    for table in APPEND_ONLY:
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def downgrade() -> None:
    bind = op.get_bind()
    counts = [
        bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()  # noqa: S608 (constants)
        for t in APPEND_ONLY
    ]
    if any(counts) and os.environ.get(ALLOW_DROP) != f"{counts[0]}+{counts[1]}":
        raise ValueError(
            f"{EVENTS} holds {counts[0]} and {HOLDOUT} {counts[1]} record(s) and the downgrade would "
            f"drop them: export them first, then confirm with {ALLOW_DROP}={counts[0]}+{counts[1]}"
        )
    op.drop_table(DRAFTS)
    op.drop_table(HOLDOUT)
    op.drop_table(EVENTS)  # indexes and triggers go with the tables (the 0010 function stays)
