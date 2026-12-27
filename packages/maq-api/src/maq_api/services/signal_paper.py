"""Paper trading from approved real AI signals (plan step 3). Never a broker order.

* **Open.** A real (paid, not simulated) analysis whose final signal is BUY/SELL after fusion
  (quorum included) and the risk layer opens one paper position: entry at the live DEMO quote
  (ask for BUY, bid for SELL) when it is FRESH, stop loss / take profit from the signal's pips,
  a volume sized so the stop loses ``min(signal risk, per_trade_risk)`` of the paper balance,
  floored to the symbol's step. No fresh quote, no stop, or a size below the minimum lot means
  no position (the reason is recorded).
* **One position per instrument.** The same direction again is skipped; the opposite direction
  closes the open position at the current price (``opposite_signal``) and opens the new one.
* **Close.** A background job checks open positions against live FRESH quotes: BUY closes at
  the bid, SELL at the ask, on the stop loss, the take profit or the time limit (the signal's
  ``ttl_minutes``, default 4 h). The observed price is used, so a gap is not hidden.
* Profit uses the symbol's tick value (account currency, a snapshot) and is simulated.
* **Point A/B/C (2026-11-18).** No ATR or bars that are no longer current at opening: no
  position. The stop is placed from the entry price of the opening moment and its distance is
  checked then (spread, ATR, broker stop level). The planned loss at the stop never exceeds
  1 % (hard cap): sizing uses the larger tick value, rounds the lot down, and refuses anything
  above the budget by either measure. Exit slippage is recorded separately.
* **The tick value is checked, never trusted alone (2026-11-18).** The terminal reported 0.1 for
  XAUUSD (contract 100, tick 0.01, where 1.0 is right; a real 0.01-lot deal confirmed it), which
  sized a "1 %" position at ~9 %. Where the profit currency (or, for USDxxx pairs, the base) is
  the account currency, the value is recomputed as ``tick_size x contract_size`` (/ price). When
  the reported value differs by more than 10 %, the larger of the two is used (the smaller
  volume) and the position records it (operator decision 2026-11-18; the 0.01-lot DEMO deal
  confirmed the contract value for XAUUSD). After sizing, the loss at the stop is recomputed
  from the contract size and must stay within the risk budget. Positions sized before
  this check are closed as ``sizing_error`` and left out of every statistic.
* **Own risk ledger (F17-B1, 2026-11-19).** ``risk_state`` is the PAPER account's balance, today's
  paper trades and P&L, open positions and risk, and drawdown; every risk guard of the analysis
  path reads it. Trades placed by hand on the MT5 DEMO account never enter a PAPER decision.
* **Two ledgers (Phase 3.5, operator decisions 2026-11-22).** ``engine`` separates the MT5 PAPER
  ledger (``mt5``, every position before 3.5) from the crypto one (``binance_spot``): each has its
  own 10,000 balance (USD / USDT) and its own risk state. Crypto positions follow Binance Spot:
  **long only** (a SELL closes an open BUY or opens nothing), never more than the free cash (no
  leverage), at least the symbol's minimum order value, and Binance's 0.1 % taker fee on each
  side is charged in the result and counted in the reward/risk check.
* **Structure stop (F17-B3, 2026-11-19).** ``structure_stop`` widens a stop that sits inside the
  nearest intact swing (SELL: high above, BUY: low below) to the swing plus a buffer, so the
  size shrinks; too far (ATR cap) or too little reward means no position. Both the proposed and
  the used stop are recorded.
* **Grid and margin (v03.4.8).** The symbol's volume grid and tick must be valid (never a default
  grid); the size is rounded down in integer steps and never raised to the minimum lot. An MT5
  position must fit the PAPER free margin (``PAPER_MARGIN_MODEL``: broker contract size, fresh
  quote and fresh account leverage capped at 1:200; existing positions' risk and margin count;
  ``pre_trade.max_margin_usage``). Refusals carry a ``RefusalCode`` (``Refusal.code``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from maq_api.db.models import SignalPaperTrade
from maq_api.market_provenance import quote_provenance, server_clause
from maq_api.services.events import EventRecorder
from maq_api.status import EventCategory, Severity
from maq_risk.sizing import (
    RefusalCode,
    SizingRefused,
    VolumeGrid,
    check_margin,
    contract_margin,
    floor_to_step,
    positive_field,
)

log = logging.getLogger(__name__)

INITIAL_BALANCE = 10_000.0  # the paper account (USD-like; profits use the symbol's tick value)
DEFAULT_TTL_MINUTES = 240
MAX_TTL_MINUTES = 1_440
DEFAULT_RISK_FRACTION = 0.01
SIZING_VERSION = 2
TICK_VALUE_TOLERANCE = 0.10  # reported vs contract-derived tick value
MAX_RISK_FRACTION = 0.01  # absolute: the planned loss at the stop never exceeds 1 % (2026-11-18)
RISK_EPSILON = 1e-9  # float noise only; no tolerance above the budget
EXCLUDED_REASONS = frozenset({"sizing_error"})
MT5 = "mt5"
BINANCE_SPOT = "binance_spot"
# crypto plan phase 2: the trend ensemble alone and with the AI veto (crypto_strategy)
BINANCE_RULE = "binance_rule"
BINANCE_VETO = "binance_veto"
CRYPTO_LEDGERS = (BINANCE_SPOT, BINANCE_RULE, BINANCE_VETO)
SPOT_FEE_RATE = 0.001  # Binance Spot taker fee per side (0.1 %), charged on entry and exit


def _now() -> datetime:
    return datetime.now(UTC)


def pip_size(spec: dict[str, Any]) -> float:
    """The legacy convention (risk/position_sizer.py): 10 points on 3/5-digit symbols."""
    from maq_api.services.stops import pip_size as _pip

    return _pip(int(spec.get("digits", 5)), float(spec.get("point", 0.00001)))


def money(spec: dict[str, Any], price_move: float, volume: float,
          tick_value: float | None = None) -> float | None:  # fmt: skip
    """``price_move`` in money for ``volume`` lots; ``tick_value`` overrides the spec's (checked)."""
    tick_size = float(spec.get("tick_size") or 0)
    value = float(tick_value if tick_value is not None else spec.get("tick_value") or 0)
    if tick_size <= 0 or value <= 0:
        return None
    return price_move / tick_size * value * volume


def contract_tick_value(spec: dict[str, Any], account_currency: str | None,
                        price: float) -> float | None:  # fmt: skip
    """``tick_size x contract_size`` in the account currency, when that can be derived."""
    tick_size, contract = float(spec.get("tick_size") or 0), float(spec.get("contract_size") or 0)
    acct = (account_currency or "").upper()
    if tick_size <= 0 or contract <= 0 or not acct:
        return None
    if str(spec.get("currency_profit") or "").upper() == acct:
        return tick_size * contract
    if str(spec.get("currency_base") or "").upper() == acct and price > 0:
        return tick_size * contract / price  # e.g. USDJPY on a USD account
    return None


def checked_tick_value(spec: dict[str, Any], account_currency: str | None,
                       price: float) -> tuple[float | None, str | None, dict[str, Any]]:  # fmt: skip
    """(tick value to use, why none, the facts). A reported value that contradicts the contract
    by more than ``TICK_VALUE_TOLERANCE`` is not trusted: the larger of the two is used, which
    gives the smaller volume, and ``tick_value_source`` says so."""
    reported = float(spec.get("tick_value") or 0) or None
    derived = contract_tick_value(spec, account_currency, price)
    facts: dict[str, Any] = {"contract_size": spec.get("contract_size"),
                             "tick_size": spec.get("tick_size"), "tick_value_reported": reported,
                             "tick_value_contract": derived}  # fmt: skip
    if derived is None:
        facts["tick_value_source"] = "reported (not checkable)"
        return (reported, None, facts) if reported else (None, "no tick value", facts)
    if reported is None:
        facts["tick_value_source"] = "contract (none reported)"
        return derived, None, facts
    # Always the larger value (the smaller volume), so the planned risk stays within the budget
    # by both measures (2026-11-18, point C).
    used = max(reported, derived)
    which = "reported" if used == reported else "contract"
    if abs(reported - derived) / derived > TICK_VALUE_TOLERANCE:
        facts["tick_value_source"] = (f"{which}: max of reported {reported:g} and contract "
                                      f"{derived:g} (inconsistent by more than 10 %)")  # fmt: skip
    else:
        facts["tick_value_source"] = (f"{which}: max of reported {reported:g} and contract "
                                      f"{derived:g}")  # fmt: skip
    return used, None, facts


def _account_currency(monitor: Any) -> str | None:
    account = getattr(monitor.snapshot, "account", None)
    return getattr(account, "currency", None)


def _trade_tick_value(trade: SignalPaperTrade) -> float | None:
    value = (trade.details or {}).get("tick_value_used")
    return float(value) if isinstance(value, int | float) and value > 0 else None


