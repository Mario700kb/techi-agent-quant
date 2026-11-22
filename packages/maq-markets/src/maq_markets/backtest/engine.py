"""Daily long/flat backtest engine (crypto plan phase 1). Pure Python, no network.

Execution model (pessimistic on purpose):

* a decision uses closed candles up to day ``t``; the order fills at the **open of t + 1**;
* every fill pays the taker fee (0.1 % per side by default) and a slippage (3 bps per side);
* ``Sizing.mode == "full"``: 100 % of the equity in the coin while long (the textbook long/flat);
* ``Sizing.mode == "risk"``: the system's own rules: 1 % of equity at risk at a stop placed
  ``stop_atr`` x ATR below the entry, never more than ``max_position_fraction`` of equity (no
  leverage). The stop is checked on each day's low; a gap below it fills at the open. After a
  stop-out the rule must go flat and long again before a new entry (no churning).

Equity is marked at each daily close. Nothing is optimised here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Bar:
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(frozen=True)
class Costs:
    fee_rate: float = 0.001  # Binance Spot VIP 0 taker, per side
    slippage: float = 0.0003  # 3 bps per side (research: 2-5 bps for 1k-10k USDT orders)


@dataclass(frozen=True)
class Sizing:
    mode: str = "full"  # "full" | "risk"
    risk_fraction: float = 0.01
    atr_period: int = 20
    stop_atr: float = 2.0
    max_position_fraction: float = 0.5


@dataclass
class Trade:
    entry_day: date
    entry_price: float  # fill, slippage included
    units: float
    exit_day: date | None = None
    exit_price: float | None = None
    reason: str = "open"  # signal | stop | open
    fees: float = 0.0
    pnl: float = 0.0  # after fees (for an open trade: marked at the last close)

    @property
    def return_pct(self) -> float:
        cost = self.entry_price * self.units
        return self.pnl / cost if cost else 0.0


@dataclass
class Result:
    name: str
    days: list[date]
    equity: list[float]
    exposure: list[float]
    trades: list[Trade] = field(default_factory=list)
    fees: float = 0.0
    params: dict[str, Any] = field(default_factory=dict)


DEFAULT_COSTS = Costs()
DEFAULT_SIZING = Sizing()


def atr(bars: Sequence[Bar], t: int, period: int) -> float | None:
    """Simple mean true range of the ``period`` candles ending at ``t`` (closed candles only)."""
    if t < period:
        return None
    total = 0.0
    for i in range(t - period + 1, t + 1):
        b, prev = bars[i], bars[i - 1].close
        total += max(b.high - b.low, abs(b.high - prev), abs(b.low - prev))
    return total / period


def run_rule(bars: Sequence[Bar], rule: Any, *, sizing: Sizing = DEFAULT_SIZING, costs: Costs = DEFAULT_COSTS,
             start: int = 0, initial: float = 10_000.0) -> Result:  # fmt: skip
    """Run one rule from index ``start`` (earlier candles only warm the indicators)."""
    cash, units = initial, 0.0
    stop: float | None = None
    pending: str | None = None
    needs_reset = False
    trade: Trade | None = None
    result = Result(rule.name, [], [], [], params={"sizing": sizing.mode})

    def sell(day: date, raw_price: float, reason: str) -> None:
        nonlocal cash, units, stop, trade
        assert trade is not None
        fill = raw_price * (1 - costs.slippage)
        proceeds = fill * units
        fee = proceeds * costs.fee_rate
        cash += proceeds - fee
        trade.exit_day, trade.exit_price, trade.reason = day, fill, reason
        trade.fees += fee
        trade.pnl = (fill - trade.entry_price) * trade.units - trade.fees
        result.fees += fee
        result.trades.append(trade)
        units, stop, trade = 0.0, None, None

    for i in range(start, len(bars)):
        bar = bars[i]
        if pending == "enter" and units == 0.0:
            fill = bar.open * (1 + costs.slippage)
            equity = cash
            if sizing.mode == "risk":
                vol = atr(bars, i - 1, sizing.atr_period)
                if vol and vol > 0:
                    stop = bar.open - sizing.stop_atr * vol
                    per_unit = fill - stop
                    by_risk = equity * sizing.risk_fraction / per_unit if per_unit > 0 else 0.0
                    by_cap = equity * sizing.max_position_fraction / (fill * (1 + costs.fee_rate))
                    units = max(0.0, min(by_risk, by_cap))
            else:
                units = equity / (fill * (1 + costs.fee_rate))
            if units > 0:
                fee = fill * units * costs.fee_rate
                cash -= fill * units + fee
                result.fees += fee
                trade = Trade(bar.day, fill, units, fees=fee)
            else:
                stop = None
        elif pending == "exit" and units > 0:
            sell(bar.day, bar.open, "signal")
        pending = None
        if units > 0 and stop is not None and bar.low <= stop:
            sell(bar.day, min(bar.open, stop), "stop")
            needs_reset = True
        long_now = units > 0
        want = rule.desired(bars, i, long_now)
        if want is not None:
            if long_now and not want:
                pending = "exit"
            elif not long_now and not want:
                needs_reset = False
            elif not long_now and want and not needs_reset:
                pending = "enter"
        equity_now = cash + units * bar.close
        result.days.append(bar.day)
        result.equity.append(equity_now)
        result.exposure.append(units * bar.close / equity_now if equity_now > 0 else 0.0)
    if trade is not None:  # still open at the end: marked, not closed
        trade.pnl = (bars[-1].close - trade.entry_price) * trade.units - trade.fees
        result.trades.append(trade)
    return result


def buy_and_hold(bars: Sequence[Bar], *, costs: Costs = DEFAULT_COSTS, start: int = 0,
                 initial: float = 10_000.0) -> Result:  # fmt: skip
    fill = bars[start].open * (1 + costs.slippage)
    units = initial / (fill * (1 + costs.fee_rate))
    fee = fill * units * costs.fee_rate
    cash = initial - fill * units - fee
    result = Result("buy_and_hold", [], [], [], fees=fee)
    for bar in bars[start:]:
        equity = cash + units * bar.close
        result.days.append(bar.day)
        result.equity.append(equity)
        result.exposure.append(units * bar.close / equity)
    return result


def equal_exposure(bars: Sequence[Bar], fraction: float, *, costs: Costs = DEFAULT_COSTS, start: int = 0,
                   initial: float = 10_000.0) -> Result:  # fmt: skip
    """A constant share of equity in the coin, rebalanced on the first day of each month."""
    cash, units = initial, 0.0
    result = Result(f"equal_exposure_{fraction:.2f}", [], [], [], params={"fraction": fraction})
    month = None
    for bar in bars[start:]:
        if (bar.day.year, bar.day.month) != month:
            month = (bar.day.year, bar.day.month)
            equity = cash + units * bar.open
            target = equity * fraction / bar.open
            delta = target - units
            if abs(delta) * bar.open > 1.0:
                price = bar.open * (1 + costs.slippage if delta > 0 else 1 - costs.slippage)
                fee = abs(delta) * price * costs.fee_rate
                cash -= delta * price + fee
                units += delta
                result.fees += fee
        equity = cash + units * bar.close
        result.days.append(bar.day)
        result.equity.append(equity)
        result.exposure.append(units * bar.close / equity if equity > 0 else 0.0)
    return result


def dca_monthly(bars: Sequence[Bar], *, costs: Costs = DEFAULT_COSTS, start: int = 0,
                initial: float = 10_000.0) -> Result:  # fmt: skip
    """The capital split into equal monthly purchases over the whole period, then held."""
    months = sorted({(b.day.year, b.day.month) for b in bars[start:]})
    amount = initial / len(months)
    cash, units = initial, 0.0
    result = Result("dca_monthly", [], [], [])
    bought: set[tuple[int, int]] = set()
    for bar in bars[start:]:
        key = (bar.day.year, bar.day.month)
        if key not in bought:
            bought.add(key)
            price = bar.open * (1 + costs.slippage)
            spend = min(amount, cash)
            got = spend / (price * (1 + costs.fee_rate))
            fee = got * price * costs.fee_rate
            cash -= got * price + fee
            units += got
            result.fees += fee
        equity = cash + units * bar.close
        result.days.append(bar.day)
        result.equity.append(equity)
        result.exposure.append(units * bar.close / equity if equity > 0 else 0.0)
    return result
