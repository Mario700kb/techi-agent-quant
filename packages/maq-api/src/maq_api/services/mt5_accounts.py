"""MT5 DEMO accounts managed from the dashboard (ADR-0018 §5, plan F4).

* The password lives only in ``credentials`` (AES-256-GCM, ``kind = "mt5_password"``,
  ``owner_type = "broker_account"``); views show the server, a masked login and the password's
  fingerprint. The login is never put into a log line, an audit event or a response unmasked.
* At most one account is active. Activating sends the login to the gateway's admin route
  (``POST /admin/session``, separate admin token, TLS on ``mt5link``). Only a DEMO answer makes
  the account active; a REAL/CONTEST answer marks it ``rejected`` and it is never stored as
  active (the gateway undoes the login or stops with exit 3).
* ``Mt5Reconciler``: when the gateway reports no account or another one (a restart, an update),
  the api re-sends the active account's login, with backoff (no retry storm). A rejected
  account stops it.
* No new write path to the broker: the admin route can only log in and read the account.

v03.4.8 (MT5 account switch safety; reports V0348_ACCOUNT_SWITCH_SAFETY_REPORT.md and
V0348_CREDENTIAL_BOUNDARY_AUDIT.md):

* F-04 credential boundary. A server must be on the explicit DEMO allowlist
  (``MAQ_MT5_DEMO_SERVERS``, ``maq_core.demo_servers``) to be stored, and the target row is
  checked again (allowlisted server, valid login, never reported non-DEMO) BEFORE its credential
  is read or decrypted (:func:`check_target`, :func:`login_request`, :func:`run_login`). The
  gateway checks the allowlist once more before ``mt5.login``; the post-login DEMO check stays.
* F-01 one transition at a time. Activation and reconcile both drive the shared
  ``AccountTransitions`` (``services.account_transition``): the reconciler never logs in while
  an activation runs, and a second activation is refused (409 ``account_transition_busy``).
* F-03 verify and roll back. After the gateway's answer the terminal's account is read back
  (``/status``). A failed or unverified switch restores and verifies the previous active DEMO
  row; if that fails the transition ends ``degraded`` and the market data is held (fail closed).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import BrokerAccount, Credential
from maq_api.redaction import mask_account_numbers, mask_login, redact
from maq_api.security import audit
from maq_api.security.envelope import SealedSecret, SecretStore
from maq_api.security.rotation import sealed_of
from maq_api.services.account_transition import (
    LOGIN_TIMEOUT_SECONDS,
    AccountTransitions,
    Ticket,
    TransitionBusy,
    TransitionState,
)
from maq_api.services.ai_accounts import ConfigError
from maq_core.demo_servers import DEFAULT_DEMO_SERVERS, is_allowed

log = logging.getLogger(__name__)

KIND = "mt5_password"
#: Multi-terminal (v03.7.x): an investor (read-only) password. MT5 never lets an investor login trade.
KIND_INVESTOR = "mt5_investor_password"
KINDS = (KIND, KIND_INVESTOR)
OWNER = "broker_account"
LOGIN_PATTERN = re.compile(r"^[1-9][0-9]{3,11}$")
SERVER_PATTERN = re.compile(r"^[A-Za-z0-9 ._()\-]{1,128}$")
LABEL_PATTERN = re.compile(r"^[A-Za-z0-9 ._()\-]{1,64}$")
BACKOFF_START, BACKOFF_MAX = 60.0, 900.0


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- validation
def _check_label(db: Session, label: str) -> str:
    value = label.strip()
    if not LABEL_PATTERN.match(value):
        raise ConfigError(422, "invalid_label", "1-64 letters, digits, spaces and . _ ( ) -",
                          "label")  # fmt: skip
    return value


def _check_server(server: str, allowed: frozenset[str] = DEFAULT_DEMO_SERVERS) -> str:
    value = server.strip()
    if not SERVER_PATTERN.match(value):
        raise ConfigError(422, "invalid_server", "the trade server name, e.g. MetaQuotes-Demo",
                          "server")  # fmt: skip
    if not is_allowed(value, allowed):  # F-04: a credential for another server is never stored
        raise ConfigError(422, "server_not_allowed", f"{value} is not on the DEMO server "
                          f"allowlist ({', '.join(sorted(allowed))})", "server")  # fmt: skip
    return value


def _check_login(login: str | int) -> str:
    value = str(login).strip()
    if not LOGIN_PATTERN.match(value):
        raise ConfigError(422, "invalid_login", "the account number (4-12 digits)", "login")
    return value


def _check_password(password: str) -> str:
    if not 1 <= len(password) <= 128 or any(not ch.isprintable() for ch in password):
        raise ConfigError(422, "invalid_password", "1-128 printable characters", "password")
    return password


def _check_unique(db: Session, server: str, login: str, account_id: str | None = None) -> None:
    clash = db.scalars(select(BrokerAccount).where(
        BrokerAccount.server == server, BrokerAccount.login == login,
        BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
    if clash is not None and clash.id != account_id:
        raise ConfigError(409, "account_exists", "this account is already stored", "login")


def get(db: Session, account_id: str) -> BrokerAccount:
    account = db.get(BrokerAccount, account_id)
    if account is None or account.deleted_at is not None:
        raise ConfigError(404, "not_found", "no such MT5 account")
    return account


def _credential(db: Session, account: BrokerAccount) -> Credential | None:
    if account.credential_id is None:
        return None
    row = db.get(Credential, account.credential_id)
    return row if row is not None and row.deleted_at is None else None


def check_target(account: BrokerAccount, allowed: frozenset[str]) -> ConfigError | None:
    """F-04: may this row's credential be read and sent to the terminal? (None: yes.)

    Checked before the credential is touched: the server is on the DEMO allowlist, the login
    is a valid account number and the account was never reported as non-DEMO.
    """
    if account.deleted_at is not None:
        return ConfigError(404, "not_found", "no such MT5 account")
    if not is_allowed(account.server, allowed):
        return ConfigError(409, "server_not_allowed", f"the trade server {account.server} is "
                           "not on the DEMO server allowlist", "server")  # fmt: skip
    if not LOGIN_PATTERN.match(account.login or ""):
        return ConfigError(409, "invalid_login", "the account number (4-12 digits)", "login")
    if account.account_kind not in (None, "demo"):
        return ConfigError(409, "account_not_demo", f"this account was reported as "
                           f"{account.account_kind.upper()}; only DEMO accounts can be "
                           "activated", "login")  # fmt: skip
    return None


def active(db: Session) -> BrokerAccount | None:
    return db.scalars(select(BrokerAccount).where(
        BrokerAccount.is_active.is_(True), BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip


# --------------------------------------------------------------------------- views
def view(db: Session, account: BrokerAccount,
         allowed: frozenset[str] = DEFAULT_DEMO_SERVERS) -> dict[str, Any]:  # fmt: skip
    cred = _credential(db, account)
    return {
        "id": account.id, "label": account.label, "server": account.server,
        "server_allowed": is_allowed(account.server, allowed),
        "login_masked": mask_login(account.login), "is_active": account.is_active,
        "password": None if cred is None else {
            "fingerprint": cred.fingerprint, "mode": "investor" if cred.kind == KIND_INVESTOR else "master",
            "created_at": cred.created_at.isoformat() if cred.created_at else None},
        "terminal": bound_terminal(db, account.id),
        "status": account.status, "status_detail": account.status_detail,
        "account_kind": account.account_kind, "account_type": account.account_type,
        "last_checked_at": account.last_checked_at.isoformat() if account.last_checked_at else None,
        "last_success_at": account.last_success_at.isoformat() if account.last_success_at else None,
        "version": account.version,
        "updated_at": account.updated_at.isoformat() if account.updated_at else None,
    }  # fmt: skip


def list_views(db: Session, allowed: frozenset[str] = DEFAULT_DEMO_SERVERS) -> list[dict[str, Any]]:
    rows = db.scalars(select(BrokerAccount).where(BrokerAccount.deleted_at.is_(None))
                      .order_by(BrokerAccount.created_at)).all()  # fmt: skip
    return [view(db, row, allowed) for row in rows]


def servers_off_allowlist(db: Session, allowed: frozenset[str]) -> list[dict[str, Any]]:
    """Stored rows whose server is not on the DEMO allowlist (read only; ``maq-api mt5
    audit-servers``). Masked login, no credential content; deleted rows are listed too, marked,
    because their sealed password is kept (F-11)."""
    rows = db.scalars(select(BrokerAccount).order_by(BrokerAccount.created_at)).all()
    out = []
    for row in rows:
        if is_allowed(row.server, allowed):
            continue
        cred = db.get(Credential, row.credential_id) if row.credential_id else None
        out.append({"id": row.id, "label": row.label, "server": row.server,
                    "login_masked": mask_login(row.login), "is_active": row.is_active,
                    "status": row.status, "account_kind": row.account_kind,
                    "deleted": row.deleted_at is not None,
                    "credential_stored": cred is not None and cred.deleted_at is None})  # fmt: skip
    return out


def management(db: Session, login_masked: str | None, server: str | None) -> dict[str, Any] | None:
    """Whether the terminal's account is the dashboard's active one (for the broker views).

    ``None`` when no MT5 account is stored (the feature is unused). Otherwise ``state`` is
    ``managed`` (on the active account), ``switching`` (an active account exists but the
    terminal is elsewhere: the reconcile loop is moving it) or ``not_managed`` (no active
    account; the terminal keeps its last or bootstrap login). Labels only, never a login.
    """
    rows = db.scalars(select(BrokerAccount).where(BrokerAccount.deleted_at.is_(None))).all()
    if not rows:
        return None
    on = next((r for r in rows if login_masked and mask_login(r.login) == login_masked
               and r.server == server), None)  # fmt: skip
    current = next((r for r in rows if r.is_active), None)
    if current is None:
        state = "not_managed"
    elif on is not None and on.id == current.id:
        state = "managed"
    else:
        state = "switching"
    return {"state": state, "terminal_label": on.label if on else None,
            "active_label": current.label if current else None}  # fmt: skip


# --------------------------------------------------------------------------- commands
def _seal(store: SecretStore, password: str, account_id: str, kind: str = KIND) -> SealedSecret:
    if kind not in KINDS:
        raise ConfigError(422, "invalid_password_kind", "master or investor", "password")
    secret = bytearray(password.encode())
    try:
        return store.seal(secret, kind=kind, owner_type=OWNER, owner_id=account_id)
    finally:
        for i in range(len(secret)):
            secret[i] = 0


def create(db: Session, actor: str, store: SecretStore, *, label: str, server: str,
           login: str | int, password: str,
           allowed: frozenset[str] = DEFAULT_DEMO_SERVERS, investor: bool = False) -> BrokerAccount:  # fmt: skip
    clean_label, clean_server = _check_label(db, label), _check_server(server, allowed)
    clean_login, clean_password = _check_login(login), _check_password(password)
    _check_unique(db, clean_server, clean_login)
    now = _now()
    account = BrokerAccount(label=clean_label, server=clean_server, login=clean_login,
                            is_active=False, status="untested", created_at=now, updated_at=now,
                            updated_by=actor, version=1)  # fmt: skip
    db.add(account)
    db.flush()
    sealed = _seal(store, clean_password, account.id, KIND_INVESTOR if investor else KIND)
    row = Credential(**sealed.__dict__, created_by=actor, created_at=now, display_hint=None)
    db.add(row)
    db.flush()
    account.credential_id = row.id
    audit.append(db, action="config.broker_account_created", target_type=OWNER,
                 target_id=account.id, actor=actor, summary=f"MT5 account stored ({clean_server})",
                 details={"server": clean_server, "login": clean_login,
                          "fingerprint": row.fingerprint})  # fmt: skip
    audit.append(db, action="credential.created", target_type=OWNER, target_id=account.id,
                 actor=actor, severity="warning", summary="MT5 password stored",
                 details={"kind": row.kind, "fingerprint": row.fingerprint})  # fmt: skip
    return account


def update(db: Session, actor: str, account_id: str, *, version: int, changes: dict[str, Any],
           allowed: frozenset[str] = DEFAULT_DEMO_SERVERS) -> BrokerAccount:  # fmt: skip
    account = get(db, account_id)
    if version != account.version:
        raise ConfigError(409, "version_conflict", "the account changed meanwhile; reload it")
    new: dict[str, Any] = {}
    if changes.get("label") is not None:
        new["label"] = _check_label(db, changes["label"])
    if changes.get("server") is not None:
        new["server"] = _check_server(changes["server"], allowed)
    if changes.get("login") is not None:
        new["login"] = _check_login(changes["login"])
    if "account_type" in changes:  # None withdraws the declaration
        new["account_type"] = changes["account_type"]  # the operator's statement; MT5 does not report it
    changed = {k: v for k, v in new.items() if getattr(account, k) != v}
    if not changed:
        return account
    if account.is_active and ({"server", "login"} & set(changed)):
        raise ConfigError(409, "account_active", "deactivate the account before changing its "
                          "server or login", "login")  # fmt: skip
    _check_unique(db, changed.get("server", account.server), changed.get("login", account.login),
                  account.id)  # fmt: skip
    for key, value in changed.items():
        setattr(account, key, value)
    if {"server", "login"} & set(changed):
        account.status, account.status_detail, account.account_kind = "untested", None, None
        if "account_type" not in changed:
            account.account_type = None  # it was declared for the other account
    account.version += 1
    account.updated_by, account.updated_at = actor, _now()
    audit.append(db, action="config.broker_account_updated", target_type=OWNER,
                 target_id=account.id, actor=actor, summary=f"MT5 account {account.label} updated",
                 details={"changed": changed})  # fmt: skip
    return account


def set_password(db: Session, actor: str, store: SecretStore, account_id: str,
                 password: str, *, investor: bool = False) -> BrokerAccount:  # fmt: skip
    """Store or rotate the account's password; ``investor`` marks a read-only (investor) password."""
    account = get(db, account_id)
    clean = _check_password(password)
    sealed = _seal(
        store, clean, account.id, KIND_INVESTOR if investor else KIND
    )  # before any change
    now = _now()
    old = _credential(db, account)
    if old is not None:
        old.deleted_at = now
        db.flush()
    row = Credential(**sealed.__dict__, created_by=actor, created_at=now, display_hint=None)
    db.add(row)
    db.flush()
    account.credential_id = row.id
    account.version += 1
    account.updated_by, account.updated_at = actor, now
    audit.append(db, action="credential.replaced" if old else "credential.created",
                 target_type=OWNER, target_id=account.id, actor=actor, severity="warning",
                 summary=f"MT5 password {'replaced' if old else 'stored'}",
                 details={"kind": row.kind, "fingerprint": row.fingerprint,
                          "previous_fingerprint": old.fingerprint if old else None})  # fmt: skip
    return account


