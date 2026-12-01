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
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.attribution import TERMINALS, Attribution, Environment, ExecutionSource, mask_login
from maq_api.db.models import BrokerAccount, TerminalAccountBinding, TradingTerminal

IdentityStatus = Literal[
    "verified", "mismatch", "unobserved", "unbound", "not_installed", "rejected", "stale"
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
    """The terminal's LIVE recorded binding (0021 ``terminal_account_bindings``); None: unbound. No fallback."""
    row = session.execute(
        select(TerminalAccountBinding, BrokerAccount)
        .join(BrokerAccount, BrokerAccount.id == TerminalAccountBinding.account_id)
        .where(
            TerminalAccountBinding.terminal_id == terminal_id,
            TerminalAccountBinding.unbound_at.is_(None),
        )
    ).first()
    if row is None:
        return None
    account = row[1]
    return Binding(
        terminal_id, account.id, account.server, mask_login(account.login), account.account_kind
    )


def legacy_active_account(session: Session) -> dict[str, Any] | None:
    """The active DEMO account row (the gateway's configured login): a hint only, never a binding."""
    row = session.scalars(select(BrokerAccount).where(
        BrokerAccount.is_active.is_(True), BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
    if row is None:
        return None
    return {"account_id": row.id, "server": row.server, "login_masked": mask_login(row.login),
            "account_kind": row.account_kind}  # fmt: skip


def registry(session: Session) -> list[dict[str, Any]]:
    """Registered terminals (0021 ``trading_terminals``) plus terminals only declared in code (not registered)."""
    rows = {
        t.id: t
        for t in session.scalars(select(TradingTerminal).order_by(TradingTerminal.created_at))
    }
    out = [{"terminal_id": t.id, "role": t.role, "label": t.label, "installed": t.installed,
            "environment": t.environment, "broker_name": t.broker_name, "broker_server": t.broker_server,
            "registered": True} for t in rows.values()]  # fmt: skip
    out += [{"terminal_id": t.terminal_id, "role": t.role, "label": t.label, "installed": False,
             "environment": "demo", "broker_name": None, "broker_server": None, "registered": False}
            for t in TERMINALS.values() if t.terminal_id not in rows]  # fmt: skip
    return out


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


def resolve_route(request: RouteRequest, *, bindings: dict[str, Binding | None], identities: dict[str, IdentityCheck],
                  installed: list[str] | None = None) -> Attribution:  # fmt: skip  # fmt: skip
    """The one terminal and account a request may use, with its full attribution; ``RoutingRefused`` otherwise."""
    if request.environment == "real":
        raise RoutingRefused("real_prohibited", "REAL trading is prohibited")
    installed = installed_terminals() if installed is None else installed
    terminal_id = request.terminal_id
    if terminal_id is None:
        if len(installed) != 1:
            raise RoutingRefused(
                "explicit_terminal_required", "more than one terminal: name the terminal"
            )
        terminal_id = installed[0]
    if terminal_id not in TERMINALS and terminal_id not in installed:
        raise RoutingRefused("unknown_terminal", terminal_id)
    if terminal_id not in installed:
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


def _health(terminal_id: str, snapshot: Any, monitors: Any) -> Any:
    from maq_api.services.terminal_monitor import not_configured, primary_health

    if monitors is not None:
        return monitors.health(terminal_id)
    if terminal_id == PRIMARY and snapshot is not None:
        return primary_health(snapshot, 120)
    return not_configured(terminal_id)


def assess(bound: Binding | None, *, installed: bool, health: Any, now: datetime) -> IdentityCheck:
    """MT-5 identity check over a terminal's own health. Fail closed on mismatch, stale heartbeat or no gateway."""
    ident = health.identity or {}
    check = verify_identity(bound, installed=installed, connected=health.state == "connected",
                            observed_server=ident.get("server"), observed_login_masked=ident.get("login_masked"),
                            observed_kind=ident.get("account_kind"))  # fmt: skip
    if check.status == "verified" and not health.live(now):
        return IdentityCheck("stale", "the terminal's heartbeat is missing or older than its limit")
    if check.status == "unobserved" and health.state == "rejected":
        return IdentityCheck("rejected", health.detail or "only DEMO accounts are allowed")
    if check.status == "unobserved" and not health.configured:
        return IdentityCheck("unobserved", "no gateway is configured for this terminal")
    return check


def view(
    session: Session, snapshot: Any = None, *, monitors: Any = None, now: datetime | None = None
) -> dict[str, Any]:
    """Every terminal: identity, binding, verification, heartbeat, permissions and exposure; the central exposure.

    ``monitors`` (``services.terminal_monitor.TerminalMonitors``) gives each terminal its own health. Without it,
    only ``primary`` is observed, from the market monitor ``snapshot``."""
    from maq_api import terminal_gateways

    at = (now or datetime.now(UTC)).astimezone(UTC)
    terminals: list[dict[str, Any]] = []
    bindings: dict[str, Binding | None] = {}
    identities: dict[str, IdentityCheck] = {}
    central: dict[str, dict[str, float]] = defaultdict(
        lambda: {"long": 0.0, "short": 0.0, "floating": 0.0}
    )
    complete = True
    configs = getattr(monitors, "configs", {}) if monitors is not None else {}
    for terminal in registry(session):
        terminal_id = str(terminal["terminal_id"])
        installed = bool(terminal["installed"])
        bound = binding(session, terminal_id) if installed else None
        health = _health(terminal_id, snapshot, monitors)
        check = assess(bound, installed=installed, health=health, now=at)
        exposure = _exposure(health.positions) if check.status == "verified" else None
        if installed and exposure is None:
            complete = False
        for symbol, values in ((exposure or {}).get("by_symbol") or {}).items():
            for name, value in values.items():
                central[symbol][name] += value
        bindings[terminal_id], identities[terminal_id] = bound, check
        monitor = health.view(at)
        config = configs.get(terminal_id)
        terminals.append({
            **terminal,
            "binding": asdict(bound) if bound else None,
            "identity": asdict(check),
            "health": {"connection": monitor["state"] if health.configured else None, "checked_at": health.checked_at,
                       "last_ok_at": health.last_heartbeat_at, "latency_ms": health.latency_ms},
            "monitor": monitor,
            "gateway": config.view() if config is not None else None,
            "permissions": terminal_gateways.permissions(config),
            "exposure": exposure,
        })  # fmt: skip
    installed_ids = [t["terminal_id"] for t in terminals if t["installed"]]
    try:
        implicit = resolve_route(RouteRequest(execution_source="strategy_router", strategy_version="0" * 64),
                                 bindings=bindings, identities=identities, installed=installed_ids).terminal_id  # fmt: skip
        implicit_refusal = None
    except RoutingRefused as error:
        implicit, implicit_refusal = None, error.code
    return {
        "terminals": terminals,
        "legacy_active_account": legacy_active_account(session),
        "configured_gateways": sorted(configs) if monitors is not None else ([PRIMARY] if snapshot is not None else []),
        "central_exposure": {"complete": complete,
                             "by_symbol": {k: {n: round(v, 2) for n, v in d.items()} for k, d in sorted(central.items())}},
        "routing": {"installed": installed_ids, "implicit_route": implicit, "implicit_refusal": implicit_refusal,
                    "rules": ["explicit terminal once more than one is installed", "no cross-account routes",
                              "verified DEMO identity with a fresh heartbeat required", "REAL prohibited",
                              "EA routes carry a magic number", "global locks override every terminal permission"]},
        "execution": "read only: no route here can place, change or close an order",
    }  # fmt: skip


# ---------------------------------------------------------------------------- MT-3 detail
#: The current production risk settings, shown read only and never changed by 0021 (account limits are declarations).
CURRENT_RISK_SETTINGS: Final = {
    "ai_quant": {
        "source": "services.signal_paper (AI signal PAPER)",
        "default_risk_per_trade": 0.01,
        "note": "unchanged by 0021",
    },
    "ea": {
        "source": "ea.compile (EA experimental PAPER, OD-12 scope)",
        "default_risk_per_trade": 0.0025,
        "max_risk_per_trade": 0.01,
        "note": "unchanged by 0021; EA limits stay separate",
    },
}


def detail(
    session: Session,
    snapshot: Any,
    terminal_id: str,
    *,
    now: datetime | None = None,
    monitors: Any = None,
) -> dict[str, Any] | None:
    """One terminal: binding history, assignments, positions (fresh or stale), deals, performance and risk.

    Only recorded data is shown; a section without data says so (``None`` / ``available: false``), never zero."""
    from maq_api.db.models import (
        AccountPositionSnapshot,
        AccountRiskLimit,
        EaAssignment,
        ExecutionDeal,
        StrategyAssignment,
    )
    from maq_api.execution_ledger import SNAPSHOT_MAX_AGE
    from maq_api.services.terminal_reconcile import deal_inputs, reconcile

    at = (now or datetime.now(UTC)).astimezone(UTC)
    entry = next(
        (
            t
            for t in view(session, snapshot, monitors=monitors, now=at)["terminals"]
            if t["terminal_id"] == terminal_id
        ),
        None,
    )
    if entry is None:
        return None
    health = _health(terminal_id, snapshot, monitors)
    bound = binding(session, terminal_id) if entry["installed"] else None
    deal_health, deal_check = deal_inputs(
        monitors, terminal_id, bound, bool(entry["installed"]), at
    )
    reconciliation = reconcile(session, terminal_id, health, bound, IdentityCheck(**entry["identity"]), now=at,
                               deal_health=deal_health, deal_check=deal_check)  # fmt: skip
    history = [{"account_id": b.account_id, "bound_at": b.bound_at, "unbound_at": b.unbound_at, "reason": b.reason,
                "recorded_by": b.recorded_by}
               for b in session.scalars(select(TerminalAccountBinding).where(TerminalAccountBinding.terminal_id == terminal_id)
                                        .order_by(TerminalAccountBinding.bound_at.desc()).limit(20))]  # fmt: skip
    router = [{"strategy_version_id": a.strategy_version_id, "mode": a.mode, "created_at": a.created_at}
              for a in session.scalars(select(StrategyAssignment).where(StrategyAssignment.gateway_id == terminal_id)
                                       .order_by(StrategyAssignment.id.desc()).limit(10))]  # fmt: skip
    ea = [{"portfolio_id": a.portfolio_id, "strategy_version_id": a.strategy_version_id, "magic": a.magic,
           "status": a.status, "created_at": a.created_at}
          for a in session.scalars(select(EaAssignment).where(EaAssignment.terminal_id == terminal_id)
                                   .order_by(EaAssignment.id.desc()).limit(10))]  # fmt: skip
    account_id = (entry.get("binding") or {}).get("account_id")
    positions: dict[str, Any] = {
        "available": False,
        "reason": "no bound account" if not account_id else "no snapshot recorded",
    }
    deals: list[dict[str, Any]] = []
    performance: dict[str, Any] = {"available": False, "reason": "no deals recorded"}
    risk: list[dict[str, Any]] = []
    if account_id:
        snap = session.scalars(select(AccountPositionSnapshot).where(
            AccountPositionSnapshot.terminal_id == terminal_id, AccountPositionSnapshot.account_id == account_id)
            .order_by(AccountPositionSnapshot.observed_at.desc()).limit(1)).first()  # fmt: skip
        if snap is not None:
            observed = (
                snap.observed_at
                if snap.observed_at.tzinfo
                else snap.observed_at.replace(tzinfo=UTC)
            )
            positions = {"available": True, "observed_at": observed, "stale": at - observed > SNAPSHOT_MAX_AGE,
                         "positions": snap.positions, "balance": snap.balance, "equity": snap.equity}  # fmt: skip
        rows = session.scalars(select(ExecutionDeal).where(
            ExecutionDeal.terminal_id == terminal_id, ExecutionDeal.account_id == account_id)
            .order_by(ExecutionDeal.time_utc.desc()).limit(200)).all()  # fmt: skip
        deals = [{"ticket": d.ticket, "symbol": d.symbol, "side": d.side, "entry": d.entry, "volume": d.volume,
                  "price": d.price, "profit": d.profit, "commission": d.commission, "swap": d.swap, "magic": d.magic,
                  "strategy_version_id": d.strategy_version_id, "time_utc": d.time_utc,
                  "ticket_order": d.order_ticket, "position_id": d.position_id, "execution_source": d.execution_source,
                  "fee": (d.raw or {}).get("fee")} for d in rows[:50]]  # fmt: skip
        if rows:
            by: dict[str, dict[str, Any]] = {}
            for d in rows:
                key = d.strategy_version_id or (
                    f"magic {d.magic}" if d.magic is not None else "unattributed"
                )
                g = by.setdefault(key, {"deals": 0, "net": 0.0})
                g["deals"] += 1
                g["net"] += float(d.profit) + float(d.commission) + float(d.swap)
            performance = {"available": True, "basis": "recorded deals of this account (latest 200)",
                           "by_strategy": {k: {"deals": v["deals"], "net": round(v["net"], 2)} for k, v in by.items()}}  # fmt: skip
        for scope in ("ai_quant", "ea"):
            limit = session.scalars(select(AccountRiskLimit).where(
                AccountRiskLimit.account_id == account_id, AccountRiskLimit.scope == scope)
                .order_by(AccountRiskLimit.effective_from.desc()).limit(1)).first()  # fmt: skip
            if limit is not None:
                risk.append({"scope": scope, "max_risk_per_trade": limit.max_risk_per_trade,
                             "max_open_risk": limit.max_open_risk, "max_account_drawdown": limit.max_account_drawdown,
                             "max_exposure_lots": limit.max_exposure_lots, "max_positions": limit.max_positions,
                             "enforced": limit.enforced, "effective_from": limit.effective_from})  # fmt: skip
    return {**entry, "binding_history": history, "assignments": {"strategy_router": router, "ea": ea},
            "positions": positions, "deals": deals, "performance": performance, "reconciliation": reconciliation,
            "risk": {"declared_limits": risk, "declared_note": "declared only: no account limit is enforced (0021)",
                     "current_settings": CURRENT_RISK_SETTINGS},
            "execution": "read only: nothing here can place, change or close an order"}  # fmt: skip
