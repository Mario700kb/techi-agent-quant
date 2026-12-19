"""The virtual scalping ledger: the only code that writes the ``scalp_*`` tables.

Concurrency: every writer first moves ``scalp_account.version`` (``lock``). That UPDATE takes the row lock on PostgreSQL and
the write lock on SQLite, so the reads after it see every earlier commit and a decision and its reservation are one step.
The database repeats the hard rules (five slots, one position per signal, protection that never changes).

Fills are conservative: entries pay the spread and the modelled slippage, a take profit never fills better than its level, a
stop fills at the observed price or worse, and every exit pays the modelled slippage.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from maq_api.db.models import ScalpAccount, ScalpDay, ScalpEvent, ScalpExperiment, ScalpPosition
from maq_api.scalping.config import INITIAL_BALANCE, INSTRUMENT, MAX_SLOTS, ScalpingConfig
from maq_api.scalping.risk import Approved, Candidate, Exposure, Market, Portfolio

ACCOUNT: Final = "xauusd-paper"
MONEY_EPS: Final = 0.005
MAX_GAP_SECONDS: Final = 10.0  # between two different quotes: what happened in between is unknown
MIN_RELIABLE_HOLD_SECONDS: Final = 10.0  # below five polls the simulated sequence is not evidence
GAP_UNRESOLVED: Final = "gap_unresolved"
ADMINISTRATIVE: Final = frozenset({"daily_breaker", "emergency_stop", "kill_switch"})


class LedgerError(RuntimeError):
    """The stored state contradicts itself: the engine must halt, never repair or guess."""


def event(db: Session, at: datetime, kind: str, name: str, *, entity: str | None = None, code: str | None = None,
          details: dict[str, Any] | None = None) -> None:  # fmt: skip
    db.add(ScalpEvent(at=at, kind=kind, event=name, entity_id=entity, code=code, details=details))


# ---------------------------------------------------------------- account
def account(db: Session) -> ScalpAccount | None:
    return db.get(ScalpAccount, ACCOUNT, populate_existing=True)


def lock(db: Session) -> ScalpAccount | None:
    """Serialise with every other writer; call it before reading anything the decision depends on."""
    moved = db.execute(update(ScalpAccount).where(ScalpAccount.key == ACCOUNT)
                       .values(version=ScalpAccount.version + 1).execution_options(synchronize_session=False))  # fmt: skip
    return account(db) if moved.rowcount == 1 else None  # type: ignore[attr-defined]


def create_account(db: Session, now: datetime) -> ScalpAccount:
    row = ScalpAccount(key=ACCOUNT, version=1, status="off", status_at=now, flatten_requested=False,
                       initial_balance=INITIAL_BALANCE, balance=INITIAL_BALANCE, peak_balance=INITIAL_BALANCE,
                       created_at=now)  # fmt: skip
    db.add(row)
    db.flush()
    return row


def set_status(db: Session, row: ScalpAccount, status: str, reason: str, now: datetime, *, flatten: bool | None = None,
               actor: str | None = None) -> None:  # fmt: skip
    before = row.status
    row.status, row.status_reason, row.status_at = status, reason[:255], now
    if flatten is not None:
        row.flatten_requested = flatten
    db.flush()
    event(db, now, "account", status, code=before, details={"reason": reason[:255], "actor": actor,
                                                            "flatten": row.flatten_requested})  # fmt: skip


def experiment(db: Session, row: ScalpAccount) -> ScalpExperiment | None:
    return db.get(ScalpExperiment, row.experiment_id) if row.experiment_id else None


def active_positions(db: Session) -> list[ScalpPosition]:
    return list(db.scalars(select(ScalpPosition).where(ScalpPosition.status.in_(("reserved", "open")))
                           .order_by(ScalpPosition.reserved_at, ScalpPosition.id)
                           .execution_options(populate_existing=True)))  # fmt: skip


def verify(db: Session, row: ScalpAccount, active: list[ScalpPosition]) -> None:
    """The balance is the initial one plus every closed result, and the active rows are complete and inside the limits."""
    realized = float(db.scalar(select(func.coalesce(func.sum(ScalpPosition.net), 0.0))
                               .where(ScalpPosition.status == "closed")) or 0.0)  # fmt: skip
    if row.initial_balance != INITIAL_BALANCE or abs(row.initial_balance + realized - row.balance) > MONEY_EPS:
        raise LedgerError("the balance does not match the closed positions")
    if row.peak_balance < row.balance - unproven_gain(db) - MONEY_EPS:
        raise LedgerError("the peak balance is below the balance")
    if len(active) > MAX_SLOTS or len({p.slot for p in active}) != len(active):
        raise LedgerError("more active positions than slots")
    for p in active:
        if p.status == "open" and None in (p.entry_price, p.stop_loss, p.take_profit, p.expires_at, p.last_observed_at):
            raise LedgerError("an open position is incomplete")


# ---------------------------------------------------------------- valuation
def gross_at(p: ScalpPosition, price: float) -> float:
    sign = 1.0 if p.side == "BUY" else -1.0
    return sign * (price - float(p.entry_price or 0.0)) * p.money_per_price


def commission(p: ScalpPosition, config: ScalpingConfig) -> float:
    return config.commission_per_lot * p.volume


def exit_fill(side: str, price: float, config: ScalpingConfig) -> float:
    return price - config.slippage_per_side if side == "BUY" else price + config.slippage_per_side


def closing_level(p: ScalpPosition, market: Market) -> float:
    """The price a close or a valuation is booked at: the observed one, never better than the target."""
    price = market.exit_side(p.side)
    if p.take_profit is None:
        return price
    return min(price, p.take_profit) if p.side == "BUY" else max(price, p.take_profit)


def net_at(p: ScalpPosition, market: Market, config: ScalpingConfig) -> float:
    """What closing now would leave, all modelled costs paid."""
    return gross_at(p, exit_fill(p.side, closing_level(p, market), config)) - commission(p, config)


def unseen_gap(p: ScalpPosition, market: Market) -> bool:
    """Whether nobody knows what happened between this position's last quote and this one. A clock that jumped back hides how long
    it was, and a gap that only a late quote has answered is still open."""
    step = (market.quote_time - _aware(p.last_observed_at or market.quote_time)).total_seconds()
    return step > MAX_GAP_SECONDS or step < 0 or bool((p.details or {}).get("gap_open"))


def held_seconds(p: ScalpPosition, now: datetime) -> float:
    return (now - _aware(p.opened_at or now)).total_seconds()


def exposures(active: Sequence[ScalpPosition], market: Market | None, config: ScalpingConfig, now: datetime) -> tuple[Exposure, ...]:
    out = []
    for p in active:
        pending = p.status == "reserved"
        reference = (p.signal_ask if p.side == "BUY" else p.signal_bid) if pending else float(p.entry_price or 0.0)
        value = 0.0 if pending or market is None else net_at(p, market, config)
        if not pending and market is not None and (
            unseen_gap(p, market) or position_notes(p) or held_seconds(p, now) < MIN_RELIABLE_HOLD_SECONDS):  # fmt: skip
            value = min(value, 0.0)  # closed now it has no reliable evidence: no equity, not even for the day's baseline
        out.append(Exposure(p.strategy, p.side, reference, p.risk_money, value))  # type: ignore[arg-type]
    return tuple(out)


def unproven_gain(db: Session) -> float:
    """Closed gains without reliable evidence. They stay on the booked balance, but never make a position larger, the day's loss
    smaller or the peak higher. A loss always counts, whatever its evidence."""
    return float(db.scalar(select(func.coalesce(func.sum(ScalpPosition.net), 0.0)).where(
        ScalpPosition.status == "closed", ScalpPosition.net > 0, ScalpPosition.evidence.is_distinct_from("reliable"))) or 0.0)  # fmt: skip


def portfolio(db: Session, row: ScalpAccount, active: list[ScalpPosition], market: Market | None,
              config: ScalpingConfig, now: datetime) -> Portfolio | None:  # fmt: skip
    """The state a decision is made on. None while an open position cannot be valued: no price, no decision."""
    if market is None and any(p.status == "open" for p in active):
        return None
    held = exposures(active, market, config, now)
    day = db.get(ScalpDay, day_key(now), populate_existing=True)
    recent = list(db.scalars(select(ScalpPosition.reserved_at).where(
        ScalpPosition.reserved_at > now - timedelta(hours=1))))  # fmt: skip
    losses = db.execute(select(ScalpPosition.strategy, func.max(ScalpPosition.closed_at)).where(
        ScalpPosition.closed_at > now - timedelta(hours=1), ScalpPosition.net < 0)
        .group_by(ScalpPosition.strategy)).all()  # fmt: skip
    unproven = unproven_gain(db)
    return Portfolio(balance=row.balance - unproven, unproven_gain=unproven, peak_balance=row.peak_balance,
                     baseline=day.baseline_equity if day else None,
                     breaker_tripped=bool(day and day.breaker_at), exposures=held, entries=tuple(recent),
                     strategy_losses={s: _aware(t) for s, t in losses if t is not None})  # fmt: skip


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# ---------------------------------------------------------------- the day
def day_key(now: datetime) -> str:
    return now.astimezone(UTC).date().isoformat()


def ensure_day(db: Session, state: Portfolio, now: datetime) -> Portfolio:
    """Freeze the day's start equity once, BEFORE the first exit of the day: the higher of balance and equity, so the loss of a
    position carried over midnight belongs to this day."""
    if state.baseline is not None:
        return state
    baseline = max(state.balance, state.equity)
    db.add(ScalpDay(day=day_key(now), baseline_equity=baseline, created_at=now))
    db.flush()
    event(db, now, "day", "baseline", entity=day_key(now), details={"equity": round(baseline, 2)})
    return Portfolio(**{**state.__dict__, "baseline": baseline})


def breaker_tripped(db: Session, now: datetime) -> bool:
    day = db.get(ScalpDay, day_key(now), populate_existing=True)
    return bool(day and day.breaker_at)


def trip_breaker(db: Session, state: Portfolio, now: datetime) -> bool:
    done = db.execute(update(ScalpDay).where(ScalpDay.day == day_key(now), ScalpDay.breaker_at.is_(None))
                      .values(breaker_at=now, breaker_equity=state.equity)
                      .execution_options(synchronize_session=False))  # fmt: skip
    if done.rowcount != 1:  # type: ignore[attr-defined]
        return False
    event(db, now, "day", "breaker_tripped", entity=day_key(now),
          details={"baseline": round(state.baseline or 0.0, 2), "equity": round(state.equity, 2)})  # fmt: skip
    return True


# ---------------------------------------------------------------- one position
def known_signal(db: Session, signal_id: str) -> bool:
    return db.scalar(select(ScalpPosition.id).where(ScalpPosition.signal_id == signal_id)) is not None


def reserve(db: Session, row: ScalpAccount, active: list[ScalpPosition], candidate: Candidate, approved: Approved,
            market: Market, margin: float, config: ScalpingConfig, now: datetime,
            facts: Mapping[str, Any] | None = None) -> ScalpPosition:  # fmt: skip
    """Hold the slot and the risk for one intent. It can only fill at a LATER quote."""
    used = {p.slot for p in active}
    slot = next(s for s in range(1, MAX_SLOTS + 1) if s not in used)
    assert row.experiment_id is not None
    position = ScalpPosition(
        experiment_id=row.experiment_id, signal_id=candidate.signal_id, strategy=candidate.strategy,
        instrument=INSTRUMENT, side=candidate.side, status="reserved", slot=slot, volume=approved.volume,
        stop_distance=candidate.stop_distance, target_distance=candidate.target_distance,
        risk_money=approved.risk_money, reward_risk=approved.reward_risk, money_per_price=approved.money_per_price,
        margin=margin, signal_bid=market.bid, signal_ask=market.ask, signal_quote_time=market.quote_time,
        reserved_at=now, reserve_expires_at=now + timedelta(seconds=config.intent_validity_seconds),
        max_gap_seconds=0.0, observations=0,
        details={"signal": {**candidate.facts, "bar_time": candidate.bar_time.isoformat(), "atr_m1": candidate.atr},
                 "risk": approved.facts, **dict(facts or {})},
    )  # fmt: skip
    db.add(position)
    db.flush()
    event(db, now, "position", "reserved", entity=position.id,
          details={"strategy": candidate.strategy, "side": candidate.side, "slot": slot,
                   "volume": approved.volume, "risk": round(approved.risk_money, 2)})  # fmt: skip
    return position


def _move(db: Session, p: ScalpPosition, before: str, **values: Any) -> bool:
    """Compare-and-set on the status this caller read."""
    done = db.execute(update(ScalpPosition).where(ScalpPosition.id == p.id, ScalpPosition.status == before)
                      .values(**values).execution_options(synchronize_session=False))  # fmt: skip
    db.refresh(p)
    return bool(done.rowcount == 1)  # type: ignore[attr-defined]


def cancel(db: Session, p: ScalpPosition, reason: str, now: datetime) -> bool:
    """Release the slot and the risk of an intent that never filled."""
    if not _move(db, p, "reserved", status="cancelled", closed_at=now, close_reason=reason):
        return False
    event(db, now, "position", "cancelled", entity=p.id, code=reason)
    return True


def fill(db: Session, p: ScalpPosition, market: Market, config: ScalpingConfig, now: datetime,
         server: str | None = None) -> bool:  # fmt: skip
    """The virtual fill at the first later executable quote: the ask plus slippage for a BUY, the bid minus it for a SELL."""
    entry = market.entry_fill(p.side, config.slippage_per_side)
    sign = 1.0 if p.side == "BUY" else -1.0
    if not _move(db, p, "reserved", status="open", entry_bid=market.bid, entry_ask=market.ask,
                 entry_quote_time=market.quote_time,
                 entry_quote_age=max((now - market.quote_time).total_seconds(), 0.0), entry_price=entry,
                 stop_loss=entry - sign * p.stop_distance, take_profit=entry + sign * p.target_distance, opened_at=now,
                 expires_at=now + timedelta(seconds=config.max_holding_seconds), last_bid=market.bid,
                 last_ask=market.ask, last_observed_at=market.quote_time, observations=1,
                 best_price=market.exit_side(p.side), worst_price=market.exit_side(p.side),
                 details={**(p.details or {}), "broker_server": server}):  # fmt: skip
        return False
    event(db, now, "position", "opened", entity=p.id, details={"latency_s": round((now - p.reserved_at).total_seconds(), 1)})
    return True


def close(db: Session, row: ScalpAccount, p: ScalpPosition, level: float, reason: str, market: Market,
          config: ScalpingConfig, now: datetime, notes: list[str]) -> bool:  # fmt: skip
    """Close once at ``level`` minus the modelled slippage and book the result on the virtual balance."""
    price = exit_fill(p.side, level, config)
    gross, paid = gross_at(p, price), commission(p, config)
    net = gross - paid
    held = held_seconds(p, now)
    if held < MIN_RELIABLE_HOLD_SECONDS:
        notes = [*notes, "held_shorter_than_five_polls"]
    evidence = "administrative" if reason in ADMINISTRATIVE else "inconclusive" if notes else "reliable"
    size = p.money_per_price
    costs = {"commission": round(paid, 4), "slippage": round(2 * config.slippage_per_side * size, 4),
             "spread": round(((p.entry_ask or 0.0) - (p.entry_bid or 0.0)) * size, 4)}  # fmt: skip
    done = _move(db, p, "open", status="closed", exit_price=price, closed_at=now, close_reason=reason, gross=gross,
                 commission=paid, net=net, evidence=evidence, last_bid=market.bid, last_ask=market.ask,
                 last_observed_at=market.quote_time,
                 details={**(p.details or {}), "held_seconds": round(held, 1), "notes": notes, "modelled_costs": costs,
                          "exit_quote": {"bid": market.bid, "ask": market.ask,
                                         "quote_time": market.quote_time.isoformat()},
                          "realized_r": round(net / p.risk_money, 4)})  # fmt: skip
    if not done:
        return False
    row.balance += net
    row.peak_balance = max(row.peak_balance, row.balance - unproven_gain(db))
    db.flush()
    event(db, now, "position", "closed", entity=p.id, code=reason,
          details={"net": round(net, 2), "evidence": evidence, "risk_released": round(p.risk_money, 2)})  # fmt: skip
    return True


def position_notes(p: ScalpPosition) -> list[str]:
    """Why this position's result is no evidence, as far as it is known now."""
    notes = list((p.details or {}).get("taints") or [])
    return [*notes, "unobserved_gap"] if p.max_gap_seconds > MAX_GAP_SECONDS else notes


