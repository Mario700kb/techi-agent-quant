"""OD-66: whether gold is open for trading, per terminal, instead of a list of holiday dates. Synthetic prices only."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ScalpEvent, ScalpPosition
from maq_api.market_source import EA_SCALPING, PRIMARY
from maq_api.scalping import config as cfg
from maq_api.scalping import control, ledger, protocol, schedule
from maq_api.scalping.session import no_entry_date
from maq_api.services import market_status as ms
from maq_api.services.market_status import TradeStatus
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal

from .scalping_support import CONFIG, bind_terminal
from .test_scalping_engine import Bars, bar
from .test_scalping_ticks import TickRig, last

HOLD = CONFIG.max_holding_seconds
SECOND, MINUTE, HOUR = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


def code(at: datetime, holding: float = HOLD, m1: Any = ()) -> str | None:
    found = ms.entry_guard(at, holding, m1)
    return found[0] if found else None


def judged(at: datetime, **facts: Any) -> ms.Status:
    given: dict[str, Any] = {"link": None, "trade": TradeStatus(True, at), "quote_age": 0.5, "settled": (900.0, 300.0),
                             "guard": ms.entry_guard(at, HOLD), **facts}  # fmt: skip
    return ms.judge(at, EA_SCALPING, **given)


# ---------------------------------------------------------------- the broker's hours
def test_a_holiday_with_published_normal_hours_is_an_ordinary_day() -> None:
    at = utc(2026, 12, 31, 12)
    assert no_entry_date(date(2026, 12, 31)) and schedule.no_entry(at, HOLD) == "holiday_session"  # the rule it replaces
    for hour in range(0, 21):
        assert code(utc(2026, 12, 31, hour, 5)) is None
    found = judged(at)
    assert (found.state, found.reason, found.holiday, found.published) == (ms.OPEN, None, True, "normal")
    assert found.closes_at == utc(2026, 12, 31, 22)
    assert code(utc(2026, 12, 31, 21, 31)) == "close_guard"


def test_a_published_closure_is_closed_until_the_next_real_opening() -> None:
    for at in (utc(2026, 12, 31, 22, 10), utc(2026, 12, 31, 23, 30), utc(2027, 1, 1, 12)):
        found = judged(at)
        assert (found.state, found.reason, found.basis) == (ms.CLOSED, "holiday_closed", "notice")
        assert found.reopens_at == utc(2027, 1, 3, 23)  # Friday is closed, then the weekend: Sunday 18:00 New York
        assert found.entries_from == utc(2027, 1, 4, 0)
        assert code(at) == "market_closed"
    assert judged(utc(2027, 1, 2, 12)).reason == "weekend"
    assert code(utc(2027, 1, 4, 0)) is None


def test_a_shortened_session_is_followed_to_the_minute() -> None:
    assert ms.PUBLISHED[date(2026, 12, 24)] == time(13, 45)
    before, closed = utc(2026, 12, 24, 17, 59), utc(2026, 12, 24, 18, 45)
    assert code(before) is None and code(before + MINUTE) == "close_guard" and code(closed) == "market_closed"
    assert judged(before).closes_at == closed
    found = judged(closed)
    assert (found.state, found.reason, found.reopens_at) == (ms.CLOSED, "early_close", utc(2026, 12, 27, 23))
    assert code(utc(2026, 12, 24, 15, 31), holding=3 * 3600) == "close_guard"  # a longer holding time must still end before it


def test_a_holiday_without_published_hours_waits_only_around_a_possible_early_close() -> None:
    day = date(2027, 1, 18)  # Martin Luther King's day
    assert no_entry_date(day) and day not in ms.PUBLISHED
    assert code(utc(2027, 1, 18, 3)) is None and code(utc(2027, 1, 18, 17, 30)) is None  # until 12:30 New York
    for at in (utc(2027, 1, 18, 17, 31), utc(2027, 1, 18, 19), utc(2027, 1, 18, 19, 59)):
        assert ms.entry_guard(at, HOLD) == ("early_close_unknown", utc(2027, 1, 18, 20))
    assert code(utc(2027, 1, 18, 20)) is None  # still quoted at 15:00 New York: open to its ordinary close
    assert code(utc(2027, 1, 18, 21, 31)) == "close_guard"


def test_an_ordinary_day_keeps_every_guard_of_the_protocol() -> None:
    at = utc(2026, 12, 7)
    while at < utc(2026, 12, 23, 22):  # no holiday among them: minute by minute the answer of the frozen schedule
        old = schedule.no_entry(at, HOLD, shortened=True)
        assert code(at) == old, at
        at += 7 * MINUTE


# ---------------------------------------------------------------- weekend, daily break, clock change
def test_weekend_and_daily_break() -> None:
    friday, saturday, sunday = judged(utc(2026, 12, 18, 22)), judged(utc(2026, 12, 19, 12)), judged(utc(2026, 12, 20, 22, 59))
    assert {(s.state, s.reason, s.reopens_at) for s in (friday, saturday, sunday)} == {(ms.CLOSED, "weekend", utc(2026, 12, 20, 23))}
    pause = judged(utc(2026, 12, 15, 22, 30))
    assert (pause.state, pause.reason, pause.reopens_at, pause.entries_from) == (ms.SESSION_BREAK, "daily_break", utc(2026, 12, 15, 23), utc(2026, 12, 16))
    assert judged(utc(2026, 12, 15, 23)).reason == "reopen_guard" and judged(utc(2026, 12, 15, 23)).state == ms.OPEN


@pytest.mark.parametrize(("before", "after", "reopens"), [
    (utc(2027, 3, 12, 21, 59), utc(2027, 3, 12, 22), utc(2027, 3, 14, 22)),  # closes in winter time, reopens in summer time
    (utc(2026, 10, 30, 20, 59), utc(2026, 10, 30, 21), utc(2026, 11, 1, 23)),
])  # fmt: skip
def test_the_clock_change_moves_the_hours(before: datetime, after: datetime, reopens: datetime) -> None:
    assert judged(before).state == ms.OPEN and judged(after).state == ms.CLOSED
    assert judged(after).reopens_at == reopens and judged(reopens).state == ms.OPEN and judged(reopens - SECOND).state == ms.CLOSED


# ---------------------------------------------------------------- live evidence
NOW = utc(2026, 12, 31, 12)


@pytest.mark.parametrize(("facts", "state", "reason"), [
    ({"trade": TradeStatus(False, NOW)}, ms.CLOSED, "instrument_not_tradable"),
    ({"trade": None}, ms.UNKNOWN, "market_status_unknown"),
    ({"trade": TradeStatus(True, NOW - timedelta(seconds=181))}, ms.UNKNOWN, "market_status_unknown"),
    ({"trade": TradeStatus(True, NOW + timedelta(seconds=30))}, ms.UNKNOWN, "market_status_unknown"),
    ({"link": "silent"}, ms.UNKNOWN, "no_connection"),
    ({"quote_age": None}, ms.UNKNOWN, "no_quote"),
    ({"quote_age": -2.5}, ms.UNKNOWN, "clock_ahead"),
    ({"quote_age": 61.0}, ms.STALE_QUOTES, "quotes_old"),
    ({"quote_age": 301.0}, ms.STALE_QUOTES, "quotes_old"),  # a holiday with published ordinary hours: silence is a fault, no closure
    ({"settled": (100.0, 300.0)}, ms.STREAM_UNSETTLED, "stream_unsettled"),
    ({"settled": (None, 300.0)}, ms.STREAM_UNSETTLED, "stream_unsettled"),
    ({"sparse": True}, ms.STALE_QUOTES, "ticks_too_sparse"),
])  # fmt: skip
def test_what_is_not_known_to_be_open_is_not_called_open(facts: dict[str, Any], state: str, reason: str) -> None:
    found = judged(NOW, **facts)
    assert (found.state, found.reason) == (state, reason)


def test_silence_is_a_closure_only_on_a_holiday_without_published_hours() -> None:
    for at in (utc(2026, 12, 15, 12), utc(2026, 12, 24, 10), utc(2026, 12, 31, 9)):
        assert judged(at, quote_age=4000.0).state == ms.STALE_QUOTES and judged(at, quote_age=4000.0).reopens_at is None
    friday = judged(utc(2027, 3, 26, 12), quote_age=301.0)
    assert (friday.state, friday.reason, friday.basis, friday.reopens_at) == (ms.CLOSED, "holiday_no_quotes", "expected", utc(2027, 3, 28, 22))


@pytest.mark.parametrize("day", [date(2027, 3, 26), date(2028, 7, 3), date(2027, 11, 25)], ids=["Good Friday", "3 July", "Thanksgiving"])
def test_holidays_without_a_notice(day: date) -> None:
    """Live evidence decides, the window of possible early closes stays shut, and the close that is shown is no promise."""
    assert no_entry_date(day) and day not in ms.PUBLISHED
    morning, noon = ms._new_york(day, time(8)), ms._new_york(day, time(13))
    assert code(morning) is None and judged(morning).basis == "expected"
    assert code(noon) == "early_close_unknown" and code(ms._new_york(day, time(15))) is None
    assert judged(morning, quote_age=400.0).state == ms.CLOSED and judged(morning, sparse=True).state == ms.STALE_QUOTES


def test_a_sundays_holiday_is_expected_closed_on_monday() -> None:
    assert ms._expected_closed(date(2022, 12, 26)) and ms._expected_closed(date(2023, 1, 2))  # both closed by the broker's notice
    assert not ms._expected_closed(date(2024, 12, 26)) and not ms._expected_closed(date(2025, 1, 2))


def test_stray_ticks_do_not_open_a_closed_market() -> None:
    assert judged(utc(2026, 12, 25, 12), quote_age=0.1).state == ms.CLOSED
    assert judged(utc(2026, 12, 26, 12), quote_age=0.1).state == ms.CLOSED


def test_an_unsettled_stream_names_when_it_may_go_on() -> None:
    assert judged(NOW, settled=(100.0, 300.0)).entries_from == NOW + timedelta(seconds=200)
    early = utc(2026, 12, 30, 23, 10)
    assert judged(early, settled=(100.0, 300.0)).entries_from == utc(2026, 12, 31, 0)  # the guard ends later


def test_a_late_start_and_an_interruption_count_as_a_reopening() -> None:
    def minutes(*starts: datetime) -> tuple[Any, ...]:
        return tuple(bar(s, 1000) for s in starts)

    friday, sunday = utc(2026, 12, 18, 21, 59), utc(2026, 12, 20, 23)
    assert ms.resumed_at(minutes(friday, sunday, sunday + MINUTE), sunday + 5 * MINUTE) is None  # opened on time
    late = utc(2026, 12, 21, 0)  # quoted an hour after the scheduled opening
    assert ms.resumed_at(minutes(friday, late, late + MINUTE), late + 2 * MINUTE) == late
    assert code(late + 30 * MINUTE, m1=minutes(friday, late)) == "reopen_guard" and code(late + HOUR, m1=minutes(friday, late)) is None
    halted = minutes(utc(2026, 12, 15, 12), utc(2026, 12, 15, 12, 11))
    assert code(utc(2026, 12, 15, 12, 20), m1=halted) == "reopen_guard"
    assert code(utc(2026, 12, 15, 12, 20), m1=minutes(utc(2026, 12, 15, 12), utc(2026, 12, 15, 12, 10))) is None


# ---------------------------------------------------------------- the engine
VERSIONS = {"protocol-4": protocol.PROTOCOL_V4_SHA256, "protocol-5": protocol.PROTOCOL_V5_SHA256, "protocol-6": protocol.PROTOCOL_V6_SHA256,
            "protocol-7": protocol.PROTOCOL_V7_SHA256}  # fmt: skip
Start = Callable[..., TickRig]


@pytest.fixture
def start(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Start:
    def made(at: datetime, version: str = protocol.PROTOCOL_V6_SHA256, *, live: bool = False) -> TickRig:
        if not live:
            monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
            monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
        rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, version)
        rig.now = at
        rig.begin()
        return rig

    return made


def shown(rig: TickRig) -> dict[str, Any]:
    from maq_api.scalping import view

    with rig.ctx.database.session() as db:
        return view.view(db, rig.ctx, rig.now)["market"]  # type: ignore[no-any-return]


def refused(rig: TickRig, name: str = "x") -> str | None:
    rig.send(1000, 40, run=False)
    rig.offer(name, 1000.0)
    return rig.codes()[-1]


@pytest.mark.parametrize("version", VERSIONS.values(), ids=VERSIONS)
def test_a_holiday_with_an_open_market_is_traded(start: Start, version: str) -> None:
    rig = start(utc(2026, 12, 31, 12), version)
    assert rig.open().status == "open"
    assert last(rig).details["market"] == {"policy": "XAU-MARKET-STATUS/1", "holiday": True}
    assert shown(rig)["state"] == ms.OPEN and shown(rig)["terminal_id"] == EA_SCALPING


def test_the_policy_is_named_once_in_the_record_and_the_protocol_stays(start: Start) -> None:
    rig = start(utc(2026, 12, 31, 12))
    rig.send(1000, 2)
    rig.engine.marked = None  # type: ignore[attr-defined] # as after a restart
    rig.send(1000, 2)
    found = [e for e in rig.rows(ScalpEvent) if e.event == "market_policy"]
    assert len(found) == 1 and found[0].entity_id == rig.account().experiment_id
    assert found[0].details == ms.POLICY and found[0].code == ms.POLICY_SHA256[:48]
    assert ms.POLICY_SHA256 == "215528a42ed2aa31b3b9d3afb40387543f54739f8d84a28e1deb0ad6864bf5c1"


def test_a_holiday_with_a_closed_market_opens_nothing(start: Start) -> None:
    rig = start(utc(2027, 1, 1, 12))
    assert refused(rig) == "market_closed" and rig.statuses() == []
    assert (shown(rig)["state"], shown(rig)["reason"]) == (ms.CLOSED, "holiday_closed")


@pytest.mark.parametrize(("set_trade", "code_"), [
    (lambda at: TradeStatus(False, at), "instrument_not_tradable"), (lambda _: None, "market_status_unknown"),
    (lambda at: TradeStatus(True, at - timedelta(minutes=5)), "market_status_unknown")])  # fmt: skip
def test_the_terminals_own_word_is_needed(start: Start, set_trade: Any, code_: str) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.monitor.trade = set_trade(rig.now)
    assert refused(rig) == code_ and rig.statuses() == []


def test_the_two_terminals_are_judged_apart(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.primary.trade, rig.primary.fresh = TradeStatus(False, rig.now), False  # Intraday's terminal says no: no concern of Scalping
    assert rig.open().status == "open"
    rig.monitor.trade, rig.primary.trade = TradeStatus(False, rig.now), TradeStatus(True, rig.now + HOUR)
    assert refused(rig, "two") == "instrument_not_tradable"
    rig.primary.trade, rig.primary.fresh = TradeStatus(True, rig.now), True
    assert ms.of_monitor(rig.primary, PRIMARY, "XAUUSD", rig.now).state == ms.OPEN and shown(rig)["state"] == ms.CLOSED


def test_open_positions_are_kept_and_managed_while_entries_are_closed(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    p = rig.open()
    rig.monitor.trade = TradeStatus(False, rig.now)
    rig.send(1000, 5)
    assert last(rig).status == "open" and "instrument_not_tradable" in rig.engine.blockers
    assert (last(rig).stop_loss, last(rig).take_profit, last(rig).expires_at) == (p.stop_loss, p.take_profit, p.expires_at)
    rig.feed.disconnected("test")
    rig.now, rig.seconds = rig.now + 5 * SECOND, rig.seconds + 5
    rig.force()
    assert last(rig).status == "open"  # nothing is closed without a price
    rig.greet()
    rig.send(float(p.stop_loss) - 1, 0.5)
    assert last(rig).status == "closed" and last(rig).close_reason == "stop_loss"  # the stop works although no entry is allowed


def test_a_waiting_intent_does_not_survive_a_closure(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.send(1000, 40, run=False)
    rig.offer("x", 1000.0)
    assert rig.statuses() == ["reserved"]
    rig.monitor.trade = TradeStatus(False, rig.now)
    rig.send(1000, 0.5)
    assert (last(rig).status, last(rig).close_reason) == ("cancelled", "instrument_not_tradable")


def test_a_quote_from_the_future_and_a_lost_connection_open_nothing(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.send(1000, 40, late=-5, run=False)
    rig.offer("ahead", 1000.0)
    assert rig.statuses() == [] and shown(rig)["reason"] == "clock_ahead"
    rig.send(1000, 1)
    rig.feed.disconnected("test")
    rig.now, rig.seconds = rig.now + 2 * SECOND, rig.seconds + 2
    rig.force()
    assert "quote_unavailable" in rig.engine.blockers and (shown(rig)["state"], shown(rig)["reason"]) == (ms.UNKNOWN, "no_connection")


def test_old_quotes_open_nothing(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.now, rig.seconds = rig.now + 90 * SECOND, rig.seconds + 90
    rig.feed.heartbeat({"state": "live", "since_good_read_s": 0.05, "terminal_connected": True})
    rig.monitor.trade = TradeStatus(True, rig.now)
    rig.offer("old", 1000.0)
    assert rig.statuses() == [] and shown(rig)["state"] == ms.STALE_QUOTES


def test_the_engine_goes_on_by_itself_after_the_break(start: Start) -> None:
    """Break, reopening, the guard, a settled stream and enough ticks: then an entry, without anybody's action."""
    rig = start(utc(2026, 12, 30, 21, 50), live=True)
    assert shown(rig)["state"] == ms.STREAM_UNSETTLED
    rig.send(1000, 60)
    assert "close_guard" in rig.engine.blockers
    rig.send(1000, 11 * 60)
    assert rig.engine.blockers and "market_closed" in rig.engine.blockers and shown(rig)["state"] == ms.SESSION_BREAK
    assert shown(rig)["entries_from"] == utc(2026, 12, 31, 0).isoformat()
    rig.send(1000, 62 * 60)  # 23:03, the session dated 31 December
    assert "reopen_guard" in rig.engine.blockers and "market_closed" not in rig.engine.blockers
    rig.send(1000, 58 * 60)
    for _ in range(25):
        rig.send(1000, 1)
    assert rig.engine.blockers == () and shown(rig)["state"] == ms.OPEN and shown(rig)["reason"] is None
    rig.offer("again", 1000.0)
    assert rig.statuses() == ["reserved"]


