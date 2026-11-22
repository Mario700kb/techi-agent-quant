"""The Binance feed in the shape the PAPER and analysis code read (Phase 3.5).

``signal_paper`` reads a market through ``snapshot.quotes``, ``snapshot.specs``,
``snapshot.account.currency`` and ``verdict()`` (the MT5 monitor's interface). ``CryptoMarket``
offers the same for the Binance Spot public feed, so the crypto PAPER ledger runs the same
checks as the MT5 one: fresh quotes only, ATR and current bars, stop distance, reward/risk,
sizing at most 1 % at the stop. Spot sizing: one unit is one coin (contract size 1), a tick is
worth ``tick_size`` in the quote currency, and only USDT-quoted symbols are traded (the crypto
PAPER ledger is kept in USDT).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from maq_api.services.binance_feed import BinanceFeed
from maq_api.services.freshness import Verdict
from maq_markets.binance import SymbolRules

LEDGER_CURRENCY = "USDT"


@dataclass
class CryptoQuoteView:
    bid: float
    ask: float
    broker_symbol: str
    quote_time: datetime
    observed_at: datetime
    error: str | None = None


def spot_spec(rule: SymbolRules) -> dict[str, Any] | None:
    """A spec dict (the MT5 spec's keys) for a TRADING, USDT-quoted Binance Spot symbol."""
    if rule.quote_asset != LEDGER_CURRENCY or not rule.tick_size or not rule.step_size:
        return None
    tick = float(rule.tick_size)
    digits = max(0, round(-math.log10(tick)))
    step = float(rule.step_size)
    max_qty = rule.filters.get("LOT_SIZE", {}).get("maxQty")
    return {
        "symbol": rule.symbol, "digits": digits, "point": tick, "tick_size": tick,
        "tick_value": tick, "contract_size": 1.0, "volume_step": step,
        "volume_min": max(float(rule.min_qty or 0.0), step),
        "volume_max": float(max_qty) if max_qty else 1_000_000.0,
        "stops_level": 0, "currency_profit": rule.quote_asset, "currency_base": rule.base_asset,
        "min_notional": float(rule.min_notional or 0.0), "status": rule.status,
    }  # fmt: skip


class _Snapshot:
    def __init__(self, feed: BinanceFeed) -> None:
        self._feed = feed
        self.account = SimpleNamespace(
            currency=LEDGER_CURRENCY, kind=SimpleNamespace(value="paper")
        )

    @property
    def quotes(self) -> dict[str, CryptoQuoteView]:
        return {s: CryptoQuoteView(q.bid, q.ask, s, q.time, q.time)
                for s, q in self._feed.snapshot.quotes.items()}  # fmt: skip

    @property
    def specs(self) -> dict[str, dict[str, Any]]:
        out = {}
        for symbol, rule in self._feed.snapshot.rules.items():
            spec = spot_spec(rule)
            if spec is not None:
                out[symbol] = spec
        return out


class CryptoMarket:
    """Read-only view of the Binance feed for the crypto PAPER ledger and the analysis."""

    def __init__(self, feed: BinanceFeed) -> None:
        self.feed = feed
        self.snapshot = _Snapshot(feed)

    def handles(self, instrument: str) -> bool:
        return instrument.upper() in self.feed.symbols

    def verdict(self, instrument: str, *, now: datetime | None = None) -> Verdict:
        return self.feed.verdict(instrument, now=now)

    def threshold(self, instrument: str) -> int:
        return self.feed.threshold(instrument)
