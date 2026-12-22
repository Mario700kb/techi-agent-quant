"""Scheduled real AI analysis (operator decision 2026-11-18; ADR-0018 Amendment 3).

Until now every real analysis needed a request and a one-time confirmation. The operator asked
for analyses every 15-20 minutes, configurable from the dashboard. The schedule keeps every
other gate:

* **Off by default.** Turning it on needs the admin reauth; that act is the cost confirmation
  for the scheduled runs (recorded, audited). Turning it off takes effect at once.
* **Within the same limits.** The server ceiling and the panel switch for real analysis, each AI
  account's daily limit, plus ``max_runs_per_day`` for scheduled runs. One analysis at a time.
* **Same path as a manual run.** ``AnalysisService.create`` -> ``confirm`` -> ``submit``, with
  fresh DEMO data (``market_context`` refuses a stale or closed market: the run is skipped).
  Every scheduled request is marked (``idempotency_key`` ``sched-...``, provenance ``trigger``).
* **Rotation.** Each due cycle runs the configured instruments one after another; the next
  cycle starts ``interval_minutes`` after the previous one started.
* **Two profiles (crypto plan phase 0, 2026-11-22).** ``mt5`` (the original keys, unchanged)
  and ``binance_spot`` (its own config, state, daily count and request prefix ``schedc-``).
  Each profile only takes its own market's instruments. One analysis at a time stays global,
  and a kill switch (global, or the engine's own) skips that profile without any AI call.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRequest, DashboardSetting
from maq_api.services.ai_accounts import ConfigError
from maq_api.status import EventCategory, Severity

log = logging.getLogger(__name__)

CONFIG_KEY = "analysis_schedule"
STATE_KEY = "analysis_schedule_state"
MIN_INTERVAL, MAX_INTERVAL = 15, 240
MAX_RUNS_CAP = 200
MAX_PER_HOUR = 3  # MT5, FIXED_INTERVAL; the other modes: ``scheduling.settings.MAX_CYCLES_CAP``
# operator decisions 2026-12-17 (44), 2026-12-21 (54) and 2026-12-21 evening (the daily maximum is chosen in the dashboard,
# 1 to 100): a hard limit a day; a higher stored value counts as 100. The hourly maximum (3) is unchanged, so at most
# MAX_PER_HOUR x MT5_HOURS_OPEN runs can start on a trading day whatever is chosen.
MT5_RUNS_CAP = 100
MT5_HOURS_OPEN = 23  # XAUUSD trades 23 hours a day (the daily break is one hour)
#: the fewest priced calls of the last 7 days from which a cost per call is estimated for the budget check
MIN_PRICED_CALLS = 3
KEY_PREFIX = "sched-"


@dataclass(frozen=True)
class Profile:
    name: str  # the engine: "mt5" | "binance_spot"
    config_key: str
    state_key: str
    key_prefix: str
    label: str
    runs_cap: int = MAX_RUNS_CAP


MT5_PROFILE = Profile("mt5", CONFIG_KEY, STATE_KEY, KEY_PREFIX, "MT5", MT5_RUNS_CAP)
CRYPTO_PROFILE = Profile("binance_spot", "analysis_schedule_crypto",
                         "analysis_schedule_crypto_state", "schedc-", "Binance crypto")  # fmt: skip
PROFILES = {p.name: p for p in (MT5_PROFILE, CRYPTO_PROFILE)}

DEFAULTS: dict[str, Any] = {"enabled": False, "interval_minutes": 15, "instruments": [],
                            "timeframe": "M15", "agents": [], "max_runs_per_day": 40}  # fmt: skip


def _now() -> datetime:
    return datetime.now(UTC)


def _get(db: Session, key: str) -> dict[str, Any]:
    row = db.get(DashboardSetting, key)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


def _put(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(DashboardSetting, key)
    if row is None:
        db.add(DashboardSetting(key=key, value=value))
    else:
        row.value = value


def load(db: Session, profile: Profile = MT5_PROFILE) -> dict[str, Any]:
    config = {**DEFAULTS, **_get(db, profile.config_key)}
    config["max_runs_per_day"] = min(int(config["max_runs_per_day"]), profile.runs_cap)
    return config


def runs_today(db: Session, now: datetime | None = None, profile: Profile = MT5_PROFILE) -> int:
    start = (now or _now()).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.count(AnalysisRequest.id)).where(
        AnalysisRequest.idempotency_key.like(f"{profile.key_prefix}%"),
        AnalysisRequest.created_at >= start)) or 0)  # fmt: skip


def starts_after(db: Session, since: datetime, profile: Profile = MT5_PROFILE) -> list[datetime]:
    """When the scheduled requests after ``since`` were created (the database, not the state of a scheduler mode)."""
    found = db.scalars(select(AnalysisRequest.created_at).where(
        AnalysisRequest.idempotency_key.like(f"{profile.key_prefix}%"), AnalysisRequest.created_at > since))  # fmt: skip
    return [at if at.tzinfo else at.replace(tzinfo=UTC) for at in found if at is not None]


def planned_runs(db: Session, now: datetime | None = None, profile: Profile = MT5_PROFILE) -> int:
    """Scheduled runs that can still start today (UTC) for ``profile``: at most what is left of
    ``max_runs_per_day``, and at most the queued instruments plus one run per instrument for every
    cycle still due before midnight UTC. 0 when the schedule is off. Closed markets and stale data
    are not predicted, so this is an upper bound (it may reserve more than is finally used)."""
    now = now or _now()
    config = load(db, profile)
    instruments = len(config["instruments"])
    if not config["enabled"] or instruments == 0:
        return 0
    left = max(0, int(config["max_runs_per_day"]) - runs_today(db, now, profile))
    state = _get(db, profile.state_key)
    queued = len(state.get("queue") or [])
    due = datetime.fromisoformat(state["next_run_at"]) if state.get("next_run_at") else now
    due = max(due, now)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if profile is MT5_PROFILE:  # v03.5.0: EVENT_DRIVEN / ADAPTIVE_HYBRID bound their own starts
        from maq_api.scheduling.runtime import planned_runs as mode_planned

        bound = mode_planned(db, now, left)
        if bound is not None:
            return bound
    interval = timedelta(minutes=int(config["interval_minutes"]))
    cycles = 0 if due >= midnight else (midnight - due - timedelta(microseconds=1)) // interval + 1
    return min(left, queued + cycles * instruments)


def reserved_calls(db: Session, now: datetime | None = None) -> dict[str, int]:
    """v03.4.8 (S-02): agent id -> calls its AI account keeps today for the scheduled runs still
    planned (every profile that is on). A manual or other non-scheduled run may only use what is
    left of the account's ``daily_call_limit`` after this reserve, so it can never starve the
    schedule. The limits themselves are unchanged: nothing here allows a single extra call."""
    out: dict[str, int] = {}
    for profile in PROFILES.values():
        planned = planned_runs(db, now, profile)
        if planned <= 0:
            continue
        for agent in dict.fromkeys(load(db, profile)["agents"]):
            out[str(agent)] = out.get(str(agent), 0) + planned
    return out


def view(db: Session, paid_enabled: bool, profile: Profile = MT5_PROFILE,
         instruments: list[str] | None = None) -> dict[str, Any]:  # fmt: skip
    config, state = load(db, profile), _get(db, profile.state_key)
    foreign: list[str] = []
    if instruments is not None:  # stored before the split (phase 0): shown as dropped, never run
        foreign = [i for i in config["instruments"] if i not in instruments]
        config = {**config, "instruments": [i for i in config["instruments"] if i in instruments]}
    return {"profile": profile.name, "label": profile.label, "config": config, "state": state,
            "dropped_instruments": foreign,
            "runs_today": runs_today(db, profile=profile), "paid_analysis_enabled": paid_enabled,
            "instruments": instruments,
            "limits": {"min_interval": MIN_INTERVAL, "max_interval": MAX_INTERVAL,
                       "max_runs_cap": profile.runs_cap,
                       **({"max_per_hour": MAX_PER_HOUR, "reachable_per_day": MAX_PER_HOUR * MT5_HOURS_OPEN}
                          if profile is MT5_PROFILE else {})}}  # fmt: skip


def shared_runs(db: Session, profile: Profile) -> dict[str, int]:
    """Agent -> the daily maximum of the OTHER schedule profiles that are on and call it: they draw on the same account."""
    out: dict[str, int] = {}
    for other in PROFILES.values():
        if other is profile:
            continue
        config = load(db, other)
        if config["enabled"]:
            for agent in dict.fromkeys(config["agents"] or []):
                out[str(agent)] = out.get(str(agent), 0) + int(config["max_runs_per_day"])
    return out


def quota_problems(facts: dict[str, dict[str, Any]], agents: list[str], runs: int,
                   shared: dict[str, int] | None = None) -> dict[str, dict[str, str]]:  # fmt: skip
    """Agent -> {code, message} for every chosen agent that cannot take ``runs`` scheduled runs a day (one call each)
    plus the runs the other schedule profiles keep on the same account (``shared``).
    The dashboard applies the same rule to its draft (``scheduleQuota`` in AiProviders.tsx): keep the two in step.

    * ``agent_not_ready``: NVIDIA without an enabled account (no other transport exists for it);
    * ``agent_limit_too_low``: the account's daily call limit is below ``runs``;
    * ``agent_budget_too_low``: the model's daily USD budget is below ``runs`` x the estimated cost of one call (the
      mean of the last 7 days' priced calls; no estimate from fewer than ``MIN_PRICED_CALLS``)."""
    out: dict[str, dict[str, str]] = {}
    for agent in agents:
        f = facts.get(agent) or {}
        need = runs + int((shared or {}).get(agent, 0))
        if not f.get("account"):
            if agent == "nvidia":
                out[agent] = {"code": "agent_not_ready",
                              "message": "enable the NVIDIA account first (Settings → AI Providers)"}  # fmt: skip
            continue
        limit = f.get("daily_call_limit")
        if limit is not None and int(limit) < need:
            out[agent] = {"code": "agent_limit_too_low", "message": (
                f"raise the {agent} account's daily limit to at least {need} first (now {limit}): without calls left, it would be left out of the later analyses of the day")}  # fmt: skip
            continue
        budget, per_call = f.get("daily_budget_usd"), f.get("per_call_usd")
        if budget is not None and per_call is not None and per_call * need > float(budget):
            covers = int(float(budget) / per_call + 1e-9) if per_call > 0 else need
            out[agent] = {"code": "agent_budget_too_low", "message": (
                f"the {agent} model's daily budget of {float(budget):.2f} USD covers about {covers} run(s) at {per_call:.4f} USD a call (last 7 days); {need} need about {per_call * need:.2f} USD: raise the budget in AI Models or lower the daily maximum")}  # fmt: skip
    return out


