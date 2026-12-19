"""AQ #37, release gate: BUY and SELL leave a position the same way, and a stale price never moves one.

The same price path is mirrored around one entry, so every distance, cost and result must be equal on both sides."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ScalpAccount, ScalpDay, ScalpEvent, ScalpPosition, SignalPaperTrade
from maq_api.scalping import ledger, risk
from maq_api.scalping.view import view

from .scalping_support import CONFIG
from .test_scalping_engine import Rig, approval, eligible, late

SPREAD = 0.2


@pytest.fixture
def rig(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)


def opened(rig: Rig, side: str) -> Callable[[float], float]:
    """One open position with a stop 2 and a target 4 away. Returns ``bid(gain)``: the quote at which the closing side has moved
    ``gain`` from the fill (positive = in favour)."""
    rig.start()
    rig.signal("one", 1000, side=side)
    rig.tick(1000)
    for _ in range(6):  # held long enough, without a gap
        rig.tick(1000)
    entry = rig.rows(ScalpPosition)[0].entry_price
    return lambda gain: entry + gain if side == "BUY" else entry - gain - SPREAD


def result(rig: Rig, side: str) -> dict[str, Any]:
    row = rig.rows(ScalpPosition)[0]
    sign = 1 if side == "BUY" else -1
    return {"reason": row.close_reason, "evidence": row.evidence, "volume": row.volume,
            "stop": round(sign * (row.entry_price - row.stop_loss), 6), "target": round(sign * (row.take_profit - row.entry_price), 6),
            "exit": None if row.exit_price is None else round(sign * (row.exit_price - row.entry_price), 6),
            "net": None if row.net is None else round(row.net, 6)}  # fmt: skip


def outcome(rig: Rig, side: str, path: str) -> dict[str, Any]:
    bid = opened(rig, side)
    if path == "target":
        rig.tick(bid(9))
    elif path == "stop":
        rig.tick(bid(-3))
    elif path == "time limit":
        for _ in range(112):
            rig.tick(bid(1), seconds=8)
    elif path == "target after a gap":
        rig.tick(bid(9), seconds=30)
    elif path.startswith("late"):
        for _ in range(7):
            late(rig, bid(1))
        if path != "late target":
            rig.now += timedelta(seconds=900)
        late(rig, bid({"late target": 9, "late and beyond the target": 9, "late stop": -3}[path]))
    return result(rig, side)


EXITS: dict[str, tuple[str | None, str | None, float | None]] = {  # reason, evidence, exit distance from the entry
    "target": ("take_profit", "reliable", 4 - 0.1),
    "stop": ("stop_loss", "reliable", -3 - 0.1),
    "time limit": ("expired", "reliable", 1 - 0.1),
    "target after a gap": ("gap_unresolved", "inconclusive", 4 - 0.1),
    "late target": (None, None, None),
    "late and beyond the target": ("expired", "inconclusive", 4 - 0.1),
    "late stop": ("stop_loss", "inconclusive", -3 - 0.1),
}


@pytest.mark.parametrize("path", EXITS)
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_both_sides_leave_a_position_the_same_way(rig: Rig, side: str, path: str) -> None:
    got = outcome(rig, side, path)
    reason, evidence, distance = EXITS[path]
    assert (got["reason"], got["evidence"], got["stop"], got["target"]) == (reason, evidence, 2.0, 4.0)
    assert got["exit"] == (None if distance is None else pytest.approx(distance))
    if distance is not None:  # 0.11 lots, 100 a point, 7 a lot: the same money on both sides
        assert got["net"] == pytest.approx(distance * 0.11 * 100 - 0.11 * 7)


@pytest.mark.parametrize(("gain", "older"), [(0, 0), (-50, 60), (50, 60)], ids=["frozen", "old beyond the stop", "old beyond the target"])
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_a_stale_quote_is_shown_opens_nothing_and_executes_nothing(rig: Rig, side: str, gain: float, older: float) -> None:
    bid = opened(rig, side)
    stamp, before = rig.now - timedelta(seconds=older), rig.rows(ScalpPosition)[0]
    price = bid(gain) if older else 1000  # frozen: the very quote the engine already knows
    for _ in range(40):
        rig.now += timedelta(seconds=2)
        rig.monitor.quote(price, price + SPREAD, stamp)
        rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
        rig.engine.tick(rig.now)
    row = rig.rows(ScalpPosition)[0]
    assert (row.status, row.stop_loss, row.take_profit, row.exit_price) == ("open", before.stop_loss, before.take_profit, None)
    assert [e.code for e in rig.rows(ScalpEvent) if e.event == "closed"] == []
    assert rig.account().balance == 10_000 and rig.rows(ScalpDay)[0].breaker_at is None
    with rig.ctx.database.session() as db:
        body = view(db, rig.ctx, rig.now)
    assert [p["id"] for p in body["active"]] == [row.id]  # still visible ...
    assert body["active"][0]["net"] is None and body["account"]["equity"] is None  # ... without an invented value
    assert body["quote"]["usable"] is False and "quote_unavailable" in body["blockers"]
    rig.found, closed = [], rig.now
    rig.signal("two", 1003, side=side)  # a fresh quote again: the open position is settled first
    row = min(rig.rows(ScalpPosition), key=lambda p: p.reserved_at)
    assert row.max_gap_seconds > 60 and closed < rig.now


@pytest.mark.parametrize(("gain", "reason", "distance"), [(0.5, None, None), (-3, "stop_loss", -3.1), (9, "gap_unresolved", 3.9)])
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_the_first_fresh_quote_settles_what_the_gap_hid(
    rig: Rig, side: str, gain: float, reason: str | None, distance: float | None
) -> None:
    """Back inside: the position goes on and is marked. Beyond the stop: closed at the price seen. Beyond the target: nobody saw
    whether the stop came first, so neither is recorded; the position closes at the price seen, at most the target."""
    bid = opened(rig, side)
    rig.monitor.fresh = False
    for _ in range(20):
        rig.tick(bid(0))
    rig.monitor.fresh = True
    rig.tick(bid(gain))
    got = result(rig, side)
    assert got["reason"] == reason and got["exit"] == (None if distance is None else pytest.approx(distance))
    if reason is None:
        for _ in range(6):
            rig.tick(bid(1))
        rig.tick(bid(9))
        assert result(rig, side)["reason"] == "take_profit"
    row = rig.rows(ScalpPosition)[0]
    notes = (row.details or {})["notes"]
    assert row.evidence == "inconclusive" and "unobserved_gap" in notes
    assert ("beyond_the_target_after_a_gap" in notes) is (gain == 9)


def test_phase_a_without_the_server_setting_nothing_can_start(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deployed default: every other condition is met, and still no activation, no account, no position and no task."""
    rig = Rig(make_client(background_tasks=False), monkeypatch)
    assert rig.ctx.settings.scalping_paper is False
    rig.monitor.quote(1000, 1000.2, datetime.now(UTC))
    eligible(rig)
    open_gates = [g["key"] for g in rig.client.get("/api/v1/scalping").json()["gates"] if not g["ok"]]
    assert open_gates == ["server"]
    refused = rig.client.post("/api/v1/scalping/activate", json=approval(rig))
    assert refused.status_code == 409 and refused.json()["error"] == "gates_open"
    rig.signal("one", 1000)
    for table in (ScalpAccount, ScalpPosition, ScalpDay, ScalpEvent, SignalPaperTrade):
        assert rig.rows(table) == []
    assert not rig.engine.unfinished()  # so a start creates no scalping task


