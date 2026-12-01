"""Multi-terminal foundations (MT-1..MT-4 without a migration): bindings, identity verification, explicit routing.

Nothing here executes or is wired into an execution path: existing trading behaviour is unchanged. It fixes the rules a
future router must follow and exposes the current state read-only (``GET /terminals``):

* **Stable identifiers.** Terminals come from ``attribution.TERMINALS`` (``primary`` = the AI Quant gateway, the
  ``gateway_id`` since 0012; ``ea-scalping`` declared, not installed). Accounts are ``broker_accounts.id``.
* **Binding.** A terminal's expected account: today the active, not deleted DEMO ``broker_accounts`` row for
  ``primary`` (the gateway's configured login); a not installed terminal has none.
* **Identity verification, fail closed.** ``verified`` only when the terminal is connected AND the live identity
  (server, masked login) equals the binding AND the account is DEMO. Anything else (not observed, stale, mismatch,
  REAL) is not verified.
* **Explicit routing, fail closed.** No implicit default once more than one terminal is installed; an unknown or not
  installed terminal, a cross-account request, an unverified identity, REAL, or an EA route without a magic number
  is refused with a stable code.
* **Exposure.** Per terminal from the gateway's live positions (account-specific, with magic numbers), summed into a
  central view; a terminal without data shows ``None``, never zero.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.attribution import TERMINALS, Attribution, Environment, ExecutionSource, mask_login
from maq_api.db.models import BrokerAccount

IdentityStatus = Literal[
    "verified", "mismatch", "unobserved", "unbound", "not_installed", "rejected"
]
PRIMARY: Final = "primary"


class RoutingRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Binding:
    terminal_id: str
    account_id: str
    server: str
    login_masked: str | None
    account_kind: str | None


@dataclass(frozen=True)
class IdentityCheck:
    status: IdentityStatus
    detail: str


def installed_terminals() -> list[str]:
    return [t.terminal_id for t in TERMINALS.values() if t.installed]


def binding(session: Session, terminal_id: str) -> Binding | None:
    """The account a terminal is expected to be logged in to (None: not installed or no active account)."""
    terminal = TERMINALS.get(terminal_id)
    if terminal is None or not terminal.installed or terminal_id != PRIMARY:
        return None  # until 0021 (terminal_account_bindings) only the primary gateway has a binding
    row = session.scalars(select(BrokerAccount).where(
        BrokerAccount.is_active.is_(True), BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
    if row is None:
        return None
    return Binding(terminal_id, row.id, row.server, mask_login(row.login), row.account_kind)


def verify_identity(expected: Binding | None, *, installed: bool, connected: bool, observed_server: str | None,
                    observed_login_masked: str | None, observed_kind: str | None) -> IdentityCheck:  # fmt: skip
    """Fail closed: only a live terminal showing exactly its bound DEMO account is ``verified``."""
    if not installed:
        return IdentityCheck("not_installed", "the terminal is declared, not installed")
    if expected is None:
        return IdentityCheck("unbound", "no active account is bound to the terminal")
    if observed_kind == "real" or (expected.account_kind not in (None, "demo")):
        return IdentityCheck("rejected", "only DEMO accounts are allowed")
    if not connected or observed_server is None:
        return IdentityCheck(
            "unobserved", "the terminal is not connected or has not reported its account"
        )
    if observed_server != expected.server or (
        observed_login_masked is not None and observed_login_masked != expected.login_masked
    ):
        return IdentityCheck("mismatch", "the terminal reports another account than its binding")
    if observed_login_masked is None:
        return IdentityCheck("unobserved", "the terminal has not reported its login")
    return IdentityCheck("verified", "live account equals the binding")


@dataclass(frozen=True)
class RouteRequest:
    execution_source: ExecutionSource
    terminal_id: str | None = None
    account_id: str | None = None
    strategy_id: str | None = None
    strategy_version: str | None = None
    magic: int | None = None
    environment: Environment = "demo"
    portfolio_id: str | None = None


def resolve_route(request: RouteRequest, *, bindings: dict[str, Binding | None],
                  identities: dict[str, IdentityCheck]) -> Attribution:  # fmt: skip
    """The one terminal and account a request may use, with its full attribution; ``RoutingRefused`` otherwise."""
    if request.environment == "real":
        raise RoutingRefused("real_prohibited", "REAL trading is prohibited")
    installed = installed_terminals()
    terminal_id = request.terminal_id
    if terminal_id is None:
        if len(installed) != 1:
            raise RoutingRefused(
                "explicit_terminal_required", "more than one terminal: name the terminal"
            )
        terminal_id = installed[0]
    terminal = TERMINALS.get(terminal_id)
    if terminal is None:
        raise RoutingRefused("unknown_terminal", terminal_id)
    if not terminal.installed:
        raise RoutingRefused("terminal_not_installed", terminal_id)
    bound = bindings.get(terminal_id)
    if bound is None:
        raise RoutingRefused("terminal_unbound", terminal_id)
    if request.account_id is not None and request.account_id != bound.account_id:
        raise RoutingRefused(
            "cross_account_refused", "the request names another account than the terminal's"
        )
    check = identities.get(terminal_id)
    if check is None or check.status != "verified":
        raise RoutingRefused("identity_unverified", check.detail if check else "no identity check")
    if request.execution_source == "ea" and request.magic is None:
        raise RoutingRefused("magic_required", "an EA route needs its magic number")
    if request.strategy_version is None and request.execution_source in ("ea", "strategy_router"):
        raise RoutingRefused(
            "strategy_version_required", "an execution route names its strategy version"
        )
    return Attribution(execution_source=request.execution_source, environment=request.environment,
                       terminal_id=terminal_id, broker_server=bound.server, account_id=bound.account_id,
                       account_login_masked=bound.login_masked, strategy_id=request.strategy_id,
                       strategy_version=request.strategy_version, magic=request.magic,
                       portfolio_id=request.portfolio_id)  # fmt: skip


# ---------------------------------------------------------------------------- read-only view
def _exposure(positions: list[Any] | None) -> dict[str, Any] | None:
    if positions is None:
        return None
    by_symbol: dict[str, dict[str, float]] = defaultdict(
        lambda: {"long": 0.0, "short": 0.0, "floating": 0.0}
    )
    magics: set[int] = set()
    for p in positions:
        side = (
            "long" if str(getattr(p.side, "value", p.side)).lower() in ("buy", "long") else "short"
        )
        entry = by_symbol[str(p.symbol)]
        entry[side] += float(p.volume)
        entry["floating"] += float(p.profit) + float(p.swap) + float(p.commission)
        magics.add(int(getattr(p, "magic", 0)))
    return {"positions": len(positions), "magics": sorted(magics),
            "by_symbol": {k: {n: round(v, 2) for n, v in d.items()} for k, d in sorted(by_symbol.items())}}  # fmt: skip


def view(session: Session, snapshot: Any) -> dict[str, Any]:
    """Every terminal: identity, binding, verification, health and exposure; the central exposure; routing rules."""
    terminals: list[dict[str, Any]] = []
    bindings: dict[str, Binding | None] = {}
    identities: dict[str, IdentityCheck] = {}
    central: dict[str, dict[str, float]] = defaultdict(
        lambda: {"long": 0.0, "short": 0.0, "floating": 0.0}
    )
    complete = True
    for terminal in TERMINALS.values():
        bound = binding(session, terminal.terminal_id)
        live = terminal.terminal_id == PRIMARY and snapshot is not None
        state = getattr(getattr(snapshot, "state", None), "value", None) if live else None
        identity = getattr(snapshot, "identity", None) if live else None
        check = verify_identity(bound, installed=terminal.installed, connected=state == "connected",
                                observed_server=getattr(identity, "server", None),
                                observed_login_masked=getattr(identity, "login_masked", None),
                                observed_kind=getattr(identity, "account_kind", None))  # fmt: skip
        exposure = (
            _exposure(getattr(snapshot, "positions", None))
            if live and check.status == "verified"
            else None
        )
        if terminal.installed and exposure is None:
            complete = False
        for symbol, values in ((exposure or {}).get("by_symbol") or {}).items():
            for name, value in values.items():
                central[symbol][name] += value
        bindings[terminal.terminal_id], identities[terminal.terminal_id] = bound, check
        terminals.append({
            **asdict(terminal),
            "binding": asdict(bound) if bound else None,
            "identity": asdict(check),
            "health": {"connection": state, "checked_at": getattr(snapshot, "checked_at", None) if live else None,
                       "last_ok_at": getattr(snapshot, "last_ok_at", None) if live else None,
                       "latency_ms": getattr(snapshot, "latency_ms", None) if live else None},
            "exposure": exposure,
        })  # fmt: skip
    try:
        implicit = resolve_route(RouteRequest(execution_source="strategy_router", strategy_version="0" * 64),
                                 bindings=bindings, identities=identities).terminal_id  # fmt: skip
        implicit_refusal = None
    except RoutingRefused as error:
        implicit, implicit_refusal = None, error.code
    return {
        "terminals": terminals,
        "central_exposure": {"complete": complete,
                             "by_symbol": {k: {n: round(v, 2) for n, v in d.items()} for k, d in sorted(central.items())}},
        "routing": {"installed": installed_terminals(), "implicit_route": implicit,
                    "implicit_refusal": implicit_refusal,
                    "rules": ["explicit terminal once more than one is installed", "no cross-account routes",
                              "verified DEMO identity required", "REAL prohibited", "EA routes carry a magic number"]},
        "execution": "read only: no route here can place, change or close an order",
    }  # fmt: skip
