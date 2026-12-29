"""Recommendations and the review of a session: what the assistant thinks should be improved, as records the operator decides.

They are ``assistant_tasks`` like everything else the assistant prepares. The server checks what it can: every named source exists (a tool
really answered in this chat, a study is in the register, a campaign or version is recorded), an idea that a study already closed needs
a stated difference, and the same advice is not stored twice. A recommendation changes nothing and permits nothing. How it ended is read
from its test or recorded by the operator, and the assistant reads these ends before it proposes again.
"""

from __future__ import annotations

import difflib
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.assistant import drafting, reads, tasks
from maq_api.db.models import AssistantMessage, AssistantTask, ConfigVersion, FactoryStrategyVersion

if TYPE_CHECKING:
    from maq_api.assistant.tools import Call

CLOSED: Final = frozenset({"NO_GO", "REJECTED", "FAIL"})
ALIKE: Final = 0.86
REMEMBERED: Final = timedelta(days=180)
Text = Field(min_length=10, max_length=1200)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Args):
    kind: Literal["tool", "knowledge", "campaign", "strategy", "task"]
    ref: str = Field(min_length=2, max_length=80, description="Tool name, study id, rc-NNNN, version id or task id")


class Cause(_Args):
    text: str = Field(min_length=5, max_length=800)
    certainty: Literal["confirmed", "suspected", "unknown"]


class RecommendationArgs(_Args):
    title: str = Field(min_length=8, max_length=140)
    category: Literal["system", "trading", "strategy", "research"]
    priority: Literal["high", "medium", "low"]
    problem: str = Text
    evidence: str = Field(min_length=10, max_length=2000, description="What was read, with the sample size. Say so when it is not enough.")
    sources: list[Source] = Field(max_length=8, description="Only what you read in this chat; the server checks each one")
    cause: Cause
    improvement: str = Text
    expected_effect: str = Field(min_length=10, max_length=800, description="An expectation, never a proven result")
    uncertainty: Literal["low", "medium", "high", "insufficient_evidence"]
    technical_risk: str = Field(min_length=3, max_length=600)
    effort: Literal["small", "medium", "large"]
    cost: str = Field(min_length=2, max_length=400)
    test_method: str = Text
    operator_action: str = Field(min_length=5, max_length=600)
    mechanism: drafting.Mechanism | None = Field(default=None, description="Needed for the category strategy")
    timeframe: Literal["M1", "M5", "M15", "H1"] | None = None
    difference: str | None = Field(default=None, min_length=40, max_length=800,
                                   description="What is structurally different from an idea that was already tested and failed")  # fmt: skip

    @model_validator(mode="after")
    def _honest(self) -> RecommendationArgs:
        weak = self.uncertainty == "insufficient_evidence"
        if not self.sources and not weak:
            raise ValueError("name at least one source, or say insufficient_evidence")
        if weak and self.cause.certainty == "confirmed":
            raise ValueError("a cause is not confirmed on insufficient evidence")
        if weak and self.priority == "high" and self.category in ("strategy", "trading"):
            raise ValueError("insufficient evidence about trading is not a high priority: propose how to get the evidence instead")
        if self.category == "strategy" and self.mechanism is None:
            raise ValueError("a strategy recommendation names its mechanism")
        return self


def _source(db: Session, call: Call, source: Source) -> dict[str, Any]:
    from maq_api.assistant.tools import BY_NAME, ToolRefused
    from maq_api.research import campaigns, knowledge

    ref, title, status_ = source.ref, None, None
    if source.kind == "tool":
        if ref in BY_NAME and ref in {*call.used, *_used_before(db, call.conversation_id)}:
            title = BY_NAME[ref].title
    elif source.kind == "knowledge":
        try:
            record = next((r for r in knowledge.load() if r.id == ref), None)
        except knowledge.KnowledgeError as error:
            raise ToolRefused("studies_unreadable", str(error)[:200]) from None
        if record is not None:
            title, status_ = record.title, record.status
    elif source.kind == "campaign":
        row = db.scalar(select(ConfigVersion.content["name"].as_string()).where(ConfigVersion.kind == campaigns.KIND, ConfigVersion.doc_key == ref)
                        .order_by(ConfigVersion.version.desc()).limit(1))  # fmt: skip
        title = row
    elif source.kind == "strategy":
        version = db.get(FactoryStrategyVersion, ref)
        title = None if version is None else f"{version.strategy_id} {version.version_label}"
    else:
        task = db.get(AssistantTask, ref)
        title = None if task is None else task.title
    if title is None:
        raise ToolRefused("unknown_source", f"{source.kind} {ref}: this chat did not read it, or it does not exist")
    return {"kind": source.kind, "ref": ref, "title": title, **({"status": status_} if status_ else {})}


def _used_before(db: Session, conversation_id: str | None) -> set[str]:
    details = db.scalars(select(AssistantMessage.details).where(AssistantMessage.conversation_id == conversation_id,
                                                                AssistantMessage.role == "assistant"))  # fmt: skip
    return {str(name) for d in details if d for name in d.get("tools") or []}


def _alike(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, " ".join(a.lower().split()), " ".join(b.lower().split())).ratio() >= ALIKE