def deactivate(db: Session, actor: str, account_id: str) -> BrokerAccount:
    account = get(db, account_id)
    if account.is_active:
        account.is_active = False
        account.version += 1
        account.updated_by, account.updated_at = actor, _now()
        audit.append(db, action="broker_account.deactivated", target_type=OWNER,
                     target_id=account.id, actor=actor, severity="warning",
                     summary=f"MT5 account {account.label} no longer managed (the terminal keeps "
                     "its current login)")  # fmt: skip
    return account


def delete(db: Session, actor: str, account_id: str) -> None:
    account = get(db, account_id)
    now = _now()
    cred = _credential(db, account)
    if cred is not None:
        cred.deleted_at = now
    account.deleted_at, account.is_active, account.credential_id = now, False, None
    account.updated_by, account.updated_at = actor, now
    audit.append(db, action="config.broker_account_deleted", target_type=OWNER,
                 target_id=account.id, actor=actor, severity="warning",
                 summary=f"MT5 account {account.label} deleted",
                 details={"fingerprint": cred.fingerprint if cred else None})  # fmt: skip


@dataclass(frozen=True)
class LoginRequest:
    """What the gateway needs; opened outside the DB session, never stored."""

    account_id: str
    login: int
    server: str
    sealed: SealedSecret

    def __repr__(self) -> str:
        return f"LoginRequest(account={self.account_id!r}, server={self.server!r})"


