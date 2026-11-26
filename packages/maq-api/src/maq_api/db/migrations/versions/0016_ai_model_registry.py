"""config_versions: versioned configuration documents (AI model registry, prompts, AI profiles)

Revision ID: 0016_ai_model_registry
Revises: 0015_strategy_lifecycle
Create Date: 2026-11-26

Additive only: one new table ``config_versions`` (``maq_api.services.config_versions``). Each row
is one immutable version of a configuration document ``(kind, doc_key)``: the AI model registry
entries (``ai_model``), the analysis prompts (``ai_prompt``), the AI/trading profiles
(``ai_profile``) and the live profile selection (``ai_profile_selection``). Only ``status``,
``decided_at`` and ``decided_by`` ever change; a partial unique index keeps one ``active`` version
per document. Triggers refuse an UPDATE of the identity/content columns and every DELETE (the
ORM listeners in ``db.models`` refuse the same earlier, with a clearer message).

The table starts EMPTY. The API imports the current behaviour at start-up (models from the price
table / research registry / AI accounts, the shipped system prompt as v1, the "Current
(imported)" profile); without any row the analysis pipeline behaves exactly as before. No other
table changes; the audit chain is untouched.

The revision id is ``0016_ai_model_registry`` (0014/0015 are reserved by parallel branches; the
integration re-chains ``down_revision``).

Rollback: the older code never reads the table, so it runs unchanged against this schema except
for its start-up head check (T-CMP-04): downgrade first. The downgrade drops the table; it is
data-bearing (configuration history), so it refuses while the table holds operator-made
versions unless ``MAQ_ALLOW_DROP_CONFIG_VERSIONS=<number of them>`` confirms it (export the
history first). Rows of the start-up import alone (no operator) drop without it: any later
start writes them again.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_ai_model_registry"
down_revision: str | None = "0015_strategy_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
TABLE = "config_versions"
ALLOW_DROP = "MAQ_ALLOW_DROP_CONFIG_VERSIONS"
MESSAGE = "config_versions: version identity and content never change; rows are never deleted"
IMMUTABLE = (
    "kind",
    "doc_key",
    "version",
    "content",
    "content_sha256",
    "parent_version",
    "created_at",
)

_PG_FUNCTION = f"""
CREATE FUNCTION techi_config_versions_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in IMMUTABLE)} THEN
        RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("doc_key", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("content", JSON_TYPE, nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("parent_version", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("created_by", sa.String(64),
                  sa.ForeignKey("operators.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("decided_by", sa.String(64),
                  sa.ForeignKey("operators.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("kind", "doc_key", "version", name="uq_config_versions_kind_key_version"),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'published', 'discarded')",
            name="ck_config_versions_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_config_versions_version"),
    )  # fmt: skip
    op.create_index("uq_config_versions_one_active", TABLE, ["kind", "doc_key"], unique=True,
                    postgresql_where=sa.text("status = 'active'"),
                    sqlite_where=sa.text("status = 'active'"))  # fmt: skip
    op.create_index("ix_config_versions_kind_status", TABLE, ["kind", "status"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_PG_FUNCTION)
        op.execute(
            f"CREATE TRIGGER config_versions_immutable BEFORE UPDATE OR DELETE ON {TABLE} "
            "FOR EACH ROW EXECUTE FUNCTION techi_config_versions_immutable()"
        )
        return
    op.execute(
        f"CREATE TRIGGER config_versions_no_update BEFORE UPDATE OF {', '.join(IMMUTABLE)} "
        f"ON {TABLE} BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )
    op.execute(
        f"CREATE TRIGGER config_versions_no_delete BEFORE DELETE ON {TABLE} "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )


def downgrade() -> None:
    # rows the start-up import wrote (no operator) are re-created by any later start: only
    # operator-made versions count as history that a downgrade would lose
    query = "SELECT count(*) FROM config_versions WHERE created_by IS NOT NULL OR decided_by IS NOT NULL"
    rows = op.get_bind().execute(sa.text(query)).scalar_one()
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(
            f"{TABLE} holds {rows} operator-made configuration version(s): export the history "
            f"first, then confirm the drop with {ALLOW_DROP}={rows}"
        )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER config_versions_immutable ON {TABLE}")
        op.execute("DROP FUNCTION techi_config_versions_immutable()")
    else:
        op.execute("DROP TRIGGER config_versions_no_delete")
        op.execute("DROP TRIGGER config_versions_no_update")
    op.drop_index("ix_config_versions_kind_status", table_name=TABLE)
    op.drop_index("uq_config_versions_one_active", table_name=TABLE)
    op.drop_table(TABLE)
