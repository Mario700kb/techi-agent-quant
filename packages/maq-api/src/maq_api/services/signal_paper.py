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
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import SignalPaperTrade
from maq_api.services.events import EventRecorder
from maq_api.status import EventCategory, Severity

log = logging.getLogger(__name__)

INITIAL_BALANCE = 10_000.0  # the paper account (USD-like; profits use the symbol's tick value)
DEFAULT_TTL_MINUTES = 240
MAX_TTL_MINUTES = 1_440
DEFAULT_RISK_FRACTION = 0.01


def _now() -> datetime:
    return datetime.now(UTC)


def pip_size(spec: dict[str, Any]) -> float:
    """The legacy convention (risk/position_sizer.py): 10 points on 3/5-digit symbols."""
    digits, point = int(spec.get("digits", 5)), float(spec.get("point", 0.00001))
    return point * 10 if digits in (3, 5) else point


def money(spec: dict[str, Any], price_move: float, volume: float) -> float | None:
    tick_size, tick_value = float(spec.get("tick_size") or 0), float(spec.get("tick_value") or 0)
    if tick_size <= 0 or tick_value <= 0:
        return None
    return price_move / tick_size * tick_value * volume


def balance(session: Session) -> float:
    realized = session.scalar(select(func.sum(SignalPaperTrade.profit)).where(
        SignalPaperTrade.status == "closed")) or 0.0  # fmt: skip
    return INITIAL_BALANCE + float(realized)


def _fresh_quote(monitor: Any, instrument: str) -> tuple[float, float, str | None] | None:
    from maq_api.services.freshness import Freshness

    quote = monitor.snapshot.quotes.get(instrument)
    if quote is None or not quote.bid or not quote.ask:
        return None
    if monitor.verdict(instrument).state is not Freshness.FRESH:
        return None
    return float(quote.bid), float(quote.ask), quote.broker_symbol


def _record(recorder: EventRecorder, session: Session, code: str, message: str,
            details: dict[str, Any], severity: Severity = Severity.INFO) -> None:  # fmt: skip
    recorder.record(session, EventCategory.ANALYSIS, severity, code, message, details=details)


def _close(session: Session, recorder: EventRecorder, trade: SignalPaperTrade, price: float,
           reason: str, spec: dict[str, Any] | None, now: datetime) -> None:  # fmt: skip
    direction = 1.0 if trade.side == "BUY" else -1.0
    trade.status, trade.exit_price, trade.closed_at = "closed", price, now
    trade.close_reason, trade.last_price, trade.last_checked_at = reason, price, now
    trade.profit = money(spec or {}, (price - trade.entry_price) * direction, trade.volume)
    if trade.profit is None:
        trade.profit = 0.0
        trade.details = {**(trade.details or {}), "profit_unknown": "no tick value"}
    _record(recorder, session, "paper_trade_closed",
            f"PAPER {trade.side} {trade.instrument} closed ({reason}) at {price:g}: "
            f"{trade.profit:+.2f}", {"trade_id": trade.id, "reason": reason,
                                     "profit": round(trade.profit, 2)})  # fmt: skip