def balance(session: Session, engine: str = MT5) -> float:
    # F-6: SQL "NOT IN" is NULL for a NULL close_reason; count such a row as every view does.
    realized = session.scalar(select(func.sum(SignalPaperTrade.profit)).where(
        SignalPaperTrade.engine == engine, SignalPaperTrade.status == "closed",
        or_(SignalPaperTrade.close_reason.is_(None),
            SignalPaperTrade.close_reason.not_in(EXCLUDED_REASONS)))) or 0.0  # fmt: skip
    return INITIAL_BALANCE + float(realized)


def risk_state(session: Session, now: datetime | None = None,
               engine: str = MT5) -> dict[str, Any]:  # fmt: skip
    """The PAPER account's own risk state (F17-B1, operator decision 2026-11-19).

    Built only from ``signal_paper_trades``: trades placed by hand on the MT5 DEMO account never
    enter it. The day is the UTC day. ``pnl_today`` is the P&L realized today (closed paper
    trades), relative to the balance at the start of the day; open positions count through
    ``open_risk`` (their planned loss at the stop). The drawdown is the larger of the fall from
    the peak balance and the fall from the initial balance. Positions closed as
    ``sizing_error`` are left out, as in every statistic.
    """
    now = now or _now()
    day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = [t for t in session.scalars(select(SignalPaperTrade)
                                       .where(SignalPaperTrade.engine == engine)
                                       .order_by(SignalPaperTrade.opened_at))
            if t.close_reason not in EXCLUDED_REASONS]  # fmt: skip
    closed = sorted((t for t in rows if t.status == "closed" and t.closed_at is not None),
                    key=lambda t: _aware(t.closed_at))  # type: ignore[arg-type]  # fmt: skip
    running = peak = INITIAL_BALANCE
    start_of_day = INITIAL_BALANCE
    pnl_today = 0.0
    for trade in closed:
        profit = float(trade.profit or 0.0)
        if _aware(trade.closed_at) < day:  # type: ignore[arg-type]
            start_of_day += profit
        else:
            pnl_today += profit
        running += profit
        peak = max(peak, running)
    current = running
    opened_today = [t for t in rows if _aware(t.opened_at) >= day]
    open_rows = [t for t in rows if t.status == "open"]
    open_risk = sum(float(t.risk_money or 0.0) for t in open_rows)
    drawdown = max((peak - current) / peak if peak > 0 else 0.0,
                   (INITIAL_BALANCE - current) / INITIAL_BALANCE)  # fmt: skip
    return {
        "source": "paper ledger",
        "engine": engine,
        "open_notional": round(sum(float(t.entry_price) * float(t.volume) for t in open_rows), 2),
        "day": day.date().isoformat(),
        "balance": round(current, 2),
        "start_balance": round(start_of_day, 2),
        "pnl_today": round(pnl_today, 2),
        "pnl_today_fraction": pnl_today / start_of_day if start_of_day > 0 else None,
        "trades_today": len(opened_today),
        "volume_today": round(sum(float(t.volume) for t in opened_today), 8),
        "open_positions": len(open_rows),
        "open_risk": round(open_risk, 2),
        "open_risk_fraction": open_risk / current if current > 0 else None,
        "peak_balance": round(peak, 2),
        "drawdown": max(drawdown, 0.0),
        "positions": [{"symbol": t.instrument, "type": 0 if t.side == "BUY" else 1,
                       "volume": t.volume} for t in open_rows],
    }  # fmt: skip


def open_positions_view(session: Session, engine: str = MT5) -> list[dict[str, Any]]:
    """The open PAPER positions as the research agents see them (F18-C1, F17 audit matrix #3).

    The snapshot used to carry only their number; 13 GPT HOLDs cited an unknown position. Facts
    only (side, entry, stop, target, size, times), no advice; ``sizing_error`` rows are left out.
    """
    rows = session.scalars(
        select(SignalPaperTrade)
        .where(SignalPaperTrade.status == "open", SignalPaperTrade.engine == engine)
        .order_by(SignalPaperTrade.opened_at)
    )
    return [
        {
            "symbol": t.instrument,
            "side": t.side,
            "entry_price": t.entry_price,
            "stop_loss": t.stop_loss,
            "take_profit": t.take_profit,
            "volume": t.volume,
            "opened_at": _aware(t.opened_at).isoformat(),
            "expires_at": _aware(t.expires_at).isoformat(),
        }
        for t in rows
        if t.close_reason not in EXCLUDED_REASONS
    ]


def account_checks(state: dict[str, Any], account_level: dict[str, Any], new_trade_risk: float,
                   daily_loss_limit: float | None = None) -> tuple[list[str], float]:  # fmt: skip
    """Worst-case daily loss, drawdown hard stop, open-risk cap and throttle (F17-B1).

    Worst-case daily loss: today's realized P&L minus the planned loss at the stop of every open
    position and of the new one must stay within ``daily_loss_limit`` of the balance at the
    start of the day, so a new position can never take the day past the limit (slippage aside).
    Returns the reasons a new position is refused and the size multiplier of the throttle.
    """
    notes: list[str] = []
    if daily_loss_limit is not None:
        start = float(state.get("start_balance") or 0.0)
        balance_now = float(state.get("balance") or 0.0)
        if start <= 0:
            notes.append("daily_loss_limit_unchecked:no_balance")
        else:
            worst = (float(state.get("pnl_today") or 0.0) - float(state.get("open_risk") or 0.0)
                     - new_trade_risk * balance_now)  # fmt: skip
            if worst / start < -abs(float(daily_loss_limit)) - RISK_EPSILON:
                notes.append("daily_loss_limit_would_be_exceeded")
    drawdown = float(state.get("drawdown") or 0.0)
    max_drawdown = account_level.get("max_drawdown")
    if max_drawdown is not None and drawdown >= float(max_drawdown):
        notes.append("max_drawdown_reached")
    max_open = account_level.get("max_open_risk")
    open_fraction = state.get("open_risk_fraction")
    if max_open is not None:
        if open_fraction is None:
            notes.append("max_open_risk_unchecked:no_balance")
        elif float(open_fraction) + new_trade_risk > float(max_open) + RISK_EPSILON:
            notes.append("max_open_risk_reached")
    multiplier = 1.0
    throttle = account_level.get("drawdown_throttle") or {}
    for level in sorted(throttle, key=float):
        if drawdown >= float(level):
            multiplier = min(multiplier, float(throttle[level]))
    if multiplier <= 0:  # no risk is left: a refusal, never a fraction of 0 that the sizing would read as "not given"
        notes.append("drawdown_throttle_zero")
    return notes, multiplier


def _fresh_quote(monitor: Any, instrument: str) -> tuple[float, float, str | None] | None:
    from maq_api.services.freshness import Freshness

    quote = monitor.snapshot.quotes.get(instrument)
    if quote is None or not quote.bid or not quote.ask:
        return None
    if monitor.verdict(instrument).state is not Freshness.FRESH:
        return None
    return float(quote.bid), float(quote.ask), quote.broker_symbol


def _quote_evidence(monitor: Any, instrument: str, now: datetime, bid: float,
                    ask: float) -> dict[str, Any]:  # fmt: skip
    """The facts of the quote an exit was decided on (F18-C1): the poll's or the decision's ``now``, when the quote was
    read, the broker quote time and when the monitor observed it (the MarketSnapshot row)."""
    quote = monitor.snapshot.quotes.get(instrument)

    def iso(value: Any) -> str | None:
        return _aware(value).isoformat() if isinstance(value, datetime) else None

    evidence: dict[str, Any] = {
        "poll_now": now.isoformat(), "read_at": datetime.now(UTC).isoformat(),
        "quote_time": iso(getattr(quote, "quote_time", None)),
        "quote_observed_at": iso(getattr(quote, "observed_at", None)), "bid": bid, "ask": ask,
    }  # fmt: skip
    provenance = quote_provenance(monitor, instrument)
    if provenance is not None:  # v03.4.8 F-06: the broker account that priced the exit
        evidence["quote_provenance"] = provenance
    return evidence


def _record(recorder: EventRecorder, session: Session, code: str, message: str,
            details: dict[str, Any], severity: Severity = Severity.INFO) -> None:  # fmt: skip
    recorder.record(session, EventCategory.ANALYSIS, severity, code, message, details=details)


