"""Protocol 7 (OD-65, 2026-12-30): an entry never uses a price from before its own decision. Everything else is version 6.

Synthetic ticks only: these tests prove the rule, never an edge."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import ScalpEvent, ScalpPosition
from maq_api.scalping import ledger, protocol, view

from .scalping_support import CONFIG, activate
from .test_scalping_p6 import rig_of
from .test_scalping_ticks import TickRig, last

V6, V7 = protocol.PROTOCOL_V6_SHA256, protocol.PROTOCOL_V7_SHA256
Make = Callable[..., TestClient]


def decided(make_client: Make, monkeypatch: pytest.MonkeyPatch, version: str) -> TickRig:
    """An accepted signal: the decision is now, on a tick that the broker made 50 ms ago."""
    rig = rig_of(make_client, monkeypatch, version)
    rig.send(1000, 40, run=False)
    rig.offer("x", 1000.0)
    assert rig.statuses() == ["reserved"] and last(rig).reserved_at is not None
    return rig


def age(p: ScalpPosition) -> float:
    """Seconds from the decision to the quote of the fill, by the broker's clock."""
    assert p.entry_quote_time is not None
    return (ledger._aware(p.entry_quote_time) - ledger._aware(p.reserved_at)).total_seconds()


@pytest.mark.parametrize("version", [V6, V7], ids=["protocol-6", "protocol-7"])
def test_a_tick_made_before_the_decision_fills_version_6_only(make_client: Make, monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    rig = decided(make_client, monkeypatch, version)
    rig.send(1000.1, 0.1, late=0.12)  # newer than the signal's tick, and 20 ms older than the decision
    if version == V6:
        assert last(rig).status == "open" and age(last(rig)) < 0  # the recorded behaviour of the frozen protocol
        return
    assert rig.statuses() == ["reserved"]
    rig.send(1000.2, 0.1)  # made 150 ms after the decision: the order is still on its way
    assert rig.statuses() == ["reserved"]
    rig.send(1000.3, 0.2)
    p = last(rig)
    assert p.status == "open" and p.entry_ask == pytest.approx(1000.5) and age(p) >= protocol.ORDER_SECONDS


def test_a_broker_clock_that_runs_ahead_does_not_bring_the_order_forward(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = decided(make_client, monkeypatch, V7)
    rig.send(1000.1, 0.1, late=-0.4)  # says it was made half a second after the decision, and is here after 100 ms
    assert rig.statuses() == ["reserved"]
    rig.send(1000.1, 0.2, late=-0.4)
    assert last(rig).status == "open"


def test_a_tick_made_too_early_does_not_fill_because_it_arrived_late(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = decided(make_client, monkeypatch, V7)
    rig.send(1000.1, 0.3, late=0.2)  # here 300 ms after the decision, made 100 ms after it
    assert rig.statuses() == ["reserved"]


def test_the_decision_is_the_end_of_a_slow_pass_and_not_its_start(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = rig_of(make_client, monkeypatch, V7)
    rig.send(1000, 40, run=False)
    judge = rig.engine._found

    def slow(*a: object) -> object:
        rig.seconds += 1.0  # the judgement and its commit take a second; the wall clock of the test stands still meanwhile
        return judge(*a)  # type: ignore[arg-type]

    monkeypatch.setattr(rig.engine, "_found", slow)
    rig.offer("x", 1000.0)
    rig.send(1000.1, 0.3, late=0.0)  # 0.3 s after the pass began: nobody had decided yet
    assert rig.statuses() == ["reserved"]
    rig.send(1000.1, 0.9, late=0.0)  # 1.2 s: decided, and the order is still on its way
    assert rig.statuses() == ["reserved"]
    rig.send(1000.1, 0.1, late=0.0)
    assert last(rig).status == "open"


@pytest.mark.parametrize("version", [V6, V7], ids=["protocol-6", "protocol-7"])
def test_the_entry_records_the_moment_of_its_decision(make_client: Make, monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    rig = decided(make_client, monkeypatch, version)
    rig.send(1000.1, 1.0)
    p = last(rig)
    with rig.ctx.database.session() as db:
        facts = db.scalars(select(ScalpEvent).where(ScalpEvent.entity_id == p.id, ScalpEvent.event == "opened")).one().details or {}
    if version == V6:
        assert set(facts) == {"latency_s"}  # the record of the frozen protocol stays as it is
        return
    moment = datetime.fromisoformat(facts["decided_at"])
    assert moment >= ledger._aware(p.reserved_at) and p.entry_quote_time is not None
    assert (ledger._aware(p.entry_quote_time) - moment).total_seconds() >= protocol.ORDER_SECONDS


def test_a_decision_whose_moment_is_not_known_never_fills(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = decided(make_client, monkeypatch, V7)
    rig.engine.decided.clear()  # type: ignore[attr-defined]
    rig.send(1000.1, 1.0)
    assert rig.statuses() == ["reserved"]


def test_without_a_later_tick_the_intent_expires_and_nothing_is_booked(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = decided(make_client, monkeypatch, V7)
    rig.send(1000.1, 0.1, late=0.12)
    for _ in range(int(CONFIG.intent_validity_seconds) + 1):
        rig.now, rig.seconds = rig.now + timedelta(seconds=1), rig.seconds + 1
        rig.feed.heartbeat({"state": "live", "since_good_read_s": 0.05, "terminal_connected": True})
        rig.force()
    assert (last(rig).status, last(rig).close_reason, last(rig).entry_price) == ("cancelled", "intent_expired", None)


def test_a_running_version_6_goes_on_while_7_is_offered(make_client: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = rig_of(make_client, monkeypatch, V6)
    with rig.ctx.database.session() as db:
        body = view.view(db, rig.ctx, rig.now)
    assert (body["protocol"]["sha256"], body["experiment"]["protocol_sha256"]) == (V7, V6)
    engine = rig.engine
    for version in (V7, V6, V7):
        with rig.ctx.database.session() as db:
            activate(db, CONFIG, rig.now, protocol_sha256=version)
            stale, engine.v7 = engine.v7, version != V7  # type: ignore[attr-defined]
            assert engine.reader(db, ledger.account(db)).v7 is (version == V7)  # type: ignore[attr-defined]
            engine.v7 = stale  # type: ignore[attr-defined]
        rig.send(1000, 1.1)
        assert engine.v7 is (version == V7) and engine.v6  # type: ignore[attr-defined]
