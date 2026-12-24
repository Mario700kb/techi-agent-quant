"""The risk boundary: may this signal become a position, and how large? Pure and deterministic.

Every position counts as fully correlated with every other one (one instrument), so planned losses simply add up.
Planned loss of a position = the move from its fill to the stop + the modelled exit slippage + the commission.
The entry slippage and the spread are already inside the fill price.

A stop is an exit rule: a gap or a move between two polls can lose more than planned, and the daily limit can be exceeded
for the same reason. Neither is a guaranteed maximum.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from maq_api.scalping.config import ScalpingConfig
from maq_risk.sizing import SizingRefused, VolumeGrid, floor_to_step, positive_field

Side = Literal["BUY", "SELL"]
EPS: Final = 1e-9
MIN_STOP_SPREADS: Final = 5.0  # the Intraday rule (services.stops), also 4 spreads of pre_trade.max_spread_to_stop
MIN_STOP_ATR: Final = 0.5
MIN_PLAN_REWARD_RISK: Final = 1.0  # protocol 6: the floor of every version, for the plan as seen from the real entry


@dataclass(frozen=True)
class Candidate:
    """One signal with its own thesis: a strategy, a side and the completed M1 bar that produced it."""

    signal_id: str
    strategy: str
    side: Side
    stop_distance: float
    target_distance: float
    atr: float
    bar_time: datetime
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Market:
    bid: float
    ask: float
    quote_time: datetime
    observed_at: datetime
    late: bool = False  # a NEW quote that arrived too old to be a price: it may close a position, never open or win one
    mark: Mapping[str, Any] | None = None  # protocol 3: the tick's stream and number. None: a polled quote

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    def exit_side(self, side: str) -> float:
        return self.bid if side == "BUY" else self.ask

    def entry_fill(self, side: str, slippage: float) -> float:
        return self.ask + slippage if side == "BUY" else self.bid - slippage


@dataclass(frozen=True)
class Exposure:
    """An open position or a pending reservation, as the risk decision sees it."""

    strategy: str
    side: Side
    reference_price: float  # the fill, or the signal's executable price while pending
    risk_money: float
    unrealized: float  # net of costs at the executable price; 0 while pending


@dataclass(frozen=True)
class Limits:
    """The running global limits. The stricter of these and the experimental configuration always applies."""

    per_trade_risk: float = 1.0
    daily_loss: float = 1.0
    open_risk: float = 1.0
    positions: int = 1_000
    max_drawdown: float = 1.0
    margin_usage: float = 1.0
    throttle: Mapping[float, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Portfolio:
    balance: float
    peak_balance: float
    baseline: float | None  # the day's frozen start equity; None = not established
    breaker_tripped: bool
    exposures: Sequence[Exposure]
    entries: Sequence[datetime] = ()  # recent reservations, whatever became of them
    strategy_losses: Mapping[str, datetime] = field(default_factory=dict)  # last losing close per strategy
    unproven_gain: float = 0.0  # already left out of ``balance``: closed gains without reliable evidence

    @property
    def equity(self) -> float:
        return self.balance + sum(e.unrealized for e in self.exposures)

    @property
    def open_risk(self) -> float:
        return sum(e.risk_money for e in self.exposures)

    @property
    def eligible_equity(self) -> float:
        """Unrealized profit never raises the size of the next position."""
        return min(self.balance, self.equity)

    @property
    def drawdown(self) -> float:
        return max((self.peak_balance - self.equity) / self.peak_balance, 0.0) if self.peak_balance > 0 else 1.0


@dataclass(frozen=True)
class Approved:
    volume: float
    risk_money: float
    reward_risk: float
    money_per_price: float  # account money of a 1.0 price move for this volume
    facts: dict[str, Any]


@dataclass(frozen=True)
class Refused:
    code: str
    facts: dict[str, Any] = field(default_factory=dict)


def daily_loss(portfolio: Portfolio) -> float | None:
    """Realized + unrealized + costs since the day's start, as a positive number when losing."""
    return None if portfolio.baseline is None else portfolio.baseline - portfolio.equity


def daily_limit(config: ScalpingConfig, limits: Limits, baseline: float) -> float:
    return min(config.daily_drawdown_limit, limits.daily_loss) * baseline


