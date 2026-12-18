"""Scalping Experimental PAPER (v03.26.0): an isolated virtual account, its days, positions and append-only events

Revision ID: 0026_scalping_paper
Revises: 0025_nvidia_agent
Create Date: 2026-12-19

Additive only: five new tables, no existing table, row or constraint changes. All of them stay empty until the operator
activates the engine (``maq_api.scalping``).

Rules the database keeps itself: at most five active slots, one position per signal, every open position has a stop and a
target, the plan and the protection of a position never change, a day's baseline never changes and a tripped breaker never
resets, nothing is deleted.

The downgrade refuses while any of the tables holds a row unless
``MAQ_ALLOW_DROP_SCALPING=<account>+<experiments>+<days>+<positions>+<events>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026_scalping_paper"
down_revision: str | None = "0025_nvidia_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
ACCOUNT, EXPERIMENTS, DAYS, POSITIONS, EVENTS = (
    "scalp_account",
    "scalp_experiments",
    "scalp_days",
    "scalp_positions",
    "scalp_events",
)
TABLES = (ACCOUNT, EXPERIMENTS, DAYS, POSITIONS, EVENTS)
ALLOW_DROP = "MAQ_ALLOW_DROP_SCALPING"
ACTIVE = "status IN ('reserved', 'open')"
PLAN = ("experiment_id", "signal_id", "strategy", "instrument", "side", "slot", "volume", "stop_distance",
        "target_distance", "risk_money", "reward_risk", "money_per_price", "margin", "signal_bid", "signal_ask",
        "signal_quote_time", "reserved_at", "reserve_expires_at")  # fmt: skip
FILL = ("entry_price", "stop_loss", "take_profit", "opened_at", "expires_at")
RESULT = ("status", "exit_price", "closed_at", "close_reason", "gross", "commission", "net", "evidence")


def _text(name: str, size: int, null: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(size), nullable=null)


def _float(name: str, null: bool = False) -> sa.Column[float]:
    return sa.Column(name, sa.Float(), nullable=null)


def _ts(name: str, null: bool = False) -> sa.Column[object]:
    return sa.Column(name, TS, nullable=null)


def _json(name: str, null: bool = False) -> sa.Column[object]:
    return sa.Column(name, JSON_TYPE, nullable=null)


def _changed(names: Sequence[str], distinct: str) -> str:
    return " OR ".join(f"NEW.{n} {distinct} OLD.{n}" for n in names)


def _guards(distinct: str) -> dict[str, str]:
    """table -> the condition under which an UPDATE is refused."""
    return {
        DAYS: f"{_changed(('day', 'baseline_equity', 'created_at'), distinct)} OR (OLD.breaker_at IS NOT NULL AND "
              f"({_changed(('breaker_at', 'breaker_equity'), distinct)}))",
        POSITIONS: f"{_changed(PLAN, distinct)} OR (OLD.status <> 'reserved' AND ({_changed(FILL, distinct)})) OR "
                   f"(OLD.status IN ('closed', 'cancelled') AND ({_changed(RESULT, distinct)})) OR "
                   "(OLD.status = 'open' AND NEW.status NOT IN ('open', 'closed'))",
    }  # fmt: skip


def _triggers() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table, condition in _guards("IS DISTINCT FROM").items():
            op.execute(f"CREATE FUNCTION techi_{table}_guard() RETURNS trigger LANGUAGE plpgsql "
                       f"SET search_path = pg_catalog AS $$ BEGIN IF {condition} THEN RAISE EXCEPTION "
                       f"'{table}: a frozen field cannot change' USING ERRCODE = 'insufficient_privilege'; END IF; "
                       "RETURN NEW; END $$")  # fmt: skip
            op.execute(f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON {table} FOR EACH ROW "
                       f"EXECUTE FUNCTION techi_{table}_guard()")  # fmt: skip
        for table in TABLES:  # techi_factory_append_only() exists since 0010
            # the role tool finds append-only tables by this trigger name (deploy/techi_ops/dbroles.py)
            name, verbs = (("append_only", "UPDATE OR DELETE") if table in (EXPERIMENTS, EVENTS)
                           else ("no_delete", "DELETE"))  # fmt: skip
            op.execute(f"CREATE TRIGGER {table}_{name} BEFORE {verbs} ON {table} "
                       "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
            op.execute(f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                       "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
        return
    for table, condition in _guards("IS NOT").items():
        op.execute(f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON {table} WHEN {condition} "
                   f"BEGIN SELECT RAISE(ABORT, '{table}: a frozen field cannot change'); END")  # fmt: skip
    for table in TABLES:
        for verb in ("UPDATE", "DELETE") if table in (EXPERIMENTS, EVENTS) else ("DELETE",):
            op.execute(f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                       f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")  # fmt: skip


def upgrade() -> None:
    op.create_table(
        ACCOUNT,
        sa.Column("key", sa.String(16), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        _text("status", 8), _text("status_reason", 255, True), _ts("status_at"),
        sa.Column("flatten_requested", sa.Boolean(), nullable=False),
        _float("initial_balance"), _float("balance"), _float("peak_balance"), _text("experiment_id", 64, True),
        _ts("created_at"),
        sa.CheckConstraint("key = 'xauusd-paper'", name="ck_scalp_account_single"),
        sa.CheckConstraint("status IN ('off', 'running', 'stopped', 'halted')", name="ck_scalp_account_status"),
        sa.CheckConstraint("status <> 'running' OR (experiment_id IS NOT NULL AND flatten_requested = false)",
                           name="ck_scalp_account_running"),
    )  # fmt: skip
    op.create_table(
        EXPERIMENTS,
        sa.Column("id", sa.String(64), primary_key=True),
        _json("protocol"), _text("protocol_sha256", 64), _json("config"), _text("config_sha256", 64),
        _json("eligibility"), _text("data_use_reference", 255), _text("activated_by", 64, True), _ts("activated_at"),
    )  # fmt: skip
    op.create_table(
        DAYS,
        sa.Column("day", sa.String(10), primary_key=True),
        _float("baseline_equity"), _ts("created_at"), _ts("breaker_at", True), _float("breaker_equity", True),
        sa.CheckConstraint("baseline_equity > 0", name="ck_scalp_days_baseline"),
    )  # fmt: skip
    op.create_table(
        POSITIONS,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("experiment_id", sa.String(64), sa.ForeignKey(f"{EXPERIMENTS}.id"), nullable=False),
        _text("signal_id", 64), _text("strategy", 32), _text("instrument", 16), _text("side", 4), _text("status", 10),
        sa.Column("slot", sa.Integer(), nullable=False),
        _float("volume"), _float("stop_distance"), _float("target_distance"), _float("risk_money"),
        _float("reward_risk"), _float("money_per_price"), _float("margin"), _float("signal_bid"),
        _float("signal_ask"), _ts("signal_quote_time"), _ts("reserved_at"), _ts("reserve_expires_at"),
        _float("entry_bid", True), _float("entry_ask", True), _ts("entry_quote_time", True),
        _float("entry_quote_age", True), _float("entry_price", True), _float("stop_loss", True),
        _float("take_profit", True), _ts("opened_at", True), _ts("expires_at", True),
        _float("last_bid", True), _float("last_ask", True), _ts("last_observed_at", True), _float("max_gap_seconds"),
        sa.Column("observations", sa.Integer(), nullable=False), _float("best_price", True),
        _float("worst_price", True),
        _float("exit_price", True), _ts("closed_at", True), _text("close_reason", 32, True), _float("gross", True),
        _float("commission", True), _float("net", True), _text("evidence", 16, True), _json("details", True),
        sa.UniqueConstraint("signal_id", name="uq_scalp_positions_signal"),
        sa.CheckConstraint("instrument = 'XAUUSD'", name="ck_scalp_positions_instrument"),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_scalp_positions_side"),
        sa.CheckConstraint("status IN ('reserved', 'open', 'closed', 'cancelled')",
                           name="ck_scalp_positions_status"),
        sa.CheckConstraint("slot BETWEEN 1 AND 5", name="ck_scalp_positions_slot"),
        sa.CheckConstraint("volume > 0 AND risk_money > 0 AND money_per_price > 0 AND stop_distance > 0 "
                           "AND target_distance > 0 AND reward_risk >= 1", name="ck_scalp_positions_plan"),
        sa.CheckConstraint("status IN ('reserved', 'cancelled') OR (entry_price IS NOT NULL AND opened_at IS NOT NULL "
                           "AND stop_loss IS NOT NULL AND take_profit IS NOT NULL AND expires_at > opened_at AND "
                           "((side = 'BUY' AND stop_loss < entry_price AND take_profit > entry_price) OR "
                           "(side = 'SELL' AND stop_loss > entry_price AND take_profit < entry_price)))",
                           name="ck_scalp_positions_protected"),
        sa.CheckConstraint("status <> 'closed' OR (exit_price IS NOT NULL AND net IS NOT NULL AND closed_at IS NOT "
                           "NULL AND close_reason IS NOT NULL)", name="ck_scalp_positions_closed"),
    )  # fmt: skip
    op.create_index("uq_scalp_positions_active_slot", POSITIONS, ["slot"], unique=True,
                    postgresql_where=sa.text(ACTIVE), sqlite_where=sa.text(ACTIVE))  # fmt: skip
    op.create_index("ix_scalp_positions_status", POSITIONS, ["status"])
    op.create_index("ix_scalp_positions_reserved_at", POSITIONS, ["reserved_at"])
    op.create_index("ix_scalp_positions_closed_at", POSITIONS, ["closed_at"])
    op.create_table(
        EVENTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _ts("at"), _text("kind", 16), _text("event", 48), _text("entity_id", 64, True), _text("code", 48, True),
        _json("details", True),
    )  # fmt: skip
    op.create_index("ix_scalp_events_kind_id", EVENTS, ["kind", "id"])
    _triggers()


def downgrade() -> None:
    bind = op.get_bind()
    counts = [bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES]  # noqa: S608
    expected = "+".join(str(n) for n in counts)
    if any(counts) and os.environ.get(ALLOW_DROP) != expected:
        raise ValueError(f"the scalping tables hold rows ({expected}): export them first, then confirm with "
                         f"{ALLOW_DROP}={expected}")  # fmt: skip
    for table in (EVENTS, POSITIONS, DAYS, EXPERIMENTS, ACCOUNT):
        op.drop_table(table)
    if bind.dialect.name == "postgresql":
        for table in (DAYS, POSITIONS):
            op.execute(f"DROP FUNCTION techi_{table}_guard()")
