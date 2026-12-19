"""MT-5: safe reconciliation and attribution of one terminal's live state against its recorded ledger.

* **Read side (``reconcile(..., record=False)``):** used by GET handlers; it never writes.
  - Live positions are attributed by magic number to the terminal's own active EA assignments.
  - A position without a matching assignment stays unattributed, with the reason. Nothing is guessed. AI Quant
    trades PAPER only, so a broker position is never attributed to it.
  - Closed positions and broker deals are compared with the recorded ledger.
* **Write side (``reconcile(..., record=True)``):** used only by the opt-in background tick
  (``MAQ_TERMINAL_LEDGER_RECORDING=1``), and only for a verified identity on the terminal's live binding. It records:
  - a position snapshot;
  - the missing broker deals.
  The ledger refuses everything else: stale, cross-account, unverified, a conflicting ticket.
* **Deals (v03.7.0):** the gateway's read-only ``/deals`` serves the broker's own deal tickets, order tickets,
  position ids, magic numbers and fees.
  - Each broker deal is compared with the ledger: missing, matched or conflict.
  - The sync is incremental: the cursor is the newest recorded deal minus an overlap.
  - Imports are idempotent (unique per terminal, account and ticket). A conflicting ticket is refused, never
    overwritten.
  - A gateway without ``/deals`` (an older image) is "unsupported". A deal ticket is never derived from a
    position id.
* Deal history is operational account data: it is never used for research, selection or learning.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api import execution_ledger as ledger
from maq_api.db.models import ExecutionDeal
from maq_api.ea import ownership
from maq_api.services.terminal_monitor import TerminalHealth
from maq_api.terminal_gateways import PRIMARY
from maq_api.terminals import Binding, IdentityCheck

DEALS_UNSUPPORTED: Final = (
    "the terminal's gateway has no deal history route (an image before v03.7.0)"
)
DEALS_NOT_READ_PRIMARY: Final = "primary's deal history is read only while ledger recording is enabled (primary gateway reads unchanged)"
DEAL_OVERLAP: Final = timedelta(hours=1)


def attribute_positions(
    session: Session, terminal_id: str, positions: list[Any]
) -> list[dict[str, Any]]:
    """Each open position with the run it was opened in (``ea.ownership``), or the reason why none is named."""
    found = ownership.runs(session, terminal_id)
    out = []
    for p in positions:
        magic = int(getattr(p, "magic", 0))
        run, reason = ownership.owner(found, magic, getattr(p, "open_time", None))
        attribution = None if run is None else {"execution_source": "ea", **run.as_dict()}
        out.append({"position_id": str(p.position_id), "symbol": str(p.symbol),
                    "side": str(getattr(p.side, "value", p.side)).lower(), "volume": float(p.volume),
                    "magic": magic, "attribution": attribution, "unattributed_reason": reason})  # fmt: skip
    return out


def _opened_at(session: Session, terminal_id: str, account_id: str, deals: list[Any]) -> dict[str, datetime]:
    """When each position of these deals was opened: its first ``in`` deal, in this batch or in the ledger."""
    ids = {str(d.position_id) for d in deals if d.position_id is not None}
    seen: dict[str, datetime] = {}
    recorded = session.execute(select(ExecutionDeal.position_id, func.min(ExecutionDeal.time_utc)).where(
        ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id, ExecutionDeal.entry == "in",
        ExecutionDeal.position_id.in_(ids)).group_by(ExecutionDeal.position_id)).all() if ids else []  # fmt: skip
    for position_id, at in [*((str(p), t) for p, t in recorded), *((str(d.position_id), d.time) for d in deals
                                         if d.position_id is not None and str(getattr(d.entry, "value", d.entry)).lower() == "in")]:  # fmt: skip
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        seen[position_id] = min(at, seen.get(position_id, at))
    return seen


# ---------------------------------------------------------------------------- deals
def _deal_row(deal: Any) -> dict[str, Any]:
    return {"ticket": int(deal.ticket), "order_ticket": deal.order_ticket, "position_id": deal.position_id,
            "symbol": str(deal.symbol), "side": str(getattr(deal.side, "value", deal.side)).lower(),
            "entry": str(getattr(deal.entry, "value", deal.entry)).lower(), "volume": float(deal.volume),
            "price": float(deal.price), "profit": float(deal.profit), "commission": float(deal.commission),
            "swap": float(deal.swap), "fee": float(deal.fee), "magic": int(deal.magic),
            "reason_code": deal.reason_code, "time_utc": deal.time}  # fmt: skip


def deal_cursor(session: Session, terminal_id: str, account_id: str) -> datetime | None:
    """Incremental sync: the newest recorded deal of this account minus the overlap (None: nothing recorded)."""
    newest = session.scalar(select(func.max(ExecutionDeal.time_utc)).where(
        ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id))  # fmt: skip
    if newest is None:
        return None
    newest = newest if newest.tzinfo else newest.replace(tzinfo=UTC)
    return newest - DEAL_OVERLAP


def reconcile_deals(session: Session, terminal_id: str, deal_health: TerminalHealth | None, bound: Binding | None,
                    deal_check: IdentityCheck | None, *, now: datetime, record: bool) -> dict[str, Any]:  # fmt: skip
    """Broker deals against the ledger; with ``record``, import the missing ones (verified identity only)."""
    if deal_health is None:
        reason = (
            DEALS_NOT_READ_PRIMARY if terminal_id == PRIMARY else "no deal reader for this terminal"
        )
        return {"available": False, "reason": reason}
    if deal_health.deals_supported is False:
        return {"available": False, "reason": DEALS_UNSUPPORTED}
    if deal_check is None or deal_check.status != "verified" or bound is None:
        status = deal_check.status if deal_check is not None else "unobserved"
        return {
            "available": False,
            "reason": f"identity {status}: deals are never compared or recorded",
        }
    if deal_health.deals is None:
        return {"available": False, "reason": deal_health.deals_error or "deals not read yet"}
    runs = ownership.runs(session, terminal_id)
    opened = _opened_at(session, terminal_id, bound.account_id, deal_health.deals)
    counts = {"matched": 0, "missing": 0, "conflict": 0, "imported": 0}
    refused: list[dict[str, Any]] = []
    for deal in deal_health.deals:
        row = _deal_row(deal)
        state = ledger.deal_state(session, terminal_id, bound.account_id, row)
        counts[state] += 1
        if not record or state != "missing":
            continue
        match, _ = ownership.owner(runs, row["magic"], opened.get(str(row["position_id"])))
        try:
            outcome, _ = ledger.record_deal(session, terminal_id, bound.account_id, row, environment="demo",
                                            execution_source="ea" if match else None,
                                            strategy_version_id=match.strategy_version_id if match else None,
                                            portfolio_id=match.portfolio_id if match else None, now=now)  # fmt: skip
            counts["imported"] += outcome == "imported"
        except ledger.LedgerRefused as error:
            refused.append({"ticket": row["ticket"], "code": error.code})
    ledger_only = 0
    since = deal_health.deals_since
    if since is not None:
        broker = {int(d.ticket) for d in deal_health.deals}
        recorded = session.scalars(select(ExecutionDeal.ticket).where(
            ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == bound.account_id,
            ExecutionDeal.time_utc >= since)).all()  # fmt: skip
        ledger_only = len(set(recorded) - broker)
    return {"available": True, "window_since": since, "read_at": deal_health.deals_read_at,
            "broker_deals": len(deal_health.deals), **counts, "ledger_only": ledger_only, "refused": refused,
            "recorded": record}  # fmt: skip


# ---------------------------------------------------------------------------- reconcile
def reconcile(session: Session, terminal_id: str, health: TerminalHealth, bound: Binding | None,
              check: IdentityCheck, *, now: datetime, record: bool = False,
              deal_health: TerminalHealth | None = None,
              deal_check: IdentityCheck | None = None) -> dict[str, Any]:  # fmt: skip
    """The terminal's live state against its ledger. Fail closed: nothing is compared without a verified identity."""
    out: dict[str, Any] = {"identity": check.status,
                           "deals": reconcile_deals(session, terminal_id, deal_health, bound, deal_check, now=now,
                                                    record=record)}  # fmt: skip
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


def deal_inputs(monitors: Any, terminal_id: str, bound: Binding | None, installed: bool,
                now: datetime) -> tuple[TerminalHealth | None, IdentityCheck | None]:  # fmt: skip
    """The terminal's deal reader health and its own identity check (primary's reader is separate)."""
    from maq_api.terminals import assess

    reader = monitors.deal_reader(terminal_id) if monitors is not None else None
    if reader is None:
        return None, None
    return reader.health, assess(bound, installed=installed, health=reader.health, now=now)


def record_all(database: Any, monitors: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """The opt-in background tick: reconcile and record every configured terminal (each in its own session)."""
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
            deal_health, deal_check = deal_inputs(monitors, terminal_id, bound, is_installed, at)
            out[terminal_id] = reconcile(session, terminal_id, health, bound, check, now=at, record=True,
                                         deal_health=deal_health, deal_check=deal_check)  # fmt: skip
            reader = monitors.deal_reader(terminal_id)
            if (
                reader is not None
                and bound is not None
                and deal_check is not None
                and deal_check.status == "verified"
            ):
                session.flush()
                reader.deal_since = deal_cursor(session, terminal_id, bound.account_id)
    return out
