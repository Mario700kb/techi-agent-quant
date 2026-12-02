"""Multi-terminal read-only view (MT-1..MT-4 foundations, no migration): ``GET /terminals``.

Terminal registry, account binding (masked login), fail-closed identity verification, health and account-specific
exposure from the gateway's live positions, the central exposure and the routing rules. Read only: nothing here can
route, place, change or close an order.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from maq_api import terminals
from maq_api.routes.config_center import Reauth, _reauth
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.security.envelope import CredentialError
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(tags=["terminals"])


@router.get("/terminals")
def list_terminals(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(
        terminals.view(
            db, getattr(ctx.monitor, "snapshot", None), monitors=getattr(ctx, "terminals", None)
        )
    )


TERMINAL_ID = Annotated[str, PathParam(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")]


@router.get("/terminals/{terminal_id}")
def get_terminal(db: Db, ctx: Ctx, response: Response, terminal_id: TERMINAL_ID) -> Any:
    """One terminal: binding history, assignments, positions, deals, performance and risk (genuine data only)."""
    response.headers["Cache-Control"] = "no-store"
    data = terminals.detail(
        db,
        getattr(ctx.monitor, "snapshot", None),
        terminal_id,
        monitors=getattr(ctx, "terminals", None),
    )
    if data is None:
        raise HTTPException(404, detail="terminal not found")
    accounts = getattr(ctx, "terminal_accounts", None)
    data["account_management"] = accounts.management(terminal_id) if accounts is not None else None
    lifecycle = getattr(ctx, "terminal_lifecycle", None)
    data["lifecycle"] = lifecycle.status(terminal_id) if lifecycle is not None else None
    from datetime import UTC, datetime

    from maq_api.services.terminal_lifecycle import connection_phase, primary_phase

    if terminal_id == "primary":  # v03.7.3: primary is managed by activation, not by a 0021 binding
        from maq_api.redaction import mask_login
        from maq_api.services import mt5_accounts

        row = mt5_accounts.active(db)
        active = (
            None if row is None else {"server": row.server, "login_masked": mask_login(row.login)}
        )
        transitions = getattr(ctx, "mt5_transitions", None)
        state = transitions.view().get("state") if transitions is not None else None
        data["connection"], data["activation"] = primary_phase(active=active, monitor=data.get("monitor"),
                                                               transition=state, now=datetime.now(UTC))  # fmt: skip
    else:
        data["connection"] = connection_phase(bound=data.get("binding") is not None, identity=data.get("identity"),
                                              monitor=data.get("monitor"), lifecycle=data["lifecycle"],
                                              now=datetime.now(UTC))  # fmt: skip
    return jsonable_encoder(data)


def _in_progress(ctx: Ctx, terminal_id: str) -> None:
    from maq_api.services.terminal_accounts import refuse_in_progress

    refuse_in_progress(ctx.database, getattr(ctx, "terminals", None), getattr(ctx, "terminal_lifecycle", None),
                       terminal_id)  # fmt: skip


# ---------------------------------------------------------------------------- per-terminal account management
class AssignBody(Reauth):
    account_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=200)


class ReasonBody(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


def _refused(error: AuthError | ConfigError | CredentialError) -> JSONResponse:
    from maq_api.routes.mt5_accounts import _refused as refused

    return refused(error)


def _allowed(ctx: Ctx) -> frozenset[str]:
    return frozenset(ctx.settings.mt5_demo_servers)


@router.post("/terminals/{terminal_id}/account")
def assign_account(
    terminal_id: TERMINAL_ID, body: AssignBody, request: Request, ctx: Ctx
) -> JSONResponse:
    """Bind a stored DEMO account to a further terminal (reauth; audited). Primary uses activation."""
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            result = ctx.terminal_accounts.assign(db, operator.id, terminal_id, body.account_id, body.reason,
                                                  _allowed(ctx))  # fmt: skip
        except (AuthError, ConfigError) as error:
            db.rollback()
            return _refused(error)
    ctx.bump()
    return JSONResponse(jsonable_encoder(result))


@router.post("/terminals/{terminal_id}/connect")
def connect_terminal(
    terminal_id: TERMINAL_ID, body: Reauth, request: Request, ctx: Ctx
) -> JSONResponse:
    """Log this terminal into its bound account through ITS OWN gateway (reauth). Never a trading permission."""
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            return _refused(error)
    store = ctx.auth.store()
    if store is None:
        return JSONResponse({"error": "credential_store_unavailable", "field": None,
                             "message": "the credential store is not available"}, 503)  # fmt: skip
    try:
        _in_progress(ctx, terminal_id)
        account_id, outcome = ctx.terminal_accounts.connect(ctx.database, store, operator.id, terminal_id,
                                                            _allowed(ctx))  # fmt: skip
    except (ConfigError, CredentialError) as error:
        return _refused(error)
    finally:
        ctx.bump()
    status = {"connected": 200, "rejected": 409, "failed": 502, "unavailable": 503,
              "refused": 409, "busy": 409}[outcome.state]  # fmt: skip
    return JSONResponse({"terminal_id": terminal_id, "account_id": account_id, "state": outcome.state,
                         "detail": outcome.detail, "account_kind": outcome.account_kind,
                         "trading": "unchanged: connection never authorizes trading"}, status)  # fmt: skip


@router.post("/terminals/{terminal_id}/disconnect")
def disconnect_terminal(
    terminal_id: TERMINAL_ID, body: ReasonBody, request: Request, ctx: Ctx
) -> JSONResponse:
    """End the terminal's account binding (risk-reducing: session + CSRF, no reauth). Its data becomes unverified."""
    actor = getattr(request.state, "operator_id", None)
    with ctx.database.session() as db:
        try:
            result = ctx.terminal_accounts.disconnect(db, actor, terminal_id, body.reason)
        except ConfigError as error:
            db.rollback()
            return _refused(error)
    ctx.bump()
    return JSONResponse(result)


