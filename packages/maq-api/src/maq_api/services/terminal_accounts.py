"""Multi-terminal account management (v03.7.x): the existing MT5 account workflow, per terminal.

There is one account system. The terminal dimension is added to it.

* **Accounts and credentials:** unchanged. They live in ``broker_accounts`` and the credential store
  (``services.mt5_accounts``). Passwords are write-only, sealed per account, and never returned. A password is
  ``master`` or ``investor`` (read only: MT5 never lets an investor login trade).
* **Primary (AI Quant):** keeps the existing activation (``is_active`` + ``AccountTransitions`` + ``Mt5Reconciler``).
  An account bound to another terminal is refused there (``account_bound_elsewhere``).
* **Further terminals:**
  - **Assign** an account: an audited 0021 binding. It is refused for a REAL or off-allowlist account, for the
    account active on primary, and for an account bound elsewhere.
  - **Connect:** decrypt the bound account's password and send it ONLY to this terminal's own gateway admin route
    (its own URL, admin token and CA), through the existing ``run_login``. The result is recorded with
    ``record_login(activate=False)``, so primary's active account never changes.
  - **Disconnect:** close the binding. The terminal's data is then unverified (fail closed).
* **Connection is not trading.** No step here touches a lock, a permission or an order route. Effective trading
  permissions stay global locks AND terminal (``terminal_gateways.permissions``).
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from maq_api import execution_ledger as ledger
from maq_api.redaction import mask_account_numbers
from maq_api.services import mt5_accounts
from maq_api.services.ai_accounts import ConfigError
from maq_api.services.mt5_accounts import GatewayAdmin, LoginOutcome
from maq_api.terminal_gateways import PRIMARY, TerminalGatewayConfig

#: No uncontrolled authentication retries: a failed login waits, and repeated failures wait an hour.
FAILURE_COOLDOWN = timedelta(seconds=60)
FAILURE_WINDOW = timedelta(hours=1)
MAX_FAILURES_PER_WINDOW = 5


def _refusal(error: ledger.LedgerRefused) -> ConfigError:
    return ConfigError(409, error.code, str(error), "terminal")


@dataclass
class TerminalAccounts:
    """One gateway admin client and one switch lock per further terminal."""

    configs: dict[str, TerminalGatewayConfig]
    admins: dict[str, GatewayAdmin] = field(default_factory=dict)
    locks: dict[str, threading.Lock] = field(default_factory=dict)
    failures: dict[str, deque[datetime]] = field(default_factory=dict)
    last_login: dict[str, dict[str, Any]] = field(default_factory=dict)
    clock: Any = None  # tests inject a clock; default UTC now

    def _now(self) -> datetime:
        now: datetime = self.clock() if self.clock is not None else datetime.now(UTC)
        return now

    def cooldown_until(self, terminal_id: str) -> datetime | None:
        """When the next login of this terminal is allowed (None: now)."""
        now = self._now()
        recent = [t for t in self.failures.get(terminal_id, deque()) if now - t < FAILURE_WINDOW]
        if not recent:
            return None
        if len(recent) >= MAX_FAILURES_PER_WINDOW:
            until = recent[-MAX_FAILURES_PER_WINDOW] + FAILURE_WINDOW
        else:
            until = recent[-1] + FAILURE_COOLDOWN
        return until if until > now else None

    @classmethod
    def build(cls, configs: dict[str, TerminalGatewayConfig]) -> TerminalAccounts:
        admins = {tid: GatewayAdmin(url=c.url, admin_token=c.admin_token, read_token=c.token, verify=c.verify)
                  for tid, c in configs.items() if tid != PRIMARY}  # fmt: skip
        return cls(configs, admins, {tid: threading.Lock() for tid in admins})

    def busy(self, terminal_id: str) -> str | None:
        """Why the terminal's data must wait: one of our own logins is running on it."""
        lock = self.locks.get(terminal_id)
        return f"a login is running on terminal {terminal_id}" if lock is not None and lock.locked() else None

    def management(self, terminal_id: str) -> dict[str, Any]:
        """What the dashboard may offer for this terminal (never a secret)."""
        if terminal_id == PRIMARY:
            return {"mode": "activation", "admin_route": None,
                    "note": "primary uses the existing activation (Settings > MT5 accounts)"}  # fmt: skip
        admin = self.admins.get(terminal_id)
        until = self.cooldown_until(terminal_id)
        return {"mode": "binding", "admin_route": bool(admin and admin.configured),
                "gateway_configured": terminal_id in self.configs,
                "last_login": self.last_login.get(terminal_id),
                "retry_after": until.isoformat() if until else None,
                "note": None if admin and admin.configured else
                "this terminal's gateway has no admin route: accounts can be assigned, and the terminal "
                "keeps its host-provisioned login until an admin token is configured"}  # fmt: skip

    def _target(self, terminal_id: str) -> None:
        if terminal_id == PRIMARY:
            raise ConfigError(409, "primary_uses_activation", "primary's account is managed by activation "
                              "(Settings > MT5 accounts)", "terminal")  # fmt: skip

    def assign(self, db: Session, actor: str, terminal_id: str, account_id: str, reason: str,
               allowed: frozenset[str]) -> dict[str, Any]:  # fmt: skip
        self._target(terminal_id)
        account = mt5_accounts.get(db, account_id)
        refused = mt5_accounts.check_target(account, allowed)  # REAL, off-allowlist, deleted
        if refused is not None:
            raise refused
        if account.is_active:
            raise ConfigError(409, "account_active_on_primary", "this account is primary's active account; "
                              "a terminal account is never shared", "account")  # fmt: skip
        try:
            row = ledger.bind_account(db, terminal_id, account.id, actor=actor, reason=reason)
        except ledger.LedgerRefused as error:
            raise _refusal(error) from None
        return {"terminal_id": terminal_id, "account_id": row.account_id, "bound_at": row.bound_at}

    def disconnect(self, db: Session, actor: str, terminal_id: str, reason: str) -> dict[str, Any]:
        self._target(terminal_id)
        try:
            row = ledger.unbind_account(db, terminal_id, actor=actor, reason=reason)
        except ledger.LedgerRefused as error:
            raise _refusal(error) from None
        return {"terminal_id": terminal_id, "unbound": None if row is None else row.account_id}

    def connect(self, database: Any, store: Any, actor: str, terminal_id: str,
                allowed: frozenset[str]) -> tuple[str, LoginOutcome]:  # fmt: skip
        """Log THIS terminal into its bound account through its own gateway; never another terminal's."""
        self._target(terminal_id)
        admin = self.admins.get(terminal_id)
        if admin is None or not admin.configured:
            raise ConfigError(409, "gateway_admin_unavailable", "this terminal's gateway has no admin route "
                              "(admin_token_file in the terminal gateway file)", "terminal")  # fmt: skip
        until = self.cooldown_until(terminal_id)
        if until is not None:
            raise ConfigError(429, "login_cooldown", f"the last login of {terminal_id} failed; the next attempt "
                              f"is allowed after {until.isoformat()}", "terminal")  # fmt: skip
        lock = self.locks[terminal_id]
        if not lock.acquire(blocking=False):
            raise ConfigError(409, "account_transition_busy", "a login of this terminal is already running",
                              "terminal")  # fmt: skip
        try:
            with database.session() as db:
                binding = ledger.live_binding(db, terminal_id)
                if binding is None:
                    raise ConfigError(409, "account_not_bound", f"assign an account to {terminal_id} first",
                                      "account")  # fmt: skip
                account_id = binding.account_id
                request = mt5_accounts.login_request(
                    db, account_id, allowed, actor=actor, terminal_id=terminal_id
                )
            outcome = mt5_accounts.run_login(
                admin, store, request, allowed
            )  # outside the DB session
            outcome.detail = mask_account_numbers(outcome.detail)
            now = self._now()
            if outcome.state != "connected":
                self.failures.setdefault(terminal_id, deque(maxlen=20)).append(now)
            self.last_login[terminal_id] = {"state": outcome.state, "detail": outcome.detail, "at": now.isoformat(),
                                            "account_id": account_id}  # fmt: skip
            with database.session() as db:
                mt5_accounts.record_login(db, actor, account_id, outcome, activate=False)
                if (
                    outcome.state == "rejected"
                ):  # the broker reported a non-DEMO account: never keep it bound
                    ledger.unbind_account(
                        db, terminal_id, actor=actor, reason="login rejected: not a DEMO account"
                    )
                from maq_api.security import audit

                audit.append(db, action="terminal.account_login", target_type="terminal", target_id=terminal_id,
                             actor=actor, severity="warning",
                             summary=f"terminal {terminal_id}: login {outcome.state}",
                             details={"account_id": account_id, "state": outcome.state,
                                      "account_kind": outcome.account_kind})  # fmt: skip
            return account_id, outcome
        finally:
            lock.release()


