"""Phase C on PostgreSQL 18.7: concurrency, duplicate prevention and transactional integrity of
the campaign and registry records (MAQ_TEST_POSTGRES_URL, database name *_test; skipped
otherwise). Real threads, separate connections: the database decides, not the application."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryDataset,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.db.session import Database
from maq_api.factory import evidence

from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL"
)
V = "d" * 64
DS = "e" * 64


@pytest.fixture
def pg() -> Iterator[Database]:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    db = Database(url)
    db.upgrade()
    with db.session() as s:
        s.add(FactoryStrategyVersion(id=V, strategy_id="SF-T", version_label="0.1", status="RESEARCH",
                                     engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={}))  # fmt: skip
        s.add(FactoryDataset(id=DS, instrument="XAUUSD", timeframe="M5", source="test",
                             first_bar=func.now(), last_bar=func.now(), rows=1))  # fmt: skip
        s.flush()
        s.add(FactoryCampaign(name="c1", program="SF-T", template_version_id=V, dataset_id=DS, server="S",
                              preregistration={}, preregistration_sha256="f" * 64))  # fmt: skip
    yield db
    db.dispose()
    reset_postgres(url)


def race(n: int, work: Callable[[int], Any]) -> list[Any]:
    """Run ``work`` in ``n`` threads released together; return each result or exception."""
    barrier, out = threading.Barrier(n), [None] * n

    def go(i: int) -> None:
        barrier.wait()
        try:
            out[i] = work(i)
        except Exception as exc:
            out[i] = exc

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_two_processes_can_never_reserve_the_same_call(pg: Database) -> None:
    def reserve(i: int) -> int:
        with pg.session() as s:
            camp = s.scalars(
                select(FactoryCampaign).where(FactoryCampaign.name == "c1").with_for_update()
            ).one()
            row = FactoryGenerationRun(campaign_id=camp.id, kind="reserved", provider="claude", model="m",
                                       details={"i": i}, cost_usd=0.3, reservation_slot=1)  # fmt: skip
            s.add(row)
            s.flush()
            return row.id

    results = race(8, reserve)
    assert sum(isinstance(r, int) for r in results) == 1
    assert all(isinstance(r, IntegrityError) for r in results if not isinstance(r, int))
    with pg.session() as s:
        assert s.scalar(select(func.count()).select_from(FactoryGenerationRun)) == 1


def test_a_lifecycle_event_and_a_freeze_are_recorded_once_under_concurrency(pg: Database) -> None:
    with pg.session() as s:
        run = FactoryGenerationRun(
            campaign_id=1, kind="completed", provider="claude", model="m", details={}, cost_usd=0
        )
        s.add(run)
        s.flush()
        cand = FactoryCandidate(campaign_id=1, generation_run_id=run.id, position=1, status="accepted",
                                research={}, problems=[])  # fmt: skip
        s.add(cand)
        s.flush()
        cid = cand.id

    def event(kind: str) -> Callable[[int], int]:
        def work(_: int) -> int:
            with pg.session() as s:
                row = FactoryCandidateEvent(campaign_id=1, candidate_id=cid if kind != "frozen" else None,
                                            event=kind, details={})  # fmt: skip
                s.add(row)
                s.flush()
                return row.id

        return work

    for kind in ("registered", "frozen"):
        results = race(6, event(kind))
        assert sum(isinstance(r, int) for r in results) == 1, kind
    with pg.session() as s:
        assert s.scalar(select(func.count()).select_from(FactoryCandidateEvent)) == 2


def test_concurrent_registrations_of_one_version_create_one_row(pg: Database) -> None:
    def register(i: int) -> str:
        with pg.session() as s:
            s.add(FactoryStrategyVersion(id="a" * 64, strategy_id="SF-T-C01-01", version_label="1.0", status="RESEARCH",
                                         engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={"i": i},
                                         source_file="generated:c1:1"))  # fmt: skip
            s.flush()
            return "created"

    results = race(6, register)
    assert results.count("created") == 1
    with pg.session() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(FactoryStrategyVersion)
                .where(FactoryStrategyVersion.id == "a" * 64)
            )
            == 1
        )


def test_concurrent_chain_appends_never_fork_the_chain(pg: Database) -> None:
    """The advisory lock in ``append_trial`` serialises writers: every row links to the previous."""

    def append(i: int) -> int:
        with pg.session() as s:
            row = evidence.append_trial(s, version_id=V, dataset_id=DS, kind="evidence_inherited",
                                        settings={"i": i}, result=None, verdict="REFUSED")  # fmt: skip
            return row.id

    results = race(10, append)
    assert all(isinstance(r, int) for r in results), results
    with pg.session() as s:
        chain = evidence.verify_chain(s)
        assert chain == {**chain, "rows": 10, "ok": True}
        prevs = [t.prev_hash for t in s.scalars(select(FactoryTrial).order_by(FactoryTrial.id))]
        assert len(set(prevs)) == 10  # no two rows share a predecessor (no fork)


def test_records_are_append_only_and_a_failed_transaction_leaves_nothing(pg: Database) -> None:
    with pytest.raises(Exception, match="append-only"), pg.session() as s:
        s.execute(text("UPDATE factory_campaigns SET name = 'x'"))
    with pytest.raises(IntegrityError), pg.session() as s:
        s.add(FactoryGenerationRun(campaign_id=1, kind="reserved", provider="claude", model="m", details={}, cost_usd=0,
                                   reservation_slot=7))  # fmt: skip
        s.flush()
        s.add(FactoryGenerationRun(campaign_id=1, kind="reserved", provider="claude", model="m", details={}, cost_usd=0,
                                   reservation_slot=7))  # the same slot: the whole transaction rolls back  # fmt: skip
        s.flush()
    with pg.session() as s:
        assert s.scalar(select(func.count()).select_from(FactoryGenerationRun)) == 0
