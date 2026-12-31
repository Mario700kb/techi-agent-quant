"""AQ #33: the local scalping engine, its controls and its isolation from Intraday PAPER.

Synthetic bars and quotes, a simulated monitor, no provider and no broker."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import (
    AnalysisRun,
    BrokerAccount,
    ConfigAuditEvent,
    Fusion2Event,
    ScalpAccount,
    ScalpDay,
    ScalpEvent,
    ScalpExperiment,
    ScalpPosition,
    SignalPaperTrade,
    TerminalAccountBinding,
)
from maq_api.market_source import EA_SCALPING
from maq_api.permissions import Permission, permission_for
from maq_api.scalping import control, ledger, protocol, session, signals
from maq_api.scalping import engine as engine_module
from maq_api.scalping.config import ScalpingConfig, sha256
from maq_api.scalping.engine import Bars, Engine
from maq_api.services import signal_paper
from maq_api.services.ai_accounts import ConfigError
from maq_api.services.feed_meter import entity
from maq_api.services.freshness import Freshness
from tests.factories import research_signal

from .scalping_support import CONFIG, NOW, SOURCE, VALUE, activate, bind_terminal, candidate
from .test_fusion2_integration import Monitor, reauth


def bar(at: datetime, close: float, width: float = 1.0) -> Any:
    return SimpleNamespace(time=at, open=close, high=close + width / 2, low=close - width / 2, close=close, tick_volume=1.0)


def series(closes: list[float], minutes: int, end: datetime = NOW, width: float = 1.0) -> tuple[Any, ...]:
    """Completed bars; the last one closes at ``end``."""
    return tuple(bar(end - timedelta(minutes=minutes * (len(closes) - n)), c, width) for n, c in enumerate(closes))


UP = [1000 + 0.5 * n for n in range(80)]
FLAT = [1000.0] * 80


# ---------------------------------------------------------------- signals
def names(m1: tuple[Any, ...], m5: tuple[Any, ...]) -> list[tuple[str, str]]:
    return [(c.strategy, c.side) for c in signals.evaluate(m1, m5, 0.2, VALUE, CONFIG)]


def test_signals_need_their_own_setup_and_the_trend() -> None:
    up, down, flat = series(UP, 5), series([2000 - c for c in UP], 5), series(FLAT, 5)
    jump, drop = series([*FLAT[:79], 1001.0], 1), series([*FLAT[:79], 999.0], 1)
    both = ["breakout", "pullback"]  # one bar may complete two setups; they are always on the trend's side
    assert names(jump, up) == [(n, "BUY") for n in both] and names(jump, down) == [] and names(jump, flat) == []
    assert names(drop, down) == [(n, "SELL") for n in both] and names(drop, up) == []
    assert names(series(FLAT, 1), up) == []
    fall = [1000.0] * 60 + [1000 - 0.2 * n for n in range(1, 20)] + [999.5]
    assert names(series(fall, 1), flat) == [("reversion", "BUY")]
    assert names(jump[-30:], up) == [] and names(jump, up[-30:]) == []  # too few bars


def test_a_signal_is_deterministic_and_pays_its_costs() -> None:
    args = (series([*FLAT[:79], 1001.0], 1), series(UP, 5), 0.2, VALUE, CONFIG)
    one, two = signals.evaluate(*args), signals.evaluate(*args)
    assert one == two and len(one[0].signal_id) == 64
    assert one[0].signal_id != signals.signal_id("breakout", "SELL", one[0].bar_time)
    cost = 0.1 + 0.07
    assert (one[0].target_distance - cost) / (one[0].stop_distance + cost) == pytest.approx(1.2)


# ---------------------------------------------------------------- the engine
class Rig:
    """The app's own engine, driven with explicit quotes, bars and clock."""

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client, self.patch = client, monkeypatch
        self.ctx = client.app.state.context  # type: ignore[attr-defined]
        # the scalping terminal has its own feed; primary quotes another price on the same server, so a mix-up shows at once
        self.monitor, self.primary = Monitor(self.ctx.monitor), Monitor(self.ctx.monitor)
        for feed, login in ((self.monitor, "*****870"), (self.primary, "*****361")):
            feed.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked=login)
            feed.server_offset_hours = lambda: 2.0  # type: ignore[attr-defined]
        monkeypatch.setattr(self.ctx, "monitor", self.primary)
        monkeypatch.setitem(self.ctx.terminal_markets, EA_SCALPING, self.monitor)
        self.engine: Engine = self.ctx.scalping
        self.now = NOW
        self.found: list[Any] = []
        self.pass_seconds = 0.0  # how long a pass takes: never the real time, or a stalled test machine counts as an overload
        self._reads = 0
        monkeypatch.setattr(engine_module, "time", SimpleNamespace(perf_counter=self._measured, thread_time=lambda: 0.0))
        monkeypatch.setattr(signals, "evaluate", lambda *_, **__: self.found)

    def _measured(self) -> float:
        """The engine reads the clock at the start and at the end of a pass."""
        self._reads += 1
        return self.pass_seconds * self._reads

    def start(self, config: ScalpingConfig = CONFIG) -> None:
        with self.ctx.database.session() as db:
            bind_terminal(db)
            activate(db, config, self.now)
        self.tick(1000)

    def tick(self, bid: float, seconds: float = 2, spread: float = 0.2) -> None:
        self.now += timedelta(seconds=seconds)
        self.monitor.quote(bid, bid + spread, self.now)
        self.primary.quote(bid + 4000, bid + 4000.3, self.now)
        self.engine.last_tick = None  # the clock jumps here are not an overload
        self.engine.tick(self.now)

    def signal(self, name: str, bid: float, seconds: float = 40, side: str = "BUY", target: float = 4.0,
               **plan: float) -> None:  # fmt: skip
        """One signal on a bar that closed just before this pass."""
        closed = self.now + timedelta(seconds=seconds - 1)
        self.found = [candidate(name, side, target=target, **plan)]
        self.engine.bars = Bars((bar(closed - timedelta(minutes=1), bid),), (bar(closed - timedelta(minutes=5), bid),), "Synthetic-Demo")
        self.tick(bid, seconds)
        self.found = []

    def rows(self, model: Any) -> list[Any]:
        with self.ctx.database.session() as db:
            found = list(db.scalars(select(model)))
            db.expunge_all()
            return found

    def statuses(self) -> list[str]:
        return [p.status for p in sorted(self.rows(ScalpPosition), key=lambda p: p.reserved_at)]

    def codes(self) -> list[str | None]:
        return [e.code for e in self.rows(ScalpEvent) if e.kind == "decision"]

    def account(self) -> ScalpAccount:
        return self.rows(ScalpAccount)[0]

    def intraday(self, at: float = 1000.0) -> None:
        with self.ctx.database.session() as db:
            made = signal_paper.open_from_signal(
                db, self.ctx.recorder, self.monitor, run_id=None, request_id="r", instrument="XAUUSD",
                final_signal=research_signal(symbol="XAUUSD", action="BUY",
                                             risk={"stop_loss_pips": 1000, "take_profit_pips": 3000}),
                per_trade_risk=0.01, atr_value=5.0, now=self.now)  # fmt: skip
            assert not isinstance(made, str), made


@pytest.fixture
def rig(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)