def propose(call: Call, args: RecommendationArgs) -> Any:
    from maq_api.assistant.tools import ToolRefused

    related: list[dict[str, Any]] = []
    if args.mechanism is not None:
        related = drafting.related([args.mechanism], "XAUUSD", args.timeframe)[:12]
    with call.ctx.database.session() as db:
        sources = [_source(db, call, s) for s in args.sources]
        rows = list(db.scalars(select(AssistantTask).where(AssistantTask.kind == tasks.RECOMMENDATION,
                                                           AssistantTask.created_at > datetime.now(UTC) - REMEMBERED)))  # fmt: skip
        views = tasks.views(db, call.ctx, rows)
        for v in views:
            said = v["recommendation"]
            if said["category"] == args.category and (_alike(v["title"], args.title) or _alike(said["improvement"], args.improvement)):
                raise ToolRefused("already_recommended", f"the same recommendation exists ({v['id']}, {v['state']}"
                                                         f"{', ' + said['result']['outcome'] if said['result'] else ''}): build on it instead")  # fmt: skip
        failed = [r["id"] for r in related if r["status"] in CLOSED and r["same_instrument"] is not False]
        failed += [v["id"] for v in views if args.mechanism and v["recommendation"].get("mechanism") == args.mechanism
                   and (v["recommendation"]["result"] or {}).get("outcome") == "did_not_work"]  # fmt: skip
        if failed and args.difference is None:  # whatever category it is put into
            raise ToolRefused("tested_and_failed", f"this idea was tested and closed ({', '.join(failed[:5])}): read them and state in "
                                                   "'difference' what is structurally new, or do not recommend it")  # fmt: skip
        params = {**args.model_dump(exclude={"title"}), "sources": sources, "related_studies": related}
        return tasks.prepare(db, call, tasks.RECOMMENDATION, args.title, args.improvement[:300], params)


class ListArgs(_Args):
    state: Literal["open", "accepted", "ended", "all"] = "all"


def _examined(found: dict[str, Any] | None) -> dict[str, Any] | None:
    keys = ("stage", "verdict", "findings", "changes", "not_done", "waits_for_operator", "commits", "tests", "issue", "release", "installed_since",
            "measurement", "measured")  # fmt: skip
    return None if found is None else {k: found[k] for k in keys if found.get(k)}


def earlier(call: Call, args: ListArgs) -> Any:
    """What was recommended before and how it ended: read before a new one is written."""
    with call.ctx.database.session() as db:
        rows = list(db.scalars(select(AssistantTask).where(AssistantTask.kind == tasks.RECOMMENDATION)
                               .order_by(AssistantTask.created_at.desc()).limit(80)))  # fmt: skip
        views = tasks.views(db, call.ctx, rows, measure=True)
    out = []
    for v in views:
        said = v["recommendation"]
        group = {"proposal": "open", "accepted": "ended" if said["result"] else "accepted"}.get(v["state"], "ended")
        if args.state in ("all", group):
            out.append({"id": v["id"], "title": v["title"], "category": said["category"], "priority": said["priority"], "state": v["state"],
                        "mechanism": said.get("mechanism"), "created_at": v["created_at"], "outcome": (said["result"] or {}).get("outcome"),
                        "outcome_note": (said["result"] or {}).get("note"), "operator_reason": (v["result"] or {}).get("operator_reason"),
                        "tasks": v["related"]["task_ids"], "examined": _examined(v["examined"])})  # fmt: skip
    ends = [r["outcome"] for r in out if r["outcome"]]
    return reads.fit({"recommendations": out, "outcomes": {o: ends.count(o) for o in tasks.OUTCOMES},
            "note": "examined: what the audit found, what was changed and what was recorded since. Written code is no success, and measured only "
                    "means that enough cases exist: outcome is what the operator recorded or a test showed."}, ("recommendations",))  # fmt: skip


# ------------------------------------------------------------------------------------------------------- review of a session
class Fact(_Args):
    text: str = Field(min_length=5, max_length=600)
    source: str = Field(min_length=2, max_length=80, description="The tool that said it")


class Hypothesis(_Args):
    text: str = Field(min_length=5, max_length=600)
    basis: str = Field(min_length=5, max_length=400)


class Insufficient(_Args):
    text: str = Field(min_length=5, max_length=400)
    n: int | None = Field(default=None, ge=0)


class Improvement(_Args):
    priority: Literal["high", "medium", "low"]
    text: str = Field(min_length=5, max_length=600)
    recommendation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class ReviewArgs(_Args):
    session: date
    facts: list[Fact] = Field(max_length=20)
    hypotheses: list[Hypothesis] = Field(max_length=10)
    defects: list[Fact] = Field(max_length=10)
    insufficient: list[Insufficient] = Field(max_length=15)
    learned: list[str] = Field(max_length=8)
    improvements: list[Improvement] = Field(max_length=10, description="Most important first; empty when the evidence supports none")
    next_step: str | None = Field(default=None, max_length=600)


def store_review(call: Call, args: ReviewArgs) -> Any:
    """A finished record, no task to run. Facts and defects name a tool this chat really used."""
    from maq_api.assistant.tools import ToolRefused
    from maq_api.security import audit

    with call.ctx.database.session() as db:
        used = {*call.used, *_used_before(db, call.conversation_id)}
        unknown = next((f.source for f in (*args.facts, *args.defects) if f.source not in used), None)
        if unknown is not None:
            raise ToolRefused("unknown_source", f"{unknown}: a fact names a tool that answered in this chat")
        for i in args.improvements:
            drafting._origin(db, i.recommendation_id)
        audit.lock_chain(db)
        call.still_wanted()
        row = tasks.add(db, call, tasks.REVIEW, f"Session review {args.session.isoformat()}", "What the session showed. It changes nothing.",
                        args.model_dump(mode="json"), tasks.DONE, datetime.now(UTC) + tasks.RECOMMENDATION_LIFETIME)  # fmt: skip
        return {"task_id": row.id, "stored": True}
