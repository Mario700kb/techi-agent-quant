"""Protocol 4 (AQ #31, operator 2026-12-21): the broker's whole session, judged on every tick. Synthetic prices and times only.

What versions 3 and 4 share (entries, exits, fills, limits, ticks) runs in test_scalping_ticks.py under both. Here: the schedule, the
session's loss budget, the live conditions, the record of every blocked entry, the qualification gate and the offer."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import Fusion2Event, ScalpDay, ScalpEvent
from maq_api.market_source import EA_SCALPING
from maq_api.scalping import ledger, protocol, schedule
from maq_api.scalping.risk import Portfolio
from maq_api.scalping.tick_engine import TickEngine
from maq_api.services import tick_feed

from .scalping_support import CONFIG, SOURCE, activate, bind_terminal
from .test_scalping_ticks import TickRig, good

HOLD = CONFIG.max_holding_seconds


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


# ---------------------------------------------------------------- the schedule (pure)
@pytest.mark.parametrize(("closed", "reopened"), [
    (utc(2026, 12, 21, 22, 0), utc(2026, 12, 21, 23, 0)),  # US winter: the break is 22:00 to 23:00 UTC
    (utc(2026, 7, 15, 21, 0), utc(2026, 7, 15, 22, 0)),  # US summer: 21:00 to 22:00 UTC
])  # fmt: skip
def test_the_daily_break_follows_new_york_time(closed: datetime, reopened: datetime) -> None:
    second = timedelta(seconds=1)
    assert schedule.is_open(closed - second) and not schedule.is_open(closed) and not schedule.is_open(reopened - second)
    assert schedule.is_open(reopened) and schedule.opened_at(reopened + timedelta(minutes=5)) == reopened
    assert schedule.closes_at(closed - timedelta(hours=3)) == closed


def test_a_session_crosses_utc_midnight_and_keeps_one_key() -> None:
    before, after = utc(2026, 12, 21, 23, 50), utc(2026, 12, 22, 0, 10)
    assert schedule.session_date(before) == schedule.session_date(after) == date(2026, 12, 22)
    assert schedule.day_key(before) == schedule.day_key(after) == "S20261222" != ledger.day_key(before)
    assert schedule.session_start(after) == utc(2026, 12, 21, 23, 0)
    assert schedule.day_key(utc(2026, 12, 21, 21, 59)) == "S20261221"  # before the break: still Monday's session


def test_sunday_opening_friday_close_and_the_weekend() -> None:
    assert not schedule.is_open(utc(2026, 12, 19, 12)) and not schedule.is_open(utc(2026, 12, 20, 22, 59))  # Saturday, Sunday before 18:00 NY
    assert schedule.no_entry(utc(2026, 12, 20, 23, 0), HOLD) == "reopen_guard"
    assert schedule.no_entry(utc(2026, 12, 20, 23, 59), HOLD) == "reopen_guard"
    assert schedule.no_entry(utc(2026, 12, 21, 0, 0), HOLD) is None  # Asia, after the guard
    friday_close = utc(2026, 12, 18, 22, 0)
    assert schedule.closes_at(utc(2026, 12, 18, 9)) == friday_close and not schedule.is_open(friday_close)
    assert schedule.no_entry(friday_close - timedelta(minutes=30), HOLD) is None  # 15 minutes of holding + 15 of guard
    assert schedule.no_entry(friday_close - timedelta(minutes=29), HOLD) == "close_guard"
    assert schedule.no_entry(utc(2026, 12, 19, 3), HOLD) == "market_closed"


@pytest.mark.parametrize(("sunday", "reopen_utc_hour"), [(utc(2027, 3, 14), 22), (utc(2026, 11, 1), 23), (utc(2027, 11, 7), 23)])
def test_the_clock_change_moves_the_reopening(sunday: datetime, reopen_utc_hour: int) -> None:
    reopen = sunday.replace(hour=reopen_utc_hour)
    assert not schedule.is_open(reopen - timedelta(seconds=1)) and schedule.is_open(reopen)
    assert schedule.no_entry(reopen + timedelta(minutes=59), HOLD) == "reopen_guard"
    assert schedule.no_entry(reopen + timedelta(minutes=60), HOLD) is None


def test_holiday_sessions_and_shortened_days_have_no_entry() -> None:
    assert schedule.no_entry(utc(2026, 12, 24, 10), HOLD) == "holiday_session"  # a shortened day
    assert schedule.no_entry(utc(2026, 12, 23, 23, 30), HOLD) == "holiday_session"  # already the session dated 24 December
    assert schedule.no_entry(utc(2026, 12, 31, 15), HOLD) == "holiday_session"
    assert schedule.no_entry(utc(2026, 11, 26, 15), HOLD) == "holiday_session"  # Thanksgiving
    assert schedule.no_entry(utc(2026, 12, 23, 10), HOLD) is None and schedule.no_entry(utc(2026, 12, 28, 10), HOLD) is None


def test_the_hours_that_count() -> None:
    assert not schedule.tradable_hour(utc(2026, 12, 21, 22), HOLD)  # the break
    assert not schedule.tradable_hour(utc(2026, 12, 21, 23), HOLD)  # the hour after the reopening: never traded, never counted
    assert schedule.tradable_hour(utc(2026, 12, 21, 21), HOLD)  # entries until 21:30
    assert schedule.tradable_hour(utc(2026, 12, 22, 0), HOLD) and schedule.tradable_hour(utc(2026, 12, 22, 4), HOLD)  # Asia
    assert not schedule.tradable_hour(utc(2026, 12, 24, 10), HOLD)


# ---------------------------------------------------------------- the gate
def judge(hours: dict[datetime, dict[str, Any]], now: datetime) -> dict[str, Any]:
    return protocol.judge_coverage(hours, now, lambda h: schedule.tradable_hour(h, HOLD), frozenset(schedule.session_date(h) for h in hours),
                                   limits=protocol.COVERAGE_V3, complete_hour=protocol.complete_tick_hour, good_hour=protocol.good_tick_hour,
                                   day=schedule.session_date)  # fmt: skip


def hours_between(first: datetime, end: datetime) -> list[datetime]:
    out, at = [], first
    while at < end:
        out.append(at)
        at += timedelta(hours=1)
    return out


def test_twenty_good_hours_on_two_sessions_across_midnight_qualify() -> None:
    recorded = {h: good() for h in hours_between(utc(2026, 12, 20, 23), utc(2026, 12, 22, 3))}
    recorded[utc(2026, 12, 20, 23)] = good(alive_seconds=3447)  # the Sunday opening hour of 2026-12-20: 96.6 % alive, not good
    assert not protocol.good_tick_hour(recorded[utc(2026, 12, 20, 23)])
    assert judge(recorded, utc(2026, 12, 21, 21, 30))["ok"] is False  # one session only
    verdict = judge(recorded, utc(2026, 12, 22, 3, 5))
    assert verdict["ok"] is True, verdict  # the opening hour is no trading hour: it is neither counted nor called good
    checks = {c["name"]: c["value"] for c in verdict["checks"]}
    assert checks["session_days"] == 2 and checks["good_session_hours"] == 25


def test_bad_trading_hours_are_never_waived() -> None:
    recorded = {h: good() for h in hours_between(utc(2026, 12, 21, 0), utc(2026, 12, 22, 3))}
    for h in (utc(2026, 12, 21, 3), utc(2026, 12, 21, 4)):
        recorded[h] = good(alive_seconds=3447)
    assert judge(recorded, utc(2026, 12, 22, 3, 5))["ok"] is False  # 23 of 25 good: below 95 %
    del recorded[utc(2026, 12, 22, 1)]
    assert judge(recorded, utc(2026, 12, 22, 3, 5))["ok"] is False  # a missing Asian hour is missing, not skipped


# ---------------------------------------------------------------- the engine
@pytest.fixture
def p4(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> TickRig:
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V4_SHA256)
    rig.now = utc(2031, 3, 5, 0, 20)  # a synthetic Wednesday 00:20 UTC: Asia, after the reopen guard of the session dated 5 March
    return rig


def relaxed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)


def test_the_offer_is_version_6_and_version_1_goes_on_untouched(p4: TickRig) -> None:
    assert protocol.offered(p4.ctx.settings).sha256 == protocol.PROTOCOL_V6_SHA256
    with p4.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, p4.now, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
    p4.send(1000, run=False)
    p4.engine.tick(p4.now)
    engine = p4.engine
    assert isinstance(engine, TickEngine) and not engine.ticking and not engine.v4 and engine.terminal == "primary"
    assert engine.day(p4.now) == ledger.day_key(p4.now)  # protocol 1 keeps its UTC days


def test_the_budget_is_one_per_session_across_midnight_and_restarts(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    relaxed(monkeypatch)
    p4.now = utc(2031, 3, 4, 23, 40)  # the session dated 5 March, before 00:00 UTC
    p4.begin()
    assert p4.engine.day(p4.now) == "S20310305"
    for _ in range(30):  # past 00:00 UTC
        p4.send(1000, 40, run=False)
        p4.force()
    assert p4.now.date() == date(2031, 3, 5)
    days = [d.day for d in p4.rows(ScalpDay)]
    assert days == ["S20310305"]  # no second budget at midnight
    restarted = TickEngine(p4.ctx)
    with p4.ctx.database.session() as db:
        restarted.follow(db, ledger.account(db))
    assert restarted.v4 and restarted.day(p4.now) == "S20310305"


def test_losses_booked_earlier_in_the_session_shrink_a_new_budget(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A change of protocol (or anything that starts a new budget row) inside a session never gives a fresh 3 %."""
    relaxed(monkeypatch)
    p4.begin()
    p4.open("one", 1000.0)
    p4.send(997.0, 1)  # through the stop: a booked loss in this session
    loss = -sum(p.net for p in p4.rows(__import__("maq_api.db.models", fromlist=["ScalpPosition"]).ScalpPosition) if p.net is not None and p.net < 0)
    assert loss > 0
    with p4.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        state = Portfolio(balance=row.balance, unproven_gain=0.0, peak_balance=row.peak_balance, baseline=None, breaker_tripped=False,
                          exposures=(), entries=(), strategy_losses={})  # fmt: skip
        fresh = ledger.ensure_day(db, state, p4.now, day="SXTEST", since=schedule.session_start(p4.now))
        assert fresh.baseline == pytest.approx(max(state.balance, state.equity) + loss)
        ignored = ledger.ensure_day(db, state, p4.now, day="SXTEST2", since=p4.now + timedelta(seconds=1))
        assert ignored.baseline == pytest.approx(max(state.balance, state.equity))