def test_the_engine_goes_on_by_itself_after_a_closed_holiday(start: Start) -> None:
    rig = start(utc(2027, 1, 1, 12))
    assert refused(rig) == "market_closed"
    rig.send(1000, (utc(2027, 1, 3, 23, 5) - rig.now).total_seconds())  # Sunday evening: open again, within the first hour
    assert "reopen_guard" in rig.engine.blockers and "market_closed" not in rig.engine.blockers
    rig.send(1000, 56 * 60)
    rig.offer("again", 1000.0)
    assert rig.statuses() == ["reserved"]


def test_stray_ticks_on_a_closed_holiday_without_a_notice_open_nothing(start: Start) -> None:
    """Good Friday: no hours are known, the terminal still says FULL and sends a tick now and then."""
    rig = start(utc(2027, 3, 26, 12), live=True)
    for _ in range(40):
        rig.send(1000, 10)
    assert rig.feed.count_since(rig.now - MINUTE) < protocol.LIVE_V4["ticks_in_window_min"]
    rig.offer("stray", 1000.0)
    assert rig.statuses() == [] and (shown(rig)["state"], shown(rig)["reason"]) == (ms.STALE_QUOTES, "ticks_too_sparse")


def test_without_a_stream_the_state_is_unknown_and_not_the_polled_quotes(start: Start) -> None:
    rig = start(utc(2026, 12, 15, 12))
    rig.ctx.tick_feed = None
    assert (shown(rig)["state"], shown(rig)["reason"], shown(rig)["detail"]) == (ms.UNKNOWN, "no_connection", "no_feed")


