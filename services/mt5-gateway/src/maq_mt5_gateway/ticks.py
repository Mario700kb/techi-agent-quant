"""The live tick stream of one terminal (``techi-ticks/1``, read only; ``maq_brokers.tick_stream`` describes the messages).

MT5's Python API cannot announce a tick, so ONE collector asks the terminal for the ticks since the last one, about every 100 ms,
and only while somebody listens. From here on everything is pushed.

* **Overlap instead of a clock.** ``copy_ticks_from`` takes whole seconds, so the last second is read again every time and must
  repeat exactly what was already taken. Two equal ticks in one millisecond stay two ticks. If the terminal tells the past
  differently (it filled in its history after an outage), the numbering cannot be vouched for: a new stream starts.
* **The account is confirmed after every non-empty read and before it is published.** Ticks of an unconfirmed account are dropped.
* **Bounded.** One read at a time; reading never takes more than about a fifth of the terminal's single worker, so bars, prices and
  the account of every other caller keep their turn. The buffer keeps the latest ``CAPACITY`` ticks; each listener only has a place in it,
  and one that falls out of it is disconnected, never fed with a hole.
* **Audit.** Every full minute is compared with the terminal's own history of that minute: that is the measured coverage.

What the broker's server never sent to the terminal cannot be known here: MT5 numbers no ticks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
import uuid
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from maq_brokers.base import BrokerError
from maq_brokers.tick_stream import (
    HEARTBEAT_SECONDS,
    MAX_TICKS_PER_MESSAGE,
    PROTOCOL,
    READ_ONLY,
    REFUSED,
    RESET,
    TOO_SLOW,
)

log = logging.getLogger("maq_mt5_gateway.ticks")

INTERVAL: Final = 0.1
MAX_INTERVAL: Final = 1.0
SHARE: Final = 5.0  # the pause is at least this many times the duration of a read
CAPACITY: Final = 20_000
BATCH: Final = 2_000
RECOVERY_SECONDS: Final = 600  # a longer outage is not read back
LINGER: Final = 30.0  # keep collecting this long after the last listener left, so that it can resume
LINK_EVERY: Final = 1.0
SEND_TIMEOUT: Final = 5.0
MAX_LISTENERS: Final = 4
AUDIT_DELAY: Final = 3  # seconds after the end of a minute

Raw = tuple[int, float, float]  # server ms, bid, ask


@dataclass(frozen=True)
class Identity:
    server: str
    login_masked: str
    account_kind: str


class HistoryRevised(Exception):
    """The terminal's last second no longer begins with what was already taken from it."""


def new_ticks(known: list[Raw], read: list[Raw]) -> list[Raw]:
    """What ``read`` adds to ``known`` (both from the same second on). An answer shorter than ``known`` adds nothing."""
    shorter = min(len(known), len(read))
    if read[:shorter] != known[:shorter]:
        raise HistoryRevised
    return read[len(known) :]


def spread_of(values: deque[float], scale: float = 1.0) -> dict[str, float | int | None]:
    ordered = sorted(values)

    def at(q: float) -> float | None:
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))] * scale, 2) if ordered else None

    return {"n": len(ordered), "p50": at(0.5), "p95": at(0.95), "p99": at(0.99)}


