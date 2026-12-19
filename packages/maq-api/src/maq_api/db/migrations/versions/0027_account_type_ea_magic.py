"""The declared account type, and one LIVE magic number per terminal for EA assignments (OD-47, MT-2)

Revision ID: 0027_account_type_ea_magic
Revises: 0026_scalping_paper
Create Date: 2026-12-19

1. ``broker_accounts.account_type`` (nullable): ``standard`` or ``raw_spread``, declared by the operator. No row is filled.
2. ``ea_assignments`` is append-only, and a replaced or withdrawn assignment keeps its row with status ``active``. The partial
   unique index of 0021 covered those rows too, so a magic number could never be used again. A trigger replaces it: it refuses
   a magic number that is LIVE in another portfolio on the same terminal, where live means the portfolio's latest row. Writers
   of one terminal's magics are serialised by an advisory lock, so two of them cannot pass at the same time.

No existing row changes. Both directions give up after 5 seconds without a lock: a long read of one of the two tables would otherwise hold
the migration, and every later read behind it. Nothing has changed then; run it again. The downgrade is refused

* while a scalping position of a later protocol than the first is open: the earlier release would price it with primary. There is
  no way around it: close the positions first (stop, or emergency stop);
* when an account type was declared, unless ``MAQ_ALLOW_DROP_ACCOUNT_TYPES=<count>``;
* when a magic number was assigned more than once (an ordinary replacement does that), unless
  ``MAQ_ALLOW_SHARED_EA_MAGICS=<count>``. Then the index comes back without its uniqueness: the earlier release sets no magic number.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "0027_account_type_ea_magic"
down_revision: str | None = "0026_scalping_paper"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALLOW_DROP = "MAQ_ALLOW_DROP_ACCOUNT_TYPES"
ALLOW_SHARED = "MAQ_ALLOW_SHARED_EA_MAGICS"
LOCK_TIMEOUT = "5s"
FIRST_PROTOCOL = "aebd7f1079d1695481202965b34ca3b22a5a3066a21305eb76a82ef8e2255ac9"
TYPE_CHECK = "account_type IN ('standard', 'raw_spread')"
TAKEN = """SELECT 1 FROM ea_assignments a WHERE a.terminal_id = NEW.terminal_id AND a.magic = NEW.magic
  AND a.status = 'active' AND a.portfolio_id <> NEW.portfolio_id
  AND a.id = (SELECT max(b.id) FROM ea_assignments b WHERE b.portfolio_id = a.portfolio_id)"""
WHEN = "NEW.status = 'active' AND NEW.magic IS NOT NULL AND NEW.terminal_id IS NOT NULL"


@contextmanager
def short_lock_wait() -> Iterator[None]:
    """``lock_timeout`` for this migration only; the transaction's own value is back afterwards."""
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        yield
        return
    previous = bind.execute(sa.text("SELECT current_setting('lock_timeout')")).scalar_one()
    bind.execute(sa.text("SELECT set_config('lock_timeout', :v, true)"), {"v": LOCK_TIMEOUT})
    yield
    bind.execute(sa.text("SELECT set_config('lock_timeout', :v, true)"), {"v": previous})


def upgrade() -> None:
    with short_lock_wait():
        _upgrade()


def downgrade() -> None:
    with short_lock_wait():
        _downgrade()


def _upgrade() -> None:
    postgres = op.get_bind().dialect.name == "postgresql"
    if postgres:
        op.add_column("broker_accounts", sa.Column("account_type", sa.String(16), nullable=True))
        op.create_check_constraint("ck_broker_accounts_type", "broker_accounts", TYPE_CHECK)
    else:
        op.execute(f"ALTER TABLE broker_accounts ADD COLUMN account_type VARCHAR(16) CONSTRAINT ck_broker_accounts_type CHECK ({TYPE_CHECK})")
    op.drop_index("uq_ea_assignment_live_magic", table_name="ea_assignments")
    op.create_index("ix_ea_assignments_magic", "ea_assignments", ["terminal_id", "magic"])
    if postgres:
        op.execute(f"""CREATE FUNCTION techi_ea_assignments_magic_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF {WHEN} THEN
    PERFORM pg_advisory_xact_lock(hashtext('ea_magic'), hashtext(NEW.terminal_id));
    IF EXISTS ({TAKEN}) THEN
      RAISE EXCEPTION 'magic % is live in another portfolio on terminal %', NEW.magic, NEW.terminal_id USING ERRCODE = 'unique_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$""")
        op.execute("CREATE TRIGGER ea_assignments_magic_guard BEFORE INSERT ON ea_assignments "
                   "FOR EACH ROW EXECUTE FUNCTION techi_ea_assignments_magic_guard()")  # fmt: skip
    else:
        op.execute(f"CREATE TRIGGER ea_assignments_magic_guard BEFORE INSERT ON ea_assignments WHEN {WHEN} AND EXISTS ({TAKEN}) "
                   "BEGIN SELECT RAISE(ABORT, 'the magic number is live in another portfolio on this terminal'); END")  # fmt: skip


def _downgrade() -> None:
    bind = op.get_bind()
    held = bind.execute(sa.text("SELECT count(*) FROM scalp_positions p JOIN scalp_experiments e ON e.id = p.experiment_id "
                                "WHERE p.status IN ('reserved', 'open') AND e.protocol_sha256 <> :first"), {"first": FIRST_PROTOCOL}).scalar_one()  # fmt: skip
    if held:
        raise ValueError(f"{held} scalping position(s) are priced by the scalping terminal: close them first, the earlier release reads primary")
    declared = bind.execute(sa.text("SELECT count(*) FROM broker_accounts WHERE account_type IS NOT NULL")).scalar_one()
    if declared and os.environ.get(ALLOW_DROP) != str(declared):
        raise ValueError(f"{declared} account type(s) are declared: note them first, then confirm with {ALLOW_DROP}={declared}")
    reused = bind.execute(sa.text("SELECT count(*) FROM (SELECT 1 FROM ea_assignments WHERE magic IS NOT NULL AND status = 'active' "
                                  "GROUP BY terminal_id, magic HAVING count(*) > 1) x")).scalar_one()  # fmt: skip
    if reused and os.environ.get(ALLOW_SHARED) != str(reused):
        raise ValueError(f"{reused} magic number(s) were assigned more than once: confirm with {ALLOW_SHARED}={reused}")
    op.execute("DROP TRIGGER ea_assignments_magic_guard" + (" ON ea_assignments" if bind.dialect.name == "postgresql" else ""))
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION techi_ea_assignments_magic_guard()")
        op.drop_constraint("ck_broker_accounts_type", "broker_accounts", type_="check")
    op.drop_index("ix_ea_assignments_magic", table_name="ea_assignments")
    where = sa.text("magic IS NOT NULL AND status = 'active'")
    op.create_index("uq_ea_assignment_live_magic", "ea_assignments", ["terminal_id", "magic"], unique=not reused,
                    postgresql_where=where, sqlite_where=where)  # fmt: skip
    op.drop_column("broker_accounts", "account_type")
