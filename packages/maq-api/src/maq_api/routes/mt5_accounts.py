"""Settings → MT5 accounts: DEMO accounts managed from the dashboard (ADR-0018 §5, plan F4).

Every write needs the admin reauth (password + TOTP, or the 5-minute window of ADR-0018
Amendment 1). The password is write-only. Activating logs the gateway into the account through
its admin route, outside the database session (an MT5 login can take a minute); only a DEMO
answer makes the account active. No route here can reach an order.

v03.4.8: only servers on the DEMO allowlist can be stored or activated (F-04, checked before the
password is read); activation runs under the shared account transition state (F-01: a second
switch is refused with 409 ``account_transition_busy``) and verifies the result or restores the
previous active account (F-03). ``GET`` reports the transition state and the allowlist.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr

from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx
from maq_api.security.auth import AuthError
from maq_api.security.envelope import CredentialError
from maq_api.services import mt5_accounts
from maq_api.services.account_transition import TransitionBusy
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(prefix="/config/mt5-accounts", tags=["config"])


class AccountCreate(Reauth):
    label: str = Field(min_length=1, max_length=64)
    server: str = Field(min_length=1, max_length=128)
    login: str = Field(min_length=1, max_length=20)
    account_password: SecretStr = Field(min_length=1, max_length=128)
    investor: bool = False  # True: the investor (read-only) password


class AccountUpdate(Reauth):
    version: int
    label: str | None = Field(default=None, max_length=64)
    server: str | None = Field(default=None, max_length=128)
    login: str | None = Field(default=None, max_length=20)
    account_type: Literal["standard", "raw_spread"] | None = None


class PasswordBody(Reauth):
    account_password: SecretStr = Field(min_length=1, max_length=128)
    investor: bool = False  # True: the investor (read-only) password


Refusal = AuthError | ConfigError | CredentialError


def _refused(error: Refusal) -> JSONResponse:
    if isinstance(error, AuthError):
        return error_response(error)
    if isinstance(error, ConfigError):
        return JSONResponse(error.body(), error.status)
    return JSONResponse({"error": "credential_store_error", "field": None,
                         "message": "the credential store refused the operation"}, 503)  # fmt: skip


def _allowed(ctx: Ctx) -> frozenset[str]:
    return frozenset(ctx.settings.mt5_demo_servers)


def _view(ctx: Ctx, account_id: str, status: int = 200) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            body = mt5_accounts.view(db, mt5_accounts.get(db, account_id), _allowed(ctx))
        except ConfigError as error:
            return JSONResponse(error.body(), error.status)
    return JSONResponse(body, status)


def _store(ctx: Ctx) -> Any:
    store = ctx.auth.store()
    assert store is not None  # reauth refuses without a credential store
    return store


@router.get("")
def list_accounts(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        return {
            "accounts": mt5_accounts.list_views(db, _allowed(ctx)),
            "gateway_admin": ctx.gateway_admin.configured,
            "demo_servers": sorted(_allowed(ctx)),
            "transition": ctx.mt5_transitions.view(),
            "reauth_expires_at": _reauth_expires(request, db),
            "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds()),
            "notice": ("DEMO accounts only. Activating logs the MT5 terminal into the account; "
                       "a REAL account is refused and never kept. Orders stay locked."),
        }  # fmt: skip


@router.post("")
def create_account(body: AccountCreate, request: Request, ctx: Ctx) -> JSONResponse:
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            account = mt5_accounts.create(
                db, operator.id, _store(ctx), label=body.label, server=body.server,
                login=body.login, password=body.account_password.get_secret_value(),
                allowed=_allowed(ctx), investor=body.investor,
            )  # fmt: skip
            account_id = account.id
        except (AuthError, ConfigError) as error:
            refused = error
        except CredentialError as error:
            refused = error
            db.rollback()
    if refused is not None:
        return _refused(refused)
    return _view(ctx, account_id, 201)


@router.put("/{account_id}")
def update_account(account_id: str, body: AccountUpdate, request: Request,
                   ctx: Ctx) -> JSONResponse:  # fmt: skip
    changes = body.model_dump(include={"label", "server", "login", "account_type"}, exclude_unset=True)
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            mt5_accounts.update(db, operator.id, account_id, version=body.version, changes=changes,
                                allowed=_allowed(ctx))  # fmt: skip
        except (AuthError, ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    return _view(ctx, account_id)


@router.put("/{account_id}/password")
def set_password(account_id: str, body: PasswordBody, request: Request, ctx: Ctx) -> JSONResponse:
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            mt5_accounts.set_password(db, operator.id, _store(ctx), account_id,
                                      body.account_password.get_secret_value(), investor=body.investor)  # fmt: skip
        except (AuthError, ConfigError, CredentialError) as error:
            refused = error  # set_password seals before it changes anything
    if refused is not None:
        return _refused(refused)
    return _view(ctx, account_id)


@router.post("/{account_id}/activate")
def activate(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Log the gateway into this DEMO account; it becomes the one active account.

    Order (v03.4.8): reauth -> the target row and the DEMO allowlist (before the password is
    read) -> the transition lock -> decrypt + gateway login -> verify -> or roll back.
    """
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            actor = operator.id
            login = mt5_accounts.login_request(db, account_id, _allowed(ctx), actor=actor)
            label = mt5_accounts.get(db, account_id).label
        except (AuthError, ConfigError) as error:
            refused = error  # a refused target is audited in this session (committed)
    if refused is not None:
        return _refused(refused)
    if not ctx.gateway_admin.configured:
        return JSONResponse({"error": "gateway_admin_unavailable", "field": None,
                             "message": "the gateway admin route is not configured on this "
                             "server (MAQ_GATEWAY_ADMIN_TOKEN_FILE)"}, 409)  # fmt: skip
    try:
        ticket = ctx.mt5_transitions.begin("activation", account_id, label)
    except TransitionBusy as busy:
        return JSONResponse({"error": "account_transition_busy", "field": None,
                             "message": f"an MT5 account switch is already in progress "
                             f"({busy.state}); try again when it has finished",
                             "transition": ctx.mt5_transitions.view()}, 409)  # fmt: skip
    try:
        result = mt5_accounts.switch_account(ctx.database, ctx.gateway_admin, _store(ctx),
                                             _allowed(ctx), ticket, login, label=label,
                                             actor=actor)  # fmt: skip
    except CredentialError as error:
        return _refused(error)  # the ticket ended degraded: nothing verified
    finally:
        ctx.bump()
    outcome = result.outcome
    status = {"connected": 200, "rejected": 409, "failed": 502, "unavailable": 503,
              "refused": 409, "busy": 409}[outcome.state]  # fmt: skip
    if status == 200:
        return _view(ctx, account_id)
    with ctx.database.session() as db:
        current = mt5_accounts.view(db, mt5_accounts.get(db, account_id), _allowed(ctx))
    return JSONResponse({**current, "error": f"login_{outcome.state}", "message": outcome.detail,
                         "rollback": result.rollback,
                         "transition": ctx.mt5_transitions.view()}, status)  # fmt: skip


