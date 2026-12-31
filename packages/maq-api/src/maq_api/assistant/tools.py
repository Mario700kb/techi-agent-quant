"""The assistant's typed tools: the only way it reaches the platform (MCP: ``assistant.mcp``).

* A tool calls a handler or service that exists; none has a query, path, address or command as an argument.
* Every answer is an allow-list projection (``pick``): a new field of the platform is never sent by accident. No price level, login,
  address or file name is on a list.
* No tool places, changes or closes an order, starts or stops an engine, or changes a limit, a setting or a permission. What needs a
  decision becomes a task (``assistant.tasks``) that only the operator decides.
* The kind of chat separates two worlds. ``general``, the one chat of the operator, reads results of the running engines and writes no rule
  of a strategy. ``research`` works on development evidence only: its inputs and outputs pass ``research.firewall`` as generator-facing, so a
  result of the protected period can never shape a strategy. What the chat hands over is a brief of closed choices (``assistant.drafting``).
* Every answer passes the licence rule for COMEX data.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Event
from typing import Annotated, Any, Final, Literal

from fastapi import HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.assistant import config, drafting, reads, recommend, tasks
from maq_api.db.models import FactoryStrategyVersion, StrategyDraft
from maq_api.research import firewall
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

MAX_ANSWER_BYTES: Final = 48_000
GENERAL, RESEARCH = "general", "research"
BOTH: Final = (GENERAL, RESEARCH)
VERSION_ID: Final = r"^[0-9a-f]{64}$"
CAMPAIGN: Final = r"^rc-[0-9]{4,6}$"
#: a price written inside a text ("the swing at 4123.5"): no list of fields can know it, so every text is searched
LEVEL: Final = re.compile(r"(?<![\d.])\d{1,3},?\d{3}\.\d+\b")


class ToolRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Call:
    ctx: Any
    kind: str
    conversation_id: str | None
    actor: str | None
    cancelled: Event | None = None
    #: set in a session that writes the draft of a confirmed brief: its closed values, and fewer tools
    brief: Mapping[str, Any] | None = None
    #: the tools that answered in this answer: a recommendation can only name these and those of earlier answers of the chat
    used: set[str] = field(default_factory=set)

    def still_wanted(self) -> None:
        """Asked again right before something is stored: the operator may have pressed Stop meanwhile."""
        if self.cancelled is not None and self.cancelled.is_set():
            raise ToolRefused("cancelled", "the answer was stopped")


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    run: Callable[[Call, Any], Any]
    level: Literal["read", "research", "operator"] = "read"
    permission: Literal["system", "trading", "record", "drafts", "recommendations", "research", "paper"] = "system"
    kinds: tuple[str, ...] = (GENERAL,)
    args: type[BaseModel] = NoArgs

    @property
    def scope(self) -> str:
        return "development" if RESEARCH in self.kinds else "operational"

    def view(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description, "level": self.level,
                "scope": self.scope, "permission": self.permission, "module": self.permission}  # fmt: skip


def pick(value: Any, shape: Any) -> Any:
    """``value`` reduced to ``shape``: ``True`` = a scalar or a flat container of scalars, a dict = these keys, ``[shape]`` = each item."""
    if shape is True:
        if isinstance(value, Mapping):
            return {str(k): v for k, v in value.items() if not isinstance(v, Mapping | list)}
        if isinstance(value, list):
            return [v for v in value if not isinstance(v, Mapping | list)]
        return value
    if isinstance(shape, list):
        return [pick(v, shape[0]) for v in value] if isinstance(value, list) else None
    if not isinstance(value, Mapping):
        return None
    return {k: pick(value[k], s) for k, s in shape.items() if k in value}


# ------------------------------------------------------------------------------------------------ general: the running platform
def _system(call: Call, _: Any) -> Any:
    from maq_api.routes.control_state import control_state
    from maq_api.routes.system import health

    with call.ctx.database.session() as db:
        found = jsonable_encoder(health(call.ctx, db))
    state = jsonable_encoder(control_state(Response(), call.ctx))
    return {
        "health": pick(found, {"status": True, "version": True, "uptime_seconds": True, "restart_required": True, "schema_revision": True,
                               "schema_head": True, "last_successful_analysis_at": True, "execution": {"label": True, "broker_writes_locked": True},
                               "components": [{"name": True, "state": True}], "providers": [{"agent_id": True, "enabled": True, "configured": True}]}),
        "control": pick(state, {"release": True, "kill_switch_engaged": True, "paid_execution_enabled": True, "ea_bridge_status": True,
                                "scheduler": {"mode": True, "status": True, "master_switch": True, "dry_run": True, "last_actual_run_at": True}}),
    }  # fmt: skip


def _scheduler(call: Call, _: Any) -> Any:
    from maq_api.scheduling import settings as modes
    from maq_api.services import analysis_schedule

    with call.ctx.database.session() as db:
        stored, cfg, state = analysis_schedule.load(db), modes.load(db), modes.state(db)
    return {"schedule": pick(jsonable_encoder(stored), {"enabled": True, "interval_minutes": True, "max_runs_per_day": True, "agents": True}),
            "mode": pick(jsonable_encoder(cfg), {"mode": True, "dry_run": True, "max_cycles_per_hour": True, "cooldown_minutes": True}),
            "last_decision": pick(jsonable_encoder(state), {"last_decision": True}).get("last_decision")}  # fmt: skip


def _intraday(call: Call, _: Any) -> Any:
    from maq_api.fusion2 import overview

    with call.ctx.database.session() as db:
        body = jsonable_encoder(overview.view(call.ctx, db, None))
    return pick(body, {"instrument": True, "kill_switch": True,
                       "budget": {"mode": True, "used_today": True, "left_today": True, "max_per_day": True, "started_last_hour": True},
                       "funnel": {"all": True, "population": True, "since": True},
                       "latest": {"completed_at": True, "status": True, "timeframe": True, "risk_outcome": True,
                                  "fusion": {"action": True, "agreement": True, "regime": True, "regime_ok": True, "counts": True},
                                  "outcome": {"stage": True, "code": True}, "paper_execution": {"status": True, "code": True},
                                  "providers": [{"agent": True, "action": True, "status": True}]}})  # fmt: skip


TRADE: Final = {"instrument": True, "side": True, "status": True, "opened_at": True, "closed_at": True, "close_reason": True, "profit": True,
                "risk_money": True, "confidence": True}  # fmt: skip


def _paper(call: Call, _: Any) -> Any:
    from maq_api.services import signal_paper

    with call.ctx.database.session() as db:
        body = jsonable_encoder(signal_paper.view(db, call.ctx.monitor))
    return pick(body, {"notice": True, "initial_balance": True, "balance": True, "realized_pnl": True, "closed_trades": True, "win_rate": True,
                       "by_reason": True, "open": [TRADE], "recent_closed": [TRADE],
                       "risk": {"day": True, "pnl_today": True, "trades_today": True, "open_positions": True, "open_risk_fraction": True,
                                "drawdown": True}})  # fmt: skip


def _refusals(call: Call, _: Any) -> Any:
    from maq_api.scheduling import hold_analytics

    with call.ctx.database.session() as db:
        body = jsonable_encoder(hold_analytics.compute(db, days=7, instrument=None))
    return pick(body, {"window": True, "fused": {"total": True, "decided": True, "hold": True, "hold_pct": True, "by_reason": True},
                       "hold_themes": {"hold_outputs": True, "themes": True}, "risk": True, "paper": True, "timing": True})  # fmt: skip


def _risk(call: Call, _: Any) -> Any:
    from maq_api.routes.trading import get_risk

    with call.ctx.database.session() as db:
        body = jsonable_encoder(get_risk(call.ctx, db))
    return pick(body, {"enforcement_enabled": True, "config_error": True, "decisions_today": True, "hard_limits": True,
                       "limits": {"trade_level": True, "daily_level": True, "account_level": True},
                       "kill_switch": {"engaged": True, "engaged_at": True, "mode": True, "reason": True},
                       "exposure": {"open_positions": True, "max_concurrent_positions": True}, "rejection_reasons": True,
                       "execution": {"label": True, "broker_writes_locked": True}})  # fmt: skip


def _market(call: Call, _: Any) -> Any:
    from maq_api.services import market_context

    now = datetime.now(UTC)
    return {"as_of": now.isoformat(), "sessions": market_context.sessions(now), "events": market_context.events(now),
            "note": "sessions and official releases only: no price and no forecast"}  # fmt: skip


def _heavy(run: Callable[[Call, Any], Any]) -> Callable[[Call, Any], Any]:
    """A read that costs the api seconds takes one of the display's heavy slots, beside the engines never more than those."""

    def turn(call: Call, args: Any) -> Any:
        from maq_api.research.ledger_cache import DisplayBusy, heavy_turn

        try:
            with heavy_turn():
                return run(call, args)
        except DisplayBusy:
            raise ToolRefused("busy", "the platform is computing: try again in a minute") from None

    return turn


