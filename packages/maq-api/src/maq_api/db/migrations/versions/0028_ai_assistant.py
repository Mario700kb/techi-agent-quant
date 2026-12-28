"""The global AI assistant: conversations, messages and prepared tasks

Revision ID: 0028_ai_assistant
Revises: 0027_account_type_ea_magic
Create Date: 2026-12-28

Three new tables; no existing table or row changes. An older api image refuses a newer schema all the same: a rollback runs
the downgrade to 0027 with THIS image first (deploy/runbooks/migration-0028.md). The assistant's settings are a versioned
document (``config_versions``), and its decisions are entries of the audit chain: neither is here.

The downgrade drops the tables. With recorded tasks it is refused unless ``MAQ_ALLOW_DROP_ASSISTANT_TASKS=<count>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0028_ai_assistant"
down_revision: str | None = "0027_account_type_ea_magic"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALLOW_DROP = "MAQ_ALLOW_DROP_ASSISTANT_TASKS"
TS = sa.DateTime(timezone=True)
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "assistant_conversations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("operator_id", sa.String(64), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("runtime_session", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.CheckConstraint("kind IN ('general', 'research')", name="ck_assistant_conversations_kind"),
    )
    op.create_index("ix_assistant_conversations_updated", "assistant_conversations", ["updated_at"])
    op.create_table(
        "assistant_messages",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("conversation_id", sa.String(64),
                  sa.ForeignKey("assistant_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("turn_id", sa.String(64), nullable=True),
        sa.Column("details", JSON_TYPE, nullable=True),
        sa.Column("at", TS, nullable=False),
        sa.CheckConstraint("role IN ('operator', 'assistant', 'notice')", name="ck_assistant_messages_role"),
        sa.UniqueConstraint("conversation_id", "seq", name="uq_assistant_messages_seq"),
    )  # fmt: skip
    op.create_table(
        "assistant_tasks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("conversation_id", sa.String(64), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("params", JSON_TYPE, nullable=False),
        sa.Column("params_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("result", JSON_TYPE, nullable=True),
    )
    op.create_index("ix_assistant_tasks_status", "assistant_tasks", ["status", "created_at"])


def downgrade() -> None:
    # SQLite keeps a dropped table when an EARLIER revision then refuses its own downgrade: the next attempt finds it gone
    there = set(sa.inspect(op.get_bind()).get_table_names())
    if "assistant_tasks" in there:
        count = op.get_bind().execute(sa.text("SELECT count(*) FROM assistant_tasks")).scalar_one()
        if count and os.environ.get(ALLOW_DROP) != str(count):
            raise ValueError(f"{count} assistant task(s) are recorded: set {ALLOW_DROP}={count} to drop them")
    for table in ("assistant_tasks", "assistant_messages", "assistant_conversations"):
        if table in there:
            op.drop_table(table)
