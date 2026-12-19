"""MT-2: a broker deal belongs to the strategy that was really running when its position was opened."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from maq_api.db.models import (
    EaAssignment,
    EaEvent,
    EaPortfolio,
    ExecutionDeal,
    FactoryStrategyVersion,
)
from maq_api.db.session import Database
from maq_api.ea import ownership, service
from maq_api.services import terminal_reconcile as rec

from .scalping_support import bind_terminal
from .test_migrations_roundtrip import postgres_guard, reset_postgres

T = datetime(2031, 3, 5, 10, tzinfo=UTC)
EA, MAGIC = "ea-scalping", 770001
POSTGRES = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


def version(name: str) -> FactoryStrategyVersion:
    return FactoryStrategyVersion(id=name * 32, strategy_id=f"S-{name}", version_label="v1", status="registered", engine="python",
                                  instrument="XAUUSD", timeframe="M5", spec={})  # fmt: skip


@pytest.fixture(params=["sqlite", "postgresql"])
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "postgresql":
        if not POSTGRES:
            pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
        reset_postgres(postgres_guard(POSTGRES))
    database = Database(POSTGRES if request.param == "postgresql" else f"sqlite:///{tmp_path / 'o.db'}")
    database.upgrade()
    with database.session() as s:
        bind_terminal(s)
        for name in ("v1", "v2"):
            s.add(version(name))
        for name in ("gold-a", "gold-b"):
            s.add(EaPortfolio(id=name, name=name, kind="experimental_paper", initial_capital=10_000, currency="USD"))
    yield database
    database.dispose()


def assign(s: Any, at: datetime, name: str = "v1", portfolio: str = "gold-a", magic: int | None = MAGIC,
           status: str = "active") -> int:  # fmt: skip
    account = service.bound_account(s, EA)
    assert account is not None
    row = EaAssignment(portfolio_id=portfolio, strategy_version_id=name * 32, mode="experimental_paper", trading_mode="STRATEGY_ONLY",
                       status=status, symbol="XAUUSD", risk_policy={}, sessions={}, costs={}, qualification="not_qualification",
                       reason="synthetic", created_at=at, magic=magic, terminal_id=EA, account_id=account.id)  # fmt: skip
    s.add(row)
    s.flush()
    return int(row.id)


def event(s: Any, at: datetime, action: str, assignment: int | None, portfolio: str = "gold-a", outcome: str = "delivered",
          until: datetime | None = None) -> None:  # fmt: skip
    s.add(EaEvent(portfolio_id=portfolio, assignment_id=assignment, kind="control", action=action, outcome=outcome, reason="synthetic",
                  created_at=at, valid_until=until))  # fmt: skip
    s.flush()


def owner(database: Database, at: datetime | None, magic: int = MAGIC) -> str | None:
    with database.session() as s:
        run, why = ownership.owner(ownership.runs(s, EA), magic, at)
        assert (run is None) == (why is not None)
        return None if run is None else f"{run.portfolio_id}/{run.strategy_version_id[:2]}"


def test_a_replaced_strategy_owns_its_trades_until_the_new_one_is_started(db: Database) -> None:
    """Recording an assignment starts nothing: the EA keeps its old manifest until the next delivered start."""
    with db.session() as s:
        first = assign(s, T)
        event(s, T + timedelta(hours=1), "start", first)
        second = assign(s, T + timedelta(hours=2), "v2")
        event(s, T + timedelta(hours=3), "start", second, outcome="failed")  # never reached the terminal
        event(s, T + timedelta(hours=4), "start", second)
    assert owner(db, T + timedelta(minutes=30)) is None  # assigned, not started
    assert owner(db, T + timedelta(hours=2, minutes=30)) == "gold-a/v1"  # replaced on paper only
    assert owner(db, T + timedelta(hours=3, minutes=30)) == "gold-a/v1"  # the failed start changed nothing
    assert owner(db, T + timedelta(hours=5)) == "gold-a/v2"
    for doubt in (-30, 30):  # around the change nobody can say
        assert owner(db, T + timedelta(hours=4, seconds=doubt)) is None


def test_a_magic_number_can_be_used_again_and_history_keeps_its_owner(db: Database) -> None:
    with db.session() as s:
        first = assign(s, T)
        event(s, T, "start", first)
        event(s, T + timedelta(hours=1), "revoke", first)
        assign(s, T + timedelta(hours=1), status="withdrawn")
        second = assign(s, T + timedelta(hours=2), "v2", "gold-b")  # the index of 0021 refused this
        event(s, T + timedelta(hours=2), "start", second, "gold-b", until=T + timedelta(hours=10))
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1"
    assert owner(db, T + timedelta(hours=1, minutes=30)) is None
    assert owner(db, T + timedelta(hours=3)) == "gold-b/v2"
    assert owner(db, T + timedelta(hours=11)) is None  # the manifest had expired
    assert owner(db, None) is None and owner(db, T + timedelta(hours=3), 0) is None and owner(db, T + timedelta(hours=3), 5) is None


def test_a_live_magic_of_another_portfolio_is_refused_by_the_database(db: Database) -> None:
    with db.session() as s:
        assign(s, T)
        assign(s, T + timedelta(hours=1), "v2")  # the same portfolio replaces itself
    with pytest.raises(DBAPIError), db.session() as s:
        assign(s, T, "v1", "gold-b")
    with db.session() as s:
        assert s.execute(text("SELECT count(*) FROM ea_assignments")).scalar_one() == 2
        with pytest.raises(service.EaError, match="live in portfolio gold-a"):
            service._place(s, MAGIC, "gold-b")
        assert service._place(s, MAGIC + 1, "gold-b")["terminal_id"] == EA and service._place(s, None, "gold-b") == {}


@pytest.mark.skipif(not POSTGRES, reason="set MAQ_TEST_POSTGRES_URL (database name *_test)")
def test_two_writers_cannot_take_one_magic_at_the_same_time(tmp_path: Path) -> None:
    import threading

    reset_postgres(postgres_guard(POSTGRES))
    database = Database(POSTGRES)
    database.upgrade()
    with database.session() as s:
        bind_terminal(s)
        s.add(version("v1"))
        s.add_all(EaPortfolio(id=f"gold-{n}", name=f"gold-{n}", kind="experimental_paper", initial_capital=10_000, currency="USD") for n in range(4))
    gate, done = threading.Barrier(4), []

    def take(n: int) -> None:
        try:
            with database.session() as s:
                gate.wait(10)
                assign(s, T, portfolio=f"gold-{n}")
                done.append(n)
        except DBAPIError:
            pass

    threads = [threading.Thread(target=take, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    with database.session() as s:
        assert s.execute(text("SELECT count(*) FROM ea_assignments")).scalar_one() == 1
    database.dispose()


def test_a_closing_deal_keeps_the_owner_of_its_opening(db: Database) -> None:
    """The exit comes after the change of strategy; by its own time it would belong to the wrong one."""
    def deal(ticket: int, entry: str, at: datetime, position: str) -> Any:
        return SimpleNamespace(ticket=ticket, order_ticket=ticket, position_id=position, symbol="XAUUSD", side="sell" if entry == "out" else "buy",
                               entry=entry, volume=0.1, price=1000.0, profit=1.0, commission=0.0, swap=0.0, fee=0.0, magic=MAGIC,
                               reason_code=3, time=at)  # fmt: skip

    with db.session() as s:
        first = assign(s, T)
        event(s, T, "start", first)
        second = assign(s, T + timedelta(hours=2), "v2")
        event(s, T + timedelta(hours=2), "start", second)
    from maq_api.terminals import binding

    now = T + timedelta(hours=4)
    health: Any = SimpleNamespace(deals_supported=True, deals_error=None, deals_since=T, deals_read_at=now, deals=[
        deal(1, "in", T + timedelta(hours=1), "P1"), deal(2, "in", T + timedelta(hours=3), "P2")])  # fmt: skip
    verified: Any = SimpleNamespace(status="verified")
    with db.session() as s:
        rec.reconcile_deals(s, EA, health, binding(s, EA), verified, now=now, record=True)
        health.deals = [deal(3, "out", T + timedelta(hours=3), "P1"), deal(4, "out", T + timedelta(hours=3), "P9")]  # the next batch
        rec.reconcile_deals(s, EA, health, binding(s, EA), verified, now=now, record=True)
    with db.session() as s:
        rows = {d.ticket: (d.strategy_version_id or "")[:2] for d in s.query(ExecutionDeal)}
        sources = {d.ticket: d.execution_source for d in s.query(ExecutionDeal)}
    assert rows == {1: "v1", 2: "v2", 3: "v1", 4: ""} and sources[4] is None  # P9 was never seen opening: nobody is named


def test_the_migration_keeps_rows_and_goes_back(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    with db.session() as s:
        assign(s, T)
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_ACCOUNT_TYPES=1"):
        db.downgrade("0026_scalping_paper")
    monkeypatch.setenv("MAQ_ALLOW_DROP_ACCOUNT_TYPES", "1")
    db.downgrade("0026_scalping_paper")
    with db.session() as s:
        assert s.execute(text("SELECT count(*) FROM ea_assignments")).scalar_one() == 1
    db.upgrade()
    with db.session() as s:
        assign(s, T + timedelta(hours=1), "v2")
    with pytest.raises(ValueError, match="assigned more than once"):
        db.downgrade("0026_scalping_paper")
