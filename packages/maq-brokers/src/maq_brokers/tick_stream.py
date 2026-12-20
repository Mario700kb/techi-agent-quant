"""``techi-ticks/1``: the live, read-only tick stream of one MT5 gateway, and its client.

One WebSocket per symbol, ``GET /ticks/{symbol}/stream`` with the gateway's READ token in the ``Authorization`` header. Only the
gateway speaks: anything a client sends ends the connection, and there is no message that could place, change or close an order.

* A **stream** has an identity. Inside one stream the ticks are numbered 1, 2, 3, ... without a hole. Whatever the gateway cannot
  vouch for (another account, a history the terminal rewrote, a pause too long to recover) starts a NEW stream.
* A client that comes back names the stream and the last number it has, and gets every later tick the gateway still keeps.
* ``heartbeat`` comes every second, also without ticks: a quiet market and a dead source are never the same thing.

The client keeps three promises to its sink: ticks arrive in order and once, every loss is reported, and a connection that fell
silent is replaced. It never asks another terminal.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import random
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Protocol
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

log = logging.getLogger(__name__)
_wire = logging.getLogger(f"{__name__}.wire")
_wire.setLevel(logging.INFO)  # the library logs the request with its Authorization header at DEBUG, whatever the root level is

PROTOCOL: Final = "techi-ticks/1"
HEARTBEAT_SECONDS: Final = 1.0
SILENCE_SECONDS: Final = 4.0  # no message at all: the connection is dead
MAX_MESSAGE_BYTES: Final = 256 * 1024
MAX_TICKS_PER_MESSAGE: Final = 500
BACKOFF_SECONDS: Final = (0.1, 0.25, 0.5, 1.0, 2.0)
#: close codes of the gateway
REFUSED, TOO_SLOW, RESET, READ_ONLY = 4403, 4408, 4409, 4400


@dataclass(frozen=True, slots=True)
class StreamTick:
    stream: str
    seq: int
    time_ms: int  # the broker's own time, UTC
    bid: float
    ask: float
    collected_ms: int  # when the gateway read it (its wall clock)
    received_ms: int  # when this process got it


@dataclass(frozen=True)
class Hello:
    stream: str
    symbol: str
    server: str
    login_masked: str
    account_kind: str
    base: int  # the first tick of this connection is base + 1
    resumed: bool  # nothing is missing since the client's last tick


class Sink(Protocol):
    """Where the client delivers. Every method is called on the event loop and must return at once."""

    def hello(self, hello: Hello) -> None: ...
    def ticks(self, ticks: list[StreamTick]) -> None: ...
    def heartbeat(self, facts: dict[str, Any]) -> None: ...
    def lost(self, reason: str) -> None: ...
    def disconnected(self, reason: str) -> None: ...


class StreamError(RuntimeError):
    """The gateway broke the protocol: the connection is dropped, never repaired by guessing."""


def stream_url(base_url: str, symbol: str, stream: str | None = None, after: int = 0) -> str:
    parts = urlsplit(base_url.rstrip("/"))
    scheme = {"http": "ws", "https": "wss"}[parts.scheme]
    query = urlencode({"stream": stream, "after": after}) if stream else ""
    return urlunsplit((scheme, parts.netloc, f"{parts.path}/ticks/{quote(symbol, safe='')}/stream", query, ""))


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise StreamError("a value is not a number")
    return float(value)


def parse_ticks(message: dict[str, Any], received_ms: int) -> list[StreamTick]:
    stream, first, rows = message.get("stream"), message.get("first"), message.get("ticks")
    if not isinstance(stream, str) or type(first) is not int or first < 1 or not isinstance(rows, list) or not rows:
        raise StreamError("a tick message is incomplete")
    out = []
    for n, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != 4:
            raise StreamError("a tick has another shape")
        at, bid, ask, collected = (_number(v) for v in row)
        if bid <= 0 or ask < bid:
            raise StreamError("a tick has no usable price")
        out.append(StreamTick(stream, first + n, int(at), bid, ask, int(collected), received_ms))
    return out


@dataclass
class TickStreamClient:
    """Follows one symbol of one gateway for ever. ``run`` returns only when it is cancelled."""

    base_url: str
    token: str = field(repr=False)
    symbol: str
    sink: Sink
    verify: bool | str = True
    connect: Callable[..., Any] | None = None
    now_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    stream: str | None = None  # the stream and the last tick this client has: where it resumes
    last: int = 0
    attempts: int = 0  # failed connections in a row

    def _ssl(self) -> ssl.SSLContext | None:
        if not self.base_url.startswith("https"):
            return None
        if isinstance(self.verify, str):
            return ssl.create_default_context(cafile=self.verify)
        context = ssl.create_default_context()
        if not self.verify:
            context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        return context

    def _open(self) -> Any:
        if self.connect is None:
            from websockets.asyncio.client import connect

            self.connect = connect
        return self.connect(stream_url(self.base_url, self.symbol, self.stream, self.last), ssl=self._ssl(), proxy=None,
                            additional_headers={"Authorization": f"Bearer {self.token}"}, user_agent_header=None, compression=None,
                            logger=_wire, open_timeout=10, close_timeout=2, ping_interval=None, max_size=MAX_MESSAGE_BYTES, max_queue=16)  # fmt: skip

    async def run(self) -> None:
        while True:
            reason = "closed"
            try:
                async with self._open() as socket:
                    await self._follow(socket)
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                reason = "silent"
            except StreamError as error:
                reason = f"protocol: {error}"
                log.warning("tick stream %s: %s", self.symbol, error)
            except Exception as error:  # refused, closed, unreachable: never with the token or an address
                code = getattr(getattr(error, "rcvd", None), "code", None)
                reason = {REFUSED: "refused", TOO_SLOW: "too_slow", RESET: "reset"}.get(code or 0, type(error).__name__)
            self.sink.disconnected(reason)
            wait = BACKOFF_SECONDS[min(self.attempts, len(BACKOFF_SECONDS) - 1)]
            self.attempts += 1
            await asyncio.sleep(wait * random.uniform(0.8, 1.2))  # noqa: S311 - spreads reconnections, no secret

    async def _message(self, socket: Any) -> dict[str, Any]:
        async with asyncio.timeout(SILENCE_SECONDS):  # never asyncio.wait_for: before Python 3.12 it can swallow a cancellation
            raw = await socket.recv()
        try:
            message = json.loads(raw)
        except ValueError:
            raise StreamError("a message is not JSON") from None
        if not isinstance(message, dict):
            raise StreamError("a message is not an object")
        return message

    async def _follow(self, socket: Any) -> None:
        first = await self._message(socket)
        if first.get("type") == "refused":
            raise StreamError(f"refused ({str(first.get('code'))[:40]})")
        if first.get("type") != "hello" or first.get("protocol") != PROTOCOL or first.get("symbol") != self.symbol:
            raise StreamError("another protocol or symbol")
        try:
            hello = Hello(str(first["stream"]), str(first["symbol"]), str(first["server"]), str(first["login_masked"]),
                          str(first["account_kind"]), int(first["base"]), first["resumed"] is True)  # fmt: skip
        except (KeyError, TypeError, ValueError):
            raise StreamError("the greeting is incomplete") from None
        if hello.account_kind != "demo" or not hello.login_masked.startswith("*"):
            raise StreamError("not a masked DEMO account")
        if hello.resumed and (hello.stream, hello.base) != (self.stream, self.last):
            raise StreamError("resumed somewhere else")
        if self.stream is not None and not hello.resumed:
            self.sink.lost("stream_changed" if hello.stream != self.stream else "not_kept_any_more")
        self.stream, self.last = hello.stream, hello.base
        self.sink.hello(hello)
        while True:
            message = await self._message(socket)
            kind = message.get("type")
            if kind == "ticks":
                self._take(parse_ticks(message, self.now_ms()))
            elif kind == "heartbeat":
                if message.get("stream") != self.stream or type(message.get("seq")) is not int:
                    raise StreamError("a heartbeat of another stream")
                if message["seq"] > self.last:
                    raise StreamError("ticks are missing")  # sent before this heartbeat: connect again and resume
                self.sink.heartbeat(message)
            elif kind != "reset":  # ``reset``: the gateway closes next; the new stream is asked for then
                raise StreamError("an unknown message")
            self.attempts = 0

    def _take(self, ticks: list[StreamTick]) -> None:
        if ticks[0].stream != self.stream:
            raise StreamError("a tick of another stream")
        fresh = [t for t in ticks if t.seq > self.last]  # a repeated message changes nothing
        if not fresh:
            return
        if fresh[0].seq != self.last + 1:
            raise StreamError("ticks are missing")
        self.last = fresh[-1].seq
        self.sink.ticks(fresh)


@contextlib.asynccontextmanager
async def following(client: TickStreamClient) -> Any:
    """Run ``client`` while the block runs (tests and tools)."""
    task = asyncio.create_task(client.run())
    try:
        yield client
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