def validate(changes: dict[str, Any], *, instruments: list[str], timeframes: list[str],
             agents: list[str], runs_cap: int = MAX_RUNS_CAP) -> dict[str, Any]:  # fmt: skip
    clean: dict[str, Any] = {}
    if "enabled" in changes and changes["enabled"] is not None:
        clean["enabled"] = bool(changes["enabled"])
    if changes.get("interval_minutes") is not None:
        value = int(changes["interval_minutes"])
        if not MIN_INTERVAL <= value <= MAX_INTERVAL:
            raise ConfigError(422, "invalid_interval",
                              f"{MIN_INTERVAL} to {MAX_INTERVAL} minutes", "interval_minutes")  # fmt: skip
        clean["interval_minutes"] = value
    if changes.get("instruments") is not None:
        chosen = list(dict.fromkeys(str(i).upper() for i in changes["instruments"]))
        unknown = [i for i in chosen if i not in instruments]
        if not chosen or unknown:
            raise ConfigError(422, "invalid_instruments", "choose one or more monitored "
                              "instruments" + (f" (unknown: {', '.join(unknown)})" if unknown else ""),
                              "instruments")  # fmt: skip
        clean["instruments"] = chosen
    if changes.get("timeframe") is not None:
        if changes["timeframe"] not in timeframes:
            raise ConfigError(422, "invalid_timeframe", "not an analysis timeframe", "timeframe")
        clean["timeframe"] = changes["timeframe"]
    if changes.get("agents") is not None:
        chosen = list(dict.fromkeys(str(a) for a in changes["agents"]))
        if not chosen or any(a not in agents for a in chosen):
            raise ConfigError(422, "invalid_agents", "choose one or more research agents", "agents")
        clean["agents"] = chosen
    if changes.get("max_runs_per_day") is not None:
        value = int(changes["max_runs_per_day"])
        if not 1 <= value <= runs_cap:
            raise ConfigError(422, "invalid_max_runs", f"1 to {runs_cap} a day",
                              "max_runs_per_day")  # fmt: skip
        clean["max_runs_per_day"] = value
    return clean


