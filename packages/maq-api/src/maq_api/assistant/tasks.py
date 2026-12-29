"""What the assistant prepared for the operator, and the operator's decision.

A decision is bound to the exact parameters (``params_sha256``), needs a fresh password and code (checked by the route, never the
reauthentication window), expires, is taken once and is an entry of the audit chain. The work itself is done by the services that did it
before: research campaigns and the strategy registry, with every check of theirs.

Three things need no password because they run, register and change nothing: a research brief (a separate session may write ONE draft),
an accepted recommendation, and the record of a review. One table, one list, one way to decide: recommendations are tasks too.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from maq_api.assistant import config
from maq_api.db.models import (
    AssistantTask,
    CampaignJob,
    ConfigAuditEvent,
    ConfigVersion,
    ResearchJob,
    StrategyDraft,
)
from maq_api.security import audit
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

TARGET: Final = "assistant"
OPEN, QUEUED, RUNNING, DONE, FAILED = "awaiting_approval", "approved", "running", "done", "failed"
LIFETIME: Final = timedelta(hours=24)
RECOMMENDATION_LIFETIME: Final = timedelta(days=90)
MAX_OPEN: Final = 20
MAX_OPEN_RECOMMENDATIONS: Final = 30
DRAFT_WINDOW: Final = timedelta(hours=24)
TEST_WINDOW: Final = timedelta(days=7)
BRIEF, RECOMMENDATION, REVIEW = "research_brief", "recommendation", "session_review"
#: kind -> (permission it needs, runs after an approval with password and code)
KINDS: Final[dict[str, tuple[str, bool]]] = {
    "register_and_test": ("research", True), "backtest": ("research", True), "strategy_registration": ("research", True),
    "campaign_action": ("research", True), "job_cancel": ("research", True),
    "paper_candidate": ("paper", False), "configuration_change": ("recommendations", False),
    BRIEF: ("drafts", False), RECOMMENDATION: ("recommendations", False), REVIEW: ("recommendations", False),
}  # fmt: skip
NOTES: Final = (RECOMMENDATION, REVIEW)
TESTS: Final = ("backtest", "register_and_test")
CONFIRMED: Final = (BRIEF, RECOMMENDATION)  # decided without a password
OUTCOMES: Final = ("worked", "did_not_work", "undetermined", "not_tested")
#: added to the parameters by ``prepare``; the same work prepared twice is recognised without them
ADDED: Final = frozenset({"base", "card", "recommendation_id"})


class TaskRefused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def params_sha256(kind: str, params: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps({"kind": kind, "params": params}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _work_sha256(kind: str, params: Mapping[str, Any]) -> str:
    if kind == "register_and_test":  # one draft has one first test, whatever reason is written beside it
        return params_sha256(kind, {"spec_sha256": params["spec_sha256"]})
    return params_sha256(kind, {k: v for k, v in params.items() if k not in ADDED})


def base(db: Session, ctx: Any) -> dict[str, Any]:
    """What an approval was shown on: another release or another version of the settings needs a new preparation."""
    build = ctx.build
    return {"release": build.release or build.commit or build.version, "settings_version": config.stored(db)[1]}


# ----------------------------------------------------------------------------------------------------------------- quotas
def quotas(db: Session, settings: config.AssistantSettings) -> dict[str, Any]:
    """Counted from the audit chain and the decided tasks: neither can be deleted, so nothing gives a quota back."""
    now, e = datetime.now(UTC), ConfigAuditEvent
    drafts = db.scalar(select(func.count()).select_from(e).where(e.action == "assistant.draft_created", e.ts > now - DRAFT_WINDOW))
    return {"drafts": {"used": int(drafts or 0), "limit": settings.drafts_per_day, "window": "24h"},
            "tests": {"used": tests_used(db, now), "limit": settings.tests_per_week, "window": "7d"}}  # fmt: skip


def tests_used(db: Session, now: datetime) -> int:
    t = AssistantTask
    rows = db.execute(select(t.kind, t.params).where(t.kind.in_(TESTS), t.decided_at > now - TEST_WINDOW,
                                                     t.result["campaign"].as_string().is_not(None)))  # fmt: skip
    return sum(versions_of(kind, params) for kind, params in rows)


def versions_of(kind: str, params: Mapping[str, Any]) -> int:
    return 1 if kind == "register_and_test" else len(params.get("strategies") or [])


def _alive(now: datetime) -> Any:
    """Running, or approved and still in time: a brief that waited past its end holds nothing any more."""
    t = AssistantTask
    return or_(t.status == RUNNING, and_(t.status == QUEUED, t.expires_at > now))


def check_draft_quota(db: Session, settings: config.AssistantSettings) -> None:
    """A brief that waits or writes already holds one of the drafts."""
    q = quotas(db, settings)["drafts"]
    held = db.scalar(select(func.count()).select_from(AssistantTask).where(AssistantTask.kind == BRIEF, _alive(datetime.now(UTC))))
    if q["used"] + int(held or 0) >= q["limit"]:
        raise TaskRefused(409, "draft_quota", f"the limit of {q['limit']} drafts in 24 hours is reached")


def check_test_quota(db: Session, settings: config.AssistantSettings, more: int) -> None:
    if tests_used(db, datetime.now(UTC)) + more > settings.tests_per_week:
        raise TaskRefused(409, "test_quota", f"the limit of {settings.tests_per_week} counted tests in 7 days would be passed")


# ---------------------------------------------------------------------------------------------------------------- prepare
def prepare(db: Session, call: Any, kind: str, title: str, summary: str, params: dict[str, Any]) -> dict[str, Any]:
    from maq_api.assistant.tools import ToolRefused

    now, runs = datetime.now(UTC), KINDS[kind][1]
    audit.lock_chain(db)
    call.still_wanted()
    settle(db)
    if runs:
        params = {**params, "base": base(db, call.ctx)}
    t, work = AssistantTask, _work_sha256(kind, params)
    waiting = [r for r in db.scalars(select(t).where(t.status == OPEN, t.expires_at > now)) if (r.kind in NOTES) == (kind in NOTES)]
    active = db.scalars(select(t).where(t.kind == kind, _alive(now)))
    if any(r.kind == kind and _work_sha256(r.kind, r.params) == work for r in (*waiting, *active)):
        raise ToolRefused("already_prepared", "the same task already waits for the operator or runs")
    if len(waiting) >= (MAX_OPEN_RECOMMENDATIONS if kind in NOTES else MAX_OPEN):
        raise ToolRefused("too_many_tasks", "too many of them wait for the operator: no new one until some are decided")
    row = add(db, call, kind, title, summary, params, OPEN, now + (RECOMMENDATION_LIFETIME if kind in NOTES else LIFETIME))
    return {"task_id": row.id, "kind": kind, "status": OPEN, "note": "the operator decides in the panel; you cannot approve it"}


def add(db: Session, call: Any, kind: str, title: str, summary: str, params: dict[str, Any], status_: str, expires: datetime) -> AssistantTask:
    now = datetime.now(UTC)
    row = AssistantTask(conversation_id=call.conversation_id, kind=kind, title=title[:160], summary=summary, params=params,
                        params_sha256=params_sha256(kind, params), status=status_, created_at=now, expires_at=expires)  # fmt: skip
    db.add(row)
    db.flush()
    _audit(db, row, "assistant.task_prepared", call.actor)
    return row


def _audit(db: Session, row: AssistantTask, action: str, actor: str | None, **details: Any) -> None:
    audit.append(db, action=action, target_type=TARGET, target_id=row.id, actor=actor, summary=f"{row.kind}: {row.title}"[:255],
                 details={"params_sha256": row.params_sha256, **details})  # fmt: skip


def refused(db: Session, task_id: str, actor: str | None, code: str) -> None:
    """A refused approval is a fact of its own (written in its own transaction: the refused one was rolled back)."""
    audit.append(db, action="assistant.approval_refused", target_type=TARGET, target_id=task_id, actor=actor,
                 summary=f"approval refused: {code}")  # fmt: skip


# ------------------------------------------------------------------------------------------------------------------ states
def _campaign(db: Session, key: Any) -> tuple[str | None, str | None]:
    """(status, recorded result): two fields, not the document (a campaign's holds every evaluation)."""
    from maq_api.research import campaigns

    if not key:
        return None, None
    c = ConfigVersion.content
    found = db.execute(select(c["status"].as_string(), c["outcome"]["result"].as_string()).where(
        ConfigVersion.kind == campaigns.KIND, ConfigVersion.doc_key == key).order_by(ConfigVersion.version.desc()).limit(1)).first()  # fmt: skip
    return (None, None) if found is None else (found[0], found[1])


def _ended(campaign: str | None, result: str | None) -> tuple[str, str | None] | None:
    """(status, outcome) of a finished campaign's task; None while it runs or waits."""
    if campaign == "cancelled":
        return "cancelled", None
    if campaign == "stopped_limit":
        return DONE, "limit_reached"
    if campaign == "completed":
        return DONE, {"CANDIDATES": "candidate_found", "NO_QUALIFIED_CANDIDATE": "no_candidate"}.get(result or "", "inconclusive")
    return None


def _follows(row: AssistantTask) -> str | None:
    return (row.result or {}).get("campaign") if row.kind in TESTS else None


def settle(db: Session) -> None:
    """Called by writes only: a finished campaign's task keeps its end, so a read never looks at more than the running ones."""
    for row in db.scalars(select(AssistantTask).where(AssistantTask.status == RUNNING, AssistantTask.kind.in_(TESTS))):
        end = _ended(*_campaign(db, _follows(row)))
        if end is not None:
            row.status, row.result = end[0], {**(row.result or {}), "outcome": end[1]}
    db.flush()


def status(db: Session, row: AssistantTask, now: datetime | None = None) -> str:
    """Derived on read, never written by a read: an expired task and the state of a running campaign."""
    if row.status in (OPEN, QUEUED) and row.expires_at <= (now or datetime.now(UTC)):
        return "expired"
    if row.status == RUNNING and row.kind in TESTS:
        end = _ended(*_campaign(db, _follows(row)))
        return RUNNING if end is None else end[0]
    return row.status


def _progress(db: Session, key: str, total: int, paused: bool) -> dict[str, Any]:
    states: dict[str, int] = {str(s): int(n) for s, n in db.execute(
        select(ResearchJob.state, func.count(func.distinct(ResearchJob.id))).join(CampaignJob, CampaignJob.job_id == ResearchJob.id)
        .where(CampaignJob.campaign_key == key).group_by(ResearchJob.state))}  # fmt: skip
    return {"done": states.get("succeeded", 0), "failed": states.get("failed", 0), "total": max(total, sum(states.values())), "paused": paused}


def view(db: Session, row: AssistantTask, now_base: Mapping[str, Any] | None = None, linked: Mapping[str, list[AssistantTask]] | None = None,
         *, measure: bool = False) -> dict[str, Any]:  # fmt: skip
    result, params, executable = row.result or {}, row.params, KINDS[row.kind][1]
    raw = status(db, row)
    state, outcome, reason, progress = _STATE.get(raw, raw), result.get("outcome"), result.get("reason"), None
    if raw == OPEN:
        state = "awaiting_approval" if executable else "proposal"
        if executable and now_base is not None and params.get("base") != now_base:
            state, reason = "blocked", "platform_changed"
    elif raw == QUEUED and reason:
        state = "blocked"
    elif row.kind in TESTS and result.get("campaign"):
        campaign, recorded = _campaign(db, result["campaign"])
        end = _ended(campaign, recorded)
        outcome = end[1] if end is not None else None
        if raw == RUNNING:
            progress = _progress(db, result["campaign"], int((params.get("limits") or {}).get("max_backtests") or 0), campaign == "paused")
            if campaign == "paused":
                state, reason = "blocked", "paused"
    elif row.kind == BRIEF and raw == DONE:
        state = "draft" if db.get(StrategyDraft, result.get("draft_id") or "") is not None else "completed"
    elif raw == DONE and row.kind != REVIEW:
        outcome = "registered" if row.kind == "strategy_registration" else "done"
    note, others = row.kind == RECOMMENDATION, (linked or {}).get(row.id, [])
    return {"id": row.id, "kind": row.kind, "title": row.title, "summary": row.summary, "status": raw, "state": state, "outcome": outcome,
            "reason": reason, "progress": progress, "actions": _actions(row, raw, state), "params": params, "params_sha256": row.params_sha256,
            "created_at": row.created_at, "expires_at": row.expires_at, "conversation_id": row.conversation_id, "decided_at": row.decided_at,
            "result": row.result, "executable": executable, "link": _link(row), "ai_text": list(AI_TEXT.get(row.kind, ())),
            "card": {**(params.get("card") or {}), **(result.get("card") or {}), **({"base": params["base"]} if "base" in params else {})} or None,
            "recommendation": {**{k: v for k, v in params.items() if k != "title"}, "result": _verdict(db, row, others)} if note else None,
            "examined": _examined(db, row, measure) if note else None,
            "review": params if row.kind == REVIEW else None,
            "related": {"recommendation_id": params.get("recommendation_id"), "task_ids": [t.id for t in others]}}  # fmt: skip


_STATE: Final = {DONE: "completed"}
#: written by the model: the page marks these fields
AI_TEXT: Final[dict[str, tuple[str, ...]]] = {
    "register_and_test": ("hypothesis", "note", "evidence.new_information", "evidence.reason"), "backtest": ("note", "evidence.reason"), "strategy_registration": ("hypothesis",),
    "configuration_change": ("title", "proposal"), RECOMMENDATION: ("title", "text"), REVIEW: ("text",), BRIEF: ("hypothesis", "evidence.new_information"),
}  # fmt: skip


def _actions(row: AssistantTask, raw: str, state: str) -> list[str]:
    if raw == OPEN:
        decide = "confirm" if row.kind in CONFIRMED else "approve" if KINDS[row.kind][1] and state != "blocked" else None
        return [*([decide] if decide else []), "reject", "archive" if row.kind in NOTES else "withdraw"]
    if raw in (QUEUED, RUNNING):
        return ["stop"] if row.kind in (*TESTS, BRIEF) else []
    if row.kind == RECOMMENDATION and raw == "accepted":
        return ["record_outcome", "archive"]
    return [] if raw == "archived" else ["archive"]


def _link(row: AssistantTask) -> str | None:
    result, params = row.result or {}, row.params
    key = result.get("campaign") or params.get("campaign")
    if key:
        return f"/research?campaign={key}"
    if row.kind == "paper_candidate":
        return f"/strategies/{params.get('version_id')}"
    if result.get("version_id"):
        return f"/strategies/{result['version_id']}"
    return str(params["page"]) if row.kind == "configuration_change" else "/strategies" if result.get("draft_id") else None


def _examined(db: Session, row: AssistantTask, measure: bool) -> dict[str, Any] | None:
    """What was found and changed for it. A broken register hides this part only."""
    from maq_api.assistant import improvements

    try:
        with db.begin_nested():  # a failed read must not end the caller's transaction
            return improvements.view(db, row.id, measure=measure)
    except Exception:
        log.exception("assistant: the improvement record of %s cannot be read", row.id)
        return None


def _verdict(db: Session, row: AssistantTask, others: list[AssistantTask]) -> dict[str, Any] | None:
    """How a recommendation ended: what the operator recorded, else what its newest conclusive test showed. A development candidate is
    not a proof that the idea works; a cancelled, limited or technically failed test never hides one that ended."""
    if (row.result or {}).get("recorded"):
        return dict((row.result or {})["recorded"])
    open_end: dict[str, Any] | None = None
    for t in others:
        key = _follows(t)
        end = _ended(*_campaign(db, key)) if key else None
        if end is not None:
            found = {"no_candidate": "did_not_work", None: "not_tested"}.get(end[1], "undetermined")
            said = {"outcome": found, "source": "campaign", "campaign": key, "note": end[1] or "cancelled", "at": t.decided_at}
            if end[1] not in (None, "inconclusive", "limit_reached"):
                return said
            open_end = open_end or said
    return open_end


def _linked(db: Session, rows: list[AssistantTask]) -> dict[str, list[AssistantTask]]:
    """The tasks that came out of these recommendations, newest first."""
    ids, out = {r.id for r in rows if r.kind == RECOMMENDATION}, {}  # type: ignore[var-annotated]
    if ids:
        origin = AssistantTask.params["recommendation_id"].as_string()
        for t in db.scalars(select(AssistantTask).where(origin.in_(ids)).order_by(AssistantTask.created_at.desc()).limit(300)):
            out.setdefault(str(t.params["recommendation_id"]), []).append(t)
    return out


def views(db: Session, ctx: Any, rows: list[AssistantTask], *, measure: bool = False) -> list[dict[str, Any]]:
    now_base, linked = base(db, ctx), _linked(db, rows)
    return [view(db, r, now_base, linked, measure=measure) for r in rows]


def listing(db: Session, ctx: Any, group: str = "work", before: datetime | None = None, limit: int = 50) -> dict[str, Any]:
    t = AssistantTask
    found = select(t).where(t.kind.in_(NOTES) if group == "recommendations" else t.kind.not_in(NOTES))
    if before is not None:
        found = found.where(t.created_at < before)
    rows = list(db.scalars(found.order_by(t.created_at.desc()).limit(limit + 1)))
    return {"tasks": views(db, ctx, rows[:limit]), "more": len(rows) > limit}


def counts(db: Session) -> dict[str, int]:
    """``waiting`` = what an approval with password and code can really run."""
    now, t = datetime.now(UTC), AssistantTask
    waiting = {str(k): int(n) for k, n in db.execute(select(t.kind, func.count()).where(t.status == OPEN, t.expires_at > now).group_by(t.kind))}
    writing = db.scalar(select(func.count()).select_from(t).where(t.kind == BRIEF, t.status.in_((QUEUED, RUNNING)), t.expires_at > now))
    return {"open": sum(n for k, n in waiting.items() if k not in NOTES) + running(db) + int(writing or 0),
            "waiting": sum(n for k, n in waiting.items() if KINDS[k][1]), "recommendations": waiting.get(RECOMMENDATION, 0)}  # fmt: skip


def running(db: Session) -> int:
    """Research jobs; a session that writes a draft is not one."""
    return sum(status(db, t) == RUNNING for t in db.scalars(select(AssistantTask).where(AssistantTask.status == RUNNING, AssistantTask.kind.in_(TESTS))))


def get(db: Session, task_id: str) -> AssistantTask:
    row = db.get(AssistantTask, task_id)
    if row is None:
        raise TaskRefused(404, "unknown_task", "no task has this id")
    return row


# --------------------------------------------------------------------------------------------------------------- decisions
def claim(db: Session, row: AssistantTask, new: str, actor: str | None, now: datetime, was: str = OPEN) -> None:
    """Compare-and-set: of two decisions at the same time one wins."""
    done = db.execute(update(AssistantTask).where(AssistantTask.id == row.id, AssistantTask.status == was)
                      .values(status=new, decided_at=now, decided_by=actor).execution_options(synchronize_session=False))  # fmt: skip
    if not isinstance(done, CursorResult) or done.rowcount != 1:
        raise TaskRefused(409, "task_not_open", "the task is already decided")
    db.refresh(row)


def _open(db: Session, task_id: str, given_sha256: str, now: datetime) -> AssistantTask:
    audit.lock_chain(db)
    settle(db)
    row = get(db, task_id)
    if row.status != OPEN:
        raise TaskRefused(409, "task_not_open", "the task is already decided")
    if row.expires_at <= now:
        raise TaskRefused(409, "task_expired", "the task expired: ask the assistant to prepare it again")
    if given_sha256 != row.params_sha256 or params_sha256(row.kind, row.params) != row.params_sha256:
        raise TaskRefused(409, "params_changed", "the parameters are not the ones shown")
    return row


def _permitted(settings: config.AssistantSettings, *permissions: str) -> None:
    for name in permissions:
        if getattr(settings.permissions, name) == config.OFF:
            raise TaskRefused(403, "permission_off", f"'{name}' is switched off in the assistant's settings")


def approve(db: Session, ctx: Any, task_id: str, given_sha256: str, actor: str) -> dict[str, Any]:
    """Only after a fresh password and code. Raises before anything is kept: the caller's transaction is rolled back."""
    now = datetime.now(UTC)
    row = _open(db, task_id, given_sha256, now)
    permission, executable = KINDS[row.kind]
    if not executable:
        raise TaskRefused(409, "not_executable", "this is a proposal: the decision is made on its own page")
    settings, _ = config.stored(db)
    _permitted(settings, permission)
    if row.params.get("base") != base(db, ctx):
        raise TaskRefused(409, "platform_changed", "the release or the settings changed since this was prepared: ask for it again")
    if row.kind in TESTS:
        if running(db) >= settings.max_concurrent_jobs:
            raise TaskRefused(409, "job_limit", "the limit of research jobs at the same time is reached")
        check_test_quota(db, settings, versions_of(row.kind, row.params))
    claim(db, row, RUNNING if row.kind in TESTS else DONE, actor, now)
    try:
        row.result = EXECUTORS[row.kind](db, ctx, row, actor)
    except cv.VersionError as error:
        raise TaskRefused(error.status, error.code, error.message) from None
    _audit(db, row, "assistant.task_approved", actor, result=row.result)
    db.flush()
    return views(db, ctx, [row])[0]


def confirm(db: Session, ctx: Any, task_id: str, given_sha256: str, actor: str | None) -> dict[str, Any]:
    """A brief is queued for its own session, a recommendation is accepted. Neither registers, tests or changes anything."""
    now = datetime.now(UTC)
    row = _open(db, task_id, given_sha256, now)
    if row.kind not in CONFIRMED:
        raise TaskRefused(409, "needs_approval", "this needs an approval with password and code")
    settings, _ = config.stored(db)
    if row.kind == BRIEF:
        _permitted(settings, "drafts", "record")
        check_draft_quota(db, settings)
    claim(db, row, QUEUED if row.kind == BRIEF else "accepted", actor, now)
    _audit(db, row, "assistant.task_confirmed", actor)
    db.flush()
    return views(db, ctx, [row])[0]


def reject(db: Session, ctx: Any, task_id: str, actor: str | None, reason: str | None) -> dict[str, Any]:
    audit.lock_chain(db)
    row = get(db, task_id)
    claim(db, row, "rejected", actor, datetime.now(UTC))
    if reason:
        row.result = {**(row.result or {}), "operator_reason": reason}
    _audit(db, row, "assistant.task_rejected", actor, reason=reason)
    db.flush()
    return views(db, ctx, [row])[0]


def cancel(db: Session, ctx: Any, task_id: str, actor: str, confirmed: bool) -> dict[str, Any]:
    """Only reduces work, so it needs no new password (as the campaign's own cancel). A cancelled campaign cannot be resumed: asked twice."""
    from maq_api.research import campaigns

    audit.lock_chain(db)
    row, now = get(db, task_id), datetime.now(UTC)
    if row.status == OPEN:
        claim(db, row, "cancelled", actor, now)
    elif row.kind == BRIEF and row.status in (QUEUED, RUNNING):
        claim(db, row, "cancelled", actor, now, row.status)
    elif row.kind in TESTS and status(db, row) == RUNNING:
        if not confirmed:
            raise TaskRefused(409, "confirm_needed", "a cancelled campaign cannot be resumed: confirm it")
        try:
            campaigns.act(db, actor, str((row.result or {})["campaign"]), "cancel")
        except cv.VersionError as error:
            raise TaskRefused(error.status, error.code, error.message) from None
        row.status = "cancelled"
    else:
        raise TaskRefused(409, "task_not_open", "nothing is left to cancel")
    _audit(db, row, "assistant.task_cancelled", actor)
    db.flush()
    return views(db, ctx, [row])[0]


def archive(db: Session, ctx: Any, task_id: str, actor: str | None) -> dict[str, Any]:
    """Out of the way, never deleted. What still runs or waits for a password is decided first."""
    audit.lock_chain(db)
    settle(db)
    row = get(db, task_id)
    live = status(db, row) in (QUEUED, RUNNING) or (row.kind not in NOTES and status(db, row) == OPEN)
    if live or row.status == "archived":
        raise TaskRefused(409, "still_open", "decide it first")
    row.result = {**(row.result or {}), "before": row.status}
    row.status = "archived"
    _audit(db, row, "assistant.task_archived", actor)
    db.flush()
    return views(db, ctx, [row])[0]


def record_outcome(db: Session, ctx: Any, task_id: str, actor: str | None, outcome: str, note: str | None) -> dict[str, Any]:
    """The operator's own word on an accepted recommendation (a change of the system has no campaign that could tell)."""
    audit.lock_chain(db)
    row = get(db, task_id)
    if row.kind != RECOMMENDATION or row.status != "accepted":
        raise TaskRefused(409, "not_accepted", "only an accepted recommendation has an outcome")
    said = {"outcome": outcome, "source": "operator", "campaign": None, "note": note, "at": datetime.now(UTC).isoformat()}
    row.result = {**(row.result or {}), "recorded": said}
    _audit(db, row, "assistant.outcome_recorded", actor, outcome=outcome, note=note)
    db.flush()
    return views(db, ctx, [row])[0]


# ------------------------------------------------------------------------------------------------------------------ the work
def _start(db: Session, actor: str, body: Mapping[str, Any]) -> dict[str, Any]:
    from maq_api.research import campaigns

    key = str(campaigns.create(db, actor, body)["key"])
    campaigns.act(db, actor, key, "start")
    return {"campaign": key}


def _backtest(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    return _start(db, actor, row.params)


def _register(db: Session, row: AssistantTask, actor: str) -> tuple[str, bool]:
    from maq_api.factory import registry

    draft = db.get(StrategyDraft, row.params["draft_id"])
    if draft is None or draft.spec_sha256 != row.params["spec_sha256"]:
        raise TaskRefused(409, "draft_changed", "the draft is gone or changed")
    try:  # "generated": the EA and the laboratory treat it as a machine-made version, never as a template
        version, created = registry.register_spec(db, dict(draft.spec), "generated:assistant:0", actor)
    except registry.RegistryError as error:
        raise TaskRefused(409, "registration_refused", str(error)[:300]) from None
    if version.id != row.params["spec_sha256"]:
        raise TaskRefused(409, "draft_changed", "the registered rules are not the ones shown")
    return version.id, created


def _registration(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    return {"version_id": _register(db, row, actor)[0]}


def _register_and_test(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    """One transaction: the version, its hypothesis (recorded before any evidence exists) and the started campaign, or nothing."""
    from maq_api.assistant.drafting import same_rules
    from maq_api.factory.spec import load
    from maq_api.services import research_hypotheses as hypotheses

    draft = db.get(StrategyDraft, row.params["draft_id"])  # another draft with the same rules may have been approved since this one was prepared
    twin = same_rules(db, load(draft.spec)) if draft is not None else None
    version, created = _register(db, row, actor) if twin is None else (twin, False)
    if not created:  # it may have been tested: a hypothesis written now would stand after its evidence
        raise TaskRefused(409, "already_registered", "these rules are registered already: propose a backtest of the version instead")
    made = hypotheses.create(db, actor, {**row.params["hypothesis"], "applies_to": [version]})
    hypotheses.change_status(db, actor, made["key"], status="under_test", reason="its registered test starts", evidence_refs=[],
                             base_version=made["version"])  # fmt: skip
    return {**_start(db, actor, row.params), "version_id": version, "hypothesis": made["key"]}


def _campaign_action(db: Session, ctx: Any, row: AssistantTask, actor: str) -> dict[str, Any]:
    from maq_api.assistant.drafting import index_of
    from maq_api.research import campaigns

    key, action = row.params["campaign"], row.params.get("action", "cancel")
    if action == "recovery":
        made = str(campaigns.create_recovery(db, actor, key, index_of(ctx))["key"])
        campaigns.act(db, actor, made, "start")
        return {"campaign": made, "of": key}
    _, content = campaigns.latest(db, key)
    if action == "resume" and may_spend(content):
        raise TaskRefused(409, "paid_campaign", "this campaign can use the paid API: resume it on its own page")
    campaigns.act(db, actor, key, action)
    return {"campaign": key}


def may_spend(content: Mapping[str, Any]) -> bool:
    return bool(content.get("generation")) and float((content.get("limits") or {}).get("max_ai_usd") or 0) > 0


EXECUTORS: Final = {"backtest": _backtest, "strategy_registration": _registration, "register_and_test": _register_and_test,
                    "campaign_action": _campaign_action, "job_cancel": _campaign_action}  # fmt: skip
