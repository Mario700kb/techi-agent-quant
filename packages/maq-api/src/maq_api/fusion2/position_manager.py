"""The deterministic position manager: what happens to one position at one observed quote. Pure.

Order for events seen at the same quote (the baseline's own order, so policy A0 reproduces it):

1. stop loss   2. take profit   3. time limit   4. emergency flatten   5. validated AI CLOSE / INVALIDATE
6. protection (moves the stop; nothing closes)

1 to 5 close at the same executable price (BUY at the bid, SELL at the ask), so their order only decides the
recorded reason: an engaged flatten always closes the position. A stop moved at this quote protects only from the
NEXT quote on: it is never applied to the price that moved it or to an earlier one. No AI answer is needed for
1 to 4, and an unusable recommendation changes nothing.

The position carries no operation that could remove or widen the stop, add volume, extend the time limit or open
anything: those states cannot be expressed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, Literal

from maq_api.fusion2.contracts import ManagementRecommendation, Protection

MANAGER: Final = "techi-position-manager/1"
EPS: Final = 1e-9

Policy = Literal["A0", "P4", "P5", "P-AI"]
POLICIES: Final[dict[str, str]] = {
    "A0": "Baseline: stop loss, take profit, time limit, flatten. The stop never moves.",
    "P4": "A0 plus one stop move to the cost-covering breakeven after +1 R net at the executable price.",
    "P5": "A0 plus a trailing stop: armed at +1 R net, 1 R of price behind the executable price, moved only in steps "
    "of at least 0.1 R. It never loosens.",
    "P-AI": "A0 plus validated AI management recommendations (CLOSE, INVALIDATE, PROTECT). Without one it equals A0.",
}
BREAKEVEN_TRIGGER_R: Final = 1.0
TRAIL_TRIGGER_R: Final = 1.0
TRAIL_DISTANCE_R: Final = 1.0
TRAIL_STEP: Final = 0.1  # of the trail distance: fewer, larger moves
# PROTECT needs less agreement than CLOSE, so a proposed stop may not sit so close that it is a close in disguise
MIN_PROPOSED_DISTANCE_R: Final = 0.25


@dataclass(frozen=True)
class Costs:
    """Costs in account money. The spread is NOT here: it is already inside the entry and exit prices."""

    commission_per_lot: float = 0.0  # round trip
    exit_slippage: float = 0.0  # price, adverse; an explicit assumption, 0 = not modelled

    def __post_init__(self) -> None:
        for value in (self.commission_per_lot, self.exit_slippage):
            if not math.isfinite(value) or value < 0:
                raise ValueError("a cost is a finite number, zero or more")


@dataclass(frozen=True)
class Position:
    position_id: str
    side: Literal["BUY", "SELL"]
    volume: float
    entry_price: float
    initial_stop: float
    stop: float
    take_profit: float | None
    opened_at: datetime
    expires_at: datetime
    initial_risk: float  # money at the initial stop, costs included; frozen: the R denominator
    money_per_price: float  # money of a 1.0 price move for this volume
    state_version: int = 1
    breakeven_done: bool = False
    stop_moved_at: datetime | None = None
    best_price: float | None = (
        None  # best / worst executable exit price OBSERVED (not tick extrema)
    )
    worst_price: float | None = None
    trail_distance: float | None = None  # an armed trail (price distance); only ever smaller

    def __post_init__(self) -> None:
        numbers = (
            self.volume,
            self.entry_price,
            self.initial_stop,
            self.stop,
            self.initial_risk,
            self.money_per_price,
        )
        if not all(math.isfinite(n) and n > 0 for n in numbers):
            raise ValueError("a position needs positive, finite numbers (a stop included)")
        if self.sign * (self.entry_price - self.initial_stop) <= 0:
            raise ValueError("the initial stop is on the wrong side of the entry")
        if self.sign * (self.stop - self.initial_stop) < -EPS:
            raise ValueError("the stop is wider than the initial stop")
        if self.expires_at <= self.opened_at:
            raise ValueError("the time limit is not after the opening")
        if self.trail_distance is not None and not (math.isfinite(self.trail_distance) and self.trail_distance > 0):
            raise ValueError("a trail distance is a positive number")

    @property
    def sign(self) -> float:
        return 1.0 if self.side == "BUY" else -1.0


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    at: datetime  # the evaluation time (the baseline poll's ``now``)
    quote_time: datetime | None = None

    def __post_init__(self) -> None:
        if not (math.isfinite(self.bid) and math.isfinite(self.ask) and 0 < self.bid <= self.ask):
            raise ValueError("not an executable quote")

    def exit_price(self, side: str) -> float:
        return self.bid if side == "BUY" else self.ask


@dataclass(frozen=True)
class Step:
    """The result for one quote: the position after it, and what happened."""

    position: Position
    close_reason: str | None = None
    exit_price: float | None = None
    stop_moved: tuple[float, float] | None = None  # (from, to)
    notes: tuple[str, ...] = ()


def gross(position: Position, price: float) -> float:
    return position.sign * (price - position.entry_price) * position.money_per_price


def net(position: Position, price: float, costs: Costs) -> float:
    """After commission and assumed exit slippage. The spread is already in ``price`` and the entry."""
    slippage = costs.exit_slippage * position.money_per_price
    return gross(position, price) - costs.commission_per_lot * position.volume - slippage


def net_r(position: Position, price: float, costs: Costs) -> float:
    return net(position, price, costs) / position.initial_risk


def breakeven_stop(position: Position, costs: Costs) -> float:
    """The stop at which the modelled net result is zero."""
    money = (
        costs.commission_per_lot * position.volume + costs.exit_slippage * position.money_per_price
    )
    return position.entry_price + position.sign * money / position.money_per_price


def tighten(
    position: Position, wanted: float, quote: Quote, min_distance: float
) -> tuple[float | None, str]:
    """``wanted`` as a permitted new stop, or why not. Tightens only, and keeps the broker distance."""
    price = quote.exit_price(position.side)
    if not math.isfinite(wanted) or wanted <= 0:
        return None, "stop_not_a_price"
    if position.sign * (wanted - position.stop) <= EPS:
        return None, "stop_would_not_tighten"
    if (
        position.sign * (price - wanted) < max(min_distance, 0.0) - EPS
        or position.sign * (price - wanted) <= 0
    ):
        return None, "stop_too_close_to_the_price"
    return wanted, "ok"


def unusable(rec: ManagementRecommendation, position: Position, at: datetime) -> str | None:
    """Why a recommendation may not act on this position at this time."""
    if rec.position_id != position.position_id:
        return "wrong_position"
    if rec.expected_state_version != position.state_version:
        return "stale_state_version"
    if rec.decided_at > at:
        return "decided_in_the_future"
    if rec.decided_at < position.opened_at:
        return "decided_before_the_position"
    if at >= rec.valid_until:
        return "recommendation_expired"
    return None


def step(position: Position, quote: Quote, *, policy: Policy = "A0", costs: Costs | None = None,
         flatten: bool = False, recommendation: ManagementRecommendation | None = None,
         min_stop_distance: float = 0.0) -> Step:  # fmt: skip
    """Evaluate one position at one fresh quote."""
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}")
    costs = costs or Costs()
    price = quote.exit_price(position.side)
    sign = position.sign
    best = (
        price
        if position.best_price is None or sign * (price - position.best_price) > 0
        else position.best_price
    )
    worst = (
        price
        if position.worst_price is None or sign * (price - position.worst_price) < 0
        else position.worst_price
    )
    seen = replace(position, best_price=best, worst_price=worst)

    reason: str | None = None
    if sign * (price - position.stop) <= 0:
        reason = "stop_loss"
    elif position.take_profit is not None and sign * (price - position.take_profit) >= 0:
        reason = "take_profit"
    elif quote.at >= position.expires_at:
        reason = "expired"
    elif flatten:
        reason = "kill_switch"
    if reason is not None:
        return Step(seen, reason, price)

    notes: list[str] = []
    proposal: Protection | None = None
    if recommendation is not None:
        problem = unusable(recommendation, position, quote.at)
        if problem is not None:
            notes.append(f"recommendation_refused:{problem}")
        elif recommendation.action in ("CLOSE", "INVALIDATE"):
            return Step(
                seen,
                "ai_close" if recommendation.action == "CLOSE" else "thesis_invalidated",
                price,
            )
        else:
            proposal = recommendation.protection  # None for KEEP: nothing changes

    unit = abs(position.entry_price - position.initial_stop)  # the price distance of 1 R at the entry
    trail = position.trail_distance
    candidates: list[tuple[float, bool]] = []  # (stop, is the breakeven move)
    if (
        policy == "P4"
        and not position.breakeven_done
        and net_r(position, price, costs) >= BREAKEVEN_TRIGGER_R - EPS
    ):
        candidates.append((breakeven_stop(position, costs), True))
    if policy == "P5" and trail is None and net_r(position, price, costs) >= TRAIL_TRIGGER_R - EPS:
        trail = unit * TRAIL_DISTANCE_R
    if proposal is not None:
        level = {
            "breakeven": breakeven_stop(position, costs),
            "stop": proposal.price,
            "trail": price - sign * (proposal.distance or 0.0),
        }[proposal.kind]
        assert level is not None  # the contract's own rule
        if proposal.kind == "breakeven" and position.breakeven_done:
            pass  # once
        elif sign * (price - level) < MIN_PROPOSED_DISTANCE_R * unit - EPS:
            notes.append("protection_refused:proposed_stop_too_close")
        elif tighten(position, level, quote, min_stop_distance)[0] is None:
            notes.append(
                f"protection_refused:{tighten(position, level, quote, min_stop_distance)[1]}"
            )
        elif proposal.kind == "trail" and proposal.distance is not None:
            trail = min(trail, proposal.distance) if trail is not None else proposal.distance
        else:
            candidates.append((level, proposal.kind == "breakeven"))
    armed = trail != position.trail_distance
    if trail is not None:
        level = price - sign * trail
        if armed or sign * (level - position.stop) >= TRAIL_STEP * trail - EPS:
            candidates.append((level, False))

    # the tightest permitted level wins; a refused one changes nothing
    candidates.sort(key=lambda c: sign * c[0], reverse=True)
    for level, breakeven in candidates:
        stop, why = tighten(position, level, quote, min_stop_distance)
        if stop is None:
            notes.append(f"protection_refused:{why}")
            continue
        moved = replace(seen, stop=stop, state_version=position.state_version + 1, stop_moved_at=quote.at,
                        breakeven_done=position.breakeven_done or breakeven, trail_distance=trail)  # fmt: skip
        return Step(moved, stop_moved=(position.stop, stop), notes=tuple(notes))
    if armed:  # the trail waits for a better price: a state change, so a new version
        return Step(replace(seen, trail_distance=trail, state_version=position.state_version + 1),
                    notes=tuple(notes))  # fmt: skip
    return Step(seen, notes=tuple(notes))
