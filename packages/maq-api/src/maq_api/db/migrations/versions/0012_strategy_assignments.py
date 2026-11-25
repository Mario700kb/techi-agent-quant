"""strategy_assignments: the single-MT5 Strategy Router's assignment record (P4)

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-25

One table, append-only like the ``factory_*`` tables (database triggers refuse UPDATE and DELETE,
and TRUNCATE on PostgreSQL; the 0010 trigger function ``techi_factory_append_only()`` is
reused): ``strategy_assignments`` records which strategy version is assigned to the (single)
MT5 gateway and in which mode (``disabled``, ``paper_shadow``, ``demo_manual``, ``demo_auto``).
The current assignment of a version is its latest row; a version without a row is ``disabled``.

The mode is stored only. Nothing reads it to trade: no row is a trade, a PAPER position or an
order, and while the execution locks of ``maq_core.safety`` hold, the router records only
``disabled`` (every other request is refused and lands in ``config_audit_events``).

``requested_by`` is a plain operator id without a foreign key, as in the factory tables: an
``ON DELETE SET NULL`` would rewrite append-only rows.

Existing tables are not changed. Downgrade drops the table (the 0010 function stays). It is
data-bearing, so the downgrade refuses while the table holds a record (v03.4.6, D-1: a rollback
must never discard assignment records silently): export them first, then confirm with
``MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS=<number of rows>``. An empty table drops without it.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TABLE = "strategy_assignments"
ALLOW_DROP = "MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "strategy_version_id",
            sa.String(64),
            sa.ForeignKey("factory_strategy_versions.id"),
            nullable=False,
        ),
        sa.Column("gateway_id", sa.String(32), nullable=False, server_default="primary"),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("requested_by", sa.String(64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.CheckConstraint(
            "mode IN ('disabled', 'paper_shadow', 'demo_manual', 'demo_auto')",
            name="ck_strategy_assignments_mode",
        ),
    )
    op.create_index(
        "ix_strategy_assignments_version_gateway",
        TABLE,
        ["strategy_version_id", "gateway_id", "id"],
    )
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
    rows = op.get_bind().execute(sa.text("SELECT count(*) FROM strategy_assignments")).scalar_one()
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(
            f"{TABLE} holds {rows} record(s) and the downgrade would drop them: export them "
            f"first, then confirm with {ALLOW_DROP}={rows}"
        )
    op.drop_table(TABLE)  # its index and triggers go with it (the 0010 function stays)
