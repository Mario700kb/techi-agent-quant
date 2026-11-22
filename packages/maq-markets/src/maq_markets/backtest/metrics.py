"""Performance metrics and the deflated Sharpe ratio (crypto plan phase 1).

Daily returns from the close-marked equity; crypto trades every day, so annualisation uses 365.
The deflated Sharpe ratio follows Bailey & Lopez de Prado (2014): the probability that the best
of ``n_trials`` strategies has a true Sharpe above zero, after the selection bias of picking it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from statistics import NormalDist

from maq_markets.backtest.engine import Result, Trade

DAYS = 365
_NORMAL = NormalDist()
EULER_GAMMA = 0.5772156649015329


@dataclass(frozen=True)
class Metrics:
    days: int
    total_return: float
    cagr: float
    volatility: float
    sharpe: float
    sortino: float
    max_drawdown: float
    calmar: float
    exposure: float
    trades: int
    win_rate: float | None
    profit_factor: float | None
    avg_trade: float | None
    fees: float
    daily_sharpe: float
    skew: float
    kurtosis: float

    def row(self) -> dict[str, float | int | None]:
        return {k: getattr(self, k) for k in (
            "total_return", "cagr", "volatility", "sharpe", "sortino", "max_drawdown", "calmar",
            "exposure", "trades", "win_rate", "profit_factor", "avg_trade", "fees")}  # fmt: skip


def _moments(values: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(values)
    if n < 2:
        return 0.0, 0.0, 0.0, 3.0
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return mean, 0.0, 0.0, 3.0
    skew = sum(((v - mean) / sd) ** 3 for v in values) / n
    kurt = sum(((v - mean) / sd) ** 4 for v in values) / n
    return mean, sd, skew, kurt


def metrics(result: Result, start: date | None = None, end: date | None = None) -> Metrics:
    """Metrics of ``result`` between ``start`` and ``end`` (inclusive); trades by exit day."""
    pairs = [(d, e, x) for d, e, x in zip(result.days, result.equity, result.exposure, strict=True)
             if (start is None or d >= start) and (end is None or d <= end)]  # fmt: skip
    if len(pairs) < 2:
        raise ValueError("not enough days in the period")
    equity = [e for _, e, _ in pairs]
    returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
    mean, sd, skew, kurt = _moments(returns)
    downside = [min(r, 0.0) for r in returns]
    dsd = math.sqrt(sum(r * r for r in downside) / max(len(downside) - 1, 1))
    years = (len(equity) - 1) / DAYS
    total = equity[-1] / equity[0] - 1
    cagr = (equity[-1] / equity[0]) ** (1 / years) - 1 if years > 0 and equity[-1] > 0 else -1.0
    peak, worst = equity[0], 0.0
    for value in equity:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    trades = [t for t in result.trades if t.exit_day is not None
              and (start is None or t.exit_day >= start) and (end is None or t.exit_day <= end)]  # fmt: skip
    wins = [t for t in trades if t.pnl > 0]
    gross_win = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in trades if t.pnl <= 0)
    fees = sum(_trade_fees(t) for t in trades)
    daily_sharpe = mean / sd if sd else 0.0
    return Metrics(
        days=len(equity), total_return=total, cagr=cagr, volatility=sd * math.sqrt(DAYS),
        sharpe=daily_sharpe * math.sqrt(DAYS), sortino=(mean / dsd * math.sqrt(DAYS)) if dsd else 0.0,
        max_drawdown=worst, calmar=(cagr / -worst) if worst < 0 else 0.0,
        exposure=sum(x for _, _, x in pairs) / len(pairs), trades=len(trades),
        win_rate=len(wins) / len(trades) if trades else None,
        profit_factor=gross_win / gross_loss if gross_loss > 0 else None,
        avg_trade=sum(t.return_pct for t in trades) / len(trades) if trades else None,
        fees=fees or result.fees, daily_sharpe=daily_sharpe, skew=skew, kurtosis=kurt,
    )  # fmt: skip


def _trade_fees(trade: Trade) -> float:
    return trade.fees


def expected_max_sharpe(n_trials: int, variance: float) -> float:
    """E[max SR] of ``n_trials`` independent zero-skill strategies with SR variance ``variance``."""
    if n_trials < 2 or variance <= 0:
        return 0.0
    a = _NORMAL.inv_cdf(1 - 1 / n_trials)
    b = _NORMAL.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(variance) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)


def deflated_sharpe(best_daily_sharpe: float, trial_daily_sharpes: Sequence[float],
                    observations: int, skew: float, kurtosis: float) -> float:  # fmt: skip
    """Probability that the selected strategy's true (daily) Sharpe exceeds the selection bar."""
    n = len(trial_daily_sharpes)
    mean = sum(trial_daily_sharpes) / n
    variance = sum((s - mean) ** 2 for s in trial_daily_sharpes) / max(n - 1, 1)
    bar = expected_max_sharpe(n, variance)
    sr = best_daily_sharpe
    denom = 1 - skew * sr + (kurtosis - 1) / 4 * sr * sr
    if denom <= 0 or observations < 2:
        return 0.0
    return _NORMAL.cdf((sr - bar) * math.sqrt(observations - 1) / math.sqrt(denom))
