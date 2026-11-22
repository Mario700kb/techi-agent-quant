"""WP4: the Binance public market-data feed (T-BINR-04, T-BIN-05/06/10, T-BINR-03 in miniature)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from maq_api.db.models import MarketCandle, MarketInstrument, ProviderStatus, SystemEvent
from maq_api.db.session import Database
from maq_api.services.binance_feed import BinanceFeed
from maq_api.services.events import EventRecorder
from maq_api.services.freshness import Freshness
from maq_api.settings import ApiSettings
from maq_api.status import ConnectionState
from maq_markets.binance.testing import FakeBinance

SUNDAY_0807 = datetime(2026, 11, 22, 8, 7, tzinfo=UTC).timestamp()  # FX closed, crypto open
M15 = 900_000


class Clock:
    def __init__(self) -> None:
        self.now = SUNDAY_0807

    def __call__(self) -> float:
        return self.now

    def ms(self) -> int:
        return int(self.now * 1000)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake(clock: Clock) -> FakeBinance:
    return FakeBinance(clock.ms)


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    db = Database(f"sqlite:///{tmp_path / 'feed.db'}")
    db.upgrade()
    yield db
    db.dispose()


def make_feed(database: Database, fake: FakeBinance, clock: Clock, **env: Any) -> BinanceFeed:
    base = ApiSettings.from_env({"MAQ_HOME": str(Path.cwd())})
    values = {"binance_enabled": True, "binance_reachability_passed": "2026-11-22", **env}
    return BinanceFeed(replace(base, **values), database, EventRecorder(1000),
                       transport=fake.transport(), clock=clock)  # fmt: skip


def poll(feed: BinanceFeed) -> None:
    asyncio.run(feed.poll_once())


def count(database: Database, model: Any, *where: Any) -> int:
    with database.session() as session:
        return int(session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def test_off_by_default_and_nothing_is_sent(database: Database, fake: FakeBinance,
                                            clock: Clock) -> None:  # fmt: skip
    feed = make_feed(database, fake, clock, binance_enabled=False)
    assert feed.snapshot.state is ConnectionState.NOT_CONFIGURED
    asyncio.run(feed.run_forever())  # returns at once
    poll(feed)
    assert fake.requests == []


def test_t_binr_04_no_call_before_the_reachability_gate_is_recorded(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    feed = make_feed(database, fake, clock, binance_reachability_passed=None)
    assert feed.snapshot.state is ConnectionState.ERROR
    assert feed.snapshot.detail.startswith("region_gate_not_passed")
    asyncio.run(feed.run_forever())
    poll(feed)
    assert fake.requests == []


def test_first_poll_reads_rules_quotes_and_ten_days_of_closed_candles(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    feed = make_feed(database, fake, clock)
    poll(feed)
    snap = feed.snapshot
    assert snap.state is ConnectionState.CONNECTED, snap.detail
    assert set(snap.quotes) == {"BTCUSDT", "ETHUSDT"}
    assert snap.rules["BTCUSDT"].trading and snap.rules["BTCUSDT"].unknown_filters
    assert count(database, MarketCandle) == 2 * 999  # the forming 08:00 candle is not stored
    assert count(database, MarketInstrument) == 2
    assert snap.last_closed["BTCUSDT"] == datetime(2026, 11, 22, 7, 45, tzinfo=UTC)
    assert snap.gaps == {"BTCUSDT": [], "ETHUSDT": []}
    verdict = feed.verdict("BTCUSDT")
    assert verdict.current and verdict.session.state == "always_open"  # a Sunday: still fresh
    assert count(database, ProviderStatus) == 1
    assert {method for method, _, _ in fake.requests} == {"GET"}


def test_steady_polls_read_only_quotes_until_a_candle_closes(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    feed = make_feed(database, fake, clock)
    poll(feed)
    fake.requests.clear()
    for _ in range(30):  # one minute at 2 s
        clock.now += 2
        poll(feed)
    assert set(fake.paths()) == {"/api/v3/ticker/bookTicker"}
    assert sum(fake.used.values()) <= 0.025 * 6000 + 30  # about 2 % of Binance's limit
    clock.now += 8 * 60 + 5  # 08:16: the 08:00 candle has closed
    fake.requests.clear()
    poll(feed)
    klines = [params for _, path, params in fake.requests if path == "/api/v3/klines"]
    assert len(klines) == 2
    assert klines[0]["startTime"] == str(
        int(datetime(2026, 11, 22, 8, 0, tzinfo=UTC).timestamp() * 1000)
    )
    assert count(database, MarketCandle) == 2 * 1000
    assert count(database, ProviderStatus) == 1  # still connected: no new state row


def test_an_interruption_backs_off_then_backfills_exactly_the_missing_candles(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    feed = make_feed(database, fake, clock)
    poll(feed)
    fake.force_timeout()
    clock.now += 2
    poll(feed)
    snap = feed.snapshot
    assert snap.state is ConnectionState.DISCONNECTED and snap.next_attempt_at is not None
    sent = len(fake.requests)
    poll(feed)  # inside the backoff window: nothing is sent
    assert len(fake.requests) == sent
    clock.now += 3600  # an hour later Binance answers again
    poll(feed)
    assert feed.snapshot.state is ConnectionState.CONNECTED
    assert count(database, MarketCandle) == 2 * (999 + 4)  # 08:00 .. 08:45 closed meanwhile
    assert feed.snapshot.gaps == {"BTCUSDT": [], "ETHUSDT": []}
    assert count(database, ProviderStatus) == 3  # connected -> disconnected -> connected


def test_a_restart_reloads_without_duplicates_or_conflicts(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    poll(make_feed(database, fake, clock))
    clock.now += 20 * 60  # the api restarts 20 minutes later
    restarted = make_feed(database, fake, clock)
    poll(restarted)
    assert count(database, MarketCandle) == 2 * 1000
    assert restarted.snapshot.conflicts == 0 and restarted.snapshot.gaps["BTCUSDT"] == []


def test_a_gap_binance_cannot_fill_stays_reported(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    hole = clock.ms() // M15 * M15 - 10 * M15
    fake.symbols["ETHUSDT"].missing_opens.add(hole)
    feed = make_feed(database, fake, clock)
    poll(feed)
    gap_start = datetime.fromtimestamp(hole / 1000, UTC)
    assert feed.snapshot.gaps["ETHUSDT"] == [(gap_start, gap_start)]
    fake.symbols["ETHUSDT"].missing_opens.clear()
    clock.now += 2
    poll(feed)  # a pending gap is retried and filled
    assert feed.snapshot.gaps["ETHUSDT"] == []


def test_rate_limits_and_bans_stop_the_feed_and_are_recorded(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    feed = make_feed(database, fake, clock)
    poll(feed)
    fake.force(429, retry_after=120)
    clock.now += 2
    poll(feed)
    snap = feed.snapshot
    assert snap.state is ConnectionState.ERROR and "429" in snap.detail
    assert snap.next_attempt_at == datetime.fromtimestamp(clock.now + 120, UTC)
    clock.now += 121
    fake.force(418, retry_after=600)
    poll(feed)
    assert "banned" in feed.snapshot.detail
    with database.session() as session:
        codes = dict(session.execute(select(SystemEvent.code, SystemEvent.severity)).all())
    assert codes["binance_rate_limited"] == "warning" and codes["binance_banned"] == "critical"
    clock.now += 2  # banned: the quote ages and is never fresh again until Binance answers
    assert feed.verdict("BTCUSDT").state is Freshness.STALE


def test_a_halted_symbol_is_market_closed(database: Database, fake: FakeBinance,
                                           clock: Clock) -> None:  # fmt: skip
    fake.symbols["ETHUSDT"].status = "HALT"
    feed = make_feed(database, fake, clock)
    poll(feed)
    verdict = feed.verdict("ETHUSDT")
    assert verdict.state is Freshness.MARKET_CLOSED and verdict.reason == "halted"
    assert feed.verdict("BTCUSDT").current


def test_a_host_outside_the_allowlist_is_refused(database: Database, fake: FakeBinance,
                                                  clock: Clock) -> None:  # fmt: skip
    feed = make_feed(database, fake, clock, binance_host="api.binance.us")
    poll(feed)
    assert feed.snapshot.state is ConnectionState.ERROR
    assert "not an allowed" in feed.snapshot.detail and fake.requests == []


def test_retention_deletes_old_candles(database: Database, fake: FakeBinance,
                                       clock: Clock) -> None:  # fmt: skip
    feed = make_feed(database, fake, clock, binance_candle_retention_days=7)
    poll(feed)
    cutoff = datetime.fromtimestamp(clock.now, UTC) - timedelta(days=7)
    assert count(database, MarketCandle, MarketCandle.open_time < cutoff) == 0
    assert count(database, MarketCandle) > 0


def test_a_candle_stored_before_binance_finalised_it_is_repaired_on_restart(
    database: Database, fake: FakeBinance, clock: Clock
) -> None:
    """Found live 2026-11-22: 8 candles stored 0-3 s after their close differed slightly from
    Binance's final version and were reported again on every restart."""
    from decimal import Decimal

    poll(make_feed(database, fake, clock))
    with database.session() as session:
        rows = list(session.scalars(select(MarketCandle).where(MarketCandle.symbol == "BTCUSDT")
                                    .order_by(MarketCandle.open_time.desc()).limit(2)))  # fmt: skip
        early, late = rows
        early.volume = Decimal("1.5")  # stored 1 s after its close, before Binance finished it
        early.received_at = early.close_time + timedelta(seconds=1)
        late.volume = Decimal("2.5")  # stored an hour after its close: a real change
        late.received_at = late.close_time + timedelta(hours=1)
        early_open, late_open = early.open_time, late.open_time
    clock.now += 60
    restarted = make_feed(database, fake, clock)
    poll(restarted)
    with database.session() as session:
        volumes = {r.open_time: r.volume for r in session.scalars(select(MarketCandle).where(
            MarketCandle.symbol == "BTCUSDT", MarketCandle.open_time.in_([early_open, late_open])))}  # fmt: skip
        codes = [e.code for e in session.scalars(select(SystemEvent))]
    assert volumes[early_open] == Decimal("12.5")  # Binance's version
    assert volumes[late_open] == Decimal("2.5")  # the first version is kept, and reported
    assert "binance_candle_repaired" in codes and "binance_candle_conflict" in codes
    assert restarted.snapshot.conflicts == 1