def test_everything_is_off_by_default(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    for allowed in (False, True):
        rig = Rig(make_client(scalping_paper=allowed, background_tasks=False), monkeypatch)
        rig.signal("early", 1000)
        assert not rig.engine.running and rig.rows(ScalpAccount) == [] and rig.rows(ScalpEvent) == []
        body = rig.client.get("/api/v1/scalping").json()
        assert body["status"] == "off" and body["server_allowed"] is allowed and body["eligible"] is False
        assert body["account"]["balance"] is None  # unknown is not zero


def test_an_intent_fills_only_at_a_later_quote_and_closes_at_its_target(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    assert rig.statuses() == ["reserved"]
    rig.engine.tick(rig.now + timedelta(seconds=1))  # the same quote again
    assert rig.statuses() == ["reserved"]
    rig.tick(1000)
    assert rig.statuses() == ["open"]
    for _ in range(6):
        rig.tick(1000)
    rig.tick(1010)
    row = rig.rows(ScalpPosition)[0]
    assert (row.status, row.close_reason, row.evidence) == ("closed", "take_profit", "reliable")
    assert rig.account().balance == pytest.approx(10_000 + row.net)


def test_five_positions_run_at_once_and_the_sixth_signal_is_refused(rig: Rig) -> None:
    rig.start()
    price = 1000.0
    for n in range(5):
        rig.signal(f"s{n}", price, target=20)
        for _ in range(3):
            rig.tick(price)
        price += 1.2
    assert rig.statuses() == ["open"] * 5
    assert sum(p.risk_money for p in rig.rows(ScalpPosition)) <= 125
    rig.signal("s5", price)
    assert rig.codes()[-1] == "max_positions" and rig.statuses().count("open") == 5


def test_the_same_signal_or_price_never_opens_twice(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.engine.evaluated = None
    rig.signal("one", 1000)
    rig.signal("two", 1000)
    rig.signal("down", 998.9)
    assert rig.codes() == [None, "duplicate_signal", "same_price_entry", "averaging_down"]


def test_opposite_signals_of_one_bar_cancel_each_other(rig: Rig) -> None:
    rig.start()
    rig.found = [candidate("a", "BUY"), candidate("b", "SELL")]
    rig.engine.bars = Bars((bar(rig.now - timedelta(seconds=59), 1000),), (bar(rig.now - timedelta(minutes=5), 1000),), "Synthetic-Demo")
    rig.tick(1000)
    assert rig.codes() == ["conflicting_signals"] * 2 and rig.statuses() == []


def test_a_stale_quote_opens_and_closes_nothing(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.monitor.fresh = False
    rig.tick(900)
    assert rig.statuses() == ["open"] and "quote_unavailable" in rig.engine.blockers
    rig.signal("two", 1002)
    assert len(rig.rows(ScalpPosition)) == 1
    rig.monitor.fresh = True
    rig.tick(1010)  # beyond the target, but nobody saw the way there
    row = rig.rows(ScalpPosition)[0]
    assert (row.close_reason, row.evidence) == ("gap_unresolved", "inconclusive")
    assert row.exit_price == pytest.approx(row.take_profit - 0.1)  # the price seen, never better than the target


def test_an_old_quote_blocks_entries_but_still_protects(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.now += timedelta(seconds=4)
    rig.monitor.quote(1000, 1000.2, rig.now - timedelta(seconds=6))
    rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
    rig.engine.tick(rig.now)
    assert "quote_too_old" in rig.engine.blockers and rig.statuses() == ["open"]


def test_a_restart_drops_the_waiting_intent_and_keeps_protecting(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.signal("two", 1001.5)
    assert rig.statuses() == ["open", "reserved"]
    rig.ctx.scalping = rig.engine = Engine(rig.ctx)  # a new process
    rig.tick(1001.5, seconds=30)
    assert rig.statuses() == ["open", "cancelled"]
    rig.tick(990)
    first = min(rig.rows(ScalpPosition), key=lambda p: p.reserved_at)
    assert (first.close_reason, first.evidence) == ("stop_loss", "inconclusive")


def test_the_daily_breaker_closes_everything_and_holds_until_the_next_day(rig: Rig) -> None:
    rig.start()
    for n, price in enumerate((1000.0, 1001.5, 1003.0)):
        rig.signal(f"s{n}", price)
        for _ in range(3):
            rig.tick(price)
    rig.patch.setattr(ledger, "observe", lambda *_: None)  # as if no stop had been reached yet
    rig.tick(960)
    assert rig.statuses() == ["closed"] * 3
    assert {p.close_reason for p in rig.rows(ScalpPosition)} == {"daily_breaker"}
    day = rig.rows(ScalpDay)[0]
    assert day.breaker_at is not None and day.baseline_equity == 10_000
    rig.signal("later", 960)
    assert "daily_loss_breaker" in rig.engine.blockers and len(rig.rows(ScalpPosition)) == 3
    rig.now = NOW + timedelta(days=1)
    rig.signal("tomorrow", 960)
    assert rig.statuses()[-1] == "reserved" and len(rig.rows(ScalpDay)) == 2


def test_a_contradicting_ledger_halts_the_engine(rig: Rig) -> None:
    rig.start()
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        row.balance, row.peak_balance = 12_000, 12_000
    rig.signal("one", 1000)
    assert rig.account().status == "halted" and rig.rows(ScalpPosition) == []
    rig.signal("two", 1002)
    assert rig.rows(ScalpPosition) == []


def test_an_error_is_contained_blocks_entries_and_finally_halts(rig: Rig) -> None:
    rig.start()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "verify", lambda *_: 1 / 0)
        for _ in range(3):
            rig.tick(1000)
    rig.signal("one", 1000)
    assert rig.rows(ScalpPosition) == [] and "repeated_errors" in rig.engine.blockers
    rig.signal("two", 1000, seconds=360)
    assert rig.statuses() == ["reserved"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "verify", lambda *_: 1 / 0)
        for _ in range(10):
            rig.tick(1000)
    assert rig.account().status == "halted"


# ---------------------------------------------------------------- findings of the independent review (2026-12-19)
def test_a_fill_is_checked_against_the_open_positions_again(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000, target=20, stop=6, atr=4)
    rig.tick(1000)
    rig.signal("two", 1002.5, target=20, stop=6, atr=4)
    assert rig.statuses() == ["open", "reserved"]
    rig.tick(999.7)  # inside the tolerated move of the signal, yet below the open entry
    assert rig.statuses() == ["open", "cancelled"]
    assert max(rig.rows(ScalpPosition), key=lambda p: p.reserved_at).close_reason in ("same_price_entry", "averaging_down")


def test_a_loss_carried_over_midnight_trips_the_new_day(rig: Rig) -> None:
    rig.start()
    for n in range(3):
        rig.signal(f"s{n}", 1000 + 1.2 * n, target=20)
        rig.tick(1000 + 1.2 * n)
    rig.now = NOW + timedelta(days=1)
    rig.tick(960)
    assert rig.statuses() == ["closed"] * 3
    today = max(rig.rows(ScalpDay), key=lambda d: d.day)
    assert today.baseline_equity == 10_000 and today.breaker_at is not None
    rig.signal("next", 960)
    assert len(rig.rows(ScalpPosition)) == 3 and "daily_loss_breaker" in rig.engine.blockers


def test_reading_the_same_old_quote_again_is_no_observation(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    frozen = rig.now
    for _ in range(51):
        rig.now += timedelta(seconds=2)
        rig.monitor.quote(1000, 1000.2, frozen)
        rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
        rig.engine.tick(rig.now)
    assert "quote_unavailable" in rig.engine.blockers
    rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "no price to close at"})
    rig.engine.tick(rig.now)
    assert rig.statuses() == ["open"]  # never closed at a price that is two minutes old and already known
    rig.tick(1010)
    row = rig.rows(ScalpPosition)[0]
    assert (row.close_reason, row.evidence) == ("gap_unresolved", "inconclusive") and row.max_gap_seconds > 100


def late(rig: Rig, bid: float, delay: float = 11) -> None:
    """A new quote that reaches the engine ``delay`` seconds after its own time."""
    rig.now += timedelta(seconds=2)
    rig.monitor.quote(bid, bid + 0.2, rig.now - timedelta(seconds=delay))
    rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
    rig.engine.tick(rig.now)


@pytest.mark.parametrize(("bid", "seconds", "reason"), [(997, 0, "stop_loss"), (1000, 900, "expired"), (1010, 900, "expired"), (1010, 0, None)])
def test_quotes_that_always_arrive_late_still_protect_but_never_win(rig: Rig, bid: float, seconds: int, reason: str | None) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    for _ in range(7):
        late(rig, 1000)
    rig.now += timedelta(seconds=seconds)
    late(rig, bid)
    row = rig.rows(ScalpPosition)[0]
    assert row.close_reason == reason and "quote_unavailable" in rig.engine.blockers
    if reason is not None:
        assert row.evidence == "inconclusive" and "late_quote" in (row.details or {})["notes"]
        assert row.exit_price <= row.take_profit  # never better than the target, whatever the late quote says


def test_a_failing_part_never_makes_an_old_quote_new(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.patch.setattr(Engine, "limits", lambda _self: 1 / 0)
    rig.tick(1000)
    frozen = rig.now
    rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "no new quote"})
    for _ in range(3):
        rig.now += timedelta(seconds=15)
        rig.monitor.quote(1000, 1000.2, frozen)
        rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
        rig.engine.tick(rig.now)
    assert rig.statuses() == ["open"]
    late(rig, 1000)
    assert rig.statuses() == ["closed"]


def test_the_breaker_and_the_emergency_stop_work_on_late_quotes(rig: Rig) -> None:
    rig.start()
    for n in range(2):
        rig.signal(f"s{n}", 1000 + 1.2 * n, target=20)
        rig.tick(1000 + 1.2 * n)
    for _ in range(7):
        late(rig, 1001)
    assert rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "late quotes"}).status_code == 200
    late(rig, 1050)
    rows = rig.rows(ScalpPosition)
    assert {p.close_reason for p in rows} == {"emergency_stop"}
    assert all(p.exit_price == pytest.approx(p.take_profit - 0.1) for p in rows)  # 1050 is far beyond both targets


def test_a_quote_clock_ahead_hides_no_gap_and_opens_nothing(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    late(rig, 1000, delay=-30)
    frozen = rig.monitor.snapshot.quotes["XAUUSD"].quote_time
    for _ in range(20):
        rig.now += timedelta(seconds=2)
        rig.monitor.quote(1000, 1000.2, frozen)
        rig.monitor.snapshot.quotes["XAUUSD"].observed_at = rig.now
        rig.engine.tick(rig.now)
    assert "quote_clock_ahead" not in rig.engine.blockers  # time has passed it by now
    late(rig, 1010, delay=-30)
    row = rig.rows(ScalpPosition)[0]
    assert (row.close_reason, row.evidence) == ("gap_unresolved", "inconclusive")
    assert "quote_clock_ahead" in rig.engine.blockers


def test_one_failing_close_never_keeps_the_others_open_after_an_emergency_stop(rig: Rig) -> None:
    rig.start()
    for n in range(3):
        rig.signal(f"s{n}", 1000 + 1.2 * n, target=20)
        rig.tick(1000 + 1.2 * n)
    first = min(rig.rows(ScalpPosition), key=lambda p: p.reserved_at).id
    real = ledger.close

    def close(db: Any, row: Any, p: Any, *rest: Any) -> bool:
        done = real(db, row, p, *rest)
        return 1 / 0 if p.id == first else done  # type: ignore[return-value]  # after it was written

    rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "close", close)
        patch.setattr(Engine, "limits", lambda _self: 1 / 0)
        rig.tick(1002.4)
    assert sorted(rig.statuses()) == ["closed", "closed", "open"]
    rig.tick(1002.4)
    assert rig.statuses() == ["closed"] * 3
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        ledger.verify(db, row, [])


def test_a_halt_the_database_could_not_store_is_stored_later(rig: Rig) -> None:
    rig.start()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rig.ctx.database, "session", lambda: 1 / 0)
        for _ in range(11):
            rig.tick(1000)
    assert rig.account().status == "running"
    rig.tick(1000)
    assert rig.account().status == "halted" and rig.engine.pending_halt is None


