"""The controlled activation of AI Fusion 2.1: one approved plan, then persistent stages that advance on evidence.

The operator approves the plan ONCE (fresh reauthentication, the exact sha256, the data-use scope). From then on a worker
tick moves each stage when its own gate is met and records why. The stored state is the only state: a restart goes on where
it was, and nothing here waits in memory, loops in a shell or needs an open session.

What the tick may do: switch an approved capability on within the server ceiling, start an approved frozen experiment, and
switch something OFF when its rollback rule is met. What it can never do: raise a limit, change a weight, a threshold or a
protocol, promote a result, touch the baseline ledger, start S1 without every gate, or undo an operator's "off": every
stage switches its capability on once, and a later operator decision stands.
"""

from __future__ import annotations

import logging
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AiTradePlan,
    AnalysisRun,
    DashboardSetting,
    Fusion2Event,
    ShadowExperiment,
)
from maq_api.fusion2 import flags, plans, position_advice, resources, s0, shadow
from maq_api.fusion2.contracts import INSTRUMENT
from maq_api.scheduling import settings as modes
from maq_api.services import config_versions as cv
from maq_api.services.ai_accounts import ConfigError

log = logging.getLogger(__name__)

STATE_KEY: Final = "fusion2_activation"
AUTHORIZATION_KIND: Final = "data_use_authorization"
AUTHORIZATION_KEY: Final = "od-07-ai-fusion-2.1"

# Fixed before the first parallel cycle, the first pair and the first management answer (part of the plan's sha256).
PARALLEL_CHECKPOINT: Final = 10
RECENT_CYCLES: Final = 10
MIN_CYCLES_TO_JUDGE: Final = 4
MIN_VALID_RATE: Final = 0.85
MANAGEMENT_ROUNDS: Final = 5
MIN_MANAGEMENT_RATE: Final = 0.75
SCHEDULER_STARTS: Final = 30
SCHEDULER_MAX_SKIP: Final = 0.5
SCHEDULER_HOURS: Final = 24

DATA_USE: Final[dict[str, Any]] = {
    "decision": "OD-07, narrow scope", "instrument": INSTRUMENT,
    "source": "new XAUUSD quotes of the DEMO terminal, as the monitor already reads them",
    "from": "the approval time; nothing observed earlier is included",
    "purposes": ["baseline reconstruction", "position lifecycle", "observed MFE and MAE", "transaction costs",
                 "LIMIT execution", "breakeven comparison", "trailing comparison", "position intelligence",
                 "scalping S0", "scalping S1 only when every gate is met"],
    "excluded": ["any quote or bar from before the approval", "protected historical price paths", "historical replay",
                 "strategy research, factory campaigns and learning exports", "other instruments"],
    "retention": {"raw_quotes": "none stored by the experiments",
                  "positions_plans_events": "kept as the append-only record of the experiment",
                  "s0": f"one aggregate per hour without prices, at most {s0.MAX_TRADING_DAYS} trading days",
                  "existing_quote_history": "unchanged (its own row limit)",
                  "pause_below_free_disk_gb": resources.PAUSE_FREE_GB},
}  # fmt: skip

STAGES: Final[tuple[dict[str, str], ...]] = (
    {"key": "health", "title": "Baseline health", "does": "Checks only.",
     "gate": "locks closed, schedule on, limits unchanged, enough free disk"},
    {"key": "parallel_ai", "title": "Parallel AI providers", "does": "The same four calls, sent at the same time.",
     "gate": f"baseline health; checkpoint after {PARALLEL_CHECKPOINT} scheduled cycles",
     "rollback": f"valid answers below {MIN_VALID_RATE:.0%} in the recent cycles, two cycles in a row with fewer than "
     "two valid answers, a repeated call, or more cycles than the daily limit: back to one after another"},
    {"key": "observation", "title": "Prospective observation", "does": "Opens the isolated shadow ledger.",
     "gate": "baseline health and the recorded data-use approval"},
    {"key": "a0", "title": "Baseline copy (A0)", "does": "Copies new baseline trades and closes them independently.",
     "gate": f"accepted after {shadow.A0_ACCEPTANCE} trades reproduced exactly",
     "rollback": "one unexplained mismatch stops the experiment"},
    {"key": "entry", "title": "MARKET / LIMIT comparison and local plans", "does": "Virtual entries as the AI proposed them.",
     "gate": "observation is on"},
    {"key": "exits", "title": "Breakeven (P4) and trailing stop (P5)", "does": "Virtual stops on copies of baseline trades.",
     "gate": "the baseline copy is accepted"},
    {"key": "intelligence", "title": "Position intelligence", "does": "Asks all four agents about an open position "
     "inside the scheduled request. Advice only.",
     "gate": f"parallel checkpoint passed; accepted after {MANAGEMENT_ROUNDS} rounds with at least "
     f"{MIN_MANAGEMENT_RATE:.0%} usable answers",
     "rollback": f"valid entry answers below {MIN_VALID_RATE:.0%} in the cycles that carried the question: switched off"},
    {"key": "management_ai", "title": "AI management on a copy (P-AI)", "does": "Applies agreed advice to virtual copies.",
     "gate": "position intelligence accepted and the baseline copy accepted"},
    {"key": "scheduler", "title": "Adaptive scheduler", "does": "First measures; then may only skip analyses.",
     "gate": f"{SCHEDULER_STARTS} measured starts, at most {SCHEDULER_MAX_SKIP:.0%} of them skipped; at least "
     f"{SCHEDULER_HOURS} h after the parallel checkpoint; position intelligence accepted"},
    {"key": "s0", "title": "Scalping S0 measurement", "does": "Hourly quote statistics without prices.",
     "gate": "observation is on; judged after 10 complete trading days"},
    {"key": "s1", "title": "Scalping S1", "does": "Virtual scalping plans.", "gate": "all 15 conditions"},
)  # fmt: skip