def breaker_hit(config: ScalpingConfig, limits: Limits, portfolio: Portfolio) -> bool:
    loss = daily_loss(portfolio)
    return loss is not None and portfolio.baseline is not None and (
        loss >= daily_limit(config, limits, portfolio.baseline) - EPS)  # fmt: skip


def costs_in_price(config: ScalpingConfig, value_per_price: float) -> float:
    """Exit slippage and commission as a price distance (``value_per_price``: money of 1.0 for one lot)."""
    return config.slippage_per_side + config.commission_per_lot / value_per_price


def net_reward_risk(config: ScalpingConfig, stop: float, target: float, value_per_price: float) -> float:
    cost = costs_in_price(config, value_per_price)
    return (target - cost) / (stop + cost)


def refuse_entry(config: ScalpingConfig, limits: Limits, portfolio: Portfolio, candidate: Candidate, market: Market,
                 now: datetime) -> Refused | None:  # fmt: skip
    """Every rule that does not need a size."""
    if portfolio.baseline is None:
        return Refused("daily_baseline_missing")
    if portfolio.breaker_tripped or breaker_hit(config, limits, portfolio):
        return Refused("daily_loss_breaker", {"loss": round(daily_loss(portfolio) or 0.0, 2)})
    if portfolio.drawdown >= limits.max_drawdown:
        return Refused("max_drawdown", {"drawdown": round(portfolio.drawdown, 4)})
    if market.spread > config.max_spread + EPS:
        return Refused("spread_too_wide", {"spread": round(market.spread, 4), "limit": config.max_spread})
    used = len(portfolio.exposures)
    allowed = min(config.max_positions, limits.positions)
    if used >= allowed:
        return Refused("max_positions", {"open_or_pending": used, "limit": allowed})
    recent = [t for t in portfolio.entries if now - t < timedelta(minutes=1)]
    if len(recent) >= config.max_entries_per_minute:
        return Refused("entry_rate", {"last_minute": len(recent), "limit": config.max_entries_per_minute})
    last = max(portfolio.entries, default=None)
    if last is not None and now - last < timedelta(seconds=config.entry_cooldown_seconds):
        return Refused("entry_cooldown", {"seconds_since_last": round((now - last).total_seconds(), 1)})
    lost = portfolio.strategy_losses.get(candidate.strategy)
    if lost is not None and now - lost < timedelta(seconds=config.strategy_loss_cooldown_seconds):
        return Refused("strategy_loss_cooldown", {"strategy": candidate.strategy})
    return entry_conflict(config, candidate.side, candidate.atr, market, portfolio.exposures)


def entry_conflict(config: ScalpingConfig, side: str, atr: float, market: Market,
                   others: Sequence[Exposure]) -> Refused | None:  # fmt: skip
    """No reversal, no hedge, no grid and no averaging. Checked for the signal and AGAIN at the price of the fill."""
    if any(e.side != side for e in others):
        return Refused("opposite_exposure")
    price = market.ask if side == "BUY" else market.bid
    spacing = max(config.entry_spacing_atr * atr, MIN_STOP_SPREADS * market.spread)
    for e in others:
        if abs(price - e.reference_price) < spacing - EPS:
            return Refused("same_price_entry", {"distance": round(abs(price - e.reference_price), 3),
                                                "minimum": round(spacing, 3)})  # fmt: skip
        if _worse(side, price, e.reference_price):  # a grid step, even while the other one is pending
            return Refused("averaging_down", {"entry": round(price, 3), "open_at": round(e.reference_price, 3)})
    return None


def plan_problem(config: ScalpingConfig, side: str, facts: Mapping[str, Any], stop: float, target: float,
                 value_per_price: float, market: Market) -> Refused | None:  # fmt: skip
    """Protocol 6: is the signal still true at this price? Asked for the signal and AGAIN at the fill, always from the close of the
    signal's own bar (a bid, like every bar), so the seconds before the decision count too."""
    level, close = facts.get("level"), facts.get("close")
    if level is None or close is None or value_per_price <= 0:
        return Refused("invalid_stop_or_target")
    sign = 1.0 if side == "BUY" else -1.0
    run = sign * (market.bid - close)
    if sign * (market.bid - level) <= 0 or run <= -stop:
        return Refused("level_lost", {"level": round(level, 3), "bid": round(market.bid, 3)})
    if run > 0:
        left = net_reward_risk(config, stop + run, target - run, value_per_price)  # from here to the plan's own two prices
        if left < MIN_PLAN_REWARD_RISK - EPS:
            return Refused("entry_chased", {"distance": round(run, 3), "reward_risk": round(left, 3)})
    if stop < MIN_STOP_SPREADS * market.spread - EPS:
        return Refused("stop_too_tight", {"stop": round(stop, 3), "minimum": round(MIN_STOP_SPREADS * market.spread, 3)})
    return None


