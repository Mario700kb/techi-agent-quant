"""Scheduler page (v03.5.0): mode, controls, quotas, scanner events, AI contexts, HOLD analytics.

``GET /scheduler`` and ``GET /scheduler/hold-analytics`` read (no side effect). ``PUT
/scheduler/settings`` changes the mode and its controls: CONFIGURE permission, CSRF and the admin
reauth (password + TOTP, or the 5-minute window), audited. It never turns the schedule itself on
(that stays ``PUT /config/analysis-schedule``, the ADR-0018 Amendment 3 cost confirmation) and
never calls a provider or a broker.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import AiMarketContext, AnalysisRequest
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import (
    REAUTH_WINDOW,
    Reauth,
    _config_error,
    _reauth,
    _reauth_expires,
)
from maq_api.routes.control_state import scheduler_block
from maq_api.routes.deps import Ctx
from maq_api.security.auth import AuthError
from maq_api.services.ai_accounts import ConfigError
from maq_api.services.engine_guard import halted

router = APIRouter(prefix="/scheduler", tags=["scheduler (no execution)"])

# The exact scope of every limit (verified in code, v03.5.0; AQ_SCHEDULER.md section 3).
QUOTA_SCOPE = {
    "daily_call_limit": "per AI account (Settings -> AI Providers; production 48): real "
    "(non-simulated) agent calls since 00:00 UTC, counted as agent output rows of every caller "
    "(scheduled, manual, crypto veto; errors and timeouts included). Strategy Factory generation "
    "calls and free probes are not counted.",
    "max_runs_per_day": "per schedule profile: scheduled requests (sched- / schedc-) created since "
    "00:00 UTC, whatever their outcome; one request = one call per selected agent.",
    "reserve": "a run the schedule did not start may only use an account's calls left after the "
    "scheduled runs still planned today (v03.4.8); scheduled runs keep the plain limit.",
    "max_cycles_per_hour": "event-driven / adaptive modes only: AI analyses this scheduler started "
    "in the last 60 minutes (virtual starts in dry run).",
}


class ModeBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    mode: str | None = None
    dry_run: bool | None = None
    entry_timeframe: str | None = None
    context_timeframes: list[str] | None = None
    periodic_context_minutes: int | None = None
    cooldown_minutes: int | None = None
    dedup_minutes: int | None = None
    max_cycles_per_hour: int | None = None
    retry_budget: int | None = None
    trigger_events: list[str] | None = None
    atr_expansion_factor: float | None = None
    spread_wide_multiple: float | None = None
    breakout_lookback: int | None = None
    context_enabled: bool | None = None
    context_ttl_minutes: int | None = None
    apply_profile: str | None = Field(default=None, max_length=64)


def _quota(db: Session, ctx: Any, schedule: dict[str, Any], cfg: dict[str, Any],
           state: dict[str, Any], now: datetime) -> dict[str, Any]:  # fmt: skip
    from maq_api.services import ai_accounts, analysis_schedule

    reserved = analysis_schedule.reserved_calls(db, now)
    accounts = []
    for agent, account in sorted(ctx.analysis.enabled_accounts(db).items()):
        used = ai_accounts.calls_today(db, account.id, now)
        keep = reserved.get(agent, 0)
        accounts.append({
            "agent": agent, "account": account.name, "used": used,
            "limit": account.daily_call_limit, "reserved_for_schedule": keep,
            "left": max(0, account.daily_call_limit - used),
            "left_for_manual": max(0, account.daily_call_limit - used - keep),
            "selected": agent in schedule["agents"],
        })  # fmt: skip
    starts = [datetime.fromisoformat(s) for s in state.get("starts") or []]
    hour = [s for s in starts if now - s < timedelta(hours=1)]
    cooldown_until = (max(starts) + timedelta(minutes=int(cfg["cooldown_minutes"]))
                      if starts else None)  # fmt: skip
    return {
        "runs_today": analysis_schedule.runs_today(db, now),
        "max_runs_per_day": schedule["max_runs_per_day"],
        "planned_runs": analysis_schedule.planned_runs(db, now),
        "starts_last_hour": len(hour), "max_cycles_per_hour": cfg["max_cycles_per_hour"],
        "cooldown_minutes": cfg["cooldown_minutes"],
        "cooldown_until": cooldown_until.isoformat() if cooldown_until and cooldown_until > now else None,
        "retry_budget": cfg["retry_budget"],
        "accounts": accounts, "scope": QUOTA_SCOPE,
    }  # fmt: skip


def _next_actions(cfg: dict[str, Any], schedule: dict[str, Any], fixed_state: dict[str, Any],
                  state: dict[str, Any], quota: dict[str, Any], now: datetime,
                  blocked: str | None) -> list[dict[str, Any]]:  # fmt: skip
    """What the scheduler will do next (codes + times; the dashboard words them)."""
    out: list[dict[str, Any]] = []
    if blocked:
        return [{"code": "schedule_off" if blocked == "off" else blocked, "at": None}]
    if cfg["mode"] == "FIXED_INTERVAL":
        out.append({"code": "fixed_next_run", "at": fixed_state.get("next_run_at"),
                    "interval_minutes": schedule["interval_minutes"]})  # fmt: skip
        return out
    if cfg["dry_run"]:
        out.append({"code": "dry_run_only", "at": None})
    if quota["cooldown_until"]:
        out.append({"code": "cooldown_until", "at": quota["cooldown_until"]})
    if cfg["mode"] == "ADAPTIVE_HYBRID":
        last = state.get("last_periodic_at")
        due = (datetime.fromisoformat(last) + timedelta(minutes=int(cfg["periodic_context_minutes"]))
               if last else now)  # fmt: skip
        out.append({"code": "periodic_due", "at": max(due, now).isoformat(),
                    "timeframe": schedule["timeframe"]})  # fmt: skip
    out.append({"code": "waiting_for_events", "at": None, "events": cfg["trigger_events"]})
    if state.get("pending"):
        out.append({"code": "retry_pending", "at": state["pending"].get("created_at"),
                    "attempts": state["pending"].get("attempts")})  # fmt: skip
    return out


@router.get("")
def scheduler_view(
    request: Request, ctx: Ctx, events: int = Query(100, ge=1, le=500)
) -> dict[str, Any]:
    from maq_api.scheduling import runtime
    from maq_api.scheduling import settings as modes
    from maq_api.services import analysis_schedule

    now = datetime.now(UTC)
    with ctx.database.session() as db:
        stored = modes.stored(db)
        cfg = modes.load(db)
        state = modes.state(db)
        schedule = analysis_schedule.load(db)
        fixed_state = analysis_schedule._get(db, analysis_schedule.STATE_KEY)
        paid_enabled = ctx.analysis.paid_enabled
        blocked = scheduler_block(
            master_switch=schedule["enabled"], paid_enabled=paid_enabled,
            kill_switch_engaged=halted(analysis_schedule.MT5_PROFILE.name) is not None,
            worker_enabled=ctx.settings.background_tasks,
        )
        quota = _quota(db, ctx, schedule, cfg, state, now)
        latest: dict[str, Any] = {}
        recent = list(db.scalars(select(AiMarketContext).order_by(AiMarketContext.created_at.desc())
                                 .limit(20)))  # fmt: skip
        for row in recent:
            latest.setdefault(row.symbol, runtime.context_view(row, now))
        counts = dict(db.execute(select(AiMarketContext.state, func.count(AiMarketContext.id))
                                 .where(AiMarketContext.created_at >= now - timedelta(days=1))
                                 .group_by(AiMarketContext.state)).all())  # fmt: skip
        body = {
            "now": now.isoformat(),
            "settings": cfg, "stored": bool(stored),
            "updated_by": stored.get("updated_by"), "updated_at": stored.get("updated_at"),
            "applied_profile": stored.get("profile"),
            "modes": [m.value for m in modes.Mode], "defaults": modes.DEFAULTS,
            "profiles": [{"name": name, "label": p["label"], "settings": p["settings"],
                          "notes": p["notes"],
                          "active": stored.get("profile") == name and cfg["mode"] != "FIXED_INTERVAL"}
                         for name, p in modes.PROFILES.items()],
            "event_kinds": list(modes.EVENT_KINDS),
            "trigger_kinds": [k for k in modes.EVENT_KINDS if k not in modes.NON_TRIGGERS],
            "scan_timeframes": list(modes.SCAN_TIMEFRAMES),
            "limits": {"min_cooldown": modes.MIN_COOLDOWN, "max_cooldown": modes.MAX_COOLDOWN,
                       "max_cycles_cap": modes.MAX_CYCLES_CAP, "max_retry_budget": modes.MAX_RETRY_BUDGET,
                       "min_periodic": modes.MIN_PERIODIC, "max_periodic": modes.MAX_PERIODIC,
                       "min_ttl": modes.MIN_TTL, "max_ttl": modes.MAX_TTL},
            "schedule": {k: schedule.get(k) for k in ("enabled", "interval_minutes", "instruments",
                                                      "timeframe", "agents", "max_runs_per_day")},
            "fixed_state": {k: fixed_state.get(k) for k in ("next_run_at", "last_run_at",
                                                            "last_result", "last_checked_at")},
            "state": {"mode_since": state.get("mode_since"), "last_decision": state.get("last_decision"),
                      "pending": state.get("pending"), "last_periodic_at": state.get("last_periodic_at"),
                      "scan": {sym: {"scanned_at": s.get("scanned_at"), "session": s.get("session"),
                                     "last_bar": s.get("last_bar"), "features": s.get("features"),
                                     "spread_wide": s.get("spread_wide")}
                               for sym, s in (state.get("scan") or {}).items()}},
            "quota": quota,
            "next_actions": _next_actions(cfg, schedule, fixed_state, state, quota, now, blocked),
            "events": runtime.recent_events(db, events),
            "event_counts_24h": runtime.event_counts(db, now - timedelta(days=1)),
            "contexts": {"latest": list(latest.values()),
                         "recent": [runtime.context_view(r, now) for r in recent],
                         "counts_24h": {k: int(v) for k, v in counts.items()},
                         "sender_configured": bool(getattr(ctx.context_sender, "configured", False))},
            "paid_analysis_enabled": paid_enabled,
            "scheduled_requests_today": int(db.scalar(select(func.count(AnalysisRequest.id)).where(
                AnalysisRequest.idempotency_key.like("sched-%"),
                AnalysisRequest.created_at >= now.replace(hour=0, minute=0, second=0, microsecond=0))) or 0),
            "reauth_expires_at": _reauth_expires(request, db),
            "reauth_window_seconds": int(REAUTH_WINDOW.total_seconds()),
        }  # fmt: skip
    return body


@router.get("/hold-analytics")
def hold_analytics(ctx: Ctx, days: int = Query(7, ge=1, le=30),
                   instrument: str | None = Query(None, pattern=r"^[A-Z0-9._#-]{2,20}$")) -> dict[str, Any]:  # fmt: skip
    from maq_api.scheduling import hold_analytics as analytics

    with ctx.database.session() as db:
        return analytics.compute(db, days=days, instrument=instrument)


@router.put("/settings")
def set_mode(body: ModeBody, request: Request, ctx: Ctx) -> JSONResponse:
    from maq_api.scheduling import settings as modes

    changes = body.model_dump(exclude={"password", "code", "apply_profile"}, exclude_unset=True)
    refused: AuthError | ConfigError | None = None
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
            clean = modes.validate(changes)
            modes.update(db, operator.id, clean, apply_profile=body.apply_profile)
        except (AuthError, ConfigError) as error:
            refused = error
    if isinstance(refused, AuthError):
        return error_response(refused)
    if refused is not None:
        return _config_error(refused)
    ctx.bump()
    return JSONResponse(scheduler_view(request, ctx, 100))