def _agents(call: Call, _: Any) -> Any:
    from maq_api.services import decision_stats

    with call.ctx.database.session() as db:
        body = jsonable_encoder(decision_stats.statistics(db, datetime.now(UTC)))
    subject = {"subject": True, "asked": True, "answers": True, "failed": True, "left_out": True, "buy": True, "sell": True, "hold": True,
               "availability_rate": True, "validity_rate": True, "avg_confidence": True, "sessions": True, "cost_usd": True}  # fmt: skip
    periods = body.get("periods") or {}
    return {"runs": body.get("runs"), "periods": {k: pick(v, {"from": True, "subjects": [subject]}) for k, v in periods.items()},
            "note": "a result of a PAPER trade belongs to the fused decision, never to one agent"}  # fmt: skip


class CampaignArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign: str = Field(pattern=CAMPAIGN, description="Research campaign, for example rc-0042")


def _campaigns(call: Call, _: Any) -> Any:
    from maq_api.research import campaigns

    with call.ctx.database.session() as db:
        rows = jsonable_encoder(campaigns.listing(db))
    shape = {"key": True, "name": True, "mode": True, "status": True, "strategies": True, "outcome": True, "evaluation": True,
             "qualification_stage": True, "created_at": True}  # fmt: skip
    return {"campaigns": pick(rows[:40], [shape]), "total": len(rows)}


