"""AQ #32: the scalping risk boundary and the isolated virtual ledger (synthetic prices only)."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from maq_api.db.models import ScalpDay, ScalpEvent, ScalpPosition, SignalPaperTrade
from maq_api.db.session import Database
from maq_api.scalping import ledger
from maq_api.scalping.config import ScalpingConfig
from maq_api.scalping.risk import (
    Approved,
    Exposure,
    Limits,
    Portfolio,
    Refused,
    breaker_hit,
    decide,
)

from .scalping_support import (
    CONFIG,
    NOW,
    SPEC,
    VALUE,
    activate,
    attempt,
    candidate,
    fill_all,
    market,
    open_ladder,
)
from .test_migrations_roundtrip import postgres_guard, reset_postgres

POSTGRES = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


@pytest.fixture(params=["sqlite", "postgresql"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "postgresql":
        if not POSTGRES:
            pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
        reset_postgres(postgres_guard(POSTGRES))
    database = Database(POSTGRES if request.param == "postgresql" else f"sqlite:///{tmp_path / 'scalp.db'}")
    database.upgrade()
    with database.session() as db:
        activate(db)
    yield database
    database.dispose()


def portfolio(**change: object) -> Portfolio:
    base: dict[str, object] = {"balance": 10_000.0, "peak_balance": 10_000.0, "baseline": 10_000.0,
                               "breaker_tripped": False, "exposures": ()}  # fmt: skip
    return Portfolio(**{**base, **change})  # type: ignore[arg-type]


def ask(state: Portfolio, config: ScalpingConfig = CONFIG, limits: Limits | None = None, **kw: object) -> Approved | Refused:
    return decide(config, limits or Limits(), state, candidate("x", **kw), market(1000, NOW), SPEC, VALUE, NOW)  # type: ignore[arg-type]


# ---------------------------------------------------------------- configuration
@pytest.mark.parametrize("change", [
    {"risk_per_position": 1.01}, {"max_positions": 6}, {"max_aggregate_risk": 1.01}, {"daily_drawdown_limit": 1.01},
    {"max_holding_seconds": 43_201}, {"min_reward_risk": 0.99}, {"max_entries_per_minute": 61}, {"entry_cooldown_seconds": 0},
    {"daily_drawdown_limit": 0}, {"risk_per_position": -0.01}, {"max_aggregate_risk": 0.05, "risk_per_position": 0.06},
    {"commission_per_lot": 0}, {"slippage_per_side": 0}, {"max_quote_age_seconds": 6}, {"risk_per_position": float("nan")},
    {"martingale": True}, {"session_start_hour": 19, "session_end_hour": 8},
])  # fmt: skip
def test_no_configuration_can_exceed_the_hard_limits(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ScalpingConfig.model_validate(change)


def test_the_defaults_are_the_approved_profile() -> None:
    assert (CONFIG.risk_per_position, CONFIG.max_positions, CONFIG.max_aggregate_risk, CONFIG.daily_drawdown_limit,
            CONFIG.max_holding_seconds, CONFIG.min_reward_risk) == (0.0025, 5, 0.0125, 0.03, 900, 1.0)  # fmt: skip


# ---------------------------------------------------------------- sizing
def test_the_planned_loss_includes_the_costs_and_stays_inside_a_quarter_percent() -> None:
    result = ask(portfolio())
    assert isinstance(result, Approved)
    assert result.volume == pytest.approx(0.11)  # 25 / (210 + 7) = 0.115, rounded down
    assert result.risk_money == pytest.approx(0.11 * ((2.0 + 0.1) * VALUE + 7.0)) and result.risk_money <= 25


def test_a_floating_profit_never_raises_the_size_and_a_loss_lowers_it() -> None:
    other = Exposure("other", "BUY", 990.0, 20.0, 500.0)
    won = ask(portfolio(exposures=(other,)))
    lost = ask(portfolio(balance=8_000.0, baseline=8_000.0))
    assert isinstance(won, Approved) and won.risk_money <= 25
    assert isinstance(lost, Approved) and lost.risk_money <= 20


def test_the_aggregate_cap_shrinks_and_then_refuses() -> None:
    def state(risk: float) -> Portfolio:
        return portfolio(exposures=(Exposure("a", "BUY", 990.0, risk, 0.0),))

    part = ask(state(110.0))
    assert isinstance(part, Approved) and part.risk_money <= 15
    full = ask(state(125.0))
    assert isinstance(full, Refused) and full.code == "aggregate_risk_cap"


def test_the_day_never_takes_a_position_whose_stop_would_pass_the_limit() -> None:
    part = ask(portfolio(balance=9_712.0))  # 288 lost of 300
    assert isinstance(part, Approved) and part.risk_money <= 12
    assert ask(portfolio(balance=9_702.0)) == Refused("daily_risk_exhausted", {
        "eligible_equity": 9702.0, "budget_position": 24.25, "budget_aggregate": 121.28, "budget_daily": 2.0})  # fmt: skip


@pytest.mark.parametrize(("state", "code"), [
    ({"baseline": None}, "daily_baseline_missing"),
    ({"breaker_tripped": True}, "daily_loss_breaker"),
    ({"balance": 9_700.0}, "daily_loss_breaker"),
    ({"exposures": (Exposure("a", "BUY", 990.0, 25.0, -300.0),)}, "daily_loss_breaker"),  # unrealized alone
    ({"exposures": (Exposure("a", "SELL", 990.0, 25.0, 0.0),)}, "opposite_exposure"),
    ({"exposures": (Exposure("a", "BUY", 1000.3, 25.0, 1.0),)}, "same_price_entry"),
    ({"exposures": (Exposure("a", "BUY", 1005.0, 25.0, -30.0),)}, "averaging_down"),
    ({"entries": (NOW - timedelta(seconds=5),)}, "entry_cooldown"),
    ({"entries": (NOW - timedelta(seconds=50), NOW - timedelta(seconds=40))}, "entry_rate"),
    ({"strategy_losses": {"s-x": NOW - timedelta(seconds=60)}}, "strategy_loss_cooldown"),
    ({"exposures": tuple(Exposure(str(n), "BUY", 900.0, 1.0, 0.0) for n in range(5))}, "max_positions"),
])  # fmt: skip
def test_every_refusal_has_its_code(state: dict[str, object], code: str) -> None:
    result = ask(portfolio(**state))
    assert isinstance(result, Refused) and result.code == code


def test_stop_target_and_spread_rules() -> None:
    def code(**kw: object) -> str:
        result = ask(portfolio(), **kw)
        assert isinstance(result, Refused)
        return result.code

    assert code(stop=0.9) == "stop_too_tight"  # 5 x spread
    assert code(target=2.3) == "reward_risk_below_minimum"  # above 1 before costs, below 1 after them
    assert code(target=float("nan")) == "invalid_stop_or_target"
    wide = decide(CONFIG, Limits(), portfolio(), candidate("x"), market(1000, NOW, 0.5), SPEC, VALUE, NOW)
    assert isinstance(wide, Refused) and wide.code == "spread_too_wide"


def test_a_stricter_global_limit_wins() -> None:
    small = ask(portfolio(), limits=Limits(per_trade_risk=0.001))
    assert isinstance(small, Approved) and small.risk_money <= 10
    assert breaker_hit(CONFIG, Limits(daily_loss=0.01), portfolio(balance=9_900.0))
    stopped = ask(portfolio(balance=5_000.0, baseline=5_000.0), limits=Limits(max_drawdown=0.5))
    assert isinstance(stopped, Refused) and stopped.code == "max_drawdown"


# ---------------------------------------------------------------- the ledger (both databases)
def test_five_independent_positions_fit_and_the_sixth_is_refused(store: Database) -> None:
    with store.session() as db:
        price, now = open_ladder(db, 5)
        rows = ledger.active_positions(db)
        assert [p.status for p in rows] == ["open"] * 5 and {p.slot for p in rows} == {1, 2, 3, 4, 5}
        assert sum(p.risk_money for p in rows) <= 125 and max(p.risk_money for p in rows) <= 25
        assert attempt(db, candidate("sixth"), market(price, now), now) == "max_positions"
        assert db.scalar(select(func.count()).select_from(SignalPaperTrade)) == 0


def test_the_database_itself_refuses_a_sixth_slot_and_a_second_position_per_signal(store: Database) -> None:
    with store.session() as db:
        open_ladder(db, 2)
    for change in ("slot = 1", "slot = 6"):
        with pytest.raises(DBAPIError), store.session() as db:
            db.execute(text(f"UPDATE scalp_positions SET {change} WHERE slot = 2"))  # noqa: S608
    with pytest.raises(DBAPIError), store.session() as db:
        first = ledger.active_positions(db)[0]
        values = {c.name: getattr(first, c.name) for c in ScalpPosition.__table__.columns}
        db.add(ScalpPosition(**{**values, "id": "other", "slot": 5}))
        db.flush()


def test_a_replayed_signal_is_refused_also_after_it_closed(store: Database) -> None:
    with store.session() as db:
        assert attempt(db, candidate("one"), market(1000, NOW), NOW) == "reserved"
        assert attempt(db, candidate("one"), market(1000, NOW), NOW) == "duplicate_signal"
        ledger.cancel(db, ledger.active_positions(db)[0], "expired", NOW)
        later = NOW + timedelta(minutes=5)
        assert attempt(db, candidate("one"), market(1000, later), later) == "duplicate_signal"


def test_two_writers_never_share_the_last_slot_or_the_last_risk(store: Database) -> None:
    with store.session() as db:
        price, now = open_ladder(db, 4)
    ready, results = threading.Barrier(2), []

    def enter(name: str) -> None:
        with store.session() as db:
            ready.wait(timeout=10)
            results.append(attempt(db, candidate(name), market(price, now), now))

    threads = [threading.Thread(target=enter, args=(f"race-{n}",)) for n in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(results) == ["max_positions", "reserved"]
    with store.session() as db:
        assert len(ledger.active_positions(db)) == 5


def test_a_pending_reservation_holds_its_risk(store: Database) -> None:
    tight = ScalpingConfig(max_aggregate_risk=0.0025)
    with store.session() as db:
        assert attempt(db, candidate("a"), market(1000, NOW), NOW, tight) == "reserved"
        later = NOW + timedelta(seconds=40)
        assert attempt(db, candidate("b"), market(1002, later), later, tight) == "aggregate_risk_cap"
        ledger.cancel(db, ledger.active_positions(db)[0], "expired", later)
        assert attempt(db, candidate("c"), market(1002, later), later, tight) == "reserved"


def test_a_losing_open_position_trips_the_day_and_the_breaker_never_resets(store: Database) -> None:
    with store.session() as db:
        open_ladder(db, 5)
        crash = market(960, NOW + timedelta(minutes=5))
        row = ledger.lock(db)
        assert row is not None
        active = ledger.active_positions(db)
        state = ledger.portfolio(db, row, active, crash, CONFIG, crash.observed_at)
        assert state is not None and row.balance == 10_000 and breaker_hit(CONFIG, Limits(), state)
        assert ledger.trip_breaker(db, state, crash.observed_at) and not ledger.trip_breaker(db, state, crash.observed_at)
        assert attempt(db, candidate("after"), crash, crash.observed_at) == "daily_loss_breaker"
    for change in ("breaker_at = NULL", "baseline_equity = 99999", "breaker_equity = 1"):
        with pytest.raises(DBAPIError), store.session() as db:
            db.execute(text(f"UPDATE scalp_days SET {change}"))  # noqa: S608
    with store.session() as db:
        assert db.scalars(select(ScalpDay)).one().breaker_at is not None


def test_without_a_price_an_open_position_blocks_every_decision(store: Database) -> None:
    with store.session() as db:
        row = ledger.account(db)
        assert row is not None
        assert ledger.portfolio(db, row, [], None, CONFIG, NOW) is not None
        open_ladder(db, 1)
        assert ledger.portfolio(db, row, ledger.active_positions(db), None, CONFIG, NOW) is None


def test_the_protection_of_a_position_can_never_change(store: Database) -> None:
    with store.session() as db:
        open_ladder(db, 1)
    for change in ("stop_loss = stop_loss - 1", "take_profit = take_profit + 1", "volume = volume * 2", "risk_money = 1",
                   "stop_loss = NULL", "status = 'cancelled'", "expires_at = reserved_at"):  # fmt: skip
        with pytest.raises(DBAPIError), store.session() as db:
            db.execute(text(f"UPDATE scalp_positions SET {change}"))  # noqa: S608
    for table in ("scalp_positions", "scalp_events", "scalp_days", "scalp_account", "scalp_experiments"):
        with pytest.raises(DBAPIError), store.session() as db:
            db.execute(text(f"DELETE FROM {table}"))  # noqa: S608
    with pytest.raises(DBAPIError), store.session() as db:
        db.execute(text("UPDATE scalp_events SET code = 'x'"))


def test_a_contradicting_balance_is_never_accepted(store: Database) -> None:
    with store.session() as db:
        row = ledger.account(db)
        assert row is not None
        ledger.verify(db, row, [])
        row.balance = 10_500.0
        db.flush()
        with pytest.raises(ledger.LedgerError):
            ledger.verify(db, row, [])


# ---------------------------------------------------------------- fills and exits
def one_open(db: object, side: str = "BUY") -> ScalpPosition:
    assert attempt(db, candidate(f"p-{side}", side), market(1000, NOW), NOW) == "reserved"  # type: ignore[arg-type]
    at = NOW + timedelta(seconds=2)
    fill_all(db, market(1000, at), at)  # type: ignore[arg-type]
    return ledger.active_positions(db)[0]  # type: ignore[arg-type]


def see(db: object, p: ScalpPosition, bid: float, seconds: float) -> str | None:
    at = NOW + timedelta(seconds=seconds)
    row = ledger.lock(db)  # type: ignore[arg-type]
    assert row is not None
    return ledger.observe(db, row, p, market(bid, at), CONFIG, at)  # type: ignore[arg-type]


@pytest.mark.parametrize(("side", "sign"), [("BUY", 1), ("SELL", -1)])
def test_entries_and_exits_pay_every_modelled_cost(store: Database, side: str, sign: int) -> None:
    with store.session() as db:
        p = one_open(db, side)
        assert p.entry_price == pytest.approx(1000.3 if side == "BUY" else 999.9)
        assert sign * (p.entry_price - p.stop_loss) == pytest.approx(2.0)  # type: ignore[operator]
        for second in range(4, 20, 2):
            assert see(db, p, 1000, second) is None
        assert see(db, p, 1000 + sign * 50, 20) == "take_profit"  # far beyond the level: still the level
        assert p.exit_price == pytest.approx(p.take_profit - sign * 0.1)  # type: ignore[operator]
        assert p.net == pytest.approx((4.0 - 0.1) * p.money_per_price - 7 * p.volume)
        assert p.evidence == "reliable"
        row = ledger.account(db)
        assert row is not None and row.balance == pytest.approx(10_000 + (p.net or 0))
        ledger.verify(db, row, ledger.active_positions(db))


def test_a_stop_fills_at_the_observed_price_or_worse(store: Database) -> None:
    with store.session() as db:
        p = one_open(db)
        assert see(db, p, 997.0, 4) == "stop_loss"
        assert p.exit_price == pytest.approx(996.9) and -(p.net or 0) > p.risk_money
        assert p.evidence == "inconclusive"  # held for less than five polls


def test_beyond_the_target_after_an_unobserved_gap_records_neither_stop_nor_target(store: Database) -> None:
    with store.session() as db:
        p = one_open(db)
        assert see(db, p, 1010, 60) == "gap_unresolved"
        assert p.exit_price == pytest.approx((p.take_profit or 0) - 0.1) and p.evidence == "inconclusive"
        assert "beyond_the_target_after_a_gap" in (p.details or {})["notes"]
        assert (p.details or {})["exit_quote"]["bid"] == 1010  # the price that was really seen stays on record


def test_a_gap_taints_the_result_for_good_and_the_time_limit_closes(store: Database) -> None:
    with store.session() as db:
        p = one_open(db)
        assert see(db, p, 1000.5, 30) is None
        for second in range(32, 902, 8):
            assert see(db, p, 1000.5, second) is None
        assert see(db, p, 1000.5, 902) == "expired" and p.evidence == "inconclusive"


def test_every_step_is_recorded(store: Database) -> None:
    with store.session() as db:
        p = one_open(db)
        see(db, p, 990, 4)
        db.flush()
        steps = [e.event for e in db.scalars(select(ScalpEvent).where(ScalpEvent.entity_id == p.id).order_by(ScalpEvent.id))]
        assert steps == ["reserved", "opened", "closed"]
