"""config_audit_events: append-only in the database itself

Revision ID: 0004a
Revises: 0004
Create Date: 2026-11-15

Phase 3.2a, review R3 recommendation A-1 (D-52). Up to 0004 the audit chain was append-only
only through the ORM listeners in ``db/models.py``. Any raw SQL (a bug, a manual fix, an
injected statement) could rewrite rows. This revision adds database triggers that refuse
``UPDATE`` and ``DELETE`` (and ``TRUNCATE`` on PostgreSQL) on ``config_audit_events``.

What it does not do: the table owner (the ``techi`` role) and a superuser can still drop the
triggers. That case is covered by the external anchor: ``maq-api audit head`` is written next
to every backup and checked with ``maq-api audit verify-config --anchor`` (a rewritten or
truncated chain no longer contains the anchored hash at its id).

Side effect, intended: ``config_audit_events.actor_operator_id`` is ``ON DELETE SET NULL``.
Deleting an operator who has audit rows would rewrite those rows (and break their hashes), so
the trigger now refuses that delete. No code path deletes operators.

The revision is named ``0004a`` so that 0005 stays ``config_center`` (ADR-0015 §14: migration
numbers do not change).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004a"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MESSAGE = "config_audit_events is append-only"

_PG_FUNCTION = f"""
CREATE FUNCTION techi_audit_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
END
$$
"""


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_PG_FUNCTION)
        op.execute(
            "CREATE TRIGGER config_audit_events_append_only BEFORE UPDATE OR DELETE "
            "ON config_audit_events FOR EACH ROW EXECUTE FUNCTION techi_audit_append_only()"
        )
        op.execute(
            "CREATE TRIGGER config_audit_events_no_truncate BEFORE TRUNCATE "
            "ON config_audit_events FOR EACH STATEMENT EXECUTE FUNCTION techi_audit_append_only()"
        )
        return
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER config_audit_events_no_{verb.lower()} BEFORE {verb} "
            f"ON config_audit_events BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER config_audit_events_no_truncate ON config_audit_events")
        op.execute("DROP TRIGGER config_audit_events_append_only ON config_audit_events")
        op.execute("DROP FUNCTION techi_audit_append_only()")
        return
    for verb in ("update", "delete"):
        op.execute(f"DROP TRIGGER config_audit_events_no_{verb}")
