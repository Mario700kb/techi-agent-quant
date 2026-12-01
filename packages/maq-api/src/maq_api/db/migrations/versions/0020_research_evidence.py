"""A4-1 research evidence: issued packages, sealed evidence, its trades and legacy archives (append-only)

Revision ID: 0020_research_evidence
Revises: 0019_research_jobs
Create Date: 2026-12-01

Additive only: four new tables, no change to an existing table, row, trigger or setting. Nothing here activates
promotion, execution or trading; no row is inserted.

* ``research_package_issues``   a ``techi-windows-test-package/1`` the importer accepts native evidence for: package
                                id, one-time nonce, package and manifest sha256, EX5, hold-out boundary.
* ``research_evidence``         one validated ``techi-research-evidence/1`` bundle (``docker_engine`` or
                                ``mt5_native_tester``): identity, engine, dataset, metrics, the engineering /
                                financial / eligibility verdicts and the content-addressed reference of the raw
                                bundle. ``promotion_eligible`` is false by constraint: evidence is a record, never a
                                permission.
* ``research_evidence_trades``  the bundle's ``trades.csv`` rows, values kept as the exact strings.
* ``research_legacy_evidence``  archives that predate the contract (W8 S01/S02): ``LEGACY_UNVERIFIED``, never
                                learning- or promotion-eligible (constraints), kept apart from accepted evidence.

All four are append-only: the 0010 function ``techi_factory_append_only()`` refuses UPDATE, DELETE and TRUNCATE on
PostgreSQL through triggers named ``<table>_append_only`` / ``<table>_no_truncate``, so ``techi-dbroles apply`` grants
the application role SELECT and INSERT only, with no new privilege. SQLite gets RAISE(ABORT) triggers.

The downgrade refuses while any of the tables holds a row unless
``MAQ_ALLOW_DROP_RESEARCH_EVIDENCE=<issues>+<evidence>+<trades>+<legacy>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020_research_evidence"
down_revision: str | None = "0019_research_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
ISSUES = "research_package_issues"
EVIDENCE = "research_evidence"
TRADES = "research_evidence_trades"
LEGACY = "research_legacy_evidence"
TABLES = (ISSUES, EVIDENCE, TRADES, LEGACY)
ALLOW_DROP = "MAQ_ALLOW_DROP_RESEARCH_EVIDENCE"
TRADE_COLUMNS = (
    "trade_id", "side", "entry_time", "entry_price", "exit_time", "exit_price", "volume", "stop", "target",
    "entry_reason", "exit_reason", "gross", "commission", "swap", "spread_cost", "slippage_cost", "net", "mfe", "mae",
)  # fmt: skip


def _sha(name: str, nullable: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(64), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        ISSUES,
        sa.Column("package_id", sa.String(64), primary_key=True),
        sa.Column("nonce", sa.String(128), nullable=False),
        _sha("package_sha256"),
        _sha("manifest_sha256"),
        sa.Column("revision", sa.Integer(), nullable=False),
        _sha("ex5_sha256"),
        sa.Column("holdout_boundary", TS, nullable=False),
        sa.Column("manifest", JSON_TYPE, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("registered_by", sa.String(64), nullable=True),
        sa.Column("registered_at", TS, nullable=False),
        sa.UniqueConstraint("nonce", name="uq_research_package_issues_nonce"),
        sa.UniqueConstraint("package_sha256", name="uq_research_package_issues_package"),
    )
    op.create_table(
        EVIDENCE,
        sa.Column("evidence_id", sa.String(64), primary_key=True),
        sa.Column("format", sa.String(40), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        _sha("duplicate_key"),
        sa.Column("package_id", sa.String(64), sa.ForeignKey(f"{ISSUES}.package_id"), nullable=True),
        sa.Column("nonce", sa.String(128), nullable=True),
        _sha("job_spec_sha256", nullable=True),
        _sha("strategy_version"),
        _sha("cost_model_sha256", nullable=True),
        _sha("config_sha256"),
        sa.Column("engine_kind", sa.String(32), nullable=False),
        _sha("ex5_sha256", nullable=True),
        sa.Column("terminal_build", sa.Integer(), nullable=True),
        sa.Column("tester_model", sa.String(64), nullable=True),
        sa.Column("engine_image", sa.String(80), nullable=True),
        _sha("engine_sha256", nullable=True),
        sa.Column("instrument", sa.String(16), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        _sha("dataset_sha256"),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("data_authorization", sa.String(16), nullable=False),
        sa.Column("holdout_boundary", TS, nullable=False),
        sa.Column("trades", sa.Integer(), nullable=False),
        sa.Column("net", sa.Float(), nullable=False),
        sa.Column("metrics", JSON_TYPE, nullable=False),
        sa.Column("eligibility", JSON_TYPE, nullable=False),
        sa.Column("eligibility_status", sa.String(24), nullable=False),
        sa.Column("engineering_verdict", sa.String(16), nullable=False),
        sa.Column("financial_verdict", sa.String(16), nullable=False),
        sa.Column("learning_eligible", sa.Boolean(), nullable=False),
        sa.Column("promotion_eligible", sa.Boolean(), nullable=False),
        sa.Column("manifest", JSON_TYPE, nullable=False),
        _sha("bundle_sha256"),
        sa.Column("bundle_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_ref", sa.String(160), nullable=False),
        sa.Column("generated_at", TS, nullable=False),
        sa.Column("imported_by", sa.String(64), nullable=True),
        sa.Column("imported_at", TS, nullable=False),
        sa.UniqueConstraint("duplicate_key", name="uq_research_evidence_duplicate"),
        sa.UniqueConstraint("nonce", name="uq_research_evidence_nonce"),
        sa.UniqueConstraint("bundle_sha256", name="uq_research_evidence_bundle"),
        sa.CheckConstraint("source IN ('docker_engine', 'mt5_native_tester')", name="ck_research_evidence_source"),
        sa.CheckConstraint("eligibility_status IN ('research_trial', 'native_reference', 'not_eligible')",
                           name="ck_research_evidence_eligibility"),
        sa.CheckConstraint("engineering_verdict = 'PASS'", name="ck_research_evidence_engineering"),
        sa.CheckConstraint("financial_verdict IN ('positive', 'negative', 'flat', 'no_trades')",
                           name="ck_research_evidence_financial"),
        sa.CheckConstraint("promotion_eligible = false", name="ck_research_evidence_no_promotion"),
        sa.CheckConstraint("source <> 'mt5_native_tester' OR (package_id IS NOT NULL AND nonce IS NOT NULL "
                           "AND ex5_sha256 IS NOT NULL AND terminal_build IS NOT NULL)",
                           name="ck_research_evidence_native_binding"),
        sa.CheckConstraint("source <> 'docker_engine' OR (job_spec_sha256 IS NOT NULL AND engine_image IS NOT NULL "
                           "AND engine_sha256 IS NOT NULL)", name="ck_research_evidence_docker_binding"),
    )  # fmt: skip
    op.create_index("ix_research_evidence_strategy", EVIDENCE, ["strategy_version", "imported_at"])
    op.create_table(
        TRADES,
        sa.Column(
            "evidence_id", sa.String(64), sa.ForeignKey(f"{EVIDENCE}.evidence_id"), primary_key=True
        ),
        sa.Column("seq", sa.Integer(), primary_key=True),
        *[sa.Column(column, sa.Text(), nullable=False) for column in TRADE_COLUMNS],
        sa.Column("entry_at", TS, nullable=True),
        sa.Column("exit_at", TS, nullable=True),
        sa.Column("net_value", sa.Float(), nullable=True),
    )
    op.create_table(
        LEGACY,
        sa.Column("id", sa.String(64), primary_key=True),  # the archive sha256
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("strategy_id", sa.String(64), nullable=True),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("archive_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_ref", sa.String(160), nullable=False),
        sa.Column("entries", JSON_TYPE, nullable=False),
        sa.Column("summary", JSON_TYPE, nullable=False),
        sa.Column("classification", sa.String(24), nullable=False),
        sa.Column("learning_eligible", sa.Boolean(), nullable=False),
        sa.Column("promotion_eligible", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("registered_by", sa.String(64), nullable=True),
        sa.Column("registered_at", TS, nullable=False),
        sa.UniqueConstraint("label", name="uq_research_legacy_label"),
        sa.CheckConstraint("classification = 'LEGACY_UNVERIFIED'", name="ck_research_legacy_class"),
        sa.CheckConstraint("learning_eligible = false AND promotion_eligible = false",
                           name="ck_research_legacy_not_eligible"),
    )  # fmt: skip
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
            f"{ISSUES}, {EVIDENCE}, {TRADES} and {LEGACY} hold {confirm} record(s) and the downgrade would drop "
            f"them: export them first, then confirm with {ALLOW_DROP}={confirm}"
        )
    op.drop_table(TRADES)
    op.drop_index("ix_research_evidence_strategy", table_name=EVIDENCE)
    op.drop_table(EVIDENCE)
    op.drop_table(LEGACY)
    op.drop_table(ISSUES)  # triggers go with the tables (the 0010 function stays)