@dataclass
class TickCollector:
    """Reads one symbol of the terminal. Nothing here can write to a broker: it only has the four read calls of ``broker``."""

    broker: Any  # tick_second, ticks_since, ticks_between, utc_ms, terminal_connected
    symbol: str
    identity: Callable[[], Awaitable[Identity | None]]  # the account now; None when it must not be served
    usable: Callable[[], bool]  # no account switch is running
    prepare: Callable[[], None] = lambda: None  # e.g. follow the server's clock change
    interval: float = INTERVAL
    capacity: int = CAPACITY
    monotonic: Callable[[], float] = time.monotonic
    wall_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)

    def __post_init__(self) -> None:
        self.stream: str | None = None  # None: nothing to serve
        self.who: Identity | None = None
        self.seq = 0
        self.ring: deque[tuple[int, int, float, float, int]] = deque(maxlen=self.capacity)  # seq, utc ms, bid, ask, collected ms
        self.listeners = 0
        self.left_at: float | None = None
        self.connected: bool | None = None
        self.state = "idle"  # idle | live | paused | error
        self.detail: str | None = None
        self.resets: Counter[str] = Counter()
        self.unusable = self.out_of_order = self.short_reads = self.errors = 0
        self.audited = {"minutes": 0, "expected": 0, "missing": 0, "extra": 0}
        self.read_seconds: deque[float] = deque(maxlen=600)
        self.steps: deque[float] = deque(maxlen=600)
        self._known: list[Raw] = []
        self._second: int | None = None
        self._newest = 0  # server ms
        self._read_at: float | None = None  # the start of the last read; the end of the last good one
        self._good_at: float | None = None
        self._reading_since: float | None = None
        self._link_at: float | None = None
        self._published: dict[int, Counter[Raw]] = {}
        self._audit_from: int | None = None  # the first server minute this stream saw whole
        self._changed = asyncio.Condition()
        self._wake = asyncio.Event()

    # ------------------------------------------------------------ one read
    async def _reset(self, reason: str) -> None:
        if self.stream is not None:
            self.resets[reason] += 1
            log.info("tick stream %s: a new stream follows (%s)", self.symbol, reason)
        self.stream, self.who, self.seq = None, None, 0
        self.ring.clear()
        self._published.clear()
        self._known, self._second, self._newest, self._audit_from = [], None, 0, None
        async with self._changed:
            self._changed.notify_all()

    def _begin(self, who: Identity) -> None:
        self.stream, self.who, self.seq = uuid.uuid4().hex, who, 0
        self._audit_from = self._newest // 60_000 + 1

    async def read(self) -> int:
        """One read of the terminal. How many ticks were published."""
        if not self.usable():
            self.state, self.detail = "paused", "the account is being switched"
            await self._reset("account_switch")
            return 0
        self.prepare()
        started = self._read_at = self._reading_since = self.monotonic()
        try:
            if self._link_at is None or started - self._link_at >= LINK_EVERY:
                self._link_at, self.connected = started, await self.broker.terminal_connected()
            if self._good_at is not None and started - self._good_at > RECOVERY_SECONDS:
                await self._reset("outage_too_long")
            if self._second is None:
                return await self._start()
            return await self._continue(self._second)
        finally:
            self.read_seconds.append(self.monotonic() - started)
            self._reading_since = None

    async def _start(self) -> int:
        """Where the market is now. The latest tick is the stream's first one; nothing before it is claimed."""
        who = await self.identity()
        if who is None:
            self.state, self.detail = "paused", "the account is not verified"
            return 0
        second = await self.broker.tick_second(self.symbol)
        read = await self.broker.ticks_since(self.symbol, second, BATCH)
        if not read or await self.identity() != who:
            return 0
        self._second = read[-1][0] // 1000
        self._known = [t for t in read if t[0] // 1000 >= self._second]
        self._newest = read[-1][0]
        self._begin(who)
        return await self._publish([read[-1]])

    async def _continue(self, second: int) -> int:
        read = await self.broker.ticks_since(self.symbol, second, len(self._known) + BATCH)
        if len(read) < len(self._known):
            self.short_reads += 1
        try:
            fresh = new_ticks(self._known, read)
        except HistoryRevised:
            fresh = [t for t in read if t[0] > self._newest]
            newest = self._newest
            await self._reset("history_revised")
            self._known, self._second, self._newest = [t for t in read if t[0] <= newest], second, newest
        if self.stream is not None and not fresh:
            self._alive()
            return 0
        who = await self.identity()  # AFTER the read: these ticks are only served when they are this account's
        if who is None or not self.usable() or (self.who is not None and who != self.who):
            await self._reset("account_changed")
            return 0
        if self.stream is None:
            self._begin(who)
        for t in fresh:
            if t[0] < self._newest:
                self.out_of_order += 1
            self._newest = max(self._newest, t[0])
        taken = self._known + fresh
        self._second = self._newest // 1000
        self._known = [t for t in taken if t[0] // 1000 >= self._second]
        return await self._publish(fresh)

    def _alive(self) -> None:
        self._good_at, self.state, self.detail = self.monotonic(), "live", None

    async def _publish(self, fresh: list[Raw]) -> int:
        self._alive()
        now, last, count = self.wall_ms(), self.ring[-1][1] if self.ring else 0, 0
        for t in fresh:
            at = self.broker.utc_ms(t[0])
            if not t[1] or not t[2] or t[1] < 0 or t[2] < t[1]:
                self.unusable += 1
                continue
            if at < last:  # counted above; never served: a later number is never an earlier time
                continue
            self.seq, last, count = self.seq + 1, at, count + 1
            self.ring.append((self.seq, at, t[1], t[2], now))
            self._published.setdefault(t[0] // 60_000, Counter())[t] += 1
        if count:
            async with self._changed:
                self._changed.notify_all()
        return count

    async def audit(self) -> None:
        """The latest full minute against the terminal's own history. One extra read per minute."""
        if self._audit_from is None or self.stream is None or self._newest < (self._audit_from + 1) * 60_000 + AUDIT_DELAY * 1000:
            return
        minute, stream = self._audit_from, self.stream
        kept = await self.broker.ticks_between(self.symbol, minute * 60, minute * 60 + 59)
        if self.stream != stream:
            return
        expected = Counter(t for t in kept if t[0] // 60_000 == minute and t[1] > 0 and t[2] >= t[1])
        seen = self._published.get(minute, Counter())
        self.audited["minutes"] += 1
        self.audited["expected"] += expected.total()
        self.audited["missing"] += (expected - seen).total()
        self.audited["extra"] += (seen - expected).total()
        self._audit_from = max(minute + 1, self._newest // 60_000)
        for old in [m for m in self._published if m < self._audit_from]:
            del self._published[old]

    # ------------------------------------------------------------ the loop
    def pause(self) -> float:
        """Until the next read: the target, or longer when the terminal answers slowly."""
        recent = list(self.read_seconds)[-20:]
        slow = SHARE * (sum(recent) / len(recent)) if recent else 0.0
        return min(max(self.interval, slow), MAX_INTERVAL)

    def wanted(self) -> bool:
        return self.listeners > 0 or (self.left_at is not None and self.monotonic() - self.left_at < LINGER)

    async def run(self) -> None:
        """For ever; asleep while nobody listens. An error never ends it."""
        previous: float | None = None
        while True:
            if not self.wanted():
                await self._reset("nobody_listens")
                self.state, self.detail, previous, self._good_at, self._link_at = "idle", None, None, None, None
                self._wake.clear()
                await self._wake.wait()
                continue
            started = self.monotonic()
            if previous is not None:
                self.steps.append(started - previous)
            previous = started
            try:
                await self.read()
                await self.audit()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # the terminal does not answer; what it keeps is read when it does
                self.errors += 1
                self.state, self.detail = "error", type(error).__name__
                if not isinstance(error, BrokerError):
                    log.exception("tick stream %s: a read failed", self.symbol)
                await asyncio.sleep(min(0.25 * 2 ** min(self.errors, 3), 2.0))
                continue
            await asyncio.sleep(max(self.pause() - (self.monotonic() - started), 0.0))

    # ------------------------------------------------------------ listeners
    def join(self) -> None:
        self.listeners += 1
        self.left_at = None
        self._wake.set()

    def leave(self) -> None:
        self.listeners -= 1
        if self.listeners == 0:
            self.left_at = self.monotonic()

    @property
    def oldest(self) -> int:
        return self.ring[0][0] if self.ring else self.seq + 1

    def after(self, place: int) -> list[tuple[int, int, float, float, int]]:
        """The kept ticks after number ``place``, at most one message of them."""
        if place >= self.seq or not self.ring:
            return []
        first = max(place + 1 - self.ring[0][0], 0)
        return [self.ring[i] for i in range(first, min(first + MAX_TICKS_PER_MESSAGE, len(self.ring)))]

    async def wait(self, stream: str | None, place: int, seconds: float) -> None:
        async with self._changed:
            if self.stream == stream and self.seq <= place:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._changed.wait_for(lambda: self.stream != stream or self.seq > place), seconds)

    def facts(self) -> dict[str, Any]:
        now = self.monotonic()
        stalled = self._reading_since is not None and now - self._reading_since > 2.0
        return {"state": "stalled" if stalled else self.state, "detail": self.detail, "terminal_connected": self.connected,
                "since_good_read_s": None if self._good_at is None else round(now - self._good_at, 2),
                "interval_ms": spread_of(self.steps, 1000), "read_ms": spread_of(self.read_seconds, 1000), "listeners": self.listeners,
                "kept": len(self.ring), "resets": dict(self.resets), "errors": self.errors, "unusable": self.unusable,
                "out_of_order": self.out_of_order, "short_reads": self.short_reads, "audit": dict(self.audited)}  # fmt: skip


# ---------------------------------------------------------------- the route
def add_route(app: FastAPI, collector: TickCollector, *, token: str, refusal: Callable[[], Awaitable[str | None]]) -> None:
    """``GET /ticks/{symbol}/stream``. ``refusal``: why this terminal serves no data now (the rules of every data route)."""

    @app.websocket("/ticks/{symbol}/stream")
    async def tick_stream(socket: WebSocket, symbol: str, stream: str | None = None, after: int = 0) -> None:
        scheme, _, given = socket.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given.encode(), token.encode()):
            await socket.close(REFUSED)  # before the handshake: HTTP 403
            return
        await socket.accept()
        why = ("unknown_symbol" if symbol != collector.symbol else "too_many_listeners" if collector.listeners >= MAX_LISTENERS
               else await refusal())  # fmt: skip
        if why is not None:
            await _last(socket, {"type": "refused", "code": why}, REFUSED)
            return
        collector.join()
        talking = asyncio.create_task(_serve(socket, collector, stream, after))
        hearing = asyncio.create_task(_hear(socket))
        try:
            await asyncio.wait({talking, hearing}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (talking, hearing):
                task.cancel()
            await asyncio.gather(talking, hearing, return_exceptions=True)
            collector.leave()


async def _last(socket: WebSocket, message: dict[str, Any], code: int) -> None:
    with contextlib.suppress(Exception):  # the other side may be gone already
        await asyncio.wait_for(socket.send_text(json.dumps(message)), SEND_TIMEOUT)
        await asyncio.wait_for(socket.close(code), SEND_TIMEOUT)


async def _hear(socket: WebSocket) -> None:
    """A listener only listens. Whatever it sends ends the connection."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        message = await socket.receive()
        if message["type"] == "websocket.receive":
            log.warning("tick stream: a listener sent something and was disconnected")
            await socket.close(READ_ONLY)


async def _serve(socket: WebSocket, collector: TickCollector, stream: str | None, after: int) -> None:
    async def send(message: dict[str, Any]) -> None:
        await asyncio.wait_for(socket.send_text(json.dumps(message, separators=(",", ":"))), SEND_TIMEOUT)

    deadline = collector.monotonic() + 3.0  # the first read of a collector that slept
    while collector.stream is None and collector.monotonic() < deadline:
        await collector.wait(None, 0, 0.25)
    current, who = collector.stream, collector.who
    if current is None or who is None:
        await _last(socket, {"type": "refused", "code": "no_ticks"}, REFUSED)
        return
    resumed = stream == current and collector.oldest - 1 <= after <= collector.seq
    # a listener that followed an earlier stream gets all of this one: it may hold positions. A new one starts with the latest tick.
    place = after if resumed else collector.oldest - 1 if stream is not None else max(collector.seq - 1, 0)
    await send({"type": "hello", "protocol": PROTOCOL, "stream": current, "symbol": collector.symbol, "server": who.server,
                "login_masked": who.login_masked, "account_kind": who.account_kind, "base": place, "resumed": resumed})  # fmt: skip
    beat = collector.monotonic() - HEARTBEAT_SECONDS
    while True:
        if collector.stream != current:
            await _last(socket, {"type": "reset"}, RESET)
            return
        if place + 1 < collector.oldest:
            await _last(socket, {"type": "reset"}, TOO_SLOW)
            return
        rows = collector.after(place)
        if rows:
            await send({"type": "ticks", "stream": current, "first": rows[0][0], "ticks": [list(r[1:]) for r in rows]})
            place = rows[-1][0]
        now = collector.monotonic()
        if now - beat >= HEARTBEAT_SECONDS:
            beat = now
            await send({"type": "heartbeat", "stream": current, "seq": place, "at": collector.wall_ms(), **collector.facts()})
        if place >= collector.seq:
            await collector.wait(current, place, max(HEARTBEAT_SECONDS - (collector.monotonic() - beat), 0.01))
