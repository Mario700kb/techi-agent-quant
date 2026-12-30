"""The live ticks of one further terminal inside the api (MT-4): the only consumer of its gateway's tick stream.

``TickFeed`` is the sink of ``maq_brokers.tick_stream``: it keeps the latest ticks in order, knows whether the source is alive, and
measures every hour. Two readers share it: the tick protocol of Scalping (every tick) and the dashboard's live channel (the latest
one). It reads nothing from another terminal and never answers with a price it was not sent.

``TickMeter`` stores one aggregate per UTC hour as ``tick_hour`` (no price), like ``feed_hour``: the evidence the tick protocol needs.
"""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from maq_api.fusion2.s0 import session_of
from maq_brokers.tick_stream import Hello, StreamTick

log = logging.getLogger(__name__)

CAPACITY: Final = 20_000
ALIVE_SECONDS: Final = 3.0  # between two messages; heartbeats come every second
LATE_SECONDS: Final = 10.0  # from the broker's time to here: older is no price at all
AHEAD_SECONDS: Final = 2.0  # a broker's time later than ours by more than this is a wrong clock (protocol.MAX_CLOCK_AHEAD_SECONDS)
SOURCE_SECONDS: Final = 2.0  # since the gateway's last good read of the terminal
EVENT: Final = "tick_hour"
SCHEMA: Final = "techi-tick-hour/2"  # /2 (2026-12-21): open seconds follow the broker's own hours (market_open), 16:00 to 17:00 New York included
MAX_SAMPLES: Final = 60_000  # per hour and measure; of a busier hour an even random part, never only its beginning


@dataclass(frozen=True, slots=True)
class FeedTick:
    n: int  # this process's own count: where a reader is
    stream: str
    seq: int
    at: datetime  # the broker's time
    bid: float
    ask: float
    collected: datetime  # read from the terminal by the gateway
    observed: datetime  # arrived here

    @property
    def age(self) -> float:
        """Seconds from the broker's time to here. It contains the difference of the two clocks."""
        return (self.observed - self.at).total_seconds()


