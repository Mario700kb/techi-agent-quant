"""MT-2: account-specific persistence and attribution over migration 0021 (writers; nothing here places an order).

* ``bind_account``             audited binding of an account to a terminal: only an installed, non-REAL terminal and a
                               DEMO, not deleted account; one live account per terminal and one live terminal per
                               account (DB indexes); a re-bind closes the previous binding (``unbound_at``, once).
* ``record_position_snapshot`` positions of the bound account, only with a verified identity and fresh data
                               (``SNAPSHOT_MAX_AGE``); unchanged positions inside ``SNAPSHOT_MIN_INTERVAL`` are not
                               written again (retention: rows are kept; volume is bounded by the throttle).
* ``record_deal``              one deal, duplicate-proof (UNIQUE terminal, account, ticket): the same deal again is
                               ``unchanged``, a different deal under a known ticket is refused.
* ``record_order_event``       one order event, idempotent (UNIQUE terminal, account, client order id, state).

Every writer refuses a cross-account record (the account must be the terminal's live binding) and REAL. Values a
source does not report stay NULL; nothing is inferred. The gateway and EA readers that will call these are fed by
isolated fixtures until a second terminal exists; no execution route is activated.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AccountPositionSnapshot,
    BrokerAccount,
    ExecutionDeal,
    ExecutionOrder,
    TerminalAccountBinding,
    TradingTerminal,
)
from maq_api.security import audit
from maq_api.terminals import IdentityCheck

SNAPSHOT_MAX_AGE: Final = timedelta(
    seconds=60
)  # older observations are stale: refused, never stored as current
SNAPSHOT_MIN_INTERVAL: Final = timedelta(
    minutes=5
)  # unchanged positions are not stored more often than this
CLIENT_ORDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,63}")
ENVIRONMENTS: Final = ("demo", "lab")


class LedgerRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def live_binding(session: Session, terminal_id: str) -> TerminalAccountBinding | None:
    return session.scalars(select(TerminalAccountBinding).where(
        TerminalAccountBinding.terminal_id == terminal_id, TerminalAccountBinding.unbound_at.is_(None))).first()  # fmt: skip


def _bound_account(session: Session, terminal_id: str, account_id: str) -> TerminalAccountBinding:
    binding = live_binding(session, terminal_id)
    if binding is None:
        raise LedgerRefused("terminal_unbound", terminal_id)
    if binding.account_id != account_id:
        raise LedgerRefused(
            "cross_account_refused", "the record names another account than the terminal's binding"
        )
    return binding


def bind_account(session: Session, terminal_id: str, account_id: str, *, actor: str | None, reason: str,
                 now: datetime | None = None) -> TerminalAccountBinding:  # fmt: skip
    """Record (audited) that ``terminal_id`` is logged in to ``account_id``; refuses REAL and cross-terminal use."""
    at = _now(now)
    terminal = session.get(TradingTerminal, terminal_id)
    if terminal is None:
        raise LedgerRefused("unknown_terminal", terminal_id)
    if terminal.environment == "real":
        raise LedgerRefused("real_prohibited", "a REAL terminal is never bound")
    if not terminal.installed:
        raise LedgerRefused("terminal_not_installed", terminal_id)
    account = session.get(BrokerAccount, account_id)
    if account is None or account.deleted_at is not None:
        raise LedgerRefused("unknown_account", account_id)
    if account.account_kind not in (
        None,
        "demo",
    ):  # unknown until the first login; identity needs a live DEMO
        raise LedgerRefused("real_prohibited", "only DEMO accounts are bound")
    if len(reason.strip()) < 3:
        raise LedgerRefused("reason_required")
    elsewhere = session.scalars(select(TerminalAccountBinding).where(
        TerminalAccountBinding.account_id == account_id, TerminalAccountBinding.unbound_at.is_(None),
        TerminalAccountBinding.terminal_id != terminal_id)).first()  # fmt: skip
    if elsewhere is not None:
        raise LedgerRefused(
            "account_bound_elsewhere", f"the account is live on terminal {elsewhere.terminal_id}"
        )
    current = live_binding(session, terminal_id)
    if current is not None and current.account_id == account_id:
        return current
    if current is not None:
        if (
            _aware(current.bound_at) >= at
        ):  # the window must be positive (ck_binding_window): refuse, never crash
            raise LedgerRefused(
                "binding_too_soon", "a new binding must start after the current one"
            )
        current.unbound_at = at
        session.flush()
    event = audit.append(session, action="terminal.bind_account", target_type="terminal", target_id=terminal_id,
                         summary=f"terminal {terminal_id} bound to account {account_id}", actor=actor,
                         details={"account_id": account_id, "previous": current.account_id if current else None,
                                  "reason": reason})  # fmt: skip
    row = TerminalAccountBinding(terminal_id=terminal_id, account_id=account_id, bound_at=at, reason=reason,
                                 recorded_by=actor, audit_event_id=event.id)  # fmt: skip
    session.add(row)
    try:
        session.flush()
    except IntegrityError as error:
        raise LedgerRefused(
            "binding_conflict", "a concurrent binding holds the terminal or the account"
        ) from error
    return row


def unbind_account(
    session: Session,
    terminal_id: str,
    *,
    actor: str | None,
    reason: str,
    now: datetime | None = None,
) -> TerminalAccountBinding | None:
    """Close the terminal's live binding (audited); None when nothing was bound. The terminal's data is then
    unverified (fail closed) until a new binding exists. The terminal itself is not logged out."""
    at = _now(now)
    if len(reason.strip()) < 3:
        raise LedgerRefused("reason_required")
    current = live_binding(session, terminal_id)
    if current is None:
        return None
    if _aware(current.bound_at) >= at:
        raise LedgerRefused("binding_too_soon", "the binding cannot end before it starts")
    current.unbound_at = at
    session.flush()
    audit.append(session, action="terminal.unbind_account", target_type="terminal", target_id=terminal_id,
                 summary=f"terminal {terminal_id} unbound from account {current.account_id}", actor=actor,
                 details={"account_id": current.account_id, "reason": reason})  # fmt: skip
    return current


def _position_rows(positions: Sequence[Any]) -> list[dict[str, Any]]:
    rows = []
    for p in positions:
        side = str(getattr(getattr(p, "side", None), "value", getattr(p, "side", ""))).lower()
        rows.append({"position_id": str(p.position_id), "symbol": str(p.symbol), "side": side,
                     "volume": float(p.volume), "magic": int(getattr(p, "magic", 0)), "profit": float(p.profit),
                     "swap": float(getattr(p, "swap", 0.0)), "commission": float(getattr(p, "commission", 0.0))})  # fmt: skip
    return sorted(rows, key=lambda r: r["position_id"])


def record_position_snapshot(session: Session, terminal_id: str, account_id: str, *, identity: IdentityCheck,
                             observed_at: datetime, positions: Sequence[Any], balance: float | None = None,
                             equity: float | None = None, margin: float | None = None,
                             now: datetime | None = None) -> AccountPositionSnapshot | None:  # fmt: skip
    """Store the bound account's positions; None when unchanged inside the throttle. Refuses stale or unverified."""
    at = _now(now)
    if identity.status != "verified":
        raise LedgerRefused("identity_unverified", identity.detail)
    _bound_account(session, terminal_id, account_id)
    observed = observed_at.astimezone(UTC)
    if at - observed > SNAPSHOT_MAX_AGE or observed > at + timedelta(seconds=5):
        raise LedgerRefused(
            "stale_snapshot", f"observed {observed.isoformat()}, now {at.isoformat()}"
        )
    rows = _position_rows(positions)
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    last = session.scalars(select(AccountPositionSnapshot).where(
        AccountPositionSnapshot.terminal_id == terminal_id, AccountPositionSnapshot.account_id == account_id)
        .order_by(AccountPositionSnapshot.observed_at.desc()).limit(1)).first()  # fmt: skip
    if (
        last is not None
        and last.positions_sha256 == digest
        and observed - _aware(last.observed_at) < SNAPSHOT_MIN_INTERVAL
    ):
        return None
    row = AccountPositionSnapshot(terminal_id=terminal_id, account_id=account_id, observed_at=observed,
                                  balance=_dec(balance), equity=_dec(equity), margin=_dec(margin), positions=rows,
                                  positions_sha256=digest)  # fmt: skip
    session.add(row)
    session.flush()
    return row


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _dec(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 2)))