def _campaign(call: Call, args: CampaignArgs) -> Any:
    """Through the page's own route: its display cache, its heavy slots and its short wait. Never computed beside them."""
    from maq_api.research.ledger_cache import DisplayBusy
    from maq_api.routes.research import campaign_detail

    try:
        with call.ctx.database.session() as db:
            body = jsonable_encoder(campaign_detail(args.campaign, db, call.ctx, Response()))
    except DisplayBusy:
        raise ToolRefused("busy", "the research record is being computed: try again in a minute") from None
    out = pick(body, {"key": True, "name": True, "mode": True, "status": True, "strategies": True, "limits": True,
                      "progress": {"planned": True, "by_state": True, "problems": True, "unavailable": True}, "verdicts": True,
                      "outcome_view": True, "next_action": True, "recoverable": True, "recovered_by": True, "continued_by": True,
                      "budget": {"max_ai_usd": True, "spent_usd": True, "unconfirmed_usd": True, "remaining_usd": True, "applicable": True},
                      "generation_summary": True, "stop": {"reason": True, "detail": True}})  # fmt: skip
    out["link"] = f"/research?campaign={args.campaign}"
    out["names"] = body.get("names")
    out["stages"] = {v: {name: {"status": stage.get("status"), "reasons": pick(stage.get("reasons"), True)}
                         for name, stage in (e.get("stages") or {}).items() if isinstance(stage, Mapping)}
                     for v, e in (body.get("evaluations") or {}).items()}  # fmt: skip
    return out


# ------------------------------------------------------------------------------------------- research: development evidence only
def _strategies(call: Call, _: Any) -> Any:
    with call.ctx.database.session() as db:
        rows = db.scalars(select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at.desc()).limit(150))
        found = [{"version_id": r.id, "strategy_id": r.strategy_id, "version": r.version_label, "instrument": r.instrument,
                  "timeframe": r.timeframe, "type": r.spec.get("type")} for r in rows]  # fmt: skip
        drafts = [{"draft_id": d.id, "strategy_id": d.strategy_id, "version": d.version_label, "would_be_version_id": d.spec_sha256}
                  for d in db.scalars(select(StrategyDraft).order_by(StrategyDraft.created_at.desc()).limit(30))]  # fmt: skip
        total = db.scalar(select(func.count()).select_from(FactoryStrategyVersion)) or 0
    return {"registered": found, "total_registered": int(total), "drafts": drafts}


class StrategyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(pattern=VERSION_ID, description="The id of a registered version")


class DraftArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str = Field(pattern=r"^[0-9a-f]{32}$")


def _strategy(call: Call, args: StrategyArgs) -> Any:
    from maq_api.research import campaigns

    with call.ctx.database.session() as db:
        spec = campaigns._spec_of(db, args.version_id)
    if spec is None:
        raise ToolRefused("unknown_strategy", "no registered version has this id")
    return {"version_id": args.version_id, "specification": campaigns.executable_spec(spec)}


def _datasets(call: Call, _: Any) -> Any:
    """Which datasets a new test uses, and what each can run. Names of periods stay out: the server chooses the data."""
    from maq_api.research import campaigns, resolution

    index = drafting.index_of(call.ctx)
    defaults = campaigns.resolved_defaults(index)
    out = {}
    for stage, sha in (("development", defaults["development"]["dataset"]), ("robustness", defaults["robustness"]["dataset"])):
        row = (index.get("datasets") or {}).get(sha) if sha else None
        out[stage] = None if row is None else {"dataset": sha, **resolution.view(str(row.get("source_kind") or "mt5_export"), row.get("timeframe"))}
    return {"stages": out, "cost_profile": defaults["development"]["cost_profile"], "scenarios":
            [defaults["development"]["gating_scenario"], *defaults["development"]["stress_scenarios"]],
            "backtests_per_strategy": defaults["limits"]["backtests_per_version"], "inputs_complete": not defaults["problems"]}  # fmt: skip


def _lessons(call: Call, args: StrategyArgs) -> Any:
    from maq_api.research import campaigns

    with call.ctx.database.session() as db:
        block = campaigns.history_block(db, "assistant", args.version_id, diversity=True)
    return block or {"lessons": [], "tested_mechanisms": [], "note": "no eligible lesson for this instrument and timeframe"}