def _utc(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


class TickFeed:
    """Filled on the event loop, read from any thread."""

    def __init__(self, terminal_id: str, instrument: str, *, capacity: int = CAPACITY,
                 monotonic: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self.terminal_id, self.instrument, self.monotonic = terminal_id, instrument, monotonic
        self._ticks: deque[FeedTick] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self.n = 0
        self.greeting: Hello | None = None
        self.connected = False
        self.facts: dict[str, Any] = {}
        self.reason: str | None = "not connected yet"
        self._heard: float | None = None
        self._down_since: float | None = None
        self.reconnections: deque[float] = deque(maxlen=200)  # seconds without a connection, each
        self.losses: Counter[str] = Counter()
        self._unsettled: float | None = None  # when the latest new stream, loss or disconnection happened (monotonic)
        self.unsettled_by: str | None = None  # ... and what it was, for the record of a refusal
        self.fresh = asyncio.Event()
        self.meter = TickMeter(self)

    # ------------------------------------------------------------ the sink
    def hello(self, hello: Hello) -> None:
        now = self.monotonic()
        if self._down_since is not None:
            self.reconnections.append(now - self._down_since)
            self.meter.reconnected(now - self._down_since)
        if self.greeting is None:
            self.unsettled_by = "first_connection"
        elif hello.stream != self.greeting.stream:
            self.unsettled_by = "new_stream"
        else:
            self.unsettled_by = f"reconnected: {self.reason or 'not named'}"
        self.greeting, self.connected, self.reason, self._heard, self._down_since = hello, True, None, now, None
        self._unsettled = now
        self.facts = {}  # a state is only known from this connection's own heartbeat

    def ticks(self, ticks: list[StreamTick]) -> None:
        self._heard = self.monotonic()
        added = []
        for t in ticks:
            self.n += 1
            added.append(FeedTick(self.n, t.stream, t.seq, _utc(t.time_ms), t.bid, t.ask, _utc(t.collected_ms), _utc(t.received_ms)))
        with self._lock:
            self._ticks.extend(added)
        self.meter.ticks(added)
        self.fresh.set()

    def heartbeat(self, facts: dict[str, Any]) -> None:
        self._heard, self.facts = self.monotonic(), facts
        self.meter.heartbeat(facts)

    def lost(self, reason: str) -> None:
        self.losses[reason] += 1
        self._unsettled, self.unsettled_by = self.monotonic(), f"lost: {reason}"
        self.meter.lost += 1
        log.warning("live ticks of %s: some are missing (%s)", self.terminal_id, reason)

    def disconnected(self, reason: str) -> None:
        if self.connected:
            self._down_since = self.monotonic()
        self.connected, self.reason, self._unsettled, self.unsettled_by = False, reason, self.monotonic(), f"disconnected: {reason}"
        self.fresh.set()

    # ------------------------------------------------------------ readers
    def problem(self) -> str | None:
        """Why the latest tick is not known to be the current price. None: the source is alive, also in a quiet market."""
        if not self.connected:
            return self.reason or "not connected"
        last = self.latest()
        if last is None or self.greeting is None or last.stream != self.greeting.stream:
            return "no tick yet"  # the latest one belongs to an earlier stream, perhaps to another account
        if last.age > LATE_SECONDS:
            return "the ticks arrive too late"  # nothing can be closed at them either, also not by an emergency stop
        if self._heard is None or self.monotonic() - self._heard > ALIVE_SECONDS:
            return "silent"
        if not self.facts:
            return "no heartbeat yet"
        since = self.facts.get("since_good_read_s")
        if self.facts.get("state") != "live" or since is None or since > SOURCE_SECONDS:
            return f"source {self.facts.get('state') or 'unknown'}"
        if self.facts.get("terminal_connected") is not True:
            return "the terminal has no connection to its server"
        return None

    def clock_ahead(self, limit: float) -> str | None:
        """Whether the latest tick comes from the future: the offset of the trade server's clock is wrong. Kept apart from ``problem``: the price itself is
        current, so what is open can still be closed at it. Entries are refused by the engine (``quote_clock_ahead``)."""
        last = self.latest()
        return "the broker's clock is ahead of the server" if last is not None and last.age < -limit else None

    def settled_for(self) -> float | None:
        """Seconds since the latest new stream, reported loss or disconnection; None while not connected or never greeted."""
        if not self.connected or self._unsettled is None:
            return None
        return self.monotonic() - self._unsettled

    def count_since(self, since: datetime) -> int:
        """Ticks of the current stream that arrived here at or after ``since``."""
        stream = self.greeting.stream if self.greeting is not None else None
        with self._lock:
            n = 0
            for t in reversed(self._ticks):
                if t.observed < since:
                    break
                n += t.stream == stream
            return n

    def latest(self) -> FeedTick | None:
        with self._lock:
            return self._ticks[-1] if self._ticks else None

    def after(self, n: int) -> list[FeedTick]:
        """Every kept tick after count ``n``, in order. A reader finds a hole by itself: stream and number do not continue."""
        with self._lock:
            if not self._ticks or n >= self._ticks[-1].n:
                return []
            first = max(n + 1 - self._ticks[0].n, 0)
            return [self._ticks[i] for i in range(first, len(self._ticks))]

    def source(self) -> dict[str, str | None]:
        hello = self.greeting
        return {"terminal_id": self.terminal_id, "broker_server": hello.server if hello else None,
                "account_login_masked": hello.login_masked if hello else None}  # fmt: skip

    async def wait(self, seconds: float) -> None:
        try:
            async with asyncio.timeout(seconds):  # never asyncio.wait_for: before Python 3.12 it can swallow a cancellation
                await self.fresh.wait()
        except TimeoutError:
            return
        self.fresh.clear()

    def view(self) -> dict[str, Any]:
        """For the panel and the health page: no price."""
        downs = list(self.reconnections)
        return {"terminal_id": self.terminal_id, "connected": self.connected, "problem": self.problem(), "ticks": self.n,
                "reconnections": len(downs), "longest_outage_s": round(max(downs), 2) if downs else None, "losses": dict(self.losses),
                "source": self.source(), "gateway": self.facts, "hour": self.meter.record()}  # fmt: skip


def quantiles(values: list[float], digits: int = 1) -> dict[str, float | int | None]:
    ordered = sorted(values)

    def at(q: float) -> float | None:
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], digits) if ordered else None

    return {"n": len(ordered), "p50": at(0.5), "p95": at(0.95), "p99": at(0.99), "max": round(ordered[-1], digits) if ordered else None}


