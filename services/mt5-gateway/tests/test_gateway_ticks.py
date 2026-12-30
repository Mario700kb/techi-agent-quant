"""MT-4: the live tick stream, from the simulated terminal to the client's sink. Synthetic prices near 1000."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from maq_brokers.base import BrokerConnectionError
from maq_brokers.tick_stream import (
    READ_ONLY,
    REFUSED,
    RESET,
    Hello,
    StreamError,
    StreamTick,
    TickStreamClient,
    following,
    parse_ticks,
    stream_url,
)
from maq_mt5_gateway.ticks import (
    BATCH,
    MAX_LISTENERS,
    HistoryRevised,
    Identity,
    Raw,
    TickCollector,
    new_ticks,
)

TOKEN = "a-read-token-for-tests"
BASE = 1_923_000_000  # a synthetic server second, on a minute
BASE -= BASE % 60
OFFSET = 2 * 3600 * 1000


class Terminal:
    """What the collector needs of ``Mt5Broker``, with the terminal's own rules: whole seconds in, oldest first out."""

    def __init__(self) -> None:
        self.kept: list[Raw] = []
        self.failing = False
        self.linked = True
        self.reads = 0

    def add(self, ms: int, bid: float = 1000.0, spread: float = 0.1) -> Raw:
        tick = (BASE * 1000 + ms, bid, round(bid + spread, 2))
        self.kept.append(tick)
        return tick

    def _answer(self) -> None:
        self.reads += 1
        if self.failing:
            raise BrokerConnectionError("synthetic outage")

    async def tick_second(self, _: str) -> int:
        self._answer()
        return self.kept[-1][0] // 1000

    async def ticks_since(self, _: str, second: int, count: int) -> list[Raw]:
        self._answer()
        return [t for t in self.kept if t[0] >= second * 1000][:count]

    async def ticks_between(self, _: str, first: int, last: int) -> list[Raw]:
        self._answer()
        return [t for t in self.kept if first * 1000 <= t[0] < (last + 1) * 1000]

    def utc_ms(self, server_ms: int) -> int:
        return server_ms - OFFSET

    async def terminal_connected(self) -> bool:
        return self.linked


ACCOUNT = Identity("Sim-Demo", "*****870", "demo")


class Rig:
    def __init__(self, capacity: int = 20_000, interval: float = 0.005) -> None:
        self.terminal, self.who, self.idle = Terminal(), ACCOUNT, True
        self.terminal.add(0)
        self.clock = 100.0
        self.collector = TickCollector(self.terminal, "XAUUSD", self._identity, lambda: self.idle, capacity=capacity, interval=interval,
                                       monotonic=lambda: self.clock)  # fmt: skip

    async def _identity(self) -> Identity | None:
        return self.who

    def served(self) -> list[tuple[int, int, float]]:
        return [(seq, at + OFFSET - BASE * 1000, bid) for seq, at, bid, _, _ in self.collector.ring]


# ---------------------------------------------------------------- the collector
def test_the_overlap_is_taken_once_also_for_equal_ticks() -> None:
    a, b = (1000, 1.0, 2.0), (1000, 1.0, 2.0)
    assert new_ticks([a], [a, b, (1001, 1.0, 2.0)]) == [b, (1001, 1.0, 2.0)]
    assert new_ticks([a, b], [a]) == [] and new_ticks([], [a]) == [a]
    with pytest.raises(HistoryRevised):
        new_ticks([a, b], [a, (1000, 1.5, 2.0), b])


async def test_every_tick_is_served_once_in_order_with_its_millisecond() -> None:
    rig = Rig()
    await rig.collector.read()
    for ms in (10, 10, 999, 1000, 1000, 2500):  # two pairs of equal ticks, two new seconds
        rig.terminal.add(ms, 1000 + ms / 1000)
        await rig.collector.read()
        await rig.collector.read()  # nothing new: nothing again
    assert [(s, at) for s, at, _ in rig.served()] == [(1, 0), (2, 10), (3, 10), (4, 999), (5, 1000), (6, 1000), (7, 2500)]
    assert rig.collector.resets == {} and rig.collector.state == "live"


async def test_what_the_terminal_kept_before_the_start_is_unknown_and_not_a_changed_past() -> None:
    rig = Rig()
    rig.terminal.kept = [(BASE * 1000 + ms, 1000.0, 1000.1) for ms in range(-60_000, 1, 500)]
    await rig.collector.read()
    for ms in range(500, 12_000, 500):
        rig.terminal.add(ms)
        assert await rig.collector.read() == 1
    assert rig.collector.resets == {} and rig.collector.seq == 24