def test_a_stop_between_protection_and_entry_opens_nothing(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    step = Engine._enter_step

    def stopped_in_between(engine: Engine, db: Any, now: datetime) -> tuple[bool, bool]:
        with rig.ctx.database.session() as other:
            control.stop(other, None, "operator test", emergency=True, now=now)
        return step(engine, db, now)

    rig.patch.setattr(Engine, "_enter_step", stopped_in_between)
    rig.tick(1000)
    assert rig.statuses() == ["cancelled"] and rig.account().status == "stopped"


def test_the_engine_refuses_entries_before_a_close_and_without_the_server_clock(rig: Rig) -> None:
    rig.now = datetime(2031, 7, 9, 19, 50, tzinfo=UTC)
    rig.monitor.server_offset_hours = lambda: 3.0  # type: ignore[attr-defined]
    rig.start()
    rig.signal("late", 1000)
    assert rig.engine.blockers == ("session_closing",)
    rig.now = datetime(2031, 7, 10, 10, tzinfo=UTC)
    rig.monitor.server_offset_hours = lambda: None  # type: ignore[attr-defined]
    rig.signal("blind", 1000)
    assert rig.engine.blockers == ("server_clock_unknown",) and rig.rows(ScalpPosition) == []


@pytest.mark.parametrize("left", [False, True])
def test_a_start_without_the_setting_protects_only_what_is_left(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, left: bool
) -> None:
    rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
    if left:
        rig.start()
    seen: list[int] = []
    monkeypatch.setattr(type(rig.ctx), "scalping_tick", lambda _self: seen.append(1))
    make_client(scalping_paper=False, background_tasks=True)
    deadline = time.monotonic() + (10 if left else 1)
    while time.monotonic() < deadline and not seen:
        time.sleep(0.05)
    assert bool(seen) is left


def test_a_failing_entry_never_undoes_an_exit(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.patch.setattr(Engine, "_signals", lambda *_: 1 / 0)
    rig.tick(997)
    row = rig.rows(ScalpPosition)[0]
    assert (row.status, row.close_reason) == ("closed", "stop_loss") and len(rig.engine.failures) == 1


def test_one_unreadable_position_never_keeps_another_from_its_stop(rig: Rig) -> None:
    rig.start()
    for n in range(2):
        rig.signal(f"s{n}", 1000 + 1.2 * n, target=20)
        rig.tick(1000 + 1.2 * n)
    first = min(rig.rows(ScalpPosition), key=lambda p: p.reserved_at).id
    real = ledger.observe

    def observe(db: Any, row: Any, p: Any, *rest: Any) -> Any:
        done = real(db, row, p, *rest)
        return 1 / 0 if p.id == first else done  # after its close was written

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "observe", observe)
        rig.tick(995)
    assert sorted(rig.statuses()) == ["closed", "open"]
    rig.tick(995)
    assert rig.statuses() == ["closed"] * 2 and rig.account().status == "running"


@pytest.mark.parametrize("emergency", [False, True])
def test_an_unusable_configuration_halts_but_still_protects(rig: Rig, emergency: bool) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)

    def refuse(*_: Any, **__: Any) -> Any:
        raise ValueError("a release narrowed a bound")

    rig.patch.setattr(ScalpingConfig, "model_validate", refuse)
    rig.tick(1000)
    assert rig.account().status == "halted" and rig.statuses() == ["open"]
    if emergency:
        assert rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"}).status_code == 200
    rig.tick(1000 if emergency else 900)
    assert rig.rows(ScalpPosition)[0].close_reason == ("emergency_stop" if emergency else "stop_loss")


