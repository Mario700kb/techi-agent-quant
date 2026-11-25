"""Broker provenance of market data (v03.4.8, F-02 / F-05 / F-06 / F-07).

The MT5 gateway serves whichever account its terminal is logged in to. A quote, a symbol spec or
a deal is therefore only meaningful together with the account identity it was read under. This
module holds that identity and the rules every consumer follows:

* **Identity** = trade server + masked login (``AccountIdentity.key``). The broker company and
  the account kind are recorded with it. The raw login never enters the API: the gateway's
  ``/account`` strips it and ``/status`` reports the masked form only.
* **Captured, never inferred.** The monitor stamps each quote with the identity observed (and
  confirmed after the read) in the same poll; ``market_snapshots`` stores it (migration 0013).
  Legacy rows have NULL provenance = unknown; they are never back-filled from timing.
* **Server-scoped reads exclude unknown rows.** ``server_clause(server)`` is
  ``broker_server = :server``: a NULL row never matches, and no server means no row.
* **Active server.** Factory computations default to the server of the active DEMO broker
  account (the same rule as ``factory.evidence.gateway_server``); a caller may name a server.

Known limit: two accounts on the same server whose logins end in the same three digits share a
masked login, so a switch between exactly those two is not detected from the identity alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, false, select
from sqlalchemy.orm import Session

from maq_api.db.models import BrokerAccount, MarketSnapshot

GATEWAY_SOURCE = "mt5-gateway"


@dataclass(frozen=True)
class AccountIdentity:
    """The gateway's live account identity at one observation (never a raw login)."""

    server: str | None
    login_masked: str | None
    company: str | None = None
    account_kind: str | None = None

    @property
    def key(self) -> tuple[str | None, str | None]:
        return (self.server, self.login_masked)

    def same_account(self, other: AccountIdentity | None) -> bool:
        return other is not None and self.key == other.key

    def as_dict(self) -> dict[str, str | None]:
        """The ``market_snapshots`` provenance columns (also the JSON provenance block)."""
        return {
            "broker_server": self.server,
            "broker_company": self.company,
            "account_kind": self.account_kind,
            "account_login_masked": self.login_masked,
        }


def identity_of(server: Any, login_masked: Any, company: Any = None, kind: Any = None,
                previous: AccountIdentity | None = None) -> AccountIdentity:  # fmt: skip
    """An identity from the gateway's fields; an unreported company keeps the previous one of the
    same account (``terminal_info`` can fail on its own while the account is unchanged)."""

    def text(value: Any, limit: int) -> str | None:
        return str(value)[:limit] if value not in (None, "") else None

    identity = AccountIdentity(text(server, 128), text(login_masked, 32), text(company, 128),
                               text(kind, 16))  # fmt: skip
    if identity.company is None and previous is not None and identity.same_account(previous):
        identity = AccountIdentity(identity.server, identity.login_masked, previous.company,
                                   identity.account_kind)  # fmt: skip
    return identity


def server_clause(server: str | None) -> ColumnElement[bool]:
    """Rows captured under ``server`` only; NULL (unknown) rows never match."""
    if not server:
        return false()
    return MarketSnapshot.broker_server == server


def active_server(session: Session) -> str | None:
    """The server of the active, not deleted DEMO broker account (None without one)."""
    row = session.scalars(select(BrokerAccount.server).where(
        BrokerAccount.is_active.is_(True), BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
    return str(row) if row else None


def quote_provenance(monitor: Any, instrument: str) -> dict[str, str | None] | None:
    """The provenance of the monitor's kept quote of ``instrument`` (None: not an MT5 quote or
    read before provenance existed)."""
    quote = monitor.snapshot.quotes.get(instrument)
    identity = getattr(quote, "identity", None)
    return identity.as_dict() if isinstance(identity, AccountIdentity) else None
