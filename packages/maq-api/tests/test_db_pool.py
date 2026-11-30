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


EXTRA = ["agents/gpt", "health", "auth/session", "ai-diagnostics", "ai-diagnostics/evidence",
         "host-health", "paper/signals?engine=binance_spot"]  # fmt: skip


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
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    pool = database.engine.pool
    timed = pool._do_get  # the monitor's timing wrapper around the real acquisition
    real = getattr(timed, "__wrapped__", None)

    def exhausted() -> Any:
        raise PoolTimeout("QueuePool limit reached (test)")

    # put the failure UNDER the monitor's wrapper, so the monitor sees and counts it
    database.engine.pool._do_get = exhausted
    database.engine.pool._maq_timed = False
    database.pool_monitor.attach()
    response = client.get("/api/v1/overview")
    assert response.status_code == 503 and response.headers["retry-after"] == "2"
    assert response.json()["error"] == "database_busy"
    assert database.pool_monitor.snapshot()["acquisition_timeouts"] >= 1
    database.engine.pool._do_get = timed if real is None else real
    database.engine.pool._maq_timed = True
    assert client.get("/api/v1/overview").status_code == 200  # recovered without a restart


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
    """A GET handler's connection returns to the pool when the handler returns, not after the
    response is serialized (priority inversion under overload, AQ #16)."""
    from sqlalchemy import event

    client = loaded_client(make_client, samples)
    engine = client.app.state.context.database.engine  # type: ignore[attr-defined]
    order: list[str] = []
    event.listen(engine, "checkin", lambda *_: order.append("checkin"))
    import fastapi.routing as routing

    real = routing.serialize_response

    async def spy(*args: Any, **kwargs: Any) -> Any:
        order.append("serialize")
        return await real(*args, **kwargs)

    routing.serialize_response = spy  # type: ignore[assignment]
    try:
        assert client.get("/api/v1/signals").status_code == 200
    finally:
        routing.serialize_response = real  # type: ignore[assignment]
    assert "serialize" in order and order.index("checkin") < order.index("serialize")
