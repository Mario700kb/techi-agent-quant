"""MT-4 / protocol 3: the engine on every tick. Synthetic prices near 1000; the stream is a plain list of ticks."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import Fusion2Event, ScalpEvent, ScalpPosition
from maq_api.market_source import EA_SCALPING
from maq_api.scalping import control, ledger, protocol
from maq_api.scalping.engine import Engine
from maq_api.scalping.tick_engine import TickEngine
from maq_api.services import tick_feed
from maq_api.services.tick_feed import AHEAD_SECONDS, TickFeed
from maq_brokers.tick_stream import Hello, StreamTick

from .scalping_support import CONFIG, SOURCE, activate, bind_terminal, candidate
from .test_scalping_engine import Bars, Rig, bar

LIVE = {"state": "live", "since_good_read_s": 0.05, "terminal_connected": True}


class TickRig(Rig):
    """The app's own tick engine, driven with explicit ticks. ``primary`` quotes another price: a mix-up shows at once."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch, version: str = protocol.PROTOCOL_V3_SHA256) -> None:
        super().__init__(client, monkeypatch)
        self.version = version
        self.seconds = 1000.0
        self.feed = TickFeed(EA_SCALPING, "XAUUSD", monotonic=lambda: self.seconds)
        self.ctx.tick_feed = self.feed
        assert isinstance(self.engine, TickEngine)
        self.engine.clock = lambda: self.seconds
        self.stream, self.seq = "one", 0
        self.greet()

    def greet(self, login: str = "*****870") -> None:
        self.feed.hello(Hello(self.stream, "XAUUSD", "Synthetic-Demo", login, "demo", self.seq, False))
        self.feed.heartbeat(dict(LIVE))

    def send(self, bid: float, seconds: float = 0.2, spread: float = 0.2, late: float = 0.05, run: bool = True, skip: int = 0) -> bool:
        """One tick ``seconds`` later. ``late``: from the broker's time to here. ``skip``: numbers that never arrived."""
        self.now += timedelta(seconds=seconds)
        self.seconds += seconds
        self.seq += 1 + skip
        at, here = round((self.now.timestamp() - late) * 1000), round(self.now.timestamp() * 1000)
        self.feed.ticks([StreamTick(self.stream, self.seq, at, bid, bid + spread, here - 10, here)])
        self.feed.heartbeat(dict(LIVE))
        self.monitor.quote(bid, bid + spread, self.now)  # bars, specification and account still come from the monitor
        self.primary.quote(bid + 4000, bid + 4000.3, self.now)
        return self.run() if run else False

    def run(self) -> bool:
        engine = self.engine
        assert isinstance(engine, TickEngine)
        if not engine.due(self.now):
            return False
        return self.force()

    def force(self) -> bool:
        self.engine.last_tick = None  # the clock jumps here are not an overload
        return self.engine.pump(self.now)  # type: ignore[attr-defined]

    def begin(self) -> None:
        with self.ctx.database.session() as db:
            bind_terminal(db)
            activate(db, CONFIG, self.now, protocol_sha256=self.version)
        self.send(1000, run=False)
        self.engine.tick(self.now)  # the ordinary loop finds the new experiment
        assert self.engine.ticking  # type: ignore[attr-defined]

    def open(self, name: str = "one", bid: float = 1000.0, side: str = "BUY", **plan: float) -> ScalpPosition:
        self.send(bid, 40, run=False)
        self.offer(name, bid, side, **plan)
        assert self.statuses()[-1] == "reserved", self.codes()[-3:]
        self.send(bid, 0.4 if self.version == protocol.PROTOCOL_V7_SHA256 else 0.2)  # version 7: after the order has arrived
        row = self.rows(ScalpPosition)[-1]
        assert row.status == "open"
        return row


    def offer(self, name: str, bid: float, side: str = "BUY", **plan: float) -> None:
        """A signal on a bar that closed a second ago, judged at the tick that is already here."""
        away = -1.9 if side == "BUY" else 1.9  # version 6: the signal's level and the close of its bar
        self.found = [candidate(name, side, **{"target": 4.0, "level": bid + away, "close": bid, **plan})]  # type: ignore[arg-type]
        closed = self.now - timedelta(seconds=1)
        self.engine.bars = Bars((bar(closed - timedelta(minutes=1), bid),), (bar(closed - timedelta(minutes=5), bid),), "Synthetic-Demo")
        self.force()


