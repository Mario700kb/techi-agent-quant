"""What the assistant prepared for the operator, and the operator's decision.

A decision is bound to the exact parameters (``params_sha256``), needs a fresh password and code (checked by the route, never the
reauthentication window), expires, is taken once and is an entry of the audit chain. The work itself is done by the services that did it
before: research campaigns and the strategy registry, with every check of theirs.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from maq_api.assistant import config
from maq_api.db.models import AssistantTask, ConfigVersion, StrategyDraft
from maq_api.security import audit
from maq_api.services import config_versions as cv

TARGET: Final = "assistant"
OPEN, RUNNING = "awaiting_approval", "running"
LIFETIME: Final = timedelta(hours=24)
MAX_OPEN: Final = 20
#: kind -> (permission it needs, may be run from here)
KINDS: Final[dict[str, tuple[str, bool]]] = {
    "backtest": ("research", True), "strategy_registration": ("research", True), "job_cancel": ("research", True),
    "paper_candidate": ("paper", False), "configuration_change": ("drafts", False),
}  # fmt: skip


class TaskRefused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def params_sha256(kind: str, params: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps({"kind": kind, "params": params}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare(db: Session, call: Any, kind: str, title: str, summary: str, params: dict[str, Any]) -> dict[str, Any]:
    from maq_api.assistant.tools import ToolRefused

    now, sha = datetime.now(UTC), params_sha256(kind, params)
    audit.lock_chain(db)
    call.still_wanted()
    settle(db)
    waiting = list(db.scalars(select(AssistantTask).where(AssistantTask.status == OPEN, AssistantTask.expires_at > now)))
    if any(t.params_sha256 == sha for t in waiting):
        raise ToolRefused("already_prepared", "the same task already waits for the operator")
    if len(waiting) >= MAX_OPEN:
        raise ToolRefused("too_many_tasks", "too many tasks wait for the operator")
    row = AssistantTask(conversation_id=call.conversation_id, kind=kind, title=title[:160], summary=summary, params=params, params_sha256=sha,
                        status=OPEN, created_at=now, expires_at=now + LIFETIME)  # fmt: skip
    db.add(row)
    db.flush()
    _audit(db, row, "assistant.task_prepared", call.actor)
    return {"task_id": row.id, "kind": kind, "status": OPEN, "note": "the operator decides in the Tasks panel; you cannot approve it"}


def _audit(db: Session, row: AssistantTask, action: str, actor: str | None, **details: Any) -> None:
    audit.append(db, action=action, target_type=TARGET, target_id=row.id, actor=actor, summary=f"{row.kind}: {row.title}"[:255],
                 details={"params_sha256": row.params_sha256, **details})  # fmt: skip


def _campaign_status(db: Session, row: AssistantTask) -> str | None:
    """The one field, not the document (a campaign's holds every evaluation)."""
    from maq_api.research import campaigns

    key = (row.result or {}).get("campaign")
    return db.scalar(select(ConfigVersion.content["status"].as_string()).where(ConfigVersion.kind == campaigns.KIND, ConfigVersion.doc_key == key)
                     .order_by(ConfigVersion.version.desc()).limit(1))  # fmt: skip


def settle(db: Session) -> None:
    """Called by writes only: a finished campaign's task keeps its end, so a read never looks at more than the running ones."""
    for row in db.scalars(select(AssistantTask).where(AssistantTask.status == RUNNING)):
        row.status = status(db, row)
    db.flush()


def status(db: Session, row: AssistantTask, now: datetime | None = None) -> str:
    """Derived on read, never written by a read: an expired task and the state of a running campaign."""
    if row.status == OPEN and row.expires_at <= (now or datetime.now(UTC)):
        return "expired"
    if row.status == RUNNING:
        return {"completed": "done", "stopped_limit": "done", "cancelled": "cancelled"}.get(_campaign_status(db, row) or "", RUNNING)
    return row.status


def view(db: Session, row: AssistantTask) -> dict[str, Any]:
    executable = KINDS[row.kind][1]
    step = None if executable else row.params.get("page") or "/strategies"
    return {"id": row.id, "kind": row.kind, "title": row.title, "summary": row.summary, "status": status(db, row), "params": row.params,
            "params_sha256": row.params_sha256, "created_at": row.created_at, "expires_at": row.expires_at,
            "conversation_id": row.conversation_id, "decided_at": row.decided_at, "result": row.result, "executable": executable,
            "next_step": step}  # fmt: skip


def listing(db: Session, limit: int = 50) -> list[dict[str, Any]]:
    return [view(db, t) for t in db.scalars(select(AssistantTask).order_by(AssistantTask.created_at.desc()).limit(limit))]


def counts(db: Session) -> tuple[int, int]:
    """(open = waiting or running, waiting)."""
    now = datetime.now(UTC)
    waiting = int(db.scalar(select(func.count()).select_from(AssistantTask).where(AssistantTask.status == OPEN, AssistantTask.expires_at > now)) or 0)
    return waiting + running(db), waiting


def running(db: Session) -> int:
    return sum(status(db, t) == RUNNING for t in db.scalars(select(AssistantTask).where(AssistantTask.status == RUNNING)))


def _get(db: Session, task_id: str) -> AssistantTask:
    row = db.get(AssistantTask, task_id)
    if row is None:
        raise TaskRefused(404, "unknown_task", "no task has this id")
    return row


def _claim(db: Session, row: AssistantTask, new: str, actor: str | None, now: datetime) -> None:
    """Compare-and-set: of two decisions at the same time one wins."""
    done = db.execute(update(AssistantTask).where(AssistantTask.id == row.id, AssistantTask.status == OPEN)
                      .values(status=new, decided_at=now, decided_by=actor).execution_options(synchronize_session=False))  # fmt: skip
    if not isinstance(done, CursorResult) or done.rowcount != 1:
        raise TaskRefused(409, "task_not_open", "the task is already decided")
    db.refresh(row)


def approve(db: Session, ctx: Any, task_id: str, given_sha256: str, actor: str) -> dict[str, Any]:
    """Only after a fresh password and code. Raises before anything is kept: the caller's transaction is rolled back."""
    now = datetime.now(UTC)
    audit.lock_chain(db)
    settle(db)
    row = _get(db, task_id)
    if row.status != OPEN:
        raise TaskRefused(409, "task_not_open", "the task is already decided")
    if row.expires_at <= now:
        raise TaskRefused(409, "task_expired", "the task expired: ask the assistant to prepare it again")
    if given_sha256 != row.params_sha256 or params_sha256(row.kind, row.params) != row.params_sha256:
        raise TaskRefused(409, "params_changed", "the parameters are not the ones shown")
    permission, executable = KINDS[row.kind]
    if not executable:
        raise TaskRefused(409, "not_executable", "this is a proposal: the decision is made on its own page")
    settings, _ = config.stored(db)
    if getattr(settings.permissions, permission) == config.OFF:
        raise TaskRefused(403, "permission_off", f"'{permission}' is switched off in the assistant's settings")
    if row.kind == "backtest" and running(db) >= settings.max_concurrent_jobs:
        raise TaskRefused(409, "job_limit", "the limit of research jobs at the same time is reached")
    _claim(db, row, RUNNING if row.kind == "backtest" else "done", actor, now)
    try:
        row.result = EXECUTORS[row.kind](db, ctx, row, actor)
    except cv.VersionError as error:
        raise TaskRefused(error.status, error.code, error.message) from None
    _audit(db, row, "assistant.task_approved", actor, result=row.result)
    db.flush()
    return view(db, row)


def reject(db: Session, task_id: str, actor: str | None, reason: str | None) -> dict[str, Any]:
    audit.lock_chain(db)
    row = _get(db, task_id)
    _claim(db, row, "rejected", actor, datetime.now(UTC))
    _audit(db, row, "assistant.task_rejected", actor, reason=reason)
    return view(db, row)


def cancel(db: Session, task_id: str, actor: str) -> dict[str, Any]:
    """Only reduces work, so it needs no new password (as the campaign's own cancel)."""
    from maq_api.research import campaigns

    audit.lock_chain(db)
    row = _get(db, task_id)
    if row.status == OPEN:
        _claim(db, row, "cancelled", actor, datetime.now(UTC))
    elif status(db, row) == RUNNING:
        try:
            campaigns.act(db, actor, str((row.result or {})["campaign"]), "cancel")
        except cv.VersionError as error:
            raise TaskRefused(error.status, error.code, error.message) from None
        row.status = "cancelled"
    else:
        raise TaskRefused(409, "task_not_open", "nothing is left to cancel")
    _audit(db, row, "assistant.task_cancelled", actor)
    db.flush()
    return view(db, row)


# ------------------------------------------------------------------------------------------------------------------ the work
def _backtest(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    from maq_api.research import campaigns

    key = str(campaigns.create(db, actor, row.params)["key"])
    campaigns.act(db, actor, key, "start")
    return {"campaign": key, "link": f"/research?campaign={key}", "text": None}


def _registration(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    from maq_api.factory import registry

    draft = db.get(StrategyDraft, row.params["draft_id"])
    if draft is None or draft.spec_sha256 != row.params["spec_sha256"]:
        raise TaskRefused(409, "params_changed", "the draft is gone or changed")
    try:  # "generated": the EA and the laboratory treat it as a machine-made version, never as a template
        version, _ = registry.register_spec(db, dict(draft.spec), "generated:assistant:0", actor)
    except registry.RegistryError as error:
        raise TaskRefused(409, "registration_refused", str(error)[:300]) from None
    if version.id != row.params["spec_sha256"]:
        raise TaskRefused(409, "params_changed", "the registered rules are not the ones shown")
    return {"version_id": version.id, "link": "/strategies", "text": None}


def _cancel_campaign(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    from maq_api.research import campaigns

    campaigns.act(db, actor, row.params["campaign"], "cancel")
    return {"campaign": row.params["campaign"], "link": f"/research?campaign={row.params['campaign']}", "text": None}


EXECUTORS: Final = {"backtest": _backtest, "strategy_registration": _registration, "job_cancel": _cancel_campaign}