def plan() -> dict[str, Any]:
    protocols = {k: shadow.protocol_sha256(k) for k in shadow.PROTOCOLS if k != shadow.PLAN_EXPERIMENT}
    return {
        "format": "techi-activation-plan/1", "key": "AI-FUSION-2.1", "instrument": INSTRUMENT,
        "environment": "baseline PAPER rules unchanged; isolated shadow ledger; no DEMO or REAL execution",
        "stages": [dict(s) for s in STAGES], "data_use": DATA_USE,
        "experiments": {**protocols, s0.EXPERIMENT: plans.sha256_json(s0.PROTOCOL)},
        "management_request": {"max_added_usd_per_day": position_advice.MAX_ADDED_USD_PER_DAY,
                               "basis": "estimate, all agents together; above it the question is left out"},
        "never": ["more analyses than the schedule allows", "a change of weights, consensus, regime filter or risk",
                  "a promotion", "a change of a baseline position"],
    }  # fmt: skip


def plan_sha256() -> str:
    return plans.sha256_json(plan())


def _validate_authorization(content: dict[str, Any], _: Session) -> dict[str, Any]:
    wanted = {"format", "scope", "plan_sha256", "experiments", "observation_start", "statement"}
    if set(content) != wanted or content.get("scope") != DATA_USE:
        raise cv.VersionError(422, "invalid_authorization", "not the data-use scope of this plan")
    return content


cv.register(cv.KindSpec(AUTHORIZATION_KIND, mode="single", validate=_validate_authorization,
                        label="Data-use authorization (prospective quotes)"))  # fmt: skip


# ---------------------------------------------------------------- stored state
def load(db: Session, *, lock: bool = False) -> dict[str, Any]:
    row = db.get(DashboardSetting, STATE_KEY, with_for_update=lock or None, populate_existing=lock)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def _save(db: Session, state: dict[str, Any]) -> None:
    row = db.get(DashboardSetting, STATE_KEY)
    if row is None:
        db.add(DashboardSetting(key=STATE_KEY, value=state))
    else:
        row.value = state
    db.flush()


def running(db: Session) -> bool:
    return load(db).get("status") in ("running", "paused")