@pytest.mark.parametrize("case", ["late answer first", "clock set back"])
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_a_gap_stays_open_until_a_usable_quote_settles_it(rig: Rig, side: str, case: str) -> None:
    """A feed that catches up, or a broker clock that is corrected, never turns an unseen target into a take profit."""
    bid = opened(rig, side)
    if case == "late answer first":
        rig.now += timedelta(seconds=60)
        late(rig, bid(9), delay=11)
        assert result(rig, side)["reason"] is None
        late(rig, bid(9), delay=9)
    else:
        late(rig, bid(1), delay=-50)
        rig.now += timedelta(seconds=38)
        late(rig, bid(9), delay=0)
    got = result(rig, side)
    assert (got["reason"], got["evidence"]) == ("gap_unresolved", "inconclusive")


def test_a_gain_nobody_saw_never_loosens_a_limit(rig: Rig) -> None:
    bid = opened(rig, "BUY")
    rig.tick(bid(9), seconds=30)
    gain = rig.rows(ScalpPosition)[0].net
    assert gain > 0 and rig.account().balance == pytest.approx(10_000 + gain)
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        ledger.verify(db, row, [])
        state = ledger.portfolio(db, row, [], None, CONFIG, rig.now)
        body = view(db, rig.ctx, rig.now)
    assert state is not None and (state.balance, state.eligible_equity) == (pytest.approx(10_000), pytest.approx(10_000))
    assert risk.daily_loss(state) == pytest.approx(0)  # the day is neither better nor worse for it
    assert body["account"]["equity"] == body["account"]["balance"] == pytest.approx(10_000 + gain, abs=0.01)  # shown as booked ...
    assert body["account"]["unproven_gain"] == pytest.approx(gain, abs=0.01)  # ... and named
    rig.now += timedelta(days=1)
    rig.tick(1000)
    assert max(rig.rows(ScalpDay), key=lambda d: d.day).baseline_equity == pytest.approx(10_000)


