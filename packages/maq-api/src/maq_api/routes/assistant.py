"""The global AI assistant: its state, settings, chats, tasks and approvals (docs/phase-3/AI_ASSISTANT.md).

No route here reaches a broker, an engine or a provider's sign-in. An approval always needs a new password and code; the settings use the
same reauthentication as every other settings page. While ``MAQ_API_ASSISTANT`` is off only the state answers.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from maq_api.assistant import config, service, tasks, tools
from maq_api.db.models import AssistantConversation, ConfigAuditEvent
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import REAUTH_WINDOW, Reauth, _reauth, _reauth_expires
from maq_api.routes.deps import Ctx, Db, client_ip
from maq_api.security import audit
from maq_api.security.auth import AuthError
from maq_api.services import config_versions as cv

router = APIRouter(prefix="/assistant", tags=["AI assistant (reads and prepares; never decides)"])
ID = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    settings: dict[str, Any]
    base_version: int = Field(ge=0)


class ChatBody(_Body):
    kind: Literal["general"] = "general"  # a research session is started by a confirmed brief, never as a chat
    title: str | None = Field(default=None, max_length=120)


class MessageBody(_Body):
    text: str = Field(min_length=1, max_length=service.MAX_MESSAGE)
    page: str | None = Field(default=None, max_length=120, pattern=r"^/[A-Za-z0-9/_\-]*$")
    intent: Literal["session_review", "recommendations", "continue"] | None = None
    session: date | None = None
    about: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    focus: str | None = Field(default=None, pattern=tools.CAMPAIGN)


class ApproveBody(Reauth):
    """An approval: always a new password and code, never the reauthentication window."""

    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=256)
    code: str = Field(min_length=1, max_length=16)
    params_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ConfirmBody(_Body):
    params_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class WithdrawBody(_Body):
    confirm: bool = False


class OutcomeBody(_Body):
    outcome: Literal["worked", "did_not_work", "undetermined", "not_tested"]
    note: str | None = Field(default=None, max_length=600)


class RejectBody(_Body):
    reason: str | None = Field(default=None, max_length=200)


def _no(status: int, code: str, message: str, field: str | None = None) -> JSONResponse:
    return JSONResponse({"error": code, "field": field, "message": message}, status)


def _ok(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(jsonable_encoder(body), status, {"Cache-Control": "no-store"})


def _on(ctx: Ctx) -> None:
    if not ctx.settings.assistant:
        raise AuthError(404, "assistant_off")


ON = [Depends(_on)]


def _actor(request: Request) -> str | None:
    return getattr(request.state, "operator_id", None)


def _work(ctx: Ctx, work: Callable[[Session], Any], status: int = 200) -> JSONResponse:
    try:
        with ctx.database.session() as db:
            body = work(db)
    except (service.Refused, tasks.TaskRefused, cv.VersionError) as error:  # rolled back
        return _no(error.status, error.code, error.message, getattr(error, "field", None))
    ctx.bump()
    return _ok(body, status)


def _reauthed(ctx: Ctx, request: Request, body: Reauth) -> str | JSONResponse:
    """The operator's id, or the refusal. A failed attempt is committed in its own transaction."""
    with ctx.database.session() as db:
        try:
            return _reauth(ctx, request, db, body).id
        except AuthError as error:
            refused = error
    return error_response(refused)


