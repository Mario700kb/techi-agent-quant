"""Portfolio state derived from MT5.

A failed read is an error, never an empty portfolio: treating "could not ask"
as "no positions" would disable exposure limits and position management, so
``PortfolioUnavailableError`` is raised and the caller must stop.
"""

from __future__ import annotations

from typing import Any

from tools import mt5_tools


class PortfolioUnavailableError(RuntimeError):
    """MT5 did not answer a positions/orders query; the portfolio is unknown."""


def get_open_positions() -> list[dict[str, Any]]:
    try:
        return mt5_tools.get_positions()
    except RuntimeError as error:
        raise PortfolioUnavailableError(f"open positions unknown: {error}") from error


def get_open_orders() -> list[dict[str, Any]]:
    try:
        return mt5_tools.get_orders()
    except RuntimeError as error:
        raise PortfolioUnavailableError(f"open orders unknown: {error}") from error