class NewDraft(BaseModel):
    """Only the rules of the idea. Risk, costs, execution, filters and conventions come from the template and cannot be given."""

    model_config = ConfigDict(extra="forbid")
    template_version_id: str = Field(pattern=VERSION_ID, description="A registered version whose frozen sections are copied")
    strategy_id: str = Field(pattern=r"^SF-[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=48, description="A new name, for example SF-XAU-M5-AI-001")
    hypothesis: str = Field(min_length=40, max_length=1200, description="The economic reason, and what would prove it wrong")
    indicators: dict[str, dict[str, Any]] = Field(min_length=1, max_length=30)
    entries: list[dict[str, Any]] = Field(min_length=1, max_length=2)
    exits: dict[str, Any]


def _new_draft(call: Call, args: NewDraft) -> Any:
    from maq_api.factory import mechanisms
    from maq_api.factory.spec import load
    from maq_api.research import campaigns
    from maq_api.security import audit

    with call.ctx.database.session() as db:
        template = campaigns._spec_of(db, args.template_version_id)
        if template is None:
            raise ToolRefused("unknown_strategy", "no registered version has the template's id")
        data = {**template, "strategy_id": args.strategy_id, "version": "0.1", "status": "RESEARCH", "type": "assistant_draft",
                "description": args.hypothesis, "indicators": args.indicators, "entries": args.entries, "exits": args.exits}  # fmt: skip
        try:
            spec = load(data)
        except ValueError as error:
            raise ToolRefused("invalid_strategy", str(error)[:600]) from None
        body, sha = spec.model_dump(mode="json"), spec.version_id()
        wrong = drafting.brief_problem(call.brief, body, args.template_version_id) if call.brief is not None else None
        if wrong is not None:
            raise ToolRefused(*wrong)
        same = drafting.same_rules(db, spec)
        if same is not None:
            raise ToolRefused("same_rules", f"these rules are already registered as {same}: a copy is not a new idea")
        note = drafting.note_of(call.conversation_id)
        audit.lock_chain(db)  # after the long read: two calls cannot both count the same drafts or take the same name
        call.still_wanted()
        if call.brief is not None and db.scalar(select(StrategyDraft.id).where(StrategyDraft.note == note).limit(1)) is not None:
            raise ToolRefused("one_draft", "this session has stored its draft: check it and finish")
        left = tasks.quotas(db, config.stored(db)[0])["drafts"]
        if left["used"] >= left["limit"]:
            raise ToolRefused("draft_quota", f"the limit of {left['limit']} drafts in 24 hours is reached")
        taken = db.scalar(select(FactoryStrategyVersion.id).where(FactoryStrategyVersion.strategy_id == spec.strategy_id).limit(1)) \
            or db.scalar(select(StrategyDraft.id).where(StrategyDraft.strategy_id == spec.strategy_id).limit(1))  # fmt: skip
        if taken is not None:
            raise ToolRefused("name_taken", "a strategy or draft already has this name")
        row = StrategyDraft(strategy_id=spec.strategy_id, version_label=spec.version, spec=body, spec_sha256=sha,
                            source_version_id=args.template_version_id, note=note, created_by=call.actor)  # fmt: skip
        db.add(row)
        db.flush()
        audit.append(db, action="assistant.draft_created", target_type=tasks.TARGET, target_id=row.id, actor=call.actor,
                     summary=f"strategy draft {spec.strategy_id} prepared by the assistant", details={"spec_sha256": sha})  # fmt: skip
        return {"draft_id": row.id, "would_be_version_id": sha, "mechanism": mechanisms.classify(body, mechanisms.LATEST)["key"],
                "next": "check_strategy_feasibility"}  # fmt: skip


def _draft(db: Session, draft_id: str) -> StrategyDraft:
    row = db.get(StrategyDraft, draft_id)
    if row is None:
        raise ToolRefused("unknown_draft", "no draft has this id")
    return row


def _feasibility(call: Call, args: DraftArgs) -> Any:
    """Technical feasibility only: can the planned datasets run it. It says nothing about profit."""
    from maq_api.factory.spec import load
    from maq_api.research import campaigns, resolution

    index = drafting.index_of(call.ctx)
    with call.ctx.database.session() as db:
        spec = load(dict(_draft(db, args.draft_id).spec))
    defaults, stages = campaigns.resolved_defaults(index), {}
    for stage in ("development", "robustness"):
        sha = defaults[stage]["dataset"]
        row = (index.get("datasets") or {}).get(sha) if sha else None
        if row is None:
            stages[stage] = {"can_run": False, "reason": "no registered dataset"}
            continue
        kind = str(row.get("source_kind") or "mt5_export")
        missing = resolution.compatibility(kind, spec)
        fits = spec.timeframe in resolution.supported_timeframes(kind, row.get("timeframe"))
        stages[stage] = {"can_run": fits and missing is None,
                         "reason": missing["detail"] if missing else None if fits else "the timeframe cannot be built from this dataset"}  # fmt: skip
    unresolved = [c.id for c in spec.conventions if getattr(c, "status", None) == "unresolved"]
    return {"stages": stages, "unresolved_conventions": unresolved, "inputs_complete": not defaults["problems"],
            "possible": not unresolved and not defaults["problems"] and all(s["can_run"] for s in stages.values()),
            "note": "technical feasibility only, not a judgement of the idea"}  # fmt: skip


class BacktestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=60)
    version_ids: list[str] = Field(min_length=1, max_length=4)
    reason: str = Field(min_length=20, max_length=500, description="Why this test is worth a counted trial")