# -------------------------------------------------------------------------------------------------------------- state, settings
@router.get("/state")
def get_state(ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    settings, _ = config.stored(db)
    me, blocked = ctx.assistant, ctx.assistant.blocked_by(settings)
    turn, writing, waiting = me.active(), me.background(), tasks.counts(db)
    if writing is not None:
        turn = None
    return {
        "schema": "techi-assistant-state/1", "available": ctx.settings.assistant, "enabled": settings.enabled, "ready": blocked is None,
        "blocked_by": blocked, "connection": me.connection_view(settings), "permissions": {**settings.permissions.model_dump(), "orders": "blocked"},
        "limits": {"max_message_chars": service.MAX_MESSAGE, "turns_per_hour": service.TURNS_PER_HOUR, "turn_timeout_seconds": service.TURN_SECONDS},
        "context_scope": settings.context_scope, "language": settings.language,
        "active_turn": None if turn is None else {"id": turn.id, "conversation_id": turn.conversation_id, "status": turn.status,
                                                  "started_at": turn.started_at},
        "background": None if writing is None else {"task_id": writing.brief, "kind": tasks.BRIEF, "status": writing.status,
                                                    "started_at": writing.started_at},
        "open_tasks": waiting["open"], "waiting_approval": waiting["waiting"], "open_recommendations": waiting["recommendations"],
        "quotas": tasks.quotas(db, settings), "profile": config.profile(settings.permissions),
    }  # fmt: skip


def _settings(ctx: Ctx, db: Session, request: Request) -> dict[str, Any]:
    settings, version = config.stored(db)
    me = ctx.assistant
    view = me.connection_view(settings)
    chats = int(db.scalar(select(func.count()).select_from(AssistantConversation)) or 0)
    return {
        "schema": "techi-assistant-settings/1", "version": version, "settings": settings.model_dump(),
        "options": {**config.options(), "model": me.models()}, "profile": config.profile(settings.permissions),
        "quotas": tasks.quotas(db, settings),
        "locked": {"api_fallback": "api_billing_not_released", "orders": "locked_in_code"}, "connection": view,
        "diagnostics": {"tools": len(tools.TOOLS), "last_test_at": view["last_test_at"], "paid_api_usage": "off", "session_storage": "server",
                        "conversations": chats, "checks": me.checks(settings)},
        "reauth_expires_at": _reauth_expires(request, db), "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds()),
    }  # fmt: skip


@router.get("/settings", dependencies=ON)
def get_settings(ctx: Ctx, db: Db, request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return _settings(ctx, db, request)


@router.put("/settings", dependencies=ON)
def put_settings(body: SettingsBody, ctx: Ctx, request: Request) -> JSONResponse:
    who = _reauthed(ctx, request, body)
    if isinstance(who, JSONResponse):
        return who

    def work(db: Session) -> dict[str, Any]:
        now, _ = config.stored(db)  # only a CHANGE needs the connection: after a restart a permission can still be closed
        if body.settings.get("enabled") is True and not now.enabled and not ctx.assistant.verified():
            raise cv.VersionError(409, "connection_not_verified", "test the connection first: the chat needs a verified one", "enabled")
        model = body.settings.get("model")
        if model is not None and model != now.model and model not in ctx.assistant.models():
            raise cv.VersionError(422, "invalid_settings", "model: only a model the connected account offers", "model")
        config.save(db, who, body.settings, body.base_version)
        return _settings(ctx, db, request)

    return _work(ctx, work)


@router.post("/connection/test", dependencies=ON)
def test_connection(ctx: Ctx, request: Request) -> JSONResponse:
    ctx.assistant.test()

    def work(db: Session) -> dict[str, Any]:
        settings, _ = config.stored(db)
        view = ctx.assistant.connection_view(settings)
        audit.append(db, action="assistant.connection_tested", target_type=tasks.TARGET, actor=_actor(request), ip=client_ip(request),
                     summary=f"connection test: {view['status']}")  # fmt: skip
        return {"connection": view, "checks": ctx.assistant.checks(settings)}

    return _work(ctx, work)


@router.get("/tools", dependencies=ON)
def get_tools() -> dict[str, Any]:
    return {"tools": [t.view() for t in tools.TOOLS]}


@router.get("/audit", dependencies=ON)
def get_audit(db: Db, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> dict[str, Any]:
    e = ConfigAuditEvent
    rows = db.scalars(select(e).where(or_(e.target_type == tasks.TARGET, e.target_type == config.KIND)).order_by(e.id.desc()).limit(limit))
    return {"entries": [{"at": r.ts, "action": r.action, "actor": "operator" if r.actor_operator_id else "system", "summary": r.summary} for r in rows]}


# --------------------------------------------------------------------------------------------------------------- conversations
@router.get("/conversations", dependencies=ON)
def list_conversations(db: Db) -> dict[str, Any]:
    return {"conversations": service.conversations(db)}


@router.post("/conversations", dependencies=ON)
def create_conversation(body: ChatBody, ctx: Ctx, request: Request) -> JSONResponse:
    return _work(ctx, lambda db: service.create(db, _actor(request), body.kind, body.title), 201)


@router.get("/conversations/{conversation_id}", dependencies=ON)
def get_conversation(conversation_id: ID, db: Db) -> JSONResponse:
    try:
        return _ok(service.messages(db, conversation_id))
    except service.Refused as error:
        return _no(error.status, error.code, error.message)


@router.post("/conversations/{conversation_id}/delete", dependencies=ON)
def delete_conversation(conversation_id: ID, ctx: Ctx, request: Request) -> JSONResponse:
    turn = ctx.assistant.active()
    if turn is not None and turn.conversation_id == conversation_id:
        ctx.assistant.cancel(turn)

    def work(db: Session) -> dict[str, Any]:
        service.remove(db, _actor(request), conversation_id)
        return {"deleted": True}

    return _work(ctx, work)


@router.post("/conversations/{conversation_id}/messages", dependencies=ON)
def send_message(conversation_id: ID, body: MessageBody, ctx: Ctx, request: Request) -> JSONResponse:
    def work(db: Session) -> dict[str, Any]:
        turn = ctx.assistant.send(db, _actor(request), conversation_id, body.text, body.page, body.intent,
                                  body.session.isoformat() if body.session else None, body.about, body.focus)  # fmt: skip
        return {"turn_id": turn.id, "message_id": turn.message_id}

    return _work(ctx, work, 202)


@router.get("/turns/{turn_id}/events", dependencies=ON)
async def turn_events(turn_id: ID, request: Request, ctx: Ctx, after: Annotated[int, Query(ge=0)] = 0) -> Response:
    """The numbered events of one answer. A client that lost the connection asks again with the last number it has."""
    turn = ctx.assistant.turn(turn_id)
    if turn is None:
        return _no(404, "unknown_turn", "this answer is no longer in memory: read the conversation")

    async def events() -> AsyncIterator[str]:
        last, quiet = after, 0.0
        while not await request.is_disconnected():
            found, ended = turn.after(last)
            for event in found:
                last = event["n"]
                yield f"id: {last}\ndata: {json.dumps(event)}\n\n"
            if ended:  # its last event is a terminal status, and it was in ``found`` or came before ``after``
                return
            quiet = 0.0 if found else quiet + 0.25
            if quiet >= 15:
                quiet = 0.0
                yield ": waiting\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/turns/{turn_id}/stop", dependencies=ON)
def cancel_turn(turn_id: ID, ctx: Ctx) -> JSONResponse:
    turn = ctx.assistant.turn(turn_id)
    if turn is None:
        return _no(404, "unknown_turn", "this answer is no longer in memory")
    return _ok({"status": ctx.assistant.cancel(turn)})


# ------------------------------------------------------------------------------------------------------- tasks and approvals
@router.get("/tasks", dependencies=ON)
def list_tasks(ctx: Ctx, db: Db, group: Literal["work", "recommendations"] = "work", before: datetime | None = None,
               limit: Annotated[int, Query(ge=1, le=50)] = 50) -> dict[str, Any]:  # fmt: skip
    return tasks.listing(db, ctx, group, before, limit)


@router.get("/tasks/{task_id}", dependencies=ON)
def get_task(task_id: ID, ctx: Ctx, db: Db) -> JSONResponse:
    try:
        return _ok(tasks.views(db, ctx, [tasks.get(db, task_id)], measure=True)[0])
    except tasks.TaskRefused as error:
        return _no(error.status, error.code, error.message)


@router.post("/tasks/{task_id}/approve", dependencies=ON)
def approve_task(task_id: ID, body: ApproveBody, ctx: Ctx, request: Request) -> JSONResponse:
    who = _reauthed(ctx, request, body)
    if isinstance(who, JSONResponse):
        return who
    answer = _work(ctx, lambda db: tasks.approve(db, ctx, task_id, body.params_sha256, who))
    if answer.status_code >= 400:
        with ctx.database.session() as db:
            tasks.refused(db, task_id, who, str(json.loads(bytes(answer.body))["error"]))
    return answer


@router.post("/tasks/{task_id}/confirm", dependencies=ON)
def confirm_task(task_id: ID, body: ConfirmBody, ctx: Ctx, request: Request) -> JSONResponse:
    """No password: a brief lets a separate session write one draft, an accepted recommendation changes nothing."""
    answer = _work(ctx, lambda db: tasks.confirm(db, ctx, task_id, body.params_sha256, _actor(request)))
    ctx.assistant.wake()
    return answer


@router.post("/tasks/{task_id}/reject", dependencies=ON)
def reject_task(task_id: ID, body: RejectBody, ctx: Ctx, request: Request) -> JSONResponse:
    return _work(ctx, lambda db: tasks.reject(db, ctx, task_id, _actor(request), body.reason))


@router.post("/tasks/{task_id}/withdraw", dependencies=ON)
def cancel_task(task_id: ID, ctx: Ctx, request: Request, body: WithdrawBody | None = None) -> JSONResponse:
    confirmed = body is not None and body.confirm
    answer = _work(ctx, lambda db: tasks.cancel(db, ctx, task_id, _actor(request) or "operator", confirmed))
    writing = ctx.assistant.background()
    if answer.status_code < 400 and writing is not None and writing.brief == task_id:
        ctx.assistant.cancel(writing)
    return answer


@router.post("/tasks/{task_id}/archive", dependencies=ON)
def archive_task(task_id: ID, ctx: Ctx, request: Request) -> JSONResponse:
    return _work(ctx, lambda db: tasks.archive(db, ctx, task_id, _actor(request)))


@router.post("/tasks/{task_id}/outcome", dependencies=ON)
def record_outcome(task_id: ID, body: OutcomeBody, ctx: Ctx, request: Request) -> JSONResponse:
    return _work(ctx, lambda db: tasks.record_outcome(db, ctx, task_id, _actor(request), body.outcome, body.note))
