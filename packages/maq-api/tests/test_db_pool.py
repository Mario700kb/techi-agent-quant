"""AQ #16 incident 2026-11-30 17:00: no request may hold one pooled connection while it takes a second.

Every GET route the dashboard uses is called once on a loaded install; the pool monitor counts
nested checkouts per request owner. Any nested checkout can deadlock the pool under a page-load
burst (each handler holding one connection and waiting for another).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal

from .test_api_contract import ROUTES


def loaded_client(make_client: Callable[..., TestClient], samples: Any) -> TestClient:
    now = datetime.now(UTC).replace(microsecond=0)
    samples.write_cycle(
        f"{now:%Y%m%dT%H%M%SZ}_EURUSD.json", samples.run_loop_cycle("EURUSD", now.isoformat())
    )
    terminal = SimulatedTerminal(now=now)
    terminal.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    terminal.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    terminal.set_rates("EURUSD", [1.08 + 0.0001 * i for i in range(60)])
    client = make_client(broker_factory=lambda: Mt5Broker(terminal, clock=ManualClock(now)))
    client.post("/api/v1/ingest")
    created = client.post("/api/v1/analysis/requests", json={
        "instrument": "EURUSD", "timeframe": "M15", "mode": "offline_simulation", "agents": ["gpt", "claude"],
    }).json()  # fmt: skip
    for _ in range(200):
        if client.get(f"/api/v1/analysis/requests/{created['id']}").json()["state"] == "completed":
            break
        time.sleep(0.02)
    return client


def nested_by_route(client: TestClient, routes: list[str]) -> dict[str, int]:
    monitor = client.app.state.context.database.pool_monitor  # type: ignore[attr-defined]
    found = {}
    for route in routes:
        before = monitor.nested
        client.get(f"/api/v1/{route}")
        if monitor.nested > before:
            found[route] = monitor.nested - before
    return found


EXTRA = ["agents/gpt", "health", "auth/session", "auth/passkeys", "ai-diagnostics", "ai-diagnostics/evidence",
         "host-health", "paper/signals?engine=binance_spot", "paper-demo/ledger",
         "paper-demo/ledger?mode=demo&limit=5"]  # fmt: skip


@pytest.mark.parametrize("_", [0])
def test_no_dashboard_route_takes_a_second_pooled_connection(
    make_client: Callable[..., TestClient], samples: Any, _: int
) -> None:
    client = loaded_client(make_client, samples)
    found = nested_by_route(client, [*ROUTES, *EXTRA])
    samples_ = client.app.state.context.database.pool_monitor.snapshot()["nested_samples"]  # type: ignore[attr-defined]
    assert found == {}, f"nested checkouts: {found}\n{samples_}"


def test_pool_exhaustion_is_a_clean_503_and_is_counted(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    held = [database.engine.connect() for _ in range(15)]  # every pooled connection taken
    try:
        started = time.perf_counter()
        response = client.get("/api/v1/overview")
        waited = time.perf_counter() - started
        assert response.status_code == 503 and response.headers["retry-after"] == "2"
        assert response.json()["error"] == "database_busy"
        assert waited < 2 * client.app.state.context.settings.db_request_wait_s + 1.0  # type: ignore[attr-defined]
        assert database.pool_monitor.snapshot()["request_refusals"] >= 1
    finally:
        for connection in held:
            connection.close()
    assert client.get("/api/v1/overview").status_code == 200  # recovered without a restart
    assert database.engine.pool.checkedout() == 0


def test_db_pool_observability_route(make_client: Callable[..., TestClient]) -> None:
    assert make_client(authenticated=False).get("/api/v1/system/db-pool").status_code == 401
    client = make_client()
    client.get("/api/v1/overview")
    snap = client.get("/api/v1/system/db-pool").json()
    for key in ("checked_out", "overflow", "checkouts", "nested_checkouts", "acquisition_timeouts",
                "wait_avg_ms", "wait_max_ms", "held_now", "longest_held_s"):  # fmt: skip
        assert key in snap
    assert snap["checkouts"] >= 1 and snap["nested_checkouts"] == 0


def test_read_handlers_give_the_connection_back_before_serialization(
    make_client: Callable[..., TestClient], samples: Any
) -> None:
    """When FastAPI serializes a GET response, the request holds no pooled connection any more
    (serialization needs a worker thread; under overload a held connection would wait for it)."""
    import fastapi.routing as routing

    client = loaded_client(make_client, samples)
    pool = client.app.state.context.database.engine.pool  # type: ignore[attr-defined]
    seen: list[int] = []
    real = routing.serialize_response

    async def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(pool.checkedout())
        return await real(*args, **kwargs)

    routing.serialize_response = spy  # type: ignore[assignment]
    try:
        for route in ("signals", "events", "instruments/analysed", "paper", "risk", "overview"):
            assert client.get(f"/api/v1/{route}").status_code == 200
    finally:
        routing.serialize_response = real  # type: ignore[assignment]
    assert seen and all(n == 0 for n in seen), seen


def test_a_request_waits_only_briefly_for_a_connection(tmp_path: Any) -> None:
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from maq_api.db.session import Database
    from maq_api.logging_setup import request_id_var

    db = Database(f"sqlite:///{tmp_path}/pool.db", request_wait_s=0.3)
    held = [db.engine.connect() for _ in range(15)]
    token = request_id_var.set("req-1")
    try:
        started = time.perf_counter()
        with pytest.raises(PoolTimeout):
            db.engine.connect()
        assert 0.25 < time.perf_counter() - started < 1.5
    finally:
        request_id_var.reset(token)
    assert db.pool_monitor.snapshot()["request_refusals"] == 1
    for connection in held:
        connection.close()


def test_the_event_loop_never_waits_for_the_pool(tmp_path: Any) -> None:
    """A checkout on the event-loop thread gets an idle or overflow connection at once, or is
    refused at once: it never blocks the loop for the pool timeout (AQ #16 root cause)."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.exc import TimeoutError as PoolTimeout
    from sqlalchemy.pool import QueuePool

    from maq_api.db.session import Database

    db = Database(f"sqlite:///{tmp_path}/pool.db")
    assert isinstance(db.engine.pool, QueuePool)
    held = [db.engine.connect() for _ in range(15)]  # pool 5 + overflow 10: exhausted

    async def blocked() -> float:
        started = time.perf_counter()
        with pytest.raises(PoolTimeout):
            db.engine.connect()
        return time.perf_counter() - started

    assert asyncio.run(blocked()) < 0.5
    assert db.pool_monitor.snapshot()["event_loop_refusals"] == 1
    held.pop().close()

    async def free() -> None:
        with db.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    asyncio.run(free())  # an idle connection is handed out on the loop as before
    for connection in held:
        connection.close()
    assert db.engine.pool.checkedout() == 0  # no leak