@router.post("/{account_id}/deactivate")
def deactivate(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            mt5_accounts.deactivate(db, operator.id, account_id)
        except (AuthError, ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    return _view(ctx, account_id)


@router.post("/{account_id}/delete")
def delete_account(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            mt5_accounts.delete(db, operator.id, account_id)
        except (AuthError, ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    return JSONResponse({"deleted": account_id})


class ConnectBody(Reauth):
    terminal_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")


@router.post("/{account_id}/connect")
def connect(account_id: str, body: ConnectBody, request: Request, ctx: Ctx) -> JSONResponse:
    """ONE connect for every terminal (v03.7.2): the operator picks the terminal, the request goes to ITS gateway.

    * primary: the existing activation (unchanged: transition lock, verify or roll back).
    * a further terminal:
      - bind the account to it (audited; refused for primary's active account, REAL, off-allowlist, bound elsewhere);
      - if its gateway does not answer yet (a fresh or stopped terminal), ask the host for the one-time first login;
      - otherwise log it in through its own gateway admin route.
    Never a trading permission; the global and terminal locks are untouched."""
    if body.terminal_id == "primary":
        return activate(account_id, Reauth(password=body.password, code=body.code), request, ctx)
    from datetime import UTC, datetime

    from maq_api import execution_ledger as ledger
    from maq_api.services.terminal_accounts import refuse_in_progress, request_bootstrap

    terminal_id = body.terminal_id
    try:  # v03.7.3: a second click while the first attempt runs would spend another broker authentication
        refuse_in_progress(ctx.database, getattr(ctx, "terminals", None), getattr(ctx, "terminal_lifecycle", None),
                           terminal_id)  # fmt: skip
    except ConfigError as error:
        return _refused(error)
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            live = ledger.live_binding(db, terminal_id)
            if live is None or live.account_id != account_id:
                ctx.terminal_accounts.assign(db, operator.id, terminal_id, account_id, "connect from Settings > MT5 accounts",
                                             _allowed(ctx))  # fmt: skip
        except (AuthError, ConfigError) as error:
            db.rollback()
            return _refused(error)
    store = _store(ctx)
    health = (
        ctx.terminals.health(terminal_id) if getattr(ctx, "terminals", None) is not None else None
    )
    live_gateway = health is not None and health.live(datetime.now(UTC))
    try:
        if not live_gateway and ctx.terminal_lifecycle.available(terminal_id):
            out = request_bootstrap(ctx.terminal_accounts, ctx.terminal_lifecycle, ctx.database, store, operator.id,
                                    terminal_id, _allowed(ctx))  # fmt: skip
            return JSONResponse({"terminal_id": terminal_id, "account_id": account_id, "step": "first_login_requested",
                                 "state": "pending", "nonce": out["nonce"],
                                 "detail": "the terminal is not answering yet: the host performs its first login "
                                 "(about 2-10 minutes); the result appears on this page",
                                 "trading": "unchanged: connection never authorizes trading"}, 202)  # fmt: skip
        _, outcome = ctx.terminal_accounts.connect(
            ctx.database, store, operator.id, terminal_id, _allowed(ctx)
        )
    except (ConfigError, CredentialError) as error:
        return _refused(error)
    finally:
        ctx.bump()
    status = {"connected": 200, "rejected": 409, "failed": 502, "unavailable": 503,
              "refused": 409, "busy": 409}[outcome.state]  # fmt: skip
    return JSONResponse({"terminal_id": terminal_id, "account_id": account_id, "step": "gateway_login",
                         "state": outcome.state, "detail": outcome.detail,
                         "trading": "unchanged: connection never authorizes trading"}, status)  # fmt: skip
