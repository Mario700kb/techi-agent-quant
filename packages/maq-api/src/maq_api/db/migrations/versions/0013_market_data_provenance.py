"""market_snapshots provenance: the broker account a quote was captured under (v03.4.8, F-02)

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-25

Additive only. Four NULLable columns on ``market_snapshots`` record the gateway's live account
identity at the time of capture (``services.market.AccountIdentity``):

* ``broker_server``          the trade server the terminal was logged in to (``account_info().server``)
* ``broker_company``         the broker company the terminal reported (``terminal_info().company``)
* ``account_kind``           demo / real / contest as the gateway reported it
* ``account_login_masked``   the masked login (``****678``); the raw login is never stored

plus the index ``ix_snapshots_instrument_server_observed`` for server-scoped reads (SF-1 cost
profile, C-07 gateway quotes, the PAPER equity curve, the quote history).

Legacy rows keep NULL in every new column: NULL means "unknown provenance". Nothing is
back-filled (a server inferred from timing would be invented provenance), and server-scoped
computations exclude NULL rows. Binance rows keep NULL as well: they are public market data of
an exchange, not of a broker account, and are told apart by ``source``.

No other table changes: the append-only ``factory_*`` tables, ``strategy_assignments`` and the
audit chain keep their schema, rows and triggers.

Rollback compatibility: the v03.4.7 code maps only the old columns, so its INSERTs leave the new
columns NULL and its SELECTs ignore them; its queries therefore run unchanged against a 0013
schema. Its start-up check still refuses a schema revision it does not know (T-CMP-04), so an
image rollback runs ``maq-api db downgrade --to 0012`` with the v03.4.8 image first, as for every
migration-bearing release.

Downgrade drops the index and the four columns. It removes only the provenance of rows captured
under 0013 (``market_snapshots`` is a count-pruned quote cache, not a record); every row and every
other column stays. A later upgrade leaves those rows NULL = unknown, which is the safe direction.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "market_snapshots"
INDEX = "ix_snapshots_instrument_server_observed"
COLUMNS = ("broker_server", "broker_company", "account_kind", "account_login_masked")


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("broker_server", sa.String(length=128), nullable=True))
    op.add_column(TABLE, sa.Column("broker_company", sa.String(length=128), nullable=True))
    op.add_column(TABLE, sa.Column("account_kind", sa.String(length=16), nullable=True))
    op.add_column(TABLE, sa.Column("account_login_masked", sa.String(length=32), nullable=True))
    op.create_index(INDEX, TABLE, ["instrument", "broker_server", "observed_at"])


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    with op.batch_alter_table(TABLE) as batch:  # SQLite: table copy; PostgreSQL: ALTER TABLE
        for column in reversed(COLUMNS):
            batch.drop_column(column)
