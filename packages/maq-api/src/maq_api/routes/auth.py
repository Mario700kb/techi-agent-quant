"""Operator authentication routes (Phase 3.2a / M5; ADR-0015 §1-3).

Public: ``GET /auth/status``, ``POST /auth/login``, ``POST /auth/totp``. Enrolment-only:
``GET /auth/session``, ``POST /auth/totp/enrol``, ``POST /auth/totp/enrol/confirm``,
``POST /auth/logout``. Everything else needs a full session (``maq_api.routes.deps.authorize``).

Each handler catches ``AuthError`` *inside* the database session, so failure counters, lockouts
and audit events are committed even when the request is refused.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from maq_api.db.models import Operator, OperatorSession
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security.auth import COOKIE, AuthError, Issued

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class SecondFactorBody(BaseModel):
    pre_auth_token: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class CodeBody(BaseModel):
    code: str = Field(min_length=1, max_length=16)


class ReauthBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=1, max_length=16)


def error_response(error: AuthError) -> JSONResponse:
    if error.delay:  # outside the DB session: the failure is already committed (R3 A-4)
        import time

        time.sleep(error.delay)
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    return JSONResponse({"error": error.code}, error.status, headers=headers)


def set_session_cookie(response: JSONResponse, token: str) -> None:
    # __Host- prefix: Secure, Path=/, no Domain (T-AUTH-19).
    response.set_cookie(COOKIE, token, httponly=True, secure=True, samesite="strict", path="/")


def clear_session_cookie(response: JSONResponse) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def _operator_view(operator: Operator) -> dict[str, Any]:
    return {"username": operator.username, "role": operator.role,
            "totp_enrolled": operator.totp_enabled_at is not None}  # fmt: skip


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _issued_body(ctx: Ctx, issued: Issued, operator: Operator) -> dict[str, Any]:
    return {"stage": issued.stage, "csrf_token": ctx.auth.csrf_token(issued.token),
            "operator": _operator_view(operator)}  # fmt: skip


@router.get("/status")
def status(request: Request, ctx: Ctx) -> dict[str, Any]:
    """Public: is auth configured, and which stage this browser's session is in (no detail)."""
    with ctx.database.session() as db:
        row = ctx.auth.resolve(db, request.cookies.get(COOKIE), stages=("enrolment", "full"),
                               touch=False)  # fmt: skip
        return {"auth_configured": ctx.auth.configured(db), "stage": row.stage if row else "none"}


@router.post("/login")
def login(body: LoginBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            issued = ctx.auth.login(db, body.username, body.password, ip=client_ip(request),
                                    user_agent=request.headers.get("user-agent"))  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            operator = db.get(Operator, issued.operator_id)
    if refused is not None:
        return error_response(refused)
    if issued.stage == "pre_auth":
        # No cookie: the pre-auth token is only good for POST /auth/totp (T-AUTH-18).
        return JSONResponse({"stage": "totp", "pre_auth_token": issued.token, "expires_in": 300})
    assert operator is not None
    response = JSONResponse(_issued_body(ctx, issued, operator))
    set_session_cookie(response, issued.token)
    return response


@router.post("/totp")
def second_factor(body: SecondFactorBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            issued = ctx.auth.second_factor(
                db, body.pre_auth_token, code=body.code, recovery_code=body.recovery_code,
                ip=client_ip(request), user_agent=request.headers.get("user-agent"),
            )  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            operator = db.get(Operator, issued.operator_id)
            payload = _issued_body(ctx, issued, operator) if operator else {}
            payload["recovery_codes_remaining"] = ctx.auth.recovery_codes_left(
                db, issued.operator_id
            )
    if refused is not None:
        return error_response(refused)
    response = JSONResponse(payload)
    set_session_cookie(response, issued.token)
    return response


@router.get("/session")
def session_info(request: Request, ctx: Ctx) -> dict[str, Any]:
    token = request.cookies.get(COOKIE) or ""
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        operator = db.get(Operator, request.state.operator_id)
        assert row is not None and operator is not None
        store = ctx.auth.store()
        return {
            "stage": row.stage, "operator": _operator_view(operator),
            "csrf_token": ctx.auth.csrf_token(token),
            "expires_at": _iso(row.expires_at), "absolute_expires_at": _iso(row.absolute_expires_at),
            "credential_store": {"available": store is not None, "reason": ctx.auth.store_reason},
            "recovery_codes_remaining": ctx.auth.recovery_codes_left(db, operator.id),
            "enrolment_expires_at": _iso(operator.enrolment_expires_at),
        }  # fmt: skip


@router.post("/totp/enrol")
def enrol(request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            uri, secret = ctx.auth.enrol_start(db, row, client_ip(request))
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
    if refused is not None:
        return error_response(refused)
    # Shown once; never retrievable again (ADR-0015 §2). No QR library (D-36).
    return JSONResponse({"otpauth_uri": uri, "secret": secret})


@router.post("/totp/enrol/confirm")
def enrol_confirm(body: CodeBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            issued, codes = ctx.auth.enrol_confirm(db, row, body.code, ip=client_ip(request),
                                                   user_agent=request.headers.get("user-agent"))  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            operator = db.get(Operator, issued.operator_id)
            payload = _issued_body(ctx, issued, operator) if operator else {}
            payload["recovery_codes"] = codes  # shown once
    if refused is not None:
        return error_response(refused)
    response = JSONResponse(payload)
    set_session_cookie(response, issued.token)
    return response


@router.post("/logout")
def logout(request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        ctx.auth.logout(db, request.cookies.get(COOKIE) or "")
    response = JSONResponse({"stage": "none"})
    clear_session_cookie(response)
    return response


@router.post("/logout-all")
def logout_all(request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        count = ctx.auth.revoke_all(db, request.state.operator_id, actor=request.state.operator_id,
                                    reason="sign out everywhere")  # fmt: skip
    response = JSONResponse({"revoked": count})
    clear_session_cookie(response)
    return response


@router.get("/sessions")
def sessions(request: Request, ctx: Ctx) -> list[dict[str, Any]]:
    from sqlalchemy import select

    with ctx.database.session() as db:
        rows = db.scalars(
            select(OperatorSession)
            .where(OperatorSession.operator_id == request.state.operator_id,
                   OperatorSession.stage == "full", OperatorSession.revoked_at.is_(None))
            .order_by(OperatorSession.created_at.desc())
        ).all()  # fmt: skip
        return [
            {"id": r.id[:8], "created_at": _iso(r.created_at), "last_seen_at": _iso(r.last_seen_at),
             "ip": r.ip, "user_agent": (r.user_agent or "")[:60],
             "current": r.id == request.state.session_id}
            for r in rows
        ]  # fmt: skip


@router.post("/recovery-codes")
def regenerate_recovery_codes(body: ReauthBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            codes = ctx.auth.regenerate_recovery_codes(db, row, body.password, body.code,
                                                       client_ip(request))  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
    if refused is not None:
        return error_response(refused)
    return JSONResponse({"recovery_codes": codes})