def test_a_price_far_beyond_the_target_is_no_loss_on_a_new_day(rig: Rig) -> None:
    rig.start()
    for n in range(3):
        rig.signal(f"s{n}", 1000 + 1.2 * n, target=20)
        rig.tick(1000 + 1.2 * n)
    rig.now += timedelta(days=1)
    rig.tick(1060)
    today = max(rig.rows(ScalpDay), key=lambda d: d.day)
    assert {p.close_reason for p in rig.rows(ScalpPosition)} == {"gap_unresolved"}
    assert today.breaker_at is None and today.baseline_equity == pytest.approx(10_000)


def test_an_administrative_close_keeps_the_note_about_the_gap(rig: Rig) -> None:
    bid = opened(rig, "BUY")
    rig.tick(bid(1), seconds=30)
    rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"})
    rig.tick(bid(1))
    row = rig.rows(ScalpPosition)[0]
    assert (row.close_reason, row.evidence) == ("emergency_stop", "administrative")
    assert "unobserved_gap" in (row.details or {})["notes"]


@pytest.mark.parametrize("way", ["time limit", "emergency stop", "back inside, then the target"])
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_no_gain_without_reliable_evidence_counts_for_risk(rig: Rig, side: str, way: str) -> None:
    bid = opened(rig, side)
    if way == "back inside, then the target":
        rig.tick(bid(1), seconds=30)
        for _ in range(3):
            rig.tick(bid(1))
        rig.tick(bid(9))
    else:
        if way == "emergency stop":
            rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"})
        rig.now += timedelta(seconds=900 if way == "time limit" else 60)
        late(rig, bid(9))
    row = rig.rows(ScalpPosition)[0]
    assert row.status == "closed" and row.evidence != "reliable" and row.net > 0
    with rig.ctx.database.session() as db:
        account = ledger.account(db)
        assert account is not None
        ledger.verify(db, account, [])
        state = ledger.portfolio(db, account, [], None, CONFIG, rig.now)
    assert state is not None and account.balance == pytest.approx(10_000 + row.net)
    assert (state.balance, state.unproven_gain) == (pytest.approx(10_000), pytest.approx(row.net))
    assert risk.daily_loss(state) == pytest.approx(0) and state.drawdown == 0  # neither a gain nor a loss from a peak


def test_a_reliable_gain_and_every_loss_do_count(rig: Rig) -> None:
    bid = opened(rig, "BUY")
    rig.tick(bid(9))
    gain = rig.rows(ScalpPosition)[0].net
    rig.signal("two", 1020, seconds=400)
    rig.tick(1020)
    rig.tick(1000, seconds=60)  # far below the stop, after a gap
    loss = max(rig.rows(ScalpPosition), key=lambda p: p.reserved_at)
    assert loss.close_reason == "stop_loss" and loss.evidence == "inconclusive"
    with rig.ctx.database.session() as db:
        account = ledger.account(db)
        assert account is not None
        state = ledger.portfolio(db, account, [], None, CONFIG, rig.now)
    assert state is not None and state.unproven_gain == 0 and state.balance == pytest.approx(10_000 + gain + loss.net)
    assert state.peak_balance == pytest.approx(10_000 + gain)


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_an_open_gain_counts_only_once_it_could_close_as_evidence(rig: Rig, side: str) -> None:
    rig.start()
    rig.signal("one", 1000, side=side)
    rig.tick(1000)
    entry = rig.rows(ScalpPosition)[0].entry_price
    bid = entry + 1 if side == "BUY" else entry - 1 - SPREAD
    counted: dict[bool, list[float]] = {True: [], False: []}
    for _ in range(8):
        rig.tick(bid)
        with rig.ctx.database.session() as db:
            row = ledger.account(db)
            assert row is not None
            active = ledger.active_positions(db)
            market = risk.Market(bid, bid + SPREAD, rig.now, rig.now)
            state = ledger.portfolio(db, row, active, market, CONFIG, rig.now)
            assert state is not None and ledger.net_at(active[0], market, CONFIG) > 0
            counted[ledger.held_seconds(active[0], rig.now) < 10].append(risk.daily_loss(state))
    assert counted[True] and all(v == pytest.approx(0) for v in counted[True])
    assert counted[False] and all(v < 0 for v in counted[False])


def test_a_closed_gain_without_an_evidence_class_is_unproven(rig: Rig) -> None:
    bid = opened(rig, "BUY")
    rig.tick(bid(9), seconds=30)
    with rig.ctx.database.session() as db:
        row = db.query(ScalpPosition).one()
        known = {c.key: getattr(row, c.key) for c in ScalpPosition.__table__.columns}
        db.add(ScalpPosition(**{**known, "id": "no-class", "signal_id": "no-class", "evidence": None}))
        db.flush()
        assert ledger.unproven_gain(db) == pytest.approx(2 * row.net)
        db.rollback()
