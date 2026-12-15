"""AI Fusion 2.0: the read model, the capability switches and the shadow experiments (v03.23.0).

No route here can place, change or close a baseline PAPER position, reach a broker or call an AI provider. Switching a
capability on and starting an experiment need a fresh reauthentication AND the server ceiling; stopping does not.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maq_api.fusion2 import agents, flags, overview, shadow
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _config_error, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.services.ai_accounts import ConfigError

router = APIRouter(prefix="/fusion2", tags=["AI Fusion 2.0 (no broker execution)"])


def _since(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        day = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, detail="not an ISO date") from None
    return (day if day.tzinfo else day.replace(tzinfo=UTC)).astimezone(UTC)


@router.get("/overview")
def get_overview(ctx: Ctx, db: Db, request: Request, response: Response,
                 since: Annotated[str | None, Query(max_length=40)] = None) -> dict[str, Any]:  # fmt: skip
    response.headers["Cache-Control"] = "no-store"
    return {
        **overview.view(ctx, db, _since(since)),
        "reauth_expires_at": _reauth_expires(request, db),
    }


@router.get("/agents")
def get_agents(db: Db, response: Response,
               since: Annotated[str | None, Query(max_length=40)] = None) -> dict[str, Any]:  # fmt: skip
    response.headers["Cache-Control"] = "no-store"
    return agents.operations(db, since=_since(since))


@router.get("/protocols")
def get_protocols() -> dict[str, Any]:
    """The frozen shadow protocols and their sha256 (nothing here starts one)."""
    return {
        "protocols": [
            {"sha256": shadow.protocol_sha256(k), **p} for k, p in shadow.PROTOCOLS.items()
        ]
    }


class FlagsBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    flags: dict[str, bool] = Field(min_length=1, max_length=len(flags.CAPABILITIES))


class StartBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    observation_start: datetime
    data_use_reference: str = Field(min_length=8, max_length=255)


class StopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=200)


def _refused(error: AuthError | ConfigError) -> JSONResponse:
    return error_response(error) if isinstance(error, AuthError) else _config_error(error)


@router.put("/flags")
def put_flags(body: FlagsBody, request: Request, ctx: Ctx) -> JSONResponse:
    refused: AuthError | ConfigError | None = None
    ceiling = ctx.settings.fusion2_capabilities
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            flags.update(db, operator.id, ceiling, body.flags)
        except (AuthError, ConfigError) as error:
            refused = error
        capabilities = flags.view(ceiling, db)
    if refused is not None:
        return _refused(refused)
    ctx.bump()
    return JSONResponse({"capabilities": capabilities})


@router.post("/experiments/{key}/start")
def start_experiment(key: str, body: StartBody, request: Request, ctx: Ctx) -> JSONResponse:
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            active = flags.active(ctx.settings.fusion2_capabilities, db)
            shadow.start(db, key=key, sha256=body.protocol_sha256, observation_start=body.observation_start,
                         data_use_reference=body.data_use_reference, actor=operator.id, active=active)  # fmt: skip
            view = shadow.report(db, active)
        except (AuthError, ConfigError) as error:
            refused = error
    if refused is not None:
        return _refused(refused)
    ctx.bump()
    return JSONResponse({"experiments": view}, 201)


@router.post("/experiments/{key}/stop")
def stop_experiment(key: str, body: StopBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        stopped = shadow.stop(db, key, getattr(request.state, "operator_id", None), body.reason)
        view = shadow.report(db, flags.active(ctx.settings.fusion2_capabilities, db))
    if not stopped:
        return JSONResponse(
            {"error": "not_running", "message": "this experiment is not running"}, 409
        )
    ctx.bump()
    return JSONResponse({"experiments": view})


@router.post("/emergency-stop")
def emergency_stop(body: StopBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Switch every experimental capability off and stop every running experiment. Never needs reauth."""
    actor = getattr(request.state, "operator_id", None)
    with ctx.database.session() as db:
        flags.emergency_stop(db, actor, body.reason)
    with (
        ctx.database.session() as db
    ):  # the switches are off for good before any experiment lock is waited for
        stopped = [
            k
            for k in shadow.PROTOCOLS
            if shadow.stop(db, k, actor, f"emergency stop: {body.reason}")
        ]
        capabilities = flags.view(ctx.settings.fusion2_capabilities, db)
    ctx.bump()
    return JSONResponse({"stopped": stopped, "capabilities": capabilities})