def request_bootstrap(accounts: TerminalAccounts, lifecycle: Any, database: Any, store: Any, actor: str,
                      terminal_id: str, allowed: frozenset[str]) -> dict[str, Any]:  # fmt: skip
    """The bound account's credential, decrypted only to be sealed for the host (first login via start config)."""
    if terminal_id == PRIMARY:
        raise ConfigError(
            409, "primary_uses_activation", "primary's account is managed by activation", "terminal"
        )
    until = accounts.cooldown_until(terminal_id)
    if until is not None:
        raise ConfigError(429, "login_cooldown", f"the last login of {terminal_id} failed; the next attempt is "
                          f"allowed after {until.isoformat()}", "terminal")  # fmt: skip
    with database.session() as db:
        binding = ledger.live_binding(db, terminal_id)
        if binding is None:
            raise ConfigError(
                409, "account_not_bound", f"assign an account to {terminal_id} first", "account"
            )
        request = mt5_accounts.login_request(
            db, binding.account_id, allowed, actor=actor, terminal_id=terminal_id
        )
    with store.use(request.sealed) as secret:
        out: dict[str, Any] = lifecycle.bootstrap(terminal_id, actor, login=request.login, server=request.server,
                                                  password=bytes(secret))  # fmt: skip
    with database.session() as db:
        from maq_api.security import audit

        audit.append(db, action="terminal.bootstrap_requested", target_type="terminal", target_id=terminal_id,
                     actor=actor, severity="warning", summary=f"first login of {terminal_id} requested from the host",
                     details={"account_id": request.account_id, "nonce": out["nonce"]})  # fmt: skip
    return out


