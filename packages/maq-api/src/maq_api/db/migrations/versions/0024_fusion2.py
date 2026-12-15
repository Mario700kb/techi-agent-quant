"""AI Fusion 2.0 (v03.23.0): local entry plans, the isolated shadow ledger and their append-only event log

Revision ID: 0024_fusion2
Revises: 0023_evolution
Create Date: 2026-12-15

Additive only: four new tables, no existing table, row or constraint changes. All of them stay empty until the
operator starts an experiment (``maq_api.fusion2``). ``fusion2_events`` is append-only (the 0010 function on
PostgreSQL, RAISE(ABORT) triggers on SQLite). The downgrade refuses while any of the tables holds a row unless
``MAQ_ALLOW_DROP_FUSION2=<experiments>+<plans>+<positions>+<events>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024_fusion2"
down_revision: str | None = "0023_evolution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
EXPERIMENTS, PLANS, POSITIONS, EVENTS = (
    "shadow_experiments",
    "ai_trade_plans",
    "shadow_positions",
    "fusion2_events",
)
TABLES = (EXPERIMENTS, PLANS, POSITIONS, EVENTS)
ALLOW_DROP = "MAQ_ALLOW_DROP_FUSION2"
PLAN_STATES = ("CREATED", "VALIDATED", "ARMED", "TRIGGERED", "EXECUTED", "REJECTED", "EXPIRED", "INVALIDATED",
               "CANCELLED")  # fmt: skip
ACTIVE = "state IN ('CREATED', 'VALIDATED', 'ARMED', 'TRIGGERED')"


def _text(name: str, size: int, null: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(size), nullable=null)


def _float(name: str, null: bool = False) -> sa.Column[float]:
    return sa.Column(name, sa.Float(), nullable=null)


def _ts(name: str, null: bool = False) -> sa.Column[object]:
    return sa.Column(name, TS, nullable=null)


def _append_only(table: str) -> None:
    if op.get_bind().dialect.name == "postgresql":  # techi_factory_append_only() exists since 0010
        op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
        op.execute(f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION techi_factory_append_only()")  # fmt: skip
        return
    for verb in ("UPDATE", "DELETE"):
        op.execute(f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                   f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")  # fmt: skip


def upgrade() -> None:
    op.create_table(
        EXPERIMENTS,
        sa.Column("key", sa.String(64), primary_key=True),
        _text("kind", 16), sa.Column("protocol", JSON_TYPE, nullable=False), _text("protocol_sha256", 64),
        _text("status", 12), _ts("observation_start"), _text("data_use_reference", 255), _text("started_by", 64, True),
        _ts("stopped_at", True), _text("stop_reason", 255, True), _ts("created_at"),
        sa.CheckConstraint("status IN ('running', 'stopped')", name="ck_shadow_experiments_status"),
        sa.CheckConstraint("kind IN ('exit_pair', 'entry_plan')", name="ck_shadow_experiments_kind"),
    )  # fmt: skip
    op.create_table(
        PLANS,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("experiment_key", sa.String(64), sa.ForeignKey(f"{EXPERIMENTS}.key"), nullable=False),
        _text("analysis_id", 64), _text("run_id", 64), _text("fusion_decision_id", 64, True), _text("instrument", 32),
        _text("profile", 16), _text("side", 4), _text("entry_type", 8), sa.Column("body", JSON_TYPE, nullable=False),
        _text("body_sha256", 64), _ts("valid_from"), _ts("valid_until"), _text("state", 12),
        sa.Column("state_version", sa.Integer(), nullable=False), _text("reason", 255, True), _ts("armed_at", True),
        _ts("last_observed_at", True), _float("max_gap_seconds", True), _ts("created_at"), _ts("updated_at"),
        sa.UniqueConstraint("experiment_key", "run_id", name="uq_ai_trade_plans_run"),
        sa.CheckConstraint("state IN ({})".format(", ".join(f"'{s}'" for s in PLAN_STATES)),
                           name="ck_ai_trade_plans_state"),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_ai_trade_plans_side"),
        sa.CheckConstraint("instrument = 'XAUUSD'", name="ck_ai_trade_plans_instrument"),
        sa.CheckConstraint("state_version >= 1", name="ck_ai_trade_plans_version"),
    )  # fmt: skip
    op.create_index("uq_ai_trade_plans_one_active", PLANS, ["experiment_key", "instrument"], unique=True,
                    postgresql_where=sa.text(ACTIVE), sqlite_where=sa.text(ACTIVE))  # fmt: skip
    op.create_table(
        POSITIONS,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("experiment_key", sa.String(64), sa.ForeignKey(f"{EXPERIMENTS}.key"), nullable=False),
        _text("arm", 8), _text("pair_id", 64), _text("instrument", 32), _text("side", 4), _float("volume"),
        _float("entry_price"), _float("initial_stop"), _float("stop"), _float("take_profit", True),
        _float("initial_risk"), _float("money_per_price"), _ts("opened_at"), _ts("expires_at"), _text("status", 8),
        sa.Column("state_version", sa.Integer(), nullable=False),
        sa.Column("breakeven_done", sa.Boolean(), nullable=False), _ts("stop_moved_at", True),
        _float("best_price", True), _float("worst_price", True), _ts("last_observed_at", True),
        _float("max_gap_seconds", True), _float("exit_price", True), _ts("closed_at", True),
        _text("close_reason", 24, True), _float("gross", True), _float("net", True), _float("realized_r", True),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.UniqueConstraint("experiment_key", "arm", "pair_id", name="uq_shadow_positions_pair"),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_shadow_positions_side"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_shadow_positions_status"),
        sa.CheckConstraint("volume > 0 AND initial_risk > 0", name="ck_shadow_positions_size"),
        sa.CheckConstraint("(side = 'BUY' AND stop >= initial_stop) OR (side = 'SELL' AND stop <= initial_stop)",
                           name="ck_shadow_positions_stop_never_widened"),
    )  # fmt: skip
    op.create_index("ix_shadow_positions_status", POSITIONS, ["experiment_key", "status"])
    op.create_table(
        EVENTS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _text("entity_kind", 16), _text("entity_id", 64), sa.Column("seq", sa.Integer(), nullable=False),
        _text("event", 48), _ts("at"), sa.Column("details", JSON_TYPE, nullable=True),
        sa.UniqueConstraint("entity_kind", "entity_id", "seq", name="uq_fusion2_events_seq"),
        sa.CheckConstraint("entity_kind IN ('experiment', 'plan', 'position', 'measurement')",
                           name="ck_fusion2_events_kind"),
    )  # fmt: skip
    op.create_index("ix_fusion2_events_at", EVENTS, ["at"])
    _append_only(EVENTS)


def downgrade() -> None:
    bind = op.get_bind()
    counts = [bind.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES]  # noqa: S608
    expected = "+".join(str(n) for n in counts)
    if any(counts) and os.environ.get(ALLOW_DROP) != expected:
        raise ValueError(f"the AI Fusion 2.0 tables hold rows ({expected}): export them first, then confirm with "
                         f"{ALLOW_DROP}={expected}")  # fmt: skip
    for table in reversed(TABLES):
        op.drop_table(table)