async def test_a_burst_larger_than_one_read_is_complete() -> None:
    rig = Rig()
    await rig.collector.read()
    for n in range(3 * BATCH):  # all in two seconds
        rig.terminal.add(1 + n // 4, 1000 + n / 1000)
    for _ in range(5):
        await rig.collector.read()
    assert rig.collector.seq == 3 * BATCH + 1 and [r[0] for r in rig.collector.ring] == list(range(1, 3 * BATCH + 2))


async def test_ticks_of_an_outage_are_read_back_and_a_long_one_starts_a_new_stream() -> None:
    rig = Rig()
    await rig.collector.read()
    stream = rig.collector.stream
    rig.terminal.failing = True
    with pytest.raises(BrokerConnectionError):
        await rig.collector.read()
    for ms in (500, 1500, 9000):
        rig.terminal.add(ms)
    rig.terminal.failing, rig.clock = False, rig.clock + 60
    await rig.collector.read()
    assert rig.collector.stream == stream and [at for _, at, _ in rig.served()] == [0, 500, 1500, 9000]
    rig.clock += 601
    rig.terminal.add(700_000)
    await rig.collector.read()
    assert rig.collector.stream not in (None, stream) and rig.collector.resets["outage_too_long"] == 1 and rig.collector.seq == 1


async def test_a_rewritten_history_is_never_numbered_on() -> None:
    """The terminal fills in ticks from before the last one: what was served had a hole. The numbering starts again."""
    rig = Rig()
    await rig.collector.read()
    rig.terminal.add(400)
    await rig.collector.read()
    stream = rig.collector.stream
    rig.terminal.kept.insert(1, (BASE * 1000 + 200, 999.0, 999.1))
    rig.terminal.add(600)
    await rig.collector.read()
    assert rig.collector.stream != stream and rig.collector.resets["history_revised"] == 1
    assert rig.served() == [(1, 600, 1000.0)]  # only what is later than everything served before
    rig.terminal.add(700)
    await rig.collector.read()
    assert [at for _, at, _ in rig.served()] == [600, 700]


async def test_after_a_rewritten_history_one_millisecond_keeps_the_order_of_the_terminal() -> None:
    """Two ticks of one millisecond, 1005 and then 1001: the last price is 1001's, not that of the larger number."""
    rig = Rig()
    await rig.collector.read()
    rig.terminal.kept.insert(0, (BASE * 1000, 999.0, 999.1))  # the terminal fills in something from before
    for bid in (1005.0, 1001.0, 1003.0):
        rig.terminal.kept.append((BASE * 1000 + 600, bid, bid + 0.1))
    await rig.collector.read()
    assert rig.collector.resets["history_revised"] == 1
    assert rig.served() == [(1, 600, 1005.0), (2, 600, 1001.0), (3, 600, 1003.0)]


async def test_ticks_of_an_unconfirmed_account_are_never_served() -> None:
    rig = Rig()
    await rig.collector.read()
    rig.terminal.add(100, 1234.0)
    rig.who = Identity("Sim-Demo", "*****361", "demo")  # changed between two reads
    await rig.collector.read()
    assert rig.collector.stream is None and not rig.collector.ring
    await rig.collector.read()
    assert rig.collector.who == rig.who and rig.collector.seq == 1
    rig.idle = False  # a switch begins
    rig.terminal.add(200)
    await rig.collector.read()
    assert rig.collector.stream is None and rig.collector.state == "paused"


async def test_a_tick_without_a_usable_price_is_counted_and_not_numbered() -> None:
    rig = Rig()
    await rig.collector.read()
    rig.terminal.kept += [(BASE * 1000 + 5, 0.0, 1000.1), (BASE * 1000 + 6, 1000.2, 1000.1), (BASE * 1000 + 7, 1000.0, 1000.1)]
    await rig.collector.read()
    assert [s for s, _, _ in rig.served()] == [1, 2] and rig.collector.unusable == 2


async def test_a_tick_filled_in_within_the_overlap_starts_a_new_stream_at_once() -> None:
    rig = Rig()
    await rig.collector.read()
    for ms in (4000, 9000):
        rig.terminal.add(ms)
        await rig.collector.read()
    stream = rig.collector.stream
    rig.terminal.kept.insert(2, (BASE * 1000 + 6500, 999.0, 999.1))  # 2.5 s behind the latest
    await rig.collector.read()
    assert rig.collector.stream not in (None, stream) and rig.collector.resets["history_revised"] == 1
    rig.terminal.add(9500)
    await rig.collector.read()
    assert rig.served() == [(1, 9000, 1000.0), (2, 9500, 1000.0)]


async def test_the_audit_finds_what_was_filled_in_behind_the_overlap_and_ends_the_stream() -> None:
    """Just after the minute, and again five minutes later: both looks end a stream whose numbers were no proof."""
    for late in (20, 280):
        rig = Rig()
        rig.terminal.kept = [(BASE * 1000 + 60_000, 1000.0, 1000.1)]
        await rig.collector.read()
        everything = [(BASE * 1000 + 60_000 + ms, 1000.0, 1000.1) for ms in range(0, 460_000, 1000)]
        hole = [t for t in everything if 130_000 <= t[0] - BASE * 1000 < 140_000]
        for upto in range(1, 460):
            at = BASE * 1000 + 60_000 + upto * 1000
            rig.terminal.kept = [t for t in everything if t[0] <= at and (t not in hole or upto > 80 + late)]
            await rig.collector.read()
            await rig.collector.audit()
            if rig.collector.resets:
                break
        assert rig.collector.resets["audit_missing"] == 1 and rig.collector.audited["missing"] == 10, (late, rig.collector.audited)


async def test_every_whole_minute_is_audited_also_after_a_jump_of_time() -> None:
    rig = Rig()
    await rig.collector.read()
    for minute in range(1, 12):
        for s in range(0, 60, 2):
            rig.terminal.add(minute * 60_000 + s * 1000 + 999)  # the last one in the last second of the minute
    await rig.collector.read()
    for _ in range(40):
        await rig.collector.audit()
    assert rig.collector.audited == {"minutes": 5, "expected": 150, "missing": 0, "extra": 0}  # 1 to 5; the others are too young to count
    assert set(rig.collector._published) == {BASE // 60 + m for m in (0, *range(6, 12))} and rig.collector.resets == {}


async def test_a_failing_audit_never_disturbs_the_ticks() -> None:
    rig = Rig()
    await rig.collector.read()

    async def broken(*_: Any) -> list[Raw]:
        raise BrokerConnectionError("synthetic")

    rig.terminal.ticks_between = broken  # type: ignore[method-assign]
    for s in range(1, 900):
        rig.terminal.add(s * 1000)
        assert await rig.collector.read() == 1
        await rig.collector.audit()
    assert rig.collector.state == "live" and rig.collector.errors == 0 and rig.collector.audit_errors > 10
    assert rig.collector.audited["minutes"] == 0 and len(rig.collector._published) <= 8 and rig.collector.seq == 900


async def test_a_terminal_that_lost_its_server_starts_a_new_stream_when_it_is_back() -> None:
    rig = Rig()
    await rig.collector.read()
    stream = rig.collector.stream
    rig.terminal.linked, rig.clock = False, rig.clock + 2
    await rig.collector.read()
    assert rig.collector.stream == stream and rig.collector.facts()["terminal_connected"] is False
    rig.terminal.linked, rig.clock = True, rig.clock + 2
    rig.terminal.add(3000)
    await rig.collector.read()
    assert rig.collector.stream != stream and rig.collector.resets["terminal_reconnected"] == 1 and rig.served() == [(1, 3000, 1000.0)]


async def test_an_answer_without_known_ticks_is_no_sign_of_life() -> None:
    rig = Rig()
    await rig.collector.read()
    kept, rig.terminal.kept = rig.terminal.kept, []
    for _ in range(3):
        rig.clock += 1
        assert await rig.collector.read() == 0
    facts = rig.collector.facts()
    assert facts["state"] == "error" and facts["since_good_read_s"] == 3.0 and facts["short_reads"] == 3
    rig.terminal.kept = kept
    await rig.collector.read()
    assert rig.collector.state == "live" and rig.collector.resets == {}


async def test_a_time_that_goes_back_is_never_numbered_on() -> None:
    rig = Rig()
    await rig.collector.read()
    for ms in (500, 300, 800):
        rig.terminal.add(ms)
    for _ in range(3):
        await rig.collector.read()
    assert rig.collector.resets == {"history_revised": 1}  # once: the same odd order again is no news
    assert [at for _, at, _ in rig.served()] == [300, 500, 800]


async def test_the_delay_of_the_account_check_is_part_of_the_measured_delay() -> None:
    rig = Rig()
    ticks = iter(range(1_000_000, 2_000_000, 1000))
    rig.collector.wall_ms = lambda: next(ticks)
    await rig.collector.read()
    order: list[str] = []

    async def identity() -> Identity | None:
        order.append("account")
        return ACCOUNT

    since = rig.terminal.ticks_since

    async def ticks_since(*args: Any) -> list[Raw]:
        order.append("read")
        return await since(*args)

    rig.collector.identity, rig.terminal.ticks_since = identity, ticks_since  # type: ignore[method-assign]
    rig.terminal.add(100)
    rig.collector.wall_ms = lambda: order.append("stamp") or 7  # type: ignore[func-returns-value, assignment]
    await rig.collector.read()
    assert order == ["read", "stamp", "account"] and rig.collector.ring[-1][4] == 7


@pytest.mark.parametrize("spent", [0.001, 0.02, 0.3, 1.2, 3.0])
def test_reading_never_takes_more_than_a_fifth_of_the_time(spent: float) -> None:
    collector = Rig(interval=0.1).collector
    collector.turns.extend([spent] * 20)
    pause = collector.pause(spent)
    assert spent / (spent + pause) <= 0.2 + 1e-9 and spent + pause >= 0.1 - 1e-9


def test_one_slow_request_of_another_caller_does_not_blind_the_stream() -> None:
    collector = Rig(interval=0.1).collector
    collector.turns.extend([0.005] * 19 + [2.0])
    assert collector.pause(2.0) == pytest.approx(0.02)
    collector.turns.extend([0.3] * 2)
    assert collector.pause(0.3) == pytest.approx(1.2)  # three slow ones in a row are the terminal itself


async def test_a_terminal_that_moves_its_only_tick_does_not_block_the_stream() -> None:
    for moved in (-3, 3):
        rig = Rig()
        await rig.collector.read()
        rig.terminal.kept = [(BASE * 1000 + moved, 1000.0, 1000.1)]
        for _ in range(3):
            await rig.collector.read()
        rig.terminal.add(700, 1001.0)
        await rig.collector.read()
        assert rig.collector.state == "live" and rig.served()[-1][1:] == (700, 1001.0) and rig.collector.resets == {"history_revised": 1}


async def test_the_price_that_still_holds_is_the_last_one_of_its_millisecond() -> None:
    rig = Rig()
    await rig.collector.read()
    for bid in (1005.0, 1001.0):
        rig.terminal.add(100, bid)
    await rig.collector.read()
    rig.terminal.linked, rig.clock = False, rig.clock + 2
    await rig.collector.read()
    rig.terminal.linked, rig.clock = True, rig.clock + 2
    await rig.collector.read()
    assert rig.served() == [(1, 100, 1001.0)]


async def test_time_never_goes_back_whatever_the_terminal_does() -> None:
    """Random orders, fill-ins and equal ticks: inside one stream the times never fall and the numbers never jump."""
    import random

    for seed in range(300):
        rng, rig, at = random.Random(seed), Rig(), 0
        await rig.collector.read()
        streams: dict[str, list[tuple[int, int]]] = {}
        for _ in range(60):
            at += rng.choice([0, 1, 40, 900, 2500])
            for _ in range(rng.choice([0, 1, 1, 3])):
                rig.terminal.add(at + rng.choice([0, 0, 0, 5, -300]), 1000 + rng.random())
            if rng.random() < 0.05:
                rig.terminal.kept.insert(rng.randrange(1, len(rig.terminal.kept) + 1), (BASE * 1000 + max(at - rng.randrange(6000), 1), 999.0, 999.1))
            await rig.collector.read()
            if rig.collector.stream is not None:
                streams[rig.collector.stream] = [(r[0], r[1]) for r in rig.collector.ring]
        for rows in streams.values():
            assert [n for n, _ in rows] == list(range(1, len(rows) + 1)) and [t for _, t in rows] == sorted(t for _, t in rows), seed


async def test_ticks_behind_a_changed_past_are_served_also_when_the_account_could_not_be_read() -> None:
    rig = Rig()
    await rig.collector.read()
    rig.terminal.add(400)
    await rig.collector.read()
    rig.terminal.kept.insert(1, (BASE * 1000 + 200, 999.0, 999.1))
    rig.terminal.add(600)
    real = rig.collector.identity

    async def failing() -> Identity | None:
        raise BrokerConnectionError("synthetic")

    rig.collector.identity = failing
    with pytest.raises(BrokerConnectionError):
        await rig.collector.read()
    rig.collector.identity = real
    await rig.collector.read()
    assert rig.served() == [(1, 600, 1000.0)]


async def test_a_new_stream_in_a_quiet_market_begins_with_the_price_that_still_holds() -> None:
    rig = Rig()
    await rig.collector.read()
    rig.terminal.linked, rig.clock = False, rig.clock + 2
    await rig.collector.read()
    rig.terminal.linked, rig.clock = True, rig.clock + 2
    await rig.collector.read()
    assert rig.served() == [(1, 0, 1000.0)] and rig.collector.state == "live"


# ---------------------------------------------------------------- messages
def test_a_broken_message_is_refused_and_never_repaired() -> None:
    good = {"stream": "s", "first": 3, "ticks": [[1, 1.0, 1.1, 2]]}
    assert parse_ticks(good, 9) == [StreamTick("s", 3, 1, 1.0, 1.1, 2, 9)]
    for change in ({"first": 0}, {"first": True}, {"ticks": []}, {"ticks": [[1, 1.0, 0.9, 2]]}, {"ticks": [[1, 1.0, "x", 2]]},
                   {"ticks": [[1, float("nan"), 1.1, 2]]}, {"ticks": [[1, 1.0, 1.1]]}, {"stream": None}):  # fmt: skip
        with pytest.raises(StreamError):
            parse_ticks({**good, **change}, 9)


def test_the_address_never_carries_the_token() -> None:
    assert stream_url("https://mt5-ea:8765/", "XAUUSD", "abc", 7) == "wss://mt5-ea:8765/ticks/XAUUSD/stream?stream=abc&after=7"
    client = TickStreamClient("https://mt5-ea:8765", TOKEN, "XAUUSD", Recorder())
    assert TOKEN not in repr(client) and stream_url("http://h:1", "XAU/USD").endswith("/ticks/XAU%2FUSD/stream")


# ---------------------------------------------------------------- over a real socket
class Recorder:
    def __init__(self) -> None:
        self.hellos: list[Hello] = []
        self.seen: list[StreamTick] = []
        self.beats: list[dict[str, Any]] = []
        self.losses: list[str] = []
        self.drops: list[str] = []

    def hello(self, hello: Hello) -> None:
        self.hellos.append(hello)

    def ticks(self, ticks: list[StreamTick]) -> None:
        self.seen += ticks

    def heartbeat(self, facts: dict[str, Any]) -> None:
        self.beats.append(facts)

    def lost(self, reason: str) -> None:
        self.losses.append(reason)

    def disconnected(self, reason: str) -> None:
        self.drops.append(reason)


async def until(condition: Any, seconds: float = 10.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.005)


class Served:
    """The route and the collector behind a real uvicorn, with the settings of the gateway's command."""

    def __init__(self, rig: Rig, refuse: str | None = None) -> None:
        from fastapi import FastAPI

        from maq_mt5_gateway.ticks import add_route

        rig.collector.monotonic = asyncio.get_running_loop().time
        self.rig, self.refuse = rig, refuse
        app = FastAPI()

        async def refusal() -> str | None:
            return self.refuse

        add_route(app, rig.collector, token=TOKEN, refusal=refusal)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error", ws="websockets-sansio",
                                                    ws_max_size=1024, ws_per_message_deflate=False, lifespan="off"))  # fmt: skip
        self.url = f"http://127.0.0.1:{self.port}"

    async def __aenter__(self) -> Served:
        self.tasks = [asyncio.create_task(self.server.serve()), asyncio.create_task(self.rig.collector.run())]
        await until(lambda: self.server.started)
        return self

    async def __aexit__(self, *_: object) -> None:
        self.server.should_exit = True
        self.tasks[1].cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def client(self, sink: Recorder, **more: Any) -> TickStreamClient:
        return TickStreamClient(self.url, TOKEN, "XAUUSD", sink, **more)

    @contextlib.asynccontextmanager
    async def raw(self, token: str = TOKEN, path: str = "/ticks/XAUUSD/stream") -> AsyncIterator[Any]:
        async with connect(f"ws://127.0.0.1:{self.port}{path}", additional_headers={"Authorization": f"Bearer {token}"}, proxy=None) as ws:
            yield ws