def _close(session: Session, recorder: EventRecorder, trade: SignalPaperTrade, price: float,
           reason: str, spec: dict[str, Any] | None, now: datetime,
           evidence: dict[str, Any] | None = None) -> bool:  # fmt: skip
    """Close ``trade`` unless another session closed it first; returns whether this call closed it.

    F18-C1: a compare-and-set (``UPDATE ... WHERE id = ? AND status = 'open'``). ``paper_tick``
    and an opposite-signal decision run in different sessions; without the condition the later
    commit overwrote the earlier close (a double close). On PostgreSQL the second UPDATE waits for
    the first transaction and then finds the row closed; on SQLite writers are serialised.
    ``evidence`` (the poll and quote facts of the exit) is kept in ``details``.
    """
    direction = 1.0 if trade.side == "BUY" else -1.0
    details = {**(trade.details or {})}
    level = {"stop_loss": trade.stop_loss, "take_profit": trade.take_profit}.get(reason)
    if level is not None:  # price beyond the level when it was seen (positive = worse)
        slippage = (level - price) * direction
        details.update(exit_level=level, exit_slippage=round(slippage, 10))
    if evidence:
        exit_server = (evidence.get("quote_provenance") or {}).get("broker_server")
        entry_server = (details.get("quote_provenance") or {}).get("broker_server")
        if exit_server and entry_server:  # F-06: entered on one broker, priced out on another
            evidence = {**evidence, "server_changed": exit_server != entry_server}
        details["exit_evidence"] = evidence
    profit: float | None
    if reason in EXCLUDED_REASONS:
        profit = 0.0  # never counted: the size was wrong
    else:
        profit = money(spec or {}, (price - trade.entry_price) * direction, trade.volume,
                       _trade_tick_value(trade))  # fmt: skip
    if profit is None:
        profit = 0.0
        details["profit_unknown"] = "no tick value"
    fee_rate = float(details.get("fee_rate") or 0.0)
    if fee_rate > 0 and reason not in EXCLUDED_REASONS:  # Binance Spot: taker fee on both sides
        fees = fee_rate * (float(trade.entry_price) + price) * float(trade.volume)
        details["fees"] = round(fees, 8)
        profit -= fees
    session.flush()  # pending changes of this row first (last price), then the conditional close
    result = session.execute(
        update(SignalPaperTrade)
        .where(SignalPaperTrade.id == trade.id, SignalPaperTrade.status == "open")
        .values(status="closed", exit_price=price, closed_at=now, close_reason=reason,
                last_price=price, last_checked_at=now, profit=profit, details=details)
        .execution_options(synchronize_session=False)
    )  # fmt: skip
    session.refresh(trade)
    if result.rowcount != 1:  # type: ignore[attr-defined]
        log.warning("paper trade %s was already closed (%s); not closed again as %s",
                    trade.id, trade.close_reason, reason)  # fmt: skip
        return False
    _record(recorder, session, "paper_trade_closed",
            f"PAPER {trade.side} {trade.instrument} closed ({reason}) at {price:g}: "
            f"{trade.profit:+.2f}", {"trade_id": trade.id, "reason": reason,
                                     "profit": round(trade.profit or 0.0, 2)})  # fmt: skip
    return True


DEFAULT_ENTRY_CHECKS: dict[str, Any] = {"require_take_profit": True, "min_reward_risk": 1.0,
                                        "commission_per_lot": 0.0}  # fmt: skip


#: ``entry_rules.min_stop_loss_pips`` of a side on which every stop would be refused at the snapshot's quote
NOT_TRADEABLE: Final = "not_tradeable"


def closest_stop(spread: float, atr_value: float, stops_level: Any, point: Any) -> float:
    """The closest a stop may sit to the entry before the swing rule, in price: a closer one is refused."""
    from maq_api.services.stops import minimum_distance

    return max(minimum_distance(spread, atr_value), float(stops_level or 0) * float(point or 0))


def closest_stops(bid: float, ask: float, atr_value: float | None, bars: list[dict[str, Any]] | None,
                  structure_cfg: dict[str, Any] | None, *, stops_level: Any = 0, point: Any = 0,
                  engine: str = MT5) -> dict[str, float | None]:  # fmt: skip
    """The closest stop distance of each side that the entry would keep as it is at this quote, from the entry's own two
    checks (``closest_stop``, ``structure_stop``); None when that side has no valid stop now. For the agents only: the
    entry computes both again at its own price. Spot is long only, so it states BUY."""
    if not atr_value or atr_value <= 0:
        return {}
    spread = max(ask - bid, 0.0)
    minimum = closest_stop(spread, atr_value, stops_level, point)
    out: dict[str, float | None] = {}
    for side, entry in (("BUY", ask), ("SELL", bid))[: 1 if engine == BINANCE_SPOT else 2]:
        kept = structure_stop(side, entry, minimum, spread, atr_value, bars, structure_cfg)
        if kept is None:  # no swing rule or no bars: the general minimum
            out[side] = minimum
        else:
            out[side] = None if isinstance(kept, str) else float(kept["used_distance"])
    return out


def stated_rules(structure_cfg: dict[str, Any] | None, entry_cfg: dict[str, Any] | None,
                 units: dict[str, Any], *, engine: str = MT5, price: float = 0.0,
                 closest: dict[str, float | None] | None = None) -> dict[str, Any]:  # fmt: skip
    """The limits ``open_from_signal`` applies with these settings, for the agents' snapshot. Read from the same values and
    defaults as the checks, so the request never states a limit the entry does not have. ``units``: the snapshot's
    ``stop_units``; ``closest``: ``closest_stops`` at the snapshot's quote."""
    checks = {**DEFAULT_ENTRY_CHECKS, **(entry_cfg or {})}
    farthest = float(structure_cfg.get("max_stop_atr", 3.0)) if structure_cfg and structure_cfg.get("enabled") else None
    commission = max(float(checks.get("commission_per_lot") or 0.0), 0.0)
    if engine == BINANCE_SPOT:  # as in ``sized_entry``: the taker fee on both sides, at this price
        commission = max(commission, 2 * SPOT_FEE_RATE * price)
    atr_value, pip = units.get("atr14_price"), units.get("pip_size")
    limit = (
        math.floor(farthest * atr_value / pip + RISK_EPSILON)
        if farthest and atr_value and pip
        else None
    )

    def pips(distance: float | None) -> int | str:
        """Whole pips, rounded away from the entry; never above the farthest stop (a stop there is widened by less than a pip)."""
        if distance is None:
            return NOT_TRADEABLE
        needed = math.ceil(round(distance / float(pip or 1.0), 6))
        return needed if limit is None else min(needed, limit)

    return {
        "min_reward_risk": max(float(checks.get("min_reward_risk") or 1.0), 1.0),
        "max_stop_atr": farthest,
        "max_stop_loss_pips": limit,
        "min_stop_loss_pips": {side: pips(d) for side, d in closest.items()}
        if closest and pip
        else None,
        "commission_per_lot": round(commission, 10),
        "take_profit_required": bool(checks.get("require_take_profit", True)),
        "max_ttl_minutes": MAX_TTL_MINUTES,
    }


class Refusal(str):
    """Why no position was opened: the English reason (a ``str``, as before) plus ``code``.

    ``code`` is a ``maq_risk.sizing.RefusalCode`` value for the v03.4.8 sizing and margin
    refusals; since v03.24.1 (AF21-08) every refusal names one. ``facts``: the distances from the entry and the
    reward/risk that were compared, as far as they were known (record only). ``plans_refused``: the plans that were
    refused before this answer, by agent and code, when more than one agent's plan was tried (record only).
    """

    code: str | None
    facts: dict[str, float]
    plans_refused: list[dict[str, str | None]]

    def __new__(cls, text: str, code: str | None = None, facts: dict[str, float] | None = None) -> Refusal:
        value = super().__new__(cls, text)
        value.code, value.facts, value.plans_refused = code, dict(facts or {}), []
        return value


#: Refusals of ``sized_entry`` that concern the plan itself (its stop or its target). Only these let the next agreeing
#: agent's plan be tried: market, data, size and margin refusals are about the moment or the account, not the plan.
#: ``no_stop_loss`` cannot come from a leading plan while ``require_stop_loss`` is on: the risk guard turns that decision
#: into a HOLD before this point, and a HOLD tries nothing. It matters for the plans that follow.
PLAN_REFUSALS: Final = frozenset({
    "no_stop_loss", "no_take_profit", "stop_too_tight", "stop_too_far", "structure_stop_too_far",
    "target_not_a_price", "reward_risk_below_minimum",
})  # fmt: skip


def agreeing_plans(signals: list[dict[str, Any]], action: str, leading: str | None) -> list[dict[str, Any]]:
    """The other answers that voted ``action``, most confident first (call order decides a tie, as in the fusion)."""
    return sorted((s for s in signals if s.get("action") == action and s.get("model") != leading),
                  key=lambda s: -float(s.get("confidence") or 0.0))  # fmt: skip


