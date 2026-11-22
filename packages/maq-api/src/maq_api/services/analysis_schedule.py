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
"""

from __future__ import annotations

import logging
import uuid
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
KEY_PREFIX = "sched-"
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


def load(db: Session) -> dict[str, Any]:
    return {**DEFAULTS, **_get(db, CONFIG_KEY)}


def runs_today(db: Session, now: datetime | None = None) -> int:
    start = (now or _now()).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.count(AnalysisRequest.id)).where(
        AnalysisRequest.idempotency_key.like(f"{KEY_PREFIX}%"),
        AnalysisRequest.created_at >= start)) or 0)  # fmt: skip


def view(db: Session, paid_enabled: bool) -> dict[str, Any]:
    config, state = load(db), _get(db, STATE_KEY)
    return {"config": config, "state": state, "runs_today": runs_today(db),
            "paid_analysis_enabled": paid_enabled,
            "limits": {"min_interval": MIN_INTERVAL, "max_interval": MAX_INTERVAL,
                       "max_runs_cap": MAX_RUNS_CAP}}  # fmt: skip


def validate(changes: dict[str, Any], *, instruments: list[str], timeframes: list[str],
             agents: list[str]) -> dict[str, Any]:  # fmt: skip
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
        if not 1 <= value <= MAX_RUNS_CAP:
            raise ConfigError(422, "invalid_max_runs", f"1 to {MAX_RUNS_CAP} a day",
                              "max_runs_per_day")  # fmt: skip
        clean["max_runs_per_day"] = value
    return clean


def update(db: Session, actor: str, clean: dict[str, Any], *, paid_allowed: bool) -> dict[str, Any]:
    from maq_api.security import audit

    before = load(db)
    after = {**before, **clean}
    if after["enabled"] and not before["enabled"]:
        if not paid_allowed:
            raise ConfigError(409, "server_disabled", "the server does not allow paid analysis",
                              "enabled")  # fmt: skip
        if not after["instruments"] or not after["agents"]:
            raise ConfigError(409, "incomplete", "choose instruments and agents first", "enabled")
        after["enabled_by"], after["enabled_at"] = actor, _now().isoformat()
    after["updated_by"], after["updated_at"] = actor, _now().isoformat()
    _put(db, CONFIG_KEY, after)
    if after["enabled"] != before["enabled"]:
        _put(db, STATE_KEY, {**_get(db, STATE_KEY), "next_run_at": _now().isoformat()
                             if after["enabled"] else None, "queue": []})  # fmt: skip
    elif after["enabled"] and after["interval_minutes"] != before["interval_minutes"]:
        _reschedule(db, before["interval_minutes"], after["interval_minutes"])
    action = ("config.analysis_schedule_enabled" if after["enabled"] and not before["enabled"]
              else "config.analysis_schedule_disabled" if before["enabled"] and not after["enabled"]
              else "config.analysis_schedule_updated")  # fmt: skip
    audit.append(db, action=action, target_type="analysis", target_id=CONFIG_KEY, actor=actor,
                 severity="warning" if action.endswith("enabled") else "info",
                 summary=f"scheduled analysis: every {after['interval_minutes']} min, "
                 f"{', '.join(after['instruments']) or '-'} {after['timeframe']}, "
                 f"{'ON' if after['enabled'] else 'OFF'}",
                 details={k: after[k] for k in DEFAULTS})  # fmt: skip
    return after


def _reschedule(db: Session, old_minutes: int, new_minutes: int) -> None:
    """A new interval applies to the planned cycle at once (found live 2026-11-19: 61 -> 20 min
    left the next run 61 min after the last one). A retry planned earlier (stale data, a closed
    market) is kept."""
    state = _get(db, STATE_KEY)
    started, due = state.get("cycle_started_at"), state.get("next_run_at")
    if state.get("queue") or not started or not due:
        return
    start = datetime.fromisoformat(started)
    if datetime.fromisoformat(due) < start + timedelta(minutes=old_minutes) - timedelta(seconds=1):
        return  # a retry, not the interval
    new_due = max(start + timedelta(minutes=new_minutes), _now())
    _put(db, STATE_KEY, {**state, "next_run_at": new_due.isoformat()})


class AnalysisScheduler:
    """Starts due scheduled runs; ``tick`` is called every ~20 s by the app."""

    def __init__(self, context: Any) -> None:
        self.ctx = context

    def _state(self, db: Session, **changes: Any) -> None:
        _put(db, STATE_KEY, {**_get(db, STATE_KEY), **changes})

    def _outcome(self, db: Session, result: str, now: datetime, *, repeat: bool = True,
                 warning: bool = False, **changes: Any) -> None:  # fmt: skip
        """Store the result and keep it in the event history (``last_result`` is overwritten).

        With ``repeat=False`` an unchanged result is not recorded again (checked every 20 s).
        """
        previous = _get(db, STATE_KEY).get("last_result")
        self._state(db, last_result=result[:300], last_checked_at=now.isoformat(), **changes)
        if repeat or result[:300] != previous:
            self.ctx.recorder.record(db, EventCategory.ANALYSIS,
                                     Severity.WARNING if warning else Severity.INFO,
                                     "analysis_schedule_skipped", f"scheduled analysis: {result}"[:500])  # fmt: skip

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
        ctx, service = self.ctx, self.ctx.analysis
        now = now or _now()
        with ctx.database.session() as db:
            config, state = load(db), _get(db, STATE_KEY)
            if not config["enabled"]:
                return "off"
            if not service.paid_enabled:
                self._outcome(db, "skipped: real AI analysis is off", now, repeat=False)
                return "paid_off"
            if service.active(db) is not None:
                return "busy"
            queue = list(state.get("queue") or [])
            due = datetime.fromisoformat(state["next_run_at"]) if state.get("next_run_at") else now
            if not queue:
                if now < due:
                    return "waiting"
                queue = list(config["instruments"])
                self._state(db, queue=queue, cycle_started_at=now.isoformat(),
                            next_run_at=(now + timedelta(minutes=config["interval_minutes"])).isoformat())  # fmt: skip
            if runs_today(db, now) >= config["max_runs_per_day"]:
                self._outcome(db, f"skipped: {config['max_runs_per_day']} scheduled runs today "
                              "(the daily maximum)", now, repeat=False, queue=[])  # fmt: skip
                return "max_runs"
            # A closed market (weekend, holiday, the metals' daily break) is not a failed run:
            # skip it without any call, and when nothing is open, restart at the reopening.
            from maq_api.services.freshness import Freshness

            closed: list[tuple[str, datetime | None]] = []
            instrument = None
            while queue:
                candidate = queue.pop(0)
                verdict = service.verdict(candidate, now=now)  # MT5 or Binance (Phase 3.5)
                if verdict.state is Freshness.MARKET_CLOSED:
                    closed.append((candidate, verdict.session.opens_at))
                    continue
                instrument = candidate
                break
            if instrument is None:
                reopen = min((at for _, at in closed if at is not None), default=None)
                retry = max(reopen or now + timedelta(minutes=5), now + timedelta(minutes=1))
                names = ", ".join(name for name, _ in closed)
                self._outcome(db, f"waiting: market closed for {names}; next try {retry:%H:%M} UTC "
                              "(no AI call)", now, queue=[], next_run_at=retry.isoformat())  # fmt: skip
                return "market_closed"
            self._state(db, queue=queue)
        return await self._start(instrument, config, now)

    async def _start(self, instrument: str, config: dict[str, Any], now: datetime) -> str:
        from maq_api.routes.operator import analysis_preferences
        from maq_api.services.analysis import AnalysisError

        ctx, service = self.ctx, self.ctx.analysis
        try:
            market = await service.market_context(instrument, config["timeframe"], "research")
        except AnalysisError as error:  # stale data, no gateway: skip, no cost; retry in 5 min
            with ctx.database.session() as db:
                state = _get(db, STATE_KEY)
                retry = now + timedelta(minutes=5)
                due = state.get("next_run_at")
                if not state.get("queue") and (due is None or datetime.fromisoformat(due) > retry):
                    self._state(db, next_run_at=retry.isoformat())
                self._outcome(db, f"skipped {instrument}: {error}", now, warning=True)
            return "skipped"
        with ctx.database.session() as db:
            try:
                request, code = service.create(
                    db, instrument=instrument, timeframe=config["timeframe"], mode="research",
                    agents=config["agents"], cost_per_call=analysis_preferences(db).cost_per_call_usd,
                    idempotency_key=f"{KEY_PREFIX}{uuid.uuid4().hex[:24]}",
                )  # fmt: skip
                assert code is not None
                request = service.confirm(db, request.id, code=code, acknowledge_costs=True)
                request.provenance = {**(request.provenance or {}), "trigger": {
                    "kind": "schedule", "interval_minutes": config["interval_minutes"],
                    "enabled_by": config.get("enabled_by"), "enabled_at": config.get("enabled_at")}}  # fmt: skip
                request_id = request.id
                service.recorder.record(db, EventCategory.ANALYSIS, Severity.INFO,
                                        "analysis_scheduled_run",
                                        f"scheduled analysis of {instrument} {config['timeframe']} started",
                                        details={"request_id": request_id})  # fmt: skip
                self._state(db, last_run_at=now.isoformat(), last_request_id=request_id,
                            last_result=f"started {instrument}", last_checked_at=now.isoformat())  # fmt: skip
            except AnalysisError as error:  # e.g. a daily account limit: recorded, no call made
                db.rollback()
                self._outcome(db, f"not started {instrument}: {error}", now, warning=True)
                return "refused"
        service.submit(request_id, market)
        ctx.bump()
        return "started"
