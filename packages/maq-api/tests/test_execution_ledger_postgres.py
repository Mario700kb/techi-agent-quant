"""Migration 0021 on PostgreSQL (MAQ_TEST_POSTGRES_URL, database *_test): guards and append-only for every writer,
concurrent bindings and deals, the gateway_id foreign-key check and the protected downgrade. SYNTHETIC fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from maq_api import execution_ledger as ledger
from maq_api.db.models import BrokerAccount, ExecutionDeal, TerminalAccountBinding
from maq_api.db.session import Database, alembic_config
from maq_api.execution_ledger import LedgerRefused

from .test_factory_postgres import race
from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL"
)
NOW = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
DEAL = {"ticket": 555001, "symbol": "XAUUSD", "side": "buy", "entry": "in", "volume": 0.1, "price": 2650.5,
        "profit": 0.0, "magic": 75000101, "time_utc": "2026-12-01T17:00:00Z"}  # fmt: skip


@pytest.fixture
def pg() -> Iterator[Database]:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    db = Database(url)
    db.upgrade()
    with db.session() as s:
        for i in range(1, 5):
            s.add(BrokerAccount(id=f"acc-{i}", label=f"demo {i}", server="ICMarketsSC-Demo", login=f"1234500{i}",
                                account_kind="demo"))  # fmt: skip
    yield db
    db.dispose()
    reset_postgres(url)


def test_guards_and_append_only_hold_for_every_writer(pg: Database) -> None:
    with pg.session() as s:
        ledger.bind_account(s, "primary", "acc-1", actor=None, reason="login", now=NOW)
        ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", now=NOW)
    for statement in (
        "DELETE FROM trading_terminals",
        "UPDATE trading_terminals SET role = 'ea_scalping'",
        "UPDATE trading_terminals SET environment = 'real'",
        "DELETE FROM terminal_account_bindings",
        "UPDATE terminal_account_bindings SET account_id = 'acc-2'",
        "UPDATE execution_deals SET profit = 1",
        "DELETE FROM execution_deals",
        "TRUNCATE execution_deals",
        "INSERT INTO trading_terminals (id, role, label, environment, installed, created_at) "
        "VALUES ('real-1', 'ea_scalping', 'r', 'real', true, now())",
    ):
        with pytest.raises(DatabaseError), pg.engine.begin() as c:
            c.execute(text(statement))
    with pg.engine.begin() as c:  # descriptive fields stay editable; a binding closes once
        c.execute(
            text("UPDATE trading_terminals SET label = 'AI Quant gateway' WHERE id = 'primary'")
        )
        c.execute(
            text("UPDATE terminal_account_bindings SET unbound_at = now() + interval '1 hour'")
        )
    with pytest.raises(DatabaseError), pg.engine.begin() as c:
        c.execute(
            text("UPDATE terminal_account_bindings SET unbound_at = now() + interval '2 hours'")
        )


def test_concurrent_bindings_leave_exactly_one_live_account(pg: Database) -> None:
    def work(i: int) -> Any:
        with pg.session() as s:
            return ledger.bind_account(
                s, "primary", f"acc-{i + 1}", actor=None, reason="race", now=NOW
            ).account_id

    out = race(4, work)
    winners = [o for o in out if isinstance(o, str)]
    assert winners and all(isinstance(o, (str, LedgerRefused, DatabaseError)) for o in out), out
    with pg.session() as s:
        live = s.scalars(
            select(TerminalAccountBinding).where(TerminalAccountBinding.unbound_at.is_(None))
        ).all()
        assert len(live) == 1


def test_concurrent_deals_record_a_ticket_once(pg: Database) -> None:
    with pg.session() as s:
        ledger.bind_account(s, "primary", "acc-1", actor=None, reason="login", now=NOW)

    def work(_: int) -> Any:
        with pg.session() as s:
            return ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", now=NOW)[0]

    out = race(4, work)
    assert sorted(o for o in out if isinstance(o, str)) == [
        "imported",
        "unchanged",
        "unchanged",
        "unchanged",
    ], out
    with pg.session() as s:
        assert len(s.scalars(select(ExecutionDeal)).all()) == 1


def test_an_unknown_gateway_blocks_the_upgrade_and_data_blocks_the_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    config = alembic_config(url)
    command.upgrade(config, "0020_research_evidence")
    db = Database(url)
    with db.engine.begin() as c:
        c.execute(text("ALTER TABLE strategy_assignments DISABLE TRIGGER ALL"))
        c.execute(text("INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status, engine, instrument, "
                       "timeframe, spec, registered_at) VALUES (repeat('a', 64), 'SF', '0.1', 'RESEARCH', 'x', 'XAUUSD', 'M5', '{}', now())"))  # fmt: skip
        c.execute(text("INSERT INTO strategy_assignments (strategy_version_id, gateway_id, mode, reason, created_at, "
                       "details) VALUES (repeat('a', 64), 'other', 'disabled', 'x', now(), '{}')"))  # fmt: skip
    with pytest.raises(ValueError, match="gateway other than 'primary'"):
        command.upgrade(config, "0021_trading_terminals")
    db.dispose()
    reset_postgres(url)
    command.upgrade(config, "head")
    db = Database(url)
    with db.session() as s:
        s.add(BrokerAccount(id="acc-1", label="d", server="S", login="1", account_kind="demo"))
    with db.session() as s:
        ledger.bind_account(s, "primary", "acc-1", actor=None, reason="login", now=NOW)
    db.dispose()
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_TERMINALS=1"):
        command.downgrade(config, "0020_research_evidence")
    monkeypatch.setenv("MAQ_ALLOW_DROP_TERMINALS", "1")
    command.downgrade(config, "0020_research_evidence")
    db = Database(url)
    assert db.current_revision() == "0020_research_evidence"
    db.dispose()
    reset_postgres(url)


def test_a_deal_that_another_reader_is_just_storing_is_unchanged(pg: Database) -> None:
    """The slower reader saw no row and then waits on the unique index: its insert must fail inside its savepoint only."""
    import threading
    import time

    from sqlalchemy import text

    with pg.session() as s:
        ledger.bind_account(s, "primary", "acc-1", actor=None, reason="login", now=NOW)
    out: list[Any] = []

    def second() -> None:
        try:
            with pg.session() as s:
                out.append(ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", now=NOW)[0])
                out.append(s.execute(text("SELECT count(*) FROM execution_deals")).scalar_one())  # the session is still usable
        except Exception as error:
            out.append(error)

    with pg.session() as first:
        assert ledger.record_deal(first, "primary", "acc-1", DEAL, environment="demo", now=NOW)[0] == "imported"
        first.flush()
        thread = threading.Thread(target=second)
        thread.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with pg.engine.connect() as c:
                if c.execute(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")).scalar_one():
                    break
            time.sleep(0.02)
    thread.join(10)
    assert out == ["unchanged", 1]
