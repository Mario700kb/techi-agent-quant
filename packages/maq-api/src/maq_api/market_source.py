"""Which terminal's prices each engine uses (OD-47: two terminals, two engines, no failover).

* ``primary`` (*****361, Standard) serves Intraday: the analysis, Intraday PAPER, the scheduler, the Fusion 2 copies, S0 and
  the strategy router. ``AppContext.monitor`` IS its monitor.
* ``ea-scalping`` (*****870, Raw Spread) serves Scalping Experimental PAPER and the Gold Bot bridge, with a monitor of its own.

A source is a terminal, its broker server, the account type and the account, not a server alone: both terminals are on one
server and still quote other spreads. A consumer names its terminal. A terminal without a market-data monitor raises
``SourceUnavailable``; nothing here ever answers with another terminal's price.

The account type is declared by the operator on the stored account. MT5 does not report it, so it is never guessed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import BrokerAccount, TerminalAccountBinding
from maq_api.market_provenance import AccountIdentity
from maq_api.redaction import mask_login

PRIMARY: Final = "primary"
EA_SCALPING: Final = "ea-scalping"
STANDARD: Final = "standard"
RAW_SPREAD: Final = "raw_spread"
ACCOUNT_TYPES: Final = (STANDARD, RAW_SPREAD)


class SourceUnavailable(RuntimeError):
    """The named terminal has no market-data monitor in this process. Never replaced by another terminal."""


@dataclass(frozen=True)
class Source:
    """Where a price comes from. ``None`` always means unknown."""

    terminal_id: str
    broker_server: str | None = None
    account_type: str | None = None
    account_login_masked: str | None = None

    @property
    def complete(self) -> bool:
        return None not in (self.broker_server, self.account_type, self.account_login_masked)

    def as_dict(self) -> dict[str, str | None]:
        return asdict(self)


@dataclass(frozen=True)
class SourceQuote:
    """One kept quote with everything needed to judge it. Read from memory: never a broker call."""

    source: Source
    instrument: str
    broker_symbol: str | None
    bid: float | None
    ask: float | None
    quote_time: datetime | None  # the broker's own time, UTC
    observed_at: datetime | None  # when this process read it
    quality: str  # fresh | stale | market_closed | unavailable (services.freshness)
    reason: str
    age_seconds: float | None
    specification: dict[str, Any] | None


@dataclass
class MarketSources:
    """The monitors of this process by terminal, resolved at every call (a test or a restart may replace one)."""

    monitors: Callable[[str], Any | None]
    types: dict[str, tuple[str | None, str | None, str | None]] = field(default_factory=dict)  # terminal: server, login, type

    def refresh_types(self, database: Any) -> None:
        """Keep the declared account types in memory: the async chart routes must not read the database."""
        seen = {}
        for terminal_id in (PRIMARY, EA_SCALPING):
            identity = getattr(getattr(self.monitors(terminal_id), "snapshot", None), "identity", None)
            if identity is not None:
                seen[terminal_id] = (identity.server, getattr(identity, "login_masked", None))
        with database.session() as db:
            self.types = {t: (server, login, account_type(db, server, login, t)) for t, (server, login) in seen.items()}

    def kept_type(self, terminal_id: str, server: str | None, login_masked: str | None) -> str | None:
        known = self.types.get(terminal_id)
        return known[2] if known is not None and known[:2] == (server, login_masked) else None

    def monitor(self, terminal_id: str) -> Any:
        found = self.monitors(terminal_id)
        if found is None:
            raise SourceUnavailable(f"terminal {terminal_id} has no market-data monitor")
        return found

    def source(self, terminal_id: str) -> Source:
        identity: AccountIdentity | None = getattr(self.monitor(terminal_id).snapshot, "identity", None)
        if identity is None:
            return Source(terminal_id)
        login = getattr(identity, "login_masked", None)
        return Source(terminal_id, identity.server, self.kept_type(terminal_id, identity.server, login), login)

    def quote(self, terminal_id: str, instrument: str, *, now: datetime | None = None) -> SourceQuote:
        monitor, now = self.monitor(terminal_id), now or datetime.now(UTC)
        kept, verdict = monitor.snapshot.quotes.get(instrument), monitor.verdict(instrument, now=now)
        return SourceQuote(self.source(terminal_id), instrument, getattr(kept, "broker_symbol", None),
                           getattr(kept, "bid", None), getattr(kept, "ask", None), getattr(kept, "quote_time", None),
                           getattr(kept, "observed_at", None), verdict.state.value, getattr(verdict, "reason", ""),
                           verdict.age_seconds, monitor.snapshot.specs.get(instrument))  # fmt: skip


def account_type(db: Session, server: str | None, login_masked: str | None, terminal_id: str) -> str | None:
    """The declared type of the account this terminal is bound to, only when it is the one observed now."""
    bound = bound_account(db, terminal_id)
    if bound is None or bound.server != server or mask_login(bound.login) != login_masked:
        return None
    return bound.account_type


def bound_account(db: Session, terminal_id: str) -> BrokerAccount | None:
    return db.scalars(select(BrokerAccount).join(
        TerminalAccountBinding, TerminalAccountBinding.account_id == BrokerAccount.id).where(
        TerminalAccountBinding.terminal_id == terminal_id, TerminalAccountBinding.unbound_at.is_(None),
        BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
