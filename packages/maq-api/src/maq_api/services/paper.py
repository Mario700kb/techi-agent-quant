"""Paper-trading results from ``validation.paper_trader.PaperTrader``'s state file.

``scripts/run_paper_cycle.py`` keeps its simulated account in
``logs/paper_state.json`` (``validation_config.yaml``: ``paper_trading.state_path``).
This module mirrors it into ``paper_orders`` / ``paper_fills`` /
``paper_equity_points``. Everything here is simulated: ``data_origin`` is
always ``paper``, and nothing is reported when the file does not exist.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import PaperEquityPoint, PaperFill, PaperOrder
from maq_api.services.ingest import parse_time


@dataclass
class PaperReport:
    available: bool
    orders: int = 0
    equity_points: int = 0
    initial_balance: float | None = None
    error: str | None = None


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


class PaperIngestor:
    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path

    def load(self) -> dict[str, Any] | None:
        if not self.state_path.is_file():
            return None
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None

    def run(self, session: Session) -> PaperReport:
        try:
            state = self.load()
        except (OSError, ValueError) as error:
            return PaperReport(available=False, error=f"{self.state_path.name}: {error}")
        if state is None:
            return PaperReport(available=False)
        report = PaperReport(available=True, initial_balance=_num(state.get("initial_balance")))
        for position in state.get("open_positions") or []:
            if isinstance(position, dict):
                self._upsert(session, position, closed=None)
                report.orders += 1
        for trade in state.get("trades") or []:
            if isinstance(trade, dict):
                self._upsert(session, trade, closed=trade)
                report.orders += 1
        ts = parse_time(state.get("timestamp"))
        balance, equity = _num(state.get("balance")), _num(state.get("equity"))
        if ts is not None and balance is not None and equity is not None:
            exists = session.scalar(select(PaperEquityPoint.id).where(PaperEquityPoint.ts == ts))
            if exists is None:
                session.add(PaperEquityPoint(ts=ts, balance=balance, equity=equity))
                report.equity_points += 1
        return report

    @staticmethod
    def _upsert(session: Session, record: dict[str, Any], closed: dict[str, Any] | None) -> None:
        order_id = f"paper:{record.get('id')}"
        order = session.get(PaperOrder, order_id)
        if order is None:
            order = PaperOrder(id=order_id)
            session.add(order)
        order.instrument = str(record.get("symbol") or "UNKNOWN")[:32]
        order.side = str(record.get("direction") or "").upper()[:8] or "?"
        order.volume = _num(record.get("volume")) or 0.0
        order.entry_price = _num(record.get("entry_price"))
        order.stop_loss = _num(record.get("stop_loss")) or order.stop_loss
        order.take_profit = _num(record.get("take_profit")) or order.take_profit
        order.opened_at = parse_time(record.get("entry_time"))
        order.data_origin = "paper"
        fills = {fill.id: fill for fill in order.fills}
        if order.entry_price is not None and f"{order_id}:entry" not in fills:
            order.fills.append(
                PaperFill(id=f"{order_id}:entry", kind="entry", price=order.entry_price,
                          volume=order.volume, filled_at=order.opened_at)
            )  # fmt: skip
        if closed is None:
            order.status = "open"
            return
        order.status = "closed"
        order.exit_price = _num(closed.get("exit_price"))
        order.profit = _num(closed.get("profit"))
        order.close_reason = str(closed.get("reason") or "")[:32] or None
        order.closed_at = parse_time(closed.get("exit_time"))
        if order.exit_price is not None and f"{order_id}:exit" not in fills:
            order.fills.append(
                PaperFill(id=f"{order_id}:exit", kind="exit", price=order.exit_price,
                          volume=order.volume, filled_at=order.closed_at)
            )  # fmt: skip
