"""Trading Control Center: TECHI EA portfolios (v03.5.0; TECHI_EA_PROTOCOL_V1 §7).

Reads (READ): ``GET /ea``, ``GET /ea/portfolios/{id}``, ``.../ledger``, ``.../equity``. They only read
the database and the importer's in-memory telemetry (no gateway call, no side effect).

Writes (CONFIGURE / OPERATE, CSRF): create/archive a portfolio, create/replace/withdraw an assignment
and the control actions. Configuration writes and the actions that allow new entries (``start``,
``resume``) need the admin reauth (password + TOTP, or the 5-minute window). The risk-reducing actions
(``pause``, ``stop``, ``emergency_stop``) do not, like the crypto halt: a TOTP prompt must never delay
an emergency stop; the dashboard still asks for confirmation. No route reaches a broker: a control
action writes a manifest/command file for the EA's VIRTUAL ledger through the gateway.

``POST .../restore-prev-state`` (D-DUR-1, wave-4 G3; CONFIGURE, CSRF) delivers the operator-signed restore of the
EA's ``.prev`` state generation as ``techi-ea-command/2``, bound to ``prev_sha256``. It needs a FRESH password +
TOTP in the request (the reauth window never covers it), is refused for a demo portfolio while the locks hold, and
its effect is always PAUSED: entries need a separate ``resume`` (reauth).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field

from maq_api.ea import service
from maq_api.market_source import EA_SCALPING
from maq_api.research import ledger_cache
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security.auth import AuthError

router = APIRouter(prefix="/ea", tags=["trading control center (EA PAPER; no broker order)"])
PORTFOLIO_ID = r"^[a-z0-9][a-z0-9-]{2,47}$"
Reason = Annotated[str, Field(min_length=3, max_length=200)]


class PortfolioBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    portfolio_id: str = Field(pattern=PORTFOLIO_ID)
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["experimental_paper", "qualified_paper", "demo"]
    initial_capital: float = Field(ge=100, le=1e9)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    reason: Reason


class ReasonBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    reason: Reason


class AssignmentBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    trading_mode: Literal["STRATEGY_ONLY", "HYBRID"] = "STRATEGY_ONLY"
    risk: dict[str, float] | None = None
    sessions: dict[str, Any] | None = None
    costs: dict[str, Any] | None = None
    manifest_hours: int = Field(default=24, ge=1, le=168)
    valid_until: datetime | None = None
    #: experimental PAPER: required for a risk_per_trade above the 0.25 % default (operator decision 2026-11-26)
    confirm_risk_increase: bool = False
    #: the number the EA puts on its orders; it makes broker deals attributable. One live owner per terminal
    magic: int | None = Field(default=None, ge=1, le=2_147_483_647)
    reason: Reason


class ControlBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "pause", "resume", "stop", "emergency_stop"]
    reason: Reason


NEEDS_REAUTH = frozenset({"start", "resume"})


class RestoreBody(Reauth):
    """D-DUR-1: ``prev_sha256`` = the digest line of ``<portfolio>.state.prev`` (its last 64 hex characters)."""

    model_config = ConfigDict(extra="forbid")
    prev_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    #: the signed reason adds " prev_sha256=<hex>" (protocol limit 200 characters)
    reason: Annotated[str, Field(min_length=3, max_length=120)]


def _live(ctx: Ctx) -> service.LiveTerminal:
    """The Gold Bot's own terminal (OD-47). Without its price monitor a start is refused; primary is never asked."""
    monitor = ctx.terminal_markets.get(EA_SCALPING)
    if monitor is None:
        return service.LiveTerminal(None, {}, f"this server does not read prices from terminal {EA_SCALPING}")
    return service.LiveTerminal.from_monitor(monitor)


def _gateway(ctx: Ctx) -> dict[str, Any]:
    live = _live(ctx)
    monitor = ctx.terminal_markets.get(EA_SCALPING)
    if monitor is None:  # the Gold Bot's terminal (OD-47), never primary instead
        return {"terminal_id": EA_SCALPING, "configured": ctx.ea_gateway.readable, "connection": "not_configured", "checked_at": None,
                "detail": live.problem, "account": None, "terminal_live": False, "terminal_problem": live.problem,
                "server_time": None, "ea_bridge": ctx.ea_importer.view()}  # fmt: skip
    snap = monitor.snapshot
    identity = snap.identity
    return {
        "terminal_id": EA_SCALPING,
        "configured": ctx.ea_gateway.readable,
        "connection": snap.state.value,
        "checked_at": snap.checked_at.isoformat() if snap.checked_at else None,
        "detail": snap.detail,
        "account": identity.as_dict() if identity is not None else None,
        "terminal_live": live.account is not None,
        "terminal_problem": live.problem,
        "server_time": snap.server_time,
        "ea_bridge": ctx.ea_importer.view(),
    }