async def test_ticks_and_heartbeats_reach_the_client_and_a_quiet_market_is_not_silence() -> None:
    rig, sink = Rig(), Recorder()
    async with Served(rig) as served, following(served.client(sink)):
        await until(lambda: sink.seen)
        for n in range(1, 50):
            rig.terminal.add(n * 20, 1000 + n / 100)
            await asyncio.sleep(0.002)
        await until(lambda: len(sink.seen) == 50)
        await until(lambda: len(sink.beats) >= 2)
    assert [t.seq for t in sink.seen] == list(range(1, 51)) and sink.losses == [] and sink.drops == []
    assert sink.hellos[0].login_masked == "*****870" and not sink.hellos[0].resumed
    assert sink.beats[-1]["state"] == "live" and sink.beats[-1]["terminal_connected"] is True and sink.beats[-1]["interval_ms"]["n"] > 10


async def test_a_dropped_connection_resumes_without_a_loss_or_a_repetition() -> None:
    rig, sink = Rig(), Recorder()
    async with Served(rig) as served:
        client = served.client(sink)
        real: list[Any] = []

        def opened(*args: Any, **kwargs: Any) -> Any:
            real.append(connect(*args, **kwargs))
            return real[-1]

        client.connect = opened
        async with following(client):
            await until(lambda: sink.seen)
            for n in range(1, 301):
                rig.terminal.add(n * 5, 1000 + n / 100)
                if n % 60 == 0:
                    real[-1].connection.transport.abort()
                await asyncio.sleep(0.002)
            await until(lambda: len(sink.seen) == 301)
    assert [t.seq for t in sink.seen] == list(range(1, 302)) and sink.losses == []
    assert len(sink.drops) >= 3 and all(h.resumed for h in sink.hellos[1:])


