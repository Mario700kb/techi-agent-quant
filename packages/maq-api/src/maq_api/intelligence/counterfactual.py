"""A7 counterfactual engine: what a signal (or a HOLD) would have done over fixed horizons.

Pure computation over bars the caller hands in; it never reads the database, a quote feed or a file.
For each horizon (5, 15, 30, 60, 120, 240 minutes) it reports the maximum favorable and adverse
excursion (MFE / MAE), the first of stop and target to be touched (a bar that touches both is
ambiguous and resolved stop-first, the conservative reading), and the net hypothetical outcome
after realistic execution costs: entry on the paying side of the spread, exit on the other side,
adverse slippage on every fill and a round-trip commission, all in price units.

Bars are BID bars (as MT5 reports them); the ask is bid + the spread the caller supplies. The MT5
bar spread column (broker-reported, techi-bar-spread/2; not a tick spread) is never used as a cost (CLAUDE.md SF-2C): the caller passes
the spread of the signal moment or of a frozen spread profile.

Data gate (OD-06 A, OD-07 open, GOVERNANCE §3): ``check_data_access`` must pass before any bars
reach this module. Synthetic data always pass. Explicitly authorized development data pass only
before the protected boundary 2026-08-10T00:00Z; nothing inside the protected window passes until a
PAPER forward-data policy (OD-07) is recorded in ``FORWARD_DATA_POLICY``. Authorized gold data must also lie in a
development span of the span register (H1-D1 G5): never validation (V) or unclassified (U) data.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

HORIZONS: Final = (5, 15, 30, 60, 120, 240)
PROTECTED_FROM: Final = datetime(2026, 8, 10, tzinfo=UTC)  # OD-06 A
# OD-07 (custody and PAPER forward-data policy) is OPEN: no protected-window replay is allowed.
FORWARD_DATA_POLICY: Final[str | None] = None
MIN_COVERAGE: Final = 0.9  # a horizon needs bars for at least 90 % of its minutes
BAR_MINUTES: Final = 1

Side = Literal["BUY", "SELL"]
Source = Literal["synthetic", "authorized_dev"]


class DataGateClosed(Exception):
    """The requested data may not be used (hold-out or missing authorization)."""


def check_data_access(
    *, source: str, instrument: str, start: datetime, end: datetime,
    authorization_ref: str | None = None,
) -> None:  # fmt: skip
    """Refuse every input the governance does not allow; return silently otherwise."""
    if source == "synthetic":
        return
    if source != "authorized_dev":
        raise DataGateClosed(f"unknown data source {source!r}: use synthetic or authorized_dev")
    if not authorization_ref or not authorization_ref.strip():
        raise DataGateClosed("authorized_dev data need the operator's authorization reference")
    if _utc(end) > PROTECTED_FROM and FORWARD_DATA_POLICY is None:
        raise DataGateClosed(
            f"{instrument} data reach into the protected window (on or after "
            f"{PROTECTED_FROM.isoformat()}, OD-06 A): replay needs the PAPER forward-data policy "
            "(OD-07, open)"
        )
    # H1-D1 G5: the span register, not only the hold-out
    problem = span_problem(instrument, start, end)
    if problem:
        raise DataGateClosed(problem)


def span_problem(instrument: str, start: datetime, end: datetime) -> str | None:
    """H1-D1 G5 (operator direction 2026-12-08): why an authorized development window may not reach the AI analysts
    under the span register (``research.spans``, OD-18), or None. Validation (V), hold-out (H) and unclassified (U)
    data are refused, as for a development job; gold under any broker symbol is checked as XAUUSD."""
    from maq_api.research import spans

    lo, hi = _utc(start), _utc(end)
    if hi <= lo:
        hi = lo + timedelta(minutes=1)  # one instant: the minute it opens
    if not instrument.upper().startswith(("XAU", "GOLD")):
        return None  # the register holds gold spans only
    try:
        spans.assert_job_window(lo, hi, purpose="development")
    except spans.SpanRefused as error:
        return f"{instrument} data {lo.isoformat()} .. {hi.isoformat()} are refused by the span register: {error}"
    return None


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Bar:
    """One BID bar; ``time`` is its open time (UTC)."""

    time: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Costs:
    """Execution costs in price units: the spread paid once, slippage per fill, commission per round trip."""

    spread: float
    slippage: float = 0.0
    commission: float = 0.0

    def __post_init__(self) -> None:
        if min(self.spread, self.slippage, self.commission) < 0:
            raise ValueError("costs cannot be negative")


@dataclass(frozen=True)
class Plan:
    """Stop and target distances from the entry fill, in price units (target optional)."""

    stop: float
    target: float | None = None

    def __post_init__(self) -> None:
        if self.stop <= 0 or (self.target is not None and self.target <= 0):
            raise ValueError("stop and target distances must be positive")


@dataclass
class HorizonResult:
    horizon: int
    status: Literal["ok", "insufficient_data"]
    exit: Literal["target", "stop", "horizon"] | None = None
    ambiguous: bool = False
    minutes_to_exit: float | None = None
    mfe: float | None = None
    mae: float | None = None
    mfe_r: float | None = None
    mae_r: float | None = None
    gross: float | None = None
    net: float | None = None
    net_r: float | None = None


@dataclass
class Evaluation:
    side: Side
    entry: float
    plan: Plan
    costs: Costs
    horizons: list[HorizonResult] = field(default_factory=list)

    def at(self, horizon: int) -> HorizonResult:
        return next(h for h in self.horizons if h.horizon == horizon)

    def as_dict(self) -> dict[str, Any]:
        return {"side": self.side, "entry": self.entry, "plan": asdict(self.plan),
                "costs": asdict(self.costs), "horizons": [asdict(h) for h in self.horizons]}  # fmt: skip


def evaluate(
    side: Side, t0: datetime, bid0: float, bars: Sequence[Bar], costs: Costs, plan: Plan,
    horizons: Iterable[int] = HORIZONS, bar_minutes: int = BAR_MINUTES,
) -> Evaluation:  # fmt: skip
    """The hypothetical trade opened at ``t0`` (bid ``bid0``) over every horizon.

    BUY fills at the ask (+ slippage) and exits at the bid; SELL fills at the bid (- slippage) and
    exits at the ask. Stop and target are distances from that fill. Every horizon is evaluated
    independently from the same entry (a 240-minute result is not cut short by the 5-minute one).
    """
    t0 = _utc(t0)
    direction = 1.0 if side == "BUY" else -1.0
    entry = bid0 + costs.spread + costs.slippage if side == "BUY" else bid0 - costs.slippage
    ordered = sorted((b for b in bars if _utc(b.time) >= t0), key=lambda b: b.time)
    result = Evaluation(side, round(entry, 10), plan, costs)
    for horizon in horizons:
        end = t0 + timedelta(minutes=horizon)
        window = [b for b in ordered if _utc(b.time) < end]
        if len(window) * bar_minutes < MIN_COVERAGE * horizon:
            result.horizons.append(HorizonResult(horizon, "insufficient_data"))
            continue
        result.horizons.append(
            _walk(side, direction, entry, window, costs, plan, t0, horizon, bar_minutes)
        )
    return result


def _exit_side(bar_price: float, side: Side, costs: Costs) -> float:
    """The price a position closes at, from a bid price: BUY sells at the bid, SELL buys at the ask."""
    return bar_price if side == "BUY" else bar_price + costs.spread


def _walk(side: Side, direction: float, entry: float, window: Sequence[Bar], costs: Costs,
          plan: Plan, t0: datetime, horizon: int, bar_minutes: int = BAR_MINUTES) -> HorizonResult:  # fmt: skip
    best = worst = 0.0
    exit_kind: Literal["target", "stop", "horizon"] = "horizon"
    exit_price = _exit_side(window[-1].close, side, costs) - direction * costs.slippage
    ambiguous = False
    minutes: float = float(horizon)
    for bar in window:
        favorable_price = bar.high if side == "BUY" else bar.low
        adverse_price = bar.low if side == "BUY" else bar.high
        favorable = (_exit_side(favorable_price, side, costs) - entry) * direction
        adverse = (entry - _exit_side(adverse_price, side, costs)) * direction
        best, worst = max(best, favorable), max(worst, adverse)
        hit_stop = adverse >= plan.stop
        hit_target = plan.target is not None and favorable >= plan.target
        if hit_stop or hit_target:
            ambiguous = hit_stop and hit_target
            minutes = (_utc(bar.time) - t0).total_seconds() / 60.0 + bar_minutes
            if hit_stop:  # stop first when both are touched inside one bar (conservative)
                exit_kind = "stop"
                exit_price = entry - direction * plan.stop - direction * costs.slippage
            else:
                assert plan.target is not None
                exit_kind = "target"
                exit_price = entry + direction * plan.target
            break
    gross = (exit_price - entry) * direction
    net = gross - costs.commission
    return HorizonResult(
        horizon, "ok", exit_kind, ambiguous, round(minutes, 2),
        round(best, 10), round(worst, 10), round(best / plan.stop, 4), round(worst / plan.stop, 4),
        round(gross, 10), round(net, 10), round(net / plan.stop, 4),
    )  # fmt: skip


def directional_move(side: Side, t0: datetime, bid0: float, bars: Sequence[Bar], costs: Costs,
                     horizon: int, bar_minutes: int = BAR_MINUTES) -> float | None:  # fmt: skip
    """Plan-independent: the net move in the called direction from the fill to the horizon close
    (exit side, slippage and commission included); None when the bars do not cover the horizon."""
    t0 = _utc(t0)
    end = t0 + timedelta(minutes=horizon)
    window = sorted((b for b in bars if t0 <= _utc(b.time) < end), key=lambda b: b.time)
    if len(window) * bar_minutes < MIN_COVERAGE * horizon:
        return None
    direction = 1.0 if side == "BUY" else -1.0
    entry = bid0 + costs.spread + costs.slippage if side == "BUY" else bid0 - costs.slippage
    exit_price = _exit_side(window[-1].close, side, costs) - direction * costs.slippage
    return round((exit_price - entry) * direction - costs.commission, 10)


def reference_plan(atr: float, *, stop_atr: float = 1.5, reward_risk: float = 1.5) -> Plan:
    """The fixed plan a HOLD is measured with: stop 1.5 x ATR, target 1.5 x the stop (pre-declared)."""
    if atr <= 0:
        raise ValueError("ATR must be positive")
    return Plan(stop=stop_atr * atr, target=stop_atr * atr * reward_risk)


@dataclass
class MissedOpportunity:
    """A HOLD measured both ways with the reference plan."""

    horizon: int
    missed: bool
    side: Side | None
    net_r: float | None
    buy: HorizonResult
    sell: HorizonResult


def missed_opportunities(t0: datetime, bid0: float, bars: Sequence[Bar], costs: Costs, atr: float,
                         horizons: Iterable[int] = HORIZONS,
                         bar_minutes: int = BAR_MINUTES) -> list[MissedOpportunity]:  # fmt: skip
    """A HOLD missed an opportunity at a horizon when one side reached the reference target before
    its stop, net of costs. Both sides reaching it (a whipsaw) is not counted as missed."""
    plan = reference_plan(atr)
    hs = tuple(horizons)
    buy = evaluate("BUY", t0, bid0, bars, costs, plan, hs, bar_minutes)
    sell = evaluate("SELL", t0, bid0, bars, costs, plan, hs, bar_minutes)
    out = []
    for h in hs:
        b, s = buy.at(h), sell.at(h)
        wins = [(side, r) for side, r in (("BUY", b), ("SELL", s))
                if r.status == "ok" and r.exit == "target" and (r.net_r or 0) > 0]  # fmt: skip
        if len(wins) == 1:
            side, r = wins[0]
            out.append(MissedOpportunity(h, True, side, r.net_r, b, s))  # type: ignore[arg-type]
        else:
            out.append(MissedOpportunity(h, False, None, None, b, s))
    return out


def summarize(results: Sequence[HorizonResult]) -> dict[str, Any]:
    """Count, exit mix, win rate and average / median net R of one horizon's results."""
    ok = [r for r in results if r.status == "ok"]
    n = len(ok)

    def avg(values: list[float]) -> float | None:
        return round(statistics.fmean(values), 4) if values else None

    def med(values: list[float]) -> float | None:
        return round(statistics.median(values), 4) if values else None

    nets = [r.net_r for r in ok if r.net_r is not None]
    return {
        "evaluated": n,
        "insufficient_data": len(results) - n,
        "targets": sum(1 for r in ok if r.exit == "target"),
        "stops": sum(1 for r in ok if r.exit == "stop"),
        "at_horizon": sum(1 for r in ok if r.exit == "horizon"),
        "ambiguous": sum(1 for r in ok if r.ambiguous),
        "win_rate": round(sum(1 for v in nets if v > 0) / n, 4) if n else None,
        "avg_net_r": avg(nets),
        "median_net_r": med(nets),
        "median_mfe_r": med([r.mfe_r for r in ok if r.mfe_r is not None]),
        "median_mae_r": med([r.mae_r for r in ok if r.mae_r is not None]),
    }
