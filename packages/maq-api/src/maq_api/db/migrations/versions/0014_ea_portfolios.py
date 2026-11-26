"""ea_*: the TECHI EA bridge (v03.5.0; work/specs/TECHI_EA_PROTOCOL_V1.md §7)

Revision ID: 0014_ea_portfolios
Revises: 0013
Create Date: 2026-11-26

Five new tables; existing tables are not changed:

* ``ea_portfolios``      virtual EA portfolios (experimental_paper | qualified_paper | demo), append-only
* ``ea_assignments``     strategy version -> portfolio (trading mode, risk policy, sessions, costs,
                         validity, status active | withdrawn), append-only; the latest row is current
* ``ea_events``          archive and control actions with their delivery (seq, digest), append-only
* ``ea_status_snapshots`` imported EA telemetry (throttled history; may be pruned)
* ``ea_trades``          closed VIRTUAL trades from the EA ledger, append-only, unique
                         ``(portfolio_id, trade_seq)`` so the import is idempotent

Append-only like ``strategy_assignments`` (0012): triggers refuse UPDATE and DELETE (and TRUNCATE on
PostgreSQL; the 0010 function ``techi_factory_append_only()`` is reused). Nothing here is a broker
order: EA PAPER is the EA's virtual ledger, never a Strategy Factory trial, never counted in DSR.

Downgrade drops the five tables. It refuses while they hold rows unless
``MAQ_ALLOW_DROP_EA_TABLES=<total row count>`` (a rollback never discards records silently).
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_ea_portfolios"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
APPEND_ONLY = ("ea_portfolios", "ea_assignments", "ea_events", "ea_trades")
TABLES = ("ea_trades", "ea_status_snapshots", "ea_events", "ea_assignments", "ea_portfolios")
ALLOW_DROP = "MAQ_ALLOW_DROP_EA_TABLES"


def upgrade() -> None:
    op.create_table(
        "ea_portfolios",
        sa.Column("id", sa.String(48), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("initial_capital", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.CheckConstraint(
            "kind IN ('experimental_paper', 'qualified_paper', 'demo')",
            name="ck_ea_portfolios_kind",
        ),
        sa.CheckConstraint("initial_capital > 0", name="ck_ea_portfolios_capital"),
    )
    op.create_table(
        "ea_assignments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("portfolio_id", sa.String(48), sa.ForeignKey("ea_portfolios.id"), nullable=False),
        sa.Column(
            "strategy_version_id",
            sa.String(64),
            sa.ForeignKey("factory_strategy_versions.id"),
            nullable=False,
        ),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("trading_mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("risk_policy", JSON_TYPE, nullable=False),
        sa.Column("sessions", JSON_TYPE, nullable=False),
        sa.Column("costs", JSON_TYPE, nullable=False),
        sa.Column("manifest_hours", sa.Integer(), nullable=False),
        sa.Column("valid_until", TS, nullable=True),
        sa.Column("qualification", sa.String(32), nullable=False),
        sa.Column("requested_by", sa.String(64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
        sa.CheckConstraint(
            "mode IN ('experimental_paper', 'qualified_paper', 'demo')",
            name="ck_ea_assignments_mode",
        ),
        sa.CheckConstraint(
            "trading_mode IN ('STRATEGY_ONLY', 'HYBRID')", name="ck_ea_assignments_trading_mode"
        ),
        sa.CheckConstraint("status IN ('active', 'withdrawn')", name="ck_ea_assignments_status"),
    )
    op.create_index("ix_ea_assignments_portfolio", "ea_assignments", ["portfolio_id", "id"])
    op.create_table(
        "ea_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("portfolio_id", sa.String(48), sa.ForeignKey("ea_portfolios.id"), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=True),
        sa.Column("digest", sa.String(64), nullable=True),
        sa.Column("file_id", sa.String(36), nullable=True),
        sa.Column("valid_until", TS, nullable=True),
        sa.Column("requested_by", sa.String(64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("details", JSON_TYPE, nullable=False),
    )
    op.create_index("ix_ea_events_portfolio", "ea_events", ["portfolio_id", "id"])
    op.create_table(
        "ea_status_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("portfolio_id", sa.String(48), nullable=False),
        sa.Column("received_at", TS, nullable=False),
        sa.Column("heartbeat_at", TS, nullable=True),
        sa.Column("state", sa.String(24), nullable=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("body", JSON_TYPE, nullable=False),
    )
    op.create_index(
        "ix_ea_status_snapshots_portfolio", "ea_status_snapshots", ["portfolio_id", "id"]
    )
    op.create_table(
        "ea_trades",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("portfolio_id", sa.String(48), nullable=False),
        sa.Column("trade_seq", sa.BigInteger(), nullable=False),
        sa.Column("ticket", sa.String(64), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("volume", sa.Float(), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("entry_time", TS, nullable=False),
        sa.Column("exit_price", sa.Float(), nullable=False),
        sa.Column("exit_time", TS, nullable=False),
        sa.Column("exit_reason", sa.String(16), nullable=False),
        sa.Column("gross", sa.Float(), nullable=False),
        sa.Column("commission", sa.Float(), nullable=False),
        sa.Column("swap", sa.Float(), nullable=False),
        sa.Column("slippage_cost", sa.Float(), nullable=False),
        sa.Column("net", sa.Float(), nullable=False),
        sa.Column("balance_after", sa.Float(), nullable=False),
        sa.Column("manifest_id", sa.String(64), nullable=False),
        sa.Column("version_id", sa.String(64), nullable=False),
        sa.Column("bar_open_time", TS, nullable=False),
        sa.Column("imported_at", TS, nullable=False),
        sa.Column("raw", JSON_TYPE, nullable=False),
        sa.UniqueConstraint("portfolio_id", "trade_seq", name="uq_ea_trades_seq"),
    )
    postgres = op.get_bind().dialect.name == "postgresql"
    for table in APPEND_ONLY:
        if postgres:  # techi_factory_append_only() exists since 0010
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()"
            )
            continue
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def downgrade() -> None:
    bind = op.get_bind()
    rows = sum(
        bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()  # noqa: S608 (constant names)
        for t in TABLES
    )
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(
            f"the EA tables hold {rows} record(s) and the downgrade would drop them: export them "
            f"first, then confirm with {ALLOW_DROP}={rows}"
        )
    for table in TABLES:
        op.drop_table(table)  # indexes and triggers go with it (the 0010 function stays)