def start(db: Session, *, actor: str | None, sha256: str, ceiling: frozenset[str],
          now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """Record the approval and the data-use authorization. The caller did the reauth; the first tick does the rest."""
    from maq_api.security import audit

    now = now or datetime.now(UTC)
    if sha256 != plan_sha256():
        raise ConfigError(409, "plan_changed", "the plan is not the one you confirmed", "plan_sha256")
    missing = sorted(flags.BY_NAME.keys() - ceiling)
    if missing:
        raise ConfigError(409, "server_ceiling", f"not allowed by the server: {', '.join(missing)}")
    state = load(db, lock=True)
    if state.get("status") in ("running", "paused"):
        raise ConfigError(409, "already_running", "the activation is already running")
    content = {"format": "techi-data-use-authorization/1", "scope": DATA_USE, "plan_sha256": sha256,
               "experiments": plan()["experiments"], "observation_start": now.isoformat(),
               "statement": "Approved by the operator in the dashboard with a fresh password and code."}  # fmt: skip
    try:
        row = cv.propose(db, actor, AUTHORIZATION_KIND, AUTHORIZATION_KEY, content, note="AI Fusion 2.1 activation")
        cv.activate(db, actor, AUTHORIZATION_KIND, AUTHORIZATION_KEY, row.version)
    except cv.VersionError as error:
        raise ConfigError(error.status, error.code, error.message, error.field) from None
    fresh: dict[str, Any] = {
        "status": "running", "plan_sha256": sha256, "approved_by": actor, "approved_at": now.isoformat(),
        "authorization": {"version": row.version, "sha256": row.content_sha256, "observation_start": now.isoformat()},
        "stages": {s["key"]: {"state": "waiting", "code": "not_reached", "since": now.isoformat()} for s in STAGES},
        "checkpoints": {}, "switched": [],
    }  # fmt: skip
    _save(db, fresh)
    modes.put_state(db, state_measure=None)  # the scheduler comparison starts with this approval
    plans.add_event(db, "experiment", "activation", "approved", now, {"plan_sha256": sha256})
    audit.append(db, action="fusion2.activation_approved", target_type="fusion2", target_id=STATE_KEY, actor=actor,
                 severity="warning", summary="AI Fusion 2.1 controlled activation approved (PAPER and shadow only)",
                 details={"plan_sha256": sha256, "authorization_sha256": row.content_sha256})  # fmt: skip
    return fresh


def set_status(db: Session, status: str, actor: str | None, reason: str, now: datetime | None = None) -> bool:
    """``paused``: no new stage, rollback rules stay armed. ``running``: go on. ``stopped``: needs a new approval."""
    from maq_api.security import audit

    allowed = {"paused": ("running",), "running": ("paused",), "stopped": ("running", "paused")}[status]
    state = load(db, lock=True)
    if state.get("status") not in allowed:
        return False
    now = now or datetime.now(UTC)
    _save(db, {**state, "status": status, "changed_at": now.isoformat(), "change_reason": reason[:200]})
    plans.add_event(db, "experiment", "activation", status, now, {"reason": reason[:200]})
    audit.append(db, action=f"fusion2.activation_{status}", target_type="fusion2", target_id=STATE_KEY, actor=actor,
                 severity="warning", summary=f"AI Fusion 2.1 activation {status}: {reason}"[:250])  # fmt: skip
    return True


# ---------------------------------------------------------------- measured facts
def _cycle_rows(db: Session, *where: Any, limit: int) -> list[dict[str, Any]]:
    """Real scheduled-schema XAUUSD cycles, newest first, without loading any snapshot."""
    facts = AnalysisRun.provenance
    rows = db.execute(
        select(AnalysisRun.id, AnalysisRun.started_at, AnalysisRun.duration_ms, facts["timing"], facts["calls"],
               facts[position_advice.KEY])
        .where(AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT, *where)
        .order_by(AnalysisRun.started_at.desc()).limit(limit)
    ).all()  # fmt: skip
    answers: dict[str, list[Any]] = {r[0]: [] for r in rows}
    for out in db.execute(select(AgentOutput.run_id, AgentOutput.agent_id, AgentOutput.status, AgentOutput.latency_ms,
                                 AgentOutput.tokens_in, AgentOutput.tokens_out, AgentOutput.cost_usd)
                          .where(AgentOutput.run_id.in_(answers),
                                 # the plan's limits were approved for these four; a fifth agent never trips or meets one
                                 AgentOutput.agent_id.in_(position_advice.AGENTS))):  # fmt: skip
        answers[out.run_id].append(out)
    found = []
    for run_id, at, duration, timing, calls, asked in rows:
        outs = answers[run_id]
        called = [c.get("agent") for c in calls or [] if isinstance(c, dict)]
        core = [a for a in called if a in position_advice.AGENTS]
        if len(core) < len(called) and len(core) < 2:  # e.g. a manual run of the fifth agent and one other: two of the
            continue  # four can never answer in it, so it says nothing about the plan's rules
        found.append({
            "run_id": run_id, "at": at, "duration_ms": duration, "mode": (timing or {}).get("providers_mode"),
            "wall_ms": (timing or {}).get("providers_wall_ms"), "timing": timing or {}, "answers": len(outs),
            "valid": sum(o.status == "ok" for o in outs), "timeouts": sum(o.status == "timeout" for o in outs),
            "repeated": len(called) != len(set(called))
            or any(c.get("attempts") != 1 for c in calls or [] if isinstance(c, dict)),
            "cost": sum(o.cost_usd or 0.0 for o in outs), "priced": all(o.cost_usd is not None for o in outs),
            "tokens_in": sum(o.tokens_in or 0 for o in outs), "tokens_out": sum(o.tokens_out or 0 for o in outs),
            "latency": {o.agent_id: o.latency_ms for o in outs},
            "asked": bool(isinstance(asked, dict) and asked.get("requested")),
        })  # fmt: skip
    return found


def _middle(values: Sequence[float | None]) -> float | None:
    known = [float(v) for v in values if v is not None]
    return round(statistics.median(known), 1) if known else None


def cycle_summary(cycles: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n, answers = len(cycles), sum(c["answers"] for c in cycles)
    agents = sorted({a for c in cycles for a in c["latency"]})
    return {
        "cycles": n, "answers": answers, "valid_rate": round(sum(c["valid"] for c in cycles) / answers, 4) if answers else None,
        "timeout_rate": round(sum(c["timeouts"] for c in cycles) / answers, 4) if answers else None,
        "partial_cycles": sum(c["valid"] < c["answers"] for c in cycles),
        "cycle_ms_median": _middle([c["duration_ms"] for c in cycles]),
        "providers_ms_median": _middle([c["wall_ms"] for c in cycles]),
        "agent_ms_median": {a: _middle([c["latency"].get(a) for c in cycles]) for a in agents},
        "quote_age_s_median": _middle([c["timing"].get("quote_age_at_snapshot_s") for c in cycles]),
        "cost_usd_mean": round(sum(c["cost"] for c in cycles) / n, 5) if n else None,
        "cost_complete": all(c["priced"] for c in cycles),
        "tokens_in_mean": round(sum(c["tokens_in"] for c in cycles) / n) if n else None,
        "tokens_out_mean": round(sum(c["tokens_out"] for c in cycles) / n) if n else None,
    }  # fmt: skip


def parallel_problem(cycles: Sequence[Mapping[str, Any]], runs_today: int, max_per_day: int) -> str | None:
    """The rollback rule of the parallel dispatcher. ``cycles``: parallel ones, newest first."""
    recent = cycles[:RECENT_CYCLES]
    if any(c["repeated"] for c in recent):
        return "repeated_provider_call"
    if runs_today > max_per_day:
        return "daily_limit_exceeded"
    if len(recent) >= 2 and all(c["valid"] < 2 for c in recent[:2]):
        return "two_cycles_without_quorum"
    return _low_valid_rate(recent)


def _low_valid_rate(recent: Sequence[Mapping[str, Any]]) -> str | None:
    answers = sum(c["answers"] for c in recent)
    if len(recent) >= MIN_CYCLES_TO_JUDGE and answers and sum(c["valid"] for c in recent) / answers < MIN_VALID_RATE:
        return "low_valid_answer_rate"
    return None


def s0_hours(db: Session) -> list[tuple[datetime, dict[str, Any]]]:
    rows = db.scalars(select(Fusion2Event).where(Fusion2Event.entity_kind == "measurement", Fusion2Event.event == "s0_hour")
                      .order_by(Fusion2Event.id))  # fmt: skip
    return [(datetime.strptime(e.entity_id, "s0:%Y%m%dT%H").replace(tzinfo=UTC), e.details or {}) for e in rows]


# ---------------------------------------------------------------- the tick
class Tick:
    """One pass over the stages inside one transaction that holds the activation row."""

    def __init__(self, ctx: Any, db: Session, state: dict[str, Any], now: datetime) -> None:
        self.ctx, self.db, self.state, self.now = ctx, db, state, now
        self.ceiling: frozenset[str] = ctx.settings.fusion2_capabilities
        self.stages: dict[str, dict[str, Any]] = {k: dict(v) for k, v in state["stages"].items()}
        self.advance = state["status"] == "running"
        self.changed = False

    # -- helpers
    def on(self, name: str) -> bool:
        return name in flags.active(self.ceiling, self.db)

    def passed(self, *keys: str) -> bool:
        return all(self.stages[k]["state"] == "passed" for k in keys)

    def set(self, key: str, state: str, code: str, evidence: dict[str, Any] | None = None) -> None:
        stage = self.stages[key]
        if (stage["state"], stage["code"]) != (state, code):
            plans.add_event(self.db, "experiment", f"activation:{key}", state, self.now, {"code": code, "from": stage["state"]})
            stage.update(state=state, code=code, since=self.now.isoformat())
            self.changed = True
        if evidence is not None:
            stage["evidence"] = evidence

    def switch(self, key: str, *names: str) -> bool:
        """Switch a stage's capabilities on. Each capability once in the life of an approval, whichever stage asks: one that
        was on and is now off was switched off by the operator. False: not possible or not wanted."""
        stage = self.stages[key]
        done = set(self.state.get("switched") or [])
        if all(self.on(n) for n in names):
            stage.setdefault("switched_at", self.now.isoformat())
            return True
        missing = [n for n in names if not self.on(n)]
        if stage.get("switched_at") or done & set(missing):
            self.set(key, "off", "switched_off_by_operator")
            return False
        if not self.advance:
            return False
        try:
            flags.update(self.db, self.state["approved_by"], self.ceiling, dict.fromkeys(missing, True),
                         reason=f"approved activation, stage {key}")  # fmt: skip
        except ConfigError as error:
            self.set(key, "blocked", error.code)
            return False
        stage["switched_at"] = self.now.isoformat()
        self.state["switched"] = sorted(done | set(names))
        return True

    def watch_again(self, key: str, name: str) -> bool:
        """A reverted stage: True when the operator switched it on again; its rules then judge the cycles from now on."""
        if not self.on(name):
            return False
        self.stages[key]["switched_at"] = self.now.isoformat()
        self.set(key, "active", "switched_on_by_operator")
        return True

    def revert(self, key: str, name: str, code: str, evidence: dict[str, Any]) -> None:
        flags.update(self.db, self.state["approved_by"], self.ceiling, {name: False}, reason=f"automatic rollback: {code}")
        self.set(key, "reverted", code, evidence)

    def experiment(self, key: str) -> str | None:
        """Start an approved experiment once. None: it is running; otherwise why not."""
        row = self.db.get(ShadowExperiment, key)
        if row is not None:
            return None if row.status == "running" else f"stopped: {row.stop_reason}"
        if not self.advance:
            return "activation_paused"
        auth = self.state["authorization"]
        try:
            shadow.start(self.db, key=key, sha256=shadow.protocol_sha256(key), observation_start=self.now,
                         data_use_reference=f"{AUTHORIZATION_KEY} v{auth['version']} {auth['sha256'][:16]}",
                         actor=self.state["approved_by"], active=flags.active(self.ceiling, self.db), now=self.now)  # fmt: skip
        except ConfigError as error:
            return error.code
        return None

    # -- stages
    def health(self) -> None:
        from maq_api.services import analysis_schedule
        from maq_core import safety

        schedule, mode = analysis_schedule.load(self.db), modes.load(self.db)
        config = self.ctx.config()
        checks = {
            "broker_locks_closed": safety.BROKER_WRITES_LOCKED
            and not safety.MANUAL_DEMO_WRITES_ENABLED and not safety.AUTO_DEMO_WRITES_ENABLED,
            "schedule_on": bool(schedule["enabled"]) and not mode["dry_run"],
            "daily_limit_within_the_approved_maximum": int(schedule["max_runs_per_day"]) <= analysis_schedule.MT5_RUNS_CAP,
            "risk_configuration_readable": config is not None,
            "disk": not resources.collection_paused(),
        }  # fmt: skip
        failed = [k for k, ok in checks.items() if not ok]
        if failed:
            self.set("health", "blocked", failed[0], checks)
        else:
            self.set("health", "passed", "healthy", checks)

    def parallel_ai(self) -> None:
        stage = self.stages["parallel_ai"]
        if stage["state"] == "reverted" and not self.watch_again("parallel_ai", flags.PARALLEL_AI):
            return
        if not self.passed("health") and not stage.get("switched_at"):
            return
        if not self.switch("parallel_ai", flags.PARALLEL_AI):
            return
        since = datetime.fromisoformat(stage["switched_at"])
        cycles = [c for c in _cycle_rows(self.db, AnalysisRun.started_at >= since, limit=60) if c["mode"] == "parallel"]
        from maq_api.services import analysis_schedule

        problem = parallel_problem(cycles, analysis_schedule.runs_today(self.db, self.now),
                                   int(analysis_schedule.load(self.db)["max_runs_per_day"]))  # fmt: skip
        if "sequential" not in stage:  # the comparison sample, frozen when the stage starts
            stage["sequential"] = cycle_summary(_cycle_rows(self.db, AnalysisRun.started_at < since, limit=100))
        evidence = {"parallel": cycle_summary(cycles), "sequential_before": stage["sequential"],
                    "checkpoint_cycles": PARALLEL_CHECKPOINT,
                    "note": "Different cycles and market hours: a technical comparison of speed, nothing else."}  # fmt: skip
        if problem is not None:
            self.revert("parallel_ai", flags.PARALLEL_AI, problem, evidence)
        elif len(cycles) >= PARALLEL_CHECKPOINT or stage["state"] == "passed":
            self.set("parallel_ai", "passed", "checkpoint_reached", evidence)
        else:
            self.set("parallel_ai", "active", "collecting", evidence)

    def observation(self) -> None:
        if not self.passed("health") and not self.stages["observation"].get("switched_at"):
            return
        if self.switch("observation", flags.SHADOW_PAPER):
            low = resources.collection_paused()
            self.set("observation", "blocked" if low else "active", "low_disk" if low else "observing", resources.view())

    def _run(self, key: str, experiments: Sequence[str], evidence: dict[str, Any]) -> bool:
        for experiment in experiments:
            why = self.experiment(experiment)
            if why is not None:
                self.set(key, "blocked", f"{experiment}: {why}"[:120], evidence)
                return False
        return True

    def a0(self) -> None:
        if self.stages["observation"]["state"] != "active":
            return
        counts = shadow.pair_counts(self.db, shadow.A0_EXPERIMENT)
        evidence = {**counts, "needed": shadow.A0_ACCEPTANCE}
        if counts["pairs_mismatched"]:
            self.set("a0", "blocked", "a0_mismatch", evidence)
        elif self._run("a0", [shadow.A0_EXPERIMENT], evidence):
            done = counts["pairs_evaluable"] >= shadow.A0_ACCEPTANCE
            self.set("a0", "passed" if done else "active", "accepted" if done else "collecting", evidence)

    def entry(self) -> None:
        if self.stages["observation"]["state"] != "active":
            return
        if not self.switch("entry", flags.VERSIONED_ENTRY, flags.LOCAL_PLANS):
            return
        states = self.db.execute(select(AiTradePlan.state, func.count()).where(
            AiTradePlan.experiment_key == shadow.ENTRY_EXPERIMENT).group_by(AiTradePlan.state)).all()  # fmt: skip
        evidence = {"plans": {str(k): int(n) for k, n in states}}
        if self._run("entry", [shadow.ENTRY_EXPERIMENT], evidence):
            self.set("entry", "active", "collecting", evidence)

    def exits(self) -> None:
        if not self.passed("a0"):
            return
        if self.switch("exits", flags.POSITION_MANAGEMENT):
            experiments = [shadow.EXIT_EXPERIMENT, shadow.TRAIL_EXPERIMENT]
            evidence = {k: shadow.pair_counts(self.db, k)["pairs_evaluable"] for k in experiments}
            if self._run("exits", experiments, evidence):
                self.set("exits", "active", "collecting", evidence)

    def intelligence(self) -> None:
        stage = self.stages["intelligence"]
        if stage["state"] == "reverted" and not self.watch_again("intelligence", flags.POSITION_INTELLIGENCE):
            return
        if not self.passed("parallel_ai") and not stage.get("switched_at"):
            return
        if self.stages["observation"]["state"] != "active" and not stage.get("switched_at"):
            return
        if not self.switch("intelligence", flags.POSITION_MANAGEMENT, flags.POSITION_INTELLIGENCE):
            return
        since = datetime.fromisoformat(stage["switched_at"])
        cycles = _cycle_rows(self.db, AnalysisRun.started_at >= since, limit=200)
        asked, plain = [c for c in cycles if c["asked"]], [c for c in cycles if not c["asked"]]
        found = position_advice.rounds(self.db, since)
        found = [r for r in found if r.get("code") != "position_not_open"]  # closed meanwhile: says nothing about the answers
        given = [(a, s) for r in found for a, s in (r.get("answers") or {}).items()]
        usable = sum(s == "ok" for _, s in given)
        evidence = {
            "rounds": len(found), "answers": len(given), "usable": usable,
            "usable_rate": round(usable / len(given), 4) if given else None,
            "usable_by_agent": {a: sum(x == a and s == "ok" for x, s in given) for a in sorted({a for a, _ in given})},
            "with_question": cycle_summary(asked), "without_question": cycle_summary(plain),
            "added_usd_today": round(position_advice.added_today(self.db, self.now), 4),
            "added_usd_limit_per_day": position_advice.MAX_ADDED_USD_PER_DAY,
        }  # fmt: skip
        problem = _low_valid_rate(asked[:RECENT_CYCLES])
        if problem is not None:
            self.revert("intelligence", flags.POSITION_INTELLIGENCE, problem, evidence)
            return
        every = evidence["usable_by_agent"]
        ready = (len(found) >= MANAGEMENT_ROUNDS and (evidence["usable_rate"] or 0) >= MIN_MANAGEMENT_RATE
                 and len(every) >= 4 and all(every.values()))  # fmt: skip
        if ready or stage["state"] == "passed":
            self.set("intelligence", "passed", "accepted", evidence)
        else:
            self.set("intelligence", "active", "collecting", evidence)

    def management_ai(self) -> None:
        if not self.passed("intelligence", "a0"):
            return
        evidence = shadow.pair_counts(self.db, shadow.AI_EXPERIMENT)
        if self._run("management_ai", [shadow.AI_EXPERIMENT], evidence):
            self.set("management_ai", "active", "collecting", evidence)

    def scheduler(self) -> None:
        stage = self.stages["scheduler"]
        measured = modes.state(self.db).get("state_measure") or {}
        starts, skipped = int(measured.get("gate_starts") or 0), sum((measured.get("would_skip") or {}).values())
        share = round(skipped / starts, 4) if starts else None
        evidence = {"measured_since": measured.get("since"), "gate_starts": starts, "would_skip": measured.get("would_skip") or {},
                    "would_ask": measured.get("would_ask") or {}, "skip_share": share,
                    "needed_starts": SCHEDULER_STARTS}  # fmt: skip
        if flags.STATE_SCHEDULER not in self.ceiling:  # AF21-10: the host allows the measurement only
            self.set("scheduler", "active", "measurement_only", evidence)
            return
        if stage.get("switched_at"):
            if self.switch("scheduler", flags.STATE_SCHEDULER):
                self.set("scheduler", "passed", "active_skips_only", evidence)
            return
        if not self.passed("health"):
            return
        if starts < SCHEDULER_STARTS:
            self.set("scheduler", "active", "measuring", evidence)
        elif share is not None and share > SCHEDULER_MAX_SKIP:
            self.set("scheduler", "blocked", "would_skip_too_much", evidence)
        elif not self.passed("parallel_ai", "intelligence"):
            self.set("scheduler", "active", "measured_waiting_for_earlier_stages", evidence)
        elif self.now - datetime.fromisoformat(self.stages["parallel_ai"]["since"]) < timedelta(hours=SCHEDULER_HOURS):
            self.set("scheduler", "active", "measured_waiting_time", evidence)
        elif self.switch("scheduler", flags.STATE_SCHEDULER):
            self.set("scheduler", "passed", "active_skips_only", evidence)

    def s0(self) -> None:
        stage = self.stages["s0"]
        if stage["state"] in ("passed", "failed") and stage["code"] == "finished":
            return
        if self.stages["observation"]["state"] != "active":
            return
        if not self.switch("s0", flags.SCALPING_S0):
            return
        result = s0.acceptance(s0_hours(self.db))
        state = {"collecting": "active"}.get(result["status"], result["status"])
        if result["complete_days"] >= s0.MAX_TRADING_DAYS:
            flags.update(self.db, self.state["approved_by"], self.ceiling, {flags.SCALPING_S0: False},
                         reason="S0 finished its maximum time")  # fmt: skip
            self.set("s0", state if state != "active" else "failed", "finished", result)
        else:
            self.set("s0", state, "measuring", result)

    def s1(self) -> None:
        gates = s1_gates(self.db, self.ceiling, self.stages, self.ctx)
        open_gates = [g["key"] for g in gates if not g["ok"]]
        # with every gate met the experiment still needs a released plan source: ``shadow.NOT_STARTABLE`` is code
        self.set("s1", "blocked", open_gates[0] if open_gates else "not_released", {"gates": gates, "open": len(open_gates)})

    def checkpoints(self) -> None:
        since = datetime.fromisoformat(self.state["approved_at"])
        cycles = int(self.db.scalar(select(func.count(AnalysisRun.id)).where(
            AnalysisRun.simulated.is_(False), AnalysisRun.instrument == INSTRUMENT, AnalysisRun.started_at >= since)) or 0)  # fmt: skip
        days = int(((self.stages["s0"].get("evidence") or {}).get("complete_days")) or 0)
        reached = {"ten_cycles": cycles >= PARALLEL_CHECKPOINT, "first_complete_session": days >= 1, "five_trading_days": days >= 5}
        stored = dict(self.state.get("checkpoints") or {})
        for name, ok in reached.items():
            if ok and name not in stored:
                report = summary(self.db, since, self.now)
                plans.add_event(self.db, "measurement", f"checkpoint:{name}", "checkpoint", self.now, report)
                stored[name] = self.now.isoformat()
                self.changed = True
        self.state["checkpoints"] = stored

    def run(self) -> bool:
        order: tuple[Callable[[], None], ...] = (
            self.health, self.parallel_ai, self.observation, self.a0, self.entry, self.exits, self.intelligence,
            self.management_ai, self.scheduler, self.s0, self.s1, self.checkpoints,
        )  # fmt: skip
        for step in order:
            before = {k: dict(v) for k, v in self.stages.items()}
            try:
                with self.db.begin_nested():
                    step()
            except Exception:  # one stage never stops the rollback rule of another; it is tried again next time
                self.stages = before
                log.exception("activation stage %s failed; the other stages go on", getattr(step, "__name__", step))
        _save(self.db, {**self.state, "stages": self.stages, "checked_at": self.now.isoformat()})
        return self.changed


def tick(ctx: Any, now: datetime | None = None) -> bool:
    """One pass; True when a stage changed. Nothing happens without an approval, and a stopped one stays stopped."""
    if not ctx.settings.fusion2_capabilities:
        return False
    now = now or datetime.now(UTC)
    with ctx.database.session() as db:
        state = load(db, lock=True)
        if state.get("status") not in ("running", "paused"):
            return False
        flags.lock(db)  # before the audit chain, like every other writer of the switches
        changed = Tick(ctx, db, state, now).run()
    return enforce_limits(ctx, now) or changed


def enforce_limits(ctx: Any, now: datetime) -> bool:
    """Stop an experiment at its protocol's time limit. Its own transaction: an experiment row comes before the audit."""
    with ctx.database.session() as db:
        old = [r.key for r in db.scalars(select(ShadowExperiment).where(ShadowExperiment.status == "running"))
               if now - r.observation_start > timedelta(days=shadow.MAX_DAYS.get(r.key, 180))]  # fmt: skip
        stopped = 0
        for key in old:
            stopped += shadow.stop(db, key, None, "automatic: the protocol's time limit", now)
        return stopped > 0


# ---------------------------------------------------------------- scalping S1
def s1_gates(db: Session, ceiling: frozenset[str], stages: Mapping[str, Any], ctx: Any) -> list[dict[str, Any]]:
    """The 15 conditions of the directive, each from a measured or coded fact."""
    from maq_core import safety

    def stage(key: str) -> str:
        return str((stages.get(key) or {}).get("state"))

    entered = dict(db.execute(select(AiTradePlan.state, func.count()).where(
        AiTradePlan.experiment_key == shadow.ENTRY_EXPERIMENT).group_by(AiTradePlan.state)).all())  # fmt: skip
    ended = sum(int(entered.get(s) or 0) for s in ("EXECUTED", "EXPIRED", "REJECTED", "INVALIDATED", "CANCELLED"))
    active = flags.active(ceiling, db)
    config = ctx.config()
    commission = float(config.risk.sizing.commission_per_lot) if config is not None else None
    costs = shadow.PROTOCOLS[shadow.SCALP_EXPERIMENT]["costs"]
    measured = stage("s0") == "passed"
    gates: list[tuple[str, str, bool, str]] = [
        ("data_use", "Data use approved", cv.active(db, AUTHORIZATION_KIND, AUTHORIZATION_KEY) is not None, ""),
        ("s0_accepted", "S0 limits met", measured, "needs 10 complete trading days"),
        ("entry_semantics", "MARKET / LIMIT semantics in use", flags.VERSIONED_ENTRY in active, ""),
        ("plan_lifecycle", "Local plans finished without a defect", int(entered.get("EXECUTED") or 0) >= 5 and ended >= 10,
         "needs 10 finished plans, 5 of them executed"),
        ("executable_prices", "Fills only at observed executable prices", True, "by construction"),
        ("cost_assumptions", "Commission and slippage documented",
         bool(costs["commission_per_lot_round_trip"] and costs["slippage_price_per_side"]), "assumptions, not broker evidence"),
        ("cost_aware_risk", "Risk check includes these costs", bool(commission),
         "the running risk configuration has a commission of 0"),
        ("isolated_ledger", "Isolated virtual ledger", flags.SHADOW_PAPER in active, ""),
        ("emergency_stop", "Emergency stop verified", True, "automated test"),
        ("no_broker_route", "No broker route", bool(safety.BROKER_WRITES_LOCKED), ""),
        ("no_extra_calls", "No additional paid AI request", True, "no separate scalping call exists"),
        ("frozen_protocol", "Protocol frozen", True, shadow.protocol_sha256(shadow.SCALP_EXPERIMENT)[:12]),
        ("resources", "Enough server resources", not resources.collection_paused(), ""),
        ("plan_source", "A structured scalping plan source", False,
         "the AI gives M15 Intraday plans; asking for scalping plans would change every baseline request or take cycles "
         "from it, and needs an operator decision"),
        ("no_tick_dependency", "No dependency on missing tick data", measured, "judged with S0"),
    ]  # fmt: skip
    return [{"key": k, "label": label, "ok": ok, "note": note} for k, label, ok, note in gates]


# ---------------------------------------------------------------- reporting
def summary(db: Session, since: datetime, now: datetime) -> dict[str, Any]:
    """The operational report of one checkpoint: counts and measured speed and cost. No financial conclusion."""
    from maq_api.db.models import SignalPaperTrade

    cycles = _cycle_rows(db, AnalysisRun.started_at >= since, limit=500)
    advice = Counter(str(a or "no_consensus") for a in db.scalars(select(Fusion2Event.details["action"].as_string()).where(
        Fusion2Event.event == "management_advice", Fusion2Event.at >= since)))  # fmt: skip
    trades = db.execute(select(SignalPaperTrade.status, func.count()).where(
        SignalPaperTrade.engine == "mt5", SignalPaperTrade.opened_at >= since).group_by(SignalPaperTrade.status)).all()  # fmt: skip
    return {
        "since": since.isoformat(), "at": now.isoformat(),
        "parallel": cycle_summary([c for c in cycles if c["mode"] == "parallel"]),
        "sequential": cycle_summary([c for c in cycles if c["mode"] != "parallel"]),
        "ai_cost_usd": round(sum(c["cost"] for c in cycles), 4),
        "paper_trades": {str(k): int(n) for k, n in trades},
        "management_rounds": dict(advice),
        "experiments": {k: {"status": r.status, **shadow.pair_counts(db, k)}
                        for k in shadow.PROTOCOLS if (r := db.get(ShadowExperiment, k)) is not None},
        "plans": {str(k): int(n) for k, n in db.execute(select(AiTradePlan.state, func.count())
                                                        .group_by(AiTradePlan.state)).all()},
        "resources": resources.view(), "financial_conclusion": "none: evidence is still being collected",
    }  # fmt: skip


def view(ctx: Any, db: Session) -> dict[str, Any]:
    state = load(db)
    stages = state.get("stages") or {}
    ceiling = ctx.settings.fusion2_capabilities
    reports = db.scalars(select(Fusion2Event).where(Fusion2Event.entity_kind == "measurement",
                                                    Fusion2Event.event == "checkpoint").order_by(Fusion2Event.id))  # fmt: skip
    return {
        "status": state.get("status") or "not_approved", "plan": plan(), "plan_sha256": plan_sha256(),
        "approved_at": state.get("approved_at"), "checked_at": state.get("checked_at"),
        "authorization": state.get("authorization"), "server_ready": flags.BY_NAME.keys() <= ceiling,
        "stages": [{**s, "state": "waiting", "code": "not_approved", "since": None, "evidence": None,
                    **{k: v for k, v in (stages.get(s["key"]) or {}).items() if k != "sequential"}} for s in STAGES],
        "s1_gates": s1_gates(db, ceiling, stages, ctx),
        "checkpoints": [{"name": e.entity_id.partition(":")[2], "at": e.at.isoformat(), "report": e.details} for e in reports],
        "resources": resources.view(),
    }  # fmt: skip