DEAL_FIELDS: Final = ("ticket", "symbol", "side", "entry", "volume", "price", "profit", "time_utc")


def deal_values(deal: Mapping[str, Any]) -> dict[str, Any]:
    """The compared columns of one deal, normalized exactly as stored (Decimal, aware UTC time)."""
    return {"symbol": str(deal["symbol"]), "side": str(deal["side"]).lower(), "entry": str(deal["entry"]).lower(),
            "volume": Decimal(str(deal["volume"])), "price": Decimal(str(deal["price"])),
            "profit": Decimal(str(deal["profit"])), "commission": Decimal(str(deal.get("commission") or 0)),
            "swap": Decimal(str(deal.get("swap") or 0)),
            "magic": int(deal["magic"]) if deal.get("magic") is not None else None,
            "time_utc": _aware(deal["time_utc"]) if isinstance(deal["time_utc"], datetime)
            else datetime.fromisoformat(str(deal["time_utc"]).replace("Z", "+00:00"))}  # fmt: skip


def deal_state(session: Session, terminal_id: str, account_id: str, deal: Mapping[str, Any]) -> str:
    """Read only: ``missing`` / ``matched`` / ``conflict`` for one broker deal against the ledger."""
    existing = session.scalars(select(ExecutionDeal).where(
        ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id,
        ExecutionDeal.ticket == int(deal["ticket"]))).first()  # fmt: skip
    if existing is None:
        return "missing"
    values = deal_values(deal)
    return "matched" if all(_eq(getattr(existing, k), v) for k, v in values.items()) else "conflict"