async def test_what_is_not_kept_any_more_is_reported_as_lost() -> None:
    rig, sink = Rig(capacity=50), Recorder()
    async with Served(rig) as served:
        client = served.client(sink)
        async with following(client):
            await until(lambda: sink.seen)
        for n in range(1, 200):  # nobody listens; the collector still runs for a while
            rig.terminal.add(n)
        await until(lambda: rig.collector.seq == 200)
        async with following(client):
            await until(lambda: sink.seen[-1].seq == 200)
    assert sink.losses == ["not_kept_any_more"] and [t.seq for t in sink.seen] == [1, *range(151, 201)]


async def test_an_account_switch_ends_the_stream_and_the_next_one_is_a_new_one() -> None:
    rig, sink = Rig(), Recorder()
    async with Served(rig) as served, following(served.client(sink)):
        await until(lambda: sink.seen)
        rig.idle = False
        await until(lambda: sink.drops)
        rig.who, rig.idle = Identity("Sim-Demo", "*****361", "demo"), True
        rig.terminal.add(50)
        await until(lambda: len(sink.hellos) == 2)
    assert "stream_changed" in sink.losses and sink.hellos[1].login_masked == "*****361" and sink.hellos[0].stream != sink.hellos[1].stream


async def test_only_the_token_opens_it_and_nothing_can_be_sent() -> None:
    rig = Rig()
    async with Served(rig) as served:
        for token in ("", "wrong", TOKEN + "x"):
            with pytest.raises(InvalidStatus) as refused:
                async with served.raw(token):
                    pass
            assert refused.value.response.status_code == 403
        assert rig.terminal.reads == 0  # an unknown caller costs the terminal nothing
        async with served.raw() as ws:
            assert json.loads(await ws.recv())["type"] == "hello"
            await ws.send('{"type":"order","side":"BUY"}')
            with pytest.raises(ConnectionClosed) as closed:
                async with asyncio.timeout(5):
                    while True:
                        await ws.recv()
            assert closed.value.rcvd is not None and closed.value.rcvd.code == READ_ONLY
        async with served.raw(path="/ticks/EURUSD/stream") as ws:
            assert json.loads(await ws.recv()) == {"type": "refused", "code": "unknown_symbol"}
            with pytest.raises(ConnectionClosed) as closed:
                await ws.recv()
            assert closed.value.rcvd is not None and closed.value.rcvd.code == REFUSED
        served.refuse = "account_not_demo"
        async with served.raw() as ws:
            assert json.loads(await ws.recv())["code"] == "account_not_demo"