def _propose_backtest(call: Call, args: BacktestArgs) -> Any:
    from maq_api.factory import mechanisms
    from maq_api.services import campaign_wizard

    versions = list(dict.fromkeys(args.version_ids))
    index, defaults = drafting.inputs(call.ctx)
    body = drafting.test_body(args.name, versions, args.reason, defaults)
    runs = body["limits"]["max_backtests"]
    with call.ctx.database.session() as db:
        try:
            tasks.check_test_quota(db, config.stored(db)[0], len(versions))
            drafting.accepted(campaign_wizard.validate(db, call.actor or "operator", body, suggest=False, index=index))
        except tasks.TaskRefused as error:
            raise ToolRefused(error.code, error.message) from None
        finally:
            db.rollback()
    counted = drafting.trials(call, len(versions), runs)
    with call.ctx.database.session() as db:
        rows = [r for v in versions if (r := db.get(FactoryStrategyVersion, v)) is not None]
        names = ", ".join(f"{r.strategy_id} {r.version_label}" for r in rows)  # the server's names, not the model's
        card = {**(drafting.spec_card(rows[0].spec, None) if len(rows) == 1 else {}), "plan": drafting.plan(body, defaults), "trials": counted}
        first = [drafting.first_of(r.spec) for r in rows]  # OD-62: the closed family is named on every way to a counted test
        card["evidence"] = {**next((x for x in first if "closed_family" in x), first[0]), "reason": args.reason}
        ideas = sorted({c for r in rows for c in mechanisms.classify(r.spec, mechanisms.LATEST)["core"]})
        card["diversity"] = drafting.studies(ideas, rows[0].instrument, rows[0].timeframe)
        return tasks.prepare(db, call, "backtest", f"Backtest: {names}",
                             f"{runs} backtests of {names}. Each of the {len(versions)} version(s) is a counted trial. No AI cost.",
                             {**body, "card": card})  # fmt: skip


# ----------------------------------------------------------------------------------------------- prepared for the operator only
class ActionArgs(CampaignArgs):
    action: Literal["pause", "resume", "cancel", "recovery"] = Field(
        description="recovery = run again only what failed technically; cancel cannot be undone")  # fmt: skip


def _campaign_action(call: Call, args: ActionArgs) -> Any:
    from maq_api.research import campaigns

    words = {"pause": "Queued tests wait until it is resumed.", "resume": "Queued tests go on.",
             "cancel": "Withdraws the queued tests. A cancelled campaign cannot be resumed.",
             "recovery": "A linked campaign runs only the jobs again that failed technically. No AI cost."}  # fmt: skip
    with call.ctx.database.session() as db:
        _, content = campaigns.latest(db, args.campaign)
        if args.action == "recovery":
            campaigns.recovery_body(db, args.campaign, drafting.index_of(call.ctx))  # refuses when nothing can be recovered
        elif content["status"] not in campaigns.ACTIONS[args.action][0]:
            raise ToolRefused("not_possible", f"{args.action} is not possible while the campaign is {content['status']}")
        elif args.action == "resume" and tasks.may_spend(content):
            raise ToolRefused("paid_campaign", "this campaign can use the paid API: the operator resumes it on its own page")
        return tasks.prepare(db, call, "campaign_action", f"{args.action.capitalize()} {args.campaign}", words[args.action],
                             {"campaign": args.campaign, "action": args.action,
                              "card": {"action": {"campaign": args.campaign, "action": args.action, "name": content["name"]}}})  # fmt: skip


def _paper_candidate(call: Call, args: StrategyArgs) -> Any:
    from maq_api.factory import promotion

    with call.ctx.database.session() as db:
        row = db.get(FactoryStrategyVersion, args.version_id)
        if row is None:
            raise ToolRefused("unknown_strategy", "no registered version has this id")
        chain = jsonable_encoder(promotion.chain(db, args.version_id))
        steps = pick(chain.get("steps"), [{"key": True, "status": True, "detail": True}])
        if not steps or steps[0]["status"] != "met":
            raise ToolRefused("not_qualified", "the version has not passed the statistical gates: it is no PAPER candidate")
        return tasks.prepare(db, call, "paper_candidate", f"PAPER candidate {row.strategy_id} {row.version_label}",
                             "Prepared only. The approval is on the strategy's page, with its own evidence and gates.",
                             {"version_id": row.id, "steps": steps})  # fmt: skip


class ChangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=5, max_length=120)
    page: Literal["/settings", "/trading/intraday", "/trading/scalping", "/research", "/strategies", "/health"]
    proposal: str = Field(min_length=20, max_length=2000, description="What to change, why, and how to check it")
    recommendation_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="The recommendation this comes from, if any")


def _change(call: Call, args: ChangeArgs) -> Any:
    with call.ctx.database.session() as db:
        drafting._origin(db, args.recommendation_id)
        return tasks.prepare(db, call, "configuration_change", args.title, "A proposal. Nothing changes until the operator does it on that page.",
                             {"page": args.page, "proposal": args.proposal, "recommendation_id": args.recommendation_id})  # fmt: skip


Word = Annotated[str, StringConstraints(min_length=1, max_length=80)]
Filter = Word | Annotated[list[Word], Field(max_length=12)] | None


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=120, description="Words to look for, for example P6, opening range, order flow")
    family: Filter = Field(default=None, description="One or several: scalping, intraday, fusion, strategy_factory, multi_asset, edge_discovery, ...")
    kind: Filter = Field(default=None, description="The class of the record: mechanism_study, variant, registered_trial, known_defect, decision, ...")
    status: Filter = Field(default=None, description="One or several: GO, NO_GO, REJECTED, FAIL, INCONCLUSIVE, UNTESTED, NOT_MEASURED, ...")
    timeframe: Filter = Field(default=None, description="One or several of M1, M5, M15, H1, H4, D1")
    instrument: Filter = Field(default=None, description="One or several, for example XAUUSD")
    detail: Literal["list", "summary"] = Field(default="list", description="summary: verdict, sample, figures and limits of every study in one answer")
    offset: int = Field(default=0, ge=0, le=1000, description="next_offset of the answer before")


class RecordArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=80)
    ids: list[Word] | None = Field(default=None, min_length=1, max_length=12, description="Up to 12 studies in one call")

    @model_validator(mode="after")
    def _one_way(self) -> RecordArgs:
        if (self.id is None) == (self.ids is None):
            raise ValueError("give id or ids")
        return self


def _search(_: Call, args: SearchArgs) -> Any:
    from maq_api.research import knowledge

    try:
        return knowledge.search(text=args.text, family=args.family, cls=args.kind, status=args.status, timeframe=args.timeframe,
                                instrument=args.instrument, offset=args.offset, summaries=args.detail == "summary", limit=30)
    except (knowledge.KnowledgeError, ValueError) as error:
        raise ToolRefused("invalid_search", str(error)[:300]) from None


def _record(_: Call, args: RecordArgs) -> Any:
    from maq_api.research import knowledge

    try:
        if args.ids is None:
            return knowledge.read(str(args.id))
        found = knowledge.read_many(args.ids)
        if not found["records"]:
            raise KeyError(args.ids[0])
        return found
    except KeyError:
        raise ToolRefused("unknown_record", "no study has this id: use search_studies") from None
    except knowledge.KnowledgeError as error:
        raise ToolRefused("studies_unreadable", str(error)[:200]) from None


class IdeaArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    holding_minutes: int = Field(ge=1, le=1440, description="How long a trade is held on average. The economics follow this, not the chart")
    session: Literal["asia", "asia_london", "london", "london_new_york", "new_york", "off_hours"] | None = None
    timeframe: Literal["M1", "M5", "M15", "H1", "H4", "D1"] | None = Field(default=None, description="The chart the rule is read on")
    style: Literal["scalping", "intraday"] | None = Field(default=None, description="A trade held for more than a day has no figures here")
    mechanism: drafting.Mechanism | None = Field(default=None, description="The entry idea, if it has one of these names")
    stop_bp: float | None = Field(default=None, gt=0, le=1000, description="Distance of the stop in basis points of the price (1 bp = 0.01 %)")
    target_r: float | None = Field(default=None, gt=0, le=20, description="Target as a multiple of the planned loss")


def _economics(_: Call, args: IdeaArgs) -> Any:
    """What an idea about gold would have to earn before it costs a trial (OD-64): recorded figures and arithmetic, never a judgement of it."""
    from maq_api.research import feasibility, knowledge

    found = feasibility.held_for(args.holding_minutes, args.session)
    ended = knowledge.ended_for("XAUUSD", args.timeframe, args.style, [args.mechanism] if args.mechanism else None)
    out: dict[str, Any] = {"instrument": "XAUUSD", **found, "ended_families": [
        {"title": e.family.title, "state": e.family.state, "decision": e.family.decision, "reopens_with": e.family.reopens_with, "studies": list(e.family.records),
         "applies": "may apply, depends on " + "; ".join(e.open_points) if e.open_points else "yes"} for e in ended],
        "ended_without_a_chart": [f"{f.title}: {f.decision}" for f in knowledge.without_a_chart("XAUUSD")]}  # fmt: skip
    if args.mechanism:
        out["studies_of_the_idea"] = [r["id"] for r in knowledge.related_to([args.mechanism], "XAUUSD", args.timeframe)[:12]]
    if args.stop_bp is not None:
        newest = next(iter(found["bars"].values()))["windows"]
        cost = newest[max(newest)]
        out["with_this_stop"] = {account: {k: v for k, v in feasibility.sheet(feasibility.Plan(
            stop=args.stop_bp, spread=cost[account]["bp"], slippage=0, commission=0, target_r=args.target_r)).items() if k in ("cost_r", "gross_edge_needed_r", "win_rate")}
            for account in ("raw", "standard")}  # fmt: skip
    return {**out, "note": "Diagnosis only. It cannot say that an idea works, and a refusal here is not a tested result"}


def _strategy_status(call: Call, args: StrategyArgs) -> Any:
    from maq_api.factory import promotion
    from maq_api.research import campaigns, lifecycle_trace

    with call.ctx.database.session() as db:
        if campaigns._spec_of(db, args.version_id) is None:
            raise ToolRefused("unknown_strategy", "no registered version has this id")
        way, chain = lifecycle_trace.trace(db, args.version_id), promotion.chain(db, args.version_id)
        return {"version_id": args.version_id,
                "research": pick(way, {"current_step": True, "by_step": True, "lifecycle_state": True, "next_required_action": True, "blocked_by": True}),
                "to_paper_and_demo": pick(chain, {"state": True, "next": True, "steps": [{"key": True, "status": True, "detail": True}], "paper": True, "locks": True}),
                "note": "A met step is a recorded fact; it is no permission to trade. PAPER and DEMO need the operator's decision on their pages"}  # fmt: skip


