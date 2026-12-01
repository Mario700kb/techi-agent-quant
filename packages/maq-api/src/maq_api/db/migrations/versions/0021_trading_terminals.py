"""Multi-terminal / multi-account foundation (MT-1): terminals, bindings, account risk, orders, deals, positions

Revision ID: 0021_trading_terminals
Revises: 0020_research_evidence
Create Date: 2026-12-01

Additive. Six new tables, nullable attribution columns on four existing tables, one foreign key on
``strategy_assignments.gateway_id`` (checked first), one seed row (the existing ``primary`` gateway). No historical row
is rewritten, no account is bound, no risk policy is enforced, no execution route is activated.

* ``trading_terminals``           registry; REAL is representable but can never be installed (CHECK); guard: never
                                  deleted, id / role / environment / created_at immutable.
* ``terminal_account_bindings``   binding history; one live account per terminal and one live terminal per account
                                  (partial unique indexes); guard: never deleted, only ``unbound_at`` set once.
* ``account_risk_limits``         declared limits per account and scope (``ai_quant`` | ``ea``): per-trade risk,
                                  aggregate open risk, account drawdown, portfolio exposure; ``enforced`` is false by
                                  constraint (activation needs its own migration and decision). Append-only.
* ``execution_orders``            order events (idempotent: UNIQUE terminal, account, client order id, state).
* ``execution_deals``             deals (duplicate-proof: UNIQUE terminal, account, ticket). DEMO / LAB only.
* ``account_position_snapshots``  positions per account over time (UNIQUE terminal, account, observed_at).

The last four are append-only (``<table>_append_only`` / ``_no_truncate`` with ``techi_factory_append_only()``), so
``techi-dbroles`` grants SELECT / INSERT only. The downgrade refuses while any new table holds more than the seed, or
any new column is non-NULL, unless ``MAQ_ALLOW_DROP_TERMINALS=<count>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_trading_terminals"
down_revision: str | None = "0020_research_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TERMINALS = "trading_terminals"
BINDINGS = "terminal_account_bindings"
RISK = "account_risk_limits"
ORDERS = "execution_orders"
DEALS = "execution_deals"
SNAPSHOTS = "account_position_snapshots"
APPEND_ONLY = (RISK, ORDERS, DEALS, SNAPSHOTS)
NEW_TABLES = (TERMINALS, BINDINGS, *APPEND_ONLY)
NEW_COLUMNS = {
    "broker_accounts": ("broker_company",),
    "ea_trades": ("terminal_id", "account_id", "magic", "environment"),
    "ea_assignments": ("terminal_id", "account_id", "magic"),
    "signal_paper_trades": ("execution_source", "strategy_version_id"),
}
ALLOW_DROP = "MAQ_ALLOW_DROP_TERMINALS"
SEED_AT = datetime(
    2026, 12, 1, tzinfo=UTC
)  # deterministic: a copied database carries the identical seed

_TERMINAL_GUARD = """
CREATE FUNCTION techi_trading_terminals_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'trading_terminals: a terminal is never deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.role IS DISTINCT FROM OLD.role
       OR NEW.environment IS DISTINCT FROM OLD.environment OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'trading_terminals: id, role, environment and created_at never change'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""