def _failure(error: service.EaError) -> JSONResponse:
    return JSONResponse(error.body(), error.status)


def _write(request: Request, ctx: Ctx, body: Reauth, needs_reauth: bool, run: Any, *,
           fresh: bool = False) -> JSONResponse:  # fmt: skip
    """Run ``run(db, actor)`` in one session (refusals and audit events are committed too). ``fresh``: the
    password and TOTP code must be in this request (the reauth window does not count)."""
    refused: AuthError | None = None
    failure: service.EaError | None = None
    result: tuple[int, dict[str, Any]] | None = None
    with ctx.database.session() as db:
        try:
            if fresh and (body.password is None or body.code is None):
                raise AuthError(403, "reauth_required")
            actor = (
                _reauth(ctx, request, db, body).id
                if needs_reauth or fresh
                else request.state.operator_id
            )
            result = run(db, actor)
        except AuthError as error:
            refused = error
        except service.EaError as error:
            failure = error
    if refused is not None:
        return error_response(refused)
    if failure is not None:
        return _failure(failure)
    assert result is not None
    ctx.bump()
    return JSONResponse(result[1], result[0])


#: AQ #38 (B16): the version list for display, kept until one of the tables it read changes. A start or a resume
#: checks the version's lifecycle state again itself (``service``), never this list.
EA_VERSIONS_VIEW: Final = ledger_cache.View("ea_versions")


@router.get("")
def overview(request: Request, ctx: Ctx, response: Response) -> dict[str, Any]:
    with ctx.database.session() as db:
        body = service.overview(db, ctx.ea_importer.latest, environment=ctx.settings.ea_environment,
                                gateway=_gateway(ctx))  # fmt: skip
        versions, how = EA_VERSIONS_VIEW.get(db, lambda s: {"versions": service.eligible_versions(s)},
                                             sessions=ctx.database.session)  # fmt: skip
        body["versions"] = versions["versions"]
        body["reauth_expires_at"] = _reauth_expires(request, db)
    response.headers["X-Display-Cache"] = how
    body["reauth_window_seconds"] = int(REAUTH_WINDOW.total_seconds())
    body["reauth_actions"] = sorted(NEEDS_REAUTH)
    return body


@router.get("/portfolios/{portfolio_id}")
def portfolio_detail(portfolio_id: str, ctx: Ctx) -> JSONResponse:
    try:
        with ctx.database.session() as db:
            return JSONResponse(
                service.detail(db, portfolio_id, ctx.ea_importer.latest.get(portfolio_id))
            )
    except service.EaError as error:
        return _failure(error)


@router.get("/portfolios/{portfolio_id}/ledger")
def portfolio_trades(portfolio_id: str, ctx: Ctx,
                     limit: Annotated[int, Query(ge=1, le=1000)] = 200) -> JSONResponse:  # fmt: skip
    try:
        with ctx.database.session() as db:
            row = service.portfolio(db, portfolio_id)
            return JSONResponse({"portfolio_id": row.id, "currency": row.currency, "virtual": True,
                                 "trades": service.trades(db, portfolio_id, limit)})  # fmt: skip
    except service.EaError as error:
        return _failure(error)


@router.get("/portfolios/{portfolio_id}/equity")
def portfolio_equity(portfolio_id: str, ctx: Ctx) -> JSONResponse:
    try:
        with ctx.database.session() as db:
            row = service.portfolio(db, portfolio_id)
            return JSONResponse(service.equity(db, row, ctx.ea_importer.latest.get(portfolio_id)))
    except service.EaError as error:
        return _failure(error)