def _with_plan(final_signal: dict[str, Any], plan: dict[str, Any], throttle: float = 1.0) -> dict[str, Any]:
    """The decision with another agreeing agent's stop, target, time limit and entry. The side, the symbol and the
    confidence stay the decision's. The drawdown throttle scales this agent's own risk fraction as it scaled the
    leading one, and the smaller of the two is used."""
    raw = plan.get("risk")
    own: dict[str, Any] = raw if isinstance(raw, dict) else {}
    risk = {**(final_signal.get("risk") or {}), "stop_loss_pips": own.get("stop_loss_pips"),
            "take_profit_pips": own.get("take_profit_pips")}  # fmt: skip
    wanted, allowed = _pips(own.get("risk_fraction_of_initial")), _pips(risk.get("risk_fraction_of_initial"))
    asked = [f for f in (allowed, wanted * throttle if wanted else None) if f]
    if asked:
        risk["risk_fraction_of_initial"] = min(asked)
    return {**final_signal, "risk": risk, "ttl_minutes": plan.get("ttl_minutes"), "entry": plan.get("entry")}


def _refused(error: SizingRefused) -> Refusal:
    return Refusal(f"{error.code.value}: {error.detail}", error.code.value)


#: PAPER margin model (v03.4.8). Inputs from the broker (gateway, read-only DEMO): the symbol's
#: ``contract_size``, ``currency_profit`` / ``currency_base``, the FRESH entry quote and the
#: account's ``leverage`` and ``currency`` (an account snapshot within ``stale_after_seconds``).
#: Not reported by the broker: ``margin_rate`` (MT5's Python API has no SymbolInfoMarginRate; the
#: spec's value, default 1.0, is used) and high-margin periods / volume tiers, which is why the
#: leverage is capped at ``PAPER_MAX_LEVERAGE`` (the Strategy Factory's conservative HMR 1:200).
PAPER_MARGIN_MODEL = "techi-paper-margin/1"
PAPER_MAX_LEVERAGE = 200


def _account_terms(monitor: Any, now: datetime) -> tuple[int, str] | SizingRefused:
    """(leverage, currency) of a FRESH broker account snapshot, or why not (fail closed)."""
    freshness = getattr(monitor, "account_freshness", None)
    if freshness is None:
        return SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE,
                             "the broker account snapshot cannot be dated")  # fmt: skip
    problem = freshness(now=now)
    if problem is not None:
        return problem if isinstance(problem, SizingRefused) else SizingRefused(
            RefusalCode.ACCOUNT_DATA_STALE, str(problem))  # fmt: skip
    account = getattr(monitor.snapshot, "account", None)
    leverage = getattr(account, "leverage", None)
    currency = str(getattr(account, "currency", "") or "").upper()
    if isinstance(leverage, bool) or not isinstance(leverage, int) or leverage < 1:
        return SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE,
                             f"the broker account reports no leverage ({leverage!r})")  # fmt: skip
    if not currency:
        return SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE,
                             "the broker account reports no currency")  # fmt: skip
    return leverage, currency


def paper_margin(spec: dict[str, Any], volume: float, price: float, *, leverage: int,
                 currency: str) -> tuple[float, dict[str, Any]]:  # fmt: skip
    """Initial margin of a PAPER position (``PAPER_MARGIN_MODEL``) and its inputs.

    ``volume x contract_size x price x margin_rate / min(leverage, PAPER_MAX_LEVERAGE)`` when the
    profit currency is the account currency (XAUUSD on USD: 0.01 lot = 1 oz, so 4,000 / 200 =
    20 per minimum lot at 4,000); without the price when only the base currency is (USDJPY).
    Anything else would need a conversion rate: refused. Raises ``SizingRefused``.
    """
    contract = positive_field(spec, "contract_size")
    raw_rate = spec.get("margin_rate")
    rate = 1.0 if raw_rate is None else positive_field(spec, "margin_rate")
    used = min(leverage, PAPER_MAX_LEVERAGE)
    acct = currency.upper()
    if str(spec.get("currency_profit") or "").upper() == acct:
        in_account = True
    elif str(spec.get("currency_base") or "").upper() == acct:
        in_account = False
    else:
        raise SizingRefused(RefusalCode.MARGIN_MODEL_UNSUPPORTED,
                            f"{spec.get('symbol') or 'the symbol'} is not quoted in or based on the "
                            f"account currency {acct}: no margin model without a conversion rate")  # fmt: skip
    margin = contract_margin(volume=volume, price=price, contract_size=contract, leverage=used,
                             margin_rate=rate, price_in_account_currency=in_account)  # fmt: skip
    return margin, {"margin_model": PAPER_MARGIN_MODEL, "margin_required": round(margin, 2),
                    "margin_leverage_account": leverage, "margin_leverage_used": used,
                    "margin_rate": rate,
                    "margin_rate_source": "spec" if raw_rate is not None else
                    "default 1.0 (not reported by the broker)",
                    "margin_price": price}  # fmt: skip


def _margin_check(session: Session, monitor: Any, spec: dict[str, Any], *, instrument: str,
                  volume: float, price: float, account: float, engine: str, now: datetime,
                  max_margin_usage: float | None) -> dict[str, Any] | Refusal:  # fmt: skip
    """The margin facts of a new MT5 PAPER position, or why it does not fit (fail closed).

    Free margin = paper balance - the planned loss at the stop of every other open position
    (the worst case, floating profit never counts) - the margin those positions hold. The open
    position on the same instrument is left out: an opposite signal closes it before this one
    opens, and the same side is refused anyway. With ``max_margin_usage`` the margin in use
    after the trade must also stay within that share of the same equity.
    """
    terms = _account_terms(monitor, now)
    if isinstance(terms, SizingRefused):
        return _refused(terms)
    leverage, currency = terms
    try:
        required, facts = paper_margin(spec, volume, price, leverage=leverage, currency=currency)
        used = open_risk = 0.0
        others = session.scalars(select(SignalPaperTrade).where(
            SignalPaperTrade.engine == engine, SignalPaperTrade.status == "open",
            SignalPaperTrade.instrument != instrument))  # fmt: skip
        for trade in others:
            if trade.close_reason in EXCLUDED_REASONS:
                continue
            held = (trade.details or {}).get("margin_required")
            if not isinstance(held, int | float) or isinstance(held, bool):
                other_spec = monitor.snapshot.specs.get(trade.instrument)
                if not other_spec:
                    raise SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE,
                                        f"no symbol specification for the open {trade.instrument} "
                                        "position: its margin is unknown")  # fmt: skip
                held, _ = paper_margin(other_spec, float(trade.volume), float(trade.entry_price),
                                       leverage=leverage, currency=currency)  # fmt: skip
            used += float(held)
            open_risk += float(trade.risk_money or 0.0)
        equity = account - open_risk
        free = equity - used
        check_margin(required, free_margin=free, equity=equity, used_margin=used,
                     max_usage=max_margin_usage)  # fmt: skip
    except SizingRefused as error:
        return _refused(error)
    return {**facts, "margin_used_before": round(used, 2), "margin_free_before": round(free, 2),
            "margin_equity": round(equity, 2), "max_margin_usage": max_margin_usage}  # fmt: skip