TOOLS: Final[tuple[Tool, ...]] = (
    # the system
    Tool("get_system_status", "System status", "Health of the services, release, scheduler and safety locks.", _system),
    Tool("get_diagnostics", "Diagnostics", "Errors by source and code, host checks, backup, database pool, both terminals, tick stream, scheduler.",
         reads.diagnostics, args=reads.DiagnosticsArgs),
    Tool("get_scheduler_status", "Analysis schedule", "The schedule of the Intraday analysis and its last decision.", _scheduler),
    Tool("get_pending_approvals", "Waiting for the operator", "Decisions of the platform that wait for the operator.", reads.pending_approvals),
    # trading, PAPER only
    Tool("get_intraday_status", "Intraday", "The latest Intraday analysis, how far it went and why it stopped.", _intraday, permission="trading"),
    Tool("get_intraday_results", "Intraday results", "Every closed Intraday PAPER trade of a period: results, exits, costs, refusals.",
         reads.intraday_results, permission="trading", args=reads.IntradayArgs),
    Tool("get_paper_trades", "Intraday PAPER account", "Balance, risk, open and recent PAPER positions of Intraday.", _paper, permission="trading"),
    Tool("get_signal_rejections", "Refused and held signals", "Why Intraday analyses of the last 7 days ended in HOLD or were refused.", _refusals,
         permission="trading"),
    Tool("get_scalping_status", "Scalping now", "The Scalping PAPER engine now: state, the market of its terminal (why no entry, when it resumes), running protocol, gates, today by experiment.",
         reads.scalping_status, permission="trading"),
    Tool("get_scalping_period", "Scalping results", "EVERY closed Scalping position of one or more sessions: by protocol, evidence, strategy, side, exit; costs.",
         reads.scalping_period, permission="trading", args=reads.PeriodArgs),
    Tool("get_scalping_trades", "Scalping positions", "The single positions of a period, 50 a page.", reads.scalping_trades, permission="trading",
         args=reads.TradesArgs),
    Tool("get_scalping_signals", "Scalping signals", "Accepted and refused signals of a period by reason.", reads.scalping_signals, permission="trading",
         args=reads.SignalsArgs),
    Tool("get_scalping_protocols", "Scalping rules", "The recorded rules of protocols 1 to 7 and which one runs. No results.", reads.scalping_protocols,
         permission="trading", args=reads.ProtocolArgs),
    Tool("get_risk_status", "Risk", "Limits, exposure, emergency stop and refusal reasons.", _risk, permission="trading"),
    Tool("get_market_context", "Market sessions and events", "Open sessions and official US releases. No prices.", _market, permission="trading"),
    Tool("get_agent_statistics", "AI agents", "How often each agent answered, held and failed. Never a hit rate.", _heavy(_agents), permission="trading"),
    Tool("get_fusion_diagnostics", "Fusion", "How the decisions were made: agreement, regime, holds, costs. No result per agent.",
         reads.fusion_diagnostics, permission="trading", args=reads.FusionArgs),
    Tool("get_session_review", "Evidence of a session", "One pack for the review of a finished session: Scalping, Intraday, Fusion, system, research.",
         reads.session_review_pack, permission="trading", args=reads.ReviewArgs),
    # the research record
    Tool("search_studies", "Studies and decisions", "Every recorded study, decision and known defect, by family, instrument, timeframe and verdict; with detail=summary in one answer.",
         _search, permission="record", args=SearchArgs),
    Tool("read_study", "Studies in full", "One recorded study, or up to 12 with ids, with sample, limits, what it does not say and its source.", _record, permission="record",
         args=RecordArgs),
    Tool("list_research_campaigns", "Research campaigns", "Campaigns with status and outcome.", _campaigns, permission="record"),
    Tool("get_research_campaign", "One research campaign", "Progress, stage results, AI cost, why it stopped and what can follow.", _campaign,
         permission="record", args=CampaignArgs),
    Tool("list_strategies", "Strategies", "Registered versions and drafts, without results.", _strategies, permission="record", kinds=BOTH),
    Tool("inspect_strategy", "Strategy rules", "The executable rules of one registered version.", _strategy, permission="record", kinds=BOTH,
         args=StrategyArgs),
    Tool("get_test_inputs", "Test inputs", "The registered datasets, costs and number of runs of a new test.", _datasets, permission="record", kinds=BOTH),
    Tool("get_learning_insights", "Lessons", "Development lessons and tested mechanisms for a version's instrument and timeframe.", _heavy(_lessons),
         permission="record", kinds=BOTH, args=StrategyArgs),
    Tool("check_idea_economics", "Economics of an idea", "What a gold trade held this long costs against the usual move, how often it must be right, "
         "which families are closed. Use it before any brief.", _economics, permission="record", args=IdeaArgs),
    Tool("get_strategy_status", "Where a strategy stands", "One version's way: tests, robustness, qualification, PAPER; what blocks it and who acts next.",
         _heavy(_strategy_status), permission="record", args=StrategyArgs),
    # recommendations: records, never a change
    Tool("list_recommendations", "Earlier recommendations", "What was recommended before, what the operator decided and how it ended.", recommend.earlier,
         permission="recommendations", args=recommend.ListArgs),
    Tool("propose_recommendation", "Recommend an improvement", "Stores one improvement supported by evidence for the operator's decision.",
         recommend.propose, level="operator", permission="recommendations", args=recommend.RecommendationArgs),
    Tool("save_session_review", "Store a session review", "Stores the finished review: facts, hypotheses, defects, missing evidence, improvements.",
         recommend.store_review, level="operator", permission="recommendations", args=recommend.ReviewArgs),
    # research: a brief from the chat, a draft from its own session, one approval for the test
    Tool("propose_research_brief", "Research brief", "Asks the operator for one new strategy draft, written by a separate session from these choices.",
         drafting.propose_brief, level="research", permission="drafts", args=drafting.BriefArgs),
    Tool("create_strategy_draft", "Create a draft", "Stores a strategy draft: only indicators, entries and exits can be given.", _new_draft,
         level="research", permission="drafts", kinds=(RESEARCH,), args=NewDraft),
    Tool("check_strategy_feasibility", "Check a draft", "Can the registered data run this draft. Not a judgement of profit.", _feasibility,
         level="research", permission="drafts", kinds=BOTH, args=DraftArgs),
    Tool("propose_draft_test", "Register and test a draft", "Asks for one approval that registers a draft and runs its counted test.",
         drafting.propose_test, level="research", permission="research", args=drafting.TestArgs),
    Tool("propose_backtest", "Propose a backtest", "Asks the operator to run a counted test of registered versions.", _propose_backtest,
         level="research", permission="research", args=BacktestArgs),
    Tool("propose_campaign_action", "Campaign action", "Asks the operator to pause, resume, cancel or technically recover a campaign.", _campaign_action,
         level="operator", permission="research", args=ActionArgs),
    Tool("prepare_paper_candidate", "Prepare a PAPER candidate", "Prepares a version that passed the gates. The approval stays on its page.",
         _paper_candidate, level="operator", permission="paper", args=StrategyArgs),
    Tool("prepare_configuration_change", "Prepare a change", "Writes a proposal for the operator. It changes nothing.", _change,
         level="operator", permission="recommendations", args=ChangeArgs),
)  # fmt: skip
#: all a session that writes one draft can do
BRIEF_TOOLS: Final = ("list_strategies", "inspect_strategy", "get_test_inputs", "get_learning_insights", "create_strategy_draft",
                      "check_strategy_feasibility")  # fmt: skip