@router.post("/portfolios")
def create_portfolio(body: PortfolioBody, request: Request, ctx: Ctx) -> JSONResponse:
    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        row = service.create_portfolio(db, portfolio_id=body.portfolio_id, name=body.name, kind=body.kind,
                                       initial_capital=body.initial_capital, currency=body.currency,
                                       actor=actor, ip=client_ip(request), reason=body.reason)  # fmt: skip
        return 201, {"portfolio_id": row.id, "kind": row.kind}

    return _write(request, ctx, body, True, run)


@router.post("/portfolios/{portfolio_id}/archive")
def archive_portfolio(
    portfolio_id: str, body: ReasonBody, request: Request, ctx: Ctx
) -> JSONResponse:
    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        event = service.archive_portfolio(db, portfolio_id, actor=actor, ip=client_ip(request),
                                          reason=body.reason)  # fmt: skip
        return 200, {"portfolio_id": portfolio_id, "archived_at": event.created_at.isoformat()}

    return _write(request, ctx, body, True, run)


@router.post("/portfolios/{portfolio_id}/assignments")
def assign(portfolio_id: str, body: AssignmentBody, request: Request, ctx: Ctx) -> JSONResponse:
    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        until = (
            body.valid_until.astimezone(UTC)
            if body.valid_until and body.valid_until.tzinfo
            else None
        )
        if body.valid_until is not None and until is None:
            raise service.EaError("validity_invalid", "valid_until needs a time zone")
        outcome = service.assign(db, portfolio_id, version_id=body.version_id, trading_mode=body.trading_mode,
                                 risk=body.risk, sessions=body.sessions, costs=body.costs,
                                 manifest_hours=body.manifest_hours, valid_until=until, actor=actor,
                                 ip=client_ip(request), reason=body.reason,
                                 confirm_risk_increase=body.confirm_risk_increase, magic=body.magic)  # fmt: skip
        return (201 if outcome.created else 200), {"assignment": service.assignment_view(outcome.row),
                                                   "created": outcome.created, "replaced": outcome.replaced,
                                                   "note": "a running EA keeps its manifest until the next start"}  # fmt: skip

    return _write(request, ctx, body, True, run)


@router.post("/portfolios/{portfolio_id}/assignments/withdraw")
def withdraw(portfolio_id: str, body: ReasonBody, request: Request, ctx: Ctx) -> JSONResponse:
    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        state = service.control_state(db, portfolio_id)
        row = service.withdraw(
            db, portfolio_id, actor=actor, ip=client_ip(request), reason=body.reason
        )
        revoke = None
        if state["manifest"] is not None and state["state"] not in ("revoked",):
            outcome = service.control(db, portfolio_id, "revoke", gateway=ctx.ea_gateway,
                                      live=service.LiveTerminal(None), environment=ctx.settings.ea_environment,
                                      actor=actor, ip=client_ip(request), reason=body.reason)  # fmt: skip
            revoke = outcome.body()
        return 200, {"assignment": service.assignment_view(row), "revoke": revoke}

    return _write(request, ctx, body, True, run)


@router.post("/portfolios/{portfolio_id}/control")
def control(portfolio_id: str, body: ControlBody, request: Request, ctx: Ctx) -> JSONResponse:
    live = (
        _live(ctx)
        if body.action == "start"
        else service.LiveTerminal(None)
    )

    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        outcome = service.control(db, portfolio_id, body.action, gateway=ctx.ea_gateway, live=live,
                                  environment=ctx.settings.ea_environment, actor=actor,
                                  ip=client_ip(request), reason=body.reason)  # fmt: skip
        return (200 if outcome.delivered else 502), outcome.body()

    return _write(request, ctx, body, body.action in NEEDS_REAUTH, run)


@router.post("/portfolios/{portfolio_id}/restore-prev-state")
def restore_prev_state(
    portfolio_id: str, body: RestoreBody, request: Request, ctx: Ctx
) -> JSONResponse:
    """D-DUR-1: restore the EA's ``.prev`` state generation to PAUSED (fresh password + TOTP; never RUNNING)."""

    def run(db: Any, actor: str | None) -> tuple[int, dict[str, Any]]:
        outcome = service.restore_prev_state(db, portfolio_id, prev_sha256=body.prev_sha256, gateway=ctx.ea_gateway,
                                             actor=actor, ip=client_ip(request), reason=body.reason)  # fmt: skip
        return (200 if outcome.delivered else 502), outcome.body()

    return _write(request, ctx, body, True, run, fresh=True)
