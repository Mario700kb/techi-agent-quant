"""strategy promotion: sealed hold-out dataset descriptors and two-step operator approvals

Revision ID: 0018_strategy_promotion
Revises: 0017a_operator_passkeys (re-chained 2026-11-30; written on 0017_scheduler_context)
Create Date: 2026-11-26

Additive only (v03.5.1, ``maq_api.factory.holdout_dataset`` / ``factory.promotion``): three new tables,
no change to an existing table, row or trigger.

* ``strategy_holdout_datasets``    the descriptor of a sealed hold-out dataset (sha256 of the file,
                                   broker server, window, declared rows/bytes, provenance, synthetic
                                   flag). Registered WITHOUT reading a bar; the loader reads the file
                                   only after the version's one-time claim is committed and the
                                   operator's authorization names that version.
* ``strategy_approval_requests``   step 1 of an operator approval of a promotion (version, transition,
                                   the evidence it rests on and its sha256, reason, requester, policy).
* ``strategy_approval_decisions``  step 2: approved / rejected, at most one per request (UNIQUE), with
                                   the evidence sha256 it approved, the decider, the self-approval flag
                                   and the lifecycle transition it recorded.

All three are append-only: the 0010 trigger function ``techi_factory_append_only()`` refuses UPDATE,
DELETE and TRUNCATE on PostgreSQL; SQLite gets RAISE(ABORT) triggers. ``factory_approvals`` (0010) stays
as it is and unused (it has no request/decision split and no evidence hash).

Rollback compatibility: older code never maps these tables, so its queries run unchanged against this
schema; its start-up check still refuses an unknown head, so a rollback downgrades first.

Downgrade drops the three tables. They are data-bearing (approvals are part of the promotion record):
the downgrade refuses while they hold a record unless
``MAQ_ALLOW_DROP_STRATEGY_PROMOTION=<datasets>+<requests>+<decisions>`` (export them first), as 0012/0015.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_strategy_promotion"
down_revision: str | None = "0017a_operator_passkeys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
DATASETS = "strategy_holdout_datasets"
REQUESTS = "strategy_approval_requests"
DECISIONS = "strategy_approval_decisions"
TABLES = (DATASETS, REQUESTS, DECISIONS)
ALLOW_DROP = "MAQ_ALLOW_DROP_STRATEGY_PROMOTION"
ACTIONS = (
    "mark_paper_eligible",
    "mark_demo_eligible",
    "evaluate_holdout",
)  # evaluate_holdout: OD-P1 only
ACTION_LIST = ", ".join(f"'{a}'" for a in ACTIONS)


def _version_fk() -> sa.Column[str]:
    return sa.Column(
        "strategy_version_id",
        sa.String(64),
        sa.ForeignKey("factory_strategy_versions.id"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        DATASETS,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("format", sa.String(32), nullable=False),
        sa.Column("instrument", sa.String(16), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        sa.Column("server", sa.String(128), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("data_sha256", sa.String(64), nullable=False),
        sa.Column("data_bytes", sa.BigInteger(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False),
        sa.Column("descriptor", JSON_TYPE, nullable=False),
        sa.Column("registered_by", sa.String(64), nullable=True),
        sa.Column("audit_event_id", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("data_sha256", name="uq_holdout_dataset_data"),
    )
    op.create_table(
        REQUESTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _version_fk(),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("from_state", sa.String(32), nullable=False),
        sa.Column("to_state", sa.String(32), nullable=False),
        sa.Column("evidence", JSON_TYPE, nullable=False),
        sa.Column("evidence_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(64), nullable=True),
        sa.Column("policy", JSON_TYPE, nullable=False),
        sa.Column("audit_event_id", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint(f"action IN ({ACTION_LIST})", name="ck_approval_request_action"),
    )
    op.create_index(
        "ix_strategy_approval_requests_version", REQUESTS, ["strategy_version_id", "id"]
    )
    op.create_table(
        DECISIONS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey(f"{REQUESTS}.id"), nullable=False),
        _version_fk(),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("evidence_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("self_approval", sa.Boolean(), nullable=False),
        sa.Column("policy", JSON_TYPE, nullable=False),
        sa.Column("lifecycle_event_id", sa.Integer(), nullable=True),
        sa.Column("audit_event_id", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("request_id", name="uq_approval_decision_request"),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="ck_approval_decision"),
    )
    if op.get_bind().dialect.name == "postgresql":  # techi_factory_append_only() exists since 0010
        for table in TABLES:
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()"
            )
        return
    for table in TABLES:
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def downgrade() -> None:
    bind = op.get_bind()
    counts = [
        bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()  # noqa: S608 (constants)
        for t in TABLES
    ]
    confirm = "+".join(str(c) for c in counts)
    if any(counts) and os.environ.get(ALLOW_DROP) != confirm:
        raise ValueError(
            f"{DATASETS} holds {counts[0]}, {REQUESTS} {counts[1]} and {DECISIONS} {counts[2]} "
            f"record(s) and the downgrade would drop them: export them first, then confirm with "
            f"{ALLOW_DROP}={confirm}"
        )
    op.drop_table(DECISIONS)
    op.drop_table(REQUESTS)
    op.drop_table(DATASETS)  # indexes and triggers go with the tables (the 0010 function stays)