def update(db: Session, actor: str, clean: dict[str, Any], *, paid_allowed: bool,
           profile: Profile = MT5_PROFILE, allowed: list[str] | None = None) -> dict[str, Any]:  # fmt: skip
    from maq_api.security import audit

    before = load(db, profile)
    after = {**before, **clean}
    if allowed is not None:  # instruments of the other market stored before the split: dropped
        after["instruments"] = [i for i in after["instruments"] if i in allowed]
    if after["enabled"] and not before["enabled"]:
        if not paid_allowed:
            raise ConfigError(409, "server_disabled", "the server does not allow paid analysis",
                              "enabled")  # fmt: skip
        if not after["instruments"] or not after["agents"]:
            raise ConfigError(409, "incomplete", "choose instruments and agents first", "enabled")
        after["enabled_by"], after["enabled_at"] = actor, _now().isoformat()
    after["updated_by"], after["updated_at"] = actor, _now().isoformat()
    _put(db, profile.config_key, after)
    if after["enabled"] != before["enabled"]:
        kept = {k: v for k, v in _get(db, profile.state_key).items() if k != "last_cause"}  # a new episode
        _put(db, profile.state_key, {**kept, "next_run_at": _now().isoformat()
                                     if after["enabled"] else None, "queue": []})  # fmt: skip
    elif after["enabled"] and after["interval_minutes"] != before["interval_minutes"]:
        _reschedule(db, before["interval_minutes"], after["interval_minutes"], profile)
    action = ("config.analysis_schedule_enabled" if after["enabled"] and not before["enabled"]
              else "config.analysis_schedule_disabled" if before["enabled"] and not after["enabled"]
              else "config.analysis_schedule_updated")  # fmt: skip
    audit.append(db, action=action, target_type="analysis", target_id=profile.config_key,
                 actor=actor, severity="warning" if action.endswith("enabled") else "info",
                 summary=f"scheduled analysis ({profile.label}): every {after['interval_minutes']} min, "
                 f"{', '.join(after['instruments']) or '-'} {after['timeframe']}, "
                 f"{'ON' if after['enabled'] else 'OFF'}",
                 details={k: after[k] for k in DEFAULTS})  # fmt: skip
    return after