def bound_terminal(db: Session, account_id: str) -> str | None:
    """The terminal this account is live-bound to (0021 ``terminal_account_bindings``), or None."""
    from maq_api.db.models import TerminalAccountBinding

    return db.scalar(select(TerminalAccountBinding.terminal_id).where(
        TerminalAccountBinding.account_id == account_id, TerminalAccountBinding.unbound_at.is_(None)))  # fmt: skip


def login_request(db: Session, account_id: str, allowed: frozenset[str] = DEFAULT_DEMO_SERVERS,
                  *, actor: str | None = None, terminal_id: str = "primary") -> LoginRequest:  # fmt: skip
    """The sealed credential of a row that passed :func:`check_target` (F-04: checked first,
    the credential row is not even looked up for a refused target). A refusal is audited."""
    account = get(db, account_id)
    refused = check_target(account, allowed)
    if refused is not None:
        log.warning("mt5 login refused before the credential was read: %s", refused.code)
        audit.append(db, action="broker_account.login_refused", target_type=OWNER,
                     target_id=account.id, actor=actor, severity="critical",
                     summary=f"MT5 account {account.label}: login refused before the password was "
                     f"read ({refused.code})",
                     details={"server": account.server, "reason": refused.code})  # fmt: skip
        raise refused
    bound = bound_terminal(db, account.id)
    if (
        bound is not None and bound != terminal_id
    ):  # never send one terminal's credential to another
        raise ConfigError(409, "account_bound_elsewhere", f"this account is bound to the terminal {bound}; "
                          "it cannot be used by another terminal", "account")  # fmt: skip
    if terminal_id != "primary" and bound != terminal_id:
        raise ConfigError(
            409, "account_not_bound", f"bind the account to {terminal_id} first", "account"
        )
    cred = _credential(db, account)
    if cred is None:
        raise ConfigError(409, "password_missing", "store the account password first", "password")
    cred.last_used_at = _now()
    return LoginRequest(account.id, int(account.login), account.server, sealed_of(cred))