def day_worst_case(portfolio: Portfolio) -> float | None:
    """The day's loss if every open and pending stop were hit, counted from the balance: a floating profit never helps, and a
    position already beyond its planned loss counts with its real one."""
    if portfolio.baseline is None:
        return None
    return portfolio.baseline - portfolio.balance + sum(max(e.risk_money, -e.unrealized) for e in portfolio.exposures)


def _worse(side: str, price: float, reference: float) -> bool:
    """Adding at a better price than an open position means the market moved against it."""
    return price < reference if side == "BUY" else price > reference


def decide(config: ScalpingConfig, limits: Limits, portfolio: Portfolio, candidate: Candidate, market: Market,
           spec: Mapping[str, Any], value_per_price: float, now: datetime) -> Approved | Refused:  # fmt: skip
    """Approve with a size, or refuse with one code. ``value_per_price``: money of a 1.0 price move for one lot."""
    problem = refuse_entry(config, limits, portfolio, candidate, market, now)
    if problem is not None:
        return problem
    assert portfolio.baseline is not None
    stop, target = candidate.stop_distance, candidate.target_distance
    if not all(math.isfinite(v) and v > 0 for v in (stop, target, candidate.atr, value_per_price)):
        return Refused("invalid_stop_or_target")
    try:
        grid = VolumeGrid.from_spec(dict(spec))
        point = positive_field(dict(spec), "point")
    except SizingRefused as error:
        return Refused(error.code.value)
    minimum = max(MIN_STOP_SPREADS * market.spread, MIN_STOP_ATR * candidate.atr,
                  float(spec.get("stops_level") or 0) * point)  # fmt: skip
    if stop < minimum - EPS:
        return Refused("stop_too_tight", {"stop": round(stop, 3), "minimum": round(minimum, 3)})
    reward_risk = net_reward_risk(config, stop, target, value_per_price)
    if reward_risk < config.min_reward_risk - EPS:
        return Refused("reward_risk_below_minimum", {"reward_risk": round(reward_risk, 3)})

    eligible = portfolio.eligible_equity
    if not math.isfinite(eligible) or eligible <= 0:
        return Refused("no_eligible_equity")
    per_position = eligible * min(config.risk_per_position, limits.per_trade_risk)
    for level, factor in sorted(limits.throttle.items()):
        if portfolio.drawdown >= level:
            per_position = min(per_position, eligible * min(config.risk_per_position, limits.per_trade_risk) * factor)
    aggregate = eligible * min(config.max_aggregate_risk, limits.open_risk) - portfolio.open_risk
    daily = daily_limit(config, limits, portfolio.baseline) - (day_worst_case(portfolio) or 0.0)
    budget = min(per_position, aggregate, daily)
    facts = {"eligible_equity": round(eligible, 2), "budget_position": round(per_position, 2),
             "budget_aggregate": round(aggregate, 2), "budget_daily": round(daily, 2)}  # fmt: skip
    short = "daily_risk_exhausted" if daily <= aggregate else "aggregate_risk_cap"
    if budget <= 0:
        return Refused(short, facts)
    loss_per_lot = (stop + config.slippage_per_side) * value_per_price + config.commission_per_lot
    volume = min(floor_to_step(budget / loss_per_lot, grid.volume_step), grid.upper)
    if grid.below_minimum(volume):  # never rounded up to the minimum lot
        return Refused("volume_below_minimum" if budget >= per_position - EPS else short, facts)
    risk_money = volume * loss_per_lot
    if risk_money > budget + 1e-6:
        return Refused("sizing_check_failed", facts)
    return Approved(volume=volume, risk_money=risk_money, reward_risk=reward_risk, money_per_price=value_per_price * volume,
                    facts={**facts, "minimum_stop": round(minimum, 4)})  # fmt: skip
