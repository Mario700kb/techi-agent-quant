"""Operator authentication routes (Phase 3.2a / M5; ADR-0015 §1-3).

Public: ``GET /auth/status``, ``POST /auth/login``, ``POST /auth/totp``, ``POST /auth/passkey/options``,
``POST /auth/passkey/verify`` (OD-36 A). Enrolment-only:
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

from maq_api.db.models import Operator, OperatorPasskey, OperatorSession
from maq_api.routes.deps import Ctx, client_ip
from maq_api.security.auth import COOKIE, AuthError, Issued
from maq_api.security.webauthn import CHALLENGE_TTL_S

router = APIRouter(prefix="/auth", tags=["auth"])
# Holds only the random handle of a pending passkey sign-in challenge (2 minutes, single use).
PASSKEY_COOKIE = "__Host-techi_passkey"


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


class PasskeyBody(BaseModel):
    credential: dict[str, Any]


class PasskeyRegisterBody(BaseModel):
    handle: str = Field(min_length=1, max_length=64)
    label: str = Field(default="", max_length=64)
    credential: dict[str, Any]


class PasskeyLabelBody(BaseModel):
    label: str = Field(min_length=1, max_length=64)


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
        rp = ctx.auth.passkey_rp
        return {"auth_configured": ctx.auth.configured(db), "stage": row.stage if row else "none",
                "passkey_origin": rp.origin if rp else None}  # fmt: skip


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


# ---------------------------------------------------------------------------- passkeys (OD-36 A)
def _passkey_view(passkey: OperatorPasskey) -> dict[str, Any]:
    return {
        "id": passkey.id, "label": passkey.label, "created_at": _iso(passkey.created_at),
        "last_used_at": _iso(passkey.last_used_at), "synced": passkey.backed_up,
        "backup_eligible": passkey.backup_eligible,
        "transports": passkey.transports.split(",") if passkey.transports else [],
    }  # fmt: skip


@router.post("/passkey/options")
def passkey_options(request: Request, ctx: Ctx) -> JSONResponse:
    try:
        handle, options = ctx.auth.passkey_login_options(client_ip(request))
    except AuthError as error:
        return error_response(error)
    response = JSONResponse({"publicKey": options})
    response.set_cookie(PASSKEY_COOKIE, handle, max_age=int(CHALLENGE_TTL_S), httponly=True,
                        secure=True, samesite="strict", path="/")  # fmt: skip
    return response


@router.post("/passkey/verify")
def passkey_verify(body: PasskeyBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            issued = ctx.auth.passkey_login(
                db, request.cookies.get(PASSKEY_COOKIE), body.credential, ip=client_ip(request),
                user_agent=request.headers.get("user-agent"),
            )  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            operator = db.get(Operator, issued.operator_id)
            payload = _issued_body(ctx, issued, operator) if operator else {}
    response = error_response(refused) if refused is not None else JSONResponse(payload)
    response.delete_cookie(PASSKEY_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    if refused is None:
        set_session_cookie(response, issued.token)
    return response


@router.get("/passkeys")
def passkeys(request: Request, ctx: Ctx) -> dict[str, Any]:
    with ctx.database.session() as db:
        rows = ctx.auth.active_passkeys(db, request.state.operator_id)
        rp = ctx.auth.passkey_rp
        return {"passkeys": [_passkey_view(p) for p in rows], "limit": 5,
                "rp_id": rp.rp_id if rp else None, "origin": rp.origin if rp else None}  # fmt: skip


@router.post("/passkeys/register/options")
def passkey_register_options(body: ReauthBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            options = ctx.auth.passkey_registration_options(db, row, body.password, body.code,
                                                            client_ip(request))  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
    if refused is not None:
        return error_response(refused)
    return JSONResponse(options)


@router.post("/passkeys/register")
def passkey_register(body: PasskeyRegisterBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            passkey = ctx.auth.passkey_register(db, row, body.handle, body.label, body.credential,
                                                client_ip(request))  # fmt: skip
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            view = _passkey_view(passkey)
    if refused is not None:
        return error_response(refused)
    return JSONResponse(view, status_code=201)


@router.put("/passkeys/{passkey_id}")
def passkey_rename(
    passkey_id: str, body: PasskeyLabelBody, request: Request, ctx: Ctx
) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            passkey = ctx.auth.passkey_rename(db, request.state.operator_id, passkey_id, body.label)
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
            view = _passkey_view(passkey)
    if refused is not None:
        return error_response(refused)
    return JSONResponse(view)


@router.post("/passkeys/{passkey_id}/revoke")
def passkey_revoke(passkey_id: str, body: ReauthBody, request: Request, ctx: Ctx) -> JSONResponse:
    with ctx.database.session() as db:
        row = db.get(OperatorSession, request.state.session_id)
        assert row is not None
        try:
            ctx.auth.passkey_revoke(
                db, row, passkey_id, body.password, body.code, client_ip(request)
            )
        except AuthError as error:
            refused: AuthError | None = error
        else:
            refused = None
    if refused is not None:
        return error_response(refused)
    return JSONResponse({"revoked": passkey_id})