def test_without_the_server_setting_positions_are_protected_and_nothing_resumes(rig: Rig) -> None:
    allowed = rig.ctx.settings
    assert not rig.engine.unfinished()
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.ctx.settings = replace(allowed, scalping_paper=False)
    assert rig.engine.unfinished()
    rig.signal("two", 1002)
    assert rig.account().status == "stopped" and rig.statuses() == ["open"]
    rig.tick(990)
    assert rig.statuses() == ["closed"] and not rig.engine.unfinished()
    rig.ctx.settings = allowed
    rig.signal("three", 1000)
    assert rig.account().status == "stopped" and rig.statuses() == ["closed"]


def test_the_observation_ends_after_sixty_completed_weekdays(rig: Rig) -> None:
    rig.start()

    def days(count: int) -> None:
        with rig.ctx.database.session() as db:
            for _ in range(count):
                day[0] += timedelta(days=1)
                while day[0].weekday() > 4:
                    db.add(ScalpDay(day=day[0].date().isoformat(), baseline_equity=10_000, created_at=NOW))  # Sunday evening
                    day[0] += timedelta(days=1)
                db.add(ScalpDay(day=day[0].date().isoformat(), baseline_equity=10_000, created_at=NOW))

    day = [NOW]
    days(58)  # with the first one: 59 completed
    rig.now = day[0] + timedelta(days=1)
    rig.tick(1000)
    rig.tick(1000)  # the day's own row exists now
    assert rig.account().status == "running"  # the 60th day has begun and is not over
    day[0] = rig.now
    days(1)
    rig.now = day[0] + timedelta(days=3)
    rig.tick(1000)
    assert rig.account().status == "stopped" and "60 trading days" in (rig.account().status_reason or "")


def test_no_entry_when_the_market_closes_within_the_holding_time() -> None:
    friday = datetime(2026, 7, 10, 19, 50, tzinfo=UTC)
    assert session.closes_within(friday, 900, 3) and not session.closes_within(friday - timedelta(hours=1), 900, 3)
    closed = ["2026-12-24", "2026-12-25", "2026-12-31", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
              "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-11-26"]  # fmt: skip
    assert all(session.no_entry_date(date.fromisoformat(d)) for d in closed)
    assert not any(session.no_entry_date(date(2026, 12, d)) for d in (21, 22, 23, 28, 29, 30))
    assert not session.entry_hour(datetime(2026, 12, 24, 10, tzinfo=UTC), 7, 20)


def test_an_intent_never_fills_on_another_broker_server(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.monitor.snapshot.identity = SimpleNamespace(server="Other-Demo", login_masked="*****870")
    rig.tick(1000)
    assert rig.rows(ScalpPosition)[0].close_reason == "quote_source_changed"


def test_outside_the_session_at_a_wide_spread_and_under_overload_nothing_opens(rig: Rig) -> None:
    rig.start()
    rig.engine.overload_until = rig.now + timedelta(minutes=5)
    rig.signal("busy", 1000)
    assert rig.engine.blockers == ("overload",)
    rig.engine.overload_until = None
    rig.found = [candidate("wide")]
    rig.engine.bars = Bars((bar(rig.now - timedelta(seconds=58), 1000),), (bar(rig.now - timedelta(minutes=5), 1000),), "Synthetic-Demo")
    rig.tick(1000, spread=0.5)
    assert rig.codes() == ["spread_too_wide"]
    rig.now = NOW.replace(hour=21)
    rig.signal("late", 1000)
    assert "outside_session" in rig.engine.blockers and rig.rows(ScalpPosition) == []


def test_a_slow_pass_pauses_the_entries_for_a_minute_and_nothing_else(rig: Rig) -> None:
    rig.start()
    rig.signal("before", 1000, target=20)
    rig.tick(1000)
    rig.pass_seconds = 2.0  # above the 1.5 s of SLOW_TICK_SECONDS
    rig.tick(1000)
    rig.pass_seconds = 0.0
    rig.signal("paused", 1002)
    assert rig.engine.blockers == ("overload",) and rig.statuses() == ["open"]
    rig.tick(990)  # its stop still works
    assert rig.statuses() == ["closed"] and rig.rows(ScalpPosition)[0].close_reason == "stop_loss"
    rig.signal("after", 990, seconds=70)
    assert rig.statuses()[-1] == "reserved"


# ---------------------------------------------------------------- isolation
def test_stops_touch_only_their_own_engine(rig: Rig) -> None:
    rig.start()
    rig.intraday()
    rig.signal("one", 1000)
    rig.tick(1000)
    answer = rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"})
    assert answer.status_code == 200 and rig.account().flatten_requested
    rig.tick(1000)
    assert [p.close_reason for p in rig.rows(ScalpPosition)] == ["emergency_stop"]
    assert (rig.account().status, rig.account().flatten_requested) == ("stopped", False)
    assert [t.status for t in rig.rows(SignalPaperTrade)] == ["open"]
    rig.signal("two", 1002)
    assert len(rig.rows(ScalpPosition)) == 1  # a stop is final for this activation


def test_a_normal_stop_lets_open_positions_run_to_their_exit(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    assert rig.client.post("/api/v1/scalping/stop", json={"reason": "operator test"}).status_code == 200
    rig.tick(1000)
    assert rig.statuses() == ["open"]
    rig.tick(990)
    assert rig.rows(ScalpPosition)[0].close_reason == "stop_loss"
    assert rig.client.post("/api/v1/scalping/stop", json={"reason": "again"}).status_code == 409


def test_the_gate_of_the_next_activation_says_why_a_position_is_left(rig: Rig) -> None:
    """2026-12-31: a running experiment that holds a position read "positions are still being closed". Nothing was closing."""

    def note() -> str | None:
        with rig.ctx.database.session() as db:
            gate = next(g for g in protocol.gates(db, rig.ctx, rig.now) if g["key"] == "settled")
            return None if gate["ok"] else gate["note"]

    rig.start()
    assert note() is None
    rig.signal("one", 1000)
    rig.tick(1000)
    assert note() == "the running experiment holds a position or a waiting entry: stop it first, an open position then runs to its own exit"
    assert rig.client.post("/api/v1/scalping/stop", json={"reason": "operator test"}).status_code == 200
    assert note() == "a position of the stopped run is still open until its stop, target or time limit"
    assert rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "operator test"}).status_code == 200
    assert note() == "positions are still being closed"
    rig.tick(1000)
    assert rig.statuses() == ["closed"] and note() is None


