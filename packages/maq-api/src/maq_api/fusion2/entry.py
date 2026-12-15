"""Versioned entry semantics ``techi-entry-exec/2``. Pure; used by the shadow ledger only.

The baseline PAPER engine (``techi-paper-entry/1``) always enters at the market quote, whatever entry type the
representative answer proposed (the audit found 7 LIMIT proposals executed that way). That behaviour is kept and
now recorded (``baseline_semantics``). Here a LIMIT plan is a LIMIT plan:

* BUY LIMIT triggers when an observed ASK is at or below the limit; SELL LIMIT when an observed BID is at or above
  it. The fill price is the limit itself: never better, so no unproven improvement is credited.
* Only a fresh quote whose market time is after the plan was armed counts. Nothing is inferred between two
  observations; a gap longer than ``MAX_GAP`` marks the plan's coverage incomplete.
* A LIMIT that would already be marketable when it is armed is refused (``limit_already_marketable``): it is not
  converted into a MARKET order.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.fusion2.contracts import EntryPlan, finite
from maq_api.fusion2.position_manager import Quote

EXECUTION: Final = "techi-entry-exec/2"
BASELINE: Final = "techi-paper-entry/1"
MAX_GAP: Final = timedelta(seconds=10)  # the monitor reads about every 2 s


@dataclass(frozen=True)
class Check:
    state: str  # wait | trigger | reject | expire | invalidate
    reason: str | None = None
    fill_price: float | None = None


def proposed_entry(signal: Mapping[str, Any] | None) -> tuple[str, float | None] | str:
    """(MARKET | LIMIT, price) of an agent answer, or why it is unusable. Nothing is defaulted to MARKET."""
    entry = (signal or {}).get("entry")
    if not isinstance(entry, Mapping):
        return "entry_missing"
    kind = str(entry.get("type") or "").lower()
    if kind == "market":
        return "MARKET", None
    if kind != "limit":
        return "entry_type_unknown"
    price = finite(entry.get("price"))
    return ("LIMIT", price) if price is not None and price > 0 else "limit_without_price"


def baseline_semantics(signal: Mapping[str, Any] | None) -> dict[str, Any]:
    """Record only: what was proposed and what the v1 engine does with it."""
    proposed = proposed_entry(signal)
    kind = proposed if isinstance(proposed, str) else proposed[0].lower()
    return {"engine": BASELINE, "proposed_type": kind, "executed_as": "market",
            "matches_proposal": kind == "market"}  # fmt: skip


def entry_side(side: str, quote: Quote) -> float:
    return quote.ask if side == "BUY" else quote.bid


def check_arm(plan: EntryPlan, quote: Quote) -> Check:
    """May a validated plan be armed at this quote?"""
    early = _bounds(plan, quote)
    if early is not None:
        return early
    if plan.entry_type == "LIMIT":
        assert plan.entry_price is not None
        market = entry_side(plan.side, quote)
        marketable = (
            market <= plan.entry_price if plan.side == "BUY" else market >= plan.entry_price
        )
        if marketable:
            return Check("reject", "limit_already_marketable")
    return Check("wait")


def _bounds(plan: EntryPlan, quote: Quote) -> Check | None:
    if quote.at >= plan.valid_until:
        return Check("expire", "plan_expired")
    if plan.invalidation_price is not None:
        # the side a position of this plan would be closed on
        price = quote.exit_price(plan.side)
        broken = (
            price <= plan.invalidation_price
            if plan.side == "BUY"
            else price >= plan.invalidation_price
        )
        if broken:
            return Check("invalidate", "invalidation_price_reached")
    return None


def observe(plan: EntryPlan, armed_at: datetime, quote: Quote) -> Check:
    """One fresh observation of an armed plan."""
    early = _bounds(plan, quote)
    if early is not None:
        return early
    if quote.at < plan.valid_from or quote.quote_time is None or quote.quote_time <= armed_at:
        return Check("wait", "quote_not_after_arming")
    market = entry_side(plan.side, quote)
    if plan.entry_type == "LIMIT":
        assert plan.entry_price is not None
        touched = market <= plan.entry_price if plan.side == "BUY" else market >= plan.entry_price
        if not touched:
            return Check("wait")
        fill = plan.entry_price
    else:
        fill = market
    if plan.max_spread is not None and quote.ask - quote.bid > plan.max_spread:
        return Check("wait", "spread_above_plan_limit")
    return Check("trigger", fill_price=fill)
