"""Operator passkeys (WebAuthn, OD-36 A): one new table

Revision ID: 0017a_operator_passkeys
Revises: 0017_scheduler_context
Create Date: 2026-11-30

Additive only: one new table, no change to an existing table.

* ``operator_passkeys``  one row per registered passkey: credential id, COSE public key (public
                         material only: no secret, no KEK), algorithm, signature counter, backup
                         flags, label, last use. A removal sets ``revoked_at``; rows are never
                         deleted. A trigger refuses DELETE, any change of the identity and key
                         columns, and un-revoking a passkey, whoever the writer is (also the
                         application role). ``techi-dbroles apply`` additionally limits the
                         application role to UPDATE of the mutable columns, with no DELETE.

Integration note: chained on the production head ``0017_scheduler_context``. On the development line
``0018_strategy_promotion`` (v03.5.1, never deployed) is re-chained after this revision
(``down_revision`` only), the same practice as the v03.5.0 integration.

Rollback compatibility: older code never maps this table, so its queries run unchanged; its start-up
check refuses an unknown head, so a rollback to an older image downgrades first. The downgrade refuses
while passkeys exist unless ``MAQ_ALLOW_DROP_OPERATOR_PASSKEYS=<count>``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017a_operator_passkeys"
down_revision: str | None = "0017_scheduler_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
TABLE = "operator_passkeys"
ALLOW_DROP = "MAQ_ALLOW_DROP_OPERATOR_PASSKEYS"
MESSAGE = "operator_passkeys: identity and key never change, a revocation is final, rows are never deleted"
IMMUTABLE = ("id", "operator_id", "credential_id", "public_key", "alg", "aaguid", "created_at")

_PG_FUNCTION = f"""
CREATE FUNCTION techi_operator_passkeys_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '{MESSAGE}' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in IMMUTABLE)}
       OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at) THEN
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
        sa.Column("operator_id", sa.String(64), sa.ForeignKey("operators.id"), nullable=False),
        sa.Column("credential_id", sa.LargeBinary(), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("alg", sa.Integer(), nullable=False),
        sa.Column("sign_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("backup_eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("backed_up", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("aaguid", sa.String(36), nullable=True),
        sa.Column("transports", sa.String(128), nullable=True),
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.UniqueConstraint("credential_id", name="uq_operator_passkeys_credential"),
        sa.CheckConstraint("alg IN (-7, -8, -257)", name="ck_operator_passkeys_alg"),
        sa.CheckConstraint("sign_count >= 0", name="ck_operator_passkeys_sign_count"),
    )  # fmt: skip
    op.create_index("ix_operator_passkeys_operator", TABLE, ["operator_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_PG_FUNCTION)
        op.execute(
            f"CREATE TRIGGER operator_passkeys_guard BEFORE UPDATE OR DELETE ON {TABLE} "
            "FOR EACH ROW EXECUTE FUNCTION techi_operator_passkeys_guard()"
        )
        return
    op.execute(
        f"CREATE TRIGGER operator_passkeys_no_update BEFORE UPDATE OF {', '.join(IMMUTABLE)} "
        f"ON {TABLE} BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )
    op.execute(
        f"CREATE TRIGGER operator_passkeys_no_unrevoke BEFORE UPDATE OF revoked_at ON {TABLE} "
        "WHEN OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS NOT OLD.revoked_at "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )
    op.execute(
        f"CREATE TRIGGER operator_passkeys_no_delete BEFORE DELETE ON {TABLE} "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END"
    )


def downgrade() -> None:
    rows = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()  # noqa: S608
    if rows and os.environ.get(ALLOW_DROP) != str(rows):
        raise ValueError(
            f"{TABLE} holds {rows} passkey(s): the operators would have to register them again; "
            f"confirm the drop with {ALLOW_DROP}={rows}"
        )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER operator_passkeys_guard ON {TABLE}")
        op.execute("DROP FUNCTION techi_operator_passkeys_guard()")
    else:
        op.execute("DROP TRIGGER operator_passkeys_no_delete")
        op.execute("DROP TRIGGER operator_passkeys_no_unrevoke")
        op.execute("DROP TRIGGER operator_passkeys_no_update")
    op.drop_index("ix_operator_passkeys_operator", table_name=TABLE)
    op.drop_table(TABLE)