def test_every_blocked_minute_is_recorded_with_its_reasons(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    relaxed(monkeypatch)
    p4.begin()
    p4.send(1000, 60 * 60 * 23, run=False)  # Wednesday 23:20 UTC: inside the reopen guard of Thursday's session
    p4.offer("guarded", 1000.0)
    assert p4.codes()[-1] == "reopen_guard" and "reserved" not in p4.statuses()
    blocked = [e for e in p4.rows(ScalpEvent) if e.kind == "decision"][-1]
    assert blocked.event == "refused" and "reopen_guard" in blocked.details["blockers"]
    p4.send(1000, 45 * 60, run=False)  # Thursday 00:05 UTC: Asia, open
    p4.offer("asia", 1000.0)
    assert p4.statuses()[-1] == "reserved", p4.codes()[-3:]


def test_a_new_stream_and_sparse_ticks_block_entries(p4: TickRig) -> None:
    p4.begin()
    p4.offer("early", 1000.0)
    blocked = [e for e in p4.rows(ScalpEvent) if e.kind == "decision"][-1]
    assert {"stream_unsettled", "ticks_too_sparse"} <= set(blocked.details["blockers"]) and "reserved" not in p4.statuses()
    for _ in range(1550):  # 310 s of ticks, five a second
        p4.send(1000, 0.2, run=False)
    p4.offer("settled", 1000.0)
    assert p4.statuses()[-1] == "reserved", p4.codes()[-3:]
    p4.feed.lost("stream_changed")
    p4.send(1000, 40, run=False)
    p4.offer("after-a-loss", 1000.0)
    assert p4.codes()[-1] in ("stream_unsettled", "ticks_too_sparse")


def test_its_gate_judges_the_broker_session(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(protocol, "UNGATED_COVERAGE", frozenset())  # version 5 is offered; the rule itself stays version 4's
    now = utc(2031, 3, 5, 3, 5)
    p4.now = now
    p4.send(1000, 0, run=False)
    with p4.ctx.database.session() as db:
        bind_terminal(db)
    p4.ctx.markets.refresh_types(p4.ctx.database)
    from maq_api.fusion2 import plans

    def measured() -> bool:
        p4.engine.coverage = None
        with p4.ctx.database.session() as db:
            return {g["key"]: g["ok"] for g in protocol.gates(db, p4.ctx, now)}["quote_coverage"]

    def store(hours: list[datetime], **change: Any) -> None:
        with p4.ctx.database.session() as db:
            for h in hours:
                plans.add_event(db, "measurement", tick_feed.entity(EA_SCALPING, h), "tick_hour", h + timedelta(hours=1, seconds=2),
                                {**good(**change), "source": SOURCE})  # fmt: skip

    store(hours_between(utc(2031, 3, 3, 23), utc(2031, 3, 5, 1)))
    assert measured() is False  # Wednesday's hours 01 and 02 are missing: missing is never good
    store([utc(2031, 3, 5, 1)], alive_seconds=3000)
    store([utc(2031, 3, 5, 2)])
    assert measured() is False  # one of the latest three hours is bad
    assert Fusion2Event is not None


def test_the_session_counts_of_each_protocol_stay_apart(p4: TickRig) -> None:
    with p4.ctx.database.session() as db:
        bind_terminal(db)
        row = activate(db, CONFIG, p4.now, protocol_sha256=protocol.PROTOCOL_V4_SHA256)
        for key in ("2031-03-04", "2031-03-05", "S20310305", "S20310306"):
            db.add(ScalpDay(day=key, baseline_equity=10_000.0, created_at=p4.now))
        db.flush()
        assert row.experiment_id is not None
        assert ledger.trading_days(db, row.experiment_id, sessions=True) == 2
        assert ledger.trading_days(db, row.experiment_id) == 1  # 5 March only (activated then); a session key is never read as a date


# ---------------------------------------------------------------- findings of the independent review (2026-12-21)
def test_the_stream_is_measured_in_every_hour_the_broker_quotes() -> None:
    """F1: 16:00 to 17:00 New York is open and measured (a server-time rule of two hours had left it out)."""
    assert tick_feed.market_open("XAUUSD", utc(2026, 12, 21, 21, 10))  # 16:10 New York, winter
    assert tick_feed.market_open("XAUUSD", utc(2026, 7, 15, 20, 10))  # 16:10 New York, summer
    assert not tick_feed.market_open("XAUUSD", utc(2026, 12, 21, 22, 10)) and not tick_feed.market_open("XAUUSD", utc(2026, 12, 20, 22, 30))
    assert not tick_feed.market_open("XAUUSD", utc(2026, 12, 25, 12))  # the calendar's holiday


def test_a_minute_blocked_for_a_moment_can_still_enter(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """F2: the blocked pass records the signal and leaves the bar to a later pass, as version 3 would still enter on it."""
    relaxed(monkeypatch)
    p4.begin()
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 10**6)
    p4.offer("brief", 1000.0)
    assert p4.codes()[-1] == "ticks_too_sparse" and "reserved" not in p4.statuses()
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    p4.force()
    assert p4.statuses()[-1] == "reserved", p4.codes()[-3:]
    assert p4.codes().count("ticks_too_sparse") == 1  # recorded once


def test_saturdays_and_holiday_sessions_are_no_trading_sessions(p4: TickRig) -> None:
    """F3: a closing tick may open the next date's row; it is no session of the count."""
    with p4.ctx.database.session() as db:
        bind_terminal(db)
        row = activate(db, CONFIG, utc(2031, 3, 6, 10), protocol_sha256=protocol.PROTOCOL_V4_SHA256)
        for key in ("S20310306", "S20310307", "S20310308", "S20311224", "S20311225"):  # Thursday, Friday, Saturday, two holidays
            db.add(ScalpDay(day=key, baseline_equity=10_000.0, created_at=p4.now))
        db.flush()
        assert row.experiment_id is not None
        assert ledger.trading_days(db, row.experiment_id, sessions=True) == 2


def test_a_problem_of_the_source_restarts_the_settling_time(p4: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """F4: a silent or stale source, not only a new stream, keeps entries away for the settling time."""
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 60)
    p4.begin()
    for _ in range(80):
        p4.send(1000, 1, run=False)
    p4.feed.heartbeat({"state": "stale", "since_good_read_s": 30, "terminal_connected": True})
    p4.force()
    p4.send(1000, 1, run=False)  # the source lives again
    p4.offer("after-a-problem", 1000.0)
    assert p4.codes()[-1] == "stream_unsettled" and "reserved" not in p4.statuses()