def record_deal(session: Session, terminal_id: str, account_id: str, deal: Mapping[str, Any], *, environment: str,
                execution_source: str | None = None, strategy_version_id: str | None = None,
                portfolio_id: str | None = None, now: datetime | None = None) -> tuple[str, ExecutionDeal]:  # fmt: skip
    """One deal: ``imported`` or ``unchanged`` (same ticket, same content); a conflicting ticket is refused."""
    if environment not in ENVIRONMENTS:
        raise LedgerRefused(
            "real_prohibited" if environment == "real" else "invalid_environment", environment
        )
    missing = [f for f in DEAL_FIELDS if deal.get(f) in (None, "")]
    if missing:
        raise LedgerRefused("incomplete_deal", ", ".join(missing))
    _bound_account(session, terminal_id, account_id)
    ticket = int(deal["ticket"])
    values = deal_values(deal)
    existing = session.scalars(select(ExecutionDeal).where(
        ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id,
        ExecutionDeal.ticket == ticket)).first()  # fmt: skip
    if existing is not None:
        same = all(_eq(getattr(existing, k), v) for k, v in values.items())
        if not same:
            raise LedgerRefused(
                "deal_conflict", f"ticket {ticket} is already recorded with other values"
            )
        return "unchanged", existing
    row = ExecutionDeal(terminal_id=terminal_id, account_id=account_id, ticket=ticket,
                        order_ticket=deal.get("order_ticket"), position_id=deal.get("position_id"),
                        strategy_version_id=strategy_version_id, execution_source=execution_source,
                        environment=environment, portfolio_id=portfolio_id, recorded_at=_now(now),
                        raw=json.loads(json.dumps(dict(deal), default=str)), **values)  # fmt: skip
    try:
        with session.begin_nested():  # the row is added inside: opening a savepoint flushes what is already pending, outside it
            session.add(row)
            session.flush()
    except IntegrityError:
        again = session.scalars(select(ExecutionDeal).where(
            ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id,
            ExecutionDeal.ticket == ticket)).first()  # fmt: skip
        if again is None or not all(_eq(getattr(again, k), v) for k, v in values.items()):
            raise LedgerRefused("deal_conflict", f"ticket {ticket}") from None
        return "unchanged", again
    return "imported", row


def _eq(stored: Any, value: Any) -> bool:
    if isinstance(value, datetime):
        return _aware(stored) == value
    if isinstance(value, Decimal):
        return stored is not None and Decimal(str(stored)) == value
    return bool(stored == value)


ORDER_STATES: Final = ("requested", "placed", "filled", "cancelled", "rejected", "expired")


def record_order_event(session: Session, terminal_id: str, account_id: str, *, client_order_id: str, state: str,
                       symbol: str, side: str, volume: float, execution_source: str, environment: str,
                       price: float | None = None, ticket: int | None = None, magic: int | None = None,
                       strategy_version_id: str | None = None, portfolio_id: str | None = None,
                       now: datetime | None = None) -> tuple[str, ExecutionOrder]:  # fmt: skip
    """One order event, idempotent on (terminal, account, client order id, state). Records only: never sends."""
    if environment not in ENVIRONMENTS:
        raise LedgerRefused(
            "real_prohibited" if environment == "real" else "invalid_environment", environment
        )
    if not CLIENT_ORDER_ID.fullmatch(client_order_id):
        raise LedgerRefused("invalid_client_order_id")
    if state not in ORDER_STATES or execution_source not in ("strategy_router", "ea"):
        raise LedgerRefused("invalid_order_event")
    if execution_source == "ea" and magic is None:
        raise LedgerRefused("magic_required", "an EA order carries its magic number")
    _bound_account(session, terminal_id, account_id)
    existing = session.scalars(select(ExecutionOrder).where(
        ExecutionOrder.terminal_id == terminal_id, ExecutionOrder.account_id == account_id,
        ExecutionOrder.client_order_id == client_order_id, ExecutionOrder.state == state)).first()  # fmt: skip
    if existing is not None:
        return "unchanged", existing
    row = ExecutionOrder(terminal_id=terminal_id, account_id=account_id, client_order_id=client_order_id, state=state,
                         symbol=symbol, side=side.lower(), volume=Decimal(str(volume)),
                         price=None if price is None else Decimal(str(price)), ticket=ticket, magic=magic,
                         strategy_version_id=strategy_version_id, execution_source=execution_source,
                         environment=environment, portfolio_id=portfolio_id, event_at=_now(now), raw={})  # fmt: skip
    session.add(row)
    session.flush()
    return "imported", row
