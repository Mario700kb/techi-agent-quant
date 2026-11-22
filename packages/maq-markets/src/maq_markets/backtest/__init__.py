"""Daily (D1) backtests of long/flat trend rules for Binance Spot (crypto plan phase 1)."""

from maq_markets.backtest.engine import (
    Bar,
    Costs,
    Result,
    Sizing,
    buy_and_hold,
    dca_monthly,
    equal_exposure,
    run_rule,
)
from maq_markets.backtest.metrics import Metrics, deflated_sharpe, metrics
from maq_markets.backtest.rules import RULES, Rule

__all__ = [
    "RULES",
    "Bar",
    "Costs",
    "Metrics",
    "Result",
    "Rule",
    "Sizing",
    "buy_and_hold",
    "dca_monthly",
    "deflated_sharpe",
    "equal_exposure",
    "metrics",
    "run_rule",
]