# --------------------------------------------------------------------------- the gateway
@dataclass
class LoginOutcome:
    # connected | rejected | failed | unavailable | refused (before any login; the terminal is
    # untouched) | busy (the gateway runs another switch; untouched)
    state: str
    detail: str
    account_kind: str | None = None
    restored_previous: bool | None = None  # the gateway's own restore after a failure (F-03)
    gateway_state: str | None = None  # the gateway session state it reported


def matches_identity(status: dict[str, Any] | None, server: str, login: str | int) -> bool:
    """The gateway reports exactly this DEMO account, connected and with an idle session."""
    if not status or not status.get("account_connected"):
        return False
    session = status.get("session")
    if isinstance(session, dict) and session.get("state") not in (None, "idle"):
        return False
    return (status.get("login_masked") == mask_login(login) and status.get("server") == server
            and status.get("account_kind") == "demo")  # fmt: skip


def unmanaged_ok(status: dict[str, Any] | None) -> bool:
    """No active row to restore: acceptable when the terminal is on some DEMO account."""
    if not status or not status.get("account_connected"):
        return False
    session = status.get("session")
    if isinstance(session, dict) and session.get("state") not in (None, "idle"):
        return False
    return status.get("account_kind") == "demo"


class GatewayAdmin:
    """The api's client for the gateway admin route (separate admin token; read token for status)."""

    def __init__(self, *, url: str | None, admin_token: str | None, read_token: str | None,
                 verify: bool | str = True, transport: httpx.BaseTransport | None = None) -> None:  # fmt: skip
        self._url = (url or "").rstrip("/")
        self._admin, self._read = admin_token, read_token
        self._verify, self._transport = verify, transport

    @property
    def configured(self) -> bool:
        return bool(self._url and self._admin)

    def _client(self, timeout: float) -> httpx.Client:
        return httpx.Client(base_url=self._url, timeout=timeout, verify=self._verify,
                            transport=self._transport)  # fmt: skip

    def status(self) -> dict[str, Any] | None:
        if not self._url or not self._read:
            return None
        try:
            with self._client(10.0) as client:
                response = client.get("/status", headers={"Authorization": f"Bearer {self._read}"})
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        body = response.json()
        return body if isinstance(body, dict) else None

    def symbol_diagnostics(self, symbol: str) -> tuple[int, dict[str, Any]]:
        """The gateway's read-only symbol diagnostics (read token): (HTTP status, body)."""
        if not self._url or not self._read:
            return 503, {"error": "gateway_not_configured"}
        try:
            with self._client(30.0) as client:
                response = client.get(f"/symbols/{symbol}/diagnostics",
                                      headers={"Authorization": f"Bearer {self._read}"})  # fmt: skip
        except httpx.HTTPError as error:
            return 503, {"error": "gateway_unreachable", "detail": type(error).__name__}
        try:
            body = response.json()
        except ValueError:
            body = {}
        return response.status_code, body if isinstance(body, dict) else {}

    def login(self, request: LoginRequest, password: str) -> LoginOutcome:
        if not self.configured:
            return LoginOutcome("unavailable", "the gateway admin route is not configured "
                                "(MAQ_GATEWAY_ADMIN_TOKEN_FILE)")  # fmt: skip
        try:
            with self._client(LOGIN_TIMEOUT_SECONDS) as client:
                response = client.post(
                    "/admin/session", headers={"Authorization": f"Bearer {self._admin}"},
                    json={"login": request.login, "password": password, "server": request.server},
                )  # fmt: skip
        except httpx.HTTPError as error:
            return LoginOutcome(
                "unavailable", f"the gateway is not reachable ({type(error).__name__})"
            )
        try:
            body = response.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if response.status_code == 200:
            kind = str(body.get("account_kind") or "")
            if kind != "demo":  # the gateway should never answer this; refuse it here too
                return LoginOutcome("rejected", f"the gateway reported a {kind or 'unknown'} "
                                    "account (DEMO only)", kind or None)  # fmt: skip
            return LoginOutcome(
                "connected", f"logged in on {body.get('server') or request.server}", "demo"
            )
        if response.status_code == 423:
            kind = str(body.get("account_kind") or "unknown")
            restored = "the previous DEMO account was restored" if body.get("restored_previous") \
                else "the gateway stopped (non-DEMO sentinel)"  # fmt: skip
            return LoginOutcome(
                "rejected", f"{kind.upper()} account refused: DEMO only; {restored}", kind
            )
        if response.status_code == 502:
            detail = mask_account_numbers(str(redact(str(body.get("detail") or "login failed"))))[
                :200
            ]
            back = body.get("restored_previous")
            return LoginOutcome("failed", f"MT5 login failed: {detail}",
                                restored_previous=back if isinstance(back, bool) else None,
                                gateway_state=str(body.get("session_state") or "") or None)  # fmt: skip
        if response.status_code == 403 and body.get("error") == "server_not_allowed":
            return LoginOutcome("refused", "the gateway refused the server: it is not on the "
                                "gateway's DEMO server allowlist")  # fmt: skip
        if response.status_code == 409 and body.get("error") == "session_busy":
            return LoginOutcome("busy", "the gateway is busy with another account switch",
                                gateway_state=str(body.get("session_state") or "") or None)  # fmt: skip
        if response.status_code == 401:
            return LoginOutcome("failed", "the gateway refused the admin token")
        if response.status_code == 404:
            return LoginOutcome("unavailable", "the gateway has no admin route (start it with "
                                "MAQ_GATEWAY_ADMIN_TOKEN_FILE)")  # fmt: skip
        return LoginOutcome("failed", f"the gateway answered HTTP {response.status_code}")


