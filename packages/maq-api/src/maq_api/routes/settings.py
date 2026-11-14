"""Safe configuration views. Only UI preferences can be changed here.

Risk limits, agents, schedules and every safety rule are shown read-only:
they live in ``config/*.yaml`` (validated, capped by hard limits in code) and
in ``maq_core.safety``. There is no route that loosens a limit or unlocks
execution.
"""

from __future__ import annotations

from fastapi import APIRouter

from maq_api.routes.deps import Ctx, Db
from maq_api.schemas import Preferences, PreferencesUpdate, SettingsView
from maq_api.services.agents import agent_definitions
from maq_api.status import EventCategory, Severity
from maq_api.views import execution_view

router = APIRouter(tags=["settings"])

NOTICE = (
    "Read-only. Risk parameters, agents and schedules are changed in config/*.yaml "
    "(validated; risk is capped by hard limits in code). Execution safety cannot be disabled "
    "from the dashboard. Only display preferences are stored here."
)


@router.get("/settings", response_model=SettingsView)
def get_settings(ctx: Ctx, db: Db) -> SettingsView:
    import os

    config = ctx.config()
    preferences = ctx.preferences(db)
    agents = (
        [
            {
                "id": d.id, "display_name": d.display_name, "role": d.role, "provider": d.provider,
                "model": d.model, "transport": d.transport, "enabled": d.enabled,
                "configured": d.configured,
            }
            for d in agent_definitions(config, os.environ)
        ]
        if config
        else []
    )  # fmt: skip
    schedules = {
        "loop_interval_minutes_default": 15,
        "scan_interval_minutes": config.tool.scan.interval_minutes if config else None,
        "automatic_analysis_from_dashboard": "disabled (never automatic, never retried)",
        "manual_analysis_trigger": (
            "operator-confirmed on the AI Agents page; offline simulation is free, paid research "
            "needs MAQ_API_ENABLE_PAID_ANALYSIS=1 plus a one-time code per run"
        ),
        "how_analysis_runs": "scripts/run_loop.py / run_cycle.py, started by the operator",
    }
    risk = (
        config.risk.model_dump(mode="json", include={"trade_level", "daily_level", "account_level",
                                                     "enforcement", "sizing", "breakers"})
        if config
        else None
    )  # fmt: skip
    return SettingsView(
        preferences=preferences,
        instruments=preferences.instruments,
        agents=agents,
        schedules=schedules,
        risk=risk,
        execution=execution_view(),
        refresh={
            "dashboard_refresh_seconds": preferences.refresh_seconds,
            "market_poll_seconds": ctx.settings.market_poll_seconds,
            "ingest_poll_seconds": ctx.settings.ingest_poll_seconds,
            "stale_after_seconds": ctx.settings.stale_after_seconds,
        },
        config_error=ctx.config_error,
        read_only_notice=NOTICE,
    )


@router.put("/settings/preferences", response_model=Preferences)
def update_preferences(update: PreferencesUpdate, ctx: Ctx, db: Db) -> Preferences:
    current = ctx.preferences(db)
    merged = Preferences.model_validate(
        {**current.model_dump(), **update.model_dump(exclude_none=True)}
    )
    ctx.save_preferences(db, merged)
    ctx.recorder.record(
        db, EventCategory.CONFIG, Severity.INFO, "preferences_updated",
        "dashboard preferences updated", details=update.model_dump(exclude_none=True),
    )  # fmt: skip
    return merged
