"""NVIDIA as a provider of its own (v03.25.0): the fifth research agent

Revision ID: 0025_nvidia_agent
Revises: 0024_fusion2
Create Date: 2026-12-17

Only the CHECK on ``ai_accounts.provider`` changes: it also accepts ``nvidia``. No row is read or written.

The downgrade refuses while an NVIDIA account exists (removed ones included: outputs refer to them) unless
``MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS=<count>``. With it the rows stay, as disabled and removed ``deepseek`` accounts without a
key, so the history keeps its references and an older build can read the table.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_nvidia_agent"
down_revision: str | None = "0024_fusion2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_ai_accounts_provider"
NEW = "provider IN ('gpt', 'claude', 'gemini', 'deepseek', 'nvidia')"
OLD = "provider IN ('gpt', 'claude', 'gemini', 'deepseek')"
ALLOW_DROP = "MAQ_ALLOW_DROP_NVIDIA_ACCOUNTS"


def _check(before: str, after: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint(NAME, "ai_accounts", type_="check")
        op.create_check_constraint(NAME, "ai_accounts", after)
        return
    # SQLite cannot alter a CHECK, and rebuilding the table (batch mode) drops it: with foreign keys on, that would delete
    # every ``ai_account_tests`` row (CASCADE) and the account of every output (SET NULL). The stored text of a CHECK
    # may be changed in place instead (https://www.sqlite.org/lang_altertable.html, section 7).
    version = int(bind.execute(sa.text("PRAGMA schema_version")).scalar() or 0)
    bind.execute(sa.text("PRAGMA writable_schema = ON"))
    changed = bind.execute(sa.text(
        "UPDATE sqlite_master SET sql = replace(sql, :before, :after) "
        "WHERE type = 'table' AND name = 'ai_accounts' AND instr(sql, :before) > 0"),
        {"before": before, "after": after})  # fmt: skip
    bind.execute(sa.text(f"PRAGMA schema_version = {version + 1}"))
    bind.execute(sa.text("PRAGMA writable_schema = OFF"))
    if changed.rowcount != 1:
        raise RuntimeError(f"{NAME}: the expected CHECK was not found")


def upgrade() -> None:
    _check(OLD, NEW)


def downgrade() -> None:
    bind = op.get_bind()
    count = int(
        bind.execute(sa.text("SELECT count(*) FROM ai_accounts WHERE provider = 'nvidia'")).scalar()
        or 0
    )
    if count:
        if os.environ.get(ALLOW_DROP) != str(count):
            raise RuntimeError(
                f"{count} NVIDIA account(s) exist; set {ALLOW_DROP}={count} to retire them"
            )
        bind.execute(sa.text(
            "UPDATE credentials SET deleted_at = CURRENT_TIMESTAMP WHERE deleted_at IS NULL AND id IN "
            "(SELECT credential_id FROM ai_accounts WHERE provider = 'nvidia')"))  # fmt: skip
        bind.execute(sa.text(
            "UPDATE ai_accounts SET provider = 'deepseek', enabled = :off, credential_id = NULL, "
            "deleted_at = COALESCE(deleted_at, CURRENT_TIMESTAMP) WHERE provider = 'nvidia'"), {"off": False})  # fmt: skip
    _check(NEW, OLD)