def run_login(admin: GatewayAdmin, store: SecretStore, request: LoginRequest,
              allowed: frozenset[str] = DEFAULT_DEMO_SERVERS) -> LoginOutcome:  # fmt: skip
    """Decrypt and send one login. The allowlist is checked again first (F-04): a refused
    server's credential is never decrypted."""
    if not is_allowed(request.server, allowed):
        return LoginOutcome("refused", f"the trade server {request.server} is not on the DEMO "
                            "server allowlist")  # fmt: skip
    if not admin.configured:
        return admin.login(request, "")  # "unavailable"; nothing decrypted
    with store.use(request.sealed) as secret:
        return admin.login(request, bytes(secret).decode())


def record_login(db: Session, actor: str | None, account_id: str, outcome: LoginOutcome, *,
                 activate: bool) -> BrokerAccount:  # fmt: skip
    """Store a login's result; only a DEMO answer (and ``activate``) makes the account active."""
    account = get(db, account_id)
    now = _now()
    account.last_checked_at = now
    account.status_detail = mask_account_numbers(outcome.detail)[:255]
    if outcome.account_kind:
        account.account_kind = outcome.account_kind
    if outcome.state == "connected" and outcome.account_kind == "demo":
        account.status, account.last_success_at = "connected", now
        if activate and not account.is_active:
            for other in db.scalars(select(BrokerAccount).where(
                    BrokerAccount.is_active.is_(True), BrokerAccount.id != account.id)):  # fmt: skip
                other.is_active = False
                other.version += 1
            db.flush()
            account.is_active = True
            account.version += 1
            account.updated_by, account.updated_at = actor, now
        audit.append(db, action="broker_account.activated" if activate else "broker_account.relogged",
                     target_type=OWNER, target_id=account.id, actor=actor, severity="warning",
                     summary=f"MT5 DEMO account {account.label} logged in on {account.server}",
                     details={"server": account.server, "account_kind": "demo"})  # fmt: skip
    elif outcome.state == "rejected":
        account.status, account.is_active = "rejected", False  # never active
        account.version += 1
        audit.append(db, action="broker_account.refused", target_type=OWNER, target_id=account.id,
                     actor=actor, severity="critical",
                     summary=f"MT5 account {account.label} refused: not DEMO",
                     details={"account_kind": outcome.account_kind, "detail": outcome.detail})  # fmt: skip
    elif outcome.state == "refused":
        account.status = "failed"
        audit.append(db, action="broker_account.login_refused", target_type=OWNER,
                     target_id=account.id, actor=actor, severity="critical",
                     summary=f"MT5 account {account.label}: login refused before the terminal",
                     details={"detail": outcome.detail})  # fmt: skip
    else:
        account.status = "failed"
        audit.append(db, action="broker_account.login_failed", target_type=OWNER,
                     target_id=account.id, actor=actor, severity="warning",
                     summary=f"MT5 account {account.label}: {outcome.state}",
                     details={"detail": outcome.detail})  # fmt: skip
    return account