def test_the_next_configuration_never_reaches_the_running_experiment_or_its_positions(rig: Rig) -> None:
    """Operator 2026-12-21: the configuration of the next activation is saved while the experiment runs. The experiment
    keeps its own: its open position keeps its plan, and a second position still opens although the saved
    configuration allows only one."""
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    (first,) = rig.rows(ScalpPosition)
    plan = (first.stop_loss, first.take_profit, first.expires_at, first.volume, first.status)
    exp = rig.rows(ScalpExperiment)[0]
    saved = rig.client.put("/api/v1/scalping/config", json={**reauth(rig.client), "base_version": 0,
                                                             "values": {"max_positions": 1, "max_holding_seconds": 60}})  # fmt: skip
    assert saved.status_code == 200, saved.text
    rig.signal("two", 1001.5)
    rig.tick(1001.5)
    assert rig.statuses() == ["open", "open"]  # the experiment's own limit (5), not the saved one (1)
    again = rig.rows(ScalpPosition)[0]
    assert (again.stop_loss, again.take_profit, again.expires_at, again.volume, again.status) == plan
    assert rig.rows(ScalpExperiment)[0].config_sha256 == exp.config_sha256 == sha256(CONFIG)


def test_an_experiment_belongs_to_the_version_in_force_at_its_activation(rig: Rig) -> None:
    """A rollback (or the same values saved again) makes a new version with the same content: it never inherits the
    experiments of the earlier one."""
    from maq_api.scalping import config as cfg

    url = "/api/v1/scalping/config"

    def save(values: dict[str, Any], base: int) -> dict[str, Any]:
        found = rig.client.put(url, json={**reauth(rig.client), "values": values, "base_version": base})
        assert found.status_code == 200, found.text
        return dict(found.json())

    first = save({"max_positions": 4}, 0)
    time.sleep(0.01)
    activated = datetime.now(UTC)
    time.sleep(0.01)
    save({"max_positions": 3}, 1)
    again = save({"max_positions": 4}, 2)
    assert again["sha256"] == first["sha256"]
    with rig.ctx.database.session() as db:
        shown = {h["version"]: h["experiments"] for h in cfg.history(db, [("exp-a", activated, first["sha256"])])}
    assert shown == {3: [], 2: [], 1: ["exp-a"]}


@pytest.mark.parametrize("flatten", [False, True])
def test_the_global_kill_switch_wins(rig: Rig, flatten: bool) -> None:
    from maq_api.services import engine_guard

    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.signal("two", 1001.5)
    rig.patch.setattr(engine_guard, "halted", lambda _: SimpleNamespace(flatten=flatten))
    rig.tick(1001.5)
    assert rig.statuses() == (["closed", "cancelled"] if flatten else ["open", "cancelled"])