# --------------------------------------------------------------------------- v03.7.3 status reconciliation
#: A verified terminal refreshes its account's "last login" at most this often (no write on every poll).
OBSERVED_REFRESH = timedelta(minutes=5)


def sync_observed_logins(
    database: Any, monitors: Any, *, now: datetime | None = None
) -> dict[str, str]:
    """Reconcile the bound account's status with what each further terminal VERIFIES (background, every 30 s).

    The account row is otherwise only written by a gateway-admin login, so a terminal logged in by the host (first
    login, restart) left its account at "not logged in yet / never" while the terminal was verified. Only a verified
    identity (the live binding, a DEMO account, a fresh heartbeat; ``terminals.assess``) counts; anything else changes
    nothing (fail closed, never a guess). Primary's binding follows its activation (``_sync_primary_binding``).
    Never a lock, permission or order."""
    from maq_api.db.models import BrokerAccount
    from maq_api.security import audit
    from maq_api.terminals import assess, binding

    at = now or datetime.now(UTC)
    out: dict[str, str] = {}
    for terminal_id in monitors.configured():
        with database.session() as db:
            if terminal_id == PRIMARY:
                step = _sync_primary_binding(db, monitors.health(PRIMARY), at)
                if step != "bound_verified":
                    out[terminal_id] = step
                    continue
            bound = binding(db, terminal_id)
            health = monitors.health(terminal_id)
            check = assess(bound, installed=bound is not None, health=health, now=at)
            if bound is None or check.status != "verified":
                out[terminal_id] = check.status
                continue
            account = db.get(BrokerAccount, bound.account_id)
            if account is None or account.deleted_at is not None:
                out[terminal_id] = "account_missing"
                continue
            fresh = (
                account.last_success_at is not None
                and at - _aware(account.last_success_at) < OBSERVED_REFRESH
            )
            if account.status == "connected" and fresh:
                out[terminal_id] = "unchanged"
                continue
            changed = account.status != "connected"
            company = (health.identity or {}).get("company")
            account.status, account.account_kind = "connected", "demo"
            account.last_checked_at = account.last_success_at = at
            account.status_detail = f"logged in on {account.server} (terminal {terminal_id})"[:255]
            if company:
                account.broker_company = str(company)[:128]
            if changed:
                audit.append(db, action="broker_account.observed_connected", target_type="broker_account",
                             target_id=account.id, actor=None, severity="info",
                             summary=f"MT5 DEMO account {account.label} verified on terminal {terminal_id}",
                             details={"terminal_id": terminal_id, "server": account.server})  # fmt: skip
            out[terminal_id] = "recorded" if changed else "refreshed"
    return out