def mark_connected(db: Session, account: BrokerAccount) -> None:
    """v03.4.9: the gateway reports the active DEMO account itself, so a row that an earlier failed
    reconcile left ``failed`` (gateway unavailable during an MT5 restart) is connected again. Called
    only on a change, so there is exactly one audit event per failed -> connected transition (never
    one per tick); ``is_active`` and the account kind are not touched."""
    previous, now = account.status, _now()
    account.status, account.status_detail = "connected", None
    account.last_success_at = account.last_checked_at = now
    account.version += 1
    audit.append(db, action="broker_account.reconnected", target_type=OWNER, target_id=account.id,
                 severity="warning",
                 summary=f"MT5 DEMO account {account.label} is connected again on {account.server} "
                 "(the gateway reports it)",
                 details={"server": account.server, "previous_status": previous})  # fmt: skip


# --------------------------------------------------------------------------- switch workflow
def _audit_transition(database: Any, actor: str | None, account_id: str | None,
                      before: TransitionState | None, ok: bool, reason: str | None) -> None:  # fmt: skip
    """One audit event when the account state enters or leaves ``degraded`` (not per retry)."""
    if before is None or account_id is None:
        return
    entered = not ok and before is not TransitionState.DEGRADED
    left = ok and before is TransitionState.DEGRADED
    if not (entered or left):
        return
    with database.session() as db:
        audit.append(db, action="broker_account.degraded" if entered else "broker_account.recovered",
                     target_type=OWNER, target_id=account_id, actor=actor,
                     severity="critical" if entered else "warning",
                     summary=("MT5 account state degraded: market data held until a DEMO account "
                              "is verified" if entered else
                              "MT5 account state recovered: the terminal is verified on a DEMO account"),
                     details={"reason": reason} if reason else None)  # fmt: skip


