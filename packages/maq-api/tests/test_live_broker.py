"""2026-11-22: the broker link is read every 2 s without extra load where it does not help.

- account, positions and quotes every poll (2 s by default);
- the 7-day deal history at most every ``deals_poll_seconds`` (30 s);
- quotes written to the database at most every ``snapshot_persist_seconds`` (10 s, as before);
- a poll moves only the market counter, so the dashboard refetches the broker views and not
  every query; the stream reports both counters.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import MarketSnapshot
from maq_api.services.market import MarketMonitor
from maq_api.settings import ApiSettings
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal


def test_the_broker_link_is_read_every_two_seconds_by_default() -> None:
    settings = ApiSettings.from_env({})
    assert settings.market_poll_seconds == 2
    assert settings.deals_poll_seconds == 30
    assert settings.snapshot_persist_seconds == 10
    tuned = ApiSettings.from_env({"MAQ_API_MARKET_POLL_SECONDS": "5", "MAQ_API_DEALS_POLL_SECONDS": "60",
                                  "MAQ_API_SNAPSHOT_PERSIST_SECONDS": "20"})  # fmt: skip
    assert (
        tuned.market_poll_seconds,
        tuned.deals_poll_seconds,
        tuned.snapshot_persist_seconds,
    ) == (5, 60, 20)
    # the floor stays 2 s: a faster poll is refused, not silently used
    assert ApiSettings.from_env({"MAQ_API_MARKET_POLL_SECONDS": "1"}).market_poll_seconds >= 2


class CountingBroker(Mt5Broker):
    def __init__(self, terminal: SimulatedTerminal, clock: ManualClock) -> None:
        super().__init__(terminal, clock=clock)
        self.deal_reads = 0

    async def closed_trades(self, since: datetime | None = None) -> Any:
        self.deal_reads += 1
        return await super().closed_trades(since)


def connected(
    make_client: Callable[..., TestClient],
) -> tuple[TestClient, CountingBroker, MarketMonitor]:
    now = datetime.now(UTC).replace(microsecond=0)
    terminal = SimulatedTerminal(now=now)
    terminal.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    terminal.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    broker = CountingBroker(terminal, ManualClock(now))
    client = make_client(broker_factory=lambda: broker)
    monitor: MarketMonitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    return client, broker, monitor


def poll(monitor: MarketMonitor) -> None:
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(monitor.poll_once())
    finally:
        loop.close()


def snapshot_rows(client: TestClient) -> int:
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        return int(session.scalar(select(func.count(MarketSnapshot.id))) or 0)


def test_deals_are_read_every_thirty_seconds_not_every_poll(
    make_client: Callable[..., TestClient],
) -> None:
    _, broker, monitor = connected(make_client)
    poll(monitor)
    assert monitor.snapshot.state.value == "connected" and broker.deal_reads == 1
    poll(monitor)
    poll(monitor)
    assert broker.deal_reads == 1  # account, positions and quotes were read; the history was kept
    assert monitor.snapshot.deals is not None  # kept, never turned into "unknown"
    monitor._deals_read_at = datetime.now(UTC) - timedelta(seconds=31)
    poll(monitor)
    assert broker.deal_reads == 2


def test_quotes_are_recorded_at_most_every_ten_seconds(
    make_client: Callable[..., TestClient],
) -> None:
    client, _, monitor = connected(make_client)
    poll(monitor)
    first = snapshot_rows(client)
    assert first >= 2  # EURUSD and XAUUSD
    poll(monitor)
    poll(monitor)
    assert snapshot_rows(client) == first  # the 2 s polls do not multiply the stored history
    monitor._snapshot_written_at = datetime.now(UTC) - timedelta(seconds=11)
    poll(monitor)
    assert snapshot_rows(client) == 2 * first


def test_quote_history_keeps_the_newest_retention_rows_without_counting_the_table(
    make_client: Callable[..., TestClient],
) -> None:
    """SF-2A (2026-11-23): the retention prunes by id (one index lookup), keeps the newest rows."""
    client, _, monitor = connected(make_client)
    monitor.settings = replace(monitor.settings, snapshot_retention=5)
    for _ in range(6):  # 2 instruments x 6 writes = 12 rows written
        monitor._snapshot_written_at = datetime.now(UTC) - timedelta(seconds=11)
        poll(monitor)
    with client.app.state.context.database.session() as session:  # type: ignore[attr-defined]
        ids = sorted(session.scalars(select(MarketSnapshot.id)))
    assert len(ids) == 5 and ids == list(range(ids[-1] - 4, ids[-1] + 1))  # the newest five


def test_a_poll_moves_the_market_counter_only(make_client: Callable[..., TestClient]) -> None:
    client, _, monitor = connected(make_client)
    context = client.app.state.context  # type: ignore[attr-defined]
    data_before, market_before = context.change_counter, context.market_counter
    poll(monitor)
    poll(monitor)
    assert context.market_counter == market_before + 2
    assert context.change_counter == data_before  # no full dashboard refetch for a quote change
    with client.stream("GET", "/api/v1/stream", params={"once": "true"}) as response:
        payload = json.loads("".join(response.iter_text()).split("data: ", 1)[1])
    assert (
        payload["market"] == context.market_counter and payload["version"] == context.change_counter
    )
