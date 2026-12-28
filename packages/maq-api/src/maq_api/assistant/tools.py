"""The assistant's typed tools: the only way it reaches the platform (MCP: ``assistant.mcp``).

* A tool calls a handler or service that exists; none has a query, path, address or command as an argument.
* Every answer is an allow-list projection (``pick``): a new field of the platform is never sent by accident. No price level, login,
  address or file name is on a list.
* No tool places, changes or closes an order, starts or stops an engine, or changes a limit, a setting or a permission. What needs a
  decision becomes a task (``assistant.tasks``) that only the operator decides.
* The kind of chat separates two worlds. ``general`` reads results of the running engines and changes nothing in research.
  ``research`` works on development evidence only: its inputs and outputs pass ``research.firewall`` as generator-facing, so a result
  of the protected period can never shape a strategy.
* Every answer passes the licence rule for COMEX data.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event
from typing import Any, Final, Literal

from fastapi import HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.assistant import config, tasks
from maq_api.db.models import FactoryStrategyVersion, StrategyDraft
from maq_api.research import firewall
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

MAX_ANSWER_BYTES: Final = 48_000
GENERAL, RESEARCH = "general", "research"
BOTH: Final = (GENERAL, RESEARCH)
VERSION_ID: Final = r"^[0-9a-f]{64}$"
CAMPAIGN: Final = r"^rc-[0-9]{4,6}$"
MAX_DRAFTS_PER_CHAT: Final = 5
#: a price written inside a text ("the swing at 4123.5"): no list of fields can know it, so every text is searched
LEVEL: Final = re.compile(r"(?<![\d.])\d{1,2},?\d{3}\.\d{1,5}\b")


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
    permission: Literal["monitoring", "drafts", "research", "paper"] = "monitoring"
    kinds: tuple[str, ...] = (GENERAL,)
    args: type[BaseModel] = NoArgs

    @property
    def scope(self) -> str:
        return "development" if RESEARCH in self.kinds else "operational"

    def view(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description, "level": self.level,
                "scope": self.scope, "permission": self.permission}  # fmt: skip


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


POSITION: Final = {"strategy": True, "side": True, "status": True, "opened_at": True, "closed_at": True, "close_reason": True, "net": True,
                   "held_seconds": True, "risk_money": True, "reward_risk": True, "evidence": True}  # fmt: skip


def _scalping(call: Call, _: Any) -> Any:
    from maq_api.scalping.view import view

    with call.ctx.database.session() as db:
        body = jsonable_encoder(view(db, call.ctx))
    return pick(body, {"notice": True, "server_allowed": True, "status": True, "status_reason": True, "status_at": True, "problem": True,
                       "blockers": True, "last_tick_at": True, "eligible": True, "gates": [{"key": True, "label": True, "ok": True, "note": True}],
                       "quote": {"freshness": True, "usable": True, "age_seconds": True, "spread": True},
                       "account": {"initial_balance": True, "balance": True, "equity": True},
                       "risk": {"positions": True, "max_positions": True, "open_risk": True, "day_loss": True, "day_limit": True,
                                "day_remaining": True, "breaker_at": True},
                       "today": True, "active": [POSITION], "recent": [POSITION],
                       "results": [{"evidence": True, "reason": True, "n": True, "net": True, "commission": True}],
                       "refusals_24h": True, "decisions": [{"at": True, "event": True, "code": True, "strategy": True, "side": True}],
                       "experiment": {"id": True, "activated_at": True, "trading_days": True}, "protocol": {"key": True}})  # fmt: skip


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
                      "outcome_view": True, "next_action": True})  # fmt: skip
    out["names"] = body.get("names")
    out["stages"] = {v: {name: {"status": stage.get("status"), "reasons": pick(stage.get("reasons"), True)}
                         for name, stage in (e.get("stages") or {}).items() if isinstance(stage, Mapping)}
                     for v, e in (body.get("evaluations") or {}).items()}  # fmt: skip
    return out


# ------------------------------------------------------------------------------------------- research: development evidence only
def _index(ctx: Any) -> dict[str, Any]:
    from maq_api.routes.research import _ApiStore

    return dict(_ApiStore(ctx.settings.research_store_dir).index())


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

    index = _index(call.ctx)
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
    from maq_api.factory import candidates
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
        mine = candidates.mechanism_signature(body)
        same = [r.id for r in db.scalars(select(FactoryStrategyVersion).where(
            FactoryStrategyVersion.instrument == spec.instrument, FactoryStrategyVersion.timeframe == spec.timeframe))
            if all(r.spec.get(k) == body.get(k) for k in ("indicators", "entries", "exits", "filters"))]  # fmt: skip
        if same:
            raise ToolRefused("same_rules", f"these rules are already registered as {same[0]}: a copy is not a new idea")
        note = f"assistant {call.conversation_id or ''}".strip()
        audit.lock_chain(db)  # after the long read: two calls cannot both count the same drafts or take the same name
        call.still_wanted()
        made = db.scalar(select(func.count()).select_from(StrategyDraft).where(StrategyDraft.note.startswith(note))) or 0
        if made >= MAX_DRAFTS_PER_CHAT:
            raise ToolRefused("draft_limit", f"at most {MAX_DRAFTS_PER_CHAT} drafts per chat: test or delete the earlier ones first")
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
        return {"draft_id": row.id, "would_be_version_id": sha, "mechanism": mine.get("key"),
                "next": "check_strategy_feasibility, then propose_strategy_registration"}  # fmt: skip


def _draft(db: Session, draft_id: str) -> StrategyDraft:
    row = db.get(StrategyDraft, draft_id)
    if row is None:
        raise ToolRefused("unknown_draft", "no draft has this id")
    return row


def _feasibility(call: Call, args: DraftArgs) -> Any:
    """Technical feasibility only: can the planned datasets run it. It says nothing about profit."""
    from maq_api.factory.spec import load
    from maq_api.research import campaigns, resolution

    index = _index(call.ctx)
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


def _propose_registration(call: Call, args: DraftArgs) -> Any:
    with call.ctx.database.session() as db:
        row = _draft(db, args.draft_id)
        return tasks.prepare(db, call, "strategy_registration", f"Register {row.strategy_id} {row.version_label}",
                             "Registers the draft as an immutable strategy version. It starts no test and no trading.",
                             {"draft_id": row.id, "spec_sha256": row.spec_sha256, "note": row.spec.get("description"),
                              "rules": {k: row.spec.get(k) for k in ("indicators", "entries", "exits")}})  # fmt: skip


class BacktestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=60)
    version_ids: list[str] = Field(min_length=1, max_length=4)
    reason: str = Field(min_length=20, max_length=500, description="Why this test is worth a counted trial")


def _propose_backtest(call: Call, args: BacktestArgs) -> Any:
    from maq_api.research import campaigns
    from maq_api.services import campaign_wizard

    versions = list(dict.fromkeys(args.version_ids))
    index = _index(call.ctx)
    defaults = campaigns.resolved_defaults(index)
    if defaults["problems"]:
        raise ToolRefused("inputs_missing", "a registered dataset or cost profile of a new test is missing on this server")
    runs = len(versions) * int(defaults["limits"]["backtests_per_version"])
    body = {"name": args.name, "mode": "existing", "strategies": versions, "roles": {v: {"kind": "independent_hypothesis"} for v in versions},
            "generation": None, "development": defaults["development"], "robustness": defaults["robustness"],
            "limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": runs, "max_duration_hours": 72, "max_ai_usd": 0.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": args.reason,
            "lifecycle": {"automatic": False}}  # fmt: skip
    with call.ctx.database.session() as db:
        try:
            checked = campaign_wizard.validate(db, call.actor or "operator", body, suggest=False, index=index)
        finally:
            db.rollback()
    if checked["valid"] is not True:
        problems = "; ".join(str(p.get("message")) for p in checked["problems"]) or "the research record is busy, try again"
        raise ToolRefused("campaign_refused", problems[:600])
    with call.ctx.database.session() as db:
        rows = [db.get(FactoryStrategyVersion, v) for v in versions]
        names = ", ".join(f"{r.strategy_id} {r.version_label}" for r in rows if r is not None)  # the server's names, not the model's
        return tasks.prepare(db, call, "backtest", f"Backtest: {names}",
                             f"{runs} backtests of {names}. Each of the {len(versions)} version(s) is a counted trial. No AI cost.", body)  # fmt: skip


# ----------------------------------------------------------------------------------------------- prepared for the operator only
def _cancel_job(call: Call, args: CampaignArgs) -> Any:
    from maq_api.research import campaigns

    with call.ctx.database.session() as db:
        _, content = campaigns.latest(db, args.campaign)
        if content["status"] in campaigns.TERMINAL:
            raise ToolRefused("not_running", f"the campaign is {content['status']}")
        return tasks.prepare(db, call, "job_cancel", f"Cancel {args.campaign}", "Withdraws the queued tests of this campaign.",
                             {"campaign": args.campaign})  # fmt: skip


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


def _change(call: Call, args: ChangeArgs) -> Any:
    with call.ctx.database.session() as db:
        return tasks.prepare(db, call, "configuration_change", args.title, "A proposal. Nothing changes until the operator does it on that page.",
                             {"page": args.page, "proposal": args.proposal})  # fmt: skip


TOOLS: Final[tuple[Tool, ...]] = (
    Tool("get_system_status", "System status", "Health of the services, release, scheduler and safety locks.", _system),
    Tool("get_scheduler_status", "Analysis schedule", "The schedule of the Intraday analysis and its last decision.", _scheduler),
    Tool("get_intraday_status", "Intraday", "The latest Intraday analysis, how far it went and why it stopped.", _intraday),
    Tool("get_scalping_status", "Scalping", "The Scalping PAPER engine: state, gates, results by evidence class and refused signals.", _scalping),
    Tool("get_paper_trades", "Intraday PAPER trades", "Open and recent PAPER positions of Intraday with their results.", _paper),
    Tool("get_signal_rejections", "Refused and held signals", "Why analyses of the last 7 days ended in HOLD or were refused.", _refusals),
    Tool("get_risk_status", "Risk", "Limits, exposure, emergency stop and refusal reasons.", _risk),
    Tool("get_market_context", "Market sessions and events", "Open sessions and official US releases. No prices.", _market),
    Tool("get_agent_statistics", "AI agents", "How often each agent answered, held and failed. Never a hit rate.", _agents),
    Tool("list_research_campaigns", "Research campaigns", "Campaigns with status and outcome.", _campaigns),
    Tool("get_research_campaign", "One research campaign", "Progress, stage results and reasons of one campaign.", _campaign, args=CampaignArgs),
    Tool("list_strategies", "Strategies", "Registered versions and drafts, without results.", _strategies, kinds=BOTH),
    Tool("inspect_strategy", "Strategy rules", "The executable rules of one registered version.", _strategy, kinds=BOTH, args=StrategyArgs),
    Tool("get_test_inputs", "Test inputs", "The registered datasets, costs and number of runs of a new test.", _datasets, kinds=BOTH),
    Tool("get_learning_insights", "Lessons", "Development lessons and tested mechanisms for a version's instrument and timeframe.", _lessons,
         kinds=BOTH, args=StrategyArgs),
    Tool("create_strategy_draft", "Create a draft", "Stores a strategy draft: only indicators, entries and exits can be given.", _new_draft,
         level="research", permission="drafts", kinds=(RESEARCH,), args=NewDraft),
    Tool("check_strategy_feasibility", "Check a draft", "Can the registered data run this draft. Not a judgement of profit.", _feasibility,
         level="research", permission="drafts", kinds=(RESEARCH,), args=DraftArgs),
    Tool("propose_strategy_registration", "Propose a registration", "Asks the operator to register a draft.", _propose_registration,
         level="research", permission="research", kinds=(RESEARCH,), args=DraftArgs),
    Tool("propose_backtest", "Propose a backtest", "Asks the operator to run a counted test of registered versions.", _propose_backtest,
         level="research", permission="research", kinds=(RESEARCH,), args=BacktestArgs),
    Tool("propose_job_cancel", "Propose to cancel a campaign", "Asks the operator to cancel a running campaign.", _cancel_job,
         level="operator", permission="research", args=CampaignArgs),
    Tool("prepare_paper_candidate", "Prepare a PAPER candidate", "Prepares a version that passed the gates. The approval stays on its page.",
         _paper_candidate, level="operator", permission="paper", args=StrategyArgs),
    Tool("prepare_configuration_change", "Prepare a change", "Writes a proposal for the operator. It changes nothing.", _change,
         level="operator", permission="drafts", args=ChangeArgs),
)  # fmt: skip
BY_NAME: Final = {t.name: t for t in TOOLS}


def permitted(tool: Tool, settings: config.AssistantSettings) -> bool:
    return bool(getattr(settings.permissions, tool.permission) != config.OFF)


def offered(kind: str, settings: config.AssistantSettings) -> list[Tool]:
    return [t for t in TOOLS if kind in t.kinds and permitted(t, settings)]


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
    if tool is None or call.kind not in tool.kinds:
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
    try:
        if call.kind == RESEARCH:  # what goes into research must be development knowledge too
            firewall.check(args.model_dump(mode="json"), "generator")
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
    return {"data": data}