def _pips(value: Any) -> float | None:
    """A positive, finite number of pips, or None (missing, zero, negative, NaN, text, bool)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def structure_stop(side: str, entry: float, distance: float, spread: float, atr_value: float,
                   bars: list[dict[str, Any]] | None,
                   cfg: dict[str, Any] | None) -> dict[str, Any] | str | None:  # fmt: skip
    """F17-B3: the stop distance after the swing rule, or why no position; None when off.

    Any stop wider than ``max_stop_atr`` x ATR means no position. A stop inside the nearest
    intact swing (SELL: high above the entry, BUY: low below) is widened to the swing plus a
    buffer (refused when that is too far); a stop already beyond the swing AND its buffer is kept,
    one beyond the swing but inside the buffer is widened too (the comment in risk_config.yaml
    names only the swing). Sizing then uses the used distance, so the loss at the stop stays within the budget. The reward/risk check of
    ``open_from_signal`` then runs on the final stop, widened or not.
    """
    if not cfg or not cfg.get("enabled"):
        return None
    max_atr = float(cfg.get("max_stop_atr", 3.0))
    if distance > max_atr * atr_value + RISK_EPSILON:  # any stop, widened or not
        return Refusal(f"stop too far: {distance:g} from the entry, above {max_atr:g} x ATR "
                       f"{atr_value:g}", "stop_too_far",
                       {"proposed_stop_distance": distance, "max_stop_distance": max_atr * atr_value})  # fmt: skip
    if not bars:
        return None
    from maq_api.services.bar_context import nearest_level

    level = nearest_level(bars, side, entry, int(cfg.get("lookback_bars") or 20))
    record: dict[str, Any] = {"proposed_distance": round(distance, 10), "level": level,
                              "adjusted": False, "used_distance": distance}  # fmt: skip
    if level is None:
        record["note"] = "no intact swing beyond the entry: proposed stop kept"
        return record
    buffer = max(float(cfg.get("buffer_atr", 0.1)) * atr_value,
                 float(cfg.get("buffer_spread", 2.0)) * spread)  # fmt: skip
    required = abs(float(level["price"]) - entry) + buffer
    record.update(buffer=round(buffer, 10), required_distance=round(required, 10))
    if distance >= required:
        return record
    if required > max_atr * atr_value + RISK_EPSILON:
        return Refusal(f"structure stop too far: the swing at {level['price']:g} needs "
                       f"{required:g} from the entry, above {max_atr:g} x ATR {atr_value:g}", "structure_stop_too_far",
                       {"proposed_stop_distance": distance, "effective_stop_distance": required,
                        "max_stop_distance": max_atr * atr_value})  # fmt: skip
    record.update(adjusted=True, used_distance=required)
    return record


@dataclass(frozen=True)
class SizedEntry:
    """An entry that passed every price, stop, reward/risk, sizing and margin check at one quote."""

    bid: float
    ask: float
    broker_symbol: str | None
    spec: dict[str, Any]
    entry: float
    stop: float
    target: float | None
    volume: float
    risk_money: float
    details: dict[str, Any]


def sized_entry(session: Session, monitor: Any, *, side: str, instrument: str,
                final_signal: dict[str, Any], per_trade_risk: float | None,
                atr_value: float | None, timeframe: str | None = None,
                last_bar_time: datetime | None = None,
                structure_bars: list[dict[str, Any]] | None = None,
                structure_cfg: dict[str, Any] | None = None, checks: dict[str, Any],
                now: datetime, engine: str = MT5, max_position_fraction: float | None = None,
                max_margin_usage: float | None = None, entry_price: float | None = None,
                account_balance: float | None = None) -> SizedEntry | str:  # fmt: skip
    """The entry checks and the risk sizing of ``open_from_signal``; writes nothing.

    ``entry_price`` and ``account_balance`` are for the shadow ledger (v03.23.0: a LIMIT fill, its own
    balance); the baseline passes neither and enters at the live quote with its own ledger's balance.
    """
    raw_risk = final_signal.get("risk")
    risk: dict[str, Any] = raw_risk if isinstance(raw_risk, dict) else {}
    sl_value, tp_value = _pips(risk.get("stop_loss_pips")), _pips(risk.get("take_profit_pips"))
    if sl_value is None:
        return Refusal("the signal has no valid stop loss", "no_stop_loss")
    if tp_value is None and checks.get("require_take_profit", True):
        return Refusal("the signal has no valid take profit", "no_take_profit")
    sl_pips, tp_pips = sl_value, tp_value or 0.0
    quote = _fresh_quote(monitor, instrument)
    spec = monitor.snapshot.specs.get(instrument)
    if quote is None:
        return Refusal("no fresh live quote", "no_fresh_quote")
    if not spec:
        return Refusal("no symbol specification", "no_symbol_spec")
    try:  # v03.4.8: a spec without a usable grid or tick is refused, never defaulted
        grid = VolumeGrid.from_spec(spec)
        positive_field(spec, "tick_size")
        positive_field(spec, "tick_value")
    except SizingRefused as error:
        return _refused(error)
    bid, ask, broker_symbol = quote
    spot = engine == BINANCE_SPOT
    pip = pip_size(spec)
    entry = entry_price if entry_price is not None else (ask if side == "BUY" else bid)
    direction = 1.0 if side == "BUY" else -1.0
    # Point A: ATR from completed bars of this timeframe, still current now; no ATR, no position.
    if not atr_value or atr_value <= 0:
        return Refusal("no ATR(14): not enough completed bars", "atr_unavailable")
    if timeframe is not None:
        from maq_api.services.freshness import bars_current

        current, why = bars_current(instrument, timeframe, last_bar_time, now=now)
        if not current:
            return Refusal(f"bars are not current at opening: {why}", "bars_not_current")
    # Point B: the stop is placed from the entry price of this moment (ask/bid above) and its
    # distance is checked now, with the current spread and the broker's minimum stop level.
    distance = sl_pips * pip
    spread = max(ask - bid, 0.0)
    minimum = closest_stop(spread, atr_value, spec.get("stops_level"), spec.get("point"))
    if distance < minimum:
        return Refusal(f"stop too tight: {distance:g} from the entry, minimum {minimum:g} "
                       f"(5 x spread {spread:g}, 0.5 x ATR {atr_value:g}, broker stop level)", "stop_too_tight",
                       {"proposed_stop_distance": distance, "min_stop_distance": minimum})  # fmt: skip
    proposed = distance
    structure = structure_stop(side, entry, distance, spread, atr_value, structure_bars,
                               structure_cfg)  # fmt: skip
    if isinstance(structure, str):
        return structure
    if structure is not None:
        distance = structure["used_distance"]
    stop = entry - direction * distance
    target = entry + direction * tp_pips * pip if tp_pips > 0 else None
    if target is not None and target <= 0:
        return Refusal(f"the take profit ({target:g}) is not a valid price", "target_not_a_price")
    fraction = min(float(risk.get("risk_fraction_of_initial") or DEFAULT_RISK_FRACTION),
                   per_trade_risk or DEFAULT_RISK_FRACTION, MAX_RISK_FRACTION)  # fmt: skip
    currency = _account_currency(monitor)
    tick_value, problem, facts = checked_tick_value(spec, currency, (bid + ask) / 2)
    if tick_value is None:
        return Refusal(problem or "no tick value", "tick_value_unavailable")
    one_lot_loss = money(spec, distance, 1.0, tick_value)
    if not one_lot_loss or one_lot_loss <= 0 or fraction <= 0:
        return Refusal("cannot size: no tick value", "tick_value_unavailable")
    # Reward/risk per lot from the real entry, the final stop and the modelled cost. Exits are
    # measured on the closing side (SELL: ask, BUY: bid) from an entry taken on the opening side,
    # so the spread is already inside both distances.
    commission = max(float(checks.get("commission_per_lot") or 0.0), 0.0)
    if spot:  # one unit (lot = 1 coin): taker fee on entry and exit
        commission = max(commission, 2 * SPOT_FEE_RATE * entry)
    min_rr = max(float(checks.get("min_reward_risk") or 1.0), 1.0)
    reward_risk: float | None = None
    if target is not None:
        gross = money(spec, tp_pips * pip, 1.0, tick_value)
        if gross is None:
            return Refusal("cannot value the take profit: no tick value", "tick_value_unavailable")
        reward_risk = (gross - commission) / (one_lot_loss + commission)
        if reward_risk + 1e-9 < min_rr:
            return Refusal(f"reward/risk {reward_risk:.2f} below the minimum {min_rr:g}: take profit "
                           f"{tp_pips * pip:g} and stop {distance:g} from the entry {entry:g}"
                           + (f" (commission {commission:g} per lot)" if commission else ""), "reward_risk_below_minimum",
                           {"proposed_stop_distance": proposed, "effective_stop_distance": distance,
                            "target_distance": tp_pips * pip, "reward_risk": reward_risk,
                            "min_reward_risk": min_rr})  # fmt: skip
    account = balance(session, engine) if account_balance is None else account_balance
    budget = account * fraction
    step = grid.volume_step
    # Review M-1 (v03.4.5): the loss at the stop includes the trading costs paid on the way in and out
    # (spot: the taker fee on the entry and on the exit at the stop; MT5: the round-trip commission per
    # lot), so the stop-out loss stays inside the risk budget as risk_config documents.
    stop_cost = (SPOT_FEE_RATE * (entry + stop) if spot
                 else max(float(checks.get("commission_per_lot") or 0.0), 0.0))  # fmt: skip
    loss_per_lot = one_lot_loss + stop_cost
    if not math.isfinite(budget) or budget <= 0:
        return Refusal("the risk budget is not positive", RefusalCode.INVALID_VOLUME.value)
    # Integer steps, rounded down, capped at volume_max (never up to the minimum lot).
    volume = min(floor_to_step(budget / loss_per_lot, step), grid.upper)
    spot_facts: dict[str, Any] = {}
    if spot:  # no leverage: never more than the free cash (balance minus open positions)
        held_value = sum(float(t.entry_price) * float(t.volume) for t in session.scalars(
            select(SignalPaperTrade).where(SignalPaperTrade.engine == engine,
                                           SignalPaperTrade.status == "open")))  # fmt: skip
        cash = max(account - held_value, 0.0)
        if max_position_fraction is not None:  # engine profile: room for the other coin
            cash = min(cash, account * max_position_fraction)
        affordable = floor_to_step(cash / (entry * (1 + SPOT_FEE_RATE)), step)
        spot_facts = {"engine": engine, "fee_rate": SPOT_FEE_RATE, "free_cash": round(cash, 2),
                      "risk_volume": round(volume, 8),
                      "max_position_fraction": max_position_fraction}  # fmt: skip
        if affordable < volume:
            volume = round(affordable, 8)
            spot_facts["capped_by_cash"] = True
    if grid.below_minimum(volume):
        return Refusal("the free cash buys less than the minimum quantity"
                       if spot_facts.get("capped_by_cash")
                       else "the risk-sized volume is below the minimum lot",
                       RefusalCode.VOLUME_BELOW_MINIMUM.value)  # fmt: skip
    if spot:
        notional = volume * entry
        minimum_value = float(spec.get("min_notional") or 0.0)
        if notional < minimum_value:
            return Refusal(f"order value {notional:.2f} below Binance's minimum {minimum_value:g}", "notional_below_minimum")
        spot_facts["notional"] = round(notional, 2)
    loss_at_stop = volume * loss_per_lot
    # Independent check from the contract size (no tick value involved).
    derived = contract_tick_value(spec, currency, (bid + ask) / 2)
    contract_move = money(spec, distance, volume, derived) if derived else None
    contract_loss = None if contract_move is None else contract_move + volume * stop_cost
    for loss in (loss_at_stop, contract_loss):  # point C: never above the budget
        if loss is not None and loss > budget + RISK_EPSILON:
            return Refusal(f"sizing check failed: the loss at the stop ({loss:.2f}) exceeds the risk "
                           f"budget ({budget:.2f})", "sizing_check_failed")  # fmt: skip
    margin_facts: dict[str, Any] = {}
    if not spot:  # spot never borrows: the free-cash cap above is its margin (no leverage)
        margin = _margin_check(session, monitor, spec, instrument=instrument, volume=volume,
                               price=entry, account=account, engine=engine, now=now,
                               max_margin_usage=max_margin_usage)  # fmt: skip
        if isinstance(margin, str):
            return margin
        margin_facts = margin
    return SizedEntry(
        bid=bid, ask=ask, broker_symbol=broker_symbol, spec=spec, entry=entry, stop=stop,
        target=target, volume=volume, risk_money=round(loss_at_stop, 2),
        details={"sizing_version": SIZING_VERSION, "stop_loss_pips": sl_pips,
                 "take_profit_pips": tp_pips, "risk_fraction": fraction,
                 "balance_at_open": round(account, 2), "account_currency": currency,
                 "tick_value_used": tick_value, "loss_at_stop": round(loss_at_stop, 2),
                 "risk_pct": round(loss_at_stop / account, 5) if account else None,
                 "risk_at_sl": round(loss_at_stop, 2), "pip_size": pip,
                 "spread_at_entry": round(spread, 10),
                 "atr_at_entry": round(atr_value, 10) if atr_value else None,
                 "proposed_sl_distance": round(structure["proposed_distance"] if structure
                                               else distance, 10),
                 "used_sl_distance": round(distance, 10),
                 "reward_risk": round(reward_risk, 4) if reward_risk is not None else None,
                 "commission_per_lot": commission,
                 "structure_stop": structure,
                 "minimum_sl_distance": round(minimum, 10), **facts, **spot_facts,
                 **margin_facts},
    )  # fmt: skip


def open_from_signal(session: Session, recorder: EventRecorder, monitor: Any, *,
                     run_id: str | None, request_id: str | None, instrument: str,
                     final_signal: dict[str, Any], per_trade_risk: float | None,
                     atr_value: float | None = None, timeframe: str | None = None,
                     last_bar_time: datetime | None = None,
                     structure_bars: list[dict[str, Any]] | None = None,
                     structure_cfg: dict[str, Any] | None = None,
                     entry_cfg: dict[str, Any] | None = None,
                     now: datetime | None = None,
                     engine: str = MT5,
                     max_position_fraction: float | None = None,
                     default_ttl_minutes: int = DEFAULT_TTL_MINUTES,
                     max_margin_usage: float | None = None,
                     entry_semantics: dict[str, Any] | None = None,
                     alternates: Sequence[dict[str, Any]] = (),
                     throttle: float = 1.0) -> SignalPaperTrade | str:  # fmt: skip
    """Open a paper position for an approved signal, or return why not (never raises).

    Final release gate (2026-11-20): every BUY/SELL needs a valid stop and take profit, and the
    reward/risk at the real entry, with the final stop and the modelled cost (commission per
    lot, round trip), must reach ``min_reward_risk`` (at least 1.0), widened stop or not.

    v03.4.8: the symbol's volume grid, tick size and tick value must be valid (no default grid),
    the risk size is rounded down in integer steps and never raised to the minimum lot, and an
    MT5 position must fit the PAPER free margin (``_margin_check``; ``max_margin_usage`` from
    ``risk_config`` ``pre_trade``). A refusal is a ``Refusal`` (a ``str`` with ``code``).

    v03.23.0: ``entry_semantics`` is record only (the proposed entry type and that this engine enters
    at the market quote); it never changes the decision.

    ``alternates``: the plans of the other agents that voted this side (``agreeing_plans``). They are tried in order,
    through the same checks, only while the plan before was refused for the plan itself (``PLAN_REFUSALS``). When every
    plan is refused as a plan, the first refusal is returned, as without them; a plan refused for the market, the size or
    the margin ends the attempts with that refusal. The position records whose plan it used, and a refusal the plans
    refused before it (``Refusal.plans_refused``). ``throttle``: the drawdown multiplier the decision already carries.
    """
    checks = {**DEFAULT_ENTRY_CHECKS, **(entry_cfg or {})}
    now = now or _now()
    spot = engine == BINANCE_SPOT
    side = str(final_signal.get("action") or "").upper()
    if side not in ("BUY", "SELL"):
        return Refusal("not a BUY/SELL signal", "final_hold")
    if spot and side == "SELL":  # Binance Spot: no short selling (operator decision 2026-11-22)
        held = session.scalars(select(SignalPaperTrade).where(
            SignalPaperTrade.engine == engine, SignalPaperTrade.instrument == instrument,
            SignalPaperTrade.status == "open")).first()  # fmt: skip
        if held is None:
            return Refusal("spot: a SELL opens nothing (no short selling on Binance Spot)", "spot_no_short")
        quote_now = _fresh_quote(monitor, instrument)
        if quote_now is None:
            return Refusal("spot: a SELL would close the open BUY, but there is no fresh quote", "no_fresh_quote")
        _close(session, recorder, held, quote_now[0], "opposite_signal", monitor.snapshot.specs.get(instrument), now,
               _quote_evidence(monitor, instrument, now, quote_now[0], quote_now[1]))  # fmt: skip
        return Refusal("spot: the SELL closed the open BUY (no short selling on Binance Spot)", "spot_closed_long")

    def check(signal: dict[str, Any]) -> SizedEntry | str:
        return sized_entry(
            session, monitor, side=side, instrument=instrument, final_signal=signal,
            per_trade_risk=per_trade_risk, atr_value=atr_value, timeframe=timeframe,
            last_bar_time=last_bar_time, structure_bars=structure_bars, structure_cfg=structure_cfg,
            checks=checks, now=now, engine=engine, max_position_fraction=max_position_fraction,
            max_margin_usage=max_margin_usage)  # fmt: skip

    sized = first = check(final_signal)
    fallback: dict[str, Any] | None = None
    tried: list[dict[str, str | None]] = []  # the plans refused as plans, in order
    agent = final_signal.get("model")
    for plan in alternates:
        code = getattr(sized, "code", None)
        if code not in PLAN_REFUSALS:
            break
        tried.append({"agent": agent, "code": code})
        candidate, agent = _with_plan(final_signal, plan, throttle), plan.get("model")
        sized = check(candidate)
        if not isinstance(sized, str):
            final_signal = candidate
            fallback = {"agent": agent, "model": plan.get("model_name"), "refused": tried}
            if entry_semantics is not None:
                from maq_api.fusion2.entry import baseline_semantics

                entry_semantics = {**entry_semantics, **baseline_semantics(candidate)}

    def refuse(answer: str) -> str:
        if tried and isinstance(answer, Refusal):
            answer.plans_refused = tried
        return answer

    if isinstance(sized, str):
        code = getattr(sized, "code", None)
        if tried and code in PLAN_REFUSALS:
            tried.append({"agent": agent, "code": code})
            sized = first
        return refuse(str(sized) if not isinstance(sized, Refusal) else sized)
    open_trade = session.scalars(select(SignalPaperTrade).where(
        SignalPaperTrade.engine == engine, SignalPaperTrade.instrument == instrument,
        SignalPaperTrade.status == "open")).first()  # fmt: skip
    if open_trade is not None:
        if open_trade.side == side:
            return refuse(Refusal(f"a PAPER {side} {instrument} position is already open", "position_already_open"))
        _close(session, recorder, open_trade, sized.bid if open_trade.side == "BUY" else sized.ask,
               "opposite_signal", sized.spec, now,
               _quote_evidence(monitor, instrument, now, sized.bid, sized.ask))  # fmt: skip
    ttl = int(final_signal.get("ttl_minutes") or default_ttl_minutes)
    ttl = max(1, min(ttl, MAX_TTL_MINUTES))
    provenance = quote_provenance(monitor, instrument)  # v03.4.8 F-06 (new rows only)
    trade = SignalPaperTrade(
        run_id=run_id, request_id=request_id, instrument=instrument,
        broker_symbol=sized.broker_symbol, side=side, volume=sized.volume,
        entry_price=sized.entry, stop_loss=sized.stop, take_profit=sized.target,
        risk_money=sized.risk_money, confidence=final_signal.get("confidence"),
        opened_at=now, expires_at=now + timedelta(minutes=ttl), status="open",
        last_price=sized.entry, last_checked_at=now, data_origin="paper", engine=engine,
        details={**sized.details, "ttl_minutes": ttl,
                 **({"quote_provenance": provenance} if provenance is not None else {}),
                 **({"entry_semantics": entry_semantics} if entry_semantics else {}),
                 **({"plan_fallback": fallback} if fallback else {})},
    )  # fmt: skip
    session.add(trade)
    session.flush()
    _record(recorder, session, "paper_trade_opened",
            f"PAPER {side} {sized.volume:g} {instrument} at {sized.entry:g} (SL {sized.stop:g}"
            + (f", TP {sized.target:g}" if sized.target else "") + f", {ttl} min)",
            {"trade_id": trade.id, "run_id": run_id})  # fmt: skip
    return trade


@dataclass(frozen=True)
class Observation:
    """What one poll saw for one open position, before any close (v03.23.0, shadow ledger input)."""

    trade_id: str
    at: datetime
    bid: float
    ask: float
    quote_time: datetime | None


def evaluate(session: Session, recorder: EventRecorder, monitor: Any,
             now: datetime | None = None, engine: str = MT5,
             observed: list[Observation] | None = None) -> int:  # fmt: skip
    """Close open paper positions of one ledger on SL / TP / time limit; returns how many.

    ``observed`` (v03.23.0) only collects the quote each position was evaluated at."""
    now = now or _now()
    closed = 0
    open_rows = select(SignalPaperTrade).where(SignalPaperTrade.status == "open",
                                               SignalPaperTrade.engine == engine)  # fmt: skip
    for trade in session.scalars(open_rows.order_by(SignalPaperTrade.opened_at)):
        if (trade.details or {}).get("sizing_version") != SIZING_VERSION:
            # Sized before the tick-value check: its size cannot be trusted (2026-11-18).
            if _close(session, recorder, trade, trade.last_price or trade.entry_price,
                      "sizing_error", None, now):  # fmt: skip
                closed += 1
            continue
        quote = _fresh_quote(monitor, trade.instrument)
        if quote is None:
            continue  # market closed or no data: decide on the next fresh quote
        bid, ask, _ = quote
        evidence = _quote_evidence(monitor, trade.instrument, now, bid, ask)
        if observed is not None:
            quoted = getattr(monitor.snapshot.quotes.get(trade.instrument), "quote_time", None)
            observed.append(Observation(trade.id, now, bid, ask, quoted))
        price = bid if trade.side == "BUY" else ask
        trade.last_price, trade.last_checked_at = price, now
        spec = monitor.snapshot.specs.get(trade.instrument)
        if trade.side == "BUY":
            hit_stop = price <= trade.stop_loss
            hit_target = trade.take_profit is not None and price >= trade.take_profit
        else:
            hit_stop = price >= trade.stop_loss
            hit_target = trade.take_profit is not None and price <= trade.take_profit
        expires = (
            trade.expires_at if trade.expires_at.tzinfo else trade.expires_at.replace(tzinfo=UTC)
        )
        reason = ("stop_loss" if hit_stop else "take_profit" if hit_target
                  else "expired" if now >= expires else None)  # fmt: skip
        if reason is not None and _close(session, recorder, trade, price, reason, spec, now,
                                         evidence):  # fmt: skip
            closed += 1
    return closed


def flatten(session: Session, recorder: EventRecorder, monitor: Any, *, engine: str = MT5,
            now: datetime | None = None) -> int:  # fmt: skip
    """Kill switch ``flatten``: close the ledger's open positions at fresh quotes (no quote, no
    close yet: retried on the next tick). Returns how many were closed."""
    now = now or _now()
    closed = 0
    rows = select(SignalPaperTrade).where(SignalPaperTrade.status == "open",
                                          SignalPaperTrade.engine == engine)  # fmt: skip
    for trade in session.scalars(rows.order_by(SignalPaperTrade.opened_at)):
        quote = _fresh_quote(monitor, trade.instrument)
        if quote is None:
            continue
        bid, ask, _ = quote
        price = bid if trade.side == "BUY" else ask
        if _close(session, recorder, trade, price, "kill_switch",
                  monitor.snapshot.specs.get(trade.instrument), now,
                  _quote_evidence(monitor, trade.instrument, now, bid, ask)):  # fmt: skip
            closed += 1
    return closed


_CURVE_CACHE: dict[tuple[Any, ...], tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
MAX_CURVE_POINTS = 300
MIN_BUCKET_SECONDS = 300


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _trade_server(trade: SignalPaperTrade) -> str | None:
    """The broker server a PAPER position was entered on (None: a legacy or crypto row)."""
    server = ((trade.details or {}).get("quote_provenance") or {}).get("broker_server")
    return str(server) if server else None


QUOTE_POINTS = 200  # points looked up in one statement


def _last_quotes(session: Session, instrument: str, server: str | None, points: list[float],
                 since: datetime) -> dict[float, tuple[float, float]]:  # fmt: skip
    """The last recorded (bid, ask) at or before each point, none older than ``since``. One index lookup per point: the
    cost follows the length of the curve, never the number of recorded quotes."""
    from sqlalchemy import Integer, column, values

    from maq_api.db.models import MarketSnapshot

    found: dict[float, tuple[float, float]] = {}
    for first in range(0, len(points), QUOTE_POINTS):
        part = points[first : first + QUOTE_POINTS]
        wanted = values(column("k", Integer), column("at", MarketSnapshot.observed_at.type), name="wanted").data(
            [(k, datetime.fromtimestamp(at, UTC)) for k, at in enumerate(part)]).cte("wanted_points")  # fmt: skip
        quote = select(MarketSnapshot.id).where(MarketSnapshot.instrument == instrument,
                                                MarketSnapshot.observed_at >= since,
                                                MarketSnapshot.observed_at <= wanted.c.at)  # fmt: skip
        if server is not None:
            quote = quote.where(server_clause(server))
        last = (quote.order_by(MarketSnapshot.observed_at.desc(), MarketSnapshot.id.desc()).limit(1)
                .correlate(wanted).scalar_subquery())  # fmt: skip
        picked = select(wanted.c.k, last.label("quote_id")).cte("picked")
        for k, bid, ask in session.execute(
                select(picked.c.k, MarketSnapshot.bid, MarketSnapshot.ask)
                .join(MarketSnapshot, MarketSnapshot.id == picked.c.quote_id)):  # fmt: skip
            found[part[k]] = (float(bid), float(ask))
    return found


def equity_curve(session: Session, trades: list[SignalPaperTrade], now: datetime | None = None,
                 base: float = 0.0, start_floor: datetime | None = None,
                 ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:  # fmt: skip
    """Balance and equity every 5 min (or wider), rebuilt from the recorded DEMO quotes.

    `base`: the realized profit of the closes older than `trades` (the view shows a window).
    `start_floor`: the latest of those closes; the curve never starts before it, so `base` is never
    drawn before the closes it holds have happened (v03.4.6, review F-2).

    Realized balance: the initial balance plus every close up to that time. Equity: plus the
    open positions marked at the last recorded quote at or before that time (BUY at the bid,
    SELL at the ask) with the tick value each position was sized with. Marks: one per close.
    Cached for a minute (the dashboard polls it).
    """
    if not trades:
        return [], []
    now = now or _now()
    key = (len(trades), max(_aware(t.closed_at or t.opened_at) for t in trades).isoformat(),
           int(now.timestamp() // 60), round(base, 6),
           start_floor.isoformat() if start_floor else None)  # fmt: skip
    if key in _CURVE_CACHE:
        return _CURVE_CACHE[key]
    start = min(_aware(t.opened_at) for t in trades)
    if start_floor is not None:
        start = max(start, _aware(start_floor))
    span = max((now - start).total_seconds(), 1.0)
    bucket = max(MIN_BUCKET_SECONDS, span / MAX_CURVE_POINTS)
    # Plus the exact open and close times (and a second before each close), so the balance step
    # and its mark fall on the same time instead of the next 5-minute sample.
    events: list[float] = []
    for t in trades:
        events.append(_aware(t.opened_at).timestamp())
        if t.closed_at:
            closed_ts = _aware(t.closed_at).timestamp()
            events += [closed_ts - 1.0, closed_ts]
    grid = [start.timestamp() + k * bucket for k in range(int(span // bucket) + 1)]
    times = sorted({*grid, *(e for e in events if start.timestamp() <= e <= now.timestamp()),
                    now.timestamp()})  # fmt: skip
    # v03.4.8 F-02: a position that records its broker server is marked with that server's quotes only (rows of unknown
    # provenance never count); a legacy position without one keeps the instrument's quotes, as before.
    # AF21-06 (v03.24.1): only the quotes the curve shows are read, one per point with an open position.
    needed: dict[tuple[str, str | None], set[float]] = {}
    for t in trades:
        first = _aware(t.opened_at).timestamp()
        until = _aware(t.closed_at).timestamp() if t.closed_at else math.inf
        needed.setdefault((t.instrument, _trade_server(t)), set()).update(at for at in times if first <= at < until)
    since = start - timedelta(seconds=bucket)
    prices = {key: _last_quotes(session, *key, sorted(points), since) for key, points in needed.items()}

    def price(trade: SignalPaperTrade, at: float) -> float | None:
        quote = prices[(trade.instrument, _trade_server(trade))].get(at)
        if quote is None:
            return None
        bid, ask = quote
        return bid if trade.side == "BUY" else ask

    curve: list[dict[str, Any]] = []
    for at in times:
        realized = INITIAL_BALANCE + base + sum(t.profit or 0 for t in trades if t.status == "closed"
                                         and t.closed_at and _aware(t.closed_at).timestamp() <= at)  # fmt: skip
        floating = 0.0
        for t in trades:
            opened = _aware(t.opened_at).timestamp()
            closes = _aware(t.closed_at).timestamp() if t.closed_at else None
            if opened > at or (closes is not None and closes <= at):
                continue
            mark = price(t, at)
            facts = t.details or {}
            if mark is None or not facts.get("tick_size"):
                continue
            direction = 1.0 if t.side == "BUY" else -1.0
            floating += money({"tick_size": facts["tick_size"]}, (mark - t.entry_price) * direction,
                              t.volume, _trade_tick_value(t)) or 0.0  # fmt: skip
        stamp = datetime.fromtimestamp(at, UTC).isoformat()
        curve.append(
            {"ts": stamp, "balance": round(realized, 2), "equity": round(realized + floating, 2)}
        )
    marks: list[dict[str, Any]] = []
    running = INITIAL_BALANCE + base
    for t in sorted((t for t in trades if t.status == "closed" and t.closed_at),
                    key=lambda t: _aware(t.closed_at or t.opened_at)):  # fmt: skip
        running += t.profit or 0
        marks.append({"ts": _aware(t.closed_at or t.opened_at).isoformat(),
                      "profit": round(t.profit or 0, 2), "balance_after": round(running, 2),
                      "reason": t.close_reason, "instrument": t.instrument, "side": t.side})  # fmt: skip
    _CURVE_CACHE.clear()
    _CURVE_CACHE[key] = (curve, marks)
    return curve, marks


VIEW_WINDOW = 500  # closed trades listed and drawn; the totals count every trade


def view(session: Session, monitor: Any, recent: int = 30, engine: str = MT5) -> dict[str, Any]:
    # Review M-3: the balance, win rate and reasons are totals over EVERY counted close (SQL), not
    # over the latest window; every open position is listed; the curve starts from the realized
    # balance before its window.
    ledger = SignalPaperTrade.engine == engine
    counted = (ledger, SignalPaperTrade.status == "closed",
               or_(SignalPaperTrade.close_reason.is_(None),
                   SignalPaperTrade.close_reason.not_in(EXCLUDED_REASONS)))  # fmt: skip
    # a close stored as 0.0 with ``profit_unknown`` is a close without a result: not part of the win rate
    unknown = SignalPaperTrade.details["profit_unknown"].as_string().is_not(None)
    n_closed, realized, n_wins, n_unknown = session.execute(
        select(func.count(), func.coalesce(func.sum(SignalPaperTrade.profit), 0.0),
               func.count().filter(SignalPaperTrade.profit > 0), func.count().filter(unknown)).where(*counted)).one()  # fmt: skip
    n_known = int(n_closed) - int(n_unknown)
    reasons = dict(session.execute(select(SignalPaperTrade.close_reason, func.count())
                                   .where(*counted).group_by(SignalPaperTrade.close_reason)).all())  # fmt: skip
    open_ = list(session.scalars(select(SignalPaperTrade)
                                 .where(ledger, SignalPaperTrade.status == "open")
                                 .order_by(SignalPaperTrade.opened_at.desc())))  # fmt: skip
    # review F-2 (v03.4.6): the window is the latest closes by CLOSE time, so every close after the
    # window's earliest one is drawn; the closes outside it are the curve's base
    window = list(session.scalars(select(SignalPaperTrade)
                                  .where(ledger, SignalPaperTrade.status != "open")
                                  .order_by(func.coalesce(SignalPaperTrade.closed_at,
                                                          SignalPaperTrade.opened_at).desc(),
                                            SignalPaperTrade.id.desc())
                                  .limit(VIEW_WINDOW)))  # fmt: skip
    excluded = [t for t in window if t.close_reason in EXCLUDED_REASONS]
    closed = [t for t in window if t.status == "closed" and t.close_reason not in EXCLUDED_REASONS]
    realized = float(realized or 0.0)

    def unrealized(t: SignalPaperTrade) -> float | None:
        if t.last_price is None:
            return None
        # the live spec, else the facts the position was sized with (feed or gateway down)
        spec = monitor.snapshot.specs.get(t.instrument) or {
            "tick_size": (t.details or {}).get("tick_size")}  # fmt: skip
        direction = 1.0 if t.side == "BUY" else -1.0
        value = money(spec, (t.last_price - t.entry_price) * direction, t.volume,
                      _trade_tick_value(t))  # fmt: skip
        fee_rate = float((t.details or {}).get("fee_rate") or 0.0)
        if value is not None and fee_rate > 0:  # crypto: as if closed now, both fees included
            value -= fee_rate * (t.entry_price + t.last_price) * t.volume
        return value

    def row(t: SignalPaperTrade) -> dict[str, Any]:
        return {"id": t.id, "run_id": t.run_id, "instrument": t.instrument, "side": t.side,
                "volume": t.volume, "entry_price": t.entry_price, "stop_loss": t.stop_loss,
                "take_profit": t.take_profit, "risk_money": t.risk_money,
                "confidence": t.confidence, "opened_at": t.opened_at.isoformat(),
                "expires_at": t.expires_at.isoformat(), "status": t.status,
                "exit_price": t.exit_price,
                "closed_at": t.closed_at.isoformat() if t.closed_at else None,
                "close_reason": t.close_reason,
                "profit": unrealized(t) if t.status != "closed" else None if (t.details or {}).get("profit_unknown") else t.profit,
                "last_price": t.last_price,
                "sizing": {k: (t.details or {}).get(k) for k in (
                    "contract_size", "tick_size", "tick_value_reported", "tick_value_used",
                    "tick_value_source", "loss_at_stop", "risk_pct", "account_currency",
                    "spread_at_entry", "atr_at_entry", "proposed_sl_distance",
                    "minimum_sl_distance", "used_sl_distance", "structure_stop",
                    "exit_slippage", "fees", "notional", "capped_by_cash")}}  # fmt: skip

    base, floor = session.execute(
        select(func.coalesce(func.sum(SignalPaperTrade.profit), 0.0), func.max(SignalPaperTrade.closed_at))
        .where(*counted, SignalPaperTrade.id.not_in([t.id for t in closed]))).one()  # fmt: skip
    curve, marks = equity_curve(session, [*closed, *open_], base=float(base or 0.0),
                                start_floor=floor)  # fmt: skip

    return {
        "data_origin": "paper",
        "engine": engine,
        "currency": "USDT" if engine in CRYPTO_LEDGERS else None,
        "equity_curve": curve,
        "equity_marks": marks,
        "initial_balance": INITIAL_BALANCE,
        "balance": round(INITIAL_BALANCE + realized, 2),
        "realized_pnl": round(realized, 2),
        "closed_trades": int(n_closed),
        "win_rate": (int(n_wins) / n_known) if n_known else None,
        "by_reason": {r: int(reasons.get(r, 0))
                      for r in ("take_profit", "stop_loss", "expired", "opposite_signal",
                                "kill_switch", "signal")},
        "open": [row(t) for t in open_],
        "recent_closed": [row(t) for t in closed[:recent]],
        "excluded": [row(t) for t in excluded[:recent]],
        # F17-B1: the state the PAPER risk guards decide on (manual DEMO trades never enter it)
        "risk": {k: v for k, v in risk_state(session, engine=engine).items() if k != "positions"},
        "notice": ("Crypto PAPER positions from approved real AI signals: simulated on Binance "
                   "public prices (Spot rules: long only, no leverage, 0.1 % fee per side), never "
                   "sent to an exchange." if engine in CRYPTO_LEDGERS else
                   "PAPER positions from approved real AI signals: simulated from live DEMO "
                   "quotes, never sent to a broker."),
    }  # fmt: skip