@pytest.fixture(params=["protocol-3", "protocol-4", "protocol-5", "protocol-6", "protocol-7"])
def rig(request: pytest.FixtureRequest, make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> TickRig:
    """Every test of the tick engine runs under version 3 and again under versions 4 to 7, whose exits are the same (as are
    the limits with the approved configuration used here). Version 6 also checks the price of an entry: test_scalping_p6.py; version 7 also the moment of a fill:
    test_scalping_p7.py.
    The live conditions of version 4 (enough ticks, a settled stream) are tested in test_scalping_p4.py and switched off here."""
    if request.param == "protocol-3":
        return TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch)
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    version = {"protocol-4": protocol.PROTOCOL_V4_SHA256, "protocol-5": protocol.PROTOCOL_V5_SHA256, "protocol-6": protocol.PROTOCOL_V6_SHA256,
               "protocol-7": protocol.PROTOCOL_V7_SHA256}[request.param]
    return TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, version)


def last(rig: TickRig) -> ScalpPosition:
    return rig.rows(ScalpPosition)[-1]


# ---------------------------------------------------------------- off by default
def test_without_the_permission_nothing_of_protocol_3_exists(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
    assert type(rig.engine) is Engine and rig.ctx.tick_feed is None
    body = rig.client.get("/api/v1/scalping").json()
    assert body["protocol"]["sha256"] == protocol.PROTOCOL_SHA256 and body["transport"] == "polled" and body["tick_stream"] is None
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V3_SHA256)
    rig.tick(1000)  # an experiment of protocol 3 ends; it is never judged on polled quotes
    assert rig.account().status == "stopped" and "another protocol" in (rig.account().status_reason or "")


def test_the_frozen_protocols_keep_their_identity() -> None:
    assert protocol.PROTOCOL_V1_SHA256.startswith("aebd7f10") and protocol.PROTOCOL_SHA256.startswith("74fc0184")
    assert len({protocol.PROTOCOL_V1_SHA256, protocol.PROTOCOL_SHA256, protocol.PROTOCOL_V3_SHA256}) == 3
    assert protocol.PROTOCOL_V3["hard_limits"] == protocol.PROTOCOL_V1["hard_limits"] and protocol.PROTOCOL_V3["signals"] == protocol.PROTOCOL_V1["signals"]
    assert protocol.PROTOCOL_V3["source"]["terminal"] == EA_SCALPING and protocol.TERMINALS[protocol.PROTOCOL_V3_SHA256] == EA_SCALPING


def test_protocols_1_and_2_run_on_the_tick_engine_exactly_as_before(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch,
                                                                    tmp_path: Path) -> None:  # fmt: skip
    """The same quotes, once on each engine: every stored field is the same, and not one tick is looked at."""
    for sha in (protocol.PROTOCOL_V1_SHA256, protocol.PROTOCOL_SHA256):
        seen = []
        for ticks in (False, True):
            rig = Rig(make_client(scalping_paper=True, scalping_tick_protocol=ticks, background_tasks=False,
                                  database_url=f"sqlite:///{tmp_path}/{sha[:8]}-{ticks}.db"), monkeypatch)  # fmt: skip
            with rig.ctx.database.session() as db:
                bind_terminal(db)
                activate(db, CONFIG, rig.now, protocol_sha256=sha)
            rng = random.Random(7)
            price = 1000.0
            rig.tick(price)
            for n in range(60):
                price = round(price + rng.uniform(-1.2, 1.3), 2)
                if n % 12 == 5:
                    rig.signal(f"s{n}", price, side=rng.choice(["BUY", "SELL"]))
                else:
                    rig.tick(price, rng.choice([2, 2, 2, 14]))
            keys = ("status", "side", "entry_price", "exit_price", "close_reason", "net", "evidence", "max_gap_seconds", "observations", "opened_at", "closed_at")
            seen.append(([tuple(getattr(p, k) for k in keys) for p in rig.rows(ScalpPosition)], [p.details.get("notes") for p in rig.rows(ScalpPosition)],
                         rig.account().balance, [(e.kind, e.event, e.code) for e in rig.rows(ScalpEvent)]))
            assert not getattr(rig.engine, "ticking", False)
        assert seen[0] == seen[1] and len(seen[0][0]) >= 3