_BINDING_GUARD = """
CREATE FUNCTION techi_terminal_account_bindings_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'terminal_account_bindings: the binding history is never deleted'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.unbound_at IS NOT NULL OR NEW.unbound_at IS NULL
       OR (NEW.id, NEW.terminal_id, NEW.account_id, NEW.bound_at, NEW.reason, NEW.recorded_by, NEW.audit_event_id)
          IS DISTINCT FROM
          (OLD.id, OLD.terminal_id, OLD.account_id, OLD.bound_at, OLD.reason, OLD.recorded_by, OLD.audit_event_id) THEN
        RAISE EXCEPTION 'terminal_account_bindings: only unbound_at may be set, once'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""


def _sqlite_rebuild(bind: sa.engine.Connection, table: str, change: Any) -> None:
    """SQLite cannot add or drop a foreign key in place: rebuild the table (``batch``) and re-create its triggers
    exactly as they were (the rebuild copies rows with INSERT, so append-only triggers are never bypassed)."""
    triggers = [r[0] for r in bind.execute(sa.text(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :t"), {"t": table})]  # fmt: skip
    with op.batch_alter_table(table, recreate="always") as batch:
        change(batch)
    for sql in triggers:
        op.execute(sql)


ATTRIBUTION_FKS = (
    ("terminal_id", TERMINALS, "terminal"),
    ("account_id", "broker_accounts", "account"),
)


def _fk(table: str, column: str = "id") -> sa.ForeignKey:
    return sa.ForeignKey(f"{table}.{column}")


def upgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    unknown = bind.execute(sa.text(
        "SELECT count(*) FROM strategy_assignments WHERE gateway_id <> 'primary'")).scalar_one()  # fmt: skip
    if unknown:
        raise ValueError(f"strategy_assignments holds {unknown} row(s) with a gateway other than 'primary': "
                         "register those terminals first (the foreign key would refuse them)")  # fmt: skip
    op.create_table(
        TERMINALS,
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("broker_name", sa.String(64), nullable=True),
        sa.Column("broker_server", sa.String(128), nullable=True),
        sa.Column("environment", sa.String(8), nullable=False),
        sa.Column("service", sa.String(64), nullable=True),
        sa.Column("installed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("role IN ('ai_quant', 'ea_scalping')", name="ck_trading_terminals_role"),
        sa.CheckConstraint(
            "environment IN ('demo', 'lab', 'real')", name="ck_trading_terminals_environment"
        ),
        sa.CheckConstraint(
            "environment <> 'real' OR installed = false", name="ck_trading_terminals_no_real"
        ),
        sa.CheckConstraint("length(id) BETWEEN 2 AND 32", name="ck_trading_terminals_id"),
    )
    op.create_table(
        BINDINGS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("terminal_id", sa.String(32), _fk(TERMINALS), nullable=False),
        sa.Column("account_id", sa.String(64), _fk("broker_accounts"), nullable=False),
        sa.Column("bound_at", TS, nullable=False),
        sa.Column("unbound_at", TS, nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("recorded_by", sa.String(64), nullable=True),
        sa.Column("audit_event_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("unbound_at IS NULL OR unbound_at > bound_at", name="ck_binding_window"),
    )
    op.create_index("uq_binding_live_terminal", BINDINGS, ["terminal_id"], unique=True,
                    postgresql_where=sa.text("unbound_at IS NULL"), sqlite_where=sa.text("unbound_at IS NULL"))  # fmt: skip
    op.create_index("uq_binding_live_account", BINDINGS, ["account_id"], unique=True,
                    postgresql_where=sa.text("unbound_at IS NULL"), sqlite_where=sa.text("unbound_at IS NULL"))  # fmt: skip
    op.create_table(
        RISK,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("account_id", sa.String(64), _fk("broker_accounts"), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("max_risk_per_trade", sa.Numeric(7, 6), nullable=False),
        sa.Column("max_open_risk", sa.Numeric(7, 6), nullable=False),
        sa.Column("max_account_drawdown", sa.Numeric(7, 6), nullable=False),
        sa.Column("max_exposure_lots", sa.Numeric(12, 2), nullable=False),
        sa.Column("max_positions", sa.Integer(), nullable=False),
        sa.Column("enforced", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("effective_from", TS, nullable=False),
        sa.Column("recorded_by", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("scope IN ('ai_quant', 'ea')", name="ck_risk_scope"),
        sa.CheckConstraint(
            "max_risk_per_trade > 0 AND max_risk_per_trade <= 0.05", name="ck_risk_per_trade"
        ),
        sa.CheckConstraint(
            "max_open_risk >= max_risk_per_trade AND max_open_risk <= 0.2", name="ck_risk_open"
        ),
        sa.CheckConstraint(
            "max_account_drawdown > 0 AND max_account_drawdown <= 0.5", name="ck_risk_drawdown"
        ),
        sa.CheckConstraint("max_exposure_lots > 0", name="ck_risk_exposure"),
        sa.CheckConstraint("max_positions BETWEEN 1 AND 50", name="ck_risk_positions"),
        sa.CheckConstraint(
            "enforced = false", name="ck_risk_not_enforced"
        ),  # no automatic activation (0021)
    )
    op.create_index(
        "ix_account_risk_limits_account", RISK, ["account_id", "scope", "effective_from"]
    )
    common = [
        sa.Column("terminal_id", sa.String(32), _fk(TERMINALS), nullable=False),
        sa.Column("account_id", sa.String(64), _fk("broker_accounts"), nullable=False),
    ]
    op.create_table(
        ORDERS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        *[c.copy() for c in common],
        sa.Column("client_order_id", sa.String(64), nullable=False),
        sa.Column("ticket", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("volume", sa.Numeric(18, 4), nullable=False),
        sa.Column("price", sa.Numeric(18, 6), nullable=True),
        sa.Column("magic", sa.BigInteger(), nullable=True),
        sa.Column("strategy_version_id", sa.String(64), nullable=True),
        sa.Column("execution_source", sa.String(24), nullable=False),
        sa.Column("environment", sa.String(8), nullable=False),
        sa.Column("portfolio_id", sa.String(64), _fk("ea_portfolios"), nullable=True),
        sa.Column("event_at", TS, nullable=False),
        sa.Column("raw", JSON_TYPE, nullable=False),
        sa.UniqueConstraint("terminal_id", "account_id", "client_order_id", "state", name="uq_execution_orders_event"),
        sa.CheckConstraint("state IN ('requested','placed','filled','cancelled','rejected','expired')",
                           name="ck_execution_orders_state"),
        sa.CheckConstraint("side IN ('buy','sell')", name="ck_execution_orders_side"),
        sa.CheckConstraint("volume > 0", name="ck_execution_orders_volume"),
        sa.CheckConstraint("execution_source IN ('strategy_router','ea')", name="ck_execution_orders_source"),
        sa.CheckConstraint("environment IN ('demo','lab')", name="ck_execution_orders_environment"),
    )  # fmt: skip
    op.create_table(
        DEALS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        *[c.copy() for c in common],
        sa.Column("ticket", sa.BigInteger(), nullable=False),
        sa.Column("order_ticket", sa.BigInteger(), nullable=True),
        sa.Column("position_id", sa.String(64), nullable=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("entry", sa.String(5), nullable=False),
        sa.Column("volume", sa.Numeric(18, 4), nullable=False),
        sa.Column("price", sa.Numeric(18, 6), nullable=False),
        sa.Column("profit", sa.Numeric(18, 2), nullable=False),
        sa.Column("commission", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("swap", sa.Numeric(18, 2), nullable=False, server_default="0"),
        sa.Column("magic", sa.BigInteger(), nullable=True),
        sa.Column("strategy_version_id", sa.String(64), nullable=True),
        sa.Column("execution_source", sa.String(24), nullable=True),
        sa.Column("environment", sa.String(8), nullable=False),
        sa.Column("portfolio_id", sa.String(64), _fk("ea_portfolios"), nullable=True),
        sa.Column("time_utc", TS, nullable=False),
        sa.Column("recorded_at", TS, nullable=False),
        sa.Column("raw", JSON_TYPE, nullable=False),
        sa.UniqueConstraint("terminal_id", "account_id", "ticket", name="uq_execution_deals_ticket"),
        sa.CheckConstraint("side IN ('buy','sell')", name="ck_execution_deals_side"),
        sa.CheckConstraint("entry IN ('in','out','inout')", name="ck_execution_deals_entry"),
        sa.CheckConstraint("volume > 0", name="ck_execution_deals_volume"),
        sa.CheckConstraint("execution_source IS NULL OR execution_source IN ('strategy_router','ea','manual')",
                           name="ck_execution_deals_source"),
        sa.CheckConstraint("environment IN ('demo','lab')", name="ck_execution_deals_environment"),
    )  # fmt: skip
    op.create_index("ix_execution_deals_account_time", DEALS, ["account_id", "time_utc"])
    op.create_index("ix_execution_deals_strategy_time", DEALS, ["strategy_version_id", "time_utc"])
    op.create_index("ix_execution_deals_magic", DEALS, ["terminal_id", "magic"])
    op.create_table(
        SNAPSHOTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        *[c.copy() for c in common],
        sa.Column("observed_at", TS, nullable=False),
        sa.Column("balance", sa.Numeric(18, 2), nullable=True),
        sa.Column("equity", sa.Numeric(18, 2), nullable=True),
        sa.Column("margin", sa.Numeric(18, 2), nullable=True),
        sa.Column("positions", JSON_TYPE, nullable=False),
        sa.Column("positions_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint(
            "terminal_id", "account_id", "observed_at", name="uq_account_position_snapshot"
        ),
    )
    op.create_index("ix_account_position_snapshots", SNAPSHOTS, ["account_id", "observed_at"])
    # attribution columns on existing tables: nullable, never back-filled
    op.add_column("broker_accounts", sa.Column("broker_company", sa.String(128), nullable=True))
    for table in ("ea_trades", "ea_assignments"):
        op.add_column(table, sa.Column("terminal_id", sa.String(32), nullable=True))
        op.add_column(table, sa.Column("account_id", sa.String(64), nullable=True))
        op.add_column(table, sa.Column("magic", sa.BigInteger(), nullable=True))
        if not postgres:
            _sqlite_rebuild(bind, table, lambda batch, table=table: [
                batch.create_foreign_key(f"fk_{table}_{suffix}", target, [column], ["id"])
                for column, target, suffix in ATTRIBUTION_FKS])  # fmt: skip
    if not postgres:
        _sqlite_rebuild(bind, "strategy_assignments", lambda batch: batch.create_foreign_key(
            "fk_strategy_assignments_terminal", TERMINALS, ["gateway_id"], ["id"]))  # fmt: skip
    op.add_column("ea_trades", sa.Column("environment", sa.String(8), nullable=True))
    op.add_column(
        "signal_paper_trades", sa.Column("execution_source", sa.String(24), nullable=True)
    )
    op.add_column(
        "signal_paper_trades", sa.Column("strategy_version_id", sa.String(64), nullable=True)
    )
    op.create_index("uq_ea_assignment_live_magic", "ea_assignments", ["terminal_id", "magic"], unique=True,
                    postgresql_where=sa.text("magic IS NOT NULL AND status = 'active'"),
                    sqlite_where=sa.text("magic IS NOT NULL AND status = 'active'"))  # fmt: skip
    bind.execute(sa.text(
        "INSERT INTO trading_terminals (id, role, label, environment, service, installed, created_at) "
        "VALUES ('primary', 'ai_quant', 'AI Quant MT5 gateway', 'demo', 'mt5', true, :at)"), {"at": SEED_AT})  # fmt: skip
    if postgres:
        for table in ("ea_trades", "ea_assignments"):
            op.create_foreign_key(f"fk_{table}_terminal", table, TERMINALS, ["terminal_id"], ["id"])
            op.create_foreign_key(
                f"fk_{table}_account", table, "broker_accounts", ["account_id"], ["id"]
            )
        op.create_check_constraint(
            "ck_ea_trades_environment", "ea_trades", "environment IN ('demo', 'lab')"
        )
        op.create_foreign_key("fk_strategy_assignments_terminal", "strategy_assignments", TERMINALS,
                              ["gateway_id"], ["id"])  # fmt: skip
        op.execute(_TERMINAL_GUARD)
        op.execute(f"CREATE TRIGGER {TERMINALS}_guard BEFORE UPDATE OR DELETE ON {TERMINALS} "
                   "FOR EACH ROW EXECUTE FUNCTION techi_trading_terminals_guard()")  # fmt: skip
        op.execute(_BINDING_GUARD)
        op.execute(f"CREATE TRIGGER {BINDINGS}_guard BEFORE UPDATE OR DELETE ON {BINDINGS} "
                   "FOR EACH ROW EXECUTE FUNCTION techi_terminal_account_bindings_guard()")  # fmt: skip
        for table in APPEND_ONLY:
            op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                       "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
            op.execute(f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                       "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
        return
    for table in (TERMINALS, BINDINGS):
        op.execute(f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
                   f"BEGIN SELECT RAISE(ABORT, '{table} rows are never deleted'); END")  # fmt: skip
    op.execute(f"CREATE TRIGGER {TERMINALS}_immutable BEFORE UPDATE OF id, role, environment, created_at ON {TERMINALS} "
               f"BEGIN SELECT RAISE(ABORT, '{TERMINALS}: id, role, environment and created_at never change'); END")  # fmt: skip
    op.execute(f"CREATE TRIGGER {BINDINGS}_unbind_once BEFORE UPDATE ON {BINDINGS} "
               "WHEN OLD.unbound_at IS NOT NULL OR NEW.unbound_at IS NULL OR NEW.account_id IS NOT OLD.account_id "
               "OR NEW.terminal_id IS NOT OLD.terminal_id OR NEW.bound_at IS NOT OLD.bound_at "
               f"BEGIN SELECT RAISE(ABORT, '{BINDINGS}: only unbound_at may be set, once'); END")  # fmt: skip
    for table in APPEND_ONLY:
        for verb in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                       f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")  # fmt: skip


def downgrade() -> None:
    bind = op.get_bind()
    counts = {
        t: bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one()  # noqa: S608 (constants)
        for t in NEW_TABLES
    }
    counts[TERMINALS] -= 1  # the seed
    for table, columns in NEW_COLUMNS.items():
        for column in columns:
            counts[f"{table}.{column}"] = bind.execute(
                sa.text(f"SELECT count(*) FROM {table} WHERE {column} IS NOT NULL")  # noqa: S608 (constants)
            ).scalar_one()
    total = sum(counts.values())
    if total and os.environ.get(ALLOW_DROP) != str(total):
        held = {k: v for k, v in counts.items() if v}
        raise ValueError(f"0021 holds {total} value(s) the downgrade would drop ({held}): export them first, then "
                         f"confirm with {ALLOW_DROP}={total}")  # fmt: skip
    postgres = bind.dialect.name == "postgresql"
    op.drop_index("uq_ea_assignment_live_magic", table_name="ea_assignments")
    if postgres:
        op.drop_constraint(
            "fk_strategy_assignments_terminal", "strategy_assignments", type_="foreignkey"
        )
        op.drop_constraint("ck_ea_trades_environment", "ea_trades", type_="check")
        for table in ("ea_trades", "ea_assignments"):
            op.drop_constraint(f"fk_{table}_terminal", table, type_="foreignkey")
            op.drop_constraint(f"fk_{table}_account", table, type_="foreignkey")
    if not postgres:  # columns with a foreign key and the gateway key: rebuild, triggers re-created
        for table in ("ea_trades", "ea_assignments"):
            _sqlite_rebuild(bind, table, lambda batch, table=table: [
                *[batch.drop_constraint(f"fk_{table}_{suffix}", type_="foreignkey") for _, _, suffix in ATTRIBUTION_FKS],
                *[batch.drop_column(c) for c in NEW_COLUMNS[table]]])  # fmt: skip
        _sqlite_rebuild(bind, "strategy_assignments", lambda batch: batch.drop_constraint(
            "fk_strategy_assignments_terminal", type_="foreignkey"))  # fmt: skip
    for table, columns in NEW_COLUMNS.items():
        if not postgres and table in ("ea_trades", "ea_assignments"):
            continue
        for column in columns:  # native DROP COLUMN (no table rebuild: existing triggers stay)
            if postgres:
                op.drop_column(table, column)
            else:
                op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    for table in (SNAPSHOTS, DEALS, ORDERS, RISK, BINDINGS, TERMINALS):
        op.drop_table(table)
    if postgres:
        op.execute("DROP FUNCTION IF EXISTS techi_trading_terminals_guard()")
        op.execute("DROP FUNCTION IF EXISTS techi_terminal_account_bindings_guard()")
