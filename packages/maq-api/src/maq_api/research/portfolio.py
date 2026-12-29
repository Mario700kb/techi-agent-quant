"""Shared risk of trades on several instruments (LAB replay, ``techi-portfolio-replay/2``). The live risk limits, their
settings and every engine are untouched: nothing live imports this module.

Six instruments are not six independent bets: EURUSD long and USDJPY short are both a bet against the dollar, US500 and DE40
fall together. A trade enters only when the open risk stays under a total cap, a cap per shared factor and a cap per group of
instruments that moved together on EARLIER days. Trades are taken in time order with what was known then; a refused trade is
counted with its reason, never dropped silently.

A trade fills the caps with its share of the balance AT ITS ENTRY, so what other trades won or lost since neither closes a place nor
opens one. /1 compared the money at risk with the caps of the current balance: after one booked loss the last permitted place was refused (L6).
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Final

from maq_api.research import instruments

FORMAT: Final = "techi-portfolio-replay/2"
MIN_COMMON_DAYS: Final = 60
CORRELATED: Final = 0.7
Returns = Mapping[str, Mapping[date, float]]  # symbol -> server day -> daily return


@dataclass(frozen=True)
class Limits:
    """LAB assumptions as shares of the balance; no live limit is read or changed."""

    per_trade: float = 0.0025
    total: float = 0.01
    per_factor: float = 0.005
    per_group: float = 0.005

    def __post_init__(self) -> None:
        if not 0 < self.per_trade <= min(self.per_factor, self.per_group) <= max(self.per_factor, self.per_group) <= self.total <= 0.05:
            raise ValueError("limits: 0 < per_trade <= per_factor, per_group <= total <= 5 %")


@dataclass(frozen=True)
class Planned:
    """One finished trade of one instrument's own replay, in units of its risk."""

    instrument: str
    strategy_version: str
    side: str
    entry: datetime
    exit: datetime
    net_r: float

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell") or self.entry.tzinfo is None or self.exit.tzinfo is None or self.exit <= self.entry:
            raise ValueError("a trade has a side and an exit after its entry (UTC-aware)")


def correlation(a: Mapping[date, float], b: Mapping[date, float], before: date) -> float | None:
    """On days strictly before ``before``; None below ``MIN_COMMON_DAYS``."""
    days = [d for d in a if d < before and d in b]
    if len(days) < MIN_COMMON_DAYS:
        return None
    x, y = [a[d] for d in days], [b[d] for d in days]
    if len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return statistics.correlation(x, y)


def together(a: str, b: str, returns: Returns, before: date) -> bool:
    """Do two instruments count as one risk? A shared factor is enough whatever the figure says, and so is not knowing:
    independence is only what was measured."""
    if a == b or {n for n, _ in instruments.get(a).factors} & {n for n, _ in instruments.get(b).factors}:
        return True
    c = correlation(returns.get(a, {}), returns.get(b, {}), before)
    return c is None or abs(c) >= CORRELATED


def groups(symbols: Sequence[str], returns: Returns, before: date) -> list[list[str]]:
    """Instruments linked directly or through another one form one group."""
    out: list[list[str]] = []
    for s in sorted(set(symbols)):
        linked = [g for g in out if any(together(s, other, returns, before) for other in g)]
        out = [g for g in out if g not in linked] + [sorted([s, *(x for g in linked for x in g)])]
    return sorted(out)


def exposure(trade: Planned, risk: float) -> dict[str, float]:
    sign = 1 if trade.side == "buy" else -1
    return {name: sign * way * risk for name, way in instruments.get(trade.instrument).factors}


def _refusal(t: Planned, held: Sequence[Planned], limits: Limits, returns: Returns) -> str | None:
    """Every trade has the same share of the balance at its entry, ``limits.per_trade``; the caps are shares too."""
    share = limits.per_trade
    if any(p.instrument == t.instrument and p.strategy_version == t.strategy_version for p in held):
        return "already_open"
    if share * (len(held) + 1) > limits.total + 1e-12:
        return "total_risk"
    net: Counter[str] = Counter()
    for p in [*held, t]:
        net.update(exposure(p, share))
    if any(abs(net[f]) > limits.per_factor + 1e-12 for f in exposure(t, share)):
        return "factor_risk"
    # gross on purpose: two correlated trades in opposite directions are not counted as a hedge
    day = t.entry.date()
    if share * (1 + sum(together(p.instrument, t.instrument, returns, day) for p in held)) > limits.per_group + 1e-12:
        return "group_risk"
    return None


def replay(trades: Sequence[Planned], returns: Returns, *, balance: float = 10_000.0, limits: Limits | None = None) -> dict[str, Any]:
    """Risk per trade = a share of the balance BOOKED so far. Minimum lots are not checked here (the instrument's own replay
    did); open losses are not marked, so the drawdown is of closed trades only and understates the real one. ``most_open_risk`` and
    ``most_factor_risk`` are shares of the balance at that moment: after losses booked since the entries they can lie above the caps."""
    limits = limits or Limits()
    start, held, refused, taken = balance, [], Counter[str](), []  # type: ignore[var-annotated]
    peak, drawdown, most, by_factor = balance, 0.0, 0.0, Counter[str]()

    def close(until: datetime | None) -> None:
        nonlocal balance, peak, drawdown, held
        for p, r in sorted((x for x in held if until is None or x[0].exit <= until), key=lambda x: (x[0].exit, x[0].instrument, x[0].strategy_version)):
            balance += p.net_r * r
            peak = max(peak, balance)
            drawdown = max(drawdown, (peak - balance) / peak)
        held = [x for x in held if until is not None and x[0].exit > until]

    for t in sorted(trades, key=lambda t: (t.entry, t.instrument, t.strategy_version)):
        close(t.entry)
        if balance <= 0:
            refused["no_balance"] += 1
            continue
        risk = limits.per_trade * balance
        reason = _refusal(t, [p for p, _ in held], limits, returns)
        if reason is not None:
            refused[reason] += 1
            continue
        held.append((t, risk))
        taken.append(t)
        most = max(most, sum(r for _, r in held) / balance)
        net: Counter[str] = Counter()
        for p, r in held:
            net.update(exposure(p, r))
        for f, v in net.items():
            by_factor[f] = max(by_factor[f], abs(v) / balance)  # type: ignore[assignment]
    close(None)
    return {"format": FORMAT, "standing": "LAB replay; the live risk limits are not read or changed", "limits": asdict(limits),
            "offered": len(trades), "taken": len(taken), "refused": dict(sorted(refused.items())), "net_share": round(balance / start - 1, 6),
            "closed_drawdown": round(drawdown, 6), "most_open_risk": round(most, 6),
            "most_factor_risk": {k: round(v, 6) for k, v in sorted(by_factor.items())},
            "per_instrument": dict(sorted(Counter(t.instrument for t in taken).items()))}  # fmt: skip