def open_from_signal(session: Session, recorder: EventRecorder, monitor: Any, *,
                     run_id: str | None, request_id: str | None, instrument: str,
                     final_signal: dict[str, Any], per_trade_risk: float | None,
                     now: datetime | None = None) -> SignalPaperTrade | str:  # fmt: skip
    """Open a paper position for an approved signal, or return why not (never raises)."""
    now = now or _now()
    side = str(final_signal.get("action") or "").upper()
    if side not in ("BUY", "SELL"):
        return "not a BUY/SELL signal"
    raw_risk = final_signal.get("risk")
    risk: dict[str, Any] = raw_risk if isinstance(raw_risk, dict) else {}
    sl_pips = float(risk.get("stop_loss_pips") or 0)
    tp_pips = float(risk.get("take_profit_pips") or 0)
    if sl_pips <= 0:
        return "the signal has no stop loss"
    quote = _fresh_quote(monitor, instrument)
    spec = monitor.snapshot.specs.get(instrument)
    if quote is None:
        return "no fresh live quote"
    if not spec:
        return "no symbol specification"
    bid, ask, broker_symbol = quote
    pip = pip_size(spec)
    entry = ask if side == "BUY" else bid
    direction = 1.0 if side == "BUY" else -1.0
    stop = entry - direction * sl_pips * pip
    target = entry + direction * tp_pips * pip if tp_pips > 0 else None
    fraction = min(float(risk.get("risk_fraction_of_initial") or DEFAULT_RISK_FRACTION),
                   per_trade_risk or DEFAULT_RISK_FRACTION)  # fmt: skip
    one_lot_loss = money(spec, sl_pips * pip, 1.0)
    if not one_lot_loss or one_lot_loss <= 0 or fraction <= 0:
        return "cannot size: no tick value"
    account = balance(session)
    step = float(spec.get("volume_step") or 0.01)
    volume = math.floor((account * fraction / one_lot_loss) / step + 1e-9) * step
    volume = min(round(volume, 8), float(spec.get("volume_max") or volume))
    if volume < float(spec.get("volume_min") or step) or volume <= 0:
        return "the risk-sized volume is below the minimum lot"
    open_trade = session.scalars(select(SignalPaperTrade).where(
        SignalPaperTrade.instrument == instrument, SignalPaperTrade.status == "open")).first()  # fmt: skip
    if open_trade is not None:
        if open_trade.side == side:
            return f"a PAPER {side} {instrument} position is already open"
        _close(session, recorder, open_trade, bid if open_trade.side == "BUY" else ask,
               "opposite_signal", spec, now)  # fmt: skip
    ttl = int(final_signal.get("ttl_minutes") or DEFAULT_TTL_MINUTES)
    ttl = max(1, min(ttl, MAX_TTL_MINUTES))
    trade = SignalPaperTrade(
        run_id=run_id, request_id=request_id, instrument=instrument, broker_symbol=broker_symbol,
        side=side, volume=volume, entry_price=entry, stop_loss=stop, take_profit=target,
        risk_money=round(volume * one_lot_loss, 2), confidence=final_signal.get("confidence"),
        opened_at=now, expires_at=now + timedelta(minutes=ttl), status="open",
        last_price=entry, last_checked_at=now, data_origin="paper",
        details={"stop_loss_pips": sl_pips, "take_profit_pips": tp_pips, "ttl_minutes": ttl,
                 "risk_fraction": fraction, "balance_at_open": round(account, 2)},
    )  # fmt: skip
    session.add(trade)
    session.flush()
    _record(recorder, session, "paper_trade_opened",
            f"PAPER {side} {volume:g} {instrument} at {entry:g} (SL {stop:g}"
            + (f", TP {target:g}" if target else "") + f", {ttl} min)",
            {"trade_id": trade.id, "run_id": run_id})  # fmt: skip
    return trade


def evaluate(session: Session, recorder: EventRecorder, monitor: Any,
             now: datetime | None = None) -> int:  # fmt: skip
    """Close open paper positions on SL / TP / time limit. Returns how many were closed."""
    now = now or _now()
    closed = 0
    for trade in session.scalars(select(SignalPaperTrade).where(SignalPaperTrade.status == "open")):
        quote = _fresh_quote(monitor, trade.instrument)
        if quote is None:
            continue  # market closed or no data: decide on the next fresh quote
        bid, ask, _ = quote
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
        if reason is not None:
            _close(session, recorder, trade, price, reason, spec, now)
            closed += 1
    return closed


def view(session: Session, monitor: Any, recent: int = 30) -> dict[str, Any]:
    trades = list(session.scalars(select(SignalPaperTrade)
                                  .order_by(SignalPaperTrade.opened_at.desc()).limit(500)))  # fmt: skip
    closed = [t for t in trades if t.status == "closed"]
    open_ = [t for t in trades if t.status == "open"]
    wins = [t for t in closed if (t.profit or 0) > 0]
    realized = sum(t.profit or 0 for t in closed)

    def unrealized(t: SignalPaperTrade) -> float | None:
        if t.last_price is None:
            return None
        spec = monitor.snapshot.specs.get(t.instrument) or {}
        direction = 1.0 if t.side == "BUY" else -1.0
        return money(spec, (t.last_price - t.entry_price) * direction, t.volume)

    def row(t: SignalPaperTrade) -> dict[str, Any]:
        return {"id": t.id, "run_id": t.run_id, "instrument": t.instrument, "side": t.side,
                "volume": t.volume, "entry_price": t.entry_price, "stop_loss": t.stop_loss,
                "take_profit": t.take_profit, "risk_money": t.risk_money,
                "confidence": t.confidence, "opened_at": t.opened_at.isoformat(),
                "expires_at": t.expires_at.isoformat(), "status": t.status,
                "exit_price": t.exit_price,
                "closed_at": t.closed_at.isoformat() if t.closed_at else None,
                "close_reason": t.close_reason,
                "profit": t.profit if t.status == "closed" else unrealized(t),
                "last_price": t.last_price}  # fmt: skip

    return {
        "data_origin": "paper",
        "initial_balance": INITIAL_BALANCE,
        "balance": round(INITIAL_BALANCE + realized, 2),
        "realized_pnl": round(realized, 2),
        "closed_trades": len(closed),
        "win_rate": (len(wins) / len(closed)) if closed else None,
        "by_reason": {r: sum(1 for t in closed if t.close_reason == r)
                      for r in ("take_profit", "stop_loss", "expired", "opposite_signal")},
        "open": [row(t) for t in open_],
        "recent_closed": [row(t) for t in closed[:recent]],
        "notice": ("PAPER positions from approved real AI signals: simulated from live DEMO "
                   "quotes, never sent to a broker."),
    }  # fmt: skip
