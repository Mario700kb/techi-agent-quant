"""A7 AI cost & usage from the providers' own telemetry, with advisory budget warnings.

Every number comes from recorded real calls (``agent_outputs`` of non-simulated runs): input and
output tokens as reported, reasoning and cached input tokens only where the provider reported them
(``None`` = not reported, never a guess), and the recorded cost estimate. Budgets are WARNINGS: the
optional spending limit is prepared (``would_exceed``) but not active (``SPENDING_LIMIT_ACTIVATED``)
and nothing here is called by the scheduler or the analysis service, so no run is ever held,
skipped or changed by it. The per-model USD budgets of the AI model registry keep working as before.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    DashboardSetting,
    FusionDecision,
    SignalPaperTrade,
)

BUDGET_KEY: Final = "ai_budget"
# Prepared, not active: a limit that holds new paid runs needs an operator decision and a reviewed
# scheduler integration first. Until then only "warn_only" can be stored.
SPENDING_LIMIT_ACTIVATED: Final = False
DIRECTIONAL: Final = frozenset({"BUY", "SELL"})


class Budget(BaseModel):
    daily_usd: float | None = Field(default=None, ge=0, le=10_000)
    monthly_usd: float | None = Field(default=None, ge=0, le=100_000)
    warn_at: float = Field(default=0.8, ge=0.5, le=1.0)
    limit_mode: Literal["warn_only", "block_new_paid_runs"] = "warn_only"


class BudgetRefused(ValueError):
    pass


def budget(session: Session) -> Budget:
    row = session.get(DashboardSetting, BUDGET_KEY)
    return Budget.model_validate(row.value) if row is not None and row.value else Budget()


def save_budget(session: Session, value: Budget) -> Budget:
    if value.limit_mode != "warn_only" and not SPENDING_LIMIT_ACTIVATED:
        raise BudgetRefused(
            "spending limits are prepared but not active: only warn_only can be saved"
        )
    row = session.get(DashboardSetting, BUDGET_KEY)
    if row is None:
        session.add(DashboardSetting(key=BUDGET_KEY, value=value.model_dump()))
    else:
        row.value = value.model_dump()
    session.flush()
    return value


def _meta_int(payload: dict[str, Any] | None, *keys: str) -> int | None:
    meta = (payload or {}).get("provider_meta") or {}
    for source in (meta, meta.get("usage_details") or {}):
        for key in keys:
            value = source.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
    return None


def _level(used: float, limit: float | None, warn_at: float) -> str:
    if not limit:
        return "unset"
    return "over" if used >= limit else "warn" if used >= warn_at * limit else "ok"


def usage(session: Session, now: datetime | None = None, days: int = 30) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today.replace(day=1)
    start = min(today - timedelta(days=days - 1), month_start)
    rows = session.execute(
        select(AgentOutput, AnalysisRun.id, AnalysisRun.started_at)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(AnalysisRun.simulated.is_(False), AnalysisRun.started_at >= start)
    ).all()
    blank = {"calls": 0, "analyses": 0, "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
             "reasoning_reported": 0, "cached_tokens": 0, "cached_reported": 0, "usd": 0.0}  # fmt: skip
    by_day: dict[str, dict[str, Any]] = defaultdict(lambda: dict(blank))
    by_provider: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: dict(blank))
    runs_by_day: dict[str, set[str]] = defaultdict(set)
    month_runs: dict[str, float] = defaultdict(float)
    for out, run_id, started in rows:
        started = started if started.tzinfo else started.replace(tzinfo=UTC)
        day = started.date().isoformat()
        reasoning = _meta_int(out.payload, "reasoning_tokens", "thinking_tokens")
        cached = _meta_int(out.payload, "cached_tokens", "cache_read_input_tokens")
        targets = [by_day[day]]
        if started >= month_start:
            targets.append(by_provider[(out.agent_id, out.model or "unknown")])
            month_runs[run_id] += out.cost_usd or 0.0
        for t in targets:
            t["calls"] += 1
            t["input_tokens"] += out.tokens_in or 0
            t["output_tokens"] += out.tokens_out or 0
            t["usd"] += out.cost_usd or 0.0
            if reasoning is not None:
                t["reasoning_tokens"] += reasoning
                t["reasoning_reported"] += 1
            if cached is not None:
                t["cached_tokens"] += cached
                t["cached_reported"] += 1
        runs_by_day[day].add(run_id)
    series = []
    for k in range(days - 1, -1, -1):
        day = (today - timedelta(days=k)).date().isoformat()
        entry = dict(by_day.get(day, blank))
        entry.update(day=day, analyses=len(runs_by_day.get(day, ())), usd=round(entry["usd"], 6))
        series.append(entry)
    today_usd = by_day.get(today.date().isoformat(), blank)["usd"]
    mtd = sum(month_runs.values())
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    elapsed = max((now - month_start).total_seconds() / 86400.0, 1 / 24)
    last7 = sum(e["usd"] for e in series[-7:])
    projected_mtd_rate = mtd / elapsed * days_in_month
    projected_7d_rate = last7 / 7 * days_in_month
    run_ids = list(month_runs)
    fused = dict(session.execute(select(FusionDecision.run_id, FusionDecision.action)
                                 .where(FusionDecision.run_id.in_(run_ids))).all()) if run_ids else {}  # fmt: skip
    trades = len(set(session.scalars(select(SignalPaperTrade.run_id)
                                     .where(SignalPaperTrade.run_id.in_(run_ids))))) if run_ids else 0  # fmt: skip
    actionable = sum(1 for r in run_ids if fused.get(r) in DIRECTIONAL)
    b = budget(session)
    return {
        "currency": "USD",
        "basis": "recorded estimates of real calls (provider-reported tokens x price per model)",
        "generated_at": now.isoformat(),
        "today": {
            "usd": round(today_usd, 4),
            "calls": by_day.get(today.date().isoformat(), blank)["calls"],
        },
        "month": {
            "start": month_start.date().isoformat(),
            "usd": round(mtd, 4),
            "analyses": len(run_ids),
            "projected_usd": round(max(projected_mtd_rate, 0.0), 2),
            "projected_usd_7d_rate": round(projected_7d_rate, 2),
            "cost_per_analysis": round(mtd / len(run_ids), 5) if run_ids else None,
            "actionable_signals": actionable,
            "cost_per_actionable_signal": round(mtd / actionable, 4) if actionable else None,
            "paper_trades": trades,
            "cost_per_paper_trade": round(mtd / trades, 4) if trades else None,
        },
        "by_day": series,
        "by_provider": sorted(
            (
                {
                    "agent_id": a,
                    "model": m,
                    **{k: (round(v, 4) if k == "usd" else v) for k, v in t.items()},
                }
                for (a, m), t in by_provider.items()
            ),
            key=lambda r: -r["usd"],
        ),
        "budget": {
            **b.model_dump(),
            "daily": {
                "used": round(today_usd, 4),
                "level": _level(today_usd, b.daily_usd, b.warn_at),
            },
            "monthly": {
                "used": round(mtd, 4),
                "level": _level(mtd, b.monthly_usd, b.warn_at),
                "projected_level": _level(projected_mtd_rate, b.monthly_usd, b.warn_at),
            },
            "enforcement": {
                "active": False,
                "scheduler_affected": False,
                "note": "warnings only; the optional spending limit is prepared, not active",
            },
        },
    }


def would_exceed(
    session: Session, planned_usd: float, now: datetime | None = None
) -> dict[str, Any]:
    """PREPARED for an optional spending limit (not called by any run while the limit is inactive):
    would ``planned_usd`` more take today's or this month's spend past its budget?"""
    view = usage(session, now, days=1)
    b = budget(session)
    day = view["today"]["usd"] + planned_usd
    month = view["month"]["usd"] + planned_usd
    reasons = [r for r, hit in (("daily", bool(b.daily_usd) and day > (b.daily_usd or 0)),
                                ("monthly", bool(b.monthly_usd) and month > (b.monthly_usd or 0))) if hit]  # fmt: skip
    return {"exceeds": bool(reasons), "reasons": reasons, "active": SPENDING_LIMIT_ACTIVATED}
