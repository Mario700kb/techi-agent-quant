"""Cost evidence of one recorded PAPER trade. Derived on read; a recorded result is never rewritten.

The spread is inside the recorded prices (entry on the opening side, exit on the closing side), so it is shown but
never subtracted again. What the ledger did not record is ``None`` with a name in ``missing``; nothing is guessed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.fusion2.contracts import finite

SCHEMA: Final = "techi-trade-costs/1"
STALE_EXIT_QUOTE_SECONDS: Final = 10.0
EXCLUDED: Final = frozenset({"sizing_error"})
# v03.24.0: every new PAPER trade and virtual position names the cost model it was recorded under
BASELINE_MODEL: Final = "techi-paper-cost/1"
SHADOW_MODEL: Final = "techi-shadow-cost/1"
ROLLOVER: Final = ZoneInfo("America/New_York")  # the broker day ends at 17:00 New York


def crosses_rollover(opened: datetime, closed: datetime) -> bool:
    """Whether a position was held over a daily rollover (only then can a swap exist)."""
    shift = timedelta(hours=7)  # 17:00 New York becomes midnight
    return (opened.astimezone(ROLLOVER).replace(tzinfo=None) + shift).date() < (
        closed.astimezone(ROLLOVER).replace(tzinfo=None) + shift).date()  # fmt: skip


def entry_record(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
    """Record only: the cost model of a new baseline trade and the executable quote its decision was made on."""
    tick = (snapshot or {}).get("tick")
    bid, ask = (finite(tick.get("bid")), finite(tick.get("ask"))) if isinstance(tick, Mapping) else (None, None)
    quote = {"bid": bid, "ask": ask, "at": tick.get("time")} if isinstance(tick, Mapping) and bid and ask else None
    return {"cost_model": BASELINE_MODEL, "decision_quote": quote}


def components(facts: Mapping[str, Any], crossed: bool | None, close_reason: str | None) -> dict[str, str]:
    """What each cost component rests on: observed | configured | modelled | unknown | not_applicable."""
    model = (facts.get("entry_semantics") or {}).get("cost_model") or facts.get("cost_model")
    return {
        "spread": "observed" if finite(facts.get("spread_at_entry")) is not None else "unknown",
        # filled at the observed executable quote: an assumption about a real order, not a measurement of one
        "entry_slippage": "modelled" if model else "unknown",
        "exit_slippage": "observed" if finite(facts.get("exit_slippage")) is not None
        else "modelled" if model and close_reason in ("expired", "opposite_signal", "kill_switch") else "unknown",
        "commission": "observed" if finite(facts.get("fees")) is not None
        else "configured" if finite(facts.get("commission_per_lot")) is not None else "unknown",
        "swap": "not_applicable" if crossed is False else "unknown",
    }  # fmt: skip


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def overrun_cause(details: Mapping[str, Any], reason: str | None) -> str | None:
    """Why a stop-loss exit lost more than planned, as far as the record proves it.

    The exit uses the first OBSERVED price at or beyond the stop, so a polled stop is hit at the level or worse,
    never better. A price gap and the movement between two polls cannot be told apart without every tick."""
    slippage = finite(details.get("exit_slippage"))
    if reason != "stop_loss" or slippage is None:
        return None
    if slippage <= 0:
        return "none"
    evidence = details.get("exit_evidence")
    if not isinstance(evidence, Mapping):
        return "unknown_no_exit_evidence"
    if evidence.get("server_changed") is True:
        return "quote_source_changed"
    read, quoted = _time(evidence.get("read_at")), _time(evidence.get("quote_time"))
    if read is None or quoted is None:
        return "unknown_no_quote_time"
    if (read - quoted).total_seconds() > STALE_EXIT_QUOTE_SECONDS:
        return "old_quote"
    return "gap_or_move_between_polls"


def breakdown(*, side: str, volume: float, profit: float | None, risk_money: float | None, close_reason: str | None,
              details: Mapping[str, Any] | None, opened_at: datetime | None = None,
              closed_at: datetime | None = None, entry_price: float | None = None) -> dict[str, Any]:  # fmt: skip
    """Gross, costs, net and realized R of a closed trade, with every missing piece named."""
    facts = details or {}
    missing: list[str] = []
    tick_size, tick_value = finite(facts.get("tick_size")), finite(facts.get("tick_value_used"))
    per_price = tick_value / tick_size * volume if tick_size and tick_value else None
    spread = finite(facts.get("spread_at_entry"))
    slippage = finite(facts.get("exit_slippage"))
    fees = finite(facts.get("fees"))
    per_lot = finite(facts.get("commission_per_lot"))
    if per_price is None:
        missing.append("tick_value")
    if spread is None:
        missing.append("spread_at_entry")
    if slippage is None:
        missing.append("exit_slippage")  # recorded only for stop loss and take profit exits
    if not per_lot and fees is None:
        missing.append("commission")  # configured as 0: an assumption, no broker statement
    crossed = crosses_rollover(opened_at, closed_at) if opened_at and closed_at else None
    missing.append("entry_slippage")  # never measured at a broker
    if crossed is not False:  # closed before the daily rollover: no swap can exist
        missing.append("swap")
    decided = (facts.get("entry_semantics") or {}).get("decision_quote") or {}
    reference = finite(decided.get("ask" if side == "BUY" else "bid"))
    moved = None  # the price move between the quote the AI saw and the entry; positive = worse
    if reference is not None and entry_price is not None and per_price:
        moved = round((entry_price - reference) * (1 if side == "BUY" else -1) * per_price, 2)
    if facts.get("profit_unknown"):
        profit = None
        missing.append("profit")
    risk = risk_money if risk_money and risk_money > 0 else None
    charged = fees or 0.0
    # v1 sizes with the commission but does not deduct it from the MT5 result: shown, not repaired
    omitted = per_lot * volume if per_lot and fees is None else 0.0
    overrun = (
        slippage * per_price
        if slippage is not None and per_price is not None and slippage > 0
        else None
    )
    return {
        "schema": SCHEMA, "side": side,
        "gross": round(profit + charged, 2) if profit is not None else None,
        "recorded_costs": round(charged, 2),
        "net_recorded": round(profit, 2) if profit is not None else None,
        "commission_not_deducted": round(omitted, 2),
        "spread_cost_included": round(spread * per_price, 2) if spread is not None and per_price else None,
        "exit_slippage_money": round(slippage * per_price, 2) if slippage is not None and per_price else None,
        "initial_risk": risk,
        "realized_r": round(profit / risk, 4) if profit is not None and risk else None,
        "stop_overrun_money": round(overrun, 2) if overrun is not None and close_reason == "stop_loss" else None,
        "stop_overrun_cause": overrun_cause(facts, close_reason),
        "missing": missing, "complete": not missing,
        "cost_model": (facts.get("entry_semantics") or {}).get("cost_model") or facts.get("cost_model"),
        "basis": components(facts, crossed, close_reason), "decision_to_entry_money": moved,
    }  # fmt: skip


def coverage(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """How many of the trades have each cost component, and the stop overruns by proven cause."""
    items = list(rows)
    missing = Counter(name for r in items for name in r["missing"])
    causes = Counter(r["stop_overrun_cause"] for r in items if r["stop_overrun_cause"])
    n = len(items)
    parts = (
        "tick_value",
        "spread_at_entry",
        "exit_slippage",
        "commission",
        "entry_slippage",
        "swap",
        "profit",
    )
    return {"trades": n, "recorded": {p: n - missing.get(p, 0) for p in parts},
            "stop_overrun_causes": dict(causes),
            "basis": {part: dict(Counter(r["basis"][part] for r in items))
                      for part in ("spread", "entry_slippage", "exit_slippage", "commission", "swap")},
            "decision_to_entry": {"trades": sum(r["decision_to_entry_money"] is not None for r in items),
                                  "money": round(sum(r["decision_to_entry_money"] or 0.0 for r in items), 2)},
            "stop_overrun_money": round(sum(r["stop_overrun_money"] or 0.0 for r in items), 2),
            "note": "A stop loss is an exit rule, not a guaranteed maximum loss."}  # fmt: skip