async def test_a_listener_that_cannot_follow_is_disconnected_and_the_others_are_not() -> None:
    rig, sink = Rig(capacity=100), Recorder()
    async with Served(rig) as served, following(served.client(sink)):
        await until(lambda: sink.seen)
        assert rig.collector.after(0)[0][0] == 1
        for n in range(1, 2000):
            rig.terminal.add(n)
        await until(lambda: rig.collector.seq == 2000)
        assert rig.collector.oldest == 1901 and len(rig.collector.ring) == 100  # bounded whatever happens
        await until(lambda: sink.seen[-1].seq == 2000)
    assert sink.losses in ([], ["not_kept_any_more"]) and [t.seq for t in sink.seen] == sorted({t.seq for t in sink.seen})


async def test_dead_connections_never_lock_the_living_one_out(monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_mt5_gateway import ticks as module

    monkeypatch.setattr(module, "EVICT_AFTER", 0.0)
    rig, sink = Rig(), Recorder()
    async with Served(rig) as served:
        dead = [await connect(f"ws://127.0.0.1:{served.port}/ticks/XAUUSD/stream", additional_headers={"Authorization": f"Bearer {TOKEN}"}, proxy=None)
                for _ in range(3 * MAX_LISTENERS)]  # fmt: skip
        await until(lambda: rig.collector.listeners <= MAX_LISTENERS)
        async with following(served.client(sink)):
            await until(lambda: sink.seen)
            rig.terminal.add(40)
            await until(lambda: len(sink.seen) == 2)
            assert sink.drops == []
            await until(lambda: rig.collector.listeners <= MAX_LISTENERS)
        for c in dead:
            await c.close()
        await until(lambda: rig.collector.listeners == 0)


async def test_a_tick_in_the_same_turn_never_keeps_an_ended_listener_alive() -> None:
    """Python 3.11 hung here for hours (CI of 2026-12-20): ``asyncio.wait_for`` lost the cancellation when its answer was ready."""
    from maq_mt5_gateway.ticks import _serve

    class Quiet:
        async def send_text(self, _: str) -> None: ...

        async def close(self, _: int) -> None: ...

    rig = Rig()
    await rig.collector.read()
    for turns in range(8):
        for first in (True, False):  # the tick before the end, and in its own task beside it
            task = asyncio.create_task(_serve(Quiet(), rig.collector, None, 0))  # type: ignore[arg-type]
            await asyncio.sleep(0.005)
            rig.terminal.add(10 * turns + 1 + first)
            beside = asyncio.create_task(rig.collector.read())
            if first:
                await beside
            for _ in range(turns):
                await asyncio.sleep(0)
            task.cancel()
            done, _pending = await asyncio.wait({task}, timeout=2)
            task.cancel()
            await beside
            assert done, (turns, first)


def test_the_token_never_reaches_a_log(caplog: pytest.LogCaptureFixture) -> None:
    from maq_brokers import tick_stream as module

    with caplog.at_level("DEBUG"):
        module._wire.debug("> Authorization: Bearer %s", TOKEN)
    assert TOKEN not in caplog.text


async def test_the_collector_sleeps_while_nobody_listens(monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_mt5_gateway import ticks as module

    monkeypatch.setattr(module, "LINGER", 0.05)
    rig, sink = Rig(), Recorder()
    async with Served(rig) as served:
        await asyncio.sleep(0.05)
        assert rig.terminal.reads == 0 and rig.collector.state == "idle"
        async with following(served.client(sink)):
            await until(lambda: sink.seen)
        await until(lambda: rig.collector.state == "idle")
        reads = rig.terminal.reads
        await asyncio.sleep(0.05)
        assert rig.terminal.reads == reads and rig.collector.stream is None


async def test_the_client_replaces_a_silent_connection_and_refuses_a_hole(monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_brokers import tick_stream as module

    monkeypatch.setattr(module, "SILENCE_SECONDS", 0.05)
    monkeypatch.setattr(module, "BACKOFF_SECONDS", (0.001,))
    hello = {"type": "hello", "protocol": module.PROTOCOL, "stream": "s", "symbol": "XAUUSD", "server": "Sim-Demo", "login_masked": "*****870",
             "account_kind": "demo", "base": 0, "resumed": False}  # fmt: skip
    ticks = lambda first, n=1: {"type": "ticks", "stream": "s", "first": first, "ticks": [[first + i, 1.0, 1.1, 1] for i in range(n)]}  # noqa: E731
    again = {**hello, "resumed": True, "base": 2}
    scripts = [[hello, ticks(1), ticks(1, 2)], [again, ticks(4)], [again, ticks(3), {"type": "heartbeat", "stream": "s", "seq": 4}],
               [{**again, "base": 3}, ticks(4), {"type": "order"}], [{**again, "base": 4, "account_kind": "real"}], [{**again, "base": 4}]]  # fmt: skip
    asked: list[str] = []

    class Fake:
        def __init__(self, url: str, **_: Any) -> None:
            asked.append(url)
            self.left = list(scripts[min(len(asked), len(scripts)) - 1])

        async def __aenter__(self) -> Fake:
            return self

        async def __aexit__(self, *_: object) -> None: ...

        async def recv(self) -> str:
            if not self.left:
                await asyncio.sleep(60)
            return json.dumps(self.left.pop(0))

    sink = Recorder()
    client = TickStreamClient("http://h:1", TOKEN, "XAUUSD", sink, connect=Fake)
    async with following(client):
        await until(lambda: len(asked) >= 7)
    assert [t.seq for t in sink.seen] == [1, 2, 3, 4] and sink.losses == []  # each once, and never over a hole
    assert sink.drops[0] == "silent" and "ticks are missing" in sink.drops[1] and "missing" in sink.drops[2]
    assert "unknown message" in sink.drops[3] and "DEMO" in sink.drops[4] and asked[1].endswith("stream=s&after=2")


# ---------------------------------------------------------------- the whole gateway
async def test_the_gateway_serves_the_stream_of_its_simulated_terminal() -> None:
    """The real app, the real adapter and the simulated MT5 package: rows as the terminal returns them, times in UTC."""
    from datetime import timedelta

    import numpy as np

    from maq_brokers.mt5 import Mt5Broker
    from maq_mt5_gateway.app import create_app
    from tests.fakes.mt5_server import SimulatedTerminal

    dtype = [("time", "i8"), ("bid", "f8"), ("ask", "f8"), ("last", "f8"), ("volume", "u8"), ("time_msc", "i8"), ("flags", "u4"), ("volume_real", "f8")]
    row = lambda ms, bid: (ms // 1000, bid, bid + 0.1, 0.0, 0, ms, 6, 0.0)  # noqa: E731
    sim = SimulatedTerminal()
    sim.add_symbol("XAUUSD", bid=1000.0, ask=1000.1, digits=2, point=0.01)
    server_ms = int(sim.symbol_info_tick("XAUUSD").time) * 1000  # type: ignore[union-attr]
    sim.ticks["XAUUSD"] = np.array([row(server_ms + 1, 1000.0)], dtype=dtype)
    broker = Mt5Broker(sim, server_time_offset=timedelta(hours=2))
    await broker.connect()
    app = create_app(broker, tick_symbol="XAUUSD", token=TOKEN)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", ws="websockets-sansio"))
    task, sink = asyncio.create_task(server.serve()), Recorder()
    try:
        await until(lambda: server.started)
        async with following(TickStreamClient(f"http://127.0.0.1:{port}", TOKEN, "XAUUSD", sink)):
            await until(lambda: sink.seen)
            sim.ticks["XAUUSD"] = np.append(sim.ticks["XAUUSD"], np.array([row(server_ms + 1, 1000.0), row(server_ms + 750, 1000.5)], dtype=dtype))
            await until(lambda: len(sink.seen) == 3)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {TOKEN}"}) as http:
                facts = (await http.get("/status")).json()
                assert facts["tick_stream"]["state"] == "live" and facts["tick_stream"]["listeners"] == 1 and facts["execution"] == "locked"
                assert (await http.post("/orders", json={})).status_code in (403, 422)
            app.state.session.set("switching")
            await until(lambda: sink.drops)
    finally:
        server.should_exit = True
        await task
        await broker.close()
    assert [(t.time_ms - server_ms + OFFSET, t.bid) for t in sink.seen] == [(1, 1000.0), (1, 1000.0), (750, 1000.5)]
    assert RESET == 4409