class Sample:
    """At most ``MAX_SAMPLES`` of the values of an hour, every one with the same chance (reservoir)."""

    def __init__(self) -> None:
        self.seen = 0

    def place(self) -> int | None:
        """Where the next value goes: the end of the list (its length), the place of an earlier one, or nowhere."""
        self.seen += 1
        if self.seen <= MAX_SAMPLES:
            return self.seen - 1
        at = random.randrange(self.seen)  # noqa: S311 (a sample, no secret)
        return at if at < MAX_SAMPLES else None


def put(values: list[Any], at: int, value: Any) -> None:
    if at == len(values):
        values.append(value)
    else:
        values[at] = value


class TickMeter:
    """One UTC hour in memory. Aggregates only."""

    def __init__(self, feed: TickFeed) -> None:
        self.feed = feed
        self.hour: datetime | None = None
        self.accounts: set[tuple[str, str]] = set()
        self._audit: dict[str, int] | None = None  # the gateway's running totals at the last heartbeat
        self._reset()

    def _reset(self) -> None:
        self.count = self.late = self.lost = self.ahead = 0
        self.seconds = self.alive = self.closed = 0
        self.decided_ms: list[float] = []  # gateway's read -> evaluated here
        self.transport_ms: list[float] = []  # gateway's read -> arrived here
        self.age_ms: list[float] = []  # broker's time -> arrived here
        self.quotes: list[tuple[str, float]] = []  # session, spread in bp
        self._arrived, self._judged = Sample(), Sample()
        self.outages: list[float] = []
        self.loop_ms: list[float] = []  # how much later than asked the event loop came back, once a second
        self.interval: dict[str, Any] = {}
        self.read: dict[str, Any] = {}
        self.audit: Counter[str] = Counter()

    def ticks(self, ticks: list[FeedTick]) -> None:
        for t in ticks:
            self.count += 1
            self.ahead += t.age < -AHEAD_SECONDS
            if (at := self._arrived.place()) is not None:
                put(self.age_ms, at, t.age * 1000)
                put(self.transport_ms, at, (t.observed - t.collected).total_seconds() * 1000)
                put(self.quotes, at, (session_of(t.at), (t.ask - t.bid) / ((t.ask + t.bid) / 2) * 10_000))
        hello = self.feed.greeting
        if hello is not None and ticks:
            self.accounts.add((hello.server, hello.login_masked))

    def evaluated(self, ticks: list[FeedTick], now: datetime) -> None:
        """The moment the engine had judged these ticks (or would have: the measurement needs no running experiment)."""
        for t in ticks:
            if (at := self._judged.place()) is not None:
                put(self.decided_ms, at, (now - t.collected).total_seconds() * 1000)

    def heartbeat(self, facts: dict[str, Any]) -> None:
        self.interval, self.read = facts.get("interval_ms") or {}, facts.get("read_ms") or {}
        audit = {k: int(v) for k, v in (facts.get("audit") or {}).items() if type(v) is int}
        if not audit:
            return
        before = self._audit if self._audit is not None and all(audit.get(k, 0) >= v for k, v in self._audit.items()) else None
        if before is not None:  # a total that went back belongs to a restarted gateway: count from there
            self.audit.update({k: v - before.get(k, 0) for k, v in audit.items()})
        self._audit = audit

    def reconnected(self, seconds: float) -> None:
        self.outages.append(seconds)

    def second(self, market_open: bool) -> None:
        if not market_open:
            self.closed += 1
            return
        self.seconds += 1
        self.alive += self.feed.problem() is None

    def record(self) -> dict[str, Any]:
        spreads: dict[str, list[float]] = defaultdict(list)
        for session, bps in list(self.quotes):
            spreads[session].append(bps)
        return {"schema": SCHEMA, "sample": "even", "ticks": self.count, "ticks_ahead": self.ahead, "open_seconds": self.seconds, "closed_seconds": self.closed, "alive_seconds": self.alive,
                "losses": self.lost, "reconnections": len(self.outages), "longest_outage_s": round(max(self.outages), 2) if self.outages else None,
                "gateway_to_decision_ms": quantiles(self.decided_ms), "gateway_to_api_ms": quantiles(self.transport_ms),
                "broker_to_api_ms": {**quantiles(self.age_ms), "min": round(min(self.age_ms), 1) if self.age_ms else None}, "collection_interval_ms": dict(self.interval), "terminal_read_ms": dict(self.read),
                "event_loop_late_ms": quantiles(self.loop_ms), "audit": dict(self.audit), "spread_bps_by_session": {k: quantiles(v, 4) for k, v in sorted(spreads.items())}}  # fmt: skip

    def turn(self, now: datetime) -> tuple[datetime, dict[str, Any], set[tuple[str, str]]] | None:
        """The finished hour, once, when the hour has changed."""
        hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        if hour == self.hour:
            return None
        done = None if self.hour is None or not (self.seconds or self.closed) else (self.hour, self.record(), self.accounts)
        self.hour, self.accounts = hour, set()
        self._reset()
        return done


