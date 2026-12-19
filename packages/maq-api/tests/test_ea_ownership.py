"""MT-2: a broker deal belongs to the strategy that was really running when its position was opened."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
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
    EaStatusSnapshot,
    ExecutionDeal,
    FactoryStrategyVersion,
)
from maq_api.db.session import Database
from maq_api.ea import ownership, service
from maq_api.services import terminal_reconcile as rec

from .scalping_support import (
    NOW,
    activate,
    attempt,
    bind_terminal,
    candidate,
    fill_all,
    market,
)
from .test_migrations_roundtrip import postgres_guard, reset_postgres

T = datetime(2031, 3, 5, 10, tzinfo=UTC)
EA, MAGIC = "ea-scalping", 770001
NUMBERS = count(1)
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
          until: datetime | None = None, reported: timedelta | None = timedelta(0), **facts: Any) -> str:  # fmt: skip
    """One control event; a delivered start is reported by the EA as running after ``reported`` (None: never)."""
    name = f"manifest-{next(NUMBERS)}"
    s.add(EaEvent(portfolio_id=portfolio, assignment_id=assignment, kind="control", action=action, outcome=outcome, reason="synthetic",
                  created_at=at, valid_until=until, details=facts, file_id=name))  # fmt: skip
    s.flush()
    if outcome == "delivered" and action == "start" and reported is not None:
        report(s, at + reported, {"manifest_id": name, "seq": 1, "refusal": None}, portfolio)
    return name


def report(s: Any, at: datetime, manifest: Any, portfolio: str = "gold-a", state: str = "running") -> None:
    s.add(EaStatusSnapshot(portfolio_id=portfolio, received_at=at, state=state, digest="0" * 64, body={"manifest": manifest}))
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
        event(s, T + timedelta(hours=3), "start", second, outcome="failed", gateway_status=409)  # refused: nothing written
        event(s, T + timedelta(hours=4), "start", second)
    assert owner(db, T + timedelta(minutes=30)) is None  # assigned, not started
    assert owner(db, T + timedelta(hours=2, minutes=30)) == "gold-a/v1"  # replaced on paper only
    assert owner(db, T + timedelta(hours=3, minutes=30)) == "gold-a/v1"  # the failed start changed nothing
    assert owner(db, T + timedelta(hours=5)) == "gold-a/v2"
    for doubt in (-30, 30):  # around the change nobody can say
        assert owner(db, T + timedelta(hours=4, seconds=doubt)) is None


@pytest.mark.parametrize(("facts", "written"), [
    ({"gateway_status": 0, "gateway_error": "gateway_unreachable"}, True), ({"gateway_status": 502}, True), ({}, True),
    ({"gateway_status": 200}, True), ({"gateway_status": 0, "gateway_error": "gateway_not_configured"}, False), ({"gateway_status": 422}, False)])  # fmt: skip
def test_a_start_whose_answer_was_lost_ends_what_is_known(db: Database, facts: dict[str, Any], written: bool) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T + timedelta(hours=1), "start", assign(s, T + timedelta(hours=1), "v2"), outcome="failed", **facts)
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1"
    assert owner(db, T + timedelta(hours=1, seconds=-30)) == (None if written else "gold-a/v1")
    assert owner(db, T + timedelta(hours=2)) == (None if written else "gold-a/v1")


def test_a_started_strategy_owns_nothing_before_the_ea_reports_it(db: Database) -> None:
    """The gateway wrote the file, but the EA may read it later or refuse it and go on with the old strategy."""
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T + timedelta(hours=1), "start", assign(s, T + timedelta(hours=1), "v2"), reported=timedelta(minutes=10))
        event(s, T + timedelta(hours=2), "start", assign(s, T + timedelta(hours=2)), reported=None)  # refused by the EA
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1"
    assert owner(db, T + timedelta(hours=1, minutes=5)) is None
    assert owner(db, T + timedelta(hours=1, minutes=12)) == "gold-a/v2"
    assert owner(db, T + timedelta(hours=3)) is None


@pytest.mark.parametrize(("refusal", "state"), [("session_mismatch", "running"), (None, "refused")])
def test_a_manifest_the_ea_refused_never_ran(db: Database, refusal: str | None, state: str) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        name = event(s, T + timedelta(hours=1), "start", assign(s, T + timedelta(hours=1), "v2"), reported=None)
        report(s, T + timedelta(hours=1), {"manifest_id": name, "seq": 2, "refusal": refusal}, state=state)
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1" and owner(db, T + timedelta(hours=2)) is None


def test_odd_reports_never_stop_the_reader(db: Database) -> None:
    with db.session() as s:
        name = event(s, T, "start", assign(s, T))
        for odd in (None, "x", [], {}, {"manifest_id": None}, {"manifest_id": ""}, {"manifest_id": name, "seq": "x"},
                    {"manifest_id": name, "seq": 3_000_000_000}, {"manifest_id": name, "seq": 1.5, "refusal": ""}):  # fmt: skip
            report(s, T + timedelta(minutes=5), odd)
        s.add(EaStatusSnapshot(portfolio_id="gold-a", received_at=T, state="running", digest="0" * 64, body={}))
    assert owner(db, T + timedelta(hours=1)) == "gold-a/v1"


def test_a_lost_answer_is_settled_by_the_eas_own_report(db: Database) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        name = event(s, T + timedelta(hours=1), "start", assign(s, T + timedelta(hours=1), "v2"), outcome="failed", gateway_status=0)
        report(s, T + timedelta(hours=1, minutes=3), {"manifest_id": name})
    assert owner(db, T + timedelta(hours=1, minutes=2)) is None
    assert owner(db, T + timedelta(hours=1, minutes=5)) == "gold-a/v2"


def test_a_manifest_no_start_explains_ends_the_run(db: Database) -> None:
    """The api died between the delivery and its own record."""
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        report(s, T + timedelta(hours=1), {"manifest_id": "unknown", "seq": 1})  # the same number again proves nothing
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1"
    assert owner(db, T + timedelta(minutes=59, seconds=30)) is None and owner(db, T + timedelta(hours=2)) is None


@pytest.mark.parametrize("seconds", [1, 30, 59, 61])
def test_an_unknown_manifest_soon_after_a_start_ends_it_too(db: Database, seconds: int) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        report(s, T + timedelta(seconds=seconds), {"manifest_id": "unknown"})
    assert owner(db, T + timedelta(hours=2)) is None


def test_a_clock_set_back_never_reorders_the_starts(db: Database) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T - timedelta(seconds=2), "start", assign(s, T, "v2"), reported=timedelta(seconds=5))
    assert owner(db, T + timedelta(hours=2)) == "gold-a/v2"


def test_a_wrong_stamp_in_between_names_nobody_until_the_clocks_agree(db: Database) -> None:
    """A pause is stamped an hour ahead, the clock is put right, another strategy starts with the same magic number."""
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T + timedelta(minutes=60), "pause", None)
        event(s, T + timedelta(minutes=10), "start", assign(s, T, "v2"))
    assert owner(db, T + timedelta(minutes=5)) == "gold-a/v1"
    assert owner(db, T + timedelta(minutes=30)) is None
    assert owner(db, T + timedelta(minutes=62)) == "gold-a/v2"


def test_a_start_stamped_after_the_eas_own_report_ends_the_earlier_strategy_at_the_report(db: Database) -> None:
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T + timedelta(minutes=70), "start", assign(s, T, "v2"), reported=timedelta(minutes=-60))  # the EA ran it at 10 minutes
    assert owner(db, T + timedelta(minutes=5)) == "gold-a/v1"
    assert owner(db, T + timedelta(minutes=30)) is None
    assert owner(db, T + timedelta(minutes=72)) == "gold-a/v2"


def test_an_unknown_manifest_between_the_report_and_a_wrong_stamp_leaves_nobody(db: Database) -> None:
    """Stamped at 70 minutes, reported at 10; at 30 the EA reports a manifest nobody started."""
    with db.session() as s:
        event(s, T + timedelta(minutes=70), "start", assign(s, T), reported=timedelta(minutes=-60))
        report(s, T + timedelta(minutes=30), {"manifest_id": "unknown"})
    for minutes in (5, 20, 45, 75, 600):
        assert owner(db, T + timedelta(minutes=minutes)) is None


@pytest.mark.parametrize(("before", "expected"), [(20, None), (29, None), (31, "gold-a/v1")])
def test_an_unknown_manifest_reaches_back_over_a_start_with_another_magic(db: Database, before: int, expected: str | None) -> None:
    """First reported 30 s after the start of v2, it may have run since 30 s before that start."""
    with db.session() as s:
        event(s, T, "start", assign(s, T))
        event(s, T + timedelta(hours=1), "start", assign(s, T + timedelta(hours=1), "v2", magic=MAGIC + 1))
        report(s, T + timedelta(hours=1, seconds=30), {"manifest_id": "unknown"})
    assert owner(db, T + timedelta(hours=1, seconds=-before)) == expected


def test_after_an_unknown_manifest_the_next_confirmed_strategy_owns_its_trades(db: Database) -> None:
    with db.session() as s:
        first = assign(s, T)
        event(s, T, "start", first)
        report(s, T + timedelta(hours=1), {"manifest_id": "unknown"})
        event(s, T + timedelta(hours=2), "start", first)  # the same assignment again is no renewal across it
    assert owner(db, T + timedelta(minutes=30)) == "gold-a/v1"
    assert owner(db, T + timedelta(hours=1, minutes=30)) is None
    assert owner(db, T + timedelta(hours=2, minutes=5)) == "gold-a/v1"


def test_a_renewal_of_the_same_assignment_loses_nothing(db: Database) -> None:
    with db.session() as s:
        first = assign(s, T)
        event(s, T, "start", first, until=T + timedelta(hours=2))
        event(s, T + timedelta(hours=1), "start", first, until=T + timedelta(hours=4), reported=timedelta(minutes=5))
        event(s, T + timedelta(hours=1, minutes=30), "start", first, outcome="failed", gateway_status=502, until=T + timedelta(hours=4))
        event(s, T + timedelta(hours=3), "stop", first)
    for minutes in (59.5, 60.5, 63, 91, 150, 179.5):  # before its report, after a lost answer, after the first expiry, before the stop
        assert owner(db, T + timedelta(minutes=minutes)) == "gold-a/v1"
    assert owner(db, T + timedelta(minutes=181)) is None


def test_two_candidates_name_nobody() -> None:
    run = ownership.Run("gold-a", 1, "v1", MAGIC, T, None)
    found, why = ownership.owner([run, ownership.Run("gold-b", 2, "v2", MAGIC, T, None)], MAGIC, T + timedelta(hours=1))
    assert found is None and why == "more than one strategy could own it"
    ended = ownership.Run("gold-b", 2, "v2", MAGIC, T, T + timedelta(hours=1))
    late = ownership.Run("gold-a", 1, "v1", MAGIC, T + timedelta(hours=1, seconds=10), None)
    assert ownership.owner([ended, late], MAGIC, T + timedelta(hours=1, seconds=30))[0] is None  # too near the other one's end
    assert ownership.owner([ended, late], MAGIC, T + timedelta(hours=1, seconds=61))[0] == late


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


@pytest.mark.skipif(not POSTGRES, reason="set MAQ_TEST_POSTGRES_URL (database name *_test)")
@pytest.mark.parametrize("table", ["broker_accounts", "ea_assignments"])
def test_the_migration_gives_up_instead_of_holding_every_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    import time

    reset_postgres(postgres_guard(POSTGRES))
    database = Database(POSTGRES)
    database.upgrade()
    for target, step in (("0026_scalping_paper", lambda: database.downgrade("0026_scalping_paper")), ("0027_account_type_ea_magic", database.upgrade)):
        before = database.current_revision()
        with database.engine.connect() as reader:  # a long read: its transaction keeps the table's lock
            reader.execute(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
            started = time.monotonic()
            with pytest.raises(DBAPIError, match="lock timeout"):
                step()
            assert 4 < time.monotonic() - started < 15 and database.current_revision() == before
        step()
        assert database.current_revision() == target
    with database.engine.connect() as connection:
        assert connection.execute(text("SHOW lock_timeout")).scalar_one() == "0"
    database.dispose()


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
    with pytest.raises(ValueError, match="MAQ_ALLOW_SHARED_EA_MAGICS=1"):
        db.downgrade("0026_scalping_paper")
    monkeypatch.setenv("MAQ_ALLOW_SHARED_EA_MAGICS", "1")
    db.downgrade("0026_scalping_paper")
    db.upgrade()
    with db.session() as s:
        assert s.execute(text("SELECT count(*) FROM ea_assignments")).scalar_one() == 2


def test_the_downgrade_waits_for_positions_of_the_scalping_terminal(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The earlier release would price them with primary and call the result reliable."""
    monkeypatch.setenv("MAQ_ALLOW_DROP_ACCOUNT_TYPES", "1")
    with db.session() as s:
        activate(s)
        assert attempt(s, candidate("one"), market(1000, NOW), NOW) == "reserved"
    with pytest.raises(ValueError, match="close them first"):
        db.downgrade("0026_scalping_paper")
    with db.session() as s:
        fill_all(s, market(1000, NOW + timedelta(seconds=2)), NOW + timedelta(seconds=2))
    with pytest.raises(ValueError, match="close them first"):
        db.downgrade("0026_scalping_paper")


def test_a_position_of_the_first_protocol_may_go_back(db: Database) -> None:
    """Primary priced it all along."""
    from maq_api.scalping import protocol

    with db.session() as s:
        bound = service.bound_account(s, EA)
        assert bound is not None
        bound.account_type = None
        activate(s, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
        assert attempt(s, candidate("one"), market(1000, NOW), NOW) == "reserved"
    db.downgrade("0026_scalping_paper")