def test_intraday_paper_is_identical_with_and_without_scalping(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both ledgers run on the same quotes, in two separate runs: the Intraday result is the same."""
    seen = []
    for run, scalping in enumerate((False, True)):
        rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
        rig.now = NOW + timedelta(days=run)
        if scalping:
            rig.start()
        else:
            rig.tick(1000)
        rig.intraday()
        for bid in (1000, 1001, 999, 1005, 1012, 1031, 1040):
            if scalping:
                rig.signal(f"s{bid}", bid)
            else:
                rig.tick(bid, 40)
            with rig.ctx.database.session() as db:
                signal_paper.evaluate(db, rig.ctx.recorder, rig.monitor, now=rig.now)
        trade = max(rig.rows(SignalPaperTrade), key=lambda t: t.opened_at)
        with rig.ctx.database.session() as db:
            state = signal_paper.risk_state(db, now=rig.now)
        seen.append((trade.volume, trade.entry_price, trade.stop_loss, trade.exit_price, trade.close_reason, trade.profit,
                     state["open_positions"], state["trades_today"], state["pnl_today"]))  # fmt: skip
        if scalping:
            assert rig.rows(ScalpPosition)
    assert seen[0] == seen[1] and seen[0][4] == "take_profit"


def test_the_package_holds_no_broker_provider_or_foreign_ledger() -> None:
    import maq_api.scalping as package

    text = "\n".join(p.read_text() for p in Path(package.__file__).parent.glob("*.py"))
    for forbidden in ("maq_brokers", "maq_engine", "api_agents", "._broker", "order_send", "OrderRequest", "httpx",
                      "SignalPaperTrade", "ShadowPosition", "AiTradePlan", "analysis_schedule", "set_paid_switch"):  # fmt: skip
        assert forbidden not in text, forbidden


def test_five_positions_cause_no_ai_call_and_touch_no_s0_record(rig: Rig) -> None:
    rig.start()
    for n, price in enumerate((1000.0, 1001.5, 1003.0, 1004.5, 1006.0)):
        rig.signal(f"s{n}", price)
        rig.tick(price)
    assert len(rig.rows(ScalpPosition)) == 5
    assert rig.rows(AnalysisRun) == [] and rig.rows(Fusion2Event) == []


# ---------------------------------------------------------------- bars
def test_bars_are_read_only_while_running_and_once_per_closed_bar(rig: Rig) -> None:
    from maq_api.services.scalping_bars import BarReader

    calls: list[str] = []

    class Broker:
        async def bars(self, symbol: str, timeframe: Any, count: int) -> list[Any]:
            calls.append(timeframe.value)
            if getattr(Broker, "switch", False):
                rig.monitor.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked="*****111")
            minutes = {"M1": 1, "M5": 5}[timeframe.value]
            floor = rig.now.replace(second=0, microsecond=0)
            floor -= timedelta(minutes=floor.minute % minutes)
            return [bar(floor - timedelta(minutes=minutes * n), 1000) for n in range(3, -1, -1)]

    rig.monitor._broker = Broker()  # type: ignore[attr-defined]
    rig.monitor.snapshot.account.kind = SimpleNamespace(value="demo")
    rig.monitor.snapshot.quotes["XAUUSD"] = SimpleNamespace(bid=1, ask=1, broker_symbol="XAUUSD", quote_time=NOW, observed_at=NOW)
    reader = BarReader(rig.ctx)
    assert not asyncio.run(reader.tick(rig.now)) and calls == []
    rig.engine.running = True
    for _ in range(60):  # one minute, one pass a second
        rig.now += timedelta(seconds=1)
        asyncio.run(reader.tick(rig.now))
    assert calls == ["M1", "M5", "M1"]
    assert rig.engine.bars is not None and rig.engine.bars.m1[-1].time == NOW  # the forming bar is never used
    identity = rig.monitor.snapshot.identity
    rig.monitor.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked="*****999")
    rig.now += timedelta(seconds=5)
    assert asyncio.run(reader.tick(rig.now)) and calls[-2:] == ["M1", "M5"]  # bars of the other account are never kept
    Broker.switch = True  # type: ignore[attr-defined]
    rig.now += timedelta(minutes=1)
    assert not asyncio.run(reader.tick(rig.now))  # another login of the same server while the bars were read
    Broker.switch = False  # type: ignore[attr-defined]
    rig.engine.terminal = "primary"
    with rig.ctx.database.session() as db:
        rig.engine.follow(db, None)
    assert rig.engine.terminal == EA_SCALPING and rig.engine.bars is None  # nor those of another terminal
    rig.monitor.snapshot.identity = identity
    rig.monitor.snapshot.account.kind = SimpleNamespace(value="real")
    rig.now += timedelta(minutes=5)
    assert not asyncio.run(reader.tick(rig.now))


# ---------------------------------------------------------------- activation
HOUR = {"polls": 1800, "unavailable": 0, "gaps_over_10s": 0, "poll_interval_s": {"n": 1800, "p95": 2.1},
        "distinct_quote_interval_s": {"n": 1500, "p95": 3.0}, "quote_age_s": {"n": 1800, "p95": 2.0},
        "spread_bps_by_session": {"europe": {"n": 900, "p95": 1.0}}}  # fmt: skip


def recorded(now: datetime) -> dict[datetime, dict[str, Any]]:
    """Every trading-session hour of the last days, all of them good."""
    last = now.replace(minute=0, second=0, microsecond=0)
    hours = [last - timedelta(hours=n) for n in range(1, 7 * 24)]
    return {h: HOUR for h in hours if session.entry_hour(h, 7, 20)}


def test_the_coverage_gate_measures_the_hours_the_engine_trades_in() -> None:
    now = NOW + timedelta(minutes=5)

    full = recorded(now)
    every = frozenset(h.date() for h in full)

    def ok(hours: dict[datetime, dict[str, Any]], days: frozenset[date] | None = every) -> bool:
        return bool(protocol.judge_coverage(hours, now, lambda h: session.entry_hour(h, 7, 20), days)["ok"])

    assert ok(full) and not ok({}) and not ok(full, None) and not ok(full, frozenset()) and ok(full, every - {min(every)}) and not ok(full, every - {now.date()}) and not ok(full, frozenset({now.date()}))
    assert not ok({**full, max(full): {**HOUR, "polls": 1100}})  # restarted in the middle of the newest hour
    assert not ok({h.replace(hour=3): v for h, v in full.items()})  # Asia only
    assert not ok({h: {**v, "polls": 2} for h, v in full.items()})
    assert not ok(dict(sorted(full.items())[-19:]))
    assert not ok({**full, max(full): {**HOUR, "quote_age_s": {"p95": 60}}})  # the newest hour is bad
    assert not ok({h: v for h, v in full.items() if h != max(full)})  # ... or missing
    assert not ok({h: v for n, (h, v) in enumerate(sorted(full.items())) if n % 5 != 1})  # an outage every few hours
    for change in ({"quote_age_s": {"p95": 9}}, {"quote_age_s": {}}, {"gaps_over_10s": 200}, {"unavailable": 900},
                   {"distinct_quote_interval_s": {"n": 1500, "p95": 30}}, {"spread_bps_by_session": {"europe": {"p95": 9}}},
                   {"spread_bps_by_session": {}}):  # fmt: skip
        assert not ok({h: {**v, **change} for h, v in full.items()}), change


def eligible(rig: Rig) -> None:
    now = datetime.now(UTC)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        for hour, details in recorded(now).items():
            db.add(Fusion2Event(entity_kind="measurement", entity_id=entity(EA_SCALPING, hour), seq=1, event="feed_hour", at=hour + timedelta(hours=1),
                                details={**details, "source": SOURCE}))  # fmt: skip


@pytest.mark.parametrize(("event", "change", "declared", "covered"), [
    ("feed_hour", {}, "raw_spread", True),
    ("s0_hour", {}, "raw_spread", False),  # S0 measures primary: however good, it opens nothing here
    ("feed_hour", {"account_login_masked": "*****361"}, "raw_spread", False),
    ("feed_hour", {"broker_server": "Other-Demo"}, "raw_spread", False),
    ("feed_hour", {"account_type": "standard"}, "raw_spread", False),
    ("feed_hour", None, "raw_spread", False),  # an hour that named no source
    ("feed_hour", {}, None, False),  # the account type was never declared
])  # fmt: skip
def test_only_hours_of_this_terminals_own_account_count(
    rig: Rig, event: str, change: dict[str, str] | None, declared: str | None, covered: bool
) -> None:
    now = datetime.now(UTC)
    rig.monitor.quote(1000, 1000.2, now)
    with rig.ctx.database.session() as db:
        bind_terminal(db, declared)
        for hour, details in recorded(now).items():
            name = entity(EA_SCALPING, hour) if event == "feed_hour" else f"s0:{hour:%Y%m%dT%H}"
            db.add(Fusion2Event(entity_kind="measurement", entity_id=name, seq=1, event=event, at=hour + timedelta(hours=1),
                                details={**details, "source": None if change is None else {**SOURCE, **change}}))  # fmt: skip
    with rig.ctx.database.session() as db:
        assert bool(protocol.coverage(db, rig.ctx, CONFIG, now)["ok"]) is covered


def test_a_second_first_activation_is_refused_cleanly(rig: Rig) -> None:
    rig.start()
    rig.patch.setattr(ledger, "lock", lambda _db: None)  # as the slower of two requests sees it
    with rig.ctx.database.session() as db, pytest.raises(ConfigError) as refused:
        control.activate(db, rig.ctx, actor="x", protocol_sha256="", config_sha256="", data_use_reference="synthetic")
    assert refused.value.status == 409


def approval(rig: Rig, **change: Any) -> dict[str, Any]:
    return {**reauth(rig.client), "protocol_sha256": protocol.PROTOCOL_SHA256, "config_sha256": sha256(CONFIG),
            "data_use_reference": "synthetic approval", "data_use_confirmed": True, "virtual_only_confirmed": True, **change}  # fmt: skip


def test_activation_needs_every_gate_the_exact_hashes_and_a_fresh_password(rig: Rig) -> None:
    url = "/api/v1/scalping/activate"
    rig.monitor.quote(1000, 1000.2, datetime.now(UTC))
    assert rig.client.post(url, json=approval(rig)).json()["error"] == "gates_open"
    assert rig.rows(ScalpAccount) == []  # a refused activation leaves nothing behind
    eligible(rig)
    assert rig.client.post(url, json=approval(rig, protocol_sha256="0" * 64)).json()["error"] == "protocol_changed"
    assert rig.client.post(url, json=approval(rig, config_sha256="0" * 64)).json()["error"] == "config_changed"
    body = approval(rig)
    del body["password"]
    assert rig.client.post(url, json=body).status_code == 422
    assert rig.client.post(url, json=approval(rig, password="wrong password")).status_code in (401, 403)
    assert rig.client.post(url, json=approval(rig, data_use_confirmed=False)).status_code == 422
    assert rig.rows(ScalpAccount) == []
    assert rig.client.post(url, json=approval(rig)).status_code == 201
    assert rig.client.post(url, json=approval(rig)).json()["error"] == "already_running"
    made = rig.rows(ScalpExperiment)[0]
    assert made.protocol_sha256 == protocol.PROTOCOL_SHA256 and all(g["ok"] for g in made.eligibility["gates"])
    assert made.eligibility["source"] == SOURCE  # what it is bound to from now on
    assert "market_policy" not in made.eligibility  # OD-66 replaces a clause of protocols 4 to 7 only
    assert "scalping.activated" in [e.action for e in rig.rows(ConfigAuditEvent)]
    # operator 2026-12-21: the next configuration may be prepared while the experiment runs; the experiment keeps its own
    kept = (made.config, made.config_sha256)
    saved = rig.client.put("/api/v1/scalping/config", json={**reauth(rig.client), "values": {"max_positions": 3},
                                                             "base_version": 0})  # fmt: skip
    assert saved.status_code == 200, saved.text
    again = rig.rows(ScalpExperiment)[0]
    assert (again.config, again.config_sha256) == kept and len(rig.rows(ScalpExperiment)) == 1
    seen = rig.client.get("/api/v1/scalping").json()
    assert seen["status"] == "running" and seen["experiment"]["config_sha256"] == made.config_sha256
    assert seen["config"]["active"] == {"experiment": made.id, "values": made.config, "sha256": made.config_sha256}
    assert seen["config"]["values"]["max_positions"] == 3 and seen["config"]["sha256"] == saved.json()["sha256"]
    newest = seen["config"]["history"][0]
    assert newest["status"] == "active" and newest["changes"] == [{"field": "max_positions", "old": 5, "new": 3}]
    assert "next activation" in (newest["note"] or "") and newest["experiments"] == []
    assert len(seen["config"]["history"]) == 1  # the experiment runs with the approved defaults (no saved version before)


def test_the_configuration_is_versioned_bounded_and_needs_reauthentication(rig: Rig) -> None:
    url = "/api/v1/scalping/config"
    body = {"values": {"max_positions": 3}, "base_version": 0}
    assert rig.client.put(url, json={**body, **reauth(rig.client), "values": {"risk_per_position": 0.01}}).status_code == 422
    saved = rig.client.put(url, json={**body, **reauth(rig.client)})
    assert saved.status_code == 200 and saved.json()["sha256"] == sha256(ScalpingConfig(max_positions=3))
    shown = rig.client.get("/api/v1/scalping").json()["config"]
    assert shown["values"]["max_positions"] == 3 and shown["bounds"]["max_positions"]["max"] == 5


def test_a_release_with_another_protocol_stops_the_entries(rig: Rig) -> None:
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256="0" * 64)
    rig.signal("one", 1000)
    assert rig.account().status == "stopped" and "another protocol" in (rig.account().status_reason or "")
    assert rig.rows(ScalpPosition) == []


def test_routes_are_classified_and_closed_to_strangers(make_client: Callable[..., TestClient]) -> None:
    client = make_client(authenticated=False)
    assert client.get("/api/v1/scalping").status_code == 401
    for path, permission in (("activate", Permission.START_EXPERIMENT), ("stop", Permission.EMERGENCY_STOP),
                             ("emergency-stop", Permission.EMERGENCY_STOP)):  # fmt: skip
        assert client.post(f"/api/v1/scalping/{path}", json={"reason": "test"}).status_code in (401, 403)
        assert permission_for("POST", f"/api/v1/scalping/{path}") == permission


def test_the_panel_shows_the_running_account(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    with rig.ctx.database.session() as db:
        from maq_api.scalping.view import view

        body = view(db, rig.ctx, rig.now)
        assert db.scalar(select(func.count()).select_from(ScalpPosition)) == 1
    assert body["status"] == "running" and body["risk"]["positions"] == 1 and body["risk"]["max_positions"] == 5
    assert body["today"]["opened"] == 1 and body["active"][0]["net"] < 0
    assert body["account"]["equity"] == pytest.approx(10_000 + body["active"][0]["net"], abs=0.02)
    assert body["risk"]["day_limit"] == 300 and body["quote"]["freshness"] == Freshness.FRESH.value


# ---------------------------------------------------------------- one terminal per engine (OD-47)
def test_positions_are_priced_by_their_own_terminal_only(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    (position,) = rig.rows(ScalpPosition)
    assert position.status == "open" and position.entry_price == pytest.approx(1000.3)
    assert position.details["source"] == {k: v for k, v in SOURCE.items() if k != "account_type"}
    assert position.details["signal"] and rig.ctx.monitor.snapshot.quotes["XAUUSD"].bid == 5000  # primary was never used


def test_without_its_terminal_nothing_opens_closes_or_falls_back(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.patch.delitem(rig.ctx.terminal_markets, EA_SCALPING)
    for _ in range(3):
        rig.tick(900)  # far beyond the stop, but only primary could say so
    assert rig.statuses() == ["open"] and rig.engine.blockers[0] == "source_unavailable"
    rig.patch.setitem(rig.ctx.terminal_markets, EA_SCALPING, rig.monitor)
    rig.tick(900)
    (position,) = rig.rows(ScalpPosition)
    assert position.close_reason == "stop_loss" and position.evidence == "inconclusive"


def test_a_running_first_protocol_keeps_primary_until_it_ends(rig: Rig) -> None:
    """The release with version 2 neither stops a version 1 experiment nor moves it to the other terminal."""
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
    rig.tick(1000)
    assert rig.engine.terminal == "primary" and rig.account().status == "running"
    rig.signal("one", 1000)
    rig.tick(1000)
    (position,) = rig.rows(ScalpPosition)
    assert position.entry_price == pytest.approx(5000.4) and position.details["source"]["terminal_id"] == "primary"
    fresh = Engine(rig.ctx)  # a restart
    rig.now += timedelta(seconds=2)
    rig.primary.quote(5000, 5000.3, rig.now)
    fresh.tick(rig.now)
    assert fresh.terminal == "primary" and rig.account().status == "running" and rig.statuses() == ["open"]
    with rig.ctx.database.session() as db:
        control.stop(db, None, "synthetic", emergency=False)
    rig.tick(900)  # primary at 4900: its stop, seen on its own terminal
    assert rig.statuses() == ["closed"]
    rig.tick(1000)
    assert rig.engine.terminal == EA_SCALPING  # only now the panel shows the terminal of the next activation


def test_a_waiting_intent_of_the_first_protocol_never_fills_on_another_account(rig: Rig) -> None:
    """Protocol 1 recorded no source at its activation; the intent itself names the account it was decided on."""
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
    rig.tick(1000)
    rig.signal("one", 1000)
    rig.primary.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked="*****999")
    rig.tick(1000)
    assert rig.rows(ScalpPosition)[0].close_reason == "quote_source_changed" and rig.account().status == "running"


def test_an_unknown_protocol_still_ends_the_experiment(rig: Rig) -> None:
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256="0" * 64)
    rig.tick(1000)
    assert rig.account().status == "stopped" and "another protocol" in (rig.account().status_reason or "")


def test_another_account_on_the_same_server_makes_a_position_inconclusive(rig: Rig) -> None:
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.monitor.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked="*****999")
    for _ in range(8):
        rig.tick(1000)
    rig.tick(1010)
    (position,) = rig.rows(ScalpPosition)
    assert position.status == "closed" and position.evidence == "inconclusive" and "quote_source_changed" in position.details["notes"]


def other_account(rig: Rig, kind: str | None) -> None:
    """The terminal logged in to another account of the same server, bound and declared by the operator."""
    with rig.ctx.database.session() as db:
        for row in db.scalars(select(TerminalAccountBinding).where(TerminalAccountBinding.unbound_at.is_(None))):
            row.unbound_at = rig.now
        account = BrokerAccount(label="other", server="Synthetic-Demo", login="99990999", account_kind="demo", account_type=kind)
        db.add(account)
        db.flush()
        db.add(TerminalAccountBinding(terminal_id=EA_SCALPING, account_id=account.id, bound_at=rig.now, reason="synthetic"))
    rig.monitor.snapshot.identity = SimpleNamespace(server="Synthetic-Demo", login_masked="*****999")


@pytest.mark.parametrize("kind", ["standard", "raw_spread", None])
def test_an_experiment_never_moves_to_another_account(rig: Rig, kind: str | None) -> None:
    rig.start()
    rig.signal("waiting", 1000)
    assert rig.statuses() == ["reserved"]
    back = rig.monitor.snapshot.identity
    other_account(rig, kind)
    rig.tick(1000)
    assert rig.rows(ScalpPosition)[0].close_reason == "quote_source_changed" and "quote_source_changed" in rig.engine.blockers
    rig.signal("next", 1000)
    assert rig.codes() == [None] and len(rig.rows(ScalpPosition)) == 1  # nothing was even judged
    rig.monitor.snapshot.identity = back  # the account of the activation again, but another one is bound
    rig.signal("again", 1000)
    assert len(rig.rows(ScalpPosition)) == 1 and rig.account().status == "running"


def test_a_changed_declaration_or_an_unrecorded_source_opens_nothing(rig: Rig) -> None:
    rig.start()
    with rig.ctx.database.session() as db:
        bind_terminal(db).account_type = "standard"
    rig.signal("one", 1000)
    assert "quote_source_changed" in rig.engine.blockers and rig.rows(ScalpPosition) == []
    with rig.ctx.database.session() as db:
        bind_terminal(db).account_type = "raw_spread"
    rig.signal("two", 1000)
    assert rig.statuses() == ["reserved"]
    rig.patch.setattr(ledger, "experiment", lambda *_: SimpleNamespace(protocol_sha256=protocol.PROTOCOL_SHA256, eligibility={}))
    with rig.ctx.database.session() as db:
        assert rig.engine._source_changed(db, rig.account())


def test_after_a_restart_the_pages_read_the_terminal_of_the_running_experiment(rig: Rig) -> None:
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
    rig.tick(1000)
    rig.signal("one", 1000)
    rig.tick(1000)
    fresh = Engine(rig.ctx)  # before its first pass
    rig.patch.setattr(rig.ctx, "scalping", fresh)
    from maq_api.scalping.view import view
    from maq_api.services import trade_views

    with rig.ctx.database.session() as db:
        panel, chart = view(db, rig.ctx, rig.now), trade_views.view(db, rig.ctx, "scalping", rig.now)
    assert panel["quote"]["source"]["terminal_id"] == chart["source"]["terminal_id"] == "primary"
    assert panel["active"][0]["net"] == chart["positions"][0]["net"] and -100 < panel["active"][0]["net"] < 0  # 4,000 apart otherwise
    assert fresh.terminal == EA_SCALPING  # a page changes nothing in the engine


def test_specification_and_margin_come_from_the_experiments_own_terminal(rig: Rig) -> None:
    rig.start()
    rig.primary.snapshot.specs = {}  # primary knows nothing: any use of it refuses the entry
    rig.primary.snapshot.account = None
    rig.signal("one", 1000)
    assert rig.statuses() == ["reserved"]
    rig.tick(1000)
    rig.monitor.snapshot.specs = {}
    rig.signal("two", 1010)
    assert rig.codes()[-1] == "tick_value_unavailable"


def test_the_source_gate_needs_raw_spread_and_a_current_quote(rig: Rig) -> None:
    def ok(at: datetime) -> bool:
        with rig.ctx.database.session() as db:
            return bool(next(g for g in protocol.gates(db, rig.ctx, at) if g["key"] == "source")["ok"])

    now = datetime.now(UTC)
    rig.monitor.quote(1000, 1000.2, now)
    assert not ok(now)  # nothing is bound
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    assert ok(now)
    for state in (Freshness.STALE, Freshness.UNAVAILABLE):
        rig.patch.setattr(rig.monitor, "verdict", lambda *_, state=state, **__: SimpleNamespace(state=state, current=False, age_seconds=999.0, reason=""))
        assert not ok(now)


def test_the_standard_account_type_never_passes_the_source_gate(rig: Rig) -> None:
    now = datetime.now(UTC)
    rig.monitor.quote(1000, 1000.2, now)
    with rig.ctx.database.session() as db:
        bind_terminal(db, "standard")
        gate = next(g for g in protocol.gates(db, rig.ctx, now) if g["key"] == "source")
    assert not gate["ok"] and "Raw Spread" in gate["note"]


def test_results_of_two_experiments_and_of_two_evidence_classes_are_never_added(rig: Rig) -> None:
    from maq_api.services import trade_views

    def trade(name: str, polls: int) -> None:
        rig.signal(name, 1000)
        rig.tick(1000)
        for _ in range(polls):
            rig.tick(1000)
        rig.tick(1010)

    rig.start()
    trade("first", 6)
    with rig.ctx.database.session() as db:
        control.stop(db, None, "synthetic", emergency=False)
        before = ledger.account(db).balance  # type: ignore[union-attr]
        rig.now += timedelta(minutes=5)
        second = activate(db, CONFIG, rig.now).experiment_id
    trade("second", 6)
    rig.now += timedelta(minutes=5)
    trade("short", 0)  # too short to be evidence
    with rig.ctx.database.session() as db:
        body = trade_views.view(db, rig.ctx, "scalping", rig.now)
    account, rows = body["account"], {p["id"]: p for p in body["positions"]}
    own = [p for p in rows.values() if p["experiment_id"] == second]
    assert len(rows) == 3 and len(own) == 2 and account["experiment_id"] == second and account["closed"] == 2
    assert account["realized"] is None and {r["evidence"]: r["closed"] for r in account["results"]} == {"reliable": 1, "inconclusive": 1}
    assert account["balance"] == pytest.approx(before + sum(r["net"] for r in account["results"]), abs=0.02)
    assert account["drawdown"]["max"] == 0  # two gains; the first experiment's start is not part of this curve


def test_the_first_protocol_can_no_longer_be_activated(rig: Rig) -> None:
    rig.monitor.quote(1000, 1000.2, datetime.now(UTC))
    eligible(rig)
    answer = rig.client.post("/api/v1/scalping/activate", json=approval(rig, protocol_sha256=protocol.PROTOCOL_V1_SHA256))
    assert answer.json()["error"] == "protocol_changed" and rig.rows(ScalpAccount) == []