def _reschedule(db: Session, old_minutes: int, new_minutes: int,
                profile: Profile = MT5_PROFILE) -> None:  # fmt: skip
    """A new interval applies to the planned cycle at once (found live 2026-11-19: 61 -> 20 min
    left the next run 61 min after the last one). A retry planned earlier (stale data, a closed
    market) is kept."""
    state = _get(db, profile.state_key)
    started, due = state.get("cycle_started_at"), state.get("next_run_at")
    if state.get("queue") or not started or not due:
        return
    start = datetime.fromisoformat(started)
    if datetime.fromisoformat(due) < start + timedelta(minutes=old_minutes) - timedelta(seconds=1):
        return  # a retry, not the interval
    new_due = max(start + timedelta(minutes=new_minutes), _now())
    _put(db, profile.state_key, {**state, "next_run_at": new_due.isoformat()})


class AnalysisScheduler:
    """Starts due scheduled runs; ``tick`` is called every ~20 s by the app."""

    def __init__(self, context: Any) -> None:
        from maq_api.scheduling.runtime import ModeRunner

        self.ctx = context
        self._profile = MT5_PROFILE  # the profile the current tick works on
        self.modes = ModeRunner(self)  # v03.5.0: EVENT_DRIVEN / ADAPTIVE_HYBRID (MT5 only)

    def _state(self, db: Session, **changes: Any) -> None:
        key = self._profile.state_key
        _put(db, key, {**_get(db, key), **changes})

    def _outcome(self, db: Session, result: str, now: datetime, *, repeat: bool = True,
                 warning: bool = False, cause: str | None = None, **changes: Any) -> None:  # fmt: skip
        """Store the result and keep it in the event history (``last_result`` is overwritten).

        With ``repeat=False`` an unchanged result is not recorded again (checked every 20 s). ``cause`` names the
        result without its changing parts (ages, times): the same cause as last time is not recorded again.
        """
        before = _get(db, self._profile.state_key)
        if cause is not None or before.get("last_cause"):  # FIXED_INTERVAL keeps its earlier state keys
            changes["last_cause"] = cause
        self._state(db, last_result=result[:300], last_checked_at=now.isoformat(), **changes)
        same = cause == before.get("last_cause") if cause is not None else (
            not repeat and result[:300] == before.get("last_result"))  # fmt: skip
        if not same:
            self.ctx.recorder.record(db, EventCategory.ANALYSIS,
                                     Severity.WARNING if warning else Severity.INFO,
                                     "analysis_schedule_skipped",
                                     f"scheduled analysis ({self._profile.label}): {result}"[:500])  # fmt: skip

    def record_failure(self, error: Exception) -> None:
        """An unexpected error in a tick: visible in the card and the events, not only the log."""
        now = _now()
        try:
            with self.ctx.database.session() as db:
                self._outcome(db, f"error: {type(error).__name__} (see the api log)", now,
                              repeat=False, warning=True)  # fmt: skip
        except Exception:
            log.exception("could not record the scheduled analysis error")

    async def tick(self, now: datetime | None = None) -> str:
        """Both profiles in turn (MT5 first); returns the MT5 profile's result."""
        self._profile = MT5_PROFILE
        result = await self._tick(now)
        try:  # v03.5.0: AI contexts of finished runs; nothing unless context_enabled
            await self.modes.after_tick(now or _now())
        except Exception:
            log.exception("AI context pass failed")
        self._profile = CRYPTO_PROFILE
        try:
            await self._tick(now)
        except Exception as error:  # the crypto profile never stops the MT5 one
            log.exception("crypto scheduled analysis tick failed")
            self.record_failure(error)
        finally:
            self._profile = MT5_PROFILE
        return result

    async def tick_profile(self, name: str, now: datetime | None = None) -> str:
        self._profile = PROFILES[name]
        try:
            return await self._tick(now)
        finally:
            self._profile = MT5_PROFILE

    @staticmethod
    def _context_enabled(db: Session, given: bool | None) -> bool:
        if given is not None:
            return given
        from maq_api.scheduling import settings as scheduler_modes

        return bool(scheduler_modes.stored(db).get("context_enabled"))

    async def _tick(self, now: datetime | None = None) -> str:
        ctx, service = self.ctx, self.ctx.analysis
        now = now or _now()
        profile = self._profile
        with ctx.database.session() as db:
            config, state = load(db, profile), _get(db, profile.state_key)
            if not config["enabled"]:
                return "off"
            from maq_api.services.engine_guard import halted

            halt = halted(profile.name)
            if halt is not None:  # crypto plan phase 0: a stopped engine costs nothing
                self._outcome(db, f"skipped: {halt.reason()} (no AI call)", now, repeat=False)
                return "halted"
            if not service.paid_enabled:
                self._outcome(db, "skipped: real AI analysis is off", now, repeat=False)
                return "paid_off"
            hand_off = False
            if profile is MT5_PROFILE:  # v03.5.0: FIXED_INTERVAL (default) continues below
                from maq_api.scheduling import settings as scheduler_modes

                hand_off = scheduler_modes.mode(db) is not scheduler_modes.Mode.FIXED_INTERVAL
            if not hand_off:
                if service.active(db) is not None:
                    return "busy"
                queue = list(state.get("queue") or [])
                due = (
                    datetime.fromisoformat(state["next_run_at"])
                    if state.get("next_run_at")
                    else now
                )
                if not queue:
                    if now < due:
                        return "waiting"
                    queue = list(config["instruments"])
                    self._state(db, queue=queue, cycle_started_at=now.isoformat(),
                                next_run_at=(now + timedelta(minutes=config["interval_minutes"])).isoformat())  # fmt: skip
                if runs_today(db, now, profile) >= config["max_runs_per_day"]:
                    self._outcome(db, f"skipped: {config['max_runs_per_day']} scheduled runs today "
                                  "(the daily maximum)", now, repeat=False, queue=[])  # fmt: skip
                    return "max_runs"
                if profile is MT5_PROFILE and len(starts_after(db, now - timedelta(hours=1), profile)) >= MAX_PER_HOUR:
                    self._state(db, queue=queue)  # it waits for the next tick that has room
                    self._outcome(db, f"waiting: {MAX_PER_HOUR} scheduled runs in the last hour (the hourly maximum)",
                                  now, repeat=False)  # fmt: skip
                    return "max_per_hour"
                # A closed market (weekend, holiday, the metals' daily break) is not a failed run:
                # skip it without any call, and when nothing is open, restart at the reopening.
                from maq_api.services.freshness import Freshness

                closed: list[tuple[str, datetime | None]] = []
                instrument = None
                while queue:
                    candidate = queue.pop(0)
                    if service.market_for(candidate)[0] != profile.name:
                        continue  # never run another market's instrument (stale config, phase 0)
                    verdict = service.verdict(candidate, now=now)  # MT5 or Binance (Phase 3.5)
                    if verdict.state is Freshness.MARKET_CLOSED:
                        closed.append((candidate, verdict.session.opens_at))
                        continue
                    instrument = candidate
                    break
                if instrument is None and not closed:
                    self._outcome(db, f"skipped: no {profile.label} instrument in this schedule "
                                  "(no AI call)", now, repeat=False, queue=[])  # fmt: skip
                    return "no_instrument"
                if instrument is None:
                    reopen = min((at for _, at in closed if at is not None), default=None)
                    retry = max(reopen or now + timedelta(minutes=5), now + timedelta(minutes=1))
                    names = ", ".join(name for name, _ in closed)
                    self._outcome(db, f"waiting: market closed for {names}; next try {retry:%H:%M} UTC "
                                  "(no AI call)", now, queue=[], next_run_at=retry.isoformat())  # fmt: skip
                    return "market_closed"
                self._state(db, queue=queue)
        if hand_off:
            return await self.modes.tick(config, now)
        assert instrument is not None
        return await self._start(instrument, config, now)

    @staticmethod
    def _cause(tried: str | None, instrument: str, error: Exception) -> str | None:
        """A mode's trigger is tried again every 20 s while its reason lasts: one event, not one per try (A04-01).
        ``tried`` names that trigger (None = FIXED_INTERVAL: every refusal is recorded)."""
        if tried is None:
            return None
        return f"{tried}|{instrument}|{re.sub(r'[0-9]+', '#', str(error))}"[:300]

    def market_closed(self, instrument: str, now: datetime) -> bool:
        """A closed market stops a mode's start before any gateway read, as FIXED_INTERVAL does (A04-01). A
        periodic run stays due and starts after the reopening; an event trigger keeps its own retry budget and is
        dropped as after any other refusal."""
        from maq_api.services.freshness import Freshness

        verdict = self.ctx.analysis.verdict(instrument, now=now)
        if verdict.state is not Freshness.MARKET_CLOSED and (verdict.current or verdict.session.state != "closed"):
            return False  # a closed session with a stale quote (link down at the weekend) is closed as well
        opens = verdict.session.opens_at
        retry = max(opens or now + timedelta(minutes=5), now + timedelta(minutes=1))
        with self.ctx.database.session() as db:
            self._outcome(db, f"waiting: market closed for {instrument}; next try {retry:%H:%M} UTC (no AI call)", now,
                          cause=f"market_closed|{instrument}|{(opens or now.date()).isoformat()}")  # fmt: skip
        return True

    async def _start(self, instrument: str, config: dict[str, Any], now: datetime,
                     trigger: dict[str, Any] | None = None,
                     context_enabled: bool | None = None, tried: str | None = None) -> str:  # fmt: skip
        profile = self._profile
        from maq_api.routes.operator import analysis_preferences
        from maq_api.services.analysis import AnalysisError

        ctx, service = self.ctx, self.ctx.analysis
        try:
            market = await service.market_context(instrument, config["timeframe"], "research")
        except AnalysisError as error:  # stale data, no gateway: skip, no cost; retry in 5 min
            with ctx.database.session() as db:
                state = _get(db, profile.state_key)
                retry = now + timedelta(minutes=5)
                due = state.get("next_run_at")
                if not state.get("queue") and (due is None or datetime.fromisoformat(due) > retry):
                    self._state(db, next_run_at=retry.isoformat())
                self._outcome(db, f"skipped {instrument}: {error}", now, warning=True,
                              cause=self._cause(tried, instrument, error))  # fmt: skip
            return "skipped"
        with ctx.database.session() as db:
            try:
                request, code = service.create(
                    db, instrument=instrument, timeframe=config["timeframe"], mode="research",
                    agents=config["agents"], cost_per_call=analysis_preferences(db).cost_per_call_usd,
                    idempotency_key=f"{profile.key_prefix}{uuid.uuid4().hex[:24]}", scheduled=True,
                )  # fmt: skip
                assert code is not None
                request = service.confirm(db, request.id, code=code, acknowledge_costs=True,
                                          scheduled=True)  # fmt: skip
                request.provenance = {**(request.provenance or {}), "trigger": {
                    "kind": "schedule", "profile": profile.name,
                    "interval_minutes": config["interval_minutes"],
                    "enabled_by": config.get("enabled_by"), "enabled_at": config.get("enabled_at")}}  # fmt: skip
                if trigger is not None:  # v03.5.0: the scanner event / periodic run behind it
                    request.provenance["trigger"]["scheduler_mode"] = trigger
                if profile is MT5_PROFILE and self._context_enabled(db, context_enabled):
                    from maq_api.scheduling.runtime import features_from_snapshot

                    request.provenance = {**request.provenance,
                                          "context_features": features_from_snapshot(market.snapshot)}  # fmt: skip
                request_id = request.id
                service.recorder.record(db, EventCategory.ANALYSIS, Severity.INFO,
                                        "analysis_scheduled_run",
                                        f"scheduled analysis of {instrument} {config['timeframe']} started",
                                        details={"request_id": request_id})  # fmt: skip
                self._state(db, last_run_at=now.isoformat(), last_request_id=request_id,
                            **({"last_cause": None} if _get(db, profile.state_key).get("last_cause") else {}),
                            last_result=f"started {instrument}" + "".join(
                                f"; left out: {a}: {why}" for a, why in
                                ((request.provenance or {}).get("agents_left_out") or {}).items())[:300], last_checked_at=now.isoformat())  # fmt: skip
            except AnalysisError as error:  # e.g. a daily account limit: recorded, no call made
                db.rollback()
                self._outcome(db, f"not started {instrument}: {error}", now, warning=True,
                              cause=self._cause(tried, instrument, error))  # fmt: skip
                return "refused"
        service.submit(request_id, market)
        ctx.bump()
        return "started"
