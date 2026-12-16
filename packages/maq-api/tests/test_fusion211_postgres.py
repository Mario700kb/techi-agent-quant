"""v03.24.1 on PostgreSQL (MAQ_TEST_POSTGRES_URL, database *_test): the start of a paid analysis is one step (AF21-12), and
the bounded reads work with server-side cursors (AF21-05, -06). SYNTHETIC rows; no provider is ever called."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    AnalysisRequest,
    EvolutionMember,
    MarketSnapshot,
    SignalPaperTrade,
)
from maq_api.db.session import Database
from maq_api.research import ledger_cache, trial_ledger
from maq_api.routes import research_learning as rl
from maq_api.services import ai_diagnostics, analysis, signal_paper
from maq_api.services.analysis import AnalysisError, AnalysisService

from .test_factory_postgres import race
from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres
from .test_trial_accounting_v2 import _evidence, _factory

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL")
CODE = "ABC234"


@pytest.fixture
def pg(make_client: Callable[..., TestClient]) -> Iterator[TestClient]:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    client = make_client(database_url=url, paid_analysis_enabled=True, background_tasks=False)
    yield client
    client.app.state.context.database.engine.dispose()  # type: ignore[attr-defined]
    reset_postgres(url)


@pytest.fixture
def service(pg: TestClient, monkeypatch: pytest.MonkeyPatch) -> AnalysisService:
    found: AnalysisService = pg.app.state.context.analysis  # type: ignore[attr-defined]
    monkeypatch.setattr(found, "disabled_reason", lambda *_a, **_k: None)
    monkeypatch.setattr(found, "usage_limits", lambda *_a, **_k: {})  # one call is left: each confirmation alone is allowed
    return found


def waiting(database: Database, n: int) -> list[str]:
    ids = []
    with database.session() as db:
        for _ in range(n):
            row = AnalysisRequest(instrument="XAUUSD", timeframe="M15", mode="research", agents={"ids": ["gpt"]}, paid_calls=1,
                                  state="awaiting_confirmation", confirmation_hash=analysis._hash(CODE),
                                  confirmation_expires_at=datetime.now(UTC) + timedelta(minutes=5))  # fmt: skip
            db.add(row)
            db.flush()
            ids.append(str(row.id))
    return ids


def test_two_confirmations_in_flight_start_one_analysis(service: AnalysisService) -> None:
    """The exact overlap: the second confirmation runs while the first one is not committed yet."""
    database = service.database
    first, second = waiting(database, 2)
    with database.session() as one:
        assert service.confirm(one, first, code=CODE, acknowledge_costs=True, scheduled=True).state == "queued"
        with pytest.raises(AnalysisError) as refused, database.session() as two:
            service.confirm(two, second, code=CODE, acknowledge_costs=True)
        assert refused.value.code == "busy"
    with database.session() as db:
        assert sorted(db.scalars(select(AnalysisRequest.state))) == ["awaiting_confirmation", "queued"]
        # the first one is committed: now the ordinary check refuses, and after it ended the second may start
        with pytest.raises(AnalysisError, match="queued or running"):
            service.confirm(db, second, code=CODE, acknowledge_costs=True)
        db.get(AnalysisRequest, first).state = "completed"  # type: ignore[union-attr]
        db.flush()
        assert service.confirm(db, second, code=CODE, acknowledge_costs=True).state == "queued"


def test_many_confirmations_at_once_start_one_analysis(service: AnalysisService) -> None:
    ids = waiting(service.database, 8)

    def confirm(i: int) -> str:
        with service.database.session() as db:
            return str(service.confirm(db, ids[i], code=CODE, acknowledge_costs=True).state)

    for _ in range(3):
        found = race(8, confirm)
        assert all(x == "queued" or (isinstance(x, AnalysisError) and x.code in ("busy", "conflict")) for x in found)
    with service.database.session() as db:
        assert list(db.scalars(select(AnalysisRequest.state))).count("queued") == 1


def test_the_ledger_and_the_pages_read_in_portions(pg: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    database = pg.app.state.context.database  # type: ignore[attr-defined]
    daily = {f"2024-03-{d:02d}": float(d % 5 - 2) for d in range(4, 30)}
    with database.session() as db:
        _factory(db)
        _evidence(db, "e" * 63 + "1", "0" * 64)
        for k in range(7):  # 5 distinct hypotheses, 7 executions
            db.add(EvolutionMember(campaign_key=f"ev-{k // 5}", member_key=f"{k % 5:064x}", version_id=f"{k:064x}", generation=k,
                                   origin="random", niche="n", parents=[], spec={}, status="screened",
                                   metrics={"base": {"daily": daily}}))  # fmt: skip
    with database.session() as db:
        monkeypatch.setattr(trial_ledger, "READ_PORTION", 2)
        found = trial_ledger._evolution_detail(db)
        assert found is not None and (found["n"], found["executions"], len(found["units"])) == (5, 7, 5)
        portions = ledger_cache.compute(db)
        monkeypatch.setattr(trial_ledger, "READ_PORTION", 1000)
        assert ledger_cache.compute(db) == portions
    with database.session() as db:
        body = rl.learning(db, pg.app.state.context, Response())  # type: ignore[attr-defined]
        assert body["trial_accounting"]["n_raw"] == portions["n_raw"]
        assert ai_diagnostics.diagnostics(db)["snapshots"]["runs"] == 0
        assert ai_diagnostics.snapshot_status(db)["retention"]["recorded"] == 0


def test_the_curve_reads_one_quote_per_point(pg: TestClient) -> None:
    database = pg.app.state.context.database  # type: ignore[attr-defined]
    start = datetime(2026, 1, 5, 12, tzinfo=UTC)
    with database.session() as db:
        db.add_all(MarketSnapshot(instrument="XAUUSD", bid=1000 + k, ask=1001 + k, source="x", data_origin="demo",
                                  quote_time=start + timedelta(minutes=k), observed_at=start + timedelta(minutes=k))
                   for k in range(120))  # fmt: skip
        db.flush()
        trade = SignalPaperTrade(id="t", engine="mt5", instrument="XAUUSD", side="BUY", volume=0.1, entry_price=1000.0, stop_loss=900,
                                 status="open", opened_at=start, expires_at=start + timedelta(hours=9),
                                 details={"tick_size": 0.01, "tick_value_used": 1.0})  # fmt: skip
        signal_paper._CURVE_CACHE.clear()
        curve, _ = signal_paper.equity_curve(db, [trade], now=start + timedelta(minutes=60))
        signal_paper._CURVE_CACHE.clear()
    for point in curve:
        minutes = int((datetime.fromisoformat(point["ts"]) - start).total_seconds() // 60)
        assert point["equity"] == pytest.approx(10_000 + minutes * 10)
    assert len(curve) == 13
