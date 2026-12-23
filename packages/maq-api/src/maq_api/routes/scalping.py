"""Scalping Experimental PAPER (v03.26.0): its panel and the operator's controls.

No route here can reach a broker or an AI provider, or change the Intraday PAPER engine. Activation is an approval decision: it
always needs a new password and code. Stopping needs neither.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _config_error, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, Db
from maq_api.scalping import control
from maq_api.scalping.view import view
from maq_api.security.auth import AuthError
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(prefix="/scalping", tags=["Scalping Experimental PAPER (virtual, no broker execution)"])


@router.get("")
def get_scalping(ctx: Ctx, db: Db, request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return {**view(db, ctx), "reauth_expires_at": _reauth_expires(request, db)}


class ConfigBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, float] = Field(max_length=32)
    base_version: int = Field(ge=0)


class ActivateBody(Reauth):
    """An approval: always a new password and code, never the reauthentication window."""

    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=256)
    code: str = Field(min_length=1, max_length=16)
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    data_use_reference: str = Field(min_length=8, max_length=255)
    data_use_confirmed: Literal[True]
    virtual_only_confirmed: Literal[True]


class StopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=200)


def _refused(error: AuthError | ConfigError) -> JSONResponse:
    return error_response(error) if isinstance(error, AuthError) else _config_error(error)


@router.put("/config")
def put_config(body: ConfigBody, request: Request, ctx: Ctx) -> JSONResponse:
    try:
        with ctx.database.session() as db:
            operator, refused = None, None
            try:
                operator = _reauth(ctx, request, db, body)
            except AuthError as error:
                refused = error  # the failed attempt is committed
        if refused is not None or operator is None:
            return _refused(refused or AuthError(403, "reauth_required"))
        with ctx.database.session() as db:
            saved = control.save_config(db, ctx, operator.id, dict(body.values), body.base_version)
    except ConfigError as error:  # rolled back
        return _refused(error)
    ctx.bump()
    return JSONResponse(saved)


@router.post("/activate")
def activate(body: ActivateBody, request: Request, ctx: Ctx) -> JSONResponse:
    try:
        with ctx.database.session() as db:
            operator, refused = None, None
            try:
                operator = _reauth(ctx, request, db, body)
            except AuthError as error:
                refused = error
        if refused is not None or operator is None:
            return _refused(refused or AuthError(403, "reauth_required"))
        with ctx.database.session() as db:
            made = control.activate(db, ctx, actor=operator.id, protocol_sha256=body.protocol_sha256,
                                    config_sha256=body.config_sha256, data_use_reference=body.data_use_reference)  # fmt: skip
            experiment = made.id
    except ConfigError as error:  # rolled back: nothing of a refused activation stays
        return _refused(error)
    ctx.bump()
    return JSONResponse({"status": "running", "experiment_id": experiment}, 201)


def _stop(body: StopBody, request: Request, ctx: Ctx, emergency: bool) -> JSONResponse:
    with ctx.database.session() as db:
        done = control.stop(db, getattr(request.state, "operator_id", None), body.reason, emergency=emergency)
    if not done:
        return JSONResponse({"error": "not_running", "message": "the engine is not running"}, 409)
    ctx.bump()
    return JSONResponse({"status": "stopped"})


@router.post("/stop")
def stop(body: StopBody, request: Request, ctx: Ctx) -> JSONResponse:
    """No new entry; open virtual positions run to their stop, target or time limit."""
    return _stop(body, request, ctx, emergency=False)


@router.post("/emergency-stop")
def emergency_stop(body: StopBody, request: Request, ctx: Ctx) -> JSONResponse:
    """No new entry, and every open virtual position is closed at the next observed price. Intraday PAPER is not touched."""
    return _stop(body, request, ctx, emergency=True)