def _sync_primary_binding(db: Session, health: Any, at: datetime) -> str:
    """Primary is managed by ACTIVATION: its 0021 binding follows the active DEMO account, recorded only once its
    monitor OBSERVES exactly that account live (server, masked login, DEMO, fresh heartbeat). Never inferred from a
    hint: no active account closes the binding; an unobserved or different account changes nothing."""
    from maq_api.redaction import mask_login

    active = mt5_accounts.active(db)
    current = ledger.live_binding(db, PRIMARY)
    if active is None:
        if current is not None:
            ledger.unbind_account(
                db,
                PRIMARY,
                actor=None,
                reason="primary has no active account (activation ended)",
                now=at,
            )
            return "unbound"
        return "no_active_account"
    ident = health.identity or {}
    observed = (health.live(at) and ident.get("account_kind") == "demo" and ident.get("server") == active.server
                and ident.get("login_masked") == mask_login(active.login))  # fmt: skip
    if not observed:
        return "unverified"
    if current is None or current.account_id != active.id:
        try:
            ledger.bind_account(db, PRIMARY, active.id, actor=None, now=at,
                                reason="primary activation: the active DEMO account, observed live")  # fmt: skip
        except ledger.LedgerRefused as error:
            return f"refused:{error.code}"
    return "bound_verified"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def current_phase(database: Any, monitors: Any, lifecycle: Any, terminal_id: str,
                  now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """The terminal's connection phase (``terminal_lifecycle.connection_phase``) from the api's own observations."""
    from maq_api.services.terminal_lifecycle import connection_phase
    from maq_api.terminals import assess, binding

    at = now or datetime.now(UTC)
    with database.session() as db:
        bound = binding(db, terminal_id)
    health = monitors.health(terminal_id) if monitors is not None else None
    if health is None:
        identity, monitor = None, None
    else:
        check = assess(bound, installed=bound is not None, health=health, now=at)
        identity, monitor = {"status": check.status, "detail": check.detail}, health.view(at)
    status = (
        lifecycle.status(terminal_id)
        if lifecycle is not None and lifecycle.available(terminal_id)
        else None
    )
    return connection_phase(
        bound=bound is not None, identity=identity, monitor=monitor, lifecycle=status, now=at
    )


def refuse_in_progress(database: Any, monitors: Any, lifecycle: Any, terminal_id: str) -> None:
    """A connect, first login or restart while an attempt is still running would conflict with it: refused."""
    if terminal_id == PRIMARY:
        return
    phase = current_phase(database, monitors, lifecycle, terminal_id)
    if phase["in_progress"]:
        raise ConfigError(409, "connection_in_progress", f"a connection attempt of {terminal_id} is in progress "
                          f"({phase['phase']}); wait for it to finish", "terminal")  # fmt: skip