@router.post("/terminals/{terminal_id}/restart")
def restart_terminal(
    terminal_id: TERMINAL_ID, body: Reauth, request: Request, ctx: Ctx
) -> JSONResponse:
    """Ask the host lifecycle service to restart this terminal's container (reauth). No Docker socket here."""
    try:
        _in_progress(ctx, terminal_id)
    except ConfigError as error:
        return _refused(error)
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            result = ctx.terminal_lifecycle.request(terminal_id, operator.id)
            from maq_api.security import audit

            audit.append(db, action="terminal.restart_requested", target_type="terminal", target_id=terminal_id,
                         actor=operator.id, severity="warning", summary=f"restart of {terminal_id} requested",
                         details={"nonce": result["nonce"]})  # fmt: skip
        except (AuthError, ConfigError) as error:
            db.rollback()
            return _refused(error)
    ctx.bump()
    return JSONResponse(result, 202)


@router.post("/terminals/{terminal_id}/bootstrap")
def bootstrap_terminal(
    terminal_id: TERMINAL_ID, body: Reauth, request: Request, ctx: Ctx
) -> JSONResponse:
    """One-time first login of a further terminal by the host (reauth): the bound account's credential is sealed
    with the host's public key. Needed once per fresh terminal; never a trading permission."""
    from maq_api.services.terminal_accounts import request_bootstrap

    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            return _refused(error)
    store = ctx.auth.store()
    if store is None:
        return JSONResponse({"error": "credential_store_unavailable", "field": None,
                             "message": "the credential store is not available"}, 503)  # fmt: skip
    try:
        _in_progress(ctx, terminal_id)
        result = request_bootstrap(ctx.terminal_accounts, ctx.terminal_lifecycle, ctx.database, store, operator.id,
                                   terminal_id, _allowed(ctx))  # fmt: skip
    except (ConfigError, CredentialError) as error:
        return _refused(error)
    finally:
        ctx.bump()
    return JSONResponse(result, 202)
