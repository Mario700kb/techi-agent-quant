"""strategy_factory: research records of the Strategy Factory (SF-1)

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-23

Five tables, all append-only: ``factory_strategy_versions`` (immutable versions; the id is the
SHA-256 of the canonical specification), ``factory_datasets``, ``factory_trials`` (hash
chain, failures included), ``factory_approvals`` and ``factory_cost_profiles``. Database
triggers refuse UPDATE and DELETE (and TRUNCATE on PostgreSQL), as for the config audit
(0004a). Nothing here is a trade, a PAPER position or an order.

Downgrade drops the five tables and their records (registered versions included). Take a
backup first (data-bearing).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TABLES = ("factory_strategy_versions", "factory_datasets", "factory_trials",
          "factory_approvals", "factory_cost_profiles")  # fmt: skip

_PG_FUNCTION = """
CREATE FUNCTION techi_factory_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "factory_strategy_versions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("strategy_id", sa.String(48), nullable=False),
        sa.Column("version_label", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("engine", sa.String(16), nullable=False),
        sa.Column("instrument", sa.String(16), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        sa.Column("spec", JSON_TYPE, nullable=False),
        sa.Column("source_file", sa.String(128), nullable=True),
        sa.Column("registered_at", TS, nullable=False),
        sa.Column("registered_by", sa.String(64), nullable=True),
        sa.UniqueConstraint("strategy_id", "version_label", name="uq_factory_version_label"),
    )
    op.create_index("ix_factory_strategy_versions_strategy_id", "factory_strategy_versions",
                    ["strategy_id"])  # fmt: skip
    op.create_table(
        "factory_datasets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("instrument", sa.String(16), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("first_bar", TS, nullable=False),
        sa.Column("last_bar", TS, nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("quality", JSON_TYPE, nullable=True),
        sa.Column("registered_at", TS, nullable=False),
        sa.Column("registered_by", sa.String(64), nullable=True),
    )
    op.create_table(
        "factory_trials",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("strategy_version_id", sa.String(64),
                  sa.ForeignKey("factory_strategy_versions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(64), sa.ForeignKey("factory_datasets.id"),
                  nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("settings", JSON_TYPE, nullable=False),
        sa.Column("result", JSON_TYPE, nullable=True),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=True),
        sa.Column("row_hash", sa.String(64), nullable=False, unique=True),
    )  # fmt: skip
    op.create_index("ix_factory_trials_strategy_version_id", "factory_trials",
                    ["strategy_version_id"])  # fmt: skip
    op.create_table(
        "factory_approvals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("strategy_version_id", sa.String(64),
                  sa.ForeignKey("factory_strategy_versions.id"), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("operator_id", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
    )  # fmt: skip
    op.create_index("ix_factory_approvals_strategy_version_id", "factory_approvals",
                    ["strategy_version_id"])  # fmt: skip
    op.create_table(
        "factory_cost_profiles",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("instrument", sa.String(16), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("profile", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
    )
    op.create_index("ix_factory_cost_profiles_instrument", "factory_cost_profiles",
                    ["instrument"])  # fmt: skip
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_PG_FUNCTION)
        for table in TABLES:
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
        op.drop_table(table)  # its triggers go with it
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION techi_factory_append_only()")
