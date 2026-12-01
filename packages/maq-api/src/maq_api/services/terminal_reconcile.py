"""MT-5: safe reconciliation and attribution of one terminal's live state against its recorded ledger.

* **Read side (``reconcile(..., record=False)``):** used by GET handlers; it never writes.
  - Live positions are attributed by magic number to the terminal's own active EA assignments.
  - A position without a matching assignment stays unattributed, with the reason. Nothing is guessed. AI Quant
    trades PAPER only, so a broker position is never attributed to it.
  - Closed positions from the gateway are compared with the recorded ledger by position id.
* **Write side (``reconcile(..., record=True)``):** used only by the opt-in background tick
  (``MAQ_TERMINAL_LEDGER_RECORDING=1``). It records a position snapshot through ``execution_ledger`` and only for a
  verified identity on the terminal's live binding. The ledger refuses everything else: stale, cross-account,
  unverified.
* **Deals:** the gateway (v03.4.8) reports closed POSITIONS (``/trades/closed``), not deal tickets. A deal ticket is
  never derived from a position id. Deal import is reported as unavailable until a gateway route serves genuine
  deal tickets.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import execution_ledger as ledger
from maq_api.db.models import EaAssignment, ExecutionDeal
from maq_api.services.terminal_monitor import TerminalHealth
from maq_api.terminals import Binding, IdentityCheck

DEALS_UNAVAILABLE: Final = "the gateway reports closed positions, not deal tickets: deal import needs a gateway deals route"


def active_ea_magics(session: Session, terminal_id: str) -> dict[int, dict[str, Any]]:
    """The terminal's live EA assignments by magic (the latest row per portfolio and version, status active)."""
    latest: dict[tuple[str, str], EaAssignment] = {}
    for row in session.scalars(select(EaAssignment).order_by(EaAssignment.id)):
        latest[(row.portfolio_id, row.strategy_version_id)] = row
    return {int(a.magic): {"portfolio_id": a.portfolio_id, "strategy_version_id": a.strategy_version_id}
            for a in latest.values()
            if a.status == "active" and a.magic is not None and a.terminal_id == terminal_id}  # fmt: skip


def attribute_positions(
    session: Session, terminal_id: str, positions: list[Any]
) -> list[dict[str, Any]]:
    magics = active_ea_magics(session, terminal_id)
    out = []
    for p in positions:
        magic = int(getattr(p, "magic", 0))
        match = magics.get(magic)
        if match is not None:
            attribution, reason = {"execution_source": "ea", **match}, None
        elif magic == 0:
            attribution, reason = (
                None,
                "magic 0: opened by hand or by a tool without a magic number",
            )
        else:
            attribution, reason = None, "no active assignment with this magic on this terminal"
        out.append({"position_id": str(p.position_id), "symbol": str(p.symbol),
                    "side": str(getattr(p.side, "value", p.side)).lower(), "volume": float(p.volume),
                    "magic": magic, "attribution": attribution, "unattributed_reason": reason})  # fmt: skip
    return out


def reconcile(session: Session, terminal_id: str, health: TerminalHealth, bound: Binding | None,
              check: IdentityCheck, *, now: datetime, record: bool = False) -> dict[str, Any]:  # fmt: skip
    """The terminal's live state against its ledger. Fail closed: nothing is compared without a verified identity."""
    out: dict[str, Any] = {
        "identity": check.status,
        "deals": {"available": False, "reason": DEALS_UNAVAILABLE},
    }
    if check.status != "verified" or bound is None:
        out.update(positions={"available": False, "reason": f"identity {check.status}: {check.detail}"},
                   closed={"available": False, "reason": f"identity {check.status}"},
                   snapshot={"recorded": False, "reason": f"identity {check.status}"})  # fmt: skip
        return out
    if health.positions is None:
        out["positions"] = {
            "available": False,
            "reason": health.positions_error or "positions not read",
        }
    else:
        rows = attribute_positions(session, terminal_id, health.positions)
        out["positions"] = {"available": True, "count": len(rows),
                            "attributed": sum(1 for r in rows if r["attribution"]),
                            "unattributed": sum(1 for r in rows if not r["attribution"]), "items": rows}  # fmt: skip
    if health.closed is None:
        out["closed"] = {
            "available": False,
            "reason": health.closed_error or "closed positions not read",
        }
    else:
        recorded = set(session.scalars(select(ExecutionDeal.position_id).where(
            ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == bound.account_id,
            ExecutionDeal.position_id.is_not(None))))  # fmt: skip
        ids = {str(c.position_id) for c in health.closed}
        out["closed"] = {"available": True, "window_days": 7, "gateway_closed": len(ids),
                         "in_ledger": len(ids & recorded), "not_in_ledger": len(ids - recorded)}  # fmt: skip
    if not record:
        out["snapshot"] = {"recorded": False, "reason": "a read never records"}
        return out
    if health.positions is None or health.identity_observed_at is None:
        out["snapshot"] = {"recorded": False, "reason": "positions unknown"}
        return out
    acc = health.account or {}
    try:
        row = ledger.record_position_snapshot(session, terminal_id, bound.account_id, identity=check,
                                              observed_at=health.identity_observed_at, positions=health.positions,
                                              balance=acc.get("balance"), equity=acc.get("equity"),
                                              margin=acc.get("margin"), now=now)  # fmt: skip
    except ledger.LedgerRefused as error:
        out["snapshot"] = {"recorded": False, "reason": error.code}
        return out
    out["snapshot"] = {
        "recorded": row is not None,
        "reason": None if row is not None else "unchanged (throttled)",
    }
    return out


def record_all(database: Any, monitors: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """The opt-in background tick: reconcile and record every configured terminal (each in its own session)."""
    from datetime import UTC

    from maq_api.terminals import assess, binding, registry

    at = now or datetime.now(UTC)
    out: dict[str, Any] = {}
    with database.session() as session:
        installed = {str(t["terminal_id"]): bool(t["installed"]) for t in registry(session)}
    for terminal_id in monitors.configured():
        with database.session() as session:
            is_installed = installed.get(terminal_id, False)
            bound = binding(session, terminal_id) if is_installed else None
            health = monitors.health(terminal_id)
            check = assess(bound, installed=is_installed, health=health, now=at)
            out[terminal_id] = reconcile(
                session, terminal_id, health, bound, check, now=at, record=True
            )
    return out