def same_source(db: Session, p: ScalpPosition, server: str | None, source: Mapping[str, Any] | None = None) -> None:
    """A position priced by another broker server, terminal or account than its entry is no evidence any more."""
    facts = p.details or {}
    entry = facts.get("source")  # positions of v03.26.x name only the server
    if facts.get("broker_server") != server or (entry is not None and source is not None and entry != dict(source)):
        taint(db, p, "quote_source_changed")


def taint(db: Session, p: ScalpPosition, note: str) -> None:
    """Whatever happens later, this position's result is inconclusive."""
    facts = p.details or {}
    taints = list(facts.get("taints") or [])
    if note not in taints:
        p.details = {**facts, "taints": [*taints, note]}
        db.flush()


def trading_days(db: Session, experiment_id: str, before: str | None = None) -> int:
    """Weekdays since the activation on which the engine saw a usable quote (a day's row needs one); ``before`` a day."""
    started = db.scalar(select(ScalpExperiment.activated_at).where(ScalpExperiment.id == experiment_id))
    if started is None:
        return 0
    days = db.scalars(select(ScalpDay.day).where(ScalpDay.day >= day_key(_aware(started))))
    return sum(date.fromisoformat(d).weekday() < 5 for d in days if before is None or d < before)


def observe(db: Session, row: ScalpAccount, p: ScalpPosition, market: Market, config: ScalpingConfig,
            now: datetime) -> str | None:  # fmt: skip
    """Apply one observed quote to an open position; returns the close reason when it closed.

    Order: stop loss, take profit, time limit. A late quote can reach the stop or the time limit, never the target.

    Only what was seen is booked. When the first quote after an unobserved gap is beyond the target, nobody knows whether the stop
    came first: neither a stop loss nor a take profit is recorded. The position closes at that observed price, never better than
    the target, as ``gap_unresolved``; a gain without reliable evidence does not count for the risk limits (``unproven_gain``). Every result after a
    gap is inconclusive, or administrative when the breaker, an emergency stop or the kill switch closed it.
    """
    assert p.stop_loss is not None and p.take_profit is not None and p.expires_at is not None
    sign = 1.0 if p.side == "BUY" else -1.0
    price = market.exit_side(p.side)
    # the time between two different quotes, by the broker's own clock: reading the same quote again is no observation
    step = (market.quote_time - _aware(p.last_observed_at or market.quote_time)).total_seconds()
    gap = max(step, 0.0)
    unseen = unseen_gap(p, market)
    beyond_target = sign * (price - p.take_profit) >= 0
    if step < 0:
        taint(db, p, "quote_clock_changed")
    if market.late:
        taint(db, p, "late_quote")
    still_open = unseen and market.late and beyond_target
    if still_open != bool((p.details or {}).get("gap_open")):
        p.details = {**(p.details or {}), "gap_open": still_open}
    p.max_gap_seconds, p.observations = max(p.max_gap_seconds, gap), p.observations + (gap > 0)
    p.best_price = price if p.best_price is None or sign * (price - p.best_price) > 0 else p.best_price
    p.worst_price = price if p.worst_price is None or sign * (price - p.worst_price) < 0 else p.worst_price
    if step != 0:
        p.last_bid, p.last_ask, p.last_observed_at = market.bid, market.ask, market.quote_time
    db.flush()
    notes = position_notes(p)
    if sign * (price - p.stop_loss) <= 0:
        return "stop_loss" if close(db, row, p, price, "stop_loss", market, config, now, notes) else None
    if beyond_target and not market.late:
        if unseen:
            notes.append("beyond_the_target_after_a_gap")
            return GAP_UNRESOLVED if close(db, row, p, closing_level(p, market), GAP_UNRESOLVED, market, config, now, notes) else None
        return "take_profit" if close(db, row, p, p.take_profit, "take_profit", market, config, now, notes) else None
    if now >= _aware(p.expires_at):
        return "expired" if close(db, row, p, closing_level(p, market), "expired", market, config, now, notes) else None
    return None