@dataclass
class SwitchResult:
    outcome: LoginOutcome
    rollback: str  # none | verified | restored | unmanaged | failed (see restore_previous)


def restore_previous(database: Any, admin: GatewayAdmin, store: SecretStore,
                     allowed: frozenset[str], status: dict[str, Any] | None,
                     actor: str | None) -> str:  # fmt: skip
    """F-03 on the api side: put the terminal back on the active DEMO row and verify it.

    ``verified``: it already is (the gateway restored it, or it never left); ``restored``: the
    api logged it back in and verified it; ``unmanaged``: there is no active row and the terminal
    is on a DEMO account; ``failed``: none of these (the caller ends ``degraded``).
    """
    with database.session() as db:
        previous = active(db)
        if previous is None:
            return "unmanaged" if unmanaged_ok(status) else "failed"
        previous_id, server, login, label = (
            previous.id,
            previous.server,
            previous.login,
            previous.label,
        )
        if matches_identity(status, server, login):
            return "verified"
        if check_target(previous, allowed) is not None:
            return "failed"
        request = login_request(db, previous_id, allowed, actor=actor)
    outcome = run_login(admin, store, request, allowed)
    verified = outcome.state == "connected" and matches_identity(admin.status(), server, login)
    if outcome.state != "busy":
        with database.session() as db:
            record_login(db, actor, previous_id, outcome if verified or outcome.state != "connected"
                         else LoginOutcome("failed", "the terminal does not report the account "
                                           "after the login"), activate=False)  # fmt: skip
    log.warning("mt5 rollback to %s: %s", label, "restored" if verified else "failed")
    return "restored" if verified else "failed"


def switch_account(database: Any, admin: GatewayAdmin, store: SecretStore,
                   allowed: frozenset[str], ticket: Ticket, request: LoginRequest, *,
                   label: str, actor: str | None) -> SwitchResult:  # fmt: skip
    """The activation workflow (F-01/F-03), driven under ``ticket``:

    activating (the gateway login) -> verifying (read the terminal back) -> idle, or
    rolling_back (restore + verify the previous active row) -> idle | degraded.
    """
    with ticket:
        outcome = run_login(admin, store, request, allowed)
        if outcome.state == "busy":  # another switch runs at the gateway; nothing was changed
            ticket.abandon()
            return SwitchResult(outcome, "none")
        ticket.advance(TransitionState.VERIFYING)
        status = admin.status()
        if outcome.state == "connected":
            if matches_identity(status, request.server, request.login):
                with database.session() as db:
                    record_login(db, actor, request.account_id, outcome, activate=True)
                before = ticket.finish(True)
                _audit_transition(database, actor, request.account_id, before, True, None)
                return SwitchResult(outcome, "none")
            outcome = LoginOutcome("failed", "the terminal does not report the requested DEMO "
                                   "account after the login", outcome.account_kind)  # fmt: skip
        with database.session() as db:
            record_login(db, actor, request.account_id, outcome, activate=True)  # never active
        ticket.advance(TransitionState.ROLLING_BACK)
        rollback = restore_previous(database, admin, store, allowed, status, actor)
        ok = rollback in ("verified", "restored", "unmanaged")
        reason = None if ok else (f"the login to {label} failed and the previous DEMO account "
                                  "could not be restored")  # fmt: skip
        before = ticket.finish(ok, reason)
        with database.session() as db:
            audit.append(db, action="broker_account.switch_rolled_back", target_type=OWNER,
                         target_id=request.account_id, actor=actor,
                         severity="warning" if ok else "critical",
                         summary=f"MT5 switch to {label} did not complete ({outcome.state}); "
                         f"previous account: {rollback}",
                         details={"outcome": outcome.state, "rollback": rollback,
                                  "gateway_restored": outcome.restored_previous})  # fmt: skip
        _audit_transition(database, actor, request.account_id, before, ok, reason)
        return SwitchResult(outcome, rollback)


