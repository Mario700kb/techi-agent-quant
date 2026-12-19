"""Read-only effective controls for the dashboard shell and Scheduler page."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.context import AppContext
from maq_api.db.models import AnalysisRequest
from maq_api.ea.service import ea_view
from maq_api.routes.deps import Ctx
from maq_api.scheduling import settings as modes
from maq_api.services import analysis_schedule
from maq_api.services.engine_guard import global_switch, halted

router = APIRouter(tags=["system"])

SchedulerStatus = Literal[
    "off", "halted", "worker_off", "paid_off", "dry_run", "waiting", "overdue", "recent"
]
EaStatus = Literal["inert", "unverified", "waiting", "stale", "ready"]


class SchedulerControlState(BaseModel):
    mode: modes.Mode
    dry_run: bool
    master_switch: bool
    last_actual_run_at: datetime | None
    status: SchedulerStatus


class ControlState(BaseModel):
    scheduler: SchedulerControlState
    paid_execution_enabled: bool
    kill_switch_engaged: bool
    ea_bridge_status: EaStatus
    mt5_login_masked: str | None
    release: str | None
    build: str
    commit: str | None


def scheduler_block(
    *, master_switch: bool, kill_switch_engaged: bool, paid_enabled: bool, worker_enabled: bool
) -> Literal["off", "halted", "worker_off", "paid_off"] | None:
    """Match the scheduler's existing master switch, global halt and paid gate order."""
    if not master_switch:
        return "off"
    if kill_switch_engaged:
        return "halted"
    if not worker_enabled:
        return "worker_off"
    if not paid_enabled:
        return "paid_off"
    return None


def _scheduler_state(
    db: Session,
    now: datetime,
    *,
    kill_switch_engaged: bool,
    paid_enabled: bool,
    worker_enabled: bool,
) -> SchedulerControlState:
    cfg = modes.load(db)
    schedule = analysis_schedule.load(db)
    mode = modes.Mode(cfg["mode"])
    dry_run = mode is not modes.Mode.FIXED_INTERVAL and bool(cfg["dry_run"])
    master_switch = bool(schedule["enabled"])
    last_actual = db.scalar(
        select(func.max(AnalysisRequest.started_at)).where(
            AnalysisRequest.idempotency_key.like(f"{analysis_schedule.KEY_PREFIX}%"),
            AnalysisRequest.mode == "research",
            AnalysisRequest.provenance["trigger"]["kind"].as_string() == "schedule",
        )
    )
    if last_actual is not None and last_actual.tzinfo is None:
        # SQLite stores UTC without its timezone.
        last_actual = last_actual.replace(tzinfo=UTC)

    status: SchedulerStatus | None = scheduler_block(
        master_switch=master_switch,
        kill_switch_engaged=kill_switch_engaged,
        paid_enabled=paid_enabled,
        worker_enabled=worker_enabled,
    )
    if status is None:
        if dry_run:
            status = "dry_run"
        else:
            minutes = max(
                1,
                int(
                    cfg["periodic_context_minutes"]
                    if mode is modes.Mode.ADAPTIVE_HYBRID
                    else schedule["interval_minutes"]
                ),
            )
            if last_actual is None:
                status = "waiting"
            elif now - last_actual > timedelta(minutes=2 * int(minutes)):
                status = "waiting" if mode is modes.Mode.EVENT_DRIVEN else "overdue"
            else:
                status = "recent"
    return SchedulerControlState(
        mode=mode,
        dry_run=dry_run,
        master_switch=master_switch,
        last_actual_run_at=last_actual,
        status=status,
    )


def _ea_status(ctx: AppContext, now: datetime) -> EaStatus:
    bridge = ctx.ea_importer.view()
    if not bridge["configured"] or not bridge["writable"]:
        return "inert"
    if (
        not ctx.settings.background_tasks
        or not ctx.settings.ea_import_seconds
        or bridge["last_error"]
        or bridge["bridge"] is None
    ):
        return "unverified"
    if bridge["bridge"].get("writes") != "available":
        return "inert"
    latest = ctx.ea_importer.latest.copy()
    health = {ea_view(portfolio, now)["health"] for portfolio in latest.values()}
    if "ok" in health:
        return "ready"
    if health:
        return "stale"
    return "waiting"


def _mt5_login(ctx: AppContext, now: datetime) -> str | None:
    identity = ctx.monitor.snapshot.identity
    # At this boundary accept only an already masked identity from a verified DEMO terminal.
    login = identity.login_masked if identity and identity.account_kind == "demo" else None
    if not login or not re.fullmatch(r"\*+[0-9]{3}", login):
        return None
    if ctx.monitor.account_freshness(now=now) is not None:
        return None
    return f"*****{login[-3:]}"


@router.get("/control-state")
def control_state(response: Response, ctx: Ctx) -> ControlState:
    """Display known state without polling the broker, contacting providers or changing settings."""
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(UTC)
    intraday_halted = halted(analysis_schedule.MT5_PROFILE.name) is not None  # its own switch or the global one
    paid_enabled = ctx.analysis.paid_enabled
    with ctx.database.session() as db:
        scheduler = _scheduler_state(
            db,
            now,
            kill_switch_engaged=intraday_halted,
            paid_enabled=paid_enabled,
            worker_enabled=ctx.settings.background_tasks,
        )
    return ControlState(
        scheduler=scheduler,
        paid_execution_enabled=paid_enabled,
        kill_switch_engaged=global_switch().state() is not None,  # shown as THE kill switch: the global one only
        ea_bridge_status=_ea_status(ctx, now),
        mt5_login_masked=_mt5_login(ctx, now),
        release=ctx.build.release,
        build=ctx.build.build,
        commit=ctx.build.commit,
    )