# ---------------------------------------------------------------- exits on every tick
def test_a_level_touched_for_one_tick_between_two_polls_is_seen(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(8):
        rig.send(1000, 0.2)
    assert p.take_profit is not None
    rig.send(p.take_profit + 0.5, 0.1)  # one tick, 100 ms long
    rig.send(1000, 0.1)
    row = last(rig)
    assert (row.status, row.close_reason, row.evidence) == ("closed", "take_profit", "reliable")
    assert row.exit_price == pytest.approx(p.take_profit - CONFIG.slippage_per_side)  # the level, never better


def test_a_long_silence_is_recorded_and_decides_nothing(rig: TickRig) -> None:
    rig.begin()
    rig.open()
    for wait in (0.2, 7.5, 0.2, 3.0):
        rig.send(1000, wait)
    row = last(rig)
    assert row.status == "open" and row.details["longest_quiet_s"] == pytest.approx(7.5, abs=0.11) and "taints" not in row.details


def test_the_first_level_reached_decides_also_inside_one_message(rig: TickRig) -> None:
    """Stop first, then target, both waiting for the same pass: the loss is booked. The other way round the target is."""
    for name, order, reason in (("down", (-1, 1), "stop_loss"), ("up", (1, -1), "take_profit")):
        if name == "down":
            rig.begin()
        p = rig.open(name)
        for _ in range(8):
            rig.send(1000, 0.2)
        for way in order:
            rig.send((p.stop_loss or 0) - 0.3 if way < 0 else (p.take_profit or 0) + 0.3, 0.05, run=False)
        rig.run()
        assert last(rig).close_reason == reason
        rig.now += timedelta(minutes=6)  # the cooldown after a loss belongs to one strategy; the spacing to open positions is gone


def test_every_exit_happens_once_whoever_runs_the_pass(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(8):
        rig.send(1000, 0.2)
    rig.send((p.stop_loss or 0) - 0.1, 0.1, run=False)
    engine = rig.engine
    engine.passed_at = None  # type: ignore[attr-defined]
    assert engine.pump(rig.now) is True  # type: ignore[attr-defined]
    for _ in range(3):
        engine.passed_at = None  # type: ignore[attr-defined]
        engine.tick(rig.now)
        engine.pump(rig.now)  # type: ignore[attr-defined]
    closed = [e for e in rig.rows(ScalpEvent) if e.event == "closed"]
    assert len(closed) == 1 and rig.account().balance == pytest.approx(10_000 + (last(rig).net or 0))


def test_a_pass_that_was_not_stored_applies_the_same_ticks_again(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(8):
        rig.send(1000, 0.2)
    real, calls = ledger.close, []

    def failing(*args: Any, **kwargs: Any) -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic database failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger, "close", failing)
    rig.send((p.take_profit or 0) + 0.2, 0.1)
    assert last(rig).status == "open"
    rig.send(1000, 1.1)  # the price is back; the touched target is still applied, once
    row = last(rig)
    assert row.status == "closed" and row.close_reason == "take_profit" and len(calls) == 2


def test_the_time_limit_needs_no_new_tick_and_never_an_old_price(rig: TickRig) -> None:
    rig.begin()
    rig.open("limit")
    for _ in range(int(CONFIG.max_holding_seconds / 5) - 1):
        rig.send(1000, 5)
    assert last(rig).status == "open"
    rig.now += timedelta(seconds=6)  # quiet, but the source is alive
    rig.force()
    assert last(rig).close_reason == "expired"
    rig.now += timedelta(minutes=6)
    p = rig.open("old", 1000)
    rig.now = ledger._aware(p.expires_at) + timedelta(seconds=30)  # type: ignore[arg-type]
    rig.force()
    assert last(rig).status == "open"  # the latest tick is far too old: nothing is closed at it
    rig.send(1000.5, 0.1)
    assert last(rig).close_reason == "expired"


# ---------------------------------------------------------------- holes, late ticks, restarts
def test_a_hole_in_the_numbers_is_a_gap_and_never_a_win(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(8):
        rig.send(1000, 0.2)
    rig.send((p.take_profit or 0) + 3, 0.3, skip=1)  # one lost tick, a third of a second
    row = last(rig)
    assert row.close_reason == "gap_unresolved" and row.evidence == "inconclusive" and "unobserved_gap" in row.details["notes"]
    assert row.exit_price == pytest.approx((p.take_profit or 0) - CONFIG.slippage_per_side)


def test_a_quiet_market_is_no_gap(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    rig.send(1000.1, 45)
    rig.send((p.take_profit or 0) + 0.1, 45)
    assert last(rig).close_reason == "take_profit" and last(rig).evidence == "reliable"


def test_ticks_read_back_after_an_interruption_can_lose_but_not_win(rig: TickRig) -> None:
    rig.begin()
    p = rig.open("won")
    for _ in range(6):
        rig.send(1000, 0.2)
    rig.send((p.take_profit or 0) + 1, 8, late=6, run=False)  # it was there, but nobody was listening
    rig.send(1000, 0.1, late=0.05)
    row = last(rig)
    assert row.status == "open" and "late_quote" in row.details["taints"]
    rig.send((p.stop_loss or 0) - 0.4, 8, late=6)
    row = last(rig)
    assert row.close_reason == "stop_loss" and row.evidence == "inconclusive"
    assert row.exit_price == pytest.approx((p.stop_loss or 0) - 0.4 - CONFIG.slippage_per_side)


def test_nothing_opens_on_a_late_an_old_or_an_earlier_tick(rig: TickRig) -> None:
    rig.begin()
    rig.send(1000, 40, run=False)
    rig.offer("wait", 1000)
    assert rig.statuses() == ["reserved"]
    for _ in range(3):  # the signal's own tick again
        rig.engine.passed_at = None  # type: ignore[attr-defined]
        rig.force()
    assert rig.statuses() == ["reserved"]
    rig.send(1000, 1, late=4)
    assert rig.statuses() == ["reserved"]
    rig.send(1000, 3, late=1.6)
    assert rig.statuses() == ["reserved"]
    rig.send(1000.05, 0.2)
    assert rig.statuses() == ["open"] and last(rig).details["tick"] == {"stream": "one", "seq": rig.seq}


def test_a_dead_source_opens_and_closes_nothing_and_no_other_price_is_used(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for problem in ({"state": "error"}, {"since_good_read_s": 5.0}, {"terminal_connected": False}, {"state": "stalled"}):
        rig.feed.heartbeat({**LIVE, **problem})
        assert rig.feed.problem() is not None
        rig.now = ledger._aware(p.expires_at) + timedelta(seconds=1)  # type: ignore[arg-type]
        rig.monitor.quote(900, 900.2, rig.now)  # the polled quote is far beyond the stop
        rig.force()
        assert last(rig).status == "open" and "quote_unavailable" in rig.engine.blockers
    rig.feed.heartbeat(dict(LIVE))
    rig.seconds += 4  # no message for four seconds
    assert rig.feed.problem() == "silent"
    rig.feed.disconnected("closed")
    assert rig.feed.problem() == "closed"


def test_a_restart_goes_on_where_every_position_was(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    rig.engine.passed_at = None  # type: ignore[attr-defined]
    rig.force()
    assert rig.engine.resume_place() == ("one", rig.seq)  # type: ignore[attr-defined]
    rig.ctx.scalping = rig.engine = TickEngine(rig.ctx)  # a new process with an empty memory
    rig.engine.clock = lambda: rig.seconds  # type: ignore[attr-defined]
    rig.ctx.tick_feed = rig.feed = TickFeed(EA_SCALPING, "XAUUSD", monotonic=lambda: rig.seconds)
    rig.greet()
    rig.send((p.take_profit or 0) + 0.2, 1.0, run=False)
    rig.engine.tick(rig.now)
    assert last(rig).close_reason == "take_profit" and last(rig).evidence == "reliable"  # the numbers go on: nothing was missed
    rig.now += timedelta(minutes=1)
    p = rig.open("two")
    rig.ctx.scalping = rig.engine = TickEngine(rig.ctx)
    rig.ctx.tick_feed = rig.feed = TickFeed(EA_SCALPING, "XAUUSD", monotonic=lambda: rig.seconds)
    rig.stream, rig.seq = "two", 0  # the gateway was restarted as well
    rig.greet()
    rig.send((p.take_profit or 0) + 0.2, 1.0, run=False)
    rig.engine.tick(rig.now)
    assert last(rig).close_reason == "gap_unresolved" and last(rig).evidence == "inconclusive"


def test_a_stream_of_another_account_opens_nothing_and_spoils_what_is_open(rig: TickRig) -> None:
    rig.begin()
    rig.open()
    rig.stream, rig.seq = "other", 0
    rig.greet("*****361")
    rig.send(1000, 1.2)
    assert "quote_source_changed" in rig.engine.blockers and "quote_source_changed" in last(rig).details["taints"]


def test_the_emergency_stop_closes_at_the_next_pass(rig: TickRig) -> None:
    rig.begin()
    rig.open()
    with rig.ctx.database.session() as db:
        control.stop(db, None, "synthetic", emergency=True)
    rig.send(1000.3, 1.1)
    assert last(rig).close_reason == "emergency_stop" and last(rig).evidence == "administrative" and rig.account().status == "stopped"


def test_the_same_ticks_give_the_same_ledger_however_they_are_cut(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch,
                                                                  tmp_path: Path) -> None:  # fmt: skip
    """One pass per tick, or many ticks per pass: each exit is at the same tick and price."""
    results = []
    for step in (1, 3, 7):
        rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False,
                                  database_url=f"sqlite:///{tmp_path}/{step}.db"), monkeypatch)  # fmt: skip
        rig.begin()
        rig.open()
        rng, price = random.Random(3), 1000.0
        for n in range(1, 400):
            price = round(price + rng.gauss(0, 0.12), 2)
            rig.send(price, 0.15, run=False)
            if n % step == 0:
                rig.run()
            if last(rig).status == "closed":
                break
        row = last(rig)
        results.append((row.close_reason, row.exit_price, row.closed_at, row.evidence, row.net))
    assert results[0][0] in ("stop_loss", "take_profit") and results[0] == results[1] == results[2]


# ---------------------------------------------------------------- findings of the independent review (2026-12-20)
def test_ticks_read_back_from_before_the_time_limit_are_judged_as_what_they_were(rig: TickRig) -> None:
    """An outage across the limit: the price was up, then went through the stop, all before the limit. It is the stop, not a gain."""
    rig.begin()
    p = rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    limit = ledger._aware(p.expires_at)  # type: ignore[arg-type]
    arrived, rig.now = limit + timedelta(seconds=40), limit - timedelta(seconds=30)
    for bid, seconds in ((1003.2, 1.0), ((p.stop_loss or 0) - 0.5, 1.0), (1003.5, 5.0)):
        rig.now += timedelta(seconds=seconds)
        rig.seq += 1
        at, here = round(rig.now.timestamp() * 1000), round(arrived.timestamp() * 1000)
        rig.feed.ticks([StreamTick(rig.stream, rig.seq, at, bid, bid + 0.2, here - 5, here)])
    rig.now = arrived
    rig.force()
    row = last(rig)
    assert row.close_reason == "stop_loss" and (row.net or 0) < 0 and row.evidence == "inconclusive"


def test_nothing_is_closed_at_an_old_price_by_the_operator_the_breaker_or_the_limit(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    with rig.ctx.database.session() as db:
        control.stop(db, None, "synthetic", emergency=True)
    rig.send(1003, 1.0, run=False)  # the last tick before the stream fell silent
    rig.now += timedelta(seconds=298)
    rig.seconds += 298
    rig.force()
    assert last(rig).status == "open"
    rig.now = ledger._aware(p.expires_at) + timedelta(seconds=5)  # type: ignore[arg-type]
    rig.force()
    assert last(rig).status == "open"
    rig.send(998.9, 0.2)
    assert last(rig).close_reason in ("expired", "emergency_stop") and last(rig).exit_price == pytest.approx(998.8)


def test_the_ticks_before_a_position_never_touch_it_after_a_stream_change(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """One position could not be evaluated, so its ticks are offered again, with two streams in the batch. The other has seen them."""
    rig.begin()
    one = rig.open("one", 1000)
    for _ in range(6):
        rig.send(1000, 0.2)
    two = rig.open("two", 1001.6)
    real, broken = ledger.observe_ticks, [one.id]
    monkeypatch.setattr(ledger, "observe_ticks", lambda db, row, p, *a: (_ for _ in ()).throw(RuntimeError("synthetic")) if p.id in broken
                        else real(db, row, p, *a))  # fmt: skip
    for _ in range(3):
        rig.send(1001.6, 1.1)
    rig.stream, rig.seq = "two", 0
    rig.greet()
    for _ in range(3):
        rig.send(1001.6, 1.1)
    broken.clear()
    for _ in range(2):
        rig.send(1001.6, 1.1)
    rows = {p.id: p for p in rig.rows(ScalpPosition)}
    assert rows[two.id].observations == 1 + 8 and rows[two.id].details["tick"] == {"stream": "two", "seq": 5}
    assert rows[one.id].details["tick"] == {"stream": "two", "seq": 5}


def test_many_ticks_in_a_bad_second_are_one_failure(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.begin()
    rig.open()
    real = rig.ctx.database.session
    monkeypatch.setattr(rig.ctx.database, "session", lambda: (_ for _ in ()).throw(RuntimeError("synthetic outage")))
    for _ in range(30):
        rig.send(1000, 0.05, run=False)
        rig.force()
    monkeypatch.setattr(rig.ctx.database, "session", real)
    assert len(rig.engine.failures) == 1
    rig.send(1000, 1.2)
    assert rig.account().status == "running"


def test_a_clock_that_is_set_back_stops_nothing(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    rig.now -= timedelta(seconds=60)
    rig.seconds += 1.5
    assert rig.engine.due(rig.now)  # type: ignore[attr-defined]
    assert p.status == "open"


def test_positions_of_a_withdrawn_permission_are_protected_and_prove_nothing(rig: TickRig) -> None:
    rig.begin()
    p = rig.open()
    for _ in range(8):
        rig.send(1000, 0.2)
    rig.ctx.scalping = rig.engine = Engine(rig.ctx)  # the next start without MAQ_API_SCALPING_TICK_PROTOCOL
    for n in range(8):
        rig.tick(1000 + n / 10)
    assert rig.account().status == "stopped" and last(rig).status == "open"
    rig.tick((p.take_profit or 0) + 1)
    assert last(rig).close_reason == "take_profit" and last(rig).evidence == "inconclusive" and "polled_after_ticks" in last(rig).details["notes"]


def test_a_tick_of_the_previous_account_is_no_current_price(rig: TickRig) -> None:
    rig.send(1000, run=False)
    assert rig.feed.problem() is None
    rig.stream, rig.seq = "other", 0
    rig.greet("*****361")
    assert rig.feed.problem() == "no tick yet"
    rig.send(1000, run=False)
    assert rig.feed.problem() is None


@pytest.mark.parametrize("stop", [False, True])
def test_a_tick_that_arrives_during_the_pass_is_never_skipped(rig: TickRig, monkeypatch: pytest.MonkeyPatch, stop: bool) -> None:
    """At the time limit, or at an emergency stop: the price falls through the stop and comes back while the pass is running."""
    rig.begin()
    p = rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    if stop:
        with rig.ctx.database.session() as db:
            control.stop(db, None, "synthetic", emergency=True)
        rig.now += timedelta(seconds=5)
    else:
        rig.now = ledger._aware(p.expires_at) - timedelta(seconds=1)  # type: ignore[arg-type]
    rig.seconds += 1
    real = ledger.observe_ticks

    def interrupted(*args: Any) -> str | None:
        done = real(*args)
        if len(rig.feed.after(0)) and not getattr(rig, "burst", False):
            rig.burst = True  # type: ignore[attr-defined]
            rig.send((p.stop_loss or 0) - 1, 0.05, run=False)
            rig.send(1003, 0.05, run=False)
        return done

    monkeypatch.setattr(ledger, "observe_ticks", interrupted)
    rig.send(1000.2, 1.2, run=False)
    rig.force()
    rig.force()
    row = last(rig)
    assert row.status == "closed" and (row.net or 0) < 0.5 and row.exit_price != pytest.approx(1002.9)


def test_an_entry_never_uses_a_tick_that_the_open_positions_have_not_seen(rig: TickRig) -> None:
    rig.begin()
    rig.send(1000, 40, run=False)
    engine = rig.engine
    assert engine._protection_market(rig.now) is not None
    rig.send(1001, 0.1, run=False)
    market = engine._entry_market(rig.now)
    assert market is not None and market.bid == 1000 and engine.market(rig.now).bid == 1001  # type: ignore[union-attr]


def test_a_broker_clock_that_runs_ahead_ends_nothing_early(rig: TickRig) -> None:
    rig.begin()
    rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    rig.send(1000.4, 1.0, late=-int(CONFIG.max_holding_seconds) - 30)
    assert last(rig).status == "open"


def test_a_new_day_never_begins_with_an_old_price(rig: TickRig) -> None:
    from maq_api.db.models import ScalpDay

    rig.begin()
    rig.open()
    for _ in range(6):
        rig.send(1000, 0.2)
    rig.send(1003.9, 0.5, run=False)
    engine, tomorrow = rig.engine, rig.now + timedelta(days=1)
    with rig.ctx.database.session() as db:
        row = ledger.lock(db)
        assert row is not None
        market = engine._protection_market(tomorrow)
        assert market is not None and market.bid == 1003.9
        engine._begin_day(db, row, market, CONFIG, tomorrow)
    assert [d.baseline_equity for d in rig.rows(ScalpDay)] == [pytest.approx(10_000), pytest.approx(10_000)]


def test_ticks_that_always_come_late_are_named(rig: TickRig) -> None:
    rig.begin()
    rig.send(1000, 0.2, late=12, run=False)
    assert rig.feed.problem() == "the ticks arrive too late"


def test_a_tick_from_the_future_is_named_and_stops_an_activation_but_no_exit(rig: TickRig) -> None:
    """The clock of the source is wrong by an hour: the price is current, so what is open can still be closed; nothing new may begin."""
    rig.begin()
    rig.send(1000, 0.2, run=False)
    assert rig.feed.clock_ahead(protocol.MAX_CLOCK_AHEAD_SECONDS) is None
    rig.send(1000, 0.2, late=-3600, run=False)
    assert rig.feed.problem() is None and rig.feed.clock_ahead(protocol.MAX_CLOCK_AHEAD_SECONDS) == "the broker's clock is ahead of the server"
    with rig.ctx.database.session() as db:
        gate = next(g for g in protocol.gates(db, rig.ctx, rig.now) if g["key"] == "tick_stream")
    assert (gate["ok"], gate["note"]) == (False, "the broker's clock is ahead of the server")
    assert rig.feed.meter.record()["ticks_ahead"] == 1 and AHEAD_SECONDS == protocol.MAX_CLOCK_AHEAD_SECONDS


# ---------------------------------------------------------------- the measurement and the gates
def good(**change: Any) -> dict[str, Any]:
    q = lambda p95, p99=None: {"n": 900, "p50": 1.0, "p95": p95, "p99": p99 if p99 is not None else p95}  # noqa: E731
    return {"ticks": 9000, "open_seconds": 3598, "alive_seconds": 3598, "losses": 0, "reconnections": 0, "longest_outage_s": None,
            "gateway_to_decision_ms": q(20, 60), "broker_to_api_ms": q(300), "collection_interval_ms": q(120), "audit": {"minutes": 59, "expected": 9000,
            "missing": 0, "extra": 0}, "spread_bps_by_session": {"europe": q(0.5)}, **change}  # fmt: skip


def test_an_hour_counts_only_inside_every_limit() -> None:
    assert protocol.good_tick_hour(good()) and protocol.good_tick_hour(good(longest_outage_s=9.0, reconnections=1))
    bad: list[dict[str, Any]] = [{"ticks": 400}, {"open_seconds": 2000}, {"alive_seconds": 3500}, {"losses": 1}, {"losses": None}, {"longest_outage_s": 11.0},
           {"gateway_to_decision_ms": {"p95": 260, "p99": 300}}, {"gateway_to_decision_ms": {"p95": 20, "p99": 1200}}, {"broker_to_api_ms": {"p95": 1600}},
           {"collection_interval_ms": {}}, {"audit": {"minutes": 40, "expected": 9000}}, {"audit": {"minutes": 59, "expected": 9000, "missing": 10}},
           {"audit": {"minutes": 59, "expected": 0}}, {"audit": {"minutes": 59, "expected": 9000}}, {"audit": {"minutes": 59, "expected": 9000, "missing": 0}}, {"spread_bps_by_session": {}}, {"spread_bps_by_session": {"europe": {"p95": 3.5}}}]  # fmt: skip
    assert not any(protocol.good_tick_hour(good(**change)) for change in bad) and not protocol.good_tick_hour({})
    ahead: dict[str, Any] = {"n": 900, "p50": -3_600_000.0, "p95": -3_599_000.0, "p99": -3_598_000.0}  # an hour in the future was "good": far below 1500 ms
    assert not protocol.good_tick_hour(good(broker_to_api_ms=ahead)) and not protocol.good_tick_hour(good(ticks_ahead=1))
    assert protocol.good_tick_hour(good(ticks_ahead=0)) and not protocol.good_tick_hour(good(broker_to_api_ms={"p95": 300}))
    assert not any(protocol.good_tick_hour({k: v for k, v in good().items() if k != name}) for name in good() if name != "reconnections")


def test_protocol_3_waits_for_its_own_evidence(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hours of the stream from this account count; polled hours, S0 and hours without a source do not. Judged as version 3 (UTC
    hours of the configuration): the offered version 4 has a gate of its own (test_scalping_p4.py)."""
    if rig.version != protocol.PROTOCOL_V3_SHA256:
        pytest.skip("version 3's gate")
    monkeypatch.setattr(protocol, "offered", lambda _: protocol.Offer(protocol.EXPERIMENT_V3, protocol.PROTOCOL_V3_SHA256, protocol.PROTOCOL_V3))
    now = datetime(2031, 3, 6, 14, 5, tzinfo=UTC)
    rig.now = now
    rig.send(1000, 0, run=False)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    rig.ctx.markets.refresh_types(rig.ctx.database)

    def measured() -> dict[str, bool]:
        rig.engine.coverage = None
        with rig.ctx.database.session() as db:
            return {g["key"]: g["ok"] for g in protocol.gates(db, rig.ctx, now)}

    assert measured()["quote_coverage"] is False and measured()["tick_stream"] is True
    hours = [datetime(2031, 3, d, h, tzinfo=UTC) for d, last_hour in ((5, 20), (6, 14)) for h in range(7, last_hour)]
    assert len(hours) == 20
    from maq_api.fusion2 import plans

    def store(event: str, name: Callable[[datetime], str], source: dict[str, Any] | None) -> None:
        with rig.ctx.database.session() as db:
            for h in hours:
                plans.add_event(db, "measurement", name(h), event, h + timedelta(hours=1, seconds=2), {**good(), "polls": 1795, "source": source})

    store("feed_hour", lambda h: f"feed:{EA_SCALPING}:{h:%Y%m%dT%H}", SOURCE)
    assert measured()["quote_coverage"] is False
    store("tick_hour", lambda h: tick_feed.entity(EA_SCALPING, h), None)
    assert measured()["quote_coverage"] is False
    with rig.ctx.database.session() as db:
        for row in db.scalars(select(Fusion2Event).where(Fusion2Event.event == "tick_hour")).all():
            db.expunge(row)
    hours = [datetime(2031, 3, d, h, tzinfo=UTC) for d, last_hour in ((5, 20), (6, 14)) for h in range(7, last_hour)]
    store("tick_hour", lambda h: tick_feed.entity(EA_SCALPING, h), SOURCE)
    assert measured()["quote_coverage"] is True
    rig.feed.disconnected("closed")
    assert measured()["tick_stream"] is False


def test_the_meter_stores_aggregates_of_a_finished_hour_without_a_price(rig: TickRig) -> None:
    feed, at = rig.feed, datetime(2031, 3, 5, 10, 59, 58, tzinfo=UTC)
    assert feed.meter.turn(at) is None
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    for n in range(5):
        rig.send(1000 + n, 0.2, run=False)
    feed.meter.evaluated(feed.after(0), rig.now)
    feed.heartbeat({**LIVE, "audit": {"minutes": 3, "expected": 100, "missing": 0, "extra": 0}})
    feed.heartbeat({**LIVE, "audit": {"minutes": 4, "expected": 130, "missing": 1, "extra": 0}})
    feed.heartbeat({**LIVE, "audit": {"minutes": 0, "expected": 0, "missing": 0, "extra": 0}})  # the gateway was restarted
    feed.heartbeat({**LIVE, "audit": {"minutes": 1, "expected": 20, "missing": 0, "extra": 0}})
    feed.lost("stream_changed")
    for alive in (True, True, False):
        if not alive:
            feed.disconnected("closed")
        feed.meter.second(True)
    done = feed.meter.turn(at + timedelta(seconds=3))
    assert done is not None and feed.meter.turn(at + timedelta(seconds=4)) is None
    hour, record, _ = done
    assert hour.hour == 10 and record["ticks"] == 5 and record["audit"] == {"minutes": 2, "expected": 50, "missing": 1, "extra": 0}
    assert (record["open_seconds"], record["alive_seconds"], record["losses"]) == (3, 2, 1) and record["gateway_to_api_ms"]["p95"] == pytest.approx(10, abs=1)
    tick_feed.store(rig.ctx, feed, done, at)
    row = rig.rows(Fusion2Event)[-1]
    assert row.entity_id == "ticks:ea-scalping:20310305T10" and row.details["source"] == SOURCE and "1000" not in str(row.details)


def test_a_busy_hour_is_sampled_evenly_not_from_its_beginning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tick_feed, "MAX_SAMPLES", 2000)
    feed = TickFeed(EA_SCALPING, "XAUUSD")
    for first in range(1, 8001, 1000):  # the last quarter arrives 5 s late
        added = [StreamTick("s", n, n, 1.0, 1.1, n, n + (5000 if n > 6000 else 50)) for n in range(first, first + 1000)]
        feed.ticks(added)
        feed.meter.evaluated(feed.after(first - 1), datetime.fromtimestamp((first + 1000) / 1000, UTC))
    record = feed.meter.record()
    ages = record["broker_to_api_ms"]
    assert record["ticks"] == 8000 and ages["n"] == record["gateway_to_decision_ms"]["n"] == 2000
    assert (ages["p50"], ages["p95"], ages["min"]) == (50.0, 5000.0, 50.0)
    late = sum(x > 1000 for x in feed.meter.age_ms)
    assert 400 < late < 600  # a quarter of 2000, five standard deviations around it
    assert sum(q["n"] for q in record["spread_bps_by_session"].values()) == 2000


def test_the_feed_keeps_its_order_and_its_bound() -> None:
    feed = TickFeed(EA_SCALPING, "XAUUSD", capacity=3)
    assert feed.after(0) == [] and feed.latest() is None and feed.problem() == "not connected yet"
    feed.ticks([StreamTick("s", n, n, 1.0, 1.1, n, n) for n in range(1, 6)])
    assert [t.seq for t in feed.after(0)] == [3, 4, 5] and [t.n for t in feed.after(4)] == [5] and feed.after(5) == []


def test_the_terminal_must_be_one_whose_prices_are_read(make_client: Callable[..., TestClient]) -> None:
    from maq_api.secret_files import SettingsError

    for name in ("primary", "ea-scalping", "another"):
        with pytest.raises(SettingsError, match="MAQ_API_TICK_STREAM"):
            make_client(tick_stream=name)


def test_the_live_channel_carries_the_latest_price_without_a_second_connection(rig: TickRig) -> None:
    rig.send(1001.25, run=False)
    with rig.client.stream("GET", "/api/v1/stream", params={"interval": 0.5, "prices": True, "once": True}) as answer:
        assert answer.status_code == 200
    from maq_api.routes.system import live_price

    shown = live_price(rig.ctx, rig.feed, rig.feed.latest())
    assert shown["bid"] == 1001.25 and shown["terminal"] == EA_SCALPING and shown["source"]["account_login_masked"] == "*****870"
    assert SimpleNamespace(**shown).age_seconds < 1