# --------------------------------------------------------------------------- reconcile
class Mt5Reconciler:
    """Keep the gateway logged into the active DEMO account (restarts, terminal updates).

    One check per tick. It logs in again only when the gateway reports no account or another
    one, and then waits ``BACKOFF_START`` doubling to ``BACKOFF_MAX`` after each failure.
    v03.4.8: it shares :class:`AccountTransitions` with the activation route. It does nothing
    while a transition is in progress (``busy``), and it acts only if no transition ended between
    its look at the gateway and its login (the generation check), so it can never undo an
    activation. It is also the recovery path out of ``degraded`` (a restart starts ``idle``; the
    monitor holds data until the terminal is on the active row).
    """

    def __init__(self, database: Any, admin: GatewayAdmin, store: Any,
                 clock: Any = time.monotonic, *, transitions: AccountTransitions | None = None,
                 allowed: Any = lambda: DEFAULT_DEMO_SERVERS) -> None:  # fmt: skip
        self._database, self._admin, self._store, self._clock = database, admin, store, clock
        self._transitions = transitions if transitions is not None else AccountTransitions()
        self._allowed = allowed
        self._next_attempt = 0.0
        self._backoff = BACKOFF_START
        self._seen_generation: int | None = None
        self._lock = threading.Lock()

    @property
    def transitions(self) -> AccountTransitions:
        return self._transitions

    def matches(self, status: dict[str, Any], account: BrokerAccount) -> bool:
        return matches_identity(status, account.server, account.login)

    def tick(self) -> str:
        """``idle`` | ``ok`` | ``waiting`` | ``busy`` | ``refused`` | the login outcome state."""
        if not self._admin.configured or not self._lock.acquire(blocking=False):
            return "idle"
        try:
            transitions = self._transitions
            if transitions.in_progress():
                return "busy"  # an activation (or a rollback) owns the terminal now
            generation = transitions.generation
            if generation != self._seen_generation:  # an activation ended: a fresh start
                self._seen_generation = generation
                self._next_attempt, self._backoff = 0.0, BACKOFF_START
            allowed = self._allowed()
            with self._database.session() as db:
                account = active(db)
                if account is None:
                    if transitions.state is TransitionState.DEGRADED and \
                            unmanaged_ok(self._admin.status()):  # fmt: skip
                        transitions.recover()
                    return "idle"
                account_id, label, server = account.id, account.label, account.server
                refused = check_target(account, allowed)
                status = None if refused is not None else self._admin.status()
                if refused is None and status is not None and self.matches(status, account):
                    self._backoff = BACKOFF_START
                    # v03.4.9: the terminal is on the active DEMO account (e.g. the gateway came back
                    # on it after a restart): a row left "failed" by an earlier attempt is restored
                    if account.status != "connected":
                        mark_connected(db, account)
                        db.commit()  # the audit chain lock is released before any other session writes
                    if transitions.recover():
                        _audit_transition(self._database, None, account_id,
                                          TransitionState.DEGRADED, True, None)  # fmt: skip
                    self._seen_generation = transitions.generation
                    return "ok"
                if refused is not None:
                    reason = f"the server {server} is not on the DEMO server allowlist"
                    if transitions.degrade(reason):
                        _audit_transition(self._database, None, account_id, TransitionState.IDLE,
                                          False, reason)  # fmt: skip
                    self._seen_generation = transitions.generation
                    return "refused"
                if self._clock() < self._next_attempt:
                    return "waiting"
                request = login_request(db, account_id, allowed)
            store = self._store()
            if store is None:
                return "idle"
            try:
                ticket = transitions.begin("reconcile", account_id, label, generation=generation)
            except TransitionBusy:
                return "busy"  # an activation started or ended meanwhile: look again next tick
            log.info("mt5 reconcile: the gateway is not on the active DEMO account; logging in")
            with ticket:
                outcome = run_login(self._admin, store, request, allowed)
                if outcome.state == "busy":
                    ticket.abandon()
                    return "busy"
                ticket.advance(TransitionState.VERIFYING)
                verified = outcome.state == "connected" and \
                    matches_identity(self._admin.status(), server, request.login)  # fmt: skip
                if outcome.state == "connected" and not verified:
                    outcome = LoginOutcome("failed", "the terminal does not report the account "
                                           "after the login", outcome.account_kind)  # fmt: skip
                with self._database.session() as db:
                    record_login(db, None, account_id, outcome, activate=False)
                why = None if verified else (f"the terminal could not be logged into the "
                                             f"active account {label}")  # fmt: skip
                before = ticket.finish(verified, why)
            _audit_transition(self._database, None, account_id, before, verified, why)
            self._seen_generation = transitions.generation
            if verified:
                self._backoff, self._next_attempt = BACKOFF_START, 0.0
            else:
                self._next_attempt = self._clock() + self._backoff
                self._backoff = min(self._backoff * 2, BACKOFF_MAX)
                log.warning("mt5 reconcile for %s: %s; next try in %.0fs", label, outcome.state,
                            self._next_attempt - self._clock())  # fmt: skip
            return "connected" if verified else outcome.state
        except ConfigError:
            return "idle"
        finally:
            self._lock.release()
