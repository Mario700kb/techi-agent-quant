"""Trade history loader."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tools.mt5_import import load_mt5

mt5 = load_mt5()  # the real package, or a stand-in that raises on first use


def get_deals_today() -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    deals = mt5.history_deals_get(start, now)
    if deals is None:
        return []
    return [deal._asdict() for deal in deals]