BY_NAME: Final = {t.name: t for t in TOOLS}


def permitted(tool: Tool, settings: config.AssistantSettings) -> bool:
    return bool(getattr(settings.permissions, tool.permission) != config.OFF)


def offered(kind: str, settings: config.AssistantSettings, brief: bool = False) -> list[Tool]:
    return [t for t in TOOLS if kind in t.kinds and permitted(t, settings) and (not brief or t.name in BRIEF_TOOLS)]


def _texts(value: Any) -> Any:
    if isinstance(value, dict):
        return {LEVEL.sub("[price]", str(k)): _texts(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_texts(v) for v in value]
    return LEVEL.sub("[price]", value) if isinstance(value, str) else value


def _refusal(call: Call, error: ToolRefused) -> ToolRefused:
    """The reason of a refusal can quote a stored record: it passes the same rules as an answer, or only its code is told."""
    message = str(_texts(error.message))
    try:
        firewall.check({"message": message}, "generator" if call.kind == RESEARCH else "assistant")
        held = call.kind == RESEARCH and firewall.first_leak(message) is not None
    except firewall.FirewallRefused:
        held = True
    return ToolRefused(error.code, "the reason is held back by the data rules" if held else message)


def invoke(call: Call, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The only entrance. What leaves it, an answer or a refusal, passed the data rules."""
    try:
        return _invoke(call, name, arguments)
    except ToolRefused as error:
        raise _refusal(call, error) from None


def _invoke(call: Call, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The permission is read now, from the stored settings: what a caller believes does not matter."""
    tool = BY_NAME.get(name)
    if tool is None or call.kind not in tool.kinds or (call.brief is not None and name not in BRIEF_TOOLS):
        raise ToolRefused("unknown_tool", "this chat has no tool of that name")
    with call.ctx.database.session() as db:
        settings, _ = config.stored(db)
    if not permitted(tool, settings):
        raise ToolRefused("permission_off", f"the operator switched '{tool.permission}' off")
    try:
        args = tool.args.model_validate(dict(arguments))
    except ValidationError as error:
        first = error.errors()[0]
        raise ToolRefused("invalid_arguments", f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']}") from None
    try:  # what goes into research must be development knowledge too; no COMEX figure is stored in a record either
        firewall.check(args.model_dump(mode="json"), "generator" if call.kind == RESEARCH else "assistant")
        data = jsonable_encoder(tool.run(call, args))
        if call.kind == GENERAL:
            data = _texts(data)
        firewall.check({"data": data}, "generator" if call.kind == RESEARCH else "assistant")
    except firewall.FirewallRefused as error:
        raise ToolRefused(error.code, "the research data rule refused this") from None
    except cv.VersionError as error:
        raise ToolRefused(error.code, error.message) from None
    except HTTPException as error:
        raise ToolRefused("refused", str(error.detail)[:300]) from None
    except ToolRefused:
        raise
    except Exception as error:
        log.exception("assistant tool %s failed", name)
        raise ToolRefused("tool_failed", f"the tool failed ({type(error).__name__})") from None
    if len(json.dumps(data, default=str).encode()) > MAX_ANSWER_BYTES:
        raise ToolRefused("answer_too_large", "the answer is too large: ask for one item")
    call.used.add(name)
    return {"data": data}
