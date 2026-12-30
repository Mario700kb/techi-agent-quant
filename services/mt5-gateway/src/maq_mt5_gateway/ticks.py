"""The live tick stream of one terminal (``techi-ticks/1``, read only; ``maq_brokers.tick_stream`` describes the messages).

MT5's Python API cannot announce a tick, so ONE collector asks the terminal for the ticks since the last one, about every 100 ms,
and only while somebody listens. From here on everything is pushed.

* **Overlap instead of a clock.** Every read repeats the last ``OVERLAP`` seconds, and they must repeat exactly what was already
  taken. Two equal ticks in one millisecond stay two ticks. An answer that lacks known ticks proves nothing and is no sign of life.
* **A doubt starts a new stream**, never a number on top of it: another account, a past the terminal tells differently, a time that
  goes back, a terminal that was without its server, an audit that finds ticks nobody was sent.
* **The account is confirmed after every non-empty read and before it is published.** Ticks of an unconfirmed account are dropped.
* **Bounded.** One read at a time, and at least four times its duration without one: never more than a fifth of the terminal's single
  worker. The buffer keeps the latest ``CAPACITY`` ticks; a listener only has a place in it, and one that falls out of it is
  disconnected, never fed with a hole. When too many listen, the oldest connection goes: it may be a dead one.
* **Audit.** Every full minute is compared with the terminal's own history, just after it and again five minutes later, when the
  terminal had time to fill in what it missed. The later comparison is the measured coverage.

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
MAX_PAUSE: Final = 15.0
SHARE: Final = 5.0  # at most one part in five of the time is spent reading
OVERLAP: Final = 5  # seconds read again every time
CAPACITY: Final = 20_000
BATCH: Final = 2_000
RECOVERY_SECONDS: Final = 600  # a longer outage is not read back
LINGER: Final = 30.0  # keep collecting this long after the last listener left, so that it can resume
LINK_EVERY: Final = 1.0
SEND_TIMEOUT: Final = 5.0
MAX_LISTENERS: Final = 4
EVICT_AFTER: Final = 2.0  # seconds a connection is safe from a newer one
AUDITS: Final = (3, 300)  # seconds after the end of a minute: the first look, and the one that counts

Raw = tuple[int, float, float]  # server ms, bid, ask


@dataclass(frozen=True)
class Identity:
    server: str
    login_masked: str
    account_kind: str


class HistoryRevised(Exception):
    """The terminal's latest seconds no longer begin with what was already taken from them."""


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
        self.unusable = self.short_reads = self.errors = self.audit_errors = 0
        self.failures = 0  # in a row
        self.audited = {"minutes": 0, "expected": 0, "missing": 0, "extra": 0}
        self.read_seconds: deque[float] = deque(maxlen=600)
        self.steps: deque[float] = deque(maxlen=600)
        self.turns: deque[float] = deque(maxlen=20)
        self._known: list[Raw] = []  # everything taken from ``_second`` on
        self._second: int | None = None
        self._newest = 0  # server ms
        self._read_at: float | None = None  # the start of the last read; the end of the last good one
        self._good_at: float | None = None
        self._reading_since: float | None = None
        self._link_at: float | None = None
        self._published: dict[int, Counter[Raw]] = {}
        self._audit_next: list[int] = []  # per look of ``AUDITS``: the next server minute, from the first one this stream saw whole
        self._changed = asyncio.Condition()
        self._wake = asyncio.Event()

    # ------------------------------------------------------------ one read
    async def _reset(self, reason: str, *, forget: bool = True) -> None:
        """End this stream. ``forget=False``: the next one goes on with whatever is later than everything served."""
        if self.stream is not None:
            self.resets[reason] += 1
            log.info("tick stream %s: a new stream follows (%s)", self.symbol, reason)
        self.stream, self.who, self.seq = None, None, 0
        self.ring.clear()
        self._published.clear()
        self._audit_next = []
        if forget:
            self._known, self._second, self._newest = [], None, 0
        async with self._changed:
            self._changed.notify_all()

    def _begin(self, who: Identity) -> None:
        self.stream, self.who, self.seq = uuid.uuid4().hex, who, 0
        self._audit_next = [self._newest // 60_000 + 1] * len(AUDITS)

    def _remember(self, ticks: list[Raw]) -> None:
        """What the next read has to repeat, in the terminal's own order."""
        self._newest = max([self._newest, *(t[0] for t in ticks)])  # none is left when the terminal moved the only one it had
        first = self._newest // 1000 - OVERLAP
        self._second = first if self._second is None else max(first, self._second)  # never before what was read: that is unknown, not changed
        self._known = [t for t in ticks if t[0] // 1000 >= self._second]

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
                before, self.connected = self.connected, await self.broker.terminal_connected()
                self._link_at = started
                if before is False and self.connected:  # what came meanwhile may be filled in late, or never
                    await self._reset("terminal_reconnected", forget=False)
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
        now = self.wall_ms()
        self._known, self._second, self._newest = read, second, read[-1][0]  # from ``second`` on; the overlap grows from here
        self._begin(who)
        return await self._publish([read[-1]], now)

    async def _continue(self, second: int) -> int:
        read = await self.broker.ticks_since(self.symbol, second, len(self._known) + BATCH)
        now = self.wall_ms()
        if len(read) < len(self._known):
            self.short_reads += 1
            self.state, self.detail = "error", "the terminal answers without ticks it had"
            return 0
        try:
            fresh = new_ticks(self._known, read)
            times = [self._newest, *(t[0] for t in fresh)]
            if times != sorted(times):
                raise HistoryRevised
        except HistoryRevised:
            fresh = sorted((t for t in read if t[0] > self._newest), key=lambda t: t[0])  # by time only: inside one millisecond the terminal's order stands
            await self._reset("history_revised", forget=False)
            self._remember([t for t in read if t[0] <= self._newest])  # the later ones are offered again until they are served
        if not fresh:
            if self.stream is not None:
                self._alive()
                return 0
            fresh = [t for t in self._known if t[0] == self._newest][-1:]  # a quiet market: the price that still holds, at its own old time
            if not fresh:
                self._alive()
                return 0  # the latest price itself was changed: the next tick begins the stream
        who = await self.identity()  # AFTER the read: these ticks are only served when they are this account's
        if who is None or not self.usable() or (self.who is not None and who != self.who):
            await self._reset("account_changed")
            return 0
        self._remember(read)
        if self.stream is None:
            self._begin(who)
        return await self._publish(fresh, now)

    def _alive(self) -> None:
        self._good_at, self.state, self.detail, self.failures = self.monotonic(), "live", None, 0

    async def _publish(self, fresh: list[Raw], collected: int) -> int:
        self._alive()
        count = 0
        for t in fresh:
            if not t[1] or not t[2] or t[1] < 0 or t[2] < t[1]:
                self.unusable += 1
                continue
            self.seq, count = self.seq + 1, count + 1
            self.ring.append((self.seq, self.broker.utc_ms(t[0]), t[1], t[2], collected))
            self._published.setdefault(t[0] // 60_000, Counter())[t] += 1
        if count:
            async with self._changed:
                self._changed.notify_all()
        return count

    async def audit(self) -> None:
        """One due minute against the terminal's own history: at most one extra read per call, two per minute."""
        for look, delay in enumerate(AUDITS):
            if self.stream is None or self._newest < (self._audit_next[look] + 1) * 60_000 + delay * 1000:
                continue
            minute, stream, final = self._audit_next[look], self.stream, look == len(AUDITS) - 1
            self._audit_next[look] += 1  # also when it fails: a minute that cannot be compared is not counted, and not asked for again
            try:
                kept = await self.broker.ticks_between(self.symbol, minute * 60, minute * 60 + 60)
            except Exception as error:
                self.audit_errors += 1
                log.warning("tick stream %s: a minute could not be compared (%s)", self.symbol, type(error).__name__)
                kept = None
            if self.stream == stream and kept is not None:
                expected = Counter(t for t in kept if t[0] // 60_000 == minute and t[1] > 0 and t[2] >= t[1])
                seen = self._published.get(minute, Counter())
                missing = (expected - seen).total()
                if final or missing:
                    for name, value in (("minutes", 1), ("expected", expected.total()), ("missing", missing), ("extra", (seen - expected).total())):
                        self.audited[name] += value
                if missing:  # nobody was sent them: the numbers of this stream were no proof
                    await self._reset("audit_missing", forget=False)
                    return
            if final:
                self._published.pop(minute, None)
            return

    # ------------------------------------------------------------ the loop
    def pause(self, spent: float) -> float:
        """After a turn that took ``spent`` seconds: up to the target interval, and at least four times a usual turn. The usual one is the
        median of the last 20, or the fastest of the last three when the terminal has just become slow. A single turn that had to wait for
        another caller's slow request must not blind the stream."""
        recent = list(self.turns)[-20:] or [spent]
        usual = max(sorted(recent)[len(recent) // 2], min(recent[-3:]) if len(recent) >= 3 else 0.0)
        return min(max(self.interval - spent, (SHARE - 1) * usual), MAX_PAUSE)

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
                self.errors, self.failures = self.errors + 1, self.failures + 1
                self.state, self.detail = "error", type(error).__name__
                if not isinstance(error, BrokerError):
                    log.exception("tick stream %s: a read failed", self.symbol)
                self.turns.append(self.monotonic() - started)
                await asyncio.sleep(max(min(0.125 * 2 ** min(self.failures, 4), 2.0), self.pause(self.turns[-1])))
                continue
            self.turns.append(self.monotonic() - started)
            await asyncio.sleep(self.pause(self.turns[-1]))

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
                with contextlib.suppress(TimeoutError):  # never asyncio.wait_for: before Python 3.12 it can swallow a cancellation
                    async with asyncio.timeout(seconds):
                        await self._changed.wait_for(lambda: self.stream != stream or self.seq > place)

    def facts(self) -> dict[str, Any]:
        now = self.monotonic()
        stalled = self._reading_since is not None and now - self._reading_since > 2.0
        return {"state": "stalled" if stalled else self.state, "detail": self.detail, "terminal_connected": self.connected,
                "since_good_read_s": None if self._good_at is None else round(now - self._good_at, 2),
                "interval_ms": spread_of(self.steps, 1000), "read_ms": spread_of(self.read_seconds, 1000), "listeners": self.listeners,
                "kept": len(self.ring), "resets": dict(self.resets), "errors": self.errors, "unusable": self.unusable,
                "short_reads": self.short_reads, "audit_errors": self.audit_errors, "audit": dict(self.audited)}  # fmt: skip


# ---------------------------------------------------------------- the route
def add_route(app: FastAPI, collector: TickCollector, *, token: str, refusal: Callable[[], Awaitable[str | None]]) -> None:
    """``GET /ticks/{symbol}/stream``. ``refusal``: why this terminal serves no data now (the rules of every data route)."""

    talks: deque[tuple[asyncio.Task[None], float]] = deque()

    @app.websocket("/ticks/{symbol}/stream")
    async def tick_stream(socket: WebSocket, symbol: str, stream: str | None = None, after: int = 0) -> None:
        scheme, _, given = socket.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given.encode(), token.encode()):
            await socket.close(REFUSED)  # before the handshake: HTTP 403
            return
        await socket.accept()
        why = "unknown_symbol" if symbol != collector.symbol else await refusal()
        if why is not None:
            await _last(socket, {"type": "refused", "code": why}, REFUSED)
            return
        if len(talks) >= MAX_LISTENERS:  # a connection whose other end is gone looks like a patient one: the oldest goes, unless all are new
            if collector.monotonic() - talks[0][1] < EVICT_AFTER:
                await _last(socket, {"type": "refused", "code": "too_many_listeners"}, REFUSED)
                return
            talks.popleft()[0].cancel()
        collector.join()
        talking = asyncio.create_task(_serve(socket, collector, stream, after))
        talks.append((talking, collector.monotonic()))
        hearing = asyncio.create_task(_hear(socket))
        try:
            await asyncio.wait({talking, hearing}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (talking, hearing):
                task.cancel()
            await asyncio.gather(talking, hearing, return_exceptions=True)
            for kept in [x for x in talks if x[0] is talking]:
                talks.remove(kept)
            collector.leave()


async def _last(socket: WebSocket, message: dict[str, Any], code: int) -> None:
    with contextlib.suppress(Exception):  # the other side may be gone already
        async with asyncio.timeout(SEND_TIMEOUT):
            await socket.send_text(json.dumps(message))
        async with asyncio.timeout(SEND_TIMEOUT):
            await socket.close(code)


async def _hear(socket: WebSocket) -> None:
    """A listener only listens. Whatever it sends ends the connection."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        message = await socket.receive()
        if message["type"] == "websocket.receive":
            log.warning("tick stream: a listener sent something and was disconnected")
            await socket.close(READ_ONLY)


async def _serve(socket: WebSocket, collector: TickCollector, stream: str | None, after: int) -> None:
    async def send(message: dict[str, Any]) -> None:
        async with asyncio.timeout(SEND_TIMEOUT):
            await socket.send_text(json.dumps(message, separators=(",", ":")))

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
