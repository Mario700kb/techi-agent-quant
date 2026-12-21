"""Strategy Router (P4, single MT5 gateway; ADR-0020 Proposed): the assignment record.

``GET /router`` reads (no side effect). ``POST /router/assignments`` records a ``disabled``
assignment, or answers 409 with every reason a non-disabled mode is refused (the refusal itself is
recorded in the audit log). CONFIGURE permission, CSRF and the admin reauth (password + TOTP, or
the 5-minute window) like the other configuration writes. Nothing here reaches a broker: the
gateway view is the API's cached market-monitor snapshot.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Final, Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field

from maq_api.research import ledger_cache
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security.auth import AuthError
from maq_api.services import strategy_router as service

router = APIRouter(prefix="/router", tags=["strategy router (no execution)"])


class AssignmentBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: Literal["disabled", "paper_shadow", "demo_manual", "demo_auto"] = "disabled"
    reason: str = Field(min_length=3, max_length=500)


#: AQ #38 (B16): the router view for display, kept per gateway state and locks until one of the tables it read changes
ROUTER_VIEW: Final = ledger_cache.View("router", entries=4)


_ACTIVATION: Final = ("activation_available", "activation_blocked_reason")  # derived by ``status`` from the locks


def _gateway_key(gateway: dict[str, Any], observation: service.GatewayObservation, locks: dict[str, Any]) -> str:
    """Everything of the gateway and the locks the per-version checks read; the snapshot time is left out (the
    gateway block is read again for every request)."""
    seen = {k: v for k, v in gateway.items() if k != "checked_at"}
    facts = {"instruments": observation.instruments, "symbols": observation.broker_symbols, "specs": observation.specs,
             "configured": observation.configured}  # fmt: skip
    held = {k: v for k, v in locks.items() if k not in _ACTIVATION}
    return json.dumps([seen, facts, held], sort_keys=True, default=str)


@router.get("")
def router_status(request: Request, ctx: Ctx, response: Response) -> dict[str, Any]:
    observation = service.GatewayObservation.from_monitor(ctx.monitor)
    with ctx.database.session() as db:
        gateway = service.gateway_view(db, observation)
        key = _gateway_key(gateway, observation, service.locks())
        # kept only when the gateway and the locks the value was computed with are still those of the key (a
        # request may wait for its turn while the snapshot ages or the kill switch moves)
        body, how = ROUTER_VIEW.get(db, lambda s: service.status(s, ctx.settings, observation), key,
                                    sessions=ctx.database.session,
                                    accept=lambda v: _gateway_key(v["gateway"], observation, v["locks"]) == key)  # fmt: skip
        if how in ("hit", "stale"):  # a kept view: this request's gateway block and time
            body["gateway"], body["generated_at"] = gateway, datetime.now(UTC).isoformat()
        body["reauth_expires_at"] = _reauth_expires(request, db)
    body["reauth_window_seconds"] = int(REAUTH_WINDOW.total_seconds())
    response.headers["X-Display-Cache"] = how
    return body


@router.post("/assignments")
def request_assignment(body: AssignmentBody, request: Request, ctx: Ctx) -> JSONResponse:
    observation = service.GatewayObservation.from_monitor(ctx.monitor)
    refused: AuthError | None = None
    failure: service.RouterError | None = None
    outcome: service.AssignmentOutcome | None = None
    with ctx.database.session() as db:  # commits the refusal's audit event / the failure count
        try:
            operator = _reauth(ctx, request, db, body)
            outcome = service.request_assignment(
                db,
                body.version_id,
                body.mode,
                operator.id,
                body.reason,
                settings=ctx.settings,
                gateway=observation,
                ip=client_ip(request),
            )
        except AuthError as error:
            refused = error
        except service.RouterError as error:
            failure = error
    if refused is not None:
        return error_response(refused)
    if failure is not None:
        return JSONResponse({"error": failure.code, "detail": str(failure)}, failure.status)
    assert outcome is not None
    if outcome.created:
        ctx.bump()
    status = 409 if not outcome.accepted else 201 if outcome.created else 200
    return JSONResponse(outcome.body(), status)