def test_bars_that_arrive_during_the_pass_show_the_interruption(start: Start, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = start(utc(2026, 12, 15, 12, 30))
    engine: Any = rig.engine
    real, seen = engine._blockers, []

    def after_the_look(*args: Any) -> list[str]:
        found: list[str] = real(*args)
        closed = engine.bars.m1[-1]
        engine.bars = Bars((bar(closed.time - 30 * MINUTE, 1000), closed), engine.bars.m5, engine.bars.server)
        seen.append(found)
        return found

    rig.send(1000, 40, run=False)
    monkeypatch.setattr(engine, "_blockers", after_the_look)
    rig.offer("x", 1000.0)
    assert seen[0] == [] and rig.codes()[-1] == "reopen_guard" and rig.statuses() == []


def test_results_and_days_are_still_counted_as_before(start: Start) -> None:
    """The count of trading days belongs to the frozen protocol: a holiday's session is traded, never counted."""
    rig = start(utc(2026, 12, 31, 12))
    rig.open()
    with rig.ctx.database.session() as db:
        assert ledger.trading_days(db, rig.account().experiment_id, sessions=True) == 0
    assert not schedule.tradable_hour(utc(2026, 12, 31, 12), HOLD)
    assert len(rig.rows(ScalpPosition)) == 1


# ---------------------------------------------------------------- the monitor and the pages
async def test_the_monitor_reads_the_terminals_word_and_forgets_it_with_the_account(make_client: Callable[..., TestClient]) -> None:
    monitor = make_client(background_tasks=False).app.state.context.monitor  # type: ignore[attr-defined]
    asked: list[str] = []

    class Broker:
        allowed = True

        async def symbol_spec(self, symbol: str) -> Any:
            asked.append(symbol)
            return SimpleNamespace(trade_allowed=self.allowed)

    broker, at = Broker(), utc(2026, 12, 15, 12)
    monitor.snapshot.available_symbols = ["XAUUSD"]
    monitor.set_instruments(("EURUSD", "XAUUSD"))
    assert monitor.trade_status("XAUUSD") is None
    for seconds in (0, 2, 29):
        await monitor._read_trade_status(broker, at + timedelta(seconds=seconds))
    assert asked == ["XAUUSD"] and monitor.trade_status("XAUUSD") == TradeStatus(True, at)
    broker.allowed = False
    await monitor._read_trade_status(broker, at + timedelta(seconds=30))
    assert monitor.trade_status("XAUUSD").allowed is False
    monitor._invalidate()
    assert monitor.trade_status("XAUUSD") is None
    await monitor._read_trade_status(broker, at + timedelta(seconds=31))  # another account is asked at once
    assert monitor.trade_status("XAUUSD") == TradeStatus(False, at + timedelta(seconds=31))


async def test_a_failed_read_of_the_terminals_word_never_costs_a_price(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the whole poll: whatever the answer is, the quotes are read, and a failing read is not repeated at every poll."""
    clock = datetime.now(UTC).replace(microsecond=0)
    sim = SimulatedTerminal(now=clock)
    sim.add_symbol("XAUUSD", bid=1000.0, ask=1000.2, digits=2, point=0.01)
    monitor = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)), background_tasks=False).app.state.context.monitor  # type: ignore[attr-defined]
    monitor.set_instruments(("XAUUSD",))
    await monitor.poll_once(force=True)
    said = monitor.trade_status("XAUUSD")
    assert said is not None and said.allowed is True
    asked: list[str] = []

    async def broken(self: Any, symbol: str) -> Any:
        asked.append(symbol)
        raise ValueError("an answer nobody expected")

    monkeypatch.setattr(Mt5Broker, "symbol_spec", broken)
    monitor._trade_asked_at = None  # due again
    for bid in (1001.0, 1002.0, 1003.0):
        sim.symbols["XAUUSD"].update(bid=bid, ask=bid + 0.2)
        await monitor.poll_once(force=True)
        assert monitor.snapshot.quotes["XAUUSD"].bid == bid and monitor.snapshot.state.value in ("connected", "stale")
    assert asked == ["XAUUSD"] and monitor.trade_status("XAUUSD") == said  # the last word is kept and grows old


async def test_a_poll_without_a_confirmed_account_drops_the_word_and_the_next_one_asks_again(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
    sim.add_symbol("XAUUSD", bid=1000.0, ask=1000.2, digits=2, point=0.01)
    monitor = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)), background_tasks=False).app.state.context.monitor  # type: ignore[attr-defined]
    monitor.set_instruments(("XAUUSD",))
    real = monitor._read_identity

    async def unreadable(broker: Any) -> Any:
        raise RuntimeError("no answer")

    monkeypatch.setattr(monitor, "_read_identity", unreadable)
    await monitor.poll_once(force=True)
    assert monitor.trade_status("XAUUSD") is None
    monkeypatch.setattr(monitor, "_read_identity", real)
    await monitor.poll_once(force=True)
    assert monitor.trade_status("XAUUSD") is not None


def test_the_assistant_gets_the_state_without_the_text_of_a_connection_error(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    """The reason stays; a raw error may name a machine, a path or a login and reaches a hosted model."""
    from maq_api.assistant import reads
    from maq_api.scalping import view

    raw = "cannot connect to https://gateway.internal:8443/status as 73519884 (/run/secrets/token)"
    ctx = make_client(background_tasks=False).app.state.context  # type: ignore[attr-defined]
    ctx.monitor.snapshot.detail = raw
    state = judged(utc(2026, 12, 15, 12), link=raw)
    real = view.view
    monkeypatch.setattr(ms, "of_monitor", lambda *_: state)
    monkeypatch.setattr(view, "view", lambda *a: {**real(*a), "market": state.view()})
    with ctx.database.session() as db:
        primary = next(t for t in reads._terminals(db, ctx, datetime.now(UTC)) if t["terminal"] == PRIMARY)
    scalping = reads.scalping_status(SimpleNamespace(ctx=ctx), None)  # type: ignore[arg-type]
    for found in (primary["gold_market"], scalping["market"]):
        assert (found["state"], found["reason"], found["detail"]) == (ms.UNKNOWN, "no_connection", None)
    assert all(word not in str(primary) + str(scalping) for word in ("gateway.internal", "73519884", "/run/secrets"))


def test_the_market_page_answers_for_gold_only(client: TestClient) -> None:
    found = {q["instrument"]: q["market_status"] for q in client.get("/api/v1/market").json()["instruments"]}
    assert found["XAUUSD"]["terminal_id"] == PRIMARY and found["XAUUSD"]["state"] in ms.STATES
    assert all(v is None for k, v in found.items() if k != "XAUUSD")


def test_an_activation_is_bound_to_the_policy_it_replaces_a_clause_with(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V7_SHA256)
    monkeypatch.setattr(protocol, "gates", lambda *_, **__: [{"key": "k", "label": "l", "ok": True, "note": ""}])
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        made = control.activate(db, rig.ctx, actor=None, protocol_sha256=protocol.PROTOCOL_V7_SHA256, config_sha256=cfg.sha256(cfg.stored(db)),  # type: ignore[arg-type]
                                data_use_reference="synthetic", now=rig.now)  # fmt: skip
        assert made.eligibility["market_policy"] == ms.policy_mark() and made.protocol == protocol.offered(rig.ctx.settings).body
