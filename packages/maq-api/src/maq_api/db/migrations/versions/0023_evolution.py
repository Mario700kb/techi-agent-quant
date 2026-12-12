"""SF2 (Strategy Factory 2.0): the screening job kind and the append-only population store

Revision ID: 0023_evolution
Revises: 0022_campaign_jobs
Create Date: 2026-12-12

1. ``research_jobs.kind`` also allows ``screen`` (a batched exploratory screening job, ``maq_api.research.jobs``
   ``ScreenJob``). Screening results stay on the job row: they are never imported as research evidence and never a
   gate verdict. Only the CHECK constraint changes (PostgreSQL: DROP / ADD CONSTRAINT; SQLite: the table is rebuilt
   and its 0019 guard triggers are re-created exactly).
2. ``evolution_members``: one row per unique candidate hypothesis a campaign evaluated (screened, errored or invalid
   is never stored: only evaluated hypotheses), with its canonical spec, identity, origin, parents, niche, screening
   metrics and objectives. UNIQUE (campaign_key, member_key): a hypothesis is screened once per campaign.
3. ``evolution_generations``: one row per completed generation: the population (member ids with rank), the
   trial-ledger snapshot and statistics; and one row per finalist freeze / selection look (``kind``).

Both tables are append-only (the 0010 function ``techi_factory_append_only()`` on PostgreSQL; RAISE(ABORT) triggers
on SQLite). The downgrade refuses while either table holds a row, or ``research_jobs`` holds a ``screen`` job, unless
``MAQ_ALLOW_DROP_EVOLUTION=<members>+<generations>+<screen jobs>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023_evolution"
down_revision: str | None = "0022_campaign_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
JOBS = "research_jobs"
MEMBERS = "evolution_members"
GENERATIONS = "evolution_generations"
ALLOW_DROP = "MAQ_ALLOW_DROP_EVOLUTION"
KINDS_BEFORE = ("backtest", "ea_build")
KINDS_AFTER = ("backtest", "ea_build", "screen")
ORIGINS = ("random", "mutation", "crossover", "immigrant", "hypothesis", "ai_seed", "director_seed")
GENERATION_KINDS = ("generation", "finalists", "selection")
# 0019: the guarded columns and message of research_jobs (re-created after a SQLite rebuild)
IMMUTABLE = ("id", "kind", "spec", "spec_sha256", "created_by", "created_at")
JOBS_MESSAGE = "research_jobs: the identity and specification of a job never change; rows are never deleted"


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _set_job_kinds(kinds: Sequence[str]) -> None:
    check = f"kind IN ({_in(kinds)})"
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"ALTER TABLE {JOBS} DROP CONSTRAINT ck_research_jobs_kind")
        op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT ck_research_jobs_kind CHECK ({check})")
        return
    op.execute("DROP TRIGGER IF EXISTS research_jobs_no_update")
    op.execute("DROP TRIGGER IF EXISTS research_jobs_no_delete")
    with op.batch_alter_table(JOBS, recreate="always") as batch:
        batch.drop_constraint("ck_research_jobs_kind", type_="check")
        batch.create_check_constraint("ck_research_jobs_kind", check)
    op.execute(
        f"CREATE TRIGGER research_jobs_no_update BEFORE UPDATE OF {', '.join(IMMUTABLE)} "
        f"ON {JOBS} BEGIN SELECT RAISE(ABORT, '{JOBS_MESSAGE}'); END"
    )
    op.execute(
        f"CREATE TRIGGER research_jobs_no_delete BEFORE DELETE ON {JOBS} "
        f"BEGIN SELECT RAISE(ABORT, '{JOBS_MESSAGE}'); END"
    )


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
    _set_job_kinds(KINDS_AFTER)
    op.create_table(
        MEMBERS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_key", sa.String(64), nullable=False),
        sa.Column("member_key", sa.String(64), nullable=False),  # the canonical rule fingerprint
        sa.Column("version_id", sa.String(64), nullable=False),  # StrategySpec.version_id() of the spec
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("niche", sa.String(200), nullable=False),
        sa.Column("parents", JSON_TYPE, nullable=False),
        sa.Column("spec", JSON_TYPE, nullable=False),
        sa.Column("candidate", JSON_TYPE, nullable=True),
        sa.Column("screen_job_id", sa.String(64), sa.ForeignKey("research_jobs.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("metrics", JSON_TYPE, nullable=True),
        sa.Column("objectives", JSON_TYPE, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("campaign_key", "member_key", name="uq_evolution_members_campaign_member"),
        sa.CheckConstraint(f"origin IN ({_in(ORIGINS)})", name="ck_evolution_members_origin"),
        sa.CheckConstraint("status IN ('screened', 'error')", name="ck_evolution_members_status"),
    )
    op.create_index("ix_evolution_members_campaign", MEMBERS, ["campaign_key", "generation"])
    op.create_index("ix_evolution_members_member", MEMBERS, ["member_key"])
    op.create_table(
        GENERATIONS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("campaign_key", sa.String(64), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("seed", sa.String(64), nullable=False),
        sa.Column("population", JSON_TYPE, nullable=False),
        sa.Column("ledger", JSON_TYPE, nullable=False),
        sa.Column("stats", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("campaign_key", "generation", "kind", name="uq_evolution_generations_step"),
        sa.CheckConstraint(f"kind IN ({_in(GENERATION_KINDS)})", name="ck_evolution_generations_kind"),
    )
    op.create_index("ix_evolution_generations_campaign", GENERATIONS, ["campaign_key"])
    _append_only(MEMBERS)
    _append_only(GENERATIONS)


def downgrade() -> None:
    bind = op.get_bind()
    members = bind.execute(sa.text(f"SELECT count(*) FROM {MEMBERS}")).scalar_one()  # noqa: S608
    generations = bind.execute(sa.text(f"SELECT count(*) FROM {GENERATIONS}")).scalar_one()  # noqa: S608
    screens = bind.execute(sa.text(f"SELECT count(*) FROM {JOBS} WHERE kind = 'screen'")).scalar_one()  # noqa: S608
    if (members or generations or screens) and os.environ.get(ALLOW_DROP) != f"{members}+{generations}+{screens}":
        raise ValueError(
            f"the evolution store holds {members} member(s), {generations} generation(s) and {screens} screen job(s): "
            f"export them first, then confirm with {ALLOW_DROP}={members}+{generations}+{screens}"
        )
    if screens:  # research_jobs rows are never deleted: the kind constraint cannot be narrowed with screen jobs
        raise ValueError("research_jobs holds screen jobs (never deleted): the 0023 downgrade cannot restore 0022")
    op.drop_index("ix_evolution_generations_campaign", table_name=GENERATIONS)
    op.drop_table(GENERATIONS)
    op.drop_index("ix_evolution_members_member", table_name=MEMBERS)
    op.drop_index("ix_evolution_members_campaign", table_name=MEMBERS)
    op.drop_table(MEMBERS)
    _set_job_kinds(KINDS_BEFORE)