def entity(terminal_id: str, hour: datetime) -> str:
    return f"ticks:{terminal_id}:{hour:%Y%m%dT%H}"


def store(ctx: Any, feed: TickFeed, finished: tuple[datetime, dict[str, Any], set[tuple[str, str]]], now: datetime) -> None:
    """An hour whose account changed, or whose account type is not declared, names no source and never counts for a gate."""
    from maq_api import market_source
    from maq_api.fusion2 import plans, resources

    if resources.collection_paused():
        return
    hour, record, accounts = finished
    with ctx.database.session() as db:
        source = None
        if len(accounts) == 1:
            server, login = next(iter(accounts))
            kind = market_source.account_type(db, server, login, feed.terminal_id)
            source = market_source.Source(feed.terminal_id, server, kind, login).as_dict() if kind else None
        plans.add_event(db, "measurement", entity(feed.terminal_id, hour), EVENT, now, {**record, "terminal_id": feed.terminal_id, "source": source})


async def measure(ctx: Any, feed: TickFeed) -> None:
    """Once a second: is the source alive while the market is open? Stores each finished hour."""

    while True:
        try:
            now = datetime.now(UTC)
            finished = feed.meter.turn(now)
            if finished is not None:
                await asyncio.to_thread(store, ctx, feed, finished, now)
            feed.meter.second(market_open(feed.instrument, now))
        except Exception:  # a lost second or hour is missing evidence, never a wrong one
            log.exception("live ticks of %s: this measurement was lost", feed.terminal_id)
        asked = time.monotonic()
        await asyncio.sleep(1)
        feed.meter.loop_ms.append(max(time.monotonic() - asked - 1, 0) * 1000)


def market_open(instrument: str, now: datetime) -> bool:
    """Whether a second of the stream counts as an open-market second: the broker's own XAUUSD schedule (``scalping.schedule``; its break
    is one hour, 17:00 to 18:00 New York) and the calendar's holidays. Not the server-time rule of ``market_session``, which closes two
    hours and would leave 16:00 to 17:00 New York unmeasured although the broker quotes it (review of protocol 4, 2026-12-21)."""
    from maq_api.scalping import schedule
    from maq_api.services.freshness import market_session

    return schedule.is_open(now) and market_session(instrument, now).state == "open"


async def drive(ctx: Any, feed: TickFeed) -> None:
    """Hand every tick to the engine as it arrives. Without a running tick experiment this only measures the delay."""
    seen = 0
    while True:
        await feed.wait(0.5)
        ticks = feed.after(seen)
        try:
            engine, now = ctx.scalping, datetime.now(UTC)
            pump = getattr(engine, "pump", None)
            if pump is not None and engine.due(now) and await asyncio.to_thread(pump):
                ctx.bump()
        except Exception:  # the engine logs its own failures; the loop must go on
            log.exception("live ticks of %s: the engine could not be called", feed.terminal_id)
        if ticks:
            seen = ticks[-1].n
            feed.meter.evaluated(ticks, datetime.now(UTC))
