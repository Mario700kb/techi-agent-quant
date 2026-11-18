"""Settings → MT5 accounts: DEMO accounts managed from the dashboard (ADR-0018 §5, plan F4).

Every write needs the admin reauth (password + TOTP, or the 5-minute window of ADR-0018
Amendment 1). The password is write-only. Activating logs the gateway into the account through
its admin route, outside the database session (an MT5 login can take a minute); only a DEMO
answer makes the account active. No route here can reach an order.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr

from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx
from maq_api.security.auth import AuthError
from maq_api.security.envelope import CredentialError
from maq_api.services import mt5_accounts
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(prefix="/config/mt5-accounts", tags=["config"])


class AccountCreate(Reauth):
    label: str = Field(min_length=1, max_length=64)
    server: str = Field(min_length=1, max_length=128)
    login: str = Field(min_length=1, max_length=20)
    account_password: SecretStr = Field(min_length=1, max_length=128)


class AccountUpdate(Reauth):
    version: int
    label: str | None = Field(default=None, max_length=64)
    server: str | None = Field(default=None, max_length=128)
    login: str | None = Field(default=None, max_length=20)


class PasswordBody(Reauth):
    account_password: SecretStr = Field(min_length=1, max_length=128)


Refusal = AuthError | ConfigError | CredentialError


def _refused(error: Refusal) -> JSONResponse:
    if isinstance(error, AuthError):
        return error_response(error)
    if isinstance(error, ConfigError):
        return JSONResponse(error.body(), error.status)
    return JSONResponse({"error": "credential_store_error", "field": None,
                         "message": "the credential store refused the operation"}, 503)  # fmt: skip


def _view(ctx: Ctx, account_id: str, status: int = 200) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            body = mt5_accounts.view(db, mt5_accounts.get(db, account_id))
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
            "accounts": mt5_accounts.list_views(db),
            "gateway_admin": ctx.gateway_admin.configured,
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
    changes = body.model_dump(include={"label", "server", "login"}, exclude_unset=True)
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            mt5_accounts.update(db, operator.id, account_id, version=body.version, changes=changes)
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
                                      body.account_password.get_secret_value())  # fmt: skip
        except (AuthError, ConfigError, CredentialError) as error:
            refused = error  # set_password seals before it changes anything
    if refused is not None:
        return _refused(refused)
    return _view(ctx, account_id)


@router.post("/{account_id}/activate")
def activate(account_id: str, body: Reauth, request: Request, ctx: Ctx) -> JSONResponse:
    """Log the gateway into this DEMO account; it becomes the one active account."""
    refused: Refusal | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            actor = operator.id
            login = mt5_accounts.login_request(db, account_id)
        except (AuthError, ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    if not ctx.gateway_admin.configured:
        return JSONResponse({"error": "gateway_admin_unavailable", "field": None,
                             "message": "the gateway admin route is not configured on this "
                             "server (MAQ_GATEWAY_ADMIN_TOKEN_FILE)"}, 409)  # fmt: skip
    try:
        outcome = mt5_accounts.run_login(ctx.gateway_admin, _store(ctx), login)
    except CredentialError as error:
        return _refused(error)
    with ctx.database.session() as db:
        mt5_accounts.record_login(db, actor, account_id, outcome, activate=True)
    ctx.bump()
    status = {"connected": 200, "rejected": 409, "failed": 502, "unavailable": 503}[outcome.state]
    if status == 200:
        return _view(ctx, account_id)
    with ctx.database.session() as db:
        current = mt5_accounts.view(db, mt5_accounts.get(db, account_id))
    return JSONResponse({**current, "error": f"login_{outcome.state}", "message": outcome.detail},
                        status)  # fmt: skip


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
